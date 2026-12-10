# -*- coding: utf-8 -*-
"""안전 저장(.bak·fsync·잠금 안 읽고-고치고-쓰기), 로그인 제한(믿는 프록시·비밀번호 확인), 요청 시간 제한,
Plex 토큰 중계(명령줄에 토큰이 안 보이게)"""
import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="tgup-hard-")
os.environ.setdefault("TGUP_ENV_FILE", os.path.join(TMP, ".env"))
os.environ.setdefault("DATA_DIR", os.path.join(TMP, "data"))


def _own_data_dir(case):
    """다른 테스트의 사용자·설정과 섞이지 않게 이 테스트만의 DATA_DIR"""
    from tgup import compat
    d = tempfile.mkdtemp(prefix="tgup-hard-data-")
    old_env, old_dir = os.environ.get("DATA_DIR"), compat.DATA_DIR
    os.environ["DATA_DIR"] = d
    compat.DATA_DIR = os.path.join(d, "tgup")
    case.addCleanup(setattr, compat, "DATA_DIR", old_dir)
    case.addCleanup(lambda: os.environ.__setitem__("DATA_DIR", old_env) if old_env is not None else os.environ.pop("DATA_DIR", None))


class SafeWriteTest(unittest.TestCase):
    def setUp(self):
        _own_data_dir(self)

    def test_write_keeps_backup_and_reads_it_when_main_is_broken(self):
        from tgup import compat
        path = os.path.join(TMP, "safe", "x.json")
        compat.write_json(path, {"a": 1}, private=True)
        compat.write_json(path, {"a": 2}, private=True)
        self.assertEqual(compat.read_json(path), {"a": 2})
        with open(path + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(path + ".bak").st_mode & 0o777, 0o600)
        with open(path, "w", encoding="utf-8") as f:   # 반쯤 쓰인 파일
            f.write('{"a": ')
        self.assertEqual(compat.read_json(path), {"a": 1})
        compat.write_json(path, {"a": 3})   # 깨진 파일로 백업을 덮지 않는다
        with open(path + ".bak", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"a": 1})
        self.assertFalse(os.path.exists(path + ".tmp"))
        self.assertEqual(compat.read_json(os.path.join(TMP, "safe", "none.json"), []), [])

    def test_update_is_atomic_and_skips_save_on_error(self):
        from tgup import compat
        compat.save({"n": 0})

        def bump(d):
            v = d.get("n", 0)
            time.sleep(0.001)
            d["n"] = v + 1
        ts = [threading.Thread(target=lambda: [compat.update(bump) for _ in range(10)]) for _ in range(5)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(compat.load()["n"], 50)

        def bad(d):
            d["n"] = -1
            raise ValueError("no")
        with self.assertRaises(ValueError):
            compat.update(bad)
        self.assertEqual(compat.load()["n"], 50)

    def test_state_falls_back_to_backup(self):
        from tgup import plex_to_tg
        st = plex_to_tg.load_state()
        st["history"] = [{"key": "k1", "title": "t"}]
        plex_to_tg.save_state(st)
        st["history"].append({"key": "k2", "title": "t2"})
        plex_to_tg.save_state(st)
        with open(plex_to_tg._state_path(), "w", encoding="utf-8") as f:
            f.write("{")
        self.assertEqual([h["key"] for h in plex_to_tg.load_state()["history"]], ["k1"])


class AuthTest(unittest.TestCase):
    def setUp(self):
        _own_data_dir(self)

    def test_concurrent_create_keeps_everyone(self):
        from core import auth
        names = [f"user{i}" for i in range(8)]
        ts = [threading.Thread(target=auth.create_user, args=(n, "secret-pass")) for n in names]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        have = {u["username"] for u in auth.load_users()}
        self.assertTrue(set(names) <= have)
        with self.assertRaises(auth.AuthError):
            auth.create_user("another", "secret-pass", first=True)

    def test_fail_table_is_bounded(self):
        from core import auth
        old = auth.FAIL_KEYS_MAX
        auth.FAIL_KEYS_MAX = 50
        try:
            for i in range(200):
                auth.record_failure(f"10.0.{i // 250}.{i % 250}")
            self.assertLessEqual(len(auth._fails), 51)
            for _ in range(30):
                auth.record_failure("1.2.3.4")
            self.assertEqual(len(auth._fails["1.2.3.4"]), auth.FAIL_LIMIT)
            self.assertTrue(auth.throttled("1.2.3.4"))
        finally:
            auth.FAIL_KEYS_MAX = old
            auth._fails.clear()

    def test_client_ip(self):
        from core import web
        nets = web._ip_list("127.0.0.1, 10.0.0.0/8")
        self.assertEqual(web.client_ip("203.0.113.9", "1.1.1.1", nets), "203.0.113.9")   # 믿지 않는 곳의 XFF는 무시
        self.assertEqual(web.client_ip("127.0.0.1", "1.1.1.1, 198.51.100.7, 10.1.2.3", nets), "198.51.100.7")
        self.assertEqual(web.client_ip("127.0.0.1", "", nets), "127.0.0.1")
        self.assertEqual(web.client_ip("127.0.0.1", "garbage", nets), "127.0.0.1")
        self.assertEqual(web.client_ip("::ffff:127.0.0.1", "198.51.100.8", nets), "198.51.100.8")
        self.assertEqual(web.client_ip("127.0.0.1", "198.51.100.7", []), "127.0.0.1")
        self.assertEqual(web.Handler.timeout, 30)

    def test_env_comment(self):
        from core import config
        self.assertEqual(config._unquote("abc # 주석"), "abc")


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from core import web
        cls.server = web.make_server("127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def req(self, method, path, body=None, cookie="", headers=None):
        c = HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if cookie:
            h["Cookie"] = cookie
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, data, h)
        r = c.getresponse()
        raw = r.read()
        return r.status, (json.loads(raw) if raw else None), r

    def test_version_hidden_and_password_throttle(self):
        from core import auth
        _own_data_dir(self)
        st, d, _ = self.req("GET", "/api/auth/state")
        self.assertEqual(st, 200)
        self.assertNotIn("version", d)
        try:
            auth.create_user("pwuser", "secret-pass")
        except auth.AuthError:
            pass
        st, d, r = self.req("POST", "/api/auth/login", {"username": "pwuser", "password": "secret-pass"})
        self.assertEqual(st, 200, d)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        old_sleep = time.sleep
        time.sleep = lambda s: None
        try:
            for _ in range(auth.FAIL_LIMIT):
                st, _, _ = self.req("POST", "/api/auth/password", {"current": "wrong", "new": "another-pass"}, cookie=cookie)
                self.assertEqual(st, 400)
            st, _, _ = self.req("POST", "/api/auth/password", {"current": "secret-pass", "new": "another-pass"}, cookie=cookie)
            self.assertEqual(st, 429)   # 맞는 비밀번호여도 잠시 막힘
            # 믿지 않는 곳에서 온 X-Forwarded-For로는 로그인 제한을 피할 수 없다 (여기선 127.0.0.1이 믿는 프록시 - 기본값)
            for i in range(auth.FAIL_LIMIT):
                self.req("POST", "/api/auth/login", {"username": "pwuser", "password": "x"}, headers={"X-Forwarded-For": "198.51.100.1"})
            st, _, _ = self.req("POST", "/api/auth/login", {"username": "pwuser", "password": "secret-pass"},
                                headers={"X-Forwarded-For": "198.51.100.1"})
            self.assertEqual(st, 429)
            st, _, _ = self.req("POST", "/api/auth/login", {"username": "pwuser", "password": "secret-pass"},
                                headers={"X-Forwarded-For": "198.51.100.2"})
            self.assertEqual(st, 200)   # 다른 손님은 그대로
        finally:
            time.sleep = old_sleep
            auth._fails.clear()

    def test_slow_client_is_dropped(self):
        from core import web
        old = web.Handler.timeout
        web.Handler.timeout = 1
        try:
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            s.sendall(b"GET /healthz HTTP/1.1\r\n")   # 머리글을 끝내지 않음
            t0 = time.time()
            data = s.recv(1024)
            self.assertLess(time.time() - t0, 4)
            self.assertEqual(data, b"")   # 응답 없이 끊는다
            s.close()
        finally:
            web.Handler.timeout = old


class RelayTest(unittest.TestCase):
    def test_relay_adds_token_and_passes_range(self):
        try:
            import aiohttp
            from aiohttp import web
        except ImportError:
            self.skipTest("aiohttp 없음")
        from tgup import plexrelay
        body = bytes(range(256)) * 40
        seen = []

        async def plex(request):
            seen.append(dict(request.headers))
            if request.headers.get("X-Plex-Token") != "SECRET":
                return web.Response(status=401)
            rng = request.headers.get("Range")
            if rng:
                a, b = rng.split("=")[1].split("-")
                part = body[int(a):int(b) + 1]
                return web.Response(status=206, body=part, headers={"Content-Range": f"bytes {a}-{b}/{len(body)}"})
            return web.Response(body=body)

        async def main():
            app = web.Application()
            app.router.add_get("/library/parts/1/file.mkv", plex)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
            async with aiohttp.ClientSession() as http:
                relay = plexrelay.PlexRelay(lambda: http)
                url = await relay.url(f"http://127.0.0.1:{port}/library/parts/1/file.mkv", "SECRET")
                self.assertNotIn("SECRET", url)
                self.assertTrue(url.startswith("http://127.0.0.1:"))
                async with http.get(url, headers={"Range": "bytes=10-19"}) as r:
                    self.assertEqual(r.status, 206)
                    self.assertEqual(await r.read(), body[10:20])
                async with http.get(url) as r:
                    self.assertEqual(await r.read(), body)
                async with http.get(url.rsplit("/", 1)[0] + "/guess") as r:
                    self.assertEqual(r.status, 404)
                self.assertEqual(await relay.url("http://x/y", ""), "http://x/y")   # 토큰 없으면 그대로
                await relay.close()
            await runner.cleanup()

        asyncio.run(main())
        self.assertTrue(all(h.get("X-Plex-Token") == "SECRET" for h in seen))

    def test_no_token_on_command_line(self):
        import re
        src = open(os.path.join(ROOT, "tgup", "plex_to_tg.py"), encoding="utf-8").read()
        self.assertFalse(re.search(r"-headers.*X-Plex-Token", src))


if __name__ == "__main__":
    unittest.main()
