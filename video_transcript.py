"""Download video audio with yt-dlp and transcribe it locally with FunASR.

The input is the detail JSON produced by ``video_details.py``. Audio is converted
to 16 kHz mono PCM WAV with FFmpeg, then a single FunASR worker process loads the
model once and transcribes every video. Transcripts are stored next to each
video's detail.json, plus combined JSON/CSV files.

Example:
    python video_transcript.py --details data/video-details/details.json --limit 5
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

import collector


ROOT = Path(__file__).resolve().parent
CHINA_TZ = timezone(timedelta(hours=8))
PARAGRAPH_MAX_CHARS = 300
PARAGRAPH_PAUSE_MS = 1200


def _now_iso():
    return datetime.now(CHINA_TZ).isoformat(timespec="seconds")


def _load_config():
    config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    local = ROOT / "config.local.json"
    if local.is_file():
        for section, values in json.loads(local.read_text(encoding="utf-8-sig")).items():
            if isinstance(values, dict):
                config.setdefault(section, {}).update(values)
    return config


def _expand_path(value):
    path = Path(os.path.expandvars(os.path.expanduser(str(value))))
    return path if path.is_absolute() else ROOT / path


def _asr_settings(config, device_override=None):
    asr = config.get("asr") or {}
    settings = {
        "python": _expand_path(asr.get("python", "")),
        "model": _expand_path(asr.get("model", "")),
        "vad": _expand_path(asr.get("vad", "")),
        "punc": _expand_path(asr.get("punc", "")),
        "ncpu": int(asr.get("ncpu", 4)),
        "batch_size_s": int(asr.get("batch_size_s", 60)),
        "timeout_seconds": int(asr.get("timeout_seconds", 1800)),
        "device": device_override or asr.get("device") or "auto",
        "fp16": bool(asr.get("fp16", False)),
    }
    if not settings["python"].is_file():
        raise RuntimeError(f"找不到 FunASR 的 Python 解释器：{settings['python']}")
    for key in ("model", "vad", "punc"):
        if not settings[key].is_dir():
            raise RuntimeError(f"缺少 FunASR 模型目录 {key}：{settings[key]}")
    return settings


def _wave_info(path):
    with wave.open(str(path), "rb") as wav:
        return {
            "channels": wav.getnchannels(),
            "sample_width": wav.getsampwidth(),
            "rate": wav.getframerate(),
            "frames": wav.getnframes(),
            "duration": wav.getnframes() / wav.getframerate() if wav.getframerate() else 0.0,
        }


def _is_valid_asr_wav(path):
    try:
        info = _wave_info(path)
    except (OSError, wave.Error, EOFError):
        return False
    return (
        info["channels"] == 1
        and info["sample_width"] == 2
        and info["rate"] == 16000
        and info["duration"] > 0
    )


def _remove_source_media(folder):
    for path in folder.glob("source.*"):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def _prepare_audio(record, folder, force=False):
    audio = folder / "audio.wav"
    if not force and _is_valid_asr_wav(audio):
        _remove_source_media(folder)
        return audio, {"reused": True, "download_seconds": None}
    video_id = str(record["video_id"])
    url = str(record.get("video_url") or record.get("url") or "")
    if not url:
        raise RuntimeError("详情数据里没有视频链接")
    started = time.perf_counter()
    audio_path, _metadata = collector.collect(video_id, url, folder, {})
    elapsed = round(time.perf_counter() - started, 3)
    _remove_source_media(folder)
    return audio_path, {"reused": False, "download_seconds": elapsed}


def _sentence_items(sentences):
    items = []
    for sentence in sentences or []:
        if not isinstance(sentence, dict):
            continue
        text = str(sentence.get("text") or "").strip()
        if not text:
            continue
        try:
            start = int(sentence.get("start")) if sentence.get("start") is not None else None
            end = int(sentence.get("end")) if sentence.get("end") is not None else None
        except (TypeError, ValueError):
            start = end = None
        items.append({**sentence, "text": text, "start": start, "end": end})
    return items


def _split_text_paragraphs(text, max_chars=PARAGRAPH_MAX_CHARS):
    """Fallback paragraphing that only inserts newlines and never drops text."""
    text = str(text or "").strip()
    if not text:
        return []
    pieces = re.split(r"(?<=[。！？!?；;])", text)
    paragraphs, current = [], ""
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if current and len(current) + len(piece) > max_chars:
            paragraphs.append(current)
            current = ""
        current += piece
    if current:
        paragraphs.append(current)
    if not paragraphs and text:
        paragraphs = [text[i : i + max_chars] for i in range(0, len(text), max_chars)]
    return paragraphs


def build_paragraphs(sentences, raw_text, max_chars=PARAGRAPH_MAX_CHARS, pause_ms=PARAGRAPH_PAUSE_MS):
    """Group FunASR sentences into readable paragraphs without rewriting text."""
    items = _sentence_items(sentences)
    raw_text = str(raw_text or "").strip()
    if not items:
        paragraphs = _split_text_paragraphs(raw_text, max_chars)
        return (
            [{"text": item, "start_ms": None, "end_ms": None} for item in paragraphs],
            "\n\n".join(paragraphs),
            bool(raw_text),
        )

    groups = []
    current = []
    current_chars = 0
    previous_end = None
    for item in items:
        start, end = item.get("start"), item.get("end")
        gap = start - previous_end if start is not None and previous_end is not None else 0
        if current and (gap >= pause_ms or current_chars + len(item["text"]) > max_chars):
            groups.append(current)
            current, current_chars = [], 0
        current.append(item)
        current_chars += len(item["text"])
        if end is not None:
            previous_end = end
    if current:
        groups.append(current)

    paragraphs = []
    for group in groups:
        starts = [item["start"] for item in group if item.get("start") is not None]
        ends = [item["end"] for item in group if item.get("end") is not None]
        paragraphs.append(
            {
                "text": "".join(item["text"] for item in group),
                "start_ms": min(starts) if starts else None,
                "end_ms": max(ends) if ends else None,
            }
        )
    joined = "".join(item["text"] for item in items)
    def content(value):
        # The sentence view can differ from the flat text only in punctuation
        # and Latin-letter case (both are model output). Ignore those when
        # deciding whether the sentence view covers every spoken word.
        return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", value).lower()

    same_text = content(joined) == content(raw_text)
    if raw_text and not same_text:
        # Never drop or replace words when the sentence view disagrees with the
        # raw ASR text. Fall back to paragraphing the raw text.
        fallback = _split_text_paragraphs(raw_text, max_chars)
        return (
            [{"text": item, "start_ms": None, "end_ms": None} for item in fallback],
            "\n\n".join(fallback),
            False,
        )
    formatted = "\n\n".join(paragraph["text"] for paragraph in paragraphs)
    return paragraphs, formatted or raw_text, True


def _run_worker(tasks, settings, progress=print, debug=False):
    if not tasks:
        return {"status": "empty", "results": [], "device": settings["device"]}
    work = Path(__file__).resolve().parent / "data" / ".asr-work"
    work.mkdir(parents=True, exist_ok=True)
    manifest = work / "manifest.json"
    result_path = work / "result.json"
    manifest.write_text(
        json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if result_path.exists():
        result_path.unlink()

    total_audio = sum(float(task.get("duration") or 0) for task in tasks)
    timeout = min(
        max(
            settings["timeout_seconds"],
            int(total_audio * 6) + 300,
        ),
        4 * 60 * 60,
    )
    requested_devices = [settings["device"]]
    if settings["device"] != "cpu":
        requested_devices.append("cpu")
    payload = None
    for attempt, device in enumerate(requested_devices):
        cmd = [
            str(settings["python"]),
            "-B",
            str(ROOT / "asr_batch_worker.py"),
            "--manifest",
            str(manifest),
            "--output",
            str(result_path),
            "--model",
            str(settings["model"]),
            "--vad",
            str(settings["vad"]),
            "--punc",
            str(settings["punc"]),
            "--device",
            device,
            "--ncpu",
            str(settings["ncpu"]),
            "--batch-size-s",
            str(settings["batch_size_s"]),
        ]
        if settings.get("fp16"):
            cmd.append("--fp16")
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        progress(
            f"FunASR 正在处理 {len(tasks)} 条音频（device={device}，"
            f"模型首次加载通常需要 20–40 秒）……"
        )
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                env=env,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            progress(f"FunASR 超时（device={device}），停止等待。")
            continue
        stderr = proc.stderr.decode("utf-8", errors="replace")
        if debug or (proc.returncode and attempt == len(requested_devices) - 1):
            print(stderr[-4000:], file=sys.stderr)
        if result_path.is_file():
            try:
                payload = json.loads(result_path.read_text(encoding="utf-8"))
            except ValueError:
                payload = None
        if payload and payload.get("results"):
            return payload
        if payload and payload.get("status") != "failed" and not tasks:
            return payload
        if device != "cpu":
            progress(f"device={device} 未成功，自动回退到 CPU 重试。")
    if payload is None:
        raise RuntimeError("FunASR 没有生成可用的结果文件")
    if payload.get("status") == "failed":
        raise RuntimeError(payload.get("error") or "FunASR 模型加载失败")
    return payload


def _audio_failure_transcript(record, folder, error):
    return {
        "video_id": str(record.get("video_id") or ""),
        "title": str(record.get("title") or ""),
        "duration_seconds": record.get("duration"),
        "video_url": str(record.get("video_url") or record.get("url") or ""),
        "audio_file": str((folder / "audio.wav").resolve()),
        "audio_duration_seconds": None,
        "transcription_status": "audio_failed",
        "transcription_seconds": None,
        "transcription_rtf": None,
        "char_count": 0,
        "speech_start_seconds": None,
        "speech_end_seconds": None,
        "paragraph_count": 0,
        "paragraphs": [],
        "text": "",
        "transcript": "",
        "asr": {},
        "error": str(error),
    }


def _build_transcript(record, folder, worker_item, batch_info):
    raw_text = str(worker_item.get("text") or "").strip()
    sentences = worker_item.get("sentences") or []
    paragraphs, formatted, paragraphs_match = build_paragraphs(sentences, raw_text)
    sentence_items = _sentence_items(sentences)
    starts = [item["start"] for item in sentence_items if item.get("start") is not None]
    ends = [item["end"] for item in sentence_items if item.get("end") is not None]
    return {
        "video_id": str(record.get("video_id") or worker_item.get("video_id") or ""),
        "title": str(record.get("title") or ""),
        "duration_seconds": record.get("duration"),
        "video_url": str(record.get("video_url") or record.get("url") or ""),
        "audio_file": str(Path(worker_item.get("audio") or (folder / "audio.wav")).resolve()),
        "audio_duration_seconds": worker_item.get("audio_duration_seconds"),
        "transcription_status": worker_item.get("status") or "failed",
        "transcription_seconds": worker_item.get("transcription_seconds"),
        "transcription_rtf": worker_item.get("rtf"),
        "char_count": len(raw_text),
        "speech_start_seconds": round(min(starts) / 1000, 3) if starts else None,
        "speech_end_seconds": round(max(ends) / 1000, 3) if ends else None,
        "paragraph_count": len(paragraphs),
        "paragraphs": paragraphs,
        "text": raw_text,
        "transcript": formatted,
        "paragraphs_match_asr": paragraphs_match,
        "sentences": sentence_items,
        "asr": {
            "engine": "FunASR",
            "version": batch_info.get("funasr_version"),
            "device": batch_info.get("device"),
            "device_requested": batch_info.get("device_requested"),
            "model": batch_info.get("model"),
            "vad_model": batch_info.get("vad_model"),
            "punc_model": batch_info.get("punc_model"),
            "batch_size_s": batch_info.get("batch_size_s"),
            "fp16": batch_info.get("fp16"),
            "model_load_seconds": batch_info.get("model_load_seconds"),
        },
        "error": worker_item.get("error"),
    }


def _write_per_video(record, folder, transcript):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "transcript.json").write_text(
        json.dumps(transcript, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (folder / "transcript.txt").write_text(
        (transcript.get("transcript") or "") + ("\n" if transcript.get("transcript") else ""),
        encoding="utf-8",
    )


def _combined_record(transcript):
    return {
        "video_id": transcript.get("video_id"),
        "title": transcript.get("title"),
        "duration_seconds": transcript.get("duration_seconds"),
        "video_url": transcript.get("video_url"),
        "audio_file": transcript.get("audio_file"),
        "audio_duration_seconds": transcript.get("audio_duration_seconds"),
        "transcription_status": transcript.get("transcription_status"),
        "transcription_seconds": transcript.get("transcription_seconds"),
        "transcription_rtf": transcript.get("transcription_rtf"),
        "char_count": transcript.get("char_count"),
        "speech_start_seconds": transcript.get("speech_start_seconds"),
        "speech_end_seconds": transcript.get("speech_end_seconds"),
        "paragraph_count": transcript.get("paragraph_count"),
        "paragraphs": transcript.get("paragraphs"),
        "transcript": transcript.get("transcript"),
        "transcript_file": str((Path(transcript.get("audio_file") or "").parent / "transcript.txt").resolve())
        if transcript.get("audio_file")
        else None,
        "transcript_json": str((Path(transcript.get("audio_file") or "").parent / "transcript.json").resolve())
        if transcript.get("audio_file")
        else None,
        "error": transcript.get("error"),
    }


def _write_combined(records, output_root, batch_info):
    payload = {
        "generated_at": _now_iso(),
        "count": len(records),
        "batch": batch_info,
        "records": [_combined_record(record) for record in records],
    }
    (output_root / "transcripts.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (output_root / "transcripts.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "视频ID",
                "标题",
                "视频时长秒",
                "音频时长秒",
                "识别耗时秒",
                "RTF",
                "转写状态",
                "字数",
                "完整原文",
                "视频原文文件",
            ]
        )
        for record in records:
            writer.writerow(
                [
                    record.get("video_id", ""),
                    record.get("title", ""),
                    record.get("duration_seconds") or "",
                    record.get("audio_duration_seconds") or "",
                    record.get("transcription_seconds") if record.get("transcription_seconds") is not None else "",
                    record.get("transcription_rtf") if record.get("transcription_rtf") is not None else "",
                    record.get("transcription_status", ""),
                    record.get("char_count", ""),
                    record.get("transcript", ""),
                    record.get("transcript_file", ""),
                ]
            )


def write_full_view(output_root):
    """Join the detail records and their transcripts into one associated file."""
    output_root = Path(output_root)
    details_path = output_root / "details.json"
    if not details_path.is_file():
        return None
    merged = []
    for detail in _load_details(details_path):
        item = dict(detail)
        video_id = str(detail.get("video_id") or "")
        transcript_path = output_root / video_id / "transcript.json"
        if transcript_path.is_file():
            transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
            item.update(
                {
                    "transcript": transcript.get("transcript"),
                    "transcription_status": transcript.get("transcription_status"),
                    "transcription_seconds": transcript.get("transcription_seconds"),
                    "transcription_rtf": transcript.get("transcription_rtf"),
                    "audio_file": transcript.get("audio_file"),
                    "audio_duration_seconds": transcript.get("audio_duration_seconds"),
                    "speech_start_seconds": transcript.get("speech_start_seconds"),
                    "speech_end_seconds": transcript.get("speech_end_seconds"),
                    "transcript_file": str((output_root / video_id / "transcript.txt").resolve()),
                    "transcript_json": str(transcript_path.resolve()),
                }
            )
        else:
            item.update(
                {
                    "transcript": "",
                    "transcription_status": "missing",
                    "transcription_seconds": None,
                    "transcription_rtf": None,
                    "audio_file": None,
                    "audio_duration_seconds": None,
                    "speech_start_seconds": None,
                    "speech_end_seconds": None,
                    "transcript_file": None,
                    "transcript_json": None,
                }
            )
        merged.append(item)
    payload = {
        "generated_at": _now_iso(),
        "count": len(merged),
        "records": merged,
    }
    (output_root / "videos_full.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (output_root / "videos_full.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "视频ID",
                "标题",
                "作品描述",
                "作者昵称",
                "作者主页链接",
                "视频链接",
                "点赞数",
                "收藏数",
                "评论数",
                "分享数",
                "发布时间",
                "时长秒",
                "封面文件",
                "完整原文",
                "识别耗时秒",
                "RTF",
                "转写状态",
                "音频文件",
                "原文文件",
            ]
        )
        for item in merged:
            writer.writerow(
                [
                    item.get("video_id", ""),
                    item.get("title", ""),
                    item.get("description", ""),
                    item.get("author", ""),
                    item.get("author_homepage", ""),
                    item.get("video_url", ""),
                    item.get("like_count") if item.get("like_count") is not None else "",
                    item.get("save_count") if item.get("save_count") is not None else "",
                    item.get("comment_count") if item.get("comment_count") is not None else "",
                    item.get("share_count") if item.get("share_count") is not None else "",
                    item.get("published_at", ""),
                    item.get("duration", ""),
                    item.get("cover_file", ""),
                    item.get("transcript", ""),
                    item.get("transcription_seconds") if item.get("transcription_seconds") is not None else "",
                    item.get("transcription_rtf") if item.get("transcription_rtf") is not None else "",
                    item.get("transcription_status", ""),
                    item.get("audio_file") or "",
                    item.get("transcript_file") or "",
                ]
            )
    return output_root / "videos_full.json"


def transcribe_records(
    records,
    output_root,
    config,
    *,
    force_audio=False,
    device_override=None,
    progress=print,
    debug=False,
):
    settings = _asr_settings(config, device_override=device_override)
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    status_by_id = {}
    tasks = []
    for index, record in enumerate(records, 1):
        video_id = str(record.get("video_id") or "").strip()
        folder = output_root / video_id
        folder.mkdir(parents=True, exist_ok=True)
        progress(f"[{index}/{len(records)}] 准备音频 {video_id}")
        try:
            audio, audio_info = _prepare_audio(record, folder, force=force_audio)
            status_by_id[video_id] = {"audio": audio, "audio_info": audio_info}
            info = _wave_info(audio)
            tasks.append(
                {
                    "video_id": video_id,
                    "audio": str(audio.resolve()),
                    "duration": info["duration"],
                }
            )
            progress(
                f"    音频就绪：{info['duration']:.1f} 秒"
                + (f"（复用已下载音频）" if audio_info["reused"] else f"（下载+转换 {audio_info['download_seconds']} 秒）")
            )
        except Exception as exc:
            status_by_id[video_id] = {"audio_error": str(exc)}
            progress(f"    音频准备失败：{exc}")

    batch_info = {
        "device": settings["device"],
        "device_requested": settings["device"],
        "model": str(settings["model"]),
        "vad_model": str(settings["vad"]),
        "punc_model": str(settings["punc"]),
        "batch_size_s": settings["batch_size_s"],
        "fp16": settings["fp16"],
    }
    worker_payload = _run_worker(tasks, settings, progress=progress, debug=debug) if tasks else {"status": "empty", "results": [], "device": "cpu"}
    batch_info.update(
        {
            "status": worker_payload.get("status"),
            "device": worker_payload.get("device"),
            "device_requested": worker_payload.get("device_requested"),
            "model_load_seconds": worker_payload.get("model_load_seconds"),
            "fp16": worker_payload.get("fp16"),
            "funasr_version": worker_payload.get("funasr_version"),
            "gpu": worker_payload.get("gpu"),
            "tasks_total": worker_payload.get("tasks_total"),
            "tasks_done": worker_payload.get("tasks_done"),
        }
    )
    result_by_id = {
        str(item.get("video_id")): item for item in (worker_payload.get("results") or [])
    }
    transcripts = []
    for record in records:
        video_id = str(record.get("video_id") or "")
        folder = output_root / video_id
        if video_id in status_by_id and status_by_id[video_id].get("audio_error"):
            transcript = _audio_failure_transcript(
                record, folder, status_by_id[video_id]["audio_error"]
            )
        elif video_id in result_by_id:
            transcript = _build_transcript(record, folder, result_by_id[video_id], batch_info)
        else:
            transcript = _audio_failure_transcript(
                record, folder, "FunASR 没有返回这条视频的结果"
            )
            transcript["transcription_status"] = "failed"
        _write_per_video(record, folder, transcript)
        transcripts.append(transcript)
        progress(
            f"    {video_id}：{transcript['transcription_status']}，"
            f"{transcript['char_count']} 字，"
            f"{transcript['transcription_seconds'] if transcript['transcription_seconds'] is not None else '-'} 秒"
        )
    _write_combined(transcripts, output_root, batch_info)
    return transcripts, batch_info


def _load_details(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    records = data.get("records") if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise RuntimeError("详情文件必须是 details.json 或记录数组")
    return records


def _build_parser():
    parser = argparse.ArgumentParser(
        description="用 yt-dlp 下载音频并用 FunASR 在本地转写（保留完整口播原文）。"
    )
    parser.add_argument("--details", default="data/video-details/details.json", help="视频详情 JSON")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 条")
    parser.add_argument("--output", default=None, help="输出根目录；默认与详情 JSON 同目录")
    parser.add_argument("--force-audio", action="store_true", help="忽略已有 audio.wav，重新用 yt-dlp 下载")
    parser.add_argument("--device", default=None, help="auto / cpu / cuda:0；默认读取配置，通常为 auto")
    parser.add_argument("--debug", action="store_true", help="显示 FunASR worker 的日志")
    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = _build_parser().parse_args(argv)
    details_path = Path(args.details)
    records = _load_details(details_path)
    if args.limit is not None:
        if args.limit < 1:
            print("错误：--limit 必须大于 0", file=sys.stderr)
            return 1
        records = records[: args.limit]
    output_root = Path(args.output) if args.output else details_path.resolve().parent
    try:
        transcripts, batch_info = transcribe_records(
            records,
            output_root,
            _load_config(),
            force_audio=args.force_audio,
            device_override=args.device,
            progress=print,
            debug=args.debug,
        )
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    completed = sum(1 for item in transcripts if item["transcription_status"] == "completed")
    total_seconds = sum(
        item.get("transcription_seconds") or 0 for item in transcripts
    )
    print(
        f"完成：{completed}/{len(transcripts)} 条完成；识别推理合计 {total_seconds:.1f} 秒；"
        f"模型加载 {batch_info.get('model_load_seconds') or 0:.1f} 秒；"
        f"device={batch_info.get('device')}"
    )
    print(f"数据目录：{output_root}")
    full_view = write_full_view(output_root)
    if full_view:
        print(f"关联数据：{full_view}")
    return 0 if completed == len(transcripts) else 2


if __name__ == "__main__":
    raise SystemExit(main())
