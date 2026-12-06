import { expect, test } from "@playwright/test";

const SITE = "https://amaninderpreetsingh.github.io/gta6-tips/";

test.describe("C5 scaffold: page loads from the /gta6-tips/ base", () => {
  test("lists tip titles from tips.json with no horizontal scroll", async ({ page }) => {
    const failed: string[] = [];
    page.on("response", (r) => {
      if (r.status() >= 400) failed.push(`${r.status()} ${r.url()}`);
    });
    page.on("pageerror", (e) => failed.push(`pageerror ${e.message}`));

    await page.goto("./");
    await expect(page).toHaveTitle("GTA 6 Tips");
    await expect(page.getByRole("heading", { level: 1, name: "Tips", exact: true })).toBeVisible();

    // Titles from the dev fixture (independent literals).
    for (const title of [
      "Rob low-security shops first",
      "Focus Mode slows time",
      "Sprint moved to the left stick",
    ]) {
      await expect(page.getByText(title, { exact: true })).toBeVisible();
    }
    // Spoiler tips are left out of the placeholder list entirely.
    await expect(page.getByText("Gear Up mission shopping list")).toHaveCount(0);
    await expect(page.getByText("Chuck's Tackle and Shot", { exact: false })).toHaveCount(0);

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    expect(failed).toEqual([]);
  });
});

test.describe("C11 installable + link preview tags", () => {
  test("head has manifest, apple, theme-color and Open Graph tags", async ({ page }) => {
    await page.goto("./");
    const head = page.locator("head");
    await expect(head.locator('link[rel="manifest"]')).toHaveAttribute(
      "href",
      "/gta6-tips/manifest.webmanifest",
    );
    await expect(head.locator('link[rel="apple-touch-icon"]')).toHaveAttribute(
      "href",
      "/gta6-tips/icons/apple-touch-icon.png",
    );
    await expect(head.locator('meta[name="apple-mobile-web-app-capable"]')).toHaveAttribute(
      "content",
      "yes",
    );
    await expect(head.locator('meta[name="apple-mobile-web-app-title"]')).toHaveAttribute(
      "content",
      "GTA6 Tips",
    );
    await expect(
      head.locator('meta[name="apple-mobile-web-app-status-bar-style"]'),
    ).toHaveCount(1);
    await expect(
      head.locator('meta[name="theme-color"][media="(prefers-color-scheme: light)"]'),
    ).toHaveAttribute("content", "#f4f1ea");
    await expect(
      head.locator('meta[name="theme-color"][media="(prefers-color-scheme: dark)"]'),
    ).toHaveAttribute("content", "#161514");
    await expect(head.locator('meta[name="description"]')).toHaveAttribute("content", /GTA 6/);
    await expect(head.locator('meta[property="og:title"]')).toHaveAttribute("content", "GTA 6 Tips");
    await expect(head.locator('meta[property="og:description"]')).toHaveAttribute("content", /GTA 6/);
    await expect(head.locator('meta[property="og:type"]')).toHaveAttribute("content", "website");
    await expect(head.locator('meta[property="og:url"]')).toHaveAttribute("content", SITE);
    await expect(head.locator('meta[property="og:image"]')).toHaveAttribute("content", `${SITE}og.png`);
    await expect(head.locator('meta[name="twitter:card"]')).toHaveAttribute(
      "content",
      "summary_large_image",
    );
  });

  test("manifest is valid and every icon is served as a PNG of the right size", async ({
    page,
    request,
  }) => {
    const res = await request.get("manifest.webmanifest");
    expect(res.status()).toBe(200);
    const m = await res.json();
    expect(m).toMatchObject({
      name: "GTA 6 Tips",
      short_name: "GTA6 Tips",
      start_url: "/gta6-tips/",
      scope: "/gta6-tips/",
      display: "standalone",
      background_color: "#f4f1ea",
      theme_color: "#1b1b1b",
    });
    const sizes = (m.icons as { sizes: string; purpose?: string }[]).map(
      (i) => `${i.sizes}${i.purpose === "maskable" ? " maskable" : ""}`,
    );
    expect(sizes).toEqual(expect.arrayContaining(["192x192", "512x512", "512x512 maskable"]));

    const expected: [string, number, number][] = [
      ["icons/icon-192.png", 192, 192],
      ["icons/icon-512.png", 512, 512],
      ["icons/icon-maskable-512.png", 512, 512],
      ["icons/apple-touch-icon.png", 180, 180],
      ["og.png", 1200, 630],
    ];
    for (const [path] of expected) {
      const r = await request.get(path);
      expect(r.status(), path).toBe(200);
      expect(r.headers()["content-type"], path).toContain("image/png");
    }
    // Manifest icon src values resolve and decode at their declared size.
    await page.goto("./");
    for (const [path, w, h] of expected) {
      const dims = await page.evaluate(async (src) => {
        const img = new Image();
        img.src = src;
        await img.decode();
        return [img.naturalWidth, img.naturalHeight];
      }, path);
      expect(dims, path).toEqual([w, h]);
    }
    for (const icon of m.icons as { src: string }[]) {
      const r = await request.get(new URL(icon.src, page.url()).toString());
      expect(r.status(), icon.src).toBe(200);
    }
  });
});
