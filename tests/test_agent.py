"""Test desktop and CLI without a browser, personal config or remote services."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
import agent_cli
import app
import auto_pipeline as pipeline
import auto_ui
import setup_ui
from test_auto_pipeline import insert_task, insert_video

LINK = 'https://www.douyin.com/video/123456'
READY = dict(credentials=True, asr=True, table=True, author_session=True)


class AgentTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(app, HOME_DIR=root, LOCAL=root / 'cfg.json', DATA=root / 'data'))

    def cli(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = agent_cli.main(args)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['ok'], code == 0)
        return code, data

    def test_read_does_not_open_queue_or_change_running_task(self):
        self.assertIsNone(self.cli('status')[1]['task'])
        self.assertFalse(app.DATA.exists())
        engine = pipeline.AutoEngine(autostart=False)
        self.addCleanup(engine.close)
        t = insert_task(engine, status='running', selected_total=2, message='do-not-log')
        for i in (1, 2):
            insert_video(engine, t, str(123456+i), i, status='running', message='do-not-log')
        code, result = self.cli('status', '--page', '1', '--limit', '1')
        self.assertEqual(code, 0)
        self.assertTrue(result['has_more'])
        self.assertNotIn('do-not-log', str(result))
        self.assertEqual(engine._task(t)['status'], 'running')
        with patch.object(agent_cli, 'checks', return_value=READY):
            self.assertEqual(self.cli('run', '--videos', LINK, '--write')[0], 4)

    def test_invalid_and_plan(self):
        invalid = [('run','--videos', LINK), ('plan','--author', LINK), ('status','--limit','0'),
                   ('plan','--videos','https://www.douyin.com.example.test/video/123456'),
                   ('resume',), ('retry','--task','1')]
        for args in invalid:
            self.assertEqual(self.cli(*args)[0], 2)
        code, obj = self.cli('plan','--videos',LINK + ' ' + LINK + '?x=1')
        self.assertEqual((code, obj['plan']['count'], obj['write']), (0, 1, False))
        self.assertFalse(app.DATA.exists())
        self.assertEqual(self.cli('doctor')[1]['ready'], False)
        self.assertEqual(self.cli('run','--videos',LINK,'--write')[0], 3)

    def test_run_retry_resume(self):
        async def finish(engine, tid):
            row, = engine._pending(tid)
            self.assertEqual(row['video_id'], '123456')
            engine._update_video(row['id'], status=outcome, action='create')
            engine._update_task(tid, status='completed' if outcome == 'success' else 'completed_with_errors')
        with patch.object(agent_cli, 'checks', return_value=READY), patch.object(pipeline.AutoEngine, '_process_task', finish):
            outcome = 'failed'
            code, result = self.cli('run', '--videos', LINK, '--write')
            self.assertEqual((code, result['stats']['failed']), (5, 1))
            outcome = 'success'
            code, result = self.cli('retry', '--task','1','--row','1','--write')
            self.assertEqual((code, result['stats']['success']), (0, 1))
            self.assertEqual(self.cli('retry','--task','1','--write')[0], 2)
            engine = pipeline.AutoEngine(autostart=False)
            engine.start_task(LINK, 'links')
            engine.close()
            self.assertEqual(self.cli('run', '--videos', LINK, '--write')[0], 4)
            self.assertEqual(self.cli('resume', '--write')[0], 0)

    def test_window(self):
        gui = QApplication.instance() or QApplication([])
        if os.name == 'nt' and gui.platformName() == 'offscreen':
            from PySide6.QtGui import QFontDatabase
            for font in ['msyh.ttc', 'msyhbd.ttc']:
                QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts' / font))
        gui.setStyle('Fusion')
        gui.setStyleSheet(auto_ui.STYLE)
        engine = pipeline.AutoEngine(autostart=False)
        board = auto_ui.AutoBoard(engine)
        board.resize(1060, 700)
        board.show()
        gui.processEvents()
        board.start()
        self.assertTrue(board.hint.isVisible())
        board.tabs.button(1).click()
        board.input.setText(LINK)
        board.tabs.button(0).click()
        self.assertFalse(board.input.text())
        board.tabs.button(1).click()
        self.assertEqual(board.input.text(), LINK)
        board.tabs.button(0).click()
        self.assertTrue(board.options.isVisible())
        export = os.getenv('YT_QA_SCREENSHOTS')
        if export:
            board.grab().save(str(Path(export)/'empty.png'))
            with patch.object(setup_ui.support, 'asr_paths', return_value={}):
                dialog = setup_ui.SettingsDialog(board)
            dialog.show()
            gui.processEvents()
            dialog.grab().save(str(Path(export)/'settings.png'))
            dialog.reject()
        task = insert_task(engine, status='completed_with_errors', selected_total=5)
        for i, text in enumerate(('如何给一段采访整理逐字稿', '用自然光拍一组桌面静物', '剪辑时怎样保留说话的节奏',
                                  '三种收音方式的实拍对比', '给旅行素材建立检索目录')):
            fail = i == 2
            insert_video(engine, task, str(100000+i), i, title=text, author='云途创作笔记',
                         status='failed' if fail else 'success', action='update' if i==1 else 'create',
                         message='音频下载中断，请重试' if fail else '已更新互动数据' if i==1 else '已新增飞书记录')
        board.refresh()
        gui.processEvents()
        self.assertEqual(board.table.rowCount(), 5)
        self.assertTrue(board.retry_all.isVisible())
        for width, height in [(1060, 700), (800, 540)]:
            board.resize(width, height)
            gui.processEvents()
            if export:
                board.grab().save(str(Path(export)/f'board-{width}.png'))
            self.assertGreater(board.table.columnWidth(0), 150)
        board.close()
