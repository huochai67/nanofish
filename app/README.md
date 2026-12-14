# nanofish renderer

Next.js views and an internal Chromium screenshot service for chat messages, EH search, reverse image search, and parsed social-media links.

## Run

```bash
npm run dev
npm run build
npm run start
```

`dev` and `build` fetch the EH tag dictionary and Source Han Sans SC rendering font (if not already present) before starting Next.js.

## Internal render API

Run on a private network only. The container includes Chromium; for local rendering, set `APP_CHROMIUM_PATH` if the executable is not `/usr/bin/chromium`. The server navigates to its own loopback address on `PORT` (default `3000`), never a URL supplied by the caller.

```bash
curl -f http://127.0.0.1:3000/healthz
curl -f http://127.0.0.1:3000/api/render/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":[{"type":"text","text":"Hello"}]}]}' \
  -o chat.jpg
```

`GET /healthz` starts or checks the shared Chromium instance (200 or 503). POST the page's JSON payload directly to `/api/render/chat`, `/api/render/eh`, `/api/render/imgsearch` (full-page JPEG) or `/api/render/parser` (PNG of the parser frame). Invalid payloads return 400, not a preview screenshot. A full queue or unavailable browser returns 503; an expired deadline or asset timeout returns 504.

- `APP_RENDER_CONCURRENCY` (2) and `APP_RENDER_MAX_PENDING` (20, or 0 to reject instead of waiting) limit work per server process.
- `APP_PAGE_TIMEOUT_MS` (30000) includes queueing, loading and capture.
- `APP_VIEWPORT_WIDTH` (720) and `APP_VIEWPORT_HEIGHT` (768) set the viewport. Parser width stays at 720.
- `PROXY`, `HTTP_PROXY` or `HTTPS_PROXY` configures Chromium's outbound proxy. `NO_PROXY` exclusions and the loopback address bypass it.

## Data injection

Each page uses its built-in Mock data when no payload is supplied. For screenshot automation, inject data before navigation:

```ts
await page.addInitScript((data) => {
  window.__CHAT_DATA__ = data;
}, chatData);
await page.goto("http://localhost:3000/chat");
await page.locator('[data-ready="ready"]').waitFor();
```

Available globals:

- `/chat`: `window.__CHAT_DATA__`
- `/eh`: `window.__EH_DATA__`
- `/imgsearch`: `window.__IMGSEARCH_DATA__`
- `/parser`: `window.__PARSER_DATA__`

All pages also accept `?data=<utf8-base64-json>` for short, local preview payloads. The home page generates this URL format. Do not use it for large messages, base64 media, or production sharing: browser and proxy URL limits make injected data the reliable option.

## Screenshot readiness

Pages expose `data-ready="pending"` until visible remote media and fonts load. Screenshot automation should wait for `data-ready="ready"` rather than a fixed delay. `data-ready="timeout"` means a remote asset exceeded 10 seconds and the screenshot should be retried or failed rather than captured with unstable pixels.

Invalid injected or URL payloads in the preview UI fall back to Mock data and display an error notice. The renderer rejects any page marked `data-preview="true"`.
