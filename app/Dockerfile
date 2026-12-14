# syntax=docker/dockerfile:1

FROM node:22-bookworm-slim AS base
ENV NODE_USE_ENV_PROXY=1
RUN corepack enable && corepack prepare pnpm@10 --activate
WORKDIR /app

FROM base AS deps
# pnpm-workspace.yaml in this repo is not a real workspace (no packages field)
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM node:22-bookworm-slim AS fonts
WORKDIR /app
ARG SOURCE_HAN_SANS_URL=https://raw.githubusercontent.com/adobe-fonts/source-han-sans/2.005R/Variable/WOFF2/TTF/SourceHanSansSC-VF.ttf.woff2
ENV SOURCE_HAN_SANS_URL=${SOURCE_HAN_SANS_URL} \
    NODE_USE_ENV_PROXY=1
COPY scripts/fetch-fonts.mjs ./scripts/fetch-fonts.mjs
RUN node scripts/fetch-fonts.mjs --force

FROM base AS builder
COPY --from=deps /app/node_modules ./node_modules
COPY . .
COPY --from=fonts /app/public/fonts ./public/fonts
ENV NEXT_TELEMETRY_DISABLED=1
# Download EhTagTranslation map into public/ before next build
RUN pnpm ehtag:force && pnpm exec next build

FROM node:22-bookworm-slim AS runner
WORKDIR /app

# Debian provides Chromium natively on both arm64 and amd64.
RUN apt-get update \
  && apt-get install -y --no-install-recommends \
    ca-certificates chromium fonts-liberation fonts-noto-color-emoji tini \
  && rm -rf /var/lib/apt/lists/*

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    APP_CHROMIUM_PATH=/usr/bin/chromium \
    PORT=3000 \
    HOSTNAME=0.0.0.0

COPY --from=builder /app/public ./public
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static

USER node
EXPOSE 3000

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["node", "server.js"]
