# -*- coding: utf-8 -*-
"""텔레그램 자동 올리기 - 유튜브 규칙 (tgup/youtube.py, Mirror.add_youtube / upload_youtube). 유튜브·텔레그램에는 붙지 않는다 (가짜 yt-dlp)"""
import asyncio
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="yt-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp  # noqa: F401
    HAVE_AIOHTTP = True
except ImportError:
    HAVE_AIOHTTP = False

from tgup import compat, youtube  # noqa: E402

# 가짜 yt-dlp: -o 틀대로 영상·정보·한국어 자막을 만들고 진행 줄을 찍는다 (재생목록은 id 두 개)
FAKE = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if "--flat-playlist" in a and a[a.index("--print") + 1] != "id":
    for vid, title in json.loads(os.environ.get("FAKE_LIST") or "[]"):
        print(a[a.index("--print") + 1].replace("%(id)s", vid).replace("%(title)s", title))
    if os.environ.get("FAKE_LIST_FAIL"):
        print(os.environ["FAKE_LIST_FAIL"], file=sys.stderr); sys.exit(1)
    sys.exit(0)
if "--flat-playlist" in a:
    print("aaaaaaaaaaa"); print("bbbbbbbbbbb"); sys.exit(0)
if "nsfw" in a[-1]:
    print("ERROR: [twitter] 123: NSFW tweet requires authentication. Use --cookies", file=sys.stderr); sys.exit(1)
if "fail" in a[-1]:
    print("ERROR: [youtube] fail: Video unavailable", file=sys.stderr); sys.exit(1)
out = a[a.index("-o") + 1]
vid = a[-1].split("v=")[-1]
base = out.replace(".%(ext)s", "")
open(base + ".mp4", "wb").write(b"x" * 1000)
if "video.twimg.com/" in a[-1]:
    json.dump({"id": "abc", "title": "abcDEF", "extractor_key": "Generic", "webpage_url": a[-1]}, open(base + ".info.json", "w"))
elif "x.com/" in a[-1]:
    json.dump({"id": "1790000000000000001", "title": "냥이 - 오늘의 고양이 https://t.co/abc", "uploader": "냥이",
               "uploader_id": "nyang", "upload_date": "20251120", "extractor_key": "Twitter",
               "description": "오늘의 고양이 https://t.co/abc\n둘째 줄", "webpage_url": a[-1]}, open(base + ".info.json", "w"))
else:
  json.dump({"id": vid, "title": "고양이 / 영상: 1편", "uploader": "냥채널", "upload_date": "20250102",
           "description": "설명입니다", "webpage_url": a[-1], "formats": [1, 2, 3]}, open(base + ".info.json", "w"))
open(base + ".ko.srt", "w").write("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
print("yp:500/1000"); print("yp:1000/1000")
with open(os.environ["FAKE_ARGS"], "w") as f:
    json.dump(a, f)
'''


class ParseTest(unittest.TestCase):
    def test_video_id(self):
        v = "dQw4w9WgXcQ"
        for u in (f"https://www.youtube.com/watch?v={v}&t=10s", f"https://youtu.be/{v}?si=x", f"https://m.youtube.com/shorts/{v}",
                  f"https://www.youtube.com/live/{v}", f"https://www.youtube.com/embed/{v}", f"https://music.youtube.com/watch?v={v}&list=PLx"):
            self.assertEqual(youtube.video_id(u), v, u)
        for u in ("https://example.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=short", "nope"):
            self.assertEqual(youtube.video_id(u), "")
        self.assertEqual(youtube.playlist_id("https://www.youtube.com/playlist?list=PLabcdefghij123"), "PLabcdefghij123")
        self.assertEqual(youtube.split_urls("https://a.b/1\n https://a.b/1, https://a.b/2 글"), ["https://a.b/1", "https://a.b/2"])

    def test_fields_and_caption(self):
        from tgup.plex_to_tg import make_caption
        f = youtube.fields({"title": "제목", "uploader": "채널", "upload_date": "20240305", "webpage_url": "https://youtu.be/x",
                            "description": "가" * 700}, {})
        self.assertEqual((f["date"], f["year"]), ("2024-03-05", ""))
        self.assertTrue(f["summary"].endswith("…") and len(f["summary"]) == 601)
        cap = make_caption(youtube.YT_CAPTION, f)
        self.assertTrue(cap.startswith("제목\n\n📺 채널 · 2024-03-05\n🔗 https://youtu.be/x"))

    def test_x_post(self):
        t = "1790000000000000001"
        for u in (f"https://x.com/nyang/status/{t}", f"https://twitter.com/nyang/status/{t}?s=20", f"https://mobile.twitter.com/i/web/status/{t}",
                  f"https://fxtwitter.com/nyang/status/{t}/", f"https://vxtwitter.com/nyang/statuses/{t}"):
            self.assertEqual(youtube.x_post(u), (t, 0), u)
        self.assertEqual(youtube.x_post(f"https://x.com/nyang/status/{t}/video/3"), (t, 3))
        for u in ("https://x.com/nyang", f"https://example.com/nyang/status/{t}", "https://x.com/home"):
            self.assertEqual(youtube.x_post(u), ("", 0), u)
        self.assertEqual(youtube.load_request("/없음", "x-123456-2")["url"], "https://x.com/i/status/123456/video/2")
        self.assertEqual(youtube.site_of("x-1"), "X")

    def test_twimg_key(self):
        u = "https://video.twimg.com/ext_tw_video/1790000000000000009/pu/vid/avc1/1280x720/AbCdEf.mp4?tag=12"
        self.assertEqual(youtube.twimg_key(u), "xv-1790000000000000009")
        self.assertEqual(youtube.twimg_key("https://video.twimg.com/amplify_video/1790000000000000010/vid/avc1/720x1280/x.mp4"),
                         "xv-1790000000000000010")
        self.assertEqual(youtube.twimg_key("https://video.twimg.com/tweet_video/GabcD-ef.mp4"), "xv-GabcD-ef")   # 움짤
        for bad in ("https://video.twimg.com/ext_tw_video/1790000000000000009/pu/pl/x.m3u8", "http://video.twimg.com/a/1790000000000000009/x.mp4",
                    "https://pbs.twimg.com/media/1790000000000000009.mp4", "https://evil.com/video.twimg.com/1790000000000000009.mp4"):
            self.assertEqual(youtube.twimg_key(bad), "", bad)
        self.assertEqual((youtube.is_x("xv-1"), youtube.site_of("xv-1"), youtube.label_of("xv-1")), (True, "X", "X 영상 1"))
        got = asyncio.run(youtube.expand(u))
        self.assertEqual(got, [("xv-1790000000000000009", u)])
        f = youtube.fields({"title": "AbCdEf", "extractor_key": "Generic", "webpage_url": u}, {"url": u, "title": "X 영상 1790000000000000009"})
        self.assertEqual((f["name"], f["uploader"], f["summary"], f["url"]), ("X 영상 1790000000000000009", "", "", u))

    def test_x_fields(self):
        f = youtube.fields({"title": "냥이 - 오늘의 고양이 https://t.co/abc", "uploader": "냥이", "uploader_id": "nyang",
                            "upload_date": "20251120", "extractor_key": "Twitter", "description": "오늘의 고양이 https://t.co/abc\n둘째 줄",
                            "webpage_url": "https://x.com/i/status/1"}, {})
        self.assertEqual((f["name"], f["uploader"], f["summary"]), ("오늘의 고양이", "냥이 (@nyang)", "오늘의 고양이\n둘째 줄"))

    def test_fmt_select(self):
        self.assertIn("[height<=720]", youtube.fmt_select(720))
        self.assertNotIn("height", youtube.fmt_select(0))


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ytdl-")
        exe = os.path.join(self.d, "yt-dlp")
        with open(exe, "w") as f:
            f.write(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable))
        os.chmod(exe, os.stat(exe).st_mode | stat.S_IEXEC)
        os.environ["YTDLP_PATH"] = exe
        os.environ["FAKE_ARGS"] = os.path.join(self.d, "args.json")
        self.folder = os.path.join(self.d, "rule")

    def tearDown(self):
        for k in ("YTDLP_PATH", "FAKE_LIST", "FAKE_LIST_FAIL"):
            os.environ.pop(k, None)
        shutil.rmtree(self.d, ignore_errors=True)

    def test_download_names_and_cleanup(self):
        key = "yt-AAAAAAAAAAA"
        youtube.save_request(self.folder, key, "https://www.youtube.com/watch?v=AAAAAAAAAAA")
        prog = []
        path = asyncio.run(youtube.download("https://www.youtube.com/watch?v=AAAAAAAAAAA", self.folder, key, 720, lambda d, t: prog.append((d, t))))
        self.assertEqual(os.path.basename(path), "고양이 _ 영상_ 1편 [AAAAAAAAAAA].mp4")
        self.assertTrue(os.path.exists(path[:-4] + ".ko.srt"))   # 자막도 같은 이름 (옆 자막으로 올라감)
        self.assertEqual(prog[-1], (1000, 1000))
        with open(os.environ["FAKE_ARGS"]) as f:
            args = json.load(f)
        self.assertIn("--merge-output-format", args)
        self.assertIn(youtube.fmt_select(720), args)
        self.assertEqual(youtube.find_file(self.folder, key), path)       # 다시 시도할 때는 받아 둔 것
        self.assertEqual(youtube.load_info(self.folder, key)["uploader"], "냥채널")
        youtube.cleanup(self.folder, key, path)
        self.assertEqual(os.listdir(self.folder), [])

    def test_download_passes_cookies(self):
        """넣어 둔 쿠키 파일을 yt-dlp에 --cookies로"""
        from tgup import compat
        old_dir = compat.DATA_DIR
        compat.DATA_DIR = self.d
        self.addCleanup(setattr, compat, "DATA_DIR", old_dir)
        youtube.save_cookies(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tabc\n")
        key = "yt-AAAAAAAAAAA"
        youtube.save_request(self.folder, key, "https://www.youtube.com/watch?v=AAAAAAAAAAA")
        asyncio.run(youtube.download("https://www.youtube.com/watch?v=AAAAAAAAAAA", self.folder, key, 720))
        with open(os.environ["FAKE_ARGS"]) as f:
            args = json.load(f)
        self.assertEqual(args[args.index("--cookies") + 1], youtube.cookies_path())

    def test_download_x(self):
        key, url = "x-1790000000000000001", "https://x.com/i/status/1790000000000000001"
        youtube.save_cookies(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tabc\n")
        self.addCleanup(youtube.delete_cookies)
        youtube.save_request(self.folder, key, url)
        path = asyncio.run(youtube.download(url, self.folder, key, 720))
        self.assertEqual(os.path.basename(path), "오늘의 고양이 [x-1790000000000000001].mp4")
        with open(os.environ["FAKE_ARGS"]) as f:
            self.assertNotIn("--cookies", json.load(f))     # 유튜브 쿠키는 X에 넘기지 않는다
        with self.assertRaises(youtube.LoginRequired) as cm:
            asyncio.run(youtube.download("https://x.com/i/status/9/nsfw", self.folder, "x-9", 720))
        self.assertIn("X가 로그인을 요구", str(cm.exception))

    def test_download_error(self):
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(youtube.download("https://www.youtube.com/watch?v=fail", self.folder, "yt-fail", 720))
        self.assertIn("Video unavailable", str(cm.exception))

    def test_playlist_id_kinds(self):
        u = "https://www.youtube.com/playlist?list="
        self.assertEqual([youtube.playlist_id(u + x) for x in ("WL", "LL", "RDdQw4w9WgXcQ", "PLabcdefghij123", "XX")], ["WL", "LL", "", "PLabcdefghij123", ""])

    def test_list_playlist(self):
        os.environ["FAKE_LIST"] = json.dumps([["aaaaaaaaaaa", "가 나"], ["bbbbbbbbbbb", "[Private video]"], ["ccccccccccc", "NA"], ["aaaaaaaaaaa", "가 나"], ["x", "y"]])
        self.assertEqual(asyncio.run(youtube.list_playlist("PLabcdefghij123")), [("aaaaaaaaaaa", "가 나"), ("ccccccccccc", "")])
        os.environ["FAKE_LIST_FAIL"] = "ERROR: page 2"
        with self.assertRaises(RuntimeError):            # 일부만 읽힌 목록은 쓰지 않는다
            asyncio.run(youtube.list_playlist("PLabcdefghij123"))
        os.environ["FAKE_LIST"] = "[]"
        os.environ["FAKE_LIST_FAIL"] = "ERROR: Sign in to confirm you're not a bot"
        with self.assertRaises(youtube.LoginRequired):
            asyncio.run(youtube.list_playlist("PLabcdefghij123"))
        os.environ.pop("FAKE_LIST_FAIL")
        self.assertEqual(asyncio.run(youtube.list_playlist("PLabcdefghij123")), [])

    def test_expand_playlist(self):
        got = asyncio.run(youtube.expand("https://www.youtube.com/playlist?list=PLabcdefghij123\nhttps://youtu.be/aaaaaaaaaaa"))
        self.assertEqual([v for v, _ in got], ["yt-aaaaaaaaaaa", "yt-bbbbbbbbbbb"])   # 같은 영상은 한 번
        got = asyncio.run(youtube.expand("https://x.com/nyang/status/1790000000000000001?s=20 https://twitter.com/i/status/1790000000000000001/video/2"))
        self.assertEqual(got, [("x-1790000000000000001", "https://x.com/i/status/1790000000000000001"),
                               ("x-1790000000000000001-2", "https://x.com/i/status/1790000000000000001/video/2")])
        with self.assertRaises(ValueError):
            asyncio.run(youtube.expand("https://example.com/x"))


@unittest.skipUnless(HAVE_AIOHTTP, "aiohttp 없음")
class MirrorYoutubeTest(DownloadTest):
    def setUp(self):
        super().setUp()
        from tgup import plex_to_tg as m
        self.m = m
        compat.DATA_DIR = os.path.join(self.d, "data")
        os.makedirs(compat.DATA_DIR)
        st = m.clean_settings({"rules": [{"id": "yt1", "kind": "youtube", "tg": "tg", "channel": "-100", "channel_title": "유튜브",
                                          "wait_subs": True, "height": 1080}]})
        self.rule = st["rules"][0]
        data = compat.load()
        data["plex_to_tg"] = st
        compat.save(data)

    def test_rule_settings(self):
        r = self.rule
        self.assertEqual((r["kind"], r["media"], r["wait_subs"], r["height"], r["section_title"]), ("folder", "youtube", False, 1080, "유튜브"))
        self.assertEqual(r["folder"], youtube.rule_folder("yt1"))
        self.assertEqual(r["caption"], youtube.YT_CAPTION)

    def _playlist_rule(self, **kw):
        st = self.m.clean_settings({"rules": [{"id": "pl1", "kind": "ytlist", "tg": "tg", "channel": "-100",
                                               "playlist": "https://www.youtube.com/playlist?list=PLabcdefghij123&si=x", **kw}]})
        return st

    def test_playlist_settings(self):
        r = self._playlist_rule()["rules"][0]
        self.assertEqual((r["kind"], r["media"], r["playlist"], r["section_title"], r["upload_existing"], r["wait_subs"]),
                         ("folder", "youtube", "PLabcdefghij123", "유튜브 재생목록", False, False))
        self.assertEqual(self.m.clean_settings({"rules": [r]})["rules"][0], r)      # 저장한 것을 다시 읽어도 그대로
        r = self._playlist_rule(upload_existing=True, playlist="WL")["rules"][0]    # id만 넣어도
        self.assertEqual((r["playlist"], self.m.clean_settings({"rules": [r]})["rules"][0]["upload_existing"]), ("WL", True))
        for bad in ("", "https://example.com/x", "https://www.youtube.com/playlist?list=RDabcdefghijk", "https://youtu.be/aaaaaaaaaaa"):
            with self.assertRaises(ValueError):
                self._playlist_rule(playlist=bad)
        self.assertEqual(self.rule["playlist"], "")
        self.assertEqual(self.m.clean_settings({"rules": [{**r, "kind": "youtube"}]})["rules"][0]["playlist"], "")   # 종류를 링크로 바꿈

    def test_playlist_check(self):
        mir = self.m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        vids = lambda *v: os.environ.update(FAKE_LIST=json.dumps([[x * 11, "제목 " + x] for x in v]))
        check = lambda st: asyncio.run(mir.check_all(st))
        keys = lambda: [j["key"][3] for j in mir.queue]
        st = self._playlist_rule()
        vids("a", "b")
        check(st)
        self.assertEqual(keys(), [])                     # 처음: 기준만
        vids("c", "a", "b", "d")
        check(st)
        check(st)
        self.assertEqual(keys(), ["c", "d"])             # 새 영상만 한 번, 앞에 넣어도 뒤에 넣어도
        self.assertEqual((mir.queue[0]["title"], youtube.load_request(st["rules"][0]["folder"], mir.queue[0]["key"])["url"]),
                         ("제목 c", youtube.watch_url("c" * 11)))
        mir.queue.clear()                                # 줄에서 지운 영상은 다시 들어오지 않는다
        check(st)
        os.environ["FAKE_LIST_FAIL"] = "ERROR: x"
        vids("e")
        with self.assertRaises(RuntimeError):
            check(st)
        os.environ.pop("FAKE_LIST_FAIL")
        vids("a", "b", "c", "d")
        check(st)
        self.assertEqual(keys(), [])                     # 읽기 실패가 기준을 망치지 않는다
        st = self._playlist_rule(playlist="PLzzzzzzzzzz999")
        vids("x", "y")
        check(st)
        self.assertEqual(keys(), [])                     # 재생목록을 바꾸면 기준을 새로
        vids("x", "y", "z")
        check(st)
        self.assertEqual(keys(), ["z"])

    def test_playlist_existing_and_retry(self):
        mir = self.m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        st = self._playlist_rule(upload_existing=True)
        os.environ["FAKE_LIST"] = json.dumps([["a" * 11, "가"], ["b" * 11, "나"]])
        asyncio.run(mir.check_all(st))
        self.assertEqual([j["title"] for j in mir.queue], ["가", "나"])
        mir.queue.clear()
        state = self.m.load_state()
        state["rules"]["pl1"].update(fails={"yt-" + "a" * 11: 1}, retry={"yt-" + "a" * 11: {"title": "가", "at": 1}})
        self.m.save_state(state)
        asyncio.run(mir.check_all(st))
        self.assertEqual([j["title"] for j in mir.queue], ["가"])   # 실패한 것은 정해진 때 다시

    def test_add_and_upload(self):
        m = self.m
        mir = m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        n, dup = asyncio.run(mir.add_youtube("yt1", "https://youtu.be/AAAAAAAAAAA https://www.youtube.com/watch?v=AAAAAAAAAAA"))
        self.assertEqual((n, dup, mir.queue[0]["key"]), (1, 0, "yt-AAAAAAAAAAA"))
        self.assertEqual(asyncio.run(mir.add_youtube("yt1", "https://youtu.be/AAAAAAAAAAA")), (0, 1))
        with self.assertRaises(ValueError):
            asyncio.run(mir.add_youtube("nope", "https://youtu.be/AAAAAAAAAAA"))
        calls = []

        async def fake_upload_file(rule, key, max_gb, test=False, extra_fields=None):
            calls.append((rule, key, extra_fields))
            self.assertTrue(os.path.exists(os.path.join(rule["folder"], key)))
            return "그대로 올림"
        mir.upload_file = fake_upload_file

        async def run():
            lane = m.Lane("tg")
            m._LANE.set(lane)
            lane.job = mir.queue[0]
            lane.current_job = {"rule": "yt1", "key": "yt-AAAAAAAAAAA", "tg": "tg"}
            return await mir.upload(self.rule, "yt-AAAAAAAAAAA", 2)
        note = asyncio.run(run())
        self.assertEqual(note, "그대로 올림")
        rule, key, f = calls[0]
        self.assertEqual(key, "고양이 _ 영상_ 1편 [AAAAAAAAAAA].mp4")
        self.assertFalse(rule["wait_subs"])
        self.assertEqual((f["name"], f["uploader"], f["date"]), ("고양이 / 영상: 1편", "냥채널", "2025-01-02"))
        self.assertEqual(mir.queue[0]["title"], "고양이 / 영상: 1편")   # 진행 목록·기록에 영상 제목
        self.assertEqual(os.listdir(self.rule["folder"]), [])         # 다 올렸으니 받은 것은 지움

    def test_add_and_upload_x(self):
        m = self.m
        mir = m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        n, dup = asyncio.run(mir.add_youtube("yt1", "https://x.com/nyang/status/1790000000000000001"))
        self.assertEqual((n, mir.queue[0]["key"], mir.queue[0]["title"]), (1, "x-1790000000000000001", "X 1790000000000000001"))
        calls = []

        async def fake_upload_file(rule, key, max_gb, test=False, extra_fields=None):
            calls.append((key, extra_fields))
            return "그대로 올림"
        mir.upload_file = fake_upload_file

        async def run():
            lane = m.Lane("tg")
            m._LANE.set(lane)
            lane.job = mir.queue[0]
            lane.current_job = {"rule": "yt1", "key": "x-1790000000000000001", "tg": "tg"}
            return await mir.upload(self.rule, "x-1790000000000000001", 2)
        self.assertEqual(asyncio.run(run()), "그대로 올림")
        key, f = calls[0]
        self.assertEqual((key, f["name"], f["uploader"]), ("오늘의 고양이 [x-1790000000000000001].mp4", "오늘의 고양이", "냥이 (@nyang)"))
        self.assertEqual(os.listdir(self.rule["folder"]), [])

    def test_add_and_upload_twimg(self):
        m = self.m
        mir = m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        u = "https://video.twimg.com/ext_tw_video/1790000000000000009/pu/vid/avc1/1280x720/AbCdEf.mp4?tag=12"
        self.assertEqual(asyncio.run(mir.add_youtube("yt1", u)), (1, 0))
        self.assertEqual((mir.queue[0]["key"], mir.queue[0]["title"]), ("xv-1790000000000000009", "X 영상 1790000000000000009"))
        calls = []

        async def fake_upload_file(rule, key, max_gb, test=False, extra_fields=None):
            calls.append((key, extra_fields))
            return "그대로 올림"
        mir.upload_file = fake_upload_file

        async def run():
            lane = m.Lane("tg")
            m._LANE.set(lane)
            lane.job = mir.queue[0]
            lane.current_job = {"rule": "yt1", "key": "xv-1790000000000000009", "tg": "tg"}
            return await mir.upload(self.rule, "xv-1790000000000000009", 2)
        self.assertEqual(asyncio.run(run()), "그대로 올림")
        key, f = calls[0]
        self.assertEqual((key, f["name"], f["url"]), ("X 영상 1790000000000000009 [xv-1790000000000000009].mp4", "X 영상 1790000000000000009", u))
        self.assertEqual(os.listdir(self.rule["folder"]), [])

    def test_mcp_tool(self):
        import types
        from core import mcp
        from tgup import service as tsvc
        mir = self.m.Mirror(None, None, lambda *a: None, None)
        mir.queue, mir.wake = [], lambda: None
        old = tsvc.RUNNER
        tsvc.RUNNER = types.SimpleNamespace(loop=True, mirror=mir, call=lambda coro, timeout=0: asyncio.run(coro))
        self.addCleanup(setattr, tsvc, "RUNNER", old)
        got = mcp.tgup_youtube("https://youtu.be/AAAAAAAAAAA")   # 유튜브 규칙이 하나면 rule 생략
        self.assertEqual((got["queued"], got["channel"]), (1, "유튜브"))
        self.assertEqual(mcp.tgup_youtube("https://youtu.be/AAAAAAAAAAA", "유튜")["already_queued"], 1)
        with self.assertRaises(mcp.ToolError):
            mcp.tgup_youtube("https://youtu.be/AAAAAAAAAAA", "없는채널")
        with self.assertRaises(mcp.ToolError):
            mcp.tgup_youtube("https://example.com/x")
        self.assertIn("tgup_youtube", [t[0] for t in mcp._tools()])

    def test_folder_scan_and_send_skip_youtube(self):
        mir = self.m.Mirror(None, None, lambda *a: None, None)
        with self.assertRaises(ValueError):
            mir.send_files("yt1", ["a.mp4"])


if __name__ == "__main__":
    unittest.main()
