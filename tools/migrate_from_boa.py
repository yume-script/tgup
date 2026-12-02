#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BOA(BookOasisAssistant)의 텔레그램 자동 올리기를 이 프로그램(tgup)으로 옮긴다.

  python3 tools/migrate_from_boa.py /opt/bookoasis_assistant            미리 보기 (아무것도 안 바꿈)
  python3 tools/migrate_from_boa.py /opt/bookoasis_assistant --apply    옮기기
      --users   BOA의 로그인 계정(users.json·secret.key)도 가져온다 (같은 아이디·비밀번호로 로그인)

옮기는 것
  1) BOA의 DATA_DIR/tgup 폴더 전체 -> 이 프로그램의 DATA_DIR/tgup
     (규칙·설정 settings.json, 텔레그램 세션(다시 로그인할 필요 없음), 진행·기록, 페이지 감시, 채널 복사 작업)
  2) BOA .env의 자동 올리기 관련 값 -> 이 프로그램의 .env (이 .env에 이미 값이 있는 키는 그대로 둠)

★ 옮기기 전에 BOA를 멈추거나 BOA .env에서 TGUP_ENABLED=false로 끄세요.
  같은 텔레그램 세션을 두 프로그램이 동시에 쓰면 텔레그램이 세션을 끊을 수 있습니다 (AUTH_KEY_DUPLICATED).
  옮긴 뒤 BOA의 data/tgup은 지우지 않고 그대로 둡니다 (확인이 끝나면 직접 지우세요).
"""
import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import config  # noqa: E402

KEYS = ("TGUP_API_ID", "TGUP_API_HASH", "TGUP_UVLOOP", "TGUP_DISCORD_WEBHOOK_URL", "TGUP_DISCORD_BOT_TOKEN", "TGUP_DISCORD_CHANNEL_ID",
        "PLEX_URL", "PLEX_TOKEN", "PLEX_PATH_MAP", "PLEX_INSECURE", "RCLONE_PATH", "RCLONE_CONFIG", "RCLONE_RC_MAP",
        "FFMPEG_PATH", "FFPROBE_PATH", "YTDLP_PATH", "YTDLP_COOKIES", "HARDSUB_LLM_API_KEY", "LITELLM_API_KEY", "LOG_LEVEL")
SECRET = {"TGUP_API_HASH", "TGUP_DISCORD_WEBHOOK_URL", "TGUP_DISCORD_BOT_TOKEN", "PLEX_TOKEN", "HARDSUB_LLM_API_KEY", "LITELLM_API_KEY"}


def boa_data_dir(boa_root, boa_env):
    path = boa_env.get("DATA_DIR") or "data"
    return os.path.abspath(path if os.path.isabs(path) else os.path.join(boa_root, path))


def plan(boa_root, with_users=False):
    """-> (BOA .env 경로, 옮길 폴더 (src, dst), 옮길 .env 값 {키: 값}, 가져올 계정 파일 [(src, dst)], 경고 [..])"""
    boa_env_path = os.environ.get("BOA_ENV_FILE") or os.path.join(boa_root, ".env")
    boa_env = config.read_env_file(boa_env_path)
    src = os.path.join(boa_data_dir(boa_root, boa_env), "tgup")
    dst = os.path.join(config.data_dir(), "tgup")
    warn = []
    if not os.path.isfile(boa_env_path):
        warn.append(f"BOA .env가 없습니다: {boa_env_path} (.env 값은 옮기지 않음)")
    if not os.path.isdir(src):
        warn.append(f"BOA 자동 올리기 데이터가 없습니다: {src}")
    if os.path.isdir(dst) and os.listdir(dst):
        warn.append(f"이 프로그램의 {dst}가 비어 있지 않습니다 - 옮기지 않습니다 (지우고 다시 하거나 그대로 쓰세요)")
    if boa_env.get("TGUP_ENABLED", "true").strip().lower() not in ("0", "false", "off", "no"):
        warn.append("BOA .env의 TGUP_ENABLED가 켜져 있습니다 - BOA를 멈추거나 TGUP_ENABLED=false로 끈 뒤 옮기세요 (텔레그램 세션 중복)")
    mine = config.read_env_file()
    env_moves = {k: boa_env[k] for k in KEYS if boa_env.get(k) and not mine.get(k)}
    users = []
    if with_users:
        bd = boa_data_dir(boa_root, boa_env)
        for name in ("users.json", "secret.key"):
            s, d = os.path.join(bd, name), os.path.join(config.data_dir(), name)
            if os.path.isfile(s):
                if os.path.exists(d):
                    warn.append(f"{d}가 이미 있어 BOA의 {name}을(를) 가져오지 않습니다")
                else:
                    users.append((s, d))
    return boa_env_path, (src, dst), env_moves, users, warn


def main(argv=None):
    ap = argparse.ArgumentParser(description="BOA의 텔레그램 자동 올리기 데이터·설정을 tgup으로 옮긴다")
    ap.add_argument("boa_root", help="BOA(bookoasis_assistant) 설치 폴더 (.env가 있는 곳)")
    ap.add_argument("--apply", action="store_true", help="실제로 옮긴다 (없으면 미리 보기)")
    ap.add_argument("--users", action="store_true", help="BOA 로그인 계정도 가져온다")
    ap.add_argument("--force", action="store_true", help="BOA의 TGUP_ENABLED가 켜져 있어도 옮긴다")
    args = ap.parse_args(argv)
    config.load_env()
    env_path, (src, dst), env_moves, users, warn = plan(os.path.abspath(args.boa_root), args.users)
    print(f"BOA .env        : {env_path}")
    print(f"데이터 폴더     : {src}  ->  {dst}")
    print(f".env로 옮길 값  : {', '.join(env_moves) or '없음'}  (-> {config.ENV_PATH})")
    for k, v in env_moves.items():
        print(f"    {k}={'(비밀값 ' + str(len(v)) + '자)' if k in SECRET else v}")
    if args.users:
        print(f"로그인 계정     : {', '.join(os.path.basename(s) for s, _ in users) or '없음'}")
    for w in warn:
        print("  ! " + w)
    if not args.apply:
        print("\n미리 보기입니다. 옮기려면 --apply를 붙여 다시 실행하세요.")
        return 0
    blocking = [w for w in warn if "비어 있지 않습니다" in w or ("TGUP_ENABLED" in w and not args.force)]
    if blocking:
        print("\n위 문제 때문에 옮기지 않았습니다.")
        return 1
    if os.path.isdir(src):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isdir(dst):
            os.rmdir(dst)   # (비어 있는 것만 - 위에서 확인)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("plex_to_tg_tmp"))
        print(f"데이터 폴더를 복사했습니다: {dst}")
    if env_moves:
        config.save_env(env_moves)
        print(f".env에 {len(env_moves)}개 값을 넣었습니다: {config.ENV_PATH}")
    for s, d in users:
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copy2(s, d)
        os.chmod(d, 0o600)
        print(f"로그인 계정 파일을 가져왔습니다: {d}")
    print("\n끝났습니다. tgup을 시작하고 화면에서 규칙·텔레그램 계정을 확인하세요. BOA의 data/tgup은 그대로 두었습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
