# -*- coding: utf-8 -*-
"""관리 화면 웹 서버 (표준 라이브러리만 - BOA gdw/web.py에서 자동 올리기에 필요한 것만)

  GET  /                  텔레그램 자동 올리기 화면 (web/index.html)
  GET  /<정적 파일>        web/ 아래 script.js, style.css, theme.css, shell.js, login…
  GET  /healthz           상태 확인 (인증 없음)
  GET  /login             로그인 화면 (사용자가 없으면 '관리자 계정 만들기')
  GET  /api/auth/state    POST /api/auth/login · setup · logout · password
  GET  /api/users         POST /api/users (추가) · /api/users/password · /api/users/delete
  GET  /api/info          버전, BOA 주소(BOA_URL - 화면 위 [BOA로] 링크)
  GET  /api/tgup/...      POST /api/tgup/...  자동 올리기 API (tgup/service.py - BOA 때와 같은 주소)
  GET  /api/mcp           POST /api/mcp {action: create|disable}  MCP 토큰 (관리자)
  POST /mcp               MCP 서버 (core/mcp.py, Authorization: Bearer MCP_TOKEN)

인증: 로그인 화면 + 서명한 세션 쿠키 (core/auth.py). 로그인 안 했으면 화면은 /login으로, API는 401.
POST는 Content-Type: application/json만 받는다 → 다른 사이트의 폼 전송(CSRF)으로는 부를 수 없다.
"""
import ipaddress
import json
import logging
import mimetypes
import os
import re
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from . import auth, config, mcp

log = logging.getLogger("tgup.web")
WEB_DIR = os.path.join(config.ROOT, "web")
STATIC = {"/": "index.html", "/index.html": "index.html", "/script.js": "script.js", "/style.css": "style.css",
          "/theme.css": "theme.css", "/shell.js": "shell.js", "/login": "login.html", "/login.js": "login.js",
          "/apple-touch-icon.png": "apple-touch-icon.png", "/icon-512.png": "icon-512.png",
          "/manifest.webmanifest": "manifest.webmanifest"}
PUBLIC = {"/login", "/login.js", "/theme.css", "/shell.js", "/apple-touch-icon.png", "/icon-512.png", "/manifest.webmanifest",
          "/healthz", "/api/auth/state", "/api/auth/login", "/api/auth/setup"}
PAGES = {"/", "/index.html"}  # 로그인 안 했으면 로그인 화면으로 보낼 주소
MAX_BODY = 2 * 1024 * 1024


def boa_url():
    """BOA(BookOasisAssistant) 주소 - 넣으면 화면 위에 [BOA로] 링크"""
    return (config.env("BOA_URL") or "").strip().rstrip("/")


def _ip_list(text):
    out = []
    for part in re.split(r"[\s,;]+", str(text or "")):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            log.warning("TRUSTED_PROXIES의 '%s'은(는) IP/대역이 아니라서 뺍니다", part)
    return out


def trusted_proxies():
    """X-Forwarded-For를 믿을 리버스 프록시 (.env TRUSTED_PROXIES, 쉼표로 여럿·대역 가능). 기본은 이 컴퓨터(127.0.0.1, ::1)"""
    raw = config.env("TRUSTED_PROXIES", None)
    return _ip_list("127.0.0.1,::1" if raw is None else raw)


def _in(ip, nets):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in n for n in nets)


def client_ip(peer, forwarded, nets=None):
    """실제 손님 IP: 바로 붙은 쪽(peer)이 믿는 프록시일 때만 X-Forwarded-For를 오른쪽부터 보며 믿는 프록시가 아닌 첫 주소.
    믿지 않는 곳에서 온 X-Forwarded-For는 무시한다 (아무나 머리글을 바꿔 로그인 제한을 피하지 못하게)."""
    nets = trusted_proxies() if nets is None else nets
    ip = peer or "?"
    if not _in(ip, nets):
        return ip
    for hop in reversed([h.strip() for h in str(forwarded or "").split(",") if h.strip()]):
        if not _in(hop, nets):
            try:
                return str(ipaddress.ip_address(hop))
            except ValueError:
                return ip   # 이상한 값이면 프록시 주소로 (모두 한 묶음으로 제한된다)
    return ip


class Handler(BaseHTTPRequestHandler):
    server_version = "tgup"
    sys_version = ""
    timeout = 30   # 요청을 아주 느리게 보내며 연결(스레드)을 붙잡아 두지 못하게

    def log_message(self, fmt, *args):  # 접근 로그는 디버그로만 (화면이 몇 초마다 상태를 묻는다)
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):  # 브라우저가 응답 전에 닫음 - 무시
                self.close_connection = True

    def _user(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:  # noqa: BLE001
            return None
        morsel = cookie.get(auth.COOKIE)
        return auth.mark_online(auth.user_from_token(morsel.value)) if morsel else None

    def _deny(self, path):
        if path in PAGES and self.command in ("GET", "HEAD"):
            return self._send(302, b"", extra={"Location": "login"})
        self._send(401, {"success": False, "error": "로그인이 필요합니다.", "login": True})

    def _session_cookie(self, user, remember):
        """Set-Cookie 값. https 뒤(리버스 프록시)면 Secure도 붙인다."""
        parts = [f"{auth.COOKIE}={auth.make_token(user, remember)}", "Path=/", "HttpOnly", "SameSite=Lax"]
        if remember:
            parts.append(f"Max-Age={auth.REMEMBER_SEC}")
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            parts.append("Secure")
        return "; ".join(parts)

    def _static(self, name):
        path = os.path.join(WEB_DIR, name)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, {"success": False, "error": "없는 파일입니다."})
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if name.endswith(".webmanifest"):
            ctype = "application/manifest+json"
        if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            from tgup import service as tgup_service
            return self._send(200, {"ok": True, "running": bool(tgup_service.RUNNER.loop)})
        if path == "/mcp":
            return self._send(405, {"success": False, "error": "MCP는 POST만 받습니다."}, extra={"Allow": "POST"})
        user = self._user()
        if path == "/api/auth/state":
            return self._send(200, {"success": True, "setup": auth.needs_setup(),   # 버전은 로그인한 사람에게만 (/api/info)
                                    "user": auth.public_user(user) if user else None})
        if path == "/login" and user:
            return self._send(302, b"", extra={"Location": "./"})
        if not user and path not in PUBLIC:
            return self._deny(path)
        if user and not auth.is_admin(user) and path not in PUBLIC:
            return self._send(403, {"success": False, "error": "관리자만 쓸 수 있습니다."})
        if path in STATIC:
            return self._static(STATIC[path])
        if path == "/api/info":
            return self._send(200, {"success": True, "version": config.version(), "boa_url": boa_url(),
                                    "user": auth.public_user(user)})
        if path == "/api/users":
            return self._send(200, {"success": True, "users": [auth.public_user(u) for u in auth.load_users()]})
        if path == "/api/mcp":
            return self._send(200, {"success": True, "enabled": mcp.enabled(), "token": mcp.token(),
                                    "locked": bool(config.overridden(["MCP_TOKEN"]))})
        if path == "/api/tgup" or path.startswith("/api/tgup/"):
            return self._tgup("GET", path, None)
        return self._send(404, {"success": False, "error": "없는 주소입니다."})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/mcp":
            return self._mcp()
        user = self._user()
        if not user and path not in PUBLIC:
            return self._deny(path)
        if user and not auth.is_admin(user) and path not in ("/api/auth/logout", "/api/auth/password"):
            return self._send(403, {"success": False, "error": "관리자만 할 수 있습니다."})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._send(415, {"success": False, "error": "Content-Type은 application/json이어야 합니다."})
        body = self._json_body()
        if body is None:
            return None
        if path.startswith(("/api/auth/", "/api/users")):
            return self._auth_post(path, body, user)
        if path.startswith("/api/tgup/"):
            return self._tgup("POST", path, body)
        if path == "/api/mcp":
            if config.overridden(["MCP_TOKEN"]):
                return self._send(400, {"success": False, "error": "MCP_TOKEN이 실제 환경변수로 지정돼 있어 화면에서 바꿀 수 없습니다."})
            if body.get("action") == "disable":
                mcp.disable()
                return self._send(200, {"success": True, "enabled": False, "token": ""})
            return self._send(200, {"success": True, "enabled": True, "token": mcp.new_token()})
        return self._send(404, {"success": False, "error": "없는 주소입니다."})

    def _json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            self._send(413, {"success": False, "error": "요청이 너무 큽니다."})
            return None
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except ValueError:
            self._send(400, {"success": False, "error": "JSON 형식이 아닙니다."})
            return None
        if not isinstance(body, dict) and not (self.path.startswith("/mcp") and isinstance(body, list)):
            self._send(400, {"success": False, "error": "JSON 객체를 보내세요."})
            return None
        return body

    def _tgup(self, method, path, body):
        """텔레그램 자동 올리기 API (tgup/service.py)"""
        from tgup import service as tgup_service
        try:
            if method == "GET":
                query = {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
                res = tgup_service.api_get(path, query)
            else:
                res = tgup_service.api_post(path, body)
        except tgup_service.ApiError as e:
            return self._send(e.status, {"success": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            log.exception("자동 올리기 요청 실패: %s", path)
            return self._send(500, {"success": False, "error": str(e)})
        if isinstance(res, tuple):   # (bytes, content-type) - 장면 그림
            return self._send(200, res[0], res[1], extra={"Cache-Control": "private, max-age=300"})
        return self._send(200, res)

    def _mcp(self):
        if not mcp.enabled():
            return self._send(404, {"success": False, "error": "MCP가 꺼져 있습니다 (MCP_TOKEN)."})
        if not mcp.authorized(self.headers.get("Authorization")):
            return self._send(401, {"success": False, "error": "MCP 토큰이 틀렸습니다."}, extra={"WWW-Authenticate": "Bearer"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._send(415, {"success": False, "error": "Content-Type은 application/json이어야 합니다."})
        body = self._json_body()
        if body is None:
            return None
        code, reply = mcp.handle(body)
        return self._send(code, reply if reply is not None else b"")

    def _auth_post(self, path, body, user):
        """로그인/로그아웃/첫 관리자/비밀번호/사용자 관리"""
        ok = lambda data=None: self._send(200, dict({"success": True}, **(data or {})))  # noqa: E731
        fail = lambda code, msg: self._send(code, {"success": False, "error": msg})  # noqa: E731
        try:
            if path == "/api/auth/login":
                ip = client_ip(self.client_address[0] if self.client_address else "?", self.headers.get("X-Forwarded-For"))
                if auth.throttled(ip):
                    return fail(429, "로그인 실패가 너무 많습니다. 10분 뒤에 다시 시도하세요.")
                found = auth.verify_password(body.get("username"), str(body.get("password") or ""))
                if not found:
                    auth.record_failure(ip)
                    time.sleep(0.5)  # 무작위 대입을 느리게
                    return fail(401, "아이디 또는 비밀번호가 틀렸습니다.")
                auth.clear_failures(ip)
                return self._send(200, {"success": True, "user": auth.public_user(found)},
                                  extra={"Set-Cookie": self._session_cookie(found, bool(body.get("remember")))})
            if path == "/api/auth/setup":  # 사용자가 하나도 없을 때만: 첫 관리자 만들기
                if not auth.needs_setup():
                    return fail(403, "이미 관리자 계정이 있습니다.")
                auth.create_user(body.get("username"), str(body.get("password") or ""), first=True)
                found = auth.find_user(body.get("username"))
                return self._send(200, {"success": True, "user": auth.public_user(found)},
                                  extra={"Set-Cookie": self._session_cookie(found, bool(body.get("remember")))})
            if path == "/api/auth/logout":
                return self._send(200, {"success": True},
                                  extra={"Set-Cookie": f"{auth.COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
            if path == "/api/auth/password":  # 내 비밀번호 바꾸기: 다른 기기의 로그인은 끊기고 이 기기는 새 쿠키
                key = "pw:" + user["username"].lower()   # 쿠키를 훔친 사람이 지금 비밀번호를 무작위로 맞혀 보지 못하게
                if auth.throttled(key):
                    return fail(429, "비밀번호 확인 실패가 너무 많습니다. 10분 뒤에 다시 시도하세요.")
                if not auth.verify_password(user["username"], str(body.get("current") or "")):
                    auth.record_failure(key)
                    time.sleep(0.5)
                    return fail(400, "지금 비밀번호가 틀렸습니다.")
                auth.clear_failures(key)
                changed = auth.set_password(user["username"], str(body.get("new") or ""))
                return self._send(200, {"success": True}, extra={"Set-Cookie": self._session_cookie(changed, True)})
            if path == "/api/users":
                return ok({"user": auth.create_user(body.get("username"), str(body.get("password") or ""))})
            if path == "/api/users/password":
                auth.set_password(body.get("username"), str(body.get("password") or ""))
                return ok()
            if path == "/api/users/delete":
                auth.delete_user(body.get("username"), acting=user["username"])
                return ok()
        except auth.AuthError as error:
            return fail(400, str(error))
        return fail(404, "없는 주소입니다.")


def make_server(host, port):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server
