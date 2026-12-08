# vibb-server. Build context = the repo root (it needs pi/vibb and pi/web):
#   docker build -f server/Dockerfile -t vibb-server .
# or, from server/: docker compose up -d --build
FROM python:3.11-slim

# Pillow is optional (cover thumbnails); WITH_PILLOW=0 builds without it.
ARG WITH_PILLOW=1
ARG PILLOW_VERSION=11.0.0

# openssl: Storytel's login encrypts the password with the openssl CLI.
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssl \
 && rm -rf /var/lib/apt/lists/* \
 && if [ "$WITH_PILLOW" = "1" ]; then \
      pip install --no-cache-dir "Pillow==${PILLOW_VERSION}"; \
    fi \
 && useradd --system --uid 10001 --user-group --home-dir /data \
      --no-create-home --shell /usr/sbin/nologin vibb \
 && mkdir -p /data && chown 10001:10001 /data

WORKDIR /app
COPY pi/vibb /app/pi/vibb
COPY pi/web /app/pi/web
COPY server /app/server

ENV PYTHONPATH=/app/pi \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VIBB_SERVER_DATA=/data \
    VIBB_WEB_DIR=/app/pi/web \
    VIBB_RUN=/tmp \
    VIBB_SYNC_BIND=0.0.0.0:3681 \
    VIBB_PWA_BIND=0.0.0.0:3680

USER 10001:10001
VOLUME /data
EXPOSE 3680 3681

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; p = os.environ.get('VIBB_SYNC_BIND', '0.0.0.0:3681').rpartition(':')[2]; urllib.request.urlopen(f'http://127.0.0.1:{p}/api/box/v1/healthz', timeout=4)"]

CMD ["python", "/app/server/vibbserver.py"]
