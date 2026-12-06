import { Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { applyTheme, isDark, saveTheme, THEME_EVENT } from "@/lib/theme";

/** Sun/moon button: flips light ↔ dark and saves it. Until first tapped, the page follows the device. */
export function ThemeToggle() {
  const [dark, setDark] = useState(isDark);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const sync = () => setDark(isDark());
    mq.addEventListener("change", sync);
    window.addEventListener(THEME_EVENT, sync);
    return () => {
      mq.removeEventListener("change", sync);
      window.removeEventListener(THEME_EVENT, sync);
    };
  }, []);
  const next = dark ? "light" : "dark";
  const label = `Switch to ${next} theme`;
  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={label}
      title={label}
      onClick={() => {
        saveTheme(next);
        applyTheme(next);
      }}
    >
      {dark ? (
        <Sun aria-hidden="true" size={20} strokeWidth={1.75} />
      ) : (
        <Moon aria-hidden="true" size={20} strokeWidth={1.75} />
      )}
    </button>
  );
}
