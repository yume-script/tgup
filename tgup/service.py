# -*- coding: utf-8 -*-
"""텔레그램 자동 올리기를 이 프로그램에서 돌린다.

관리 화면 서버는 스레드 방식(표준 라이브러리)이고 자동 올리기(plex_to_tg.Mirror)는 asyncio로 짜여 있어서,
따로 도는 스레드 하나에 asyncio 이벤트 루프를 띄우고 Mirror를 거기서 돌린다. 화면의 요청(api())은 그 루프에
일을 맡기고 결과를 기다린다.

  GET  /api/tgup              설정 + 진행 상태 + 텔레그램 계정 + Plex 연결 여부
  GET  /api/tgup/options      규칙 고르기용: Plex·샤이니 영화·TV 라이브러리, rclone 드라이브, 쓸 수 있는 그래픽 인코더
  GET  /api/tgup/channels?account=  그 계정이 들어가 있는 채널·그룹 (비우면 첫 계정)
  GET  /api/tgup/folders?path= 폴더 고르기 (비우면 rclone mount 폴더·원격 목록)
  GET  /api/tgup/shot?rule=&key=  자막 기다리는 항목의 5분 간격 장면 (JPEG)
  GET  /api/tgup/copy/thumb?account=&src=&id=  채널 복사 파일 고르기의 미리보기 그림 (JPEG)
  GET  /api/tgup/files?rule=&sub= 파일 골라 보내기: 폴더 규칙의 sub 폴더 안 하위 폴더·파일 (규칙이 올리는 종류만)
  POST /api/tgup/send         {rule, keys: [폴더 규칙 기준 상대 경로], again} 고른 파일을 진행 목록에
  POST /api/tgup/settings     설정 저장 (규칙들)
  POST /api/tgup/check        지금 확인
  POST /api/tgup/test         {rule} 가장 최근 것 하나 올려 보기
  POST /api/tgup/item         {rule, key, action: upload|drop|cancel|cancel_all|move|assign, where: up|down|top|bottom, account}
                              move: 진행 목록 순서 바꾸기, assign: 올릴 계정 직접 고르기 (account ""이면 규칙대로 - 놀고 있는 계정)
  POST /api/tgup/notify       {action: save|test, webhook, bot_token, channel_id, ok, fail, skip} 디스코드 알림
  POST /api/tgup/account      {action: save_api|send_code|sign_in|logout|add|remove|rename|proxy, account, api_id, api_hash, phone, code,
                              password, name} - 텔레그램 계정은 여러 개 (API ID/Hash는 같이 씀)
  TV 녹화 (tgup/tvrec.py):
  GET  /api/tgup/tv           녹화 설정 + 녹화·매회 녹화 목록 + TV 녹화 규칙
  GET  /api/tgup/tv/guide?refresh=1  채널 목록 + 채널마다 편성 (지금 것부터)
  POST /api/tgup/tv/settings  {m3u, m3u_text, epg, iface, rule, pad_before, pad_after, now_min, keep_after_upload}
  POST /api/tgup/tv/rec       {ch_id, title, start, end, desc, rule, now} 예약 / 지금 녹화 (now면 start·end는 비워도 됨)
  POST /api/tgup/tv/action    {id, action: stop|delete|upload|rule, rule}
  POST /api/tgup/tv/series    {ch_id, keyword, rule} 매회 녹화 / {id, delete: true} 지우기
  내장 EPG (tgup/epgmaker.py - epg2xml):
  GET  /api/tgup/epg          설정 + 상태 (다음 만들 때, 만드는 중이면 로그)
  POST /api/tgup/epg/settings {enabled, mode, providers, cron, timeout, proxy}
  POST /api/tgup/epg/run      지금 만들기 (뒤에서)
  GET  /api/tgup/epg/xmltv.xml  만든 XMLTV 그대로 (다른 프로그램에서 쓸 때, 로그인 필요)
"""
import asyncio
import logging
import os
import threading
import time

from . import chcopy, compat, epgmaker, folder_watch, hardsub_llm, notify, pagegrab, plex_to_tg, shyni, tgaccount, tvrec, youtube

log = logging.getLogger("tgup")
CALL_TIMEOUT = 120
_ACC_FAIL = {}   # 계정 id -> {"at": 텔레그램에 닿지 않았던 때, "status": 그때 돌려준 상태}


def new_loop():
    """자동 올리기 이벤트 루프 - 리눅스·맥에 uvloop가 있으면 그것으로 (업로드·처리 오버헤드가 조금 줄어듦), 없거나 안 되면 기본.
    .env의 TGUP_UVLOOP=false로 끌 수 있다"""
    if os.name != "nt" and compat.config.env_bool("TGUP_UVLOOP", True):
        try:
            import uvloop
            loop = uvloop.new_event_loop()
            log.info("자동 올리기: uvloop 이벤트 루프를 씁니다.")
            return loop
        except Exception:  # noqa: BLE001 - 없거나 이 환경에서 안 되면 기본 루프
            pass
    return asyncio.new_event_loop()


class _Runner:
    def __init__(self):
        self.loop = None
        self.mirror = None
        self.accounts = {}       # 계정 id -> TelegramAccount
        self.http = None
        self.thread = None
        self._ready = threading.Event()
        self._task = None

    def start(self, stop_event=None):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name="tgup", daemon=True)
        self.thread.start()
        self._ready.wait(10)
        if stop_event is not None:
            threading.Thread(target=lambda: (stop_event.wait(), self.stop()), name="tgup-stop", daemon=True).start()

    def _run(self):
        self.loop = new_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._setup())
        self._ready.set()
        try:
            self.loop.run_forever()
        finally:
            self.loop.run_until_complete(self._teardown())
            self.loop.close()

    async def _setup(self):
        from aiohttp import ClientSession
        self.http = ClientSession()
        cfg = {"client_id": "bookoasis_assistant"}

        def plex_src(_sid):
            src = compat.plex_conf()
            return cfg, (src if src["url"] else None)

        def tg_for(sid):
            return self.get_account(sid or tgaccount.ACCOUNT_ID)

        async def plex_json(_cfg, src, path, params=None):
            if not src:
                raise RuntimeError("Plex 주소가 없습니다 (.env의 PLEX_URL / PLEX_TOKEN).")
            from aiohttp import ClientTimeout
            hdrs = {**compat.plex_headers(cfg, src.get("token")), "Accept": "application/json"}
            async with self.http.get(f"{src['url']}{path}", params=params or {}, headers=hdrs,
                                     ssl=None if src.get("verify_ssl", True) else False, timeout=ClientTimeout(total=15)) as r:
                if r.status >= 400:
                    raise RuntimeError(f"Plex HTTP {r.status}")
                return await r.json(content_type=None)

        self.plex_json = plex_json
        from . import throttle
        throttle.install()   # 계정별 Telethon 대기 로그를 잡는다 (업로드 속도 제한 감지)
        self.mirror = plex_to_tg.Mirror(plex_json, plex_src, tg_for, lambda: self.http)
        self._task = asyncio.ensure_future(self.mirror.loop())
        self._notify_task = asyncio.ensure_future(notify.watch(self.http, plex_to_tg.load_state))   # 디스코드 알림
        self.copier = chcopy.Copier(tg_for)   # 다른 채널 영상 복사 (한 번만)
        self._copy_task = asyncio.ensure_future(self.copier.loop())
        self._watch_task = asyncio.ensure_future(pagegrab.watch_loop(self.mirror))   # 페이지 감시 (주기마다 새 X 영상)
        self.tv_guide = tvrec.Guide(lambda: self.http)   # TV 녹화 (편성표 보며 녹화 -> TV 녹화 규칙으로 올리기)
        self.tv = tvrec.Recorder(self.tv_guide, enqueue=lambda rule, key, title: self.mirror.add_tv(rule, key, title))
        self._tv_task = asyncio.ensure_future(self.tv.loop())
        self.epg_maker = epgmaker.EpgMaker()   # 내장 EPG (epg2xml - 정한 때마다 편성표를 만든다)
        self._epg_task = asyncio.ensure_future(_epg_maker_loop())

    async def _teardown(self):
        for task in (self._task, getattr(self, "_notify_task", None), getattr(self, "_copy_task", None), getattr(self, "_watch_task", None),
                     getattr(self, "_tv_task", None), getattr(self, "_epg_task", None)):
            if task:
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001 - 끝내는 중
                    pass
        if getattr(self, "tv", None):
            try:
                await self.tv.close()   # 녹화 중인 ffmpeg 멈춤 (다시 켜면 남은 시간만큼 이어서)
            except Exception:  # noqa: BLE001
                pass
        for acc in list(self.accounts.values()):
            try:
                await acc.close()
            except Exception:  # noqa: BLE001
                pass
        if getattr(self, "mirror", None) and getattr(self.mirror, "relay", None):
            try:
                await self.mirror.relay.close()
            except Exception:  # noqa: BLE001
                pass
        await self.http.close()

    @property
    def account(self):
        """첫 계정 (예전 코드·테스트용)"""
        return self.get_account(tgaccount.ACCOUNT_ID)

    def get_account(self, acc_id):
        """계정 id -> TelegramAccount (목록에 없는 id면 TgError - 지운 계정을 쓰는 규칙)"""
        if acc_id not in self.accounts:
            if acc_id not in {a["id"] for a in tgaccount.accounts()}:
                raise tgaccount.TgError(f"텔레그램 계정({acc_id})이 없습니다 - 규칙에서 올릴 계정을 다시 골라 주세요.")
            self.accounts[acc_id] = tgaccount.TelegramAccount(acc_id)
        return self.accounts[acc_id]

    def stop(self):
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)

    def call(self, coro, timeout=CALL_TIMEOUT):
        """다른 스레드에서: 루프에서 coro를 돌려 결과를 받는다"""
        if not self.loop:
            coro.close()
            raise RuntimeError("자동 올리기가 시작되지 않았습니다.")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def run(self, fn, *args):
        """다른 스레드에서: 루프에서 보통 함수를 돌린다 (Mirror의 상태를 루프 밖에서 건드리지 않게)"""
        async def wrap():
            return fn(*args)
        return self.call(wrap())


RUNNER = _Runner()


def _sweep_tmp():
    """지난번에 꺼지거나 죽어서 남은 자동 올리기 작업 폴더(받다 만 원본·나눈 조각·인코딩 결과) 지우기.
    나눠 올리기를 이어 할 때도 원본에서 다시 나누므로 지워도 된다 (작업은 이 정리 뒤에 시작)"""
    import os
    import shutil
    from . import compat
    tmp = os.path.join(compat.DATA_DIR, "plex_to_tg_tmp")
    if not os.path.isdir(tmp):
        return 0
    n = len(os.listdir(tmp))
    shutil.rmtree(tmp, ignore_errors=True)
    try:   # (다 만든 인코딩 결과는 plex_to_tg_enc에 따로 남아 있다 - 오래된 것만 정리)
        from . import plex_to_tg
        plex_to_tg.enc_cache_sweep()
    except Exception:  # noqa: BLE001
        pass
    if n:
        log.info("텔레그램 자동 올리기: 지난번에 남은 작업 폴더 %d개를 지웠습니다", n)
    return n


def start(stop_event=None):
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        log.warning("aiohttp가 없어 텔레그램 자동 올리기를 켜지 못했습니다: pip install -r requirements.txt")
        return False
    _sweep_tmp()
    RUNNER.start(stop_event)
    log.info("텔레그램 자동 올리기: 규칙 %d개 (data/tgup)", len(plex_to_tg.load_settings()["rules"]))
    return True


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


async def _account_status(acc_id=tgaccount.ACCOUNT_ID):
    """계정 상태 - 텔레그램에 닿지 않아도 화면이 오래 기다리지 않게 8초까지만"""
    fail = _ACC_FAIL.get(acc_id) or {}
    if time.time() - fail.get("at", 0) < 60:   # 방금 닿지 않았으면 1분 동안은 다시 기다리지 않는다 (진행 상태가 15초마다 묻는다)
        return fail["status"]
    name = next((a["name"] for a in tgaccount.accounts() if a["id"] == acc_id), "")
    try:
        st = await asyncio.wait_for(RUNNER.get_account(acc_id).status(), 8)
    except asyncio.TimeoutError:
        base = tgaccount.api_conf()
        st = RUNNER.get_account(acc_id).offline_status(
            {"id": acc_id, "authorized": False, "api_id": base["api_id"], "has_hash": bool(base["api_hash"]), "from_env": base["from_env"],
             "phone": base["phone"] if acc_id == tgaccount.ACCOUNT_ID else "", "telethon": tgaccount.available(),
             "fast_crypto": tgaccount.fast_crypto()}, "텔레그램 응답이 늦습니다 (8초 넘음 - 올리는 중이면 잠깐 그럴 수 있음)")
        _ACC_FAIL[acc_id] = {"at": time.time(), "status": st}
    return {**st, "label": name, "proxy": tgaccount.proxy_public(tgaccount.proxy_of(acc_id))}


async def _accounts_status():
    """모든 계정의 상태 (동시에 물어본다)"""
    ids = [a["id"] for a in tgaccount.accounts()]
    return list(await asyncio.gather(*(_account_status(i) for i in ids)))


def account_title(st):
    """화면에 보일 계정 이름: 붙인 이름 > 텔레그램 이름 > 전화번호 > id"""
    acc_id = st.get("id") or tgaccount.ACCOUNT_ID
    fallback = "첫 계정" if acc_id == tgaccount.ACCOUNT_ID else f"계정 {acc_id[2:]}"
    return st.get("label") or st.get("name") or st.get("phone") or fallback


def _state():
    return {"success": True, "settings": plex_to_tg.load_settings(), "status": RUNNER.run(RUNNER.mirror.status),
            "ytdlp": youtube.available(), "yt_cookies": youtube.cookies_status(),
            "llm_key": bool(hardsub_llm.api_key()), "llm_key_env": hardsub_llm.key_from_env(),
            "plex": bool(compat.plex_conf()["url"]), "ffmpeg": compat.available(),
            "rclone": bool(folder_watch.rclone_path()), "notify": notify.public(notify.settings())}


def api_get(path, query):
    """(상태 코드, JSON 또는 (bytes, content-type))"""
    if not RUNNER.loop:
        raise ApiError(503, "자동 올리기가 꺼져 있습니다 (aiohttp·telethon 설치 후 다시 시작).")
    if path == "/api/tgup":
        RUNNER.run(RUNNER.mirror.prepare_shots)
        accs = RUNNER.call(_accounts_status(), 40)
        return {**_state(), "account": accs[0], "accounts": [{**a, "title": account_title(a)} for a in accs]}
    if path == "/api/tgup/options":
        return RUNNER.call(_options(), 60)
    if path == "/api/tgup/pages":   # 페이지에서 찾은 X 영상 기록 (최근 것부터)
        return {"success": True, "pages": pagegrab.load()}
    if path == "/api/tgup/watches":   # 페이지 감시 목록
        return {"success": True, "watches": [pagegrab.public(w) for w in pagegrab.watches()]}
    if path == "/api/tgup/channels":
        try:
            acc = RUNNER.get_account(query.get("account") or tgaccount.ACCOUNT_ID)
            return {"success": True, "channels": RUNNER.call(acc.list_channels(), 60)}
        except tgaccount.TgError as e:
            raise ApiError(400, str(e))
    if path == "/api/tgup/copy":
        return {"success": True, "jobs": RUNNER.run(RUNNER.copier.status)}
    if path == "/api/tgup/copy/thumb":   # 채널 복사 파일 고르기: 원본 메시지의 미리보기 그림
        try:
            data = RUNNER.call(RUNNER.copier.thumb(query.get("account") or tgaccount.ACCOUNT_ID, query.get("src", ""),
                                                   int(query.get("id") or 0)), 60)
        except (tgaccount.TgError, ValueError) as e:
            raise ApiError(400, str(e))
        if not data:
            raise ApiError(404, "미리보기 그림이 없습니다.")
        return data, "image/jpeg"
    if path == "/api/tgup/folders":
        return RUNNER.call(_folders(query.get("path", "").strip()), 60)
    if path == "/api/tgup/files":
        return RUNNER.call(_files(query.get("rule", ""), query.get("sub", "")), 120)
    if path == "/api/tgup/tv":
        return _tv_state()
    if path == "/api/tgup/tv/guide":
        return RUNNER.call(_tv_guide(query.get("refresh") in ("1", "true")), 300)
    if path == "/api/tgup/epg":
        return _epg_state()
    if path == "/api/tgup/epg/xmltv.xml":
        if not epgmaker.xml_mtime():
            raise ApiError(404, "아직 만든 편성표가 없습니다.")
        with open(epgmaker.xml_path(), "rb") as f:
            return f.read(), "application/xml; charset=utf-8"
    if path == "/api/tgup/shot":
        shot = RUNNER.mirror.shot_file(query.get("rule", ""), query.get("key", ""))
        if not shot:
            raise ApiError(404, "장면을 아직 만들지 않았습니다.")
        with open(shot, "rb") as f:
            return f.read(), "image/jpeg"
    raise ApiError(404, "없는 주소입니다.")


async def _options():
    plex = []
    src = compat.plex_conf()
    if src["url"]:
        item = {"id": "plex", "name": "Plex", "sections": [], "error": ""}
        try:
            data = await RUNNER.plex_json(None, src, "/library/sections")
            item["sections"] = [{"key": str(d.get("key")), "title": d.get("title", ""), "type": d.get("type")}
                                for d in (data.get("MediaContainer") or {}).get("Directory") or [] if d.get("type") in ("movie", "show")]
        except Exception as e:  # noqa: BLE001
            item["error"] = f"Plex에 연결하지 못했습니다: {e}"
        plex.append(item)
    shy = {"on": shyni.enabled(), "sections": [], "error": ""}
    if shy["on"]:
        try:
            shy["sections"] = [{k: s[k] for k in ("key", "type", "title")} for s in await shyni.sections(RUNNER.http)]
        except shyni.ShyniError as e:
            shy["error"] = str(e)
    tgs = [{"id": a["id"], "name": account_title(a)} for a in await _accounts_status() if a.get("authorized")]
    remotes, note = await folder_watch.list_remotes()
    mounts = folder_watch.rclone_mounts()
    encoders = {n: await folder_watch.hw_works(n) for n in ("nvenc", "qsv", "vaapi")}
    return {"success": True, "plex": plex, "shyni": shy, "telegram": tgs, "rclone": bool(folder_watch.rclone_path()), "encoders": encoders,
            "remotes": remotes, "mounts": mounts, "rclone_note": "" if remotes or mounts else note}


async def _folders(path):
    if not path:
        remotes, note = await folder_watch.list_remotes()
        mounts = folder_watch.rclone_mounts()
        return {"success": True, "path": "", "mounts": mounts, "remotes": remotes, "note": "" if remotes or mounts else note}
    try:
        path = folder_watch.clean_folder(path)
        dirs = await folder_watch.list_dirs(path)
    except (ValueError, folder_watch.FolderError) as e:
        raise ApiError(400, str(e))
    return {"success": True, "path": path, "dirs": dirs}


async def _files(rule_id, sub):
    """파일 골라 보내기: 규칙 폴더 아래 sub 폴더의 하위 폴더와 (규칙이 올리는 종류의) 파일. sent = 이 규칙으로 올린 적 있음"""
    rule = next((r for r in plex_to_tg.load_settings()["rules"] if r["id"] == rule_id), None)
    if not rule or rule["kind"] != "folder" or rule.get("media") in ("youtube", "tv"):
        raise ApiError(400, "폴더(rclone 드라이브) 규칙을 골라 주세요.")
    if rule.get("shyni"):   # (폴더가 "/"라 서버 전체가 보이게 된다)
        raise ApiError(400, "샤이니 규칙은 파일을 골라 보낼 수 없습니다.")
    raw, sub = sub, plex_to_tg.clean_key(sub) if sub.strip("/ ") else ""
    if raw.strip("/ ") and not sub:
        raise ApiError(400, "규칙 폴더 밖은 볼 수 없습니다.")
    folder = rule["folder"]
    remote = folder_watch.is_remote(folder)
    target = (folder_watch._join_remote(folder, sub) if remote else os.path.join(folder, sub)) if sub else folder
    exts = plex_to_tg.rule_exts(rule)
    try:
        dirs = await folder_watch.list_dirs(target)
        if remote:
            rows = await folder_watch._lsjson(target, recursive=False)
            files = [{"name": str(r.get("Name") or r.get("Path") or ""), "size": int(r.get("Size") or 0),
                      "mtime": folder_watch._parse_time(r.get("ModTime"))} for r in rows]
        else:
            def scan():
                out = []
                with os.scandir(target) as it:
                    for e in it:
                        if e.is_file():
                            st = e.stat()
                            out.append({"name": e.name, "size": st.st_size, "mtime": int(st.st_mtime)})
                return out
            files = await asyncio.to_thread(scan)
    except OSError as e:
        raise ApiError(400, f"폴더를 열 수 없습니다: {e.strerror or e}")
    except folder_watch.FolderError as e:
        raise ApiError(400, str(e))
    st = plex_to_tg.load_state()["rules"].get(rule_id) or {}
    done = set(st.get("done") or [])
    queued = {j["key"] for j in RUNNER.mirror.queue if j["rule"] == rule_id}
    out = []
    for f in sorted(files, key=lambda x: x["name"].casefold()):
        if f["name"].startswith(".") or os.path.splitext(f["name"])[1].lower() not in exts:
            continue
        key = f"{sub}/{f['name']}" if sub else f["name"]
        out.append({**f, "key": key, "sent": key in done, "queued": key in queued})
    return {"success": True, "rule": rule_id, "folder": folder, "sub": sub, "dirs": dirs, "files": out[:2000],
            "music": rule.get("media") == "music"}


SEND_MAX = 1000   # [파일 골라 보내기] 한 번에 넣을 수 있는 파일 수 (폴더를 고르면 그 안의 파일 모두를 센다)


async def _dir_keys(rule_id, dirs, again=False):
    """[파일 골라 보내기] 고른 폴더들 -> 그 안(하위 폴더까지)의 올릴 파일 key들 (이름순).
    again이 아니면 이 규칙으로 이미 올린 파일은 뺀다"""
    rule = next((r for r in plex_to_tg.load_settings()["rules"] if r["id"] == rule_id), None)
    if not rule or rule["kind"] != "folder" or rule.get("media") in ("youtube", "tv"):
        raise ApiError(400, "폴더(rclone 드라이브) 규칙을 골라 주세요.")
    if rule.get("shyni"):   # (폴더가 "/"라 서버 전체가 보이게 된다)
        raise ApiError(400, "샤이니 규칙은 파일을 골라 보낼 수 없습니다.")
    folder, exts = rule["folder"], plex_to_tg.rule_exts(rule)
    done = set() if again else set((plex_to_tg.load_state()["rules"].get(rule_id) or {}).get("done") or [])
    out = []
    for raw in dirs:
        sub = plex_to_tg.clean_key(str(raw or ""))
        if not sub:
            raise ApiError(400, "규칙 폴더 밖은 고를 수 없습니다.")
        target = folder_watch._join_remote(folder, sub) if folder_watch.is_remote(folder) else os.path.join(folder, sub)
        try:
            found = await folder_watch.scan(target, exts)
        except OSError as e:
            raise ApiError(400, f"폴더를 열 수 없습니다 ({sub}): {e.strerror or e}")
        except folder_watch.FolderError as e:
            raise ApiError(400, f"{sub}: {e}")
        keys = sorted((f"{sub}/{f['key']}" for f in found), key=str.casefold)
        out += [k for k in keys if k not in done]
        if len(out) > SEND_MAX:
            raise ApiError(400, f"고른 폴더의 파일이 너무 많습니다 ({SEND_MAX}개까지) - 폴더를 나눠서 보내 주세요.")
    return out


def api_post(path, body):
    if not RUNNER.loop:
        raise ApiError(503, "자동 올리기가 꺼져 있습니다 (aiohttp·telethon 설치 후 다시 시작).")
    m = RUNNER.mirror
    if path == "/api/tgup/settings":
        try:
            clean = plex_to_tg.clean_settings(body)
        except ValueError as e:
            raise ApiError(400, str(e))
        compat.update(lambda data: data.__setitem__("plex_to_tg", clean))
        if "hardsub_llm_key" in body:   # 하드섭 판단 LLM 키 (비우면 그대로, "-"면 지움) - 화면에 다시 보내지 않는다
            k = str(body.get("hardsub_llm_key") or "").strip()
            if k == "-":
                hardsub_llm.save_key("")
            elif k:
                hardsub_llm.save_key(k)
        RUNNER.run(m.wake)
        return _state()
    if path == "/api/tgup/notify":   # 디스코드 알림: {action: save|test, webhook, bot_token, channel_id, ok, fail, skip}
        data = compat.load()
        try:
            new = notify.clean(body, data.get("notify"))
        except ValueError as e:
            raise ApiError(400, str(e))
        if body.get("action") == "test":
            s = notify.settings({"notify": new})   # 화면에 넣은 값으로 (저장 전에도 시험할 수 있게)
            ok, msg = RUNNER.call(notify.send(RUNNER.http, s, {
                "title": "텔레그램 자동 올리기 · 알림 시험", "description": "이 채널로 자동 올리기 알림(올림·실패·건너뜀)이 옵니다.",
                "color": notify.COLOR["ok"], "footer": {"text": "tgup"}}), 30)
            if not ok:
                raise ApiError(400, f"디스코드로 보내지 못했습니다: {msg}")
            return {"success": True}
        compat.update(lambda d: d.__setitem__("notify", new))
        return {"success": True, "notify": notify.public(notify.settings())}
    if path == "/api/tgup/check":
        RUNNER.run(m.wake)
        return {"success": True}
    if path == "/api/tgup/test":
        try:
            return {"success": True, "title": RUNNER.call(m.test_latest(str(body.get("rule") or "")))}
        except Exception as e:  # noqa: BLE001
            raise ApiError(400, str(e))
    if path == "/api/tgup/send":   # 파일 골라 보내기 {rule, keys, dirs(폴더 - 그 안의 파일 모두), again}
        keys = body.get("keys") if isinstance(body.get("keys"), list) else []
        dirs = body.get("dirs") if isinstance(body.get("dirs"), list) else []
        if dirs:
            keys = list(dict.fromkeys([*map(str, keys), *RUNNER.call(_dir_keys(str(body.get("rule") or ""), dirs, bool(body.get("again"))), 900)]))
            if not keys:
                raise ApiError(400, "고른 폴더에 올릴 파일이 없습니다 (이미 올린 파일은 뺐습니다 - 다시 올리려면 [이미 올린 파일도 다시 올리기]).")
        if not keys:
            raise ApiError(400, "보낼 파일을 골라 주세요.")
        if len(keys) > SEND_MAX:
            raise ApiError(400, f"한 번에 {SEND_MAX}개까지 보낼 수 있습니다.")
        try:
            n = RUNNER.run(m.send_files, str(body.get("rule") or ""), [str(k) for k in keys], bool(body.get("again")))
        except ValueError as e:
            raise ApiError(400, str(e))
        return {"success": True, "count": n}
    if path == "/api/tgup/llm_test":   # 하드섭 판단 LLM 설정 확인 {url, model, key?} - 화면의 (저장 전) 값으로 한 번 물어봄
        conf = hardsub_llm.settings({**(body or {}), "enabled": True})
        key = str(body.get("key") or "").strip()
        return {"success": True, **RUNNER.call(hardsub_llm.check(RUNNER.http, conf, None if key in ("", "-") else key), 90)}
    if path == "/api/tgup/youtube_cookies":   # 유튜브 쿠키 {text: cookies.txt 내용} 저장 / {delete: true} 지우기 - 내용은 돌려주지 않음
        if body.get("delete"):
            youtube.delete_cookies()
            return {"success": True, "cookies": youtube.cookies_status()}
        try:
            n = youtube.save_cookies(body.get("text") or "")
        except ValueError as e:
            raise ApiError(400, str(e))
        return {"success": True, "rows": n, "cookies": youtube.cookies_status()}
    if path == "/api/tgup/youtube":   # 유튜브 보내기 {rule, urls(글 또는 목록), again}
        try:
            n, dup = RUNNER.call(m.add_youtube(str(body.get("rule") or ""), body.get("urls") or "", bool(body.get("again"))), 180)
        except (ValueError, RuntimeError) as e:
            raise ApiError(400, str(e))
        return {"success": True, "count": n, "already": dup}
    if path == "/api/tgup/pages":   # 페이지에서 X 영상 찾기 {action: grab|delete|mark, url, urls}
        act, url = str(body.get("action") or "grab"), str(body.get("url") or "").strip()
        if act == "delete":
            pagegrab.delete(url)
            return {"success": True, "pages": pagegrab.load()}
        if act == "mark":
            pagegrab.mark_sent(url, [str(u) for u in body.get("urls") or []])
            return {"success": True, "pages": pagegrab.load()}
        try:
            page = pagegrab.grab(url)
        except pagegrab.GrabError as e:
            raise ApiError(400, str(e))
        return {"success": True, "page": page, "pages": pagegrab.load()}
    if path == "/api/tgup/watches":   # 페이지 감시 {action: save|delete|run, watch: {...} | id}
        act = str(body.get("action") or "save")
        try:
            if act == "delete":
                pagegrab.delete_watch(str(body.get("id") or ""))
            elif act == "run":
                w = RUNNER.call(pagegrab.check_watch(m, str(body.get("id") or "")), 120)
                return {"success": True, "watch": w, "watches": [pagegrab.public(x) for x in pagegrab.watches()]}
            else:
                data = body.get("watch") or {}
                rule = next((r for r in plex_to_tg.load_settings()["rules"] if r["id"] == str(data.get("rule") or "")), None)
                if not rule or rule.get("media") != "youtube":
                    raise pagegrab.GrabError("유튜브·X 규칙을 골라 주세요.")
                pagegrab.save_watch(data)
        except pagegrab.GrabError as e:
            raise ApiError(400, str(e))
        return {"success": True, "watches": [pagegrab.public(x) for x in pagegrab.watches()]}
    if path == "/api/tgup/requeue":   # 취소·건너뛴 항목 다시 올리기 {days: 7 | 30 | 0(전체)} - 이미 올린 같은 파일·회차는 빼고
        try:
            days = int(body.get("days") or 0)
        except (TypeError, ValueError):
            days = 0
        if days not in (0, 7, 30):
            raise ApiError(400, "기간은 7, 30, 0(전체) 중 하나입니다.")
        return {"success": True, **RUNNER.run(m.requeue_skipped, days or None, str(body.get("rule") or "") or None)}
    if path == "/api/tgup/item":
        rule, key, action = str(body.get("rule") or ""), str(body.get("key") or ""), body.get("action")
        fns = {"upload": m.force_item, "drop": m.drop_item, "cancel": m.cancel_item, "noencode": m.no_encode_item}
        try:
            if action == "cancel_all":
                return {"success": True, "count": RUNNER.run(m.cancel_all, rule or None)}
            if action == "move":
                return {"success": True, "title": RUNNER.run(m.move_item, rule, key, str(body.get("where") or ""))}
            if action == "assign":
                acc = str(body.get("account") or "")
                if acc and acc not in {a["id"] for a in tgaccount.accounts()}:
                    raise ApiError(400, "없는 텔레그램 계정입니다.")
                return {"success": True, "title": RUNNER.run(m.assign_item, rule, key, acc)}
            if action not in fns:
                raise ApiError(400, "action은 upload, drop, cancel, noencode, cancel_all, move, assign 중 하나입니다.")
            return {"success": True, "title": RUNNER.run(fns[action], rule, key)}
        except ValueError as e:
            raise ApiError(400, str(e))
    if path == "/api/tgup/epg/settings":
        try:
            clean = epgmaker.clean_settings(body or {})
        except ValueError as e:
            raise ApiError(400, str(e))
        compat.update(lambda data: data.__setitem__("epg_maker", clean))
        return _epg_state()
    if path == "/api/tgup/epg/run":
        RUNNER.call(_epg_maker_start(), 120)
        return _epg_state()
    if path.startswith("/api/tgup/tv/"):
        return _tv_post(path, body or {})
    if path == "/api/tgup/account":
        return _account(body)
    if path == "/api/tgup/copy":
        return _copy(body)
    raise ApiError(404, "없는 주소입니다.")


def _copy(body):
    """다른 채널 영상 복사 {action: preview|start|cancel|retry|remove}"""
    c, action = RUNNER.copier, body.get("action")
    try:
        if action == "preview":
            return {"success": True, "source": RUNNER.call(c.preview(str(body.get("account") or tgaccount.ACCOUNT_ID), body.get("src")), 60)}
        if action == "files":
            return {"success": True, **RUNNER.call(c.files(str(body.get("account") or tgaccount.ACCOUNT_ID), body.get("src"),
                                                           body.get("kind") or "video", body.get("offset_id") or 0), 120)}
        if action == "start":
            return {"success": True, "job": chcopy.public(RUNNER.run(c.add, body))}
        fns = {"cancel": c.cancel, "retry": c.retry, "remove": c.remove}
        if action not in fns:
            raise ApiError(400, "action은 preview, files, start, cancel, retry, remove 중 하나입니다.")
        RUNNER.run(fns[action], str(body.get("id") or ""))
        return {"success": True, "jobs": RUNNER.run(c.status)}
    except tgaccount.TgError as e:
        raise ApiError(400, str(e))
    except ValueError as e:
        raise ApiError(400, str(e))


def _set_field(items, acc_id, key, value):
    for a in items:
        if a["id"] == acc_id:
            a[key] = value


def _account(body):
    action = body.get("action")
    acc_id = str(body.get("account") or tgaccount.ACCOUNT_ID)
    if action == "add":   # 계정 더하기 (로그인은 그 계정 카드에서)
        new = {"id": "", "name": str(body.get("name") or "").strip()[:40], "phone": ""}

        def _add(items):
            if len(items) >= tgaccount.MAX_ACCOUNTS:
                raise ApiError(400, f"텔레그램 계정은 {tgaccount.MAX_ACCOUNTS}개까지 넣을 수 있습니다.")
            new["id"] = tgaccount.new_account_id()
            items.append(new)
        tgaccount.edit_accounts(_add)
        return {"success": True, "id": new["id"]}
    if acc_id not in {a["id"] for a in tgaccount.accounts()}:
        raise ApiError(404, "없는 텔레그램 계정입니다.")
    if action == "rename":
        name = str(body.get("name") or "").strip()[:40]
        tgaccount.edit_accounts(lambda items: _set_field(items, acc_id, "name", name))
        return {"success": True}
    if action == "proxy":   # 계정별 프록시 (같은 채널로 두 계정이 같이 올릴 때 두 번째는 다른 경로로) - 비우면 직접
        try:
            proxy = tgaccount.clean_proxy(body.get("proxy"))
        except ValueError as e:
            raise ApiError(400, str(e))
        if proxy:
            try:
                tgaccount.client_proxy_args(proxy)
            except tgaccount.TgError as e:
                raise ApiError(400, str(e))
        tgaccount.edit_accounts(lambda items: _set_field(items, acc_id, "proxy", proxy))
        if acc_id in RUNNER.accounts:   # 다음 연결부터 새 경로로
            RUNNER.call(RUNNER.accounts[acc_id].close(), 15)
        _ACC_FAIL.pop(acc_id, None)
        return {"success": True, "proxy": tgaccount.proxy_public(proxy)}
    if action == "remove":   # 계정 빼기: 그 계정을 쓰는 규칙이 있으면 못 뺀다. 로그인돼 있으면 로그아웃까지
        if acc_id == tgaccount.ACCOUNT_ID:
            raise ApiError(400, "첫 계정은 뺄 수 없습니다 (로그아웃은 됩니다).")
        used = [r.get("section_title") or r.get("channel_title") or r["id"] for r in plex_to_tg.load_settings()["rules"] if r.get("tg") == acc_id]
        if not used:   # 다른 계정으로만 쓰던 규칙에서는 빼 준다
            def _drop_alt(data):
                for r in (data.get("plex_to_tg") or {}).get("rules") or []:
                    if acc_id in (r.get("tg_alt") or []):
                        r["tg_alt"] = [a for a in r["tg_alt"] if a != acc_id]
            compat.update(_drop_alt)
        if used:
            raise ApiError(400, f"이 계정으로 올리는 규칙이 있습니다 ({', '.join(used[:3])}) - 규칙의 계정을 먼저 바꿔 주세요.")
        try:
            RUNNER.call(RUNNER.get_account(acc_id).logout(), 30)
        except Exception as e:  # noqa: BLE001 - 텔레그램에 못 닿아도 목록에서는 뺀다 (세션 파일은 logout이 지움)
            log.info("텔레그램 계정 %s 로그아웃 실패 (목록에서는 뺌): %s", acc_id, e)
        RUNNER.accounts.pop(acc_id, None)
        _ACC_FAIL.pop(acc_id, None)
        tgaccount.edit_accounts(lambda items: [a for a in items if a["id"] != acc_id])
        return {"success": True}
    acc = RUNNER.get_account(acc_id)
    try:
        if action == "save_api":
            api_id, api_hash = str(body.get("api_id") or "").strip(), str(body.get("api_hash") or "").strip()
            if not api_id.isdigit():
                raise ApiError(400, "API ID는 숫자입니다 (my.telegram.org > API development tools).")
            def _save_api(data):
                tg = data.setdefault("telegram", {})
                tg["api_id"] = api_id
                if api_hash:   # 비워 두면 저장된 값 그대로
                    tg["api_hash"] = api_hash
                if not tg.get("api_hash"):
                    raise ApiError(400, "API Hash를 넣어 주세요.")   # 저장하지 않는다
            compat.update(_save_api)
            _ACC_FAIL.clear()
            for a in list(RUNNER.accounts.values()):   # 모든 계정이 새 API 값으로 다시 연결
                RUNNER.call(a.close(), 15)
            return {"success": True, "account": RUNNER.call(_account_status(acc_id), 30)}
        if action == "send_code":
            return {"success": True, **RUNNER.call(acc.send_code(str(body.get("phone") or "")), 60)}
        if action == "sign_in":
            _ACC_FAIL.pop(acc_id, None)
            return {"success": True, **RUNNER.call(acc.sign_in(str(body.get("code") or ""), str(body.get("password") or "")), 60)}
        if action == "logout":
            RUNNER.call(acc.logout(), 30)
            _ACC_FAIL.pop(acc_id, None)
            return {"success": True, "account": RUNNER.call(_account_status(acc_id), 30)}
    except tgaccount.TgError as e:
        raise ApiError(400, str(e))
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001 - 텔레그램 쪽 오류 (번호 형식, 너무 잦은 요청 등)
        raise ApiError(400, f"텔레그램: {e}")
    raise ApiError(400, "action은 save_api, send_code, sign_in, logout, add, remove, rename 중 하나입니다.")


# ---------------------------------------------------------------------------
# TV 녹화 (tgup/tvrec.py)
# ---------------------------------------------------------------------------
def _tv_rules_public():
    return [{"id": r["id"], "name": r.get("channel_title") or r["channel"] or r["id"], "enabled": r.get("enabled", True)}
            for r in tvrec.tv_rules()]


def _tv_state():
    tv = RUNNER.tv
    g = RUNNER.tv_guide
    return {"success": True, "settings": tvrec.load_settings(), "recs": RUNNER.run(tv.listing),
            "series": RUNNER.run(lambda: (tv.ensure(), list(tv.series))[1]), "rules": _tv_rules_public(),
            "ffmpeg": compat.available(), "errors": g.errors, "epg_errors": g.epg_errors}


async def _tv_guide(refresh=False):
    g = RUNNER.tv_guide
    chans = await g.load_channels(refresh)
    await g.load_epg(refresh)
    now = time.time()
    out = []
    for c in chans:
        progs = [p for p in g.programmes(c) if (p[1] or p[0] + 3600) > now][:60]
        out.append({**tvrec.public_channel(c), "programmes": [
            {"start": p[0], "end": p[1] or p[0] + 3600, "title": p[2], "desc": p[3] if len(p) > 3 else ""} for p in progs]})
    return {"success": True, "channels": out, "errors": g.errors, "epg_errors": g.epg_errors}


async def _tv_rec(body):
    g, tv = RUNNER.tv_guide, RUNNER.tv
    await g.load_channels()
    ch = g.find(str(body.get("ch_id") or ""))
    if not ch:
        raise ValueError("채널을 찾지 못했습니다 (채널 목록을 새로 불러 주세요).")
    rule = body.get("rule")
    rule = None if rule is None else str(rule)
    if rule and rule not in {r["id"] for r in tvrec.tv_rules()}:
        raise ValueError("TV 녹화 규칙을 다시 골라 주세요.")
    now = int(time.time())
    if body.get("now"):   # 지금 녹화: 지금 프로그램 끝까지 (편성표가 없으면 설정의 [지금 녹화 시간])
        await g.load_epg()
        cur = next((p for p in g.programmes(ch) if p[0] <= now < (p[1] or p[0] + 3600)), None)
        mins = tvrec.load_settings()["now_min"]
        end = int(body.get("end") or 0) or ((cur[1] or cur[0] + 3600) if cur else now + mins * 60)
        end = max(end, now + 60)
        title = str(body.get("title") or (cur[2] if cur else ch.get("name", "")))
        desc = cur[3] if cur and len(cur) > 3 else ""
        return tv.add(ch, title, now, min(end, now + tvrec.MAX_HOURS * 3600), desc, rule=rule, now=True)
    try:
        start, end = int(body.get("start")), int(body.get("end"))
    except (TypeError, ValueError):
        raise ValueError("시작·끝 시각이 필요합니다.")
    return tv.add(ch, body.get("title") or "", start, end, body.get("desc") or "", rule=rule)


async def _tv_series(body):
    g, tv = RUNNER.tv_guide, RUNNER.tv
    await g.load_channels()
    ch = g.find(str(body.get("ch_id") or ""))
    if not ch:
        raise ValueError("채널을 찾지 못했습니다 (채널 목록을 새로 불러 주세요).")
    rule = body.get("rule")
    rule = None if rule is None else str(rule)
    if rule and rule not in {r["id"] for r in tvrec.tv_rules()}:
        raise ValueError("TV 녹화 규칙을 다시 골라 주세요.")
    s = tv.add_series(ch, body.get("keyword"), rule)
    await tv.scan_series()
    return s


def _tv_post(path, body):
    tv = RUNNER.tv
    try:
        if path == "/api/tgup/tv/settings":
            clean = tvrec.clean_settings(body, {r["id"] for r in tvrec.tv_rules()})
            compat.update(lambda data: data.__setitem__("tv", clean))
            return _tv_state()
        if path == "/api/tgup/tv/rec":
            rec = RUNNER.call(_tv_rec(body), 120)
            RUNNER.call(tv.tick(), 60)   # 지금 녹화면 바로 시작
            return {"success": True, "rec": tv.public(rec)}
        if path == "/api/tgup/tv/action":
            rid, act = str(body.get("id") or ""), str(body.get("action") or "")
            if act == "stop":
                RUNNER.call(tv.stop(rid), 120)
            elif act == "delete":
                RUNNER.call(tv.remove(rid), 60)
            elif act == "upload":
                RUNNER.call(tv.upload(rid, str(body.get("rule") or "")), 120)
            elif act == "rule":
                rule = str(body.get("rule") or "")
                if rule and rule not in {r["id"] for r in tvrec.tv_rules()}:
                    raise ValueError("TV 녹화 규칙을 다시 골라 주세요.")
                RUNNER.run(tv.set_rule, rid, rule)
            else:
                raise ValueError("action은 stop, delete, upload, rule 중 하나입니다.")
            return _tv_state()
        if path == "/api/tgup/tv/series":
            if body.get("delete"):
                RUNNER.run(tv.remove_series, str(body.get("id") or ""))
                return _tv_state()
            added = RUNNER.call(_tv_series(body), 300)   # (회차 표시를 뺀 제목으로 저장됨 - 화면에 보여 줌)
            return {**_tv_state(), "added": added}
    except ValueError as e:
        raise ApiError(400, str(e))
    raise ApiError(404, "없는 주소입니다.")


# ---------------------------------------------------------------------------
# 내장 EPG (tgup/epgmaker.py) - epg2xml로 TV 녹화 채널의 편성표를 이 서버가 직접 만든다 (YMPlayer와 같음)
# ---------------------------------------------------------------------------
async def _epg_wanted():
    """TV 녹화 채널 [{name, tvg_id}] (만들 채널 "TV 녹화 채널 이름에 맞는 채널만"일 때)"""
    try:
        chans = await RUNNER.tv_guide.load_channels()
    except Exception as e:  # noqa: BLE001
        log.info("[내장 EPG] TV 녹화 채널 목록 실패: %s", e)
        return []
    return [{"name": c.get("name", ""), "tvg_id": c.get("tvg_id", "")} for c in chans]


async def _epg_maker_start():
    return RUNNER.epg_maker.start(epgmaker.load_settings(), await _epg_wanted())


async def _epg_maker_loop():
    """1분마다: 켜 있고 만들 때가 됐으면 만든다 (crontab으로 정한 때, 만든 것이 없으면 바로)"""
    await asyncio.sleep(30)
    while True:
        try:
            if RUNNER.epg_maker.due(epgmaker.load_settings()):
                await asyncio.shield(await _epg_maker_start())
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("[내장 EPG] %s", e)
        await asyncio.sleep(60)


def _epg_state():
    settings = epgmaker.load_settings()
    mk = RUNNER.epg_maker
    running = RUNNER.run(mk.running)
    return {"success": True, "settings": settings, "status": epgmaker.load_status(),
            "next_runs": epgmaker.next_runs(settings["cron"]) if settings["enabled"] else [],
            "running": running, "log": mk.log_tail[-15:] if running else [],
            "providers": list(epgmaker.PROVIDERS), "has_xml": bool(epgmaker.xml_mtime()),
            "builtin_on": tvrec.load_settings()["epg_builtin"]}
