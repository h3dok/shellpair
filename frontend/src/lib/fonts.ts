import { JetBrains_Mono } from "next/font/google";

/** Terminal font. xterm needs the real family name (not a CSS var) to measure glyphs. */
export const terminalFont = JetBrains_Mono({
  subsets: ["latin", "cyrillic"],
  weight: ["400", "700"],
  variable: "--font-terminal",
});
