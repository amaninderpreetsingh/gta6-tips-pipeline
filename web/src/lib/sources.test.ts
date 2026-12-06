import { describe, expect, it } from "vitest";
import { selectTips } from "./filter";
import { sourceType, tipSourceTypes } from "./sources";
import type { Tip } from "./types";

describe("sourceType", () => {
  it("classifies by host", () => {
    expect(sourceType("https://www.reddit.com/comments/abc")).toBe("reddit");
    expect(sourceType("https://old.reddit.com/r/GTA6/comments/x")).toBe("reddit");
    expect(sourceType("https://redd.it/abc")).toBe("reddit");
    expect(sourceType("https://www.youtube.com/watch?v=1")).toBe("youtube");
    expect(sourceType("https://youtu.be/1")).toBe("youtube");
    expect(sourceType("https://www.instagram.com/reel/Df5VmushaKi/")).toBe("instagram");
    expect(sourceType("https://www.gamespot.com/a")).toBe("news");
    expect(sourceType("https://notreddit.com/a")).toBe("news");
    expect(sourceType("not a url")).toBe("news");
  });
  it("collects a tip's distinct types", () => {
    const t = { sources: [{ url: "https://www.reddit.com/a" }, { url: "https://ign.com/b" }, { url: "https://www.reddit.com/c" }] };
    expect([...tipSourceTypes(t)].sort()).toEqual(["news", "reddit"]);
  });
});

const tip = (id: string, urls: string[], category: Tip["category"] = "money"): Tip => ({
  id, title: id, body: "b", category, spoiler: false, hint: null, unverified: false, steps: null,
  sources: urls.map((url) => ({ name: "n", url })),
  first_seen: "2026-11-18T00:00:00Z", last_seen: "2026-11-18T00:00:00Z",
});

describe("selectTips with sources", () => {
  const A = tip("t-aaaaaaaa", ["https://www.reddit.com/1"]);
  const B = tip("t-bbbbbbbb", ["https://www.gamespot.com/1", "https://www.youtube.com/watch?v=2"], "combat");
  const C = tip("t-cccccccc", ["https://ign.com/1"]);
  const ids = (ts: Tip[]) => ts.map((t) => t.id).sort();
  it("empty = all; any-of match; combines with categories", () => {
    expect(ids(selectTips([A, B, C], { categories: [], sources: [], query: "", sort: "newest" }))).toEqual(["t-aaaaaaaa", "t-bbbbbbbb", "t-cccccccc"]);
    expect(ids(selectTips([A, B, C], { categories: [], sources: ["youtube"], query: "", sort: "newest" }))).toEqual(["t-bbbbbbbb"]);
    expect(ids(selectTips([A, B, C], { categories: [], sources: ["reddit", "youtube"], query: "", sort: "newest" }))).toEqual(["t-aaaaaaaa", "t-bbbbbbbb"]);
    expect(ids(selectTips([A, B, C], { categories: ["money"], sources: ["news"], query: "", sort: "newest" }))).toEqual(["t-cccccccc"]);
  });
});
