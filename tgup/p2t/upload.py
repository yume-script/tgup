# -*- coding: utf-8 -*-
"""자동 올리기 Mirror - 항목 하나 올리기: Plex·폴더·유튜브·TV·음악 (tgup/plex_to_tg.py에서 나눔)"""
import asyncio
import hashlib
import os
import re
import secrets
import shutil
import time

from .. import (
    compat as config_store, folder_watch, music, tgaccount as telegram_src, throttle, compat as transcode, tvrec,
    youtube,
)
from core import memtrim  # noqa: E402 - 큰 작업 뒤 쓰고 난 메모리를 OS에
from . import common
from .common import (
    CLOUD_SKIP, PART_LIMIT, STREAMABLE, SUB_EXT, _LANE, cloud_playable, cloud_playable_info, direct_upload, excluded_by,
    file_sig, has_korean_font, log, sidecar_subs, sub_lang,
)
from .caption import item_fields, make_caption, music_title


class MirrorUpload:
    """Mirror의 항목 하나 올리기: Plex·폴더·유튜브·TV·음악"""

    async def _rule_gb(self, rule, client):
        """준비(1단계)에서 나눌 크기: 이 항목을 올릴 수 있는 계정 중 가장 작은 한도 (보낼 계정은 나중에 고르므로).
        아직 모르는 계정은 그 계정 클라이언트로 알아보고, 못 알아보면 2GB"""
        job = self._job or {}
        gbs = []
        for a in self._accounts_for(rule, job):
            hit = self._gb_cache.get(a)
            if hit and time.time() - hit[0] < 3600:
                gbs.append(hit[1])
                continue
            try:
                c = client if a == rule.get("tg") else await self.tg_for(a).authorized_client()
                gbs.append(await self._account_gb(a, c))
            except Exception:  # noqa: BLE001 - 로그인 안 된 계정 등은 빼고 (보낼 때도 못 고름)
                continue
        return min(gbs) if gbs else 2

    async def _account_gb(self, tg_id, client):
        """올리는 텔레그램 계정의 파일 한도(GB): 프리미엄 4, 일반 2 (한 시간 기억)"""
        hit = self._gb_cache.get(tg_id)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        try:
            me = await client.get_me()
            gb = 4 if getattr(me, "premium", False) else 2
            throttle.set_premium(tg_id, bool(getattr(me, "premium", False)))
        except Exception as e:   # 모르면 일반 계정 한도로 (작게 나누는 쪽이 안전)
            log.info("텔레그램 계정 종류를 알 수 없어 2GB 한도로 나눕니다: %s", e)
            gb = 2
        self._gb_cache[tg_id] = (time.time(), gb)
        return gb

    async def _delete_src(self, rule, folder="", key="", path=None):
        """규칙의 [원본 삭제]: 다 올린 뒤 원본 파일을 지운다 -> 기록에 붙일 말 (""이면 지우는 설정이 아님).
        path를 주면 이 서버의 파일(Plex), 아니면 폴더 규칙의 folder/key (rclone 원격이면 rclone으로).
        [가장 최근 것 하나 올려 보기]는 지우지 않는다 (test 인자는 다시 올리기·지금 올리기에도 켜져서 큐 항목의 test로 본다)"""
        if not rule.get("delete_src") or (self._job or {}).get("test"):
            return ""
        what = path if path is not None else key
        try:
            if path is not None:
                if not path or not os.path.isfile(path):
                    raise FileNotFoundError("이 서버에서 원본 파일을 찾지 못함 (Plex 경로를 이 서버에서 볼 수 없음)")
                await asyncio.to_thread(os.remove, path)
            else:
                await folder_watch.delete_source(folder, key)
        except Exception as e:  # noqa: BLE001 - 올리기는 끝났으니 실패로 치지 않고 기록에만
            log.warning("자동 올리기: 원본을 지우지 못했습니다 (%s): %s", what, e)
            return f"원본을 지우지 못함 ({e})"
        log.info("자동 올리기: 원본을 지웠습니다 - %s", what)
        return "원본 지움"

    async def upload(self, rule, key, max_gb, test=False):
        if rule.get("kind") == "folder" and rule.get("media") == "youtube":
            return await self.upload_youtube(rule, key, max_gb, test)
        if rule.get("kind") == "folder" and rule.get("media") == "tv":
            return await self.upload_tv(rule, key, max_gb, test)
        if rule.get("kind") == "folder" and rule.get("media") == "music":
            return await self.upload_music(rule, key, max_gb, test)
        if rule.get("kind") == "folder":
            return await self.upload_file(rule, key, max_gb, test)
        cfg, src = self.plex_src(rule["plex"])
        data = await self.plex_json(cfg, src, f"/library/metadata/{key}", {"includeGuids": 1})   # (TMDB 번호로 중복 확인)
        m = ((data.get("MediaContainer") or {}).get("Metadata") or [None])[0]
        if not m:
            raise RuntimeError("Plex에서 항목을 찾지 못했습니다 (지워졌을 수 있음).")
        media = (m.get("Media") or [{}])[0]
        part = (media.get("Part") or [{}])[0]
        if not part.get("key"):
            raise RuntimeError("Plex 항목에 파일 정보가 없습니다.")
        fields = item_fields(m, rule["section_title"])
        self._cur_tmdb = fields.get("tmdb") or ""
        subs = [x for x in part.get("Stream") or [] if x.get("streamType") == 3]
        local_file = config_store.local_path(str(part.get("file") or ""))
        size = int(part.get("size") or 0)
        # 1) 중복: 같은 파일(이름+크기) / 채널에 같은 파일 이름 / 같은 작품·시즌·회차 (태그·확장자·해상도 무관)
        self._cur_sig = file_sig(part.get("file") or "", size) if part.get("file") and size else ""
        dup = "" if test else await self._duplicate(rule, fields, os.path.basename(local_file))
        if dup:
            return f"건너뜀: 중복 - {dup}"
        # 2) 제외 정규식 (파일 이름·제목)
        # (파일 이름·제목·전체 경로 - 경로로 "Featurettes 폴더 아래" 같은 것도 뺄 수 있게)
        pat = "" if test else excluded_by(common.load_settings()["exclude"], os.path.basename(local_file), fields["name"], fields["title"],
                                          local_file, str(part.get("file") or ""))
        if pat:
            return f"건너뜀: 제외 - 제외 정규식 '{pat}'에 맞음"
        if rule.get("skip_cloud") and not test:   # (Plex가 아는 형식으로 - 파일을 열지 않음)
            media = (m.get("Media") or [{}])[0]
            vstream = next((x for x in part.get("Stream") or [] if x.get("streamType") == 1), {})
            if cloud_playable(media.get("container") or part.get("container"), media.get("videoCodec"),
                              media.get("audioCodec"), bit_depth=vstream.get("bitDepth"), name=local_file or part.get("file")):
                return f"건너뜀: {CLOUD_SKIP}"
        local_ok = bool(local_file and os.path.isfile(local_file) and os.access(local_file, os.R_OK))
        side = sidecar_subs(local_file) if local_ok else []   # Plex가 아직 못 읽은 옆 자막 파일도 자막으로 친다
        # 3) 소프트 자막: 파일 안의 자막 트랙은 Plex 정보에 없을 수 있어 파일을 직접 열어 본다 (ffprobe, 머리만 읽음) - 있으면 바로 올림
        remote = None if local_ok else await self._plex_input(src, part["key"])   # 토큰은 중계가 붙인다
        soft = await self._probe_subs(local_file if local_ok else remote)
        if soft is None:   # ffprobe가 없거나 못 열었으면 Plex 정보로
            soft = [{"codec": x.get("codec", ""), "lang": x.get("languageCode") or x.get("languageTag") or "",
                     "title": x.get("title") or x.get("displayTitle") or "", "forced": bool(x.get("forced"))} for x in subs if not x.get("key")]
        elif rule["wait_subs"]:   # 자막대기 규칙만: 자막 글자를 5분 간격으로 조금씩 읽어 한국어인지 (대기없음이면 건너뜀)
            await folder_watch.detect_sub_langs(local_file if local_ok else remote, soft,
                                                (m.get("duration") or media.get("duration") or 0) / 1000)
        sub_det = {t["index"]: t["detected"] for t in soft if t.get("detected") and t.get("index") is not None}
        # 4) 자막 파일을 기다린다 (정한 분만큼 - 0이면 생길 때까지). 파일 안의 자막은 한국어(또는 언어 표시 없음) 글자 자막만 친다
        #    - 영어만·그림 자막(PGS)만·간판/노래(forced)만이면 한국어 자막 파일을 기다린다
        soft_kind = folder_watch.classify_subs(soft)
        ext_subs = [x for x in subs if x.get("key")]   # Plex가 아는 바깥 자막 파일
        if rule["wait_subs"] and not ext_subs and not side and not soft_kind["usable"] and not test:
            self._wait_subs(rule, key, soft_kind["why"])
        tg = self.tg_for(rule["tg"])
        client = await tg.authorized_client()
        max_gb = max_gb or await self._rule_gb(rule, client)   # 자동: 그 계정이 프리미엄이면 4GB, 아니면 2GB
        limit = int(max_gb * PART_LIMIT * 0.97)
        duration = (m.get("duration") or media.get("duration") or 0) / 1000
        if size > limit and not transcode.ffmpeg_path():
            return f"건너뜀: 파일이 {size / 1024 ** 3:.1f}GB인데 나눌 ffmpeg가 없습니다."
        if size > limit and duration <= 0:
            return f"건너뜀: 파일이 {size / 1024 ** 3:.1f}GB인데 길이를 몰라 나눌 수 없습니다."
        name = os.path.basename(str(part.get("file") or "")) or f"{key}.{part.get('container') or 'mp4'}"
        name = re.sub(r'[\\/:*?"<>|]', "_", name)
        stem, ext = os.path.splitext(name)
        peer = await tg.peer(int(rule["channel"]))
        self.current = {"title": fields["name"], "phase": "준비 중", "done": 0, "total": size}
        tmp = os.path.join(config_store.DATA_DIR, "plex_to_tg_tmp", secrets.token_hex(6))
        os.makedirs(tmp, exist_ok=True)
        msgs = []
        mount_note, info = "", None
        try:
            local = local_file
            copied = on_mount = False
            if not local_ok:   # Plex가 다른 컴퓨터면 받아 온다
                local = os.path.join(tmp, name)
                await self._download(cfg, src, part["key"], local, fields["name"], size)
            elif folder_watch.on_network_drive(local_file):
                if common.load_settings().get("mount_direct", True):   # 복사하지 않고 마운트에서 바로 (실패하면 그때 복사)
                    on_mount = True
                else:   # rclone mount 등: 서버로 복사해 놓고 인코딩 (자막 파일도)
                    # (마운트로 못 읽으면 그 파일만 vfs/forget -> 다시 -> 원격에서 직접 받기)
                    local, side, info, mount_note = await self._bring_local_safe(local_file, side, tmp, fields["name"])
                    copied = True
            # 외부 자막 파일 (내장 자막은 영상 안에 그대로 들어 있다)
            sub_files, seen, sub_fail = [], set(), 0
            for x in subs:
                sext = SUB_EXT.get(str(x.get("codec") or x.get("format") or "").lower())
                if x.get("key") and sext:
                    path = os.path.join(tmp, f"sub{len(sub_files)}.{sext}")
                    if await self._fetch(cfg, src, x["key"], path):
                        with open(path, "rb") as f:
                            seen.add(hashlib.sha1(f.read()).hexdigest())
                        sub_files.append((path, sub_lang(x.get("languageCode") or x.get("languageTag")), sext))
                    else:
                        sub_fail += 1
                        log.warning("자동 올리기: Plex 자막 %s를 받지 못했습니다 (%s)", x.get("key"), fields["name"])
            for path, lang, sext in side:   # 옆 자막 파일 (Plex에서 받은 것과 내용이 같으면 빼고)
                with open(path, "rb") as f:
                    h = hashlib.sha1(f.read()).hexdigest()
                if h not in seen:
                    seen.add(h)
                    sub_files.append((path, lang, sext))
            burned, burn_skip, soft_lost = False, "", False
            embedded = bool(soft)
            # 진행 상태 화면의 자막 칸 (올리는 동안): 다 올리면 실제로 한 것(화면에 입힘·옮기지 못함 등)으로 바뀐다
            self.subs_label = f"파일 {len(sub_files)}개" if sub_files else "소프트 자막" if embedded else "없음"
            # 정한 높이(기본 720p)보다 큰 영상은 용량과 상관없이 줄인다 - 자막 입히기와 한 번에 인코딩
            if info is None:
                info = await folder_watch.probe(local)
            vh = int(((folder_watch.streams(info, "video") or [{}])[0]).get("height") or 0)
            scale = bool(rule["height"] and vh > rule["height"])
            width, height = int(media.get("width") or 0), int(media.get("height") or 0)
            enc_used, remux_notes = "", []
            inside = folder_watch.text_subs(info, sub_det) if info else []
            # 자막 입히기: 텔레그램 앱은 영상 안의 자막 트랙(소프트 자막)을 보여 주지 않는다 - 영상 안에 자막이 있어도
            # 자막 파일이나 글자 자막이 있으면 화면에 입힌다 (한국어 먼저). 전에는 영상 안에 아무 자막(영어·그림 자막 포함)이
            # 있으면 옆의 한국어 자막 파일을 입히지 않았다
            burn_name = None
            direct = direct_upload(rule)   # (자막 없이 바로 올리기도 [자막 입히기]가 켜져 있으면 그때 있는 자막을 입힌다)
            if rule["burn_subs"] and (sub_files or inside) and transcode.ffmpeg_path():
                if not has_korean_font():
                    burn_skip = "한글 글꼴이 없어 자막을 입히지 않고 파일로 올림 (sudo apt install fonts-nanum)"
                else:
                    burn_name = await self._burn_source(local, sub_files, inside, tmp, fields["name"])
            # mp4로 바꾸면 파일 안의 자막 트랙은 따라오지 못한다 - 입히지 않으면 글자 자막은 꺼내서 파일로 같이 올린다
            will_convert = bool(info) and transcode.ffmpeg_path() and \
                folder_watch.encode_plan(info, ext, rule["height"], burn_name, None) is not None
            if embedded and will_convert and not burn_name and not sub_files:
                for idx, ilang, isext in inside[:1]:
                    raw = os.path.join(tmp, f"inside.{isext}")
                    ok, _err = await self._ffmpeg("-i", local, "-map", f"0:{idx}", "-c:s", "ass" if isext == "ass" else "srt", raw)
                    if ok and os.path.exists(raw) and os.path.getsize(raw) > 0:
                        sub_files.append((raw, sub_lang(ilang), isext))
                soft_lost = not sub_files
            # 텔레그램 앱에서 바로 재생되게 언제나 MP4(H.264 + AAC)로 - 이미 그런 파일이면 손대지 않는다 (plan None)
            out = os.path.join(tmp, f"{stem}.enc.mp4")
            plan, did_burn = None, False
            if transcode.ffmpeg_path() and info:
                plan, did_burn, why, again = await self._encode_burn_mount(
                    on_mount, local, lambda enc, b: folder_watch.encode_plan(info, ext, rule["height"], b, enc), out, duration, fields["name"], tmp, burn_name)
                burn_skip = burn_skip or why
                if again:
                    (local, info), copied, on_mount = again, True, False
            if plan:
                enc_used = folder_watch.ENCODER_NAMES.get(plan.encoder, "")
                remux_notes = [n for n in plan[1] if n not in ("자막 입힘",) and "p로 줄임" not in n]
                if copied or not local_ok:   # 서버로 가져온 원본은 바로 지운다 (디스크)
                    try:
                        os.remove(local)
                    except OSError:
                        pass
                local, name, ext = out, f"{stem}.mp4", ".mp4"
                burned, scaled = did_burn, scale
                v = (folder_watch.streams(await folder_watch.probe(local), "video") or [{}])[0]
                width, height = int(v.get("width") or width), int(v.get("height") or height)
                if burned:
                    sub_files = []   # 화면에 들어갔으니 따로 올리지 않는다
            else:
                scaled = False
            thumb = await self._art(cfg, src, m.get("thumb") or m.get("grandparentThumb") or m.get("parentThumb"), 320, tmp)
            thumb = thumb if thumb and os.path.getsize(thumb) <= 200 * 1024 else None
            # 나누기 (각 조각이 따로 재생되게 시간으로) - 마운트의 원본을 그대로 나눠야 하면 먼저 서버로 (여러 번 읽음)
            pieces = [(local, 0, duration)]
            if os.path.getsize(local) > limit:
                if on_mount and not plan:   # (인코딩했으면 나눌 것은 이미 임시 폴더의 결과 - 다시 복사하지 않는다)
                    local, copied, split_note = await self._local_for_split(local, tmp, fields["name"])
                    on_mount = not copied
                    mount_note = split_note or mount_note
                pieces = await self._split(local, os.path.join(tmp, stem), ext, duration, limit, fields["name"])
            caption = make_caption(rule["caption"], fields)
            sent_subs = await self._send_pieces(client, peer, pieces, name, caption, width, height, thumb, sub_files,
                                                fields["name"], tmp, msgs)
            await self._save_meta(rule, cfg, src, m, [x for x in msgs if x], tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            memtrim.release()   # 큰 작업 뒤 쓰고 난 메모리를 OS에 (스왑 줄이기)
        log.info("자동 올리기: %s -> %s", fields["name"], rule["channel_title"] or rule["channel"])
        self.subs_label = ("화면에 입힘" if burned else f"파일 {sent_subs}개" if sent_subs
                           else "옮기지 못함" if soft_lost else "소프트 자막" if embedded else "없음")
        notes = ["자막 기다리지 않고 바로 올림"] if direct else []
        if copied:
            notes.append("서버로 복사 후 처리")
        elif on_mount:
            notes.append("마운트에서 바로 인코딩" if plan else "마운트에서 바로 올림 (복사 안 함)")
        if burned:
            notes.append("자막 입혀 인코딩")
        if scaled:
            notes.append(f"{rule['height']}p로 줄임")
        notes += remux_notes
        if (_LANE.get() or self._main).relay_used:
            notes.append(f"임시 채널을 거쳐 올림 (계정 {(_LANE.get() or self._main).relay_used})")
        if ext.lower() not in STREAMABLE:
            notes.append("mp4가 아니라 앱에서 바로 재생되지 않을 수 있음 (ffmpeg 없음)")
        if enc_used:
            notes.append(f"인코더 {enc_used}")
        if burn_skip:
            notes.append(burn_skip)
        if len(msgs) > 1:
            notes.append(f"{len(msgs)}개로 나눠 올림 ({max_gb}GB 한도)")
        if sent_subs:
            notes.append(f"자막 파일 {sent_subs}개 첨부")
        elif soft_lost:
            notes.append("파일 안의 자막이 그림 자막이라 mp4로 옮기지 못함")
        elif embedded and not burned:
            notes.append("내장 자막")
        if sub_fail:
            notes.append(f"Plex 자막 {sub_fail}개를 받지 못함")
        if not subs and not side and not soft:
            notes.append("자막 없음")
        if mount_note:
            notes.insert(0, mount_note)
        gone = await self._delete_src(rule, path=local_file)
        if gone:
            notes.append(gone)
        return ", ".join(notes)

    async def upload_file(self, rule, key, max_gb, test=False, extra_fields=None):
        """폴더 규칙(rclone 드라이브 등)의 파일 하나: 텔레그램에서 바로 재생되게 H.264/AAC mp4로 (필요할 때만 인코딩),
        크면 720p로 줄이고, 자막 파일이 있으면 화면에 입혀서 올린다"""
        folder = rule["folder"]
        remote = folder_watch.is_remote(folder)
        copied = on_mount = False
        self._cur_sig = (self._job or {}).get("sig") or ""
        fields = folder_watch.file_fields(key, rule["section_title"])
        if extra_fields:   # 유튜브: 영상 제목·채널·날짜·주소 (파일 이름에서 짐작하지 않음)
            fields.update(extra_fields)
        # 1) 중복 (같은 파일 / 채널에 같은 파일 이름 / 같은 작품·시즌·회차) -> 2) 제외 정규식
        dup = "" if test else await self._duplicate(rule, fields, os.path.basename(key))
        if dup:
            return f"건너뜀: 중복 - {dup}"
        # (파일 이름·제목·폴더 안 경로·전체 경로 - 경로로 "Featurettes 폴더 아래" 같은 것도 뺄 수 있게)
        manual = bool((self._job or {}).get("manual"))   # 파일 골라 보내기: 제외 정규식·자막 기다리기는 건너뜀
        pat = "" if test or manual else excluded_by(common.load_settings()["exclude"], os.path.basename(key), fields["name"], key,
                                          folder_watch._join_remote(folder, key) if folder_watch.is_remote(folder)
                                          else os.path.join(folder, key))
        if pat:
            return f"건너뜀: 제외 - 제외 정규식 '{pat}'에 맞음"
        if not transcode.ffmpeg_path():   # (중복·제외 확인은 ffmpeg 없이도 - 처리 순서대로)
            raise RuntimeError("서버에 ffmpeg가 없어 인코딩할 수 없습니다.")
        name = re.sub(r'[\\/:*?"<>|]', "_", os.path.basename(key)) or "video.mp4"
        stem, ext = os.path.splitext(name)
        self.current = {"title": fields["name"], "phase": "준비 중", "done": 0, "total": 0}
        tmp = os.path.join(config_store.DATA_DIR, "plex_to_tg_tmp", secrets.token_hex(6))
        os.makedirs(tmp, exist_ok=True)
        msgs = []
        mount_note = ""
        try:
            # 1) 자막: 옆 자막 파일, 없으면 파일 안의 자막 트랙 (원격이면 앞부분만 받아 본다)
            if remote:
                side = await folder_watch.remote_subs(folder, key)
                info = self._head_info.get((folder, key))
                if info is None:   # 자막을 기다리는 동안 확인할 때마다 다시 받지 않게 기억 (파일 안의 트랙은 바뀌지 않는다)
                    head = os.path.join(tmp, "head" + ext)
                    size = await folder_watch.remote_size(folder, key)   # (끝부분도 받아 트랙 정보가 끝에 있는 mp4도 읽게)
                    info = await folder_watch.probe(head) if await folder_watch.fetch_head(folder, key, head, size=size) else {}
                    if folder_watch.streams(info, "video"):   # 못 읽었으면(영상 트랙도 없음) 기억하지 않고 다음에 다시
                        self._head_info = {**dict(list(self._head_info.items())[-200:]), (folder, key): info}
            else:
                local = folder_watch.local_path(folder, key)
                if not os.path.isfile(local):
                    raise RuntimeError("파일이 없습니다 (지워졌거나 옮겨짐).")
                side = sidecar_subs(local)
                # (rclone mount에서 못 읽으면 그 파일만 vfs/forget 후 다시 - 받기는 아래 서버로 복사할 때)
                _p, info, mount_note = await self._probe_safe(local, tmp, fields["name"], "video", fetch=False)
            if rule.get("skip_cloud") and not test and not manual and info and cloud_playable_info(info, key):
                return f"건너뜀: {CLOUD_SKIP}"
            tracks = folder_watch.stream_tracks(info)
            if rule["wait_subs"] and not remote and tracks:
                # 자막대기 규칙만: 자막 글자를 5분 간격으로 조금씩 읽어 한국어인지 (대기없음이면 건너뜀, 원격은 앞부분만 받아 봐서 못 함)
                await folder_watch.detect_sub_langs(local, tracks, folder_watch.duration(info))
            sub_det = {t["index"]: t["detected"] for t in tracks if t.get("detected") and t.get("index") is not None}
            soft_kind = folder_watch.classify_subs(tracks)
            any_inside = soft_kind["usable"]
            # 3) 쓸 수 있는 소프트 자막(한국어·언어 표시 없음 글자 자막)이 있으면 바로, 4) 없으면 자막 파일을 정한 분만큼 기다린다
            if rule["wait_subs"] and not side and not any_inside and not test and not manual:
                self._wait_subs(rule, key, soft_kind["why"] or ("파일을 읽지 못해 자막 확인 못 함" if remote and not info else ""))
            tg = self.tg_for(rule["tg"])
            client = await tg.authorized_client()
            max_gb = max_gb or await self._rule_gb(rule, client)
            limit = int(max_gb * PART_LIMIT * 0.97)
            peer = await tg.peer(int(rule["channel"]))
            # 2) 원격이면 통째로 받기 (자막 파일도)
            sub_files = []
            if remote:
                local = os.path.join(tmp, name)
                self.current = {"title": fields["name"], "phase": "rclone에서 받는 중", "done": 0, "total": 0}

                def got(n):
                    if self.current:
                        self.current["done"] = n
                await folder_watch.fetch(folder, key, local, got)
                info = await folder_watch.probe(local)
                for i, (rel, lang, sext) in enumerate(side):
                    dest = os.path.join(tmp, f"side{i}.{sext}")
                    await folder_watch.fetch(folder, rel, dest)
                    sub_files.append((dest, sub_lang(lang), sext))
            else:
                sub_files = [(pth, lang, sext) for pth, lang, sext in side]
                if folder_watch.on_network_drive(local):
                    if common.load_settings().get("mount_direct", True) and info:   # 복사하지 않고 마운트에서 바로 (실패하면 그때 복사)
                        on_mount = True
                    else:   # rclone mount 폴더: 서버로 복사해 놓고 인코딩 (자막 파일도)
                        # (마운트로 못 읽으면 그 파일만 vfs/forget -> 다시 -> 원격에서 직접 받기)
                        local, sub_files, info, how = await self._bring_local_safe(local, sub_files, tmp, fields["name"])
                        mount_note = how or mount_note
                        copied = True
            if not info:
                raise RuntimeError("영상 정보를 읽지 못했습니다 (ffprobe).")
            duration = folder_watch.duration(info)
            # 3) 화면에 입힐 자막: 한국어 먼저 (자막 파일 > 파일 안의 글자 자막 > 다른 언어)
            burn, burn_skip, inside = None, "", folder_watch.text_subs(info, sub_det)
            direct = direct_upload(rule)   # (자막 없이 바로 올리기도 [자막 입히기]가 켜져 있으면 그때 있는 자막을 입힌다)
            self.subs_label = f"파일 {len(sub_files)}개" if sub_files else "소프트 자막" if inside else "없음"
            if rule["burn_subs"] and (sub_files or inside):
                if not has_korean_font():
                    burn_skip = "한글 글꼴이 없어 자막을 입히지 않고 파일로 올림 (sudo apt install fonts-nanum)"
                else:
                    burn = await self._burn_source(local, sub_files, inside, tmp, fields["name"])
            # 4) 인코딩 (필요할 때만)
            os.makedirs(os.path.join(tmp, "out"))   # (받은 원본이 tmp/이름.mp4일 수 있다 - 같은 경로면 ffmpeg가 거부)
            out = os.path.join(tmp, "out", f"{stem}.mp4")
            plan, did_burn, why, again = await self._encode_burn_mount(
                on_mount, local, lambda enc, b: folder_watch.encode_plan(info, ext, rule["height"], b, enc), out, duration, fields["name"], tmp, burn)
            burn_skip = burn_skip or why
            if again:
                (local, info), copied, on_mount = again, True, False
            burn = burn if did_burn else None
            notes = []
            if plan:
                notes = list(plan[1]) + ([f"인코더 {folder_watch.ENCODER_NAMES[plan.encoder]}"] if plan.encoder in folder_watch.ENCODER_NAMES else [])
                if remote or copied:   # 받은(복사한) 원본은 바로 지운다 (디스크)
                    os.remove(local)
                local, name, ext = out, f"{stem}.mp4", ".mp4"
                info = await folder_watch.probe(local) or info
            if burn:
                sub_files = []   # 화면에 들어갔으니 따로 올리지 않는다
            v = (folder_watch.streams(info, "video") or [{}])[0]
            # 5) 나누기·미리보기 그림
            pieces = [(local, 0, duration)]
            if os.path.getsize(local) > limit:
                if duration <= 0:
                    raise RuntimeError("파일이 한도보다 큰데 길이를 몰라 나눌 수 없습니다.")
                if on_mount and not plan:   # 마운트의 원본을 그대로 나눠야 하면 먼저 서버로 (여러 번 읽음, 자리가 모자라면 바로)
                    local, copied, split_note = await self._local_for_split(local, tmp, fields["name"])
                    on_mount = not copied
                    mount_note = split_note or mount_note
                pieces = await self._split(local, os.path.join(tmp, stem), ext, duration, limit, fields["name"])
            thumb = os.path.join(tmp, "thumb.jpg")
            ok, _err = await self._ffmpeg("-ss", f"{min(60.0, duration * 0.1):.1f}", "-i", local, "-frames:v", "1",
                                          "-vf", "scale=320:-2", "-q:v", "5", thumb)
            thumb = thumb if ok and os.path.exists(thumb) and os.path.getsize(thumb) <= 200 * 1024 else None
            caption = make_caption(rule["caption"], fields)
            sent_subs = await self._send_pieces(client, peer, pieces, name, caption, int(v.get("width") or 0), int(v.get("height") or 0),
                                                thumb, sub_files, fields["name"], tmp, msgs)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            memtrim.release()   # 큰 작업 뒤 쓰고 난 메모리를 OS에 (스왑 줄이기)
        log.info("자동 올리기(폴더): %s -> %s", key, rule["channel_title"] or rule["channel"])
        # Plex 정보가 없으니 TMDB에서 작품을 찾아 둔다 (목록 카드의 포스터) - 같은 드라마는 처음 찾은 것을 그대로
        poster = "" if extra_fields else await self._find_poster(rule, fields["name"], os.path.basename(key))
        self.subs_label = "화면에 입힘" if burn else f"파일 {sent_subs}개" if sent_subs else "없음"
        if not plan:
            notes = ["그대로 올림 (바로 재생되는 mp4)"]
        if direct:
            notes.insert(0, "자막 기다리지 않고 바로 올림")
        if copied:
            notes.insert(0, "서버로 복사 후 처리")
        elif on_mount:
            notes.insert(0, "마운트에서 바로 인코딩" if plan else "마운트에서 바로 올림 (복사 안 함)")
        if burn_skip:
            notes.append(burn_skip)
        if len(msgs) > 1:
            notes.append(f"{len(msgs)}개로 나눠 올림 ({max_gb}GB 한도)")
        if sent_subs:
            notes.append(f"자막 파일 {sent_subs}개 첨부")
        if not side and not any_inside:
            notes.append(f"자막 없음 ({soft_kind['why']})" if soft_kind["why"] else "자막 없음")
        if poster:
            notes.append(poster)
        if (_LANE.get() or self._main).relay_used:
            notes.append(f"임시 채널을 거쳐 올림 (계정 {(_LANE.get() or self._main).relay_used})")
        if mount_note:
            notes.insert(0, mount_note)
        if not extra_fields:   # (유튜브·TV는 받은·녹화한 파일을 따로 지운다)
            gone = await self._delete_src(rule, folder, key)
            if gone:
                notes.append(gone)
        return ", ".join(notes)

    async def add_youtube(self, rule_id, urls, again=False):
        """[유튜브 보내기] 링크들(영상·재생목록)을 그 유튜브 규칙의 진행 목록 끝에 넣는다. 돌려주는 값: (넣은 수, 이미 목록에 있던 수)"""
        rule = next((r for r in common.load_settings()["rules"] if r["id"] == rule_id), None)
        if not rule or rule.get("media") != "youtube":
            raise ValueError("유튜브 규칙을 골라 주세요.")
        if not youtube.available():
            raise ValueError("서버에 yt-dlp가 없습니다 (pip install yt-dlp).")
        items = await youtube.expand(urls)
        if not items:
            raise ValueError("유튜브나 X 주소를 넣어 주세요.")
        queued = {(j["rule"], j["key"]) for j in self.queue}
        n = dup = 0
        for key, url in items:
            if (rule_id, key) in queued:
                dup += 1
                continue
            youtube.save_request(rule["folder"], key, url)
            self.queue.append({"rule": rule_id, "key": key, "title": youtube.label_of(key), "manual": True, **({"force": True} if again else {})})
            queued.add((rule_id, key))
            n += 1
        if n:
            self._queue_changed()
            self.wake()
        return n, dup

    async def upload_youtube(self, rule, key, max_gb, test=False):
        """유튜브 규칙의 링크 하나: yt-dlp로 받아(이미 받아 둔 것이 있으면 그것) 폴더 규칙과 같은 과정으로 올린 뒤 받은 파일을 지운다"""
        folder = rule["folder"]
        req = youtube.load_request(folder, key)
        if not req.get("url"):
            raise RuntimeError("주소 기록이 없습니다 - 다시 보내 주세요.")
        path = youtube.find_file(folder, key)
        title = req.get("title") or req["url"]
        if not path:
            self.current = {"title": title, "phase": f"{youtube.site_of(key)}에서 받는 중", "done": 0, "total": 0}

            def prog(done, total):
                if self.current:
                    self.current.update(done=int(done), total=int(total))
            path = await youtube.download(req["url"], folder, key, rule["height"], prog, self.cancelled)
        info = youtube.load_info(folder, key)
        f = youtube.fields(info, req)
        if self._job is not None and f["name"]:
            self._job["title"] = f["name"]   # 진행 목록·기록에 영상 제목으로
        note = await self.upload_file({**rule, "wait_subs": False}, os.path.basename(path), max_gb, test, extra_fields=f)
        youtube.cleanup(folder, key, path)   # 다 올렸거나 중복이라 건너뜀 - 받은 것은 지운다 (실패면 위에서 예외로 남겨 둠)
        return note

    def add_tv(self, rule_id, key, title):
        """TV 녹화(tgup/tvrec.py)가 다 녹화한 파일을 진행 목록 끝에 넣는다 (규칙 폴더에 옮겨 둔 뒤)"""
        if any(j["rule"] == rule_id and j["key"] == key for j in self.queue):
            return 0
        self.queue.append({"rule": rule_id, "key": key, "title": title or key, "manual": True})
        self._queue_changed()
        self.wake()
        return 1

    async def upload_tv(self, rule, key, max_gb, test=False):
        """TV 녹화 규칙의 녹화 하나: 녹화 정보(제목·채널·방송 시각·설명)로 캡션을 만들어 폴더 규칙과 같은 과정(H.264/AAC mp4 인코딩·나누기)으로
        올린 뒤, 녹화 파일은 지운다 (TV 녹화 설정의 [올린 뒤 남기기]면 남김). 실패면 남겨 두어 다시 시도한다"""
        folder = rule["folder"]
        if not os.path.exists(os.path.join(folder, key)):
            raise RuntimeError("녹화 파일이 없습니다 (지워졌을 수 있음).")
        f = tvrec.fields(tvrec.load_meta(folder, key), key)
        if self._job is not None and f["name"]:
            self._job["title"] = f["name"]
        note = await self.upload_file({**rule, "wait_subs": False}, key, max_gb, test, extra_fields=f)
        if note.startswith("건너뜀"):   # 올리지 않았다 - 녹화는 다시 받을 수 없으니 지우지 않는다
            return note + " (녹화 파일은 남겨 둠)"
        if not test and not tvrec.load_settings()["keep_after_upload"]:
            tvrec.cleanup(folder, key)
        return note

    async def upload_music(self, rule, key, max_gb, test=False):
        """음악 규칙의 곡 하나: 태그(없으면 폴더 이름)로 캡션('이름: 값' 줄)과 텔레그램 오디오 속성을 만들고, 앨범 아트를 썸네일로,
        같은 이름의 가사(.lrc)가 있으면 곡 뒤에 파일로. 파일은 바꾸지 않고 그대로 올린다 (tgup/music.py)"""
        from telethon.tl.types import DocumentAttributeAudio, DocumentAttributeFilename
        folder = rule["folder"]
        remote = folder_watch.is_remote(folder)
        self._cur_sig = (self._job or {}).get("sig") or ""
        self._cur_tmdb = ""
        base = os.path.basename(key)
        title0 = music_title(key)
        # 1) 중복 (같은 파일 / 채널에 같은 파일 이름) -> 2) 제외 정규식
        if not test:
            dup = self._already_sent(rule, self._cur_sig)
            if dup:
                return f"건너뜀: 중복 - 이 채널에 이미 올린 파일 ({dup})"
            same = getattr(telegram_src, "channel_file", None)
            got = ""
            if same:
                try:
                    got = same(rule["tg"], int(rule["channel"]), base)
                except Exception:  # noqa: BLE001
                    got = ""
            if got:
                return f"건너뜀: 중복 - 같은 파일 이름이 이미 채널에 있음 ({got})"
            pat = "" if (self._job or {}).get("manual") else excluded_by(
                common.load_settings()["exclude"], base, title0, key, folder_watch._join_remote(folder, key) if remote else os.path.join(folder, key))
            if pat:
                return f"건너뜀: 제외 - 제외 정규식 '{pat}'에 맞음"
        self.current = {"title": title0, "phase": "준비 중", "done": 0, "total": 0}
        tmp = os.path.join(config_store.DATA_DIR, "plex_to_tg_tmp", secrets.token_hex(6))
        os.makedirs(tmp, exist_ok=True)
        msgs, notes = [], []
        try:
            name = re.sub(r'[\\/:*?"<>|]', "_", base) or "audio"
            d = os.path.dirname(key)
            if remote:
                local = os.path.join(tmp, name)
                self.current = {"title": title0, "phase": "rclone에서 받는 중", "done": 0, "total": 0}

                def got_bytes(n):
                    if self.current:
                        self.current["done"] = n
                await folder_watch.fetch(folder, key, local, got_bytes)
                names = await folder_watch.remote_names(folder, key)
            else:
                local = folder_watch.local_path(folder, key)
                if not os.path.isfile(local):
                    raise RuntimeError("파일이 없습니다 (지워졌거나 옮겨짐).")
                try:
                    names = os.listdir(os.path.dirname(local))
                except OSError:
                    names = []
            src_dir = os.path.dirname(local)
            # (rclone mount에서 못 읽으면 그 파일만 vfs/forget -> 다시 -> 원격에서 직접 받아 그것을 올림)
            local, info, mount_note = (local, await folder_watch.probe(local), "") if remote else \
                await self._probe_safe(local, tmp, title0, "audio")
            if mount_note:
                notes.append(mount_note)
            m = music.track_meta(info, key)
            title = " - ".join(x for x in (m.get("artist"), m.get("title")) if x) or title0
            tg = self.tg_for(rule["tg"])
            client = await tg.authorized_client()
            max_gb = max_gb or await self._rule_gb(rule, client)
            if os.path.getsize(local) > int(max_gb * PART_LIMIT * 0.97):
                raise RuntimeError(f"파일이 {max_gb}GB 한도보다 커서 올릴 수 없습니다 (음악은 나누지 않음).")
            peer = await tg.peer(int(rule["channel"]))
            if self._resume:   # 지난번에 다 못 올린 곡 - 올려 둔 것을 지우고 처음부터
                await self._drop_sent(client, peer)
                self._resume = None
            # 앨범 아트: 파일 안의 그림 > 폴더의 cover.jpg 등 -> 320px 썸네일
            thumb, art = os.path.join(tmp, "thumb.jpg"), ""
            if music.has_picture(info):
                art = local
            else:
                pick = music.cover_pick(names)
                if pick:
                    rel = f"{d}/{pick}" if d else pick
                    if remote:
                        art = os.path.join(tmp, "cover" + os.path.splitext(pick)[1].lower())
                        try:
                            await folder_watch.fetch(folder, rel, art)
                        except folder_watch.FolderError:
                            art = ""
                    else:
                        art = os.path.join(src_dir, pick)
            ok = False
            if art and transcode.ffmpeg_path():
                ok, _err = await self._ffmpeg("-i", art, "-an", "-frames:v", "1", "-vf", "scale='min(320,iw)':-2", "-q:v", "4", thumb)
            thumb = thumb if ok and os.path.exists(thumb) and os.path.getsize(thumb) <= 200 * 1024 else None
            cap = music.caption(m)
            attrs = [DocumentAttributeAudio(duration=int(m.get("duration") or 0), title=(m.get("title") or "")[:256] or None,
                                            performer=(m.get("artist") or "")[:256] or None),
                     DocumentAttributeFilename(name)]
            self.current = {"title": title, "phase": "텔레그램에 올리는 중", "done": 0, "total": os.path.getsize(local)}

            tg_now = (_LANE.get() or self._main).tg

            def progress(done, total):
                if self.current:
                    self.current.update(done=int(done), total=int(total))
                throttle.progress(tg_now, done)
            async with self._upload_slot() as (_tg, c, p):   # 2단계: 놀고 있는 계정·빈 채널을 잡고 (곡 + 가사)
                client, peer = c or client, p or peer
                t_send = time.time()
                sent = await self._send(client, peer, local, progress, caption=cap, thumb=thumb, attributes=attrs,
                                        force_document=False)
                throttle.done(tg_now, os.path.getsize(local), time.time() - t_send)
                msgs.append(getattr(sent, "id", None))
                self._note_sent(getattr(sent, "id", None))
                # 가사 (.lrc - 같은 이름): 곡 바로 뒤에 파일로 (YMPlayer가 곡에 붙여 보여 줄 수 있게)
                stem = os.path.splitext(base)[0].casefold()
                lrc = next((n for n in names if os.path.splitext(n)[1].lower() == ".lrc" and os.path.splitext(n)[0].casefold() == stem), "")
                if lrc:
                    rel = f"{d}/{lrc}" if d else lrc
                    lpath = os.path.join(tmp, "lyrics.lrc") if remote else os.path.join(os.path.dirname(local), lrc)
                    try:
                        if remote:
                            await folder_watch.fetch(folder, rel, lpath)
                        lm = await self._sent_anyway(client.send_file(peer, lpath, force_document=True,
                                                    attributes=[DocumentAttributeFilename(os.path.splitext(name)[0] + ".lrc")]), lrc)
                        self._note_sent(getattr(lm, "id", None))
                        notes.append("가사(.lrc) 첨부")
                    except Exception as e:  # noqa: BLE001 - 가사는 못 올려도 곡은 올라감
                        log.info("자동 올리기(음악): 가사를 올리지 못했습니다 (%s): %s", key, e)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            memtrim.release()
        log.info("자동 올리기(음악): %s -> %s", key, rule["channel_title"] or rule["channel"])
        known = [label for field, label in music.LABELS if m.get(field) and field != "album_id"]
        notes.insert(0, "태그: " + (", ".join(known) if known else "없음 (폴더 이름으로)"))
        if thumb:
            notes.append("앨범 아트")
        gone = await self._delete_src(rule, folder, key)
        if gone:
            notes.append(gone)
        return ", ".join(notes)
