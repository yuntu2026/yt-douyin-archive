import asyncio
import json
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import app
import collector
import feishu


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.cfg = app.config()
        self.cfg['mcp'] = {'command': '{python}', 'args': ['tests/mock_mcp.py']}
        self.cfg['target'].update(app_token='testbase', table_id='tbltest', url_type='hyperlink')
        self.cfg['target']['fields'].update(transcript='视频原文', url='视频链接')
        self.data = {k: '' for k in self.cfg['target']['fields']}
        self.data.update(video_id='1234567890123456789', title='测试', transcript='测试原文。',
                         url='https://www.douyin.com/video/1234567890123456789')
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, 'DATA', Path(self.tmp)))

    def test_share_and_target(self):
        self.assertEqual(collector.resolve('复制打开抖音 https://www.douyin.com/video/12345?foo=bar。'),
                         ('12345', 'https://www.douyin.com/video/12345'))
        with self.assertRaises(ValueError):
            collector.resolve('https://www.douyin.com.fake.test/video/12345')
        with self.assertRaises(ValueError):
            collector.resolve('https://www.douyin.com/note/12345')
        self.assertEqual(app.parse_table_url('https://team.feishu.cn/base/abc123?table=tbl123'),
                         {'app_token': 'abc123', 'table_id': 'tbl123'})

    def test_short_link_redirect_without_fetching_landing_page(self):
        from urllib.request import Request
        target = collector.DouyinRedirect().http_error_302(Request('https://v.douyin.com/share/'), None,
            302, '', {'Location': 'https://www.iesdouyin.com/share/video/1234567890/?from=share'})
        self.assertIn('/share/video/1234567890/', target)
        with self.assertRaises(ValueError):
            collector.DouyinRedirect().http_error_302(Request('https://v.douyin.com/share/'), None,
                302, '', {'Location': 'https://localhost/video/1234567890'})

    def test_collection_preserves_zero_and_leaves_unknown_null(self):
        m = collector.metadata_for('12345', 'https://www.douyin.com/video/12345',
                                   {'view_count': 0, 'repost_count': 0, 'share_count': 9})
        self.assertEqual((m['view_count'], m['share_count'], m['repost_count']), (0, 0, 0))
        self.assertIsNone(m['like_count'])
        self.assertIsNone(m['save_count'])

    def test_explicit_access_error_not_inferred_from_missing_detail(self):
        from douyin_compat import check_access
        from yt_dlp.utils import ExtractorError
        check_access({'status_code': 1})
        with self.assertRaisesRegex(ExtractorError, 'DOUYIN_LOGIN_REQUIRED'):
            check_access({'status_msg': '请先登录后观看'})
        with self.assertRaisesRegex(ExtractorError, 'DOUYIN_ACCESS_RESTRICTED'):
            check_access({'status_msg': '该作品仅好友可见'})

    def test_collect_only_disables_cookies_and_reuses_audio_for_transcription(self):
        self.cfg['yt_dlp'].update(cookie_file='test-cookies.txt', cookies_from_browser='edge')

        def mock_capture(video, url, folder, config):
            self.assertEqual((config['cookie_file'], config['cookies_from_browser']), ('', ''))
            audio = folder / 'audio.wav'
            audio.write_bytes(b'test audio')
            return audio, collector.metadata_for(video, url, {'view_count': 0})

        url = 'https://www.douyin.com/video/12345'
        with patch.object(collector, 'collect', side_effect=mock_capture):
            app.collect_only(url, self.cfg, lambda _: None, anonymous=True)
        local = app.DATA / 'videos' / '12345'
        result = json.loads((local / 'collection.json').read_text(encoding='utf-8'))
        self.assertEqual((result['view_count'], result['save_count'], result['share_url']), (0, None, url))
        self.assertFalse((local / 'result.json').exists())
        with patch.object(collector, 'collect') as collect, patch.object(app, 'transcribe',
                return_value={'text': '正文', 'sentences': []}) as transcribe:
            app.run(url, self.cfg, lambda _: None, local=True)
            collect.assert_not_called()
            self.assertEqual(transcribe.call_args.args[0], local / 'audio.wav')

    def test_pipeline_reports_stage_and_reuses_collection_after_asr_error(self):
        stages = []
        url = 'https://www.douyin.com/video/12345'

        def collect(video, link, folder, cfg):
            audio = folder / 'audio.wav'
            audio.write_bytes(b'audio bytes')
            return audio, collector.metadata_for(video, link, {'title': '样例'})

        with patch.object(collector, 'collect', side_effect=collect) as download, patch.object(
                app, 'transcribe', side_effect=[RuntimeError('转写错误'), {'text': '原文', 'sentences': []}]), patch.object(
                app, 'sync_video', return_value={'action': 'updated', 'record_id': 'rec_real_shape'}) as sync:
            with self.assertRaisesRegex(RuntimeError, '转写错误'):
                app.process_video(url, self.cfg, lambda _: None, on_stage=stages.append)
            self.assertEqual(stages, ['collect', 'transcribe'])
            sync.assert_not_called()
            stages.clear()
            result, receipt = app.process_video(url, self.cfg, lambda _: None, on_stage=stages.append)
            self.assertEqual(stages, ['collect', 'transcribe', 'write'])
            self.assertEqual(result['视频原文'], '原文')
            self.assertEqual(receipt['action'], 'updated')
            download.assert_called_once()

    def test_video_transcript_keeps_full_text_and_metadata_separate(self):
        folder = Path(self.tmp)
        saved = folder / 'saved'
        saved.mkdir()
        original = '呃，先说第一个。然后说 FunASR。最后再见。'
        timed = [{'text': '然后说 FunASR。', 'start': 100, 'end': 200}]
        result = app.save_transcript(folder, saved, {'title': '标题', 'description': '作品描述'},
                                     {'text': original, 'sentences': timed})
        self.assertEqual(result['视频原文'], original)
        self.assertEqual(result['sentences'], timed)
        self.assertEqual((result['title'], result['description']), ('标题', '作品描述'))
        self.assertEqual(result['transcription_status'], 'completed')
        self.assertEqual((saved / '视频原文.txt').read_text(encoding='utf-8'), original + '\n')
        result = app.save_transcript(folder, saved, {'title': '标题', 'description': '作品描述'},
                                     {'text': '。', 'sentences': []})
        self.assertEqual((result['视频原文'], result['transcription_status']), ('', 'no_speech'))
        self.assertEqual((saved / '视频原文.txt').read_bytes(), b'')

    def test_ffmpeg_converts_real_media_only_if_needed(self):
        folder = Path(self.tmp)
        media = folder / 'clip.mp4'
        ffmpeg = collector.imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run([ffmpeg, '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=duration=1', str(media)], check=True)
        wav = app.asr_audio(media, folder, {})
        self.assertNotEqual(wav, media)
        with wave.open(str(wav), 'rb') as reader:
            self.assertEqual((reader.getnchannels(), reader.getframerate(), reader.getsampwidth()), (1, 16000, 2))
        with patch.object(collector, 'to_wav') as convert:
            self.assertEqual(app.asr_audio(wav, folder, {}), wav)
            convert.assert_not_called()

    def test_real_mcp_wire_and_local_dedup(self):
        self.assertEqual(asyncio.run(feishu.check(self.cfg['mcp'], app.ROOT)), (feishu.CREATE, ['data', 'path']))
        self.assertEqual(app.register_result(self.data, self.cfg, lambda _: None), ('rec_isolated', False))
        self.assertEqual(app.register_result(self.data, self.cfg, lambda _: None), ('rec_isolated', True))

    def test_explicit_rejection_is_retryable(self):
        with self.assertRaises(feishu.FeishuRejected):
            app.register_result(dict(self.data, transcript='明确拒绝'), self.cfg, lambda _: None)
        self.assertEqual(app.register_result(self.data, self.cfg, lambda _: None), ('rec_isolated', False))

    def test_ambiguous_write_is_not_retried(self):
        with self.assertRaisesRegex(RuntimeError, '未能确认'):
            app.register_result(dict(self.data, transcript='未知结果'), self.cfg, lambda _: None)
        with self.assertRaisesRegex(RuntimeError, '已有一次'):
            app.register_result(self.data, self.cfg, lambda _: None)


if __name__ == '__main__':
    unittest.main()
