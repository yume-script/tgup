# -*- coding: utf-8 -*-
# YMPlayer(https://github.com/yume-script/ym_player)의 ym_player/folder_watch.py에서 가져옴 - tools/sync_tgup_from_ymp.py로 다시 가져온다.
# 고칠 것은 YMPlayer 쪽을 고친 뒤 다시 가져오는 것이 좋다 (두 프로그램이 같게).
"""자동 올리기의 "폴더" 규칙: rclone 드라이브(또는 이 컴퓨터의 폴더)에 새로 올라온 동영상 찾기 + 텔레그램용 인코딩 계획.

폴더 칸에는 둘 중 하나를 적는다.
- 이 컴퓨터의 폴더 (절대 경로, 예: /mnt/gdrive/영화 - rclone mount로 붙인 드라이브도 여기)
- rclone 원격 "이름:경로" (예: gdrive:영화) - 서버에 rclone이 설치·설정돼 있어야 한다. 목록은 rclone lsjson,
  파일은 rclone copyto로 임시 폴더에 받아서 올린다.

인코딩(encode_plan): 텔레그램 앱·브라우저에서 바로 재생되게 H.264(yuv420p) + AAC를 mp4(faststart)에 담는다.
- 이미 그 모양이면 그대로 (mp4가 아니면 다시 담기만 - 화질 그대로)
- 720p보다 높은 영상은 용량과 상관없이 720p로 줄여 다시 인코딩 (규칙에서 480p/1080p/줄이지 않음도)
- 자막 파일(SRT 등)이 있으면 화면에 입혀 인코딩 - 텔레그램 앱에서도 자막이 보인다
"""
import asyncio
import hashlib
import json
import os
import re
import shutil

from . import compat as transcode

VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".avi", ".mov", ".ts", ".m2ts", ".webm", ".wmv", ".flv", ".mpg", ".mpeg"}
SUB_EXT = {"srt": "srt", "ass": "ass", "ssa": "ass", "smi": "smi", "vtt": "vtt"}
STABLE_SEC = 300          # 수정 시각이 이만큼 지났거나, 지난 확인 때와 크기가 같으면 다 올라온 것으로 본다
MAX_FILES = 200000
_REMOTE_RE = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_. -]*:.*")
TEXT_SUBS = {"subrip": "srt", "srt": "srt", "ass": "ass", "ssa": "ass", "mov_text": "srt", "webvtt": "srt", "text": "srt"}
# 그림 자막 (블루레이 PGS·DVD VobSub 등) - 글자가 아니라 텔레그램용 자막 파일로 옮길 수 없다
IMAGE_SUBS = {"hdmv_pgs_subtitle", "pgssub", "pgs", "dvd_subtitle", "vobsub", "dvb_subtitle", "dvbsub", "xsub"}
_KO_LANGS = {"kor", "ko", "kr", "korean", "ko-kr", "kor-kr"}
_KO_TITLE = re.compile(r"한국|한글|korean|\bkor\b|\bko\b", re.I)
_FORCED_TITLE = re.compile(r"forced|signs?(?:\s*[&/]\s*songs?)?\b|songs?\b|강제|간판|노래", re.I)
_LANG_NAMES = {"eng": "영어", "en": "영어", "jpn": "일본어", "ja": "일본어", "chi": "중국어", "zho": "중국어", "zh": "중국어",
               "chs": "중국어", "cht": "중국어", "spa": "스페인어", "fre": "프랑스어", "fra": "프랑스어", "ger": "독일어", "deu": "독일어",
               "rus": "러시아어", "por": "포르투갈어", "ita": "이탈리아어", "tha": "태국어", "vie": "베트남어", "ind": "인도네시아어", "ara": "아랍어"}


def classify_subs(tracks):
    """파일 안의 자막 트랙 [{codec, lang, title, forced}] -> {"usable", "korean", "unknown", "other": [언어], "image", "forced", "why"}.
    텔레그램에 소프트 자막으로 쓸 수 있는 것(usable): 글자 자막이면서 한국어이거나 언어 표시가 없는 것 (자막 팀 MKV는 표시가 없는 일이 많다).
    영어·일본어 등 다른 언어만 있거나, 그림 자막(PGS)만 있거나, 간판·노래만 옮긴 강제(forced) 트랙만 있으면 쓸 수 없다 -> 자막 파일을 기다린다."""
    out = {"usable": False, "korean": 0, "unknown": 0, "other": [], "image": 0, "forced": 0, "why": ""}
    for t in tracks or []:
        codec = str(t.get("codec") or "").lower()
        lang = str(t.get("lang") or "").strip().lower()
        title = str(t.get("title") or "")
        if codec in IMAGE_SUBS:
            out["image"] += 1
            continue
        if t.get("forced") or _FORCED_TITLE.search(title):
            out["forced"] += 1
            continue
        det = t.get("detected")   # 자막 글자를 5분 간격으로 읽어 본 결과 (detect_sub_langs) - 언어 표시보다 믿는다
        if det == "ko" or (det is None and (lang in _KO_LANGS or _KO_TITLE.search(title))):
            out["korean"] += 1
        elif det == "other" and lang in ("", "und", "unk", "mis", "zxx", *_KO_LANGS):
            name = "한국어 아님(내용 확인)"
            if name not in out["other"]:
                out["other"].append(name)
        elif lang in ("", "und", "unk", "mis", "zxx"):
            out["unknown"] += 1
        else:
            name = _LANG_NAMES.get(lang, lang)
            if name not in out["other"]:
                out["other"].append(name)
    out["usable"] = bool(out["korean"] or out["unknown"])
    if not out["usable"]:
        bits = []
        if out["other"]:
            bits.append(f"{'·'.join(out['other'])} 자막만")
        if out["image"]:
            bits.append("그림 자막(PGS)만" if not bits else "그림 자막")
        if out["forced"] and not bits:
            bits.append("간판·노래 자막만")
        out["why"] = ", ".join(bits) if bits else ""
    return out


def stream_tracks(info):
    """ffprobe 결과 -> classify_subs가 받는 모양 [{index, codec, lang, title, forced}]"""
    return [{"index": s.get("index"), "codec": s.get("codec_name", ""), "lang": (s.get("tags") or {}).get("language", ""),
             "title": (s.get("tags") or {}).get("title", ""),
             "forced": bool((s.get("disposition") or {}).get("forced"))} for s in streams(info, "subtitle")]


# ---------------------------------------------------------------------------
# 소프트 자막 내용으로 언어 알아보기: 언어 표시가 없거나 잘못 붙은 MKV가 많아서, 글자 자막 트랙을 5분 간격으로 조금씩 읽어
# 한글 비율로 한국어인지 본다 (영상 전체를 읽지 않음 - 그 지점 근처만)
# ---------------------------------------------------------------------------
SUB_SAMPLE_EVERY = 300      # 5분마다
SUB_SAMPLE_MAX = 8          # 최대 몇 군데 (5분·10분 … 40분)
SUB_SAMPLE_SPAN = 60        # 한 군데에서 읽는 길이(초)
_HANGUL = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]")
_LETTER = re.compile(r"[^\W\d_]")
_SRT_JUNK = re.compile(r"^\s*(\d+|\d{2}:\d{2}:\d{2}[,.]\d+\s*-->.*)\s*$")


def sample_times(dur, every=SUB_SAMPLE_EVERY, most=SUB_SAMPLE_MAX):
    """5분·10분·15분 … (영상 길이 안에서, 최대 most개). 5분보다 짧으면 처음부터 [0]"""
    dur = float(dur or 0)
    if dur <= 0:
        return [every * (i + 1) for i in range(min(3, most))]   # 길이를 모름: 5·10·15분 (없는 지점은 그냥 비어 있음)
    times = [t for t in range(every, int(dur) - 5, every)][:most]
    return times or [0]


def korean_ratio(text):
    """글자(문자) 중 한글 비율 (글자가 없으면 None)"""
    letters = _LETTER.findall(text or "")
    if len(letters) < 10:
        return None
    return len(_HANGUL.findall(text)) / len(letters)


def _srt_text(raw):
    lines = [re.sub(r"<[^>]+>|\{[^}]*\}", "", ln) for ln in raw.splitlines() if not _SRT_JUNK.match(ln)]
    return " ".join(x.strip() for x in lines if x.strip())


async def sample_sub_text(target, index, dur, headers=None, timeout=60):
    """자막 트랙(index)의 글자를 5분 간격으로 조금씩 읽는다 (ffmpeg -ss 앞으로 찾아가기 - 그 근처만 읽음)"""
    ff = transcode.ffmpeg_path()
    if not ff or index is None:
        return ""
    out = []
    for t in sample_times(dur):
        args = [ff, "-v", "error", "-nostdin", "-ss", str(t)]
        if headers:
            args += ["-headers", headers]
        args += ["-i", target, "-t", str(SUB_SAMPLE_SPAN), "-map", f"0:{int(index)}", "-f", "srt", "-"]
        try:
            code, raw, _err = await _run(*args, timeout=timeout)
        except (FolderError, OSError):
            continue
        if code == 0:
            out.append(_srt_text(raw.decode("utf-8", "replace")))
        if korean_ratio(" ".join(out)) is not None and len(" ".join(out)) > 400:   # 이만큼이면 충분
            break
    return " ".join(x for x in out if x)


async def detect_sub_langs(target, tracks, dur, headers=None):
    """글자 자막 트랙마다 내용으로 언어를 알아본다: t["detected"] = "ko" (한글 30% 이상) / "other" / 읽은 글자가 적으면 그대로.
    한국어로 표시된 트랙도 본다 (표시만 kor이고 내용은 영어인 경우). 그림 자막·강제(forced) 트랙은 보지 않는다"""
    for t in tracks or []:
        codec = str(t.get("codec") or "").lower()
        if codec in IMAGE_SUBS or codec not in TEXT_SUBS or t.get("forced") or t.get("index") is None:
            continue
        ratio = korean_ratio(await sample_sub_text(target, t["index"], dur, headers))
        if ratio is not None:
            t["detected"] = "ko" if ratio >= 0.3 else "other"
    return tracks


class FolderError(Exception):
    pass


def is_local_abs(folder):
    """이 컴퓨터의 절대 경로인지: /로 시작 (리눅스·맥), 윈도우는 "D:\\영상"·"D:/영상"·"\\\\서버\\공유"도"""
    folder = str(folder or "")
    if folder.startswith("/"):
        return True
    return os.name == "nt" and bool(re.match(r"^(?:[A-Za-z]:[\\/]|\\\\[^\\]+\\)", folder))


def is_remote(folder):
    """rclone 원격("이름:경로")인지. 이 컴퓨터의 폴더는 /로 시작한다 (윈도우는 드라이브 문자 "D:\\"도 이 컴퓨터)"""
    folder = str(folder or "")
    return not is_local_abs(folder) and bool(_REMOTE_RE.fullmatch(folder))


def clean_folder(folder):
    """설정 검사: 절대 경로 또는 rclone 원격. 아니면 ValueError"""
    folder = str(folder or "").strip()
    if not folder:
        raise ValueError("폴더 규칙에는 폴더(또는 rclone 원격 이름:경로)를 적어 주세요.")
    if "\x00" in folder or "\n" in folder:
        raise ValueError("폴더 이름에 쓸 수 없는 글자가 있습니다.")
    if folder.startswith("/"):
        return folder.rstrip("/") or "/"
    if is_local_abs(folder):   # 윈도우 "D:\\영상"
        return folder.rstrip("\\/") + ("\\" if re.fullmatch(r"[A-Za-z]:", folder.rstrip("\\/")) else "")
    if is_remote(folder):
        return folder
    raise ValueError("폴더는 /로 시작하는 경로(예: /mnt/gdrive/영화, 윈도우는 D:\\영화)나 rclone 원격(예: gdrive:영화)으로 적어 주세요.")


def key_hash(key):
    return hashlib.sha1(str(key).encode("utf-8")).hexdigest()[:16]


def rclone_path():
    return shutil.which(os.environ.get("MP_RCLONE") or "rclone")


def rclone_config():
    """rclone 설정 파일 - 서버가 rclone 설정을 만든 사용자와 다른 계정(systemd 서비스 등)으로 돌 때도 원격을 쓰게 찾아 둔다.
    MP_RCLONE_CONFIG > RCLONE_CONFIG > 내 ~/.config/rclone > 읽을 수 있는 /root·/home/*의 rclone.conf. 없으면 "" (rclone 기본값)"""
    import glob
    cands = [os.environ.get("MP_RCLONE_CONFIG"), os.environ.get("RCLONE_CONFIG"),
             os.path.expanduser("~/.config/rclone/rclone.conf"), "/root/.config/rclone/rclone.conf",
             *sorted(glob.glob("/home/*/.config/rclone/rclone.conf")), "/etc/rclone/rclone.conf", "/etc/rclone.conf"]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.R_OK):
            return c
    return ""


def rclone_cmd(*args):
    """[rclone, (--config 파일), *args]"""
    cfg = rclone_config()
    return [rclone_path(), *(["--config", cfg] if cfg else []), *args]


def rclone_mounts(mounts_file="/proc/mounts"):
    """이 컴퓨터에 rclone mount로 붙인 드라이브 [{"remote": "gdrive:", "path": "/mnt/gdrive"}]"""
    out = []
    try:
        with open(mounts_file, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        parts = line.split()
        if len(parts) >= 3 and "rclone" in parts[2]:
            unq = lambda v: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), v)   # /proc/mounts의 \040(빈칸) 등
            out.append({"remote": unq(parts[0]), "path": unq(parts[1])})
    return out


async def list_remotes():
    """rclone 원격 이름들 ["gdrive:", ...] 과 안내 (rclone이 없거나 원격이 없으면 왜인지)"""
    if not rclone_path():
        return [], "서버에서 rclone을 찾지 못했습니다 (PATH에 없음 - RCLONE_PATH에 실행 파일 경로를 적을 수 있습니다)."
    try:
        code, out, err = await _run(*rclone_cmd("listremotes"), timeout=20)
    except FolderError as e:
        return [], str(e)
    if code != 0:
        return [], f"rclone listremotes 실패: {err.strip()[-200:]}"
    remotes = [x.strip() for x in out.decode("utf-8", "replace").splitlines() if x.strip().endswith(":")][:50]
    if not remotes:
        return [], ("rclone 원격이 없습니다. 이 서버가 도는 계정에서 rclone 설정 파일을 읽을 수 없으면 "
                    "RCLONE_CONFIG에 rclone.conf 경로를 적어 주세요 (rclone config file 로 위치 확인).")
    return remotes, ""


async def list_dirs(path):
    """폴더 고르기: path 아래의 하위 폴더 이름들 (이 컴퓨터 폴더 또는 rclone 원격)"""
    if is_remote(path):
        rows = await _lsjson_dirs(path)
        return sorted(str(r.get("Name") or r.get("Path") or "") for r in rows if not str(r.get("Name") or "").startswith("."))[:1000]
    if not is_local_abs(path):
        raise FolderError("폴더는 /로 시작해야 합니다 (윈도우는 D:\\처럼 드라이브 문자로).")
    def scan_dirs():
        try:
            with os.scandir(path) as it:
                return sorted(e.name for e in it if not e.name.startswith(".") and e.is_dir())[:1000]
        except OSError as e:
            raise FolderError(f"폴더를 열 수 없습니다: {e.strerror or e}")
    return await asyncio.to_thread(scan_dirs)


async def _lsjson_dirs(target):
    if not rclone_path():
        raise FolderError("서버에 rclone이 없습니다.")
    code, out, err = await _run(*rclone_cmd("lsjson", "--dirs-only", "--no-mimetype", "--", target), timeout=120)
    if code != 0:
        raise FolderError(f"rclone 목록을 못 받았습니다: {err.strip()[-300:]}")
    try:
        rows = json.loads(out.decode("utf-8", "replace") or "[]")
    except ValueError:
        raise FolderError("rclone 목록을 읽지 못했습니다.")
    return rows if isinstance(rows, list) else []


def _join_remote(folder, rel):
    return f"{folder.rstrip('/')}/{rel}" if not folder.endswith(":") else f"{folder}{rel}"


NETWORK_FS = ("fuse.rclone", "rclone", "nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "fuse.mergerfs", "davfs", "fuse.gcsfuse")


def on_network_drive(path, mounts_file="/proc/mounts"):
    """그 파일이 rclone mount 같은 네트워크 드라이브에 있는지 (가장 길게 맞는 마운트의 종류로 본다).
    그런 파일을 그대로 인코딩하면 읽기가 느리고 끊겨서, 먼저 이 서버로 복사해 놓고 인코딩한다"""
    if os.name == "nt":   # 윈도우: 네트워크 드라이브(Z: 등)·UNC 경로(\\\\서버\\공유)·rclone mount(WinFsp)
        return _windows_network(path)
    path = _real(path)
    best, kind = "", ""
    try:
        with open(mounts_file, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return False
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mnt = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1])
        if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
            best, kind = mnt, parts[2]
    return kind in NETWORK_FS or "rclone" in kind


def _windows_network(path):
    """네트워크 드라이브·UNC 경로·rclone mount(WinFsp). rclone mount는 --network-mode가 아니면 GetDriveTypeW가
    3(DRIVE_FIXED, 로컬 디스크)을 돌려주므로 파일 시스템 이름(FUSE-rclone 등)으로도 본다"""
    path = os.path.abspath(path)
    if path.startswith("\\\\"):
        return True
    try:
        import ctypes
        root = os.path.splitdrive(path)[0] + "\\"
        k32 = ctypes.windll.kernel32
        if k32.GetDriveTypeW(root) == 4:   # DRIVE_REMOTE
            return True
        fs = windows_fs_name(root, k32)   # rclone(WinFsp): 'FUSE-rclone' (다른 WinFsp 드라이브도 'FUSE-…')
        return fs.startswith("fuse") or "rclone" in fs or fs == "winfsp"
    except Exception:  # noqa: BLE001
        return False


def windows_fs_name(root, k32=None):
    """'M:\\' -> 파일 시스템 이름 소문자 ('fuse-rclone', 'ntfs' …). 못 읽으면 ''"""
    try:
        import ctypes
        k32 = k32 or ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(64)
        if k32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, None, None, None, buf, len(buf)):
            return buf.value.lower()
    except Exception:  # noqa: BLE001
        pass
    return ""


def copy_file(src, dest, progress=None, chunk=4 * 1024 * 1024):
    """[스레드에서] 파일을 통째로 복사 (progress(받은 바이트))"""
    done = 0
    with open(src, "rb") as fi, open(dest, "wb") as fo:
        while True:
            buf = fi.read(chunk)
            if not buf:
                break
            fo.write(buf)
            done += len(buf)
            if progress:
                progress(done)
    return done


def _real(path):
    """실제 경로 (심볼릭 링크 따라감). Windows rclone/WinFsp 드라이브(M: 등)에서는 os.path.realpath가 실제 경로를
    묻는 API에서 [WinError 1005]로 실패한다 (폴더 확인·목록은 되는데) - 그럴 땐 abspath+normpath로"""
    try:
        return os.path.realpath(path)
    except OSError:
        return os.path.normpath(os.path.abspath(path))


def local_path(folder, key):
    """이 컴퓨터 폴더 안의 파일 경로 (폴더 밖을 가리키면 FolderError - '..'·다른 드라이브·절대 경로 키도)"""
    root = _real(folder)
    path = _real(os.path.join(root, key))
    try:
        inside = os.path.commonpath([os.path.normcase(root), os.path.normcase(path)]) == os.path.normcase(root)
    except ValueError:   # 서로 다른 드라이브
        inside = False
    if not inside:
        raise FolderError("폴더 밖의 파일입니다.")
    return path


async def _run(*args, timeout=600):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise FolderError(f"{os.path.basename(args[0])}이(가) {timeout}초 안에 끝나지 않았습니다.")
    return proc.returncode, out, err.decode("utf-8", "replace")


def _scan_local(folder, exts=None):
    exts = exts or VIDEO_EXT
    if not os.path.isdir(folder):
        raise FolderError(f"폴더가 없습니다 (드라이브가 붙어 있는지 확인): {folder}")
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in files:
            if n.startswith(".") or os.path.splitext(n)[1].lower() not in exts:
                continue
            p = os.path.join(root, n)
            try:
                s = os.stat(p)
            except OSError:
                continue
            out.append({"key": os.path.relpath(p, folder), "size": s.st_size, "mtime": int(s.st_mtime)})
            if len(out) >= MAX_FILES:
                return out
    return out


# 드라이브를 붙이는 자리 - 이 아래의 텅 빈 폴더가 루트(/) 파일 시스템에 있으면 마운트가 빠진 것일 수 있다
MOUNT_ROOTS = ("/mnt/", "/media/", "/run/media/", "/Volumes/")


def _mount_point(path, mounts_file="/proc/mounts"):
    """path가 들어 있는 마운트 위치 (/proc/mounts에서 가장 길게 맞는 것, 못 읽으면 os.path.ismount로 위로 올라가며)"""
    best = ""
    try:
        with open(mounts_file, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = None
    if lines is not None:
        for line in lines:
            parts = line.split()
            if len(parts) < 2:
                continue
            mnt = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1])
            if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
                best = mnt
        return best or "/"
    p = path
    while p and not os.path.ismount(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return p or "/"


def _empty_doubt_local(folder, mounts_file="/proc/mounts"):
    folder = str(folder)
    try:
        names = os.listdir(folder)
    except OSError as e:
        return f"폴더를 읽지 못했습니다 ({e.strerror or e})"
    if names or os.name == "nt":   # 하위 폴더·다른 파일이 보이면 제대로 읽은 것 (윈도우는 드라이브가 빠지면 폴더가 없어짐)
        return ""
    real = _real(folder)
    if real.startswith(MOUNT_ROOTS) and _mount_point(real, mounts_file) == "/":
        return "폴더가 텅 비어 있고 드라이브가 붙어 있지 않은 것 같습니다 (마운트 확인)"
    return ""


async def empty_doubt(folder, mounts_file="/proc/mounts"):
    """scan()이 동영상 0개를 돌려준 폴더를 '정말 빈 폴더'로 믿어도 되는지. 믿으면 "", 못 믿으면 까닭.
    rclone 원격은 scan()이 성공했으면 목록을 제대로 받은 것이다 (없는 경로·연결 실패는 FolderError).
    이 컴퓨터의 폴더는 열어 볼 수 있어야 하고, /mnt 같은 자리의 텅 빈 폴더가 드라이브 없이 루트에 있으면 못 믿는다"""
    if is_remote(folder):
        return ""
    return await asyncio.to_thread(_empty_doubt_local, folder, mounts_file)


def _parse_time(v):
    """rclone 시각 "2026-11-10T01:02:03.123456789+09:00" / "...Z" -> 유닉스 초 (못 읽으면 0)"""
    from datetime import datetime, timezone
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?$", str(v or "").strip())
    if not m:
        return 0
    tz = m.group(2) or "Z"
    dt = datetime.fromisoformat(m.group(1) + ("+00:00" if tz == "Z" else tz))
    return int(dt.astimezone(timezone.utc).timestamp())


async def _lsjson(target, recursive=True):
    rc = rclone_path()
    if not rc:
        raise FolderError("서버에 rclone이 없습니다 (rclone 원격을 쓰려면 rclone을 설치·설정해 주세요).")
    args = rclone_cmd("lsjson", "--files-only", "--no-mimetype", *(["-R"] if recursive else []), "--", target)
    code, out, err = await _run(*args, timeout=900)
    if code != 0:
        raise FolderError(f"rclone 목록을 못 받았습니다: {err.strip()[-300:]}")
    try:
        rows = json.loads(out.decode("utf-8", "replace") or "[]")
    except ValueError:
        raise FolderError("rclone 목록을 읽지 못했습니다.")
    return rows if isinstance(rows, list) else []


async def scan(folder, exts=None):
    """폴더 안의 동영상(exts를 주면 그 확장자 - 음악 규칙) [{key(폴더 기준 상대 경로), size, mtime}]"""
    exts = exts or VIDEO_EXT
    if not is_remote(folder):
        return await asyncio.to_thread(_scan_local, folder, exts)
    out = []
    for r in await _lsjson(folder):
        path = str(r.get("Path") or "")
        if not path or any(x.startswith(".") for x in path.split("/")) or os.path.splitext(path)[1].lower() not in exts:
            continue
        out.append({"key": path, "size": int(r.get("Size") or 0), "mtime": _parse_time(r.get("ModTime"))})
    return out[:MAX_FILES]


def _sub_match(stem, name):
    """같은 이름의 자막 (대소문자 무시): "영상.srt", "영상.ko.srt", "영상.kor.smi" -> (언어 꼬리, 확장자)"""
    root, ext = os.path.splitext(name)
    sext = SUB_EXT.get(ext[1:].lower())
    s, r = stem.casefold(), root.casefold()
    if not sext or not (r == s or r.startswith(s + ".")):
        return None
    tail = root[len(stem) + 1:] if r != s else ""
    return tail.split(".")[-1] if tail else "", sext


_LANG_TAIL = re.compile(r"[._ -](ko|kor|korean|kr|en|eng|english|ja|jpn|jp|zh|chi|chs|cht)$", re.I)


def match_subs(video_name, names):
    """영상 옆의 파일 이름들 중 그 영상의 자막 [(이름, 언어 꼬리, 확장자)].
    1) 같은 이름("영상.srt", "영상.ko.srt") 2) 없으면 같은 회차 표시(S01E02)가 든 자막 3) 그래도 없고 그 폴더에 영상이 하나뿐이면
    그 폴더의 자막 전부 (자막 이름이 릴리스 이름과 조금 다른 경우가 많아서 - 예: "Hope.2026.1080p.WEB-DL.ko.srt")"""
    stem = os.path.splitext(video_name)[0]
    exact = [(n, *hit) for n in names for hit in [_sub_match(stem, n)] if hit]
    if exact:
        return exact
    subs = [n for n in names if SUB_EXT.get(os.path.splitext(n)[1][1:].lower())]
    if not subs:
        return []

    def lang_of(n):
        m = _LANG_TAIL.search(os.path.splitext(n)[0])
        return m.group(1) if m else ""
    ep = _EP_RE.search(stem)
    if ep:
        tag = (int(ep.group(1)), int(ep.group(2)))
        same = [n for n in subs for m in [_EP_RE.search(os.path.splitext(n)[0])] if m and (int(m.group(1)), int(m.group(2))) == tag]
        if same:
            return [(n, lang_of(n), SUB_EXT[os.path.splitext(n)[1][1:].lower()]) for n in same]
        return []   # 회차가 있는 영상인데 같은 회차 자막이 없으면 다른 회차 자막을 붙이지 않는다
    videos = [n for n in names if os.path.splitext(n)[1].lower() in VIDEO_EXT]
    if len(videos) == 1:
        return [(n, lang_of(n), SUB_EXT[os.path.splitext(n)[1][1:].lower()]) for n in subs]
    return []


async def remote_size(folder, key):
    """rclone 원격 파일 하나의 크기 (모르면 0)"""
    d, base = os.path.split(key)
    try:
        rows = await _lsjson(_join_remote(folder, d) if d else folder, recursive=False)
    except FolderError:
        return 0
    return next((int(r.get("Size") or 0) for r in rows if str(r.get("Name") or r.get("Path") or "") == base), 0)


async def remote_names(folder, key):
    """rclone 원격에서 그 파일과 같은 폴더의 파일 이름들 (음악 규칙의 앨범 아트 찾기)"""
    d = os.path.dirname(key)
    try:
        return [str(r.get("Name") or r.get("Path") or "") for r in await _lsjson(_join_remote(folder, d) if d else folder, recursive=False)]
    except FolderError:
        return []


async def remote_subs(folder, key):
    """rclone 원격에서 영상 옆의 자막 파일 [(상대 경로, 언어 꼬리, 확장자)]"""
    d, base = os.path.split(key)
    target = _join_remote(folder, d) if d else folder
    names = [str(r.get("Name") or r.get("Path") or "") for r in await _lsjson(target, recursive=False)]
    return sorted((f"{d}/{n}" if d else n, lang, sext) for n, lang, sext in match_subs(base, names))


async def fetch(folder, key, dest, progress=None):
    """rclone 원격의 파일 하나를 dest로 받는다 (progress(받은 바이트)는 1초마다)"""
    rc = rclone_path()
    if not rc:
        raise FolderError("서버에 rclone이 없습니다.")
    proc = await asyncio.create_subprocess_exec(*rclone_cmd("copyto", "--", _join_remote(folder, key), dest),
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    task = asyncio.ensure_future(proc.communicate())
    folder_of = os.path.dirname(dest)
    while not task.done():
        await asyncio.wait([task], timeout=1)
        if progress:   # rclone은 받는 동안 이름 뒤에 .partial 등을 붙이기도 해서 임시 폴더의 그 이름으로 시작하는 파일을 본다
            try:
                got = sum(os.path.getsize(os.path.join(folder_of, n)) for n in os.listdir(folder_of)
                          if n.startswith(os.path.basename(dest)))
            except OSError:
                got = 0
            progress(got)
    _out, err = task.result()
    if proc.returncode != 0 or not os.path.exists(dest):
        raise FolderError(f"rclone으로 받지 못했습니다: {err.decode('utf-8', 'replace').strip()[-300:]}")


async def delete_source(folder, key):
    """규칙의 [원본 삭제]: 다 올린 원본 파일 하나를 지운다 (이 컴퓨터 폴더는 os.remove, rclone 원격은 rclone deletefile)"""
    if is_remote(folder):
        if not rclone_path():
            raise FolderError("서버에 rclone이 없습니다.")
        code, _out, err = await _run(*rclone_cmd("deletefile", "--", _join_remote(folder, key)), timeout=120)
        if code != 0:
            raise FolderError(f"rclone으로 지우지 못했습니다: {err.strip()[-300:]}")
        return
    path = local_path(folder, key)
    if not os.path.isfile(path):
        raise FolderError("파일이 없습니다 (이미 지워졌거나 옮겨짐).")
    await asyncio.to_thread(os.remove, path)


async def fetch_head(folder, key, dest, count=32 * 1024 * 1024, size=0):
    """원격 파일의 앞부분만 (안에 든 자막 트랙을 ffprobe로 보려고 - mkv는 트랙 정보가 앞에 있다).
    size(파일 크기)를 알면 끝부분도 받아 원래 자리에 둔 빈칸 많은(sparse) 파일로 - 트랙 정보(moov)가 끝에 있는 mp4도 읽힌다"""
    rc = rclone_path()
    if not rc:
        return False
    try:
        code, out, _err = await _run(*rclone_cmd("cat", "--count", str(count), "--", _join_remote(folder, key)), timeout=600)
    except FolderError:
        return False
    if code != 0 or not out:
        return False
    with open(dest, "wb") as f:
        f.write(out)
        if size and size > count * 2:
            try:
                code, tail, _err = await _run(*rclone_cmd("cat", "--offset", str(size - count), "--count", str(count), "--",
                                                          _join_remote(folder, key)), timeout=600)
            except FolderError:
                code, tail = 1, b""
            if code == 0 and tail:
                f.seek(size - len(tail))
                f.write(tail)
                f.truncate(size)
    return True


# ---------------------------------------------------------------------------
# 파일 이름 -> 캡션 값
# ---------------------------------------------------------------------------
_EP_RE = re.compile(r"(?<![A-Za-z0-9])S(\d{1,3})[\s._-]*E(\d{1,4})(?![0-9])", re.I)
_EONLY_RE = re.compile(r"(?<![A-Za-z0-9])E(?:P)?(\d{1,4})(?![0-9])", re.I)
_YEAR_RE = re.compile(r"(?<![0-9])(19\d{2}|20\d{2})(?![0-9])")
_JUNK_RE = re.compile(r"(?<![A-Za-z0-9])(?:\d{3,4}p|\d{6}|WEB-?DL|WEBRip|BluRay|BDRip|HDTV|x26[45]|H\.?26[45]|HEVC|AAC\d?(?:\.\d)?|"
                      r"DDP?\d?(?:\.\d)?|10bit|NF|AMZN|DSNP)(?![A-Za-z0-9]).*$", re.I)


def file_fields(key, library=""):
    """파일 이름 -> 캡션에 넣을 값 (Plex 규칙의 item_fields와 같은 칸)"""
    base = os.path.basename(key)
    stem = os.path.splitext(base)[0]
    text = re.sub(r"[._]+", " ", stem).strip()
    se = _EP_RE.search(text)
    season = episode = ""
    if se:
        season, episode = int(se.group(1)), int(se.group(2))
        cut = se.start()
    else:
        e = _EONLY_RE.search(text)
        if e:
            episode = int(e.group(1))
        cut = e.start() if e else None
    y = _YEAR_RE.search(text)
    year = y.group(1) if y else ""
    if cut is None:
        cut = y.start() if y and y.start() > 0 else None
    title = text[:cut] if cut else _JUNK_RE.sub("", text)
    title = re.sub(r"[\s\-\[(]+$", "", title).strip() or text
    code = (f"S{season:02d}E{episode:02d}" if season != "" else f"E{episode:02d}") if episode != "" else ""
    if code:
        name, show = f"{title} {code}", title
    else:
        name, show = (f"{title} ({year})" if year else title), ""
    from .plex_to_tg import _Blank
    return _Blank(name=name, title=title, year=year, show=show, season=season, episode=episode, code=code, summary="",
                  library=library, filename=base, genres="", tags="")


# ---------------------------------------------------------------------------
# 인코딩
# ---------------------------------------------------------------------------
async def probe(path):
    """ffprobe 결과 {"streams": [...], "format": {...}} (못 읽으면 {})"""
    fp = transcode.ffprobe_path()
    if not fp:
        return {}
    try:
        code, out, _err = await _run(fp, "-v", "error", "-show_streams", "-show_format", "-of", "json", path, timeout=180)
    except FolderError:
        return {}
    if code != 0:
        return {}
    try:
        return json.loads(out.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}


def streams(info, kind):
    return [s for s in info.get("streams") or [] if s.get("codec_type") == kind]


def text_subs(info, detected=None):
    """파일 안의 글자 자막 트랙 [(스트림 번호, 언어, 확장자)] - 한국어를 앞으로.
    detected {스트림 번호: "ko"/"other"} (detect_sub_langs - 자막 내용으로 본 것)가 있으면 언어 표시보다 그것을 믿는다"""
    detected = detected or {}
    out = []
    for s in streams(info, "subtitle"):
        ext = TEXT_SUBS.get(str(s.get("codec_name") or "").lower())
        if ext:
            i = int(s.get("index", 0))
            lang = str((s.get("tags") or {}).get("language") or "")
            if detected.get(i) == "ko":
                lang = "kor"
            elif detected.get(i) == "other" and lang.lower() in _KO_LANGS:
                lang = "und"
            out.append((i, lang, ext))
    return sorted(out, key=lambda x: x[1].lower() not in ("kor", "ko"))


def duration(info):
    for v in [(info.get("format") or {}).get("duration")] + [s.get("duration") for s in streams(info, "video")]:
        try:
            if float(v) > 0:
                return float(v)
        except (TypeError, ValueError):
            pass
    return 0.0


ENCODERS = ("auto", "cpu", "nvenc", "qsv", "vaapi")
ENCODER_NAMES = {"cpu": "CPU", "nvenc": "NVIDIA", "qsv": "Intel Quick Sync", "vaapi": "VAAPI"}
CPU_PRESETS = ("veryfast", "superfast", "ultrafast")
VAAPI_DEVICE = "/dev/dri/renderD128"


class Plan(tuple):
    """encode_plan 결과: (인자, 설명들) + pre(입력 앞에 둘 하드웨어 장치 인자), encoder(쓴 인코더)"""
    def __new__(cls, args, notes, pre=(), encoder="cpu"):
        obj = super().__new__(cls, (args, notes))
        obj.pre, obj.encoder = list(pre), encoder
        obj.gpu_full = False   # 풀기·줄이기·인코딩을 모두 그래픽 칩에서 (화면을 CPU로 내려받지 않음)
        return obj


def video_encoder(enc, crf, vf):
    """인코더별 (입력 앞 인자, -vf 필터 목록, 코덱 인자). 필터(줄이기·자막)는 CPU에서 하고 인코딩만 하드웨어로"""
    name = (enc or {}).get("name", "cpu")
    q = str(crf + 2)
    if name == "nvenc":
        return [], vf + ["format=yuv420p"], ["-c:v", "h264_nvenc", "-preset", "fast", "-rc", "vbr", "-cq", q, "-b:v", "0",
                                              "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if name == "qsv":
        return (["-init_hw_device", "qsv=hw", "-filter_hw_device", "hw"], vf + ["format=nv12", "hwupload=extra_hw_frames=64"],
                ["-c:v", "h264_qsv", "-preset", "faster", "-global_quality", q, "-profile:v", "high"])
    if name == "vaapi":
        return ["-vaapi_device", (enc or {}).get("device") or VAAPI_DEVICE], vf + ["format=nv12", "hwupload"], \
            ["-c:v", "h264_vaapi", "-qp", q, "-profile:v", "high"]
    preset = (enc or {}).get("preset") or "superfast"
    return [], vf, ["-c:v", "libx264", "-preset", preset if preset in CPU_PRESETS else "superfast", "-crf", str(crf),
                    "-profile:v", "high", "-level:v", "4.1", "-pix_fmt", "yuv420p"]


def hw_decode_args(enc):
    """하드웨어 인코더를 쓸 때 원본 디코딩(HEVC 등 - CPU를 가장 많이 씀)도 그래픽 카드로. 프레임은 메모리로 내려 받아
    자막 입히기·줄이기는 그대로 CPU에서 (그래픽 카드가 그 코덱을 못 풀면 ffmpeg가 알아서 CPU로)"""
    name = (enc or {}).get("name")
    dev = (enc or {}).get("device") or VAAPI_DEVICE
    if name in ("qsv", "vaapi") and os.path.exists(dev):
        return ["-hwaccel", "vaapi", "-hwaccel_device", dev]
    if name == "nvenc":
        return ["-hwaccel", "cuda"]
    return []


# 그래픽 칩(VAAPI - Intel·AMD)이 풀 수 있다고 보는 원본 코덱. 그 밖의 것(mpeg4 등)은 CPU로 풀어 올려 보낸다
GPU_DECODE = {"h264", "hevc", "mpeg2video", "vp9", "av1", "vc1"}


def gpu_full_ok(enc, v, burn_sub):
    """풀기·줄이기·인코딩을 모두 그래픽 칩에서 할 수 있나: Intel·AMD 하드웨어 인코더 + 그래픽 카드로 원본 풀기 켬 +
    자막을 입히지 않음(글자를 그리는 것은 CPU) + 그래픽 칩이 푸는 코덱. 예전엔 늘 화면을 CPU로 내려받아 CPU가 줄이고 다시
    올려 보냈다 - CPU가 바쁜 서버(N100 등)에서는 그 왕복 때문에 0.1배속까지 느려졌다"""
    enc = enc or {}
    return (enc.get("name") in ("qsv", "vaapi") and enc.get("hw_decode", True) and enc.get("gpu_full", True) and not burn_sub
            and str((v or {}).get("codec_name") or "") in GPU_DECODE and os.path.exists(enc.get("device") or VAAPI_DEVICE))


_HW_OK = {}


async def hw_works(name):
    """이 서버에서 그 하드웨어 인코더로 짧은 영상을 실제로 만들 수 있나 (한 번 해 보고 기억)"""
    if name in _HW_OK:
        return _HW_OK[name]
    ok = False
    ff = transcode.ffmpeg_path()
    if ff and (name != "vaapi" or os.path.exists(VAAPI_DEVICE)):
        pre, vf, codec = video_encoder({"name": name}, 23, ["scale=-2:144"])
        try:
            code, _out, _err = await _run(ff, "-v", "error", "-y", *pre, "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1",
                                          "-vf", ",".join(vf), *codec, "-f", "null", "-", timeout=60)
            ok = code == 0
        except (FolderError, OSError):
            ok = False
    _HW_OK[name] = ok
    return ok


async def pick_encoder(setting="auto", preset="superfast"):
    """설정(auto/cpu/nvenc/qsv/vaapi) -> 쓸 인코더 {"name", "preset"}. auto는 되는 하드웨어(NVIDIA > Intel > VAAPI), 없으면 CPU"""
    names = ("nvenc", "qsv", "vaapi") if setting == "auto" else (setting,) if setting in ENCODERS[2:] else ()
    for n in names:
        if await hw_works(n):
            return {"name": n, "preset": preset}
    return {"name": "cpu", "preset": preset}


def is_korean_audio(s):
    tags = s.get("tags") or {}
    lang = str(tags.get("language") or "").strip().lower()
    return lang in _KO_LANGS or bool(_KO_TITLE.search(str(tags.get("title") or "")))


def pick_audio(info):
    """올릴 음성 트랙: 한국어(언어 표시 kor/ko 또는 제목에 한국어)가 있으면 그것, 없으면 첫 트랙 -> (트랙, 한국어인지, 음성 트랙 수)"""
    auds = streams(info, "audio")
    if not auds:
        return None, False, 0
    ko = next((s for s in auds if is_korean_audio(s)), None)
    return (ko or auds[0]), ko is not None, len(auds)


def encode_plan(info, ext, height_cap, burn_sub=None, enc=None):
    """텔레그램에서 바로 재생되게 할 ffmpeg 인자 (출력 파일 앞까지) - 손댈 것이 없으면 None.
    height_cap보다 높은 영상은 용량과 상관없이 그 높이로 줄인다 (0이면 줄이지 않음). burn_sub: 화면에 입힐 자막 파일 이름
    (ffmpeg를 그 폴더에서 돌린다). enc: pick_encoder 결과 (없으면 CPU). 돌려주는 값: Plan((인자, 설명들), pre, encoder)"""
    v = (streams(info, "video") or [None])[0]
    a, a_ko, n_audio = pick_audio(info)   # 한국어 음성으로 고정 (음성이 여럿이면 한국어 하나만 담는다)
    first_audio = (streams(info, "audio") or [None])[0]
    if not v:
        raise FolderError("영상 트랙이 없는 파일입니다.")
    if (enc or {}).get("video_copy"):   # [인코딩 없이 올리기]: 영상은 그대로 복사 (줄이기·자막 입히기 없음) - 소리 AAC·mp4로 담기만
        height_cap, burn_sub = 0, None
    h = int(v.get("height") or 0)
    scale = bool(height_cap and h > height_cap)
    v_ok = (str(v.get("codec_name")) == "h264" and str(v.get("pix_fmt")) in ("yuv420p", "yuvj420p")
            and "10" not in str(v.get("profile") or "") and "4:4" not in str(v.get("profile") or "")
            and not scale and not burn_sub) or bool((enc or {}).get("video_copy"))
    a_ok = a is None or str(a.get("codec_name")) == "aac"   # 텔레그램 앱은 AAC여야 소리가 끊기지 않는다 (MP3·AC3·DTS 등은 AAC로)
    a_first = a is first_audio   # 텔레그램은 첫 음성 트랙을 튼다 - 한국어가 뒤에 있으면 다시 담아야 함
    if v_ok and a_ok and a_first and ext.lower() in (".mp4", ".m4v"):
        return None
    notes, pre = [], []
    a_map = f"0:{int(a['index'])}" if a is not None and a.get("index") is not None else "0:a:0?"
    args = ["-map", "0:v:0", "-map", a_map, "-sn", "-dn"]
    if v_ok:
        args += ["-c:v", "copy"]
    else:
        vf = []
        if scale:
            vf.append(f"scale=-2:{height_cap}")
            notes.append(f"{height_cap}p로 줄임")
        if burn_sub:
            vf.append(f"subtitles=filename={burn_sub}")
            notes.append("자막 입힘")
        if not scale and not burn_sub:
            notes.append("H.264로 인코딩")
        gpu = gpu_full_ok(enc, v, burn_sub)
        if gpu:   # 화면이 그래픽 칩 메모리에 그대로 - 줄이기(scale_vaapi)·10비트 -> 8비트(nv12)도 그래픽 칩이, 인코딩은 h264_vaapi
            pre = ["-hwaccel", "vaapi", "-hwaccel_device", (enc or {}).get("device") or VAAPI_DEVICE, "-hwaccel_output_format", "vaapi"]
            vf = [f"scale_vaapi=w=-2:h={height_cap}:format=nv12" if scale else "scale_vaapi=format=nv12"]
            codec = ["-c:v", "h264_vaapi", "-qp", str((23 if scale else 21) + 2), "-profile:v", "high"]
            notes.append("그래픽 칩에서 모두")
        else:
            pre, vf, codec = video_encoder(enc, 23 if scale else 21, vf)
            if (enc or {}).get("hw_decode", True):
                pre = hw_decode_args(enc) + pre
        args += (["-vf", ",".join(vf)] if vf else []) + codec
    if a is None:
        pass
    elif a_ok:
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", "aac", "-ac", "2", "-b:a", "192k"]
        notes.append("소리 AAC로")
    if a is not None:
        args += ["-disposition:a:0", "default"]
        if a_ko:
            args += ["-metadata:s:a:0", "language=kor"]
        if n_audio > 1:
            notes.append("한국어 음성만" if a_ko else "첫 음성만 (한국어 음성 없음)")
    if v_ok and a_ok and a_first:
        notes.append("mp4로 다시 담음")
    plan = Plan(args + ["-movflags", "+faststart"], notes, pre, "copy" if v_ok else (enc or {}).get("name", "cpu"))
    plan.gpu_full = bool(not v_ok and gpu)
    return plan
