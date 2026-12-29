import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app
import batch
import collector

LONG = 'https://www.douyin.com/video/12345'
SHORT = 'https://v.douyin.com/short/'
NEXT = 'https://www.douyin.com/video/54321'


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, 'config', return_value={}))
        resolve = collector.resolve_share
        self.enterContext(patch.object(collector, 'resolve_share', side_effect=lambda text: resolve(LONG if text == SHORT else text)))
        self.process = self.enterContext(patch.object(app, 'process_video', side_effect=self.fake_process))
        self.calls = []

    def fake_process(self, url, cfg, status, *, on_stage):
        self.calls.append(url)
        video = url.rsplit('/', 1)[-1]
        for stage in ('collect', 'transcribe', 'write'):
            on_stage(stage)
            status(f'test {stage}')
        return self.write_result(video, receipt=True)

    def write_result(self, video, receipt=False):
        folder = self.folder / 'videos' / video
        folder.mkdir(parents=True, exist_ok=True)
        result = {'video_id': video, 'url': f'https://www.douyin.com/video/{video}', 'title': '标题',
                  'author': '作者', 'cover_url': 'https://example.com/cover', '视频原文': '完整原文。', 'view_count': 0}
        record = {'action': 'updated', 'record_id': f'rec_{video}', 'record_url': f'https://my.feishu.cn/record/{video}'} if receipt else {}
        (folder / 'result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
        if receipt:
            (folder / 'feishu-write.json').write_text(json.dumps(record), encoding='utf-8')
        return result, record

    def engine(self):
        engine = batch.Engine(self.folder)
        self.addCleanup(self.stop, engine)
        return engine

    def stop(self, engine):
        engine.close()
        engine._thread.join(3)
        self.assertFalse(engine._thread.is_alive())

    def wait_for(self, engine, predicate):
        limit = time.monotonic() + 4
        while time.monotonic() < limit:
            items = engine.snapshot()
            if predicate(items):
                return items
            time.sleep(.025)
        self.fail(f'queue did not reach expected state: {items!r}')

    def test_extract_and_merge_against_canonical_video(self):
        text = (f'完整分享文案（{SHORT}）复制链接\n再次 {SHORT}?x=1\n原地址 {LONG}?x=y。'
                f'镜像 https://www.iesdouyin.com/share/video/12345/。别的 {NEXT}！ https://example.com/a')
        self.assertEqual(batch.extract_links(text), [SHORT, LONG + '?x=y', NEXT])
        engine = self.engine()
        self.assertEqual(engine.submit('无有效 URL'), 0)
        self.assertEqual(engine.submit(text), 3)
        rows = self.wait_for(engine, lambda rows: len(rows) == 2 and all(r['status'] == 'success' for r in rows))
        self.assertEqual(self.calls, [LONG, NEXT])
        self.assertEqual([r['video_id'] for r in rows], ['54321', '12345'])
        self.assertEqual({r['batch'] for r in rows}, {rows[0]['batch']})
        self.assertTrue(all(r['stage'] == 'write' and r['progress'] == 100 for r in rows))
        self.assertRegex(rows[0]['created_at'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')
        detail = engine.detail(rows[-1]['id'])
        self.assertEqual((detail['视频原文'], detail['view_count'], detail['record_id']), ('完整原文。', 0, 'rec_12345'))
        self.assertEqual(detail['record_url'], 'https://my.feishu.cn/record/12345')
        self.assertEqual(engine.detail(-1), {})

    def test_failure_stage_and_retry_preserve_original(self):
        started, release = threading.Event(), threading.Event()

        def broken(url, cfg, status, *, on_stage):
            on_stage('transcribe')
            status('转写进行中')
            started.set()
            release.wait(3)
            raise RuntimeError('模拟转写失败')

        self.process.side_effect = broken
        engine = self.engine()
        engine.submit(LONG)
        try:
            self.assertTrue(started.wait(3))
            current = engine.snapshot()[0]
            self.assertEqual((current['status'], current['stage'], current['progress'], current['message']),
                             ('running', 'transcribe', 55, '转写进行中'))
            self.assertEqual(engine.retry(current['id']), 0)
        finally:
            release.set()
        rows = self.wait_for(engine, lambda rows: rows and rows[0]['status'] == 'failed')
        failure = rows[0]
        self.assertEqual((failure['stage'], failure['message']), ('transcribe', '模拟转写失败'))
        self.process.side_effect = self.fake_process
        retry = engine.retry(failure['id'])
        self.assertGreater(retry, failure['id'])
        rows = self.wait_for(engine, lambda rows: len(rows) == 2 and rows[0]['status'] == 'success')
        self.assertEqual((rows[0]['id'], rows[1]['status']), (retry, 'failed'))
        self.assertEqual(engine.retry(retry), 0)

    def test_import_existing_results_and_receipts_offline(self):
        self.write_result('12345', receipt=True)
        self.write_result('54321')
        bad = self.folder / 'videos' / '54321' / 'feishu-write.json'
        bad.write_text('{"action": "updated"}', encoding='utf-8')
        engine = self.engine()
        rows = {r['video_id']: r for r in engine.snapshot()}
        self.assertEqual(rows['12345']['status'], 'success')
        self.assertEqual(rows['54321']['status'], 'local')
        self.assertEqual(engine.detail(rows['54321']['id'])['record_id'], '')
        self.process.assert_not_called()
        self.stop(engine)
        recovered = self.engine()
        self.assertEqual(len(recovered.snapshot()), 2)

    def test_restart_recovers_interrupted_and_preserves_queued(self):
        engine = self.engine()
        self.stop(engine)
        with closing(sqlite3.connect(engine.db)) as db, db:
            db.executemany('''INSERT INTO jobs (batch,input,status,stage,progress,created_at)
                              VALUES ('recover',?,?,'write',85,'2026-01-01 00:00:00')''',
                           [(LONG, 'running'), (NEXT, 'queued')])
        recovered = self.engine()
        self.wait_for(recovered, lambda rows: len(rows) == 2 and all(r['status'] == 'success' for r in rows))
        self.assertEqual(self.calls, [LONG, NEXT])

    def test_close_does_not_spawn_second_worker_or_start_pending_job(self):
        started, release = threading.Event(), threading.Event()

        def blocked(url, cfg, status, *, on_stage):
            started.set()
            release.wait(3)
            return self.fake_process(url, cfg, status, on_stage=on_stage)

        self.process.side_effect = blocked
        engine = self.engine()
        engine.submit(f'{LONG}\n{NEXT}')
        try:
            self.assertTrue(started.wait(3))
            engine.close()
            with self.assertRaisesRegex(RuntimeError, '重复启动'):
                batch.Engine(self.folder)
        finally:
            release.set()
        self.stop(engine)
        self.assertEqual(self.calls, [LONG])
        self.assertEqual({row['status'] for row in engine.snapshot()}, {'queued', 'success'})
        recovered = self.engine()
        self.wait_for(recovered, lambda rows: len(rows) == 2 and all(r['status'] == 'success' for r in rows))
        self.assertEqual(self.calls, [LONG, NEXT])
