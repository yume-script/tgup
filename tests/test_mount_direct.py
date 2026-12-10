# -*- coding: utf-8 -*-
"""rclone 마운트 원본을 복사하지 않고 바로 처리 (설정 mount_direct, 기본 켬) - 진짜 ffmpeg로
- 인코딩이 필요 없는 mp4: 복사 없이 마운트에서 바로 올림
- 인코딩이 필요한 영상: 복사 없이 마운트에서 읽으며 인코딩
- 바로 인코딩하다 실패하면 그 파일만 서버로 복사해 다시
- 설정을 끄면 예전처럼 늘 먼저 복사
- 한도보다 커서 나눌 때: 인코딩한 결과는 다시 복사하지 않고, 원본을 나눌 때 임시 폴더 자리가 모자라면 마운트에서 바로 나눔"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="mount-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    import telethon  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@unittest.skipUnless(HAVE and HAVE_FFMPEG, "aiohttp·telethon·ffmpeg 필요")
class MountDirectTest(unittest.TestCase):
    def make(self, root, name, vcodec, acodec):
        path = os.path.join(root, name)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x240:r=10:d=3", "-f", "lavfi", "-i", "sine=d=3",
                        "-c:v", vcodec, "-g", "5", *(["-pix_fmt", "yuv420p"] if vcodec == "libx264" else []), "-c:a", acodec, path], check=True)
        return name

    def run_one(self, kind, mount_direct=True, fail_first=False, split=False, free=None):
        from tgup import compat, folder_watch, plex_to_tg as m
        compat.DATA_DIR = tempfile.mkdtemp(prefix="mount-data-")
        root = tempfile.mkdtemp(prefix="mount-src-")
        name = self.make(root, "Ready.2026.mp4", "libx264", "aac") if kind == "mp4" else \
            self.make(root, "Show.S01E01.mkv", "mpeg4", "mp3")
        sent, copies = [], []

        class Client:
            async def send_file(self, peer, path, **kw):
                sent.append(path)
                return types.SimpleNamespace(id=len(sent))

            async def get_me(self):
                return types.SimpleNamespace(premium=False)

        class Tg:
            async def authorized_client(self):
                return Client()

            async def peer(self, ch):
                return ch
        st = m.clean_settings({"mount_direct": mount_direct, "rules": [
            {"id": "f1", "kind": "folder", "folder": root, "tg": "tg", "channel": "-100", "wait_subs": False, "burn_subs": False, "height": 720}]})
        rule = st["rules"][0]
        orig_net, orig_load = folder_watch.on_network_drive, m.common.load_settings
        orig_bring, orig_enc = m.Mirror._bring_local_safe, m.Mirror._encode_burn
        orig_du = m.shutil.disk_usage
        size = os.path.getsize(os.path.join(root, name))
        # split: 한도를 원본의 0.6배로 (인코딩한 결과도 원본보다 커지도록 아래에서 원본을 키우지 않으므로 mp4로만 씀)
        max_gb = size * 0.6 / (m.PART_LIMIT * 0.97) if split else 2
        if free is not None:   # 임시 폴더에 남은 자리 (원본의 몇 배)
            m.shutil.disk_usage = lambda p: types.SimpleNamespace(total=0, used=0, free=int(m.SPACE_MARGIN + size * free))
        folder_watch.on_network_drive = lambda p, *a, **k: str(p).startswith(root)   # 이 폴더를 rclone 마운트로 친다
        m.common.load_settings = lambda: st

        async def bring(self, src, subs, tmp, title, kind="video", **kw):
            copies.append(src)
            return await orig_bring(self, src, subs, tmp, title, kind, **kw)
        m.Mirror._bring_local_safe = bring
        fails = [fail_first]

        async def enc(self, local, *a, **k):
            if fails[0] and local.startswith(root):   # 마운트에서 읽다가 끊김
                fails[0] = False
                raise RuntimeError("ffmpeg: Input/output error")
            return await orig_enc(self, local, *a, **k)
        m.Mirror._encode_burn = enc

        async def run():
            mir = m.Mirror(None, None, lambda *a: Tg(), None)
            mir._duplicate = lambda *a, **k: asyncio.sleep(0, "")
            mir._find_poster = lambda *a, **k: asyncio.sleep(0, "")
            lane = m.Lane("tg")
            m._LANE.set(lane)
            lane.current_job = {"rule": "f1", "key": name, "tg": "tg"}
            return await mir.upload(rule, name, max_gb, test=True)
        try:
            note = asyncio.run(run())
        finally:
            folder_watch.on_network_drive, m.common.load_settings = orig_net, orig_load
            m.Mirror._bring_local_safe, m.Mirror._encode_burn = orig_bring, orig_enc
            m.shutil.disk_usage = orig_du
            shutil.rmtree(root, ignore_errors=True)
        return sent, copies, note, root

    def test_mp4_uploaded_straight_from_mount(self):
        sent, copies, note, root = self.run_one("mp4")
        self.assertEqual(copies, [])                                   # 복사하지 않음
        self.assertEqual([p.startswith(root) for p in sent], [True])   # 마운트의 원본을 그대로 올림
        self.assertIn("마운트에서 바로 올림", note)

    def test_encode_reads_mount(self):
        sent, copies, note, root = self.run_one("mkv")
        self.assertEqual(copies, [])
        self.assertTrue(sent and not sent[0].startswith(root) and sent[0].endswith(".mp4"))   # 인코딩 결과(임시 폴더)를 올림
        self.assertIn("마운트에서 바로 인코딩", note)

    def test_falls_back_to_copy(self):
        sent, copies, note, root = self.run_one("mkv", fail_first=True)
        self.assertEqual(len(copies), 1)                               # 실패한 그 파일만 복사해서 다시
        self.assertTrue(sent and sent[0].endswith(".mp4"))
        self.assertIn("서버로 복사 후 처리", note)

    def test_setting_off_copies_first(self):
        sent, copies, note, root = self.run_one("mp4", mount_direct=False)
        self.assertEqual(len(copies), 1)
        self.assertTrue(sent and not sent[0].startswith(root))
        self.assertIn("서버로 복사 후 처리", note)

    def test_split_copies_source_when_space(self):
        sent, copies, note, root = self.run_one("mp4", split=True, free=2.5)
        self.assertEqual(len(copies), 1)                               # 나누려고 서버로 복사
        self.assertTrue(len(sent) >= 2 and not any(p.startswith(root) for p in sent))
        self.assertIn("서버로 복사 후 처리", note)

    def test_split_from_mount_when_short_of_space(self):
        # 복사본 + 조각(원본의 두 배)은 안 되고 조각 자리(원본만큼)만 있음 - 실패하지 않고 마운트에서 바로 나눈다
        sent, copies, note, root = self.run_one("mp4", split=True, free=1.5)
        self.assertTrue(len(sent) >= 2 and not any(p.startswith(root) for p in sent))
        self.assertIn("마운트에서 바로 나눔", note)
        self.assertNotIn("서버로 복사 후 처리", note)

    def test_split_no_room_at_all(self):
        with self.assertRaises(RuntimeError) as cm:
            self.run_one("mp4", split=True, free=0.5)
        self.assertIn("자리가 모자랍니다", str(cm.exception))

    def test_encoded_result_not_copied_again_for_split(self):
        # 마운트에서 바로 인코딩한 결과(임시 폴더)가 한도보다 크면 그것을 그대로 나눈다 - 예전에는 그 결과를 또 복사하려다
        # 자리 확인(원본의 2.2배)에 걸려 실패했다 (인코딩은 남겨 둔 결과를 써서 다시 시도도 1초 만에 같은 실패)
        from tgup import plex_to_tg as m
        orig_split = m.Mirror._split

        async def split(self, src, base, ext, duration, limit, title):   # (나누기 자체는 다른 시험에서)
            split.src = src
            return [(src, 0, duration / 2), (src, duration / 2, duration / 2)]
        m.Mirror._split = split
        orig_size = m.os.path.getsize
        try:
            m.os.path.getsize = lambda p: orig_size(p) * (10 ** 6 if p.endswith(".mp4") and "mount-src-" not in p else 1)
            sent, copies, note, root = self.run_one("mkv", free=1.5)
        finally:
            m.Mirror._split, m.os.path.getsize = orig_split, orig_size
        self.assertEqual(copies, [])                                   # 원본도, 인코딩한 결과도 복사하지 않음
        self.assertTrue(split.src.endswith(".mp4") and not split.src.startswith(root))   # 임시 폴더의 인코딩 결과를 나눔
        self.assertTrue(len(sent) >= 2)
        self.assertIn("마운트에서 바로 인코딩", note)


if __name__ == "__main__":
    unittest.main()
