// Two views of one app: the tips list at <base> and the spoilers page at
// <base>spoilers/. Switching uses history.pushState (no reload), so this page
// load's "new since last visit" cutoff carries across both views.

export type View = "tips" | "spoilers";

const BASE = import.meta.env.BASE_URL;

export function viewFromPath(pathname: string): View {
  return /\/spoilers\/?(?:index\.html)?$/.test(pathname) ? "spoilers" : "tips";
}

export function pathFor(view: View): string {
  return view === "spoilers" ? `${BASE}spoilers/` : BASE;
}

/** The view a tip lives on. */
export const viewOf = (tip: { spoiler: boolean }): View => (tip.spoiler ? "spoilers" : "tips");
