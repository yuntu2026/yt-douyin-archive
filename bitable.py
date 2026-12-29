"""Schema-aware Feishu Bitable upsert over the project MCP connection."""
import hashlib
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import feishu

TEXT, NUMBER, DATE, LINK = 1, 2, 5, 15
# key, canonical name, type for a new field, acceptable existing name aliases
SPEC = (
    ('video_id', '视频ID', TEXT, ('视频 ID', '作品ID', '抖音视频ID')),
    ('url', '原链接', LINK, ('原始链接', '视频链接', '作品链接')),
    ('title', '标题', TEXT, ('视频标题', '作品标题')),
    ('author', '作者', TEXT, ('视频作者', '发布者')),
    ('published_at', '发布时间', DATE, ('发布于', '发布日期')),
    ('duration', '时长秒', NUMBER, ('视频时长', '时长')),
    ('description', '作品描述', TEXT, ('视频描述', '作品简介')),
    ('cover_url', '封面链接', LINK, ('封面URL', '封面')),
    ('like_count', '点赞数', NUMBER, ('点赞',)),
    ('comment_count', '评论数', NUMBER, ('评论',)),
    ('save_count', '收藏数', NUMBER, ('收藏',)),
    ('share_count', '分享数', NUMBER, ('分享', '转发数', '转发')),
    ('view_count', '播放量', NUMBER, ('播放数', '观看次数')),
    ('transcript', '视频原文', TEXT, ('转写原文', '视频逐字稿')),
    ('transcription_status', '转写状态', TEXT, ()),
)


async def call(client, name, args):
    reply = await client.call_tool(name, args)
    results, errors = [], []
    for value in [reply.structured_content, *(b.text for b in reply.content if b.type == 'text')]:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if not isinstance(value, dict):
            continue
        if value.get('code') is not None and str(value['code']) != '0':
            code = str(value['code'])
            errors.append(code if code.isdecimal() else 'unknown')
        elif isinstance(value.get('data', value), dict):
            results.append(value.get('data', value))
    if errors:
        raise feishu.FeishuRejected(f'飞书 MCP {name} 被拒绝（错误码 {errors[0]}）。请检查飞书应用权限和目标表权限。')
    if reply.is_error or not results:
        raise RuntimeError(f'飞书 MCP {name} 未返回可确认的结果。请检查表和应用权限，勿盲目重复创建。')
    return next((r for r in results if r), results[0])


async def rows(client, name, args):
    seen = set()
    params = {**args.get('params', {}), 'page_size': 100}
    while True:
        page = await call(client, name, {**args, 'params': params})
        if not isinstance(page.get('items', []), list) or not any(k in page for k in ('items', 'total', 'has_more')):
            raise RuntimeError(f'飞书 MCP {name} 未返回可确认的列表，已停止。')
        for item in page.get('items') or []:
            yield item
        if not page.get('has_more'):
            return
        token = page.get('page_token')
        if not token or token in seen:
            raise RuntimeError('飞书 MCP 返回无效分页，已停止。')
        seen.add(token)
        params['page_token'] = token


def field_plan(schema, target, data):
    selected = {}
    occupied = set()
    for key, canonical, default, aliases in SPEC:
        if key == 'transcription_status' and not data.get(key):
            continue
        types = {default}
        if default in (LINK, DATE):
            types.add(TEXT)
        preferred = target.get('fields', {}).get(key)
        # Do not accidentally use an intake message / analysis column as key or transcript.
        if (key, preferred) in (('video_id', '原始消息'), ('transcript', '处理结果')):
            preferred = None
        choices = dict.fromkeys(name for name in (preferred, canonical, *aliases) if name)
        match = next((name for name in choices if name not in occupied and schema.get(name) in types), None)
        if match:
            selected[key] = (match, schema[match])
            occupied.add(match)
            continue
        base = canonical
        if base in schema or base in occupied:
            base = f'{canonical}（抖音）'
        name = base
        n = 2
        while name in occupied or (name in schema and schema[name] not in types):
            name = f'{base}{n}'
            n += 1
        selected[key] = (name, schema.get(name, default))
        occupied.add(name)
    return selected


def encode(data, plan):
    result = {}
    for key, (name, kind) in plan.items():
        value = data.get(key)
        if key == 'share_count' and value is None:
            value = data.get('repost_count')
        if key == 'transcript':
            value = data.get('视频原文', value)
        if value is None or value == '':
            continue
        if kind == LINK:
            if not isinstance(value, str) or urlsplit(value).scheme not in ('https', 'http'):
                raise ValueError(f'字段「{name}」不是有效的网页链接。')
            value = {'text': '打开抖音视频' if key == 'url' else '打开封面', 'link': value}
        elif kind == DATE:
            value = int(datetime.fromisoformat(value).timestamp() * 1000)
        elif kind == NUMBER and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ValueError(f'字段「{name}」需要数字。')
        result[name] = value
    return result


def normalized(value):
    if isinstance(value, list) and all(isinstance(v, dict) and isinstance(v.get('text'), str) for v in value):
        return ''.join(v['text'] for v in value)
    if isinstance(value, dict) and 'link' in value:
        return value['link']
    return value


def matches_value(actual, expected, kind):
    actual, expected = normalized(actual), normalized(expected)
    if kind in (NUMBER, DATE):
        if isinstance(actual, bool) or not isinstance(actual, (str, int, float)):
            return False
        try:
            left, right = Decimal(str(actual)), Decimal(str(expected))
            return left.is_finite() and right.is_finite() and left == right
        except InvalidOperation:
            return False
    return actual == expected


async def upsert(cfg, target, data, root, status=print):
    video = data.get('video_id')
    if not isinstance(video, str) or not video.isascii() or not video.isdecimal():
        raise ValueError('缺少可用的抖音视频 ID。')
    path = feishu.arguments(cfg, target, {})['path']
    async with feishu.session(cfg, root) as client:
        for name in (feishu.LIST_FIELDS, feishu.SEARCH, feishu.CREATE, feishu.UPDATE, feishu.GET):
            await feishu.tool(client, name)
        schema = {f['field_name']: f['type'] async for f in rows(client, feishu.LIST_FIELDS, {'path': path})}
        plan = field_plan(schema, target, data)
        expected = encode(data, plan)
        missing = [(n, t) for n, t in plan.values() if n not in schema]
        if missing:
            await feishu.tool(client, feishu.ADD_FIELD)
        for name, kind in missing:
            status(f'补齐飞书字段：{name}')
            added = await call(client, feishu.ADD_FIELD, {'path': path, 'data': {'field_name': name, 'type': kind}})
            if added.get('field', added).get('field_name') != name:
                raise RuntimeError(f'未能确认「{name}」字段已创建；请重新读取表结构。')
        key = plan['video_id'][0]
        query = {'path': path, 'data': {'field_names': [key], 'filter': {'conjunction': 'and',
                 'conditions': [{'field_name': key, 'operator': 'is', 'value': [video]}]}}}
        matches = []
        async for item in rows(client, feishu.SEARCH, query):
            if normalized(item.get('fields', {}).get(key)) != video or not item.get('record_id'):
                raise RuntimeError('飞书返回的查重结果与所查视频 ID 不符，已停止写入。')
            matches.append(item['record_id'])
        if len(matches) > 1:
            raise RuntimeError('飞书中已有多行相同视频 ID，未自动选择或覆盖。请先处理重复记录。')
        if matches:
            action, record = 'updated', matches[0]
            status('已找到同一视频 ID，更新原记录…')
            body = dict(expected)
            if not data.get('视频原文', data.get('transcript')):
                body[plan['transcript'][0]] = None
            written = await call(client, feishu.UPDATE, {'path': {**path, 'record_id': record}, 'data': {'fields': body}})
        else:
            action = 'created'
            status('未找到同一视频 ID，创建记录…')
            body = dict(expected)
            primary = target.get('inbox_primary')
            if primary and schema.get(primary) == TEXT and primary not in body:
                body[primary] = data.get('title') or video
            args = feishu.arguments(cfg, dict(target, _video_id=video), body)
            written = await call(client, feishu.CREATE, args)
            record = written.get('record', written).get('record_id')
        if not record or (written.get('record', written).get('record_id') != record):
            raise RuntimeError('无法确认飞书返回的记录 ID；下次提交会先按视频 ID 查重。')
        status('回读飞书记录并核对字段…')
        value = await call(client, feishu.GET, {'path': {**path, 'record_id': record},
                                                 'params': {'with_shared_url': True}})
        live = value.get('record', value)
        if live.get('record_id') != record:
            raise RuntimeError('飞书回读的记录 ID 和写入记录不一致。')
        got = live.get('fields', {})
        kinds = dict(plan.values())
        bad = [n for n, v in expected.items() if not matches_value(got.get(n), v, kinds[n])]
        transcript_name = plan['transcript'][0]
        if transcript_name not in expected and normalized(got.get(transcript_name)) not in (None, ''):
            bad.append(transcript_name)
        if bad:
            raise RuntimeError('飞书已写入，但回读字段不一致：' + '、'.join(bad))
        # Recheck the real uniqueness after a write; do not silently accept racing duplicates.
        after = [r.get('record_id') async for r in rows(client, feishu.SEARCH, query)]
        if after != [record]:
            raise RuntimeError('写入后按视频 ID 查重未得到唯一的同一条记录。请检查飞书中的重复项。')
        transcript = normalized(got.get(transcript_name)) or ''
        counts = {k: expected[n] for k, (n, _) in plan.items() if k.endswith('_count') and n in expected}
        return {'record_id': record, 'action': action, 'matches_before': len(matches), 'matches_after': len(after),
                'fields_verified': list(expected), 'created_fields': [n for n, _ in missing],
                'verified_counts': counts, 'transcript_chars': len(transcript),
                'transcript_sha256': hashlib.sha256(transcript.encode('utf-8')).hexdigest(),
                'cover_mode': 'link' if data.get('cover_url') else 'empty',
                'record_url': live.get('record_url') or f"https://feishu.cn/base/{path['app_token']}?table={path['table_id']}&record={record}"}
