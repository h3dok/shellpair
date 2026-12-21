import type { ITheme } from "@xterm/xterm";

import type { ResolvedTheme } from "@/lib/theme";

/** xterm palettes per app theme. The dark one keeps xterm's default ANSI colors. */
export const TERMINAL_THEMES: Record<ResolvedTheme, ITheme> = {
  // The backgrounds are the page's `--background` (globals.css) as hex. `overviewRulerBorder` is
  // the line xterm draws next to its scrollbar: same as the background, so it is invisible.
  dark: {
    background: "#171717",
    overviewRulerBorder: "#171717",
    foreground: "#d4d4d4",
    cursor: "#d4d4d4",
  },
  light: {
    background: "#fafafa",
    overviewRulerBorder: "#fafafa",
    foreground: "#1f2328",
    cursor: "#1f2328",
    cursorAccent: "#ffffff",
    selectionBackground: "#b6d6fd",
    selectionInactiveBackground: "#dde4eb",
    black: "#24292f",
    red: "#cf222e",
    green: "#116329",
    yellow: "#7d4e00",
    blue: "#0550ae",
    magenta: "#8250df",
    cyan: "#1b7c83",
    white: "#6e7781",
    brightBlack: "#57606a",
    brightRed: "#a40e26",
    brightGreen: "#1a7f37",
    brightYellow: "#633c01",
    brightBlue: "#0969da",
    brightMagenta: "#a475f9",
    brightCyan: "#3192aa",
    brightWhite: "#8c959f",
  },
};
