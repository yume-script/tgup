# -*- coding: utf-8 -*-
"""샤이니 라이브러리 규칙: 가짜 샤이니 서버로 목록 받기(1만 개 잘림 포함)·기준 잡기·새 파일만 줄에"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="shyni-test-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))

try:
    import aiohttp
    from aiohttp import web
    HAVE_AIOHTTP = True
except ImportError:
    HAVE_AIOHTTP = False

EXTS = {".mp4", ".mkv"}


@unittest.skipUnless(HAVE_AIOHTTP, "aiohttp 없음")
class ShyniTest(unittest.TestCase):
    def setUp(self):
        from tgup import compat, plex_to_tg as m, shyni
        from tgup.p2t import common
        self.m, self.common, self.shyni = m, common, shyni
        p = mock.patch.object(compat, "DATA_DIR", tempfile.mkdtemp(prefix="shyni-data-"))
        p.start()
        self.addCleanup(p.stop)
        self.dir = tempfile.mkdtemp(prefix="shyni-lib-")
        self.files, self.asked = [], []   # [(번호, 경로, 상태)]

    def add(self, *names, status="available"):
        for n in names:
            self.files.append((len(self.files) + 1, f"{self.dir}/{n}", status))

    def rule(self, **k):
        return {"id": "r1", "kind": "shyni", "shyni": "21", "section_title": "OTT", "tg": "tg", "channel": "-1", **k}

    def run_with(self, fn, token="t"):
        """fn(http)을 가짜 샤이니에 붙여 돌린다"""
        async def sections(req):
            return web.json_response({"MediaContainer": {"Directory": [
                {"key": 21, "type": "show", "title": "OTT", "locations": [{"id": 1, "path": self.dir}]},
                {"key": 5, "type": "artist", "title": "음악", "locations": []}]}})

        async def parts(req):
            like, limit = req.query["file_like"], int(req.query["limit"])
            self.asked.append(like)
            return web.json_response({"data": [{"part_id": i, "path": p, "size": 10, "status": s}
                                               for i, p, s in self.files if like in p][:limit]})

        @web.middleware
        async def auth(req, handler):
            return await handler(req) if req.headers.get("X-TOKEN") == "t" else web.Response(status=401)

        async def go():
            app = web.Application(middlewares=[auth])
            app.router.add_get("/library/sections", sections)
            app.router.add_get("/compat/parts", parts)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            try:
                async with aiohttp.ClientSession() as http:
                    with mock.patch.dict(os.environ, {"SHYNI_URL": f"http://127.0.0.1:{port}/", "SHYNI_TOKEN": token}):
                        return await fn(http)
            finally:
                await runner.cleanup()
        return asyncio.run(go())

    def check(self, rule):
        """확인 한 번 -> (줄에 들어간 파일 이름들, 오류 문구)"""
        st = self.common.clean_settings({"rules": [rule]})

        async def go(http):
            mir = self.m.Mirror(None, None, None, lambda: http)
            mir.queue = []
            try:
                await mir.check_all(st)
                err = ""
            except RuntimeError as e:
                err = str(e)
            return [os.path.basename(j["key"]) for j in mir.queue], err
        return self.run_with(go)

    def test_settings_round_trip(self):
        one = self.common.clean_settings({"rules": [self.rule()]})
        r = one["rules"][0]
        self.assertEqual((r["kind"], r["media"], r["folder"], r["shyni"], r["section_title"]), ("folder", "video", "/", "21", "OTT"))
        self.assertEqual(self.common.clean_settings(one), one)
        with self.assertRaises(ValueError):
            self.common.clean_settings({"rules": [self.rule(shyni="")]})
        back = self.common.clean_settings({"rules": [self.rule(kind="folder", shyni="", folder="/mnt/a")]})["rules"][0]
        self.assertEqual((back["shyni"], back["folder"]), ("", "/mnt/a"))

    def test_sections_and_errors(self):
        got = self.run_with(self.shyni.sections)
        self.assertEqual([(s["key"], s["type"], s["paths"]) for s in got], [("21", "show", [self.dir])])
        with self.assertRaisesRegex(self.shyni.ShyniError, "토큰") as c:
            self.run_with(self.shyni.sections, token="secret-x")
        self.assertNotIn("secret-x", str(c.exception))
        with self.assertRaisesRegex(self.shyni.ShyniError, "라이브러리가 없습니다"):
            self.run_with(lambda http: self.shyni.scan(http, "99", EXTS))

    def test_scan_gets_everything_past_the_limit(self):
        names = [f"{s}{i}/x.mp4" for s in ("가", "나", "다") for i in range(4)]
        for n in names:
            os.makedirs(os.path.join(self.dir, os.path.dirname(n)))
        self.add(*names, "가0/x.srt")
        with mock.patch.object(self.shyni, "LIMIT", 6):
            got = self.run_with(lambda http: self.shyni.scan(http, "21", EXTS))
        self.assertEqual([f["key"] for f in got], [f"{self.dir}/{n}".lstrip("/") for n in names])   # 뒤쪽(새 파일)까지, 자막 빼고, 차례대로
        with mock.patch.object(self.shyni, "LIMIT", 1), self.assertRaisesRegex(self.shyni.ShyniError, "다 받지 못했|비어 보입니다"):
            self.run_with(lambda http: self.shyni.scan(http, "21", EXTS))   # 빠진 채로 조용히 넘어가지 않는다

    def test_only_files_after_the_baseline(self):
        self.add("a.mp4", "b.mp4")
        self.assertEqual(self.check(self.rule()), ([], ""))
        self.add("c.mp4", "d.mp4")
        self.add("gone.mp4", status="missing")
        self.assertEqual(self.check(self.rule()), (["c.mp4", "d.mp4"], ""))

    def test_empty_library_waits_for_first_scan(self):
        self.assertIn("아직 영상이 없습니다", self.check(self.rule())[1])
        self.add("a.mp4", "b.mp4")                        # 첫 스캔이 끝남 - 이것이 기준
        self.assertEqual(self.check(self.rule()), ([], ""))
        self.add("c.mp4")
        self.assertEqual(self.check(self.rule())[0], ["c.mp4"])

    def test_flood_is_not_uploaded(self):
        self.add("a.mp4")
        self.check(self.rule())
        self.add("b.mp4", "c.mp4", "d.mp4")
        with mock.patch.object(self.m, "SHYNI_FLOOD", 2):
            q, err = self.check(self.rule())
            self.assertEqual(q, [])
            self.assertIn("3개", err)
            self.add("e.mp4")
            self.assertEqual(self.check(self.rule()), (["e.mp4"], ""))

    def test_changing_source_takes_new_baseline(self):
        self.add("a.mp4")
        self.check(self.rule())
        s = self.m.load_state()
        s["rules"]["r1"]["shyni_src"] = "5"               # 다른 라이브러리였던 규칙
        s["rules"]["r1"]["shyni_last"] = 0
        self.m.save_state(s)
        self.assertEqual(self.check(self.rule()), ([], ""))
        with open(os.path.join(self.dir, "old.mp4"), "w") as f:
            f.write("x")
        os.utime(os.path.join(self.dir, "old.mp4"), (1, 1))
        folder = self.rule(kind="folder", shyni="", folder=self.dir)
        self.assertEqual(self.check(folder), ([], ""))    # 폴더 규칙으로 바꿔도 있던 것은 안 올림

    def test_rules_made_while_the_queue_runs_are_used(self):
        old = self.common.clean_settings({"rules": [self.rule(kind="folder", shyni="", folder="/mnt/a")]})["rules"][0]
        now = self.common.clean_settings({"rules": [self.rule(), self.rule(id="r2", shyni="3")]})
        rules = {"r1": old, "gone": {"id": "gone"}}
        with mock.patch.object(self.common, "load_settings", lambda: now):
            self.m.Mirror._refresh_rules(rules)
        self.assertEqual((rules["r1"]["shyni"], rules["r2"]["shyni"]), ("21", "3"))
        self.assertIn("gone", rules)

    def test_browsing_the_whole_server_is_refused(self):
        from tgup import service
        st = self.common.clean_settings({"rules": [self.rule()]})
        with mock.patch.object(self.common, "load_settings", lambda: st), mock.patch.object(self.m, "load_settings", lambda: st):
            for coro in (service._files("r1", ""), service._dir_keys("r1", ["etc"])):
                with self.assertRaisesRegex(service.ApiError, "샤이니"):
                    asyncio.run(coro)


if __name__ == "__main__":
    unittest.main()
