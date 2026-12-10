# -*- coding: utf-8 -*-
"""YMPlayer에서 가져온 자동 올리기 코드(plex_to_tg.py, folder_watch.py)가 찾는 것들을 이 프로그램 식으로 채운다.

  config_store 자리: DATA_DIR(data/tgup), load()/save()/update() - 자동 올리기 설정(data/tgup/settings.json)
                     읽고-고치고-쓰기는 update(fn)으로 (같은 잠금 안에서 - 동시에 고쳐도 한쪽 변경이 사라지지 않게)
  transcode 자리:    ffmpeg_path(), ffprobe_path() - .env의 FFMPEG_PATH / FFPROBE_PATH, 없으면 PATH에서
  server 자리:       plex_headers(cfg, token)
  local_path():      Plex 서버가 보는 파일 경로 -> 이 프로그램이 보는 경로 (.env의 PLEX_PATH_MAP, 드라이브 감시와 같은 값)
"""
import json
import logging
import os
import shutil
import threading

from core import config
from core import plex as plex_paths

DATA_DIR = os.path.join(config.data_dir(), "tgup")
SETTINGS_NAME = "settings.json"
_LOCK = threading.RLock()
LOCK = _LOCK   # 여러 번 읽고 쓰는 것을 한 덩어리로 묶을 때 (다시 들어가도 되는 잠금)
log = logging.getLogger("tgup.compat")

# folder_watch는 MP_RCLONE / MP_RCLONE_CONFIG를 본다 - 이 프로그램의 RCLONE_PATH / RCLONE_CONFIG를 그대로 쓴다
if config.env("RCLONE_PATH") and not os.environ.get("MP_RCLONE"):
    os.environ["MP_RCLONE"] = config.env("RCLONE_PATH")
if config.env("RCLONE_CONFIG") and not os.environ.get("MP_RCLONE_CONFIG"):
    os.environ["MP_RCLONE_CONFIG"] = config.env("RCLONE_CONFIG")


def _path():
    return os.path.join(DATA_DIR, SETTINGS_NAME)


def read_json(path, default=None):
    """JSON 파일 읽기. 본 파일이 깨졌으면 저장할 때 남겨 둔 .bak에서 (둘 다 없으면 default)."""
    for p in (path, path + ".bak"):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            log.warning("%s을(를) 읽지 못했습니다 (%s) - 백업에서 읽어 봅니다", p, e)
    return default


def write_json(path, data, indent=None, private=False):
    """JSON 파일 안전하게 쓰기: 임시 파일에 쓰고 fsync -> 지금 파일을 .bak으로 남기고 -> 바꿔 끼움.
    전원이 나가거나 디스크가 차도 본 파일이 반쯤 쓰인 채로 남지 않는다. private이면 처음부터 0600으로 만든다."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if private:
        try:
            os.chmod(tmp, 0o600)   # 예전에 다른 권한으로 남은 .tmp를 다시 쓴 경우
        except OSError:
            pass
    try:   # 지금 파일이 제대로 읽히면 .bak으로 (깨진 파일로 백업을 덮지 않는다)
        with open(path, encoding="utf-8") as f:
            json.load(f)
        shutil.copyfile(path, path + ".bak")
        if private:
            os.chmod(path + ".bak", 0o600)
    except (OSError, ValueError):
        pass
    config.replace_file(tmp, path)


def load():
    """{"plex_to_tg": 자동 올리기 설정, "telegram": {"api_id", "api_hash", "phone"}}"""
    data = read_json(_path(), {})
    return data if isinstance(data, dict) else {}


def save(data):
    with _LOCK:
        write_json(_path(), data, indent=1, private=True)   # Telegram API Hash가 들어 있다


def update(fn):
    """설정 읽고-고치고-쓰기를 한 잠금 안에서: fn(data)가 data를 고친다 (돌려준 값을 그대로 돌려줌).
    fn이 예외를 내면 저장하지 않는다."""
    with _LOCK:
        data = load()
        out = fn(data)
        save(data)
        return out


def ffmpeg_path():
    return config.env("FFMPEG_PATH") or shutil.which("ffmpeg")


def ffprobe_path():
    return config.env("FFPROBE_PATH") or shutil.which("ffprobe")


def available():
    return bool(ffmpeg_path() and ffprobe_path())


def plex_headers(cfg=None, token=None):
    h = {"X-Plex-Product": "bookoasis_assistant", "X-Plex-Version": "1.0",
         "X-Plex-Client-Identifier": (cfg or {}).get("client_id") or "bookoasis_assistant",
         "X-Plex-Platform": "Linux", "X-Plex-Device-Name": "bookoasis_assistant"}
    if token:
        h["X-Plex-Token"] = token
    return h


def plex_conf():
    """.env의 PLEX_URL / PLEX_TOKEN (드라이브 감시의 Plex 설정과 같은 값 - Plex 스캔을 꺼 둬도 쓴다)"""
    return {"id": "plex", "type": "plex", "name": "Plex",
            "url": (config.env("PLEX_URL") or "").strip().rstrip("/"), "token": config.env("PLEX_TOKEN"),
            "verify_ssl": not config.env_bool("PLEX_INSECURE", False)}


def local_path(path):
    """Plex 서버가 보는 경로를 이 프로그램이 보는 경로로 (PLEX_PATH_MAP '이 프로그램 경로=Plex 경로;…')"""
    if not path:
        return path
    return plex_paths.to_local(path, plex_paths.parse_map(config.env("PLEX_PATH_MAP")))
