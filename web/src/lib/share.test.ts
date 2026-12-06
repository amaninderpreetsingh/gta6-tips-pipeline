import { describe, expect, it } from "vitest";
import { safeHref, tipIdFromHash } from "./share";

describe("tipIdFromHash", () => {
  it("reads #t-<hex> as the tip id", () => {
    expect(tipIdFromHash("#t-e93b73fb")).toBe("t-e93b73fb");
  });
  it("tolerates a doubled prefix #t-t-<hex>", () => {
    expect(tipIdFromHash("#t-t-e93b73fb")).toBe("t-e93b73fb");
  });
  it("ignores anything else", () => {
    for (const h of ["", "#", "#top", "#t-", "#t-xyz", "#t-e93b73fb\"><img>"]) {
      expect(tipIdFromHash(h), h).toBeNull();
    }
  });
});

describe("safeHref", () => {
  it("passes http(s) urls", () => {
    expect(safeHref("https://www.gamespot.com/a")).toBe("https://www.gamespot.com/a");
    expect(safeHref("http://example.com/")).toBe("http://example.com/");
  });
  it("rejects other schemes and junk", () => {
    for (const u of ["javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,x", "vbscript:x", "/relative", "", "ftp://x"]) {
      expect(safeHref(u), u).toBeNull();
    }
  });
});
