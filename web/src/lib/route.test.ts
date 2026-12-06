import { describe, expect, it } from "vitest";
import { pathFor, viewFromPath, viewOf } from "./route";

describe("route", () => {
  it("maps paths to views", () => {
    expect(viewFromPath("/gta6-tips/")).toBe("tips");
    expect(viewFromPath("/gta6-tips/index.html")).toBe("tips");
    expect(viewFromPath("/gta6-tips/spoilers/")).toBe("spoilers");
    expect(viewFromPath("/gta6-tips/spoilers")).toBe("spoilers");
    expect(viewFromPath("/gta6-tips/spoilers/index.html")).toBe("spoilers");
    expect(viewFromPath("/gta6-tips/t/t-12345678/")).toBe("tips");
  });

  it("builds paths under the site base", () => {
    expect(pathFor("tips")).toBe("/gta6-tips/");
    expect(pathFor("spoilers")).toBe("/gta6-tips/spoilers/");
  });

  it("spoiler tips live on the spoilers view", () => {
    expect(viewOf({ spoiler: true })).toBe("spoilers");
    expect(viewOf({ spoiler: false })).toBe("tips");
  });
});
