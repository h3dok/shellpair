"use client";

import { FileText } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { AUTOSAVE_MS, WorkspaceEditor } from "@/components/settings/lazy-workspace-editor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { PanelHeader } from "@/components/workspace/panel-header";
import { type Memory, errorText, useMemory, useSaveMemory } from "@/lib/agent-files";
import { httpStatus } from "@/lib/api";

const NAME = "AGENTS.md";

type Draft = { text: string; revision: string };

/**
 * The agent's memory (AGENTS.md) as editable text. It saves itself `AUTOSAVE_MS` after the last
 * change (and when it is closed). Saves carry the revision the draft started from, so a change the
 * agent made in the meantime is offered back instead of being overwritten
 * without notice.
 */
export function MemoryEditor() {
  const memory = useMemory();
  const save = useSaveMemory();
  // The text being edited and the revision it started from (null = all of it is saved).
  const [edit, setEdit] = useState<Draft | null>(null);
  // The file as it is now, once a save was refused because it changed meanwhile.
  const [newer, setNewer] = useState<Memory | null>(null);
  // The editor takes its text once; a new number mounts it again with the text as saved.
  const [session, setSession] = useState(0);
  const saved = memory.data;
  const dirty = edit !== null && edit.text !== saved?.content;

  // The truth for saving lives outside React state: saves are queued and may outlive a render.
  const ctl = useRef({ edit: null as Draft | null, queue: Promise.resolve(), conflict: false });
  const change = useCallback((next: Draft | null) => {
    ctl.current.edit = next;
    setEdit(next);
  }, []);

  const { mutateAsync } = save;
  /** Save the draft; `over` is the newer revision the operator chose to overwrite. */
  const write = useCallback(
    (over?: string) => {
      const c = ctl.current;
      c.queue = c.queue.then(async () => {
        if (!c.edit || (c.conflict && over === undefined)) return;
        const { text: sent, revision } = c.edit;
        try {
          const stored = await mutateAsync({ content: sent, revision: over ?? revision });
          c.conflict = false;
          setNewer(null);
          // What was typed while it was on its way is saved next, on top of this revision.
          const now = c.edit as Draft | null;
          change(now && now.text !== sent ? { text: now.text, revision: stored.revision } : null);
        } catch (error) {
          const body = (error as { body?: Partial<Memory> }).body;
          if (httpStatus(error) === 409 && body?.revision !== undefined) {
            c.conflict = true;
            setNewer(body as Memory);
          } // anything else is shown from `save.error`
        }
      });
    },
    [mutateAsync, change],
  );

  useEffect(() => {
    if (!dirty || save.isPending || save.isError || newer) return;
    const t = setTimeout(() => write(), AUTOSAVE_MS);
    return () => clearTimeout(t);
  }, [edit, dirty, save.isPending, save.isError, newer, write]);

  // Closing Settings saves what the timer has not yet.
  useEffect(() => () => write(), [write]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const load = () => {
    ctl.current.conflict = false;
    change(null);
    setNewer(null);
    save.reset();
    void memory.refetch().then(() => setSession((n) => n + 1));
  };

  return (
    <div className="flex h-[28rem] min-h-0 flex-col overflow-hidden rounded-lg border">
      <PanelHeader>
        <FileText className="shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 truncate font-mono">{NAME}</span>
        {saved && (
          <span className="text-muted-foreground">
            {save.isPending ? "Saving…" : dirty ? "Edited" : "Saved"}
          </span>
        )}
      </PanelHeader>

      {memory.isPending && <p className="p-3 text-sm text-muted-foreground">Loading…</p>}
      {memory.isError && (
        <p role="alert" className="p-3 text-sm text-destructive">
          {errorText(memory.error)}
        </p>
      )}
      {saved && (
        <>
          {newer && (
            <Alert variant="destructive" className="m-3 w-auto">
              <FileText />
              <AlertTitle>This file changed while you were editing</AlertTitle>
              <AlertDescription className="grid gap-2">
                The agent or another window saved a newer version. Overwriting replaces it with
                your text; loading it drops your edits.
                <span className="flex gap-2">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={save.isPending}
                    onClick={() => write(newer.revision)}
                  >
                    Overwrite
                  </Button>
                  <Button size="xs" variant="outline" onClick={load}>
                    Load the new version
                  </Button>
                </span>
              </AlertDescription>
            </Alert>
          )}
          {save.isError && !newer && (
            <p role="alert" className="px-3 pt-2 text-sm text-destructive">
              Not saved: {errorText(save.error)}
            </p>
          )}
          <div className="min-h-0 flex-1">
            <WorkspaceEditor
              key={session}
              name={NAME}
              value={saved.content}
              onChange={(text) => {
                if (save.isError && !newer) save.reset(); // try again with the new text
                change({ text, revision: ctl.current.edit?.revision ?? saved.revision });
              }}
              onSave={() => {
                if (dirty) write();
              }}
            />
          </div>
        </>
      )}
    </div>
  );
}
