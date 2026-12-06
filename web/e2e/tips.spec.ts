import { expect, test, type Page } from "@playwright/test";

// Expected values are literals taken from the dev fixture public/tips.json
// (26 tips: 23 regular + 3 spoilers; updated 2026-11-18T11:12:00Z).

const tipRows = (page: Page) => page.getByRole("region", { name: "Tips" }).getByRole("article");
const titles = (page: Page) => tipRows(page).getByRole("heading", { level: 3 });
const footerCount = (page: Page) => page.getByTestId("tip-count");

const spoilerSection = (page: Page) => page.getByRole("region", { name: "Spoilers" });
/** Desktop (>= 1024px) shows the sidebar; narrower screens use the compact controls bar. */
const wide = (page: Page) => page.viewportSize()!.width >= 1024;
/** The search field; below 1024px it hides behind a search icon until opened. */
async function searchBox(page: Page) {
  const box = page.getByRole("searchbox", { name: "Search tips" });
  if (!wide(page) && !(await box.isVisible())) await page.getByRole("button", { name: "Search", exact: true }).click();
  return box;
}
/** Toggles one category: the sidebar list on desktop, a checkbox in the Category menu below 1024px. */
async function pickCategory(page: Page, label: string) {
  if (wide(page)) {
    await page.getByRole("group", { name: "Category" }).getByRole("button", { name: label, exact: true }).click();
    return;
  }
  const menu = page.getByRole("button", { name: /^Category/ });
  if ((await menu.getAttribute("aria-expanded")) !== "true") await menu.click();
  await page.getByRole("group", { name: "Category" }).getByRole("checkbox", { name: label, exact: true }).click();
  await page.keyboard.press("Escape");
}
async function clearCategories(page: Page) {
  if (wide(page)) {
    await page.getByRole("group", { name: "Category" }).getByRole("button", { name: "All", exact: true }).click();
    return;
  }
  await page.getByRole("button", { name: /^Category/ }).click();
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await page.keyboard.press("Escape");
}
async function setSort(page: Page, label: "Newest" | "Most confirmed") {
  if (wide(page)) await page.getByRole("group", { name: "Sort" }).getByRole("button", { name: label }).click();
  else {
    // Phones/tablets: a "Sort: <current>" text menu with a radio panel (closes on pick).
    await page.getByRole("button", { name: /^Sort:/ }).click();
    await page.getByRole("radiogroup", { name: "Sort" }).getByRole("radio", { name: label }).click();
  }
}

/** Follows a main-nav link: phones open the menu drawer first, wider screens use the bar. */
async function navTo(page: Page, name: "Tips" | "Spoilers") {
  if (page.viewportSize()!.width < 640) await page.getByRole("button", { name: "Open menu" }).click();
  const scope = page.viewportSize()!.width < 640 ? page.getByRole("dialog", { name: "Menu" }) : page.getByRole("navigation", { name: "Main" });
  await scope.getByRole("link", { name: new RegExp(`^${name}\\b`) }).click();
}

async function load(page: Page, path = "./") {
  await page.goto(path);
  await expect(page.getByRole("article").first()).toBeVisible();
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`C5 layout (${scheme})`, () => {
    test.use({ colorScheme: scheme });

    test("masthead, controls, rows and footer in the zine look, no horizontal scroll", async ({ page }) => {
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await load(page);

      // The site name lives in the nav bar only; the page heading names the page.
      await expect(page.getByRole("heading", { level: 1, name: "Tips", exact: true })).toBeVisible();
      await expect(page.getByText("GTA 6 Tips", { exact: true })).toHaveCount(1);
      await expect(page.getByText(/^Last updated /)).toBeVisible();
      await expect(page.getByRole("banner").locator("time[datetime='2026-11-18T11:12:00Z']")).toBeVisible();
      const LABELS = ["Money", "Combat", "Driving", "Exploration", "Settings & Performance", "Glitches", "General Advice"];
      if (wide(page)) {
        await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeVisible();
        const chips = page.getByRole("group", { name: "Category" }).getByRole("button");
        await expect(chips.locator(".chip-label")).toHaveText(["All", ...LABELS]);
        await expect(chips.first()).toHaveAttribute("aria-pressed", "true");
      } else {
        // Compact row: a search icon (field collapsed) and one multi-select Category menu.
        await expect(page.getByRole("button", { name: "Search", exact: true })).toBeVisible();
        await expect(page.getByRole("searchbox", { name: "Search tips" })).toBeHidden();
        for (const g of await page.locator(".chips").all()) await expect(g).toBeHidden();
        await page.getByRole("button", { name: "Category", exact: true }).click();
        const boxes = page.getByRole("group", { name: "Category" }).getByRole("checkbox");
        await expect(boxes).toHaveCount(7);
        for (const [i, l] of LABELS.entries()) {
          await expect(boxes.nth(i)).toHaveAccessibleName(l);
          await expect(boxes.nth(i)).not.toBeChecked();
        }
        await page.keyboard.press("Escape");
      }
      if (wide(page)) {
        const sort = page.getByRole("group", { name: "Sort" });
        await expect(sort.getByRole("button", { name: "Newest" })).toHaveAttribute("aria-pressed", "true");
        await expect(sort.getByRole("button", { name: "Most confirmed" })).toHaveAttribute("aria-pressed", "false");
      } else {
        // Phones/tablets: one compact "Sort: Newest" menu instead of two buttons.
        await expect(page.getByRole("button", { name: /^Sort:/ })).toHaveAccessibleName(/Sort:\s*Newest/);
        await expect(page.getByRole("group", { name: "Sort" })).toBeHidden();
      }
      // No share buttons any more; sources sit in the meta line next to the date.
      await expect(page.getByRole("button", { name: /^Share/ })).toHaveCount(0);

      await expect(tipRows(page)).toHaveCount(23);
      // Spoilers live on their own page; the list only links to it.
      await expect(page.getByRole("heading", { level: 2, name: "Spoilers" })).toHaveCount(0);
      await expect(page.getByText("[redacted]")).toHaveCount(0);
      await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
      await expect(page.getByTestId("colophon-count")).toHaveText("23 tips · updated regularly");

      // Unverified tips carry a marker; confirmed ones don't.
      const row = (title: string) =>
        tipRows(page).filter({ has: page.getByRole("heading", { level: 3, name: title, exact: true }) });
      await expect(row("Airliners are flyable").getByText("unverified", { exact: true })).toBeVisible();
      await expect(row("Bigfoot sightings in Vice City").getByText("unverified", { exact: true })).toBeVisible();
      await expect(row("Rob low-security shops first").getByText("unverified", { exact: true })).toHaveCount(0);
      // Sources: first name, then "(+N)" for the rest, inside the meta line.
      await expect(row("Focus Mode slows time").locator(".tip-meta .sources")).toHaveText("GameSpot (+4)");

      // Newest first: dates never increase down the list.
      const dates = await tipRows(page).locator("time").evaluateAll((els) => els.map((e) => e.getAttribute("datetime")!));
      expect(dates[0]).toBe("2026-11-18T11:12:00Z");
      expect(dates.at(-1)).toBe("2026-11-16T11:06:00Z");
      expect([...dates].sort().reverse()).toEqual(dates);

      // Zine look: serif body, mono meta, paper/ink colours per scheme.
      const look = await page.evaluate(() => {
        const cs = (sel: string) => getComputedStyle(document.querySelector(sel)!);
        return {
          bg: getComputedStyle(document.body).backgroundColor,
          body: cs(".tip-body").fontFamily,
          bodySize: parseFloat(cs(".tip-body").fontSize),
          meta: cs(".tip-meta").fontFamily,
          ink: cs(".tip-body").color,
          measure: document.querySelector(".tip-body")!.getBoundingClientRect().width,
        };
      });
      expect(look.body).toContain("Georgia");
      expect(look.meta).toContain("Courier");
      expect(look.bodySize).toBeGreaterThanOrEqual(16);
      expect(look.bg).toBe(scheme === "light" ? "rgb(244, 241, 234)" : "rgb(22, 21, 20)");
      expect(look.ink).toBe(scheme === "light" ? "rgb(27, 27, 27)" : "rgb(233, 229, 220)");
      expect(look.measure).toBeLessThanOrEqual(720); // readable line length (desktop: card column)

      // No horizontal page scroll, also after scrolling to the bottom.
      for (const y of [0, 100000]) {
        await page.evaluate((y) => window.scrollTo(0, y), y);
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        );
        expect(overflow).toBeLessThanOrEqual(0);
      }
      expect(errors).toEqual([]);
    });
  });
}

test("C5 sticky compact header appears after scrolling (phone/tablet; desktop uses the sidebar)", async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 1024, "desktop layout has a sticky sidebar instead");
  await load(page);
  const bar = page.locator(".sticky-bar");
  await expect(bar).not.toHaveAttribute("data-stuck");
  // Just past the point where the controls pin under the nav: they must already be opaque.
  const navH = await page.locator(".nav-bar").evaluate((e) => e.getBoundingClientRect().height);
  const pinAt = await bar.evaluate((e) => e.getBoundingClientRect().top + window.scrollY);
  await page.evaluate((y) => window.scrollTo(0, y), pinAt - navH + 8);
  await expect(bar).toHaveAttribute("data-stuck", "true");
  expect(await bar.evaluate((e) => getComputedStyle(e).backgroundColor)).not.toBe("rgba(0, 0, 0, 0)");
  // Nav buttons fit the bar's content box (height minus padding and bottom rule).
  const inner = await page.locator(".nav-bar").evaluate((e) => {
    const cs = getComputedStyle(e);
    return e.getBoundingClientRect().height - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) - parseFloat(cs.borderBottomWidth);
  });
  const btn = (await page.locator(".theme-toggle").boundingBox())!;
  expect(btn.height).toBeLessThanOrEqual(inner + 0.01);
  await page.evaluate(() => window.scrollTo(0, 1500));
  await expect(bar).toHaveAttribute("data-stuck", "true");
  // Scrolling down tucks the controls away; a scroll up brings them back.
  await expect(bar).toBeHidden();
  await page.evaluate(() => window.scrollBy(0, -200));
  await expect(bar).toBeVisible();
  // The site nav stays pinned at the top; the controls stick right below it (after the slide).
  const navBottom = await page.locator(".nav-bar").evaluate((e) => e.getBoundingClientRect().bottom);
  expect(await page.locator(".nav-bar").evaluate((e) => e.getBoundingClientRect().top)).toBe(0);
  await expect
    .poll(async () => Math.abs((await bar.evaluate((e) => e.getBoundingClientRect().top)) - navBottom))
    .toBeLessThanOrEqual(1);
  await expect(page.getByRole("button", { name: "Search", exact: true })).toBeInViewport();
});

test.describe("C6 filter, search, sort", () => {
  test("category filters and updates the count; several categories combine", async ({ page }) => {
    await load(page);
    await pickCategory(page, "Combat");
    if (wide(page))
      await expect(page.getByRole("button", { name: "Combat", exact: true })).toHaveAttribute("aria-pressed", "true");
    else await expect(page.getByRole("button", { name: /^Category/ })).toHaveAccessibleName(/Category\s*·\s*1/);
    await expect(titles(page)).toHaveCount(4);
    for (const t of [
      "Use silencers for every crime",
      "Focus Mode slows time",
      "Avoid guns in early scuffles",
      "Expect a real aiming learning curve",
    ]) {
      await expect(titles(page).filter({ hasText: t })).toHaveCount(1);
    }
    await expect(footerCount(page)).toHaveText("4 tips");
    await expect(page.getByRole("heading", { name: "Spoilers" })).toHaveCount(0);

    // Multi-select: Combat (4) + Driving (4) = 8.
    await pickCategory(page, "Driving");
    await expect(footerCount(page)).toHaveText("8 tips");
    // Toggling one off again leaves the other.
    await pickCategory(page, "Combat");
    await expect(footerCount(page)).toHaveText("4 tips");

    await clearCategories(page);
    await expect(footerCount(page)).toHaveText("23 tips");
  });

  test("Most confirmed orders by number of sources", async ({ page }) => {
    await load(page);
    await setSort(page, "Most confirmed");
    if (wide(page))
      await expect(page.getByRole("button", { name: "Most confirmed" })).toHaveAttribute("aria-pressed", "true");
    else await expect(page.getByRole("button", { name: /^Sort:/ })).toHaveAccessibleName(/Sort:\s*Most confirmed/);
    await expect(titles(page).nth(0)).toHaveText("Focus Mode slows time"); // 5 sources
    await expect(titles(page).nth(1)).toHaveText("Shake the cops by changing your look"); // 4
    await setSort(page, "Newest");
    await expect(titles(page).nth(0)).not.toHaveText("Focus Mode slows time");
  });

  test("search matches title, body and source names; combines with chips and sort", async ({ page }) => {
    await load(page);
    const search = await searchBox(page);
    await search.fill("gamespot");
    await expect(footerCount(page)).toHaveText("10 tips");
    await pickCategory(page, "Combat");
    await setSort(page, "Most confirmed");
    await expect(titles(page).first()).toHaveText("Focus Mode slows time");
    await search.fill("cockpit");
    await expect(footerCount(page)).toHaveText("0 tips");
    await expect(page.getByText("No tips match", { exact: true })).toBeVisible();
    await clearCategories(page);
    await expect(titles(page)).toHaveText(["Airliners are flyable"]);
    await expect(footerCount(page)).toHaveText("1 tip");
  });

  test("empty result shows a plain 'No tips match' line", async ({ page }) => {
    await load(page);
    await (await searchBox(page)).fill("zzzz nothing like this");
    await expect(page.getByText("No tips match", { exact: true })).toBeVisible();
    await expect(page.getByRole("article")).toHaveCount(0);
    await expect(footerCount(page)).toHaveText("0 tips");
  });
});

test.describe("C7 spoilers", () => {
  const SPOILER_WORDS = ["Mandy", "What happens in Pipework", "Chuck's Tackle", "Gear Up mission", "Cheats stay locked", "Endings change"];

  test("redacted until revealed; title and body are not in the page text", async ({ page }) => {
    await load(page, "./spoilers/");
    const section = page.getByRole("region", { name: "Spoilers" });
    const reveals = section.getByRole("button", { expanded: false });
    await expect(reveals).toHaveCount(3);
    await expect(section.getByText("[redacted]")).toHaveCount(3);
    for (const hint of ["A story mission's plot details", "A reported detail about the game's structure", "An early-game mission detail"]) {
      await expect(section.getByText(hint, { exact: true })).toBeVisible();
    }
    await expect(section.locator(".bar")).toHaveCount(3);
    const text = await page.evaluate(() => document.body.innerText + document.body.textContent);
    for (const w of SPOILER_WORDS) expect(text).not.toContain(w);
    // Not hidden in attributes either (aria-labels, titles).
    const html = await page.content();
    for (const w of ["Mandy", "What happens in Pipework", "Chuck"]) expect(html).not.toContain(w);

    const first = section.getByRole("article", { name: "Spoiler: A story mission's plot details" });
    await first.getByRole("button", { name: /\[redacted\]/ }).click();
    await expect(first.getByRole("button", { name: /\[redacted\]/ })).toHaveAttribute("aria-expanded", "true");
    await expect(first.getByText(/Mandy makes a move on him/)).toBeVisible();
    await expect(first.getByRole("heading", { name: "What happens in Pipework" })).toBeVisible();
    await expect(first.getByRole("link", { name: "Beebom" })).toHaveAttribute("href", "https://beebom.com/gta-6-pipework-mandy-rent-mission/");
    // Others stay redacted.
    expect(await page.evaluate(() => document.body.innerText)).not.toContain("Chuck's Tackle");
  });

  test("keyboard: Enter and Space reveal, aria-expanded follows", async ({ page }) => {
    await load(page, "./spoilers/");
    const section = page.getByRole("region", { name: "Spoilers" });
    const second = section.getByRole("button", { name: /^\[redacted\] A reported detail about the game's structure/ });
    await second.focus();
    await page.keyboard.press("Enter");
    await expect(second).toHaveAttribute("aria-expanded", "true");
    await expect(section.getByText(/Cheats stay locked/)).toBeVisible();
    const third = section.getByRole("button", { name: /^\[redacted\] An early-game mission detail/ });
    await third.focus();
    await page.keyboard.press(" ");
    await expect(third).toHaveAttribute("aria-expanded", "true");
    await expect(section.getByText(/Chuck's Tackle and Shot/)).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(third).toHaveAttribute("aria-expanded", "false");
    expect(await page.evaluate(() => document.body.innerText)).not.toContain("Chuck's Tackle");
  });

  test("search never matches spoiler bodies or titles, only hints", async ({ page }) => {
    await load(page);
    let search = await searchBox(page);
    await search.fill("Pipework"); // also in a regular tip's body
    await expect(titles(page)).toHaveText(["Grab the Macizo Cigar"]);
    await search.fill("plot details"); // a spoiler hint: never on the tips list
    await expect(page.getByText("No tips match", { exact: true })).toBeVisible();

    await load(page, "./spoilers/");
    search = await searchBox(page);
    await search.fill("Mandy");
    await expect(page.getByText("No spoilers match", { exact: true })).toBeVisible();
    await search.fill("Pipework");
    await expect(spoilerSection(page).getByText("[redacted]")).toHaveCount(0);
    await search.fill("plot details");
    await expect(spoilerSection(page).getByText("[redacted]")).toHaveCount(1);
    await expect(footerCount(page)).toHaveText("1 spoiler");
  });

  test("spoilers page: own URL, title, back link; NEW badges survive switching pages", async ({ page }) => {
    await page.addInitScript(() => {
      if (!sessionStorage.getItem("seeded")) {
        localStorage.setItem("gta6tips.lastVisit", "2026-11-10T00:00:00Z");
        sessionStorage.setItem("seeded", "1");
      }
    });
    await load(page);
    const newOnList = await page.getByText("New", { exact: true }).count();
    expect(newOnList).toBeGreaterThan(0);
    await page.evaluate(() => ((window as unknown as { __same: boolean }).__same = true));

    await navTo(page, "Spoilers");
    await expect(page).toHaveURL(/\/gta6-tips\/spoilers\/$/);
    await expect(page).toHaveTitle("Spoilers · GTA 6 Tips");
    await expect(spoilerSection(page).getByRole("article")).toHaveCount(3);
    await expect(page.getByRole("region", { name: "Tips" })).toHaveCount(0);
    await expect(footerCount(page)).toHaveText("3 spoilers");
    // Same page load (no reload), so the visit cutoff is unchanged.
    expect(await page.evaluate(() => (window as unknown as { __same?: boolean }).__same)).toBe(true);

    await navTo(page, "Tips");
    await expect(page).toHaveURL(/\/gta6-tips\/$/);
    await expect(tipRows(page)).toHaveCount(23);
    expect(await page.getByText("New", { exact: true }).count()).toBe(newOnList);

    await page.goBack();
    await expect(page).toHaveURL(/\/spoilers\/$/);
    await expect(spoilerSection(page).getByRole("article")).toHaveCount(3);
    await page.goBack();
    await expect(tipRows(page)).toHaveCount(23);
  });

  test("spoilers page loads directly", async ({ page }) => {
    await load(page, "./spoilers/");
    await expect(spoilerSection(page).getByRole("article")).toHaveCount(3);
    await expect(page.getByRole("link", { name: "GTA 6 Tips" })).toHaveAttribute("href", "/gta6-tips/");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBe(0);
  });
});

test.describe("C8 NEW since last visit", () => {
  const seed = (page: Page, value: string) =>
    page.addInitScript((v) => {
      if (!sessionStorage.getItem("seeded")) {
        localStorage.setItem("gta6tips.lastVisit", v);
        sessionStorage.setItem("seeded", "1");
      }
    }, value);
  const badges = (page: Page) => page.getByRole("article").getByText("New", { exact: true });

  test("returning visitor: tips first seen after the stored visit are NEW", async ({ page }) => {
    await seed(page, "2026-11-16T12:00:00Z");
    await load(page);
    await expect(badges(page)).toHaveCount(12); // 14 after the visit: 12 regular here, 2 spoilers on their page
    const stored = await page.evaluate(() => localStorage.getItem("gta6tips.lastVisit"));
    expect(Date.now() - Date.parse(stored!)).toBeLessThan(60_000);
    // Coming back right away: nothing is new any more.
    await page.reload();
    await expect(tipRows(page).first()).toBeVisible();
    await expect(badges(page)).toHaveCount(0);
  });

  test("first visit: tips from the last 24h before tips.updated are NEW", async ({ page }) => {
    await load(page);
    await expect(badges(page)).toHaveCount(5); // the 2026-11-18 batch: 5 regular + 1 spoiler
    await expect(tipRows(page).first().getByText("New", { exact: true })).toBeVisible();
    await navTo(page, "Spoilers");
    await expect(badges(page)).toHaveCount(1);
  });

  test("a failed tips load does not count as a visit", async ({ page }) => {
    await seed(page, "2026-11-16T12:00:00Z");
    await page.route("**/tips.json", (route) => route.fulfill({ status: 500, body: "" }));
    await page.goto("./");
    await expect(page.getByText(/Couldn't load tips/)).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("gta6tips.lastVisit"))).toBe("2026-11-16T12:00:00Z");
  });

  test("page works when localStorage throws", async ({ page }) => {
    await page.addInitScript(() => {
      const boom = () => {
        throw new DOMException("blocked", "SecurityError");
      };
      Storage.prototype.getItem = boom;
      Storage.prototype.setItem = boom;
    });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await load(page);
    await expect(badges(page)).toHaveCount(5); // first-visit rule: 5 regular (+1 spoiler on its page)
    await expect(footerCount(page)).toHaveText("23 tips");
    expect(errors).toEqual([]);
  });
});

test.describe("C9 deep link", () => {
  test("opening #t-<id> scrolls to and highlights that tip", async ({ page }) => {
    await page.goto("./#t-022d11d4");
    const row = page.locator("article#t-022d11d4");
    await expect(row).toHaveAttribute("data-highlight", "");
    await expect(row).toBeInViewport();
    await expect(row).not.toHaveAttribute("data-highlight", { timeout: 5000 });
  });

  test("hashchange to a spoiler opens the spoilers page, highlighted and still redacted", async ({ page }) => {
    await load(page);
    await (await searchBox(page)).fill("cockpit");
    await page.evaluate(() => (window.location.hash = "#t-218c7274"));
    await expect(page).toHaveURL(/\/gta6-tips\/spoilers\/#t-218c7274$/);
    const row = page.locator("article#t-218c7274");
    await expect(row).toHaveAttribute("data-highlight", "");
    await expect(row).toBeInViewport();
    await expect(page.getByRole("searchbox", { name: "Search tips" })).toHaveValue("");
    await expect(row.getByRole("button", { name: /\[redacted\]/ })).toHaveAttribute("aria-expanded", "false");
    expect(await page.evaluate(() => document.body.innerText)).not.toContain("Mandy");
  });

  test("an old #<spoiler-id> link on the list page lands on the spoilers page", async ({ page }) => {
    await page.goto("./#t-218c7274");
    await expect(page).toHaveURL(/\/gta6-tips\/spoilers\/#t-218c7274$/);
    const row = page.locator("article#t-218c7274");
    await expect(row).toBeInViewport();
    await expect(row.getByRole("button", { name: /\[redacted\]/ })).toHaveAttribute("aria-expanded", "false");
  });

  test("a regular tip's #id on the spoilers page goes back to the list", async ({ page }) => {
    await page.goto("./spoilers/#t-022d11d4");
    await expect(page).toHaveURL(/\/gta6-tips\/#t-022d11d4$/);
    await expect(page.locator("article#t-022d11d4")).toBeInViewport();
  });
});

test("source links are http(s) only and open safely", async ({ page }) => {
  await load(page);
  const hrefs = await page.locator(".sources a").evaluateAll((as) =>
    as.map((a) => [a.getAttribute("href"), a.getAttribute("rel"), a.getAttribute("target")]),
  );
  expect(hrefs.length).toBeGreaterThan(20);
  for (const [href, rel, target] of hrefs) {
    expect(href).toMatch(/^https?:\/\//);
    expect(rel).toContain("noopener");
    expect(target).toBe("_blank");
  }
  // "(+4)" expands the remaining sources.
  const focus = page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Focus Mode slows time" }) });
  await focus.getByRole("button", { name: "Show 4 more sources" }).click();
  await expect(focus.locator(".sources a")).toHaveText(["GameSpot", "MSN", "JoblessGarrett", "PCMag", "r/GTA6"]);
});

test("a null 'updated' (empty store) hides the dateline instead of showing 1970", async ({ page }) => {
  await page.route("**/tips.json", async (route) => {
    const res = await route.fetch();
    const data = await res.json();
    data.updated = null;
    await route.fulfill({ response: res, json: data });
  });
  await load(page);
  await expect(page.getByText(/Last updated/)).toHaveCount(0);
  expect(await page.evaluate(() => document.body.innerText)).not.toContain("1970");
});

test("unsafe source urls from scraped data are not linked", async ({ page }) => {
  await page.route("**/tips.json", async (route) => {
    const res = await route.fetch();
    const data = await res.json();
    data.tips[0].sources = [
      { name: "EvilScript", url: "javascript:alert(1)" },
      { name: "EvilData", url: "data:text/html,<script>alert(1)</script>" },
    ];
    data.tips[0].first_seen = "2030-01-01T00:00:00Z"; // keep it first under Newest
    await route.fulfill({ response: res, json: data });
  });
  await load(page);
  const row = tipRows(page).first();
  await expect(row.getByText("EvilScript")).toBeVisible();
  await row.getByRole("button", { name: "Show 1 more source" }).click();
  await expect(row.getByText("EvilData")).toBeVisible();
  await expect(row.getByRole("link")).toHaveCount(0);
  expect(await page.content()).not.toContain("javascript:alert");
});
