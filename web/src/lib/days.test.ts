import { describe, expect, it } from "vitest";
import { dayLabel, groupByDay } from "./days";

// Local-time dates so the test holds in any timezone.
const at = (y: number, m: number, d: number, h = 12) => new Date(y, m - 1, d, h).toISOString();
const NOW = new Date(2026, 10, 18, 15, 0);

describe("dayLabel", () => {
  it("Today / Yesterday / weekday + date", () => {
    expect(dayLabel(at(2026, 11, 18, 1), NOW)).toBe("Today");
    expect(dayLabel(at(2026, 11, 17, 23), NOW)).toBe("Yesterday");
    const older = dayLabel(at(2026, 11, 16), NOW);
    expect(older).not.toMatch(/Today|Yesterday/);
    expect(older).toMatch(/16/);
  });
  it("bad dates are 'Undated'", () => {
    expect(dayLabel("nope", NOW)).toBe("Undated");
  });
});

describe("groupByDay", () => {
  it("splits a sorted list into consecutive same-day runs", () => {
    const items = [
      { id: "a", first_seen: at(2026, 11, 18, 9) },
      { id: "b", first_seen: at(2026, 11, 18, 1) },
      { id: "c", first_seen: at(2026, 11, 17, 20) },
      { id: "d", first_seen: at(2026, 11, 16, 8) },
    ];
    const g = groupByDay(items, NOW);
    expect(g.map((x) => x.label.slice(0, 9))).toEqual(["Today", "Yesterday", g[2].label.slice(0, 9)]);
    expect(g.map((x) => x.items.map((i) => i.id))).toEqual([["a", "b"], ["c"], ["d"]]);
  });
  it("empty in, empty out", () => {
    expect(groupByDay([], NOW)).toEqual([]);
  });
});
