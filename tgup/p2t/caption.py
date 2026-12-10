# -*- coding: utf-8 -*-
"""자동 올리기 캡션·제목·회차 키, 나눈 영상에 맞춰 자막(SRT·ASS) 자르기 (tgup/plex_to_tg.py에서 나눔)"""
import os
import re
import unicodedata

from .. import folder_watch, music, tgaccount as telegram_src
from .common import DEFAULT_CAPTION, KEEP_HISTORY


# ---------------------------------------------------------------------------
# 캡션
# ---------------------------------------------------------------------------
class _Blank(dict):
    def __missing__(self, key):
        return ""


def _plain_title(title, show):
    """에피소드 제목이 쓸모없으면(파일 이름 그대로, 작품 이름 반복, "Episode 4") 빈 칸"""
    t = title.strip()
    squash = lambda x: re.sub(r"[\s._\-:~]+", "", x).casefold()
    if not t or (show and squash(t).startswith(squash(show)[:12])):
        return ""
    if re.search(r"\d{3,4}p|\bS\d+E\d+|\.E\d+\.", t, re.I) or re.fullmatch(r"(?:episode|ep\.?|에피소드)\s*\d+|제?\s*\d+\s*화", t, re.I):
        return ""
    return t


def item_fields(m, section_title=""):
    """Plex 메타데이터 -> 캡션에 넣을 값들"""
    kind = m.get("type", "")
    title = str(m.get("title") or "")
    year = str(m.get("year") or "")
    if kind == "episode":
        show = str(m.get("grandparentTitle") or "")
        s, e = m.get("parentIndex"), m.get("index")
        code = f"S{int(s):02d}E{int(e):02d}" if isinstance(s, int) and isinstance(e, int) else ""
        ep_title = _plain_title(title, show)
        name = " ".join(x for x in (show, code) if x) + (f" - {ep_title}" if ep_title else "")
    else:
        show, s, e, code = "", "", "", ""
        name = f"{title} ({year})" if year else title
    part = (((m.get("Media") or [{}])[0].get("Part") or [{}])[0])
    genres = [g.get("tag", "") for g in m.get("Genre") or [] if g.get("tag")]
    tmdb = next((str(g.get("id"))[7:] for g in m.get("Guid") or [] if str(g.get("id") or "").startswith("tmdb://")), "")
    return _Blank(name=name, title=title, year=year, show=show, season=s if s is not None else "", episode=e if e is not None else "",
                  tmdb=f"{kind}:{tmdb}" if tmdb else "",
                  code=code, summary=str(m.get("summary") or "").strip(), library=section_title,
                  filename=os.path.basename(str(part.get("file") or "")), genres=", ".join(genres),
                  tags=" ".join("#" + re.sub(r"\s+", "_", g) for g in genres))


def _name_key(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(text or "")).casefold())


def episode_key(fields):
    """드라마 회차 표시 (작품 이름 키, 시즌, 회차) - 회차가 아니면 None.
    텔레그램 색인과 같은 방법(파일 이름·캡션에서 읽음)으로 - ST/SW 태그, mp4/mkv, 해상도는 보지 않는다"""
    finder = getattr(telegram_src, "_episode_info", None)
    if finder:
        info = finder(fields.get("name") or "", fields.get("filename") or "")
        if info:
            return info
    if fields.get("show") and fields.get("episode") not in ("", None):
        try:
            return _name_key(fields["show"]), int(fields.get("season") or 1) % 100, int(fields["episode"])
        except (TypeError, ValueError):
            return None
    return None


def ep_label(epk):
    return f"{epk[0]}|{epk[1]}|{epk[2]}" if epk else ""


def trim_history(hist):
    """기록은 계정마다 KEEP_HISTORY개까지 (새것이 앞)"""
    seen, out = {}, []
    for h in hist:
        k = h.get("tg", "")
        seen[k] = seen.get(k, 0) + 1
        if seen[k] <= KEEP_HISTORY:
            out.append(h)
    return out


def clean_key(key):
    """폴더 규칙 안의 상대 경로 (앞뒤 /, 역슬래시 정리). 폴더 밖(..)이나 절대 경로면 "" """
    parts = [p for p in str(key or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
        return ""
    return "/".join(parts)


def rule_exts(rule):
    """폴더 규칙이 보는 확장자 (음악 규칙이면 음악 파일)"""
    return music.AUDIO_EXT if rule.get("media") == "music" else folder_watch.VIDEO_EXT


def music_title(key):
    """진행 목록에 보일 곡 이름 (폴더 이름으로 짐작 - 태그는 올릴 때 읽는다)"""
    g = music.from_path(key)
    return " - ".join(x for x in (g.get("artist"), g.get("title")) if x) or os.path.basename(key)


def make_caption(template, fields):
    try:
        text = str(template or DEFAULT_CAPTION).format_map(fields)
    except (ValueError, IndexError, AttributeError):   # 중괄호를 잘못 쓴 틀
        text = DEFAULT_CAPTION.format_map(fields)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:1020] + ("…" if len(text) > 1020 else "")


# ---------------------------------------------------------------------------
# 자막 시간 옮기기 (나눈 영상의 조각마다)
# ---------------------------------------------------------------------------
_SRT_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _srt_sec(m):
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4).ljust(3, "0")) / 1000


def _srt_fmt(t):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def shift_srt(text, start, dur):
    """SRT에서 start~start+dur에 걸치는 줄만 남기고 start만큼 당긴다 (번호는 다시 매김)"""
    out, n = [], 0
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = block.splitlines()
        i = next((k for k, ln in enumerate(lines) if "-->" in ln), None)
        if i is None:
            continue
        times = _SRT_TIME.findall(lines[i])
        ts = [m for m in _SRT_TIME.finditer(lines[i])]
        if len(times) < 2:
            continue
        a, b = _srt_sec(ts[0]), _srt_sec(ts[1])
        if b <= start or a >= start + dur:
            continue
        n += 1
        out.append("\n".join([str(n), f"{_srt_fmt(a - start)} --> {_srt_fmt(min(b, start + dur) - start)}", *lines[i + 1:]]))
    return "\n\n".join(out) + "\n" if out else ""


def _ass_sec(v):
    h, m, sec = v.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def _ass_fmt(t):
    cs = int(round(max(0.0, t) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def shift_ass(text, start, dur):
    """ASS의 Dialogue 줄만 시간을 옮긴다 (머리·스타일은 그대로)"""
    out = []
    for ln in text.splitlines():
        if ln.startswith("Dialogue:"):
            head, rest = ln.split(":", 1)
            f = rest.split(",", 9)
            try:
                a, b = _ass_sec(f[1]), _ass_sec(f[2])
            except (IndexError, ValueError):
                continue
            if b <= start or a >= start + dur:
                continue
            f[1], f[2] = _ass_fmt(a - start), _ass_fmt(min(b, start + dur) - start)
            ln = head + ":" + ",".join(f)
        out.append(ln)
    return "\n".join(out) + "\n"
