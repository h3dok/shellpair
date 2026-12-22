import type { ITheme } from "@xterm/xterm";

import type { ResolvedTheme } from "@/lib/theme";

/** xterm palettes per app theme. The dark one keeps xterm's default ANSI colors:
 * others looked unfamiliar. The cursor is the operator's colour (`--you`). */
export const TERMINAL_THEMES: Record<ResolvedTheme, ITheme> = {
  // The backgrounds are the page's `--background` (globals.css) as hex. `overviewRulerBorder` is
  // the line xterm draws next to its scrollbar: same as the background, so it is invisible.
  dark: {
    background: "#1c1c1d",
    overviewRulerBorder: "#1c1c1d",
    foreground: "#d4d4d4",
    cursor: "#ffb454",
    cursorAccent: "#1c1c1d",
  },
  light: {
    background: "#fbfbf9",
    overviewRulerBorder: "#fbfbf9",
    foreground: "#1f2328",
    cursor: "#b86e00",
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

/** The cursor while the agent's command runs in the terminal: its colour (`--agent`). */
const AGENT_CURSOR: Record<ResolvedTheme, string> = { dark: "#7fd6c2", light: "#0b7a68" };

export function terminalTheme(theme: ResolvedTheme, agentTyping: boolean): ITheme {
  const colors = TERMINAL_THEMES[theme];
  return agentTyping ? { ...colors, cursor: AGENT_CURSOR[theme] } : colors;
}
