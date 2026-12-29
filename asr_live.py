"""Parent-side client for the incremental FunASR worker."""

import json
import os
import queue
import subprocess
import threading
import time
import uuid
import wave
from pathlib import Path


class AsrWorkerError(RuntimeError):
    pass


class AsrLiveWorker:
    """Keep one FunASR process alive and transcribe audio files one by one."""

    def __init__(self, python, model, vad, punc, *, device='auto', ncpu=4,
                 batch_size_s=60, fp16=False, worker_script=None,
                 log_path=None, startup_timeout=900):
        self.python = Path(python)
        self.model = Path(model)
        self.vad = Path(vad)
        self.punc = Path(punc)
        self.device = device
        self.ncpu = int(ncpu)
        self.batch_size_s = int(batch_size_s)
        self.fp16 = bool(fp16)
        self.worker_script = Path(worker_script or Path(__file__).with_name('asr_stream_worker.py'))
        self.log_path = Path(log_path) if log_path else None
        self.startup_timeout = startup_timeout
        self._lock = threading.Lock()
        self._proc = None
        self._reader = None
        self._lines = None
        self._log = None
        self.ready = None

    def _log_handle(self):
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            return self.log_path.open('a', encoding='utf-8')
        return subprocess.DEVNULL

    def _launch(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self.python.is_file():
            raise AsrWorkerError(f'找不到 FunASR Python：{self.python}')
        for path in (self.model, self.vad, self.punc):
            if not path.is_dir():
                raise AsrWorkerError(f'找不到 FunASR 模型目录：{path}')
        cmd = [
            str(self.python), '-u', '-B', str(self.worker_script),
            '--model', str(self.model), '--vad', str(self.vad), '--punc', str(self.punc),
            '--device', str(self.device), '--ncpu', str(self.ncpu),
            '--batch-size-s', str(self.batch_size_s),
        ]
        if self.fp16:
            cmd.append('--fp16')
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
        self._log = self._log_handle()
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
            text=True, encoding='utf-8', errors='replace', bufsize=1, env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self._lines = queue.Queue()
        self.ready = None

        def pump():
            try:
                for line in self._proc.stdout:
                    self._lines.put(line.rstrip('\r\n'))
            finally:
                self._lines.put('@@EOF')

        self._reader = threading.Thread(target=pump, name='asr-stdout', daemon=True)
        self._reader.start()
        self._wait_ready(self.startup_timeout)

    def _wait_ready(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._stop_process()
                raise AsrWorkerError('FunASR 模型加载超时。')
            try:
                line = self._lines.get(timeout=min(1.0, remaining))
            except queue.Empty:
                continue
            if line == '@@EOF':
                detail = self._log_tail()
                self._stop_process()
                raise AsrWorkerError('FunASR 进程已退出。' + (f' {detail}' if detail else ''))
            if line.startswith('@@READY '):
                try:
                    self.ready = json.loads(line[len('@@READY '):])
                except ValueError:
                    raise AsrWorkerError('FunASR 就绪消息格式无效。') from None
                return
            if line.startswith('@@FATAL '):
                try:
                    payload = json.loads(line[len('@@FATAL '):])
                    message = payload.get('error') or 'FunASR 启动失败'
                except ValueError:
                    message = line
                self._stop_process()
                raise AsrWorkerError(message)

    def _log_tail(self, limit=1200):
        if not self.log_path or not self.log_path.is_file():
            return ''
        try:
            text = self.log_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''
        return text[-limit:].strip()

    def _stop_process(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        log, self._log = self._log, None
        if log not in (None, subprocess.DEVNULL):
            try:
                log.close()
            except OSError:
                pass

    def transcribe(self, video_id, audio, result_path, *, timeout=600):
        audio = Path(audio)
        result_path = Path(result_path)
        with self._lock:
            self._launch()
            result_path.unlink(missing_ok=True)
            rid = uuid.uuid4().hex
            task = {
                'rid': rid,
                'video_id': str(video_id),
                'audio': str(audio),
                'result_path': str(result_path),
            }
            try:
                self._proc.stdin.write(json.dumps(task, ensure_ascii=False) + '\n')
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._stop_process()
                raise AsrWorkerError(f'无法向 FunASR 发送任务：{exc}') from None
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._stop_process()
                    raise AsrWorkerError('FunASR 转写超时。')
                try:
                    line = self._lines.get(timeout=min(1.0, remaining))
                except queue.Empty:
                    if self._proc is None or self._proc.poll() is not None:
                        detail = self._log_tail()
                        self._stop_process()
                        raise AsrWorkerError('FunASR 进程已退出。' + (f' {detail}' if detail else ''))
                    continue
                if line == '@@EOF':
                    detail = self._log_tail()
                    self._stop_process()
                    raise AsrWorkerError('FunASR 进程已退出。' + (f' {detail}' if detail else ''))
                if line.startswith('@@FATAL '):
                    try:
                        message = json.loads(line[len('@@FATAL '):]).get('error') or 'FunASR 失败'
                    except ValueError:
                        message = line
                    self._stop_process()
                    raise AsrWorkerError(message)
                if not line.startswith('@@RESULT '):
                    continue
                try:
                    payload = json.loads(line[len('@@RESULT '):])
                except ValueError:
                    continue
                if payload.get('rid') != rid:
                    continue
                if not result_path.is_file():
                    raise AsrWorkerError('FunASR 已返回完成信号，但没有结果文件。')
                try:
                    return json.loads(result_path.read_text(encoding='utf-8'))
                except (OSError, ValueError) as exc:
                    raise AsrWorkerError(f'FunASR 结果文件无效：{exc}') from None

    @staticmethod
    def audio_duration(audio):
        with wave.open(str(audio), 'rb') as wav:
            rate = wav.getframerate()
            return wav.getnframes() / rate if rate else 0.0

    def close(self):
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    if proc.stdin:
                        proc.stdin.write('__QUIT__\n')
                        proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
            self._stop_process()

    def terminate(self):
        """Stop the child even if a transcription call is currently waiting."""
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
