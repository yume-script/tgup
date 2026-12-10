# -*- coding: utf-8 -*-
"""Plex 파일을 ffmpeg/ffprobe에 넘길 때 토큰을 명령줄에 싣지 않으려고 두는 이 컴퓨터 안의 작은 중계.

예전에는 `ffmpeg -headers "X-Plex-Token: …" -i http://plex/…`로 불러서, 그 컴퓨터의 다른 사용자가
`ps`나 작업 관리자로 Plex 토큰(그 서버 전체 권한)을 볼 수 있었다.
이제는 127.0.0.1의 무작위 주소(http://127.0.0.1:포트/<임의 문자열>)를 넘기고, 이 중계가 토큰을 붙여 Plex에서 받아 준다.
  - 127.0.0.1에만 열고, 주소마다 추측할 수 없는 문자열(32바이트)이라 다른 사람이 그 주소로 Plex를 부를 수 없다.
  - Range(일부만 받기)를 그대로 넘겨 ffmpeg가 원하는 지점만 읽는다 (장면 뽑기·자막 읽기).
  - 주소는 마지막으로 쓴 뒤 TTL_SEC 동안만 살아 있다.
"""
import asyncio
import logging
import secrets
import time

log = logging.getLogger("tgup.plexrelay")

TTL_SEC = 3600
PASS_REQ = ("Range", "If-Range", "Accept")
PASS_RESP = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")


class PlexRelay:
    def __init__(self, http):
        """http() -> aiohttp.ClientSession (자동 올리기가 쓰는 것을 같이 쓴다)"""
        self.http = http
        self._items = {}     # 임의 문자열 -> {url, token, ssl, at}
        self._runner = None
        self._port = None
        self._start_lock = None

    async def _ensure(self):
        if self._port:
            return
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._port:
                return
            from aiohttp import web
            app = web.Application()
            app.router.add_route("*", "/{tok}", self._handle)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            self._port = runner.addresses[0][1]
            self._runner = runner

    def _prune(self, now):
        for k in [k for k, v in self._items.items() if now - v["at"] > TTL_SEC]:
            del self._items[k]

    async def url(self, url, token, verify_ssl=True):
        """ffmpeg/ffprobe에 넘길 주소. 토큰이 없으면 원래 주소 그대로"""
        if not token:
            return url
        await self._ensure()
        now = time.time()
        self._prune(now)
        tok = secrets.token_urlsafe(32)
        self._items[tok] = {"url": url, "token": token, "ssl": None if verify_ssl else False, "at": now}
        return f"http://127.0.0.1:{self._port}/{tok}"

    async def _handle(self, request):
        from aiohttp import ClientError, web
        item = self._items.get(request.match_info["tok"])
        if not item or request.method not in ("GET", "HEAD"):
            return web.Response(status=404)
        item["at"] = time.time()
        headers = {k: request.headers[k] for k in PASS_REQ if k in request.headers}
        headers["X-Plex-Token"] = item["token"]
        headers["Accept-Encoding"] = "identity"   # 압축을 풀면 Content-Length가 어긋난다
        resp = None
        try:
            async with self.http().request(request.method, item["url"], headers=headers, ssl=item["ssl"],
                                           allow_redirects=True) as r:
                resp = web.StreamResponse(status=r.status, headers={k: r.headers[k] for k in PASS_RESP if k in r.headers})
                await resp.prepare(request)
                if request.method == "GET":
                    async for chunk in r.content.iter_chunked(256 * 1024):
                        await resp.write(chunk)
                await resp.write_eof()
                return resp
        except (ClientError, asyncio.TimeoutError, ConnectionResetError) as e:   # ffmpeg가 필요한 만큼 읽고 끊기도 한다
            if resp is not None:
                return resp
            log.info("Plex 중계 실패: %s", e)
            return web.Response(status=502)

    async def close(self):
        self._items.clear()
        if self._runner:
            await self._runner.cleanup()
        self._runner, self._port = None, None
