import { errors, type BrowserContext } from "playwright-core";
import { parseChatData } from "@/app/chat/types";
import { parseEhResultData } from "@/app/eh/types";
import { parseImageSearchData } from "@/app/imgsearch/types";
import { parseParserScreenshotData } from "@/app/parser/types";
import { getBrowser, height, origin, queue, timeoutMs, width } from "@/server/browser";

const views = {
  chat: { global: "__CHAT_DATA__", parse: parseChatData },
  eh: { global: "__EH_DATA__", parse: parseEhResultData },
  imgsearch: { global: "__IMGSEARCH_DATA__", parse: parseImageSearchData },
  parser: { global: "__PARSER_DATA__", parse: parseParserScreenshotData },
};
type Kind = keyof typeof views;

function failure(status: number, error: string) {
  return Response.json({ error }, { status });
}

async function capture(context: BrowserContext, kind: Kind, data: object) {
  const page = await context.newPage();
  await page.addInitScript(({ key, data }) => {
    Reflect.set(window, key, data);
  }, { key: views[kind].global, data });

  const url = `${origin}/${kind}`;
  const response = await page.goto(url, { waitUntil: "domcontentloaded" });
  if (!response?.ok() || page.url() !== url) return failure(502, "Page unavailable");

  const shell = page.locator('[data-ready="ready"], [data-ready="timeout"], [data-preview="true"]');
  await shell.waitFor({ state: "visible" });
  if (await shell.getAttribute("data-preview") !== "false") return failure(400, "Invalid payload");
  if (await shell.getAttribute("data-ready") !== "ready") return failure(504, "Asset timeout");
  await page.evaluate(async () => { await document.fonts.ready; });
  await page.addStyleTag({
    content: `nextjs-portal, [data-nextjs-toast], [data-nextjs-dialog-overlay],
      [data-next-badge-root], #__next-build-watcher { display:none!important; visibility:hidden!important; }`,
  });

  const image = kind === "parser"
    ? await page.locator("[data-parser-frame]").screenshot({ type: "png" })
    : await page.screenshot({ type: "jpeg", fullPage: true });
  return new Response(image as Uint8Array<ArrayBuffer>, {
    headers: {
      "Content-Type": kind === "parser" ? "image/png" : "image/jpeg",
      "Cache-Control": "no-store",
    },
  });
}

async function render(request: Request, kind: Kind, signal: AbortSignal) {
  if (!request.body) return failure(400, "Missing payload");
  // Read only admitted jobs and cancel an unfinished body on timeout.
  const body = request.body.pipeThrough(new TransformStream(), { signal });
  const data = views[kind].parse(await new Response(body).json().catch(() => null));
  if (!data) return failure(400, "Invalid payload");

  signal.throwIfAborted();
  const browser = await getBrowser().catch(() => null);
  if (!browser?.isConnected()) return failure(503, "Browser unavailable");
  signal.throwIfAborted();
  const context = await browser.newContext({
    viewport: { width: kind === "parser" ? 720 : width, height },
  });
  const cancelled = Promise.withResolvers<never>();
  const cancel = () => cancelled.reject(signal.reason);
  signal.addEventListener("abort", cancel, { once: true });
  try {
    signal.throwIfAborted();
    context.setDefaultTimeout(timeoutMs);
    return await Promise.race([capture(context, kind, data), cancelled.promise]);
  } finally {
    signal.removeEventListener("abort", cancel);
    await context.close();
  }
}

export async function POST(request: Request, { params }: { params: Promise<{ kind: string }> }) {
  const { kind } = await params;
  if (!Object.hasOwn(views, kind)) return failure(404, "Unknown view");

  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(timeoutMs)]);
  try {
    const result = queue.run(signal, () => render(request, kind as Kind, signal));
    return result ? await result : failure(503, "Render queue full");
  } catch (error) {
    if (signal.aborted || error instanceof errors.TimeoutError) return failure(504, "Render timeout");
    // Playwright exception messages can include URLs, credentials or page content.
    console.error(`Render failed for ${kind}:`, error instanceof Error ? error.name : "unknown");
    return failure(502, "Render failed");
  }
}
