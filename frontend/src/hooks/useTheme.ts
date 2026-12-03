import { useCallback, useEffect, useState } from "react";

export type Theme = "system" | "light" | "dark";
export const THEME_KEY = "adsci.theme";

function read(): Theme {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch {
    /* storage unavailable */
  }
  return "system";
}

function apply(theme: Theme) {
  const root = document.documentElement;
  if (theme === "system") delete root.dataset.theme;
  else root.dataset.theme = theme;
}

function systemDark(): boolean {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
}

export function useTheme() {
  const [theme, setThemeState] = useState<Theme>(read);

  useEffect(() => apply(theme), [theme]);

  const setTheme = useCallback((next: Theme) => {
    apply(next);
    setThemeState(next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch {
      /* storage unavailable */
    }
  }, []);

  /** Compatibility for v1 call sites: flips the effective appearance. */
  const toggle = useCallback(() => {
    const dark = theme === "dark" || (theme === "system" && systemDark());
    setTheme(dark ? "light" : "dark");
  }, [theme, setTheme]);

  return { theme, setTheme, toggle };
}
