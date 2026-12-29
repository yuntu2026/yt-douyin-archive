"""Invoke the configured Feishu MCP via stdio or Streamable HTTP."""
import json
import os
import shutil
import uuid
from pathlib import Path
from contextlib import asynccontextmanager

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
import httpx2 as httpx

CREATE = 'bitable.v1.appTableRecord.create'
LIST_FIELDS = 'bitable.v1.appTableField.list'
ADD_FIELD = 'bitable.v1.appTableField.create'
SEARCH = 'bitable.v1.appTableRecord.search'
UPDATE = 'bitable.v1.appTableRecord.update'
GET = 'bitable.v1.appTableRecord.get'
UPSERT_TOOLS = (LIST_FIELDS, ADD_FIELD, SEARCH, CREATE, UPDATE, GET)


def credential_path(cfg, root):
    source = cfg.get('credential_file')
    return root / Path(os.path.expandvars(source)).expanduser() if source else None


def existing_inbox(cfg, root):
    source = credential_path(cfg, root)
    if not source or not source.is_file():
        raise ValueError('未找到本机飞书收件箱配置。请使用目标链接或配置其他飞书 MCP。')
    value = json.loads(source.read_text(encoding='utf-8-sig'))
    if not value.get('base_token') or not value.get('table_id'):
        raise ValueError('本机飞书配置不包含目标 Base 和数据表。')
    return {'app_token': value['base_token'], 'table_id': value['table_id'], 'url_type': 'hyperlink',
            'fields': {'video_id': '视频ID', 'title': '标题', 'url': '原始链接', 'transcript': '视频原文',
                       'like_count': '点赞', 'comment_count': '评论', 'save_count': '收藏'},
            'inbox_primary': '原始消息'}


@asynccontextmanager
async def session(cfg, root, *, tools=None, read_timeout_seconds=30):
    import sys
    env = dict(os.environ)
    env.update({k: os.path.expandvars(v) for k, v in cfg.get('env', {}).items()})
    if cfg.get('transport', 'stdio') == 'stdio':
        command = os.path.expandvars(cfg.get('command', ''))
        args = [os.path.expandvars(a) for a in cfg.get('args', [])]
        if not command:
            node = os.path.expandvars(cfg.get('node', ''))
            command = node if Path(node).is_file() else (shutil.which('node') or '')
            entry = root / 'node_modules' / '@larksuiteoapi' / 'lark-mcp' / 'dist' / 'cli.js'
            if not command or not entry.is_file():
                raise ValueError('未配置飞书 MCP：需要 Node.js 与项目内的 @larksuiteoapi/lark-mcp。')
            src = credential_path(cfg, root)
            if src and src.is_file():
                value = json.loads(src.read_text(encoding='utf-8-sig'))
                env.update(APP_ID=value.get('app_id', ''), APP_SECRET=value.get('app_secret', ''))
            if not (env.get('APP_ID') and env.get('APP_SECRET')):
                raise ValueError('未配置飞书 MCP 应用凭据，请打开「首次配置」填写自己的飞书应用信息。')
            args = [str(entry), 'mcp', '--mode', 'stdio', '--token-mode', 'tenant_access_token',
                    '--tool-name-case', 'dot', '--tools', ','.join(tools or UPSERT_TOOLS)]
        elif command == '{python}':
            command = sys.executable
        with open(os.devnull, 'w') as errlog:
            params = StdioServerParameters(command=command, args=args, env=env, cwd=str(root))
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write, read_timeout_seconds=read_timeout_seconds) as client:
                    await client.initialize()
                    yield client
    elif cfg['transport'] == 'streamable-http':
        url = os.path.expandvars(cfg.get('url', ''))
        if not url:
            raise ValueError('未配置飞书 MCP URL。')
        with_headers = {k: os.path.expandvars(v) for k, v in cfg.get('headers', {}).items()}
        async with httpx.AsyncClient(headers=with_headers, timeout=35) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=read_timeout_seconds) as client:
                    await client.initialize()
                    yield client
    else:
        raise ValueError('不支持此飞书 MCP 传输方式。')


async def tool(client, name):
    cursor = None
    seen = set()
    while True:
        result = await client.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
        for candidate in result.tools:
            if candidate.name == name:
                return candidate
        cursor = result.next_cursor
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    raise RuntimeError(f'飞书 MCP 未提供工具 {name}，请检查 MCP 工具白名单。')


class FeishuRejected(RuntimeError):
    """Upstream explicitly reported a failure (not a transport timeout)."""


def unpack(reply):
    payloads = []
    if reply.structured_content is not None:
        payloads.append(reply.structured_content)
    for item in reply.content:
        if item.type == 'text':
            try:
                payloads.append(json.loads(item.text))
            except ValueError:
                pass
    candidates = list(payloads)
    record_id = None
    while candidates:
        candidate = candidates.pop(0)
        if not isinstance(candidate, dict):
            continue
        code = candidate.get('code')
        if code is not None and str(code) not in ('0', ''):
            safe_code = str(code) if str(code).isdigit() else 'unknown'
            raise FeishuRejected(f'飞书拒绝写入（错误码 {safe_code}）。请检查应用权限、机器人/用户的表格权限和字段类型。')
        if candidate.get('record_id') and not record_id:
            record_id = str(candidate['record_id'])
        candidates.extend(candidate.get(k) for k in ('data', 'record', 'result', 'output', 'response'))
    if reply.is_error:
        raise RuntimeError('MCP 返回错误，无法确认是否已经入库。请先核对目标表，避免重复。')
    if record_id:
        return record_id
    raise RuntimeError('飞书 MCP 未返回记录 ID，无法确认是否已经入库。请先核对目标表，避免重复。')


def fields_for(data, target):
    fields = {}
    mapping = target.get('fields', {})
    if not isinstance(mapping, dict) or not mapping.get('video_id') or not mapping.get('transcript'):
        raise ValueError('请至少配置视频 ID 和转写原文两个表格字段。')
    names = [v for v in mapping.values() if v]
    if any(not isinstance(v, str) for v in names) or len(set(names)) != len(names):
        raise ValueError('飞书字段名必须是互不重复的文本。')
    for key, name in mapping.items():
        if not name:
            continue
        if key not in data:
            raise ValueError(f'未知的本地字段：{key}')
        value = data[key]
        if value is None or value == '':
            continue
        if key == 'url' and target.get('url_type') == 'hyperlink':
            value = {'text': '打开抖音视频', 'link': value}
        fields[name] = value
    return fields


def arguments(cfg, target, fields):
    path = {k: target.get(k, '') for k in ('app_token', 'table_id')}
    if not all(path.values()):
        raise ValueError('未指定飞书多维表格。请在配置中填写 app_token 和 table_id。')
    if cfg.get('argument_style', 'lark-mcp') == 'flat':
        return {**path, 'fields': fields}
    result = {'path': path, 'data': {'fields': fields}, **cfg.get('create_options', {})}
    if not cfg.get('command') and cfg.get('transport', 'stdio') == 'stdio' and target.get('_video_id'):
        result['params'] = {'client_token': str(uuid.uuid4()), **result.get('params', {})}
    return result


async def check(cfg, root):
    async with session(cfg, root) as client:
        found = await tool(client, cfg.get('create_tool', CREATE))
        return found.name, sorted(found.input_schema.get('properties', {}))


async def inspect_fields(cfg, target, root):
    async with session(cfg, root) as client:
        await tool(client, LIST_FIELDS)
        path = {key: target[key] for key in ('app_token', 'table_id')}
        fields = {}
        page = None
        seen = set()
        while True:
            params = {'page_size': 100}
            if page:
                params['page_token'] = page
            reply = await client.call_tool(LIST_FIELDS, {'path': path, 'params': params})
            items = [reply.structured_content]
            for block in reply.content:
                if block.type == 'text':
                    try:
                        items.append(json.loads(block.text))
                    except ValueError:
                        pass
            payload = next((v.get('data', v) for v in items if isinstance(v, dict) and v.get('code', 0) == 0), {})
            if reply.is_error or not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
                raise ValueError('无法从 MCP 读取字段；请检查目标表链接及已授权应用的权限。')
            fields.update((field['field_name'], field.get('type')) for field in payload['items'])
            if not payload.get('has_more'):
                return fields
            page = payload.get('page_token')
            if not page or page in seen:
                raise ValueError('飞书 MCP 返回了无效的字段分页。')
            seen.add(page)


async def create(cfg, target, data, root, before_call):
    args = arguments(cfg, dict(target, _video_id=data['video_id']), fields_for(data, target))
    async with session(cfg, root) as client:
        found = await tool(client, cfg.get('create_tool', CREATE))
        before_call()
        reply = await client.call_tool(found.name, args)
        return unpack(reply)
