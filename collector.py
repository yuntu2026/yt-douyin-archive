"""Resolve Douyin share text and collect a single video plus 16 kHz PCM WAV."""
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import sys
if not getattr(sys, 'frozen', False):
    import imageio_ffmpeg
import yt_dlp


def ffmpeg_exe():
    if getattr(sys, 'frozen', False):
        from runtime_media import executable
        return executable()
    return imageio_ffmpeg.get_ffmpeg_exe()

VIDEO = re.compile(r'/(?:share/)?video/([0-9]{5,30})/?')
URL = re.compile(r'https?://[^\s<>"\'，。；！？、（）【】]+', re.I)
HOSTS = {'v.douyin.com', 'www.douyin.com', 'douyin.com', 'm.douyin.com', 'iesdouyin.com', 'www.iesdouyin.com'}


def douyin_url(url):
    parts = urlsplit(url)
    if (parts.scheme not in ('http', 'https') or parts.hostname not in HOSTS
            or parts.username is not None or parts.password is not None or parts.netloc.lower() != parts.hostname):
        raise ValueError('只支持抖音官方域名的视频链接。')
    return parts


def pasted_url(text):
    for match in URL.finditer(text):
        candidate = match.group().rstrip('.,);]}!?')
        try:
            douyin_url(candidate)
            return candidate
        except ValueError:
            continue
    raise ValueError('没有找到抖音链接，请粘贴视频链接或完整分享文案。')


class DouyinRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 8

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        douyin_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    def http_error_302(self, req, fp, code, msg, headers):
        from urllib.parse import urljoin
        location = headers.get('Location') or headers.get('URI')
        if location:
            target = urljoin(req.full_url, location)
            parts = douyin_url(target)
            if VIDEO.fullmatch(parts.path) and parts.hostname != 'v.douyin.com':
                # No reason to fetch the landing page when its path already identifies the video.
                return target
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def resolve_share(text):
    url = pasted_url(text)
    resolved_url = url
    parts = douyin_url(url)
    if parts.hostname == 'v.douyin.com':
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        try:
            result = urllib.request.build_opener(DouyinRedirect()).open(request, timeout=20)
            if isinstance(result, str):
                resolved_url = result
            else:
                with result:
                    resolved_url = result.geturl()
            parts = douyin_url(resolved_url)
        except (OSError, ValueError) as exc:
            raise RuntimeError('抖音短链接无法解析为视频；请确认链接有效，或改用浏览器里的作品长链接。') from exc
    match = VIDEO.fullmatch(parts.path)
    if not match or parts.hostname == 'v.douyin.com':
        raise ValueError('链接不是单条抖音视频（不支持主页、直播或图文链接）。')
    video_id = match[1]
    return {'video_id': video_id, 'url': f'https://www.douyin.com/video/{video_id}',
            'share_url': url, 'resolved_url': parts._replace(query='', fragment='').geturl()}


def resolve(text):
    share = resolve_share(text)
    return share['video_id'], share['url']


class QuietLogger:
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def collect(video_id, url, folder, config):
    opts = {
        'format': 'bestaudio/best', 'noplaylist': True, 'quiet': True, 'logger': QuietLogger(),
        'socket_timeout': 25, 'retries': 2, 'outtmpl': str(folder / 'source.%(ext)s'),
    }
    if config.get('cookie_file'):
        import shutil
        # yt-dlp persists updated cookies, so make a disposable copy rather than altering the user's export.
        cookie = folder / 'cookies.txt'
        shutil.copyfile(Path(config['cookie_file']).expanduser(), cookie)
        opts['cookiefile'] = str(cookie)
    if config.get('cookies_from_browser'):
        browser = config['cookies_from_browser']
        opts['cookiesfrombrowser'] = tuple(browser.split(':', 1))
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=True)
            except yt_dlp.utils.DownloadError as exc:
                detail = str(exc).lower()
                if not any(term in detail for term in ('fresh cookies', 'login required', 'sign in', 'log in')) or not config.get('public_compat', True):
                    raise
                from douyin_compat import DouyinPublicIE
                ydl.add_info_extractor(DouyinPublicIE())
                info = ydl.extract_info(url, download=True, ie_key=DouyinPublicIE.ie_key())
            if not info or str(info.get('id')) != video_id:
                raise RuntimeError('采集结果与所请求的视频 ID 不一致。')
            downloaded = next((x.get('filepath') for x in (info.get('requested_downloads') or []) if x.get('filepath')), None)
            source = Path(downloaded or ydl.prepare_filename(info))
    except yt_dlp.utils.DownloadError as exc:
        detail = str(exc).lower()
        if any(term in detail for term in ('douyin_login_required', 'login required', 'sign in', 'log in', 'logged in to view', '登录后')):
            raise RuntimeError('抖音明确提示此作品需要登录后观看。请先在抖音登录确认有权限；工具不会匿名采集该作品。') from None
        if any(term in detail for term in ('douyin_access_restricted', 'private video', 'followers only', 'friends only')):
            raise RuntimeError('该作品访问受限（如私密或仅指定用户可见），请在抖音确认观看权限。') from None
        if any(term in detail for term in ('fresh cookies', 'web detail json', 'douyin_public_unconfirmed')):
            raise RuntimeError('抖音未返回可用的视频详情，不能据此判断需要登录。请在无痕浏览器确认可播放后重试，或检查提取器版本。') from None
        if any(word in detail for word in ('cookie', 'dpapi', 'database')):
            raise RuntimeError('yt-dlp 无法读取或使用 Cookies。请检查浏览器配置、权限或使用 Netscape 格式的抖音 Cookies 文件。') from None
        if any(word in detail for word in ('timeout', 'timed out', 'connection', 'http error', 'unable to download')):
            raise RuntimeError('yt-dlp 下载失败，请检查网络与链接在浏览器中是否可播放。') from None
        raise RuntimeError('yt-dlp 采集失败；请确认作品可播放并检查 yt-dlp 版本。') from None
    audio = folder / 'audio.wav'
    to_wav(source, audio, config)
    return audio, metadata_for(video_id, url, info)


def metadata_for(video_id, url, info):
    timestamp = info.get('timestamp')
    shares = info.get('repost_count')
    if shares is None:
        shares = info.get('share_count')
    return {
        'video_id': video_id, 'url': url, 'title': info.get('title') or video_id,
        'author': info.get('channel') or info.get('uploader') or '',
        'author_id': info.get('uploader_id') or info.get('channel_id') or '',
        'description': info.get('description') or '', 'duration': info.get('duration'),
        'published_at': datetime.fromtimestamp(timestamp, timezone.utc).astimezone().isoformat(timespec='seconds') if timestamp is not None else '',
        'cover_url': info.get('thumbnail') or '', 'like_count': info.get('like_count'),
        'comment_count': info.get('comment_count'), 'share_count': shares, 'repost_count': shares,
        'save_count': info.get('save_count'), 'view_count': info.get('view_count'),
        'extractor': info.get('extractor_key'),
        'collected_at': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
    }


def to_wav(source, audio, config):
    ffmpeg = config.get('ffmpeg') or ffmpeg_exe()
    result = subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
                             '-i', str(source), '-map', '0:a:0', '-ac', '1', '-ar', '16000',
                             '-c:a', 'pcm_s16le', str(audio)], capture_output=True, timeout=600)
    if result.returncode or not audio.is_file():
        raise RuntimeError('FFmpeg 无法提取音轨。请确认视频包含可解码的音频。')
