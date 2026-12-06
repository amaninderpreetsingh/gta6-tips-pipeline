import { tipSourceTypes, type SourceType } from "./sources";
import type { Category, Tip } from "./types";

export type SortMode = "newest" | "confirmed";
export type CategoryFilter = Category | "all";

export interface TipQuery {
  /** Categories to keep; empty = every category. */
  categories: readonly Category[];
  /** Source types to keep (a tip matches if any of its sources is one); empty/absent = all. */
  sources?: readonly SourceType[];
  query: string;
  sort: SortMode;
}

function normalize(s: string): string {
  return s
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
}

/** Text a search may look at. Spoilers expose only their hint, never title/body/sources. */
function searchableText(tip: Tip): string {
  if (tip.spoiler) return tip.hint ?? "";
  return [tip.title, tip.body, ...tip.sources.map((s) => s.name)].join(" ");
}

/** Every whitespace-separated word of the query must appear (case/accent-insensitive). */
export function matchesQuery(tip: Tip, query: string): boolean {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const hay = normalize(searchableText(tip));
  return words.every((w) => hay.includes(w));
}

const seen = (t: Tip) => Date.parse(t.first_seen) || 0;

function compare(sort: SortMode) {
  return (a: Tip, b: Tip) => {
    if (sort === "confirmed" && a.sources.length !== b.sources.length) {
      return b.sources.length - a.sources.length;
    }
    return seen(b) - seen(a) || a.title.localeCompare(b.title);
  };
}

/** Filter by categories (any of), source types (any of) and search, then sort. Returns a new array. */
export function selectTips(tips: readonly Tip[], q: TipQuery): Tip[] {
  const src = q.sources ?? [];
  return tips
    .filter(
      (t) =>
        (q.categories.length === 0 || q.categories.includes(t.category)) &&
        (src.length === 0 || [...tipSourceTypes(t)].some((s) => src.includes(s))) &&
        matchesQuery(t, q.query),
    )
    .sort(compare(q.sort));
}
