import { expect, test, type Page } from "@playwright/test";

// Main nav: a vertical drawer behind a menu button on phones, an inline bar >= 640px.
// Fixture public/tips.json: 23 tips + 3 spoilers.

const nav = (page: Page) => page.getByRole("navigation", { name: "Main" });
const menuBtn = (page: Page) => page.getByRole("button", { name: "Open menu" });
const drawer = (page: Page) => page.getByRole("dialog", { name: "Menu" });

async function load(page: Page, path = "./") {
  await page.goto(path);
  await expect(page.getByRole("article").first()).toBeVisible();
}

const noOverflow = async (page: Page) =>
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
  ).toBe(0);

test.describe("phone (< 640px)", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) >= 640, "phone layout only");

  test("links sit in a collapsible vertical drawer", async ({ page }) => {
    await load(page);
    await expect(menuBtn(page)).toBeVisible();
    await expect(menuBtn(page)).toHaveAttribute("aria-expanded", "false");
    // Inline links are not shown on phones.
    await expect(nav(page).locator(".nav-links")).toBeHidden();
    await expect(drawer(page)).toHaveCount(0);
    await noOverflow(page);

    await menuBtn(page).click();
    await expect(menuBtn(page)).toHaveAttribute("aria-expanded", "true");
    await expect(drawer(page)).toBeVisible();
    const tips = drawer(page).getByRole("link", { name: "Tips 23" });
    const spoilers = drawer(page).getByRole("link", { name: "Spoilers 3" });
    await expect(tips).toHaveAttribute("aria-current", "page");
    await expect(spoilers).not.toHaveAttribute("aria-current", "page");
    await expect(tips).toBeFocused();
    // Measure once the slide-in has finished: drawer pinned to the left edge.
    await expect.poll(async () => (await drawer(page).boundingBox())!.x).toBe(0);
    // Stacked vertically, full drawer width, 44px+ tap targets, drawer pinned to the left edge.
    const a = (await tips.boundingBox())!;
    const b = (await spoilers.boundingBox())!;
    expect(b.y).toBeGreaterThanOrEqual(a.y + a.height - 1);
    expect(Math.abs(a.x - b.x)).toBeLessThan(1);
    expect(a.height).toBeGreaterThanOrEqual(44);
    const d = (await drawer(page).boundingBox())!;
    expect(d.height).toBeGreaterThanOrEqual(page.viewportSize()!.height - 1);
    await noOverflow(page);

    await spoilers.click();
    await expect(drawer(page)).toHaveCount(0);
    await expect(page).toHaveURL(/\/gta6-tips\/spoilers\/$/);
    await expect(page.getByRole("region", { name: "Spoilers" }).getByRole("article")).toHaveCount(3);

    await menuBtn(page).click();
    await expect(drawer(page).getByRole("link", { name: "Spoilers 3" })).toHaveAttribute("aria-current", "page");
  });

  test("Escape, the close button and the backdrop close it; focus returns; Tab stays inside", async ({ page }) => {
    await load(page);
    await menuBtn(page).click();
    await page.keyboard.press("Escape");
    await expect(drawer(page)).toHaveCount(0);
    await expect(menuBtn(page)).toBeFocused();

    await page.keyboard.press("Enter");
    await expect(drawer(page)).toBeVisible();
    // Focus starts on Tips; Tab order is Close → Tips → Spoilers and wraps at both ends.
    await expect(drawer(page).getByRole("link", { name: "Tips 23" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(drawer(page).getByRole("link", { name: "Spoilers 3" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(drawer(page).getByRole("button", { name: "Close menu" })).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(drawer(page).getByRole("link", { name: "Spoilers 3" })).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    await expect(drawer(page).getByRole("link", { name: "Tips 23" })).toBeFocused();

    await drawer(page).getByRole("button", { name: "Close menu" }).click();
    await expect(drawer(page)).toHaveCount(0);
    await expect(menuBtn(page)).toBeFocused();

    await menuBtn(page).click();
    const vw = page.viewportSize()!.width;
    await page.mouse.click(vw - 10, 400); // backdrop, right of the drawer
    await expect(drawer(page)).toHaveCount(0);
    await expect(menuBtn(page)).toBeFocused();
  });

  test("menu stays reachable after scrolling; page behind is inert while open", async ({ page }) => {
    await load(page);
    await page.evaluate(() => window.scrollTo(0, 3000));
    await expect(menuBtn(page)).toBeInViewport();
    await menuBtn(page).click();
    await expect(drawer(page)).toBeVisible();
    // Clicking empty drawer space then Tab must not reach the page behind.
    const d = (await drawer(page).boundingBox())!;
    await page.mouse.click(d.x + 40, d.y + d.height - 40);
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => !!document.activeElement?.closest("#nav-drawer"))).toBe(true);
    expect(await page.evaluate(() => !!document.querySelector("main")?.closest("[inert]"))).toBe(true);
    // Picking a link returns focus to the menu button and un-inerts the page.
    await drawer(page).getByRole("link", { name: "Spoilers 3" }).click();
    await expect(menuBtn(page)).toBeFocused();
    expect(await page.evaluate(() => !!document.querySelector("main")?.closest("[inert]"))).toBe(false);
  });

  test("page behind does not scroll while the drawer is open", async ({ page }) => {
    await load(page);
    await menuBtn(page).click();
    expect(await page.evaluate(() => getComputedStyle(document.body).overflow)).toBe("hidden");
    await page.keyboard.press("Escape");
    expect(await page.evaluate(() => getComputedStyle(document.body).overflow)).not.toBe("hidden");
  });

  test("growing to a wide screen closes the drawer", async ({ page }) => {
    await load(page);
    await menuBtn(page).click();
    await page.setViewportSize({ width: 1000, height: 800 });
    await expect(drawer(page)).toHaveCount(0);
    await expect(nav(page).getByRole("link", { name: "Spoilers 3" })).toBeVisible();
  });
});

test.describe("wide (>= 640px)", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) < 640, "wide layout only");

  test("inline nav bar at the top; no menu button", async ({ page }) => {
    await load(page);
    await expect(menuBtn(page)).toBeHidden();
    const bar = (await page.locator(".nav-bar").boundingBox())!;
    expect(bar.y).toBeLessThan(5);
    const tips = nav(page).getByRole("link", { name: "Tips 23" });
    const spoilers = nav(page).getByRole("link", { name: "Spoilers 3" });
    await expect(tips).toBeVisible();
    await expect(spoilers).toBeVisible();
    await expect(tips).toHaveAttribute("aria-current", "page");
    // Side by side on one row inside the bar.
    const a = (await tips.boundingBox())!;
    const b = (await spoilers.boundingBox())!;
    expect(Math.abs(a.y - b.y)).toBeLessThan(2);
    expect(b.x).toBeGreaterThan(a.x + a.width);
    expect(a.y).toBeGreaterThanOrEqual(bar.y);
    expect(a.y + a.height).toBeLessThanOrEqual(bar.y + bar.height + 1);
    await noOverflow(page);

    await spoilers.click();
    await expect(page).toHaveURL(/\/gta6-tips\/spoilers\/$/);
    await expect(spoilers).toHaveAttribute("aria-current", "page");
    await expect(tips).not.toHaveAttribute("aria-current", "page");
    await nav(page).getByRole("link", { name: "GTA 6 Tips" }).click();
    await expect(page).toHaveURL(/\/gta6-tips\/$/);
    await expect(tips).toHaveAttribute("aria-current", "page");
  });
});
