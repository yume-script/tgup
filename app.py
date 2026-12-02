#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""텔레그램 자동 올리기 (tgup) - 독립 실행 진입점

Plex 라이브러리나 rclone 드라이브에 새로 들어온 동영상(·음악)을 내 텔레그램 계정으로 채널에 올린다.
예전에는 BookOasisAssistant(BOA) 안의 모듈이었다 - 설정·텔레그램 세션(data/tgup)은 그대로 옮겨 쓸 수 있다 (README).

  python3 app.py            관리 화면 + 자동 올리기 (상주)
  python3 app.py --check    설정만 점검하고 끝냄 (.env, ffmpeg, rclone, Plex, 텔레그램 API)

설정은 .env (env.example 참고), 규칙·계정은 화면에서 (DATA_DIR/tgup/settings.json).
"""
import ipaddress
import logging
import os
import shutil
import signal
import sys
import threading

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import config  # noqa: E402

config.load_env()  # tgup.compat이 DATA_DIR을 정하기 전에

from core import auth  # noqa: E402
from core.web import make_server  # noqa: E402

log = logging.getLogger("tgup")


def _is_loopback(host):
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check():
    """설정 점검 - 문제 수만큼 1 (없으면 0)"""
    from tgup import compat, plex_to_tg
    problems = 0
    print(f"버전             : {config.version()}")
    print(f".env             : {config.ENV_PATH}" + ("" if os.path.exists(config.ENV_PATH) else "  (없음 - env.example을 복사하세요)"))
    print(f"데이터           : {compat.DATA_DIR}")
    for name, path in (("ffmpeg", compat.ffmpeg_path()), ("ffprobe", compat.ffprobe_path())):
        print(f"{name:<17}: {path or '✗ 없음 (인코딩·나눠 올리기에 필요 - FFMPEG_PATH / FFPROBE_PATH)'}")
        problems += 0 if path else 1
    rclone = config.env("RCLONE_PATH", "rclone") or "rclone"
    print(f"rclone           : {shutil.which(rclone) or rclone + ' (못 찾음 - 폴더 규칙의 드라이브 목록·VFS 새로고침에 씀)'}")
    try:
        import aiohttp  # noqa: F401
        import telethon  # noqa: F401
        print("파이썬 모듈      : ✓ aiohttp, telethon")
    except ImportError as error:
        print(f"파이썬 모듈      : ✗ {error} - pip install -r requirements.txt")
        problems += 1
    plex = compat.plex_conf()
    print(f"Plex             : {plex['url'] or '없음 (Plex 규칙을 쓸 때만 PLEX_URL / PLEX_TOKEN)'}")
    st = plex_to_tg.load_settings()
    print(f"규칙             : {len(st['rules'])}개")
    api_id = config.env("TGUP_API_ID") or (compat.load().get("telegram") or {}).get("api_id")
    print(f"텔레그램 API     : {'✓' if api_id else '아직 없음 - 화면의 [텔레그램 계정]에서 넣거나 .env의 TGUP_API_ID / TGUP_API_HASH'}")
    return 1 if problems else 0


def main():
    config.utf8_console()
    level = getattr(logging, config.env("LOG_LEVEL", "INFO").upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    os.makedirs(config.data_dir(), exist_ok=True)
    if "--check" in sys.argv:
        return check()

    host = config.env("WEB_HOST", "127.0.0.1") or "127.0.0.1"
    port = config.env_int("WEB_PORT", 5933)
    if auth.bootstrap_from_env():  # 사용자가 없으면 .env의 WEB_USER/WEB_PASSWORD로 첫 관리자를 만든다
        log.info("로그인 계정 '%s'을(를) .env의 WEB_USER/WEB_PASSWORD로 만들었습니다. 이후 비밀번호는 화면에서 바꿉니다.",
                 config.env("WEB_USER", "admin") or "admin")
    if auth.needs_setup() and not _is_loopback(host) and not config.env_bool("WEB_ALLOW_NO_AUTH"):
        # 계정이 없으면 처음 연 사람이 관리자를 만들 수 있으므로 외부에 그대로 열지 않는다
        log.error("로그인 계정이 없어 %s에 열 수 없습니다 (텔레그램 계정을 다루는 화면). "
                  ".env에 WEB_USER/WEB_PASSWORD를 넣어 첫 관리자를 만들거나, WEB_HOST=127.0.0.1로 열어 화면에서 만드세요.", host)
        return 2

    stop_event = threading.Event()
    from core import memtrim
    memtrim.start_loop(stop_event)   # 10분마다 쓰고 난 메모리를 OS에 (스왑 줄이기)
    from tgup import service as tgup_service
    tgup_service.start(stop_event)   # Plex·rclone 드라이브의 새 동영상 → 텔레그램 채널 (규칙이 있을 때만 실제로 올림)
    server = make_server(host, port)

    def on_signal(signum, _frame):
        log.info("종료 신호(%s)를 받았습니다.", signal.Signals(signum).name)
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    log.info("텔레그램 자동 올리기 %s - 관리 화면: http://%s:%d/  (데이터: %s)", config.version(), host, port, config.data_dir())
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        server.server_close()
        try:
            tgup_service.RUNNER.stop()
        except Exception:  # noqa: BLE001
            log.exception("자동 올리기를 멈추다 실패")
    log.info("종료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
