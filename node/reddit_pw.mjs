// Reddit via a persistent Playwright profile (real Chrome, headed but off-screen:
// Reddit blocks headless Chrome and its .json endpoints, but serves rendered pages).
//   node reddit_pw.mjs login          -> visible window; clear captcha / log in. Press Enter here when done.
//   node reddit_pw.mjs fetch out.json -> writes posts JSON. Exit 2 = blocked (run login again).
import { chromium } from "playwright";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const PROFILE = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "browser-profile");
const [mode, out] = process.argv.slice(2);
const SUB = "GTA6";
const LISTINGS = [`/r/${SUB}/top/?t=day`, `/r/${SUB}/top/?t=week`, `/r/${SUB}/hot/`];
const TIP_RE = /tip|trick|hack|glitch|guide|advice|psa|secret|hidden|money|easter|setting|know|how to|cheat|best way|don'?t miss|exploit|fps|performance/i;

const ctx = await chromium.launchPersistentContext(PROFILE, {
  channel: "chrome", headless: false, viewport: { width: 1280, height: 900 },
  args: ["--disable-blink-features=AutomationControlled",
    ...(mode === "login" ? [] : ["--window-position=-3000,-3000"])],
});
const page = ctx.pages()[0] || (await ctx.newPage());
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (mode === "login") {
  await page.goto(`https://www.reddit.com/r/${SUB}/top/?t=day`);
  console.log("Clear the captcha / log in in the window, then press Enter here.");
  await new Promise((r) => process.stdin.once("data", r));
  await ctx.close(); // closes cleanly so cookies are flushed
  process.exit(0);
}

const blocked = async () => /prove your humanity|blocked|whoa there|^$/i.test((await page.title()).trim());
const posts = new Map();

for (const u of LISTINGS) {
  await page.goto("https://www.reddit.com" + u, { waitUntil: "domcontentloaded", timeout: 45000 });
  await sleep(2500);
  if (await blocked()) { console.error("BLOCKED:", await page.title()); await ctx.close(); process.exit(2); }
  for (let i = 0; i < 6; i++) { await page.mouse.wheel(0, 4000); await sleep(1200); } // load ~60-100 posts
  const rows = await page.evaluate(() => [...document.querySelectorAll("shreddit-post")].map((e) => ({
    id: (e.getAttribute("id") || "").replace(/^t3_/, ""),
    title: e.getAttribute("post-title"),
    score: +e.getAttribute("score") || 0,
    num_comments: +e.getAttribute("comment-count") || 0,
    permalink: e.getAttribute("permalink"),
    created: e.getAttribute("created-timestamp"),
    flair: e.querySelector("shreddit-post-flair")?.textContent.trim() || null,
    selftext: e.querySelector("[slot=text-body]")?.innerText.trim().slice(0, 1500) || "",
    stickied: e.hasAttribute("stickied") || e.getAttribute("is-stickied") === "true",
  })));
  for (const r of rows) if (r.id && !r.stickied) posts.set(r.id, { ...posts.get(r.id), ...r });
  await sleep(1500);
}

// Full text + top comments for tip-like posts with discussion (comments hold the actual tips).
const ranked = [...posts.values()].filter((p) => TIP_RE.test(p.title + " " + p.selftext) && p.num_comments >= 10)
  .sort((a, b) => b.score - a.score).slice(0, 12);
for (const p of ranked) {
  await page.goto(`https://www.reddit.com${p.permalink}?sort=top`, { waitUntil: "domcontentloaded", timeout: 45000 });
  await sleep(3000);
  if (await blocked()) break;
  const d = await page.evaluate(() => ({
    body: document.querySelector("shreddit-post [slot=text-body]")?.innerText.trim() || "",
    comments: [...document.querySelectorAll("shreddit-comment[depth='0']")].map((c) => ({
      score: +c.getAttribute("score") || 0,
      body: c.querySelector("[slot=comment]")?.innerText.trim() || "",
    })),
  }));
  if (d.body) p.selftext = d.body.slice(0, 2500);
  p.top_comments = d.comments.filter((c) => c.body.length > 50).sort((a, b) => b.score - a.score)
    .slice(0, 10).map((c) => `[${c.score}] ${c.body.slice(0, 500)}`);
  await sleep(2000);
}

const result = [...posts.values()].map(({ stickied, ...p }) => ({ subreddit: SUB, top_comments: [], ...p }));
writeFileSync(out, JSON.stringify(result));
console.log(`ok ${result.length} posts, ${ranked.length} with comments`);
await ctx.close();
