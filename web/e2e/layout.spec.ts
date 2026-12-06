import { expect, test, type Page } from "@playwright/test";

// Responsive layout. Fixture public/tips.json: 23 tips + 3 spoilers, 10 distinct source names.
// Phone/tablet (< 1024): single column, compact filter row.
// Desktop (>= 1024): wide page, sticky filter sidebar, 2-column card grid. No stats strip anywhere
// (its numbers repeated the nav and footer); a "new since your last visit" line instead.

async function load(page: Page, path = "./") {
  await page.goto(path);
  await expect(page.getByRole("article").first()).toBeVisible();
}
/** Sort below 1024px is a "Sort: <current>" menu; on desktop the sidebar's segmented buttons. */
async function pickSort(page: Page, label: "Newest" | "Most confirmed") {
  if (page.viewportSize()!.width >= 1024) {
    await page.getByRole("group", { name: "Sort" }).getByRole("button", { name: label }).click();
    return;
  }
  await page.getByRole("button", { name: /^Sort:/ }).click();
  await page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio", { name: label }).click();
}
const box = async (page: Page, sel: string) => (await page.locator(sel).first().boundingBox())!;
const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("phone: single column, no sidebar labels", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 640, "phone only");
  await load(page);
  await expect(page.locator(".ctl-label").first()).toBeHidden();
  const a = await box(page, "article:nth-of-type(1)");
  const b = await box(page, "article:nth-of-type(2)");
  expect(b.y).toBeGreaterThan(a.y + a.height - 1);
  expect(await overflow(page)).toBe(0);
});

test("phone: search collapses to an icon; Category is a multi-select menu", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 640, "phone only");
  await load(page);
  const icon = page.getByRole("button", { name: "Search", exact: true });
  const field = page.getByRole("searchbox", { name: "Search tips" });
  await expect(field).toBeHidden();
  await expect(icon).toHaveAttribute("aria-expanded", "false");
  await icon.click();
  await expect(field).toBeVisible();
  await expect(field).toBeFocused();
  // Open search takes the first line; Category and Sort stay usable on the line below.
  await expect(page.getByRole("button", { name: /^Category/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Sort:/ })).toBeVisible();
  const fb = (await field.boundingBox())!;
  expect((await page.getByRole("button", { name: /^Category/ }).boundingBox())!.y).toBeGreaterThan(fb.y + fb.height - 1);
  await field.fill("cockpit");
  await expect(page.getByTestId("tip-count")).toHaveText("1 tip");
  // iOS zooms into text fields under 16px (the menus are buttons, so they can be small type).
  expect(parseFloat(await field.evaluate((e) => getComputedStyle(e).fontSize))).toBeGreaterThanOrEqual(16);
  await expect(page.locator("select")).toHaveCount(0);
  await page.getByRole("button", { name: "Close search" }).click();
  await expect(field).toBeHidden();
  await expect(icon).toBeFocused();
  await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
  await expect(icon).toHaveAttribute("aria-expanded", "false");
  await icon.click();
  await field.press("Escape");
  await expect(field).toBeHidden();

  const menu = page.getByRole("button", { name: /^Category/ });
  await menu.click();
  await expect(menu).toHaveAttribute("aria-expanded", "true");
  const panel = page.getByRole("group", { name: "Category" });
  await panel.getByRole("checkbox", { name: "Money", exact: true }).check();
  await panel.getByRole("checkbox", { name: "Glitches", exact: true }).check();
  await expect(page.getByTestId("tip-count")).toHaveText("5 tips"); // 3 + 2
  await expect(menu).toHaveAccessibleName(/Category\s*·\s*2/);
  // Panel fits the screen; tapping outside closes it, choices stay.
  const pb = (await panel.boundingBox())!;
  expect(pb.x).toBeGreaterThanOrEqual(0);
  expect(pb.x + pb.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await page.mouse.click(350, 700);
  await expect(panel).toHaveCount(0);
  await expect(page.getByTestId("tip-count")).toHaveText("5 tips");
  await menu.click();
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
  await page.getByRole("button", { name: "Done" }).click();
  await expect(menu).toBeFocused();
  // Tabbing out of an open menu closes it.
  await menu.click();
  await page.getByRole("button", { name: "Done" }).focus();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("group", { name: "Category" })).toHaveCount(0);
  expect(await overflow(page)).toBe(0);
});

test("an active search stays visible when the screen narrows", async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 820 });
  await load(page);
  await page.getByRole("searchbox", { name: "Search tips" }).fill("cockpit");
  await page.setViewportSize({ width: 820, height: 1180 });
  await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeVisible();
  await expect(page.getByRole("searchbox", { name: "Search tips" })).toHaveValue("cockpit");
});

test("newest list has day headers; cards are solid; Most confirmed has no headers", async ({ page }) => {
  await load(page);
  // Fixture: regular tips on 3 days (5 on 11-18, 7 on 11-17, 11 on 11-16).
  const heads = page.locator(".day-head");
  await expect(heads).toHaveCount(3);
  for (const h of await heads.all()) expect((await h.textContent())!.length).toBeGreaterThan(0);
  // Each header comes before its day's cards.
  const firstHead = (await heads.nth(0).boundingBox())!;
  const firstCard = (await page.getByRole("article").first().boundingBox())!;
  expect(firstCard.y).toBeGreaterThan(firstHead.y);
  const bg = await page.getByRole("article").first().evaluate((e) => getComputedStyle(e).backgroundColor);
  expect(bg).not.toBe("rgba(0, 0, 0, 0)");
  await pickSort(page, "Most confirmed");
  await expect(heads).toHaveCount(0);
});

test("phone: active categories show as removable chips under the bar", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 1024, "compact controls only");
  await load(page);
  const active = page.getByRole("group", { name: "Active filters" });
  await expect(active).toHaveCount(0);
  const menu = page.getByRole("button", { name: /^Category/ });
  await menu.click();
  const panel = page.getByRole("group", { name: "Category" });
  await panel.getByRole("checkbox", { name: "Combat", exact: true }).check();
  await panel.getByRole("checkbox", { name: "Driving", exact: true }).check();
  await page.keyboard.press("Escape");
  await expect(active.getByRole("button", { name: /^Remove / })).toHaveCount(2);
  await expect(page.getByTestId("tip-count")).toHaveText("8 tips");
  await active.getByRole("button", { name: "Remove Combat" }).click();
  await expect(page.getByTestId("tip-count")).toHaveText("4 tips");
  await expect(menu).toHaveAccessibleName(/Category\s*·\s*1/);
  await active.getByRole("button", { name: "Clear all" }).click();
  await expect(active).toHaveCount(0);
  await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
  expect(await overflow(page)).toBe(0);
});

test.describe("filter bar hides on scroll down, returns on scroll up", () => {
  const bar = (page: Page) => page.getByRole("complementary", { name: "Filters" });
  const scroll = async (page: Page, dy: number) => {
    await page.evaluate((d) => window.scrollBy(0, d), dy);
    await page.waitForTimeout(300); // let the 220ms slide finish
  };

  test("phone/tablet behaviour", async ({ page }) => {
    test.skip(page.viewportSize()!.width >= 1024, "compact layout only");
    await load(page);
    // Near the top it is always shown, even after a small scroll down.
    await scroll(page, 40);
    await expect(bar(page)).toBeVisible();
    // Further down: scrolling down hides it under the nav bar.
    await scroll(page, 900);
    await expect(bar(page)).toBeHidden();
    await expect(page.getByRole("button", { name: "Search", exact: true })).toBeHidden();
    await expect(page.locator(".nav-bar")).toBeVisible(); // the nav stays
    // Any scroll up brings it back, pinned right under the nav.
    await scroll(page, -60);
    await expect(bar(page)).toBeVisible();
    const nav = (await page.locator(".nav-bar").boundingBox())!;
    await expect.poll(async () => Math.abs((await bar(page).boundingBox())!.y - (nav.y + nav.height))).toBeLessThanOrEqual(1);
    // ...and stays while scrolling further up.
    await scroll(page, -60);
    await expect(bar(page)).toBeVisible();
    // Never hides while in use: the Category menu open, or search focused.
    await page.getByRole("button", { name: /^Category/ }).click();
    await scroll(page, 300);
    await expect(page.getByRole("group", { name: "Category" })).toBeVisible();
    await expect(bar(page)).toBeVisible();
    // Closing it by tap leaves focus on the button, which must not pin the bar.
    await page.getByRole("button", { name: "Done" }).click();
    await scroll(page, 300);
    await expect(bar(page)).toBeHidden();
    await scroll(page, -60);
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeFocused();
    await scroll(page, 400);
    await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeVisible();
    // After closing search by tap, scrolling down hides the bar again.
    await page.getByRole("button", { name: "Close search" }).click();
    await scroll(page, 400);
    await expect(bar(page)).toBeHidden();
    await scroll(page, -60);
    // Back at the very top: shown.
    await page.keyboard.press("Escape");
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    await expect(bar(page)).toBeVisible();
    expect(await overflow(page)).toBe(0);
  });

  test("desktop sidebar never hides", async ({ page }) => {
    test.skip(page.viewportSize()!.width < 1024, "desktop only");
    await load(page);
    await scroll(page, 900);
    await expect(bar(page)).toBeVisible();
    await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeInViewport();
  });
});

test("phone: Category and Sort are bold mono type (no box, no fill), active Category marked in red", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 1024, "compact controls only");
  await load(page);
  const cat = page.getByRole("button", { name: /^Category/ });
  const sort = page.getByRole("button", { name: /^Sort:/ });
  for (const el of [cat, sort]) {
    const st = await el.evaluate((e) => {
      const cs = getComputedStyle(e);
      return {
        border: cs.borderTopWidth,
        radius: cs.borderTopLeftRadius,
        bg: cs.backgroundColor,
        font: cs.fontFamily,
        transform: cs.textTransform,
        height: e.getBoundingClientRect().height,
        weight: cs.fontWeight,
        size: parseFloat(cs.fontSize),
        color: cs.color,
        ink: getComputedStyle(document.body).color,
      };
    });
    // Legible: bold, at least 12px, full ink (thin small Courier was hard to read on a phone).
    expect(st.weight).toBe("700");
    expect(st.size).toBeGreaterThanOrEqual(12);
    expect(st.color).toBe(st.ink);
    expect(st.border).toBe("0px");
    expect(st.radius).toBe("0px");
    expect(st.bg).toBe("rgba(0, 0, 0, 0)");
    expect(st.font).toContain("Courier");
    expect(st.transform).toBe("uppercase");
    expect(st.height).toBeGreaterThanOrEqual(44);
  }
  // Same row, Category on the left and Sort on the right.
  const cb = (await cat.boundingBox())!;
  const sb = (await sort.boundingBox())!;
  expect(Math.abs(cb.y - sb.y)).toBeLessThan(2);
  expect(sb.x).toBeGreaterThan(cb.x + cb.width);
  // Sort is a menu, not the phone's native dropdown; picking closes it and returns focus.
  await sort.click();
  const radios = page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio");
  await expect(radios).toHaveCount(2);
  await expect(radios.nth(0)).toBeChecked();
  await radios.nth(1).click(); // picking closes the panel, so click (check() would re-verify a detached radio)
  await expect(page.getByRole("radiogroup", { name: "Sort" })).toHaveCount(0);
  await expect(sort).toHaveAccessibleName(/Sort:\s*Most confirmed/);
  await expect(sort).toBeFocused();
  // Re-picking the current sort also closes it (no change event fires).
  await sort.click();
  await page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio", { name: "Most confirmed" }).click();
  await expect(page.getByRole("radiogroup", { name: "Sort" })).toHaveCount(0);
  await expect(sort).toBeFocused();
  // Active Category: red underline + "· N" count (everything is bold now).
  await cat.click();
  await page.getByRole("group", { name: "Category" }).getByRole("checkbox", { name: "Money", exact: true }).check();
  await page.getByRole("button", { name: "Done" }).click();
  const shadow = await cat.evaluate((e) => getComputedStyle(e).boxShadow);
  const link = await page.evaluate(() => {
    const p = document.createElement("i");
    p.style.color = "var(--link)";
    document.body.append(p);
    const c = getComputedStyle(p).color;
    p.remove();
    return c;
  });
  expect(shadow).toContain(link);
  expect(await overflow(page)).toBe(0);
});

for (const width of [320, 340, 360, 374, 375, 390, 400, 414]) test(`${width}px phones: the filter row fits with categories + sources + Most confirmed`, async ({ page }) => {
  await page.setViewportSize({ width, height: 700 });
  await load(page);
  await page.getByRole("button", { name: /^Category/ }).click();
  for (const c of ["Money", "Combat", "Driving", "Exploration", "Settings & Performance", "Glitches", "General Advice"])
    await page.getByRole("group", { name: "Category" }).getByRole("checkbox", { name: c, exact: true }).check();
  await page.getByRole("button", { name: "Done" }).click();
  // Widest real state: counts on both Category and Source.
  await page.getByRole("button", { name: /^Source/ }).click();
  for (const s of ["Reddit", "News & guides", "YouTube"])
    await page.getByRole("group", { name: "Source" }).getByRole("checkbox", { name: s }).check();
  await page.getByRole("button", { name: "Done" }).click();
  // Still legible here: bold, >= 12px.
  for (const sel of [".sort-menu .menu-btn", ".category-menu .menu-btn", ".source-menu .menu-btn"]) {
    expect(parseFloat(await page.locator(sel).evaluate((e) => getComputedStyle(e).fontSize))).toBeGreaterThanOrEqual(12);
  }
  // Phones show just "SORT"; the full "Sort: <value>" is the button's accessible name.
  await page.getByRole("button", { name: /^Sort:/ }).click();
  // The open panel fits on screen too.
  const panel = (await page.getByRole("radiogroup", { name: "Sort" }).boundingBox())!;
  expect(panel.x).toBeGreaterThanOrEqual(0);
  expect(panel.x + panel.width).toBeLessThanOrEqual(width);
  expect(await overflow(page)).toBe(0);
  await page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio", { name: "Most confirmed" }).click();
  expect(await overflow(page)).toBe(0);
  const row = (await box(page, ".controls-row"));
  for (const sel of [".category-menu .menu-btn", ".source-menu .menu-btn", ".sort-menu .menu-btn"]) {
    const b = (await page.locator(sel).boundingBox())!;
    expect(b.x + b.width, sel).toBeLessThanOrEqual(row.x + row.width + 1);
  }
  // Category and Source still read as active (underline) even if the count is visually hidden.
  for (const sel of [".category-menu .menu-btn", ".source-menu .menu-btn"])
    expect(await page.locator(sel).evaluate((e) => getComputedStyle(e).boxShadow), sel).not.toBe("none");
  await expect(page.getByRole("button", { name: /^Category/ })).toHaveAccessibleName(/Category\s*·\s*7/);
});

test("pinned filter bar shows one line under it, not two", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 1024, "compact controls only");
  await load(page);
  await page.evaluate(() => window.scrollTo(0, 1500));
  await page.evaluate(() => window.scrollBy(0, -100)); // scroll up so the bar is shown
  await expect(page.locator(".sticky-bar")).toHaveAttribute("data-stuck", "true");
  const rowBorder = await page.locator(".controls-row").evaluate((e) => getComputedStyle(e).borderBottomColor);
  expect(rowBorder).toBe("rgba(0, 0, 0, 0)");
});

// Fixture (non-spoiler): 13 tips have a Reddit source, 12 a news/guide source, 4 YouTube.
test.describe("source filter", () => {
  test("phones: Source menu, removable chip, matching source listed first, compact Sort", async ({ page }) => {
    test.skip(page.viewportSize()!.width >= 640, "phone layout");
    await load(page);
    const menu = page.getByRole("button", { name: /^Source/ });
    await menu.click();
    const panel = page.getByRole("group", { name: "Source" });
    await expect(panel.getByRole("checkbox")).toHaveCount(3);
    for (const [i, n] of ["Reddit", "News & guides", "YouTube"].entries())
      await expect(panel.getByRole("checkbox").nth(i)).toHaveAccessibleName(n);
    // Panel spans the row, inside the screen.
    const pb = (await panel.boundingBox())!;
    expect(pb.x).toBeGreaterThanOrEqual(0);
    expect(pb.x + pb.width).toBeLessThanOrEqual(page.viewportSize()!.width);
    await panel.getByRole("checkbox", { name: "YouTube" }).check();
    await page.getByRole("button", { name: "Done" }).click();
    await expect(page.getByTestId("tip-count")).toHaveText("4 tips");
    await expect(menu).toHaveAccessibleName(/Source\s*·\s*1/);
    // Every shown tip leads with a YouTube source.
    for (const a of await page.locator(".tip-meta .sources a").all()) {
      // only the first source link per card is shown; it must be a YouTube one
      expect(await a.getAttribute("href")).toMatch(/youtu/);
    }
    // Remove via the chip.
    await page.getByRole("group", { name: "Active filters" }).getByRole("button", { name: "Remove YouTube" }).click();
    await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
    // Sort shows just "SORT" here but keeps the full name; red underline when not Newest.
    const sort = page.getByRole("button", { name: /^Sort:/ });
    await expect(sort).toHaveAccessibleName("Sort: Newest");
    // Only "SORT" is visible; the value is visually hidden (1px clip), still in the name.
    expect((await sort.locator(".menu-val").boundingBox())!.width).toBeLessThanOrEqual(1);
    expect((await sort.locator(".menu-key").boundingBox())!.width).toBeGreaterThan(20);
    expect(await sort.evaluate((e) => getComputedStyle(e).boxShadow)).toBe("none");
    await sort.click();
    await page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio", { name: "Most confirmed" }).click();
    await expect(sort).toHaveAccessibleName("Sort: Most confirmed");
    expect(await sort.evaluate((e) => getComputedStyle(e).boxShadow)).not.toBe("none");
    expect(await overflow(page)).toBe(0);
  });

  test("desktop: Source list with counts that cross-filter with Category", async ({ page }) => {
    test.skip(page.viewportSize()!.width < 1024, "desktop sidebar");
    await load(page);
    const src = page.getByRole("group", { name: "Source" });
    const cat = page.getByRole("group", { name: "Category" });
    for (const [i, n] of ["All", "Reddit", "News & guides", "YouTube"].entries())
      await expect(src.getByRole("button").nth(i)).toHaveAccessibleName(n);
    await expect(src.getByRole("button", { name: "Reddit" }).locator(".chip-count")).toHaveText("13");
    await expect(src.getByRole("button", { name: "YouTube" }).locator(".chip-count")).toHaveText("4");
    await src.getByRole("button", { name: "Reddit" }).click();
    await expect(page.getByTestId("tip-count")).toHaveText("13 tips");
    // Category counts now count Reddit tips only.
    await expect(cat.getByRole("button", { name: "All", exact: true }).locator(".chip-count")).toHaveText("13");
    // Multi-select within Source.
    await src.getByRole("button", { name: "YouTube" }).click();
    await expect(page.getByTestId("tip-count")).toHaveText("14 tips"); // Reddit or YouTube
    await src.getByRole("button", { name: "All" }).click();
    await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
    // Other direction: picking a category recounts the sources.
    await cat.getByRole("button", { name: "Combat", exact: true }).click();
    await expect(src.getByRole("button", { name: "All" }).locator(".chip-count")).toHaveText("4");
  });
});

test("nav icons have no boundary box", async ({ page }) => {
  await load(page);
  for (const sel of [".theme-toggle", ".nav-bar .nav-icon-btn"]) {
    const el = page.locator(sel).first();
    if (!(await el.isVisible())) continue;
    expect(await el.evaluate((e) => getComputedStyle(e).borderTopWidth)).toBe("0px");
  }
});

test("tablet: single column", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1000 });
  await load(page);
  const arts = page.getByRole("region", { name: "Tips" }).getByRole("article");
  const a = (await arts.nth(0).boundingBox())!;
  const b = (await arts.nth(1).boundingBox())!;
  expect(b.y).toBeGreaterThan(a.y + a.height - 1);
  expect(await overflow(page)).toBe(0);
});

test("1024px: no horizontal scroll", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await load(page);
  expect(await overflow(page)).toBe(0);
});

test("no stats strip at any width (its numbers repeated the nav and footer)", async ({ page }) => {
  await load(page);
  await expect(page.locator(".stats")).toHaveCount(0);
  await expect(page.getByRole("definition")).toHaveCount(0);
});

test.describe("new since your last visit (per device)", () => {
  const line = (page: Page) => page.locator(".whats-new");
  const seed = (page: Page, value: string) =>
    page.addInitScript((v) => {
      if (!sessionStorage.getItem("seeded")) {
        localStorage.setItem("gta6tips.lastVisit", v);
        sessionStorage.setItem("seeded", "1");
      }
    }, value);

  test("returning visitor: count, tap jumps to the first new tip even when filtered out", async ({ page }) => {
    await seed(page, "2026-11-16T12:00:00Z"); // 12 regular tips are newer than this
    await load(page);
    await expect(line(page)).toHaveText(/12 new since your last visit/);
    // Filter so the first new tip is hidden, then jump.
    const search = page.getByRole("searchbox", { name: "Search tips" });
    if (!(await search.isVisible())) await page.getByRole("button", { name: "Search", exact: true }).click();
    await search.fill("cockpit zzz");
    await expect(page.getByText("No tips match", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /12 new since your last visit/ }).click();
    // Newest first: ties on 11-18 sort by title, so "Airliners are flyable" leads.
    const first = page.locator("article#t-88098d40[data-highlight]");
    await expect(first).toHaveCount(1);
    await expect(first).toBeInViewport();
    await expect(page.locator("article[data-highlight]")).toHaveCount(1);
    await expect(page.getByTestId("tip-count")).toHaveText("23 tips");
    // Same device, right after: nothing new.
    await page.reload();
    await expect(page.getByRole("article").first()).toBeVisible();
    await expect(line(page)).toHaveText("Nothing new since your last visit");
    await expect(page.getByRole("button", { name: /new since your last visit/ })).toHaveCount(0);
  });

  test("jump follows the current sort (Most confirmed) when filters hide every new tip", async ({ page }) => {
    await seed(page, "2026-11-16T12:00:00Z");
    await load(page);
    await pickSort(page, "Most confirmed");
    const search = page.getByRole("searchbox", { name: "Search tips" });
    if (!(await search.isVisible())) await page.getByRole("button", { name: "Search", exact: true }).click();
    await search.fill("cockpit zzz");
    await page.getByRole("button", { name: /12 new since your last visit/ }).click();
    // The new tip with the most sources.
    await expect(page.locator("article#t-f701a10e[data-highlight]")).toBeInViewport();
  });

  test("first visit on a device: tips from the last day", async ({ page }) => {
    await load(page);
    await expect(line(page)).toHaveText(/5 added in the last day/);
  });

  test("spoilers page counts its own new items", async ({ page }) => {
    await seed(page, "2026-11-16T12:00:00Z");
    await load(page, "./spoilers/");
    await expect(line(page)).toHaveText(/2 new since your last visit/);
  });
});

test.describe("desktop", () => {
  test.skip(({ viewport }) => (viewport?.width ?? 0) < 1024, "desktop only");

  test("uses the width: sidebar + two card columns", async ({ page }) => {
    await load(page);
    const vw = page.viewportSize()!.width;
    const pageBox = await box(page, ".page");
    expect(pageBox.width).toBeGreaterThan(Math.min(vw, 1248) - 2);

    // Sidebar on the left of the list.
    const side = await box(page, "aside[aria-label='Filters']");
    const list = await box(page, "main");
    expect(side.x + side.width).toBeLessThan(list.x);
    expect(Math.abs(side.y - list.y)).toBeLessThan(2);
    await expect(page.locator(".ctl-label")).toHaveText(["Search", "Sort", "Category", "Source"]);

    // Two columns of cards: first two cards side by side, same width, aligned tops.
    const arts = page.getByRole("region", { name: "Tips" }).getByRole("article");
    const a = (await arts.nth(0).boundingBox())!;
    const b = (await arts.nth(1).boundingBox())!;
    const c = (await arts.nth(2).boundingBox())!;
    expect(Math.abs(a.y - b.y)).toBeLessThan(1);
    expect(b.x).toBeGreaterThan(a.x + a.width);
    expect(Math.abs(a.width - b.width)).toBeLessThan(1);
    expect(Math.abs(c.x - a.x)).toBeLessThan(1);
    expect(c.y).toBeGreaterThan(a.y + a.height);
    // Cards are opaque panels with a border.
    const cs = await arts.nth(0).evaluate((e) => {
      const s = getComputedStyle(e);
      return { bg: s.backgroundColor, border: s.borderTopWidth };
    });
    expect(cs.bg).not.toBe("rgba(0, 0, 0, 0)");
    expect(cs.border).toBe("1px");
    expect(await overflow(page)).toBe(0);
  });

  test("category list shows counts, stays in view while scrolling, and filters", async ({ page }) => {
    await load(page);
    const group = page.getByRole("group", { name: "Category" });
    const combat = group.getByRole("button", { name: "Combat", exact: true });
    await expect(combat.locator(".chip-count")).toHaveText("4");
    await expect(group.getByRole("button", { name: "All", exact: true }).locator(".chip-count")).toHaveText("23");
    // Vertical list.
    const all = (await group.getByRole("button").nth(0).boundingBox())!;
    const money = (await group.getByRole("button").nth(1).boundingBox())!;
    expect(money.y).toBeGreaterThan(all.y + all.height - 1);
    expect(Math.abs(money.x - all.x)).toBeLessThan(1);

    await page.evaluate(() => window.scrollTo(0, 2000));
    await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeInViewport();
    const navBottom = (await box(page, ".nav-bar")).y + (await box(page, ".nav-bar")).height;
    expect((await box(page, "aside[aria-label='Filters']")).y).toBeGreaterThanOrEqual(navBottom);

    await combat.click();
    await expect(page.getByTestId("tip-count")).toHaveText("4 tips");
    // Search narrows the counts too.
    await page.getByRole("searchbox", { name: "Search tips" }).fill("gamespot");
    await expect(group.getByRole("button", { name: "All", exact: true }).locator(".chip-count")).toHaveText("10");
  });

  test("adjacent selected categories stay separate rows (both themes)", async ({ page }) => {
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await load(page);
      const group = page.getByRole("group", { name: "Category" });
      const combat = group.getByRole("button", { name: "Combat", exact: true });
      const driving = group.getByRole("button", { name: "Driving", exact: true });
      await combat.click();
      await driving.click();
      await expect(combat).toHaveAttribute("aria-pressed", "true");
      await expect(driving).toHaveAttribute("aria-pressed", "true");
      const st = await combat.evaluate((e) => {
        const cs = getComputedStyle(e);
        return { bg: cs.backgroundColor, divider: cs.borderBottomColor, ink: getComputedStyle(document.body).color };
      });
      // The divider under a selected row must differ from its fill, and the fill is a tint, not solid ink.
      expect(st.divider).not.toBe(st.bg);
      expect(st.bg).not.toBe(st.ink);
      // Visible check mark on each selected row (hidden from the accessible name).
      await expect(combat.locator(".chip-check")).toBeVisible();
      await expect(combat).toHaveAccessibleName("Combat");
      await expect(page.getByTestId("tip-count")).toHaveText("8 tips");
    }
  });

  test("spoilers page: same grid, empty categories dimmed, still redacted", async ({ page }) => {
    await load(page, "./spoilers/");
    const arts = page.getByRole("region", { name: "Spoilers" }).getByRole("article");
    await expect(arts).toHaveCount(3);
    // The 3 fixture spoilers are on 3 different days: day headers split them under Newest.
    await expect(page.locator(".day-head")).toHaveCount(3);
    // Without day headers (Most confirmed) they sit side by side in the grid.
    await page.getByRole("group", { name: "Sort" }).getByRole("button", { name: "Most confirmed" }).click();
    await expect(page.locator(".day-head")).toHaveCount(0);
    const a = (await arts.nth(0).boundingBox())!;
    const b = (await arts.nth(1).boundingBox())!;
    expect(Math.abs(a.y - b.y)).toBeLessThan(1);
    const money = page.getByRole("group", { name: "Category" }).getByRole("button", { name: "Money", exact: true });
    await expect(money).toHaveAttribute("data-empty", "");
    // Only the zero count is faded; the label keeps full contrast.
    expect(Number(await money.evaluate((e) => getComputedStyle(e).opacity))).toBe(1);
    expect(Number(await money.locator(".chip-count").evaluate((e) => getComputedStyle(e).opacity))).toBeLessThan(0.6);
    await expect(page.getByText("[redacted]")).toHaveCount(3);
    expect(await page.evaluate(() => document.body.innerText)).not.toContain("Mandy");
  });
});
