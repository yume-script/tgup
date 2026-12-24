# -*- coding: utf-8 -*-
"""MCP 서버 (Model Context Protocol, Streamable HTTP) - 텔레그램 자동 올리기 도구만 (BOA gdw/mcp.py에서 옮김)

Claude Code·디스코드 봇 같은 MCP 클라이언트가 자동 올리기 상태를 묻고 설정을 바꿀 수 있게 한다.
  POST /mcp   JSON-RPC 2.0 (요청 하나 또는 묶음) → JSON 응답. 세션·SSE 없이 요청마다 답한다(상태 없는 서버).
  인증: Authorization: Bearer <MCP_TOKEN>. .env의 MCP_TOKEN이 비어 있으면 MCP는 꺼져 있다(404).
  토큰은 화면 위 [설정] > MCP에서 만들고 지운다.
도구 이름은 BOA 때와 같다 (tgup_status, tgup_settings, tgup_set_settings, tgup_youtube) - 쓰던 클라이언트는 주소와 토큰만 바꾸면 된다.
"""
import hmac
import json
import logging
import secrets
import time

from . import config

log = logging.getLogger("tgup.mcp")
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 60000  # 도구 결과 글자 수 상한 (모델 문맥을 너무 쓰지 않게)

READ = {"readOnlyHint": True, "openWorldHint": False}
WRITE = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}


def token():
    return (config.env("MCP_TOKEN") or "").strip()


def enabled():
    return bool(token())


def authorized(header):
    expect = token()
    given = str(header or "")
    if not expect or not given.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(given[7:].strip().encode(), expect.encode())


def new_token():
    value = "tgup_" + secrets.token_urlsafe(32)
    config.save_env({"MCP_TOKEN": value})
    return value


def disable():
    config.save_env({"MCP_TOKEN": ""})


def _schema(props=None, required=None):
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


def _tools():
    return [
            ("tgup_settings", "텔레그램 자동 올리기 설정: 확인 주기(interval 분)·올리는 시간대(hours \"1-7\", 비우면 언제나)·동시 인코딩 수"
                              "(encode_slots)·한도(max_gb)·인코더·제외 정규식, 규칙들(id·켜짐·종류·폴더/Plex·채널·화질·자막 기다리기 분·"
                              "자막 입히기·같이 올릴 계정·음악 규칙의 이미 있는 곡 올리기).", _schema(), READ),
            ("tgup_set_settings", "텔레그램 자동 올리기 설정 바꾸기 (화면의 규칙 저장과 같음). settings: 바꿀 공통 칸 "
                                  "{interval, hours, encode_slots, max_gb, encoder, cpu_preset, exclude, encode_priority low/normal/high, hw_decode, "
                                  "upload_parallel 0/1/2/4/8}, rules: [{id, 바꿀 칸…}] "
                                  "(enabled, height 0/480/720/1080, wait_subs, wait_min, burn_subs, caption, tg_alt, upload_existing), "
                                  "add_rules: [새 규칙 - kind folder/music/plex/shyni, folder 또는 plex+section 또는 shyni(라이브러리 번호), tg, channel …]. "
                                  "규칙을 지우지는 않는다 (끄려면 enabled=false).",
             _schema({"settings": {"type": "object"}, "rules": {"type": "array", "items": {"type": "object"}},
                      "add_rules": {"type": "array", "items": {"type": "object"}}}), WRITE),
            ("tgup_youtube", "유튜브 영상·재생목록이나 X(트위터) 게시물 영상 링크를 받아서 텔레그램 채널에 올리기 (유튜브 규칙의 진행 목록 끝에 넣는다 - 받기·올리기는 뒤에서, "
                             "진행은 tgup_status). rule: 유튜브 규칙 id 또는 채널 이름 (유튜브 규칙이 하나면 생략). again: 이미 올린 영상도 다시.",
             _schema({"urls": {"type": "string", "description": "유튜브·X 주소들 (줄·빈칸으로 여러 개, 재생목록이면 안의 영상 모두, X는 /video/2처럼 번호로 그 영상, video.twimg.com의 mp4 주소도 됨)"},
                      "rule": {"type": "string"}, "again": {"type": "boolean", "default": False}}, ["urls"]), WRITE),
            ("tgup_status", "텔레그램 자동 올리기 현황: 계정마다 지금 올리는 것(단계·진행률·걸린 시간), 진행 목록(대기열 - 순서·제목·채널·계정), "
                            "자막 기다림, 다시 시도 대기, 끊긴 드라이브, 최근 기록(올림·건너뜀·실패와 까닭). "
                            "'텔레그램 올리기 뭐 하고 있어?', '대기열 몇 개야?', '○○ 올라갔어?' 같은 질문에 쓴다.",
             _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30,
                                "description": "진행 목록·최근 기록을 몇 개까지"}}), READ),
        ]


_TGUP_GLOBAL = ("interval", "hours", "encode_slots", "max_gb", "encoder", "cpu_preset", "exclude",
                "encode_priority", "hw_decode", "upload_parallel")   # (encode_priority: 봇의 채우기 운영이 재생 중 low ↔ 한가할 때 high)
_TGUP_RULE = ("enabled", "height", "wait_subs", "wait_min", "burn_subs", "caption", "tg_alt", "upload_existing")


def tgup_settings():
    from tgup import plex_to_tg
    return plex_to_tg.load_settings()


def tgup_youtube(urls, rule="", again=False):
    """tgup_youtube 도구: 유튜브 규칙 고르기 (id·채널 이름, 하나면 그것) -> Mirror.add_youtube"""
    from tgup import plex_to_tg
    from tgup import service as tgup_service
    rules = [r for r in plex_to_tg.load_settings()["rules"] if r.get("media") == "youtube"]
    if not rules:
        raise ToolError("유튜브 규칙이 없습니다 - tgup 화면의 규칙에서 종류 '유튜브 링크'로 채널을 정해 주세요.")
    want = str(rule or "").strip()
    if want:
        pick = [r for r in rules if r["id"] == want] or [r for r in rules if want.casefold() in (r["channel_title"] or "").casefold()]
    else:
        pick = rules if len(rules) == 1 else []
    if len(pick) != 1:
        raise ToolError("유튜브 규칙을 골라 주세요 (rule): " + ", ".join(f"{r['id']}={r['channel_title'] or r['channel']}" for r in rules))
    r = pick[0]
    if not tgup_service.RUNNER.loop:
        raise ToolError("텔레그램 자동 올리기가 꺼져 있습니다.")
    try:
        n, dup = tgup_service.RUNNER.call(tgup_service.RUNNER.mirror.add_youtube(r["id"], str(urls or ""), bool(again)), 180)
    except (ValueError, RuntimeError) as e:
        raise ToolError(str(e))
    return {"queued": n, "already_queued": dup, "rule": r["id"], "channel": r["channel_title"] or r["channel"],
            "enabled": r["enabled"], "note": "진행 목록 끝에 넣었습니다 - 진행은 tgup_status" + ("" if r["enabled"] else " (이 규칙은 꺼져 있음)")}


def tgup_set_settings(settings=None, rules=None, add_rules=None):
    from tgup import compat, plex_to_tg
    from tgup import service as tgup_service
    st = plex_to_tg.load_settings()
    before = json.loads(json.dumps(st))
    for k, v in (settings or {}).items():
        if k not in _TGUP_GLOBAL:
            raise ToolError(f"바꿀 수 없는 공통 칸: {k} (가능: {', '.join(_TGUP_GLOBAL)})")
        st[k] = v
    if "max_gb" in (settings or {}):
        st["max_gb_v"] = 1
    by_id = {r["id"]: r for r in st["rules"]}
    for patch in rules or []:
        r = by_id.get(str((patch or {}).get("id") or ""))
        if not r:
            raise ToolError(f"없는 규칙: {(patch or {}).get('id')}")
        for k, v in patch.items():
            if k == "id":
                continue
            if k not in _TGUP_RULE:
                raise ToolError(f"규칙에서 바꿀 수 없는 칸: {k} (가능: {', '.join(_TGUP_RULE)})")
            r[k] = v
    for new in add_rules or []:
        if not isinstance(new, dict):
            raise ToolError("add_rules의 항목은 객체여야 합니다.")
        st["rules"].append({k: v for k, v in new.items() if k != "id"})
    for r in st["rules"]:   # (clean_settings는 화면 형식 - 음악 규칙은 kind music으로)
        if r.get("media") == "music":
            r["kind"] = "music"
    try:
        clean = plex_to_tg.clean_settings(st)
    except ValueError as e:
        raise ToolError(str(e))
    compat.update(lambda data: data.__setitem__("plex_to_tg", clean))
    runner = tgup_service.RUNNER
    if runner.loop and runner.mirror:
        runner.run(runner.mirror.wake)
    changed = {k: {"before": before.get(k), "after": clean.get(k)} for k in _TGUP_GLOBAL if before.get(k) != clean.get(k)}
    old_rules = {r["id"]: r for r in before["rules"]}
    for r in clean["rules"]:
        o = old_rules.get(r["id"])
        if o is None:
            changed[f"rule {r['id']}"] = {"added": {k: r.get(k) for k in ("kind", "media", "folder", "section_title", "channel_title")}}
            continue
        diff = {k: {"before": o.get(k), "after": r.get(k)} for k in _TGUP_RULE if o.get(k) != r.get(k)}
        if diff:
            changed[f"rule {r['id']} ({r.get('section_title') or r.get('folder')})"] = diff
    return {"message": "저장했습니다.", "changed": changed}


def tgup_status(limit=30):
    """tgup_status 도구: 자동 올리기 상태(Mirror.status)를 사람이 읽기 좋게 줄인 것"""
    from tgup import service as tgup_service
    from tgup import plex_to_tg
    runner = tgup_service.RUNNER
    if not runner.loop or not runner.mirror:
        raise ToolError("텔레그램 자동 올리기가 돌고 있지 않습니다 (aiohttp·telethon 설치, TGUP_ENABLED).")
    st = runner.run(runner.mirror.status)
    rules = {r["id"]: r for r in plex_to_tg.load_settings()["rules"]}
    chan = lambda rid: (rules.get(rid) or {}).get("channel_title") or (rules.get(rid) or {}).get("channel") or ""  # noqa: E731
    names = {}
    try:
        from tgup import tgaccount
        # (전화번호는 내보내지 않는다 - 붙인 이름, 없으면 "첫 계정"/"계정 N")
        names = {a["id"]: a.get("name") or ("첫 계정" if a["id"] == tgaccount.ACCOUNT_ID else f"계정 {a['id'][2:]}")
                 for a in tgaccount.accounts()}
    except Exception:  # noqa: BLE001 - 계정 이름을 못 읽으면 id로
        pass
    now = time.time()
    ago = lambda t: int((now - t) // 60) if t else None  # noqa: E731
    running = []
    for ln in st.get("lanes") or []:
        cur = ln.get("current")
        if not cur:
            continue
        total, done = int(cur.get("total") or 0), int(cur.get("done") or 0)
        running.append({"account": names.get(ln["tg"], ln["tg"]) if ln.get("tg") else "(준비 중 - 계정은 보낼 때 고름)",
                        "stage": "올리는 중" if ln.get("stage") == "upload" else "준비 중",
                        "title": cur.get("title", ""), "phase": cur.get("phase", ""),
                        "percent": round(done * 100 / total, 1) if total else None, "elapsed_min": round((cur.get("elapsed") or 0) / 60, 1),
                        "channel": chan(cur.get("rule")), "subs": cur.get("subs") or ""})
    queue = [q for q in st.get("queue") or [] if not q.get("running")]
    return {
        "running": running,
        "queue_total": len(queue),
        "queue": [{"pos": n + 1, "title": q["title"], "channel": chan(q["rule"]), "account": names.get(q["tg"], q["tg"]),
                   **({"pinned": True} if q.get("pin") else {})} for n, q in enumerate(queue[:limit])],
        "waiting_subs": [{"title": w["title"], "why": w.get("why") or "", "waiting_min": ago(w.get("since"))} for w in st.get("waiting") or []],
        "retry": [{"title": r["title"], "tries": r.get("tries", 0), "in_min": max(0, int((r.get("at", 0) - now) // 60))}
                  for r in st.get("retry") or []],
        "offline_drives": [{"drive": o["drive"], "since_min": ago(o.get("since"))} for o in st.get("offline") or []],
        "off_hours": bool(st.get("off_hours")), "skipped_total": st.get("skipped", 0), "error": st.get("error") or "",
        "accounts": {names.get(k, k): {"queued": a.get("queued", 0), "ok": a.get("ok", 0), "fail": a.get("fail", 0),
                                       **({"down": True} if a.get("down") else {}),
                                       # 텔레그램 업로드 속도: state ok/slow(느림 의심)/limited(텔레그램이 늦춤), MB/s, 최근 1시간 대기
                                       **({"upload": {x: (a.get("throttle") or {}).get(x) for x in
                                                      ("state", "speed", "baseline", "waits_1h", "wait_sec_1h", "premium_limit")}}
                                          if a.get("throttle") else {})}
                     for k, a in (st.get("accounts") or {}).items()},
        "throttle_warnings": [f"{names.get(k, k)}: {(a.get('throttle') or {}).get('note')}" for k, a in (st.get("accounts") or {}).items()
                              if (a.get("throttle") or {}).get("state") not in (None, "ok")],
        "recent": [{"title": h.get("title", ""), "result": "올림" if h.get("ok") else (h.get("note") or "실패").split(" - ")[0][:30],
                    "note": (h.get("note") or "")[:160], "ago_min": ago(h.get("at")), "subs": h.get("subs") or ""}
                   for h in (st.get("history") or [])[:min(limit, 20)]],
    }


def _text(data):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str, indent=1)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + f"\n… (잘림: 전체 {len(text)}자)"
    return text


def _check(result):
    """화면 동작의 {"success": False, "error"}를 도구 오류로"""
    if isinstance(result, dict) and result.get("success") is False:
        raise ToolError(result.get("error") or "실패")
    return result


class ToolError(Exception):
    pass

READ_ONLY = ("tgup_status", "tgup_settings")


def _call(name, args):
    if name == "tgup_status":
        from . import auth
        return dict(tgup_status(min(200, max(1, int(args.get("limit") or 30)))), users=auth.online_count())   # users: 지금 접속 중인 사용자 수
    if name == "tgup_settings":
        return tgup_settings()
    if name == "tgup_youtube":
        return tgup_youtube(args.get("urls"), args.get("rule") or "", bool(args.get("again")))
    if name == "tgup_set_settings":
        return tgup_set_settings(args.get("settings"), args.get("rules"), args.get("add_rules"))
    raise ToolError(f"알 수 없는 도구: {name}")


# ── JSON-RPC ──
def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _handle_one(msg, version):
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # 알림(notifications/initialized 등): 답하지 않는다
        return None
    if method == "initialize":
        asked = str(params.get("protocolVersion") or "")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "tgup", "title": "텔레그램 자동 올리기 (tgup)", "version": version},
            "instructions": "텔레그램 자동 올리기(tgup): Plex·rclone 드라이브의 새 동영상을 텔레그램 채널로. tgup_status로 현황을 먼저 보세요."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    tools = _tools()
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
            {"name": n, "description": d, "inputSchema": s, "annotations": a} for n, d, s, a in tools]}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if name not in {t[0] for t in tools}:
            return _error(rid, -32602, f"알 수 없는 도구: {name}")
        if not isinstance(args, dict):
            return _error(rid, -32602, "arguments는 객체여야 합니다.")
        try:
            result, is_error = _call(name, args), False
        except ToolError as error:
            result, is_error = str(error), True
        except Exception as error:  # noqa: BLE001 - 도구 하나의 오류가 서버를 멈추지 않게
            log.exception("MCP 도구 실패: %s", name)
            result, is_error = f"{type(error).__name__}: {error}", True
        if not is_error and name not in READ_ONLY:
            log.info("MCP 도구 실행: %s %s", name, json.dumps(args, ensure_ascii=False)[:200])
        return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": _text(result)}], "isError": is_error}}
    return _error(rid, -32601, f"Method not found: {method}")


def handle(body):
    """반환 (HTTP 코드, 응답 객체 또는 None). 알림만 왔으면 202에 본문 없음."""
    version = config.version()
    if isinstance(body, list):
        if not body:
            return 400, _error(None, -32600, "Invalid Request")
        replies = [r for r in (_handle_one(m, version) for m in body) if r is not None]
        return (200, replies) if replies else (202, None)
    reply = _handle_one(body, version)
    return (200, reply) if reply is not None else (202, None)
