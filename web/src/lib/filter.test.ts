import { describe, expect, it } from "vitest";
import { matchesQuery, selectTips } from "./filter";
import type { Tip } from "./types";

function tip(over: Partial<Tip> & Pick<Tip, "id">): Tip {
  return {
    title: "Some title here",
    body: "Plain body.",
    category: "money",
    spoiler: false,
    hint: null,
    unverified: false,
    steps: null,
    sources: [{ name: "GameSpot", url: "https://example.com/a" }],
    first_seen: "2026-11-16T11:06:00Z",
    last_seen: "2026-11-16T11:06:00Z",
    ...over,
  };
}

const A = tip({ id: "t-aaaaaaaa", title: "Rob shops first", first_seen: "2026-11-16T11:06:00Z", sources: [
  { name: "GameSpot", url: "https://example.com/1" },
  { name: "r/GTA6", url: "https://example.com/2" },
  { name: "IGN", url: "https://example.com/3" },
] });
const B = tip({ id: "t-bbbbbbbb", title: "Focus Mode slows time", category: "combat", body: "Hold the button to aim slower.", first_seen: "2026-11-18T11:12:00Z" });
const C = tip({ id: "t-cccccccc", title: "Drive with care", category: "driving", first_seen: "2026-11-17T11:10:00Z", sources: [
  { name: "Polygon", url: "https://example.com/4" },
  { name: "Kotaku", url: "https://example.com/5" },
  { name: "PC Gamer", url: "https://example.com/6" },
] });
const S = tip({
  id: "t-dddddddd",
  title: "Pipework secret ending",
  body: "Mandy makes a move on Jason in the plumbing mission.",
  category: "exploration",
  spoiler: true,
  hint: "A story mission's plot details",
  sources: [{ name: "Beebom", url: "https://example.com/7" }],
  first_seen: "2026-11-18T11:12:00Z",
});
const ALL = [A, B, C, S];
const ids = (ts: Tip[]) => ts.map((t) => t.id);

describe("selectTips sort", () => {
  it("Newest = first_seen descending", () => {
    expect(ids(selectTips([A, B, C], { categories: [], query: "", sort: "newest" }))).toEqual([
      "t-bbbbbbbb",
      "t-cccccccc",
      "t-aaaaaaaa",
    ]);
  });

  it("Most confirmed = sources desc, tie broken by first_seen desc", () => {
    expect(ids(selectTips([A, B, C], { categories: [], query: "", sort: "confirmed" }))).toEqual([
      "t-cccccccc", // 3 sources, 2026-11-17
      "t-aaaaaaaa", // 3 sources, 2026-11-16
      "t-bbbbbbbb", // 1 source
    ]);
  });

  it("does not mutate the input", () => {
    const input = [A, B, C];
    selectTips(input, { categories: [], query: "", sort: "newest" });
    expect(ids(input)).toEqual(["t-aaaaaaaa", "t-bbbbbbbb", "t-cccccccc"]);
  });
});

describe("selectTips filter", () => {
  it("category keeps only that category", () => {
    expect(ids(selectTips(ALL, { categories: ["combat"], query: "", sort: "newest" }))).toEqual(["t-bbbbbbbb"]);
  });

  it("search matches title, body and source names, case-insensitively", () => {
    expect(ids(selectTips(ALL, { categories: [], query: "FOCUS", sort: "newest" }))).toEqual(["t-bbbbbbbb"]);
    expect(ids(selectTips(ALL, { categories: [], query: "aim slower", sort: "newest" }))).toEqual(["t-bbbbbbbb"]);
    expect(ids(selectTips(ALL, { categories: [], query: "r/gta6", sort: "newest" }))).toEqual(["t-aaaaaaaa"]);
    expect(ids(selectTips(ALL, { categories: [], query: "kotaku", sort: "newest" }))).toEqual(["t-cccccccc"]);
  });

  it("every search word must match (AND), extra spaces ignored", () => {
    expect(ids(selectTips(ALL, { categories: [], query: "  rob   gamespot ", sort: "newest" }))).toEqual(["t-aaaaaaaa"]);
    expect(selectTips(ALL, { categories: [], query: "rob kotaku", sort: "newest" })).toEqual([]);
  });

  it("spoiler tips match only their hint, never title, body or sources", () => {
    expect(ids(selectTips(ALL, { categories: [], query: "plot details", sort: "newest" }))).toEqual(["t-dddddddd"]);
    for (const q of ["Mandy", "plumbing", "Pipework", "secret ending", "Beebom"]) {
      expect(selectTips(ALL, { categories: [], query: q, sort: "newest" }), q).toEqual([]);
    }
  });

  it("several categories keep any of them", () => {
    expect(ids(selectTips(ALL, { categories: ["combat", "driving"], query: "", sort: "newest" }))).toEqual([
      "t-bbbbbbbb",
      "t-cccccccc",
    ]);
  });

  it("category, search and sort combine", () => {
    expect(
      ids(selectTips(ALL, { categories: ["money"], query: "rob", sort: "confirmed" })),
    ).toEqual(["t-aaaaaaaa"]);
    expect(selectTips(ALL, { categories: ["driving"], query: "rob", sort: "newest" })).toEqual([]);
  });

  it("empty query matches everything", () => {
    expect(matchesQuery(S, "")).toBe(true);
    expect(matchesQuery(A, "   ")).toBe(true);
  });
});
