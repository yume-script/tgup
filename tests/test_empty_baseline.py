"""폴더 규칙: 제대로 읽은 빈 폴더는 빈 기준을 잡아 첫 파일을 줄에 넣고, 마운트가 빠진 것 같으면 기준을 미룬다."""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tgempty-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False


def _mounts(*lines):
    p = tempfile.mktemp(dir=TMP)
    with open(p, "w") as f:
        f.write("\n".join(lines) + "\n")
    return p


class EmptyDoubtTest(unittest.TestCase):
    def test_local(self):
        from tgup import folder_watch as fw
        d = tempfile.mkdtemp(dir=TMP)
        run = lambda folder, m: asyncio.run(fw.empty_doubt(folder, m))  # noqa: E731
        root_only = _mounts("/dev/sda1 / ext4 rw 0 0")
        self.assertEqual(run(d, root_only), "")                                   # /mnt 밖의 빈 폴더: 믿음
        self.assertIn("읽지 못", run(os.path.join(d, "none"), root_only))          # 못 읽음
        self.assertEqual(run("gdrive:영화", root_only), "")                        # rclone 원격: scan 성공이면 믿음
        os.makedirs(os.path.join(d, "sub"))
        self.assertEqual(fw._empty_doubt_local(d, root_only), "")                 # 하위 폴더가 보이면 제대로 읽은 것

    def test_mount_missing(self):
        from tgup import folder_watch as fw
        d = tempfile.mkdtemp(dir=TMP)
        old = fw.MOUNT_ROOTS
        fw.MOUNT_ROOTS = (fw._real(TMP) + "/",)   # 시험 폴더를 /mnt 자리로 본다
        try:
            self.assertIn("마운트", fw._empty_doubt_local(d, _mounts("/dev/sda1 / ext4 rw 0 0")))   # 루트에 있는 텅 빈 자리
            self.assertEqual(fw._empty_doubt_local(d, _mounts("/dev/sda1 / ext4 rw 0 0",
                                                              f"gd: {fw._real(TMP)} fuse.rclone rw 0 0")), "")  # 드라이브가 붙어 있음
        finally:
            fw.MOUNT_ROOTS = old


@unittest.skipUnless(HAVE, "aiohttp 없음")
class EmptyBaselineTest(unittest.TestCase):
    def _mirror(self, folder, rid):
        from tgup import plex_to_tg as m
        mir = m.Mirror(None, None, lambda *a: None, None)
        mir.queue = []
        st = {"rules": [{"id": rid, "kind": "folder", "folder": folder, "enabled": True, "section_title": "영화"}]}
        return m, mir, st

    def test_first_file_queued_once(self):
        d = tempfile.mkdtemp(dir=TMP)
        m, mir, st = self._mirror(d, "first")
        asyncio.run(mir.check_all(st))                                   # 08:26 빈 폴더 - 빈 기준
        rs = m.load_state()["rules"]["first"]
        self.assertIn("baseline", rs)
        self.assertEqual(rs["known"], [])
        p = os.path.join(d, "케어테이커 (2025).mp4")                      # 08:29 새 파일 (다 올라옴)
        with open(p, "wb") as f:
            f.write(b"x" * 10)
        os.utime(p, (1, 1))
        asyncio.run(mir.check_all(st))                                   # 08:35 - 줄에 들어가야 한다
        asyncio.run(mir.check_all(st))                                   # 한 번만
        self.assertEqual([j["key"] for j in mir.queue], ["케어테이커 (2025).mp4"])

    def test_doubt_defers(self):
        from tgup import folder_watch as fw
        d = tempfile.mkdtemp(dir=TMP)
        m, mir, st = self._mirror(d, "defer")
        orig = fw.empty_doubt

        async def doubt(folder, mounts_file="/proc/mounts"):
            return "폴더가 텅 비어 있고 드라이브가 붙어 있지 않은 것 같습니다 (마운트 확인)"
        fw.empty_doubt = doubt
        try:
            with self.assertRaises(RuntimeError) as e:
                asyncio.run(mir.check_all(st))
            self.assertIn("기준을 잡지 않았습니다", str(e.exception))
            self.assertNotIn("baseline", m.load_state()["rules"].get("defer", {}))
        finally:
            fw.empty_doubt = orig
        open(os.path.join(d, "old.mkv"), "w").close()                    # 드라이브가 붙음 - 있던 파일은 기준으로
        asyncio.run(mir.check_all(st))
        self.assertEqual(mir.queue, [])
        self.assertEqual(len(m.load_state()["rules"]["defer"]["known"]), 1)


if __name__ == "__main__":
    unittest.main()
