# syntax=docker/dockerfile:1

FROM node:22-alpine AS base
ENV NODE_USE_ENV_PROXY=1
RUN corepack enable && corepack prepare pnpm@10 --activate
WORKDIR /app

FROM base AS deps
# pnpm-workspace.yaml in this repo is not a real workspace (no packages field)
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM node:22-alpine AS fonts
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

FROM node:22-alpine AS runner
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN addgroup --system --gid 1001 nodejs \
  && adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000

CMD ["node", "server.js"]
