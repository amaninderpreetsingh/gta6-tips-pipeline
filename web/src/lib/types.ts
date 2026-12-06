// Data contract for tips.json (shared with the Python pipeline and the share-page
// generator). Field names must match the spec exactly.

export type Category =
  | "money"
  | "combat"
  | "driving"
  | "exploration"
  | "settings"
  | "glitches"
  | "advice";

export interface Source {
  name: string;
  url: string;
}

export interface Tip {
  /** "t-" + first 8 hex of sha1(normalized title); stable forever. */
  id: string;
  /** 2-8 word gist, no trailing period. */
  title: string;
  /** 1-3 plain sentences, no markdown. */
  body: string;
  category: Category;
  spoiler: boolean;
  /** Non-empty, spoiler-free hint when spoiler is true; otherwise null. */
  hint: string | null;
  unverified: boolean;
  /** Ordered how-to: 2-12 short imperative steps; null when the source gives no procedure. */
  steps: string[] | null;
  /** Where the steps were looked up (enrichment); null/absent when they came with the tip. Only with steps. */
  steps_source?: Source | null;
  /** ISO 8601 UTC of the last enrichment attempt; pipeline bookkeeping, the site ignores it. */
  enrich_tried?: string | null;
  /** At least one; deduped by url. */
  sources: Source[];
  /** ISO 8601 UTC, e.g. "2026-11-18T11:12:00Z". */
  first_seen: string;
  last_seen: string;
}

export interface TipsFile {
  updated: string;
  tips: Tip[];
}

/** Display order for category chips. */
export const CATEGORIES = [
  "money",
  "combat",
  "driving",
  "exploration",
  "settings",
  "glitches",
  "advice",
] as const satisfies readonly Category[];

export const CATEGORY_LABELS: Record<Category, string> = {
  money: "Money",
  combat: "Combat",
  driving: "Driving",
  exploration: "Exploration",
  settings: "Settings & Performance",
  glitches: "Glitches",
  advice: "General Advice",
};
