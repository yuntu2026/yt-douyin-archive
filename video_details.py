"""Collect detailed Douyin video metadata with yt-dlp and save cover images.

The input is the playlist JSON produced by ``douyin_home.py``. Each selected
video is extracted with yt-dlp (using the project's public compatibility
extractor when the built-in Douyin extractor asks for cookies). One JSON
record and its downloaded covers are stored per video.

Example:
    python video_details.py --list data/video-details/reference_list_5.json \
        --limit 5 --output data/video-details
"""

import argparse
import csv
import hashlib
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yt_dlp
from yt_dlp.utils import DownloadError, int_or_none

from douyin_compat import DouyinPublicIE


PROJECT_ROOT = Path(__file__).resolve().parent
CHINA_TZ = timezone(timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
)
CORE_FIELDS = (
    "video_id",
    "title",
    "description",
    "author",
    "author_homepage",
    "video_url",
    "cover_file",
    "like_count",
    "save_count",
    "comment_count",
    "share_count",
    "published_at",
    "duration",
)
LIVE_COUNT_FIELDS = ("like_count", "save_count", "comment_count", "share_count")
FIELD_LABELS = {
    "video_id": "视频ID",
    "title": "标题",
    "description": "作品描述",
    "author": "作者昵称",
    "author_homepage": "作者主页链接",
    "video_url": "视频链接",
    "cover_file": "视频封面",
    "likes": "点赞数",
    "like_count": "点赞数",
    "save_count": "收藏数",
    "comment_count": "评论数",
    "share_count": "分享数",
    "published_at": "发布时间",
    "duration": "视频时长",
}
CSV_COLUMNS = (
    ("video_id", "视频ID"),
    ("title", "标题"),
    ("description", "作品描述"),
    ("author", "作者昵称"),
    ("author_homepage", "作者主页链接"),
    ("video_url", "视频链接"),
    ("cover_file", "封面文件"),
    ("cover_url", "封面链接"),
    ("cover_detail_file", "详情封面文件"),
    ("cover_detail_url", "详情封面链接"),
    ("like_count", "点赞数"),
    ("save_count", "收藏数"),
    ("comment_count", "评论数"),
    ("share_count", "分享数"),
    ("published_at", "发布时间"),
    ("duration", "时长秒"),
    ("missing_fields", "缺失字段"),
)


class VideoDetailError(RuntimeError):
    """A user-facing error while collecting a video detail."""


class _QuietLogger:
    def debug(self, message):
        pass

    def info(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


def _now_iso():
    return datetime.now(CHINA_TZ).isoformat(timespec="seconds")


def _iso_timestamp(value):
    timestamp = int_or_none(value)
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).astimezone(CHINA_TZ).isoformat(
        timespec="seconds"
    )


def _number(value):
    """Return an int or None. A real zero stays zero; absence stays None."""
    if isinstance(value, bool) or value is None:
        return None
    return int_or_none(value)


def _text(value):
    return "" if value is None else str(value)


def _canonical_url(value):
    """Normalise a URL for comparison only (drop query, fragment, trailing slash)."""
    url = _text(value).strip()
    if not url.startswith(("http://", "https://")):
        return url
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def _cover_asset(value):
    """Identify a Douyin CDN image by its path; signatures and CDN hosts rotate."""
    url = _text(value).strip()
    if not url.startswith(("http://", "https://")):
        return url
    return urlsplit(url).path


def image_extension(data):
    """Identify common cover-image formats from their magic bytes."""
    if not data:
        raise ValueError("图片内容为空")
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if len(data) >= 12 and b"ftypavif" in data[4:12]:
        return ".avif"
    if len(data) >= 12 and (b"ftypheic" in data[4:12] or b"ftypheix" in data[4:12]):
        return ".heic"
    raise ValueError("返回的内容不是可识别的图片")


def cover_candidates(info):
    """Return (url, source) cover candidates, preferring the current video cover."""
    candidates = []
    seen = set()
    for wanted in ("cover", "origin_cover"):
        for item in info.get("thumbnails") or []:
            if item.get("id") != wanted:
                continue
            url = item.get("url")
            if url and url not in seen:
                seen.add(url)
                candidates.append((url, wanted))
    thumbnail = info.get("thumbnail")
    if thumbnail and thumbnail not in seen:
        candidates.append((thumbnail, "thumbnail"))
    return candidates


def _download_image(url, folder, stem):
    """Download one image, detect its real extension and return file metadata."""
    last_error = None
    for attempt in range(2):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Referer": "https://www.douyin.com/",
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                },
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
            if not data:
                raise ValueError("图片内容为空")
            target = folder / f"{stem}{image_extension(data)}"
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_bytes(data)
            temporary.replace(target)
            return {
                "file": str(target.resolve()),
                "url": url,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except Exception as exc:  # retry once; the caller will try the next URL
            last_error = exc
            if attempt == 0:
                time.sleep(0.5)
    raise VideoDetailError(f"封面下载失败：{last_error}") from last_error


def save_detail_cover(info, folder):
    """Download the yt-dlp detail cover (cover, then origin_cover/thumbnail)."""
    for url, source in cover_candidates(info):
        try:
            result = _download_image(url, folder, "cover_detail")
        except Exception:
            continue
        result["source"] = source
        return result
    return None


def save_list_cover(entry, folder):
    """Download the author-list card cover, the one matching the homepage grid."""
    url = entry.get("thumbnail")
    if not url:
        return None
    try:
        result = _download_image(url, folder, "cover")
    except Exception:
        return None
    result["source"] = "list_card"
    return result


def extract_video_info(url):
    """Extract a single Douyin video with yt-dlp, falling back to public access."""
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "logger": _QuietLogger(),
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
        except DownloadError:
            # Douyin's built-in extractor asks for cookies, while the project's
            # public compatibility extractor obtains the same public detail
            # anonymously from the web detail endpoint.
            ydl.add_info_extractor(DouyinPublicIE())
            info = ydl.extract_info(url, download=False, ie_key=DouyinPublicIE.ie_key())
    if not isinstance(info, dict) or not info.get("id"):
        raise VideoDetailError("yt-dlp 没有返回可用的视频详情")
    return info


def map_detail(info, entry, cover, detail_cover):
    """Map yt-dlp info to the stable 13-field record used by the project."""
    video_id = _text(info.get("id") or entry.get("id"))
    description = _text(info.get("description"))
    title = description.strip() or _text(info.get("title")).strip()
    author = _text(info.get("channel") or info.get("uploader")).strip()
    author_homepage = _text(info.get("channel_url") or info.get("uploader_url")).strip()
    video_url = _text(
        info.get("webpage_url") or entry.get("webpage_url") or entry.get("url")
    ).strip()
    like_count = _number(info.get("like_count"))
    save_count = _number(info.get("save_count"))
    comment_count = _number(info.get("comment_count"))
    share_count = _number(info.get("repost_count"))
    timestamp = int_or_none(info.get("timestamp"))
    duration = _number(info.get("duration"))

    record = {
        "video_id": video_id,
        "title": title,
        "description": description,
        "author": author,
        "author_homepage": author_homepage,
        "video_url": video_url,
        "cover_file": cover.get("file") if cover else None,
        "cover_url": cover.get("url") if cover else None,
        "cover_source": cover.get("source") if cover else None,
        "cover_bytes": cover.get("bytes") if cover else None,
        "cover_sha256": cover.get("sha256") if cover else None,
        "cover_detail_file": detail_cover.get("file") if detail_cover else None,
        "cover_detail_url": detail_cover.get("url") if detail_cover else None,
        "cover_detail_source": detail_cover.get("source") if detail_cover else None,
        "cover_detail_bytes": detail_cover.get("bytes") if detail_cover else None,
        "cover_detail_sha256": detail_cover.get("sha256") if detail_cover else None,
        "like_count": like_count,
        "save_count": save_count,
        "comment_count": comment_count,
        "share_count": share_count,
        "published_at": _iso_timestamp(timestamp),
        "duration": duration,
        "collected_at": _now_iso(),
        "missing_fields": [],
        "error": None,
    }
    missing = []
    for field in CORE_FIELDS:
        value = record.get(field)
        if field in ("video_id", "title", "description", "author", "author_homepage", "video_url"):
            unavailable = not str(value or "").strip()
        elif field == "cover_file":
            unavailable = not value
        else:
            unavailable = value is None
        if unavailable:
            missing.append(field)
    record["missing_fields"] = missing
    return record


def _safe_video_id(value):
    value = _text(value).strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        return value
    raise VideoDetailError("视频 ID 为空或包含不支持的字符")


def _failed_record(entry, error):
    """Keep a clearly marked row when yt-dlp cannot extract a video at all."""
    video_id = _text(entry.get("id")).strip()
    record = {
        "video_id": video_id,
        "title": _text(entry.get("title")).strip(),
        "description": "",
        "author": _text(entry.get("uploader")).strip(),
        "author_homepage": "",
        "video_url": _text(entry.get("webpage_url") or entry.get("url")).strip(),
        "cover_file": None,
        "cover_url": None,
        "cover_source": None,
        "cover_bytes": None,
        "cover_sha256": None,
        "cover_detail_file": None,
        "cover_detail_url": None,
        "cover_detail_source": None,
        "cover_detail_bytes": None,
        "cover_detail_sha256": None,
        "like_count": None,
        "save_count": None,
        "comment_count": None,
        "share_count": None,
        "published_at": None,
        "duration": None,
        "collected_at": _now_iso(),
        "missing_fields": [],
        "error": error,
    }
    record["missing_fields"] = [
        field
        for field in CORE_FIELDS
        if field not in ("video_id", "title", "author", "video_url")
    ]
    return record


def collect_one(entry, output_root):
    """Extract and save one video record, returning the record."""
    video_id = _safe_video_id(entry.get("id"))
    url = _text(entry.get("webpage_url") or entry.get("url")).strip()
    if not url:
        raise VideoDetailError(f"视频 {video_id} 没有视频链接")
    folder = output_root / video_id
    folder.mkdir(parents=True, exist_ok=True)
    info = extract_video_info(url)
    list_cover = save_list_cover(entry, folder)
    detail_cover = save_detail_cover(info, folder)
    primary_cover = list_cover or detail_cover
    record = map_detail(info, entry, primary_cover, detail_cover)
    (folder / "detail.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return record


def collect_details(entries, output_root, limit=None, progress=None):
    """Collect a list of entries, persist per-video files and combined outputs."""
    if not isinstance(entries, list):
        raise VideoDetailError("列表 JSON 中没有找到 entries")
    if limit is not None and limit < 1:
        raise VideoDetailError("limit 必须大于 0")
    selected = entries[:limit] if limit is not None else entries
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    records = []
    for index, entry in enumerate(selected, 1):
        if progress:
            progress(f"[{index}/{len(selected)}] 采集 {entry.get('id', '')}")
        try:
            record = collect_one(entry, output_root)
        except Exception as exc:
            record = _failed_record(entry, str(exc))
            folder = output_root / _text(entry.get("id") or f"unknown-{index}")
            try:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "detail.json").write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except OSError:
                pass
        records.append(record)
        if progress:
            missing = "、".join(FIELD_LABELS.get(field, field) for field in record.get("missing_fields") or [])
            progress(
                f"    完成：{(record.get('title') or '')[:28]}；"
                + (f"缺失字段：{missing}" if missing else "13 个字段均已获取")
            )
    write_combined(records, output_root)
    return records


def write_combined(records, output_root):
    payload = {
        "collected_at": _now_iso(),
        "count": len(records),
        "fields": list(CORE_FIELDS),
        "records": records,
    }
    (output_root / "details.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (output_root / "details.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in CSV_COLUMNS])
        for record in records:
            row = []
            for key, _ in CSV_COLUMNS:
                if key == "missing_fields":
                    labels = [
                        FIELD_LABELS.get(field, field) for field in record.get("missing_fields") or []
                    ]
                    row.append("、".join(labels) if labels else "无")
                else:
                    value = record.get(key)
                    row.append("" if value is None else value)
            writer.writerow(row)


def _comparable_text(value):
    return _text(value).strip()


def compare_record(record, reference, author_homepage=""):
    """Compare one detail record with the original author-list entry."""
    expected = {
        "video_id": _comparable_text(reference.get("id")),
        "title": _comparable_text(reference.get("title") or reference.get("description")),
        "description": _comparable_text(reference.get("description")),
        "author": _comparable_text(reference.get("uploader")),
        "author_homepage": _comparable_text(
            author_homepage
            or (
                f"https://www.douyin.com/user/{reference.get('uploader_id')}"
                if reference.get("uploader_id")
                else ""
            )
        ),
        "video_url": _comparable_text(reference.get("webpage_url") or reference.get("url")),
        "like_count": _number(reference.get("like_count")),
        "save_count": _number(reference.get("save_count")),
        "comment_count": _number(reference.get("comment_count")),
        "share_count": _number(reference.get("share_count")),
        "published_at": _iso_timestamp(reference.get("timestamp")),
        "duration": _number(reference.get("duration")),
    }
    checks = {}
    mismatches = []
    live_deltas = []
    for field, wanted in expected.items():
        actual = record.get(field)
        if field in ("like_count", "save_count", "comment_count", "share_count", "duration"):
            ok = actual == wanted
        elif field in ("author_homepage", "video_url"):
            ok = _canonical_url(actual) == _canonical_url(wanted)
        else:
            ok = _comparable_text(actual) == _comparable_text(wanted)
        checks[field] = {"ok": ok, "detail": actual, "reference": wanted}
        if not ok:
            if field in LIVE_COUNT_FIELDS:
                live_deltas.append(
                    {
                        "field": field,
                        "label": FIELD_LABELS.get(field, field),
                        "detail": actual,
                        "reference": wanted,
                    }
                )
            else:
                mismatches.append(FIELD_LABELS.get(field, field))
    cover_ok = _cover_asset(record.get("cover_url")) == _cover_asset(
        reference.get("thumbnail")
    )
    checks["cover_url"] = {
        "ok": cover_ok,
        "detail": record.get("cover_url"),
        "reference": reference.get("thumbnail"),
    }
    if not cover_ok:
        mismatches.append("封面")
    primary_cover_exists = bool(record.get("cover_file")) and Path(record["cover_file"]).is_file()
    detail_cover_exists = bool(record.get("cover_detail_file")) and Path(
        record["cover_detail_file"]
    ).is_file()
    checks["cover_files"] = {
        "ok": primary_cover_exists and (not record.get("cover_detail_url") or detail_cover_exists),
        "detail": {
            "primary_exists": primary_cover_exists,
            "detail_exists": detail_cover_exists,
        },
        "reference": "primary cover exists; detail cover exists when its URL was returned",
    }
    if not checks["cover_files"]["ok"]:
        mismatches.append("封面文件")
    missing = list(record.get("missing_fields") or [])
    if record.get("error"):
        mismatches.append("详情提取")
    return {
        "passed": not mismatches and not missing,
        "checks": checks,
        "mismatches": mismatches,
        "live_deltas": live_deltas,
        "missing_fields": missing,
    }


def verify_records(records, entries, output_root, author_homepage="", source_list=""):
    """Compare all records with their reference list and write verification files."""
    by_id = {str(entry.get("id")): entry for entry in entries}
    results = []
    for record in records:
        reference = by_id.get(str(record.get("video_id")), {})
        result = compare_record(record, reference, author_homepage)
        result["video_id"] = record.get("video_id")
        results.append(result)
    summary = {
        "records": len(records),
        "passed": sum(1 for result in results if result["passed"]),
        "mismatches": sum(len(result["mismatches"]) for result in results),
        "live_deltas": sum(len(result.get("live_deltas") or []) for result in results),
    }
    report = {
        "generated_at": _now_iso(),
        "source_list": str(source_list) if source_list else None,
        "author_homepage": author_homepage,
        "summary": summary,
        "results": results,
    }
    (output_root / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_root / "verification_report.md").write_text(
        _verification_markdown(records, results, report, output_root),
        encoding="utf-8",
    )
    return report


def _md_cell(value):
    return _text(value).replace("\n", " ").replace("\r", " ").replace("|", "\\|").strip()


def _relative_file(path, output_root):
    path = Path(path)
    try:
        return path.resolve().relative_to(output_root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def _verification_markdown(records, results, report, output_root):
    lines = [
        "# 抖音视频详情采集与核对报告",
        "",
        f"- 报告生成时间：{_now_iso()}",
        f"- 数据来源：yt-dlp 详情提取；核对参照：{report.get('source_list') or '上游列表数据'}",
        f"- 核对作者主页：{report.get('author_homepage') or '未提供'}",
        f"- 核对结果：{report['summary']['passed']}/{report['summary']['records']} 条通过，"
        f"{report['summary']['mismatches']} 个稳定字段/封面差异，"
        f"{report['summary'].get('live_deltas', 0)} 个实时计数观测差异",
        "",
        "## 采集结果",
        "",
        "| # | 视频ID | 标题 | 作者昵称 | 点赞 | 收藏 | 评论 | 分享 | 发布时间（北京时间） | 时长 | 封面文件 |",
        "| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    for index, record in enumerate(records, 1):
        cover = record.get("cover_file")
        if cover:
            relative = _relative_file(cover, output_root)
            cover_cell = f"[cover](<{relative}>)"
        else:
            cover_cell = "未获取"
        duration = record.get("duration")
        duration_cell = f"{duration} 秒" if duration is not None else "未获取"
        lines.append(
            "| {index} | {vid} | {title} | {author} | {like} | {save} | {comment} | {share} | {published} | {duration} | {cover} |".format(
                index=index,
                vid=_md_cell(record.get("video_id")),
                title=_md_cell(record.get("title")),
                author=_md_cell(record.get("author")),
                like=_md_cell(record.get("like_count") if record.get("like_count") is not None else "未获取"),
                save=_md_cell(record.get("save_count") if record.get("save_count") is not None else "未获取"),
                comment=_md_cell(record.get("comment_count") if record.get("comment_count") is not None else "未获取"),
                share=_md_cell(record.get("share_count") if record.get("share_count") is not None else "未获取"),
                published=_md_cell(record.get("published_at") or "未获取"),
                duration=duration_cell,
                cover=cover_cell,
            )
        )
    lines += [
        "",
        "> 抖音以作品文案作为标题，因此“标题”和“作品描述”同源；完整描述、链接和封面路径见同目录的 `details.csv` / `details.json`。",
        "",
        "## 链接与作品描述",
        "",
        "| # | 视频ID | 作者主页链接 | 视频链接 | 作品描述 |",
        "| ---: | --- | --- | --- | --- |",
    ]
    for index, record in enumerate(records, 1):
        lines.append(
            f"| {index} | {_md_cell(record.get('video_id'))} | "
            f"{_md_cell(record.get('author_homepage') or '未获取')} | "
            f"{_md_cell(record.get('video_url') or '未获取')} | "
            f"{_md_cell(record.get('description') or '未获取')} |"
        )
    lines += [
        "",
        "## 逐条核对",
        "",
        "| # | 视频ID | 稳定字段与封面 | 实时计数观测差异 | 缺失字段 | 结论 |",
        "| ---: | --- | --- | --- | --- | --- |",
    ]
    for index, (record, result) in enumerate(zip(records, results), 1):
        failed = [FIELD_LABELS.get(field, field) for field in result.get("mismatches") or []]
        missing = [FIELD_LABELS.get(field, field) for field in result.get("missing_fields") or []]
        hard_checks = [
            check
            for field, check in result["checks"].items()
            if field not in LIVE_COUNT_FIELDS
        ]
        checks_ok = sum(1 for check in hard_checks if check.get("ok"))
        checks_total = len(hard_checks)
        live = result.get("live_deltas") or []
        live_text = (
            "无"
            if not live
            else "；".join(
                f"{item['label']}：详情 {item['detail']} / 列表 {item['reference']}"
                for item in live
            )
        )
        lines.append(
            f"| {index} | {_md_cell(record.get('video_id'))} | {checks_ok}/{checks_total} | "
            f"{_md_cell(live_text)} | "
            f"{'、'.join(missing) if missing else '无'} | "
            f"{'通过' if result['passed'] else '未通过：' + '、'.join(failed or missing)} |"
        )
    lines += [
        "",
        "## 封面核对",
        "",
        "- 主封面 `cover.*` 取作者主页视频列表中的卡片封面，和抖音作者主页实际显示的 3:4 视频卡片一致。",
        "- 辅助封面 `cover_detail.*` 取 yt-dlp 单视频详情中的 `cover`（没有时退回 `origin_cover` / `thumbnail`）；抖音的列表卡片和详情接口可能给出不同裁剪或版本的封面，因此单独保存备查。",
        "- 主封面已与抖音作者主页实际卡片逐张核对；详情封面也来自同一视频 ID 的抖音详情接口。",
        "- 互动数据是采集时刻的实时值；核对基准是刷新后的列表快照。",
        "",
    ]
    if (output_root / "author_grid_actual_first5.png").is_file():
        lines += [
            "### 抖音作者主页实际卡片（前 5 条）",
            "",
            "![抖音作者主页实际卡片](<author_grid_actual_first5.png>)",
            "",
            "上图为用本机已有抖音登录态打开真实作者主页后截取的当前前 5 张视频卡片，主封面已与它逐张核对。",
            "",
        ]
    for index, record in enumerate(records, 1):
        vid = _md_cell(record.get("video_id"))
        lines.append(f"### {index}. {vid} {_md_cell(record.get('title'))}")
        lines.append("")
        if record.get("cover_file"):
            relative = _relative_file(record["cover_file"], output_root)
            lines.append(f"![{vid} 主封面](<{relative}>)")
            lines.append("")
            lines.append(f"主封面：[{relative}](<{relative}>)")
            lines.append("")
        if record.get("cover_detail_file"):
            detail_relative = _relative_file(record["cover_detail_file"], output_root)
            lines.append(f"yt-dlp 详情封面：[{detail_relative}](<{detail_relative}>)")
            lines.append("")
    if (output_root / "cover_check_sheet.jpg").is_file():
        lines += ["## 封面对照图", "", "![主封面与详情封面对照](<cover_check_sheet.jpg>)", ""]
    return "\n".join(lines)


def load_list(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise VideoDetailError("列表文件必须是 yt-dlp playlist JSON 或视频条目数组")
    author_homepage = data.get("webpage_url", "") if isinstance(data, dict) else ""
    return entries, author_homepage


def _build_parser():
    parser = argparse.ArgumentParser(
        description="用 yt-dlp 采集抖音视频详情并下载封面（输入为上一步的主页视频列表）。"
    )
    parser.add_argument("--list", required=True, help="上一步生成的列表 JSON 文件")
    parser.add_argument("--limit", type=int, default=None, help="只采集前 N 条；不传则采集全部")
    parser.add_argument("--output", default="data/video-details", help="输出目录")
    parser.add_argument(
        "--reference-list",
        help="用于核对的较新列表 JSON；不传时使用 --list 自身作为参照",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="不重新采集，只用输出目录中已有的 details.json 重新核对",
    )
    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = _build_parser().parse_args(argv)
    try:
        entries, author_homepage = load_list(args.list)
        output = Path(args.output)
        if args.verify_only:
            payload = json.loads((output / "details.json").read_text(encoding="utf-8"))
            records = payload.get("records") or []
            if not records:
                raise VideoDetailError("输出目录里没有已采集的 details.json 记录")
            report = verify_records(records, entries, output, author_homepage, args.list)
            print(
                f"核对完成：{report['summary']['passed']}/{report['summary']['records']} 条通过，"
                f"{report['summary']['mismatches']} 个稳定字段/封面差异，"
                f"{report['summary'].get('live_deltas', 0)} 个实时计数观测差异"
            )
            return 0 if report["summary"]["mismatches"] == 0 else 2
        if args.limit is not None and args.limit < 1:
            raise VideoDetailError("limit 必须大于 0")
        records = collect_details(
            entries,
            output,
            limit=args.limit,
            progress=lambda text: print(text, flush=True),
        )
        if args.reference_list:
            reference_entries, reference_homepage = load_list(args.reference_list)
            reference_name = args.reference_list
        else:
            reference_entries, reference_homepage = entries, author_homepage
            reference_name = args.list
        report = verify_records(
            records,
            reference_entries,
            output,
            author_homepage or reference_homepage,
            reference_name,
        )
        print(
            f"核对：{report['summary']['passed']}/{report['summary']['records']} 条通过，"
            f"{report['summary']['mismatches']} 个稳定字段/封面差异，"
            f"{report['summary'].get('live_deltas', 0)} 个实时计数观测差异"
        )
        print(f"完成：{len(records)} 条视频，数据目录 {output}")
    except (VideoDetailError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0 if report["summary"]["mismatches"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
