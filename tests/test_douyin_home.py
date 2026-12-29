import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import douyin_home
from yt_dlp_plugins.extractor import douyin_user


class HomepageSigning(unittest.TestCase):
    def test_url_is_recognised(self):
        url = (
            "https://www.douyin.com/user/"
            "MS4wDemoCreator?from_tab_name=main"
        )
        match = re.match(douyin_user.DouyinUserIE._VALID_URL, url)
        self.assertIsNotNone(match)
        self.assertEqual(
            match.group("id"),
            "MS4wDemoCreator",
        )

    def test_query_encoding_matches_url_search_params(self):
        self.assertEqual(
            douyin_user._encode_pairs(
                [("browser_language", "zh-CN"), ("whale_cut_token", ""), ("a", "x y~")]
            ),
            "browser_language=zh-CN&whale_cut_token=&a=x+y%7E",
        )

    def test_signature_is_stable_and_covers_uifid_and_timestamp(self):
        params = {
            "aid": "6383",
            "sec_user_id": "MS4wLjABAAAA-x_yz",
            "browser_language": "zh-CN",
            "whale_cut_token": "",
            "count": "20",
        }
        query, headers = douyin_user.signed_query(params, "UIFIDVALUE", timestamp=1767225600)
        self.assertEqual(
            query,
            "aid=6383&sec_user_id=MS4wLjABAAAA-x_yz&browser_language=zh-CN"
            "&whale_cut_token=&count=20&uifid=UIFIDVALUE&timestamp=1767225600"
            "&x-secsdk-web-signature=67796483ab77ef8f70ce43b6d7270d19",
        )
        self.assertEqual(headers["uifid"], "UIFIDVALUE")
        self.assertEqual(headers["x-secsdk-web-expire"], "1767225600")
        self.assertEqual(headers["x-secsdk-web-signature"], "67796483ab77ef8f70ce43b6d7270d19")
        self.assertEqual(len(headers["x-secsdk-web-signature"]), 32)

    def test_already_present_uifid_is_not_duplicated(self):
        query, _ = douyin_user.signed_query({"uifid": "X", "aid": "6383"}, "Y", timestamp=1)
        self.assertEqual(query.count("uifid="), 1)
        self.assertIn("uifid=X", query)
        self.assertIn("timestamp=1", query)


class HomepageItems(unittest.TestCase):
    def test_video_posts_only(self):
        video = {"aweme_id": "1", "video": {"play_addr": {}}, "statistics": {}}
        image_album = {"aweme_id": "2", "images": [{"url_list": ["x"]}], "video": {"play_addr": {}}}
        no_video = {"aweme_id": "3", "images": []}
        self.assertTrue(douyin_user.is_video_post(video))
        self.assertFalse(douyin_user.is_video_post(image_album))
        self.assertFalse(douyin_user.is_video_post(no_video))
        self.assertFalse(douyin_user.is_video_post(None))

    def test_entry_fields(self):
        item = {
            "aweme_id": "1000000000000076803",
            "desc": "帮粉丝看看他值多少钱？\n#编导",
            "create_time": 1796626227,
            "duration": 121500,
            "video": {
                "cover": {"url_list": ["https://example.test/cover.jpg"]},
                "duration": 121500,
            },
            "author": {"nickname": "薛辉小清新", "sec_uid": "MS4wLjABAAAAauthor", "uid": "123"},
            "statistics": {
                "digg_count": 7879,
                "comment_count": 12,
                "share_count": 34,
                "collect_count": 56,
                "play_count": 0,
            },
        }
        entry = douyin_user.video_from_aweme(item)
        self.assertEqual(entry["id"], "1000000000000076803")
        self.assertEqual(entry["webpage_url"], "https://www.douyin.com/video/1000000000000076803")
        self.assertEqual(entry["title"], "帮粉丝看看他值多少钱？\n#编导")
        self.assertEqual(entry["uploader"], "薛辉小清新")
        self.assertEqual(entry["thumbnail"], "https://example.test/cover.jpg")
        self.assertEqual(entry["duration"], 121)
        self.assertEqual(entry["like_count"], 7879)
        self.assertEqual(entry["comment_count"], 12)
        self.assertEqual(entry["share_count"], 34)
        self.assertEqual(entry["save_count"], 56)
        self.assertEqual(entry["view_count"], 0)
        self.assertEqual(entry["timestamp"], 1796626227)

    def test_missing_title_and_counts_are_kept_empty(self):
        entry = douyin_user.video_from_aweme(
            {"aweme_id": "12345", "desc": "  ", "video": {"play_addr": {}}, "statistics": {}}
        )
        self.assertEqual(entry["title"], "抖音视频 12345")
        self.assertNotIn("like_count", entry)
        self.assertNotIn("view_count", entry)
        self.assertEqual(entry["webpage_url"], "https://www.douyin.com/video/12345")


class HomepageCliOptions(unittest.TestCase):
    def test_browser_spec(self):
        self.assertEqual(douyin_home._browser_tuple("chrome"), ("chrome", None, None, None))
        self.assertEqual(
            douyin_home._browser_tuple("chrome:Profile 1"),
            ("chrome", "Profile 1", None, None),
        )
        self.assertIsNone(douyin_home._browser_tuple(""))
        self.assertEqual(
            douyin_home._browser_tuple(r"chrome:C:\Example\Yuntu\Default"),
            ("chrome", r"C:\Example\Yuntu\Default", None, None),
        )

    def test_parser_accepts_three_selections(self):
        parser = douyin_home._build_parser()
        for value in ("5", "10", "all"):
            args = parser.parse_args(["https://www.douyin.com/user/MS4wTest", "--count", value])
            self.assertEqual(args.count, value)

    def test_parser_accepts_login_without_url(self):
        args = douyin_home._build_parser().parse_args(["--login"])
        self.assertTrue(args.login)
        self.assertIsNone(args.url)
        self.assertEqual(args.browser, "auto")

    def test_auto_requires_dedicated_login(self):
        with patch.object(douyin_home, "_read_browser_state", return_value={}):
            with self.assertRaises(douyin_home.DouyinListError):
                douyin_home._candidate_specs("auto")

    def test_auto_only_uses_dedicated_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            douyin_home, "_read_browser_state", return_value={"browser": "chrome"}
        ), patch.object(douyin_home, "_dedicated_default_dir", return_value=Path(tmp)):
            self.assertEqual(douyin_home._candidate_specs("auto"), [f"chrome:{tmp}"])

    def test_explicit_profile_does_not_fall_back(self):
        self.assertEqual(douyin_home._candidate_specs("edge"), ["edge"])

    def test_cookie_errors_are_classified(self):
        locked = douyin_home._classify_download_error(
            Exception("Could not copy Chrome cookie database."), "chrome"
        )
        self.assertEqual(locked.kind, "cookie_locked")
        self.assertTrue(locked.needs_login)
        login = douyin_home._classify_download_error(Exception("抖音作者主页需要登录"), "chrome")
        self.assertEqual(login.kind, "login")
        self.assertTrue(login.needs_login)

    def test_bad_count_is_rejected_before_network(self):
        with self.assertRaises(douyin_home.DouyinListError):
            douyin_home.extract_author_videos(
                "https://www.douyin.com/user/MS4wTest", count="0", browser=None
            )
        with self.assertRaises(douyin_home.DouyinListError):
            douyin_home.extract_author_videos(
                "https://www.douyin.com/user/MS4wTest", count="abc", browser=None
            )


if __name__ == "__main__":
    unittest.main()
