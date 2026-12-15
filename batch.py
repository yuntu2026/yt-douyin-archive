"""Persistent, serial Douyin import queue for the desktop (no GUI dependency)."""
import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

import app
import collector

LOG = logging.getLogger(__name__)
STAGES = {'collect': 10, 'transcribe': 55, 'write': 85}
COLUMNS = 'id,batch,status,stage,progress,message,title,author,url,video_id,created_at,cover_url'
VIDEO_ID = re.compile(r'[0-9]{5,30}')


def _now():
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _text(value):
    return value if isinstance(value, str) else ''


def _json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _entries(text):
    seen = set()
    for match in collector.URL.finditer(text):
        link = match[0].rstrip('.,);]}!?')
        try:
            parts = collector.douyin_url(link)
        except ValueError:
            continue
        if parts.hostname == 'v.douyin.com':
            key = ('short', parts.path.rstrip('/'))
            video = ''
        else:
            known = collector.VIDEO.fullmatch(parts.path)
            video = known[1] if known else ''
            key = ('video', video) if video else ('url', parts.hostname, parts.path.rstrip('/'))
        if key not in seen:
            seen.add(key)
            yield link, video


def extract_links(text):
    """Extract official Douyin URLs and collapse aliases identifiable without I/O."""
    return [url for url, _ in _entries(text)]


class Engine:
    """One worker per queue. Calls besides construction and close are thread-safe.

    submit returns the number initially enqueued; aliases resolved to the same
    video are merged in the worker. retry returns the new job ID (or 0).
    close stops claiming jobs; an in-flight operation may finish asynchronously.
    """

    def __init__(self, data_dir=None):
        self.data = Path(data_dir) if data_dir is not None else app.DATA
        self.data.mkdir(parents=True, exist_ok=True)
        self.db = self.data / 'batch.sqlite3'
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._gate = threading.Lock()
        self._lock = self._take_lock()
        try:
            self._prepare()
            self._thread = threading.Thread(target=self._work, name='douyin-batch', daemon=True)
            self._thread.start()
        except BaseException:
            self._lock.close()
            raise

    def _take_lock(self):
        file = (self.data / 'batch.lock').open('a+b')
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
            raise RuntimeError('已有一个入库窗口正在处理队列，请勿重复启动。') from None
        return file

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.db, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def _prepare(self):
        with self._connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT NOT NULL,
                  input TEXT NOT NULL, status TEXT NOT NULL,
                  stage TEXT NOT NULL DEFAULT 'collect', progress INTEGER NOT NULL DEFAULT 0,
                  message TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
                  author TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
                  video_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                  cover_url TEXT NOT NULL DEFAULT '', record_url TEXT NOT NULL DEFAULT '',
                  record_id TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS jobs_pending ON jobs(status,id);
                CREATE INDEX IF NOT EXISTS jobs_video ON jobs(batch,video_id,id);
                CREATE INDEX IF NOT EXISTS jobs_history ON jobs(video_id);
            ''')
            db.execute("UPDATE jobs SET status='queued',stage='collect',progress=0,message='上次运行中断，等待恢复' WHERE status='running'")
            existing = {row[0] for row in db.execute("SELECT DISTINCT video_id FROM jobs WHERE video_id <> ''")}
            folder = self.data / 'videos'
            history = []
            if folder.is_dir():
                for entry in folder.iterdir():
                    video = entry.name
                    if video in existing or not VIDEO_ID.fullmatch(video):
                        continue
                    result_path = entry / 'result.json'
                    result = _json(result_path)
                    if not result or str(result.get('video_id')) != video:
                        continue
                    receipt = _json(entry / 'feishu-write.json')
                    record = receipt.get('record_id')
                    record = record if isinstance(record, str) and record.strip() else ''
                    success = bool(record)
                    url = _text(result.get('url')) or f'https://www.douyin.com/video/{video}'
                    try:
                        timestamp = datetime.fromtimestamp(result_path.stat().st_mtime).isoformat(sep=' ', timespec='seconds')
                    except OSError:
                        timestamp = _now()
                    history.append(('history', url, 'success' if success else 'local', 'write' if success else 'transcribe',
                                    100, '已导入本机飞书回执' if success else '本机已有结果，尚无飞书回执',
                                    *self._metadata(video, result, url), timestamp,
                                    _text(receipt.get('record_url')) if success else '', record))
            db.executemany('''INSERT INTO jobs(batch,input,status,stage,progress,message,video_id,title,author,url,
                                cover_url,created_at,record_url,record_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           sorted(history, key=lambda row: row[11]))

    @staticmethod
    def _metadata(video, raw, url=''):
        return (video, _text(raw.get('title')), _text(raw.get('author')), _text(raw.get('url')) or url,
                _text(raw.get('cover_url')))

    def submit(self, text):
        links = list(_entries(text))
        if not links:
            return 0
        stamp, batch = _now(), uuid.uuid4().hex
        with self._gate:
            if self._stop.is_set():
                return 0
            with self._connect() as db:
                db.executemany('''INSERT INTO jobs(batch,input,status,message,url,video_id,created_at)
                                  VALUES (?,?,'queued','等待处理',?,?,?)''',
                               [(batch, link, link, video, stamp) for link, video in links])
            self._wake.set()
        return len(links)

    def retry(self, id):
        with self._gate:
            if self._stop.is_set():
                return 0
            with self._connect() as db:
                source = db.execute("SELECT * FROM jobs WHERE id=? AND status IN ('failed','local')", (id,)).fetchone()
                if source is None:
                    return 0
                # Retry gets its own batch and keeps the original failure as history.
                link = source['url'] if source['video_id'] else source['input']
                row = db.execute('''INSERT INTO jobs(batch,input,status,message,url,video_id,created_at,title,author,cover_url)
                                    VALUES (?,?,'queued','等待重试',?,?,?,?,?,?)''',
                                 (uuid.uuid4().hex, link, source['url'], source['video_id'], _now(),
                                  source['title'], source['author'], source['cover_url']))
                job_id = row.lastrowid
            self._wake.set()
            return job_id

    def snapshot(self):
        with self._connect() as db:
            return [dict(row) for row in db.execute(f'SELECT {COLUMNS} FROM jobs ORDER BY created_at DESC,id DESC')]

    def detail(self, id):
        with self._connect() as db:
            row = db.execute(f'SELECT {COLUMNS},record_url,record_id FROM jobs WHERE id=?', (id,)).fetchone()
        if row is None:
            return {}
        item = dict(row)
        video = item['video_id']
        if VIDEO_ID.fullmatch(video):
            folder = self.data / 'videos' / video
            for name in ('collection.json', 'result.json'):
                result = _json(folder / name)
                if str(result.get('video_id')) == video:
                    # Result fields retain their original types; keep queue state and identifiers intact.
                    for key, value in result.items():
                        if key not in item or (key in ('title', 'author', 'url', 'cover_url') and value):
                            item[key] = value
        return item

    def close(self):
        with self._gate:
            self._stop.set()
            self._wake.set()

    def _claim(self):
        with self._gate:
            if self._stop.is_set():
                return None
            with self._connect() as db:
                row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
                if row:
                    db.execute("UPDATE jobs SET status='running',stage='collect',progress=10,message='解析分享链接…' WHERE id=?", (row['id'],))
                return row

    def _work(self):
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    job = self._claim()
                    if job is None:
                        self._wake.wait(1)
                    else:
                        self._process(job)
                except Exception:
                    LOG.exception('队列执行异常')
                    self._stop.wait(1)
        finally:
            self._lock.close()

    def _process(self, job):
        id = job['id']
        stage = 'collect'
        video, url = job['video_id'], job['url']

        def metadata():
            folder = self.data / 'videos' / video
            cached = (_json(folder / 'result.json') or _json(folder / 'collection.json')) if video else {}
            return self._metadata(video, cached, url)

        def progress(key):
            nonlocal stage
            if key not in STAGES:
                return
            stage = key
            with self._connect() as db:
                db.execute('UPDATE jobs SET stage=?,progress=?,video_id=?,title=?,author=?,url=?,cover_url=? WHERE id=?',
                           (key, STAGES[key], *metadata(), id))

        def message(text):
            with self._connect() as db:
                db.execute('UPDATE jobs SET message=? WHERE id=?', (str(text), id))

        try:
            # Resolve before invoking the pipeline; pass the canonical long URL so no short link is fetched twice.
            share = collector.resolve_share(job['input'])
            video, url = share['video_id'], share['url']
            with self._connect() as db:
                same = db.execute('SELECT id FROM jobs WHERE batch=? AND video_id=? AND id < ? LIMIT 1',
                                  (job['batch'], video, id)).fetchone()
                if same:
                    db.execute('DELETE FROM jobs WHERE id=?', (id,))
                    return
                db.execute('UPDATE jobs SET video_id=?,url=? WHERE id=?', (video, url, id))
            result, receipt = app.process_video(url, app.config(), message, on_stage=progress)
            receipt = receipt or {}
            success = bool(receipt.get('record_id'))
            with self._connect() as db:
                db.execute('''UPDATE jobs SET status=?,stage=?,progress=100,message=?,video_id=?,title=?,author=?,url=?,
                              cover_url=?,record_url=?,record_id=? WHERE id=?''',
                           ('success' if success else 'local', 'write' if success else 'transcribe',
                            ('已更新飞书并回读' if receipt.get('action') == 'updated' else '已写入飞书并回读') if success else '已保存本机结果，尚无飞书回执',
                            *self._metadata(video, result, url), receipt.get('record_url') or '', receipt.get('record_id') or '', id))
        except Exception as exc:
            with self._connect() as db:
                db.execute('''UPDATE jobs SET status='failed',stage=?,progress=?,message=?,video_id=?,title=?,author=?,url=?,
                              cover_url=? WHERE id=?''',
                           (stage, STAGES[stage], app.error_message(exc), *metadata(), id))
