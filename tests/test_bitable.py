import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import bitable
import feishu


class Remote:
    def __init__(self):
        self.schema = {'原始链接': 15, '标题': 1, '点赞': 2, '原始消息': 1, '封面': 17}
        self.records = {}
        self.writes = []

    async def call_tool(self, name, args):
        if name == feishu.LIST_FIELDS:
            out = {'items': [{'field_name': k, 'type': v} for k, v in self.schema.items()]}
        elif name == feishu.ADD_FIELD:
            field = args['data']
            self.schema[field['field_name']] = field['type']
            out = {'field': field}
        elif name == feishu.SEARCH:
            rule, = args['data']['filter']['conditions']
            assert rule['operator'] == 'is'
            field = rule['field_name']
            val, = rule['value']
            out = {'items': [{'record_id': k, 'fields': {field: [{'text': v[field]}]}}
                             for k, v in self.records.items() if v.get(field) == val]}
        elif name in (feishu.CREATE, feishu.UPDATE):
            if name == feishu.CREATE:
                assert UUID(args['params']['client_token']).version == 4
                record = f'rec_{len(self.records) + 1}'
            else:
                record = args['path']['record_id']
            self.records.setdefault(record, {}).update(args['data']['fields'])
            self.writes.append((name, record))
            out = {'record': {'record_id': record}}
        elif name == feishu.GET:
            record = args['path']['record_id']
            fields = {k: str(v) if self.schema[k] == 2 else v for k, v in self.records[record].items()}
            out = {'record': {'record_id': record, 'fields': fields}}
        else:
            raise AssertionError(name)
        return SimpleNamespace(structured_content=None, content=[SimpleNamespace(type='text', text=json.dumps(out))], is_error=False)

    async def list_tools(self, **kwargs):
        return SimpleNamespace(tools=[SimpleNamespace(name=name) for name in feishu.UPSERT_TOOLS], next_cursor=None)


class Bitable(unittest.TestCase):
    def setUp(self):
        self.remote = Remote()

        @asynccontextmanager
        async def session(*args):
            yield self.remote

        self.enterContext(patch.object(feishu, 'session', session))
        self.cfg = {}
        self.target = {'app_token': 'app', 'table_id': 'tbl', 'inbox_primary': '原始消息'}
        self.data = {'video_id': '1234567890123456789', 'url': 'https://www.douyin.com/video/1',
                     'cover_url': 'https://example.test/cover', 'title': '标题', 'like_count': 5,
                     'view_count': 0, '视频原文': '啊，第一句。\n还有第二段。', 'transcription_status': 'completed'}

    def upsert(self, **override):
        return asyncio.run(bitable.upsert(self.cfg, self.target, dict(self.data, **override), Path('.'), lambda _: None))

    def test_real_shape_numbers_cover_and_repeat_update(self):
        first, second = self.upsert(), self.upsert(like_count=7)
        self.assertEqual((first['action'], second['action']), ('created', 'updated'))
        self.assertEqual(first['record_id'], second['record_id'])
        self.assertEqual(second['matches_after'], 1)
        self.assertEqual(second['verified_counts'], {'like_count': 7, 'view_count': 0})
        self.assertEqual(second['transcript_chars'], len(self.data['视频原文']))
        fields = self.remote.records[second['record_id']]
        self.assertEqual(fields['封面链接']['link'], self.data['cover_url'])
        self.assertNotIn('封面', fields)
        self.assertEqual(self.remote.schema['封面'], 17)
        self.assertEqual(self.remote.schema['视频原文'], 1)
        self.assertEqual(self.remote.schema['播放量'], 2)
        self.assertNotIn('评论数', fields)
        third = self.upsert(**{'视频原文': '', 'transcription_status': 'no_speech'})
        self.assertEqual(third['transcript_chars'], 0)
        self.assertIsNone(fields['视频原文'])

    def test_existing_duplicates_are_not_overwritten(self):
        self.upsert()
        self.remote.records['rec_duplicate'] = {'视频ID': self.data['video_id']}
        with self.assertRaisesRegex(RuntimeError, '多行相同视频 ID'):
            self.upsert()
        self.assertEqual(len(self.remote.writes), 1)
