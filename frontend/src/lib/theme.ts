import { useSyncExternalStore } from "react";

import { THEME_KEY } from "@/lib/theme-script";

/** `system` follows the OS; the choice is per device (localStorage), like the workspace layout. */
export type Theme = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";


const listeners = new Set<() => void>();
const media = () => window.matchMedia("(prefers-color-scheme: dark)");

export function getTheme(): Theme {
  try {
    const stored = localStorage.getItem(THEME_KEY);
    if (stored === "light" || stored === "dark") return stored;
  } catch {
    // storage blocked: fall back to the OS setting
  }
  return "system";
}

export function getResolvedTheme(): ResolvedTheme {
  const theme = getTheme();
  if (theme !== "system") return theme;
  return media().matches ? "dark" : "light";
}

function applyTheme() {
  document.documentElement.classList.toggle("dark", getResolvedTheme() === "dark");
  listeners.forEach((fn) => fn());
}

export function setTheme(theme: Theme) {
  try {
    if (theme === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    // storage blocked: the choice only lasts until reload
  }
  applyTheme();
}

/** Notified when the theme (or, in `system` mode, the OS preference) changes, also from other tabs. */
export function subscribeTheme(fn: () => void): () => void {
  if (listeners.size === 0) {
    media().addEventListener("change", applyTheme);
    window.addEventListener("storage", onStorage);
  }
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
    if (listeners.size === 0) {
      media().removeEventListener("change", applyTheme);
      window.removeEventListener("storage", onStorage);
    }
  };
}

function onStorage(e: StorageEvent) {
  if (e.key === THEME_KEY || e.key === null) applyTheme();
}

/** The chosen mode (`system` on the server and during hydration). */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribeTheme, getTheme, () => "system");
}

/** What is actually shown: `light` or `dark` (`light` on the server and during hydration). */
export function useResolvedTheme(): ResolvedTheme {
  return useSyncExternalStore(subscribeTheme, getResolvedTheme, () => "light");
}
