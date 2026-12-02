# -*- coding: utf-8 -*-
"""독립 실행 웹 서버 (core/web.py): 로그인·첫 관리자·화면·자동 올리기 API·MCP 토큰과 /mcp"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tgup-web-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core import web
        os.environ["BOA_URL"] = "http://boa.local:5931/"
        os.environ.pop("MCP_TOKEN", None)
        from tgup import service
        cls.stop = threading.Event()
        service.start(cls.stop)   # 자동 올리기 (규칙이 없으니 아무것도 안 올림)
        cls.server = web.make_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        from tgup import service
        cls.server.shutdown()
        cls.server.server_close()
        cls.stop.set()
        service.RUNNER.stop()

    def req(self, method, path, body=None, cookie="", headers=None):
        c = HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if cookie:
            h["Cookie"] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, data, h)
        r = c.getresponse()
        raw = r.read()
        try:
            out = json.loads(raw) if raw else None
        except ValueError:
            out = raw
        return r.status, out, r

    def test_flow(self):
        from core import auth, mcp
        # 로그인 전: 화면은 로그인으로, API는 401, 로그인 화면·상태는 열림
        st, _, r = self.req("GET", "/")
        self.assertEqual((st, r.getheader("Location")), (302, "login"))
        self.assertEqual(self.req("GET", "/api/tgup")[0], 401)
        self.assertEqual(self.req("GET", "/login")[0], 200)
        st, d, _ = self.req("GET", "/api/auth/state")
        self.assertTrue(d["setup"])
        self.assertEqual(self.req("GET", "/healthz")[0], 200)
        # 첫 관리자 만들기 -> 쿠키
        st, d, r = self.req("POST", "/api/auth/setup", {"username": "boss", "password": "secret-pass-1", "remember": True})
        self.assertEqual(st, 200, d)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        self.assertTrue(cookie.startswith(auth.COOKIE + "="))
        self.assertEqual(self.req("POST", "/api/auth/setup", {"username": "x", "password": "secret-pass-2"})[0], 403)
        # 화면·정적 파일·정보
        st, body, r = self.req("GET", "/", cookie=cookie)
        self.assertEqual(st, 200)
        self.assertIn("텔레그램 자동 올리기".encode(), body)
        for p in ("/script.js", "/style.css", "/theme.css", "/shell.js"):
            self.assertEqual(self.req("GET", p, cookie=cookie)[0], 200, p)
        st, d, _ = self.req("GET", "/api/info", cookie=cookie)
        self.assertEqual((d["boa_url"], d["user"]["username"]), ("http://boa.local:5931", "boss"))
        self.assertTrue(d["version"])
        # 자동 올리기 API (BOA 때와 같은 주소)
        st, d, _ = self.req("GET", "/api/tgup", cookie=cookie)
        self.assertEqual(st, 200, d)
        self.assertIn("settings", d)
        # POST는 JSON만 (다른 사이트의 폼 전송 막기)
        self.assertEqual(self.req("POST", "/api/tgup/check", {}, cookie=cookie, headers={"Content-Type": "text/plain"})[0], 415)
        # MCP: 꺼져 있으면 404 -> 화면에서 켜면 토큰으로
        self.assertEqual(self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0], 404)
        st, d, _ = self.req("POST", "/api/mcp", {"action": "create"}, cookie=cookie)
        token = d["token"]
        self.assertTrue(token.startswith("tgup_") and mcp.enabled())
        self.assertEqual(self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                  headers={"Authorization": "Bearer nope"})[0], 401)
        st, d, _ = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                            headers={"Authorization": "Bearer " + token})
        self.assertEqual(st, 200)
        self.assertEqual(sorted(t["name"] for t in d["result"]["tools"]),
                         ["tgup_set_settings", "tgup_settings", "tgup_status", "tgup_youtube"])
        st, d, _ = self.req("POST", "/mcp", [{"jsonrpc": "2.0", "method": "notifications/initialized"}],
                            headers={"Authorization": "Bearer " + token})
        self.assertEqual(st, 202)
        self.req("POST", "/api/mcp", {"action": "disable"}, cookie=cookie)
        self.assertFalse(mcp.enabled())
        # 로그아웃
        st, _, r = self.req("POST", "/api/auth/logout", {}, cookie=cookie)
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))


if __name__ == "__main__":
    unittest.main()
