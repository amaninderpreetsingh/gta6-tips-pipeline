// node articles.mjs in.json out.json : in = [url,...]; out = {url: text}. Headless Chrome, readable text only.
import { chromium } from "playwright";
import { readFileSync, writeFileSync } from "node:fs";
const [inp, out] = process.argv.slice(2);
const urls = JSON.parse(readFileSync(inp, "utf8"));
const browser = await chromium.launch({ channel: "chrome", headless: true, args: ["--disable-blink-features=AutomationControlled"] });
const ctx = await browser.newContext({ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36" });
const MAX_CHARS = 30000; // per article: long list guides keep every tip
const res = {};
for (const u of urls) {
  const page = await ctx.newPage();
  try {
    await page.goto(u, { waitUntil: "domcontentloaded", timeout: 30000 });
    await page.waitForTimeout(2000);
    res[u] = await page.evaluate((max) => {
      const root = document.querySelector("article") || document.querySelector("main") || document.body;
      // first line: the headline, whatever its length (it often announces "15 tips")
      const head = (document.querySelector("h1")?.innerText || document.title || "").trim().replace(/\s+/g, " ");
      const body = [...root.querySelectorAll("h2,h3,p,li")].map((e) => e.innerText.trim())
        .filter((t) => t.length > 30 && t !== head);
      if (!body.length) return ""; // a bot wall / 404 has a title but no text: not read
      return [head, ...body].filter(Boolean).join("\n").slice(0, max);
    }, MAX_CHARS);
  } catch (e) { res[u] = ""; }
  await page.close();
}
writeFileSync(out, JSON.stringify(res));
console.log(`ok ${Object.values(res).filter(Boolean).length}/${urls.length}`);
await browser.close();
