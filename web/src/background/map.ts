// Procedural coastal street map (pure, deterministic for a given seed + size):
// an orthogonal grid of uneven blocks, a few diagonal avenues, a wavy
// coastline with water to the east, and a GPS route along the grid roads.

export interface Pt {
  x: number;
  y: number;
}
export type Seg = [Pt, Pt];

export interface StreetMap {
  width: number;
  height: number;
  /** Small streets (thin single lines). */
  minor: Seg[];
  /** Arterials (drawn as cased roads). */
  major: Seg[];
  /** Diagonal avenues, already cut at the coast; each is a polyline. */
  avenues: Pt[][];
  /** Coastline from top to bottom; water lies to its right. */
  coast: Pt[];
  /** A few blocks drawn as parks (hatched). [x, y, w, h]. */
  parks: [number, number, number, number][];
  /** GPS route along the road graph from start (first) to destination (last). */
  route: Pt[];
}

export interface MapOptions {
  width: number;
  height: number;
  seed: number;
  /** Block size range in CSS px (smaller screens use smaller blocks). */
  block: [number, number];
  /** Route start must lie in this y band, destination in the other (CSS px). */
  startBand: [number, number];
  endBand: [number, number];
  /**
   * x range (share of width) for the route's start and destination. Default keeps
   * the old layout; a wide map centres it so the camera can swing it either way.
   */
  routeX?: { start: [number, number]; end: [number, number] };
}

/** mulberry32: tiny seeded PRNG, returns [0, 1). */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function ticks(rand: () => number, from: number, to: number, [lo, hi]: [number, number]): number[] {
  const out: number[] = [];
  for (let v = from + rand() * lo; v < to; v += lo + rand() * (hi - lo)) out.push(Math.round(v));
  out.push(Math.round(to + lo));
  return out;
}

export function generateMap(o: MapOptions): StreetMap {
  const rand = rng(o.seed);
  const { width: W, height: H } = o;
  const p1 = rand() * 6.28;
  const p2 = rand() * 6.28;
  const coastAt = (y: number) =>
    W * (0.83 + 0.05 * Math.sin(y / 190 + p1) + 0.025 * Math.sin(y / 61 + p2)) + Math.min(W, 900) * 0.04;
  const onLand = (x: number, y: number) => x < coastAt(y) - 8;

  const coast: Pt[] = [];
  for (let y = -10; y <= H + 10; y += 8) coast.push({ x: coastAt(y), y });

  const xs = ticks(rand, -30, W, o.block);
  const ys = ticks(rand, -30, H, [o.block[0] * 0.8, o.block[1] * 0.9]);
  const nx = xs.length;
  const ny = ys.length;
  const arterialX = new Set<number>();
  const arterialY = new Set<number>();
  for (let i = Math.floor(rand() * 3); i < nx; i += 3 + Math.floor(rand() * 2)) arterialX.add(i);
  for (let j = Math.floor(rand() * 3); j < ny; j += 3 + Math.floor(rand() * 2)) arterialY.add(j);

  // Road graph on grid nodes. Edge weights favour arterials, like a router would.
  const node = (i: number, j: number) => j * nx + i;
  const land = (i: number, j: number) => onLand(xs[i], ys[j]);
  const adj: { to: number; w: number }[][] = Array.from({ length: nx * ny }, () => []);
  const minor: Seg[] = [];
  const major: Seg[] = [];
  const addEdge = (i1: number, j1: number, i2: number, j2: number, arterial: boolean) => {
    if (!land(i1, j1) || !land(i2, j2)) return;
    if (!arterial && rand() < 0.14) return; // dead ends / big blocks
    const a = { x: xs[i1], y: ys[j1] };
    const b = { x: xs[i2], y: ys[j2] };
    (arterial ? major : minor).push([a, b]);
    const len = Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
    const w = len * (arterial ? 0.7 : 1) * (1 + rand() * 0.5);
    adj[node(i1, j1)].push({ to: node(i2, j2), w });
    adj[node(i2, j2)].push({ to: node(i1, j1), w });
  };
  for (let j = 0; j < ny; j++) {
    for (let i = 0; i < nx; i++) {
      if (i + 1 < nx) addEdge(i, j, i + 1, j, arterialY.has(j));
      if (j + 1 < ny) addEdge(i, j, i, j + 1, arterialX.has(i));
    }
  }

  // Diagonal avenues: straight lines across the grid, cut where they hit water.
  const avenues: Pt[][] = [];
  const nAve = 2 + Math.floor(rand() * 2);
  for (let k = 0; k < nAve; k++) {
    const x0 = W * (rand() * 0.6 - 0.1);
    const y0 = H * (k / nAve) + rand() * (H / nAve) * 0.5;
    const slope = (rand() < 0.5 ? -1 : 1) * (0.45 + rand() * 0.6);
    let cur: Pt[] = [];
    for (let x = x0; x <= W + 40; x += 6) {
      const y = y0 + (x - x0) * slope;
      if (onLand(x, y) && y > -40 && y < H + 40) cur.push({ x, y });
      else if (cur.length) {
        if (cur.length > 1) avenues.push(cur);
        cur = [];
      }
    }
    if (cur.length > 1) avenues.push(cur);
  }

  // Parks: a handful of land blocks, hatched later.
  const parks: StreetMap["parks"] = [];
  for (let tries = 0; tries < 40 && parks.length < Math.max(2, Math.round((W * H) / 400000)); tries++) {
    const i = 1 + Math.floor(rand() * (nx - 3));
    const j = 1 + Math.floor(rand() * (ny - 3));
    if (land(i + 1, j) && land(i + 1, j + 1)) {
      parks.push([xs[i] + 5, ys[j] + 5, xs[i + 1] - xs[i] - 10, ys[j + 1] - ys[j] - 10]);
    }
  }

  const pick = (band: [number, number], xFrom: number, xTo: number): number[] => {
    const out: number[] = [];
    for (let j = 0; j < ny; j++) {
      if (ys[j] < band[0] || ys[j] > band[1]) continue;
      for (let i = 0; i < nx; i++) {
        if (xs[i] >= W * xFrom && xs[i] <= W * xTo && land(i, j) && adj[node(i, j)].length) out.push(node(i, j));
      }
    }
    return out;
  };
  const rx = o.routeX ?? { start: [0.08, 0.45], end: [0.35, 0.8] };
  const starts = pick(o.startBand, rx.start[0], rx.start[1]);
  const ends = pick(o.endBand, rx.end[0], rx.end[1]);
  let route: Pt[] = [];
  if (starts.length && ends.length) {
    const s = starts[Math.floor(rand() * starts.length)];
    const prev = dijkstra(adj, s);
    // Prefer a random reachable destination; fall back to any reachable one.
    const order = shuffle(ends, rand);
    const e = order.find((n) => prev.dist[n] < Infinity && n !== s);
    if (e !== undefined) {
      const path: number[] = [];
      for (let n = e; n !== -1; n = prev.prev[n]) path.push(n);
      route = path.reverse().map((n) => ({ x: xs[n % nx], y: ys[Math.floor(n / nx)] }));
    }
  }

  return { width: W, height: H, minor, major, avenues, coast, parks, route };
}

/** Fisher-Yates with the seeded rng: same order in every JS engine. */
export function shuffle<T>(items: readonly T[], rand: () => number): T[] {
  const a = items.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

function dijkstra(adj: { to: number; w: number }[][], src: number) {
  const n = adj.length;
  const dist = new Float64Array(n).fill(Infinity);
  const prev = new Int32Array(n).fill(-1);
  const done = new Uint8Array(n);
  dist[src] = 0;
  // Binary heap of [dist, node].
  const heap: [number, number][] = [[0, src]];
  const push = (item: [number, number]) => {
    heap.push(item);
    for (let i = heap.length - 1; i > 0; ) {
      const p = (i - 1) >> 1;
      if (heap[p][0] <= heap[i][0]) break;
      [heap[p], heap[i]] = [heap[i], heap[p]];
      i = p;
    }
  };
  const pop = (): [number, number] => {
    const top = heap[0];
    const last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      for (let i = 0; ; ) {
        const l = 2 * i + 1;
        const r = l + 1;
        let m = i;
        if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
        if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
        if (m === i) break;
        [heap[m], heap[i]] = [heap[i], heap[m]];
        i = m;
      }
    }
    return top;
  };
  while (heap.length) {
    const [d, u] = pop();
    if (done[u]) continue;
    done[u] = 1;
    for (const { to, w } of adj[u]) {
      if (d + w < dist[to]) {
        dist[to] = d + w;
        prev[to] = u;
        push([dist[to], to]);
      }
    }
  }
  return { dist, prev };
}

/** Total length of a polyline. */
export function polylineLength(pts: Pt[]): number {
  let L = 0;
  for (let i = 1; i < pts.length; i++) L += Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y);
  return L;
}

/** The first `t` (0..1) of a polyline by length, ending at an interpolated point. */
export function routeSlice(pts: Pt[], t: number): Pt[] {
  if (pts.length < 2) return pts.slice();
  const want = polylineLength(pts) * Math.min(1, Math.max(0, t));
  const out: Pt[] = [pts[0]];
  let acc = 0;
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1];
    const b = pts[i];
    const seg = Math.hypot(b.x - a.x, b.y - a.y);
    if (acc + seg >= want) {
      const f = seg === 0 ? 0 : (want - acc) / seg;
      out.push({ x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f });
      return out;
    }
    acc += seg;
    out.push(b);
  }
  return out;
}


/**
 * Camera origin on one axis: keeps `head` at `anchor` (0..1, default the middle)
 * of a `view`-long window, clamped so the window stays inside 0..size.
 */
export function followCamera(head: number, view: number, size: number, anchor = 0.5): number {
  return Math.min(Math.max(0, size - view), Math.max(0, head - view * anchor));
}

/** Visible map on either side of the page column (CSS px), and the viewport width. */
export interface Gutters {
  left: number;
  right: number;
  width: number;
}

/** Side margins narrower than this can't show the route: fall back to a gentle sway. */
export const MIN_GUTTER = 100; // 1440px laptops have ~128px margins
/** How long the head lingers at each side of its swing (higher = longer, faster crossing). */
const DWELL = 2.5;

/**
 * Where across the screen (0..1) the camera keeps the GPS head at scroll `t`.
 * It swings left → right → left → right over the page (1.5 cycles), so the map
 * slides sideways with every scroll. With wide side margins the swing runs
 * between the margin centres, so the route draws where it isn't covered by
 * cards; otherwise it sways between 0.3 and 0.7.
 */
export function headAnchor(t: number, g: Gutters | null): number {
  // Eased so the head lingers in each margin and crosses quickly between them.
  const c = Math.cos(2 * Math.PI * 1.5 * Math.min(1, Math.max(0, t)));
  const swing = 0.5 - (0.5 * Math.tanh(DWELL * c)) / Math.tanh(DWELL);
  if (g && g.width > 0 && g.left >= MIN_GUTTER && g.right >= MIN_GUTTER) {
    const a = g.left / 2 / g.width;
    const b = 1 - g.right / 2 / g.width;
    return a + (b - a) * swing;
  }
  return 0.3 + 0.4 * swing;
}

/** Point `d` px along a polyline (clamped to its ends). */
export function pointAt(pts: Pt[], d: number): Pt {
  if (pts.length === 1 || d <= 0) return pts[0];
  let acc = 0;
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1];
    const b = pts[i];
    const seg = Math.hypot(b.x - a.x, b.y - a.y);
    if (acc + seg >= d) {
      const f = seg === 0 ? 0 : (d - acc) / seg;
      return { x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f };
    }
    acc += seg;
  }
  return pts[pts.length - 1];
}

/**
 * Long drivable lines for traffic: arterial segments joined end to end into
 * straight runs, plus the diagonal avenues.
 */
export function trafficLanes(m: StreetMap, minLength = 160): Pt[][] {
  const runs = (horizontal: boolean): Pt[][] => {
    const byLine = new Map<number, Seg[]>();
    for (const [a, b] of m.major) {
      if ((a.y === b.y) !== horizontal) continue;
      const k = horizontal ? a.y : a.x;
      const s: Seg = (horizontal ? a.x <= b.x : a.y <= b.y) ? [a, b] : [b, a];
      byLine.set(k, [...(byLine.get(k) ?? []), s]);
    }
    const out: Pt[][] = [];
    for (const k of [...byLine.keys()].sort((p, q) => p - q)) {
      const segs = byLine.get(k)!.slice();
      segs.sort((s, t) => (horizontal ? s[0].x - t[0].x : s[0].y - t[0].y));
      let cur: Pt[] = [];
      for (const [a, b] of segs) {
        const last = cur[cur.length - 1];
        if (last && last.x === a.x && last.y === a.y) cur.push(b);
        else {
          if (cur.length > 1) out.push(cur);
          cur = [a, b];
        }
      }
      if (cur.length > 1) out.push(cur);
    }
    return out;
  };
  return [...runs(true), ...runs(false), ...m.avenues].filter((l) => polylineLength(l) >= minLength);
}

export interface Car {
  lane: number;
  /** Start position along the lane (px). */
  phase: number;
  /** Lane px travelled per px of scroll distance; the sign is the direction. */
  speed: number;
}

/** Seeded cars spread over the lanes. */
export function makeCars(lanes: Pt[][], n: number, seed: number): Car[] {
  if (!lanes.length) return [];
  const rand = rng(seed ^ 0x5eed);
  return Array.from({ length: n }, () => {
    const lane = Math.floor(rand() * lanes.length);
    return {
      lane,
      phase: rand() * polylineLength(lanes[lane]),
      speed: (rand() < 0.5 ? -1 : 1) * (0.35 + rand() * 0.65),
    };
  });
}

/**
 * Where each car is after `dist` px of scroll: it drives along its lane and
 * turns back at the ends (ping-pong), so the result is a pure function of dist.
 */
export function carPositions(lanes: Pt[][], cars: Car[], dist: number): Pt[] {
  return cars.map((c) => {
    const lane = lanes[c.lane];
    const L = polylineLength(lane);
    if (L === 0) return lane[0];
    const s = (((c.phase + c.speed * dist) % (2 * L)) + 2 * L) % (2 * L);
    return pointAt(lane, s <= L ? s : 2 * L - s);
  });
}
