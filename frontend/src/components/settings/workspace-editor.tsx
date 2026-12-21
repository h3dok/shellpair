"use client";

import { type EditorFactory, Editor } from "@pierre/diffs/edit";
import { EditProvider, File } from "@pierre/diffs/react";
import { useRef, useState } from "react";

import { Markdown } from "@/components/chat/markdown";
import { type ViewMode, isMarkdown } from "@/components/settings/markdown-toggle";
import { useResolvedTheme } from "@/lib/theme";

const OPTIONS = {
  disableFileHeader: true, // the tab has its own header: name, Revert, Save
  overflow: "wrap" as const, // long lines wrap: no horizontal scrolling
  theme: { dark: "pierre-dark", light: "pierre-light" },
  // The editor's own background is the theme's (near black); take the app's instead. The gutter
  // and the active line are mixed from it, so they follow. No gap above the first line.
  // The font is the terminal's (`--font-mono`), so code looks the same everywhere; its size is
  // the user's (`--editor-font-size` on <html>, set from the user menu), the line a little taller.
  unsafeCSS:
    ":host { --diffs-bg: var(--background); --diffs-gap-block: 0px; --diffs-font-family: var(--font-mono); --diffs-font-size: calc(var(--editor-font-size) * 1px); --diffs-line-height: calc(var(--editor-font-size) * 1.54px); }",
};

/**
 * `@pierre/diffs` as an editor: line numbers, Shiki highlighting by file name, undo/redo.
 * The text it starts from is taken once: mount it with a new `key` to load another text (the
 * library tells the changes through `onChange`, they are not fed back). Mod-S calls `onSave`.
 * With `mode="preview"` a markdown file is shown rendered (the chat's `Markdown`, so ```mermaid
 * blocks are drawn as diagrams) instead of edited; the caller keeps the mode and has the switch
 * (`MarkdownToggle`).
 * `autoFocus` puts the cursor on the first line once the editor is there (`onAutoFocus` tells).
 * A click on the empty space below the text puts the cursor at its end, as in a text editor.
 */
export function WorkspaceEditor({
  name,
  value,
  onChange,
  onSave,
  readOnly,
  mode = "edit",
  autoFocus,
  onAutoFocus,
}: {
  name: string;
  value: string;
  onChange?: (value: string) => void;
  onSave?: () => void;
  /** Show the text only (same look, nothing can be typed). */
  readOnly?: boolean;
  mode?: ViewMode;
  autoFocus?: boolean;
  onAutoFocus?: () => void;
}) {
  const dark = useResolvedTheme() === "dark";
  const [initial, setInitial] = useState(value);
  // The latest text, for the preview and for the editor that is mounted again after it.
  const [text, setText] = useState(value);
  const latest = useRef(value);
  const attachedRef = useRef<Editor | null>(null);
  const preview = mode === "preview" && isMarkdown(name);
  // The editor takes its text once, when mounted: after the preview it starts from the latest.
  const [wasPreview, setWasPreview] = useState(preview);
  if (preview !== wasPreview) {
    setWasPreview(preview);
    if (preview) setInitial(text);
  }
  const [createEditor] = useState(() => {
    const create: EditorFactory<undefined, undefined> = (type, options, key) => {
      let focus = autoFocus;
      return new Editor(
        type,
        {
          ...options,
          onAttach: (attached) => {
            attachedRef.current = attached;
            if (!focus) return;
            focus = false;
            attached.focus({ lineNumber: 1, preventScroll: true });
            onAutoFocus?.();
          },
        },
        key,
      );
    };
    return create;
  });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
    {preview ? (
      <div className="min-h-0 flex-1 overflow-auto">
        <Markdown className="mx-auto size-auto max-w-4xl p-4 text-sm">{text}</Markdown>
      </div>
    ) : (
    <div
      className="min-h-0 flex-1 overflow-auto"
      onMouseDown={(e) => {
        // The space below the text is this box, not the editor: the cursor goes to the end.
        if (e.target !== e.currentTarget || readOnly || !attachedRef.current) return;
        e.preventDefault();
        const lines = latest.current.split("\n");
        attachedRef.current.focus({
          lineNumber: lines.length,
          character: lines.at(-1)?.length ?? 0,
        });
      }}
      onKeyDown={(e) => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
          e.preventDefault(); // never the browser's "save page"
          onSave?.();
        }
      }}
    >
      <EditProvider createEditor={createEditor}>
        <File
          file={{ name, contents: initial }}
          options={{ ...OPTIONS, themeType: dark ? "dark" : "light" }}
          edit={!readOnly}
          onEditChange={(event) => {
            setText(event.file.contents);
            latest.current = event.file.contents;
            onChange?.(event.file.contents);
          }}
        />
      </EditProvider>
    </div>
    )}
    </div>
  );
}
