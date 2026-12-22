import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Providers } from "./providers";
import { terminalFont } from "@/lib/fonts";
import { THEME_INIT_SCRIPT } from "@/lib/theme-script";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
  title: "ShellPair",
  description: "AI-assisted server administration",
};

/**
 * No zoom up to the field in focus on iOS: Safari does it for text under 16px, and the fields take
 * the app's text size on a phone too (`globals.css`). It also stops pinch zoom on Android.
 */
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      // The init script adds `dark` before hydration, which React would otherwise flag.
      suppressHydrationWarning
      className={cn("h-full", "antialiased", terminalFont.variable, "font-sans")}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="h-full overflow-clip">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
