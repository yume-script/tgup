# tgup - 텔레그램 자동 올리기

Plex 라이브러리나 rclone 드라이브에 새로 들어온 동영상(·음악)을 **내 텔레그램 계정으로 채널에 올리는** 프로그램입니다.
YMPlayer에서 시작해 BookOasisAssistant(BOA)의 모듈로 있던 것을 **독립 서비스**로 떼어 냈습니다 (v2.0.0).

- 규칙: Plex 영화·TV 라이브러리 / rclone 드라이브 폴더 / 음악 폴더 / 유튜브·X 링크 / 유튜브 재생목록(저장하면 자동) / TV 녹화 → 채널
- TV 녹화: IPTV(M3U·멀티캐스트) 채널을 편성표(XMLTV)를 보며 예약·지금 녹화·매회 녹화 → 다 녹화하면 H.264/AAC mp4로 인코딩해 채널에 올림
- 내장 EPG (epg2xml): KT·LG U+·SK Btv·다음·네이버·티빙·웨이브·SPOTV 편성표를 이 서버가 정한 때(crontab)마다 XMLTV로 만들어 TV 녹화 편성표에 합침 (YMPlayer와 같음)
- 인코딩(화질 낮추기·자막 입히기·나눠 올리기, 그래픽카드 인코더), 자막 기다리기, 채널 중복 확인, 제외 정규식
- Intel·AMD 그래픽 칩(VAAPI·Quick Sync)이면 자막을 입히지 않을 때 풀기·줄이기·인코딩을 모두 그래픽 칩에서 (CPU를 거의 안 씀 - 실패하면 예전 방식으로)
- rclone 마운트의 원본은 서버로 복사하지 않고 바로 처리 (인코딩이 필요 없으면 바로 올리고, 필요하면 읽으며 인코딩 - 실패하면 그 파일만 복사해서 다시. 규칙 탭에서 끌 수 있음)
- 텔레그램 계정 여러 개(놀고 있는 계정이 진행 목록 앞에서부터), 계정별 프록시, 올리는 시간대
- 파일 골라 보내기, 페이지 감시, 채널 복사, 디스코드 알림
- MCP 서버 (Claude·디스코드 봇 등에서 상태 보기·설정 바꾸기 - BOA 때와 같은 도구 이름)

화면 그림과 기능 설명은 [사용 안내](docs/guide.md)를 보세요.

| 항목 | 값 |
|---|---|
| 기본 포트 | `5933` (BOA 5931, 3D 서재 5932) |
| 설정 | `.env` (실행 환경) + 화면 (규칙·계정 → `DATA_DIR/tgup/settings.json`) |
| 데이터 | `DATA_DIR` (기본 `data/`) - 설정·텔레그램 세션·기록·로그인 계정 |
| 필요 | Python 3.9+, ffmpeg/ffprobe, (폴더 규칙) rclone |

## 설치 (서버에 직접)

```bash
git clone https://github.com/yume-script/tgup /opt/tgup
cd /opt/tgup
python3 -m venv venv && venv/bin/pip install -r requirements.txt
cp env.example .env      # WEB_USER / WEB_PASSWORD, (Plex 규칙이면) PLEX_URL / PLEX_TOKEN
venv/bin/python app.py --check
venv/bin/python app.py
```

상주시키려면 `deploy/tgup.service`를 `/etc/systemd/system/`에 복사해 경로를 맞추고 `systemctl enable --now tgup`.

## 설치 (도커)

```bash
cp env.example .env
cp docker-compose.example.yml docker-compose.yml   # 마운트 경로를 맞춘다
docker compose up -d --build
```

Plex 원본을 바로 읽으려면 Plex가 보는 경로와 같은 경로로 마운트하세요 (다르면 `.env`의 `PLEX_PATH_MAP`).

컨테이너는 root가 아니라 `PUID`:`PGID`(기본 `1000:1000`)로 돕니다. 시작할 때 `/data`와 `.env`의 소유자를 그 사용자로 맞추고
(root로 쓰던 예전 데이터도 처음 한 번 바꿔 줌), `/dev/dri`(그래픽 인코딩)가 있으면 그 그룹을 더해 줍니다.
- 마운트한 미디어·rclone 폴더를 그 사용자가 읽을 수 있어야 합니다. 호스트의 `rclone mount`에는 `--allow-other`를 주세요
  (못 읽으면 시작 로그에 경고가 나옵니다). rclone 토큰 갱신을 저장하려면 `rclone.conf` 폴더도 그 사용자가 쓸 수 있어야 합니다.
- 권한을 맞추기 어려우면 `PUID: 0`으로 예전처럼 root로 돌릴 수 있습니다.
- rclone은 공식 이미지(`rclone/rclone`)의 정해진 버전에서 가져옵니다. 올리려면 `Dockerfile`의 `RCLONE_IMAGE`(태그와 다이제스트)를 바꿉니다.

## BOA에서 옮기기

BOA 2.90부터 텔레그램 자동 올리기는 BOA에서 빠지고, BOA의 [텔레그램 자동 올리기] 메뉴는 이 프로그램 주소(BOA `.env`의 `TGUP_URL`)를 엽니다.
Plex 감시(드라이브 변경 감시 FOR PLEX)는 BOA에 그대로 남습니다.

1. **BOA를 멈추거나 BOA `.env`에서 `TGUP_ENABLED=false`** 로 끄고 다시 시작합니다.
   같은 텔레그램 세션을 두 프로그램이 동시에 쓰면 텔레그램이 세션을 끊을 수 있습니다.
2. 이 프로그램을 설치하고(위) 옮기기를 미리 봅니다:
   ```bash
   venv/bin/python tools/migrate_from_boa.py /opt/bookoasis_assistant
   ```
3. 문제가 없으면 옮깁니다 (`--users`: BOA 로그인 계정도 같이):
   ```bash
   venv/bin/python tools/migrate_from_boa.py /opt/bookoasis_assistant --apply --users
   ```
   - BOA의 `data/tgup` 전체(규칙·설정, **텔레그램 세션 - 다시 로그인할 필요 없음**, 진행·기록, 페이지 감시, 채널 복사)를 복사합니다.
   - BOA `.env`의 자동 올리기 관련 값(`TGUP_*`, `PLEX_*`, `RCLONE_*`, `FFMPEG_PATH`, `YTDLP_*`, 하드섭 LLM 키 …)을 이 `.env`에 넣습니다
     (이미 값이 있는 키는 그대로).
   - BOA 쪽 파일은 지우지 않습니다. 확인이 끝나면 직접 지우세요.
4. tgup을 시작하고 화면에서 규칙·텔레그램 계정을 확인합니다.
5. BOA `.env`에 `TGUP_URL=http://<이 서버>:5933`을 넣으면 BOA 메뉴에서 바로 열립니다. 이 `.env`에 `BOA_URL`을 넣으면 이 화면 위에 [BOA로] 링크가 생깁니다.
6. MCP를 쓰던 클라이언트(디스코드 봇 등 - poring 봇은 `.env`의 `PORING_TGUP_URL`·`PORING_TGUP_MCP_TOKEN`)는 **주소를 `http://<이 서버>:5933/mcp`로, 토큰을 이 화면 [설정] > MCP에서 만든 것으로** 바꿉니다.
   도구 이름(`tgup_status`, `tgup_settings`, `tgup_set_settings`, `tgup_youtube`)은 같습니다.

자동 올리기 API 주소(`/api/tgup/...`)도 BOA 때와 같습니다.

## 관리 화면

- 처음 실행 때 사용자가 없으면 `.env`의 `WEB_USER` / `WEB_PASSWORD`로 관리자를 만듭니다. 계정 없이 외부 주소(`WEB_HOST=0.0.0.0`)로는 열리지 않습니다.
- 위쪽 [설정]: 테마, 내 비밀번호, MCP 토큰, 사용자 더하기·지우기.
- 로그인·비밀번호 확인 실패가 10분에 10번이면 잠시 막습니다. nginx 같은 리버스 프록시 뒤에 두면 `.env`의 `TRUSTED_PROXIES`(기본 `127.0.0.1,::1`)에 프록시 주소를 넣어 손님 IP마다 제한되게 하세요.
- 탭: 진행 상태 / 파일 골라 보내기 / 유튜브·X 보내기 / 페이지 감시 / 채널 복사 / TV 녹화 / 규칙 / 텔레그램 계정.

## MCP

`POST /mcp` (JSON-RPC 2.0, Streamable HTTP, 상태 없음), 헤더 `Authorization: Bearer <MCP_TOKEN>`. 토큰을 비우면 꺼집니다.

| 도구 | 하는 일 |
|---|---|
| `tgup_status` | 계정별 지금 올리는 것, 진행 목록, 자막 기다림, 다시 시도 대기, 최근 기록 |
| `tgup_settings` | 설정·규칙 보기 |
| `tgup_set_settings` | 공통 설정·규칙 바꾸기, 규칙 더하기 (지우지는 않음) |
| `tgup_youtube` | 유튜브·X 링크를 유튜브 규칙의 진행 목록에 넣기 |

## 구조

```
app.py                  진입점 (관리 화면 + 자동 올리기)
core/                   실행 바탕 - config(.env), auth(로그인), web(웹 서버), mcp, plex(경로 바꾸기), memtrim
tgup/                   자동 올리기 (service.py가 API, plex_to_tg.py가 본체 - p2t/에 나눠 둠: common·caption·queue·poster·upload·send·media)
web/                    화면 (index.html·script.js·style.css = BOA web/tgup, shell.js = 위쪽 바·설정)
tools/migrate_from_boa.py   BOA에서 옮기기
tools/sync_tgup_from_ymp.py YMPlayer의 folder_watch.py·iptv.py·cronexpr.py·epg2xml을 다시 가져오기 (plex_to_tg는 tgup이 원본)
docs/guide.md           사용 안내 (텔레그램 계정·규칙·알림·진행 상태, 기능 자세히)
tests/                  python -m pytest -q tests
```

## 개발

```bash
pip install -r requirements.txt pytest
python -m pytest -q tests
```
