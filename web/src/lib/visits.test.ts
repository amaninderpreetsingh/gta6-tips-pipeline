import { describe, expect, it } from "vitest";
import { beginVisit, isNewTip, newCutoff, VISIT_KEY } from "./visits";

class MemStorage {
  data = new Map<string, string>();
  getItem(k: string) {
    return this.data.has(k) ? this.data.get(k)! : null;
  }
  setItem(k: string, v: string) {
    this.data.set(k, String(v));
  }
}

const NOW = new Date("2026-11-18T20:00:00Z");

describe("beginVisit", () => {
  it("uses the spec key, returns the previous visit and stores now", () => {
    expect(VISIT_KEY).toBe("gta6tips.lastVisit");
    const s = new MemStorage();
    s.setItem("gta6tips.lastVisit", "2026-11-17T09:00:00.000Z");
    expect(beginVisit(NOW, () => s as unknown as Storage)).toBe(Date.parse("2026-11-17T09:00:00Z"));
    expect(s.getItem("gta6tips.lastVisit")).toBe("2026-11-18T20:00:00.000Z");
  });

  it("first visit (nothing stored) → null, and stores now", () => {
    const s = new MemStorage();
    expect(beginVisit(NOW, () => s as unknown as Storage)).toBeNull();
    expect(s.getItem("gta6tips.lastVisit")).toBe("2026-11-18T20:00:00.000Z");
  });

  it("garbage stored value counts as a first visit", () => {
    const s = new MemStorage();
    s.setItem("gta6tips.lastVisit", "not a date");
    expect(beginVisit(NOW, () => s as unknown as Storage)).toBeNull();
  });

  it("works when getting localStorage throws", () => {
    expect(
      beginVisit(NOW, () => {
        throw new DOMException("denied", "SecurityError");
      }),
    ).toBeNull();
  });

  it("works when getItem / setItem throw", () => {
    const throwing = {
      getItem() {
        throw new Error("nope");
      },
      setItem() {
        throw new Error("quota");
      },
    } as unknown as Storage;
    expect(beginVisit(NOW, () => throwing)).toBeNull();
  });

  it("a stored read survives a throwing setItem", () => {
    const s = {
      getItem: () => "2026-11-10T00:00:00Z",
      setItem() {
        throw new Error("quota");
      },
    } as unknown as Storage;
    expect(beginVisit(NOW, () => s)).toBe(Date.parse("2026-11-10T00:00:00Z"));
  });
});

describe("newCutoff + isNewTip", () => {
  const updated = "2026-11-18T11:12:00Z";

  it("returning visitor: new = first_seen after the previous visit", () => {
    const cut = newCutoff(Date.parse("2026-11-17T12:00:00Z"), updated);
    expect(isNewTip({ first_seen: "2026-11-18T11:12:00Z" }, cut)).toBe(true);
    expect(isNewTip({ first_seen: "2026-11-17T11:10:00Z" }, cut)).toBe(false);
  });

  it("first visit: new = within 24h before tips.updated", () => {
    const cut = newCutoff(null, updated);
    expect(cut).toBe(Date.parse("2026-11-17T11:12:00Z"));
    expect(isNewTip({ first_seen: "2026-11-17T11:13:00Z" }, cut)).toBe(true);
    expect(isNewTip({ first_seen: "2026-11-17T11:10:00Z" }, cut)).toBe(false);
  });

  it("a tip seen exactly at the cutoff is not new", () => {
    const cut = Date.parse("2026-11-18T11:12:00Z");
    expect(isNewTip({ first_seen: "2026-11-18T11:12:00Z" }, cut)).toBe(false);
  });

  it("unparseable dates never badge", () => {
    expect(isNewTip({ first_seen: "garbage" }, 0)).toBe(false);
    expect(isNewTip({ first_seen: "2026-11-18T11:12:00Z" }, newCutoff(null, "garbage"))).toBe(false);
  });
});
