import re
import json
import tempfile
import unittest
import wave
from pathlib import Path

import video_transcript


class Paragraphs(unittest.TestCase):
    def test_split_on_long_pause(self):
        sentences = [
            {"text": "第一句话。", "start": 0, "end": 1000},
            {"text": "第二句话。", "start": 2600, "end": 3600},
        ]
        raw = "第一句话。第二句话。"
        paragraphs, formatted, matches = video_transcript.build_paragraphs(
            sentences, raw, max_chars=100, pause_ms=1200
        )
        self.assertEqual([item["text"] for item in paragraphs], ["第一句话。", "第二句话。"])
        self.assertEqual(formatted, "第一句话。\n\n第二句话。")
        self.assertTrue(matches)

    def test_split_on_length_without_dropping_text(self):
        sentences = [
            {"text": "一" * 20, "start": 0, "end": 1000},
            {"text": "二" * 20, "start": 1100, "end": 2000},
            {"text": "三" * 20, "start": 2100, "end": 3000},
        ]
        raw = "".join(item["text"] for item in sentences)
        paragraphs, formatted, matches = video_transcript.build_paragraphs(
            sentences, raw, max_chars=30, pause_ms=1200
        )
        self.assertEqual(len(paragraphs), 3)
        self.assertEqual(re.sub(r"\s+", "", formatted), raw)
        self.assertTrue(matches)

    def test_raw_text_wins_when_sentence_view_is_incomplete(self):
        raw = "这是完整的原文，不能丢掉最后几个字。"
        sentences = [{"text": "这是完整的原文，", "start": 0, "end": 1000}]
        paragraphs, formatted, matches = video_transcript.build_paragraphs(sentences, raw)
        self.assertFalse(matches)
        self.assertEqual(re.sub(r"\s+", "", formatted), raw)
        self.assertTrue(paragraphs)

    def test_punctuation_and_case_differences_are_not_treated_as_lost_words(self):
        sentences = [
            {"text": "今天讲IP，很重要。", "start": 0, "end": 1000},
        ]
        paragraphs, formatted, matches = video_transcript.build_paragraphs(
            sentences, "今天讲IP,很重要。"
        )
        self.assertTrue(matches)
        self.assertEqual(formatted, "今天讲IP，很重要。")

    def test_fallback_paragraphing_only_inserts_breaks(self):
        text = "第一句。第二句！第三句？第四句；第五句。"
        paragraphs = video_transcript._split_text_paragraphs(text, max_chars=8)
        self.assertGreater(len(paragraphs), 1)
        self.assertEqual("".join(paragraphs), text)

    def test_empty_speech_is_marked(self):
        paragraphs, formatted, matches = video_transcript.build_paragraphs([], "")
        self.assertEqual(paragraphs, [])
        self.assertEqual(formatted, "")
        self.assertFalse(matches)


class WavValidation(unittest.TestCase):
    def _write_wav(self, path, channels=1, width=2, rate=16000):
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(width)
            wav.setframerate(rate)
            wav.writeframes(b"\x00\x00" * (channels * rate // 10))

    def test_accepts_16k_mono_16bit_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audio.wav"
            self._write_wav(path)
            self.assertTrue(video_transcript._is_valid_asr_wav(path))
            self.assertAlmostEqual(video_transcript._wave_info(path)["duration"], 0.1, places=2)

    def test_rejects_wrong_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stereo.wav"
            self._write_wav(path, channels=2)
            self.assertFalse(video_transcript._is_valid_asr_wav(path))

    def test_audio_failure_record_is_honest(self):
        record = {"video_id": "123", "title": "标题", "duration": 10, "video_url": "https://example.test/1"}
        with tempfile.TemporaryDirectory() as tmp:
            transcript = video_transcript._audio_failure_transcript(record, Path(tmp), "下载失败")
        self.assertEqual(transcript["transcription_status"], "audio_failed")
        self.assertEqual(transcript["text"], "")
        self.assertIn("下载失败", transcript["error"])
        self.assertIsNone(transcript["transcription_seconds"])


class FullView(unittest.TestCase):
    def test_join_detail_and_transcript_into_one_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video_id = "123456789"
            (root / video_id).mkdir()
            details = {
                "records": [
                    {
                        "video_id": video_id,
                        "title": "测试标题",
                        "description": "作品描述",
                        "author": "作者",
                        "author_homepage": "https://www.douyin.com/user/test",
                        "video_url": "https://www.douyin.com/video/123456789",
                        "like_count": 1,
                        "save_count": 2,
                        "comment_count": 3,
                        "share_count": 4,
                        "published_at": "2026-01-01T00:00:00+08:00",
                        "duration": 10,
                        "cover_file": "cover.jpg",
                    }
                ]
            }
            (root / "details.json").write_text(json.dumps(details, ensure_ascii=False), encoding="utf-8")
            transcript = {
                "video_id": video_id,
                "transcript": "这是完整原文。\n\n第二段。",
                "transcription_status": "completed",
                "transcription_seconds": 1.2,
                "transcription_rtf": 0.12,
                "audio_file": str(root / video_id / "audio.wav"),
                "audio_duration_seconds": 10.0,
                "speech_start_seconds": 0.0,
                "speech_end_seconds": 9.8,
            }
            (root / video_id / "transcript.json").write_text(
                json.dumps(transcript, ensure_ascii=False), encoding="utf-8"
            )
            path = video_transcript.write_full_view(root)
            merged = json.loads(path.read_text(encoding="utf-8"))["records"][0]
            self.assertEqual(merged["title"], "测试标题")
            self.assertEqual(merged["transcript"], "这是完整原文。\n\n第二段。")
            self.assertEqual(merged["like_count"], 1)
            self.assertEqual(merged["transcription_status"], "completed")
            self.assertTrue((root / "videos_full.csv").is_file())


if __name__ == "__main__":
    unittest.main()
