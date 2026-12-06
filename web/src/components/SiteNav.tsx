import { Menu, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { pathFor, type View } from "@/lib/route";
import { ThemeToggle } from "./ThemeToggle";

interface Props {
  view: View;
  /** Click handler factory from App: switches view without a reload. */
  go: (v: View) => (e: React.MouseEvent<HTMLAnchorElement>) => void;
  counts: Record<View, number> | null;
}

const ITEMS: [View, string][] = [
  ["tips", "Tips"],
  ["spoilers", "Spoilers"],
];

const WIDE = "(min-width: 640px)";

/**
 * Site navigation. Phones: a bar with a menu button that opens a vertical
 * drawer. Wider screens (>= 640px): the same bar with the links inline.
 */
export function SiteNav({ view, go, counts }: Props) {
  const [open, setOpen] = useState(false);
  const menuBtn = useRef<HTMLButtonElement>(null);
  const drawer = useRef<HTMLDivElement>(null);
  // Set when closing should hand focus back to the menu button (done once the page is no longer inert).
  const refocus = useRef(false);

  const close = () => {
    refocus.current = true;
    setOpen(false);
  };

  useEffect(() => {
    if (!open) return;
    const btn = menuBtn.current;
    drawer.current?.querySelector<HTMLElement>(".nav-drawer-links a")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        refocus.current = true;
        setOpen(false);
      } else if (e.key === "Tab" && drawer.current) {
        // Keep focus inside the open drawer (the rest of the page is inert too).
        const f = [...drawer.current.querySelectorAll<HTMLElement>("a, button")];
        const first = f[0];
        const last = f[f.length - 1];
        if (!drawer.current.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        } else if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    // Growing past the breakpoint hides the drawer; don't leave it open behind the scenes.
    const wide = window.matchMedia(WIDE);
    const onWide = () => wide.matches && setOpen(false);
    document.addEventListener("keydown", onKey);
    wide.addEventListener("change", onWide);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // Everything behind the drawer: not focusable, not clickable, hidden from screen readers.
    const behind = [...document.querySelectorAll<HTMLElement>(".nav-bar, .page > :not(.site-nav)")];
    behind.forEach((el) => (el.inert = true));
    return () => {
      document.removeEventListener("keydown", onKey);
      wide.removeEventListener("change", onWide);
      document.body.style.overflow = prevOverflow;
      behind.forEach((el) => (el.inert = false));
      if (refocus.current) {
        refocus.current = false;
        btn?.focus();
      }
    };
  }, [open]);

  const links = (inDrawer: boolean) =>
    ITEMS.map(([v, label]) => (
      <li key={v}>
        <a
          href={pathFor(v)}
          aria-current={view === v ? "page" : undefined}
          onClick={(e) => {
            go(v)(e);
            if (inDrawer) {
              refocus.current = true;
              setOpen(false);
            }
          }}
        >
          {label}
          {counts && <span className="nav-count">{counts[v]}</span>}
        </a>
      </li>
    ));

  return (
    <nav className="site-nav" aria-label="Main">
      <div className="nav-bar">
        <button
          ref={menuBtn}
          type="button"
          className="nav-icon-btn nav-menu-btn"
          aria-label="Open menu"
          aria-expanded={open}
          aria-controls="nav-drawer"
          onClick={() => setOpen(true)}
        >
          <Menu aria-hidden="true" size={20} strokeWidth={1.75} />
        </button>
        <a className="nav-brand" href={pathFor("tips")} onClick={go("tips")}>
          GTA 6 Tips
        </a>
        <ul className="nav-links">{links(false)}</ul>
        <ThemeToggle />
      </div>

      {open && (
        <>
          <div className="nav-backdrop" aria-hidden="true" onClick={() => close()} />
          <div
            ref={drawer}
            id="nav-drawer"
            className="nav-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Menu"
          >
            <div className="nav-drawer-head">
              <span className="nav-brand">GTA 6 Tips</span>
              <button type="button" className="nav-icon-btn" aria-label="Close menu" onClick={() => close()}>
                <X aria-hidden="true" size={20} strokeWidth={1.75} />
              </button>
            </div>
            <ul className="nav-drawer-links">{links(true)}</ul>
          </div>
        </>
      )}
    </nav>
  );
}
