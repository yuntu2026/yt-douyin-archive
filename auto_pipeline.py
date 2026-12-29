"""Persistent author-homepage batch collector.

The user supplies one Douyin author homepage and a quantity (5, 10, all).
Every selected video is checked against the Feishu content table by 视频ID:
new videos run detail -> cover -> audio -> local FunASR -> Feishu create;
existing videos only refresh their operational numbers. Progress and retries
are kept in SQLite so closing the app does not lose the task.
"""

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
import wave
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import app
import collector
import douyin_home
import feishu
import feishu_content
import video_details
import video_transcript
from asr_live import AsrLiveWorker


LOG = logging.getLogger(__name__)
MAX_RETRIES = 3
ACTIVE_TASK = ('preparing', 'running', 'paused')
FINAL_TASK = ('completed', 'completed_with_errors', 'failed')
AUTHOR_PATH = re.compile(r'/user/[A-Za-z0-9_-]+/?')
VIDEO_ID = re.compile(r'[0-9]{5,30}')


def _now():
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def _short(value, limit=420):
    text = str(value).replace('\n', ' ').strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _message(exc):
    if isinstance(exc, BaseExceptionGroup):
        return '；'.join(_message(item) for item in exc.exceptions)
    return _short(f'{type(exc).__name__}: {exc}' if not str(exc) else str(exc))


class StopRequested(Exception):
    pass


def author_url(value):
    """Extract the first Douyin author-homepage URL from user input."""
    text = str(value or '').strip()
    for match in collector.URL.finditer(text):
        candidate = match.group(0).rstrip('.,);]}!?')
        try:
            parts = collector.douyin_url(candidate)
        except ValueError:
            continue
        if parts.hostname and ('douyin.com' == parts.hostname or parts.hostname.endswith('.douyin.com')):
            if AUTHOR_PATH.fullmatch(parts.path):
                return candidate
    raise ValueError('请粘贴抖音作者主页链接（https://www.douyin.com/user/...）')


def video_links(text):
    import batch
    links = batch.extract_links(text)
    if not links or any(urlsplit(url).hostname != 'v.douyin.com'
                        and not collector.VIDEO.fullmatch(urlsplit(url).path) for url in links):
        raise ValueError('请粘贴抖音视频链接或分享文案，作者主页请切换到「作者主页」。')
    return links


def normalize_quantity(value):
    text = str(value or '').strip().lower()
    if text in ('all', '全部'):
        return 'all'
    if text in ('5', '10'):
        return text
    raise ValueError('数量只能是 5、10 或全部。')


def _resolve(value):
    path = Path(os.path.expandvars(os.path.expanduser(str(value or ''))))
    return path if path.is_absolute() else app.ROOT / path


def _asr_settings(cfg):
    settings = cfg.get('asr') or {}
    python = _resolve(settings.get('python'))
    model = _resolve(settings.get('model'))
    vad = _resolve(settings.get('vad'))
    punc = _resolve(settings.get('punc'))
    if not python.is_file():
        raise ValueError(f'找不到 FunASR Python：{python}')
    for name, path in (('模型', model), ('VAD', vad), ('标点模型', punc)):
        if not path.is_dir():
            raise ValueError(f'找不到 FunASR {name}目录：{path}')
    script = app.ROOT / 'asr_stream_worker.py'
    if not script.is_file():
        raise ValueError(f'找不到流式转写组件：{script}')
    return {
        'python': python, 'model': model, 'vad': vad, 'punc': punc,
        'device': settings.get('device') or 'auto',
        'ncpu': int(settings.get('ncpu') or 4),
        'batch_size_s': int(settings.get('batch_size_s') or 60),
        'fp16': bool(settings.get('fp16', False)),
        'worker_script': script,
    }


def _content_target(cfg):
    target = cfg.get('target') or {}
    if not target.get('app_token') or not target.get('table_id'):
        raise ValueError('还没有设置飞书数据表，请先在「首次配置」中填写数据表链接。')
    return {
        'app_token': target['app_token'],
        'table_id': target['table_id'],
        'view_id': target.get('view_id') or '',
    }


def _entry(row):
    return {
        'id': row['video_id'],
        'webpage_url': row['url'],
        'title': row.get('title') or '',
        'uploader': row.get('author') or '',
        'duration': row.get('duration'),
        'thumbnail': row.get('thumbnail') or '',
    }


def _cover_path(detail, folder):
    value = detail.get('cover_file')
    if value:
        path = Path(value)
        if path.is_file():
            return path
    candidates = sorted(folder.glob('cover.*'))
    if candidates:
        return candidates[0]
    raise RuntimeError('没有可用的视频封面文件')


def _transcript_path(folder, video_id):
    path = folder / 'transcript.json'
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if str(value.get('video_id')) != str(video_id):
        return None
    if value.get('transcription_status') not in ('completed', 'no_speech'):
        return None
    return value


def _counts(info):
    def number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    return {
        'like_count': number(info.get('like_count')),
        'save_count': number(info.get('save_count')),
        'comment_count': number(info.get('comment_count')),
        'share_count': number(info.get('repost_count') if info.get('repost_count') is not None else info.get('share_count')),
        'collected_at': _now(),
    }


class _AsrPool:
    """Create the ASR worker only when a new video actually needs transcription."""

    def __init__(self, engine, cfg):
        self.engine = engine
        self.cfg = cfg
        self.worker = None

    def get(self):
        if self.worker is None:
            settings = _asr_settings(self.cfg)
            self.worker = AsrLiveWorker(
                settings['python'], settings['model'], settings['vad'], settings['punc'],
                device=settings['device'], ncpu=settings['ncpu'],
                batch_size_s=settings['batch_size_s'], fp16=settings['fp16'],
                worker_script=settings['worker_script'],
                log_path=self.engine.data / 'asr-worker.log',
            )
            self.engine._active_asr = self.worker
        return self.worker

    def close(self):
        if self.worker is not None:
            try:
                self.worker.close()
            finally:
                self.engine._active_asr = None


class AutoEngine:
    """One worker thread owns the task queue; database reads are thread-safe."""

    def __init__(self, data_dir=None, config_loader=None, *, autostart=True):
        self.config_loader = config_loader or app.config
        self.data = Path(data_dir) if data_dir is not None else app.DATA / 'auto'
        self.data.mkdir(parents=True, exist_ok=True)
        self.videos_root = self.data / 'videos'
        self.videos_root.mkdir(parents=True, exist_ok=True)
        self.db = self.data / 'auto.sqlite3'
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._gate = threading.Lock()
        self._lock = self._take_lock()
        self._closed = False
        self._active_asr = None
        self._prepare()
        self._thread = threading.Thread(target=self._work, name='author-auto', daemon=True)
        if autostart:
            self.start_worker()

    def start_worker(self):
        self._thread.start()
        self._wake.set()

    def _take_lock(self):
        file = (self.data / 'auto.lock').open('a+b')
        try:
            file.seek(0, 2)
            if not file.tell():
                file.write(b'\0')
                file.flush()
            file.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            raise RuntimeError('已有一个自动采集任务正在运行，请勿重复启动。') from None
        return file

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.db, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def _prepare(self):
        with self._connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS tasks (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  author_url TEXT NOT NULL,
                  author_name TEXT NOT NULL DEFAULT '',
                  quantity TEXT NOT NULL,
                  cleanup INTEGER NOT NULL DEFAULT 0,
                  status TEXT NOT NULL,
                  message TEXT NOT NULL DEFAULT '',
                  list_fetched INTEGER NOT NULL DEFAULT 0,
                  selected_total INTEGER NOT NULL DEFAULT 0,
                  available_total INTEGER NOT NULL DEFAULT 0,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS videos (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                  video_id TEXT NOT NULL,
                  url TEXT NOT NULL,
                  title TEXT NOT NULL DEFAULT '',
                  author TEXT NOT NULL DEFAULT '',
                  duration INTEGER,
                  thumbnail TEXT NOT NULL DEFAULT '',
                  position INTEGER NOT NULL,
                  status TEXT NOT NULL DEFAULT 'pending',
                  stage TEXT NOT NULL DEFAULT '',
                  action TEXT NOT NULL DEFAULT '',
                  attempts INTEGER NOT NULL DEFAULT 0,
                  message TEXT NOT NULL DEFAULT '',
                  record_id TEXT NOT NULL DEFAULT '',
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  UNIQUE(task_id, video_id)
                );
                CREATE INDEX IF NOT EXISTS videos_task ON videos(task_id, position);
                CREATE INDEX IF NOT EXISTS videos_pending ON videos(task_id, status, position);
            ''')
            db.execute("UPDATE videos SET status='pending', message='上次任务中断，等待继续' WHERE status='running'")
            db.execute("UPDATE tasks SET status='paused', message='上次任务中断，等待继续', updated_at=? WHERE status='running'", (_now(),))

    def _work(self):
        while not self._stop.is_set():
            self._wake.clear()
            try:
                task = self._claim_task()
                if task is None:
                    self._wake.wait(1.0)
                    continue
                self._run_task(task['id'])
            except Exception:
                LOG.exception('自动采集线程异常')
                self._stop.wait(1.0)

    def _claim_task(self):
        with self._gate, self._connect() as db:
            row = db.execute(
                "SELECT * FROM tasks WHERE status IN ('preparing','running','paused') ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (_now(), row['id']))
            return dict(row)

    def start_task(self, url, quantity, cleanup=False):
        if quantity == 'links':
            link = '\n'.join(video_links(url))
        else:
            link = author_url(url)
            quantity = normalize_quantity(quantity)
        with self._gate, self._connect() as db:
            active = db.execute(
                "SELECT id, status FROM tasks WHERE status IN ('preparing','running','paused')"
            ).fetchone()
            if active:
                raise RuntimeError('当前已有未完成的采集任务，等待它完成或重新打开软件继续。')
            now = _now()
            row = db.execute(
                """INSERT INTO tasks(author_url,quantity,cleanup,status,message,created_at,updated_at)
                   VALUES (?,?,?,'preparing','等待获取作者主页视频列表',?,?)""",
                (link, quantity, int(bool(cleanup)), now, now),
            )
            task_id = row.lastrowid
        self._wake.set()
        return task_id

    def retry_video(self, video_row_id):
        with self._gate, self._connect() as db:
            row = db.execute(
                "SELECT v.*, t.status AS task_status FROM videos v JOIN tasks t ON t.id=v.task_id WHERE v.id=?",
                (video_row_id,),
            ).fetchone()
            if row is None or row['status'] != 'failed':
                return False
            active = db.execute(
                "SELECT id FROM tasks WHERE status IN ('preparing','running','paused') AND id<>?",
                (row['task_id'],),
            ).fetchone()
            if active:
                raise RuntimeError('还有另一个采集任务未完成，不能同时重试这个视频。')
            db.execute(
                "UPDATE videos SET status='pending', stage='', message='手动重新采集', attempts=0, updated_at=? WHERE id=?",
                (_now(), video_row_id),
            )
            if row['task_status'] in FINAL_TASK:
                db.execute(
                    "UPDATE tasks SET status='paused', message='手动重新采集失败视频', updated_at=? WHERE id=?",
                    (_now(), row['task_id']),
                )
        self._wake.set()
        return True

    def retry_failed(self, task_id, row_id=None):
        # Queue the entire selection before the worker can finish a fast retry.
        with self._gate, self._connect() as db:
            if db.execute("SELECT 1 FROM tasks WHERE status IN ('preparing','running','paused')").fetchone():
                raise RuntimeError('请等当前任务结束后重试。')
            now = _now()
            changed = db.execute(
                """UPDATE videos SET status='pending', stage='', attempts=0, message='等待重试', updated_at=?
                   WHERE task_id=? AND status='failed' AND (? IS NULL OR id=?)""",
                (now, task_id, row_id, row_id)).rowcount
            if changed:
                db.execute("UPDATE tasks SET status='paused', message='等待重试', updated_at=? WHERE id=?",
                           (now, task_id))
        self._wake.set()
        return changed

    def _task(self, task_id):
        with self._connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        return dict(row) if row else None

    def current_task(self):
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM tasks WHERE status IN ('preparing','running','paused') ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                row = db.execute('SELECT * FROM tasks ORDER BY id DESC LIMIT 1').fetchone()
        return dict(row) if row else None

    def task_stats(self, task_id):
        if task_id is None:
            return {'total': 0, 'completed': 0, 'success': 0, 'failed': 0,
                    'feishu_created': 0, 'feishu_updated': 0, 'pending': 0, 'running': 0}
        with self._connect() as db:
            task = db.execute('SELECT selected_total FROM tasks WHERE id=?', (task_id,)).fetchone()
            rows = db.execute(
                'SELECT status, action, COUNT(*) AS n FROM videos WHERE task_id=? GROUP BY status, action',
                (task_id,),
            ).fetchall()
        stats = {'total': int(task['selected_total']) if task else 0, 'completed': 0, 'success': 0,
                 'failed': 0, 'feishu_created': 0, 'feishu_updated': 0, 'pending': 0, 'running': 0}
        for row in rows:
            status, action, count = row['status'], row['action'], int(row['n'])
            if status == 'success':
                stats['success'] += count
                if action == 'create':
                    stats['feishu_created'] += count
                elif action == 'update':
                    stats['feishu_updated'] += count
            elif status == 'failed':
                stats['failed'] += count
            elif status == 'pending':
                stats['pending'] += count
            elif status == 'running':
                stats['running'] += count
        stats['completed'] = stats['success'] + stats['failed']
        return stats

    def videos_page(self, task_id, page=0, page_size=40):
        page = max(0, int(page))
        page_size = max(1, min(200, int(page_size)))
        if task_id is None:
            return [], 0
        with self._connect() as db:
            total = db.execute('SELECT COUNT(*) FROM videos WHERE task_id=?', (task_id,)).fetchone()[0]
            rows = db.execute(
                "SELECT id,video_id,title,author,duration,position,status,stage,action,attempts,"
                "message,record_id,thumbnail FROM videos WHERE task_id=? ORDER BY position LIMIT ? OFFSET ?",
                (task_id, page_size, page * page_size),
            ).fetchall()
        return [dict(row) for row in rows], int(total)

    def _pending(self, task_id):
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM videos WHERE task_id=? AND status='pending' ORDER BY position",
                (task_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def _all_videos(self, task_id):
        with self._connect() as db:
            rows = db.execute('SELECT * FROM videos WHERE task_id=? ORDER BY position', (task_id,)).fetchall()
        return [dict(row) for row in rows]

    def _update_task(self, task_id, **fields):
        fields['updated_at'] = _now()
        allowed = {'status', 'message', 'author_name', 'list_fetched', 'selected_total', 'available_total', 'updated_at'}
        fields = {key: value for key, value in fields.items() if key in allowed}
        if not fields:
            return
        assignments = ', '.join(f'{key}=?' for key in fields)
        with self._connect() as db:
            db.execute(f'UPDATE tasks SET {assignments} WHERE id=?', (*fields.values(), task_id))

    def _update_video(self, video_id, **fields):
        fields['updated_at'] = _now()
        allowed = {'title', 'author', 'status', 'stage', 'action', 'attempts', 'message', 'record_id', 'updated_at'}
        fields = {key: value for key, value in fields.items() if key in allowed}
        if not fields:
            return
        assignments = ', '.join(f'{key}=?' for key in fields)
        with self._connect() as db:
            db.execute(f'UPDATE videos SET {assignments} WHERE id=?', (*fields.values(), video_id))

    def _fetch_author_list(self, task):
        if task['quantity'] == 'links':
            entries = []
            for link in task['author_url'].splitlines():
                if self._stop.is_set():
                    raise StopRequested()
                share = collector.resolve_share(link)
                entries.append({'id': share['video_id'], 'webpage_url': share['url']})
            return {'entries': entries}
        settings = self.config_loader()['yt_dlp']
        cookies = settings.get('cookie_file')
        browser = settings.get('cookies_from_browser')
        if not cookies and not browser:
            browser = douyin_home.dedicated_browser()
        return douyin_home.extract_author_videos(
            task['author_url'], count=task['quantity'], browser=browser,
            cookie_file=str(_resolve(cookies)) if cookies else None, quiet=True
        )

    def _save_list(self, task_id, task, info):
        quantity = task['quantity']
        entries = [entry for entry in (info.get('entries') or [])
                   if isinstance(entry, dict) and VIDEO_ID.fullmatch(str(entry.get('id') or ''))]
        if quantity not in ('all', 'links'):
            entries = entries[:int(quantity)]
        unique, seen = [], set()
        for entry in entries:
            video = str(entry.get('id'))
            if video in seen:
                continue
            seen.add(video)
            unique.append(entry)
        if not unique:
            raise RuntimeError('作者主页没有返回可处理的视频')
        now = _now()
        author = str(info.get('uploader') or info.get('channel') or '').strip()
        with self._connect() as db:
            db.executemany(
                """INSERT OR IGNORE INTO videos(task_id,video_id,url,title,author,duration,thumbnail,
                   position,status,stage,action,attempts,message,record_id,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'pending','','',0,'等待处理','',?,?)""",
                [(task_id, str(entry.get('id')),
                  str(entry.get('webpage_url') or entry.get('url') or ''),
                  str(entry.get('title') or ''), author, entry.get('duration'),
                  str(entry.get('thumbnail') or ''), index, now, now)
                 for index, entry in enumerate(unique)],
            )
            db.execute(
                """UPDATE tasks SET author_name=?, list_fetched=1, selected_total=?, available_total=?,
                   message=?, updated_at=? WHERE id=?""",
                (author, len(unique), len(entries),
                 f'已获取视频列表，本次采集 {len(unique)} 条',
                 now, task_id),
            )

    def _run_task(self, task_id):
        task = self._task(task_id)
        if task is None:
            return
        if not task['list_fetched']:
            self._update_task(task_id, message='正在解析视频链接…' if task['quantity']=='links' else '正在获取作者主页视频列表…')
            try:
                info = self._fetch_author_list(task)
                self._save_list(task_id, task, info)
            except StopRequested:
                self._update_task(task_id, status='paused', message='任务已暂停')
                return
            except Exception as exc:
                self._update_task(task_id, status='failed', message='获取视频列表失败：' + _message(exc))
                return
        try:
            asyncio.run(self._process_task(task_id))
        except Exception as exc:
            LOG.exception('自动采集任务失败')
            self._update_task(task_id, status='failed', message='任务中断：' + _message(exc))

    def _ensure_audio(self, row, cfg):
        folder = self.videos_root / row['video_id']
        folder.mkdir(parents=True, exist_ok=True)
        audio = folder / 'audio.wav'
        if video_transcript._is_valid_asr_wav(audio):
            return audio
        yt = dict(cfg.get('yt_dlp') or {})
        for key in ('cookie_file', 'ffmpeg'):
            if yt.get(key):
                yt[key] = str(_resolve(yt[key]))
        audio_path, _metadata = collector.collect(row['video_id'], row['url'], folder, yt)
        try:
            (folder / 'cookies.txt').unlink(missing_ok=True)
        except OSError:
            pass
        if not video_transcript._is_valid_asr_wav(audio_path):
            raise RuntimeError('视频音频转换结果不是 16 kHz 单声道 WAV。')
        return Path(audio_path)

    def _save_transcript(self, detail, folder, result, ready):
        transcript = video_transcript._build_transcript(detail, folder, result, ready)
        video_transcript._write_per_video(detail, folder, transcript)
        return transcript

    @staticmethod
    def _cleanup_media(folder):
        patterns = ['audio.wav', 'funasr-input.wav', 'source.*', '*.part', '*.ytdl', 'cookies.txt']
        for pattern in patterns:
            for path in folder.glob(pattern):
                try:
                    if path.is_file():
                        path.unlink()
                except OSError:
                    pass

    async def _process_task(self, task_id):
        task = self._task(task_id)
        if task is None:
            return
        cfg = self.config_loader()
        target = _content_target(cfg)
        cleanup = bool(task['cleanup'])
        media = feishu_content.MediaUploader(cfg['mcp'], app.ROOT)
        asr = _AsrPool(self, cfg)
        try:
            async with feishu.session(cfg['mcp'], app.ROOT, tools=feishu_content.TOOLS,
                                      read_timeout_seconds=90) as client:
                await feishu_content.schema(client, target)
                existing, duplicates = await feishu_content.existing_records(client, target)
                for row in self._all_videos(task_id):
                    if row['status'] in ('pending', 'running'):
                        if row['video_id'] in duplicates:
                            self._update_video(row['id'], status='failed', stage='dedupe',
                                               message='飞书已有多个相同视频ID的记录，无法确定更新目标；请先清理重复记录。')
                        else:
                            action = 'update' if row['video_id'] in existing else 'create'
                            self._update_video(row['id'], action=action)
                while True:
                    if self._stop.is_set():
                        raise StopRequested()
                    rows = self._pending(task_id)
                    if not rows:
                        break
                    for row in rows:
                        if self._stop.is_set():
                            raise StopRequested()
                        stats = self.task_stats(task_id)
                        self._update_task(
                            task_id,
                            message=f'正在处理 {stats["completed"] + 1}/{stats["total"]}：{(row.get("title") or row["video_id"])[:36]}',
                        )
                        await self._process_video(client, target, cfg, task, row, existing, duplicates,
                                                  media, asr, cleanup)
            stats = self.task_stats(task_id)
            status = 'completed_with_errors' if stats['failed'] else 'completed'
            message = (f'采集完成：成功 {stats["success"]} 条，失败 {stats["failed"]} 条；'
                       f'飞书新增 {stats["feishu_created"]}，更新 {stats["feishu_updated"]}')
            self._update_task(task_id, status=status, message=message)
        except StopRequested:
            self._update_task(task_id, status='paused', message='任务已暂停，重新打开软件后会继续。')
        finally:
            asr.close()

    async def _process_video(self, client, target, cfg, task, row, existing, duplicates,
                             media, asr, cleanup):
        folder = self.videos_root / row['video_id']
        folder.mkdir(parents=True, exist_ok=True)
        row_id = row['id']
        attempts = int(row.get('attempts') or 0)
        last_error = ''
        stage = ''
        while True:
            if self._stop.is_set():
                self._update_video(row_id, status='pending', message='任务中断，等待继续')
                raise StopRequested()
            record_id = existing.get(row['video_id'])
            action = 'update' if record_id else 'create'
            self._update_video(row_id, status='running', action=action, stage='',
                               message='开始处理')
            create_started = False
            try:
                if action == 'update':
                    stage = 'counts'
                    self._update_video(row_id, stage='counts', message='刷新最新运营数据')
                    info = await asyncio.to_thread(video_details.extract_video_info, row['url'])
                    self._update_video(row_id, title=row['title'] or info.get('title') or '',
                                       author=row['author'] or info.get('uploader') or '')
                    fields = feishu_content.update_fields(_counts(info))
                    await feishu_content.update_record(client, target, record_id, fields)
                    await feishu_content.verify_record(client, target, record_id, fields)
                    self._update_video(row_id, status='success', stage='counts', action='update',
                                       record_id=record_id, message='已更新最新运营数据')
                    if cleanup:
                        await asyncio.to_thread(self._cleanup_media, folder)
                    return

                stage = 'detail'
                self._update_video(row_id, action='create', stage='detail', message='采集视频详情与封面')
                detail = await asyncio.to_thread(video_details.collect_one, _entry(row), self.videos_root)
                if str(detail.get('video_id')) != str(row['video_id']):
                    raise RuntimeError('详情返回的视频 ID 与任务不一致')
                self._update_video(row_id, title=detail.get('title') or row['title'],
                                   author=detail.get('author') or row['author'])
                transcript = _transcript_path(folder, row['video_id'])
                if transcript is None:
                    stage = 'audio'
                    self._update_video(row_id, stage='audio', message='下载音频并转换')
                    audio = await asyncio.to_thread(self._ensure_audio, row, cfg)
                    stage = 'asr'
                    self._update_video(row_id, stage='asr', message='本机 FunASR 识别中')
                    duration = await asyncio.to_thread(AsrLiveWorker.audio_duration, audio)
                    timeout = max(600, int(duration * 6) + 300)
                    worker = asr.get()
                    result = await asyncio.to_thread(
                        worker.transcribe, row['video_id'], audio, folder / 'asr.json', timeout=timeout
                    )
                    if result.get('status') not in ('completed', 'no_speech'):
                        raise RuntimeError(result.get('error') or '本机 FunASR 转写失败')
                    transcript = await asyncio.to_thread(
                        self._save_transcript, detail, folder, result, worker.ready
                    )
                if not transcript or transcript.get('transcription_status') not in ('completed', 'no_speech'):
                    transcript = _transcript_path(folder, row['video_id'])
                if not transcript:
                    raise RuntimeError('没有可用的视频原文')
                cover = _cover_path(detail, folder)
                data = dict(detail)
                data['transcript'] = transcript.get('transcript') or transcript.get('text') or ''
                stage = 'cover'
                self._update_video(row_id, stage='cover', message='上传视频封面')
                token = await media.upload(cover, f'封面-{row["video_id"]}{cover.suffix}', target['app_token'])
                expected = feishu_content.record_fields(data, token)
                stage = 'feishu'
                self._update_video(row_id, stage='feishu', message='通过飞书 MCP 写入记录')
                create_started = True
                record_id = await feishu_content.create_record(client, target, expected)
                existing[row['video_id']] = record_id
                await feishu_content.verify_record(client, target, record_id, expected)
                self._update_video(row_id, status='success', stage='feishu', action='create',
                                   record_id=record_id, message='已新增飞书记录')
                if cleanup:
                    await asyncio.to_thread(self._cleanup_media, folder)
                return
            except StopRequested:
                raise
            except Exception as exc:
                last_error = _message(exc)
                if self._stop.is_set():
                    self._update_video(row_id, status='pending', message='任务中断，等待继续')
                    raise StopRequested() from None
                if action == 'create' and create_started and row['video_id'] not in existing:
                    try:
                        found = await feishu_content.find_records(client, target, row['video_id'])
                    except Exception as find_exc:
                        self._update_video(
                            row_id, status='failed', stage='feishu', attempts=attempts + 1,
                            message='飞书写入结果无法确认，未自动重试以防重复；请先按视频ID核对飞书记录。'
                                    + ' 查询失败：' + _message(find_exc),
                        )
                        return
                    if len(found) == 1:
                        existing[row['video_id']] = found[0]
                    elif len(found) > 1:
                        duplicates.add(row['video_id'])
                        self._update_video(
                            row_id, status='failed', stage='dedupe', attempts=attempts + 1,
                            message='飞书存在多条相同视频ID记录，已停止，避免重复创建。',
                        )
                        return
                attempts += 1
                if attempts > MAX_RETRIES:
                    self._update_video(
                        row_id, status='failed', stage=stage, attempts=attempts,
                        message=last_error,
                    )
                    return
                self._update_video(row_id, status='running', attempts=attempts,
                                   message=f'第 {attempts} 次重试（共 {MAX_RETRIES} 次）：{last_error}')
                await asyncio.sleep(0.5)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        self._wake.set()
        active = self._active_asr
        if active is not None:
            active.terminate()
        try:
            self._thread.join(timeout=2)
        except RuntimeError:
            pass
        try:
            if not self._thread.is_alive():
                self._lock.close()
        except (OSError, ValueError):
            pass
