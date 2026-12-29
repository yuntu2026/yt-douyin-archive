"""Isolated MCP wire fixture: never connects to Feishu."""
import json
import sys


def respond(request):
    method = request['method']
    if method == 'initialize':
        return {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'isolated-test', 'version': '1'}}
    if method == 'tools/list':
        return {'tools': [{'name': 'bitable.v1.appTableRecord.create', 'inputSchema': {
            'type': 'object', 'properties': {'path': {'type': 'object'}, 'data': {'type': 'object'}}}}]}
    if method == 'tools/call':
        data = request['params']['arguments']
        if request['params']['name'] != 'bitable.v1.appTableRecord.create':
            raise ValueError('tool name')
        if data['path'] != {'app_token': 'testbase', 'table_id': 'tbltest'}:
            raise ValueError('path')
        fields = data['data']['fields']
        if fields.get('视频原文') == '明确拒绝':
            result = {'code': 1254045}
        elif fields.get('视频原文') == '未知结果':
            result = {'code': 0}
        else:
            assert fields['视频原文'] == '测试原文。'
            assert fields['视频ID'] == '1234567890123456789'
            assert fields['视频链接']['link'].endswith('/video/1234567890123456789')
            result = {'code': 0, 'data': {'record': {'record_id': 'rec_isolated'}}}
        return {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}]}
    raise RuntimeError(method)


for line in sys.stdin.buffer:
    message = json.loads(line)
    if 'id' in message:
        try:
            reply = {'result': respond(message)}
        except Exception:
            reply = {'error': {'code': -32602, 'message': 'Unexpected input'}}
        print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], **reply}), flush=True)
