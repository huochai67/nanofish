# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS python

FROM python AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra c2pa

FROM python
WORKDIR /app
ENV TZ=Asia/Shanghai \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_MODULE=_main:app \
    PATH=/app/.venv/bin:$PATH \
    LOCALSTORE_DATA_DIR=/data \
    LOCALSTORE_CACHE_DIR=/cache

# yt-dlp's EJS runtime needs Node, but not npm or a browser.
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 bot && useradd -m -u 10001 -g bot bot \
    && install -d -o bot -g bot -m 0700 /data /cache
COPY --from=dependencies /app/.venv /app/.venv
RUN node --version && python -c 'import yt_dlp_ejs'
COPY docker/gunicorn_conf.py /
COPY --chmod=755 docker/start.sh /
COPY docker/_main.py pyproject.toml ./
COPY src/ ./src/
USER bot
CMD ["/start.sh"]
