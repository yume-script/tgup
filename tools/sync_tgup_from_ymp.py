#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YMPlayer(ym_player)의 자동 올리기 코드를 tgup/로 가져온다 (같은 사람이 만든 두 프로그램이 같은 기능을 쓰도록).

  python3 tools/sync_tgup_from_ymp.py /경로/ym_player

ym_player/plex_to_tg.py, ym_player/folder_watch.py(, ym_player/iptv.py · cronexpr.py · _vendor/epg2xml - TV 녹화의 M3U·편성표 읽기와 내장 EPG)를 복사하고, YMPlayer에만 있는 것(소스 설정·텔레그램 색인·
서버의 Plex 헤더)을 tgup의 작은 대신할 것(compat, tgaccount)으로 바꾼다. 바꿀 곳을 못 찾으면 멈춘다.
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD = ("# -*- coding: utf-8 -*-\n"
        "# YMPlayer(https://github.com/yume-script/ym_player)의 {name}에서 가져옴 - tools/sync_tgup_from_ymp.py로 다시 가져온다.\n"
        "# 고칠 것은 YMPlayer 쪽을 고친 뒤 다시 가져오는 것이 좋다 (두 프로그램이 같게).\n")


def rep(s, a, b, n=1):
    if s.count(a) != n:
        raise LookupError(f"바꿀 곳을 찾지 못했습니다 ({s.count(a)}/{n}): {a[:80]!r}")
    return s.replace(a, b)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = os.path.join(sys.argv[1], "ym_player")
    out = os.path.join(ROOT, "tgup")
    files = []
    # YMPlayer 1.3.66부터 자동 올리기(plex_to_tg.py)는 tgup에만 있고 folder_watch.py도 따로 고쳐 와서, 바꿀 곳이 맞지 않으면
    # 그 파일은 tgup 쪽이 원본이 된 것으로 보고 건너뛴다 (iptv.py는 그대로 가져옴)
    for name, fix in (("plex_to_tg.py", ptg), ("folder_watch.py", fw)):
        path = os.path.join(src, name)
        if not os.path.exists(path):
            print(f"{name}: YMPlayer에 없음 - 건너뜀 (tgup/{name}이 원본)")
            continue
        with open(path, encoding="utf-8") as f:
            try:
                files.append((name, fix(f.read())))
            except LookupError as e:
                print(f"{name}: 건너뜀 - {e}")
    for name in ("iptv.py", "cronexpr.py"):   # (순수 함수 - 그대로)
        with open(os.path.join(src, name), encoding="utf-8") as f:
            files.append((name, f.read()))
    for name, text in files:
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            f.write(HEAD.format(name=f"ym_player/{name}") + text)
    # 내장 EPG의 epg2xml (고치지 않은 외부 코드 - 폴더째). tgup/epgmaker.py는 tgup에 맞게 고친 것이라 가져오지 않음
    vend = os.path.join(out, "_vendor", "epg2xml")
    shutil.rmtree(vend, ignore_errors=True)
    shutil.copytree(os.path.join(src, "_vendor", "epg2xml"), vend, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(", ".join(f"tgup/{n}" for n, _ in files) + ", tgup/_vendor/epg2xml를 가져왔습니다.")


def ptg(p):
    p = rep(p, "from . import config_store, folder_watch, telegram_src, transcode",
            "from . import compat as config_store, compat as transcode, folder_watch, tgaccount as telegram_src")
    p = rep(p, "from .server import plex_headers", "from .compat import plex_headers", 3)
    # Plex 서버가 보는 경로 -> 이 프로그램이 보는 경로 (.env의 PLEX_PATH_MAP)
    p = rep(p, 'local_file = str(part.get("file") or "")', 'local_file = config_store.local_path(str(part.get("file") or ""))')
    # 작품 정보(포스터·줄거리)는 YMPlayer의 텔레그램 색인에만 쓰인다 - 여기서는 남기지 않는다
    p = rep(p, '''        if not msgs:
            return
        try:
            show = m''', '''        if not msgs or not telegram_src.KEEP_PLEX_META:
            return
        try:
            show = m''')
    return p


def fw(w):
    w = rep(w, "from . import transcode", "from . import compat as transcode")
    # 안내 문구의 환경변수 이름은 이 프로그램 것으로 (compat이 RCLONE_PATH/RCLONE_CONFIG를 MP_…로 넘겨 준다)
    w = rep(w, "MP_RCLONE에 실행 파일 경로를", "RCLONE_PATH에 실행 파일 경로를")
    w = rep(w, "MP_RCLONE_CONFIG에 rclone.conf 경로를", "RCLONE_CONFIG에 rclone.conf 경로를")
    return w


if __name__ == "__main__":
    main()
