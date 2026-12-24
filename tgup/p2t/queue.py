# -*- coding: utf-8 -*-
"""자동 올리기 Mirror - 진행 목록 처리: 작업 줄·계정 고르기·채널별 동시 올리기·인코딩 차례 (tgup/plex_to_tg.py에서 나눔)"""
import asyncio
import contextlib
import time

from .. import folder_watch, tgaccount as telegram_src, throttle, youtube
from . import common
from .common import (
    ENCODE_BACKLOG, FLOOD_ERRORS, GIVE_UP, KEEP_DONE, Lane, MAX_TRIES, RETRY_AFTER, SOURCE_LOG_SEC, SOURCE_RETRY_SEC,
    SkipEncode, UPLOAD_GAP_SEC, Waiting, _LANE, _all_accounts, account_problem, drive_of, drop_shot, enc_cache_drop,
    in_hours, job_keep, load_state, log, save_state, source_offline, village_hold,
)
from .caption import trim_history


class MirrorQueue:
    """Mirror의 진행 목록 처리: 작업 줄·계정 고르기·채널별 동시 올리기·인코딩 차례"""

    # ----- 진행 목록 처리: 1단계(준비 - 받기·자막 판별·인코딩·나누기)는 계정과 상관없이, 2단계(텔레그램으로 보내기)에서 계정을 고른다 -----
    # 작업 줄(w1, w2 …)이 진행 목록 앞에서부터 항목을 가져가 준비하고(인코딩은 encode_slots개까지), 다 되면 _upload_slot에서
    # "놀고 있는(쉬는 중·보내는 중이 아닌) 계정" + "그 채널로 보내는 중인 것이 없음"을 함께 만족할 때 그 계정·채널을 잡아 보낸다.
    def _worker_count(self, st):
        """작업 줄 수 = 동시 인코딩 수 + 올리는 계정 수 (계정마다 하나는 보내는 중, 나머지는 준비) - 2~8"""
        accs = {a for r in st["rules"] if r["enabled"]
                for a in [r["tg"], *(_all_accounts() if r.get("tg_auto") else r.get("tg_alt") or [])]}
        return max(2, min(8, st["encode_slots"] + len(accs)))

    async def run_queue(self, st):
        """작업 줄들을 띄워 진행 목록을 처리한다 - 줄이 다 끝날 때까지(또는 올리기 시간대가 끝날 때까지) 돌고,
        도는 동안 새 항목이 들어오면 쉬던 줄도 다시 띄운다."""
        rules = {r["id"]: r for r in st["rules"]}
        try:
            while True:
                self._refresh_rules(rules)
                if not in_hours(st["hours"]):   # 정한 시간대가 끝나면 남은 것은 다음 시간대에
                    self.off_hours = st["hours"]
                # 서버 마을이 '새 작업 멈춤'(4단계 이상)이면 새 줄을 띄우지 않는다 - 돌던 줄은 마친다
                if in_hours(st["hours"]) and not village_hold() and self._takeable(rules):
                    # 일하는 줄(인코딩 차례를 기다리는 줄은 빼고)이 작업 줄 수보다 적으면 더 띄운다 - 기다리는 줄은 ENCODE_BACKLOG개까지 더
                    base = self._worker_count(st)
                    for n in range(base + ENCODE_BACKLOG):
                        if self._active_workers() >= base or not self._takeable(rules):
                            break
                        wid = f"w{n + 1}"
                        t = self._lane_tasks.get(wid)
                        if t is None or t.done():
                            self._lane_tasks[wid] = asyncio.ensure_future(self._run_lane(wid, st))
                            await asyncio.sleep(0)   # (그 줄이 항목을 가져가게)
                running = [t for t in self._lane_tasks.values() if not t.done()]
                if not running:
                    if self._takeable(rules) or not self.queue or not in_hours(st["hours"]):
                        break
                    # 남은 항목의 계정이 모두 쉬는 중 - 가장 먼저 풀리는 때까지 기다렸다가 다시
                    until = min((d[0] for d in self._down.values()), default=time.time() + 60)
                    self._queue_event.clear()
                    try:
                        await asyncio.wait_for(self._queue_event.wait(), max(5, min(600, until - time.time() + 1)))
                    except asyncio.TimeoutError:
                        pass
                    continue
                self._queue_event.clear()
                ev = asyncio.ensure_future(self._queue_event.wait())
                try:
                    # 쉬던 계정이 풀리면 그 항목도 가져가게 1분마다 다시 본다
                    await asyncio.wait([*running, ev], return_when=asyncio.FIRST_COMPLETED, timeout=60)
                finally:
                    ev.cancel()
                for t in running:   # 줄이 예외로 끝났으면 로그만 (다른 줄은 계속)
                    if t.done() and not t.cancelled() and t.exception():
                        log.warning("자동 올리기 줄 오류: %s", t.exception())
        except asyncio.CancelledError:   # 서버 끄기 - 돌던 줄도 멈춘다
            for t in self._lane_tasks.values():
                if not t.done():
                    t.cancel()
            raise

    def _active_workers(self, me=None):
        """돌고 있는 작업 줄 중 인코딩 차례를 기다리지 않는 줄 수 (항목을 잡았거나 막 띄운 줄)"""
        n = 0
        for wid, t in self._lane_tasks.items():
            ln = self.lanes.get(wid)
            if t.done() or ln is me or (ln is not None and ln.enc_wait):
                continue
            n += 1
        return n

    def _eligible(self, rule, job):
        """그 항목을 지금 준비해도 되는지: 올릴 수 있는 계정 중 쉬지 않는 계정이 하나라도 있어야 (모두 쉬면 줄을 잡고 기다리지 않게)"""
        return any(not self._is_down(a) for a in self._accounts_for(rule, job))

    @staticmethod
    def _refresh_rules(rules):
        """대기열이 도는 동안 새로 만들거나 바꾼 규칙도 다음 항목부터 쓰게 저장된 설정을 덮어쓴다 (예전엔 시작할 때 읽은 것만 써서
        새 규칙의 항목이 실패했다). 지운 규칙은 하던 대로 남겨 두고, 올리는 중인 항목은 잡을 때의 규칙을 그대로 쓴다"""
        try:
            rules.update((r["id"], r) for r in common.load_settings()["rules"])
        except Exception:  # noqa: BLE001 - 설정을 못 읽으면 알던 규칙으로 계속
            log.warning("자동 올리기: 규칙을 다시 읽지 못했습니다", exc_info=True)

    def _takeable(self, rules, skip=0):
        """아직 아무 줄도 잡지 않았고 지금 준비할 수 있는 항목이 (skip개보다) 있는지"""
        n = 0
        for j in self.queue:
            if id(j) not in self._taken and self._eligible(rules.get(j["rule"]), j):
                n += 1
                if n > skip:
                    return True
        return False

    def _waiting_accounts(self, rules, include_down=False):
        """아직 아무 줄도 잡지 않은 항목을 가져갈 수 있는 계정들 (화면·시험용). 쉬는 중인 계정은 뺀다 (include_down이면 넣음)"""
        out = []
        for j in self.queue:
            if id(j) in self._taken:
                continue
            for a in self._accounts_for(rules.get(j["rule"]), j):
                if a not in out and (include_down or not self._is_down(a)):
                    out.append(a)
        return out

    # ----- 채널별 동시 올리기 규칙 -----
    # 1) 같은 채널로는 동시에 보내지 않는다 - 텔레그램으로 보내는 동안만 그 채널을 잡는다 (받기·인코딩·나누기는 채널과 상관없이 동시에).
    # 2) 다른 줄이 처리 중인 채널이면 다른 채널의 항목을 먼저 가져간다.
    # 4) 같은 채널이면 연결 경로가 다른 계정만 같이 보낸다 - 한 계정은 그대로(직접), 두 번째는 프록시를 거치는 계정.
    @staticmethod
    def _channel_of(rule):
        return str((rule or {}).get("channel") or "")

    def _route(self, tg):
        return telegram_src.route_of(tg) if hasattr(telegram_src, "route_of") else "direct"

    def _channel_busy(self, rule, me=None):
        """다른 줄이 이 채널의 항목을 처리 중인지 (받기·인코딩·보내기 아무 단계든)"""
        ch = self._channel_of(rule)
        return bool(ch) and any(ln is not me and ln.channel == ch and ln.current_job for ln in self.lanes.values())

    def _pick_account(self, rule, job, ch, relay=False):
        """지금 보낼 계정: 올릴 수 있는 계정 중 쉬는 중·보내는 중이 아니고, 그 채널에 같은 경로(직접/프록시)가 없는 것.
        텔레그램이 속도를 늦추지 않는 계정을 먼저. 없으면 "".
        relay: 임시 채널로 올릴 때 - 경로와 상관없이 한 채널에 한 계정만 (그 임시 채널로 누가 올리는 중이면 아무도 안 됨)"""
        if relay and self._chan_routes.get(ch):
            return ""
        used = self._chan_routes.get(ch) or []
        ok = [a for a in self._accounts_for(rule, job)
              if a and not self._is_down(a) and a not in self._uploading and self._route(a) not in used]
        ok.sort(key=lambda a: throttle.throttled(a))
        return ok[0] if ok else ""

    def _live_relay(self, rule):
        """규칙의 임시 채널 - 저장된 지금 설정에서 (진행 목록을 도는 동안 바꾼 설정도 바로 쓰게, 10초 기억).
        예전엔 한 차례를 시작할 때 읽은 규칙만 써서, 밀린 항목이 계속 있으면 나중에 넣은 임시 채널이 몇 시간이고 안 쓰였다"""
        now = time.time()
        if now - self._relay_at > 10:
            try:
                self._relay_map = {r["id"]: (list(r.get("relay_channels") or ([r["relay_channel"]] if r.get("relay_channel") else [])),
                                             dict(r.get("relay_titles") or {}))
                                   for r in common.load_settings()["rules"]}
            except Exception:  # noqa: BLE001
                self._relay_map = {}
            self._relay_at = now
        rid = (rule or {}).get("id")
        if rid in self._relay_map:
            return self._relay_map[rid]
        rule = rule or {}
        chans = list(rule.get("relay_channels") or ([rule["relay_channel"]] if rule.get("relay_channel") else []))
        return chans, dict(rule.get("relay_titles") or {})

    def _relay_of(self, rule, ch, lane):
        """이 항목을 돌릴 수 있는 임시 채널들 (고른 차례대로, 없으면 []) - 나눠 올리다 멈춘 것을 이어 올릴 때는 원래 채널로
        (lane.resume은 항목을 시작할 때마다 새로 정해서 지난 항목의 값이 남지 않는다)"""
        if lane.resume:
            return []
        return [c for c in self._live_relay(rule)[0] if c and c != str(ch)]

    def relay_title(self, rule, via):
        return self._live_relay(rule)[1].get(str(via)) or str(via)

    @contextlib.asynccontextmanager
    async def _upload_slot(self, relay_ok=False):
        """2단계: 텔레그램으로 보낼 계정·채널을 함께 잡는다 - 놀고 있는 계정이 없거나 그 채널로 보내는 중이면 기다림.
        돌려주는 값: (계정, 클라이언트, 채널) - 줄에 규칙이 없으면(시험 등) (지금 계정, None, None)"""
        lane = _LANE.get() or self._main
        rule, job = lane.rule, lane.job
        ch = self._channel_of(rule)
        if not rule or not ch or job is None:
            yield lane.tg, None, None
            return
        if self._chan_cond is None:
            self._chan_cond = asyncio.Condition()
        prev = dict(self.current or {})
        waited = False
        final = ch
        async with self._chan_cond:
            self._up_waiting[lane] = (rule, job, ch, relay_ok)
            try:
                while True:
                    ch = final
                    tg, ch = self._slot_for(lane, rule, job, final, relay_ok)
                    if tg and self._better_waiter(lane, job):
                        # 진행 목록에서 더 앞에 있고 지금 바로 보낼 수 있는(원래 채널이든 임시 채널이든) 항목이 기다린다 - 그쪽이 먼저
                        tg, ch = "", final
                        self._chan_cond.notify_all()
                    if tg:
                        break
                    if not waited:
                        waited = True
                        self.current = {**prev, "phase": "올릴 계정·채널 차례 기다리는 중", "done": 0, "total": 0}
                    try:   # (쉬던 계정이 풀리는 것도 보게 30초마다)
                        await asyncio.wait_for(self._chan_cond.wait(), 30)
                    except asyncio.TimeoutError:
                        pass
            finally:
                self._up_waiting.pop(lane, None)
            route = self._route(tg)
            self._uploading[tg] = lane
            self._chan_routes.setdefault(ch, []).append(route)
            self._chan_cond.notify_all()   # (양보하고 기다리던 뒤 항목도 다른 계정·채널로 갈 수 있는지 다시 보게)
        lane.tg = tg
        lane.relay = {"to": final, "via": ch} if ch != final else None
        lane.relay_ids = []
        try:
            gap = UPLOAD_GAP_SEC - (time.time() - self._acc_sent.get(tg, 0))
            if gap > 0:   # 이 계정이 방금 다른 것을 보냈으면 조금 쉬고 (요청 제한에 덜 걸리게)
                await asyncio.sleep(gap)
            acc = self.tg_for(tg)
            client = await acc.authorized_client()
            peer = await acc.peer(int(ch))
            yield tg, client, peer
        finally:
            lane.relay = None
            self._acc_sent[tg] = time.time()
            async with self._chan_cond:
                self._uploading.pop(tg, None)
                used = self._chan_routes.get(ch) or []
                if route in used:
                    used.remove(route)
                if not used:
                    self._chan_routes.pop(ch, None)
                self._chan_cond.notify_all()

    def _slot_for(self, lane, rule, job, ch, relay_ok):
        """(계정, 채널) - 원래 채널로 보낼 계정이 있으면 그것, 없고 임시 채널이 있으면 놀고 있는 계정으로 임시 채널, 아니면 ("", ch)"""
        tg = self._pick_account(rule, job, ch)
        if tg or not relay_ok:
            return tg, ch
        for via in self._relay_of(rule, ch, lane):   # 비어 있는(아무도 올리지 않는) 임시 채널 중 첫 것
            tg = self._pick_account(rule, job, via, relay=True)
            if tg:
                return tg, via
        return "", ch

    def _better_waiter(self, lane, job):
        """올릴 차례를 기다리는 다른 줄 중 진행 목록에서 더 앞에 있고 지금 바로 보낼 수 있는 것이 있나 (임시 채널로 갈 수 있는 것도)
        (앞 항목이 그 채널·계정으로 못 가는 동안에는 뒤 항목이 먼저 간다)"""
        me = self._job_prio(job)
        for ln, (r, j, c, relay_ok) in list(self._up_waiting.items()):
            if ln is not lane and self._job_prio(j) < me and self._slot_for(ln, r, j, c, relay_ok)[0]:
                return True
        return False

    def _next_job(self, rules, me=None):
        """작업 줄이 가져갈 다음 항목 - 진행 목록 앞에서부터. 먼저 다른 줄이 처리하지 않는 채널의 항목, 없으면 같은 채널의 항목
        (준비는 하고, 보내기는 _upload_slot에서 차례로). 올릴 계정이 모두 쉬는 중인 항목은 건너뛴다"""
        for share in (False, True):
            for j in self.queue:
                if id(j) in self._taken:
                    continue
                rule = rules.get(j["rule"])
                if not self._eligible(rule, j) and rule:
                    continue
                if not share and self._channel_busy(rule, me):
                    continue
                return j
        return None

    async def _run_lane(self, wid, st):
        lane = self.lanes.setdefault(wid, Lane(""))
        _LANE.set(lane)   # 이 작업(과 그 안에서 만든 작업·스레드)의 self.current 등은 이 줄의 것
        rules = {r["id"]: r for r in st["rules"]}
        try:
            while in_hours(st["hours"]):
                if self._active_workers(lane) >= self._worker_count(st):   # (기다리던 줄들이 다시 일하면 넘치는 줄은 그만)
                    break
                self._refresh_rules(rules)
                job = self._next_job(rules, lane)
                if job is None:
                    break
                self._taken.add(id(job))
                rule = rules.get(job["rule"])
                # 준비(1단계)는 쉬지 않는 첫 계정으로 (채널 정보·중복 확인 등 읽기만) - 보낼 계정은 2단계에서 다시 고른다
                lane.tg = next((a for a in self._accounts_for(rule, job) if not self._is_down(a)), (rule or {}).get("tg", ""))
                lane.channel, lane.rule = self._channel_of(rule), rule
                try:
                    await self._run_job(lane, job, rule, st)
                finally:
                    self._taken.discard(id(job))
                    if lane.tg:
                        throttle.stopped(lane.tg)
                    lane.channel, lane.rule = "", None
        finally:
            lane.current = lane.current_job = lane.job = None
            lane.cur_ep = None

    async def _run_job(self, lane, job, rule, st):
        ok, note, waiting, offline = False, "", False, None
        no_retry = False   # 다시 해도 안 되는 실패 (유튜브 로그인 요구 등) - 바로 그만두고 알린다
        wait_why = ""
        lane.begin()
        if rule and lane.tg and lane.tg != rule["tg"]:   # 다른 계정이 이어 올림 - 그 계정으로 (채널은 같음)
            rule = {**rule, "tg": lane.tg}
        while True:   # 텔레그램 요청 제한이면 이 계정만 기다렸다가 같은 것을 처음부터 다시
            lane.current_job, lane.subs_label = {"rule": job["rule"], "key": job["key"], "tg": lane.tg}, ""
            lane.job, lane.cur_sig, lane.cur_ep = job, "", None
            lane.cur_tmdb = ""
            cancelled = False
            lane.cancel_req = None
            lane.resume = None
            if rule:
                # 지난번(서버가 다시 켜지기 전 등)에 반쯤 올린 것: 나눈 조각을 하나라도 다 올렸으면 그 다음 조각부터 이어서,
                # 아니면 지우고 처음부터
                lane.resume = self._resumable(rule, job["key"])
                if lane.resume:
                    log.info("자동 올리기: %s - 나눈 %d조각 중 %d조각을 이미 올림, %d번째부터 이어 올립니다",
                             job["title"], lane.resume["n"], lane.resume["done"], lane.resume["done"] + 1)
                else:
                    await self._drop_partial(rule, job["key"])
            if not rule:
                break
            try:
                lane.job_task = asyncio.ensure_future(self.upload(rule, job["key"], st["max_gb"], test=job.get("test") or job.get("force")))
                note = await lane.job_task
                ok = True
            except asyncio.CancelledError:
                if lane.cancel_req != (job["rule"], job["key"]):   # 직접 취소가 아니면 (서버 끄기 등) 그대로 멈춘다
                    if lane.job_task and not lane.job_task.done():
                        lane.job_task.cancel()
                    raise
                cancelled = True
            except Waiting as wt:
                waiting, wait_why = True, str(wt)
            except Exception as e:
                problem = account_problem(e)
                if problem and self._hand_over(lane, job, rule, problem):   # 다른 계정이 이어 올린다
                    lane.job_task = None
                    await self._drop_partial(rule, job["key"])
                    lane.current = lane.current_job = None
                    lane.cur_ep = None
                    return
                wait = getattr(e, "seconds", None) if type(e).__name__ in FLOOD_ERRORS else None
                if wait:
                    # 텔레그램이 이 계정에 기다리라고 함(FLOOD_WAIT_X): 이 계정만 그 시간 쉬고, 항목은 진행 목록 제자리에 둔다 -
                    # 그동안 다른 계정은 (제한 없는) 다른 항목·채널을 먼저 올리고, 쉬는 시간이 끝나면 이 계정이 이어서 가져간다
                    wait = min(int(wait) + 1, 3600)
                    lane.flood_until = time.time() + wait
                    self._down[lane.tg] = (lane.flood_until, f"텔레그램 요청 제한 FLOOD_WAIT {wait}초")
                    log.info("자동 올리기: 텔레그램 요청 제한 %s초 (계정 %s) - 이 계정만 쉬고 다른 계정·채널을 먼저 올립니다 (%s)",
                             wait, lane.tg, job["title"])
                    lane.job_task = None
                    await self._drop_partial(rule, job["key"])
                    lane.current = lane.current_job = None
                    lane.cur_ep = None
                    self._queue_changed()   # 다른 계정 줄이 바로 다른 항목을 가져가게
                    return
                note = str(e) or type(e).__name__
                no_retry = isinstance(e, youtube.LoginRequired)
                where = source_offline(e)
                if where:   # 원본 드라이브가 끊김 - 실패로 세지 않고 몇 분 뒤 다시 (같은 드라이브 경고는 30분에 한 번)
                    offline = where
                else:
                    log.warning("자동 올리기 실패 (%s): %s", job["title"], note)
            break
        lane.job_task = None
        if rule and not ok:   # 실패·취소·자막 기다림: 반쯤 올린 것은 지운다 (다시 올릴 때 겹치지 않게)
            await self._drop_partial(rule, job["key"])
        self.queue = [j for j in self.queue if j is not job]
        self._queue_changed()
        elapsed, times = lane.summary()
        lane.current = lane.current_job = None
        state = load_state()
        tg = lane.tg or (rule or {}).get("tg", "")
        if (rule or {}).get("media") == "youtube" and cancelled:   # 유튜브: 받아 둔 것은 지운다
            youtube.cleanup(rule["folder"], job["key"], youtube.find_file(rule["folder"], job["key"]))
        if cancelled:   # 올리던 중에 직접 취소
            enc_cache_drop(job["rule"], job["key"])
            self._forget(state, job["rule"], job["key"], job["title"], "건너뜀: 올리던 중 직접 취소", job.get("sig", ""))
            save_state(state)
            lane.cancel_req = None
            lane.cur_ep = None
            return
        rs = state["rules"].setdefault(job["rule"], {"done": [], "fails": {}})
        if offline:   # 원본 드라이브가 끊김: 실패 횟수·기록에 남기지 않고 SOURCE_RETRY_SEC 뒤에 다시 (드라이브가 돌아오면 이어서)
            drive = drive_of(offline)
            now = time.time()
            first = drive not in self.offline
            if first or now - self.offline[drive].get("logged", 0) >= SOURCE_LOG_SEC:
                log.warning("자동 올리기: 원본 드라이브 %s에 닿지 못합니다 (%s) - 드라이브(rclone 마운트·네트워크 드라이브)가 "
                            "연결됐는지 확인하세요. %d분마다 다시 시도하며 실패로 세지 않습니다.", drive, offline, SOURCE_RETRY_SEC // 60)
                logged = now
            else:
                logged = self.offline[drive].get("logged", 0)
            self.offline[drive] = {"since": (self.offline.get(drive) or {}).get("since", now), "path": offline, "logged": logged,
                                   "last": now, "count": (self.offline.get(drive) or {}).get("count", 0) + 1}
            rs.setdefault("retry", {})[job["key"]] = {"title": job["title"], "at": int(now) + SOURCE_RETRY_SEC, **job_keep(job)}
            save_state(state)
            lane.cur_ep = None
            return
        if waiting:   # 자막이 생길 때까지 (기록에는 남기지 않고 상태의 "자막 기다리는 중"에)
            rs.setdefault("waiting", {}).setdefault(job["key"], {"title": job["title"], "since": int(time.time()), **job_keep(job)})["why"] = wait_why
            save_state(state)
            lane.cur_ep = None
            return
        if (rs.get("waiting") or {}).pop(job["key"], None) is not None:
            drop_shot(job["rule"], job["key"])   # 대기에서 빠졌으면 판단용 장면도
        fails = rs.setdefault("fails", {})
        retry = rs.setdefault("retry", {})
        if ok and note.startswith("건너뜀"):   # 너무 큰 파일 / 이미 올린 파일·회차 - 다시 시도하지 않는다 ([다시 올리기]로 고를 수 있게 기억)
            ok = False
            fails[job["key"]] = GIVE_UP
            retry.pop(job["key"], None)
            self._remember_skip(rs, job["key"], job["title"], note, job.get("sig", ""))
        elif ok:
            (rs.get("sending") or {}).pop(job["key"], None)   # 다 올렸다 - 지울 것 없음
            (rs.get("sending_parts") or {}).pop(job["key"], None)
            if lane.cur_sig and rule and not job.get("test"):
                ch = state.setdefault("sent_sigs", {}).setdefault(str(rule["channel"]), {})
                ch[lane.cur_sig] = job["title"]
            if not job.get("test"):
                self._remember_ep(state, rule, job["title"])
                if lane.cur_tmdb and rule:   # 같은 작품(TMDB)을 다른 파일로 다시 올리지 않게
                    tch = state.setdefault("sent_tmdb", {}).setdefault(str(rule["channel"]), {})
                    tch[lane.cur_tmdb] = job["title"]
                    while len(tch) > KEEP_DONE:
                        tch.pop(next(iter(tch)))
            rs["done"] = [*rs.get("done", []), job["key"]][-KEEP_DONE:]
            if (rule or {}).get("kind") == "folder":   # 폴더 규칙은 올린 파일 이름을 따로 끝까지 기억 (done은 최근 것만)
                rs.setdefault("known", []).append(folder_watch.key_hash(job["key"]))
                if job.get("sig"):   # 이름+크기도 (옮겨도 다시 올리지 않게)
                    rs.setdefault("sigs", []).append(job["sig"])
            fails.pop(job["key"], None)
            retry.pop(job["key"], None)
            (rs.get("skipped") or {}).pop(job["key"], None)
        elif not job.get("test"):
            # 실패: 10분 -> 30분 -> 2시간 뒤에 다시 (3번까지). Plex 최근 목록에서 밀려나도 retry에 남아 있어서 다시 한다
            n = fails[job["key"]] = MAX_TRIES + 1 if no_retry else min(fails.get(job["key"], 0), MAX_TRIES) + 1
            if no_retry:
                retry.pop(job["key"], None)
                note += (" (다시 시도하지 않음)" if youtube.is_x(job["key"]) else
                         " (다시 시도하지 않음 - 쿠키를 넣은 뒤 [유튜브·X 보내기]에서 다시 넣어 주세요)")
            elif n <= MAX_TRIES:
                wait = RETRY_AFTER[min(n, len(RETRY_AFTER)) - 1]
                retry[job["key"]] = {"title": job["title"], "at": int(time.time()) + wait, **job_keep(job)}
                note += f" (다시 시도 {n}/{MAX_TRIES}: {wait // 60}분 뒤)"
            else:
                retry.pop(job["key"], None)
                note += f" (다시 시도 {MAX_TRIES}번 모두 실패 - 그만둠)"
                if (rule or {}).get("media") == "youtube":   # 그만둠 - 받아 둔 것은 지운다
                    youtube.cleanup(rule["folder"], job["key"], youtube.find_file(rule["folder"], job["key"]))
        acct = state.setdefault("accounts", {}).setdefault(tg, {"ok": 0, "fail": 0})
        acct["ok" if ok else "fail"] = acct.get("ok" if ok else "fail", 0) + 1
        if ok or (fails.get(job["key"], 0) >= GIVE_UP):   # 다 올렸거나(건너뜀 포함) 그만둠 - 남겨 둔 인코딩 결과는 지운다
            enc_cache_drop(job["rule"], job["key"])
        if job.get("note_pre") and ok:   # 왜 기다리지 않고 올렸는지 (LLM 하드섭 판단 등)
            note = f"{job['note_pre']}, {note}" if note else job["note_pre"]
        state["history"] = trim_history([{"title": job["title"], "ok": ok, "note": note, "at": int(time.time()), "key": job["key"],
                                          "subs": lane.subs_label if ok else "", "channel": (rule or {}).get("channel_title", ""),
                                          "tg": tg, "rule": job["rule"], "elapsed": elapsed, "times": times,
                                          "started": int(lane.started), "queued_at": job.get("added", 0),
                                          **({"again": True} if job.get("again") else {}),
                                          **({"handover": job["avoid"]} if job.get("avoid") else {})}, *state["history"]])
        save_state(state)
        lane.last_done = {"title": job["title"], "ok": ok, "at": int(time.time()), "elapsed": elapsed}
        if tg:
            self._acc_last[tg] = lane.last_done
        lane.cur_ep = None

    def _hand_over(self, lane, job, rule, problem):
        """계정 탓인 오류: 이 계정을 (필요하면) 쉬게 하고 그 항목을 다른 계정에 넘긴다. 넘길 계정이 없으면 False (보통 실패로)"""
        rest, why = problem
        if rest:
            self._down[lane.tg] = (time.time() + rest, why)
        if job.get("pin") == lane.tg:
            job.pop("pin", None)   # 직접 고른 계정이 문제면 규칙의 계정들로
        rules = {r["id"]: r for r in common.load_settings()["rules"]}
        base = rules.get(job["rule"])
        if not base:
            return False
        avoid = list(dict.fromkeys([*(job.get("avoid") or []), lane.tg]))
        left = [a for a in [base["tg"], *base.get("tg_alt", [])] if a not in avoid]
        if not left:
            job.pop("avoid", None)   # 다 써 봤다 - 다음에는 처음부터 다시 고른다
            return False
        job["avoid"] = avoid
        self._queue_changed()   # 자리는 그대로 - 다른 계정 줄이 가져간다
        log.info("자동 올리기: %s - 계정 %s에서 %s → 다른 계정(%s)에 넘김", job["title"], lane.tg, why, ", ".join(left))
        state = load_state()
        state["history"] = trim_history([{"title": job["title"], "ok": False, "note": f"다른 계정에 넘김: {why}", "at": int(time.time()),
                                          "key": job["key"], "subs": "", "channel": (rule or {}).get("channel_title", ""),
                                          "tg": lane.tg, "rule": job["rule"], "handed": True,
                                          "elapsed": int(time.time() - lane.started) if lane.started else 0}, *state["history"]])
        save_state(state)
        lane.cancel_req = None
        return True

    # ----- 진행 목록 손보기 (순서 바꾸기 · 계정 고르기) -----
    def move_item(self, rule_id, key, where):
        """올릴 차례인 항목의 자리를 바꾼다: up / down / top / bottom (지금 올리는 중인 것은 그대로)"""
        i = next((n for n, j in enumerate(self.queue) if j["rule"] == rule_id and j["key"] == key), None)
        if i is None:
            raise ValueError("진행 목록에 없는 항목입니다.")
        job = self.queue[i]
        if id(job) in self._taken:
            raise ValueError("지금 올리는 중인 항목은 옮길 수 없습니다.")
        free = [n for n, j in enumerate(self.queue) if id(j) not in self._taken]   # 옮길 수 있는 자리들
        pos = free.index(i)
        target = {"up": max(0, pos - 1), "down": min(len(free) - 1, pos + 1), "top": 0, "bottom": len(free) - 1}.get(where)
        if target is None:
            raise ValueError("where는 up, down, top, bottom 중 하나입니다.")
        if target != pos:
            rest = [j for j in self.queue if j is not job]
            anchor = self.queue[free[target]]
            k = rest.index(anchor) + (1 if target > pos else 0)
            self.queue = rest[:k] + [job] + rest[k:]
            self._queue_changed()
        return job["title"]

    def assign_item(self, rule_id, key, tg):
        """그 항목을 올릴 계정을 직접 고른다 (tg ""이면 규칙대로 - 놀고 있는 계정). 다시 시도 대기 중인 것이면 바로 줄에"""
        job = next((j for j in self.queue if j["rule"] == rule_id and j["key"] == key), None)
        if job is not None and id(job) in self._taken:
            raise ValueError("지금 올리는 중인 항목입니다 - 취소한 뒤 다시 올리거나 끝나기를 기다려 주세요.")
        if job is None:
            state = load_state()
            rs = state["rules"].get(rule_id) or {}
            r = (rs.get("retry") or {}).get(key)
            if r is None:
                raise ValueError("진행 목록에 없는 항목입니다.")
            r["at"] = 0
            save_state(state)
            job = {"rule": rule_id, "key": key, "title": r.get("title", key), **job_keep(r)}
            self.queue.append(job)
        if tg:
            job["pin"] = tg
            job["avoid"] = [a for a in job.get("avoid") or [] if a != tg]
            self._down.pop(tg, None)   # 직접 고른 계정은 쉬던 중이어도 바로 써 본다
        else:
            job.pop("pin", None)
        self._queue_changed()
        self.wake()
        return job["title"]

    def _job_prio(self, job):
        """진행 목록에서의 자리 (앞일수록 작음) - 인코딩 차례·올릴 차례를 먼저 들어온 항목부터 주는 데 쓴다. 목록에 없으면 맨 뒤"""
        if job is not None:
            for i, j in enumerate(self.queue):
                if j is job:
                    return i
        return len(self.queue) + 1

    async def _encode_slot(self):
        """인코딩 차례 - 동시에 encode_slots개까지 (계정 줄이 여럿이어도 CPU를 다 쓰지 않게).
        자리가 나면 기다리는 항목 중 진행 목록에서 앞에 있는 것부터 (먼저 확인한 쪽이 가져가 오래 기다린 항목이 밀리지 않게)"""
        lane = _LANE.get() or self._main
        self._enc_waiting.add(lane)
        try:
            while True:
                if (lane.job or {}).get("no_encode") and not self._copy_run:
                    raise SkipEncode()
                free = common.load_settings()["encode_slots"] - self._encoding
                if free > 0:
                    me = self._job_prio(lane.job)
                    ahead = sum(1 for ln in self._enc_waiting if ln is not lane and self._job_prio(ln.job) < me)
                    if ahead < free:
                        break
                if not lane.enc_wait:   # 이 줄은 작업 줄 수에서 빠진다 - 그동안 다른 줄이 다음 항목을 처리하게 깨운다
                    lane.enc_wait = True
                    self._queue_event.set()
                self._set_phase(f"인코딩 차례 기다리는 중 (동시에 {common.load_settings()['encode_slots']}개까지 - 앞 인코딩이 끝나면, 진행 목록 순서대로)")
                self._encode_free.clear()
                try:
                    await asyncio.wait_for(self._encode_free.wait(), 5)
                except asyncio.TimeoutError:
                    pass
        finally:
            self._enc_waiting.discard(lane)
            lane.enc_wait = False
        self._encoding += 1

    def _encode_done(self):
        self._encoding = max(0, self._encoding - 1)
        self._encode_free.set()
