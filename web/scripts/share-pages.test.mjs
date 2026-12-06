import { mkdtempSync, readFileSync, existsSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { BASE, escapeHtml, generateSharePages, renderSharePage } from "./share-pages.mjs";

const plain = {
  id: "t-e93b73fb",
  title: "Rob low-security shops first",
  body: "Check the map for each shop's take before going in.",
  category: "money",
  spoiler: false,
  hint: null,
  unverified: false,
  sources: [
    { name: "GameSpot", url: "https://www.gamespot.com/articles/gta-6-tips/" },
    { name: "Evil", url: "javascript:alert(1)" },
  ],
  first_seen: "2026-11-16T11:06:00Z",
  last_seen: "2026-11-18T11:12:00Z",
};

const spoiler = {
  id: "t-0badf00d",
  title: "Lucia betrays Jason",
  body: "In the final mission Lucia double-crosses Jason at the docks.",
  category: "advice",
  spoiler: true,
  hint: "an ending detail",
  unverified: false,
  sources: [{ name: "r/GTA6", url: "https://www.reddit.com/comments/zzz" }],
  first_seen: "2026-11-17T11:06:00Z",
  last_seen: "2026-11-17T11:06:00Z",
};

const hostile = {
  id: "t-deadbeef",
  title: `</title><script>alert("x")</script> "quoted" & 'single'`,
  body: `<img src=x onerror=alert(1)> "body" </textarea>`,
  category: "glitches",
  spoiler: false,
  hint: null,
  unverified: true,
  sources: [
    { name: `<b>bad</b>`, url: `https://ok.example/a?b="c"&d=<e>` },
    { name: "js", url: " JavaScript:alert(1)" },
    { name: "data", url: "data:text/html,<script>alert(1)</script>" },
  ],
  first_seen: "2026-11-18T11:06:00Z",
  last_seen: "2026-11-18T11:06:00Z",
};

/** Content of the first `<meta property|name="key" content="...">` tag (raw, still escaped). */
function meta(html, key) {
  const m = html.match(new RegExp(`<meta (?:property|name)="${key}" content="([^"]*)"`));
  return m ? m[1] : null;
}

describe("escapeHtml", () => {
  it("escapes the five HTML-significant characters", () => {
    expect(escapeHtml(`<a href="x">'&'</a>`)).toBe("&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;");
  });
});

describe("renderSharePage", () => {
  it("has tip-specific Open Graph tags, absolute urls and a redirect to the deep link", () => {
    const html = renderSharePage(plain);
    expect(html).toContain("<title>Rob low-security shops first · GTA 6 Tips</title>");
    expect(meta(html, "og:title")).toBe("Rob low-security shops first");
    expect(meta(html, "og:description")).toBe("Check the map for each shop&#39;s take before going in.");
    expect(meta(html, "og:url")).toBe("https://amaninderpreetsingh.github.io/gta6-tips/t/t-e93b73fb/");
    expect(meta(html, "og:image")).toBe("https://amaninderpreetsingh.github.io/gta6-tips/og.png");
    expect(meta(html, "twitter:card")).toBe("summary_large_image");
    expect(html).toContain(
      '<link rel="canonical" href="https://amaninderpreetsingh.github.io/gta6-tips/t/t-e93b73fb/">',
    );
    expect(html).toContain('<meta http-equiv="refresh" content="0;url=/gta6-tips/#t-e93b73fb">');
    expect(html).toContain('location.replace("/gta6-tips/#t-e93b73fb")');
    // readable fallback: gist, body and a link to the tip
    expect(html).toContain("<h1>Rob low-security shops first</h1>");
    expect(html).toContain('<a href="/gta6-tips/#t-e93b73fb">');
  });

  it("only links http(s) sources", () => {
    const html = renderSharePage(plain);
    expect(html).toContain('href="https://www.gamespot.com/articles/gta-6-tips/"');
    expect(html.toLowerCase()).not.toContain("javascript:");
  });

  it("never leaks a spoiler's title or body, only the hint", () => {
    const html = renderSharePage(spoiler);
    expect(meta(html, "og:title")).toBe("Spoiler: an ending detail");
    expect(meta(html, "og:description")).toBe("Tap to reveal on GTA 6 Tips");
    expect(html).toContain("<title>Spoiler: an ending detail · GTA 6 Tips</title>");
    expect(html).not.toContain("Lucia");
    expect(html).not.toContain("double-crosses");
    expect(html).not.toContain("reddit.com/comments/zzz");
    expect(html).toContain('location.replace("/gta6-tips/spoilers/#t-0badf00d")');
  });

  it("escapes hostile scraped text and drops non-http urls", () => {
    const html = renderSharePage(hostile);
    expect(html).not.toContain("<script>alert");
    expect(html).not.toContain("</title><script>");
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<b>bad</b>");
    expect(html.match(/<\/title>/g)).toHaveLength(1);
    expect(html.match(/<script>/g)).toHaveLength(1); // only the redirect script
    expect(meta(html, "og:title")).toBe(
      "&lt;/title&gt;&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &quot;quoted&quot; &amp; &#39;single&#39;",
    );
    expect(html).toContain('href="https://ok.example/a?b=%22c%22&amp;d=%3Ce%3E"');
    expect(html.toLowerCase()).not.toContain("javascript:alert");
    expect(html).not.toContain("data:text/html");
  });

  it("truncates a long description", () => {
    const html = renderSharePage({ ...plain, body: "word ".repeat(200).trim() });
    const d = meta(html, "og:description");
    expect(d.length).toBeLessThanOrEqual(200);
    expect(d.endsWith("…")).toBe(true);
  });

  it("never splits an emoji when truncating", () => {
    const body = "a".repeat(198) + "😀" + " tail ".repeat(20);
    const d = meta(renderSharePage({ ...plain, body }), "og:description");
    expect(d).not.toMatch(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/);
    expect(d.endsWith("…")).toBe(true);
  });

  it("keeps share pages out of search indexes", () => {
    expect(meta(renderSharePage(plain), "robots")).toBe("noindex");
  });

  it("rejects ids that are not t- plus 8 hex (they become file paths)", () => {
    for (const id of ["../../etc", "t-XYZ", "t-1234567", "t-123456789", "", null]) {
      expect(() => renderSharePage({ ...plain, id })).toThrow();
    }
  });

  it("uses the public site base", () => {
    expect(BASE).toBe("https://amaninderpreetsingh.github.io/gta6-tips/");
  });
});

describe("generateSharePages", () => {
  let dir;
  afterEach(() => dir && rmSync(dir, { recursive: true, force: true }));

  it("writes t/<id>/index.html for every tip and replaces stale pages", () => {
    dir = mkdtempSync(join(tmpdir(), "share-"));
    mkdirSync(join(dir, "t", "t-00000000"), { recursive: true });
    writeFileSync(join(dir, "t", "t-00000000", "index.html"), "stale");
    const n = generateSharePages(dir, { updated: "2026-11-18T11:12:00Z", tips: [plain, spoiler, hostile] });
    expect(n).toBe(3);
    for (const t of [plain, spoiler, hostile]) {
      expect(readFileSync(join(dir, "t", t.id, "index.html"), "utf8")).toContain(
        `location.replace("/gta6-tips/${t.spoiler ? "spoilers/" : ""}#${t.id}")`,
      );
    }
    expect(existsSync(join(dir, "t", "t-00000000"))).toBe(false);
  });

  it("refuses a store with an unsafe id and writes nothing", () => {
    dir = mkdtempSync(join(tmpdir(), "share-"));
    expect(() => generateSharePages(dir, { tips: [plain, { ...spoiler, id: "../x" }] })).toThrow();
    expect(existsSync(join(dir, "t"))).toBe(false);
  });
});
