"""Noninteractive command surface. One UTF-8 JSON document per invocation."""
import argparse
from contextlib import closing, contextmanager, redirect_stdout
import json
import logging
import sqlite3
import sys
import time

import app
import auto_pipeline as pipeline
import douyin_home
import feishu_content
import setup_support

VERSION = '1.1.0'


class Usage(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage('参数无效，请运行 yt-douyin --help 或对应子命令 --help。')


def parser():
    p = Parser(prog='yt-douyin', description='云途抖音入库工具 · 默认输出 UTF-8 JSON')
    p.add_argument('--version', action='version', version=VERSION)
    subs = p.add_subparsers(dest='command', required=True)
    subs.add_parser('doctor', help='离线检查本机配置，不联网')
    subs.add_parser('login', help='打开独立窗口由用户登录抖音，完成后关闭窗口')
    sub = subs.add_parser('local', help='将一个视频转写到本地，不写飞书')
    sub.add_argument('share')
    for name, help_text in [('plan', '离线解析输入，不采集'), ('run', '采集并写入飞书')]:
        sub = subs.add_parser(name, help=help_text)
        src = sub.add_mutually_exclusive_group(required=True)
        src.add_argument('--author', help='作者主页链接')
        src.add_argument('--videos', help='一个或多个视频链接，空格或换行分隔')
        sub.add_argument('--count', choices=['5', '10', 'all'], help='仅主页，默认 5')
        if name == 'run':
            sub.add_argument('--cleanup', action='store_true', help='仅在写入成功后清理源视频和音频')
    sub = subs.add_parser('status', help='只读查询，默认当前或最近任务')
    sub.add_argument('--task', type=int)
    sub.add_argument('--page', type=int, default=1)
    sub.add_argument('--limit', type=int, default=40)
    sub = subs.add_parser('retry', help='重试指定任务的失败项')
    sub.add_argument('--task', type=int, required=True)
    sub.add_argument('--row', type=int, help='仅重试此行 id')
    subs.add_parser('resume', help='继续中断的任务')
    for name in ('run', 'retry', 'resume'):
        subs.choices[name].add_argument('--write', action='store_true', required=True,
                                       help='明确允许写入配置的飞书表格')
    return p


class Reader(pipeline.AutoEngine):
    """Never initialize the worker, change task state or acquire the writer lock."""
    def __init__(self):
        self.db = app.DATA / 'auto' / 'auto.sqlite3'

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.db.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            yield db


def snapshot(engine, task, page=1, limit=40):
    if not task:
        return {'task': None}
    items, total = engine.videos_page(task['id'], page - 1, limit)
    # Raw upstream messages can include private URLs, paths or credentials.
    rows = [{k: row[k] for k in ('id', 'video_id', 'status', 'stage', 'action', 'attempts')}
            for row in items]
    result = {k: task[k] for k in ('id', 'status', 'quantity', 'updated_at')}
    if task['status'] == 'failed':
        result['failed_stage'] = 'processing' if task['list_fetched'] else 'list'
    return {'task': result, 'stats': engine.task_stats(task['id']), 'rows': rows,
            'page': page, 'has_more': page * limit < total}


def checks(cfg):
    yt = cfg['yt_dlp']
    checks = {}
    for key, check in (
        ('table', lambda: pipeline._content_target(cfg)),
        ('credentials', lambda: feishu_content.MediaUploader(cfg['mcp'], app.ROOT)),
        ('asr', lambda: setup_support.validate_asr(cfg['asr'])),
        ('author_session', lambda: (app.path(yt['cookie_file']).is_file() if yt.get('cookie_file')
                                    else yt.get('cookies_from_browser') or douyin_home.dedicated_browser())),
    ):
        try:
            checks[key] = bool(check())
        except (ValueError, KeyError, RuntimeError, OSError, setup_support.SetupError, douyin_home.DouyinListError):
            checks[key] = False
    return checks


def execute(args):
    cmd = args.command
    if cmd == 'status':
        if not 1 <= args.limit <= 200 or not 1 <= args.page <= 1000000:
            raise Usage('page 从 1 开始，limit 范围为 1 到 200。')
        engine = Reader()
        task = None
        if engine.db.is_file():
            task = engine.current_task() if args.task is None else engine._task(args.task)
        if not task and args.task is not None:
            raise Usage('未找到该任务。')
        return 0, snapshot(engine, task, args.page, args.limit)
    if cmd == 'login':
        douyin_home.login_douyin()
        return 0, {'login': True}
    if cmd in ('plan', 'run'):
        if args.author is not None:
            text, quantity = pipeline.author_url(args.author), args.count or '5'
            plan = {'source': 'author', 'count': quantity}
        else:
            if args.count:
                raise Usage('--count 仅适用于作者主页。')
            links = pipeline.video_links(args.videos)
            text, quantity = '\n'.join(links), 'links'
            plan = {'source': 'videos', 'count': len(links)}
        if cmd == 'plan':
            return 0, {'plan': plan, 'write': False}
    cfg = app.config()
    check = checks(cfg)
    if cmd == 'doctor':
        return 0, {'checks': check, 'ready': all(check.values()), 'offline': True}
    if cmd == 'local':
        if len(pipeline.video_links(args.share)) != 1:
            raise Usage('local 每次接收一个视频链接。')
        if not check['asr']:
            return 3, {'error': 'configuration', 'missing': ['asr']}
        result, _ = app.process_video(args.share, cfg, status=lambda _: None, local=True)
        return 0, {'video_id': result['video_id'], 'status': result['transcription_status'],
                   'result': str(app.DATA / 'videos' / result['video_id'] / 'result.json')}
    required = ['table', 'credentials', 'asr']
    if cmd == 'run' and quantity != 'links':
        required.append('author_session')
    missing = [k for k in required if not check[k]]
    if missing:
        return 3, {'error': 'configuration', 'missing': missing}
    try:
        engine = pipeline.AutoEngine(autostart=False)
    except RuntimeError:
        return 4, {'error': 'busy', 'hint': '请关闭桌面端或等待另一个 CLI 进程退出。'}
    try:
        task = engine.current_task()
        active = task and task['status'] in pipeline.ACTIVE_TASK
        if cmd == 'resume':
            if not active:
                raise Usage('没有可继续的任务。')
            task_id = task['id']
        elif active:
            return 4, {'error': 'unfinished', 'task_id': task['id']}
        elif cmd == 'retry':
            task_id = args.task
            if not engine.retry_failed(task_id, args.row):
                raise Usage('未找到可重试的失败行。')
        else:
            task_id = engine.start_task(text, quantity, cleanup=args.cleanup)
        engine.start_worker()
        while True:
            task = engine._task(task_id)
            if task['status'] in pipeline.FINAL_TASK:
                return (0 if task['status'] == 'completed' else 5), snapshot(engine, task)
            time.sleep(.3)
    finally:
        engine.close()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    try:
        args = parser().parse_args(argv)
        with redirect_stdout(sys.stderr):
            code, result = execute(args)
    except (Usage, ValueError) as exc:
        msg = str(exc) if isinstance(exc, Usage) or str(exc).startswith('请粘贴') else '输入或配置格式有误。'
        code, result = 2, {'error': 'invalid_input', 'hint': msg}
    except KeyboardInterrupt:
        code, result = 130, {'error': 'interrupted'}
    except Exception as exc:
        code, result = 5, {'error': 'operation_failed', 'type': type(exc).__name__}
    print(json.dumps({'ok': code == 0, 'version': VERSION, **result}, ensure_ascii=False))
    return code


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    raise SystemExit(main())
