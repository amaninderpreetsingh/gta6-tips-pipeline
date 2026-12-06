import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { StreetMapBackground } from "@/background/StreetMapBackground";
import { Controls } from "@/components/Controls";
import { SiteNav } from "@/components/SiteNav";
import { SpoilerRow, TipRow } from "@/components/TipRow";
import { selectTips, type CategoryFilter, type SortMode } from "@/lib/filter";
import { groupByDay } from "@/lib/days";
import { pathFor, viewFromPath, viewOf, type View } from "@/lib/route";
import { SOURCE_TYPES, tipSourceTypes, type SourceType } from "@/lib/sources";
import { tipIdFromHash } from "@/lib/share";
import type { Category, TipsFile } from "@/lib/types";
import { isNewTip, newCutoff, sessionPreviousVisit } from "@/lib/visits";

const fmtUpdated = (iso: string | null | undefined) => {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(d);
};

const HIGHLIGHT_MS = 2600;

export default function App() {
  const [data, setData] = useState<TipsFile | null>(null);
  const [error, setError] = useState(false);
  const [query, setQuery] = useState("");
  const [categories, setCategories] = useState<Category[]>([]);
  const [sources, setSources] = useState<SourceType[]>([]);
  const [sort, setSort] = useState<SortMode>("newest");
  const [stuck, setStuck] = useState(false);
  // Phones/tablets: the filter bar slides away while scrolling down and returns on any
  // scroll up (it is always shown until it pins, i.e. near the top). CSS applies it < 1024px.
  const [scrollingDown, setScrollingDown] = useState(false);
  const [view, setView] = useState<View>(() => viewFromPath(window.location.pathname));
  // Deep link target; `n` re-triggers the same id on repeated hashchange.
  const [target, setTarget] = useState(() => ({ id: tipIdFromHash(window.location.hash), n: 0 }));
  const sentinel = useRef<HTMLDivElement>(null);
  // Previous visit; read (and "now" recorded) only once tips have actually loaded.
  const [prevVisit, setPrevVisit] = useState<number | null>(null);

  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}tips.json`, { cache: "no-cache" })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json() as Promise<TipsFile>;
      })
      .then((d) => {
        if (!Array.isArray(d?.tips)) throw new Error("tips.json has no tips array");
        setPrevVisit(sessionPreviousVisit());
        setData(d);
      })
      .catch(() => setError(true));
  }, []);

  useEffect(() => {
    const onHash = () => {
      const id = tipIdFromHash(window.location.hash);
      if (!id) return;
      // Make sure the tip is not filtered out before jumping to it.
      setQuery("");
      setCategories([]);
      setSources([]);
      setTarget((t) => ({ id, n: t.n + 1 }));
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Back/forward between the tips list and the spoilers page.
  useEffect(() => {
    const onPop = () => {
      const id = tipIdFromHash(window.location.hash);
      if (id) {
        // Make sure the tip is not filtered out before jumping to it.
        setQuery("");
        setCategories([]);
        setSources([]);
      }
      setView(viewFromPath(window.location.pathname));
      setTarget((t) => ({ id, n: t.n + 1 }));
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  useEffect(() => {
    document.title = view === "spoilers" ? "Spoilers · GTA 6 Tips" : "GTA 6 Tips";
  }, [view]);

  const go = (v: View) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    if (v === view) return;
    window.history.pushState(null, "", pathFor(v));
    setView(v);
    setTarget((t) => ({ id: null, n: t.n + 1 }));
    window.scrollTo(0, 0);
  };

  // Jump to + briefly highlight the deep-linked tip (spoilers stay redacted).
  useEffect(() => {
    if (!data || !target.id) return;
    // A link to a tip on the other page (e.g. an old #<spoiler-id> link) moves there first.
    const tip = data.tips.find((t) => t.id === target.id);
    if (tip && viewOf(tip) !== view) {
      window.history.replaceState(null, "", `${pathFor(viewOf(tip))}#${tip.id}`);
      window.dispatchEvent(new PopStateEvent("popstate")); // the popstate handler switches view
      return;
    }
    const el = document.getElementById(target.id);
    if (!el) return;
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ block: "center", behavior: smooth ? "smooth" : "auto" });
    el.setAttribute("data-highlight", "");
    const t = window.setTimeout(() => el.removeAttribute("data-highlight"), HIGHLIGHT_MS);
    return () => {
      window.clearTimeout(t);
      el.removeAttribute("data-highlight");
    };
  }, [data, target, view]);

  useEffect(() => {
    let last = window.scrollY;
    const STEP = 8; // ignore jitter (sub-pixel / tiny scrolls)
    const onScroll = () => {
      // Clamp: iOS rubber-band reports positions past either end while bouncing.
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const y = Math.min(Math.max(window.scrollY, 0), Math.max(max, 0));
      const d = y - last;
      if (Math.abs(d) < STEP) return;
      setScrollingDown(d > 0);
      last = y;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  // Compact sticky header once the masthead scrolls away.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !("IntersectionObserver" in window)) return;
    // The controls pin just below the site nav bar, so "stuck" starts at the nav's bottom edge.
    const navH = Math.ceil(document.querySelector(".nav-bar")?.getBoundingClientRect().height ?? 0);
    const io = new IntersectionObserver(([e]) => setStuck(!e.isIntersecting), {
      rootMargin: `-${navH}px 0px 0px 0px`,
    });
    io.observe(el);
    return () => io.disconnect();
  }, [data]);

  const cutoff = data ? newCutoff(prevVisit, data.updated) : Infinity;
  const shown = useMemo(
    () => (data ? selectTips(data.tips, { categories, sources, query, sort }) : []),
    [data, categories, sources, query, sort],
  );
  const onSpoilers = view === "spoilers";
  const visible = shown.filter((t) => t.spoiler === onSpoilers);
  const count = visible.length;
  const spoilerTotal = data ? data.tips.filter((t) => t.spoiler).length : 0;
  const noun = onSpoilers ? "spoiler" : "tip";
  // Newest-first lists get day headers (Today / Yesterday / Mon, Nov 16); "Most confirmed" doesn't.
  const groups = sort === "newest" ? groupByDay(visible, new Date()) : [{ key: "all", label: "", items: visible }];
  const renderGroups = (row: (t: (typeof visible)[number]) => React.ReactNode) =>
    groups.map((g) => (
      <Fragment key={g.key}>
        {g.label && <h3 className="day-head">{g.label}</h3>}
        {g.items.map(row)}
      </Fragment>
    ));

  // Counts for the filter lists (this page + search). Each list counts with the *other*
  // filter applied, so picking Reddit shows how many Reddit tips each category has.
  const categoryCounts = useMemo(() => {
    const out: Partial<Record<CategoryFilter, number>> = { all: 0 };
    if (!data) return out;
    for (const t of selectTips(data.tips, { categories: [], sources, query, sort })) {
      if (t.spoiler !== onSpoilers) continue;
      out.all = (out.all ?? 0) + 1;
      out[t.category] = (out[t.category] ?? 0) + 1;
    }
    return out;
  }, [data, sources, query, sort, onSpoilers]);
  const sourceCounts = useMemo(() => {
    const out: Partial<Record<SourceType | "all", number>> = { all: 0 };
    if (!data) return out;
    for (const t of selectTips(data.tips, { categories, sources: [], query, sort })) {
      if (t.spoiler !== onSpoilers) continue;
      out.all = (out.all ?? 0) + 1;
      for (const s of tipSourceTypes(t)) out[s] = (out[s] ?? 0) + 1;
    }
    return out;
  }, [data, categories, query, sort, onSpoilers]);
  // Types offered in the filter: the fixed ones plus any that appear in the data (Instagram).
  const sourceTypes = useMemo(() => {
    const seen = new Set<SourceType>();
    for (const t of data?.tips ?? []) for (const s of tipSourceTypes(t)) seen.add(s);
    return SOURCE_TYPES.filter((s) => s !== "instagram" || seen.has(s));
  }, [data]);

  // "New since your last visit" for this page (tracked per device; see lib/visits.ts).
  const viewTips = data ? data.tips.filter((t) => t.spoiler === onSpoilers) : [];
  const newTips = viewTips.filter((t) => isNewTip(t, cutoff));
  // First new tip in the order shown; if filters hide them all, first in the order the list
  // will have once the jump clears the filters (same sort).
  const firstNew =
    shown.find((t) => t.spoiler === onSpoilers && isNewTip(t, cutoff)) ??
    selectTips(newTips, { categories: [], sources: [], query: "", sort })[0];
  const jumpToNew = () => {
    if (!firstNew) return;
    // Make sure it isn't filtered out, then reuse the deep-link scroll + highlight.
    setQuery("");
    setCategories([]);
    setSources([]);
    setTarget((t) => ({ id: firstNew.id, n: t.n + 1 }));
  };
  const newLabel =
    newTips.length === 0
      ? `Nothing new since your last visit`
      : prevVisit === null
        ? `${newTips.length} added in the last day`
        : `${newTips.length} new since your last visit`;

  return (
    <>
      <StreetMapBackground />
      <div className="page">
        <SiteNav
          view={view}
          go={go}
          counts={data ? { tips: data.tips.length - spoilerTotal, spoilers: spoilerTotal } : null}
        />
        <header className="masthead">
          <div className="masthead-text">
            <h1>{onSpoilers ? "Spoilers" : "Tips"}</h1>
            <p className="dateline">
              {data && fmtUpdated(data.updated) ? (
                <>
                  Last updated <time dateTime={data.updated}>{fmtUpdated(data.updated)}</time>
                  <span className="dateline-extra"> · from Reddit, news &amp; YouTube</span>
                </>
              ) : (
                " "
              )}
            </p>
            {data && (
              <p className="whats-new">
                {newTips.length > 0 ? (
                  <button type="button" className="whats-new-btn" onClick={jumpToNew}>
                    <span className="badge-new" aria-hidden="true">
                      New
                    </span>
                    {newLabel}
                  </button>
                ) : (
                  newLabel
                )}
              </p>
            )}
          </div>
        </header>
        <div ref={sentinel} aria-hidden="true" />

        {!data && !error && <p className="status-line">Loading tips…</p>}
        {error && <p className="status-line">Couldn't load tips. Try again in a moment.</p>}

        {data && (
          <div className="layout">
            <aside
              className="sticky-bar"
              aria-label="Filters"
              data-stuck={stuck || undefined}
              data-hidden={(stuck && scrollingDown) || undefined}
            >
              <Controls
                query={query}
                onQuery={setQuery}
                categories={categories}
                onCategories={setCategories}
                sources={sources}
                onSources={setSources}
                sourceTypes={sourceTypes}
                sourceCounts={sourceCounts}
                sort={sort}
                onSort={setSort}
                counts={categoryCounts}
              />
            </aside>

            <main>
              <p className="sr-only" role="status">
                {count} {count === 1 ? noun : `${noun}s`} shown
              </p>
              {onSpoilers ? (
                <section aria-labelledby="spoilers-h" className="tips spoilers">
                  <h2 id="spoilers-h" className="sr-only">
                    Spoilers
                  </h2>
                  <p className="section-note">Story details are blacked out. Tap one to read it.</p>
                  {count === 0 && (
                    <p className="status-line">{spoilerTotal ? "No spoilers match" : "No spoilers yet"}</p>
                  )}
                  {renderGroups((t) => (
                    <SpoilerRow key={t.id} tip={t} isNew={isNewTip(t, cutoff)} prefer={sources} />
                  ))}
                </section>
              ) : (
                <>
                  {count === 0 && <p className="status-line">No tips match</p>}
                  {count > 0 && (
                    <section aria-labelledby="tips-h" className="tips">
                      <h2 id="tips-h" className="sr-only">
                        Tips
                      </h2>
                      {renderGroups((t) => (
                        <TipRow key={t.id} tip={t} isNew={isNewTip(t, cutoff)} prefer={sources} />
                      ))}
                    </section>
                  )}
                </>
              )}
            </main>
          </div>
        )}
        <footer className="colophon">
          {data && (
            <p data-testid="colophon-count">
              <span data-testid="tip-count">
                {count} {count === 1 ? noun : `${noun}s`}
              </span>{" "}
              · updated regularly
            </p>
          )}
          <p>
            Unofficial fan site. Not affiliated with or endorsed by Rockstar Games or Take-Two Interactive. Grand
            Theft Auto and GTA are their trademarks.
          </p>
          <p>Tips are summarized from the linked sources; all rights belong to their owners.</p>
          <section aria-labelledby="takedown-h" className="takedown">
            <h2 id="takedown-h">Takedown requests</h2>
            <p>
              Email <a href="mailto:nbadavis5@gmail.com?subject=GTA%206%20Tips%20takedown">nbadavis5@gmail.com</a>{" "}
              with a link to the tip, a link to your original post, video or article, and a line confirming it's
              yours.
            </p>
            <p>We remove it within 3 days and leave your content out of future updates.</p>
          </section>
        </footer>
      </div>
    </>
  );
}
