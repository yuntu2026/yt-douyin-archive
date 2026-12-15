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


BINARY_SHA = '3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec'


def verified_binary(path):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == BINARY_SHA


def executable():
    folder = Path(os.environ['LOCALAPPDATA']) / 'YuntuDouyin' / 'bin'
    target = folder / 'ffmpeg-9.0.2.exe'
    if target.exists() or target.is_symlink():
        if not verified_binary(target):
            raise RuntimeError('本地 FFmpeg 与原始校验值不一致，已停止运行。请核查文件来源和安全软件记录。')
        return str(target)
    # Do not select a same-named executable from the working directory or PATH.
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
                if not verified_binary(binary):
                    raise RuntimeError('FFmpeg 文件校验未通过，已停止安装。')
                binary.replace(target)
                return str(target)
            except (OSError, zipfile.BadZipFile, KeyError):
                continue
    raise RuntimeError('首次获取 FFmpeg 失败，请检查网络后点击重试，或在本地设置中显式指定受信任的 FFmpeg 路径。')
