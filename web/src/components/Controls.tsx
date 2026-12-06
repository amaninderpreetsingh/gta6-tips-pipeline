import { ChevronDown, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { CategoryFilter, SortMode } from "@/lib/filter";
import { SOURCE_TYPE_LABELS, type SourceType } from "@/lib/sources";
import { CATEGORIES, CATEGORY_LABELS, type Category } from "@/lib/types";

interface Props {
  query: string;
  onQuery: (q: string) => void;
  /** Selected categories; empty = all. */
  categories: Category[];
  onCategories: (c: Category[]) => void;
  /** Selected source types; empty = all. */
  sources: SourceType[];
  onSources: (s: SourceType[]) => void;
  /** Source types offered (Instagram only once some tip comes from there). */
  sourceTypes: readonly SourceType[];
  /** Matches per source type for the current view + search + categories ("all" = any). */
  sourceCounts?: Partial<Record<SourceType | "all", number>>;
  sort: SortMode;
  onSort: (s: SortMode) => void;
  /** Matches per category for the current view + search ("all" = every category). */
  counts?: Partial<Record<CategoryFilter, number>>;
}

const SORTS: [SortMode, string][] = [
  ["newest", "Newest"],
  ["confirmed", "Most confirmed"],
];

/** Toggle `c` in `list`, keeping `order`'s order. */
function toggleIn<T>(list: readonly T[], c: T, order: readonly T[]): T[] {
  return list.includes(c) ? list.filter((x) => x !== c) : order.filter((x) => x === c || list.includes(x));
}
const toggle = (list: Category[], c: Category) => toggleIn(list, c, CATEGORIES);

/**
 * Filters. Below 1024px: a compact row (search icon that expands, a multi-select
 * Category menu, a Sort menu) styled as small type, not form fields. From 1024px: the sidebar (search field,
 * segmented sort, category list with counts; several categories can be on).
 */
export function Controls(props: Props) {
  const { query, onQuery, categories, onCategories, sort, onSort, counts } = props;
  const { sources, onSources, sourceTypes, sourceCounts } = props;
  const [searchOpenState, setSearchOpen] = useState(false);
  // An active search always shows its field (e.g. typed in the sidebar, then the screen narrowed).
  const searchOpen = searchOpenState || query !== "";
  const input = useRef<HTMLInputElement>(null);
  const toggleBtn = useRef<HTMLButtonElement>(null);
  const searchId = useId();

  const openSearch = () => {
    setSearchOpen(true);
    // Focus after the field is shown.
    requestAnimationFrame(() => input.current?.focus());
  };
  const closeSearch = () => {
    onQuery("");
    setSearchOpen(false);
    // The field is about to hide: hand focus back to the search icon.
    requestAnimationFrame(() => toggleBtn.current?.focus());
  };

  return (
    <div className="controls">
      <div className="controls-row" data-search-open={searchOpen || undefined}>
        <p className="ctl-label" aria-hidden="true">
          Search
        </p>
        <button
          ref={toggleBtn}
          type="button"
          className="icon-btn search-toggle"
          aria-label="Search"
          aria-expanded={searchOpen}
          aria-controls={searchId}
          onClick={openSearch}
        >
          <Search aria-hidden="true" size={18} strokeWidth={1.75} />
        </button>
        <label className="search" id={searchId}>
          <Search aria-hidden="true" className="search-icon" size={15} strokeWidth={1.75} />
          <input
            ref={input}
            type="search"
            value={query}
            onChange={(e) => onQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && closeSearch()}
            placeholder="Search"
            aria-label="Search tips"
            autoComplete="off"
            spellCheck={false}
          />
          <button type="button" className="icon-btn search-close" aria-label="Close search" onClick={closeSearch}>
            <X aria-hidden="true" size={18} strokeWidth={1.75} />
          </button>
        </label>
        <CategoryMenu categories={categories} onCategories={onCategories} />
        <SourceMenu sources={sources} onSources={onSources} sourceTypes={sourceTypes} />
        <p className="ctl-label" aria-hidden="true">
          Sort
        </p>
        <SortMenu sort={sort} onSort={onSort} />
        <div className="sort" role="group" aria-label="Sort">
          {SORTS.map(([value, label]) => (
            <button key={value} type="button" aria-pressed={sort === value} onClick={() => onSort(value)}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Compact screens: which categories are on, each removable in one tap. */}
      {categories.length + sources.length > 0 && (
        <div className="active-filters" role="group" aria-label="Active filters">
          {sources.map((s) => (
            <button
              key={s}
              type="button"
              className="af-chip"
              aria-label={`Remove ${SOURCE_TYPE_LABELS[s]}`}
              onClick={() => onSources(sources.filter((x) => x !== s))}
            >
              {SOURCE_TYPE_LABELS[s]}
              <X aria-hidden="true" size={12} strokeWidth={2} />
            </button>
          ))}
          {categories.map((c) => (
            <button
              key={c}
              type="button"
              className="af-chip"
              aria-label={`Remove ${CATEGORY_LABELS[c]}`}
              onClick={() => onCategories(categories.filter((x) => x !== c))}
            >
              {CATEGORY_LABELS[c]}
              <X aria-hidden="true" size={12} strokeWidth={2} />
            </button>
          ))}
          <button
            type="button"
            className="af-clear"
            onClick={() => {
              onCategories([]);
              onSources([]);
            }}
          >
            Clear all
          </button>
        </div>
      )}

      {/* Sidebar list (>= 1024px). "All" clears; each category toggles. */}
      <p className="ctl-label" aria-hidden="true">
        Category
      </p>
      <div className="chips" role="group" aria-label="Category">
        <CategoryButton
          label="All"
          pressed={categories.length === 0}
          count={counts?.all}
          onClick={() => onCategories([])}
        />
        {CATEGORIES.map((c) => (
          <CategoryButton
            key={c}
            label={CATEGORY_LABELS[c]}
            pressed={categories.includes(c)}
            count={counts ? (counts[c] ?? 0) : undefined}
            onClick={() => onCategories(toggle(categories, c))}
          />
        ))}
      </div>

      {/* Sidebar (>= 1024px): source types, same multi-select pattern. */}
      <p className="ctl-label" aria-hidden="true">
        Source
      </p>
      <div className="chips" role="group" aria-label="Source">
        <CategoryButton
          label="All"
          pressed={sources.length === 0}
          count={sourceCounts?.all}
          onClick={() => onSources([])}
        />
        {sourceTypes.map((s) => (
          <CategoryButton
            key={s}
            label={SOURCE_TYPE_LABELS[s]}
            pressed={sources.includes(s)}
            count={sourceCounts ? (sourceCounts[s] ?? 0) : undefined}
            onClick={() => onSources(toggleIn(sources, s, sourceTypes))}
          />
        ))}
      </div>
    </div>
  );
}

function CategoryButton(p: { label: string; pressed: boolean; count?: number; onClick: () => void }) {
  return (
    <button
      type="button"
      className="chip"
      aria-pressed={p.pressed}
      data-empty={p.count === 0 ? "" : undefined}
      onClick={p.onClick}
    >
      {p.pressed && (
        <span className="chip-check" aria-hidden="true">
          ✓
        </span>
      )}
      <span className="chip-label">{p.label}</span>
      {p.count !== undefined && (
        <span className="chip-count" aria-hidden="true">
          {p.count}
        </span>
      )}
    </button>
  );
}

/**
 * Compact menu: a text button that opens a panel below it. Closes on outside tap,
 * Escape, Done, or tabbing away; Escape/Done hand focus back to the button.
 */
function Menu(p: {
  label: ReactNode;
  /** Accessible name when the visible label is shortened on small screens. */
  ariaLabel?: string;
  active?: boolean;
  align?: "start" | "end";
  className?: string;
  children: (close: () => void) => ReactNode;
  panelLabel: string;
  panelRole?: string;
}) {
  const [open, setOpen] = useState(false);
  // Bumped by "close from inside the panel" (Done / picking a sort): focus returns to the button.
  const [refocus, setRefocus] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const close = () => {
    setOpen(false);
    setRefocus((n) => n + 1);
  };

  useEffect(() => {
    if (refocus) btn.current?.focus();
  }, [refocus]);

  useEffect(() => {
    if (!open) return;
    const b = btn.current;
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        b?.focus();
      }
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div
      className={p.className ? `menu ${p.className}` : "menu"}
      ref={root}
      onBlur={(e) => {
        // Tabbing out closes it. (No relatedTarget = focus went nowhere, e.g. a button that
        // just disabled itself; outside taps are handled by pointerdown.)
        const next = e.relatedTarget as Node | null;
        if (open && next && !root.current?.contains(next)) setOpen(false);
      }}
    >
      <button
        ref={btn}
        type="button"
        className="menu-btn"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={p.ariaLabel}
        data-active={p.active || undefined}
        onClick={() => setOpen((o) => !o)}
      >
        {p.label}
        <ChevronDown aria-hidden="true" size={13} strokeWidth={2} />
      </button>
      {open && (
        <div
          id={panelId}
          className="menu-panel"
          data-align={p.align ?? "start"}
          role={p.panelRole ?? "group"}
          aria-label={p.panelLabel}
        >
          {p.children(close)}
        </div>
      )}
    </div>
  );
}

/** Compact multi-select: "Category" with a checkbox panel. */
function CategoryMenu({ categories, onCategories }: Pick<Props, "categories" | "onCategories">) {
  const n = categories.length;
  return (
    <Menu
      className="category-menu"
      panelLabel="Category"
      active={n > 0}
      label={
        <>
          Category{n > 0 && <span className="cat-n"> · {n}</span>}
        </>
      }
    >
      {(close) => (
        <>
          {CATEGORIES.map((c) => (
            <label key={c} className="menu-opt">
              <input
                type="checkbox"
                checked={categories.includes(c)}
                onChange={() => onCategories(toggle(categories, c))}
              />
              <span>{CATEGORY_LABELS[c]}</span>
            </label>
          ))}
          <div className="menu-actions">
            <button type="button" onClick={() => onCategories([])} disabled={n === 0}>
              Clear
            </button>
            <button type="button" onClick={close}>
              Done
            </button>
          </div>
        </>
      )}
    </Menu>
  );
}

/** Compact multi-select: "Source" with a checkbox panel of source types. */
function SourceMenu({ sources, onSources, sourceTypes }: Pick<Props, "sources" | "onSources" | "sourceTypes">) {
  const n = sources.length;
  return (
    <Menu
      className="source-menu"
      panelLabel="Source"
      active={n > 0}
      label={
        <>
          Source{n > 0 && <span className="cat-n"> · {n}</span>}
        </>
      }
    >
      {(close) => (
        <>
          {sourceTypes.map((s) => (
            <label key={s} className="menu-opt">
              <input
                type="checkbox"
                checked={sources.includes(s)}
                onChange={() => onSources(toggleIn(sources, s, sourceTypes))}
              />
              <span>{SOURCE_TYPE_LABELS[s]}</span>
            </label>
          ))}
          <div className="menu-actions">
            <button type="button" onClick={() => onSources([])} disabled={n === 0}>
              Clear
            </button>
            <button type="button" onClick={close}>
              Done
            </button>
          </div>
        </>
      )}
    </Menu>
  );
}

/** Compact single-select: "Sort: Newest" with a radio panel (closes on pick). On narrow
 * phones only "SORT" shows (the value stays in the accessible name; red underline when
 * it isn't the default). */
function SortMenu({ sort, onSort }: Pick<Props, "sort" | "onSort">) {
  const name = useId();
  const current = SORTS.find(([v]) => v === sort)?.[1] ?? "";
  return (
    <Menu
      className="sort-menu"
      align="end"
      panelLabel="Sort"
      panelRole="radiogroup"
      active={sort !== "newest"}
      ariaLabel={`Sort: ${current}`}
      label={
        <>
          <span className="menu-key">
            Sort<span className="menu-colon">:</span>
          </span>
          <span className="menu-val">{current}</span>
        </>
      }
    >
      {(close) =>
        SORTS.map(([value, label]) => (
          <label key={value} className="menu-opt">
            <input
              type="radio"
              name={name}
              checked={sort === value}
              onChange={() => onSort(value)}
              // click (pointer, Space, arrows) closes even when re-picking the current sort,
              // which fires no change event.
              onClick={close}
            />
            <span>{label}</span>
          </label>
        ))
      }
    </Menu>
  );
}
