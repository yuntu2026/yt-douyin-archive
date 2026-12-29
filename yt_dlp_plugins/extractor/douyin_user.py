"""yt-dlp extractor for a Douyin author's public video list.

yt-dlp 2026.12.12 can extract a single Douyin video, but it has no extractor for
``https://www.douyin.com/user/<sec_user_id>``. This plugin adds one.

The list endpoint (``/aweme/v1/web/aweme/post/``) only answers requests that
carry Douyin's web signature and a signed-in browser session. The signature is
computed locally from the visitor id (``UIFID`` cookie):

    md5(f"{uifid}_{timestamp}_{SALT}_{query}")

The endpoint also requires the matching ``x-secsdk-web-signature``,
``x-secsdk-web-expire`` and ``uifid`` headers. No JavaScript runtime is needed.
The pure-Python signature layout follows the MIT-licensed research published in
https://github.com/evil0ctal/Douyin_TikTok_Download_API
(``src/dtk/signing/native/websign.py``).
"""

import hashlib
import random
import string
import time
import urllib.parse

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, traverse_obj


SALT = "A96D855A08C0A9707F8BEF0D9A527E4E"
WEB_HOST = "https://www.douyin.com"
POST_PATH = "/aweme/v1/web/aweme/post/"
PROFILE_PATH = "/aweme/v1/web/user/profile/other/"

UIFID_NAMES = ("UIFID", "UIFID_TEMP", "uifid", "uifid_temp", "uifidtemp", "UIFIDTEMP")
SESSION_NAMES = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard", "passport_auth_status")

BASE_PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "290100",
    "version_name": "29.1.0",
    "cookie_enabled": "true",
    "screen_width": "2560",
    "screen_height": "1440",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "135.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "135.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "8",
    "device_memory": "8",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "0",
    "update_version_code": "170400",
}


def _encode_pairs(pairs):
    """Serialize exactly like JavaScript's URLSearchParams.toString().

    ``quote()`` always leaves ``~`` unescaped and turns a space into ``%20``;
    URLSearchParams does the opposite: it emits ``%7E`` and ``+``.
    """

    def encode(value):
        return urllib.parse.quote(str(value), safe="*-._").replace("%20", "+").replace("~", "%7E")

    return "&".join(f"{encode(key)}={encode(value)}" for key, value in pairs)


def _random_ms_token():
    # The web client sends a 128-character token. A locally generated one is
    # accepted together with a real UIFID/session and keeps this tool offline
    # from ByteDance's token-minting services.
    return "".join(random.choices(string.ascii_letters + string.digits, k=126)) + "=="


def _webid():
    return "7" + "".join(random.choices(string.digits, k=18))


def signed_query(params, uifid, timestamp=None):
    """Return the signed query string and the required SDK headers."""
    pairs = list(params.items())
    if not any(key == "uifid" for key, _ in pairs):
        pairs.append(("uifid", uifid))
    stamp = str(int(time.time() if timestamp is None else timestamp))
    pairs.append(("timestamp", stamp))
    query = _encode_pairs(pairs)
    signature = hashlib.md5(f"{uifid}_{stamp}_{SALT}_{query}".encode()).hexdigest()
    headers = {
        "uifid": uifid,
        "x-secsdk-web-signature": signature,
        "x-secsdk-web-expire": stamp,
    }
    return f"{query}&x-secsdk-web-signature={signature}", headers


def is_video_post(item):
    """True for a video post, false for image albums and other non-video posts."""
    return isinstance(item, dict) and bool(item.get("video")) and not item.get("images")


def video_from_aweme(item):
    """Convert one ``aweme_list`` item into a flat yt-dlp entry."""
    video_id = str(item.get("aweme_id") or "")
    video = item.get("video") or {}
    stats = item.get("statistics") or {}
    author = item.get("author") or {}
    description = (item.get("desc") or "").strip()
    title = description or (item.get("preview_title") or item.get("item_title") or "").strip() or f"抖音视频 {video_id}"
    cover = traverse_obj(item, ("video", "cover", "url_list", 0)) or traverse_obj(
        item, ("video", "origin_cover", "url_list", 0)
    )
    duration = item.get("duration")
    if duration is None:
        duration = video.get("duration")
    duration = int_or_none(duration)
    if duration is not None and duration > 10000:
        # Douyin reports milliseconds; yt-dlp expects seconds.
        duration = duration / 1000
    page_url = f"{WEB_HOST}/video/{video_id}"
    entry = {
        "_type": "url",
        "ie_key": "Douyin",
        "id": video_id,
        "url": page_url,
        "webpage_url": page_url,
        "title": title,
        "description": description,
        "uploader": author.get("nickname") or "",
        "uploader_id": author.get("sec_uid") or author.get("uid") or "",
        "thumbnail": cover,
        "timestamp": int_or_none(item.get("create_time")),
        "like_count": int_or_none(stats.get("digg_count")),
        "comment_count": int_or_none(stats.get("comment_count")),
        "repost_count": int_or_none(stats.get("share_count")),
        "share_count": int_or_none(stats.get("share_count")),
        "view_count": int_or_none(stats.get("play_count")),
        "save_count": int_or_none(stats.get("collect_count")),
        "collect_count": int_or_none(stats.get("collect_count")),
    }
    if duration is not None:
        entry["duration"] = int(duration)
    return {key: value for key, value in entry.items() if value is not None}


class DouyinUserIE(InfoExtractor):
    IE_NAME = "douyin:user"
    IE_DESC = "抖音作者主页视频列表（需要浏览器已登录抖音）"
    _VALID_URL = r"https?://(?:www\.)?douyin\.com/user/(?P<id>[^/?#]+)"

    def _real_extract(self, url):
        sec_uid = self._match_id(url)
        cookie_jar = self._get_cookies(f"{WEB_HOST}/")
        cookies = {
            name: morsel.value
            for name, morsel in cookie_jar.items()
            if getattr(morsel, "value", None)
        }
        uifid = next((cookies[name] for name in UIFID_NAMES if cookies.get(name)), None)
        if not uifid:
            raise ExtractorError(
                "抖音作者主页需要登录：浏览器里没有找到抖音的 UIFID 登录 Cookie。"
                "请先在 Chrome/Edge 打开 https://www.douyin.com/ 登录，再重试；"
                "命令行可用 --cookies-from-browser chrome:PROFILE 或 --cookies cookies.txt。",
                expected=True,
            )
        if not any(cookies.get(name) for name in SESSION_NAMES):
            raise ExtractorError(
                "抖音作者主页需要登录：没有找到已登录的抖音账号 Cookie。"
                "请先在 Chrome/Edge 打开 https://www.douyin.com/ 登录，再重试。",
                expected=True,
            )

        limit = self._downloader.params.get("playlistend")
        limit = int_or_none(limit)
        if limit is not None and limit <= 0:
            limit = None
        self._limit = limit

        profile = self._fetch_profile(sec_uid, url)
        entries = []
        seen = set()
        seen_posts = set()
        cursor = "0"
        page = 0
        while True:
            page += 1
            payload = self._fetch_page(sec_uid, cursor, url, page, uifid, cookies)
            items = payload.get("aweme_list") or []
            if not isinstance(items, list):
                items = []
            added = 0
            new_posts = 0
            for item in items:
                raw_id = str(item.get("aweme_id") or "")
                if raw_id:
                    if raw_id in seen_posts:
                        continue
                    seen_posts.add(raw_id)
                    new_posts += 1
                if not is_video_post(item):
                    continue
                entry = video_from_aweme(item)
                video_id = entry.get("id")
                if not video_id or video_id in seen:
                    continue
                seen.add(video_id)
                entries.append(entry)
                added += 1
                if limit is not None and len(entries) >= limit:
                    break
            if limit is not None and len(entries) >= limit:
                break
            has_more = payload.get("has_more")
            next_cursor = payload.get("max_cursor")
            if not has_more or not items or not new_posts or next_cursor in (None, cursor):
                break
            cursor = str(next_cursor)

        nickname = traverse_obj(profile, ("user", "nickname")) or (entries[0].get("uploader") if entries else "")
        title = f"{nickname} 的抖音作品" if nickname else "抖音作者作品"
        result = {
            "_type": "playlist",
            "id": sec_uid,
            "title": title,
            "uploader": nickname or None,
            "uploader_id": sec_uid,
            "webpage_url": url,
            "entries": entries,
        }
        return {key: value for key, value in result.items() if value is not None}

    def _fetch_profile(self, sec_uid, url):
        query = urllib.parse.urlencode(
            {
                "device_platform": "webapp",
                "aid": "6383",
                "sec_user_id": sec_uid,
                "publish_video_strategy_type": "2",
                "personal_center_strategy": "1",
            }
        )
        try:
            return self._download_json(
                f"{WEB_HOST}{PROFILE_PATH}?{query}",
                sec_uid,
                note="读取抖音作者资料",
                errnote="无法读取抖音作者资料，继续尝试读取作品列表",
                fatal=False,
                headers={"Referer": url, "Accept": "application/json"},
            ) or {}
        except Exception:
            return {}

    def _fetch_page(self, sec_uid, cursor, url, page, uifid, cookies):
        params = {
            **BASE_PARAMS,
            "sec_user_id": sec_uid,
            "max_cursor": cursor,
            "count": "20",
            "publish_video_strategy_type": "2",
            "from_user_page": "1",
            "locate_query": "false",
            "need_time_list": "1",
            "show_live_replay_strategy": "1",
            "time_list_query": "0",
            "pc_libra_divert": "Windows",
            "whale_cut_token": "",
            "uifid": uifid,
            "verifyFp": cookies.get("s_v_web_id", ""),
            "fp": cookies.get("s_v_web_id", ""),
            "webid": _webid(),
            "msToken": _random_ms_token(),
        }
        query, headers = signed_query(params, uifid)
        request_headers = {
            **headers,
            "Accept": "application/json",
            "Referer": url,
            "Origin": WEB_HOST,
        }
        try:
            payload = self._download_json(
                f"{WEB_HOST}{POST_PATH}?{query}",
                sec_uid,
                note=f"读取抖音作品列表第 {page} 页",
                errnote=f"读取抖音作品列表第 {page} 页失败",
                headers=request_headers,
            )
        except Exception as exc:
            detail = str(exc)
            if "403" in detail or "Uifid" in detail or "Signature" in detail:
                raise ExtractorError(
                    "抖音拒绝了作品列表请求：登录状态可能已过期，或触发了风控。"
                    "请在浏览器重新登录抖音后重试；若仍失败，请稍后再试。",
                    expected=True,
                ) from exc
            raise
        if not isinstance(payload, dict) or not payload:
            raise ExtractorError(
                "抖音返回了空的作者作品列表。请确认浏览器已登录抖音，且主页链接可正常打开。",
                expected=True,
            )
        return payload
