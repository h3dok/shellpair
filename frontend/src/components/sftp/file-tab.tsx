"use client";

import { Check, Copy, Download, Loader2, RotateCw, Save } from "lucide-react";
import { useEffect } from "react";

import { FileEditorBody, useFileEditor } from "@/components/sftp/file-editor";
import { MarkdownToggle, isMarkdown } from "@/components/settings/markdown-toggle";
import { Button } from "@/components/ui/button";
import { PanelHeader } from "@/components/workspace/panel-header";
import { askConfirm } from "@/lib/confirm";
import { useHost } from "@/lib/inventory";
import { downloadUrl, formatSize } from "@/lib/sftp";
import { fileLeaf, useWorkspace } from "@/lib/workspace-store";

export { fileName } from "@/components/sftp/file-editor";

/**
 * A file of a host as a pane of a tab: text is edited in place (the editor of Settings →
 * Workspace: line numbers, syntax highlighting by file name) and saved back over SFTP (Ctrl+S),
 * anything else is shown like in the viewer modal (`file-editor.tsx` is shared with it).
 */
export function FileTab({
  hostId,
  path,
  headerRef,
  actions,
}: {
  hostId: number;
  path: string;
  /** The header as a drag handle: the pane is moved by it. */
  headerRef?: React.Ref<HTMLDivElement>;
  /** More buttons at the end of the header. */
  actions?: React.ReactNode;
}) {
  const id = fileLeaf(hostId, path);
  const host = useHost(hostId).data;
  const editor = useFileEditor(hostId, path);
  const { file, data, text, dirty, saving, copied, mode, setMode, reload, save, copy } = editor;
  const setFileDirty = useWorkspace((s) => s.setFileDirty);

  useEffect(() => {
    setFileDirty(id, dirty);
  }, [id, dirty, setFileDirty]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PanelHeader ref={headerRef} className={headerRef ? "cursor-grab" : undefined}>
        <span className="shrink-0">{host?.name ?? `host #${hostId}`}</span>
        <span className="min-w-0 flex-1 truncate font-mono text-muted-foreground" title={path}>
          {path}
          {data ? ` · ${formatSize(data.size)}` : ""}
        </span>
        {dirty && <span className="shrink-0 text-muted-foreground">Unsaved changes</span>}
        {text && isMarkdown(path) && (
          <MarkdownToggle mode={mode} onChange={setMode} editable={text.editable} />
        )}
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Reload from the host"
          title="Reload from the host"
          disabled={file.isFetching || saving}
          onClick={async () => {
            if (!dirty || (await askConfirm({
              title: "Discard unsaved changes?",
              description: "What was typed in this file and not saved is lost.",
              confirmLabel: "Discard",
            }))) void reload();
          }}
        >
          <RotateCw className={file.isFetching ? "animate-spin" : undefined} />
        </Button>
        {text && (
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Copy content"
            title={copied ? "Copied" : "Copy content"}
            onClick={copy}
          >
            {copied ? <Check /> : <Copy />}
          </Button>
        )}
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Download"
          title="Download"
          nativeButton={false}
          render={<a href={downloadUrl(hostId, path)} download />}
        >
          <Download />
        </Button>
        {text?.editable && (
          <Button size="xs" disabled={!dirty || saving} onClick={() => save()}>
            {saving ? <Loader2 className="animate-spin" /> : <Save />}
            Save
          </Button>
        )}
        {actions}
      </PanelHeader>

      <FileEditorBody hostId={hostId} path={path} editor={editor} />
    </div>
  );
}
