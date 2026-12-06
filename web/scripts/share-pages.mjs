// Per-tip share pages: <dist>/t/<id>/index.html with tip-specific link previews that
// redirect to the tip's deep link (<base>#<id>, spoilers: <base>spoilers/#<id>). Spoilers expose only their hint.
// Usage: node scripts/share-pages.mjs <dist dir> <tips.json>
import { mkdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const BASE = "https://amaninderpreetsingh.github.io/gta6-tips/";
const BASE_PATH = new URL(BASE).pathname; // "/gta6-tips/"
const ID_RE = /^t-[0-9a-f]{8}$/;
const DESC_MAX = 200;

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function text(value) {
  return typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";
}

function truncate(s, max) {
  if (s.length <= max) return s;
  let cut = s.slice(0, max - 1);
  if (/[\uD800-\uDBFF]$/.test(cut)) cut = cut.slice(0, -1); // don't split a surrogate pair (emoji)
  const space = cut.lastIndexOf(" ");
  return (space > max / 2 ? cut.slice(0, space) : cut).trimEnd() + "…";
}

function httpUrl(value) {
  try {
    const u = new URL(text(value));
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}

function checkId(id) {
  if (typeof id !== "string" || !ID_RE.test(id)) throw new Error(`unsafe tip id: ${JSON.stringify(id)}`);
  return id;
}

export function renderSharePage(tip) {
  const id = checkId(tip.id);
  const shareUrl = `${BASE}t/${id}/`;
  const target = `${BASE_PATH}${tip.spoiler ? "spoilers/" : ""}#${id}`;
  let title, description, main;
  if (tip.spoiler) {
    // Titles can be spoilers too: only the spoiler-free hint leaves the page.
    title = `Spoiler: ${text(tip.hint) || "hidden"}`;
    description = "Tap to reveal on GTA 6 Tips";
    main = `<h1>${escapeHtml(title)}</h1>\n<p>${escapeHtml(description)}.</p>`;
  } else {
    title = text(tip.title);
    description = truncate(text(tip.body), DESC_MAX);
    const sources = (Array.isArray(tip.sources) ? tip.sources : [])
      .map((s) => ({ name: text(s?.name), url: httpUrl(s?.url) }))
      .filter((s) => s.url)
      .map((s) => `<li><a href="${escapeHtml(s.url)}" rel="noopener">${escapeHtml(s.name || s.url)}</a></li>`);
    main =
      `<h1>${escapeHtml(title)}</h1>\n<p>${escapeHtml(text(tip.body))}</p>` +
      (sources.length ? `\n<ul>${sources.join("")}</ul>` : "");
  }
  const t = escapeHtml(title);
  const d = escapeHtml(description);
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>${t} · GTA 6 Tips</title>
<meta name="description" content="${d}">
<link rel="canonical" href="${escapeHtml(shareUrl)}">
<meta property="og:site_name" content="GTA 6 Tips">
<meta property="og:type" content="article">
<meta property="og:title" content="${t}">
<meta property="og:description" content="${d}">
<meta property="og:url" content="${escapeHtml(shareUrl)}">
<meta property="og:image" content="${escapeHtml(BASE)}og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${t}">
<meta name="twitter:description" content="${d}">
<meta name="twitter:image" content="${escapeHtml(BASE)}og.png">
<meta http-equiv="refresh" content="0;url=${escapeHtml(target)}">
<script>location.replace(${JSON.stringify(target)})</script>
<style>body{margin:0 auto;max-width:640px;padding:24px 16px;background:#f4f1ea;color:#1b1b1b;font:17px/1.5 Georgia,serif}a{color:#a3201b}@media (prefers-color-scheme:dark){body{background:#161514;color:#e9e4da}a{color:#ff8a7a}}</style>
</head>
<body>
<main>
${main}
<p><a href="${escapeHtml(target)}">Open this tip on GTA 6 Tips</a></p>
</main>
</body>
</html>
`;
}

/** Writes <dist>/t/<id>/index.html for every tip (old t/ removed first). Returns the page count. */
export function generateSharePages(dist, store) {
  const tips = Array.isArray(store?.tips) ? store.tips : null;
  if (!tips) throw new Error("tips.json has no tips array");
  const pages = tips.map((tip) => [tip.id, renderSharePage(tip)]); // validates every id before writing
  const dir = join(dist, "t");
  rmSync(dir, { recursive: true, force: true });
  for (const [id, html] of pages) {
    mkdirSync(join(dir, id), { recursive: true });
    writeFileSync(join(dir, id, "index.html"), html);
  }
  return pages.length;
}

// realpath both sides: node reports import.meta.url with symlinks resolved, argv[1] as given.
if (process.argv[1] && realpathSync(resolve(process.argv[1])) === realpathSync(fileURLToPath(import.meta.url))) {
  const [dist, tipsPath] = process.argv.slice(2);
  if (!dist || !tipsPath) {
    console.error("usage: node scripts/share-pages.mjs <dist dir> <tips.json>");
    process.exit(2);
  }
  const n = generateSharePages(dist, JSON.parse(readFileSync(tipsPath, "utf8")));
  console.log(`share pages: ${n}`);
}
