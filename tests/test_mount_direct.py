# -*- coding: utf-8 -*-
"""rclone 마운트 원본을 복사하지 않고 바로 처리 (설정 mount_direct, 기본 켬) - 진짜 ffmpeg로
- 인코딩이 필요 없는 mp4: 복사 없이 마운트에서 바로 올림
- 인코딩이 필요한 영상: 복사 없이 마운트에서 읽으며 인코딩
- 바로 인코딩하다 실패하면 그 파일만 서버로 복사해 다시
- 설정을 끄면 예전처럼 늘 먼저 복사"""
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
                        "-c:v", vcodec, *(["-pix_fmt", "yuv420p"] if vcodec == "libx264" else []), "-c:a", acodec, path], check=True)
        return name

    def run_one(self, kind, mount_direct=True, fail_first=False):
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
        orig_net, orig_load = folder_watch.on_network_drive, m.load_settings
        orig_bring, orig_enc = m.Mirror._bring_local_safe, m.Mirror._encode_burn
        folder_watch.on_network_drive = lambda p, *a, **k: str(p).startswith(root)   # 이 폴더를 rclone 마운트로 친다
        m.load_settings = lambda: st

        async def bring(self, src, subs, tmp, title, kind="video"):
            copies.append(src)
            return await orig_bring(self, src, subs, tmp, title, kind)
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
            return await mir.upload(rule, name, 2, test=True)
        try:
            note = asyncio.run(run())
        finally:
            folder_watch.on_network_drive, m.load_settings = orig_net, orig_load
            m.Mirror._bring_local_safe, m.Mirror._encode_burn = orig_bring, orig_enc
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


if __name__ == "__main__":
    unittest.main()
