// Regenerates the typographic icons and link-preview image in public/.
// Usage: npm --prefix web run assets   (needs Google Chrome installed)
// Design: big serif "6", ink on paper, thin rule, "GTA 6 TIPS" in mono. No gradients.
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const PUBLIC = join(dirname(fileURLToPath(import.meta.url)), "..", "public");
const PAPER = "#f4f1ea";
const INK = "#1b1b1b";
const SERIF = "Georgia, 'Times New Roman', serif";
const MONO = "'Courier New', Courier, monospace";

/** Square icon. `inset` shrinks the artwork into the maskable safe zone. */
function icon(size, inset = 1) {
  const s = size * inset;
  return `<!doctype html><html><body style="margin:0">
  <div style="width:${size}px;height:${size}px;background:${PAPER};color:${INK};
    display:flex;flex-direction:column;align-items:center;justify-content:center">
    <div style="font:700 ${s * 0.72}px/0.8 ${SERIF};margin-top:${s * 0.04}px">6</div>
    <div style="width:${s * 0.62}px;border-top:${Math.max(1, s * 0.012)}px solid ${INK};margin:${s * 0.07}px 0 ${s * 0.045}px"></div>
    <div style="font:700 ${s * 0.085}px/1 ${MONO};letter-spacing:${s * 0.012}px">GTA 6 TIPS</div>
  </div></body></html>`;
}

function og() {
  return `<!doctype html><html><body style="margin:0">
  <div style="width:1200px;height:630px;box-sizing:border-box;background:${PAPER};color:${INK};
    display:flex;align-items:center;padding:0 96px;gap:72px">
    <div style="font:700 460px/0.8 ${SERIF}">6</div>
    <div style="flex:1;border-left:2px solid ${INK};padding-left:56px">
      <div style="font:700 64px/1.05 ${SERIF}">GTA 6 Tips</div>
      <div style="border-top:2px solid ${INK};margin:28px 0"></div>
      <div style="font:400 30px/1.4 ${MONO}">Money, combat, driving,<br>secrets and settings.<br>Updated regularly.</div>
    </div>
  </div></body></html>`;
}

const jobs = [
  ["icons/icon-192.png", 192, 192, icon(192)],
  ["icons/icon-512.png", 512, 512, icon(512)],
  ["icons/icon-maskable-512.png", 512, 512, icon(512, 0.72)],
  ["icons/apple-touch-icon.png", 180, 180, icon(180)],
  ["og.png", 1200, 630, og()],
];

const browser = await chromium.launch({ channel: "chrome" });
try {
  for (const [out, width, height, html] of jobs) {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
    await page.setContent(html);
    const path = join(PUBLIC, out);
    mkdirSync(dirname(path), { recursive: true });
    await page.screenshot({ path, clip: { x: 0, y: 0, width, height } });
    await page.close();
    console.log("wrote", out);
  }
} finally {
  await browser.close();
}
