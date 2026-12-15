"""Resolve FFmpeg for packaged builds, keeping the upstream executable external."""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import urllib.request
import zipfile

WHEEL = 'packages/d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl'
SHA = 'c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7'


def executable():
    folder = Path(os.environ['LOCALAPPDATA']) / 'YuntuDouyin' / 'bin'
    target = folder / 'ffmpeg-9.0.2.exe'
    if target.is_file():
        return str(target)
    existing = shutil.which('ffmpeg.exe')
    if existing:
        return existing
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        wheel = Path(tmp) / 'media.whl'
        for host in ('https://pypi.tuna.tsinghua.edu.cn/', 'https://files.pythonhosted.org/'):
            try:
                with urllib.request.urlopen(host + WHEEL, timeout=40) as response, wheel.open('wb') as out:
                    shutil.copyfileobj(response, out)
                with wheel.open('rb') as inp:
                    if hashlib.file_digest(inp, 'sha256').hexdigest() != SHA:
                        continue
                with zipfile.ZipFile(wheel) as z, z.open('imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe') as src:
                    binary = Path(tmp) / 'ffmpeg.exe'
                    with binary.open('wb') as dest:
                        shutil.copyfileobj(src, dest)
                binary.replace(target)
                return str(target)
            except (OSError, zipfile.BadZipFile, KeyError):
                continue
    raise RuntimeError('首次获取 FFmpeg 失败，请检查网络后点击重试，或将 FFmpeg 加入系统 PATH。')
