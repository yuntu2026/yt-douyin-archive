"""Incrementally transcribe audio with one long-lived FunASR model.

The parent process sends JSON lines on stdin and reads sentinel lines on
stdout. Each task writes its full result to ``result_path`` and is
acknowledged with ``@@RESULT <rid>``. Model and library logs may appear on
stdout as unrelated lines; the parent ignores lines without the ``@@``
prefix. Run this file with the configured FunASR Python interpreter.
"""

import argparse
import json
import sys
import time
import traceback
import wave
from pathlib import Path


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "tolist"):
        return _jsonable(value.tolist())
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _wav_duration(path):
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        return wav.getnframes() / rate if rate else 0.0


def _device(requested):
    import torch

    if requested == "auto":
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    if requested.startswith("cuda") and not torch.cuda.is_available():
        return "cpu"
    return requested


def _send(kind, payload):
    print("@@%s %s" % (kind, json.dumps(payload, ensure_ascii=False)), flush=True)


def _parser():
    parser = argparse.ArgumentParser(description="Incremental FunASR worker")
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--vad", required=True, type=Path)
    parser.add_argument("--punc", required=True, type=Path)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--ncpu", type=int, default=4)
    parser.add_argument("--batch-size-s", type=int, default=60)
    parser.add_argument("--fp16", action="store_true")
    return parser


def main():
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _parser().parse_args()
    for path in (args.model, args.vad, args.punc):
        if not path.is_dir():
            _send("FATAL", {"error": f"missing model directory: {path}"})
            return 2
    device = _device(args.device)
    prepared = {
        "device_requested": args.device,
        "device": device,
        "model": str(args.model),
        "vad_model": str(args.vad),
        "punc_model": str(args.punc),
        "batch_size_s": args.batch_size_s,
        "fp16": bool(args.fp16 and device.startswith("cuda")),
    }
    try:
        import funasr
        from funasr import AutoModel
    except Exception as exc:
        _send("FATAL", {"error": f"无法导入 FunASR：{exc}"})
        return 1
    prepared["funasr_version"] = getattr(funasr, "__version__", None)
    if device.startswith("cuda"):
        try:
            import torch

            prepared["gpu"] = torch.cuda.get_device_name(0)
        except Exception:
            prepared["gpu"] = None
    started = time.perf_counter()
    try:
        model = AutoModel(
            model=str(args.model),
            vad_model=str(args.vad),
            punc_model=str(args.punc),
            device=device,
            ncpu=args.ncpu,
            disable_update=True,
            trust_remote_code=False,
            disable_pbar=True,
            fp16=prepared["fp16"],
        )
    except Exception as exc:
        traceback.print_exc()
        _send("FATAL", {"error": f"加载 FunASR 模型失败：{exc}"})
        return 1
    prepared["model_load_seconds"] = round(time.perf_counter() - started, 3)
    _send("READY", prepared)
    print(
        f"模型已加载：device={device}，耗时 {prepared['model_load_seconds']:.1f}s",
        file=sys.stderr,
        flush=True,
    )
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if line == "__QUIT__":
            break
        try:
            task = json.loads(line)
            rid = str(task.get("rid") or "")
            video_id = str(task.get("video_id") or "")
            audio = Path(task["audio"])
            result_path = Path(task["result_path"])
            result = {
                "rid": rid,
                "video_id": video_id,
                "status": "failed",
                "audio": str(audio),
                "audio_duration_seconds": None,
                "transcription_seconds": None,
                "rtf": None,
                "text": "",
                "sentences": [],
                "error": None,
            }
            try:
                duration = _wav_duration(audio)
                result["audio_duration_seconds"] = round(duration, 3)
                task_started = time.perf_counter()
                output = model.generate(
                    input=str(audio),
                    batch_size_s=args.batch_size_s,
                    sentence_timestamp=True,
                )
                elapsed = time.perf_counter() - task_started
                item = output[0] if output else {}
                text = str(item.get("text") or "").strip()
                sentences = _jsonable(item.get("sentence_info") or [])
                result.update(
                    status="completed" if text else "no_speech",
                    transcription_seconds=round(elapsed, 3),
                    rtf=round(elapsed / duration, 4) if duration else None,
                    text=text,
                    sentences=sentences,
                )
            except Exception as exc:
                result["error"] = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            _write_json(result_path, result)
            _send("RESULT", {"rid": rid})
        except Exception as exc:
            traceback.print_exc()
            try:
                rid = str(json.loads(line).get("rid") or "") if line.startswith("{") else ""
            except Exception:
                rid = ""
            _send("FATAL", {"error": f"协议解析或任务执行失败：{exc}", "rid": rid})
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
