import { useId, useState } from "react";
import { sourceType, type SourceType } from "@/lib/sources";
import { safeHref } from "@/lib/share";
import { CATEGORY_LABELS, type Source, type Tip } from "@/lib/types";
import { Sources } from "./Sources";

const day = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
const fmtDay = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : day.format(d);
};

/** Sources with the ones matching the active source filter first (stable otherwise). */
const ordered = (tip: Tip, prefer: readonly SourceType[]) =>
  prefer.length === 0
    ? tip.sources
    : [...tip.sources].sort(
        (a, b) => Number(prefer.includes(sourceType(b.url))) - Number(prefer.includes(sourceType(a.url))),
      );

/** "NEW  COMBAT · NOV 18 · GameSpot (+1)  UNVERIFIED" — sources ride along with the date. */
function Meta({
  tip,
  isNew,
  sources = true,
  prefer = [],
}: {
  tip: Tip;
  isNew: boolean;
  sources?: boolean;
  prefer?: readonly SourceType[];
}) {
  return (
    <p className="tip-meta">
      {isNew && <span className="badge-new">New</span>}
      <span>{CATEGORY_LABELS[tip.category] ?? tip.category}</span>
      <span aria-hidden="true"> · </span>
      <time dateTime={tip.first_seen}>{fmtDay(tip.first_seen)}</time>
      {sources && tip.sources.length > 0 && (
        <>
          <span aria-hidden="true"> · </span>
          <Sources sources={ordered(tip, prefer)} />
        </>
      )}
      {tip.unverified && (
        <span className="unverified" title="Single report, not yet confirmed">
          unverified
        </span>
      )}
    </p>
  );
}

/** "Show steps (N)" expander under the body; missing/null/empty steps render nothing.
 *  Enriched steps end with "Steps via <name>" (linked only when http(s)). */
function Steps({ steps, source }: { steps?: string[] | null; source?: Source | null }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  if (!steps || steps.length === 0) return null;
  const href = source ? safeHref(source.url) : null;
  return (
    <div className="tip-steps">
      <button
        type="button"
        className="steps-toggle"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? "Hide steps" : `Show steps (${steps.length})`}
      </button>
      <ol id={listId} className="steps-list" hidden={!open}>
        {steps.map((step, i) => (
          <li key={i}>{step}</li>
        ))}
      </ol>
      {source && (
        <p className="steps-via" hidden={!open}>
          Steps via{" "}
          {href ? (
            <a href={href} target="_blank" rel="noopener noreferrer nofollow">
              {source.name}
            </a>
          ) : (
            <span>{source.name}</span>
          )}
        </p>
      )}
    </div>
  );
}

export function TipRow({ tip, isNew, prefer = [] }: { tip: Tip; isNew: boolean; prefer?: readonly SourceType[] }) {
  const titleId = useId();
  return (
    <article id={tip.id} className="tip" aria-labelledby={titleId}>
      <Meta tip={tip} isNew={isNew} prefer={prefer} />
      <h3 id={titleId} className="tip-title">
        {tip.title}
      </h3>
      <p className="tip-body">{tip.body}</p>
      <Steps steps={tip.steps} source={tip.steps_source} />
    </article>
  );
}

/** A spoiler shows only "[redacted] <hint>" + a black bar until opened. */
export function SpoilerRow({ tip, isNew, prefer = [] }: { tip: Tip; isNew: boolean; prefer?: readonly SourceType[] }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const hint = tip.hint ?? "Spoiler";
  return (
    <article id={tip.id} className="tip spoiler" aria-label={`Spoiler: ${hint}`}>
      {/* Sources can name the plot too: only listed once the spoiler is opened. */}
      <Meta tip={tip} isNew={isNew} sources={open} prefer={prefer} />
      <button
        type="button"
        className="reveal"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="redacted">[redacted]</span> <span className="hint">{hint}</span>
        {!open && <span className="bar" aria-hidden="true" />}
        <span className="reveal-cta">{open ? "Hide" : "Tap to reveal"}</span>
      </button>
      {/* Title, body and sources are not in the DOM at all until revealed. */}
      <div id={panelId} hidden={!open}>
        {open && (
          <>
            <h3 className="tip-title">{tip.title}</h3>
            <p className="tip-body">{tip.body}</p>
            <Steps steps={tip.steps} source={tip.steps_source} />
          </>
        )}
      </div>
    </article>
  );
}
