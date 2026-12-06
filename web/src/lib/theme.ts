// Light / dark / auto theme. "auto" follows the device (prefers-color-scheme);
// "light"/"dark" set data-theme on <html>, which the CSS tokens and the map
// background honour over the media query. index.html applies the stored choice
// before first paint. localStorage may be missing or throw — the page must work.

export type ThemeChoice = "auto" | "light" | "dark";
export const THEME_KEY = "gta6tips.theme";
export const THEME_EVENT = "gta6tips:themechange";
export const THEME_COLORS = { light: "#f4f1ea", dark: "#161514" } as const;

const defaultStorage = () => window.localStorage;

export function readTheme(getStorage: () => Storage = defaultStorage): ThemeChoice {
  try {
    const v = getStorage().getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "auto";
  } catch {
    return "auto";
  }
}

export function saveTheme(choice: ThemeChoice, getStorage: () => Storage = defaultStorage): void {
  try {
    if (choice === "auto") getStorage().removeItem(THEME_KEY);
    else getStorage().setItem(THEME_KEY, choice);
  } catch {
    // Storage unavailable: the choice lasts for this page load only.
  }
}

/** True when the page is currently drawn dark (forced, or auto on a dark device). */
export function isDark(): boolean {
  const forced = document.documentElement.dataset.theme;
  if (forced === "dark") return true;
  if (forced === "light") return false;
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

/** Applies a choice to <html> and the browser-bar colour, then notifies listeners. */
export function applyTheme(choice: ThemeChoice): void {
  const root = document.documentElement;
  if (choice === "auto") delete root.dataset.theme;
  else root.dataset.theme = choice;
  document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]').forEach((m) => {
    const media = m.getAttribute("media") ?? "";
    const own = media.includes("dark") ? THEME_COLORS.dark : THEME_COLORS.light;
    m.content = choice === "auto" ? own : THEME_COLORS[choice];
  });
  window.dispatchEvent(new Event(THEME_EVENT));
}
