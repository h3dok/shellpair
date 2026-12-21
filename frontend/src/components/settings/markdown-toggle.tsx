"use client";

import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

export type ViewMode = "edit" | "preview";

/** A markdown file can be read rendered; `WorkspaceEditor` does it when given `mode`. */
export const isMarkdown = (name: string) => /\.(md|markdown|mdx)$/i.test(name);

/** Edit / Preview switch for the header of an editor (next to its other buttons). */
export function MarkdownToggle({
  mode,
  onChange,
  editable = true,
}: {
  mode: ViewMode;
  onChange: (mode: ViewMode) => void;
  /** A read-only text is "Source", not "Edit". */
  editable?: boolean;
}) {
  return (
    <Tabs value={mode} onValueChange={(value) => onChange(value as ViewMode)} className="shrink-0 gap-0">
      <TabsList className="group-data-horizontal/tabs:h-6 p-px">
        <TabsTrigger value="edit" className="min-w-14 px-2 text-xs">
          {editable ? "Edit" : "Source"}
        </TabsTrigger>
        <TabsTrigger value="preview" className="min-w-14 px-2 text-xs">
          Preview
        </TabsTrigger>
      </TabsList>
    </Tabs>
  );
}
