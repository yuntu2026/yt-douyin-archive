import tempfile
import unittest
from pathlib import Path

import video_details


def sample_info():
    return {
        "id": "1000000000000036707",
        "title": "标题与描述相同",
        "description": "标题与描述相同",
        "channel": "薛辉小清新",
        "channel_url": "https://www.douyin.com/user/MS4wAuthor",
        "uploader": "ycdd55",
        "uploader_url": "https://www.douyin.com/user/ycdd55",
        "webpage_url": "https://www.douyin.com/video/1000000000000036707",
        "like_count": 1472,
        "save_count": 261,
        "comment_count": 216,
        "repost_count": 170,
        "timestamp": 1796882628,
        "duration": 104,
        "thumbnail": "https://img.test/thumbnail.jpg",
        "thumbnails": [
            {"id": "cover", "url": "https://img.test/cover.jpg"},
            {"id": "origin_cover", "url": "https://img.test/origin.jpg"},
        ],
    }


def sample_entry():
    return {
        "id": "1000000000000036707",
        "title": "标题与描述相同",
        "description": "标题与描述相同",
        "uploader": "薛辉小清新",
        "uploader_id": "MS4wAuthor",
        "webpage_url": "https://www.douyin.com/video/1000000000000036707",
        "thumbnail": "https://img.test/list-card.jpg",
        "like_count": 1472,
        "save_count": 261,
        "comment_count": 216,
        "share_count": 170,
        "timestamp": 1796882628,
        "duration": 104,
    }


class DetailMapping(unittest.TestCase):
    def test_cover_prefers_current_cover(self):
        info = sample_info()
        self.assertEqual(
            video_details.cover_candidates(info),
            [
                ("https://img.test/cover.jpg", "cover"),
                ("https://img.test/origin.jpg", "origin_cover"),
                ("https://img.test/thumbnail.jpg", "thumbnail"),
            ],
        )

    def test_image_format_is_detected_from_bytes(self):
        self.assertEqual(video_details.image_extension(b"\xff\xd8\xff\xe0data"), ".jpg")
        self.assertEqual(
            video_details.image_extension(b"\x89PNG\r\n\x1a\n" + b"rest"), ".png"
        )
        self.assertEqual(
            video_details.image_extension(b"RIFF\x00\x00\x00\x00WEBPdata"), ".webp"
        )
        with self.assertRaises(ValueError):
            video_details.image_extension(b"not an image")

    def test_records_use_numeric_counts_and_the_public_author_fields(self):
        cover = {"file": "cover.jpg", "url": "https://img.test/list-card.jpg", "source": "list_card", "bytes": 10, "sha256": "a"}
        detail_cover = {"file": "cover_detail.jpg", "url": "https://img.test/cover.jpg", "source": "cover", "bytes": 11, "sha256": "b"}
        record = video_details.map_detail(sample_info(), sample_entry(), cover, detail_cover)
        self.assertEqual(record["video_id"], "1000000000000036707")
        self.assertEqual(record["title"], "标题与描述相同")
        self.assertEqual(record["description"], "标题与描述相同")
        self.assertEqual(record["author"], "薛辉小清新")
        self.assertEqual(record["author_homepage"], "https://www.douyin.com/user/MS4wAuthor")
        self.assertEqual(record["video_url"], "https://www.douyin.com/video/1000000000000036707")
        self.assertEqual(record["like_count"], 1472)
        self.assertEqual(record["save_count"], 261)
        self.assertEqual(record["comment_count"], 216)
        self.assertEqual(record["share_count"], 170)
        self.assertEqual(record["duration"], 104)
        self.assertEqual(record["published_at"], "2026-12-10T14:03:48+08:00")
        self.assertEqual(record["cover_source"], "list_card")
        self.assertEqual(record["cover_url"], "https://img.test/list-card.jpg")
        self.assertEqual(record["cover_detail_url"], "https://img.test/cover.jpg")
        self.assertEqual(record["cover_detail_source"], "cover")
        self.assertIsInstance(record["like_count"], int)
        self.assertEqual(record["missing_fields"], [])

    def test_title_uses_full_description_and_same_source(self):
        info = sample_info()
        info["title"] = "很长的标题会被 yt-dlp 截断..."
        info["description"] = "很长的标题会被 yt-dlp 截断，但描述字段保留完整内容。"
        record = video_details.map_detail(info, sample_entry(), None, None)
        self.assertEqual(record["title"], info["description"])
        self.assertEqual(record["description"], info["description"])

    def test_missing_fields_are_null_and_listed_while_zero_is_kept(self):
        info = sample_info()
        info.update(
            like_count=0,
            save_count=None,
            comment_count=None,
            repost_count=None,
            timestamp=None,
            duration=None,
            channel_url=None,
            uploader_url=None,
        )
        record = video_details.map_detail(info, sample_entry(), None, None)
        self.assertEqual(record["like_count"], 0)
        self.assertIsNone(record["save_count"])
        self.assertIsNone(record["comment_count"])
        self.assertIsNone(record["share_count"])
        self.assertIsNone(record["published_at"])
        self.assertIsNone(record["duration"])
        for field in (
            "author_homepage",
            "cover_file",
            "save_count",
            "comment_count",
            "share_count",
            "published_at",
            "duration",
        ):
            self.assertIn(field, record["missing_fields"])
        self.assertNotIn("like_count", record["missing_fields"])

    def test_failed_record_keeps_a_clear_error_and_missing_fields(self):
        record = video_details._failed_record(sample_entry(), "network failed")
        self.assertEqual(record["error"], "network failed")
        self.assertIsNone(record["like_count"])
        self.assertIn("like_count", record["missing_fields"])
        self.assertIn("cover_file", record["missing_fields"])


class DetailVerification(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        folder = Path(self.tmp)
        primary = folder / "cover.jpg"
        detail = folder / "cover_detail.jpg"
        primary.write_bytes(b"primary")
        detail.write_bytes(b"detail")
        self.cover = {"file": str(primary), "url": "https://img.test/list-card.jpg", "source": "list_card", "bytes": 7, "sha256": "a"}
        self.detail_cover = {"file": str(detail), "url": "https://img.test/cover.jpg", "source": "cover", "bytes": 6, "sha256": "b"}
        self.record = video_details.map_detail(
            sample_info(), sample_entry(), self.cover, self.detail_cover
        )
        self.reference = sample_entry()

    def test_compare_matches_the_reference(self):
        result = video_details.compare_record(
            self.record, self.reference, "https://www.douyin.com/user/MS4wAuthor"
        )
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["missing_fields"], [])
        self.assertTrue(result["checks"]["cover_files"]["ok"])

    def test_compare_treats_a_one_count_movement_as_a_live_delta(self):
        reference = sample_entry()
        reference["like_count"] = 1473
        result = video_details.compare_record(
            self.record, reference, "https://www.douyin.com/user/MS4wAuthor?from_tab_name=main"
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(
            result["live_deltas"],
            [
                {
                    "field": "like_count",
                    "label": "点赞数",
                    "detail": 1472,
                    "reference": 1473,
                }
            ],
        )
        self.assertTrue(result["checks"]["author_homepage"]["ok"])

    def test_compare_reports_a_stable_field_mismatch(self):
        reference = sample_entry()
        reference["title"] = "另一个标题"
        reference["duration"] = 999
        result = video_details.compare_record(
            self.record, reference, "https://www.douyin.com/user/MS4wAuthor"
        )
        self.assertFalse(result["passed"])
        self.assertIn("标题", result["mismatches"])
        self.assertIn("视频时长", result["mismatches"])

    def test_cover_url_comparison_ignores_cdn_host_and_rotating_signature(self):
        self.record["cover_url"] = "https://p3-pc-sign.douyinpic.com/asset/card.jpeg?signature=old"
        reference = sample_entry()
        reference["thumbnail"] = "https://p9-pc-sign.douyinpic.com/asset/card.jpeg?signature=new"
        result = video_details.compare_record(
            self.record, reference, "https://www.douyin.com/user/MS4wAuthor"
        )
        self.assertTrue(result["checks"]["cover_url"]["ok"], result)
        self.assertTrue(result["passed"], result)

    def test_compare_flags_missing_cover_file(self):
        Path(self.cover["file"]).unlink()
        result = video_details.compare_record(
            self.record, self.reference, "https://www.douyin.com/user/MS4wAuthor"
        )
        self.assertFalse(result["passed"])
        self.assertFalse(result["checks"]["cover_files"]["ok"])


if __name__ == "__main__":
    unittest.main()
