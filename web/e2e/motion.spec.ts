import { expect, test, type Page } from "@playwright/test";

// Scroll-driven background motion: a camera that pans both ways and zooms,
// plus traffic on the arterials. Still completely idle when not scrolling.

async function load(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __raf: number };
    w.__raf = 0;
    const raf = window.requestAnimationFrame.bind(window);
    window.requestAnimationFrame = (cb) => {
      w.__raf++;
      return raf(cb);
    };
  });
  await page.goto("./");
  await expect(page.getByRole("article").first()).toBeVisible();
  await page.waitForTimeout(300);
}

const scrollTo = async (page: Page, f: number) => {
  await page.evaluate((f) => window.scrollTo(0, (document.documentElement.scrollHeight - innerHeight) * f), f);
  await page.waitForTimeout(250);
};

const rafCount = (page: Page) => page.evaluate(() => (window as unknown as { __raf: number }).__raf);

const canvasHash = (page: Page) =>
  page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    let h = 0x811c9dc5;
    for (let i = 0; i < d.length; i += 3) h = Math.imul(h ^ d[i], 16777619);
    return h >>> 0;
  });

/**
 * Per-column "ink" profile of the canvas (CSS-px columns). Vertical streets sit
 * at the same x on every row of the map, so this profile shifts sideways only
 * when the camera pans horizontally, whatever the vertical pan does.
 */
const columnProfile = (page: Page) =>
  page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    const dpr = c.width / innerWidth;
    const prof = new Array(innerWidth).fill(0);
    const bg = [d[0], d[1], d[2]];
    for (let y = 0; y < c.height; y += 2) {
      for (let x = 0; x < c.width; x++) {
        const i = (y * c.width + x) * 4;
        prof[Math.floor(x / dpr)] += Math.abs(d[i] - bg[0]) + Math.abs(d[i + 1] - bg[1]) + Math.abs(d[i + 2] - bg[2]);
      }
    }
    return prof as number[];
  });

/** Horizontal shift (px) that best aligns profile b onto a. */
function bestShift(a: number[], b: number[], max = 120): number {
  let best = 0;
  let bestScore = -Infinity;
  const mean = (v: number[]) => v.reduce((s, x) => s + x, 0) / v.length;
  const ma = mean(a);
  const mb = mean(b);
  for (let s = -max; s <= max; s++) {
    let score = 0;
    for (let x = max; x < a.length - max; x++) score += (a[x] - ma) * (b[x + s] - mb);
    if (score > bestScore) {
      bestScore = score;
      best = s;
    }
  }
  return best;
}


test("the camera pans sideways as the route turns", async ({ page }) => {
  await load(page);
  let total = 0;
  let prev = await columnProfile(page);
  for (let f = 0.1; f <= 1.0001; f += 0.1) {
    await scrollTo(page, f);
    const cur = await columnProfile(page);
    total += Math.abs(bestShift(prev, cur));
    prev = cur;
  }
  console.log(`horizontal-pan ${test.info().project.name} ${total}px`);
  expect(total).toBeGreaterThan(30);
});

test("every scroll step changes the frame; the same scroll gives the identical frame", async ({ page }) => {
  await load(page);
  const hashes: number[] = [];
  for (const f of [0.2, 0.21, 0.6, 0.61]) {
    await scrollTo(page, f);
    hashes.push(await canvasHash(page));
  }
  // Even a 1% scroll moves the picture (pan, zoom and traffic).
  expect(new Set(hashes).size).toBe(4);
  // Visiting other positions and coming back reproduces the frame exactly.
  await scrollTo(page, 0.95);
  await scrollTo(page, 0.2);
  expect(await canvasHash(page)).toBe(hashes[0]);
  await scrollTo(page, 0.6);
  expect(await canvasHash(page)).toBe(hashes[2]);
});

test("traffic dots are drawn and move with scroll", async ({ page }) => {
  await load(page);
  // The dot fill is ink over paper at the coastline strength; find its colour from
  // the page's own palette rather than hard-coding it.
  const dots = async () =>
    page.evaluate(() => {
      const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
      const ctx = c.getContext("2d")!;
      const d = ctx.getImageData(0, 0, c.width, c.height).data;
      const W = c.width;
      // A dot is a small solid disc: a pixel whose 5x5 neighbourhood (at DPR 1 scale)
      // has the same non-paper colour in every direction for >= 2 px — streets are
      // 1 px (minor) or cased with paper (major), so they fail this test.
      const dpr = c.width / innerWidth;
      const r = Math.max(2, Math.round(2 * dpr));
      const paper = [d[0], d[1], d[2]];
      const same = (i: number, j: number) => d[i] === d[j] && d[i + 1] === d[j + 1] && d[i + 2] === d[j + 2];
      const centres: string[] = [];
      for (let y = r; y < c.height - r; y += 1) {
        for (let x = r; x < W - r; x += 1) {
          const i = (y * W + x) * 4;
          if (d[i] === paper[0] && d[i + 1] === paper[1] && d[i + 2] === paper[2]) continue;
          if (d[i] > d[i + 1] + 15) continue; // route red
          let ok = true;
          for (const [dx, dy] of [[r, 0], [-r, 0], [0, r], [0, -r], [r, r], [-r, -r], [r, -r], [-r, r]]) {
            if (!same(i, ((y + dy) * W + (x + dx)) * 4)) {
              ok = false;
              break;
            }
          }
          if (ok) centres.push(`${Math.round(x / dpr / 6)},${Math.round(y / dpr / 6)}`);
        }
      }
      return [...new Set(centres)];
    });
  await scrollTo(page, 0.3);
  const a = await dots();
  expect(a.length).toBeGreaterThan(0);
  await scrollTo(page, 0.5);
  const b = await dots();
  expect(b.length).toBeGreaterThan(0);
  expect(b).not.toEqual(a);
  await scrollTo(page, 0.3);
  expect(await dots()).toEqual(a);
});

test("still idle after the bigger motion: no frames and no pixel change over 2s", async ({ page }) => {
  await load(page);
  await scrollTo(page, 0.55);
  const h = await canvasHash(page);
  const r = await rafCount(page);
  await page.waitForTimeout(2000);
  expect(await canvasHash(page)).toBe(h);
  expect(await rafCount(page)).toBe(r);
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("no pan, zoom or traffic movement on scroll", async ({ page }) => {
    await load(page);
    const h0 = await canvasHash(page);
    const p0 = await columnProfile(page);
    await scrollTo(page, 0.5);
    await scrollTo(page, 1);
    expect(await canvasHash(page)).toBe(h0);
    expect(bestShift(p0, await columnProfile(page))).toBe(0);
  });
});

test("wide screens: the GPS route shows in the side margins for most of the scroll", async ({ page }) => {
  test.skip(page.viewportSize()!.width < 1024, "desktop project only");
  await page.setViewportSize({ width: 1680, height: 1000 });
  await load(page);
  const visible: number[] = [];
  for (const f of [0.05, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95]) {
    await scrollTo(page, f);
    visible.push(
      await page.evaluate(() => {
        const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
        const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
        const dpr = c.width / innerWidth;
        const pg = document.querySelector(".page")!.getBoundingClientRect();
        const pad = parseFloat(getComputedStyle(document.querySelector(".page")!).paddingLeft);
        const L = (pg.left + pad) * dpr;
        const R = (pg.right - pad) * dpr;
        let red = 0;
        for (let y = 0; y < c.height; y += 2)
          for (let x = 0; x < c.width; x += 2) {
            if (x > L && x < R) continue;
            const i = (y * c.width + x) * 4;
            if (d[i] - d[i + 1] > 15) red++;
          }
        return red;
      }),
    );
  }
  // Route pixels sit in the uncovered margins at most scroll positions (was 0 of 10).
  expect(visible.filter((n) => n > 20).length).toBeGreaterThanOrEqual(6);
});

test("1440px laptops also get the route in the margins", async ({ page }) => {
  test.skip(page.viewportSize()!.width < 1024, "desktop project only");
  await page.setViewportSize({ width: 1440, height: 900 });
  await load(page);
  let hits = 0;
  for (const f of [0.05, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95]) {
    await scrollTo(page, f);
    const red = await page.evaluate(() => {
      const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
      const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
      const dpr = c.width / innerWidth;
      const el = document.querySelector(".page")!;
      const pg = el.getBoundingClientRect();
      const pad = parseFloat(getComputedStyle(el).paddingLeft);
      const L = (pg.left + pad) * dpr;
      const R = (pg.right - pad) * dpr;
      let n = 0;
      for (let y = 0; y < c.height; y += 2)
        for (let x = 0; x < c.width; x += 2) {
          if (x > L && x < R) continue;
          const i = (y * c.width + x) * 4;
          if (d[i] - d[i + 1] > 15) n++;
        }
      return n;
    });
    if (red > 20) hits++;
  }
  expect(hits).toBeGreaterThanOrEqual(5);
});

test("frosted cards are one switch: <html data-cards='frosted'>", async ({ page }) => {
  await page.goto("./");
  await expect(page.getByRole("article").first()).toBeVisible();
  const card = page.getByRole("article").first();
  const look = () =>
    card.evaluate((e) => {
      const cs = getComputedStyle(e);
      return { blur: cs.backdropFilter, bg: cs.backgroundColor };
    });
  const frosted = await look();
  expect(await page.evaluate(() => document.documentElement.dataset.cards)).toBe("frosted");
  expect(frosted.blur).toContain("blur");
  expect(frosted.bg).not.toMatch(/^rgb\(/); // translucent (color-mix / rgba), not a solid rgb()
  await page.evaluate(() => document.documentElement.removeAttribute("data-cards"));
  const solid = await look();
  expect(solid.blur).toBe("none");
  expect(solid.bg).toMatch(/^rgb\(/);
});

for (const scheme of ["light", "dark"] as const) {
  test(`frosted cards keep text readable over the map (${scheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("./");
    await expect(page.getByRole("article").first()).toBeVisible();
    let worst = Infinity;
    for (const f of [0.1, 0.4, 0.7, 0.95]) {
      await page.evaluate((f) => window.scrollTo(0, (document.documentElement.scrollHeight - innerHeight) * f), f);
      await page.waitForTimeout(250);
      worst = Math.min(
        worst,
        await page.evaluate(() => {
          const rgb = (s: string) => s.match(/[\d.]+/g)!.slice(0, 3).map(Number);
          const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
          const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
          const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
          const root = getComputedStyle(document.documentElement);
          // Card = surface at --frost-surface over whatever map pixel is behind it (blur ignored: it
          // only averages pixels, so the unblurred extremes are the worst case).
          const probe = document.createElement("div");
          probe.style.color = root.getPropertyValue("--surface");
          document.body.append(probe);
          const surface = rgb(getComputedStyle(probe).color);
          probe.remove();
          const a = parseFloat(root.getPropertyValue("--frost-surface")) / 100;
          const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
          const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
          const dpr = c.width / innerWidth;
          let worstHere = Infinity;
          for (const card of document.querySelectorAll<HTMLElement>("article.tip:not(.spoiler)")) {
            const r = card.getBoundingClientRect();
            if (r.bottom < 0 || r.top > innerHeight) continue;
            let lo = 1;
            let hi = 0;
            for (let y = Math.max(0, r.top); y < Math.min(innerHeight, r.bottom); y += 2)
              for (let x = Math.max(0, r.left); x < Math.min(innerWidth, r.right); x += 2) {
                const i = (Math.floor(y * dpr) * c.width + Math.floor(x * dpr)) * 4;
                const L = lum([0, 1, 2].map((k) => a * surface[k] + (1 - a) * d[i + k]));
                lo = Math.min(lo, L);
                hi = Math.max(hi, L);
              }
            // (The NEW badge has its own solid background, so the map never shows behind it.)
            for (const sel of [".tip-title", ".tip-body", ".tip-meta", ".sources a"]) {
              const el = card.querySelector(sel);
              if (!el) continue;
              const t = lum(rgb(getComputedStyle(el).color));
              worstHere = Math.min(worstHere, ratio(t, lo), ratio(t, hi));
            }
          }
          return worstHere;
        }),
      );
    }
    console.log(`frost-min-contrast ${scheme} ${worst.toFixed(2)}`);
    expect(worst).toBeGreaterThanOrEqual(4.5);
  });
}
