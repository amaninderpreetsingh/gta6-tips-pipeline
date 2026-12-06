import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { CATEGORIES, CATEGORY_LABELS, type Category, type TipsFile } from "./types";
import { cn } from "./utils";

// Expected values are literals from the spec's data contract, not derived from the code.
const SPEC_LABELS: Record<string, string> = {
  money: "Money",
  combat: "Combat",
  driving: "Driving",
  exploration: "Exploration",
  settings: "Settings & Performance",
  glitches: "Glitches",
  advice: "General Advice",
};

const ISO_UTC = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

describe("category contract", () => {
  it("has exactly the 7 spec ids with spec labels", () => {
    expect([...CATEGORIES].sort()).toEqual(Object.keys(SPEC_LABELS).sort());
    expect(CATEGORY_LABELS).toEqual(SPEC_LABELS);
  });
});

describe("dev fixture public/tips.json", () => {
  const file = JSON.parse(
    readFileSync(new URL("../../public/tips.json", import.meta.url), "utf8"),
  ) as TipsFile;
  const tips = file.tips;

  it("matches the data contract field by field", () => {
    expect(file.updated).toMatch(ISO_UTC);
    const ids = new Set<string>();
    for (const t of tips) {
      // `steps` is optional in the fixture (a missing key reads as null); everything else is exact.
      if ("steps" in t && t.steps !== null) {
        expect(Array.isArray(t.steps)).toBe(true);
        expect(t.steps!.length).toBeGreaterThanOrEqual(2);
        expect(t.steps!.length).toBeLessThanOrEqual(12);
        for (const step of t.steps!) expect(step.trim().length).toBeGreaterThan(0);
      }
      // `steps_source` / `enrich_tried` are optional too; steps_source only comes with steps.
      if (t.steps_source != null) {
        expect(t.steps).not.toBeNull();
        expect(Object.keys(t.steps_source).sort()).toEqual(["name", "url"]);
        expect(t.steps_source.name.length).toBeGreaterThan(0);
        expect(t.steps_source.url).toMatch(/^https?:\/\//);
      }
      const OPTIONAL = ["steps", "steps_source", "enrich_tried"];
      expect(Object.keys(t).filter((k) => !OPTIONAL.includes(k)).sort()).toEqual(
        [
          "body",
          "category",
          "first_seen",
          "hint",
          "id",
          "last_seen",
          "sources",
          "spoiler",
          "title",
          "unverified",
        ].sort(),
      );
      expect(t.id).toMatch(/^t-[0-9a-f]{8}$/);
      expect(ids.has(t.id)).toBe(false);
      ids.add(t.id);
      expect(t.title.split(/\s+/).length).toBeGreaterThanOrEqual(2);
      expect(t.title.split(/\s+/).length).toBeLessThanOrEqual(8);
      expect(t.title.endsWith(".")).toBe(false);
      expect(t.body.length).toBeGreaterThan(0);
      expect(t.body).not.toMatch(/[*_`[\]]/); // plain text, no markdown
      expect(Object.keys(SPEC_LABELS)).toContain(t.category);
      expect(typeof t.spoiler).toBe("boolean");
      expect(typeof t.unverified).toBe("boolean");
      if (t.spoiler) {
        expect(typeof t.hint).toBe("string");
        expect((t.hint ?? "").trim().length).toBeGreaterThan(0);
      } else {
        expect(t.hint).toBeNull();
      }
      expect(t.sources.length).toBeGreaterThanOrEqual(1);
      const urls = t.sources.map((s) => s.url);
      expect(new Set(urls).size).toBe(urls.length);
      for (const s of t.sources) {
        expect(Object.keys(s).sort()).toEqual(["name", "url"]);
        expect(s.name.length).toBeGreaterThan(0);
        expect(s.url).toMatch(/^https:\/\//);
      }
      expect(t.first_seen).toMatch(ISO_UTC);
      expect(t.last_seen).toMatch(ISO_UTC);
      expect(t.last_seen >= t.first_seen).toBe(true);
    }
  });

  it("is a realistic spread: ~24 tips, all 7 categories, 3 spoilers, 2 unverified, 1-5 sources, 3 days", () => {
    expect(tips.length).toBeGreaterThanOrEqual(22);
    expect(tips.length).toBeLessThanOrEqual(26);
    expect(new Set(tips.map((t) => t.category as Category)).size).toBe(7);
    expect(tips.filter((t) => t.spoiler)).toHaveLength(3);
    expect(tips.filter((t) => t.unverified)).toHaveLength(2);
    const counts = new Set(tips.map((t) => t.sources.length));
    expect(Math.min(...counts)).toBe(1);
    expect(Math.max(...counts)).toBe(5);
    expect(new Set(tips.map((t) => t.first_seen.slice(0, 10))).size).toBe(3);
  });
});

describe("unit-test env", () => {
  it("uses the production base path", () => {
    expect(import.meta.env.BASE_URL).toBe("/gta6-tips/");
  });
});

describe("cn", () => {
  it("merges conflicting tailwind classes, last wins", () => {
    expect(cn("p-2 text-sm", { hidden: false }, "p-4")).toBe("text-sm p-4");
  });
});
