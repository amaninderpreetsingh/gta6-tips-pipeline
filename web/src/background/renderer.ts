// Imperative canvas driver for the street-map background.
// The static map is drawn once into an offscreen layer; a frame is just a crop
// of that layer (the "camera") plus the partial route and the traffic, and
// frames are drawn ONLY on scroll, resize or theme change (rAF-coalesced).
// No loop runs while the page is idle. Everything in a frame is a pure function
// of scroll progress, so the same scroll position always gives the same frame.

import { isDark, THEME_EVENT } from "@/lib/theme";
import {
  carPositions,
  followCamera,
  headAnchor,
  type Gutters,
  generateMap,
  makeCars,
  routeSlice,
  trafficLanes,
  type Car,
  type Pt,
  type StreetMap,
} from "./map";

const SEED = 6;
const MAX_DPR = 2;
/** Offscreen layer pixel budget: touch devices (iOS caps canvas memory) vs mouse/desktop. */
const MAX_LAYER_PX = 9_000_000;
const MAX_LAYER_PX_DESKTOP = 16_000_000;
/** How far the map pans over a full page scroll, as a share of the viewport height. */
const TRAVEL = 1.6;
/** Map width as a share of the viewport width: room for the camera to swing sideways. */
const WIDEN = 1.5;
const WIDEN_DESKTOP = 2;
/** Extra zoom reached at the bottom of the page (1 → 1 + ZOOM). */
const ZOOM = 0.12;
/** Vehicles on the arterials; they drive only while the page scrolls. More on wide maps. */
const CARS = 18;
const CARS_DESKTOP = 40;
const DESKTOP = 1024;
/** Lane px a speed-1 car drives over a full page scroll, as a share of the viewport height. */
const DRIVE = 3;

interface Palette {
  paper: string;
  ink: string; // "r,g,b"
  minor: number;
  major: number;
  coast: number;
  hatch: number;
  route: string;
  routeAlpha: number;
}

// Strengths are chosen so every text colour keeps >= 4.5:1 against any map pixel
// (checked by e2e/background.spec.ts).
const LIGHT: Palette = {
  paper: "#f4f1ea",
  ink: "27,27,27",
  minor: 0.08,
  major: 0.11,
  coast: 0.12,
  hatch: 0.06,
  route: "163,32,27",
  routeAlpha: 0.2,
};
const DARK: Palette = {
  paper: "#161514",
  ink: "233,228,218",
  minor: 0.05,
  major: 0.07,
  coast: 0.08,
  hatch: 0.04,
  route: "163,32,27",
  routeAlpha: 0.3,
};

/**
 * Opaque colour = `rgb` laid over the paper at opacity `a`. Strokes use these
 * solid colours (not alpha), so overlapping roads never stack up darker than
 * the darkest palette colour and the contrast bound holds everywhere.
 */
function mix(p: Palette, rgb: string, a: number): string {
  const bg = [1, 3, 5].map((i) => parseInt(p.paper.slice(i, i + 2), 16));
  const fg = rgb.split(",").map(Number);
  return `rgb(${bg.map((b, i) => Math.round(b * (1 - a) + fg[i] * a)).join(",")})`;
}

function strokeSegs(ctx: CanvasRenderingContext2D, segs: [Pt, Pt][]) {
  ctx.beginPath();
  for (const [a, b] of segs) {
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
  }
  ctx.stroke();
}

function strokeLines(ctx: CanvasRenderingContext2D, lines: Pt[][]) {
  ctx.beginPath();
  for (const l of lines) {
    ctx.moveTo(l[0].x, l[0].y);
    for (let i = 1; i < l.length; i++) ctx.lineTo(l[i].x, l[i].y);
  }
  ctx.stroke();
}

function drawBase(ctx: CanvasRenderingContext2D, m: StreetMap, p: Palette, scale: number) {
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.fillStyle = p.paper;
  ctx.fillRect(0, 0, m.width, m.height);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  // Water: horizontal hatching east of the coast.
  ctx.strokeStyle = mix(p, p.ink, p.hatch);
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (const c of m.coast) {
    ctx.moveTo(c.x + 6, c.y);
    ctx.lineTo(m.width + 20, c.y);
  }
  ctx.stroke();

  // Parks: diagonal hatching inside a thin outline.
  for (const [x, y, w, h] of m.parks) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, w, h);
    ctx.clip();
    ctx.beginPath();
    for (let d = -h; d < w; d += 6) {
      ctx.moveTo(x + d, y + h);
      ctx.lineTo(x + d + h, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  ctx.strokeStyle = mix(p, p.ink, p.minor);
  ctx.lineWidth = 1;
  strokeSegs(ctx, m.minor);

  // Arterials + avenues as cased roads: dark casing, then paper fill.
  ctx.strokeStyle = mix(p, p.ink, p.major);
  ctx.lineWidth = 5;
  strokeSegs(ctx, m.major);
  strokeLines(ctx, m.avenues);
  ctx.strokeStyle = p.paper;
  ctx.lineWidth = 3;
  strokeSegs(ctx, m.major);
  strokeLines(ctx, m.avenues);

  ctx.strokeStyle = mix(p, p.ink, p.coast);
  ctx.lineWidth = 1.25;
  strokeLines(ctx, [m.coast]);
}

function drawRoute(ctx: CanvasRenderingContext2D, route: Pt[], part: Pt[], t: number, p: Palette) {
  if (route.length < 2) return;
  const color = mix(p, p.route, p.routeAlpha);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  if (part.length > 1) {
    // Paper casing hides streets under the route so it reads cleanly.
    ctx.strokeStyle = p.paper;
    ctx.lineWidth = 6;
    strokeLines(ctx, [part]);
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    strokeLines(ctx, [part]);
  }
  const marker = (c: Pt, r: number, fill: boolean) => {
    ctx.fillStyle = p.paper;
    ctx.beginPath();
    ctx.arc(c.x, c.y, r + 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(c.x, c.y, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(c.x, c.y, fill ? r * 0.55 : r * 0.28, 0, Math.PI * 2);
    ctx.fill();
  };
  marker(route[0], 7, false); // start ◎
  marker(route[route.length - 1], 8, true); // destination ◉
  const head = part[part.length - 1];
  if (t > 0 && t < 1) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(head.x, head.y, 4, 0, Math.PI * 2);
    ctx.fill();
  }
}

/** Small cased dots on the arterials; only those inside the camera view are drawn. */
function drawCars(
  ctx: CanvasRenderingContext2D,
  pos: Pt[],
  p: Palette,
  x0: number,
  y0: number,
  w: number,
  h: number,
) {
  const fill = mix(p, p.ink, p.coast); // no darker than the coastline stroke
  const seen = pos.filter((c) => c.x > x0 - 9 && c.x < x0 + w + 9 && c.y > y0 - 9 && c.y < y0 + h + 9);
  ctx.fillStyle = p.paper;
  ctx.beginPath();
  for (const c of seen) {
    ctx.moveTo(c.x + 5.5, c.y);
    ctx.arc(c.x, c.y, 5.5, 0, Math.PI * 2);
  }
  ctx.fill();
  ctx.fillStyle = fill;
  ctx.beginPath();
  for (const c of seen) {
    ctx.moveTo(c.x + 3.5, c.y);
    ctx.arc(c.x, c.y, 3.5, 0, Math.PI * 2);
  }
  ctx.fill();
}

/** Starts drawing into `canvas`; returns a cleanup function. */
export function mountStreetMap(canvas: HTMLCanvasElement): () => void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return () => {};
  const reducedMq = window.matchMedia("(prefers-reduced-motion: reduce)");
  const darkMq = window.matchMedia("(prefers-color-scheme: dark)");

  let map: StreetMap | null = null;
  let layer: HTMLCanvasElement | null = null;
  let layerScale = 1;
  let layerDpr = 0;
  let genWidth = 0;
  let genHeight = 0;
  let genReduced = false;
  let travel = 0;
  let lanes: Pt[][] = [];
  let cars: Car[] = [];
  let gutters: Gutters | null = null;
  let dpr = 1;
  let frame = 0;
  let needsLayout = true;

  const palette = () => (isDark() ? DARK : LIGHT);

  const layout = () => {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
    canvas.width = Math.round(vw * dpr);
    canvas.height = Math.round(vh * dpr);
    const reduced = reducedMq.matches;
    // Regenerate only when the width changes or the viewport grows past the map
    // (mobile URL-bar resizes must not reshuffle the streets).
    if (!map || vw !== genWidth || vh > genHeight || reduced !== genReduced) {
      genWidth = vw;
      genHeight = Math.max(vh, genHeight);
      genReduced = reduced;
      travel = reduced ? 0 : Math.round(genHeight * TRAVEL);
      // Reduced motion keeps the old single-screen-wide map: no sideways camera.
      const phone = vw < 640;
      map = generateMap({
        width: reduced ? vw : Math.round(vw * (vw >= DESKTOP ? WIDEN_DESKTOP : WIDEN)),
        height: genHeight + travel,
        seed: SEED,
        block: phone ? [44, 92] : [60, 130],
        startBand: [genHeight * 0.1, genHeight * 0.3],
        endBand: [travel + genHeight * 0.6, travel + genHeight * 0.88],
        // Wide maps: keep the route near the middle so the camera can swing it
        // into either side margin without hitting the map edge.
        routeX: reduced ? undefined : { start: [0.38, 0.52], end: [0.48, 0.62] },
      });
      lanes = trafficLanes(map);
      cars = makeCars(lanes, vw >= DESKTOP ? CARS_DESKTOP : CARS, SEED);
      layer = null;
    }
    // Map visible beside the page column (where the route and traffic can be seen).
    const pg = document.querySelector(".page");
    if (pg) {
      const r = pg.getBoundingClientRect();
      const cs = getComputedStyle(pg);
      gutters = {
        left: Math.max(0, r.left + parseFloat(cs.paddingLeft)),
        right: Math.max(0, vw - r.right + parseFloat(cs.paddingRight)),
        width: vw,
      };
    }
    // Rebuild the layer when the window moves to a screen with another DPR.
    if (!layer || layerDpr !== dpr) {
      layerDpr = dpr;
      const touch = window.matchMedia("(any-pointer: coarse)").matches;
      const budget = vw >= DESKTOP && !touch ? MAX_LAYER_PX_DESKTOP : MAX_LAYER_PX;
      layerScale = Math.min(dpr, Math.sqrt(budget / (map.width * map.height)));
      layer = document.createElement("canvas");
      layer.width = Math.round(map.width * layerScale);
      layer.height = Math.round(map.height * layerScale);
      const lctx = layer.getContext("2d");
      if (lctx) drawBase(lctx, map, palette(), layerScale);
    }
  };

  const progress = () => {
    if (reducedMq.matches) return 1;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    return max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
  };

  const draw = () => {
    frame = 0;
    if (needsLayout) {
      needsLayout = false;
      layout();
    }
    if (!map || !layer) return;
    const p = palette();
    const t = progress();
    const reduced = reducedMq.matches;
    const vw = canvas.width / dpr;
    const vh = canvas.height / dpr;
    // Camera: zooms in a little with scroll and follows the GPS head on both
    // axes, so it pans down the page and turns corners with the route.
    const z = reduced ? 1 : 1 + ZOOM * t;
    const viewW = vw / z;
    const viewH = vh / z;
    const part = routeSlice(map.route, t);
    const head = part[part.length - 1];
    // Sideways: the head swings between the side margins (or sways about the middle)
    // as the page scrolls, so street lines slide visibly through the gaps.
    const camX = head && !reduced ? followCamera(head.x, viewW, map.width, headAnchor(t, gutters)) : 0;
    // Clamp to the whole map (not just viewH + travel) so, zoomed in at the page
    // bottom, the destination still fits on screen.
    const camY = head && !reduced ? followCamera(head.y, viewH, map.height) : 0;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = p.paper;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(
      layer,
      camX * layerScale,
      camY * layerScale,
      viewW * layerScale,
      viewH * layerScale,
      0,
      0,
      canvas.width,
      canvas.height,
    );
    const k = dpr * z;
    ctx.setTransform(k, 0, 0, k, -camX * k, -camY * k);
    // Traffic drives only with scroll: its position is a function of t alone.
    const drive = reduced ? 0 : t * genHeight * DRIVE;
    drawCars(ctx, carPositions(lanes, cars, drive), p, camX, camY, viewW, viewH);
    drawRoute(ctx, map.route, part, t, p);
  };

  const schedule = () => {
    if (!frame) frame = requestAnimationFrame(draw);
  };
  const onScroll = () => {
    if (!reducedMq.matches) schedule();
  };
  const onResize = () => {
    needsLayout = true;
    schedule();
  };
  const onTheme = () => {
    layer = null;
    onResize();
  };

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize);
  reducedMq.addEventListener("change", onResize);
  darkMq.addEventListener("change", onTheme);
  window.addEventListener(THEME_EVENT, onTheme);
  schedule();

  return () => {
    if (frame) cancelAnimationFrame(frame);
    window.removeEventListener("scroll", onScroll);
    window.removeEventListener("resize", onResize);
    reducedMq.removeEventListener("change", onResize);
    darkMq.removeEventListener("change", onTheme);
    window.removeEventListener(THEME_EVENT, onTheme);
  };
}
