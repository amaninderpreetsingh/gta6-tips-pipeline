// "New since your last visit". localStorage may be missing or throw (private
// mode, blocked storage, sandboxed iframes) — the page must work either way.

export const VISIT_KEY = "gta6tips.lastVisit";
const FIRST_VISIT_WINDOW_MS = 24 * 60 * 60 * 1000;

const defaultStorage = () => window.localStorage;

/** Reads the previous visit time (ms) and records `now` as the latest visit. */
export function beginVisit(now: Date, getStorage: () => Storage = defaultStorage): number | null {
  let prev: number | null;
  try {
    const raw = getStorage().getItem(VISIT_KEY);
    const ms = raw ? Date.parse(raw) : NaN;
    prev = Number.isFinite(ms) ? ms : null;
  } catch {
    prev = null;
  }
  try {
    getStorage().setItem(VISIT_KEY, now.toISOString());
  } catch {
    // Storage unavailable: badges fall back to the first-visit rule every time.
  }
  return prev;
}

let session: { prev: number | null } | undefined;

/** Previous visit for this page load; storage is read/written once per load. */
export function sessionPreviousVisit(): number | null {
  session ??= { prev: beginVisit(new Date()) };
  return session.prev;
}

/** Tips first seen strictly after this time are "new". First visit: 24h before tips.updated. */
export function newCutoff(prevVisit: number | null, updated: string): number {
  if (prevVisit !== null) return prevVisit;
  const u = Date.parse(updated);
  return Number.isFinite(u) ? u - FIRST_VISIT_WINDOW_MS : Infinity;
}

export function isNewTip(tip: { first_seen: string }, cutoff: number): boolean {
  const seen = Date.parse(tip.first_seen);
  return Number.isFinite(seen) && seen > cutoff;
}
