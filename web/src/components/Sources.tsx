import { useState } from "react";
import { safeHref } from "@/lib/share";
import type { Source } from "@/lib/types";

const SHOWN = 1;

/** "GameSpot (+3)" — the extra sources expand on demand. */
export function Sources({ sources }: { sources: Source[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? sources : sources.slice(0, SHOWN);
  const more = sources.length - shown.length;
  return (
    <span className="sources">
      {shown.map((s, i) => {
        const href = safeHref(s.url);
        return (
          <span key={`${s.url}-${i}`}>
            {i > 0 && <span aria-hidden="true"> · </span>}
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer nofollow">
                {s.name}
              </a>
            ) : (
              <span>{s.name}</span>
            )}
          </span>
        );
      })}
      {more > 0 && (
        <>
          {" "}
          <button
            type="button"
            className="more"
            aria-label={`Show ${more} more source${more === 1 ? "" : "s"}`}
            onClick={() => setAll(true)}
          >
            (+{more})
          </button>
        </>
      )}
    </span>
  );
}
