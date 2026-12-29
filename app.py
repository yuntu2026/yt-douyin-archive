"""One-link desktop window and command line for Douyin imports."""
import argparse
import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import wave
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import bitable
import collector
import feishu

ROOT = Path(__file__).resolve().parent
FROZEN = getattr(sys, 'frozen', False)
HOME_DIR = Path(os.environ['LOCALAPPDATA']) / 'YuntuDouyin' if FROZEN else ROOT
HOME_DIR.mkdir(parents=True, exist_ok=True)
LOCAL = HOME_DIR / 'config.local.json'
DATA = HOME_DIR / 'data'


def config():
    cfg = json.loads((ROOT / 'config.example.json').read_text(encoding='utf-8'))
    if LOCAL.is_file():
        for section, values in json.loads(LOCAL.read_text(encoding='utf-8-sig')).items():
            cfg[section].update(values)
    if (ROOT / 'node.exe').is_file():
        cfg['mcp']['node'] = str(ROOT / 'node.exe')
    if cfg['target'].get('source') == 'existing-inbox':
        cfg['target'] = feishu.existing_inbox(cfg['mcp'], ROOT)
    return cfg


def path(value):
    expanded = Path(os.path.expandvars(value)).expanduser()
    return ROOT / expanded


def asr_parts(cfg):
    paths = [path(cfg[key]) for key in ('python', 'model', 'vad', 'punc')]
    if not paths[0].is_file() or not all(x.is_dir() for x in paths[1:]):
        raise ValueError('未找到本机 FunASR Python 或模型。请检查配置中的 asr 路径。')
    return paths


def asr_audio(audio, folder, cfg):
    if not audio.is_file():
        raise FileNotFoundError(audio)
    try:
        with wave.open(str(audio), 'rb') as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) == (1, 2, 16000, 'NONE'):
                return audio
    except (wave.Error, EOFError):
        pass
    converted = folder / 'funasr-input.wav'
    ffmpeg = cfg.get('ffmpeg')
    collector.to_wav(audio, converted, {'ffmpeg': str(path(ffmpeg))} if ffmpeg else {})
    return converted


def transcribe(audio, output, cfg):
    py, model, vad, punc = asr_parts(cfg)
    audio = asr_audio(audio, output.parent, cfg)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    cmd = [str(py), '-B', str(ROOT / 'funasr_worker.py'), '--audio', str(audio), '--output', str(output),
           '--model', str(model), '--vad', str(vad), '--punc', str(punc), '--ncpu', str(cfg.get('ncpu', 4))]
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=cfg.get('timeout_seconds', 1800),
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if proc.returncode or not output.is_file():
        if cfg.get('debug_asr'):
            print(proc.stderr.decode('utf-8', errors='replace')[-3000:], file=sys.stderr)
        raise RuntimeError('本机 FunASR 转写失败；请检查环境和模型。可用 `asr --debug` 验证。')
    return json.loads(output.read_text(encoding='utf-8'))


def collect_media(share, folder, cfg, status, *, anonymous=False):
    status('用 yt-dlp 采集视频信息和音频…')
    yt = dict(cfg['yt_dlp'])
    if anonymous:
        yt.update(cookie_file='', cookies_from_browser='')
    for key in ('cookie_file', 'ffmpeg'):
        if yt.get(key):
            yt[key] = str(path(yt[key]))
    audio, metadata = collector.collect(share['video_id'], share['url'], folder, yt)
    return audio, dict(metadata, **share)


def save_json(folder, destination, data):
    pending = folder / destination.name
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    pending.replace(destination)


def collect_only(text, cfg, status=print, *, anonymous=False):
    status('解析抖音分享链接…')
    share = collector.resolve_share(text)
    saved = DATA / 'videos' / share['video_id']
    saved.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=saved, prefix='collect-') as tmp:
        folder = Path(tmp)
        audio, metadata = collect_media(share, folder, cfg, status, anonymous=anonymous)
        audio.replace(saved / 'audio.wav')
        save_json(folder, saved / 'collection.json', metadata)
    return f"采集完成：data/videos/{share['video_id']}/collection.json 和 audio.wav（未转写、未写飞书）"


def asr_config(cfg):
    return dict(cfg['asr'], ffmpeg=cfg['yt_dlp'].get('ffmpeg'))


def video_transcript(raw):
    # Preserve FunASR's full-session text, not a reconstruction from a subset of timed segments.
    text = (raw.get('text') or '').strip()
    if not any(char.isalnum() for char in text):
        return {'视频原文': '', 'transcript': '', 'transcription_status': 'no_speech', 'sentences': []}
    return {'视频原文': text, 'transcript': text, 'transcription_status': 'completed',
            'sentences': raw.get('sentences') or []}


def save_transcript(folder, saved, metadata, raw):
    fields = video_transcript(raw)
    result = dict(metadata, **fields)
    pending = folder / '视频原文.txt'
    text = fields['视频原文']
    pending.write_text(text + '\n' if text else '', encoding='utf-8')
    pending.replace(saved / pending.name)
    save_json(folder, saved / 'result.json', result)
    return result


def transcribe_video(video_id, cfg, status=print):
    if not re.fullmatch(r'[0-9]{5,30}', video_id):
        raise ValueError('无效的抖音视频 ID。')
    saved = DATA / 'videos' / video_id
    collection = saved / 'collection.json'
    audio = saved / 'audio.wav'
    if not collection.is_file() or not audio.is_file():
        raise ValueError('未找到该视频已保存的采集信息或音频。请先执行 collect。')
    metadata = json.loads(collection.read_text(encoding='utf-8'))
    if metadata.get('video_id') != video_id:
        raise ValueError('本地采集记录的视频 ID 不匹配。')
    return get_cache(metadata, cfg, status, force=True)


def get_cache(share, cfg, status, *, force=False, on_stage=lambda _: None):
    saved = DATA / 'videos' / share['video_id']
    content = saved / 'result.json'
    if content.is_file() and not force:
        status('复用已保存的本地采集与转写结果…')
        cached = json.loads(content.read_text(encoding='utf-8'))
        cached.setdefault('share_count', cached.get('repost_count'))
        for field in ('save_count', 'view_count'):
            cached.setdefault(field, None)
        if '视频原文' not in cached or not (saved / '视频原文.txt').is_file():
            with tempfile.TemporaryDirectory(dir=saved, prefix='transcript-') as tmp:
                return save_transcript(Path(tmp), saved, cached,
                                       {'text': cached.get('transcript'), 'sentences': cached.get('sentences')})
        return cached
    saved.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=saved, prefix='work-') as tmp:
        folder = Path(tmp)
        collection, saved_audio = saved / 'collection.json', saved / 'audio.wav'
        if collection.is_file() and saved_audio.is_file():
            status('复用已保存的采集信息与音频…')
            metadata = json.loads(collection.read_text(encoding='utf-8'))
            audio = saved_audio
        else:
            audio, metadata = collect_media(share, folder, cfg, status)
            if cfg['yt_dlp'].get('keep_audio', True):
                audio.replace(saved_audio)
                audio = saved_audio
                save_json(folder, collection, metadata)
        on_stage('transcribe')
        status('本机 FunASR 转写中（首次加载模型约几十秒）…')
        raw = transcribe(audio, folder / 'asr.json', asr_config(cfg))
        return save_transcript(folder, saved, metadata, raw)


def ledger():
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA / 'imports.sqlite3', timeout=15)
    conn.execute('CREATE TABLE IF NOT EXISTS writes (target TEXT, video TEXT, state TEXT, record TEXT, PRIMARY KEY(target,video))')
    return conn


def target_key(target):
    return f"{target['app_token']}:{target['table_id']}"


def register_result(data, cfg, status):
    target = cfg['target']
    feishu.arguments(cfg['mcp'], target, feishu.fields_for(data, target))
    key, video = target_key(target), data['video_id']
    with closing(ledger()) as db:
        def existing():
            return db.execute('SELECT state, record FROM writes WHERE target=? AND video=?', (key, video)).fetchone()

        def begin():
            with db:
                result = db.execute("INSERT OR IGNORE INTO writes VALUES (?,?,'uncertain',NULL)", (key, video))
                if result.rowcount == 0:
                    raise AlreadyRegistered(existing())

        row = existing()
        if row:
            return interpret(row)
        status('通过飞书 MCP 写入多维表格…')
        try:
            record = asyncio.run(feishu.create(cfg['mcp'], target, data, ROOT, begin))
        except Exception as exc:
            # anyio transports may wrap errors from their context in exception groups.
            errors = leaves(exc)
            race = next((e for e in errors if isinstance(e, AlreadyRegistered)), None)
            if race:
                return interpret(race.args[0])
            rejected = next((e for e in errors if isinstance(e, feishu.FeishuRejected)), None)
            if rejected:
                with db:
                    db.execute("DELETE FROM writes WHERE target=? AND video=? AND state='uncertain'", (key, video))
                raise rejected from None
            if existing():
                raise RuntimeError('未能确认飞书写入结果。请先在目标表按视频 ID 核对，再决定是否重试。') from None
            value_error = next((e for e in errors if isinstance(e, (RuntimeError, ValueError))), None)
            if value_error and str(value_error).startswith(('未配置', '飞书 MCP 未提供', '不支持')):
                raise value_error from None
            raise RuntimeError('无法连接飞书 MCP，尚未发送写入请求；本地转写已保留。请运行 check。') from None
        with db:
            db.execute("UPDATE writes SET state='done', record=? WHERE target=? AND video=?", (record, key, video))
        return record, False


class AlreadyRegistered(Exception):
    pass


def interpret(row):
    if row and row[0] == 'done':
        return row[1], True
    raise RuntimeError('该视频已有一次结果未确认的入库请求。请先到飞书按视频 ID 核对，避免重复。')


def leaves(exception):
    if isinstance(exception, BaseExceptionGroup):
        return [leaf for child in exception.exceptions for leaf in leaves(child)]
    return [exception]


def save_to_bitable(data, cfg, status=print):
    try:
        return asyncio.run(bitable.upsert(cfg['mcp'], cfg['target'], data, ROOT, status))
    except Exception as exc:
        useful = next((e for e in leaves(exc) if isinstance(e, (RuntimeError, ValueError))), None)
        if useful:
            raise useful from None
        raise RuntimeError('无法完成飞书 MCP 写入或回读。本地采集和转写结果仍保留。') from None


def sync_video(video_id, cfg, status=print):
    if not re.fullmatch(r'[0-9]{5,30}', video_id):
        raise ValueError('无效的抖音视频 ID。')
    folder = DATA / 'videos' / video_id
    result_path = folder / 'result.json'
    if not result_path.is_file():
        raise ValueError('本地没有此视频的转写记录。请先执行 transcribe 或 import。')
    data = json.loads(result_path.read_text(encoding='utf-8'))
    if data.get('video_id') != video_id:
        raise ValueError('本地转写记录的视频 ID 不匹配。')
    receipt = save_to_bitable(data, cfg, status)
    with tempfile.TemporaryDirectory(dir=folder, prefix='sync-') as tmp:
        save_json(Path(tmp), folder / 'feishu-write.json', receipt)
    return receipt


def process_video(text, cfg, status=print, *, local=False, on_stage=lambda _: None):
    on_stage('collect')
    status('解析抖音分享链接…')
    share = collector.resolve_share(text)
    video = share['video_id']
    result = get_cache(share, cfg, status, on_stage=on_stage)
    if local:
        return result, None
    on_stage('write')
    status('正在连接飞书并检查表结构…')
    return result, sync_video(video, cfg, status)


def run(text, cfg, status=print, local=False):
    result, receipt = process_video(text, cfg, status, local=local)
    if receipt is None:
        state = '未识别到语音' if result['transcription_status'] == 'no_speech' else '已完成转写'
        return f"{state}，已保存到本地：data/videos/{result['video_id']}/result.json"
    verb = '已更新飞书原记录' if receipt['action'] == 'updated' else '已新增飞书记录'
    return f"{verb}并回读核对 · {result['title']} · {receipt['record_id']}"


def parse_table_url(link):
    parts = urlsplit(link.strip())
    table = parse_qs(parts.query).get('table', [''])[0]
    base = re.fullmatch(r'/base/([a-zA-Z0-9]+)/?', parts.path)
    host = parts.hostname or ''
    if parts.scheme != 'https' or not (host == 'feishu.cn' or host.endswith('.feishu.cn')):
        raise ValueError('请填写飞书多维表格的 https://…feishu.cn/base/…?table=tbl… 链接。')
    if not base or not re.fullmatch(r'tbl[a-zA-Z0-9]+', table):
        raise ValueError('需要包含 table 参数的 /base/ 多维表格链接。知识库 /wiki/ 链接请手动配置 app_token 和 table_id。')
    return {'app_token': base[1], 'table_id': table}


def save_local(values):
    existing = json.loads(LOCAL.read_text(encoding='utf-8-sig')) if LOCAL.exists() else {}
    for key, delta in values.items():
        existing.setdefault(key, {}).update(delta)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=HOME_DIR, suffix='.tmp', delete=False) as fp:
        json.dump(existing, fp, ensure_ascii=False, indent=2)
    Path(fp.name).replace(LOCAL)


def gui():
    import auto_ui
    auto_ui.launch()


def error_message(exc):
    if isinstance(exc, subprocess.TimeoutExpired):
        return '本机处理超时；请检查音频长度和模型环境。'
    if isinstance(exc, FileNotFoundError):
        return '配置引用的本机文件不存在；请检查 Cookies、FFmpeg 或模型路径。'
    if isinstance(exc, (RuntimeError, ValueError)):
        return str(exc)
    return f'{type(exc).__name__}；请检查本机配置与网络。'


def cli():
    if sys.argv[1:] == ['--legacy']:
        import dashboard
        dashboard.launch()
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='cmd')
    imp = subs.add_parser('import', help='采集、转写并入库')
    imp.add_argument('share')
    imp.add_argument('--local-only', action='store_true')
    capture = subs.add_parser('collect', help='仅采集视频信息和音频，不转写、不写入')
    capture.add_argument('share')
    capture.add_argument('--anonymous', action='store_true', help='忽略本地 Cookies 文件和浏览器登录态')
    asr = subs.add_parser('asr', help='用指定音频验证本机转写')
    asr.add_argument('audio', type=Path)
    asr.add_argument('--debug', action='store_true')
    stored = subs.add_parser('transcribe', help='转写已采集的视频音频，不重新下载、不写飞书')
    stored.add_argument('video_id')
    sync = subs.add_parser('sync', help='通过飞书 MCP 新增或更新已转写的视频，再回读核对')
    sync.add_argument('video_id')
    subs.add_parser('check', help='检查采集依赖、FunASR 路径和飞书 MCP 工具（不写入）')
    target = subs.add_parser('set-table')
    target.add_argument('url', nargs='?')
    target.add_argument('--existing-inbox', action='store_true')
    fields = subs.add_parser('check-fields', help='通过飞书 MCP 只读检查字段名')
    fields.add_argument('--existing-inbox', action='store_true')
    recovery = subs.add_parser('reconcile', help='手动核实飞书记录后修复未确认状态')
    recovery.add_argument('video_id')
    choice = recovery.add_mutually_exclusive_group(required=True)
    choice.add_argument('--record-id')
    choice.add_argument('--confirmed-missing', action='store_true')
    args = parser.parse_args()
    try:
        if not args.cmd:
            gui()
        elif args.cmd == 'import':
            print(run(args.share, config(), local=args.local_only))
        elif args.cmd == 'collect':
            print(collect_only(args.share, config(), anonymous=args.anonymous))
        elif args.cmd == 'asr':
            with tempfile.TemporaryDirectory() as folder:
                cfg = dict(asr_config(config()), debug_asr=args.debug)
                print(json.dumps(transcribe(args.audio.resolve(), Path(folder) / 'asr.json', cfg), ensure_ascii=False))
        elif args.cmd == 'transcribe':
            result = transcribe_video(args.video_id, config())
            state = '未识别到语音' if result['transcription_status'] == 'no_speech' else '已完成转写'
            print(f'{state}：data/videos/{args.video_id}/视频原文.txt 和 result.json（未写飞书）')
        elif args.cmd == 'sync':
            receipt = sync_video(args.video_id, config(), lambda msg: print(msg, file=sys.stderr))
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
        elif args.cmd == 'set-table':
            if args.existing_inbox == bool(args.url):
                raise ValueError('请提供目标表格链接，或用 --existing-inbox 明确选择现有收件箱。')
            if args.existing_inbox:
                feishu.existing_inbox(config()['mcp'], ROOT)
                target = {'source': 'existing-inbox'}
            else:
                target = dict(parse_table_url(args.url), source='link')
            save_local({'target': target})
            print('已保存目标表格。')
        elif args.cmd == 'check-fields':
            cfg = config()
            target = feishu.existing_inbox(cfg['mcp'], ROOT) if args.existing_inbox else cfg['target']
            feishu.arguments(cfg['mcp'], target, {})
            try:
                found = asyncio.run(feishu.inspect_fields(cfg['mcp'], target, ROOT))
            except Exception as exc:
                expected = next((e for e in leaves(exc) if isinstance(e, ValueError)), None)
                raise RuntimeError(str(expected) if expected else '飞书 MCP 字段读取失败。') from None
            print('飞书 MCP 已只读取得字段：', '、'.join(f'{name}（{code}）' for name, code in found.items()))
            missing = set(filter(None, target['fields'].values())) - found.keys()
            if missing:
                raise ValueError('目标表缺列：' + '、'.join(sorted(missing)))
        elif args.cmd == 'reconcile':
            with closing(ledger()) as db, db:
                selection = (target_key(config()['target']), args.video_id)
                if args.record_id:
                    count = db.execute("UPDATE writes SET state='done', record=? WHERE target=? AND video=? AND state='uncertain'",
                                       (args.record_id, *selection)).rowcount
                else:
                    count = db.execute("DELETE FROM writes WHERE target=? AND video=? AND state='uncertain'", selection).rowcount
                print('已更新。' if count else '没有匹配的未确认请求。')
        else:
            cfg = config()
            from yt_dlp.version import __version__
            print('yt-dlp:', __version__)
            ffmpeg = str(path(cfg['yt_dlp']['ffmpeg'])) if cfg['yt_dlp'].get('ffmpeg') else collector.ffmpeg_exe()
            proc = subprocess.run([ffmpeg, '-version'], capture_output=True, text=True, check=True, timeout=15)
            print(proc.stdout.splitlines()[0])
            print('FunASR 本机 Python 和三个模型路径存在：', asr_parts(cfg['asr'])[0])
            print('目标飞书数据表：', '已设置' if all(cfg['target'][key] for key in ('app_token', 'table_id')) else '未设置')
            try:
                name, keys = asyncio.run(feishu.check(cfg['mcp'], ROOT))
            except Exception as exc:
                simple = next((e for e in leaves(exc) if isinstance(e, ValueError) or str(e).startswith('飞书 MCP 未提供')), None)
                raise RuntimeError(str(simple) if simple else '飞书 MCP 无法完成握手或 tools/list，请检查启动命令和认证。') from None
            print(f'飞书 MCP 可用（未写入）：{name}，入参 {", ".join(keys)}')
    except Exception as exc:
        print(error_message(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    raise SystemExit(cli())
