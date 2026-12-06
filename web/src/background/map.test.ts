import { describe, expect, it } from "vitest";
import {
  carPositions,
  followCamera,
  headAnchor,
  MIN_GUTTER,
  generateMap,
  makeCars,
  pointAt,
  polylineLength,
  rng,
  routeSlice,
  shuffle,
  trafficLanes,
  type MapOptions,
  type Pt,
} from "./map";

const DESKTOP: MapOptions = { width: 1280, height: 1440, seed: 6, block: [60, 130], startBand: [100, 260], endBand: [1100, 1380] };
const PHONE: MapOptions = { width: 390, height: 1520, seed: 6, block: [44, 92], startBand: [100, 260], endBand: [1150, 1450] };

const key = (a: Pt, b: Pt) => {
  const [p, q] = [`${a.x},${a.y}`, `${b.x},${b.y}`].sort();
  return `${p}|${q}`;
};

describe("rng", () => {
  it("is deterministic per seed and in [0,1)", () => {
    const a = rng(42);
    const b = rng(42);
    const xs = Array.from({ length: 50 }, () => a());
    expect(Array.from({ length: 50 }, () => b())).toEqual(xs);
    expect(xs.every((x) => x >= 0 && x < 1)).toBe(true);
    expect(rng(43)()).not.toBe(xs[0]);
  });
});

describe("generateMap", () => {
  it("is deterministic: same options → identical map", () => {
    expect(generateMap(DESKTOP)).toEqual(generateMap(DESKTOP));
    expect(generateMap(PHONE)).toEqual(generateMap(PHONE));
  });

  it("a different seed gives a different map", () => {
    expect(generateMap({ ...DESKTOP, seed: 7 }).minor).not.toEqual(generateMap(DESKTOP).minor);
  });

  it("has a street grid that is mostly orthogonal, a few diagonals and a coastline", () => {
    for (const o of [DESKTOP, PHONE]) {
      const m = generateMap(o);
      const segs = [...m.minor, ...m.major];
      expect(segs.length).toBeGreaterThan(80);
      expect(segs.every(([a, b]) => a.x === b.x || a.y === b.y)).toBe(true);
      expect(m.major.length).toBeGreaterThan(10);
      expect(m.avenues.length).toBeGreaterThanOrEqual(1);
      expect(m.avenues.length).toBeLessThanOrEqual(8);
      expect(m.coast.length).toBeGreaterThan(50);
      // Coast spans the map top to bottom, inside the width.
      expect(m.coast[0].y).toBeLessThanOrEqual(0);
      expect(m.coast[m.coast.length - 1].y).toBeGreaterThanOrEqual(o.height);
      expect(m.coast.every((p) => p.x > o.width * 0.5 && p.x < o.width * 1.1)).toBe(true);
    }
  });

  it("phones get smaller blocks (more streets per px²) than desktop", () => {
    const d = generateMap(DESKTOP);
    const p = generateMap(PHONE);
    const density = (m: typeof d) => (m.minor.length + m.major.length) / (m.width * m.height);
    expect(density(p)).toBeGreaterThan(density(d));
  });

  it("routes from the start band to the end band along existing road segments", () => {
    for (let seed = 1; seed <= 40; seed++) {
      for (const base of [DESKTOP, PHONE]) {
        const o = { ...base, seed };
        const m = generateMap(o);
        expect(m.route.length, `seed ${seed} ${o.width}`).toBeGreaterThan(3);
        const roads = new Set([...m.minor, ...m.major].map(([a, b]) => key(a, b)));
        for (let i = 1; i < m.route.length; i++) {
          expect(roads.has(key(m.route[i - 1], m.route[i])), `seed ${seed} step ${i}`).toBe(true);
        }
        const s = m.route[0];
        const e = m.route[m.route.length - 1];
        expect(s.y).toBeGreaterThanOrEqual(o.startBand[0]);
        expect(s.y).toBeLessThanOrEqual(o.startBand[1]);
        expect(e.y).toBeGreaterThanOrEqual(o.endBand[0]);
        expect(e.y).toBeLessThanOrEqual(o.endBand[1]);
      }
    }
  });
});

describe("routeSlice", () => {
  // An L: 30 right then 40 down (length 70).
  const L: Pt[] = [
    { x: 0, y: 0 },
    { x: 30, y: 0 },
    { x: 30, y: 40 },
  ];

  it("t=0 is just the start, t=1 the whole route", () => {
    expect(routeSlice(L, 0)).toEqual([{ x: 0, y: 0 }, { x: 0, y: 0 }]);
    expect(routeSlice(L, 1)).toEqual(L);
  });

  it("length is proportional to t and ends on the route", () => {
    expect(polylineLength(routeSlice(L, 0.5))).toBeCloseTo(35);
    expect(routeSlice(L, 0.5).at(-1)).toEqual({ x: 30, y: 5 });
    expect(routeSlice(L, 0.2).at(-1)).toEqual({ x: 14, y: 0 });
  });

  it("clamps t outside 0..1", () => {
    expect(routeSlice(L, 2)).toEqual(L);
    expect(polylineLength(routeSlice(L, -1))).toBe(0);
  });
});

describe("shuffle", () => {
  it("is a seeded permutation that does not depend on Array.prototype.sort", () => {
    const xs = Array.from({ length: 20 }, (_, i) => i);
    const a = shuffle(xs, rng(3));
    expect(shuffle(xs, rng(3))).toEqual(a);
    expect([...a].sort((p, q) => p - q)).toEqual(xs);
    expect(a).not.toEqual(xs);
    expect(xs).toEqual(Array.from({ length: 20 }, (_, i) => i)); // input untouched
    const sort = Array.prototype.sort;
    Array.prototype.sort = function () {
      throw new Error("sort must not be used");
    };
    try {
      expect(shuffle(xs, rng(3))).toEqual(a);
    } finally {
      Array.prototype.sort = sort;
    }
  });
});

describe("followCamera", () => {
  it("centres the head in the view, clamped so the view stays inside the map", () => {
    expect(followCamera(100, 400, 520)).toBe(0); // near the start edge
    expect(followCamera(300, 400, 520)).toBe(100); // centred
    expect(followCamera(500, 400, 520)).toBe(120); // clamped at size - view
    expect(followCamera(300, 600, 520)).toBe(0); // view wider than the map
  });

  it("moves sideways when the route turns (horizontal camera follows head.x)", () => {
    const m = generateMap({ ...DESKTOP, width: Math.round(1280 * 1.3) });
    const xs = [0, 0.25, 0.5, 0.75, 1].map((t) => followCamera(routeSlice(m.route, t).at(-1)!.x, 1280, m.width));
    expect(new Set(xs).size).toBeGreaterThan(1);
    for (const x of xs) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(m.width - 1280);
    }
  });
});

describe("pointAt", () => {
  const L: Pt[] = [
    { x: 0, y: 0 },
    { x: 30, y: 0 },
    { x: 30, y: 40 },
  ];
  it("walks the polyline by length and clamps at both ends", () => {
    expect(pointAt(L, -5)).toEqual({ x: 0, y: 0 });
    expect(pointAt(L, 15)).toEqual({ x: 15, y: 0 });
    expect(pointAt(L, 50)).toEqual({ x: 30, y: 20 });
    expect(pointAt(L, 999)).toEqual({ x: 30, y: 40 });
  });
});

describe("traffic", () => {
  const onLane = (lane: Pt[], q: Pt) =>
    lane.slice(1).some((b, i) => {
      const a = lane[i];
      const cross = (b.x - a.x) * (q.y - a.y) - (b.y - a.y) * (q.x - a.x);
      const len = Math.hypot(b.x - a.x, b.y - a.y);
      const within =
        Math.min(a.x, b.x) - 0.01 <= q.x && q.x <= Math.max(a.x, b.x) + 0.01 && Math.min(a.y, b.y) - 0.01 <= q.y && q.y <= Math.max(a.y, b.y) + 0.01;
      return within && Math.abs(cross) / (len || 1) < 0.01;
    });

  for (const o of [DESKTOP, PHONE]) {
    it(`lanes are long arterial runs or avenues (${o.width}px)`, () => {
      const m = generateMap(o);
      const lanes = trafficLanes(m);
      expect(lanes.length).toBeGreaterThan(4);
      for (const l of lanes) expect(polylineLength(l)).toBeGreaterThanOrEqual(160);
      // Straight runs are built only from arterial segments.
      const major = new Set(m.major.flatMap(([a, b]) => [`${a.x},${a.y}|${b.x},${b.y}`, `${b.x},${b.y}|${a.x},${a.y}`]));
      const straight = lanes.filter((l) => !m.avenues.includes(l));
      for (const l of straight) for (let i = 1; i < l.length; i++) expect(major.has(`${l[i - 1].x},${l[i - 1].y}|${l[i].x},${l[i].y}`)).toBe(true);
    });

    it(`cars are seeded, stay on their lane, and move only with scroll distance (${o.width}px)`, () => {
      const m = generateMap(o);
      const lanes = trafficLanes(m);
      const cars = makeCars(lanes, 16, 6);
      expect(cars).toEqual(makeCars(lanes, 16, 6));
      expect(cars).toHaveLength(16);
      expect(new Set(cars.map((c) => Math.sign(c.speed))).size).toBe(2); // both directions
      for (const d of [0, 137, 2500, 99999]) {
        const pos = carPositions(lanes, cars, d);
        expect(pos).toEqual(carPositions(lanes, cars, d)); // pure function of distance
        pos.forEach((q, i) => expect(onLane(lanes[cars[i].lane], q), `car ${i} at ${d}`).toBe(true));
      }
      const a = carPositions(lanes, cars, 0);
      const b = carPositions(lanes, cars, 400);
      expect(a.filter((q, i) => q.x !== b[i].x || q.y !== b[i].y).length).toBeGreaterThan(12);
    });
  }

  it("ping-pongs at lane ends instead of jumping", () => {
    const lane: Pt[] = [
      { x: 0, y: 0 },
      { x: 100, y: 0 },
    ];
    const car = [{ lane: 0, phase: 90, speed: 1 }];
    expect(carPositions([lane], car, 5)[0]).toEqual({ x: 95, y: 0 });
    expect(carPositions([lane], car, 20)[0]).toEqual({ x: 90, y: 0 }); // 110 → bounced back to 90
    expect(carPositions([lane], car, -100)[0]).toEqual({ x: 10, y: 0 });
  });
});

describe("followCamera anchor", () => {
  it("keeps the head at the anchor fraction of the view", () => {
    expect(followCamera(1000, 400, 3000, 0.25)).toBe(900);
    expect(followCamera(1000, 400, 3000, 0.75)).toBe(700);
    expect(followCamera(100, 400, 3000, 0.75)).toBe(0); // clamped at 0
  });
});

describe("headAnchor", () => {
  const wide = { left: 240, right: 240, width: 1920 };
  it("swings between the side-margin centres on wide screens (1.5 cycles)", () => {
    const a = 120 / 1920;
    const b = 1 - 120 / 1920;
    expect(headAnchor(0, wide)).toBeCloseTo(a);
    expect(headAnchor(1 / 3, wide)).toBeCloseTo(b);
    expect(headAnchor(2 / 3, wide)).toBeCloseTo(a);
    expect(headAnchor(1, wide)).toBeCloseTo(b);
  });
  it("sways 0.3..0.7 when the margins are too narrow or unknown", () => {
    const narrow = { left: MIN_GUTTER - 1, right: 300, width: 1024 };
    for (const g of [narrow, null]) {
      expect(headAnchor(0, g)).toBeCloseTo(0.3);
      expect(headAnchor(1 / 3, g)).toBeCloseTo(0.7);
    }
  });
  it("is a pure function of t (same scroll, same frame) and clamps t", () => {
    expect(headAnchor(0.42, wide)).toBe(headAnchor(0.42, wide));
    expect(headAnchor(-1, wide)).toBe(headAnchor(0, wide));
    expect(headAnchor(2, wide)).toBe(headAnchor(1, wide));
  });
});

describe("routeX", () => {
  it("puts the route's start and destination inside the requested x bands", () => {
    for (const seed of [1, 6, 9, 13]) {
      const m = generateMap({
        width: 2880, height: 2600, seed, block: [60, 130],
        startBand: [100, 400], endBand: [2000, 2400],
        routeX: { start: [0.38, 0.52], end: [0.48, 0.62] },
      });
      if (m.route.length < 2) continue;
      const s = m.route[0].x / m.width;
      const e = m.route.at(-1)!.x / m.width;
      expect(s).toBeGreaterThanOrEqual(0.38);
      expect(s).toBeLessThanOrEqual(0.52);
      expect(e).toBeGreaterThanOrEqual(0.48);
      expect(e).toBeLessThanOrEqual(0.62);
    }
  });
});
