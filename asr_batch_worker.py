"""Batch FunASR worker used by the local Douyin transcription pipeline.

Run this file with the FunASR Python interpreter configured for the project.
It loads the model once, then transcribes every WAV in the manifest. Keeping
model loading out of the per-video loop matters: cold start is significant.
"""

import argparse
import json
import os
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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def _wav_duration(path):
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        return wav.getnframes() / rate if rate else 0.0


def _resolve_device(requested):
    import torch

    if requested == "auto":
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    if requested.startswith("cuda") and not torch.cuda.is_available():
        return "cpu"
    return requested


def _build_parser():
    parser = argparse.ArgumentParser(description="FunASR batch transcription worker")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--vad", required=True, type=Path)
    parser.add_argument("--punc", required=True, type=Path)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--ncpu", type=int, default=4)
    parser.add_argument("--batch-size-s", type=int, default=60)
    parser.add_argument("--fp16", action="store_true")
    return parser


def main():
    args = _build_parser().parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    tasks = manifest.get("tasks") if isinstance(manifest, dict) else manifest
    if not isinstance(tasks, list):
        raise SystemExit("manifest must contain a tasks array")
    for path in (args.model, args.vad, args.punc):
        if not path.is_dir():
            raise SystemExit(f"missing model directory: {path}")

    device = _resolve_device(args.device)
    payload = {
        "status": "loading",
        "device_requested": args.device,
        "device": device,
        "model": str(args.model),
        "vad_model": str(args.vad),
        "punc_model": str(args.punc),
        "batch_size_s": args.batch_size_s,
        "ncpu": args.ncpu,
        "fp16": bool(args.fp16 and device.startswith("cuda")),
        "model_load_seconds": None,
        "tasks_total": len(tasks),
        "tasks_done": 0,
        "results": [],
    }
    _write_json(args.output, payload)

    try:
        import funasr
        from funasr import AutoModel
    except Exception as exc:
        payload.update(status="failed", error=f"无法导入 FunASR：{exc}")
        _write_json(args.output, payload)
        print(payload["error"], file=sys.stderr, flush=True)
        return 1
    payload["funasr_version"] = getattr(funasr, "__version__", None)
    if device.startswith("cuda"):
        try:
            import torch

            payload["gpu"] = torch.cuda.get_device_name(0)
        except Exception:
            payload["gpu"] = None

    load_started = time.perf_counter()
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
            fp16=payload["fp16"],
        )
    except Exception as exc:
        payload.update(status="failed", error=f"加载 FunASR 模型失败：{exc}")
        _write_json(args.output, payload)
        print(payload["error"], file=sys.stderr, flush=True)
        traceback.print_exc()
        return 1
    payload["model_load_seconds"] = round(time.perf_counter() - load_started, 3)
    payload["status"] = "running"
    _write_json(args.output, payload)
    print(
        f"模型已加载：device={device}，加载耗时 {payload['model_load_seconds']:.1f}s",
        file=sys.stderr,
        flush=True,
    )

    for index, task in enumerate(tasks, 1):
        video_id = str(task.get("video_id") or "")
        audio = Path(task["audio"])
        result = {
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
            started = time.perf_counter()
            output = model.generate(
                input=str(audio),
                batch_size_s=args.batch_size_s,
                sentence_timestamp=True,
            )
            elapsed = time.perf_counter() - started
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
            print(
                f"[{index}/{len(tasks)}] {video_id} 完成：{len(text)} 字，{elapsed:.1f}s"
                f"（RTF {result['rtf']}）",
                file=sys.stderr,
                flush=True,
            )
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
            print(f"[{index}/{len(tasks)}] {video_id} 失败：{result['error']}", file=sys.stderr, flush=True)
            traceback.print_exc()
        payload["results"].append(result)
        payload["tasks_done"] = index
        _write_json(args.output, payload)

    failed = sum(1 for item in payload["results"] if item["status"] == "failed")
    payload["status"] = "completed" if failed == 0 else "partial"
    _write_json(args.output, payload)
    print(
        f"FunASR 批次结束：{len(tasks) - failed}/{len(tasks)} 条成功；"
        f"模型加载 {payload['model_load_seconds']:.1f}s",
        file=sys.stderr,
        flush=True,
    )
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
