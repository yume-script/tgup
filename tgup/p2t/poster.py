# -*- coding: utf-8 -*-
"""자동 올리기 Mirror - TMDB 포스터 (폴더 규칙 - Plex 정보가 없는 rclone 업로드) (tgup/plex_to_tg.py에서 나눔)"""
import asyncio
import time

from .. import compat as config_store, tgaccount as telegram_src
from . import common
from .common import AUTO_TMDB_MAX, AUTO_TMDB_MISS, AUTO_TMDB_SEC, POSTER_RETRY, load_state, log, save_state


class MirrorPoster:
    """Mirror의 TMDB 포스터 (폴더 규칙 - Plex 정보가 없는 rclone 업로드)"""

    # ----- TMDB 포스터 (폴더 규칙 - Plex 정보가 없는 rclone 업로드) -----
    @staticmethod
    def _tmdb_key(tg_id):
        get = getattr(config_store, "get_source", None)
        if not get:
            return ""
        cfg = config_store.load()
        key = str((get(cfg, tg_id) or {}).get("tmdb_key") or "").strip()
        if not key:   # 계정이 여럿이면 TMDB 키는 한 곳에만 넣어도 되게 (다른 텔레그램 소스의 키)
            key = next((str(s.get("tmdb_key")).strip() for s in cfg.get("sources", []) if s.get("type") == "telegram" and s.get("tmdb_key")), "")
        return key

    @staticmethod
    def _poster_on():
        """텔레그램 화면의 작품 정보 저장소가 있을 때만 (BookOasis Assistant에는 없다)"""
        return getattr(telegram_src, "KEEP_PLEX_META", True) and hasattr(telegram_src, "meta_target_for")

    async def _lookup_poster(self, tg_id, tgt, force=False):
        """작품 하나를 TMDB에서 찾아 텔레그램 화면의 작품 정보 저장소(meta 표)에 넣는다.
        돌려주는 값: "ok" / "cached"(이미 찾아 둠 - 같은 드라마의 다른 회차, 직접 고른 것) / 못 찾은 까닭"""
        hit = telegram_src.meta_get(tg_id, tgt["mkey"])
        if hit and (hit["manual"] or (hit["data"] and not force)):
            return "cached"
        key = self._tmdb_key(tg_id)
        if not key:
            return "TMDB 키 없음 (설정 > 소스 > 텔레그램)"
        from . import tmdb
        api = tmdb.Tmdb(self.http(), key)
        try:
            tid = await api.find(tgt["kind"], tgt["titles"], tgt.get("year") or "")
            data = await api.details(tgt["kind"], tid) if tid else None
        except Exception as e:  # noqa: BLE001 - 연결 실패·키 오류 등은 나중에 다시
            return f"TMDB 오류: {e}"[:200]
        if not data:
            return "TMDB에서 못 찾음"
        telegram_src.meta_put(tg_id, tgt["mkey"], tgt["kind"], tid, data)
        return "ok"

    def _poster_note(self, tg_id, tgt, title, err):
        """못 찾은 포스터를 기억해 POSTER_RETRY 간격으로 다시 찾는다 (다 해도 못 찾으면 '포스터 못 찾음'에 남겨 직접 고르게)"""
        state = load_state()
        posters = state.setdefault("posters", {})
        k = f"{tg_id}|{tgt['mkey']}"
        p = posters.get(k) or {"tg": tg_id, "mkey": tgt["mkey"], "kind": tgt["kind"], "titles": tgt.get("titles") or [],
                               "year": tgt.get("year") or "", "title": title, "tries": 0}
        p["tries"] = p.get("tries", 0) + 1
        p["error"] = err
        p["gave_up"] = p["tries"] > len(POSTER_RETRY)
        p["at"] = 0 if p["gave_up"] else int(time.time()) + POSTER_RETRY[p["tries"] - 1]
        posters[k] = p
        while len(posters) > 1000:
            posters.pop(next(iter(posters)))
        save_state(state)

    def _poster_found(self, tg_id, mkey):
        state = load_state()
        if (state.get("posters") or {}).pop(f"{tg_id}|{mkey}", None) is not None:
            save_state(state)

    @staticmethod
    def _poster_missing(state):
        return [{k: p.get(k) for k in ("tg", "mkey", "kind", "title", "titles", "year", "tries", "error", "at", "gave_up")}
                for p in list((state.get("posters") or {}).values())[-100:]]

    async def _find_poster(self, rule, title, file_name):
        """올린 영상의 작품 포스터를 찾아 둔다. 기록에 붙일 짧은 문구 (BookOasis Assistant 등 저장소가 없으면 "")"""
        if not self._poster_on():
            return ""
        tgt = telegram_src.meta_target_for(title, file_name)
        if not tgt:
            return ""
        res = await self._lookup_poster(rule["tg"], tgt)
        if res in ("ok", "cached"):
            self._poster_found(rule["tg"], tgt["mkey"])
            return "포스터 찾음 (TMDB)" if res == "ok" else ""
        self._poster_note(rule["tg"], tgt, title, res)
        return f"포스터 못 찾음 ({res}) - 나중에 다시 찾음"

    async def _poster_retries(self):
        """다시 찾을 차례가 된 포스터 (loop가 확인할 때마다, 한 번에 20개까지)"""
        if not self._poster_on():
            return
        now = time.time()
        due = [p for p in (load_state().get("posters") or {}).values() if not p.get("gave_up") and (p.get("at") or 0) <= now][:20]
        for p in due:
            res = await self._lookup_poster(p["tg"], p)
            if res in ("ok", "cached"):
                self._poster_found(p["tg"], p["mkey"])
            else:
                self._poster_note(p["tg"], p, p.get("title") or p["mkey"], res)

    async def auto_tmdb(self, force=False):
        """텔레그램 채널에 들어온 영상 중 작품 정보(TMDB)가 아직 없는 것을 찾아 둔다 - 예전엔 영상을 한 번 열어 보거나
        [정보 고치기]를 해야 목록 카드에 포스터가 붙었다 (다른 프로그램·자동 올리기로 올린 mp4 등). 찾은 수"""
        if not self._poster_on() or not hasattr(telegram_src, "tmdb_targets"):
            return 0
        now = time.time()
        if not force and now - self._auto_tmdb_at < AUTO_TMDB_SEC:
            return 0
        self._auto_tmdb_at = now
        found = tried = 0
        for s in config_store.load().get("sources", []):
            if s.get("type") != "telegram" or not self._tmdb_key(s.get("id")):
                continue
            try:
                chans = [int(c) for c in getattr(self.tg_for(s["id"]), "channels", None) or []]
            except Exception:  # noqa: BLE001 - 지운 소스 등
                continue
            for ch in chans:
                sig = await asyncio.to_thread(telegram_src.channel_sig, s["id"], ch) if hasattr(telegram_src, "channel_sig") else None
                if sig and self._tmdb_done.get((s["id"], ch)) == sig and not force:
                    continue
                left = False
                for t in await asyncio.to_thread(telegram_src.tmdb_targets, s["id"], ch):
                    if t["have"] or t["manual"] or (t["fetched"] and now - t["fetched"] < AUTO_TMDB_MISS):
                        continue
                    if tried >= AUTO_TMDB_MAX:
                        left = True
                        break
                    tried += 1
                    res = await self._lookup_poster(s["id"], t)
                    if res == "ok":
                        found += 1
                    elif res == "TMDB에서 못 찾음":   # 못 찾은 것도 적어 두어 AUTO_TMDB_MISS 뒤에 다시
                        telegram_src.meta_put(s["id"], t["mkey"], t["kind"], None, None)
                    elif res.startswith("TMDB 오류"):
                        left = True
                        break
                    await asyncio.sleep(0.25)   # TMDB에 너무 빨리 묻지 않게
                if not left and sig:
                    self._tmdb_done[(s["id"], ch)] = sig
                if tried >= AUTO_TMDB_MAX:
                    self._auto_tmdb_at = now - AUTO_TMDB_SEC + 120   # 남은 것은 2분 뒤에 이어서
                    return found
        if found:
            log.info("텔레그램 작품 정보: %d개를 TMDB에서 찾아 두었습니다", found)
        return found

    def start_poster_backfill(self, rule_id=None):
        """[포스터 복구] 폴더 규칙 채널에서 포스터(작품 정보)가 없는 영상의 작품을 한꺼번에 찾는다 (뒤에서). 진행은 status의 poster"""
        if not self._poster_on():
            raise ValueError("이 프로그램에는 텔레그램 화면이 없어 포스터를 둘 곳이 없습니다.")
        if self._poster_task and not self._poster_task.done():
            return self.poster_job
        chans = sorted({(r["tg"], int(r["channel"])) for r in common.load_settings()["rules"]
                        if r["kind"] == "folder" and r.get("media") not in ("music", "youtube", "tv") and rule_id in (None, r["id"])})
        if not chans:
            raise ValueError("rclone(폴더) 규칙이 없습니다.")
        self.poster_job = {"running": True, "done": 0, "total": 0, "found": 0, "missing": 0, "error": ""}
        self._poster_task = asyncio.ensure_future(self._poster_backfill(chans))
        return self.poster_job

    async def _poster_backfill(self, chans):
        job = self.poster_job
        try:
            todo = []
            for tg_id, ch in chans:
                for t in await asyncio.to_thread(telegram_src.tmdb_targets, tg_id, ch):
                    if not t["have"] and not t["manual"]:
                        todo.append((tg_id, t))
            job["total"] = len(todo)
            for tg_id, t in todo:
                res = await self._lookup_poster(tg_id, t, force=True)
                if res in ("ok", "cached"):
                    job["found"] += 1
                    self._poster_found(tg_id, t["mkey"])
                else:
                    job["missing"] += 1
                    self._poster_note(tg_id, t, (t.get("titles") or [t["mkey"]])[0], res)
                    if res.startswith("TMDB 키 없음"):
                        job["error"] = res
                        break
                job["done"] += 1
                await asyncio.sleep(0.25)   # TMDB에 너무 빨리 묻지 않게
        except Exception as e:  # noqa: BLE001
            job["error"] = str(e)[:200]
            log.warning("자동 올리기 포스터 복구 실패: %s", e)
        finally:
            job["running"] = False

    async def search_poster(self, tg_id, kind, query, year=""):
        """[포스터 고르기] TMDB 검색 결과 (가벼운 모양)"""
        key = self._tmdb_key(tg_id)
        if not key:
            raise ValueError("TMDB 키가 없습니다 (설정 > 소스 > 텔레그램).")
        from . import tmdb
        try:
            res = await tmdb.Tmdb(self.http(), key).search("tv" if kind == "tv" else "movie", query, year)
        except tmdb.TmdbError as e:
            raise ValueError(str(e))
        return [{k: v for k, v in r.items() if k != "_raw"} for r in res[:20]]

    async def set_poster(self, tg_id, mkey, kind, tmdb_id):
        """[포스터 고르기] 고른 작품으로 정한다 (직접 고른 것 - 자동으로 다시 찾지 않음). tmdb_id 0이면 '정보 없음'으로"""
        kind = "tv" if kind == "tv" else "movie"
        data = None
        if tmdb_id:
            from . import tmdb
            try:
                data = await tmdb.Tmdb(self.http(), self._tmdb_key(tg_id)).details(kind, int(tmdb_id))
            except tmdb.TmdbError as e:
                raise ValueError(str(e))
        telegram_src.meta_put(tg_id, mkey, kind, int(tmdb_id) or None, data, manual=True)
        self._poster_found(tg_id, mkey)
        return data
