# -*- coding: utf-8 -*-
"""자동 올리기에서 두루 쓰는 것: 상수, 설정 정리, 상태 파일, 오류 가리기, 인코딩 캐시, 작업 줄(Lane) (tgup/plex_to_tg.py에서 나눔)"""
import contextvars
import errno
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time

from .. import compat as config_store, folder_watch, hardsub_llm, tgaccount as telegram_src, tvrec, youtube

# ── 드라이브에서 바로 재생되는 영상 (규칙의 skip_cloud) ──
# YMPlayer [드라이브에서 바로 재생]이 아이폰·아이패드까지 모든 브라우저에서 그대로 여는 것: MP4(mov·m4v) + H.264 8비트 + 소리 AAC·MP3(또는 없음)
CLOUD_SKIP = "드라이브에서 바로 재생되는 영상 (MP4·H.264) - 이 규칙은 올리지 않음"
_CLOUD_CONTAINERS = {"mp4", "mov", "m4v"}
_CLOUD_AUDIO = {"aac", "mp3", ""}


def cloud_playable(container, video_codec, audio_codec, bit_depth=None, pix_fmt="", name=""):
    """구글 드라이브에서 바로(브라우저가 그대로) 재생되는 형식인가"""
    c = str(container or "").lower()
    if not c:
        c = os.path.splitext(str(name or ""))[1].lower().lstrip(".")
    if not any(x in _CLOUD_CONTAINERS for x in c.split(",")):
        return False
    if str(video_codec or "").lower() not in ("h264", "avc1"):
        return False
    try:
        if bit_depth and int(bit_depth) > 8:
            return False
    except (TypeError, ValueError):
        pass
    if pix_fmt and pix_fmt not in ("yuv420p", "yuvj420p"):
        return False
    return str(audio_codec or "").lower() in _CLOUD_AUDIO


def cloud_playable_info(info, name=""):
    """ffprobe 결과로 cloud_playable"""
    v = folder_watch.streams(info, "video")
    a = folder_watch.streams(info, "audio")
    if not v:
        return False
    fmt = ((info or {}).get("format") or {}).get("format_name", "")
    container = "mp4" if ("mp4" in fmt or "mov" in fmt) else fmt
    return cloud_playable(container, v[0].get("codec_name"), a[0].get("codec_name") if a else "",
                          pix_fmt=v[0].get("pix_fmt") or "", name=name)

log = logging.getLogger("ym_player.plex_to_tg")

MAX_RULES = 20
MAX_TRIES = 3          # 실패하면 다시 시도하는 횟수 (처음 한 번 + 3번)
RETRY_AFTER = (10 * 60, 30 * 60, 2 * 3600)   # 몇 번째 다시 시도를 얼마 뒤에
GIVE_UP = 99           # fails 값: 다시 하지 않음 (직접 뺌, 너무 큰 파일)
SHOT_RETRY_SEC = 6 * 3600   # 장면 뽑기에 실패한 항목을 다시 해 보기까지
KEEP_DONE = 5000
KEEP_HISTORY = 50      # 계정마다 이만큼 (기록은 계정별로 나눠 본다)
KEEP_SKIPPED = 2000    # 규칙마다 취소·건너뛴 항목 기억 (다시 올리기용)
POSTER_RETRY = (3600, 6 * 3600, 24 * 3600, 3 * 24 * 3600)   # TMDB 포스터를 못 찾았을 때 다시 찾기까지
AUTO_TMDB_SEC = 20 * 60     # 텔레그램 채널의 작품 정보(TMDB)가 없는 영상을 이만큼마다 찾아 둔다 (목록 카드 포스터)
AUTO_TMDB_MAX = 40          # 한 번에 찾는 작품 수
AUTO_TMDB_MISS = 7 * 86400  # 못 찾은 작품은 이만큼 뒤에 다시 (화면의 작품 정보와 같게)
SCAN_SIZE = 50
DEFAULT_CAPTION = "{name}\n\n{summary}"
TV_CAPTION = "{name}\n\n📺 {channel} · {date} {time}\n\n{summary}"   # TV 녹화 규칙 (tgup/tvrec.py fields)
DEFAULT_WAIT_MIN = 720   # 새 규칙의 자막 기다리기 기본값(분) (자막을 영상에 입힌 하드섭은 자동으로 알 수 없어서 끝없이 기다리지 않게)
DEFAULT_EXCLUDE = ["S101", "S201"]   # 파일 이름·제목에 이 정규식이 맞으면 올리지 않는다 (설정에서 바꿈)
MAX_EXCLUDE = 30
MAX_ENCODE_SLOTS = 4
ACCOUNT_REST = 30 * 60   # 로그인·세션 문제가 생긴 계정을 쉬게 하는 시간 (그동안 다른 계정이 올림)
STREAMABLE = {".mp4", ".m4v", ".mov"}   # 텔레그램 앱에서 받기 전에 바로 재생되는 형식
SUB_EXT = {"srt": "srt", "subrip": "srt", "ass": "ass", "ssa": "ass", "smi": "smi", "sami": "smi", "vtt": "vtt", "webvtt": "vtt"}
MAX_PARTS = 10
UPLOAD_PARALLEL = (0, 1, 2, 4, 8)   # 동시 조각 수 (0 = 자동: 프리미엄 4, 일반 2 - 텔레그램이 속도를 늦추는 중이면 1)
ENCODE_BACKLOG = 4                  # 인코딩 차례를 기다리는 줄은 작업 줄 수에서 빼고 이만큼까지 더 띄운다 (그동안 다른 항목을 처리하게)
UPLOAD_GAP_SEC = 3                  # 한 계정이 파일을 연달아 올릴 때 사이에 쉬는 초 (요청 제한에 덜 걸리게)
PART_LIMIT = 1000 * 1024 * 1024   # 텔레그램 한도 1GB 단위 (2GB = 2000MiB = 4000조각 x 512KB) - max_gb를 곱해 쓴다


def file_sig(key, size):
    """폴더 규칙의 같은 파일 표시: 파일 이름(폴더 빼고, 대소문자 무시) + 크기 - 다른 폴더로 옮겨도 같다"""
    return f"{os.path.basename(str(key)).casefold()}|{int(size or 0)}"


def part_name(stem, index, ext):
    """나눠 올리는 조각의 이름: "Hope.2026.1080p-KyoGo" 0 ".mp4" -> "Hope.2026.1080p-KyoGo_0000.mp4" (0부터, 4자리)"""
    return f"{stem}_{index:04d}{ext}"


_KO_FONT = None
PAUSE_CHECK_SEC = 2   # 재생 중인지 이만큼마다 보고 인코딩을 멈추거나 잇는다


ENCODE_NICE = {"low": 19, "normal": 10, "high": 0}   # 인코딩 CPU 우선순위 (설정 encode_priority) - low: 다른 일이 다 쓰고 남은 것만, high: 다른 프로그램과 같게
ENCODE_IONICE = {"low": 7, "normal": 7, "high": 4}   # 디스크 우선순위 (ionice best-effort 단계, 4가 보통)


def _lowest_priority():
    """(ffmpeg 자식 프로세스에서) CPU 우선순위를 낮게 (리눅스·맥) - 설정의 인코딩 우선순위대로 (high면 그대로)"""
    try:
        n = ENCODE_NICE.get(_encode_priority(), 19)
        if n:
            os.nice(n)
    except (OSError, AttributeError):
        pass


def _encode_priority():
    try:
        return load_settings().get("encode_priority") or "low"
    except Exception:  # noqa: BLE001
        return "low"


def low_priority_kwargs():
    """낮은 우선순위로 자식 프로세스를 띄우는 인자 - 윈도우는 preexec_fn을 못 써서 우선순위 클래스로"""
    if os.name == "nt":
        import subprocess
        if _encode_priority() == "high":
            return {}
        return {"creationflags": getattr(subprocess, "IDLE_PRIORITY_CLASS", 0x40)}
    return {"preexec_fn": _lowest_priority}


def _signal(proc, name):
    import signal
    sig = getattr(signal, name, None)
    if sig is None or proc.returncode is not None:
        return False
    try:
        proc.send_signal(sig)
        return True
    except (ProcessLookupError, OSError):
        return False



def has_korean_font():
    """libass가 쓸 한글 글꼴이 있나 (fc-list가 없으면 있다고 친다)"""
    global _KO_FONT
    if _KO_FONT is None:
        import subprocess
        try:
            out = subprocess.run(["fc-list", ":lang=ko", "family"], capture_output=True, text=True, timeout=10).stdout
            _KO_FONT = bool(out.strip())
        except (OSError, subprocess.SubprocessError):
            _KO_FONT = True
    return _KO_FONT


_LANG = {"ko": "ko", "kor": "ko", "korean": "ko", "kr": "ko", "en": "en", "eng": "en", "english": "en",
         "ja": "ja", "jpn": "ja", "jp": "ja", "zh": "zh", "chi": "zh", "zho": "zh", "chs": "chs", "cht": "cht"}


def sub_lang(code):
    """자막 파일 이름 꼬리에 붙일 언어 (YMPlayer가 영상 이름과 짝지을 때 떼어 내는 것만 - 그 밖에는 붙이지 않음)"""
    c = str(code or "").strip().lower().replace("_", "-")
    return _LANG.get(c) or _LANG.get(c.split("-")[0], "")


def sidecar_subs(video_path):
    """영상 파일 옆의 자막 파일들 [(경로, 언어, 확장자)] - Plex가 아직 못 읽었어도 (같은 이름 + .ko.srt / .smi 등)"""
    folder, base = os.path.split(video_path)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [(os.path.join(folder, n), sub_lang(lang) if lang else "", SUB_EXT.get(sext, sext))
            for n, lang, sext in folder_watch.match_subs(base, names)]


SHOT_EVERY = 300   # 자막을 사람이 판단할 장면: 5분·10분·15분 … (최대 SHOT_MAX장을 한 장으로 이어 붙임, 5분보다 짧으면 가운데 한 장)
SHOT_MAX = 8


def _shot_path(rule_id, key):
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", f"{rule_id}_{key}")[:80]
    return os.path.join(config_store.DATA_DIR, "plex_to_tg_shots", f"{safe}.jpg")


def _llm_shot_path(rule_id, key):
    """LLM 하드섭 판단용 그림: 5분 간격 장면의 아래 25%(자막 자리)만 잘라 위아래로 이어 붙인 것"""
    return _shot_path(rule_id, key)[:-4] + ".llm.jpg"


# ---------------------------------------------------------------------------
SPACE_MARGIN = 256 * 1024 * 1024   # 임시 폴더 자리 확인 때 더 남겨 둘 여유
SPACE_MSG = "서버 임시 폴더에 자리가 모자랍니다"


def space_check(tmp, need_bytes, why):
    """임시 폴더(tmp)에 need_bytes + 여유가 비어 있지 않으면 RuntimeError (메시지에 필요한 양과 남은 양)"""
    free = shutil.disk_usage(tmp).free
    need = need_bytes + SPACE_MARGIN
    if free < need:
        raise RuntimeError(f"{SPACE_MSG} (필요 {need / 1024 ** 3:.1f}GB, 남은 자리 {free / 1024 ** 3:.1f}GB) - {why}.")


def no_space(e):
    return SPACE_MSG in str(e)


# 인코딩 결과 남겨 두기 (enc_cache): 오래 걸리는 인코딩을 서버를 다시 켜도(업데이트·재시작) 처음부터 다시 하지 않게.
# 다 만든 mp4를 data/plex_to_tg_enc/<항목>_<조건>.mp4로 (같은 디스크면 하드링크), 다 올리면 지운다. ENC_KEEP_DAYS 지나면 정리
# ---------------------------------------------------------------------------
ENC_KEEP_DAYS = 3


def _enc_dir():
    return os.path.join(config_store.DATA_DIR, "plex_to_tg_enc")


def enc_cache_key(rule_id, key, variant):
    item = hashlib.sha1(f"{rule_id}|{key}".encode()).hexdigest()[:16]
    return f"{item}_{hashlib.sha1(str(variant).encode()).hexdigest()[:10]}"


def enc_cache_get(ck, out):
    """남겨 둔 결과가 있으면 out으로 (하드링크/복사) 하고 정보 dict, 없으면 None"""
    base = os.path.join(_enc_dir(), ck)
    try:
        with open(base + ".json", encoding="utf-8") as f:
            info = json.load(f)
        if not os.path.isfile(base + ".mp4"):
            return None
        if os.path.exists(out):
            os.remove(out)
        try:
            os.link(base + ".mp4", out)
        except OSError:
            shutil.copyfile(base + ".mp4", out)
        return info
    except (OSError, ValueError):
        return None


def enc_cache_put(ck, out, info):
    base = os.path.join(_enc_dir(), ck)
    try:
        os.makedirs(_enc_dir(), exist_ok=True)
        if os.path.exists(base + ".mp4"):
            os.remove(base + ".mp4")
        try:
            os.link(out, base + ".mp4")
        except OSError:
            shutil.copyfile(out, base + ".mp4")
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError as e:   # 못 남겨도 올리기는 그대로
        log.info("자동 올리기: 인코딩 결과를 남겨 두지 못했습니다: %s", e)


def enc_cache_drop(rule_id, key):
    """그 항목의 남겨 둔 인코딩 결과를 지운다 (다 올렸거나 취소·그만둠)"""
    import glob
    item = hashlib.sha1(f"{rule_id}|{key}".encode()).hexdigest()[:16]
    for p in glob.glob(os.path.join(_enc_dir(), item + "_*")):
        try:
            os.remove(p)
        except OSError:
            pass


def enc_cache_sweep(days=ENC_KEEP_DAYS):
    """오래된(올리지 못하고 남은) 인코딩 결과 정리. 지운 수"""
    n, cut = 0, time.time() - days * 86400
    try:
        names = os.listdir(_enc_dir())
    except OSError:
        return 0
    for name in names:
        p = os.path.join(_enc_dir(), name)
        try:
            if os.path.getmtime(p) < cut:
                os.remove(p)
                n += 1
        except OSError:
            pass
    return n


def drop_shot(rule_id, key):
    for p in (_shot_path(rule_id, key), _llm_shot_path(rule_id, key)):
        try:
            os.remove(p)
        except OSError:
            pass


class SkipEncode(Exception):
    """[인코딩 없이 올리기]를 눌렀다 - 돌던(기다리던) 인코딩을 멈추고 영상은 그대로 복사해서 (소리 AAC·mp4로만)"""


class Waiting(Exception):
    """자막이 아직 없음 - 나중에 다시 (str: 기다리는 까닭 - "영어 자막만" 등, 진행 상태의 자막 칸)"""
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------
MAX_RELAYS = 5   # 규칙 하나의 임시 채널 수


def clean_settings(raw):
    raw = raw if isinstance(raw, dict) else {}

    def num(v, lo, hi, default):
        try:
            return max(lo, min(hi, int(v)))
        except (TypeError, ValueError):
            return default
    rules = []
    for r in raw.get("rules") or []:
        if not isinstance(r, dict):
            continue
        rule = {"id": str(r.get("id") or secrets.token_hex(4))[:16], "enabled": bool(r.get("enabled", True)),
                "plex": str(r.get("plex") or ""), "section": str(r.get("section") or ""),
                "section_title": str(r.get("section_title") or "")[:100], "tg": str(r.get("tg") or ""),
                "channel": str(r.get("channel") or "").strip(), "channel_title": str(r.get("channel_title") or "")[:100],
                "caption": str(r.get("caption") or DEFAULT_CAPTION)[:1000],
                "wait_subs": bool(r.get("wait_subs", True)),
                # 자막을 몇 분까지 기다릴지 (0이면 계속). 예전 설정의 시간(wait_hours)·일(wait_days)은 분으로 바꿔 읽는다
                "wait_min": num(_wait_min(r), 0, 525600, DEFAULT_WAIT_MIN),
                # 이 규칙을 같이 올릴 수 있는 다른 텔레그램 계정 (그 채널에 글을 쓸 수 있어야 함) - 놀고 있는 계정이 가져가고,
                # 한 계정에 문제가 생기면 다른 계정이 이어 올린다
                "tg_alt": [],
                # 계정 자동: 넣어 둔 텔레그램 계정 모두 중 놀고 있는 계정이 보낸다 (tg는 채널 목록·준비용 기본 계정)
                "tg_auto": bool(r.get("tg_auto")),
                # 임시 채널 (선택): 다른 계정이 이 규칙의 채널로 올리는 동안 놀고 있는 계정은 여기에 올린 뒤 채널로 옮긴다(전달, 출처 숨김)
                # - 같은 채널에는 한 경로(직접/프록시)로 한 계정씩만 올려서, 계정이 여럿이어도 한 채널이면 하나만 일하던 것
                # 여러 개를 고를 수 있다 (relay_channels, 고른 차례대로 비어 있는 것을 씀 - 임시 채널마다 한 번에 한 계정)
                "relay_channels": [], "relay_titles": {},
                "burn_subs": bool(r.get("burn_subs", True)),
                # 구글 드라이브에서 바로 재생되는 영상(MP4·H.264 8비트·소리 AAC/MP3)은 올리지 않는다 - YMPlayer [드라이브에서 바로 재생]으로
                # 보면 되니 인코딩·업로드를 아낀다 (그 밖의 영상만 인코딩해 올림). 파일 골라 보내기는 이 설정과 상관없이 올림
                "skip_cloud": bool(r.get("skip_cloud", False)),
                # 원본 삭제: 다 올린 뒤 원본 파일(Plex·폴더·음악 규칙)을 지운다 - 기본은 지우지 않음. 올려 보기·건너뜀·실패는 지우지 않는다
                "delete_src": bool(r.get("delete_src", False)),
                # 폴더 규칙 (rclone 드라이브 등): kind "folder", folder = 절대 경로 또는 rclone "원격:경로"
                "kind": "folder" if r.get("kind") in ("folder", "music", "youtube", "ytlist", "tv", "shyni") else "plex",
                # 샤이니 규칙 (폴더 규칙의 한 가지): shyni = 샤이니 라이브러리 번호, folder "/" - 새 파일을 샤이니에 묻는다 (tgup/shyni.py)
                "shyni": str(r.get("shyni") or "").strip() if r.get("kind") in ("folder", "shyni") else "",
                # 유튜브 재생목록 규칙 (유튜브 규칙의 한 가지): playlist = 재생목록 id - 여기에 저장한 새 영상을 저절로 올린다
                "playlist": "",
                "folder": str(r.get("folder") or "").strip()[:500],
                # 음악 규칙 (폴더 규칙의 한 가지): media "music" - mp3·flac 등을 태그 캡션·오디오로 (tgup/music.py)
                # 유튜브 규칙 (폴더 규칙의 한 가지): media "youtube" - 링크를 주면 yt-dlp로 받아 올린다 (tgup/youtube.py)
                # TV 녹화 규칙 (폴더 규칙의 한 가지): media "tv" - [TV 녹화] 탭에서 다 녹화한 것을 올린다 (tgup/tvrec.py)
                "media": ("music" if r.get("kind") == "music" or r.get("media") == "music" else
                          "youtube" if r.get("kind") in ("youtube", "ytlist") or r.get("media") == "youtube" else
                          "tv" if r.get("kind") == "tv" or r.get("media") == "tv" else "video"),
                # 음악 규칙: 처음 켤 때 폴더에 이미 있는 곡도 올릴지 (영상 규칙은 늘 새로 생긴 것만)
                "upload_existing": bool(r.get("upload_existing", False)),
                # height보다 높은 영상은 용량과 상관없이 height로 줄여 올린다 (0이면 줄이지 않음) - Plex·폴더 규칙 모두
                "height": num(r.get("height"), 0, 2160, 720)}
        raw_relays = r.get("relay_channels") if isinstance(r.get("relay_channels"), list) else [r.get("relay_channel")]
        raw_titles = r.get("relay_titles") if isinstance(r.get("relay_titles"), dict) else {}
        if r.get("relay_channel") and r.get("relay_title"):   # (예전 한 개짜리 설정)
            raw_titles = {str(r["relay_channel"]): r["relay_title"], **raw_titles}
        relays = list(dict.fromkeys(str(x).strip() for x in raw_relays
                                    if re.fullmatch(r"-?\d+", str(x or "").strip()) and str(x).strip() != rule["channel"]))[:MAX_RELAYS]
        rule["relay_channels"] = relays
        rule["relay_titles"] = {c: str(raw_titles.get(c) or "")[:100] for c in relays}
        rule["relay_channel"] = relays[0] if relays else ""   # (예전 이름 - 첫 임시 채널)
        if rule["height"] not in (0, 480, 720, 1080):
            rule["height"] = 720
        alt = r.get("tg_alt") if isinstance(r.get("tg_alt"), list) else []
        rule["tg_alt"] = list(dict.fromkeys(str(a)[:16] for a in alt if a and str(a) != rule["tg"]))[:10]
        if r.get("kind") == "ytlist" or (r.get("kind") == "folder" and r.get("media") == "youtube" and r.get("playlist")):
            value = str(r.get("playlist") or "").strip()
            rule["playlist"] = (youtube.playlist_id(value) or
                                youtube.playlist_id("https://www.youtube.com/playlist?list=" + value))
            if not rule["playlist"]:
                raise ValueError("유튜브 재생목록 규칙은 재생목록 주소를 넣어 주세요 (믹스는 안 됩니다).")
        if r.get("kind") == "shyni" or rule["shyni"]:
            if not re.fullmatch(r"\d{1,9}", rule["shyni"]):
                raise ValueError("샤이니 규칙은 라이브러리를 골라 주세요.")
            rule["folder"], rule["media"], rule["upload_existing"] = "/", "video", False
        if rule["kind"] != "folder":
            rule["media"], rule["upload_existing"] = "video", False
        if rule["media"] == "music":   # (자막 기다리기·입히기는 영상만)
            rule["wait_subs"], rule["burn_subs"] = False, False
        if rule["media"] != "video":   # (드라이브 바로 재생 제외는 Plex·폴더 영상 규칙만)
            rule["skip_cloud"] = False
        if rule["media"] in ("youtube", "tv"):   # (받은·녹화한 파일은 원래 다 올리면 지운다 - 원본 삭제는 Plex·폴더·음악 규칙만)
            rule["delete_src"] = False
        if rule["media"] == "tv":   # 폴더는 이 서버 안 (다 녹화한 파일이 올리기를 기다리는 곳), 자막은 기다리지 않음
            rule["folder"] = tvrec.rule_folder(rule["id"])
            rule["wait_subs"], rule["upload_existing"], rule["burn_subs"] = False, False, False
            if rule["caption"] == DEFAULT_CAPTION:
                rule["caption"] = TV_CAPTION
        if rule["media"] == "youtube":   # 폴더는 이 서버 안 (받은 파일을 잠깐 두는 곳), 자막은 기다리지 않음
            rule["folder"] = youtube.rule_folder(rule["id"])
            rule["wait_subs"], rule["upload_existing"] = False, bool(rule["playlist"]) and rule["upload_existing"]
            if rule["caption"] == DEFAULT_CAPTION:
                rule["caption"] = youtube.YT_CAPTION
        if rule["kind"] == "folder":
            rule["folder"] = folder_watch.clean_folder(rule["folder"])
            rule["plex"], rule["section"] = "", ""
            rule["section_title"] = ((rule["section_title"] or "샤이니") if rule["shyni"] else "유튜브 재생목록" if rule["playlist"] else "유튜브" if rule["media"] == "youtube" else "TV 녹화" if rule["media"] == "tv" else
                                     rule["folder"].rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1] or rule["folder"])
            if not (rule["tg"] and re.fullmatch(r"-?\d+", rule["channel"])):
                raise ValueError("규칙마다 텔레그램 채널을 골라 주세요.")
        elif not (rule["plex"] and rule["section"] and rule["tg"] and re.fullmatch(r"-?\d+", rule["channel"])):
            raise ValueError("규칙마다 Plex 라이브러리와 텔레그램 채널을 골라 주세요.")
        rules.append(rule)
    if len(rules) > MAX_RULES:
        raise ValueError(f"규칙은 {MAX_RULES}개까지 만들 수 있습니다.")
    # max_gb: 0 = 자동 (올리는 텔레그램 계정이 프리미엄이면 4GB, 아니면 2GB), 2/4 = 그 한도로 고정.
    # 예전 설정의 2(그때 기본값)는 자동으로 읽는다 (일반 계정이면 똑같이 2GB) - 새 화면에서 저장하면 max_gb_v가 붙어 그대로
    max_gb = num(raw.get("max_gb"), 0, 4, 0)
    if max_gb not in (0, 2, 4) or (max_gb == 2 and not raw.get("max_gb_v")):
        max_gb = 0
    # 인코더: auto(되는 하드웨어 인코더 NVIDIA > Intel > VAAPI, 없으면 CPU) / cpu / nvenc / qsv / vaapi.
    # cpu_preset: CPU(libx264)로 할 때 빠르기 - 빠를수록 같은 화질에 파일이 조금 커진다
    encoder = raw.get("encoder") if raw.get("encoder") in folder_watch.ENCODERS else "auto"
    preset = raw.get("cpu_preset") if raw.get("cpu_preset") in folder_watch.CPU_PRESETS else "superfast"
    # 인코딩 CPU 우선순위: low(가장 낮게 - Plex 등이 먼저) / normal(조금 낮게 - 바쁜 서버에서도 인코딩이 꾸준히)
    prio = raw.get("encode_priority") if raw.get("encode_priority") in ENCODE_NICE else "low"
    # 올리기(받기·인코딩·올리기)를 할 시간대 "1-7"(1시~7시) - 비우면 언제나. 새 항목 확인은 늘 한다
    hours = str(raw.get("hours") or "").strip()
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", hours)
    hours = f"{int(m.group(1))}-{int(m.group(2))}" if m and int(m.group(1)) < 24 and int(m.group(2)) <= 24 and m.group(1) != m.group(2) else ""
    # 인코딩을 동시에 몇 개까지 (계정이 여럿이면 올리기는 동시에 해도 인코딩은 CPU를 많이 써서 이만큼만) - 기본 1
    slots = num(raw.get("encode_slots"), 1, MAX_ENCODE_SLOTS, 1)
    # 텔레그램 업로드 동시 조각 수 (연결 여러 개로 512KB 조각을 동시에 - tgup/fastupload.py)
    par = num(raw.get("upload_parallel"), 0, 8, 0)
    par = par if par in UPLOAD_PARALLEL else 0
    return {"interval": num(raw.get("interval"), 2, 1440, 10), "max_gb": max_gb, "max_gb_v": 1, "encoder": encoder,
            "cpu_preset": preset, "encode_priority": prio, "hw_decode": bool(raw.get("hw_decode", True)), "mount_direct": bool(raw.get("mount_direct", True)), "hours": hours, "encode_slots": slots, "exclude": clean_exclude(raw.get("exclude")), "rules": rules,
            "upload_parallel": par,
            # 하드섭 자동 판단 (선택): 자막 기다리는 항목의 5분 간격 장면을 LLM(이미지를 보는 모델)에게 보여 판단 - tgup/hardsub_llm.py
            "hardsub_llm": hardsub_llm.settings(raw.get("hardsub_llm"))}


def _wait_min(r):
    """자막 기다리는 시간(분) - 새 설정 wait_min, 예전 wait_hours(시간)·wait_days(일)"""
    try:
        if "wait_min" in r:
            return int(r["wait_min"])
        if "wait_hours" in r:
            return int(r["wait_hours"]) * 60
        if "wait_days" in r:
            return int(r.get("wait_days") or 0) * 1440
    except (TypeError, ValueError):
        pass
    return DEFAULT_WAIT_MIN


def clean_exclude(raw):
    """제외 정규식 목록 (설정에 없으면 기본값 S101·S201). 줄바꿈으로 나눈 글도 받는다. 틀린 정규식이면 ValueError"""
    if raw is None:
        return list(DEFAULT_EXCLUDE)
    if isinstance(raw, str):
        raw = raw.splitlines()
    out = []
    for x in raw if isinstance(raw, list) else []:
        x = str(x or "").strip()[:200]
        if not x or x in out:
            continue
        try:
            re.compile(x)
        except re.error as e:
            raise ValueError(f"제외 정규식이 틀렸습니다: {x} ({e})")
        out.append(x)
    if len(out) > MAX_EXCLUDE:
        raise ValueError(f"제외 정규식은 {MAX_EXCLUDE}개까지 넣을 수 있습니다.")
    return out


def excluded_by(patterns, *texts):
    """제외 정규식 중 파일 이름·제목·경로에 맞는 첫 정규식 (없으면 "") - 예: "(?i)(^|[\\/])featurettes[\\/]"는 Featurettes 폴더 아래"""
    for pat in patterns or []:
        try:
            rx = re.compile(pat)
        except re.error:
            continue
        if any(t and rx.search(str(t)) for t in texts):
            return pat
    return ""


def phase_kind(phase):
    """진행 단계 문구 -> 시간을 모을 칸 (받기·인코딩·나누기·올리기·대기·준비)"""
    p = str(phase or "")
    if "요청 제한" in p or "차례 기다리는" in p or "멈춤" in p:
        return "대기"
    if "받는" in p or "복사" in p:
        return "받기"
    if "인코딩" in p or "담는" in p:   # (인코딩 없이 올리기: 영상 그대로 담는 중)
        return "인코딩"
    if "나누는" in p:
        return "나누기"
    if "올리는" in p:
        return "올리기"
    return "준비"


# 계정 탓인 오류 (텔레그램 예외 이름) - 다른 계정에 넘긴다. 앞의 것은 계정 전체(잠시 쉼), 뒤의 것은 그 채널만
_ACCOUNT_DOWN = {"AuthKeyUnregisteredError", "AuthKeyDuplicatedError", "AuthKeyInvalidError", "SessionRevokedError",
                 "SessionExpiredError", "SessionPasswordNeededError", "UserDeactivatedError", "UserDeactivatedBanError",
                 "PhoneNumberBannedError", "TgError", "ConnectionError", "ConnectionResetError", "ConnectionRefusedError"}
_ACCOUNT_CHANNEL = {"ChatWriteForbiddenError", "ChannelPrivateError", "ChatAdminRequiredError", "UserBannedInChannelError",
                    "ChannelInvalidError", "ChannelLost", "ChatForbiddenError", "PeerIdInvalidError"}


# 원본이 있는 드라이브에 닿지 못함 (마운트가 끊김·아직 안 붙음·네트워크 드라이브 연결 끊김) - 파일 탓이 아니라 실패로 세지 않는다.
# Windows: 21 장치 준비 안 됨, 53/64/67 네트워크 경로, 59 네트워크 오류, 121 세마포 시간 초과, 1005 인식된 파일 시스템 없음
#          (rclone/WinFsp 드라이브가 끊겼거나 다른 사용자로 붙어 있음), 1006·1117 I/O 장치 오류, 1231 네트워크 연결 안 됨
# Linux:   ENOTCONN(Transport endpoint is not connected - 끊긴 FUSE), ENODEV, ENXIO, ESTALE, EHOSTDOWN, EHOSTUNREACH
_OFFLINE_WIN = {21, 53, 59, 64, 67, 121, 1005, 1006, 1117, 1231}
_OFFLINE_ERRNO = {errno.ENOTCONN, errno.ENODEV, errno.ENXIO, errno.ESTALE, errno.EHOSTDOWN, errno.EHOSTUNREACH}
_OFFLINE_TEXT = re.compile(r"WinError (?:%s)\]|Transport endpoint is not connected|Stale file handle" % "|".join(map(str, sorted(_OFFLINE_WIN))))
SOURCE_RETRY_SEC = 5 * 60     # 드라이브가 끊겼으면 이만큼 뒤에 다시 (실패 횟수는 세지 않음)
SOURCE_LOG_SEC = 30 * 60      # 같은 드라이브 끊김 경고는 이만큼에 한 번만


def source_offline(e):
    """원본 드라이브에 닿지 못한 오류인지 (감싼 오류도 따라가 본다) -> 문제의 경로(아는 만큼) 또는 None"""
    seen = 0
    while e is not None and seen < 5:
        if isinstance(e, OSError) and (getattr(e, "winerror", None) in _OFFLINE_WIN or e.errno in _OFFLINE_ERRNO):
            return str(getattr(e, "filename", "") or "") or "?"
        if _OFFLINE_TEXT.search(str(e)):
            m = re.search(r"'([^']+)'\s*$", str(e))
            return m.group(1) if m else "?"
        e, seen = e.__cause__ or e.__context__, seen + 1
    return None


def drive_of(path):
    """'M:\\GDRIVE\\VIDEO\\…' -> 'M:' / '/mnt/gdrive/…' -> '/mnt/gdrive' (경고 묶음·안내용)"""
    p = str(path or "")
    m = re.match(r"^([A-Za-z]:)", p)
    if m:
        return m.group(1).upper()
    parts = [x for x in p.split("/") if x]
    return "/" + "/".join(parts[:2]) if parts else p


FLOOD_ERRORS = ("FloodWaitError", "FloodPremiumWaitError", "SlowModeWaitError")


def direct_upload(rule):
    """[자막 없이 바로 올리기] 영상 규칙: 자막을 기다리지 않고 자막 판별(글자 읽기·LLM)도 하지 않는다.
    그때 있는 자막(옆 자막 파일 > 파일 안의 글자 자막)은 burn_subs(체크박스)가 켜져 있으면 화면에 입히고, 꺼져 있으면 자막 파일로 같이 올린다.
    화질 줄이기·mp4 바꾸기·나누기는 다른 규칙과 같다"""
    return bool(rule) and rule.get("media", "video") == "video" and not rule.get("wait_subs", True)


def _all_accounts():
    """넣어 둔 텔레그램 계정 id들 (규칙의 계정이 '자동'일 때 - 놀고 있는 계정 아무나)"""
    fn = getattr(telegram_src, "accounts", None)
    try:
        return [a["id"] for a in fn()] if fn else []
    except Exception:  # noqa: BLE001
        return []


def account_problem(e):
    """(계정을 쉬게 할 초, 까닭) - 계정 탓이 아니면 None. 요청 제한(FloodWait)은 그 초만큼"""
    name = type(e).__name__
    if name in ("FloodWaitError", "FloodPremiumWaitError", "SlowModeWaitError"):
        sec = int(getattr(e, "seconds", 60) or 60) + 1
        return sec, f"텔레그램 요청 제한 {sec}초"
    if name == "PeerFloodError":
        return 3600, "텔레그램 요청 제한 (PeerFlood)"
    if name in _ACCOUNT_DOWN:
        return (300 if "Connection" in name else ACCOUNT_REST), f"계정 문제 ({str(e) or name})"[:200]
    if name in _ACCOUNT_CHANNEL:
        return 0, f"이 계정은 채널에 올릴 수 없음 ({str(e) or name})"[:200]
    return None


def in_hours(hours, now=None):
    """지금이 올리기 시간대인지 ("" = 언제나, "1-7" = 1시~7시 전, "22-6" = 밤 10시~아침 6시 전)"""
    if not hours:
        return True
    a, b = (int(x) for x in hours.split("-"))
    h = time.localtime(now).tm_hour
    return a <= h < b if a < b else (h >= a or h < b)


# 서버 마을(proxmox-village)의 경보 단계 - 호스트가 이 파일에 0~5를 써 준다. 이 단계 이상이면
# 새 올리기 작업을 시작하지 않는다(하던 것은 마친다). 파일이 없거나 15분 넘게 안 바뀌면 무시.
VILLAGE_STAGE_FILE = os.environ.get("TGUP_VILLAGE_STAGE_FILE", "/run/village/stage")
try:
    VILLAGE_HOLD_STAGE = int(os.environ.get("TGUP_VILLAGE_HOLD_STAGE", "4"))
except ValueError:
    VILLAGE_HOLD_STAGE = 4


def village_hold():
    """마을 경보 단계가 VILLAGE_HOLD_STAGE 이상이면 그 단계(int), 아니면 0"""
    try:
        if time.time() - os.path.getmtime(VILLAGE_STAGE_FILE) > 900:
            return 0
        with open(VILLAGE_STAGE_FILE, encoding="utf-8") as f:
            n = int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0
    return n if VILLAGE_HOLD_STAGE > 0 and n >= VILLAGE_HOLD_STAGE else 0


def load_settings():
    try:
        return clean_settings(config_store.load().get("plex_to_tg"))
    except ValueError:
        return clean_settings({})


# ---------------------------------------------------------------------------
# 상태 파일 (올린 것 기억)
# ---------------------------------------------------------------------------
def _state_path():
    return os.path.join(config_store.DATA_DIR, "plex_to_tg.json")


def load_state():
    st = config_store.read_json(_state_path(), {})   # 깨졌으면 .bak에서 (올린 기록을 통째로 잃지 않게)
    st = st if isinstance(st, dict) else {}
    st.setdefault("rules", {})
    st.setdefault("history", [])
    if not st.get("retry_v"):   # 예전 기록: 실패 3번으로 포기한 것은 다시 3번 시도하게 (직접 뺀 것·너무 큰 파일은 그대로 포기)
        skipped = {(h.get("key")) for h in st["history"] if str(h.get("note") or "").startswith("건너뜀")}
        titles = {h.get("key"): h.get("title") for h in reversed(st["history"])}
        for rs in st["rules"].values():
            fails = rs.get("fails") or {}
            for key, n in list(fails.items()):
                if key in skipped or n >= GIVE_UP:
                    fails[key] = GIVE_UP
                    continue
                if n >= MAX_TRIES:
                    fails[key] = 0
                rs.setdefault("retry", {}).setdefault(key, {"title": titles.get(key) or key, "at": 0})
        st["retry_v"] = 1
    return st


def save_state(st):
    with _lock:
        config_store.write_json(_state_path(), st)


def _queue_path():
    return os.path.join(config_store.DATA_DIR, "plex_to_tg_queue.json")


# 다시 시도·자막 기다림을 거쳐 다시 줄에 들어와도 그대로여야 하는 칸 (잃으면 직접 고른 것에 제외 정규식이 걸리거나, 옮긴 파일을 다시 올린다)
JOB_KEEP = ("sig", "manual", "force", "no_encode", "note_pre")
QUEUE_FIELDS = ("rule", "key", "title", "test", "again", "pin", "avoid", "added", *JOB_KEEP)


def job_keep(x):
    return {k: x[k] for k in JOB_KEEP if x.get(k)}


def load_queue():
    """서버를 다시 켜기 전의 올릴 차례 목록 (지금 있는 규칙의 것만) - 예전엔 메모리에만 두어 다시 켜면 목록이 사라졌다
    (Plex 규칙은 최근 SCAN_SIZE개만 다시 보므로 그보다 뒤에 있던 것은 다시 들어오지도 않았다)"""
    raw = config_store.read_json(_queue_path(), [])
    try:
        rules = {r["id"] for r in load_settings()["rules"]}
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 걸러내지 않는다 (run_queue가 없는 규칙은 건너뜀)
        rules = None
    out, seen = [], set()
    for j in raw if isinstance(raw, list) else []:
        if not isinstance(j, dict) or not j.get("rule") or not j.get("key"):
            continue
        k = (str(j["rule"]), str(j["key"]))
        if k in seen or (rules is not None and k[0] not in rules):
            continue
        seen.add(k)
        out.append({f: j[f] for f in QUEUE_FIELDS if f in j})
    return out


def save_queue(queue):
    with _lock:
        config_store.write_json(_queue_path(), [{k: j[k] for k in QUEUE_FIELDS if k in j} for j in queue])


# ---------------------------------------------------------------------------
# 돌리기
# ---------------------------------------------------------------------------
class Lane:
    """작업 줄 하나 (w1, w2 …) - 항목 하나를 준비(받기·자막·인코딩·나누기)하고, 보낼 때 고른 계정(tg)으로 텔레그램에 보낸다"""

    def __init__(self, tg):
        self.tg = tg
        self.current = None       # {title, phase, done, total}
        self.current_job = None   # {rule, key}
        self.job = None           # 지금 올리는 줄의 항목
        self.job_task = None      # 지금 올리는 작업 (취소용)
        self.cur_sig = ""         # 지금 올리는 파일의 이름+크기
        self.cur_ep = None        # 지금 올리는 회차 (작품 키, 시즌, 회차)
        self.cur_tmdb = ""        # 지금 올리는 항목의 TMDB 번호 ("movie:603", "episode:62085" - Plex 규칙만)
        self.cancel_req = None    # 직접 취소한 (규칙, 키)
        self.subs_label = ""
        self.resume = None        # 나눠 올리다 멈춘 항목을 이어 올릴 때 {n, done, vids} (서버를 다시 켠 뒤 등)
        self.flood_until = 0      # 텔레그램 요청 제한으로 이때까지 쉼
        self.channel = ""         # 지금 항목을 올릴 채널 (채널별 보내기 차례 - 인코딩 중에는 잡지 않는다)
        self.rule = None          # 지금 항목의 규칙 (2단계에서 보낼 계정을 고를 때)
        self.enc_wait = False     # 인코딩 차례를 기다리는 중 (작업 줄 수에서 빼고 다른 줄이 다음 항목을 처리)
        self.copy_run = False     # 영상을 그대로 복사하는 중 ([인코딩 없이 올리기])
        self.started = 0          # 지금 항목을 시작한 때
        self.times = {}           # 지금 항목의 단계별 걸린 초 {받기, 인코딩, 나누기, 올리기, 대기, 준비}
        self.phase_kind = ""      # 지금 단계 칸과 그 시작 시각
        self.phase_at = 0
        self.last_done = None     # 마지막으로 끝낸 항목 {title, ok, at, elapsed}
        self.relay = None         # 임시 채널로 올리는 중이면 {"to": 원래 채널, "via": 임시 채널}
        self.relay_ids = []       # 임시 채널에 올린 메시지 (영상·자막, 올린 차례)
        self.relay_used = ""      # 지금 항목을 임시 채널을 거쳐 올렸으면 그 계정

    def begin(self):
        self.started, self.times, self.phase_kind, self.phase_at = time.time(), {}, "", 0

    def mark(self, phase):
        """단계가 바뀌면 앞 단계의 시간을 모은다 (phase None = 끝)"""
        now = time.time()
        kind = phase_kind(phase) if phase is not None else ""
        if kind == self.phase_kind:
            return
        if self.phase_kind and self.phase_at:
            self.times[self.phase_kind] = self.times.get(self.phase_kind, 0) + (now - self.phase_at)
        self.phase_kind, self.phase_at = kind, now

    def summary(self):
        """(걸린 초, {단계: 초}) - 1초 밑은 뺀다"""
        self.mark(None)
        return (int(time.time() - self.started) if self.started else 0,
                {k: int(v) for k, v in self.times.items() if v >= 1})


_LANE = contextvars.ContextVar("plex_to_tg_lane", default=None)


def _lane_attr(name):
    """지금 돌고 있는 계정 줄(_LANE)의 값 - 줄 밖(시험·화면 요청)에서는 기본 줄"""
    def get(self):
        return getattr(_LANE.get() or self._main, name)

    def put(self, value):
        setattr(_LANE.get() or self._main, name, value)
    return property(get, put)


def _current_attr():
    """self.current - 넣을 때 그 줄의 단계 시간도 잰다"""
    def get(self):
        return (_LANE.get() or self._main).current

    def put(self, value):
        lane = _LANE.get() or self._main
        lane.current = value
        if value:
            lane.mark(value.get("phase"))
    return property(get, put)
