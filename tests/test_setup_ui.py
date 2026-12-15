"""Offline, temporary-directory-only smoke tests for the release settings."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
import app
import setup_support as support
import setup_ui


class SetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / '隔离数据'
        self.root.mkdir()
        self.enterContext(patch.multiple(app, DATA=self.root / 'data', HOME_DIR=self.root, LOCAL=self.root / 'settings.json'))
        self.python = self.root / 'python.exe'
        self.python.touch()
        self.model = self.root / 'models'
        self.model.mkdir()
        for filename in ('config.yaml', 'model.pt'):
            (self.model / filename).touch()
        self.paths = {key: str(self.model) for key in support.MODELS}
        self.paths['python'] = str(self.python)
        self.cfg = {'asr': self.paths, 'mcp': {'credential_file': ''}, 'target': {}}
        self.base = 'https://demo.feishu.cn/base/Abcd?table=tbl123'

    def test_permissions_save_rotation_no_secret_in_config(self):
        secret = 'fake-only-secret'
        support.save_settings(self.cfg, 'cli_dummy', secret, self.base, self.paths)
        local = app.LOCAL.read_text(encoding='utf-8')
        self.assertNotIn(secret, local)
        config = app.config()
        file = Path(config['mcp']['credential_file'])
        self.assertEqual(json.loads(file.read_text(encoding='utf-8'))['app_secret'], secret)
        self.assertEqual(config['target']['table_id'], 'tbl123')
        support.save_settings(config, 'cli_dummy', '', self.base, self.paths)
        self.assertTrue(file.is_file())
        support.save_settings(config, 'cli_new', secret, self.base, self.paths)
        self.assertFalse(file.exists())
        with self.assertRaises(support.SetupError):
            support.save_settings(self.cfg, 'cli_dummy', secret, 'https://example.org/', self.paths)

    def test_failed_acl_never_writes(self):
        with patch.object(support, '_restrict', side_effect=support.SetupError('denied')):
            with self.assertRaises(support.SetupError):
                support.save_settings(self.cfg, 'cli_dummy', 'fake-only-secret', self.base, self.paths)
        self.assertFalse(app.LOCAL.exists())
        self.assertEqual(list(app.DATA.rglob('feishu.json')), [])

    def test_install_plan_uses_isolated_interpreter(self):
        progress = []
        with patch.object(support, 'find_python', return_value=self.python), patch.object(support, '_execute') as execute, \
                patch.object(support, 'verify_runtime') as verify, patch.object(support.shutil, 'disk_usage') as usage:
            usage.return_value.free = 10**11
            paths = support.install('', lambda n, m: progress.append(n))
            self.assertEqual(progress, list(range(1, 9)))
            self.assertEqual(execute.call_count, 6)
            self.assertIn('venv', execute.call_args_list[0].args[0])
            self.assertTrue(all(str(k.args[0][0]) == paths['python'] for k in execute.call_args_list[1:]))
            verify.assert_called_once_with(paths)
            self.assertFalse(app.LOCAL.exists())

    def test_dialog_and_async_install(self):
        with patch.object(support, 'load_settings', return_value=self.cfg), patch.object(support, 'install', return_value=self.paths):
            w = setup_ui.SettingsDialog()
            w.show()
            w.install()
            end = time.monotonic()+4
            while w.worker and time.monotonic()<end:
                QTest.qWait(20)
            self.assertIsNone(w.worker)
            self.assertEqual(w.values(), self.paths)
            self.assertTrue(w.confirm.isEnabled())
            self.assertFalse(app.LOCAL.exists())
            w.reject()
