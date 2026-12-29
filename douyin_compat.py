"""Public Douyin playback compatibility for yt-dlp 2026.12.12.

Adapted from viking1304's Unlicense contribution:
https://github.com/yt-dlp/yt-dlp/pull/17826
Fallback for public playback when release extraction reports a cookie/login error.
"""
import hashlib
import json
import time
import urllib.parse
import uuid

from yt_dlp.extractor.tiktok import DouyinIE
from yt_dlp.utils import ExtractorError
from yt_dlp.utils.traversal import traverse_obj


def check_access(payload):
    # Only explicit upstream messages establish an access restriction. Missing JSON,
    # anonymous-session failures and generic status codes do not establish login.
    messages = [payload.get(key) for key in ('status_msg', 'status_message', 'message')]
    detail = payload.get('aweme_detail')
    if isinstance(detail, dict) and isinstance(detail.get('status'), dict):
        messages.extend(detail['status'].get(key) for key in ('status_msg', 'status_message', 'message'))
    message = ' '.join(part.lower() for part in messages if isinstance(part, str))
    if any(term in message for term in ('登录后', '请先登录', '需要登录', '未登录', 'login required', 'please log in', 'please sign in')):
        raise ExtractorError('DOUYIN_LOGIN_REQUIRED', expected=True)
    if any(term in message for term in ('私密', '仅好友', '仅粉丝', '仅自己', 'private video', 'friends only', 'followers only')):
        raise ExtractorError('DOUYIN_ACCESS_RESTRICTED', expected=True)


class DouyinPublicIE(DouyinIE):
    def _real_extract(self, url):
        video_id = self._match_id(url)
        host = self._WEBPAGE_HOST
        cookies = self._get_cookies(host)
        if not cookies.get('ttwid'):
            self._request_webpage(f'{host}ttwid/register', video_id,
                                  data=json.dumps({'aid': 6383, 'service': 'www.douyin.com'}).encode(),
                                  headers={'Content-Type': 'application/json'})
        if not self._get_cookies(host).get('ttwid'):
            raise ExtractorError('Fresh cookies are needed', expected=True)
        if not cookies.get('passport_csrf_token'):
            self._set_cookie('.douyin.com', 'passport_csrf_token', uuid.uuid4().hex)
        names = ('uifid', 'uifid_temp', 'uifidtemp', 'UIFID', 'UIFID_TEMP', 'UIFIDTEMP')
        uifid = traverse_obj(self._get_cookies(host), (names, 'value'), get_all=False)
        if not uifid:
            response = self._request_webpage(host, video_id)
            uifid = response.headers.get('x-tt-trace-host')
        if not uifid:
            raise ExtractorError('Fresh cookies are needed', expected=True)
        timestamp = str(int(time.time()))
        query = {'aweme_id': video_id, 'aid': 6383, 'uifid': uifid, 'timestamp': timestamp}
        encoded = urllib.parse.urlencode(query)
        query['x-secsdk-web-signature'] = hashlib.md5(
            f'{uifid}_{timestamp}_A96D855A08C0A9707F8BEF0D9A527E4E_{encoded}'.encode()).hexdigest()
        payload = self._download_json(f'{host}aweme/v1/web/aweme/detail/', video_id, query=query, fatal=False)
        if isinstance(payload, dict):
            check_access(payload)
        detail = traverse_obj(payload, ('aweme_detail', {dict}))
        if not detail:
            raise ExtractorError('DOUYIN_PUBLIC_UNCONFIRMED', expected=True)
        return {**self._parse_aweme_video_app(detail), 'http_headers': {'Referer': host}}
