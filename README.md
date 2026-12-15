# nanofish

基于 [NoneBot2](https://nonebot.dev/) 的 QQ 机器人（OneBot V11），附带 Next.js 前端用于渲染对话与结果截图。

## 结构

```
src/plugins/     # NoneBot 插件
src/core/        # 配置、代理和共享 HTTP 客户端
src/adapters/    # OneBot 消息与图片回复
src/services/    # 内部截图客户端
app/             # Next.js 前端（聊天与结果截图页）
docker/          # 容器启动脚本
```

## 插件

| 插件 | 命令 | 说明 |
|------|------|------|
| `acl` | `/auth` | 角色权限、群范围、日配额/冷却、每命令限流、运行时授权 |
| `llm` | `/draw [@模型] <描述>` | 多档案 OpenAI 兼容文生图/图生图（默认 user + 日配额） |
| `ehsearch` | `/eh <书名>` 或回复后 `/eh` | E-Hentai 搜索，结果 HTML 截图回传（默认 admin + 配额） |
| `imgsearch` | `/imgsearch` | 回复或附带图片反向搜索 SauceNAO；可选 Soutubot（默认 user + 配额） |
| `genai_detect` | `/genai` | 自动验证所有接收图片的内嵌可信 C2PA 凭证（需 `c2pa` extra，缺失时跳过）；`/genai` 使用 Sightengine 检测（默认 user + 配额） |
| `jrrp` | `/jrrp` | 今日祝福/人品（默认 guest） |
| `health` | `/health` | 深度健康检查（默认 superuser） |
| `hermes_agent` | `/agent [@profile] <消息>` 或引用机器人回复后直接发送 | Hermes Agent 会话（结果经 `/chat` 页面截图回传，失败回退文本）；引用机器人回复可续聊，引用其他消息/文件作为上下文，SQLite 记录 QQ 消息与会话关系 |
| `media_parser` | 自动解析支持平台链接、`/bm` | 前端主题卡片预览与媒体回传；支持 YouTube Music、Spotify、网易云音乐、QQ 音乐，受授权、登录、地区或 DRM 限制的歌曲仅返回卡片（受 ACL 范围和角色限制；初始关闭 YouTube/TikTok/Twitter） |

`/draw` 的 `@模型` 选择 `image_models` 中的档案；省略时使用 `image_default_model`。回复消息和当前消息中的图片会作为参考图（最多 16 张），通过 OpenAI 兼容 Images API（`size` / `response_format`）生成或编辑图片；每个档案可通过 `capabilities`（`text_to_image` / `image_to_image`）声明支持的模式。

### 权限（acl）

`genai_detect` 仅在图片含有通过官方 C2PA 签名与 TSA 信任列表校验的内嵌凭证时自动回复；信任列表会定期刷新，但不下载远程 manifest 或 OCSP 信息。

角色从低到高：`guest` < `user` < `admin` < `superuser`（`.env` 的 `SUPERUSERS`）。

| 默认门槛 | 命令 |
|----------|------|
| guest | `/jrrp`、自动图片验证（`c2pa`） |
| user | `/draw`、`/genai`、`/imgsearch`、`/agent`、链接解析、`/bm` |
| admin | `/eh`、`/auth` 管理子命令 |
| superuser | `/health` |

默认值由各插件在加载时通过 `register_command(name, default_role=..., quota=...)` 声明；`acl.plugins` 只填写需要覆盖的命令，未列出的命令使用插件声明的默认值。未注册的命令名会在启动时直接报错。

范围：

- `acl.acl_allowed_groups`：群白名单（空=不限制；对所有角色生效）
- `acl.acl_allow_private`：是否允许私聊（对所有角色生效）
- 运行时可用 `/auth group enable|disable|reset` 覆盖单群
- 自动图片验证通过 `acl.plugins` 中的 `c2pa` 单独设定最低角色；自动链接解析和音频命令共用 `parser` 权限。无权限时不触发对应处理，也不拦截其他插件。

角色覆盖、黑名单、群开关和配额存放在 localstore 的 `acl/acl.sqlite3`。首次初始化时从同目录的 `state.json`（旧版 `users.json`）和 `quotas.json` 导入，保留旧文件但不再同步。升级前请备份；回滚旧版时使用升级前的备份。每日额度按 UTC 零点重置。

配额（superuser 不限）：

- `/draw` 默认 5 次/日、冷却 60s
- `/genai` 默认 20 次/日、冷却 10s
- `/eh` 默认 20 次/日、冷却 10s
- `/imgsearch` 默认 20 次/日、冷却 10s
- `/agent` 默认 20 次/日、冷却 10s

每命令限流：

- `acl.plugins[].rate_limit_per_minute` 为对应高成本命令跨所有用户共享的滚动 60 秒请求上限；`0` 表示关闭，superuser 也计入。

常用管理：

```text
/auth whoami
/auth list
/auth set <qq|@> user|admin|guest
/auth ban|unban <qq|@>
/auth group enable|disable|reset [群号]
```

### B 站媒体下载

视频解析和 `/bm` 优先使用 B 站为同一条流返回的 `bilivideo.com` 地址。连接失败或内容不完整时，音视频分别尝试其余地址，最后回退到原始边缘节点。候选耗尽后，临时错误才触发解析队列重试；超过大小限制直接跳过。

### 反向搜图（`/imgsearch`）

回复图片或附图后发送 `/imgsearch`，并行查询 SauceNAO 与 [soutubot.moe](https://soutubot.moe)（搜图Bot酱），结果合并后按相似度排序，经 `/imgsearch` 前端页截图回传。

- SauceNAO 与 Soutubot 的分数体系不同，各自独立过滤：`imgsearch_similarity_threshold` 作用于合并结果，`imgsearch_soutubot_min_score` 只过滤 Soutubot（主结果档从 28 起）。
- Soutubot 请求为无签名的 multipart（`file` / `factor` / `metadata_mode=display` / `top_k`），响应按 `schema_version 2.2` 解析：`results[].path_segments` 为空视为未命中，标题取 `metadata.title.japanese_or_alias` → `primary` → `romanized`（booru 无标题时回退到 `works` / `characters` 标签），作者取 `creators`，链接取 `page_url` → `chapter_url` → `source_url` → `metadata.source.url`；`partial`、上游 `warnings` 与「最佳相似度低于置信阈值（1.2 为 45，1.4 为 35）」以提示形式展示。
- `imgsearch_soutubot_factor` 只接受 `1.2`（常规）或 `1.4`（严格）；Cloudflare 拦截（403）或返回非 JSON 时按来源报错，不影响另一来源的结果。

### Hermes Agent（`/agent`）

`/agent [@profile] <消息>` 调用 Hermes Gateway 的 session API：

- `@profile` 可选；命名 profile 走 `/p/<profile>` 前缀，且 Hermes 要求该 profile 有自己的 `API_SERVER_KEY`，需在 `agent.agent_profiles` 中配置同一把 Key。
- 引用**机器人上一轮最终输出**后直接发送内容即可继续原 Hermes 会话，无需 `/agent`；用 `/agent` 引用同一会话输出也会继续，且该引用不会写入 `<reference>`（会话已有历史）。直接发送 `/agent` 或引用其他消息会新建会话。判断依据是 SQLite 中 `(bot_id, message_id) -> session_id` 的映射。
- 引用其他消息的文本会包进 `<reference>…</reference>` 块放到 prompt 头部。当前消息和引用消息中的图片都会作为 `image_url` 传入；文本文件在 `agent_reference_max_chars` 预算内内联，超出预算时不截断、改为提供下载地址；其他文件提供原始下载地址，配置共享目录后还会写入 Hermes 可见路径。
- 只回传 Hermes 每轮的最终文本（不回传思考、reasoning 或 tool call），通过前端 `/chat` 页面渲染为助手回复截图发送；截图不可用时按 `agent_outgoing_max_chars` 分段回退文本发送。
- 同一 Hermes 会话的并发请求会排队；超过 `agent_lock_timeout` 返回繁忙提示。

最小配置（写入本地 `config.yaml`）：

```yaml
agent:
  agent_endpoint: http://hermes-agent:8642
  agent_api_key: "<默认 profile 的 API Key>"
  agent_profiles:
    test-bot: "<该 profile 的 API Key>"
```

`agent.agent_db_path` 留空时使用 localstore。二进制附件如需让 Hermes 直接读取，配置 `agent_upload_dir`（本机路径）和 `agent_remote_upload_dir`（Hermes 容器内路径），两者应指向同一个共享卷。

## 快速开始

### 1. 后端

```bash
# C2PA 需要 glibc；musl 环境使用 uv sync 跳过此 extra。
uv sync --extra c2pa

# 复制并填写运行环境与业务配置
cp .env.example .env
cp config.example.yaml config.yaml

# 启动（开发热重载）
nb run --reload
```

### 2. 前端（截图用）

```bash
cd app
pnpm install
pnpm dev   # 默认 http://localhost:3000
```

将 Bot 的 `APP_API_BASE` 指向该地址。截图服务需要 Chromium（默认 `/usr/bin/chromium`，可在前端进程设置 `APP_CHROMIUM_PATH`）。仅向受信的内部网络提供服务，浏览器和 Bot 分别配置代理。`APP_RENDER_CONCURRENCY` 默认 2，`APP_RENDER_MAX_PENDING` 默认 20，设为 0 则不排队。`APP_PAGE_TIMEOUT_MS` 含排队时间。队列满、数据无效、超时或截图失败时，Bot 回退文字，不发送预览示例。

### 3. Docker

#### 旧容器升级前：先导出数据

Compose 将 localstore 数据和缓存分别放入 `bot-data:/data`、`bot-cache:/cache`。备份 `/data` 时先停 Bot，保留 SQLite 的 WAL 等伴随文件。不要用 `docker compose down -v` 更新服务。

旧版默认数据在容器可写层。**在重建或删除旧容器之前**，在原 Compose 项目目录执行：

```bash
old=$(docker compose ps -q nanofish)
docker compose stop nanofish
mkdir -m 700 nanofish-backup && docker cp "$old:/root/.local/share/nonebot2/." nanofish-backup/
```

确认备份包含已有的 `acl/`、`hermes_agent/` 等数据。若配置了自定义 localstore 目录、`agent_db_path` 或附件目录，另行复制实际路径并调整挂载。使用新版 Compose 和镜像，保持原项目名，在首次启动前将备份导入**空**数据卷：

```bash
docker compose --env-file .env.prod run --rm --no-deps --user root \
  -v "$PWD/nanofish-backup:/backup:ro" nanofish sh -ec '
    test -z "$(ls -A /data)"
    cp -a /backup/. /data/
    chown -R 10001:10001 /data'
```

#### 新部署与日常更新

```bash
cp .env.example .env.prod
cp config.example.yaml config.yaml
# 编辑 .env.prod 和 config.yaml；在 .env.prod 中设置 NANOFISH_VERSION
docker compose --env-file .env.prod pull
docker compose --env-file .env.prod up -d
```

生产只发布一个多架构镜像。Compose 用 `bot`（默认）和 `renderer` 命令启动两个独立容器，不再需要 `-app` 镜像。只有 Bot 挂载业务配置、数据和缓存；渲染容器只接收截图和代理设置，可独立重启。`NANOFISH_VERSION` 填发布版本号（不含 `v`）或 `sha-` 加完整提交哈希；使用 fork 时设置 `NANOFISH_IMAGE`（不带标签）。升级和回滚均只需切换一个版本，重新执行 `pull` 和 `up -d`。

Bot 以 UID 10001 运行，确保它可读取 `config.yaml` 且能写入自定义挂载的数据库和附件目录。Bot 固定为单 worker，`WEB_CONCURRENCY` 不得设为其他值。默认只在宿主机回环地址发布 Bot 端口，跨主机反向 WS 需配置 `BOT_BIND_IP` 和 OneBot 访问令牌。

本地开发使用相同配置文件，覆盖为源码构建，并仅在回环地址开放渲染预览。开发和生产用不同的 Compose 项目名以隔离数据卷；同时运行时还需设置不同的 `PORT`：

```bash
export NANOFISH_VERSION=dev
dev() {
  docker compose -p nanofish-dev --env-file .env.prod \
    -f docker-compose.yml -f docker-compose.dev.yml "$@"
}
dev build nanofish
dev up -d
```

`docker compose` 会同时启动：

| 服务 | 说明 | 端口 |
|------|------|------|
| `nanofish` | 机器人、FFmpeg、yt-dlp + Node | `PORT`（默认 8080） |
| `nanofish-frontend` | Next.js、Chromium、内部截图 API | 仅 Compose 内部网络 |
| `flaresolverr` | Cloudflare 验证 cookie 获取服务 | 仅 Compose 内部网络 |

容器内 `APP_API_BASE` 固定为 `http://nanofish-frontend:3000`（compose 覆盖 `.env.prod`）。Compose 会将宿主机 `config.yaml` 以只读方式挂载到容器；缺少 `.env.prod` 或 `config.yaml` 时无法启动。
`flaresolverr` 不开放宿主机端口；非 Docker 部署时，将 `FLARESOLVERR_URL` 指向自行运行的内部服务。

## 配置

环境变量见 [`.env.example`](.env.example)，仅用于 NoneBot 基础配置、全局网络与日志，以及截图页面插件。业务插件配置见 [`config.example.yaml`](config.example.yaml)：插件名为一级键、插件配置项为二级键；ACL 的功能配置位于 `acl.plugins` 列表中，仅需填写覆盖项，命令的默认角色与配额由插件自身注册。`.env`、`.env.prod` 和 `config.yaml` 均不会提交；敏感项（API Key、exhentai cookie、Sightengine 凭证）只写入本地 `config.yaml`。

| 配置项 | 用途 |
|------|------|
| `SUPERUSERS` | 超级用户 QQ 列表 |
| `acl_*` | `config.yaml` 中的权限、群白名单与配额 |
| `parser_*` | `config.yaml` 中的链接解析媒体限制、平台禁用、可选 cookie/代理 |
| `APP_API_BASE` | 内部截图服务 URL；此连接不经过外部代理 |
| `image_default_model` / `image_models` | `config.yaml` 中的 `/draw` 默认档案与 OpenAI 兼容生图档案映射（每个档案独立配置 `model`、`api_key`、`api_base`、`capabilities`、`size`、`response_format`、`timeout`） |
| `sightengine_api_user` / `sightengine_api_secret` / `c2pa_*` | `config.yaml` 中的 AI 图检测凭证和内嵌 C2PA 校验限制 |
| `eh_ipb_*` / `eh_sk` / `eh_igneous` | `config.yaml` 中的 ExHentai cookie |
| `imgsearch_*` | `config.yaml` 中的反向搜图上游参数 |
| `agent_*` | `config.yaml` 中的 Hermes 地址、API Key、profile Key、超时、附件与会话映射数据库配置 |
| `PROXY` | 可选代理，应用于后端外部请求及 Playwright 截图页面（兼容读取 `HTTP_PROXY` / `HTTPS_PROXY`） |
| `NO_PROXY` | 代理排除列表（兼容 `no_proxy`）；支持域名、子域名、IP/CIDR、端口和 `*`，并传递给 Playwright |
| `FLARESOLVERR_URL` | FlareSolverr API 地址；Compose 默认 `http://flaresolverr:8191/v1`，设为空可禁用 |

标签中文翻译在 **Next 前端**完成（[EhTagTranslation](https://github.com/EhTagTranslation/Database)）。构建/开发时会下载字典到 `app/public/ehtag-dict.json`（不入库）；Bot 只传原始 `namespace:tag`。

```bash
cd app
pnpm ehtag        # 已存在则跳过
pnpm ehtag:force  # 强制重新下载
```

## 开发

```bash
uv sync --frozen --extra dev
uv run --no-sync ruff check src
uv run --no-sync pyright
uv run --no-sync python -m pytest -q
```

## 文档

- NoneBot: https://nonebot.dev/
- 前端: `app/` 目录下 Next.js + HeroUI
