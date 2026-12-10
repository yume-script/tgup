# -*- coding: utf-8 -*-
"""TV 녹화 (tgup/tvrec.py) + TV 녹화 규칙 (plex_to_tg media "tv"). 텔레그램에는 붙지 않는다.
녹화는 이 테스트가 띄운 작은 HTTP 서버의 MPEG-TS를 진짜 ffmpeg로 받는다 (ffmpeg가 없으면 그 테스트만 건너뜀)"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tv-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE_AIOHTTP = True
except ImportError:
    HAVE_AIOHTTP = False

from tgup import compat, tvrec  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg"))


class FakeGuide:
    def __init__(self, channels, programmes=None):
        self.channels = channels
        self.progs = programmes or {}
        self.errors, self.epg_errors = [], []

    async def load_channels(self, force=False):
        return self.channels

    async def load_epg(self, force=False):
        return {}

    def programmes(self, ch):
        return self.progs.get(ch["id"], [])

    def find(self, ch_id, name=""):
        return next((c for c in self.channels if c["id"] == ch_id), None)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="tv-")
        self.old = compat.DATA_DIR
        compat.DATA_DIR = os.path.join(self.d, "data")
        os.makedirs(compat.DATA_DIR)

    def tearDown(self):
        compat.DATA_DIR = self.old
        shutil.rmtree(self.d, ignore_errors=True)

    def save_tv(self, **kw):
        data = compat.load()
        data["tv"] = tvrec.clean_settings(kw)
        compat.save(data)


class SettingsTest(Base):
    def test_clean(self):
        s = tvrec.clean_settings({"m3u": "https://a/b.m3u\n\n# 주석\nhttps://a/b.m3u\n/srv/tv.m3u", "epg": "https://e/x.xml.gz",
                                  "iface": "192.168.0.20", "pad_before": "99", "pad_after": -1, "now_min": "2"})
        self.assertEqual(s["m3u"], "https://a/b.m3u\n/srv/tv.m3u")
        self.assertEqual((s["pad_before"], s["pad_after"], s["now_min"], s["iface"]), (30, 0, 5, "192.168.0.20"))
        with self.assertRaises(ValueError):
            tvrec.clean_settings({"m3u": "ftp://x"})
        with self.assertRaises(ValueError):
            tvrec.clean_settings({"iface": "eth0"})
        with self.assertRaises(ValueError):
            tvrec.clean_settings({"rule": "zz"}, {"r1"})
        self.assertEqual(tvrec.clean_settings({"rule": "r1"}, {"r1"})["rule"], "r1")

    def test_mcast_and_ffmpeg_args(self):
        mc = tvrec.mcast_input("udp://@239.1.1.1:1234", "10.0.0.2")
        self.assertTrue(mc.startswith("udp://@239.1.1.1:1234?"))
        self.assertIn("localaddr=10.0.0.2", mc)
        self.assertTrue(tvrec.mcast_input("rtp://239.1.1.1:5000").startswith("rtp://"))
        self.assertIsNone(tvrec.mcast_input("http://x/a.m3u8"))
        a = tvrec.ffmpeg_args({"url": "http://x/a.m3u8", "ua": "UA", "referer": "http://r/"}, "/o.ts", 60)
        self.assertEqual(a[a.index("-i") + 1], "http://x/a.m3u8")
        self.assertIn("-user_agent", a)
        self.assertEqual(a[a.index("-t") + 1], "60")
        self.assertEqual(a[a.index("-c") + 1], "copy")
        self.assertEqual(a[-3:], ["mpegts", "-y", "/o.ts"])
        b = tvrec.ffmpeg_args({"url": "udp://@239.1.1.1:1234"}, "/o.ts", 0, "10.0.0.2")
        self.assertNotIn("-reconnect", b)
        self.assertNotIn("-t", b)

    def test_names_fields_concat(self):
        start = int(time.mktime((2026, 12, 9, 21, 0, 0, 0, 0, -1)))
        rec = {"id": "abcdef1234", "title": "뉴스: 9시/특집", "ch_name": "KBS1", "start": start, "end": start + 3600, "desc": "설명"}
        key = tvrec.file_name(rec)
        self.assertEqual(key, "뉴스 9시 특집 (2026-12-09 21.00 KBS1).ts")
        folder = os.path.join(self.d, "f")
        os.makedirs(folder)
        tvrec.save_meta(folder, key, rec)
        f = tvrec.fields(tvrec.load_meta(folder, key), key)
        self.assertEqual((f["name"], f["channel"], f["date"], f["time"], f["summary"]), ("뉴스: 9시/특집", "KBS1", "2026-12-09", "21:00", "설명"))
        parts = []
        for i, b in enumerate((b"aa", b"bbb")):
            p = os.path.join(self.d, f"part{i:03d}.ts")
            with open(p, "wb") as fh:
                fh.write(b)
            parts.append(p)
        out = os.path.join(folder, key)
        self.assertEqual(tvrec.concat_parts(parts + [os.path.join(self.d, "없음.ts")], out), 5)
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), b"aabbb")
        tvrec.cleanup(folder, key)
        self.assertEqual(os.listdir(folder), [])


class RecorderTest(Base):
    def setUp(self):
        super().setUp()
        self.ch = {"id": "tv:http://x/a.m3u8", "name": "KBS1", "url": "http://x/a.m3u8", "tvg_id": "KBS1.kr"}

    def test_add_series_remove(self):
        now = time.time()
        rec = tvrec.Recorder(FakeGuide([self.ch]))
        r = rec.add(self.ch, "뉴스", now + 600, now + 1200)
        self.assertEqual(rec.add(self.ch, "뉴스", now + 600, now + 1200)["id"], r["id"])   # 같은 채널·시각은 한 번
        with self.assertRaises(ValueError):
            rec.add(self.ch, "x", now - 7200, now - 3600)
        with self.assertRaises(ValueError):
            rec.add(self.ch, "x", now, now + 13 * 3600)
        # 저장했다 다시 읽기
        again = tvrec.Recorder(FakeGuide([self.ch]))
        self.assertEqual([x["id"] for x in again.listing()], [r["id"]])
        # 매회 녹화: 지금 하는 회차는 빼고 앞으로의 것만
        prog = [[int(now) - 600, int(now) + 600, "드라마 1회", "지금 하는 회"], [int(now) + 3600, int(now) + 7200, "드라마 2회", "다음 회"],
                [int(now) + 7200, int(now) + 9000, "뉴스", ""]]
        g = FakeGuide([self.ch], {self.ch["id"]: prog})
        rec2 = tvrec.Recorder(g)
        s = rec2.add_series(self.ch, "드라마", rule="")
        self.assertEqual(asyncio.run(rec2.scan_series(now)), 1)
        self.assertEqual(asyncio.run(rec2.scan_series(now)), 0)
        booked = [x for x in rec2.recs if x.get("series") == s["id"]]
        self.assertEqual([x["title"] for x in booked], ["드라마 2회"])
        self.assertTrue(rec2.remove_series(s["id"]))
        self.assertFalse(any(x.get("series") == s["id"] for x in rec2.recs))
        self.assertTrue(asyncio.run(rec2.remove(r["id"])))

    def test_series_ignores_episode_numbers(self):
        """매회 녹화: "로멜리아 전기 (자막) (9회)"로 넣으면 회차 없는 것·다른 회차도 녹화, 자막 없는 것은 안 함"""
        m = tvrec.series_match
        kw = "로멜리아 전기 (자막) (9회)"
        self.assertTrue(m(kw, "로멜리아 전기 (자막)"))
        self.assertTrue(m(kw, "로멜리아 전기 (자막) (10회)"))
        self.assertTrue(m(kw, "로멜리아 전기 (자막) 11화"))
        self.assertFalse(m(kw, "로멜리아 전기 (더빙) (9회)"))
        self.assertTrue(m("그것이 알고 싶다 (제1400회)", "그것이 알고 싶다"))
        self.assertTrue(m("나 혼자 산다 E09", "나 혼자 산다 [EP.10]"))
        self.assertTrue(m("1박 2일", "1박 2일 시즌4 (200회)"))   # (회차가 아닌 숫자는 그대로)
        self.assertFalse(m("1박 2일", "2박 3일"))
        self.assertEqual(tvrec.series_title(kw), "로멜리아 전기 (자막)")
        self.assertEqual(tvrec.series_title("9회"), "9회")   # (다 빠지면 그대로)
        now = time.time()
        prog = [[int(now) + 600, int(now) + 2400, "로멜리아 전기 (자막)", ""],
                [int(now) + 3600, int(now) + 5400, "로멜리아 전기 (자막) (10회)", ""],
                [int(now) + 7200, int(now) + 9000, "로멜리아 전기 (더빙)", ""]]
        rec = tvrec.Recorder(FakeGuide([self.ch], {self.ch["id"]: prog}))
        s = rec.add_series(self.ch, kw, rule="")
        self.assertEqual(s["keyword"], "로멜리아 전기 (자막)")
        self.assertEqual(rec.add_series(self.ch, "로멜리아 전기 (자막) (10회)", rule="")["id"], s["id"])   # 같은 것
        self.assertEqual(asyncio.run(rec.scan_series(now)), 2)
        self.assertEqual(sorted(r["title"] for r in rec.recs), ["로멜리아 전기 (자막)", "로멜리아 전기 (자막) (10회)"])

    def test_missed_schedule_fails(self):
        now = time.time()
        rec = tvrec.Recorder(FakeGuide([self.ch]))
        r = rec.add(self.ch, "뉴스", now + 60, now + 120)
        asyncio.run(rec.tick(now + 400))   # 녹화 시간이 다 지나도록 서버가 꺼져 있었다
        self.assertEqual(rec.get(r["id"])["status"], "failed")


class TvRuleTest(Base):
    def setUp(self):
        super().setUp()
        from tgup import plex_to_tg as m
        self.m = m
        st = m.clean_settings({"rules": [{"id": "tv1", "kind": "tv", "tg": "tg", "channel": "-100", "channel_title": "녹화",
                                          "wait_subs": True, "height": 720}]})
        self.rule = st["rules"][0]
        data = compat.load()
        data["plex_to_tg"] = st
        compat.save(data)

    def test_rule_settings(self):
        r = self.rule
        self.assertEqual((r["kind"], r["media"], r["wait_subs"], r["burn_subs"], r["section_title"]), ("folder", "tv", False, False, "TV 녹화"))
        self.assertEqual(r["folder"], tvrec.rule_folder("tv1"))
        self.assertEqual(r["caption"], self.m.TV_CAPTION)
        self.assertEqual([x["id"] for x in tvrec.tv_rules()], ["tv1"])
        mir = self.m.Mirror(None, None, lambda *a: None, None)
        with self.assertRaises(ValueError):   # 파일 골라 보내기에는 쓰지 않음
            mir.send_files("tv1", ["a.ts"])

    def test_add_and_upload(self):
        m = self.m
        folder = self.rule["folder"]
        os.makedirs(folder)
        start = int(time.time()) - 3600
        rec = {"id": "abcdef1234", "title": "다큐", "ch_name": "EBS", "start": start, "end": start + 1800, "desc": "자연"}
        key = tvrec.file_name(rec)
        with open(os.path.join(folder, key), "wb") as f:
            f.write(b"ts")
        tvrec.save_meta(folder, key, rec)
        mir = m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        self.assertEqual(mir.add_tv("tv1", key, "다큐"), 1)
        self.assertEqual(mir.add_tv("tv1", key, "다큐"), 0)
        calls = []

        async def fake_upload_file(rule, k, max_gb, test=False, extra_fields=None):
            calls.append((rule, k, extra_fields))
            return "인코딩해 올림"
        mir.upload_file = fake_upload_file

        async def run():
            lane = m.Lane("tg")
            m._LANE.set(lane)
            lane.job = mir.queue[0]
            lane.current_job = {"rule": "tv1", "key": key, "tg": "tg"}
            return await mir.upload(self.rule, key, 2)
        self.assertEqual(asyncio.run(run()), "인코딩해 올림")
        rule, k, f = calls[0]
        self.assertEqual((k, f["name"], f["channel"], f["summary"]), (key, "다큐", "EBS", "자연"))
        self.assertFalse(rule["wait_subs"])
        self.assertIn("EBS", rule["caption"].format_map(f))
        self.assertEqual(os.listdir(folder), [])   # 다 올렸으니 녹화 파일·정보는 지움
        with self.assertRaises(RuntimeError):     # 없는 파일
            asyncio.run(mir.upload_tv(self.rule, key, 2))


@unittest.skipUnless(HAVE_FFMPEG and HAVE_AIOHTTP, "ffmpeg·aiohttp가 있어야 함")
class RecordTest(TvRuleTest):
    """작은 HTTP 서버의 TS 방송을 진짜 ffmpeg로 녹화 -> 다 녹화하면 TV 녹화 규칙 폴더로 옮겨 진행 목록에 넣는다"""

    def make_ts(self):
        src = os.path.join(self.d, "src.ts")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4", "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", "-f", "mpegts", src], check=True)
        with open(src, "rb") as f:
            return f.read()

    def test_record_and_hand_over(self):
        from aiohttp import web
        data = self.make_ts()

        async def handler(_req):
            return web.Response(body=data, content_type="video/mp2t")

        async def run():
            app = web.Application()
            app.router.add_get("/live.ts", handler)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            ch = {"id": "tv:live", "name": "테스트", "url": f"http://127.0.0.1:{port}/live.ts"}
            got = []
            rec = tvrec.Recorder(FakeGuide([ch]), enqueue=lambda r, k, t: got.append((r, k, t)))
            now = time.time()
            r = rec.add(ch, "시험 방송", now, now + 3, "설명", rule="tv1", now=True)
            await rec.tick(now)
            self.assertIn(r["id"], rec.jobs)
            for _ in range(100):   # ffmpeg가 (원본이 끝나서) 끝날 때까지
                if not rec.jobs[r["id"]].alive():
                    break
                await asyncio.sleep(0.1)
            await rec.tick(now + 10)   # 녹화 시간이 지남 -> 마무리
            await runner.cleanup()
            return rec, r, got
        rec, r, got = asyncio.run(run())
        r = rec.get(r["id"])
        self.assertEqual(r["status"], "done", r.get("error"))
        self.assertTrue(r["queued"])
        self.assertGreater(r["size"], 1000)
        self.assertEqual(got, [("tv1", os.path.basename(r["file"]), "시험 방송")])
        self.assertTrue(os.path.exists(r["file"]))
        self.assertEqual(os.path.dirname(r["file"]), tvrec.rule_folder("tv1"))
        self.assertEqual(tvrec.load_meta(tvrec.rule_folder("tv1"), os.path.basename(r["file"]))["title"], "시험 방송")
        self.assertFalse(os.path.exists(tvrec.work_folder(r["id"])))
        # 받은 파일이 재생되는 TS인지
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", r["file"]],
                             capture_output=True, text=True)
        self.assertIn("video", out.stdout)
        self.assertIn("audio", out.stdout)


if __name__ == "__main__":
    unittest.main()
