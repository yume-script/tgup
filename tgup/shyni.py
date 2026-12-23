# -*- coding: utf-8 -*-
"""샤이니(SHYNI) 규칙: 고른 샤이니 라이브러리에 새로 들어온 동영상 찾기.

샤이니의 X-TOKEN(관리자 설정 화면, PlexMate 연동과 같은 토큰)으로 되는 읽기 주소 둘만 쓴다.
  GET /library/sections   라이브러리와 그 폴더들
  GET /compat/parts       라이브러리의 파일 경로·크기·상태 (파일 번호 오름차순, 한 번에 LIMIT개까지)
파일은 샤이니에서 받지 않고 이 서버에서 같은 경로로 읽는다 (경로가 다르면 SHYNI_PATH_MAP). 그래서 찾기만 다르고 올리는 과정은
폴더 규칙과 같다 - 규칙은 kind "folder", folder "/", shyni "라이브러리 번호"이고 key는 맨 앞 /를 뺀 전체 경로.
"""
import asyncio
import os

from core import config
from core import plex as paths

from . import folder_watch

LIMIT = 10000      # /compat/parts가 한 번에 주는 최대 수
MAX_PREFIX = 4     # 잘렸을 때 폴더 이름 앞 글자를 몇 개까지 늘려 나눠 묻는지


class ShyniError(folder_watch.FolderError):
    pass


def conf():
    return {"url": config.env("SHYNI_URL").rstrip("/"), "token": config.env("SHYNI_TOKEN"),
            "ssl": False if config.env_bool("SHYNI_INSECURE") else None}


def enabled():
    c = conf()
    return bool(c["url"] and c["token"])


def to_local(path):
    """샤이니가 보는 경로 -> 이 프로그램이 보는 경로 (SHYNI_PATH_MAP '이 프로그램 경로=샤이니 경로;…')"""
    return paths.to_local(path, paths.parse_map(config.env("SHYNI_PATH_MAP")))


async def _get(http, path, params=None):
    from aiohttp import ClientError, ClientTimeout
    c = conf()
    if not enabled():
        raise ShyniError("샤이니 주소·토큰이 없습니다 (.env의 SHYNI_URL / SHYNI_TOKEN).")
    try:
        async with http.get(c["url"] + path, params=params or {}, headers={"X-TOKEN": c["token"], "Accept": "application/json"},
                            ssl=c["ssl"], timeout=ClientTimeout(total=60)) as r:
            if r.status in (401, 403):
                raise ShyniError("샤이니 토큰(SHYNI_TOKEN)이 맞지 않습니다.")
            if r.status >= 400:
                raise ShyniError(f"샤이니 HTTP {r.status}")
            data = await r.json(content_type=None)
    except (ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
        raise ShyniError(f"샤이니에 연결하지 못했습니다: {e or type(e).__name__}") from None
    if not isinstance(data, dict):
        raise ShyniError("샤이니의 답을 읽지 못했습니다.")
    return data


async def sections(http):
    """영화·TV 라이브러리 [{key, type, title, paths}]"""
    data = await _get(http, "/library/sections")
    return [{"key": str(d.get("key")), "type": d["type"], "title": str(d.get("title") or ""),
             "paths": [str(x["path"]).rstrip("/") for x in d.get("locations") or [] if x.get("path")]}
            for d in (data.get("MediaContainer") or {}).get("Directory") or [] if d.get("type") in ("movie", "show")]


async def _parts(http, section, like):
    data = await _get(http, "/compat/parts", {"section": section, "file_like": like, "limit": LIMIT})
    return data.get("data") or []


async def _split(http, section, folder, prefix, out):
    """folder 아래에서 이름이 prefix로 시작하는 것들의 파일을 out에 {번호: 파일}로. LIMIT개에서 잘리면(뒤쪽 = 새 파일이 빠진다)
    폴더 안 이름의 앞 글자를 하나씩 늘려 나눠 묻는다"""
    got = await _parts(http, section, f"{folder}/{prefix}")
    if len(got) < LIMIT:
        out.update((p["part_id"], p) for p in got)
        return
    if len(prefix) >= MAX_PREFIX:
        raise ShyniError(f"파일이 너무 많아 목록을 다 받지 못했습니다: {folder}/{prefix}…")
    try:
        names = await asyncio.to_thread(os.listdir, to_local(folder))
    except OSError as e:
        raise ShyniError(f"폴더를 읽지 못했습니다 ({e.strerror or e}): {folder}") from None
    if not any(x.startswith(prefix) for x in names):   # (드라이브가 빠짐 등) 나눌 이름을 모르면 빠진 채로 넘어가지 않는다
        raise ShyniError(f"파일이 많아 나눠 받아야 하는데 폴더가 비어 보입니다 (마운트 확인): {folder}")
    if prefix in names:   # 이름이 딱 prefix인 폴더 - 더 늘릴 글자가 없으니 그 안에서 나눈다
        await _split(http, section, f"{folder}/{prefix}", "", out)
    n = len(prefix) + 1
    for p in sorted({x[:n] for x in names if x.startswith(prefix) and len(x) >= n}):
        await _split(http, section, folder, p, out)


async def scan(http, section, exts):
    """라이브러리의 동영상 [{key, size, mtime, missing}] - 샤이니에 들어온 차례로.
    mtime에는 시각이 아니라 샤이니의 파일 번호를 넣는다: 들어온 차례이고, 이미 다 올라온 파일이라 '올라오는 중' 확인도 필요 없다"""
    sec = next((s for s in await sections(http) if s["key"] == section), None)
    if not sec:
        raise ShyniError("샤이니에 이 라이브러리가 없습니다 (지워졌을 수 있음) - 규칙에서 다시 골라 주세요.")
    got = await _parts(http, section, "/")
    found = {p["part_id"]: p for p in got}
    if len(got) >= LIMIT:
        for folder in sec["paths"]:
            await _split(http, section, folder, "", found)
    return [{"key": to_local(p["path"]).lstrip("/"), "size": int(p.get("size") or 0), "mtime": n, "missing": p.get("status") != "available"}
            for n, p in sorted(found.items()) if os.path.splitext(p["path"])[1].lower() in exts]
