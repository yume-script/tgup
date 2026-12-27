# -*- coding: utf-8 -*-
# YMPlayer(https://github.com/yume-script/ym_player)에서 시작했지만 YMPlayer 1.3.66부터는 tgup에만 있다 - 여기가 원본.
"""Plex 라이브러리에 새로 들어온 동영상 -> 텔레그램 채널에 자동으로 올리기 (설정 > 자동 올리기).

규칙 하나 = Plex 소스의 라이브러리(섹션) 하나 -> 텔레그램 소스(로그인한 내 계정)의 채널 하나.
- 몇 분마다(기본 10분) 그 라이브러리를 "추가된 순"으로 훑어 새 항목(영화 / 에피소드)을 찾는다.
- 규칙을 처음 켤 때는 지금 있는 것은 올리지 않고 기준만 잡는다 (그 뒤로 들어온 것부터).
- 파일은 Plex 서버가 이 컴퓨터에 있어 원본 경로가 보이면 그대로, 아니면 Plex에서 임시 폴더로 받은 뒤 올리고 지운다.
- 한 번에 하나씩 올린다. 실패하면 다음 확인 때 다시(3번까지). 올린 것은 기억해 두어 다시 켜도 두 번 올리지 않는다
  (data/plex_to_tg.json).
- 캡션 첫 줄은 "작품 S01E02 - 제목" / "영화 (2026)" 모양이라 YMPlayer 텔레그램 목록에서 제목·회차 묶기가 그대로 된다.
- 텔레그램 일반 계정은 파일 하나 2GB(프리미엄 4GB)까지 - 넘는 파일은 ffmpeg로 시간을 나눠(각 조각이 따로 재생되게)
  "이름_0000.mp4", "이름_0001.mp4"…로 올린다 (0부터, 4자리). YMPlayer는 이 조각들을 한 묶음으로 이어서 튼다.
- 자막 기다리기(규칙마다, 기본 켬): Plex 항목에 자막(내장이든 외부든)이 하나도 없으면 올리지 않고 기다렸다가
  생기면 올린다 (기다릴 날 수를 정하면 그 뒤엔 자막 없이). 외부 자막 파일은 영상 뒤에 같은 이름으로 같이 올려
  YMPlayer가 영상에 자동으로 붙인다 (나눈 영상이면 자막도 조각 시간에 맞춰 자른다).
- 자막 입혀 인코딩(규칙마다, 기본 켬): 영상 안에 자막이 없고 외부 자막만 있으면(자막을 기다리다 생긴 경우 등) 그 자막을
  화면에 입혀 H.264 mp4로 다시 인코딩해서 올린다 - 텔레그램 앱에서도 자막이 보인다 (한국어 자막을 먼저 고름).
- 720p로 줄이기(규칙마다 높이, 기본 720): 그보다 높은 영상은 용량과 상관없이 줄여 H.264 mp4로 올린다 (자막 입히기와 한 번에).
- 텔레그램 앱에서 바로 재생되게: 올리는 영상은 언제나 MP4(H.264 영상 + AAC 소리, 머리에 색인 - faststart)다. MKV·AVI·WMV나
  HEVC·AC3·DTS·MP3 소리는 앱에서 받기만 되고 재생이 안 되거나 소리가 끊기므로 필요한 만큼만 다시 담거나 인코딩한다
  (이미 H.264/AAC mp4면 그대로). '동영상'(미디어)으로 보내 미리보기 그림이 붙고 받기 전에 바로 재생된다 (파일로 보내지 않는다).
  한도(일반 2GB / 프리미엄 4GB)를 넘으면 나눈 조각도 각각 바로 재생되는 mp4다.
- 네트워크 드라이브(rclone mount 등)에 있는 원본은 설정 mount_direct(기본 켬)면 복사하지 않고 마운트에서 바로 읽는다:
  인코딩이 필요 없으면 바로 올리고, 필요하면 ffmpeg가 마운트에서 읽으며 인코딩한다 (결과만 임시 폴더에). 바로 읽다 실패하면
  그 파일만 예전처럼 이 서버(임시 폴더)로 복사한 뒤 다시 하고, 인코딩 없이 나눠 올려야 하는 큰 파일도 복사한다.
  mount_direct를 끄면 예전처럼 늘 먼저 복사한다 (옆 자막 파일도 같이). 임시 폴더에 자리가 모자라면 올리지 않고 알린다.
- 올린 영상마다 Plex의 작품 정보(포스터·배경·줄거리·장르·출연·회차 제목/줄거리/스틸)를 텔레그램 색인에 같이 남겨
  (telegram_src.plex_meta_put) YMPlayer의 텔레그램 화면이 TMDB 없이도 Plex처럼 보인다.

- 폴더 규칙(kind "folder"): Plex 대신 rclone 드라이브(mount 폴더 또는 rclone 원격)에 새로 올라온 파일을 올린다 (folder_watch.py) -
  텔레그램에서 바로 재생되는 H.264/AAC mp4로(필요할 때만 인코딩), 큰 파일은 720p로 줄이고, 자막 파일은 화면에 입힌다.

- 샤이니 규칙(폴더 규칙의 한 가지, shyni 칸이 있음): 새 파일을 폴더 대신 샤이니 라이브러리에서 찾는다 (shyni.py). 처음 켤 때의 마지막
  파일 번호를 기준으로 그 뒤에 들어온 것만 올린다.

- 텔레그램 계정마다 따로 올린다: 같은 계정의 항목은 차례로, 다른 계정(A·B·C)의 항목은 동시에. 한 계정이 텔레그램 요청 제한
  (FloodWait)에 걸리면 그 계정만 그 시간 쉬고(항목은 진행 목록 제자리) 다른 계정은 다른 항목·채널을 계속 올린다.
  같은 채널로는 동시에 보내지 않고(텔레그램으로 보내는 동안만 채널을 잡음 - 받기·인코딩·나누기는 동시에) 다른 채널의 항목을 먼저 하며,
  같은 채널이면 연결 경로가 다른 계정(직접 하나 + 프록시)만 같이 보내고 같은 경로는 보내기 차례를 기다린다. 인코딩은 서버 부하를 생각해 동시에 encode_slots개까지
  (기본 1 - 다른 계정 것은 앞 인코딩이 끝날 때까지 "인코딩 차례 기다리는 중"). 기록·성공/실패 수는 계정마다.
- 드라마 회차 중복 막기: 작품 이름 + 시즌 + 회차가 같으면(ST/SW 같은 태그, mp4/mkv, 해상도와 상관없이) 이미 올린 것으로 보고
  건너뛴다 - 자동 올리기로 올린 것과 그 채널에 이미 있는 영상(텔레그램 색인) 모두. 건너뛴 까닭은 기록에 남는다.
- 취소·건너뛴 항목 다시 올리기: 최근 7일 / 30일 / 전체를 골라 다시 줄에 넣는다 (그사이 같은 회차가 올라갔으면 빼고 까닭을 알려 줌).
- 폴더 규칙(rclone)은 Plex 정보가 없어서, 올린 뒤 파일 이름으로 TMDB에서 작품을 찾아 텔레그램 화면의 작품 정보 저장소(meta 표,
  telegram_src.meta_put)에 미리 넣는다 - 목록 카드에 포스터가 바로 나온다. 같은 드라마의 회차는 처음 찾은 것을 그대로 쓴다.
  못 찾거나 실패하면 1시간 -> 6시간 -> 하루 -> 3일 뒤에 다시, 그래도 못 찾으면 "포스터 못 찾음" 목록에 남겨 직접 검색해 고른다.
  예전에 올린 것은 [포스터 복구]로 한꺼번에 찾는다.

- 처리 순서 (항목마다): 1) 새 영상 발견 -> 2) 채널 중복 확인(같은 파일(이름+크기) / 같은 작품(TMDB 번호, Plex 규칙) / 파일 이름
  (나눈 조각 꼬리 _0000·.part1·CD2 무시) / 영화 이름+연도 / 드라마 작품·시즌·회차 - 중복이면 "건너뜀: 중복"으로 기록)
  -> 3) 제외 정규식 확인(설정 exclude - 맞으면 "건너뜀: 제외"로 기록) -> 4) 소프트 자막(파일 안 자막)이 있으면 바로 올림
  -> 5) 자막 파일이 있어야 하면 정한 시간(분)만큼 기다렸다가 -> 6) 놀고 있는 텔레그램 계정이 가져가 올린다.
- 계정 여럿 (규칙의 tg + tg_alt): 놀고 있는 계정이 진행 목록의 앞에서부터 가져간다. 한 계정에 문제가 생기면(로그아웃·세션 만료·
  채널 권한 없음·요청 제한·연결 끊김) 그 항목을 다른 계정에 넘기고, 문제가 생긴 계정은 잠시 쉰다. 화면에서 직접 다른 계정을
  고를 수도 있다 (pin). 진행 목록의 순서는 화면에서 바꿀 수 있다 (위로·아래로·맨 앞).
- 임시 채널 (규칙의 relay_channels, 선택, 여러 개): 같은 채널에는 한 경로로 한 계정씩만 올려서 계정이 여럿이어도 한 채널이면 하나만 일한다.
  임시 채널도 한 채널에 한 계정씩 - 놀고 있는 계정은 비어 있는 임시 채널(고른 순서대로)로.
  임시 채널을 정해 두면 채널을 다른 계정이 쓰는 동안 놀고 있는 계정은 임시 채널로 올리고 -> 원래 채널로 전달(출처 숨김, 캡션 그대로)
  -> 임시 채널에서 지운다. 올린 계정이 원래 채널에 쓸 수 없으면 규칙의 다른 계정이 옮긴다. 나눠 올리다 멈춘 것을 이어 올릴 때와
  음악 규칙은 원래 채널로만.
- 기록마다 걸린 시간(elapsed)과 단계별 시간(times: 받기·인코딩·나누기·올리기·대기)을 남긴다.

설정은 config.json의 "plex_to_tg": {interval, max_gb, encode_slots, exclude, rules: [{id, enabled, plex, section, section_title, tg, tg_alt,
channel, channel_title, caption, wait_subs, wait_min, burn_subs, kind, folder, height}]}
(예전 wait_days / wait_hours는 읽을 때 wait_min(분)으로 바꾼다)
"""
# 나눈 파일 (예전처럼 plex_to_tg.X로 모두 쓸 수 있게 여기서 다시 내보낸다):
#   p2t/common.py  상수·설정 정리·상태 파일·오류 가리기·인코딩 캐시·작업 줄    p2t/caption.py  캡션·회차 키·자막 자르기
#   Mirror = 이 파일(상태·확인·장면·항목 손보기) + p2t/queue.py(진행 목록·계정·채널 차례) + p2t/poster.py(TMDB 포스터)
#            + p2t/upload.py(항목 올리기) + p2t/send.py(텔레그램 보내기) + p2t/media.py(받기·복사·인코딩·나누기)
# 테스트에서 load_settings·_encode_priority를 바꿔 끼울 때는 p2t.common의 것을 바꾼다 (모두 common.X로 부른다).
import asyncio
import os
import shutil
import time

from . import folder_watch, hardsub_llm, music, plexrelay, shyni, tgaccount as telegram_src, throttle, youtube, compat as transcode
from .p2t import common
from .p2t.caption import (  # noqa: F401 - 예전처럼 plex_to_tg.X로 쓰는 곳(service·mcp·테스트)이 있다
    _Blank, _SRT_TIME, _ass_fmt, _ass_sec, _name_key, _plain_title, _srt_fmt, _srt_sec, clean_key, ep_label,
    episode_key, item_fields, make_caption, music_title, rule_exts, shift_ass, shift_srt, trim_history,
)
from .p2t.common import (  # noqa: F401
    ACCOUNT_REST, AUTO_TMDB_MAX, AUTO_TMDB_MISS, AUTO_TMDB_SEC, CLOUD_SKIP, DEFAULT_CAPTION, DEFAULT_EXCLUDE,
    DEFAULT_WAIT_MIN, ENCODE_BACKLOG, ENCODE_IONICE, ENCODE_NICE, ENC_KEEP_DAYS, FLOOD_ERRORS, GIVE_UP, KEEP_DONE,
    KEEP_HISTORY, KEEP_SKIPPED, Lane, MAX_ENCODE_SLOTS, MAX_EXCLUDE, MAX_PARTS, MAX_RELAYS, MAX_RULES, MAX_TRIES,
    PART_LIMIT, PAUSE_CHECK_SEC, POSTER_RETRY, QUEUE_FIELDS, RETRY_AFTER, SCAN_SIZE, SHOT_EVERY, SHOT_MAX,
    SHOT_RETRY_SEC, SOURCE_LOG_SEC, SOURCE_RETRY_SEC, SPACE_MARGIN, SPACE_MSG, STREAMABLE, SUB_EXT, SkipEncode,
    TV_CAPTION, UPLOAD_GAP_SEC, UPLOAD_PARALLEL, Waiting, _ACCOUNT_CHANNEL, _ACCOUNT_DOWN, _CLOUD_AUDIO,
    _CLOUD_CONTAINERS, _KO_FONT, _LANE, _LANG, _OFFLINE_ERRNO, _OFFLINE_TEXT, _OFFLINE_WIN, _all_accounts,
    _current_attr, _enc_dir, _encode_priority, _lane_attr, _llm_shot_path, _lock, _lowest_priority, _queue_path,
    _shot_path, _signal, _state_path, _wait_min, account_problem, clean_exclude, clean_settings, cloud_playable,
    cloud_playable_info, direct_upload, drive_of, drop_shot, enc_cache_drop, enc_cache_get, enc_cache_key,
    enc_cache_put, enc_cache_sweep, excluded_by, file_sig, has_korean_font, in_hours, job_keep, load_queue, load_settings,
    load_state, log, low_priority_kwargs, no_space, part_name, phase_kind, save_queue, save_state, sidecar_subs,
    source_offline, space_check, sub_lang,
)
from .p2t.queue import MirrorQueue
from .p2t.poster import MirrorPoster
from .p2t.upload import MirrorUpload
from .p2t.send import MirrorSend
from .p2t.media import MirrorMedia


SHYNI_FLOOD = 200   # 샤이니 규칙: 한 번 확인할 때 새 파일이 이보다 많으면 라이브러리를 훑는 중(옛 파일이 한꺼번에 들어옴)으로 본다


class Mirror(MirrorQueue, MirrorPoster, MirrorUpload, MirrorSend, MirrorMedia):
    current = _current_attr()
    current_job = _lane_attr("current_job")
    subs_label = _lane_attr("subs_label")
    _job = _lane_attr("job")
    _job_task = _lane_attr("job_task")
    _cur_sig = _lane_attr("cur_sig")
    _cur_ep = _lane_attr("cur_ep")
    _cur_tmdb = _lane_attr("cur_tmdb")
    _cancel_req = _lane_attr("cancel_req")
    _resume = _lane_attr("resume")
    _copy_run = _lane_attr("copy_run")

    def __init__(self, plex_json, plex_src, tg_for, http, playing=None):
        """plex_json(src, path, params) -> dict, plex_src(id) -> (cfg, src), tg_for(id) -> TelegramSource, http() -> ClientSession,
        playing() -> 지금 누가 서버 변환(재생)으로 보고 있나 - 그동안은 올리기 인코딩을 멈춰 재생이 끊기지 않게"""
        self.plex_json, self.plex_src, self.tg_for, self.http = plex_json, plex_src, tg_for, http
        self.relay = plexrelay.PlexRelay(http)   # ffmpeg/ffprobe에 Plex 토큰을 명령줄로 넘기지 않게 (tgup/plexrelay.py)
        self.playing = playing or (lambda: False)
        self._main = Lane("")    # 계정 줄 밖에서 부를 때 (시험·화면 요청)
        self.lanes = {}          # 텔레그램 소스 id -> Lane (지금 도는 줄)
        self._lane_tasks = {}    # 텔레그램 소스 id -> asyncio.Task
        self._taken = set()      # 줄이 잡은 항목 id(job) - 다른 줄이 다시 잡지 않게
        self._chan_routes = {}   # 채널 -> 지금 그 채널로 보내는 경로들 ["direct", "socks5://…"] (채널별 동시 올리기 규칙)
        self._chan_cond = None   # 그 표가 바뀔 때 깨우는 조건 (루프 안에서 만든다)
        self._uploading = {}     # 계정 -> 지금 그 계정으로 보내는 줄 (2단계 - 계정 하나는 한 번에 하나씩 보낸다)
        self._enc_waiting = set()   # 인코딩 차례를 기다리는 줄들 (진행 목록 순서대로 차례를 준다)
        self._up_waiting = {}       # 올릴 차례를 기다리는 줄 -> (규칙, 항목, 채널, 임시 채널 가능) (진행 목록 순서대로)
        self._relay_map, self._relay_at = {}, 0   # 규칙 id -> 임시 채널 (저장된 지금 설정, _live_relay)
        self._acc_sent = {}      # 계정 -> 마지막으로 보내기를 끝낸 때 (연달아 보낼 때 UPLOAD_GAP_SEC 쉼)
        self._acc_last = {}      # 계정 -> 마지막으로 끝낸 항목 {title, ok, at, elapsed} (화면)
        self.offline = {}        # 닿지 못한 원본 드라이브 -> {since, path, last, count, logged} (실패로 세지 않고 다시 시도 중)
        self._queue_event = asyncio.Event()
        self._encoding = 0       # 지금 돌고 있는 인코딩 수 (encode_slots까지)
        self._encode_free = asyncio.Event()
        self._runner = None      # run_queue 작업 (loop가 뒤에서 돌린다)
        self.poster_job = None   # 포스터 복구 진행 {"done", "total", "found", "missing", "running", "error"}
        self._poster_task = None
        self.queue = load_queue()   # [{rule, key, title, sig?, test?, force?, again?}] - 파일에도 적어 서버를 다시 켜도 이어 간다
        self.last_check = 0
        self.error = ""
        self.off_hours = ""      # 올리기 시간대가 아니라 쉬는 중이면 그 시간대 ("1-7")
        self._wake = asyncio.Event()
        self._shot_task = None
        self._gb_cache = {}      # 텔레그램 소스 id -> (시각, 파일 한도 GB) - 프리미엄 계정인지
        self._head_info = {}     # (rclone 원격, 파일) -> 앞부분 ffprobe 결과 (자막 트랙 확인용)
        self._shot_fail = {}     # (규칙, 항목) -> (시각, 오류) - 장면 뽑기에 실패한 것 (SHOT_RETRY_SEC 뒤에 다시)
        self._down = {}          # 텔레그램 소스 id -> (이때까지 쉼, 까닭) - 문제가 생긴 계정 (그동안 다른 계정이 올림)
        self._auto_tmdb_at = 0   # 마지막으로 채널들의 작품 정보를 찾아 둔 때
        self._tmdb_done = {}     # (소스, 채널) -> 다 찾아 본 때의 채널 모양 (영상 수, 마지막 메시지) - 그대로면 다시 훑지 않음

    def cancelled(self):
        """[스레드에서도] 지금 작업을 취소했는지 - 서버로 복사하는 중이면 복사를 멈춘다"""
        return bool(self._cancel_req and self.current_job and
                    self._cancel_req == (self.current_job.get("rule"), self.current_job.get("key")))

    def wake(self):
        self._wake.set()

    def _queue_changed(self):
        now = int(time.time())
        for j in self.queue:   # 줄에 들어온 때 (화면에서 기다린 시간을 보여 준다)
            j.setdefault("added", now)
        self._queue_event.set()   # run_queue가 새 계정의 줄을 바로 띄우게
        try:
            save_queue(self.queue)
        except OSError as e:   # 못 적어도 올리기는 계속 (다시 켜면 목록만 다시 찾는다)
            log.warning("자동 올리기 목록을 저장하지 못했습니다: %s", e)

    def _running(self):
        """지금 올리는 중인 줄들 [(Lane)]"""
        return [ln for ln in self.lanes.values() if ln.current_job]

    def _set_phase(self, text):
        """지금 단계 문구만 바꾼다 (단계 시간도 같이)"""
        if self.current:
            self.current["phase"] = text
            (_LANE.get() or self._main).mark(text)

    # ----- 계정 고르기 (놀고 있는 계정 / 문제 생긴 계정 넘기기) -----
    def _is_down(self, tg):
        d = self._down.get(tg)
        if d and d[0] > time.time():
            return d[1]
        self._down.pop(tg, None)
        return ""

    @staticmethod
    def _accounts_for(rule, job):
        """이 항목을 올릴 수 있는 계정들 (앞이 먼저). 직접 고른 계정(pin)이 있으면 그것만, 문제가 있었던 계정(avoid)은 빼되
        모두 빠지면 처음 목록 그대로"""
        if not rule:
            return [""]
        if job.get("pin"):
            return [job["pin"]]
        alt = _all_accounts() if rule.get("tg_auto") else rule.get("tg_alt") or []   # 자동: 넣어 둔 텔레그램 계정 모두
        allx = [rule["tg"], *[a for a in alt if a != rule["tg"]]]
        avoid = set(job.get("avoid") or [])
        return [a for a in allx if a not in avoid] or allx

    def _lane_of(self, job):
        """지금 그 항목을 잡고 있는 계정 (안 잡혔으면 "")"""
        return next((ln.tg for ln in self.lanes.values() if ln.job is job and ln.current_job), "")

    def status(self):
        st = load_state()
        settings = common.load_settings()
        rules = {r["id"]: r for r in settings["rules"]}
        now = time.time()
        lanes = []
        for wid, ln in sorted(self.lanes.items()):
            if not ln.current:
                continue
            cur = None
            if ln.current:
                cur = {**ln.current, **(ln.current_job or {}), "started": int(ln.started), "elapsed": int(now - ln.started) if ln.started else 0,
                       "phase_since": int(ln.phase_at), "times": {k: int(v) for k, v in ln.times.items() if v >= 1},
                       "subs": ln.subs_label, "no_encode": bool((ln.job or {}).get("no_encode"))}
            up = self._uploading.get(ln.tg) is ln
            lanes.append({"tg": ln.tg if up else "", "worker": wid, "stage": "upload" if up else "prepare", "current": cur,
                          "flood_until": 0})
        first = next((x["current"] for x in lanes if x["current"]), None)
        # 계정마다: 지금 하는 것, 기다리는 수(그 계정이 가져갈 수 있는 것), 성공·실패 수, 쉬는 중이면 까닭
        accounts = {}
        queue = []
        for n, j in enumerate(self.queue):
            rule = rules.get(j["rule"])
            cands = self._accounts_for(rule, j)
            running = self._lane_of(j) if id(j) in self._taken else ""
            if not running:   # 올리는 중인 것은 계정의 current로 보인다
                for a in cands:
                    accounts.setdefault(a, {"queued": 0})["queued"] += 1
            queue.append({"title": j["title"], "rule": j["rule"], "key": j["key"], "tg": running or cands[0], "tgs": cands,
                          "pin": j.get("pin", ""), "avoid": j.get("avoid") or [], "running": bool(running), "pos": n,
                          "no_encode": bool(j.get("no_encode")),
                          "added": j.get("added", 0)})
        for tg, a in (st.get("accounts") or {}).items():
            accounts.setdefault(tg, {"queued": 0}).update(ok=a.get("ok", 0), fail=a.get("fail", 0))
        for r in settings["rules"]:
            for tg in [r["tg"], *r.get("tg_alt", [])]:
                accounts.setdefault(tg, {"queued": 0})
        thr = throttle.all_status(list(accounts))   # 텔레그램 속도 제한 (계정마다)
        for tg, a in accounts.items():
            ln = self._uploading.get(tg)   # (2단계) 지금 이 계정으로 보내는 것
            a["current"] = ({"title": ln.current.get("title", ""), "phase": ln.current.get("phase", ""),
                             "elapsed": int(now - ln.started) if ln.started else 0} if ln and ln.current else None)
            a["down"] = self._is_down(tg)
            a["down_until"] = int(self._down[tg][0]) if a["down"] else 0
            a["throttle"] = thr.get(tg) or throttle.status(tg)
            a["last"] = self._acc_last.get(tg)
        now_t = time.time()
        for d in [d for d, x in self.offline.items() if now_t - x.get("last", 0) > 2 * SOURCE_RETRY_SEC + 60]:
            self.offline.pop(d, None)   # 다시 시도에서 더 끊기지 않았으면 (드라이브가 돌아옴) 표시를 지운다
        return {"queue": queue,
                "current": first, "lanes": lanes, "accounts": accounts, "encode_slots": settings["encode_slots"],
                "encoding": self._encoding,
                "poster": self.poster_job, "poster_missing": self._poster_missing(st),
                "skipped": sum(len(r.get("skipped") or {}) + sum(1 for k, n in (r.get("fails") or {}).items()
                                                                  if n >= GIVE_UP and k not in (r.get("skipped") or {}))
                               for r in st["rules"].values()),
                "last_check": self.last_check, "error": self.error,
                "offline": [{"drive": d, "path": x.get("path", ""), "since": int(x.get("since", 0)), "count": x.get("count", 0)}
                            for d, x in self.offline.items()], "off_hours": self.off_hours, "history": trim_history(st["history"]),
                "rules": {rid: {"baseline": r.get("baseline", 0), "count": len(r.get("done", []))} for rid, r in st["rules"].items()},
                "waiting": [{"title": w.get("title", k), "since": w.get("since", 0), "rule": rid, "key": k, "why": w.get("why", ""),
                             "llm": hardsub_llm.label(w.get("llm")), "llm_go": hardsub_llm.is_go(w.get("llm")),
                             "shot": self._shot_mtime(rid, k), "shot_error": (self._shot_fail.get((rid, k)) or (0, ""))[1]}
                            for rid, r in st["rules"].items() for k, w in (r.get("waiting") or {}).items()],
                "retry": [{"title": x.get("title", k), "at": x.get("at", 0), "tries": r.get("fails", {}).get(k, 0), "rule": rid, "key": k}
                          for rid, r in st["rules"].items() for k, x in (r.get("retry") or {}).items()]}

    @staticmethod
    def _shot_mtime(rule_id, key):
        try:
            return int(os.path.getmtime(_shot_path(rule_id, key)))
        except OSError:
            return 0

    def shot_file(self, rule_id, key):
        """미리 만들어 둔 장면 파일 (없으면 None - 화면 요청에서는 만들지 않는다)"""
        path = _shot_path(rule_id, key)
        return path if os.path.exists(path) else None

    def prepare_shots(self):
        """자막 기다리는 항목의 장면을 뒤에서 하나씩 미리 만든다 (이미 돌고 있으면 그대로)"""
        if self._shot_task and not self._shot_task.done():
            return self._shot_task
        self._shot_task = asyncio.ensure_future(self._prepare_shots())
        return self._shot_task

    async def _prepare_shots(self):
        while True:
            todo = [(rid, k) for rid, r in load_state()["rules"].items() for k in (r.get("waiting") or {})
                    if not os.path.exists(_shot_path(rid, k))
                    and time.time() - self._shot_fail.get((rid, k), (0, ""))[0] > SHOT_RETRY_SEC]
            if not todo:
                await self._judge_waiting()
                return
            rid, key = todo[0]
            try:
                await self.screenshot(rid, key)
                self._shot_fail.pop((rid, key), None)
            except Exception as e:   # 이 항목은 SHOT_RETRY_SEC 뒤에 다시 (다른 항목은 계속)
                self._shot_fail[(rid, key)] = (time.time(), str(e)[:200])
                log.info("자동 올리기 장면 뽑기 실패 (%s): %s", key, e)

    async def _judge_waiting(self):
        """[선택] 장면을 다 만든 자막 기다리는 항목을 LLM에게 하나씩 보여 하드섭인지 판단 (한 항목에 한 번, 실패하면 RETRY_SEC 뒤에).
        auto면 '한국어 하드섭'(확신 MIN_CONF 이상)인 것은 [지금 올리기]처럼 바로 올린다"""
        conf = common.load_settings()["hardsub_llm"]
        if hardsub_llm.ready(conf) or not self.http:
            return
        for rid, r in load_state()["rules"].items():
            for key, w in list((r.get("waiting") or {}).items()):
                v = w.get("llm") or {}
                if v and not (v.get("error") and time.time() - v.get("at", 0) > hardsub_llm.RETRY_SEC):
                    continue
                if not os.path.exists(_shot_path(rid, key)):   # (사람이 볼 장면을 먼저 만든 뒤에)
                    continue
                try:
                    shot = await self.screenshot(rid, key, strips=True)   # 장면마다 아래 25%만 이어 붙인 그림
                    v = {**await hardsub_llm.judge(self.http(), conf, shot), "at": int(time.time()), "model": conf["model"]}
                except Exception as e:  # noqa: BLE001 - 판단은 덤 (사람이 볼 수 있음)
                    v = {"error": str(e)[:200], "at": int(time.time())}
                    log.info("자동 올리기 하드섭 판단 실패 (%s): %s", w.get("title", key), e)
                state = load_state()
                cur = (state["rules"].get(rid, {}).get("waiting") or {}).get(key)
                if cur is None:   # 그사이 빠졌다
                    continue
                cur["llm"] = v
                save_state(state)
                if conf["auto"] and hardsub_llm.is_go(v):
                    log.info("자동 올리기: %s - %s → 기다리지 않고 올립니다", w.get("title", key), hardsub_llm.label(v))
                    try:
                        self.force_item(rid, key, note=hardsub_llm.label(v))
                    except ValueError:
                        pass

    async def loop(self):
        await asyncio.sleep(5)
        try:
            while True:
                st = common.load_settings()
                if any(r["enabled"] for r in st["rules"]):
                    try:
                        await self.check_all(st)
                        self.error = ""
                    except Exception as e:
                        where = source_offline(e)
                        if where:   # 폴더 규칙의 원본 드라이브가 끊김 - 알아보기 쉬운 말로
                            self.error = (f"원본 드라이브 {drive_of(where)}에 닿지 못해 새 파일을 확인하지 못했습니다 ({where}) - "
                                          "rclone 마운트·네트워크 드라이브가 연결됐는지 확인하세요. 연결되면 다음 확인 때 이어서 합니다.")
                        else:
                            self.error = str(e)
                        log.warning("자동 올리기 확인 실패: %s", self.error)
                    self.off_hours = "" if in_hours(st["hours"]) else st["hours"]
                    # 올리기는 뒤에서 (계정마다 줄) - 올리는 동안에도 새 항목 확인은 정해진 간격대로 한다
                    if not self.off_hours and (self._runner is None or self._runner.done()):
                        self._runner = asyncio.ensure_future(self.run_queue(st))
                    self.prepare_shots()   # 자막 기다리는 항목의 장면을 뒤에서 미리
                try:
                    await self._poster_retries()
                    await self.auto_tmdb()
                except Exception as e:  # noqa: BLE001 - 포스터는 덤
                    log.info("자동 올리기 포스터 다시 찾기 실패: %s", e)
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), st["interval"] * 60)
                except asyncio.TimeoutError:
                    pass
        finally:   # 서버를 끄면 돌던 줄도 멈춘다 (반쯤 올린 것은 다음에 켤 때 지우고 다시)
            for t in [self._runner, *self._lane_tasks.values(), self._poster_task]:
                if t and not t.done():
                    t.cancel()

    async def _recent(self, rule):
        cfg, src = self.plex_src(rule["plex"])
        if not src:
            raise RuntimeError("Plex 소스를 찾을 수 없습니다.")
        secs = await self.plex_json(cfg, src, "/library/sections")
        sec = next((d for d in (secs.get("MediaContainer") or {}).get("Directory") or [] if str(d.get("key")) == rule["section"]), None)
        if not sec:
            raise RuntimeError(f"Plex 라이브러리({rule['section_title'] or rule['section']})가 없습니다.")
        ptype = {"movie": 1, "show": 4}.get(sec.get("type"))
        if not ptype:
            raise RuntimeError("영화나 TV 라이브러리만 올릴 수 있습니다.")
        data = await self.plex_json(cfg, src, f"/library/sections/{rule['section']}/all",
                                    {"type": ptype, "sort": "addedAt:desc", "X-Plex-Container-Start": 0, "X-Plex-Container-Size": SCAN_SIZE})
        return [m for m in (data.get("MediaContainer") or {}).get("Metadata") or [] if m.get("ratingKey")]

    async def _scan_rule(self, rule):
        """폴더 규칙의 파일 목록 - 샤이니 규칙이면 샤이니에 묻는다"""
        if rule.get("shyni"):
            return await shyni.scan(self.http(), rule["shyni"], rule_exts(rule))
        return await folder_watch.scan(rule["folder"], rule_exts(rule))

    @staticmethod
    def _shyni_new(rule, rs, files):
        """샤이니 규칙: 기준(마지막 파일 번호) 뒤에 들어온 파일들과 알릴 말. 기준이 없거나 라이브러리를 바꿨으면 지금을 기준으로 잡는다"""
        last = max((f["mtime"] for f in files), default=0)
        if "baseline" not in rs or rs.get("shyni_src") != rule["shyni"]:
            if not files:   # 빈 기준을 잡으면 첫 스캔이 끝날 때 라이브러리 전체가 '새 파일'이 된다
                return [], "샤이니에 아직 영상이 없습니다 - 라이브러리 스캔이 끝나면 그때부터 새로 들어온 것을 올립니다"
            rs.update(baseline=int(time.time()), shyni_src=rule["shyni"], shyni_last=last)
            return [], ""
        if files and last < rs["shyni_last"]:   # 샤이니를 새로 설치해 번호가 처음부터 다시 매겨짐
            rs["shyni_last"] = last
        fresh = [f for f in files if f["mtime"] > rs["shyni_last"] and not f["missing"]]
        seen = {*(rs.get("known") or []), *(folder_watch.key_hash(k) for k in [*rs.get("done", []), *rs.get("fails", {})])}
        n = sum(folder_watch.key_hash(f["key"]) not in seen for f in fresh)
        if n > SHYNI_FLOOD:
            rs["shyni_last"] = last
            return [], f"샤이니에 한꺼번에 {n}개가 들어와 라이브러리 스캔 중으로 보고 올리지 않았습니다 (이 뒤에 들어온 것부터 올림)"
        return fresh, ""

    async def check_all(self, st=None):
        st = st or common.load_settings()
        errors = []
        # 1) 바깥(폴더·Plex)에서 목록부터 받는다 - 받는 동안 올리는 줄이 상태 파일을 고칠 수 있어서, 상태는 다 받은 뒤에 한 번에 읽고 쓴다
        got, doubt = {}, {}
        for rule in st["rules"]:
            if not rule["enabled"] or (rule.get("media") in ("youtube", "tv") and not rule.get("playlist")):   # 링크·TV 규칙은 넣어 줄 때만
                continue
            try:
                if rule.get("playlist"):
                    got[rule["id"]] = await youtube.list_playlist(rule["playlist"])
                else:
                    got[rule["id"]] = await self._scan_rule(rule) if rule["kind"] == "folder" else await self._recent(rule)
                if rule["kind"] == "folder" and not rule.get("shyni") and not rule.get("playlist") and not got[rule["id"]]:
                    doubt[rule["id"]] = await folder_watch.empty_doubt(rule["folder"])
            except folder_watch.FolderError as e:   # 이 폴더만 못 봄 - 다른 규칙은 계속
                errors.append(f"{rule['section_title']}: {e}")
            except Exception as e:
                if rule["kind"] == "folder":
                    errors.append(f"{rule['section_title']}: {e}")
                    continue
                raise
        state = load_state()
        queued = {(j["rule"], j["key"]) for j in self.queue}
        for rule in st["rules"]:
            if rule["id"] not in got:
                continue
            rs = state["rules"].setdefault(rule["id"], {"done": [], "fails": {}})
            if rule.get("playlist"):
                files = self._playlist_new(rule, rs, got[rule["id"]])
            elif rule.get("shyni"):
                files, note = self._shyni_new(rule, rs, got[rule["id"]])
                if note:
                    log.info("자동 올리기: %s: %s", rule["section_title"], note)
                    errors.append(f"{rule['section_title']}: {note}")
            elif rule["kind"] == "folder":
                files = got[rule["id"]]
                if rs.pop("shyni_src", None):   # 샤이니 규칙을 폴더 규칙으로 바꿈 - 기준을 새로 잡는다 (폴더 전체가 새 파일이 되지 않게)
                    rs.pop("baseline", None)
                if "baseline" not in rs:      # 처음: 지금 있는 파일은 올리지 않는다 (이름을 기억해 둠)
                    if not files and doubt.get(rule["id"]):
                        # 마운트가 빠졌거나 폴더를 못 읽은 것 같으면 기준을 미룬다 - 빈 기준을 잡으면 드라이브가 다시 붙을 때
                        # 폴더 전체가 '새 파일'로 줄에 들어간다
                        errors.append(f"{rule['section_title']}: {doubt[rule['id']]} - 아직 기준을 잡지 않았습니다")
                        continue
                    # 제대로 읽은 빈 폴더면 빈 기준을 잡는다 - 그래야 처음 들어온 파일이 기존 파일로 묻히지 않고 줄에 들어간다
                    rs["baseline"] = int(time.time())
                    if rule.get("upload_existing"):   # 음악 규칙: 지금 있는 곡도 올린다 (줄에는 아래에서)
                        rs["known"], rs["sigs"] = [], []
                    else:
                        rs["known"] = [folder_watch.key_hash(f["key"]) for f in files]
                        rs["sigs"] = [file_sig(f["key"], f["size"]) for f in files]
                        rs["sizes"] = {}
                        continue
                    rs["sizes"] = {f["key"]: f["size"] for f in files}
            else:
                items = got[rule["id"]]
                newest = max((int(m.get("addedAt") or 0) for m in items), default=0)
                if "baseline" not in rs:          # 처음: 지금 있는 것은 올리지 않는다
                    rs["baseline"] = newest or int(time.time())
                    continue
            done = set(rs.get("done", []))
            for key, w in list(rs.get("waiting", {}).items()):   # 자막을 기다리던 것 (목록 앞쪽에서 밀려났어도)
                if key in done:
                    rs["waiting"].pop(key, None)
                elif (rule["id"], key) not in queued:
                    self.queue.append({"rule": rule["id"], "key": key, "title": w.get("title", key), **job_keep(w)})
                    queued.add((rule["id"], key))
            now = time.time()
            for key, r in list((rs.get("retry") or {}).items()):   # 실패해서 다시 해 볼 차례가 된 것
                if key in done:
                    rs["retry"].pop(key, None)
                elif r.get("at", 0) <= now and (rule["id"], key) not in queued:
                    self.queue.append({"rule": rule["id"], "key": key, "title": r.get("title", key), **job_keep(r)})
                    queued.add((rule["id"], key))
            if rule.get("playlist"):
                for vid, title in files:   # (줄에서 지운 영상이 다시 들어오지 않게 pl_seen에 적어 둔다)
                    key = youtube.key_of(vid)
                    if key not in done and (rule["id"], key) not in queued and key not in rs.get("fails", {}):
                        youtube.save_request(rule["folder"], key, youtube.watch_url(vid), title)
                        self.queue.append({"rule": rule["id"], "key": key, "title": title or youtube.label_of(key), "manual": True})
                        queued.add((rule["id"], key))
                    rs["pl_seen"].append(vid)
                continue
            if rule["kind"] == "folder":
                self._requeue_cut(rule, rs, [f for f in got[rule["id"]] if not f.get("missing")], queued)
                self._queue_files(rule, rs, files, done, queued)
                continue
            for m in sorted(items, key=lambda x: int(x.get("addedAt") or 0)):
                key = str(m["ratingKey"])
                if int(m.get("addedAt") or 0) <= rs["baseline"] or key in done or (rule["id"], key) in queued:
                    continue
                if key in rs.get("fails", {}):   # 실패한 적이 있으면 retry(정해진 시각)로만 다시
                    continue
                self.queue.append({"rule": rule["id"], "key": key, "title": item_fields(m)["name"]})
                queued.add((rule["id"], key))
        self.last_check = int(time.time())
        save_state(state)
        self._queue_changed()
        if errors:
            raise RuntimeError(" / ".join(errors))

    @staticmethod
    def _playlist_new(rule, rs, items):
        """재생목록 기준을 잡고, 기준 뒤에 새로 들어온 영상만 재생목록 차례대로 돌려준다"""
        if "baseline" not in rs or rs.get("pl_src") != rule["playlist"]:
            rs["baseline"] = int(time.time())
            rs["pl_src"] = rule["playlist"]
            rs["pl_seen"] = [] if rule.get("upload_existing") else [vid for vid, _ in items]
        seen = set(rs.setdefault("pl_seen", []))
        return [(vid, title) for vid, title in items if vid not in seen]

    def _requeue_cut(self, rule, rs, files, queued):
        """2.5.7까지: 나눠 올리다 서버가 다시 켜지면 자기가 올린 첫 조각을 보고 '중복'으로 건너뛰어 앞부분만 채널에 남았다.
        그런 항목(이어 올리기 기록이 남아 있고 원본도 있는 것)을 다시 줄에 넣어 남은 조각을 이어 올린다"""
        have = None
        for key in list(rs.get("sending_parts") or {}):
            x = (rs.get("skipped") or {}).get(key) or {}
            if (rule["id"], key) in queued or not str(x.get("note") or "").startswith("건너뜀: 중복") or not self._cut_parts(rs, key):
                continue
            have = {f["key"] for f in files} if have is None else have
            if key not in have:   # 원본이 없으면 올려 둔 조각이라도 그대로 둔다
                continue
            rs["skipped"].pop(key)
            (rs.get("fails") or {}).pop(key, None)
            self.queue.append({"rule": rule["id"], "key": key, "title": x.get("title") or key, "again": True, **job_keep(x)})
            queued.add((rule["id"], key))
            log.info("자동 올리기: %s - 앞 조각만 올라가 있어 남은 조각을 이어 올립니다", x.get("title") or key)

    def _queue_files(self, rule, rs, files, done, queued):
        """폴더 규칙: 처음 보는 파일 중 다 올라온 것(크기가 그대로이거나 수정한 지 STABLE_SEC 지남)을 줄에"""
        known = set(rs.get("known") or [])
        sigs = set(rs.get("sigs") or [])
        sizes, now, fresh = rs.setdefault("sizes", {}), time.time(), {}
        music_rule = rule.get("media") == "music"
        # 음악은 폴더(앨범)별·파일 이름(트랙) 순서로 - 채널에도 트랙 순서대로 올라가게
        for f in sorted(files, key=(lambda x: music.sort_key(x["key"])) if music_rule else (lambda x: x["mtime"])):
            key = f["key"]
            if folder_watch.key_hash(key) in known or key in done or (rule["id"], key) in queued or key in rs.get("fails", {}):
                continue
            sig = file_sig(key, f["size"])
            if sig in sigs:   # 이미 올린(또는 처음부터 있던) 파일을 다른 폴더로 옮겼거나 경로만 바뀐 것 - 다시 올리지 않는다
                rs.setdefault("known", []).append(folder_watch.key_hash(key))
                continue
            if any((j["rule"] == rule["id"] and j.get("sig") == sig) for j in self.queue):   # 같은 파일이 두 경로에 - 하나만
                continue
            if sizes.get(key) == f["size"] or now - f["mtime"] >= folder_watch.STABLE_SEC:
                self.queue.append({"rule": rule["id"], "key": key, "sig": sig,
                                   "title": music_title(key) if music_rule else folder_watch.file_fields(key)["name"]})
                queued.add((rule["id"], key))
            else:   # 아직 올라오는 중일 수 있다 - 다음 확인 때 크기가 같으면
                fresh[key] = f["size"]
        rs["sizes"] = fresh

    async def test_latest(self, rule_id):
        """규칙 시험: 가장 최근 항목 하나를 (올린 적이 있어도) 올린다"""
        rule = next((r for r in common.load_settings()["rules"] if r["id"] == rule_id), None)
        if not rule:
            raise ValueError("없는 규칙입니다. 먼저 저장해 주세요.")
        if rule["kind"] == "folder":
            try:
                files = [f for f in await self._scan_rule(rule) if not f.get("missing")]
            except folder_watch.FolderError as e:
                raise ValueError(str(e))
            if not files:
                raise ValueError("이 폴더에 음악 파일이 없습니다." if rule.get("media") == "music" else "이 폴더에 동영상이 없습니다.")
            f = max(files, key=lambda x: x["mtime"])
            title = music_title(f["key"]) if rule.get("media") == "music" else folder_watch.file_fields(f["key"])["name"]
            self.queue.append({"rule": rule["id"], "key": f["key"], "title": title, "test": True})
            self._queue_changed()
            self.wake()
            return title
        items = await self._recent(rule)
        if not items:
            raise ValueError("이 라이브러리에 동영상이 없습니다.")
        m = items[0]
        self.queue.append({"rule": rule["id"], "key": str(m["ratingKey"]), "title": item_fields(m)["name"], "test": True})
        self._queue_changed()
        self.wake()
        return item_fields(m)["name"]

    async def screenshot(self, rule_id, key, strips=False):
        """자막을 기다리는 항목의 5분 간격 장면(5·10·15분 … 한 장으로 이어 붙임)(JPEG 경로) - 자막을 영상에 입힌 하드섭인지 사람이 보고 판단하게.
        prepare_shots가 뒤에서 하나씩 ffmpeg로 뽑아 data/plex_to_tg_shots/에 두고(화면은 만든 파일만 가져감),
        항목이 대기에서 빠지면 지운다"""
        path = _llm_shot_path(rule_id, key) if strips else _shot_path(rule_id, key)
        if os.path.exists(path):
            return path
        rule = next((r for r in common.load_settings()["rules"] if r["id"] == rule_id), None)
        if not rule or not transcode.ffmpeg_path():
            raise ValueError("장면을 뽑을 수 없습니다 (규칙이 없거나 서버에 ffmpeg가 없음).")
        if rule["kind"] == "folder":
            if folder_watch.is_remote(rule["folder"]):
                raise ValueError("rclone 원격 파일은 장면을 뽑지 않습니다 (드라이브를 mount해서 폴더로 적으면 됩니다).")
            local = folder_watch.local_path(rule["folder"], key)
            dur = folder_watch.duration(await folder_watch.probe(local))
            return await self._grab_sheet(["-i", local], dur, path, strips)
        cfg, src = self.plex_src(rule["plex"])
        if not src:
            raise ValueError("Plex 소스를 찾을 수 없습니다.")
        data = await self.plex_json(cfg, src, f"/library/metadata/{key}")
        m = ((data.get("MediaContainer") or {}).get("Metadata") or [None])[0]
        if not m:
            raise ValueError("Plex에서 항목을 찾지 못했습니다.")
        media = (m.get("Media") or [{}])[0]
        part = (media.get("Part") or [{}])[0]
        duration = (m.get("duration") or media.get("duration") or 0) / 1000
        local = str(part.get("file") or "")
        if local and os.path.isfile(local) and os.access(local, os.R_OK):
            args = ["-i", local]
        elif part.get("key"):   # Plex가 다른 컴퓨터면 Plex 주소로 (그 지점 근처만 Range로 받는다)
            args = ["-i", await self._plex_input(src, part["key"])]
        else:
            raise ValueError("Plex 항목에 파일 정보가 없습니다.")
        return await self._grab_sheet(args, duration, path, strips)

    async def _grab_sheet(self, input_args, dur, path, strips=False):
        """5분 간격 장면들(5·10·15분 …, 최대 SHOT_MAX장)을 뽑아 한 장으로 이어 붙인다 (사람이 볼 것: 4장씩 한 줄).
        strips: LLM 하드섭 판단용 - 장면마다 아래 25%(자막 자리)만 잘라 위아래로 (글자가 잘 보이게 가로 960). 하나도 못 뽑으면 ValueError"""
        times = [t for t in range(SHOT_EVERY, int(dur or 0) - 5, SHOT_EVERY)][:SHOT_MAX] if dur else [SHOT_EVERY, SHOT_EVERY * 2]
        if not times:
            times = [max(0, (dur or 0) / 2)]
        tmpd = path + ".parts"
        os.makedirs(tmpd, exist_ok=True)
        try:
            got, err = [], ""
            for t in times:
                out = os.path.join(tmpd, f"s{len(got):02d}.jpg")
                vf = "crop=iw:ih*0.25:0:ih*0.75,scale=960:-2" if strips else "scale=480:-2"
                ok, err = await self._ffmpeg("-ss", f"{t:.0f}", *input_args, "-frames:v", "1", "-vf", vf, "-q:v", "4" if strips else "5", out)
                if ok and os.path.exists(out):
                    got.append(t)
            if not got:
                raise ValueError(f"장면을 뽑지 못했습니다: {err.strip()[-200:]}")
            if len(got) == 1:
                os.replace(os.path.join(tmpd, "s00.jpg"), path)
                return path
            cols = 1 if strips else min(4, len(got))
            rows = (len(got) + cols - 1) // cols
            ok, err = await self._ffmpeg("-framerate", "1", "-i", os.path.join(tmpd, "s%02d.jpg"), "-frames:v", "1",
                                         "-vf", f"tile={cols}x{rows}:padding=4:color=black", "-q:v", "4", path + ".tmp.jpg")
            if not ok or not os.path.exists(path + ".tmp.jpg"):
                raise ValueError(f"장면을 이어 붙이지 못했습니다: {err.strip()[-200:]}")
            os.replace(path + ".tmp.jpg", path)
            return path
        finally:
            shutil.rmtree(tmpd, ignore_errors=True)

    async def _grab(self, args, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ok, err = await self._ffmpeg(*args, "-frames:v", "1", "-vf", "scale='min(960,iw)':-2", "-q:v", "4", path + ".tmp.jpg")
        if not ok or not os.path.exists(path + ".tmp.jpg"):
            raise ValueError(f"장면을 뽑지 못했습니다: {err.strip()[-200:]}")
        os.replace(path + ".tmp.jpg", path)
        return path

    def send_files(self, rule_id, keys, again=False):
        """[파일 골라 보내기] 폴더 규칙의 파일들을 직접 골라 진행 목록 끝에 넣는다 (제외 정규식·자막 기다리기는 건너뜀 - 고른 것이니).
        again: 이 채널에 이미 올린 파일(같은 파일·파일 이름·회차)도 다시 올린다. 돌려주는 값: 넣은 수"""
        rule = next((r for r in common.load_settings()["rules"] if r["id"] == rule_id), None)
        if not rule or rule["kind"] != "folder" or rule.get("media") in ("youtube", "tv"):
            raise ValueError("폴더(rclone 드라이브) 규칙을 골라 주세요.")
        exts = rule_exts(rule)
        queued = {(j["rule"], j["key"]) for j in self.queue}
        n = 0
        for key in keys or []:
            key = clean_key(key)
            if not key or os.path.splitext(key)[1].lower() not in exts:
                raise ValueError(f"올릴 수 없는 파일입니다: {key or '(빈 이름)'}")
            if (rule_id, key) in queued:
                continue
            title = music_title(key) if rule.get("media") == "music" else folder_watch.file_fields(key)["name"]
            self.queue.append({"rule": rule_id, "key": key, "title": title, "manual": True, **({"force": True} if again else {})})
            queued.add((rule_id, key))
            n += 1
        if n:
            self._queue_changed()
            self.wake()
        return n

    def force_item(self, rule_id, key, note=""):
        """자막 기다리는 항목을 기다리지 않고 지금 올린다 (자막을 영상에 입힌 하드섭처럼 자동으로 알 수 없는 경우)"""
        state = load_state()
        w = (state["rules"].get(rule_id, {}).get("waiting") or {}).pop(key, None)
        if w is None:
            raise ValueError("자막을 기다리는 항목이 아닙니다.")
        save_state(state)
        drop_shot(rule_id, key)
        job = next((j for j in self.queue if j["rule"] == rule_id and j["key"] == key), None)
        if job:
            job["force"] = True
        else:
            job = {"rule": rule_id, "key": key, "title": w.get("title", key), **job_keep(w), "force": True}
            self.queue.append(job)
        if note:   # (기록의 메모 앞에 - 왜 기다리지 않고 올렸는지)
            job["note_pre"] = note
        self._queue_changed()
        self.wake()
        return w.get("title", key)

    def no_encode_item(self, rule_id, key):
        """[인코딩 없이 올리기]: 인코딩 중이면 멈추고, 영상은 그대로 복사해(줄이기·자막 입히기 없이) 소리만 AAC·mp4로 담아,
        크면 나눠서 올린다. 아직 차례가 안 온 항목도 그렇게 표시해 둔다"""
        job = next((j for j in self.queue if j["rule"] == rule_id and j["key"] == key), None)
        if job is None:
            raise ValueError("진행 목록에 없는 항목입니다.")
        job["no_encode"] = True
        self._encode_free.set()   # (인코딩 차례를 기다리던 줄이 바로 알아채게)
        self._queue_changed()
        return job.get("title", key)

    def drop_item(self, rule_id, key):
        """자막 기다리는 항목을 올리지 않고 뺀다 (다시 들어오지 않게)"""
        state = load_state()
        rs = state["rules"].get(rule_id, {})
        w = (rs.get("waiting") or {}).pop(key, None)
        if w is None:
            raise ValueError("자막을 기다리는 항목이 아닙니다.")
        rs.setdefault("fails", {})[key] = GIVE_UP
        (rs.get("retry") or {}).pop(key, None)
        drop_shot(rule_id, key)
        self._remember_skip(rs, key, w.get("title", key), "건너뜀: 직접 뺌")
        state["history"] = trim_history([{"title": w.get("title", key), "ok": False, "note": "건너뜀: 직접 뺌", "at": int(time.time()),
                                          "key": key, "subs": "", "channel": "", "tg": self._tg_of(rule_id)}, *state["history"]])
        save_state(state)
        # 지금 올리는 중인 것은 건드리지 않는다
        self.queue = [j for j in self.queue if id(j) in self._taken or not (j["rule"] == rule_id and j["key"] == key)]
        self._queue_changed()
        return w.get("title", key)

    def _tg_of(self, rule_id):
        return next((r["tg"] for r in common.load_settings()["rules"] if r["id"] == rule_id), "")

    @staticmethod
    def _remember_skip(rs, key, title, note, sig=""):
        """취소·건너뛴 항목을 기억해 둔다 (나중에 [다시 올리기]로 고를 수 있게) - 규칙마다 KEEP_SKIPPED개까지"""
        sk = rs.setdefault("skipped", {})
        sk.pop(key, None)
        sk[key] = {"title": title, "at": int(time.time()), "note": note, **({"sig": sig} if sig else {})}
        while len(sk) > KEEP_SKIPPED:
            sk.pop(next(iter(sk)))

    def _forget(self, state, rule_id, key, title, note, sig=""):
        """다시 올리지 않게 표시하고 기록에 남긴다 (폴더 규칙은 그 파일 이름을 기억해 다시 줄에 넣지 않는다)"""
        rs = state["rules"].setdefault(rule_id, {"done": [], "fails": {}})
        rs.setdefault("fails", {})[key] = GIVE_UP
        (rs.get("retry") or {}).pop(key, None)
        (rs.get("waiting") or {}).pop(key, None)
        if "known" in rs:   # 폴더 규칙
            h = folder_watch.key_hash(key)
            if h not in rs["known"]:
                rs["known"].append(h)
        drop_shot(rule_id, key)
        self._remember_skip(rs, key, title, note, sig)
        state["history"] = trim_history([{"title": title, "ok": False, "note": note, "at": int(time.time()), "key": key,
                                          "subs": "", "channel": "", "tg": self._tg_of(rule_id)}, *state["history"]])

    def cancel_item(self, rule_id, key):
        """올릴 차례·자막 기다림·다시 시도 대기·지금 올리는 중인 항목 하나를 올리지 않는다 (다시 들어오지 않게)"""
        state = load_state()
        rs = state["rules"].get(rule_id) or {}
        job = next((j for j in self.queue if j["rule"] == rule_id and j["key"] == key), None)
        title = (job or {}).get("title") or ((rs.get("waiting") or {}).get(key) or {}).get("title") \
            or ((rs.get("retry") or {}).get(key) or {}).get("title")
        lane = next((ln for ln in self._running() if ln.current_job.get("rule") == rule_id and ln.current_job.get("key") == key), None)
        if not title and not lane:
            raise ValueError("진행 목록에 없는 항목입니다 (이미 끝났거나 빠졌을 수 있음).")
        title = title or key
        if lane:   # 지금 올리는 중: 그 계정 줄의 작업을 멈춘다 (받기·복사·인코딩·올리기 어디에서든) - 기록은 그 줄이 남긴다
            lane.cancel_req = (rule_id, key)
            if lane.job_task and not lane.job_task.done():
                lane.job_task.cancel()
            return title
        self._forget(state, rule_id, key, title, "건너뜀: 직접 취소", (job or {}).get("sig", ""))
        save_state(state)
        self.queue = [j for j in self.queue if not (j["rule"] == rule_id and j["key"] == key)]
        self._queue_changed()
        return title

    def cancel_all(self, rule_id=None):
        """진행 목록 전체(rule_id가 있으면 그 규칙만)를 취소한다 - 지금 올리는 중인 것도. 취소한 수를 돌려준다"""
        state = load_state()
        items = {}
        for j in self.queue:
            if rule_id in (None, j["rule"]):
                items[(j["rule"], j["key"])] = j["title"]
        for rid, rs in state["rules"].items():
            if rule_id not in (None, rid):
                continue
            for k, w in list((rs.get("waiting") or {}).items()) + list((rs.get("retry") or {}).items()):
                items.setdefault((rid, k), w.get("title", k))
        running = {(ln.current_job.get("rule"), ln.current_job.get("key")) for ln in self._running()}
        sigs = {(j["rule"], j["key"]): j.get("sig", "") for j in self.queue}
        n = 0
        for (rid, k), title in items.items():
            if (rid, k) in running:
                continue
            self._forget(state, rid, k, title, "건너뜀: 직접 취소 (전체 취소)", sigs.get((rid, k), ""))
            n += 1
        save_state(state)
        keep = [j for j in self.queue if (j["rule"], j["key"]) in running]
        self.queue = keep + [j for j in self.queue if j not in keep and rule_id not in (None, j["rule"])]
        self._queue_changed()
        for cur in running:   # 지금 올리는 것들 (계정마다 하나씩일 수 있다)
            if rule_id in (None, cur[0]):
                self.cancel_item(*cur)
                n += 1
        return n

    # ----- 드라마 회차 중복 막기 -----
    def _already_ep(self, rule, fields):
        """같은 작품·시즌·회차를 이 채널에 이미 올렸으면 그 까닭 (아니면 "") - 태그·확장자·해상도는 보지 않는다.
        지금 올리는 회차로 표시해 둔다 (다른 계정 줄이 같은 회차를 동시에 올리지 않게)"""
        epk = episode_key(fields)
        self._cur_ep = epk
        if not epk:
            return ""
        title = ((load_state().get("sent_eps") or {}).get(str(rule["channel"])) or {}).get(ep_label(epk))
        if title:
            return f"같은 회차를 이미 올림 ({title})"
        lookup = getattr(telegram_src, "channel_episode", None)
        if lookup:
            try:
                title = lookup(rule["tg"], int(rule["channel"]), *epk)
            except Exception:  # noqa: BLE001 - 색인을 못 보면 자동 올리기 기록만으로
                title = ""
            if title:
                return f"같은 회차가 이미 채널에 있음 ({title})"
        me = _LANE.get()
        for ln in self.lanes.values():
            if ln is not me and ln.cur_ep == epk and ln.current_job:
                return "같은 회차를 다른 계정이 지금 올리는 중"
        return ""

    def _remember_ep(self, state, rule, title):
        epk = self._cur_ep
        if not epk or not rule:
            return
        ch = state.setdefault("sent_eps", {}).setdefault(str(rule["channel"]), {})
        ch[ep_label(epk)] = title
        while len(ch) > KEEP_DONE:
            ch.pop(next(iter(ch)))

    # ----- 취소·건너뛴 항목 다시 올리기 -----
    def requeue_skipped(self, days=None, rule_id=None):
        """최근 days일(None이면 전체) 동안 취소·건너뛴 항목을 다시 줄에 넣는다. 이미 올린 같은 파일·같은 회차는 빼고 까닭을 알려 준다.
        돌려주는 값: {"queued": [제목], "excluded": [{"title", "reason"}]}"""
        st = common.load_settings()
        rules = {r["id"]: r for r in st["rules"]}
        state = load_state()
        cutoff = time.time() - days * 86400 if days else 0
        queued_keys = {(j["rule"], j["key"]) for j in self.queue}
        added, excluded = [], []
        for rid, rs in state["rules"].items():
            rule = rules.get(rid)
            if not rule or rule_id not in (None, rid):
                continue
            skipped = dict(rs.get("skipped") or {})
            if not days:   # 전체: 예전(이 기능 전)에 건너뛴 것도 - 제목·시각 기록이 없다
                for k, n in (rs.get("fails") or {}).items():
                    if n >= GIVE_UP and k not in skipped:
                        title = folder_watch.file_fields(k)["name"] if rule["kind"] == "folder" else k
                        skipped[k] = {"title": title, "at": 0, "note": ""}
            sent = ((state.get("sent_eps") or {}).get(str(rule["channel"])) or {})
            for key, x in skipped.items():
                if (x.get("at") or 0) < cutoff or (rid, key) in queued_keys:
                    continue
                title = x.get("title") or key
                reason = ""
                if key in set(rs.get("done") or []):
                    reason = "이미 올림"
                elif self._cut_parts(rs, key):   # 앞 조각만 올라가 있음 - 채널에 이름이 보여도 다 올린 것이 아니다
                    pass
                elif x.get("sig") and (state.get("sent_sigs") or {}).get(str(rule["channel"]), {}).get(x["sig"]):
                    reason = "같은 파일을 이미 올림"
                else:
                    fields = folder_watch.file_fields(key) if rule["kind"] == "folder" else {"name": title, "filename": ""}
                    epk = episode_key(fields)
                    if epk and sent.get(ep_label(epk)):
                        reason = f"같은 회차를 이미 올림 ({sent[ep_label(epk)]})"
                    elif epk and getattr(telegram_src, "channel_episode", None):
                        try:
                            got = telegram_src.channel_episode(rule["tg"], int(rule["channel"]), *epk)
                        except Exception:  # noqa: BLE001
                            got = ""
                        if got:
                            reason = f"같은 회차가 이미 채널에 있음 ({got})"
                if reason:
                    excluded.append({"title": title, "reason": reason})
                    continue
                (rs.get("fails") or {}).pop(key, None)
                (rs.get("retry") or {}).pop(key, None)
                (rs.get("skipped") or {}).pop(key, None)
                self.queue.append({"rule": rid, "key": key, "title": title, "again": True, **({"sig": x["sig"]} if x.get("sig") else {})})
                queued_keys.add((rid, key))
                added.append(title)
        save_state(state)
        self._queue_changed()
        self.wake()
        return {"queued": added, "excluded": excluded}

    def _wait_subs(self, rule, key, why=""):
        """자막이 없을 때: 기다린 지 wait_min분이 안 됐으면 Waiting (0분이면 생길 때까지 계속)"""
        w = (load_state()["rules"].get(rule["id"], {}).get("waiting") or {}).get(key)
        if not rule["wait_min"] or not w or time.time() - w.get("since", time.time()) < rule["wait_min"] * 60:
            raise Waiting(why)

    async def _duplicate(self, rule, fields, file_name):
        """채널 중복이면 그 까닭 (아니면 ""): 같은 파일(이름+크기) -> 채널에 같은 파일 이름 -> 같은 작품·시즌·회차"""
        if self._resume:   # 나눠 올리다 멈춘 것을 이어 올림 - 채널에 보이는 것은 이 항목의 앞 조각이다
            self._cur_ep = episode_key(fields)
            return ""
        dup = self._already_sent(rule, self._cur_sig)
        if dup:
            return f"이 채널에 이미 올린 파일 ({dup})"
        tm = self._cur_tmdb
        got = ((load_state().get("sent_tmdb") or {}).get(str(rule["channel"])) or {}).get(tm) if tm else ""
        if got:   # 파일 이름·릴리스가 달라도 같은 작품(TMDB 번호)을 이 채널에 이미 올림
            return f"같은 작품(TMDB {tm.split(':')[-1]})을 이미 올림 ({got})"
        refresh = getattr(telegram_src, "refresh_channel", None)   # 채널 목록을 먼저 새로 읽는다 (BookOasis Assistant)
        if refresh:
            try:
                await refresh(self.tg_for(rule["tg"]), int(rule["channel"]))
            except Exception as e:  # noqa: BLE001 - 못 읽으면 지금까지 읽은 목록·자동 올리기 기록으로
                log.info("자동 올리기: 채널 목록을 새로 읽지 못했습니다 (%s): %s", rule["channel_title"] or rule["channel"], e)
        same = getattr(telegram_src, "channel_file", None)
        if same and file_name:
            try:
                got = same(rule["tg"], int(rule["channel"]), file_name)
            except Exception:  # noqa: BLE001
                got = ""
            if got:
                return f"같은 파일 이름이 이미 채널에 있음 ({got})"
        movie = getattr(telegram_src, "channel_movie", None)
        if movie and not episode_key(fields) and fields.get("year"):   # 영화: 작품 이름 + 연도 (파일 이름·캡션 첫 줄)
            try:
                got = movie(rule["tg"], int(rule["channel"]), _name_key(fields.get("title") or fields.get("name")), str(fields["year"]))
            except Exception:  # noqa: BLE001
                got = ""
            if got:
                return f"같은 영화(이름·연도)가 이미 채널에 있음 ({got})"
        return self._already_ep(rule, fields)

    def _already_sent(self, rule, sig):
        """같은 채널에 같은 파일(이름+크기)을 이미 올렸는지 - 규칙이 둘이거나(Plex 규칙과 폴더 규칙이 같은 파일을 봄)
        같은 파일이 다른 항목으로 다시 들어온 경우. 올렸으면 그 기록 문구, 아니면 """""
        if not sig:
            return ""
        got = (load_state().get("sent_sigs") or {}).get(str(rule["channel"])) or {}
        return got.get(sig, "")

    def _remember_sent(self, rule, sig, title):
        if not sig:
            return
        state = load_state()
        ch = state.setdefault("sent_sigs", {}).setdefault(str(rule["channel"]), {})
        ch[sig] = title
        while len(ch) > KEEP_DONE:
            ch.pop(next(iter(ch)))
        save_state(state)

    def _note_sent(self, msg_id):
        """지금 올리는 항목이 채널에 보낸 메시지 id를 상태에 바로 적는다 (sending) - 다 올리기 전에 실패하거나 취소되거나
        서버가 다시 켜지면 그 메시지들을 지우고 처음부터 다시 올린다 (반쪽짜리가 채널에 남아 겹치지 않게)"""
        job = self.current_job or {}
        if not msg_id or not job:
            return
        lane = _LANE.get() or self._main
        if lane.relay:   # 임시 채널에 올린 것 - 원래 채널의 이어 올리기 기록(sending)에 넣지 않는다 (실패하면 임시 채널에서 지움)
            lane.relay_ids.append(int(msg_id))
            return
        state = load_state()
        rs = state["rules"].setdefault(job["rule"], {"done": [], "fails": {}})
        rs.setdefault("sending", {}).setdefault(job["key"], []).append(int(msg_id))
        part = (rs.get("sending_parts") or {}).get(job["key"])
        if part is not None:   # 아직 다 올리지 못한 조각의 메시지 (이어 올릴 때 이것만 지우고 그 조각부터 다시)
            part.setdefault("cur", []).append(int(msg_id))
        save_state(state)

    def _note_part(self, i, n, vid):
        """나눈 조각 i/n(과 그 자막)을 다 올렸다 - 서버가 다시 켜지면 i+1번째부터 이어 올린다 (sending_parts)"""
        job = self.current_job or {}
        if not job or n < 2 or (_LANE.get() or self._main).relay:
            return
        state = load_state()
        rs = state["rules"].setdefault(job["rule"], {"done": [], "fails": {}})
        cur = rs.setdefault("sending_parts", {}).get(job["key"]) or {}
        vids = (cur.get("vids") or [])[:i - 1] + [vid]
        rs["sending_parts"][job["key"]] = {"n": n, "done": i, "vids": vids, "cur": []}
        save_state(state)

    def _resumable(self, rule, key):
        """지난번에 나눠 올리다 멈춘 것을 이어 올릴 수 있으면 {n, done, vids} (조각을 하나라도 다 올렸을 때만)"""
        return self._cut_parts(load_state()["rules"].get(rule["id"]) or {}, key)

    @staticmethod
    def _cut_parts(rs, key):
        p = (rs.get("sending_parts") or {}).get(key) or {}
        if int(p.get("n") or 0) >= 2 and 0 < int(p.get("done") or 0) < int(p["n"]) and (rs.get("sending") or {}).get(key):
            return {"n": int(p["n"]), "done": int(p["done"]), "vids": list(p.get("vids") or []), "cur": list(p.get("cur") or [])}
        return None

    @staticmethod
    def _forget_index(rule, ids):
        """지운 메시지를 채널 목록에서도 뺀다 - 남아 있으면 다시 올릴 때 '이미 채널에 있음'으로 건너뛴다"""
        forget = getattr(telegram_src, "forget_messages", None)
        if forget and rule and rule.get("channel"):
            forget(rule["channel"], ids)

    async def _drop_partial(self, rule, key):
        """그 항목이 지난번에 반쯤 올리다 만 메시지들을 채널에서 지운다 (없으면 아무것도 안 함). 지운 수"""
        state = load_state()
        ids = ((state["rules"].get(rule["id"]) or {}).get("sending") or {}).get(key) or []
        if not ids:
            return 0
        try:
            tg = self.tg_for(rule["tg"])
            client = await tg.authorized_client()
            peer = await tg.peer(int(rule["channel"]))
            await client.delete_messages(peer, ids)
            self._forget_index(rule, ids)
        except Exception as e:  # noqa: BLE001 - 못 지워도 다음에 다시 (sending은 그대로 둔다)
            log.warning("자동 올리기: 반쯤 올린 메시지 %s개를 지우지 못했습니다 (%s): %s", len(ids), key, e)
            return 0
        state = load_state()
        ((state["rules"].get(rule["id"]) or {}).get("sending") or {}).pop(key, None)
        ((state["rules"].get(rule["id"]) or {}).get("sending_parts") or {}).pop(key, None)
        save_state(state)
        log.info("자동 올리기: 반쯤 올린 메시지 %s개를 지웠습니다 (%s)", len(ids), key)
        return len(ids)
