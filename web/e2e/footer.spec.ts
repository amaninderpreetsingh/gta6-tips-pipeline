import { expect, test, type Page } from "@playwright/test";

// C11: legal footer on every view, including while loading and on a failed tips.json load.
// Takedown C1: a "Takedown requests" block in the same footer on all those views.

const LINES = [
  "Unofficial fan site. Not affiliated with or endorsed by Rockstar Games or Take-Two Interactive. Grand Theft Auto and GTA are their trademarks.",
  "Tips are summarized from the linked sources; all rights belong to their owners.",
];

// What a creator sends, and what we promise in return.
const TAKEDOWN = [
  "a link to the tip",
  "a link to your original post, video or article",
  "a line confirming it's yours",
  "We remove it within 3 days and leave your content out of future updates.",
];

const footer = (page: Page) => page.locator("footer.colophon");

async function expectLegal(page: Page) {
  const f = footer(page);
  await expect(f).toBeVisible();
  for (const l of LINES) await expect(f).toContainText(l);

  const block = f.getByRole("region", { name: "Takedown requests" });
  await expect(block).toBeVisible();
  await expect(block.getByRole("heading", { name: "Takedown requests" })).toBeVisible();
  const link = block.getByRole("link", { name: "nbadavis5@gmail.com" });
  await expect(link).toHaveAttribute("href", "mailto:nbadavis5@gmail.com?subject=GTA%206%20Tips%20takedown");
  for (const t of TAKEDOWN) await expect(block).toContainText(t);
  // A heading plus at most two short lines.
  await expect(block.locator("p")).toHaveCount(2);
  // The block replaces the old one-line removal notice.
  await expect(f).not.toContainText("to have content removed or corrected");
}

const noHScroll = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

test("tips view: count line plus legal lines", async ({ page }) => {
  await page.goto("./");
  await expect(page.getByRole("article").first()).toBeVisible();
  await expect(footer(page).getByTestId("tip-count")).toHaveText("23 tips");
  await expect(footer(page).getByTestId("colophon-count")).toHaveText("23 tips · updated regularly");
  await expectLegal(page);
});

test("spoilers view: legal lines", async ({ page }) => {
  await page.goto("./spoilers/");
  await expect(page.getByRole("article").first()).toBeVisible();
  await expect(footer(page).getByTestId("tip-count")).toHaveText("3 spoilers");
  await expect(footer(page).getByTestId("colophon-count")).toHaveText("3 spoilers · updated regularly");
  await expectLegal(page);
});

for (const path of ["./", "./spoilers/"]) {
  test(`failed tips.json load (${path}): legal lines, no count`, async ({ page }) => {
    await page.route("**/tips.json*", (r) => r.abort());
    await page.goto(path);
    await expect(page.getByText("Couldn't load tips.")).toBeVisible();
    await expectLegal(page);
    await expect(footer(page).getByTestId("tip-count")).toHaveCount(0);
  });
}

for (const path of ["./", "./spoilers/"]) {
  test(`legal lines show while tips.json is still loading (${path})`, async ({ page }) => {
    await page.route("**/tips.json*", () => {}); // never answers
    await page.goto(path);
    await expect(page.getByText("Loading tips…")).toBeVisible();
    await expectLegal(page);
  });
}

for (const width of [320, 390, 1280]) {
  test(`no horizontal scroll at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("./");
    await expect(page.getByRole("article").first()).toBeVisible();
    await footer(page).scrollIntoViewIfNeeded();
    expect(await noHScroll(page)).toBe(true);
    const box = (await footer(page).boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(width);
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`footer text and link contrast >= 4.5 (${scheme})`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("./");
    await expect(page.getByRole("article").first()).toBeVisible();
    const worst = await page.evaluate(() => {
      const rgb = (s: string) => s.match(/[\d.]+/g)!.slice(0, 3).map(Number);
      const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
      const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
      const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const bg = lum(rgb(getComputedStyle(document.body).backgroundColor));
      let w = Infinity;
      for (const el of document.querySelectorAll<HTMLElement>(
        "footer.colophon, footer.colophon h2, footer.colophon p, footer.colophon a",
      )) {
        w = Math.min(w, ratio(lum(rgb(getComputedStyle(el).color)), bg));
      }
      return w;
    });
    expect(worst).toBeGreaterThanOrEqual(4.5);
    await footer(page).scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath(`footer-${scheme}.png`) });
  });
}
