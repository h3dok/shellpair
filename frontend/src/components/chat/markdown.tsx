"use client";

import { cjk } from "@streamdown/cjk";
import { code } from "@streamdown/code";
import { math } from "@streamdown/math";
import { cn } from "cn";
import { type ComponentProps, memo } from "react";
import { Streamdown } from "streamdown";

import { MERMAID_OPTIONS, mermaidPlugin } from "@/components/chat/mermaid-config";
import { useResolvedTheme } from "@/lib/theme";

const plugins = { cjk, code, math, mermaid: mermaidPlugin };

/**
 * The agent's reply: streamed markdown, sized for the narrow chat column (Streamdown's defaults
 * are sized for article text).
 */
export const Markdown = memo(
  ({ className, ...props }: ComponentProps<typeof Streamdown>) => {
    const theme = useResolvedTheme();
    return (
      <Streamdown
        // Diagrams are drawn in the theme's colours: draw them again when it changes.
        key={theme}
        mermaid={MERMAID_OPTIONS[theme]}
        className={cn(
          "size-full text-sm leading-normal [&>*:first-child]:mt-0 [&>*:last-child]:mb-0",
          "[&_p]:my-2 [&_ul]:my-2 [&_ol]:my-2 [&_li]:my-0 [&_li]:py-0.5 [&_pre]:my-1.5",
          // Lists: the marker hangs outside the text, so wrapped lines align with the first line
          // (Streamdown defaults to list-inside, which wraps under the marker).
          "[&_ul]:list-outside! [&_ol]:list-outside! [&_ul]:ps-6! [&_ol]:ps-6!",
          "[&_h1]:mt-3 [&_h1]:mb-1 [&_h1]:text-base [&_h2]:mt-3 [&_h2]:mb-1 [&_h2]:text-sm [&_h3]:mt-2 [&_h3]:mb-0.5 [&_h3]:text-sm [&_h4]:text-sm",
          "[&_code]:text-xs [&_hr]:my-2 [&_blockquote]:my-1.5",
          // Tables: quiet and compact. No frame, toolbar or header fill (Streamdown's defaults are
          // sized for documents), only a hairline under each row; cells sit flush with the text.
          "[&_[data-streamdown=table-wrapper]]:my-2 [&_[data-streamdown=table-wrapper]]:gap-0 [&_[data-streamdown=table-wrapper]]:rounded-none [&_[data-streamdown=table-wrapper]]:border-0 [&_[data-streamdown=table-wrapper]]:bg-transparent [&_[data-streamdown=table-wrapper]]:p-0",
          "[&_[data-streamdown=table-wrapper]>div]:rounded-none [&_[data-streamdown=table-wrapper]>div]:border-0 [&_[data-streamdown=table-wrapper]>div]:bg-transparent",
          "[&_table]:my-0 [&_thead]:bg-transparent [&_tbody_tr:last-child]:border-b",
          "[&_th]:py-1.5 [&_th]:pr-4 [&_th]:pl-0 [&_th]:text-[13px] [&_th]:whitespace-normal [&_th:last-child]:pr-0",
          "[&_td]:py-1.5 [&_td]:pr-4 [&_td]:pl-0 [&_td]:align-top [&_td]:text-[13px] [&_td:last-child]:pr-0",
          // Code blocks: no language header or line numbers, small copy button, tight padding.
          "[&_[data-streamdown=code-block]]:my-1.5 [&_[data-streamdown=code-block]]:gap-0 [&_[data-streamdown=code-block]]:rounded-lg [&_[data-streamdown=code-block]]:p-0",
          "[&_[data-streamdown=code-block-header]]:hidden",
          "[&_[data-streamdown=code-block-body]]:rounded-lg [&_[data-streamdown=code-block-body]]:p-2 [&_[data-streamdown=code-block-body]]:text-xs [&_[data-streamdown=code-block-body]]:leading-relaxed",
          "[&_[data-streamdown=code-block-actions]]:gap-1 [&_[data-streamdown=code-block-actions]]:px-1 [&_[data-streamdown=code-block-actions]]:py-0.5",
          "[&_[data-streamdown=code-block-download-button]]:hidden [&_[data-streamdown=code-block-copy-button]]:p-0.5",
          "[&_[data-streamdown=inline-code]]:px-1 [&_[data-streamdown=inline-code]]:py-0 [&_[data-streamdown=inline-code]]:text-xs",
          // Diagrams: one thin border, no language header or inner frame.
          "[&_[data-streamdown=mermaid-block]]:my-2 [&_[data-streamdown=mermaid-block]]:gap-0 [&_[data-streamdown=mermaid-block]]:rounded-lg [&_[data-streamdown=mermaid-block]]:bg-transparent [&_[data-streamdown=mermaid-block]]:p-0",
          "[&_[data-streamdown=mermaid-block]>div:first-child]:hidden [&_[data-streamdown=mermaid-block]>div:last-child]:border-0 [&_[data-streamdown=mermaid-block]>div:last-child]:bg-transparent",
          className,
        )}
        plugins={plugins}
        controls={{ table: false }}
        lineNumbers={false}
        {...props}
      />
    );
  },
  (prev, next) => prev.children === next.children && prev.isAnimating === next.isAnimating,
);

Markdown.displayName = "Markdown";
