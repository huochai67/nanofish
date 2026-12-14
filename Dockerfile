# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS python

FROM python AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra c2pa

FROM node:22-bookworm-slim AS node
ENV NODE_USE_ENV_PROXY=1
RUN corepack enable && corepack prepare pnpm@10.34.10 --activate
WORKDIR /app

FROM node AS web-deps
COPY app/package.json app/pnpm-lock.yaml ./
RUN --mount=type=cache,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir=/pnpm/store

FROM node AS assets
ARG SOURCE_HAN_SANS_URL
COPY app/scripts/ ./scripts/
RUN node scripts/fetch-fonts.mjs && node scripts/fetch-ehtag.mjs

FROM node AS renderer
COPY --from=web-deps /app/node_modules ./node_modules
COPY app/ ./
COPY --from=assets /app/public ./public
ENV NEXT_TELEMETRY_DISABLED=1
RUN pnpm exec next build

FROM python
WORKDIR /app
ENV TZ=Asia/Shanghai \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_MODULE=_main:app \
    PATH=/app/.venv/bin:$PATH \
    LOCALSTORE_DATA_DIR=/data \
    LOCALSTORE_CACHE_DIR=/cache \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    APP_CHROMIUM_PATH=/usr/bin/chromium

# One Node runtime for Next.js and yt-dlp EJS. Debian ships Chromium on arm64 and amd64.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates chromium ffmpeg fonts-liberation fonts-noto-color-emoji tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 bot && useradd -m -u 10001 -g bot bot \
    && install -d -o bot -g bot -m 0700 /data /cache
COPY --from=dependencies /app/.venv /app/.venv
RUN node --version && python -c 'import yt_dlp_ejs'
COPY --from=renderer /app/public /renderer/public
COPY --from=renderer /app/.next/standalone /renderer/
COPY --from=renderer /app/.next/static /renderer/.next/static
COPY docker/gunicorn_conf.py /
COPY --chmod=755 docker/start.sh /
COPY docker/_main.py pyproject.toml ./
COPY src/ ./src/
USER bot
ENTRYPOINT ["/usr/bin/tini", "--", "/start.sh"]
CMD ["bot"]
