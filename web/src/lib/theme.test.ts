import { describe, expect, it } from "vitest";
import { readTheme, saveTheme, THEME_KEY } from "./theme";

class MemStorage {
  data = new Map<string, string>();
  getItem(k: string) {
    return this.data.has(k) ? this.data.get(k)! : null;
  }
  setItem(k: string, v: string) {
    this.data.set(k, String(v));
  }
  removeItem(k: string) {
    this.data.delete(k);
  }
}
const throwing = () => {
  throw new Error("blocked");
};

describe("theme storage", () => {
  it("uses the key index.html reads", () => {
    expect(THEME_KEY).toBe("gta6tips.theme");
  });

  it("round-trips light and dark; auto removes the key", () => {
    const s = new MemStorage();
    const get = () => s as unknown as Storage;
    expect(readTheme(get)).toBe("auto");
    saveTheme("dark", get);
    expect(s.getItem(THEME_KEY)).toBe("dark");
    expect(readTheme(get)).toBe("dark");
    saveTheme("light", get);
    expect(readTheme(get)).toBe("light");
    saveTheme("auto", get);
    expect(s.data.has(THEME_KEY)).toBe(false);
    expect(readTheme(get)).toBe("auto");
  });

  it("unknown stored values read as auto", () => {
    const s = new MemStorage();
    s.setItem(THEME_KEY, "sepia");
    expect(readTheme(() => s as unknown as Storage)).toBe("auto");
  });

  it("storage that throws → auto, and saving does not throw", () => {
    expect(readTheme(throwing)).toBe("auto");
    expect(() => saveTheme("dark", throwing)).not.toThrow();
  });
});
