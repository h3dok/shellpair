import { useSyncExternalStore } from "react";

import { APP_FONT_KEY, EDITOR_FONT_KEY, TERMINAL_FONT_KEY } from "@/lib/theme-script";

/** Text size of the app, the terminals and the editor, in px. Per device (localStorage), like the theme. */
export const MIN_FONT_SIZE = 11;
export const MAX_FONT_SIZE = 15;
export type FontKind = "app" | "terminal" | "editor";
/** `app` mirrors `--app-font-size` in `globals.css`. */
const DEFAULTS: Record<FontKind, number> = { app: 14, terminal: 13, editor: 13 };

const KEYS: Record<FontKind, string> = {
  app: APP_FONT_KEY,
  terminal: TERMINAL_FONT_KEY,
  editor: EDITOR_FONT_KEY,
};
const listeners = new Set<() => void>();

export function getFontSize(kind: FontKind): number {
  try {
    const n = Number(localStorage.getItem(KEYS[kind]));
    if (Number.isInteger(n) && n >= MIN_FONT_SIZE && n <= MAX_FONT_SIZE) return n;
  } catch {
    // storage blocked: the default
  }
  return DEFAULTS[kind];
}

/**
 * The app and editor sizes are CSS variables on <html> (`--app-font-size`, read by `text-sm`,
 * `text-xs` and the file trees; `--editor-font-size`, read by the editor); the terminals are set
 * by `TerminalView` from `useFontSize`.
 */
function apply() {
  const style = document.documentElement.style;
  style.setProperty("--app-font-size", String(getFontSize("app")));
  style.setProperty("--editor-font-size", String(getFontSize("editor")));
  listeners.forEach((fn) => fn());
}

export function setFontSize(kind: FontKind, size: number) {
  try {
    localStorage.setItem(KEYS[kind], String(size));
  } catch {
    // storage blocked: the choice only lasts until reload
  }
  apply();
}

function subscribe(fn: () => void): () => void {
  if (listeners.size === 0) window.addEventListener("storage", apply);
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
    if (listeners.size === 0) window.removeEventListener("storage", apply);
  };
}

/** The chosen size (the default on the server and during hydration). */
export function useFontSize(kind: FontKind): number {
  return useSyncExternalStore(subscribe, () => getFontSize(kind), () => DEFAULTS[kind]);
}
