import { expect, test, type Page } from "@playwright/test";

// C13: GPS street-map canvas that changes only when the page scrolls.

async function load(page: Page) {
  // Count every requestAnimationFrame call so "no loop while idle" is measured, not assumed.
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
  await page.waitForTimeout(300); // first frame + fonts settle
}

/** FNV-1a over the canvas pixels. */
const canvasHash = (page: Page) =>
  page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    let h = 0x811c9dc5;
    for (let i = 0; i < d.length; i += 3) h = Math.imul(h ^ d[i], 16777619);
    return h >>> 0;
  });

/** Number of route-red pixels (red clearly above green). */
const redPixels = (page: Page) =>
  page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    let n = 0;
    for (let i = 0; i < d.length; i += 4) if (d[i] - d[i + 1] > 15) n++;
    return n;
  });

const rafCount = (page: Page) => page.evaluate(() => (window as unknown as { __raf: number }).__raf);

const scrollTo = async (page: Page, f: number) => {
  await page.evaluate((f) => window.scrollTo(0, (document.documentElement.scrollHeight - innerHeight) * f), f);
  await page.waitForTimeout(250);
};

test("canvas is a fixed, decorative, full-viewport layer behind the content (DPR capped at 2)", async ({ page }) => {
  await load(page);
  const c = page.getByTestId("street-map");
  await expect(c).toHaveAttribute("aria-hidden", "true");
  const info = await c.evaluate((el: HTMLCanvasElement) => {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return {
      position: cs.position,
      pe: cs.pointerEvents,
      w: r.width,
      h: r.height,
      cw: el.width,
      dpr: devicePixelRatio,
      vw: innerWidth,
      vh: innerHeight,
      topEl: document.elementFromPoint(innerWidth / 2, innerHeight / 2)?.tagName,
    };
  });
  expect(info.position).toBe("fixed");
  expect(info.pe).toBe("none");
  expect(info.w).toBe(info.vw);
  expect(info.h).toBe(info.vh);
  expect(info.cw).toBe(info.vw * Math.min(info.dpr, 2));
  expect(info.topEl).not.toBe("CANVAS");
});

test("static when idle: no pixel change and no animation frames over 2s", async ({ page }) => {
  await load(page);
  const h0 = await canvasHash(page);
  const r0 = await rafCount(page);
  await page.waitForTimeout(2000);
  expect(await canvasHash(page)).toBe(h0);
  expect(await rafCount(page)).toBe(r0);
});

test("scrolling pans the map and draws the route in proportion to scroll", async ({ page }) => {
  await load(page);
  const h0 = await canvasHash(page);
  const red0 = await redPixels(page);
  await scrollTo(page, 0.35);
  const h1 = await canvasHash(page);
  expect(h1).not.toBe(h0);
  const red1 = await redPixels(page);
  expect(red1).toBeGreaterThan(red0);
  // Idle again after the scroll: frozen.
  await page.waitForTimeout(1000);
  expect(await canvasHash(page)).toBe(h1);
  await scrollTo(page, 1);
  expect(await canvasHash(page)).not.toBe(h1);
  // Back to the top restores the first frame exactly (deterministic).
  await scrollTo(page, 0);
  expect(await canvasHash(page)).toBe(h0);
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("one static frame with the full route, no response to scroll", async ({ page }) => {
    await load(page);
    const h0 = await canvasHash(page);
    expect(await redPixels(page)).toBeGreaterThan(300); // full route + both markers drawn
    const r0 = await rafCount(page);
    await scrollTo(page, 0.5);
    await scrollTo(page, 1);
    expect(await canvasHash(page)).toBe(h0);
    expect(await rafCount(page)).toBe(r0);
  });
});

for (const scheme of ["light", "dark"] as const) {
  test.describe(`contrast (${scheme})`, () => {
    test.use({ colorScheme: scheme });

    test("every text colour keeps >= 4.5:1 against every map pixel", async ({ page }) => {
      let worst = Infinity;
      // The tips list and the spoilers page each carry their own text styles.
      for (const [path, sels] of [
        ["./", [".tip-body", ".tip-title", ".tip-meta", ".sources a", ".dateline", ".nav-brand", ".nav-links a", ".nav-count", ".colophon"]],
        ["./spoilers/", [".tip-meta", ".hint", ".reveal-cta", ".section-note", ".nav-brand", ".colophon"]],
      ] as const) {
      await page.goto(path);
      await expect(page.getByRole("article").first()).toBeVisible();
      await page.waitForTimeout(300);
      for (const f of [0, 0.5, 1]) {
        await scrollTo(page, f);
        const r = await page.evaluate((sels) => {
          const parse = (s: string) => s.match(/\d+(\.\d+)?/g)!.slice(0, 3).map(Number);
          const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
          const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
          const texts = sels.map((s) => lum(parse(getComputedStyle(document.querySelector(s)!).color)));
          const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
          const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
          let lo = 1;
          let hi = 0;
          for (let i = 0; i < d.length; i += 4) {
            const L = lum([d[i], d[i + 1], d[i + 2]]);
            if (L < lo) lo = L;
            if (L > hi) hi = L;
          }
          const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
          return Math.min(...texts.map((t) => Math.min(ratio(t, lo), ratio(t, hi))));
        }, [...sels]);
        worst = Math.min(worst, r);
      }
      }
      test.info().annotations.push({ type: "min-contrast", description: worst.toFixed(2) });
      console.log(`min-contrast ${scheme} ${test.info().project.name} ${worst.toFixed(2)}`);
      expect(worst).toBeGreaterThanOrEqual(4.5);
    });
  });
}

test("scroll frame cost (Chrome trace)", async ({ page, browserName }, info) => {
  test.skip(info.project.name !== "desktop" || browserName !== "chromium", "desktop Chrome trace only");
  await load(page);
  const browser = page.context().browser()!;
  await browser.startTracing(page, { categories: ["devtools.timeline"] });
  const max = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
  for (let i = 1; i <= 40; i++) {
    await page.evaluate((y) => window.scrollTo(0, y), (max * i) / 40);
    await page.waitForTimeout(20);
  }
  const buf = await browser.stopTracing();
  const events = JSON.parse(buf.toString()).traceEvents as { name: string; dur?: number }[];
  const frames = events
    .filter((e) => e.name === "FireAnimationFrame" && e.dur)
    .map((e) => e.dur! / 1000)
    .sort((a, b) => a - b);
  expect(frames.length).toBeGreaterThan(20);
  const p50 = frames[Math.floor(frames.length / 2)];
  const p95 = frames[Math.floor(frames.length * 0.95)];
  info.annotations.push({
    type: "scroll-frame-ms",
    description: `n=${frames.length} p50=${p50.toFixed(2)} p95=${p95.toFixed(2)} max=${frames.at(-1)!.toFixed(2)}`,
  });
  console.log(`scroll-frame-ms n=${frames.length} p50=${p50.toFixed(2)} p95=${p95.toFixed(2)} max=${frames.at(-1)!.toFixed(2)}`);
  expect(p50).toBeLessThanOrEqual(4);
});

