import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runtime_media


class VerifiedMedia(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.base)))
        self.cache = self.base / 'YuntuDouyin' / 'bin' / 'ffmpeg-9.0.2.exe'
        self.cache.parent.mkdir(parents=True)

    def test_cache_tampering_stops_before_use(self):
        self.cache.write_bytes(b'tampered')
        with patch.object(runtime_media.urllib.request, 'urlopen') as network:
            with self.assertRaisesRegex(RuntimeError, '校验值不一致'):
                runtime_media.executable()
            network.assert_not_called()

    def test_cache_verified_on_every_use(self):
        self.cache.write_bytes(b'fixture')
        with patch.object(runtime_media, 'BINARY_SHA',hashlib.sha256(b'fixture').hexdigest()):
            self.assertEqual(runtime_media.executable(), str(self.cache))
            self.cache.write_bytes(b'changed')
            with self.assertRaises(RuntimeError):
                runtime_media.executable()

    def test_unknown_path_binary_is_not_selected(self):
        with patch.object(runtime_media.shutil, 'which', return_value='untrusted.exe') as lookup, \
                patch.object(runtime_media.urllib.request,'urlopen',side_effect=OSError('offline')):
            with self.assertRaisesRegex(RuntimeError, '首次获取'):
                runtime_media.executable()
            lookup.assert_not_called()
