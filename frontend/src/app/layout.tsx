import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "./providers";
import { terminalFont } from "@/lib/fonts";
import { THEME_INIT_SCRIPT } from "@/lib/theme-script";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
  title: "ShellPair",
  description: "AI-assisted server administration",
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
