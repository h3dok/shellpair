"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

import { WorkspaceEditor } from "@/components/settings/lazy-workspace-editor";
import { copyText } from "@/components/workspace/copied-notice";
import type { ViewMode } from "@/components/settings/markdown-toggle";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  type SftpPreview,
  downloadUrl,
  fileKey,
  formatSize,
  sftpError,
  sftpKey,
  useFile,
  writeFile,
} from "@/lib/sftp";

export const fileName = (path: string) => path.split("/").filter(Boolean).at(-1) ?? path;

/**
 * State of one remote file being looked at and edited, shared by the file tab and the viewer
 * modal. The file is read once; a save sends back the revision it was read with and is refused
 * when the file changed on the host meanwhile (someone else, the agent): `conflict`, and the
 * operator picks between `reload` and `save(true)` (overwrite).
 */
export function useFileEditor(hostId: number, path: string) {
  const qc = useQueryClient();
  const file = useFile(hostId, path);
  const data = file.data;
  const text = data?.kind === "text" ? data : null;

  const [draft, setDraft] = useState<string | null>(null); // null = as on the host
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [copied, setCopied] = useState(false);
  const [mode, setMode] = useState<ViewMode>("preview"); // markdown opens rendered (other files ignore it)
  // Counts reloads: an editor that takes its text once is mounted again with this as its key.
  const [loads, setLoads] = useState(0);
  const dirty = text !== null && draft !== null && draft !== text.content;

  // Unsaved text is only in this component: warn before the page goes away.
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);

  const reload = async () => {
    setDraft(null);
    setError(null);
    setConflict(false);
    await file.refetch();
    setLoads((n) => n + 1);
  };

  const save = async (overwrite = false) => {
    if (!text || draft === null || saving) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await writeFile(hostId, path, draft, overwrite ? null : text.revision);
      const next: SftpPreview = { ...text, ...saved, content: draft };
      qc.setQueryData(fileKey(hostId, path), next);
      setDraft(null);
      setConflict(false);
      void qc.invalidateQueries({ queryKey: sftpKey(hostId) }); // the tree shows the new size
    } catch (err) {
      if ((err as { status?: unknown } | null)?.status === 409) setConflict(true);
      else setError(sftpError(err));
    } finally {
      setSaving(false);
    }
  };

  const copy = async () => {
    const value = draft ?? text?.content;
    if (value === undefined) return;
    if (await copyText(value)) setCopied(true);
    else setError("Could not access the clipboard.");
  };

  return {
    file, data, text, draft, setDraft, dirty, saving, error, conflict, copied, loads, mode, setMode, reload, save, copy,
  };
}

export type FileEditor = ReturnType<typeof useFileEditor>;

/**
 * Everything under the header: save problems, then the content (the editor of Settings →
 * Workspace, an image or a hint).
 */
export function FileEditorBody({
  hostId,
  path,
  editor,
}: {
  hostId: number;
  path: string;
  editor: FileEditor;
}) {
  const { file, data, text, draft, setDraft, dirty, saving, error, conflict, loads, mode, reload, save } = editor;
  return (
    <>
      {conflict && (
        <Alert variant="destructive" className="m-2 w-auto shrink-0">
          <AlertTitle>The file changed on the host since it was opened</AlertTitle>
          <AlertDescription>
            <p>Nothing was saved. Reload it (your changes are lost) or overwrite what is there.</p>
            <div className="mt-2 flex gap-2">
              <Button size="sm" variant="outline" disabled={saving} onClick={reload}>
                Reload
              </Button>
              <Button size="sm" variant="destructive" disabled={saving} onClick={() => save(true)}>
                Overwrite
              </Button>
            </div>
          </AlertDescription>
        </Alert>
      )}
      {error && (
        <p role="alert" className="shrink-0 border-b px-3 py-1.5 text-sm text-destructive">
          {error}
        </p>
      )}

      <div className="flex min-h-0 flex-1 flex-col overflow-auto">
        {file.isPending && (
          <div className="flex h-40 items-center justify-center text-muted-foreground">
            <Loader2 className="animate-spin" />
          </div>
        )}
        {file.isError && (
          <p role="alert" className="p-4 text-sm text-destructive">
            {sftpError(file.error)}
          </p>
        )}
        {text?.editable && (
          <WorkspaceEditor
            key={loads}
            mode={mode}
            name={fileName(path)}
            value={draft ?? text.content}
            onChange={setDraft}
            onSave={() => {
              if (dirty) void save();
            }}
          />
        )}
        {text && !text.editable && (
          <>
            <p className="border-b px-3 py-1.5 text-xs text-muted-foreground">
              Read only:{" "}
              {text.truncated
                ? `only the first ${formatSize(text.limit)} is shown. Download the file to see all of it.`
                : "the file is not valid UTF-8."}
            </p>
            <WorkspaceEditor key={loads} mode={mode} name={fileName(path)} value={text.content} readOnly />
          </>
        )}
        {data?.kind === "image" && (
          // eslint-disable-next-line @next/next/no-img-element -- streamed from our own API
          <img
            src={downloadUrl(hostId, path, true)}
            alt={data.name}
            className="mx-auto max-h-full max-w-full object-contain p-2"
          />
        )}
        {data?.kind === "large" && (
          <p className="p-4 text-sm text-muted-foreground">
            This image is larger than {formatSize(data.limit)}, the preview limit. Download it
            instead.
          </p>
        )}
        {data?.kind === "binary" && (
          <p className="p-4 text-sm text-muted-foreground">
            This looks like a binary file; there is no preview. Download it instead.
          </p>
        )}
      </div>
    </>
  );
}
