import { getBrowser } from "@/server/browser";

export const dynamic = "force-dynamic";

export async function GET() {
  const browser = await getBrowser().catch(() => null);
  const ok = browser?.isConnected() ?? false;
  return Response.json({ ok }, { status: ok ? 200 : 503 });
}
