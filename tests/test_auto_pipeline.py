import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import auto_pipeline
import feishu_content


URL = 'https://www.douyin.com/user/MS4wDemoCreator?from_tab_name=main'


class InertEngine(auto_pipeline.AutoEngine):
    """Engine for database/state tests that never claims a task."""

    def _claim_task(self):
        return None


def insert_task(engine, **changes):
    fields = {
        'author_url': URL, 'quantity': '5', 'cleanup': 0, 'status': 'preparing',
        'message': '', 'list_fetched': 1, 'selected_total': 0, 'available_total': 0,
        'author_name': '', 'created_at': auto_pipeline._now(), 'updated_at': auto_pipeline._now(),
    }
    fields.update(changes)
    keys = ', '.join(fields)
    marks = ', '.join('?' for _ in fields)
    with engine._connect() as db:
        row = db.execute(f'INSERT INTO tasks({keys}) VALUES ({marks})', tuple(fields.values()))
        return row.lastrowid


def insert_video(engine, task_id, video_id, position, **changes):
    fields = {
        'task_id': task_id, 'video_id': video_id, 'url': f'https://www.douyin.com/video/{video_id}',
        'title': f'标题 {video_id}', 'author': '作者', 'position': position, 'status': 'pending',
        'stage': '', 'action': '', 'attempts': 0, 'message': '', 'record_id': '',
        'created_at': auto_pipeline._now(), 'updated_at': auto_pipeline._now(),
    }
    fields.update(changes)
    keys = ', '.join(fields)
    marks = ', '.join('?' for _ in fields)
    with engine._connect() as db:
        row = db.execute(f'INSERT INTO videos({keys}) VALUES ({marks})', tuple(fields.values()))
        return row.lastrowid


class Helpers(unittest.TestCase):
    def test_author_url_extracts_from_share_text(self):
        text = f'看这个作者 {URL} 复制打开抖音'
        self.assertEqual(auto_pipeline.author_url(text), URL)
        with self.assertRaises(ValueError):
            auto_pipeline.author_url('https://www.douyin.com/video/1000000000000045509')

    def test_quantity_names(self):
        self.assertEqual(auto_pipeline.normalize_quantity('5'), '5')
        self.assertEqual(auto_pipeline.normalize_quantity(10), '10')
        self.assertEqual(auto_pipeline.normalize_quantity('全部'), 'all')
        with self.assertRaises(ValueError):
            auto_pipeline.normalize_quantity('20')

    def test_content_target_keeps_view(self):
        target = auto_pipeline._content_target({'target': {
            'app_token': 'app', 'table_id': 'tbl', 'view_id': 'vew'
        }})
        self.assertEqual(target, {'app_token': 'app', 'table_id': 'tbl', 'view_id': 'vew'})
        with self.assertRaises(ValueError):
            auto_pipeline._content_target({'target': {}})

    def test_cleanup_only_removes_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ('audio.wav', 'source.mp4', 'cookies.txt', 'cover.jpg', 'transcript.txt',
                         'detail.json', 'asr.json'):
                (folder / name).write_text('x', encoding='utf-8')
            auto_pipeline.AutoEngine._cleanup_media(folder)
            remaining = {path.name for path in folder.iterdir()}
            self.assertEqual(remaining, {'cover.jpg', 'transcript.txt', 'detail.json', 'asr.json'})


class ContentFields(unittest.TestCase):
    def data(self):
        return {
            'title': '标题', 'video_id': '123456', 'author': '作者',
            'author_homepage': 'https://www.douyin.com/user/author',
            'video_url': 'https://www.douyin.com/video/123456',
            'published_at': '2026-01-02T03:04:05+08:00',
            'collected_at': '2026-12-15T20:00:00+08:00', 'duration': 123,
            'like_count': 7, 'save_count': 6, 'comment_count': 5, 'share_count': 4,
            'description': '作品描述', 'transcript': '第一段。\n\n第二段。',
        }

    def test_new_record_fields(self):
        fields = feishu_content.record_fields(self.data(), 'file-token')
        self.assertEqual(fields['视频标题'], '标题')
        self.assertEqual(fields['视频封面'], [{'file_token': 'file-token'}])
        self.assertEqual(fields['作者主页']['link'], 'https://www.douyin.com/user/author')
        self.assertEqual(fields['视频链接']['link'], 'https://www.douyin.com/video/123456')
        self.assertEqual(fields['视频原文'], '第一段。\n\n第二段。')
        self.assertEqual(fields['发布时间'], int(datetime.fromisoformat('2026-01-02T03:04:05+08:00').timestamp() * 1000))
        self.assertEqual(fields['视频时长'], 123)
        self.assertEqual(fields['点赞数'], 7)

    def test_update_only_counts_and_time(self):
        fields = feishu_content.update_fields(self.data())
        self.assertEqual(set(fields), {'点赞数', '收藏数', '评论数', '分享数', '采集时间'})
        self.assertNotIn('视频标题', fields)

    def test_mismatches_handles_feishu_shapes(self):
        expected = feishu_content.record_fields(self.data(), 'file-token')
        actual = {
            '视频标题': '标题', '视频ID': '123456', '视频封面': [{'file_token': 'file-token'}],
            '作者昵称': '作者', '作者主页': {'link': 'https://www.douyin.com/user/author'},
            '发布时间': str(int(datetime.fromisoformat('2026-01-02T03:04:05+08:00').timestamp() * 1000)),
            '视频时长': '123', '点赞数': '7', '收藏数': '6', '评论数': '5', '分享数': '4',
            '视频链接': {'link': 'https://www.douyin.com/video/123456'},
            '作品描述': '作品描述', '视频原文': '第一段。\n\n第二段。',
            '采集时间': expected['采集时间'],
        }
        self.assertEqual(feishu_content.mismatches(actual, expected), [])
        actual['点赞数'] = '8'
        self.assertEqual(feishu_content.mismatches(actual, expected), ['点赞数'])


class EngineState(unittest.TestCase):
    def test_start_stats_and_manual_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = InertEngine(tmp)
            try:
                task_id = engine.start_task(URL, '5', cleanup=True)
                with self.assertRaises(RuntimeError):
                    engine.start_task(URL, '5')
                with engine._connect() as db:
                    db.execute('UPDATE tasks SET selected_total=4,status=? WHERE id=?', ('completed', task_id))
                insert_video(engine, task_id, '111111', 0, status='success', action='create', message='ok')
                insert_video(engine, task_id, '222222', 1, status='success', action='update', message='ok')
                insert_video(engine, task_id, '333333', 2, status='failed', attempts=4, message='失败原因')
                insert_video(engine, task_id, '444444', 3)
                stats = engine.task_stats(task_id)
                self.assertEqual(stats, {
                    'total': 4, 'completed': 3, 'success': 2, 'failed': 1,
                    'feishu_created': 1, 'feishu_updated': 1, 'pending': 1, 'running': 0,
                })
                failed = engine.videos_page(task_id, 0, 10)[0][2]
                self.assertTrue(engine.retry_video(failed['id']))
                done = engine.videos_page(task_id, 0, 10)[0][2]
                self.assertEqual((done['status'], done['attempts']), ('pending', 0))
                self.assertEqual(engine._task(task_id)['status'], 'paused')
                self.assertTrue(engine._task(task_id)['cleanup'])
            finally:
                engine.close()

    def test_restart_recovers_running_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = InertEngine(tmp)
            try:
                task_id = first.start_task(URL, '5')
                with first._connect() as db:
                    db.execute('UPDATE tasks SET status=? WHERE id=?', ('running', task_id))
                insert_video(first, task_id, '555555', 0, status='running')
            finally:
                first.close()
            second = InertEngine(tmp)
            try:
                self.assertEqual(second._task(task_id)['status'], 'paused')
                rows, _ = second.videos_page(task_id, 0, 10)
                self.assertEqual(rows[0]['status'], 'pending')
            finally:
                second.close()


if __name__ == '__main__':
    unittest.main()
