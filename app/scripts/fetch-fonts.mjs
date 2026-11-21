/**
 * Download Source Han Sans SC variable font (WOFF2/TTF) and write it to
 * public/fonts/SourceHanSansSC-VF.ttf.woff2 for screenshot rendering.
 *
 * Usage:
 *   node scripts/fetch-fonts.mjs          # skip if output exists
 *   node scripts/fetch-fonts.mjs --force  # always re-download
 */
import { access, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.join(__dirname, "..");
const OUT = path.join(ROOT, "public", "fonts", "SourceHanSansSC-VF.ttf.woff2");
const DEFAULT_URL =
  "https://raw.githubusercontent.com/adobe-fonts/source-han-sans/2.005R/Variable/WOFF2/TTF/SourceHanSansSC-VF.ttf.woff2";
const SOURCE_URL = process.env.SOURCE_HAN_SANS_URL || DEFAULT_URL;

const force = process.argv.includes("--force");

async function exists(p) {
  try {
    await access(p);
    return true;
  } catch {
    return false;
  }
}

if (!force && (await exists(OUT))) {
  console.log(`font exists, skip: ${OUT}`);
  process.exit(0);
}

console.log(`downloading ${SOURCE_URL}`);
const res = await fetch(SOURCE_URL, {
  headers: { "User-Agent": "nanofish-app/fetch-fonts" },
  redirect: "follow",
});
if (!res.ok) {
  console.error(`download failed: HTTP ${res.status}`);
  process.exit(1);
}

const data = Buffer.from(await res.arrayBuffer());
if (data.length < 4 || data.subarray(0, 4).toString("ascii") !== "wOF2") {
  console.error("invalid font payload: missing wOF2 signature");
  process.exit(1);
}

await mkdir(path.dirname(OUT), { recursive: true });
await writeFile(OUT, data);
console.log(
  `wrote ${OUT} (${(data.length / (1024 * 1024)).toFixed(2)} MiB)`,
);
