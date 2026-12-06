import { expect, test, type Page } from "@playwright/test";

// Expected values are literals from the dev fixture public/tips.json:
//   t-c36f383d (4 steps), t-481e9049 (3), t-1c1b757a (3, one very long word) have steps;
//   t-c36f383d also has steps_source {IGN Wiki, https://www.ign.com/wikis/gta-6/getaway}; the spoiler
//   t-218c7274 has steps_source {Pipework Wiki, https://wiki.example.com/pipework}; no other tip has one.
//   t-b9b79d32 has NO "steps" key (missing = none); every other regular tip has steps: null;
//   t-218c7274 is a spoiler ("What happens in Pipework") with 3 steps.

const card = (page: Page, id: string) => page.locator(`article#${id}`);

async function load(page: Page, path = "./") {
  await page.goto(path);
  await expect(page.getByRole("article").first()).toBeVisible();
}

test.describe("C2 steps expander", () => {
  test("collapsed by default; toggle opens and closes with aria-expanded", async ({ page }) => {
    await load(page);
    const c = card(page, "t-c36f383d");
    const btn = c.getByRole("button", { name: "Show steps (4)" });
    await expect(btn).toHaveAttribute("aria-expanded", "false");
    const listId = await btn.getAttribute("aria-controls");
    expect(listId).toBeTruthy();
    await expect(c.getByRole("list")).toBeHidden();
    await expect(c.getByText("Check the getaway route before you go in.")).toBeHidden();

    await btn.click();
    const hide = c.getByRole("button", { name: "Hide steps" });
    await expect(hide).toHaveAttribute("aria-expanded", "true");
    await expect(hide).toHaveAttribute("aria-controls", listId!);
    const items = c.getByRole("list").getByRole("listitem");
    await expect(items).toHaveCount(4);
    await expect(items.first()).toHaveText("Open the map and mark the shop you want to hit.");
    await expect(c.locator(`ol#${listId}`)).toBeVisible();

    await hide.click();
    await expect(c.getByRole("button", { name: "Show steps (4)" })).toHaveAttribute("aria-expanded", "false");
    await expect(c.getByRole("list")).toBeHidden();
  });

  test("state is per card", async ({ page }) => {
    await load(page);
    await card(page, "t-c36f383d").getByRole("button", { name: "Show steps (4)" }).click();
    await expect(card(page, "t-481e9049").getByRole("button", { name: "Show steps (3)" })).toHaveAttribute("aria-expanded", "false");
    await expect(card(page, "t-481e9049").getByRole("list")).toBeHidden();
  });

  test("tips with steps null or without the key render no button and no list", async ({ page }) => {
    await load(page);
    for (const id of ["t-b9b79d32", "t-e93b73fb"]) {
      const c = card(page, id);
      await expect(c).toBeVisible();
      await expect(c.getByRole("button", { name: /steps/i })).toHaveCount(0);
      await expect(c.locator("ol")).toHaveCount(0);
      await expect(c.locator(".tip-steps")).toHaveCount(0);
    }
    // Only the three fixture tips with steps get a toggle.
    await expect(page.getByRole("button", { name: /^Show steps \(\d+\)$/ })).toHaveCount(3);
  });

  test("spoiler: steps absent from the DOM until revealed, then the same toggle", async ({ page }) => {
    await load(page, "./spoilers/");
    const c = card(page, "t-218c7274");
    let html = await page.content();
    for (const w of ["Pipework mission", "Keep Mandy close", "quiet option", "Show steps"]) expect(html).not.toContain(w);
    await expect(c.getByRole("button", { name: /steps/i })).toHaveCount(0);

    await c.getByRole("button", { name: /\[redacted\]/ }).click();
    const btn = c.getByRole("button", { name: "Show steps (3)" });
    await expect(btn).toHaveAttribute("aria-expanded", "false");
    await btn.click();
    await expect(c.getByRole("listitem")).toHaveCount(3);
    await expect(c.getByText("Keep Mandy close during the first stage.")).toBeVisible();

    // Hiding the spoiler again removes the steps from the DOM.
    await c.getByRole("button", { name: /\[redacted\]/ }).click();
    html = await page.content();
    expect(html).not.toContain("Keep Mandy close");
    expect(html).not.toContain("Show steps");
  });

  test("keyboard: Enter toggles", async ({ page }) => {
    await load(page);
    const c = card(page, "t-481e9049");
    await c.getByRole("button", { name: "Show steps (3)" }).focus();
    await page.keyboard.press("Enter");
    await expect(c.getByRole("button", { name: "Hide steps" })).toHaveAttribute("aria-expanded", "true");
  });

  test("no horizontal scroll with steps open, incl. at 320px", async ({ page }) => {
    for (const width of [320, page.viewportSize()!.width]) {
      await page.setViewportSize({ width, height: 800 });
      await load(page);
      // Each click renames its button, so always click the first one still closed.
      for (let i = 0; i < 3; i++) await page.getByRole("button", { name: /^Show steps \(\d+\)$/ }).first().click();
      await expect(page.getByRole("button", { name: "Hide steps" })).toHaveCount(3);
      const m = await page.evaluate(() => ({
        sw: document.documentElement.scrollWidth,
        cw: document.documentElement.clientWidth,
        // The long unbroken word must wrap inside its list item.
        li: (() => {
          const el = [...document.querySelectorAll("li")].find((l) => l.textContent?.includes("Supercalifragilistic"))!;
          return el.scrollWidth <= el.clientWidth;
        })(),
      }));
      expect(m.sw, `scrollWidth at ${width}`).toBe(m.cw);
      expect(m.li).toBe(true);
    }
  });

  test("expanded card on desktop does not stretch its row neighbour", async ({ page }) => {
    test.skip(page.viewportSize()!.width < 1024, "two-column grid is desktop only");
    await load(page);
    // t-c36f383d and t-481e9049 are adjacent cards; find whichever shares its row.
    const heights = async () =>
      page.evaluate(() =>
        [...document.querySelectorAll<HTMLElement>("article.tip")].map((a) => ({ id: a.id, h: a.getBoundingClientRect().height, top: a.getBoundingClientRect().top })),
      );
    const before = await heights();
    await card(page, "t-c36f383d").getByRole("button", { name: "Show steps (4)" }).click();
    const after = await heights();
    const target = before.find((b) => b.id === "t-c36f383d")!;
    const mate = before.find((b) => b.id !== "t-c36f383d" && Math.abs(b.top - target.top) < 2)!;
    expect(mate, "a card sharing the row").toBeTruthy();
    const mateAfter = after.find((a) => a.id === mate.id)!;
    expect(mateAfter.h).toBeCloseTo(mate.h, 0);
    expect(after.find((a) => a.id === "t-c36f383d")!.h).toBeGreaterThan(target.h);
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`step text contrast >= 4.5 and screenshot (${scheme})`, async ({ page }, info) => {
      await page.emulateMedia({ colorScheme: scheme });
      await load(page);
      const c = card(page, "t-1c1b757a");
      await c.getByRole("button", { name: /^Show steps/ }).click();
      await expect(c.getByRole("listitem")).toHaveCount(3);
      const worst = await page.evaluate(() => {
        const rgb = (s: string) => s.match(/[\d.]+/g)!.slice(0, 3).map(Number);
        const lin = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
        const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
        const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        const root = getComputedStyle(document.documentElement);
        const resolve = (v: string) => {
          const p = document.createElement("div");
          p.style.color = root.getPropertyValue(v);
          document.body.append(p);
          const c = rgb(getComputedStyle(p).color);
          p.remove();
          return lum(c);
        };
        const bgs = [resolve("--surface"), resolve("--paper")];
        const li = document.querySelector<HTMLElement>(".steps-list li")!;
        const toggle = document.querySelector<HTMLElement>(".steps-toggle")!;
        let w = Infinity;
        for (const el of [li, toggle]) {
          const t = lum(rgb(getComputedStyle(el).color));
          for (const b of bgs) w = Math.min(w, ratio(t, b));
        }
        // Step markers use the muted ink.
        const marker = lum(rgb(getComputedStyle(li, "::marker").color));
        for (const b of bgs) w = Math.min(w, ratio(marker, b));
        return w;
      });
      expect(worst).toBeGreaterThanOrEqual(4.5);
      await c.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`steps-${scheme}.png`) });
    });
  }

  test("C2 'Steps via <name>' link: only inside the opened steps, http(s) link, others have none", async ({ page }) => {
    await load(page);
    const c = card(page, "t-c36f383d");
    const via = c.getByText("Steps via");
    await expect(via).toBeHidden();
    await expect(c.getByRole("link", { name: "IGN Wiki" })).toBeHidden();
    await c.getByRole("button", { name: "Show steps (4)" }).click();
    await expect(via).toBeVisible();
    const link = c.getByRole("link", { name: "IGN Wiki" });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute("href", "https://www.ign.com/wikis/gta-6/getaway");
    await expect(link).toHaveAttribute("target", "_blank");
    await expect(link).toHaveAttribute("rel", /noopener/);
    // It closes the expanded list: after the last step, inside the steps block.
    const order = await c.locator(".tip-steps").evaluate((el) => {
      const ol = el.querySelector("ol")!;
      const p = el.querySelector(".steps-via")!;
      return Boolean(ol.compareDocumentPosition(p) & Node.DOCUMENT_POSITION_FOLLOWING);
    });
    expect(order).toBe(true);
    await c.getByRole("button", { name: "Hide steps" }).click();
    await expect(via).toBeHidden();

    // Steps without a source show no attribution.
    const other = card(page, "t-481e9049");
    await other.getByRole("button", { name: "Show steps (3)" }).click();
    await expect(other.getByText("Steps via")).toHaveCount(0);
  });

  test("C2 steps_source with an unsafe url shows the name as plain text, not a link", async ({ page }) => {
    await page.route("**/tips.json*", async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      body.tips.find((t: { id: string }) => t.id === "t-c36f383d").steps_source = {
        name: "Evil Wiki",
        url: "javascript:alert(1)",
      };
      await route.fulfill({ response: res, json: body });
    });
    await load(page);
    const c = card(page, "t-c36f383d");
    await c.getByRole("button", { name: "Show steps (4)" }).click();
    await expect(c.getByText("Steps via")).toBeVisible();
    await expect(c.getByText("Evil Wiki")).toBeVisible();
    await expect(c.getByRole("link", { name: "Evil Wiki" })).toHaveCount(0);
    await expect(c.locator("a[href^='javascript']")).toHaveCount(0);
  });

  test("C2 spoiler: the steps source stays out of the DOM until the reveal", async ({ page }) => {
    await load(page, "./spoilers/");
    const c = card(page, "t-218c7274");
    let html = await page.content();
    expect(html).not.toContain("Pipework Wiki");
    expect(html).not.toContain("wiki.example.com");
    await c.getByRole("button", { name: /\[redacted\]/ }).click();
    await expect(c.getByText("Steps via")).toBeHidden(); // steps still collapsed
    await c.getByRole("button", { name: "Show steps (3)" }).click();
    await expect(c.getByRole("link", { name: "Pipework Wiki" })).toHaveAttribute("href", "https://wiki.example.com/pipework");
    await c.getByRole("button", { name: /\[redacted\]/ }).click();
    html = await page.content();
    expect(html).not.toContain("Pipework Wiki");
  });

  test("C2 'Steps via' wraps without horizontal scroll at 320px and is readable", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 800 });
    await load(page);
    const c = card(page, "t-c36f383d");
    await c.getByRole("button", { name: "Show steps (4)" }).click();
    const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
    expect(m.sw).toBe(m.cw);
    const ratio = await c.locator(".steps-via").evaluate((el) => {
      const rgb = (s: string) => s.match(/[\d.]+/g)!.slice(0, 3).map(Number);
      const lin = (v: number) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
      const lum = ([r, g, b]: number[]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
      const root = getComputedStyle(document.documentElement);
      const bgOf = (v: string) => {
        const p = document.createElement("div");
        p.style.color = root.getPropertyValue(v);
        document.body.append(p);
        const l = lum(rgb(getComputedStyle(p).color));
        p.remove();
        return l;
      };
      const t = lum(rgb(getComputedStyle(el).color));
      return Math.min(...[bgOf("--surface"), bgOf("--paper")].map((b) => (Math.max(t, b) + 0.05) / (Math.min(t, b) + 0.05)));
    });
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });
});
