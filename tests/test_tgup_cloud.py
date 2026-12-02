"""텔레그램 자동 올리기 규칙: 드라이브에서 바로 재생되는 영상(MP4·H.264)은 올리지 않기 (skip_cloud)."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tgcloud-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, "aiohttp 없음")
class CloudSkipTest(unittest.TestCase):
    def test_cloud_playable(self):
        from tgup.plex_to_tg import cloud_playable, cloud_playable_info
        self.assertTrue(cloud_playable("mp4", "h264", "aac"))
        self.assertTrue(cloud_playable("mov", "h264", ""))                      # 소리 없음
        self.assertTrue(cloud_playable("", "h264", "mp3", name="/a/b.M4V"))       # 컨테이너 모르면 확장자
        self.assertFalse(cloud_playable("mkv", "h264", "aac"))                   # 아이폰이 못 염
        self.assertFalse(cloud_playable("mp4", "hevc", "aac"))
        self.assertFalse(cloud_playable("mp4", "h264", "ac3"))
        self.assertFalse(cloud_playable("mp4", "h264", "aac", bit_depth=10))
        self.assertFalse(cloud_playable("mp4", "h264", "aac", pix_fmt="yuv420p10le"))
        info = {"format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
                "streams": [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p"},
                            {"codec_type": "audio", "codec_name": "aac"}]}
        self.assertTrue(cloud_playable_info(info, "x.mp4"))
        info["streams"][1]["codec_name"] = "eac3"
        self.assertFalse(cloud_playable_info(info, "x.mp4"))
        self.assertFalse(cloud_playable_info({}, "x.mp4"))

    def test_rule_option(self):
        from tgup import plex_to_tg
        base = {"tg": "tg", "channel": "-1001", "kind": "folder", "folder": "/tmp"}
        s = plex_to_tg.clean_settings({"rules": [{**base, "skip_cloud": True}, base,
                                                 {**base, "kind": "music", "skip_cloud": True}]})
        self.assertEqual([r["skip_cloud"] for r in s["rules"]], [True, False, False])   # (음악은 해당 없음)


if __name__ == "__main__":
    unittest.main()
