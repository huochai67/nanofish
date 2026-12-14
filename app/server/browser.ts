import { chromium, type Browser } from "playwright-core";
import { RenderQueue } from "./render-queue";

function integer(name: string, fallback: number, minimum = 1): number {
  const value = Number(process.env[name] || fallback);
  if (!Number.isSafeInteger(value) || value < minimum) {
    throw new Error(`${name} must be an integer >= ${minimum}`);
  }
  return value;
}

export const origin = `http://127.0.0.1:${integer("PORT", 3000)}`;
export const width = integer("APP_VIEWPORT_WIDTH", 720);
export const height = integer("APP_VIEWPORT_HEIGHT", 768);
export const timeoutMs = integer("APP_PAGE_TIMEOUT_MS", 30_000);

// Next bundles individual routes separately. Health checks and renders must
// share the same in-flight launch, including during development reloads.
const server = globalThis as typeof globalThis & {
  nanofishBrowser?: Promise<Browser>;
  nanofishQueue?: RenderQueue;
};

export const queue = server.nanofishQueue ??= new RenderQueue(
  integer("APP_RENDER_CONCURRENCY", 2),
  integer("APP_RENDER_MAX_PENDING", 20, 0),
);

function browserProxy() {
  const env = process.env;
  const proxy = env.PROXY || env.HTTP_PROXY || env.HTTPS_PROXY || env.http_proxy || env.https_proxy;
  if (!proxy) return;

  const url = new URL(proxy.includes("://") ? proxy : `http://${proxy}`);
  const bypass = ["127.0.0.1", "localhost", "[::1]"];
  for (const rule of (env.NO_PROXY || env.no_proxy || "").split(",")) {
    const host = rule.trim().replace(/^\./, "");
    if (!host) continue;
    bypass.push(host);
    // NO_PROXY domains also match subdomains; Chromium requires a wildcard.
    if (/^[a-z0-9.-]*[a-z][a-z0-9.-]*(?::\d+)?$/i.test(host)) bypass.push(`*.${host}`);
  }
  return {
    server: `${url.protocol}//${url.host}`,
    username: decodeURIComponent(url.username),
    password: decodeURIComponent(url.password),
    bypass: bypass.join(","),
  };
}

async function launch() {
  const browser = await chromium.launch({
    executablePath: process.env.APP_CHROMIUM_PATH || "/usr/bin/chromium",
    proxy: browserProxy(),
    timeout: timeoutMs,
  });
  // Playwright handles process exit and SIGINT/SIGTERM; relaunch on a crash.
  browser.once("disconnected", () => { server.nanofishBrowser = undefined; });
  return browser;
}

export function getBrowser(): Promise<Browser> {
  return server.nanofishBrowser ??= launch().catch((error) => {
    server.nanofishBrowser = undefined;
    throw error;
  });
}
