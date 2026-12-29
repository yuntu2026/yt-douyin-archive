"""Operations for the 15-field Feishu content table.

Records are created and updated through the configured Feishu MCP server.
Cover images are uploaded with Feishu's media API first, because lark-mcp
0.5.1 has no binary upload tool; the returned file_token is then written to
the attachment field through MCP.
"""

import asyncio
import json
import os
import time
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import httpx2 as httpx

import bitable
import feishu


FIELD_SCHEMA = {
    '视频标题': (1, 'Text'),
    '视频ID': (1, 'Text'),
    '视频封面': (17, 'Attachment'),
    '作者昵称': (1, 'Text'),
    '作者主页': (15, 'Url'),
    '发布时间': (5, 'DateTime'),
    '视频时长': (2, 'Number'),
    '点赞数': (2, 'Number'),
    '收藏数': (2, 'Number'),
    '评论数': (2, 'Number'),
    '分享数': (2, 'Number'),
    '视频链接': (15, 'Url'),
    '作品描述': (1, 'Text'),
    '视频原文': (1, 'Text'),
    '采集时间': (5, 'DateTime'),
}

LIST_RECORDS = 'bitable.v1.appTableRecord.list'
SEARCH_RECORDS = 'bitable.v1.appTableRecord.search'
CREATE_RECORD = 'bitable.v1.appTableRecord.create'
UPDATE_RECORD = 'bitable.v1.appTableRecord.update'
GET_RECORD = 'bitable.v1.appTableRecord.get'
LIST_FIELDS = feishu.LIST_FIELDS

TOOLS = (
    LIST_FIELDS,
    'bitable.v1.appTableRecord.list',
    'bitable.v1.appTableRecord.search',
    'bitable.v1.appTableRecord.create',
    'bitable.v1.appTableRecord.update',
    'bitable.v1.appTableRecord.get',
)

COUNT_NAMES = ('点赞数', '收藏数', '评论数', '分享数')


def _paths(target):
    path = {'app_token': target.get('app_token'), 'table_id': target.get('table_id')}
    if not all(path.values()):
        raise ValueError('配置中没有可用的飞书多维表格 app_token/table_id。')
    return path


def _ms(value):
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f'无效的日期时间：{value}') from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return int(parsed.timestamp() * 1000)


def _url(value):
    if not isinstance(value, str) or not value:
        raise ValueError('链接为空')
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError(f'链接无效：{value}')
    return value


def _number(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else int(value)


def record_fields(data, cover_token):
    """Build the 15 table fields for a new video record."""
    if not cover_token:
        raise ValueError('缺少封面附件 token')
    fields = {
        '视频标题': str(data.get('title') or ''),
        '视频ID': str(data.get('video_id') or ''),
        '视频封面': [{'file_token': cover_token}],
        '作者昵称': str(data.get('author') or ''),
        '视频时长': _number(data['duration']) if data.get('duration') is not None else None,
        '作品描述': str(data.get('description') or ''),
        '视频原文': str(data.get('transcript') or ''),
    }
    if data.get('author_homepage'):
        fields['作者主页'] = {'text': '打开作者主页', 'link': _url(data['author_homepage'])}
    if data.get('video_url'):
        fields['视频链接'] = {'text': '打开抖音视频', 'link': _url(data['video_url'])}
    for name, key, field in (
        ('发布时间', 'published_at', _ms),
        ('采集时间', 'collected_at', _ms),
    ):
        value = field(data.get(key))
        if value is not None:
            fields[name] = value
    for name, key in (
        ('点赞数', 'like_count'),
        ('收藏数', 'save_count'),
        ('评论数', 'comment_count'),
        ('分享数', 'share_count'),
    ):
        value = data.get(key)
        if value is not None:
            fields[name] = _number(value)
    return {name: value for name, value in fields.items() if value is not None}


def update_fields(data):
    """Only operational numbers plus the refresh timestamp for existing rows."""
    fields = {}
    for name, key in (
        ('点赞数', 'like_count'),
        ('收藏数', 'save_count'),
        ('评论数', 'comment_count'),
        ('分享数', 'share_count'),
    ):
        value = data.get(key)
        if value is not None:
            fields[name] = _number(value)
    collected = _ms(data.get('collected_at') or datetime.now().astimezone().isoformat())
    if collected is not None:
        fields['采集时间'] = collected
    return fields


def _normalize_text(value):
    return bitable.normalized(value)


def _same_value(actual, expected):
    if isinstance(expected, dict) and isinstance(actual, dict) and 'link' in expected:
        return actual.get('link') == expected.get('link')
    if isinstance(expected, list) and isinstance(actual, list):
        if all(isinstance(item, dict) and 'file_token' in item for item in expected):
            return [item.get('file_token') for item in actual] == [
                item.get('file_token') for item in expected
            ]
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return Decimal(str(actual)) == Decimal(str(expected))
        except InvalidOperation:
            return False
    if isinstance(expected, str) and isinstance(actual, list):
        actual = _normalize_text(actual)
    if expected == '' and actual in (None, ''):
        return True
    return actual == expected


def mismatches(actual, expected):
    return [name for name, value in expected.items() if not _same_value(actual.get(name), value)]


async def schema(client, target):
    found = {}
    async for item in bitable.rows(client, LIST_FIELDS, {'path': _paths(target)}):
        found[item.get('field_name')] = item
    missing = []
    wrong = []
    for name, (kind, ui_type) in FIELD_SCHEMA.items():
        field = found.get(name)
        if not field:
            missing.append(name)
        elif field.get('type') != kind or (field.get('ui_type') and field.get('ui_type') != ui_type):
            wrong.append(name)
    if missing:
        raise RuntimeError('飞书数据表缺少字段：' + '、'.join(missing))
    if wrong:
        raise RuntimeError('飞书数据表字段类型不符：' + '、'.join(wrong))
    return found


async def existing_records(client, target):
    """Return video_id -> record_id plus IDs that appear more than once."""
    found = {}
    duplicates = set()
    query = {'path': _paths(target), 'data': {'field_names': ['视频ID']}}
    async for item in bitable.rows(client, SEARCH_RECORDS, query):
        video = _normalize_text((item.get('fields') or {}).get('视频ID'))
        if not isinstance(video, str) or not video:
            continue
        record = item.get('record_id')
        if not record:
            raise RuntimeError('飞书返回了没有 record_id 的记录，已停止。')
        if video in found and found[video] != record:
            duplicates.add(video)
        else:
            found[video] = record
    return found, duplicates


async def find_records(client, target, video):
    query = {'path': _paths(target), 'data': {
        'field_names': '视频ID',
        'filter': {'conjunction': 'and', 'conditions': [
            {'field_name': '视频ID', 'operator': 'is', 'value': [str(video)]}
        ]},
    }}
    result = []
    async for item in bitable.rows(client, SEARCH_RECORDS, query):
        item_video = _normalize_text((item.get('fields') or {}).get('视频ID'))
        if item_video == str(video) and item.get('record_id'):
            result.append(item['record_id'])
    return result


async def get_record(client, target, record_id):
    path = _paths(target)
    value = await bitable.call(client, GET_RECORD, {
        'path': {**path, 'record_id': record_id},
        'params': {'with_shared_url': True},
    })
    item = value.get('record', value) if isinstance(value, dict) else {}
    if not isinstance(item, dict) or item.get('record_id') != record_id:
        raise RuntimeError('飞书回读的记录 ID 不一致。')
    return item.get('fields') or {}


async def create_record(client, target, fields):
    path = _paths(target)
    written = await bitable.call(client, CREATE_RECORD, {
        'path': path,
        'data': {'fields': fields},
        'params': {'client_token': str(uuid.uuid4())},
    })
    record_id = written.get('record', written).get('record_id') if isinstance(written, dict) else None
    if not record_id:
        raise RuntimeError('飞书没有返回新记录的 record_id。')
    return record_id


async def update_record(client, target, record_id, fields):
    path = _paths(target)
    written = await bitable.call(client, UPDATE_RECORD, {
        'path': {**path, 'record_id': record_id},
        'data': {'fields': fields},
    })
    returned = written.get('record', written) if isinstance(written, dict) else {}
    if isinstance(returned, dict) and returned.get('record_id') not in (None, record_id):
        raise RuntimeError('飞书更新返回了不同的 record_id。')
    return record_id


class MediaUploader:
    """Upload cover files to a Feishu Base and cache the tenant token."""

    def __init__(self, mcp_cfg, root):
        self.mcp_cfg = mcp_cfg
        self.root = Path(root)
        self.token = None
        self.expires_at = 0
        self.credentials = self._credentials()

    def _credentials(self):
        value = {}
        path = feishu.credential_path(self.mcp_cfg, self.root)
        if path and path.is_file():
            value = json.loads(path.read_text(encoding='utf-8-sig'))
        env = {
            str(key): os.path.expandvars(str(item))
            for key, item in (self.mcp_cfg.get('env') or {}).items()
        }
        app_id = value.get('app_id') or env.get('APP_ID') or os.environ.get('APP_ID')
        secret = value.get('app_secret') or env.get('APP_SECRET') or os.environ.get('APP_SECRET')
        if not app_id or not secret:
            raise RuntimeError('缺少飞书应用凭据，无法上传封面。')
        return app_id, secret

    async def _tenant_token(self, client):
        if self.token and time.time() < self.expires_at:
            return self.token
        response = await client.post(
            'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
            json={'app_id': self.credentials[0], 'app_secret': self.credentials[1]},
        )
        payload = response.json()
        if payload.get('code') != 0 or not payload.get('tenant_access_token'):
            raise RuntimeError(f'获取飞书租户 token 失败（错误码 {payload.get("code")}）。')
        self.token = payload['tenant_access_token']
        self.expires_at = time.time() + max(60, int(payload.get('expire') or 7200) - 60)
        return self.token

    async def upload(self, file_path, file_name, parent_node):
        path = Path(file_path)
        data = path.read_bytes()
        mime = {
            '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
            '.webp': 'image/webp', '.gif': 'image/gif',
        }.get(path.suffix.lower())
        if not mime:
            raise RuntimeError(f'封面格式不受支持：{path.suffix or "未知"}')
        async with httpx.AsyncClient(timeout=120) as client:
            token = await self._tenant_token(client)
            response = await client.post(
                'https://open.feishu.cn/open-apis/drive/v1/medias/upload_all',
                headers={'Authorization': f'Bearer {token}'},
                data={
                    'file_name': file_name,
                    'parent_type': 'bitable_image',
                    'parent_node': parent_node,
                    'size': str(len(data)),
                },
                files={'file': (file_name, data, mime)},
            )
            payload = response.json()
        if payload.get('code') != 0 or not payload.get('data', {}).get('file_token'):
            raise RuntimeError(f'封面上传失败（错误码 {payload.get("code")}）。')
        return payload['data']['file_token']


async def verify_record(client, target, record_id, expected):
    actual = await get_record(client, target, record_id)
    bad = mismatches(actual, expected)
    if bad:
        raise RuntimeError('飞书回读字段不一致：' + '、'.join(bad))
    return actual
