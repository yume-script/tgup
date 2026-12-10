#!/bin/sh
# tgup 도커 시작: root로 시작해 /data·.env 소유자만 맞춘 뒤 PUID:PGID(기본 1000:1000)로 내려가 실행한다.
#   PUID=0이면 예전처럼 root로 실행 (rclone 마운트를 allow_other 없이 쓰는 등 권한을 맞추기 어려울 때)
#   /dev/dri(그래픽 인코딩)가 있으면 그 장치의 그룹을 더해 준다
set -e
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
DATA="${DATA_DIR:-/data}"
ENV_FILE="${TGUP_ENV_FILE:-/app/.env}"

if [ "$(id -u)" != "0" ] || [ "$PUID" = "0" ]; then
    exec "$@"
fi
case "$PUID$PGID" in *[!0-9]*) echo "tgup: PUID/PGID는 숫자여야 합니다 ($PUID/$PGID)" >&2; exit 1 ;; esac

mkdir -p "$DATA"
if [ "$(stat -c %u "$DATA")" != "$PUID" ]; then   # 예전(root로 돌던) 데이터: 처음 한 번만 소유자를 바꾼다
    echo "tgup: $DATA 소유자를 $PUID:$PGID로 바꿉니다 (root로 돌던 예전 데이터 - 처음 한 번)"
    chown -R "$PUID:$PGID" "$DATA"
fi
[ -e "$ENV_FILE" ] || touch "$ENV_FILE"   # 화면에서 저장하면 이 파일에 쓴다 (제자리 쓰기라 파일만 쓸 수 있으면 됨)
chown "$PUID:$PGID" "$ENV_FILE" 2>/dev/null || echo "tgup: $ENV_FILE 소유자를 바꾸지 못했습니다 - 화면에서 설정 저장이 안 될 수 있습니다" >&2
mkdir -p "$DATA/home"
chown "$PUID:$PGID" "$DATA/home"

GROUPS_ARG="--clear-groups"
gids=""
for dev in /dev/dri/*; do
    [ -e "$dev" ] || continue
    g="$(stat -c %g "$dev")"
    [ "$g" = "0" ] && continue   # root 그룹은 주지 않는다
    case ",$gids," in *",$g,"*) ;; *) gids="${gids:+$gids,}$g" ;; esac
done
[ -n "$gids" ] && GROUPS_ARG="--groups=$gids"

as_user() { setpriv --reuid="$PUID" --regid="$PGID" $GROUPS_ARG "$@"; }

# 마운트한 드라이브(rclone mount 등 FUSE)를 이 사용자가 못 읽으면 알려 준다 (호스트에서 --allow-other가 필요)
awk '$9 ~ /^fuse/ {print $5}' /proc/self/mountinfo 2>/dev/null | while read -r mnt; do
    if ! as_user test -r "$mnt" -a -x "$mnt"; then
        echo "tgup: 경고 - $mnt 을(를) $PUID:$PGID 사용자가 읽을 수 없습니다. 호스트의 rclone mount에 --allow-other를 주거나" \
             "PUID/PGID를 그 폴더 주인으로, 또는 PUID=0(root)으로 실행하세요." >&2
    fi
done

export HOME="$DATA/home"
exec setpriv --reuid="$PUID" --regid="$PGID" $GROUPS_ARG --inh-caps=-all --bounding-set=-all --no-new-privs -- "$@"
