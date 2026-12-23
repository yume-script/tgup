# -*- coding: utf-8 -*-
"""자동 올리기 Mirror - 텔레그램으로 보내기: 조각·임시 채널 전달·지우기 (tgup/plex_to_tg.py에서 나눔)"""
import asyncio
import mimetypes
import os
import time

from .. import fastupload, throttle
from . import common
from .common import FLOOD_ERRORS, STREAMABLE, UPLOAD_GAP_SEC, _LANE, account_problem, load_state, log, part_name, save_state


class MirrorSend:
    """Mirror의 텔레그램으로 보내기: 조각·임시 채널 전달·지우기"""

    def _upload_conns(self, tg):
        """이 계정의 동시 조각 수: 설정값, 자동이면 프리미엄 4·일반 2, 텔레그램이 늦추는 중이면 1"""
        if throttle.throttled(tg):
            return 1
        par = common.load_settings().get("upload_parallel") or 0
        if par:
            return par
        return 4 if (self._gb_cache.get(tg) or (0, 2))[1] >= 4 else 2

    @staticmethod
    async def _sent_anyway(coro, what):
        """보내기 요청의 '답'을 Telethon이 읽지 못한 경우(TypeNotFoundError - 텔레그램이 이 Telethon이 모르는 형식을 섞어 보냄):
        텔레그램은 이미 받아 채널에 올렸으므로 보낸 것으로 친다 (다시 올리면 같은 영상이 두 번 올라감). 메시지 번호만 모른다"""
        try:
            return await coro
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ != "TypeNotFoundError":
                raise
            log.warning("자동 올리기: %s - 텔레그램이 보낸 답을 읽지 못했지만 올라간 것으로 봅니다 (Telethon 업데이트 필요): %s", what, str(e)[:160])
            return None

    async def _send(self, client, peer, path, progress=None, gap=False, **kw):
        """파일 하나를 텔레그램으로: 512KB 조각을 여러 연결로 동시에 올리고(fastupload) 보낸다.
        gap: 앞에 보낸 것이 있으면 UPLOAD_GAP_SEC 쉬고 (연달아 보내 요청 제한에 걸리지 않게)"""
        if not hasattr(client, "_sender"):   # (진짜 TelegramClient가 아님 - 시험용 가짜 등)
            return await self._sent_anyway(client.send_file(peer, path, progress_callback=progress, **kw), os.path.basename(path))
        if gap:
            await asyncio.sleep(UPLOAD_GAP_SEC)
        tg = (_LANE.get() or self._main).tg
        handle = await fastupload.upload(client, path, self._upload_conns(tg), progress)
        kw.setdefault("mime_type", mimetypes.guess_type(path)[0] or "application/octet-stream")
        return await self._sent_anyway(client.send_file(peer, handle, **kw), os.path.basename(path))

    async def _send_pieces(self, client, peer, *args):
        """조각들을 텔레그램으로 - 2단계: 놀고 있는 계정과 빈 채널을 잡고 그 계정으로 (나눈 조각은 한 번에 이어서).
        채널을 다른 계정이 쓰는 중이고 규칙에 임시 채널이 있으면 놀고 있는 계정이 임시 채널로 올린 뒤 채널로 옮긴다"""
        lane = _LANE.get() or self._main
        lane.relay_used = ""
        async with self._upload_slot(relay_ok=True) as (tg, c, p):
            if not lane.relay:
                return await self._send_pieces_now(c or client, p or peer, *args)
            return await self._relay_pieces(lane, tg, c, p, args)

    async def _relay_pieces(self, lane, tg, client, via_peer, args):
        """임시 채널로 올리고 -> 원래 채널로 옮기고(전달, 출처 숨김) -> 임시 채널에서 지운다. msgs(올린 영상 id)는 원래 채널의 id로"""
        relay = dict(lane.relay)
        msgs = args[-1]
        before = len(msgs)
        try:
            n = await self._send_pieces_now(client, via_peer, *args)
        except BaseException:
            await self._relay_drop(client, via_peer, list(lane.relay_ids))
            raise
        ids = list(lane.relay_ids)
        if len(ids) < len(msgs) - before + int(n or 0):   # 번호를 모르는 메시지는 옮길 수 없다 (성공으로 치면 채널에서 빠진다)
            await self._relay_drop(client, via_peer, ids)
            raise RuntimeError("임시 채널에 올린 메시지 번호를 알 수 없어 채널로 옮기지 못했습니다.")
        title = (self.current or {}).get("title", "")
        self.current = {"title": title, "phase": f"임시 채널({self.relay_title(lane.rule, relay['via'])})에서 채널로 옮기는 중", "done": 0, "total": 0}
        try:
            moved = await self._relay_forward(lane.rule, tg, ids, relay)
        except BaseException:
            await self._relay_drop(client, via_peer, ids)
            raise
        msgs[before:] = [moved.get(int(x), x) if x else x for x in msgs[before:]]
        lane.relay = None   # (이제부터 적는 것은 원래 채널의 메시지)
        for new in moved.values():   # (원래 채널에 올라간 것 - 혹시 뒤에서 실패하면 지울 수 있게)
            self._note_sent(new)
        await self._relay_drop(client, via_peer, ids)
        lost = [i for i in ids if not moved.get(i)]
        if lost:   # 일부라도 안 옮겨졌으면 실패로 - 옮겨진 것은 위에 적어 두었으니 지우고 다시 올린다
            raise RuntimeError(f"임시 채널에서 채널로 옮기지 못한 메시지가 있습니다 ({len(lost)}/{len(ids)}개).")
        lane.relay_used = f"{tg} · {self.relay_title(lane.rule, relay['via'])}"
        log.info("자동 올리기: %s - 계정 %s가 임시 채널을 거쳐 올림 (%d개)", title, tg, len(ids))
        return n

    async def _relay_forward(self, rule, tg, ids, relay):
        """임시 채널의 메시지들을 원래 채널로 전달 (출처 숨김, 캡션 그대로) -> {임시 id: 새 id}.
        올린 계정이 원래 채널에 쓸 수 없으면 규칙의 다른 계정으로 (그 계정도 임시 채널에 들어가 있어야 함)"""
        if not ids:
            return {}
        cands = [tg, *[a for a in self._accounts_for(rule, {}) if a and a != tg]]
        last = None
        for a in cands:
            try:
                acc = self.tg_for(a)
                client = await acc.authorized_client()
                src, dst = await acc.peer(int(relay["via"])), await acc.peer(int(relay["to"]))
                out = {}
                for i in range(0, len(ids), 100):
                    chunk = ids[i:i + 100]
                    for _try in range(3):
                        try:
                            got = await client.forward_messages(dst, chunk, from_peer=src, drop_author=True)
                            break
                        except Exception as e:  # noqa: BLE001
                            wait = int(getattr(e, "seconds", 0) or 0)
                            if type(e).__name__ not in FLOOD_ERRORS or wait > 600 or _try == 2:
                                raise
                            await asyncio.sleep(wait + 1)
                    got = got if isinstance(got, (list, tuple)) else [got]
                    out.update({int(o): int(getattr(m, "id", 0) or 0) for o, m in zip(chunk, got) if m is not None})
                return out
            except Exception as e:  # noqa: BLE001
                last = e
                if account_problem(e) is None and type(e).__name__ not in ("ChatWriteForbiddenError", "ChatAdminRequiredError",
                                                                             "ChannelPrivateError", "ChatForwardsRestrictedError"):
                    raise
                log.warning("자동 올리기: 계정 %s가 임시 채널에서 옮기지 못함 (%s) - 다른 계정으로", a, type(e).__name__)
        raise last

    async def _relay_drop(self, client, via_peer, ids):
        """임시 채널에 올려 둔 것 지우기 (실패해도 넘어감 - 임시 채널이라 남아도 괜찮음)"""
        if not ids:
            return
        try:
            await client.delete_messages(via_peer, ids)
        except Exception as e:  # noqa: BLE001
            log.warning("자동 올리기: 임시 채널의 메시지 %d개를 지우지 못함: %s", len(ids), e)

    async def _send_pieces_now(self, client, peer, pieces, name, caption, width, height, thumb, sub_files, title, tmp, msgs):
        """영상 조각들을 차례로 올리고(나눴으면 이름 끝에 _0000, _0001…, 캡션에 (i/n)) 그 뒤에 자막 파일. 올린 메시지 id는 msgs에.
        돌려주는 값: 올린 자막 파일 수"""
        from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo
        stem, ext = os.path.splitext(name)
        stream = ext.lower() in STREAMABLE
        sent_subs = 0
        skip, r = 0, self._resume
        if r:
            if r.get("drop") or r["n"] != len(pieces):   # 지난번과 다르게 나뉨 - 올려 둔 조각을 지우고 처음부터
                await self._drop_sent(client, peer)
            else:
                skip = r["done"]
                msgs.extend(r.get("vids") or [])
                if r.get("cur"):   # 다 못 올린 조각(영상만 올라가고 자막 전에 멈춤 등) - 그 메시지는 지우고 그 조각부터 다시
                    try:
                        await client.delete_messages(peer, r["cur"])
                    except Exception as e:  # noqa: BLE001
                        log.warning("자동 올리기: 다 못 올린 조각의 메시지를 지우지 못했습니다: %s", e)
                    self._forget_sent(r["cur"])
            self._resume = None
        for i, (path, start, dur) in enumerate(pieces, 1):
            if i <= skip:   # 지난번에 이미 올린 조각 (자막까지)
                continue
            many = len(pieces) > 1
            vname = part_name(stem, i - 1, ext) if many else name
            cap = caption
            if many:   # 첫 줄(제목)은 그대로 두고 그 아래에 (1/2)
                first, _, rest = caption.partition("\n")
                cap = f"{first}\n({i}/{len(pieces)})" + (f"\n{rest}" if rest else "")
            attrs = [DocumentAttributeVideo(duration=int(dur), w=width, h=height, supports_streaming=stream),
                     DocumentAttributeFilename(vname)]
            self.current = {"title": title + (f" ({i}/{len(pieces)})" if many else ""),
                            "phase": (f"임시 채널({self.relay_title((_LANE.get() or self._main).rule, (_LANE.get() or self._main).relay['via'])})에 올리는 중"
                                      if (_LANE.get() or self._main).relay else "텔레그램에 올리는 중"),
                            "done": 0, "total": os.path.getsize(path)}

            tg_now = (_LANE.get() or self._main).tg

            def progress(done, total):
                if self.current:
                    self.current.update(done=int(done), total=int(total))
                throttle.progress(tg_now, done)   # (텔레그램 속도 제한 감지 - 지금 속도)
            t_send = time.time()
            sent = await self._send(client, peer, path, progress, gap=i > skip + 1, caption=cap[:1024], thumb=thumb, attributes=attrs,
                                    supports_streaming=stream, force_document=False)
            throttle.done(tg_now, os.path.getsize(path), time.time() - t_send)
            msgs.append(getattr(sent, "id", None))
            self._note_sent(getattr(sent, "id", None))
            for spath, lang, sext in sub_files:   # 그 조각의 자막 (나눴으면 조각 시간만큼 잘라서)
                out = spath
                if many:
                    out = await self._cut_sub(spath, os.path.join(tmp, f"cut{i}_{os.path.splitext(os.path.basename(spath))[0]}"),
                                              start, dur, sext)
                    if not out:
                        continue
                sname = f"{os.path.splitext(vname)[0]}{'.' + lang if lang else ''}.{'srt' if many and sext == 'smi' else sext}"
                sub_msg = await self._sent_anyway(client.send_file(peer, out, force_document=True, attributes=[DocumentAttributeFilename(sname)]), sname)
                self._note_sent(getattr(sub_msg, "id", None))
                sent_subs += 1
            self._note_part(i, len(pieces), getattr(sent, "id", None))
        return sent_subs

    def _forget_sent(self, ids):
        job = self.current_job or {}
        state = load_state()
        rs = state["rules"].get(job.get("rule")) or {}
        lst = (rs.get("sending") or {}).get(job.get("key"))
        if lst is not None:
            rs["sending"][job["key"]] = [x for x in lst if x not in set(ids)]
        part = (rs.get("sending_parts") or {}).get(job.get("key"))
        if part is not None:
            part["cur"] = []
        save_state(state)

    async def _drop_sent(self, client, peer):
        """지금 항목이 지난번에 올려 둔 메시지를 지운다 (이어 올리지 못할 때)"""
        job = self.current_job or {}
        state = load_state()
        rs = state["rules"].get(job.get("rule")) or {}
        ids = (rs.get("sending") or {}).pop(job.get("key"), None) or []
        (rs.get("sending_parts") or {}).pop(job.get("key"), None)
        if ids:
            try:
                await client.delete_messages(peer, ids)
                self._forget_index((_LANE.get() or self._main).rule, ids)
            except Exception as e:  # noqa: BLE001
                log.warning("자동 올리기: 지난번에 올린 조각 %s개를 지우지 못했습니다: %s", len(ids), e)
        save_state(state)
