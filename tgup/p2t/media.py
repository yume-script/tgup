# -*- coding: utf-8 -*-
"""자동 올리기 Mirror - 파일 다루기: 자막 확인·받기·복사·인코딩·나누기·Plex 정보 (tgup/plex_to_tg.py에서 나눔)"""
import asyncio
import hashlib
import json
import math
import os
import secrets
import shutil
import urllib.parse

from aiohttp import ClientTimeout
from .. import compat as config_store, folder_watch, mountfix, tgaccount as telegram_src, compat as transcode
from . import common
from .common import (
    ENCODE_IONICE, MAX_PARTS, PAUSE_CHECK_SEC, STREAMABLE, SkipEncode, _signal, enc_cache_get, enc_cache_key,
    enc_cache_put, log, low_priority_kwargs, no_space, part_name, space_check,
)
from .caption import shift_ass, shift_srt


class MirrorMedia:
    """Mirror의 파일 다루기: 자막 확인·받기·복사·인코딩·나누기·Plex 정보"""

    async def _plex_input(self, src, part_key):
        """Plex 파일 주소를 ffmpeg/ffprobe에 넘길 모양으로: 토큰은 127.0.0.1 중계가 붙인다 (명령줄에 안 보이게)"""
        return await self.relay.url(f"{src['url']}{part_key}", src.get("token"), src.get("verify_ssl", True))

    async def _probe_subs(self, target):
        """파일 안의 자막 트랙 [{codec, lang}] (없으면 []). ffprobe가 없거나 못 열면 None"""
        fp = transcode.ffprobe_path()
        if not fp or not target:
            return None
        args = [fp, "-v", "error", "-select_streams", "s", "-show_entries",
                "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced", "-of", "json"]
        try:
            proc = await asyncio.create_subprocess_exec(*args, target, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _err = await asyncio.wait_for(proc.communicate(), 120)
        except (OSError, asyncio.TimeoutError):
            try:
                proc.kill()
            except Exception:
                pass
            return None
        if proc.returncode != 0:
            return None
        try:
            streams = json.loads(out.decode("utf-8", "replace") or "{}").get("streams") or []
        except ValueError:
            return None
        return [{"index": x.get("index"), "codec": x.get("codec_name", ""), "lang": (x.get("tags") or {}).get("language", ""),
                 "title": (x.get("tags") or {}).get("title", ""),
                 "forced": bool((x.get("disposition") or {}).get("forced"))} for x in streams]

    async def _bring_local(self, src_path, subs, tmp, title, need=2.2, why="복사한 뒤 인코딩하려면"):
        """네트워크 드라이브(rclone mount 등)의 원본과 옆 자막 파일을 이 서버(tmp)로 복사한다.
        need: 원본의 몇 배가 비어 있어야 하는지 (복사 + 인코딩한 것 + 나눌 때 여유 = 2.2, 나누기만 = 2.0) + 여유 조금.
        돌려주는 값: (복사한 영상 경로, [(자막 경로, 언어, 확장자)]). 자리가 모자라면 RuntimeError"""
        size = os.path.getsize(src_path)
        space_check(tmp, size * need, f"{why} 원본의 {need:g}배쯤 필요합니다")
        dest = os.path.join(tmp, "src" + os.path.splitext(src_path)[1])
        self.current = {"title": title, "phase": "서버로 복사하는 중", "done": 0, "total": size}

        def got(n):
            if self.cancelled():   # 복사하는 스레드는 작업 취소로 멈추지 않으므로 직접
                raise RuntimeError("직접 취소")
            if self.current:
                self.current["done"] = n
        await asyncio.to_thread(folder_watch.copy_file, src_path, dest, got)
        if os.path.getsize(dest) != size:
            raise RuntimeError("서버로 복사한 파일의 크기가 원본과 다릅니다 (드라이브 연결 확인).")
        return dest, await self._copy_subs(subs, tmp)

    async def _copy_subs(self, subs, tmp, remote=False):
        """옆 자막 파일들을 tmp로 (remote: 마운트를 거치지 않고 원격에서, 안 되면 마운트로)"""
        out = []
        for i, (spath, lang, sext) in enumerate(subs):
            sdest = os.path.join(tmp, f"srcsub{i}.{sext}")
            try:
                if remote:
                    try:
                        await mountfix.remote_copy(spath, sdest)
                    except folder_watch.FolderError:
                        await asyncio.to_thread(shutil.copyfile, spath, sdest)
                else:
                    await asyncio.to_thread(shutil.copyfile, spath, sdest)
                out.append((sdest, lang, sext))
            except OSError as e:
                log.warning("자동 올리기: 자막 파일을 복사하지 못했습니다 (%s): %s", spath, e)
        return out

    async def _vfs_forget(self, path, why):
        """rclone mount의 그 파일 캐시를 잊게 한다 (vfs/forget). 했으면 True"""
        ok, how = await mountfix.forget(path)
        log.warning("자동 올리기: 마운트로 읽지 못함 (%s) - %s: %s", path, why, how if ok else f"vfs/forget 못 함 ({how})")
        return ok

    async def _encode_burn_mount(self, on_mount, local, make, out, duration, title, tmp, burn_name):
        """_encode_burn - 마운트에서 바로 읽다 실패하면(on_mount) 그 파일을 서버로 복사해 한 번 더.
        돌려주는 값: (plan, 입혔는지, 못 입힌 까닭, 다시 한 경우 (복사한 경로, ffprobe 결과) 아니면 None)"""
        hw_before = dict(folder_watch._HW_OK)
        try:
            return (*await self._encode_burn(local, make, out, duration, title, tmp, burn_name), None)
        except RuntimeError as e:
            if not on_mount or self.cancelled():
                raise
            log.warning("자동 올리기: 마운트에서 바로 인코딩하지 못해 서버로 복사한 뒤 다시 합니다 (%s): %s", title, e)
            folder_watch._HW_OK.clear()   # (읽기 실패를 그래픽 인코더 탓으로 기억하지 않게)
            folder_watch._HW_OK.update(hw_before)
            try:
                os.remove(out)
            except OSError:
                pass
            copy, _subs, info, _how = await self._bring_local_safe(local, [], tmp, title)
            return (*await self._encode_burn(copy, make, out, duration, title, tmp, burn_name), (copy, info))

    async def _bring_local_safe(self, src_path, subs, tmp, title, kind="video", need=2.2, why="복사한 뒤 인코딩하려면"):
        """_bring_local + ffprobe. 마운트로 못 읽으면(복사 실패·크기 다름·ffprobe 실패) 그 파일만 vfs/forget 후 다시,
        그래도 안 되면 원격에서 직접 받는다 (rclone copyto). 돌려주는 값: (경로, 자막들, ffprobe 결과, 메모)"""
        why = ""
        for attempt in (0, 1):
            try:
                local, out = await self._bring_local(src_path, subs, tmp, title, need, why)
                info = await folder_watch.probe(local)
                if folder_watch.streams(info, kind):
                    return local, out, info, ("마운트 캐시 문제 → vfs/forget 후 정상" if attempt else "")
                why = "영상 정보를 읽지 못함 (ffprobe)"
            except RuntimeError as e:
                if no_space(e) or self.cancelled():
                    raise
                why = str(e)
            except OSError as e:
                why = f"읽기 오류: {e}"
            if attempt or not mountfix.mount_of(src_path) or not await self._vfs_forget(src_path, why):
                break
        if not mountfix.mount_of(src_path):
            raise RuntimeError(why or "영상 정보를 읽지 못했습니다 (ffprobe).")
        local, out = await self._remote_fetch(src_path, tmp, title, why), await self._copy_subs(subs, tmp, remote=True)
        info = await folder_watch.probe(local)
        if not folder_watch.streams(info, kind):
            raise RuntimeError(f"원격에서 직접 받은 파일도 읽지 못했습니다 (ffprobe) - 원본 파일 확인 ({why})")
        return local, out, info, "마운트로 못 읽어 원격에서 직접 받음"

    async def _local_for_split(self, src_path, tmp, title):
        """한도보다 커서 나눠야 하는 마운트의 원본: 서버로 복사해 그것을 나눈다 (여러 번 읽으므로).
        임시 폴더에 복사본 + 조각 자리(원본의 두 배)가 없으면 복사하지 않고 마운트에서 바로 나눈다 (조각 자리만 필요).
        돌려주는 값: (나눌 파일, 복사했는지, 메모)"""
        try:
            local, _s, _i, how = await self._bring_local_safe(src_path, [], tmp, title, need=2.0, why="복사한 뒤 나누려면")
            return local, True, how
        except RuntimeError as e:
            if not no_space(e) or self.cancelled():
                raise
            space_check(tmp, os.path.getsize(src_path), "마운트에서 바로 나누어도 조각을 둘 자리(원본 크기만큼)가")
            log.warning("자동 올리기: 임시 폴더 자리가 모자라 복사하지 않고 마운트에서 바로 나눕니다 (%s): %s", title, e)
            return src_path, False, "임시 폴더 자리가 모자라 마운트에서 바로 나눔"

    async def _remote_fetch(self, src_path, tmp, title, why=""):
        """rclone mount의 파일을 마운트를 거치지 않고 원격에서 tmp로 받는다"""
        dest = os.path.join(tmp, "src" + os.path.splitext(src_path)[1])
        try:
            os.remove(dest)   # 마운트로 복사하다 만 것
        except OSError:
            pass
        self.current = {"title": title, "phase": "원격에서 직접 받는 중 (마운트로 못 읽음)", "done": 0, "total": 0}

        def got(n):
            if self.current:
                self.current["done"] = n
        try:
            await mountfix.remote_copy(src_path, dest, got)
        except folder_watch.FolderError as e:
            raise RuntimeError(f"마운트로도 원격으로도 읽지 못했습니다 - {why}; {e}") from None
        return dest

    async def _probe_safe(self, path, tmp, title, kind, fetch=True):
        """마운트 파일을 제자리에서 ffprobe (음악·자막 확인). 못 읽으면 vfs/forget 후 다시,
        fetch면 그래도 안 될 때 원격에서 tmp로 받아 그것을 쓴다. 돌려주는 값: (경로, ffprobe 결과, 메모)"""
        info = await folder_watch.probe(path)
        if folder_watch.streams(info, kind) or not mountfix.mount_of(path):
            return path, info, ""
        why = "파일 정보를 읽지 못함 (ffprobe)"
        if await self._vfs_forget(path, why):
            info = await folder_watch.probe(path)
            if folder_watch.streams(info, kind):
                return path, info, "마운트 캐시 문제 → vfs/forget 후 정상"
        if not fetch:
            return path, info, ""
        local = await self._remote_fetch(path, tmp, title, why)
        info = await folder_watch.probe(local)
        if not folder_watch.streams(info, kind):
            raise RuntimeError("원격에서 직접 받은 파일도 읽지 못했습니다 (ffprobe) - 원본 파일 확인")
        return local, info, "마운트로 못 읽어 원격에서 직접 받음"

    async def _burn_source(self, local, sub_files, inside, tmp, title):
        """화면에 입힐 자막 파일 이름 (tmp 안, UTF-8). 한국어를 먼저: 한국어 자막 파일 > 영상 안의 한국어 글자 자막 >
        다른 자막 파일 > 영상 안의 다른 글자 자막. 못 고르면 None"""
        def ko(lang):
            return str(lang or "").lower() in ("ko", "kor", "korean", "kr", "ko-kr")
        order = [("file", f) for f in sub_files if ko(f[1])] + [("in", t) for t in inside if ko(t[1])] + \
                [("file", f) for f in sub_files if not ko(f[1])] + [("in", t) for t in inside if not ko(t[1])]
        for kind, x in order:
            if kind == "file":
                return os.path.basename(self.utf8_sub(x[0], os.path.join(tmp, f"burn.{x[2]}")))
            idx, _lang, isext = x
            raw = os.path.join(tmp, f"inside{idx}.{isext}")
            ok, err = await self._ffmpeg("-i", local, "-map", f"0:{idx}", "-c:s", "ass" if isext == "ass" else "srt", raw)
            if ok and os.path.exists(raw) and os.path.getsize(raw) > 0:
                return os.path.basename(self.utf8_sub(raw, os.path.join(tmp, f"burn.{isext}")))
            log.info("자동 올리기: 파일 안의 자막을 꺼내지 못했습니다 (%s): %s", title, err.strip()[-200:])
        return None

    async def _encode_burn(self, local, make, out, duration, title, tmp, burn_name):
        """자막을 입혀 인코딩 - 자막 때문에 실패하면(깨진 자막 등) 자막 없이 한 번 더. 돌려주는 값: (plan, 입혔는지, 못 입힌 까닭).
        다 만든 결과는 enc_cache에 남겨 두어 서버를 다시 켜도(업데이트 등) 같은 항목을 처음부터 다시 인코딩하지 않는다"""
        ck = self._enc_key(local, burn_name)
        hit = enc_cache_get(ck, out) if ck else None
        if hit:
            log.info("자동 올리기: 지난번에 다 만든 인코딩 결과를 씁니다 (%s)", title)
            self._set_phase("지난번에 인코딩해 둔 것을 씀")
            return folder_watch.Plan([], hit.get("notes") or [], (), hit.get("encoder") or "cpu"), bool(hit.get("burned")), hit.get("why") or ""
        res = await self._encode_burn_run(local, make, out, duration, title, tmp, burn_name)
        if ck and res[0] and os.path.exists(out):
            enc_cache_put(ck, out, {"notes": list(res[0][1]), "encoder": res[0].encoder, "burned": res[1], "why": res[2]})
        return res

    def _enc_key(self, local, burn_name):
        """인코딩 결과를 알아볼 키 (규칙·항목·원본 크기·자막·화질) - 항목을 모르면 None"""
        job = self.current_job or {}
        if not job.get("rule") or not job.get("key"):
            return None
        rule = next((r for r in common.load_settings()["rules"] if r["id"] == job["rule"]), {})
        try:
            size = os.path.getsize(local)
        except OSError:
            return None
        sub = ""
        if burn_name:
            try:
                with open(burn_name if os.path.isabs(burn_name) else os.path.join(os.path.dirname(local), burn_name), "rb") as f:
                    sub = hashlib.sha1(f.read()).hexdigest()[:12]
            except OSError:
                sub = str(burn_name)
        nb = "|copy" if (self._job or {}).get("no_encode") else ""
        return enc_cache_key(job["rule"], job["key"], f"{size}|{sub}|{rule.get('height')}{nb}|ako")   # ako: 한국어 음성 고정 뒤 결과

    async def _encode_burn_run(self, local, make, out, duration, title, tmp, burn_name):
        try:
            plan = await self._encode_plan(local, lambda enc: make(enc, burn_name), out, duration, title, tmp)
            return plan, bool(burn_name) and plan is not None and plan.encoder != "copy", ""
        except RuntimeError as e:
            if not burn_name:
                raise
            log.warning("자동 올리기: 자막을 입혀 인코딩하지 못해 자막 없이 다시 합니다 (%s): %s", title, e)
            plan = await self._encode_plan(local, lambda enc: make(enc, None), out, duration, title, tmp)
            return plan, False, "자막을 입히지 못해 파일로 올림 (자막 파일 확인)"

    async def _ffmpeg(self, *args):
        proc = await asyncio.create_subprocess_exec(transcode.ffmpeg_path(), "-v", "error", "-y", *args,
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _out, err = await proc.communicate()
        return proc.returncode == 0, err.decode("utf-8", "replace")[-300:]

    @staticmethod
    def utf8_sub(sub_path, dest):
        """자막 파일을 UTF-8로 맞춰 dest에 (우리말 자막은 CP949인 경우가 많은데 libass는 UTF-8을 기대)"""
        with open(sub_path, "rb") as f:
            raw = f.read()
        for enc in ("utf-8-sig", "cp949", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", "replace")
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        return dest

    async def _encode_plan(self, src_path, make, out, duration, title, cwd):
        """make(인코더) -> folder_watch.Plan 대로 인코딩 (손댈 것이 없으면 None). 설정의 인코더(자동이면 되는 하드웨어)로 하고,
        하드웨어 인코더가 실패하면 그 인코더는 빼고 CPU로 한 번 더"""
        st = common.load_settings()
        enc = await folder_watch.pick_encoder(st["encoder"], st["cpu_preset"])
        enc = {**(enc or {}), "hw_decode": st.get("hw_decode", True)}   # (그래픽 카드로 원본 풀기 - 설정에서 끌 수 있음)
        copy_enc = {"name": "cpu", "video_copy": True}
        if (self._job or {}).get("no_encode"):   # [인코딩 없이 올리기]: 영상은 복사, 소리 AAC·mp4로만
            enc = copy_enc
        plan = make(enc)
        if plan is None:
            return None
        for attempt in (1, 2, 3, 4):
            label = ", ".join(plan[1]) + (f" · {folder_watch.ENCODER_NAMES[plan.encoder]}" if plan.encoder in folder_watch.ENCODER_NAMES else "")
            try:
                await self._encode(src_path, plan[0], out, duration, title,
                                   "영상 그대로 담는 중" if plan.encoder == "copy" else f"인코딩 중 ({label})", cwd, pre=plan.pre,
                                   slot=plan.encoder != "copy")
                return plan
            except SkipEncode:   # 인코딩 중(또는 차례 기다리는 중)에 [인코딩 없이 올리기] - 영상은 그대로 복사해서 다시
                log.info("자동 올리기: %s - 인코딩 없이 올립니다 (영상 그대로, 소리 AAC·mp4로만)", title)
                plan = make(copy_enc)
                if plan is None:
                    return None
                continue
            except RuntimeError as e:
                if getattr(plan, "gpu_full", False) and not self.cancelled():
                    # 그래픽 칩에서 모두 하다 실패(그 코덱을 못 풂 등): 그래픽 칩 인코더는 그대로 두고 예전 방식으로
                    # (화면을 CPU로 내려받아 줄인 뒤 그래픽 칩으로 인코딩) - 인코더가 고장 났다고 기억하지 않는다
                    log.warning("자동 올리기: 그래픽 칩에서 모두 하지 못해 예전 방식으로 다시 합니다 (%s): %s", title, e)
                    enc = {**enc, "gpu_full": False}
                    plan = make(enc)
                    if plan is None:
                        return None
                    continue
                if attempt >= 3 or plan.encoder in ("cpu", "copy"):
                    raise
                log.warning("자동 올리기: %s 인코더 실패 - CPU로 다시 합니다: %s", plan.encoder, e)
                # 파일 탓일 수도 있으니 고장으로 못 박지 않는다 - 잊고, 다음 인코딩 때 hw_works가 짧은 시험으로 다시 확인
                folder_watch._HW_OK.pop(plan.encoder, None)
                plan = make({"name": "cpu", "preset": st["cpu_preset"]})

    async def _encode(self, src_path, args, out, duration, title, phase, cwd, pre=(), slot=True):
        """ffmpeg (pre) -i src args out (진행률·속도는 ffmpeg -progress로 self.current에). 동시에 encode_slots개까지.
        slot=False: 영상을 그대로 복사만 하는 것 (가벼워서 인코딩 차례를 기다리지 않는다)"""
        if not slot:
            self._copy_run = True
            try:
                return await self._encode_run(src_path, args, out, duration, title, phase, cwd, pre)
            finally:
                self._copy_run = False
        await self._encode_slot()
        try:
            await self._encode_run(src_path, args, out, duration, title, phase, cwd, pre)
        finally:
            self._encode_done()

    async def _encode_run(self, src_path, args, out, duration, title, phase, cwd, pre=()):
        cmd = [transcode.ffmpeg_path(), "-v", "error", "-y", "-nostats", "-progress", "pipe:1", *pre, "-i", os.path.abspath(src_path),
               *args, os.path.abspath(out)]
        self.current = {"title": title, "phase": phase, "done": 0, "total": int(duration * 1000) or 0}
        # 올리기 인코딩은 뒤 작업 - CPU는 가장 낮게, 디스크는 '보통의 가장 낮은 단계'(best-effort 7)로.
        # (예전의 idle(-c 3)은 다른 줄이 원본을 복사하는 동안 디스크를 거의 못 받아 0.1배속까지 느려졌다)
        ionice = shutil.which("ionice") if os.name != "nt" else None
        if ionice:
            cmd = [ionice, "-c", "2", "-n", str(ENCODE_IONICE.get(common._encode_priority(), 7)), *cmd]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=cwd,
                                                    **low_priority_kwargs())
        errs = []
        pause_task = asyncio.ensure_future(self._pause_while_playing(proc, phase))

        async def read_err():
            async for line in proc.stderr:
                errs.append(line.decode("utf-8", "replace"))
                del errs[:-20]
        err_task = asyncio.ensure_future(read_err())
        try:
            async for line in proc.stdout:   # out_time_ms=12345678 (이름과 달리 마이크로초)
                if (self._job or {}).get("no_encode") and not self._copy_run:   # [인코딩 없이 올리기] - 이 인코딩은 멈춘다
                    raise SkipEncode()
                k, _, v = line.decode("utf-8", "replace").strip().partition("=")
                if k == "out_time_ms" and v.isdigit() and self.current:
                    self.current["done"] = int(v) // 1000
                elif k == "speed" and self.current and v.strip() not in ("", "N/A"):   # "2.35x" - 재생 속도의 몇 배로 인코딩하는지
                    self.current["speed"] = v.strip()
            await proc.wait()
        finally:
            pause_task.cancel()
            if proc.returncode is None:   # 취소됨 (서버 끄기 등) - ffmpeg를 남기지 않는다
                _signal(proc, "SIGCONT")
                proc.kill()
                await proc.wait()
        await err_task
        if proc.returncode != 0 or not os.path.exists(out):
            raise RuntimeError(f"{phase.replace(' 중', '')} 실패: {''.join(errs).strip()[-300:]}")

    async def _pause_while_playing(self, proc, phase):
        """누가 서버 변환으로 재생하는 동안(아이폰·아이패드 Safari는 mkv·HEVC 등을 서버 변환으로 본다) 인코딩 ffmpeg를 잠시 멈춘다.
        CPU를 다 쓰는 인코딩이 돌면 재생용 변환이 첫 조각을 제때 못 만들어 재생이 실패한다"""
        paused = False
        try:
            while proc.returncode is None:
                busy = bool(self.playing())
                if busy != paused and _signal(proc, "SIGSTOP" if busy else "SIGCONT"):
                    paused = busy
                    self._set_phase("재생 중이라 잠시 멈춤 (재생이 끝나면 이어서)" if busy else phase)
                await asyncio.sleep(PAUSE_CHECK_SEC)
        finally:
            if paused:
                _signal(proc, "SIGCONT")

    async def _split(self, src_path, base, ext, duration, limit, title):
        """시간으로 n조각 [(경로, 시작초, 길이초)]. 한도의 몇 배인지만큼 같은 길이로 나눈다 - 한도의 2배까지는 반씩(50%),
        3배까지는 3분의 1씩. 장면마다 용량이 달라 한 조각이라도 한도를 넘으면 하나 더 잘게 다시"""
        n = max(2, math.ceil(os.path.getsize(src_path) / limit))
        r = self._resume
        if r and not r.get("drop"):   # 이어 올리기: 지난번과 같은 수로 나눠야 같은 시간 구간이 된다 (이미 올린 조각과 겹치지 않게)
            n = r["n"]
        while n <= MAX_PARTS:
            seg = duration / n
            out = []
            for i in range(n):
                path = part_name(base, i, ext)
                self.current = {"title": title, "phase": f"{n}개로 나누는 중 ({i + 1}/{n})", "done": i, "total": n}
                args = ["-ss", f"{i * seg:.3f}", "-i", src_path] + (["-t", f"{seg:.3f}"] if i < n - 1 else []) + \
                       ["-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero"] + \
                       (["-movflags", "+faststart"] if ext.lower() in STREAMABLE else []) + [path]   # 조각도 받기 전에 바로 재생되게
                ok, err = await self._ffmpeg(*args)
                if not ok:
                    raise RuntimeError(f"ffmpeg로 나누지 못했습니다: {err.strip()}")
                out.append((path, i * seg, seg if i < n - 1 else duration - i * seg))
            if all(os.path.getsize(p) <= limit for p, _s, _d in out):
                return out
            for p, _s, _d in out:
                os.remove(p)
            if r and not r.get("drop"):   # 같은 수로는 한도를 넘음 - 이어 올리지 못하고 처음부터 (올린 조각은 지운다)
                r["drop"] = True
            n += 1
        raise RuntimeError(f"{MAX_PARTS}개로 나눠도 한도를 넘습니다.")

    async def _cut_sub(self, src_path, out_base, start, dur, sext):
        """자막을 조각 시간(start~start+dur)만 남기고 0초부터 다시. ASS는 ASS로, 나머지는 SRT로.
        (ffmpeg의 자막 -ss/-t는 자막 파일에서 믿을 수 없어서 시간은 직접 옮긴다). 만든 파일 경로, 실패하면 None"""
        path = src_path
        if sext in ("smi", "vtt"):   # 먼저 SRT로
            path = f"{out_base}.full.srt"
            ok, _err = await self._ffmpeg("-i", src_path, "-c:s", "srt", path)
            if not ok:
                return None
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8-sig", "replace") if not raw.startswith(b"\xff\xfe") else raw.decode("utf-16")
        ext = "ass" if sext == "ass" else "srt"
        out = f"{out_base}.{ext}"
        cut = shift_ass(text, start, dur) if ext == "ass" else shift_srt(text, start, dur)
        if not cut.strip():
            return None
        with open(out, "w", encoding="utf-8") as f:
            f.write(cut)
        return out

    async def _fetch(self, cfg, src, path, dest):
        """Plex의 작은 파일(자막 등)을 받아 dest에. 실패하면 False"""
        from .compat import plex_headers
        try:
            async with self.http().get(f"{src['url']}{path}", headers=plex_headers(cfg, src.get("token")),
                                       ssl=None if src.get("verify_ssl", True) else False, timeout=ClientTimeout(total=60)) as r:
                if r.status != 200:
                    return False
                data = await r.read()
        except Exception:
            return False
        if not data:
            return False
        with open(dest, "wb") as f:
            f.write(data)
        return True

    async def _save_meta(self, rule, cfg, src, m, msgs, tmp):
        """올린 메시지들에 Plex 작품 정보를 붙여 둔다 (텔레그램 화면이 TMDB 없이도 포스터·줄거리·회차 정보를 보여 주게)"""
        if not msgs or not telegram_src.KEEP_PLEX_META:
            return
        try:
            show = m
            if m.get("type") == "episode" and m.get("grandparentRatingKey"):
                d = await self.plex_json(cfg, src, f"/library/metadata/{m['grandparentRatingKey']}")
                show = ((d.get("MediaContainer") or {}).get("Metadata") or [m])[0]
            art_dir = os.path.join(config_store.DATA_DIR, "telegram_thumbs", rule["tg"], "plex")
            os.makedirs(art_dir, exist_ok=True)

            async def keep(path, width):
                if not path:
                    return ""
                name = hashlib.sha1(f"{src['id']}:{path}:{width}".encode()).hexdigest()[:16] + ".jpg"
                dest = os.path.join(art_dir, name)
                if not os.path.exists(dest):
                    got = await self._art(cfg, src, path, width, tmp)
                    if not got:
                        return ""
                    shutil.move(got, dest)
                return f"/api/tg/{urllib.parse.quote(rule['tg'])}/plex-art/{name}"
            tv = m.get("type") == "episode"
            meta = {"id": None, "source": "plex", "kind": "tv" if tv else "movie",
                    "title": str(show.get("title") or ""), "original": str(show.get("originalTitle") or ""),
                    "year": str(show.get("year") or ""), "overview": str(show.get("summary") or ""),
                    "tagline": str(show.get("tagline") or ""),
                    "genres": [g.get("tag") for g in show.get("Genre") or [] if g.get("tag")],
                    "rating": round(float(show.get("audienceRating") or show.get("rating") or 0), 1) or None,
                    "runtime": round((m.get("duration") or 0) / 60000) or None,
                    "poster": await keep(show.get("thumb"), 500), "backdrop": await keep(show.get("art"), 1280),
                    "directors": [d.get("tag") for d in (m.get("Director") or show.get("Director") or []) if d.get("tag")][:3],
                    "cast": [{"name": r.get("tag", ""), "role": r.get("role", ""),
                              "thumb": r["thumb"] if str(r.get("thumb", "")).startswith("http") else ""}
                             for r in (show.get("Role") or m.get("Role") or [])[:15]],
                    "seasons": [],
                    # 이 영상의 원래 Plex 항목 - Plex에서 재생할 때 텔레그램 쪽을 먼저 틀 수 있게 (telegram_src.find_plex_copy)
                    "plex_src": src["id"], "plex_key": str(m.get("ratingKey") or "")}
            ep = None
            if tv:
                ep = {"season": m.get("parentIndex"), "ep": m.get("index"), "name": str(m.get("title") or ""),
                      "overview": str(m.get("summary") or ""), "still": await keep(m.get("thumb"), 300),
                      "air_date": str(m.get("originallyAvailableAt") or "")}
            telegram_src.plex_meta_put(rule["tg"], int(rule["channel"]), msgs, meta, ep)
        except Exception as e:   # 작품 정보는 덤 - 실패해도 올린 것은 그대로
            log.warning("자동 올리기 작품 정보 저장 실패: %s", e)

    async def _download(self, cfg, src, part_key, path, title, size):
        from .compat import plex_headers   # (순환 import를 피해 여기서)
        self.current = {"title": title, "phase": "Plex에서 받는 중", "done": 0, "total": size}
        url = f"{src['url']}{part_key}"
        async with self.http().get(url, params={"download": "1"}, headers=plex_headers(cfg, src.get("token")),
                                   ssl=None if src.get("verify_ssl", True) else False,
                                   timeout=ClientTimeout(total=None, sock_read=120)) as r:
            if r.status >= 400:
                raise RuntimeError(f"Plex에서 파일을 받지 못했습니다 (HTTP {r.status}).")
            got = 0
            with open(path, "wb") as f:
                async for chunk in r.content.iter_chunked(1024 * 1024):
                    await asyncio.to_thread(f.write, chunk)
                    got += len(chunk)
                    self.current["done"] = got
        if size and got != size:
            raise RuntimeError("Plex에서 파일을 끝까지 받지 못했습니다.")

    async def _art(self, cfg, src, path, width, tmp):
        """Plex 그림을 폭 width JPEG로 줄여 받아 임시 파일 경로. 없거나 못 받으면 None"""
        from .compat import plex_headers
        if not path:
            return None
        url = f"{src['url']}/photo/:/transcode?" + urllib.parse.urlencode(
            {"width": width, "height": width * 2, "minSize": 1, "upscale": 0, "format": "jpeg", "url": path})
        try:
            async with self.http().get(url, headers=plex_headers(cfg, src.get("token")), timeout=ClientTimeout(total=30),
                                       ssl=None if src.get("verify_ssl", True) else False) as r:
                if r.status != 200:
                    return None
                data = await r.read()
        except Exception:
            return None
        if not data:
            return None
        dest = os.path.join(tmp, f"art_{secrets.token_hex(4)}.jpg")
        with open(dest, "wb") as f:
            f.write(data)
        return dest
