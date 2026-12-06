// Source *types* for the Source filter: a short, stable list (individual outlets keep growing).

export type SourceType = "reddit" | "news" | "youtube" | "instagram";

/** Display order. Instagram only shows up in the UI once some tip comes from there. */
export const SOURCE_TYPES: readonly SourceType[] = ["reddit", "news", "youtube", "instagram"];

export const SOURCE_TYPE_LABELS: Record<SourceType, string> = {
  reddit: "Reddit",
  news: "News & guides",
  youtube: "YouTube",
  instagram: "Instagram",
};

/** Which type a source URL is: Reddit, YouTube, Instagram, or anything else = news & guides. */
export function sourceType(url: string): SourceType {
  let host = "";
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return "news";
  }
  const is = (d: string) => host === d || host.endsWith(`.${d}`);
  if (is("reddit.com") || is("redd.it")) return "reddit";
  if (is("youtube.com") || is("youtu.be")) return "youtube";
  if (is("instagram.com")) return "instagram";
  return "news";
}

/** The distinct source types behind a tip. */
export function tipSourceTypes(tip: { sources: readonly { url: string }[] }): Set<SourceType> {
  return new Set(tip.sources.map((s) => sourceType(s.url)));
}
