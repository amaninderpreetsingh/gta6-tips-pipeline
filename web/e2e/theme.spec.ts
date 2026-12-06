import { expect, test, type Page } from "@playwright/test";

// Theme toggle: sun/moon button, follows the device until tapped; choice saved per device.

const LIGHT_PAPER = "rgb(244, 241, 234)";
const DARK_PAPER = "rgb(22, 21, 20)";

const bodyBg = (page: Page) =>
  page.evaluate(() => getComputedStyle(document.body).backgroundColor);

/** Average luminance (0–255) of the background canvas. */
const canvasLuma = (page: Page) =>
  page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>("canvas[data-testid=street-map]")!;
    const d = c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data;
    let sum = 0;
    for (let i = 0; i < d.length; i += 4) sum += (d[i] + d[i + 1] + d[i + 2]) / 3;
    return sum / (d.length / 4);
  });

const themeColors = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].map((m) => m.content),
  );

const toggle = (page: Page) => page.getByRole("button", { name: /^Switch to (dark|light) theme$/ });

async function load(page: Page, path = "./") {
  await page.goto(path);
  await expect(page.getByRole("article").first()).toBeVisible();
  await page.waitForTimeout(200);
}

test("follows the device until tapped; icon sits top right", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await load(page);
  await expect(toggle(page)).toHaveAccessibleName("Switch to dark theme"); // moon
  expect(await bodyBg(page)).toBe(LIGHT_PAPER);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(() => bodyBg(page)).toBe(DARK_PAPER);
  await expect.poll(() => canvasLuma(page)).toBeLessThan(60);
  await expect(toggle(page)).toHaveAccessibleName("Switch to light theme"); // sun
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBeUndefined();

  // Right end of the top nav bar, 44px tap target, inside the viewport.
  const box = (await toggle(page).boundingBox())!;
  const bar = (await page.locator(".nav-bar").boundingBox())!;
  expect(box.width).toBeGreaterThanOrEqual(44);
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(bar.y).toBeLessThan(5);
  expect(box.y).toBeLessThan(bar.y + bar.height);
  // Borderless icon: the glyph (not the 44px hit area) lines up with the bar's content edge.
  const padRight = await page.locator(".nav-bar").evaluate((e) => parseFloat(getComputedStyle(e).paddingRight));
  const glyph = (await toggle(page).locator("svg").boundingBox())!;
  expect(Math.abs(bar.x + bar.width - padRight - (glyph.x + glyph.width))).toBeLessThanOrEqual(4);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("tap on a light device: dark tokens, dark map, bar colour; survives reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await load(page);
  expect(await canvasLuma(page)).toBeGreaterThan(180);

  await toggle(page).click();
  await expect(toggle(page)).toHaveAccessibleName("Switch to light theme");
  expect(await bodyBg(page)).toBe(DARK_PAPER);
  // The map redraws right away without any scroll.
  await expect.poll(() => canvasLuma(page)).toBeLessThan(60);
  expect(await themeColors(page)).toEqual(["#161514", "#161514"]);
  expect(await page.evaluate(() => localStorage.getItem("gta6tips.theme"))).toBe("dark");

  // index.html alone applies it before first paint: block the app bundle and reload.
  await page.route("**/assets/*.js", (r) => r.abort());
  await page.reload();
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("dark");
  expect(await bodyBg(page)).toBe(DARK_PAPER);
  expect(await themeColors(page)).toEqual(["#161514", "#161514"]);
  await page.unroute("**/assets/*.js");

  // The spoilers page uses the same saved choice.
  await load(page, "./spoilers/");
  expect(await bodyBg(page)).toBe(DARK_PAPER);
  await expect(toggle(page)).toHaveAccessibleName("Switch to light theme");
});

test("tap on a dark device switches to light, tap again back to dark", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await load(page);
  await toggle(page).click();
  expect(await bodyBg(page)).toBe(LIGHT_PAPER);
  await expect.poll(() => canvasLuma(page)).toBeGreaterThan(180);
  expect(await themeColors(page)).toEqual(["#f4f1ea", "#f4f1ea"]);
  await toggle(page).click();
  expect(await bodyBg(page)).toBe(DARK_PAPER);
  await expect.poll(() => canvasLuma(page)).toBeLessThan(60);
});

test("keyboard operable, no horizontal scroll, works with storage blocked", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "localStorage", {
      get() {
        throw new Error("blocked");
      },
    });
  });
  await page.emulateMedia({ colorScheme: "light" });
  await load(page);
  await toggle(page).focus();
  await page.keyboard.press("Enter");
  expect(await bodyBg(page)).toBe(DARK_PAPER);
  await page.keyboard.press(" ");
  expect(await bodyBg(page)).toBe(LIGHT_PAPER);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
});
