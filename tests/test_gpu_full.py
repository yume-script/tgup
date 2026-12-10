# -*- coding: utf-8 -*-
"""그래픽 칩에서 모두 (풀기·줄이기·인코딩 - 화면을 CPU로 내려받지 않음): Intel·AMD 인코더 + 자막 안 입힐 때.
실패하면 인코더는 고장으로 기억하지 않고 예전 방식(CPU로 줄여 그래픽 칩으로 인코딩)으로 다시"""
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="gpu-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

INFO = {"streams": [{"index": 0, "codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p10le", "height": 1080, "profile": "Main 10"},
                    {"index": 1, "codec_type": "audio", "codec_name": "aac"}]}


class GpuFullPlanTest(unittest.TestCase):
    def setUp(self):
        from tgup import folder_watch as fw
        self.fw = fw
        self.dev = os.path.join(TMP, "renderD128")
        open(self.dev, "w").close()
        self.enc = {"name": "qsv", "device": self.dev, "hw_decode": True}

    def test_full_gpu_when_no_burn(self):
        plan = self.fw.encode_plan(INFO, ".mkv", 720, None, self.enc)
        self.assertTrue(plan.gpu_full)
        self.assertEqual(plan.pre, ["-hwaccel", "vaapi", "-hwaccel_device", self.dev, "-hwaccel_output_format", "vaapi"])
        args = plan[0]
        self.assertEqual(args[args.index("-vf") + 1], "scale_vaapi=w=-2:h=720:format=nv12")   # 줄이기·10비트 -> 8비트도 그래픽 칩이
        self.assertEqual(args[args.index("-c:v") + 1], "h264_vaapi")
        self.assertNotIn("hwupload", " ".join(args))                    # CPU로 내려받았다 올리는 왕복 없음
        self.assertIn("그래픽 칩에서 모두", plan[1])
        small = dict(INFO, streams=[dict(INFO["streams"][0], height=480), INFO["streams"][1]])
        plan = self.fw.encode_plan(small, ".mkv", 720, None, self.enc)   # 줄이지 않아도 (HEVC -> H.264)
        self.assertEqual(plan[0][plan[0].index("-vf") + 1], "scale_vaapi=format=nv12")

    def test_old_way_when_burning_or_off(self):
        for enc, burn in ((self.enc, "sub.srt"), ({**self.enc, "gpu_full": False}, None), ({**self.enc, "hw_decode": False}, None),
                          ({"name": "cpu"}, None)):
            plan = self.fw.encode_plan(INFO, ".mkv", 720, burn, enc)
            self.assertFalse(plan.gpu_full, (enc, burn))
        plan = self.fw.encode_plan(INFO, ".mkv", 720, "sub.srt", self.enc)
        self.assertIn("hwupload=extra_hw_frames=64", plan[0][plan[0].index("-vf") + 1])   # 자막 입히기: 예전처럼 CPU를 거쳐
        mpeg4 = dict(INFO, streams=[dict(INFO["streams"][0], codec_name="mpeg4"), INFO["streams"][1]])
        self.assertFalse(self.fw.encode_plan(mpeg4, ".mkv", 720, None, self.enc).gpu_full)   # 그래픽 칩이 못 푸는 코덱

    @unittest.skipUnless(HAVE, "aiohttp 필요")
    def test_falls_back_without_blaming_encoder(self):
        from tgup import plex_to_tg as m
        fw = self.fw
        fw._HW_OK.clear()
        fw._HW_OK["qsv"] = True
        st = m.clean_settings({"encoder": "qsv"})
        orig = (m.common.load_settings, fw.pick_encoder)
        m.common.load_settings = lambda: st
        dev = self.dev

        async def pick(setting="auto", preset="superfast"):
            return {"name": "qsv", "preset": preset, "device": dev}
        fw.pick_encoder = pick
        runs = []

        async def fake_encode(self_, src, args, out, duration, title, phase, cwd, pre=(), slot=True):
            runs.append("h264_vaapi" in args)
            if "-hwaccel_output_format" in pre:
                raise RuntimeError("Impossible to convert between the formats")

        async def go():
            mir = m.Mirror(None, None, lambda *a: None, None)
            mir._encode = fake_encode.__get__(mir)
            return await mir._encode_plan("in.mkv", lambda enc: fw.encode_plan(INFO, ".mkv", 720, None, enc), "out.mp4", 10, "t", TMP)
        try:
            plan = asyncio.run(go())
        finally:
            m.common.load_settings, fw.pick_encoder = orig
        self.assertEqual(runs, [True, False])                     # 그래픽 칩에서 모두 -> 예전 방식(h264_qsv)
        self.assertEqual(plan.encoder, "qsv")
        self.assertFalse(plan.gpu_full)
        self.assertTrue(fw._HW_OK.get("qsv"))                      # 인코더는 고장으로 기억하지 않음


if __name__ == "__main__":
    unittest.main()
