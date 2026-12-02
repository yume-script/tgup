FROM python:3.12-slim

# ffmpeg·한글 글꼴 (인코딩·나눠 올리기·자막 입히기), rclone (드라이브 목록·VFS 새로고침), 파일 정보
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip tzdata ffmpeg fonts-noto-cjk \
    && curl -fsSL https://rclone.org/install.sh | bash \
    && apt-get purge -y curl unzip && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV DATA_DIR=/data WEB_HOST=0.0.0.0 WEB_PORT=5933 PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 5933
STOPSIGNAL SIGTERM
CMD ["python", "app.py"]
