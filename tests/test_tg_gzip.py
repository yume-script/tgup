"""텔레그램 올리기: 큰 요청(파일 조각)은 gzip을 시도하지 않는다 (CPU 낭비)."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tggz-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import telethon  # noqa: F401
    import aiohttp  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, "telethon 없음")
class SkipGzipTest(unittest.TestCase):
    def test_big_request_not_gzipped(self):
        from telethon.tl.core.gzippacked import GzipPacked
        from tgup import tgaccount
        self.assertTrue(tgaccount.skip_gzip_for_big_requests())
        self.assertTrue(tgaccount.skip_gzip_for_big_requests())   # 두 번 불러도 한 번만 감싼다
        big = os.urandom(512 * 1024)
        self.assertIs(GzipPacked.gzip_if_smaller(True, big), big)
        small = b"a" * 4000
        out = GzipPacked.gzip_if_smaller(True, small)
        self.assertLess(len(out), len(small))                         # 작은 요청은 예전처럼 압축
        self.assertEqual(GzipPacked.gzip_if_smaller(False, small), small)


if __name__ == "__main__":
    unittest.main()
