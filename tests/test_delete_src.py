"""텔레그램 자동 올리기 규칙: 원본 삭제 (delete_src) - 기본은 지우지 않음, 다 올린 뒤에만, 올려 보기는 지우지 않음."""
import asyncio
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tgdelsrc-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, "aiohttp 없음")
class DeleteSrcTest(unittest.TestCase):
    def test_rule_option(self):
        from tgup import plex_to_tg
        base = {"tg": "tg", "channel": "-1001", "kind": "folder", "folder": "/tmp"}
        s = plex_to_tg.clean_settings({"rules": [{**base, "delete_src": True}, base, {**base, "kind": "music", "delete_src": True},
                                                 {**base, "kind": "youtube", "delete_src": True}, {**base, "kind": "tv", "delete_src": True}]})
        self.assertEqual([r["delete_src"] for r in s["rules"]], [True, False, True, False, False])   # 기본은 끔, 유튜브·TV는 해당 없음

    def test_delete_folder_file(self):
        from tgup import folder_watch
        from tgup.p2t.upload import MirrorUpload
        d = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(d, "sub"))
        for n in ("a.mkv", "sub/b.mkv"):
            open(os.path.join(d, n), "w").close()
        up = types.SimpleNamespace(_job=None)
        run = lambda rule, **kw: asyncio.run(MirrorUpload._delete_src(up, rule, **kw))  # noqa: E731
        self.assertEqual(run({"delete_src": False}, folder=d, key="a.mkv"), "")             # 기본: 지우지 않음
        self.assertTrue(os.path.exists(os.path.join(d, "a.mkv")))
        up._job = {"test": True}                                                           # 올려 보기: 지우지 않음
        self.assertEqual(run({"delete_src": True}, folder=d, key="a.mkv"), "")
        self.assertTrue(os.path.exists(os.path.join(d, "a.mkv")))
        up._job = {"force": True}                                                          # 다시 올리기·지금 올리기는 지움
        self.assertEqual(run({"delete_src": True}, folder=d, key="sub/b.mkv"), "원본 지움")
        self.assertFalse(os.path.exists(os.path.join(d, "sub/b.mkv")))
        self.assertIn("지우지 못함", run({"delete_src": True}, folder=d, key="sub/b.mkv"))  # 이미 없음 - 실패로 치지 않고 기록만
        self.assertIn("지우지 못함", run({"delete_src": True}, folder=d, key="../x.mkv"))   # 폴더 밖
        p = os.path.join(d, "a.mkv")
        self.assertEqual(run({"delete_src": True}, path=p), "원본 지움")                    # Plex: 이 서버의 파일 경로
        self.assertFalse(os.path.exists(p))
        self.assertIn("지우지 못함", run({"delete_src": True}, path=""))
        with self.assertRaises(folder_watch.FolderError):
            asyncio.run(folder_watch.delete_source(d, "none.mkv"))


if __name__ == "__main__":
    unittest.main()
