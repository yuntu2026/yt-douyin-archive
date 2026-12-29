"""First-run persistence and optional Windows x64 CPU runtime bootstrap.

The packaged app itself never imports torch/modelscope. Only the dedicated
external interpreter imports those packages. No credential is passed to a CLI.
"""
import csv
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import wave

import app

MODELS = {
    'model': ('语音识别', 'iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch'),
    'vad': ('语音检测', 'iic/speech_fsmn_vad_zh-cn-16k-common-pytorch'),
    'punc': ('标点恢复', 'iic/punc_ct-transformer_cn-en-common-vocab471067-large'),
}
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PY_URL = 'https://www.python.org/downloads/release/python-31210/'


class SetupError(Exception):
    """Only user-facing, sanitized error messages belong in this type."""


def _env():
    env = dict(os.environ)
    for key in ('APP_ID', 'APP_SECRET', 'PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', 'PYTHONEXECUTABLE'):
        env.pop(key, None)
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    return env


def _restrict(directory):
    # Run before creating any credentials inside a brand new random directory.
    if os.name != 'nt':
        directory.chmod(0o700)
        return
    system = Path(os.environ['SystemRoot']) / 'System32'
    run = dict(stdin=subprocess.DEVNULL, capture_output=True, check=True,
               timeout=15, creationflags=NO_WINDOW, env=_env())
    try:
        info = subprocess.run([str(system / 'whoami.exe'), '/user', '/fo', 'csv', '/nh'], **run)
        sid = next(csv.reader(info.stdout.decode('ascii', errors='replace').splitlines()))[-1]
        if not re.fullmatch(r'S-1-\d+(?:-\d+)+', sid):
            raise ValueError
        subprocess.run([str(system / 'icacls.exe'), str(directory), '/inheritance:r',
                        '/grant:r', f'*{sid}:(OI)(CI)F'], **run)
    except (OSError, subprocess.SubprocessError, ValueError, StopIteration, IndexError):
        raise SetupError('未能设置仅当前用户可访问的目录权限，已停止保存。请使用本机 NTFS 用户目录。') from None


def store_credentials(app_id, secret):
    parent = app.DATA / 'private'
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or getattr(parent, 'is_junction', lambda: False)():
        raise SetupError('凭据目录不允许使用符号链接或目录联接。')
    directory = parent / uuid.uuid4().hex
    directory.mkdir(mode=0o700)
    dest = directory / 'feishu.json'
    try:
        _restrict(directory)
        with dest.open('x', encoding='utf-8') as out:
            json.dump({'app_id': app_id, 'app_secret': secret}, out, ensure_ascii=False)
        return dest
    except Exception:
        dest.unlink(missing_ok=True)
        directory.rmdir()
        raise


def own_credential(path):
    if not path:
        return None
    candidate = Path(os.path.expandvars(str(path))).expanduser()
    try:
        if (candidate.name != 'feishu.json' or not re.fullmatch('[0-9a-f]{32}', candidate.parent.name)
                or candidate.resolve().parent.parent != (app.DATA / 'private').resolve() or not candidate.is_file()):
            return None
        return candidate
    except OSError:
        return None


def load_settings():
    try:
        return app.config()
    except (ValueError, OSError, KeyError):
        # Permit repairing a moved installation whose inbox file no longer exists.
        defaults = json.loads((app.ROOT / 'config.example.json').read_text(encoding='utf-8-sig'))
        if app.LOCAL.is_file():
            try:
                overrides = json.loads(app.LOCAL.read_text(encoding='utf-8-sig'))
                for section, values in overrides.items():
                    if section in defaults and isinstance(values, dict):
                        defaults[section].update(values)
            except (ValueError, OSError, AttributeError):
                raise SetupError('原有设置文件无法读取。请先备份并修复配置文件，未覆盖旧配置。') from None
        return defaults


def asr_paths(asr):
    values = {}
    for key in ('python', *MODELS):
        raw = asr.get(key, '')
        if raw:
            candidate = Path(os.path.expandvars(raw)).expanduser()
            if not candidate.is_absolute():
                candidate = app.ROOT / candidate
            if candidate.is_file() if key == 'python' else candidate.is_dir():
                values[key] = str(candidate)
    return values


def validate_asr(asr):
    found = asr_paths(asr)
    if 'python' not in found:
        raise SetupError('请选择已安装 FunASR 的 python.exe，或点击一键安装。')
    for key, (title, _) in MODELS.items():
        if key not in found:
            raise SetupError(f'未找到{title}目录，请选择正确位置。')
        p = Path(found[key])
        if not (p / 'config.yaml').is_file() or not (p / 'model.pt').is_file():
            raise SetupError(f'{title}目录中缺少 config.yaml 或 model.pt。请选择包含权重的那一级目录。')
    return found


def save_settings(cfg, app_id, secret, base, asr):
    import feishu
    app_id, secret = app_id.strip(), secret.strip()
    try:
        target = app.parse_table_url(base.strip())
    except ValueError:
        raise SetupError('请从目标数据表复制 https://…feishu.cn/base/…?table=tbl… 链接，不是 /wiki/ 链接。') from None
    old = cfg.get('mcp', {})
    old_file = feishu.credential_path(old, app.ROOT)
    old_owned = own_credential(old_file)
    if secret:
        if not re.fullmatch(r'cli_[A-Za-z0-9]+', app_id) or len(secret) < 8 or any(c.isspace() for c in secret):
            raise SetupError('请检查飞书 App ID（cli_ 开头）和 App Secret，不能包含空格。')
    elif not (old_file and old_file.is_file()):
        raise SetupError('请填写本人的飞书应用 App ID 和 App Secret。')
    elif app_id:
        if not old_owned or json.loads(old_owned.read_text(encoding='utf-8')).get('app_id') != app_id:
            raise SetupError('更换应用时必须同时填写新的 App Secret。')
    validated = validate_asr(asr)
    changes = {'asr': validated, 'target': dict(target, source='link')}
    if secret:
        dest = store_credentials(app_id, secret)
        changes['mcp'] = {'credential_file': str(dest), 'command': '', 'args': [], 'env': {}, 'transport': 'stdio'}
    try:
        app.LOCAL.parent.mkdir(parents=True, exist_ok=True)
        app.save_local(changes)
    except Exception:
        if secret:
            dest.unlink(missing_ok=True)
            dest.parent.rmdir()
        raise
    if secret and old_owned:
        # Remove only an old app-owned credential, never an external inbox file.
        try:
            old_owned.unlink()
            old_owned.parent.rmdir()
        except OSError:
            pass


def _candidates(preferred):
    if preferred:
        yield Path(preferred).expanduser()
    if os.name == 'nt':
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r'Software\Python\PythonCore\3.12\InstallPath', 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    yield Path(winreg.QueryValueEx(key, '')[0]) / 'python.exe'
            except OSError:
                pass
        for root, suffix in [('LOCALAPPDATA', 'Programs/Python/Python312'), ('ProgramFiles', 'Python312')]:
            if os.environ.get(root):
                yield Path(os.environ[root]) / suffix / 'python.exe'
        launcher = shutil.which('py.exe')
        if launcher:
            try:
                exe = subprocess.check_output([launcher, '-3.12', '-I', '-X', 'utf8', '-c',
                                               'import sys;print(sys.executable)'], timeout=15,
                                              stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, env=_env())
                yield Path(exe.decode().strip())
            except (OSError, subprocess.SubprocessError, UnicodeError):
                pass
    if not getattr(sys, 'frozen', False):
        yield Path(sys.executable)
    for name in ('python3.12', 'python'):
        exe = shutil.which(name)
        if exe and 'windowsapps' not in exe.lower():
            yield Path(exe)


def find_python(preferred=''):
    for exe in _candidates(preferred):
        if not exe.is_file():
            continue
        try:
            check = subprocess.run([str(exe), '-I', '-B', '-c', 'import sys,venv,ensurepip,platform;'
                'sys.exit(not (sys.version_info[:2]==(3,12) and sys.maxsize>2**32 and platform.machine().lower() in ("amd64","x86_64")))'],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=15, creationflags=NO_WINDOW, env=_env())
            if check.returncode == 0:
                return exe
        except (OSError, subprocess.SubprocessError):
            continue
    raise SetupError('未找到 64 位 Python 3.12。点击下方「下载 Python」，安装 Windows 64-bit 版（含 pip）后重试。')


DOWNLOAD = '''from modelscope import snapshot_download
import sys
snapshot_download(model_id=sys.argv[1], revision="master", local_dir=sys.argv[2], max_workers=3,
                  allow_patterns=["*.pt", "*.yaml", "*.json", "*.dict", "*.mvn", "seg_dict", "jieba_usr_dict", "example/asr_example.wav"])
'''


def _execute(args, message, timeout=3600):
    try:
        proc = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env=_env(), timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise SetupError('本步骤超时。' + message) from None
    except OSError:
        raise SetupError('无法启动 Python。' + message) from None
    if proc.returncode:
        raise SetupError(f'{message}（进程退出码 {proc.returncode}）')


def verify_runtime(asr):
    asr = validate_asr(asr)
    sample = Path(asr['model']) / 'example' / 'asr_example.wav'
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        known = sample.is_file()
        if not known:
            sample = directory / 'silence.wav'
            with wave.open(str(sample), 'wb') as stream:
                stream.setparams((1, 2, 16000, 0, 'NONE', ''))
                stream.writeframes(b'\x00' * 64000)
        try:
            result = app.transcribe(sample, directory / 'test.json', dict(asr, timeout_seconds=300))
        except Exception:
            raise SetupError('模型加载或试转写失败。请确认环境含 FunASR、CPU 版 torch / torchaudio 及 3 个完整模型；Windows 需 VC++ x64 运行库。') from None
        if known and not (result.get('text') or '').strip():
            raise SetupError('示例语音识别结果为空，请检查模型完整性。')


def install(preferred, progress):
    progress(1, '检查 Python 3.12 和磁盘空间…')
    base = find_python(preferred)
    root = app.DATA / 'voice'
    root.mkdir(parents=True, exist_ok=True)
    env = root / 'cpu312'
    if shutil.disk_usage(root).free < 8 * 1024**3 and not env.exists():
        raise SetupError('首次安装请至少预留 8 GB 可用空间。')
    py = env / 'Scripts' / 'python.exe'
    if not py.is_file():
        progress(2, '建立独立 Python 环境…')
        _execute([base, '-I', '-m', 'venv', env], '创建环境失败，请确认官方 Python 已包含 pip 和 venv。', 180)
    pip = [py, '-m', 'pip', '--isolated', '--disable-pip-version-check', '--retries', '3', '--timeout', '90', 'install', '--no-input']
    progress(3, '安装 CPU 版 PyTorch 和 torchaudio…')
    _execute([*pip, '--index-url', 'https://pypi.org/simple',
              'https://download-r2.pytorch.org/whl/cpu/torch-2.11.0%2Bcpu-cp312-cp312-win_amd64.whl#sha256=1abeaa46fa7532ed35ed79146f4de5d7a9d4b30462c98052ea4ddfe781ea3eca',
              'https://download-r2.pytorch.org/whl/cpu/torchaudio-2.11.0%2Bcpu-cp312-cp312-win_amd64.whl#sha256=95d517bd1a0a28dacd1c37550ced95cab64f3a7a4ef9b8219b41049388a71163'],
             'CPU 依赖安装失败。请确认 Windows x64、Python 3.12 及 download.pytorch.org 网络访问。')
    progress(4, '安装 FunASR、ModelScope 和音频依赖…')
    _execute([*pip, '--index-url', 'https://pypi.org/simple', 'funasr==1.4.29', 'modelscope==1.40.3',
              'einops', 'soundfile', 'packaging', 'setuptools', 'torch==2.11.0+cpu', 'torchaudio==2.11.0+cpu'],
             'FunASR 安装失败，检查 pypi.org、files.pythonhosted.org 网络和剩余空间后重试。')
    paths = {'python': str(py)}
    for index, (key, (title, model)) in enumerate(MODELS.items(), 5):
        folder = root / 'models' / key
        progress(index, f'下载{title}模型…')
        _execute([py, '-B', '-c', DOWNLOAD, model, folder],
                 f'{title}模型下载失败，请检查 modelscope.cn 网络、磁盘空间后重试。', 5400)
        paths[key] = str(folder)
    progress(8, '在本机加载三个模型并试转写…')
    verify_runtime(paths)
    return paths
