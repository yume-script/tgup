# -*- coding: utf-8 -*-
"""TV 녹화 - IPTV(M3U) 채널을 편성표(XMLTV)를 보며 녹화하고, 다 녹화하면 "TV 녹화" 규칙으로 텔레그램 채널에 올린다.

YMPlayer의 라이브 TV 녹화(dvr.py)를 tgup에 맞게 옮긴 것이다 (M3U·편성표 읽기는 YMPlayer의 iptv.py를 그대로 - tgup/iptv.py).
- 채널: 설정의 M3U 주소(여러 줄) + 붙여 넣은 M3U. http(s) 방송(HLS·TS…)과 멀티캐스트(udp:// · rtp://)를 ffmpeg가 바로 받는다
  (멀티캐스트는 받을 네트워크 카드 IP를 정할 수 있음 - localaddr).
- 편성표: XMLTV 주소(여러 줄, .xml.gz도) + (켜면) 내장 EPG(epgmaker.py - epg2xml로 이 서버가 만든 것). 채널은 tvg-id -> 표시 이름 -> 채널 이름으로 짝짓는다 (YMPlayer와 같음).
- 녹화: 예약(편성의 프로그램, 앞뒤 여유) / 지금 녹화(지금 프로그램 끝까지) / 매회 녹화(채널 + 제목 글자 - 편성표에 보이면 예약).
  ffmpeg가 원본 그대로(-c copy) MPEG-TS로 받는다. 끊기면 녹화 시간 안에서 10초 뒤 다시 붙어 다음 조각에 이어 쓰고(예비 주소가 있으면 번갈아),
  끝나면 조각을 이어 붙여 .ts 파일 하나로 만든다. 서버를 다시 켜도 남은 시간만큼 이어서 녹화한다.
- 올리기: 녹화마다(없으면 설정의 기본값) "TV 녹화" 규칙을 고르면, 다 녹화한 파일을 그 규칙 폴더로 옮기고 진행 목록에 넣는다 -
  규칙의 채널·계정·화질(H.264/AAC mp4로 인코딩)·캡션({name} 제목 · {channel} 채널 · {date} 방송 날 · {time} 시각 · {summary} 설명)대로 올린다.
  다 올리면 녹화 파일은 지운다 (설정에서 남기기). 규칙을 고르지 않은 녹화는 tv/recordings/에 남는다.
"""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import signal
import time
from collections import deque
from urllib.parse import urlsplit

from . import compat, epgmaker, iptv

log = logging.getLogger("tgup.tv")

TICK_SEC = 5
RETRY_SEC = 10
RULE_SCAN_SEC = 600
RULE_AHEAD_SEC = 36 * 3600
MAX_HOURS = 12
CHANNEL_TTL = 600
EPG_TTL = 1800
EPG_PAST_SEC = 3 * 3600
EPG_FUTURE_SEC = 36 * 3600
FETCH_MAX = 64 * 1024 * 1024
FILE_MAX = 1024 * 1024 * 1024   # 이 서버의 파일 (내장 EPG의 "모든 채널" 편성표는 클 수 있음)
M3U_TEXT_MAX = 512 * 1024
_ID_RE = re.compile(r"^[a-z0-9]{8,16}$")
_MCAST_RE = re.compile(r"^(udp|rtp)://@?([0-9.]+):(\d{1,5})", re.I)
DEFAULTS = {"m3u": "", "m3u_text": "", "epg": "", "iface": "", "rule": "", "pad_before": 1, "pad_after": 3,
            "now_min": 60, "keep_after_upload": False, "epg_builtin": False}


def root():
    return os.path.join(compat.DATA_DIR, "tv")


def rule_folder(rule_id):
    """TV 녹화 규칙의 폴더 (다 녹화한 파일이 올리기를 기다리는 곳)"""
    return os.path.join(root(), "rules", re.sub(r"[^A-Za-z0-9_-]", "_", str(rule_id))[:16])


def keep_folder():
    """올릴 규칙을 고르지 않은 녹화가 남는 곳"""
    return os.path.join(root(), "recordings")


def work_folder(rid):
    return os.path.join(root(), "work", rid)


def _store_path():
    return os.path.join(root(), "recs.json")


# ---------------------------------------------------------------------------
# 설정 (settings.json의 "tv")
# ---------------------------------------------------------------------------
def _lines(v, limit=20):
    out = []
    for ln in str(v or "").replace("\r", "").split("\n"):
        ln = ln.strip()
        if ln and not ln.startswith("#") and ln not in out:
            out.append(ln)
    return out[:limit]


def clean_settings(raw, rule_ids=None):
    """틀리면 ValueError"""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    for key in ("m3u", "epg"):
        urls = _lines(raw.get(key))
        for u in urls:
            if not re.match(r"^https?://", u, re.I) and not os.path.isabs(u):
                raise ValueError(f"주소는 http(s)://… 또는 이 서버의 절대 경로로 넣어 주세요: {u[:80]}")
        out[key] = "\n".join(urls)
    text = str(raw.get("m3u_text") or "")
    if len(text.encode("utf-8")) > M3U_TEXT_MAX:
        raise ValueError("붙여 넣은 M3U가 너무 깁니다 (512KB까지).")
    out["m3u_text"] = text.strip()
    iface = str(raw.get("iface") or "").strip()
    if iface and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", iface):
        raise ValueError("받을 네트워크 카드 IP는 192.168.0.20 같은 IPv4 주소로 넣어 주세요 (비우면 기본 경로).")
    out["iface"] = iface
    try:
        out["pad_before"] = max(0, min(30, int(raw.get("pad_before", DEFAULTS["pad_before"]))))
        out["pad_after"] = max(0, min(120, int(raw.get("pad_after", DEFAULTS["pad_after"]))))
        out["now_min"] = max(5, min(MAX_HOURS * 60, int(raw.get("now_min", DEFAULTS["now_min"]))))
    except (TypeError, ValueError):
        raise ValueError("녹화 설정의 숫자 칸을 확인해 주세요.")
    rule = str(raw.get("rule") or "")
    if rule and rule_ids is not None and rule not in rule_ids:
        raise ValueError("기본으로 올릴 규칙을 다시 골라 주세요 (TV 녹화 규칙이 아닙니다).")
    out["rule"] = rule
    out["keep_after_upload"] = bool(raw.get("keep_after_upload"))
    out["epg_builtin"] = bool(raw.get("epg_builtin"))   # 내장 EPG(epgmaker.py - epg2xml)가 만든 편성표를 합치기
    return out


def load_settings():
    try:
        return clean_settings(compat.load().get("tv") or {})
    except ValueError:
        return dict(DEFAULTS)


def tv_rules():
    """TV 녹화 규칙들 (규칙 탭에서 종류를 "TV 녹화"로 고른 것)"""
    from . import plex_to_tg
    return [r for r in plex_to_tg.load_settings()["rules"] if r.get("media") == "tv"]


# ---------------------------------------------------------------------------
# 채널·편성표
# ---------------------------------------------------------------------------
async def _fetch(http, url, timeout=60):
    if not re.match(r"^https?://", url, re.I):
        def read():
            with open(url, "rb") as f:
                return f.read(FILE_MAX)
        return await asyncio.to_thread(read)
    from aiohttp import ClientTimeout
    async with http.get(url, headers={"User-Agent": "Mozilla/5.0 tgup"}, timeout=ClientTimeout(total=timeout)) as r:
        if r.status >= 400:
            raise RuntimeError(f"HTTP {r.status}")
        ctype = r.headers.get("Content-Type", "").lower()
        if ctype.startswith(("video/", "audio/")) and "mpegurl" not in ctype:
            raise _Direct(ctype)
        return await r.content.read(FETCH_MAX)


class _Direct(Exception):
    """M3U 칸의 주소가 목록이 아니라 방송 그 자체"""


def short(url):
    p = urlsplit(url)
    return p.hostname or os.path.basename(url) or url[:40]


def mcast_input(url, iface=""):
    """udp://@239.1.1.1:1234 -> ffmpeg가 받을 주소 (localaddr·큰 버퍼·넘쳐도 계속). 멀티캐스트가 아니면 None"""
    m = _MCAST_RE.match(str(url or "").strip())
    if not m:
        return None
    proto, ip, port = m.group(1).lower(), m.group(2), m.group(3)
    q = ["fifo_size=1000000", "overrun_nonfatal=1", "timeout=15000000"] if proto == "udp" else ["timeout=15000000"]
    if iface:
        q.insert(0, f"localaddr={iface}")
    return f"{proto}://{ip}:{port}?{'&'.join(q)}" if proto == "rtp" else f"udp://@{ip}:{port}?{'&'.join(q)}"


class Guide:
    """채널 목록·편성표 (받아 둔 것 - CHANNEL_TTL·EPG_TTL마다 새로)"""

    def __init__(self, http):
        self.http = http
        self.channels = []
        self.epg = {"names": {}, "icons": {}, "programmes": {}}
        self.ch_at = self.epg_at = 0
        self.ch_key = self.epg_key = None
        self.errors = []
        self.epg_errors = []
        self._lock = asyncio.Lock()

    async def load_channels(self, force=False):
        s = load_settings()
        key = (s["m3u"], s["m3u_text"])
        if not force and key == self.ch_key and time.time() - self.ch_at < CHANNEL_TTL:
            return self.channels
        async with self._lock:
            lists, errors = [], []
            for url in _lines(s["m3u"]):
                name, real = iptv.split_entry(url)
                if iptv.is_direct_url(real) or mcast_input(real):
                    lists.append([iptv.direct_channel(real, name, "TV", "tv")])
                    continue
                try:
                    data = await _fetch(self.http(), real)
                except _Direct as e:
                    lists.append([iptv.direct_channel(real, name, "TV", "tv", ctype=str(e))])
                    continue
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{short(real)}: {e or type(e).__name__}")
                    continue
                text = iptv.decode_text(data)
                chans = ([iptv.direct_channel(real, name, "TV", "tv")] if iptv.is_hls_stream(text)
                         else iptv.parse_m3u(text, "TV", "tv"))
                if iptv.is_iptv_org(real):
                    iptv.tidy_iptv_org(chans)
                if not chans:
                    errors.append(f"{short(real)}: 채널 0개")
                lists.append(chans)
            if s["m3u_text"]:
                lists.append(iptv.parse_m3u(s["m3u_text"], "TV", "tv"))
            self.channels = iptv.merge_channels(lists) if lists else []
            self.errors = errors
            self.ch_key, self.ch_at = key, time.time()
        return self.channels

    async def load_epg(self, force=False):
        s = load_settings()
        builtin = s["epg_builtin"] and epgmaker.xml_mtime()
        key = (s["epg"], epgmaker.xml_mtime() if builtin else 0)   # (내장 EPG를 새로 만들면 키가 바뀌어 새로 읽음)
        if not force and key == self.epg_key and time.time() - self.epg_at < EPG_TTL:
            return self.epg
        now = int(time.time())
        parsed, errors = [], []
        urls = _lines(s["epg"]) + ([epgmaker.xml_path()] if builtin else [])
        for url in urls:
            try:
                data = await _fetch(self.http(), url, 120)
                parsed.append(await asyncio.to_thread(iptv.parse_xmltv, data, now - EPG_PAST_SEC, now + EPG_FUTURE_SEC))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{'내장 EPG' if url == epgmaker.xml_path() else short(url)}: {e or type(e).__name__}")
        self.epg = iptv.merge_epg(parsed) if parsed else {"names": {}, "icons": {}, "programmes": {}}
        self.epg_errors = errors
        self.epg_key, self.epg_at = key, time.time()
        return self.epg

    def programmes(self, ch):
        """화면의 programmesFor와 같은 규칙: tvg-id -> 표시 이름 -> 채널 이름"""
        P = self.epg.get("programmes") or {}
        tvg = ch.get("tvg_id") or ""
        if tvg and tvg in P:
            return P[tvg]
        mapped = (self.epg.get("names") or {}).get(iptv.normalize_name(ch.get("name")))
        if mapped and mapped in P:
            return P[mapped]
        return P.get(ch.get("name") or "") or []

    def find(self, ch_id, name=""):
        for c in self.channels:
            if str(c.get("id")) == str(ch_id):
                return c
        want = iptv.normalize_name(name)
        return next((c for c in self.channels if want and iptv.normalize_name(c.get("name")) == want), None)


# 매회 녹화: 회차 표시는 빼고 견준다 - "로멜리아 전기 (자막) (9회)"로 넣어도 "로멜리아 전기 (자막)"·"… (10회)"가 맞게
_NUM = r"\d+(?:\s*[-~,]\s*\d+)?"
_EP_RE = re.compile(
    r"[(\[]\s*(?:제\s*)?" + _NUM + r"\s*(?:회|화|부|편)\s*[)\]]"          # (9회) [9화] (제9회) (9-10회) (1부)
    r"|[(\[]\s*(?:ep?|episode)\.?\s*" + _NUM + r"\s*[)\]]"              # (E09) [EP.9]
    r"|(?<![\w])(?:제\s*)?" + _NUM + r"\s*(?:회|화|부|편)(?![\w])"          # 9회 · 제9화 (괄호 없이)
    r"|(?<![\w])(?:ep?|episode)\.?\s*" + _NUM + r"(?![\w])",              # E09 · EP.9
    re.I)


def series_title(title):
    """회차 표시를 뺀 제목 (보여 주기용 - 앞뒤 공백 정리). 다 빠지면 그대로"""
    t = re.sub(r"\s{2,}", " ", _EP_RE.sub(" ", str(title or ""))).strip()
    return t or str(title or "").strip()


def series_key(title):
    """매회 녹화 견주기용: 회차 표시를 빼고 공백 없이 소문자로"""
    return iptv.normalize_name(series_title(title))


def series_match(keyword, title):
    """편성표 제목에 매회 녹화 글자가 들어 있는지 (둘 다 회차 표시는 빼고)"""
    kw = series_key(keyword)
    return bool(kw) and kw in series_key(title)


def public_channel(c):
    return {"id": str(c.get("id")), "name": c.get("name", ""), "logo": c.get("logo", ""), "group": c.get("group", ""),
            "chno": c.get("chno", ""), "mcast": bool(mcast_input(c.get("url"))), "alts": len(c.get("alts") or [])}


# ---------------------------------------------------------------------------
# ffmpeg
# ---------------------------------------------------------------------------
def ffmpeg_args(src, out_path, seconds=0, iface=""):
    """src: {url, ua, referer} -> 원본 그대로 MPEG-TS로 받는 ffmpeg 명령"""
    url = str(src.get("url") or "")
    args = [compat.ffmpeg_path() or "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "warning"]
    mc = mcast_input(url, iface)
    if mc:
        args += ["-i", mc]
    else:
        if src.get("ua"):
            args += ["-user_agent", src["ua"]]
        if src.get("referer"):
            args += ["-headers", f"Referer: {src['referer']}\r\n"]
        args += ["-rw_timeout", "20000000", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5", "-i", url]
    args += ["-map", "0:v:0?", "-map", "0:a?", "-c", "copy", "-sn", "-dn", "-max_muxing_queue_size", "4096"]
    if seconds > 0:
        args += ["-t", str(int(seconds))]
    return args + ["-f", "mpegts", "-y", out_path]


def concat_parts(parts, out_path):
    """MPEG-TS 조각들을 이어 붙인다 (TS는 이어 붙여도 그대로 재생됨). 반환: 크기"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    total = 0
    with open(out_path + ".part", "wb") as out:
        for p in parts:
            try:
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, out, 4 * 1024 * 1024)
            except FileNotFoundError:
                continue
        total = out.tell()
    os.replace(out_path + ".part", out_path)
    return total


def file_name(rec):
    """올릴 파일 이름: "제목 (2026-12-09 21.00 채널).ts" """
    when = time.strftime("%Y-%m-%d %H.%M", time.localtime(rec["start"]))
    name = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", f"{rec['title']} ({when} {rec['ch_name']})")
    name = re.sub(r"\s+", " ", name).strip()[:150]
    return f"{name or rec['id']}.ts"


def meta_path(folder, key):
    return os.path.join(folder, key + ".tv.json")


def save_meta(folder, key, rec):
    with open(meta_path(folder, key), "w", encoding="utf-8") as f:
        json.dump({k: rec.get(k) for k in ("id", "title", "desc", "ch_name", "start", "end")}, f, ensure_ascii=False)


def load_meta(folder, key):
    try:
        with open(meta_path(folder, key), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def fields(meta, key):
    """캡션 칸 ({name} {title} {channel} {date} {time} {summary})"""
    start = int(meta.get("start") or 0)
    title = str(meta.get("title") or os.path.splitext(key)[0])
    desc = str(meta.get("desc") or "").strip()
    return {"name": title, "title": title, "channel": str(meta.get("ch_name") or ""),
            "date": time.strftime("%Y-%m-%d", time.localtime(start)) if start else "",
            "time": time.strftime("%H:%M", time.localtime(start)) if start else "",
            "summary": desc[:600] + ("…" if len(desc) > 600 else ""), "year": "", "show": "", "season": "", "episode": "", "code": ""}


def cleanup(folder, key):
    for p in (os.path.join(folder, key), meta_path(folder, key)):
        try:
            os.remove(p)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 녹화
# ---------------------------------------------------------------------------
PUBLIC_KEYS = ("id", "ch_id", "ch_name", "logo", "title", "desc", "start", "end", "status", "error", "created", "size",
               "rule", "series", "now", "file", "started", "finished", "queued")


class Job:
    def __init__(self, proc):
        self.proc = proc
        self.log = deque(maxlen=20)
        self.reader = asyncio.ensure_future(self._read())

    async def _read(self):
        try:
            while True:
                line = await self.proc.stderr.readline()
                if not line:
                    break
                t = line.decode("utf-8", "replace").strip()
                if t:
                    self.log.append(t)
        except Exception:  # noqa: BLE001
            pass

    def alive(self):
        return self.proc.returncode is None

    async def stop(self, wait=15):
        if self.alive():
            try:
                self.proc.send_signal(signal.SIGINT)   # ffmpeg가 파일을 마무리하고 나간다
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self.proc.wait(), wait)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        try:
            await asyncio.wait_for(self.reader, 2)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass


class Recorder:
    """guide: Guide, enqueue(rule_id, key, title) -> 진행 목록에 넣기 (plex_to_tg.Mirror.add_tv)"""

    def __init__(self, guide, enqueue=None):
        self.guide = guide
        self.enqueue = enqueue
        self.recs = []
        self.series = []
        self.jobs = {}
        self.retry_at = {}
        self.attempts = {}
        self.last_error = {}
        self.series_at = 0
        self._loaded = False

    def ensure(self):
        if self._loaded:
            return
        try:
            with open(_store_path(), encoding="utf-8") as f:
                d = json.load(f)
            self.recs = [r for r in d.get("recs", []) if isinstance(r, dict) and _ID_RE.match(str(r.get("id", "")))]
            self.series = [r for r in d.get("series", []) if isinstance(r, dict) and _ID_RE.match(str(r.get("id", "")))]
        except (OSError, ValueError):
            self.recs, self.series = [], []
        self._loaded = True

    def save(self):
        os.makedirs(root(), exist_ok=True)
        with open(_store_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"recs": self.recs[-500:], "series": self.series}, f, ensure_ascii=False, indent=1)
        os.replace(_store_path() + ".tmp", _store_path())

    def get(self, rid):
        self.ensure()
        return next((r for r in self.recs if r["id"] == rid), None)

    def parts(self, rec):
        d = work_folder(rec["id"])
        try:
            names = sorted(n for n in os.listdir(d) if re.fullmatch(r"part\d{3}\.ts", n))
        except OSError:
            return []
        return [os.path.join(d, n) for n in names]

    def public(self, rec):
        out = {k: rec.get(k) for k in PUBLIC_KEYS}
        if rec["status"] == "recording":
            out["size"] = sum(os.path.getsize(p) for p in self.parts(rec) if os.path.exists(p))
            job = self.jobs.get(rec["id"])
            out["connected"] = bool(job and job.alive())
            if not out["connected"] and self.last_error.get(rec["id"]):
                out["error"] = self.last_error[rec["id"]]
        return out

    def listing(self):
        self.ensure()
        order = {"recording": 0, "scheduled": 1}
        recs = sorted(self.recs, key=lambda r: (order.get(r["status"], 2), r["start"] if r["status"] == "scheduled" else -r["start"]))
        return [self.public(r) for r in recs]

    def window(self, rec, s):
        if rec.get("now"):
            return rec["start"], rec["end"]
        return rec["start"] - s["pad_before"] * 60, rec["end"] + s["pad_after"] * 60

    # ----- 바꾸기 -----
    def add(self, ch, title, start, end, desc="", rule=None, series="", now=False):
        self.ensure()
        start, end = int(start), int(end)
        if end <= start:
            raise ValueError("끝나는 시각이 시작보다 앞입니다.")
        if end - start > MAX_HOURS * 3600:
            raise ValueError(f"한 번에 {MAX_HOURS}시간까지 녹화할 수 있습니다.")
        if end <= time.time():
            raise ValueError("이미 끝난 프로그램입니다.")
        for r in self.recs:
            if r["ch_id"] == str(ch["id"]) and r["start"] == start and r["status"] in ("scheduled", "recording"):
                return r
        rec = {"id": secrets.token_hex(5), "ch_id": str(ch["id"]), "ch_name": ch.get("name", ""), "tvg_id": ch.get("tvg_id", ""),
               "logo": ch.get("logo", ""), "title": str(title or ch.get("name", ""))[:200], "desc": str(desc or "")[:1500],
               "start": start, "end": end, "status": "scheduled", "error": "", "created": int(time.time()), "size": 0,
               "rule": load_settings()["rule"] if rule is None else str(rule or ""), "series": series, "now": bool(now)}
        self.recs.append(rec)
        self.save()
        return rec

    def set_rule(self, rid, rule):
        rec = self.get(rid)
        if rec:
            rec["rule"] = str(rule or "")
            self.save()
        return rec

    async def remove(self, rid):
        rec = self.get(rid)
        if not rec:
            return False
        job = self.jobs.pop(rid, None)
        if job:
            await job.stop()
        self.recs = [r for r in self.recs if r["id"] != rid]
        self.save()
        await asyncio.to_thread(shutil.rmtree, work_folder(rid), True)
        if rec.get("file") and not rec.get("queued"):   # (올리려고 넘긴 파일은 진행 목록이 다룬다)
            await asyncio.to_thread(cleanup, os.path.dirname(rec["file"]), os.path.basename(rec["file"]))
        return True

    async def stop(self, rid):
        rec = self.get(rid)
        if not rec or rec["status"] != "recording":
            return rec
        rec["end"] = min(rec["end"], int(time.time()))
        rec["now"] = True
        job = self.jobs.pop(rid, None)
        if job:
            await job.stop()
        await self._finish(rec)
        return rec

    async def upload(self, rid, rule):
        """남겨 둔 녹화(규칙 없이 녹화한 것)를 TV 녹화 규칙으로 올리기"""
        rec = self.get(rid)
        if not rec or rec["status"] != "done" or not rec.get("file") or rec.get("queued"):
            raise ValueError("올릴 수 있는 녹화가 아닙니다 (다 녹화한 것 중 아직 올리지 않은 것).")
        if rule not in {r["id"] for r in tv_rules()}:
            raise ValueError("TV 녹화 규칙을 골라 주세요.")
        rec["rule"] = rule
        await self._hand_over(rec)
        self.save()
        return rec

    def add_series(self, ch, keyword, rule=None):
        self.ensure()
        keyword = series_title(str(keyword or "").strip()[:100])   # (회차 표시는 빼고 저장 - "… (9회)" -> "…")
        if not keyword:
            raise ValueError("제목(포함할 글자)을 넣어 주세요.")
        for r in self.series:
            if r["ch_id"] == str(ch["id"]) and series_key(r["keyword"]) == series_key(keyword):
                return r
        s = {"id": secrets.token_hex(5), "ch_id": str(ch["id"]), "ch_name": ch.get("name", ""), "tvg_id": ch.get("tvg_id", ""),
             "logo": ch.get("logo", ""), "keyword": keyword, "rule": load_settings()["rule"] if rule is None else str(rule or ""),
             "created": int(time.time())}
        self.series.append(s)
        self.series_at = 0
        self.save()
        return s

    def remove_series(self, sid):
        self.ensure()
        before = len(self.series)
        self.series = [s for s in self.series if s["id"] != sid]
        self.recs = [r for r in self.recs if not (r.get("series") == sid and r["status"] == "scheduled")]
        self.save()
        return len(self.series) != before

    # ----- 돌리기 -----
    async def loop(self):
        self.ensure()
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("TV 녹화: %s", e)
            await asyncio.sleep(TICK_SEC)

    async def tick(self, now=None):
        self.ensure()
        now = now or time.time()
        s = load_settings()
        for rec in list(self.recs):
            st = rec["status"]
            if st not in ("scheduled", "recording"):
                continue
            w0, w1 = self.window(rec, s)
            job = self.jobs.get(rec["id"])
            if now >= w1:
                if job:
                    self.jobs.pop(rec["id"], None)
                    await job.stop()
                if st == "scheduled":
                    rec.update(status="failed", error="녹화할 시간에 프로그램이 꺼져 있었습니다.")
                    self.save()
                else:
                    await self._finish(rec)
                continue
            if now < w0 or (job and job.alive()):
                continue
            if job:   # 끊겼다
                self.jobs.pop(rec["id"], None)
                try:
                    await asyncio.wait_for(job.reader, 2)
                except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                    pass
                tail = " / ".join(list(job.log)[-2:]) or f"ffmpeg 종료 코드 {job.proc.returncode}"
                self.last_error[rec["id"]] = f"끊겨서 다시 붙는 중: {tail}"
                log.info("TV 녹화: %s 끊김 (%s) - %d초 뒤 다시", rec["title"], tail, RETRY_SEC)
                self.retry_at[rec["id"]] = now + RETRY_SEC
            if now < self.retry_at.get(rec["id"], 0):
                continue
            await self._start(rec, s, w1 - now)
        if self.series and now - self.series_at >= RULE_SCAN_SEC:
            self.series_at = now
            try:
                await self.scan_series(now)
            except Exception as e:  # noqa: BLE001
                log.info("TV 녹화: 매회 녹화 편성표 확인 실패: %s", e)

    async def _start(self, rec, s, seconds):
        if not compat.available():
            rec.update(status="failed", error="서버에 ffmpeg가 없어 녹화할 수 없습니다.")
            self.save()
            return
        attempt = self.attempts.get(rec["id"], 0)
        self.attempts[rec["id"]] = attempt + 1
        if rec["status"] == "scheduled":
            rec.update(status="recording", started=int(time.time()), error="")
            self.save()
        try:
            await self.guide.load_channels()
        except Exception as e:  # noqa: BLE001
            log.info("TV 녹화: 채널 목록 실패: %s", e)
        ch = self.guide.find(rec["ch_id"], rec.get("ch_name", ""))
        if not ch:
            self.last_error[rec["id"]] = f"채널 목록에 '{rec.get('ch_name')}'이(가) 없습니다."
            self.retry_at[rec["id"]] = time.time() + RETRY_SEC * 3
            return
        srcs = [ch, *(ch.get("alts") or [])]
        src = srcs[attempt % len(srcs)]
        d = work_folder(rec["id"])
        os.makedirs(d, exist_ok=True)
        out = os.path.join(d, f"part{len(self.parts(rec)):03d}.ts")
        args = ffmpeg_args(src, out, seconds + 30, s["iface"])
        proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        self.jobs[rec["id"]] = Job(proc)
        log.info("TV 녹화 시작: %s - %s (%d초)", rec["ch_name"], rec["title"], seconds)

    async def _finish(self, rec):
        parts = [p for p in self.parts(rec) if os.path.getsize(p) > 0]
        rec["finished"] = int(time.time())
        if not parts:
            rec.update(status="failed", error=self.last_error.get(rec["id"]) or "받은 방송이 없습니다.")
            log.warning("TV 녹화: 받은 것 없음 - %s (%s)", rec["title"], rec["error"])
        else:
            folder = keep_folder()
            key = file_name(rec)
            path = os.path.join(folder, key)
            rec["size"] = await asyncio.to_thread(concat_parts, parts, path)
            await asyncio.to_thread(save_meta, folder, key, rec)
            rec.update(status="done", error="", file=path)
            log.info("TV 녹화 끝: %s - %s (%d MB)", rec["ch_name"], rec["title"], rec["size"] // 1024 ** 2)
            if rec.get("rule"):
                try:
                    await self._hand_over(rec)
                except Exception as e:  # noqa: BLE001
                    rec["error"] = f"올리기로 넘기지 못함: {e}"
        await asyncio.to_thread(shutil.rmtree, work_folder(rec["id"]), True)
        for d in (self.retry_at, self.attempts, self.last_error):
            d.pop(rec["id"], None)
        self.save()

    async def _hand_over(self, rec):
        """다 녹화한 파일을 TV 녹화 규칙 폴더로 옮기고 진행 목록에 넣는다"""
        rule = next((r for r in tv_rules() if r["id"] == rec["rule"]), None)
        if not rule:
            raise ValueError("고른 TV 녹화 규칙이 없습니다 (규칙 탭 확인).")
        src = rec["file"]
        key = os.path.basename(src)
        folder = rule_folder(rule["id"])
        os.makedirs(folder, exist_ok=True)
        dst = os.path.join(folder, key)
        await asyncio.to_thread(shutil.move, src, dst)
        if os.path.exists(meta_path(os.path.dirname(src), key)):
            await asyncio.to_thread(shutil.move, meta_path(os.path.dirname(src), key), meta_path(folder, key))
        else:
            await asyncio.to_thread(save_meta, folder, key, rec)
        rec["file"] = dst
        rec["queued"] = True
        if self.enqueue:
            self.enqueue(rule["id"], key, rec["title"])

    async def scan_series(self, now=None):
        """매회 녹화: 규칙 채널의 편성에서 제목이 맞는 앞으로의 프로그램(아직 시작 안 한 것)을 예약"""
        now = now or time.time()
        await self.guide.load_epg()
        added = 0
        for s in list(self.series):
            ch = {"id": s["ch_id"], "name": s["ch_name"], "tvg_id": s.get("tvg_id", ""), "logo": s.get("logo", "")}
            for p in self.guide.programmes(ch):
                start, stop, title = p[0], p[1] or p[0] + 3600, p[2]
                if start <= now or start > now + RULE_AHEAD_SEC or not series_match(s["keyword"], title):
                    continue
                if any(r["ch_id"] == s["ch_id"] and r["start"] == start for r in self.recs):
                    continue
                try:
                    self.add(ch, title, start, stop, p[3] if len(p) > 3 else "", rule=s.get("rule", ""), series=s["id"])
                    added += 1
                except ValueError:
                    pass
        return added

    async def close(self):
        for job in list(self.jobs.values()):
            await job.stop(5)
        self.jobs.clear()
