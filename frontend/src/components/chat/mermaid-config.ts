import mermaid from "mermaid";
import type { DiagramPlugin, MermaidOptions } from "streamdown";

import type { ResolvedTheme } from "@/lib/theme";

/**
 * Our own Streamdown diagram plugin, so mermaid's version is ours to choose (`@streamdown/mermaid`
 * stays on mermaid 11). Diagrams may come from the agent: `securityLevel` stays strict.
 */
export const mermaidPlugin: DiagramPlugin = {
  name: "mermaid",
  type: "diagram",
  language: "mermaid",
  getMermaid(config) {
    mermaid.initialize({
      ...(config as Parameters<typeof mermaid.initialize>[0]), // Streamdown's looser type
      startOnLoad: false,
      securityLevel: "strict",
      suppressErrorRendering: true,
    });
    return mermaid;
  },
};

// Hex, not the CSS variables: mermaid derives colours from these, and a downloaded SVG/PNG must
// not depend on the page. `background` is the page's `--background`, as in lib/terminal-theme.ts.
const COLORS = {
  dark: {
    background: "#171717",
    node: "#242424",
    nodeBorder: "#4a4a4a",
    text: "#dedede",
    line: "#6e6e6e",
    group: "#1d1d1d",
    groupBorder: "#363636",
  },
  light: {
    background: "#fafafa",
    node: "#ffffff",
    nodeBorder: "#cfcfcf",
    text: "#1f1f1f",
    line: "#9a9a9a",
    group: "#f3f3f3",
    groupBorder: "#e0e0e0",
  },
};

function options(theme: ResolvedTheme): MermaidOptions {
  const c = COLORS[theme];
  return {
    config: {
      // Our own colours on the plain shapes; mermaid 12's default is `redux-color` + `neo`.
      // The layout is its default, ELK (`config: { layout: dagre }` in a diagram's front matter).
      theme: "base",
      look: "classic",
      fontFamily: "system-ui, sans-serif",
      themeVariables: {
        darkMode: theme === "dark",
        fontFamily: "system-ui, sans-serif",
        fontSize: "13px",
        background: c.background,
        primaryColor: c.node,
        primaryTextColor: c.text,
        primaryBorderColor: c.nodeBorder,
        secondaryColor: c.group,
        tertiaryColor: c.group,
        textColor: c.text,
        titleColor: c.text,
        lineColor: c.line,
        arrowheadColor: c.line,
        clusterBkg: c.group,
        clusterBorder: c.groupBorder,
        edgeLabelBackground: c.background,
        noteBkgColor: c.group,
        noteTextColor: c.text,
        noteBorderColor: c.groupBorder,
      },
      themeCSS: `
        .node rect, .actor, .note { rx: 8px; ry: 8px; }
        .cluster rect { rx: 10px; ry: 10px; }
        .node rect, .node circle, .node ellipse, .node polygon, .node path { stroke-width: 1px; }
        .edgePaths path.flowchart-link { stroke-width: 1.5px; }
        .edgeLabel { font-size: 11px; }
      `,
      // Right-angled links with rounded corners, as network diagrams are usually drawn.
      flowchart: { curve: "rounded", padding: 12, nodeSpacing: 40, rankSpacing: 44 },
    },
  };
}

export const MERMAID_OPTIONS: Record<ResolvedTheme, MermaidOptions> = {
  dark: options("dark"),
  light: options("light"),
};
