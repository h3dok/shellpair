"use client";

import { useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { Download, Loader2, NotebookText, Trash2 } from "lucide-react";
import { useEffect, useId, useRef, useState, useSyncExternalStore } from "react";

import { ConfirmDialog, Field, FormDialog, FormError } from "@/components/inventory/dialogs";
import { MarkdownToggle, type ViewMode, isMarkdown } from "@/components/settings/markdown-toggle";
import { AUTOSAVE_MS, WorkspaceEditor } from "@/components/settings/lazy-workspace-editor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { PanelHeader } from "@/components/workspace/panel-header";
import { type FileNode, errorText } from "@/lib/agent-files";
import { httpStatus } from "@/lib/api";
import {
  type Note,
  focusOnOpen,
  isDraft,
  noteKey,
  rawUrl,
  saveNote,
  useNote,
  useNotesActions,
  useNotesTree,
} from "@/lib/notes";
import { notesDeleted, notesMoved } from "@/lib/panes";
import { formatSize } from "@/lib/sftp";

const nameOf = (path: string) => path.split("/").at(-1) ?? path;

/**
 * The open editors by path, so the tree can settle their text before it renames a file
 * (`flushNotes`) or drop it when the file is deleted (`discardNotes`).
 */
const live = new Map<
  string,
  { flush: () => Promise<void>; discard: () => void }
>();
/**
 * A note can be open in several places (a tab, panes). Only the first one opened takes typing, the
 * others are read-only copies that follow it; "Edit" on a copy makes it the one (`takeOver`).
 */
const holders = new Map<string, string[]>();
const holdersChanged = new Set<() => void>();
const setHolders = (path: string, ids: string[]) => {
  if (ids.length) holders.set(path, ids);
  else holders.delete(path);
  holdersChanged.forEach((f) => f());
};
const takeOver = async (path: string, id: string) => {
  await flushNotes(path); // what the old one typed goes into the file before the copy shows it
  setHolders(path, [id, ...(holders.get(path) ?? []).filter((h) => h !== id)]);
};
const under = (path: string, prefix: string) => path === prefix || path.startsWith(`${prefix}/`);

/** Save what is typed and not yet saved in `path` or anything under it. */
export const flushNotes = (path: string) =>
  Promise.all([...live].filter(([p]) => under(p, path)).map(([, e]) => e.flush()));
/** The unsaved text of `path` and anything under it is not wanted any more. */
export const discardNotes = (path: string) => {
  for (const [p, e] of live) if (under(p, path)) e.discard();
};

/**
 * A note being edited. It saves itself `AUTOSAVE_MS` after the last change (and when it is
 * closed), sending the revision it was read at: a file changed meanwhile (the agent, another
 * device) is a `conflict` the operator settles with `reload` or `overwrite`. A change that
 * arrives while nothing is unsaved is simply shown.
 */
export function useNoteEditor(path: string) {
  const qc = useQueryClient();
  const file = useNote(path);
  const data = file.data;
  const [base, setBase] = useState<Note | null>(null); // what the editor's text started from
  const [draft, setDraft] = useState<string | null>(null); // null = as in `base`
  const [seen, setSeen] = useState(0);
  const [loads, setLoads] = useState(0); // the editor takes its text once: a new key remounts it
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const dirty = base !== null && base.content !== null && draft !== null && draft !== base.content;
  const me = useId();
  const first = useSyncExternalStore(
    (f) => {
      holdersChanged.add(f);
      return () => void holdersChanged.delete(f);
    },
    () => holders.get(path)?.[0],
    () => undefined,
  );
  const viewer = first !== undefined && first !== me; // a read-only copy of a note open elsewhere
  useEffect(() => {
    setHolders(path, [...(holders.get(path) ?? []), me]);
    return () => setHolders(path, (holders.get(path) ?? []).filter((h) => h !== me));
  }, [path, me]);
  // The file was deleted (by the agent, from the tree on another device): the editor keeps its text
  // but nothing is saved, so the file does not come back by itself.
  const gone = file.isError && httpStatus(file.error) === 404;

  // The file was read (again): take it, unless it is what we have or there is unsaved text.
  if (data && file.dataUpdatedAt !== seen) {
    setSeen(file.dataUpdatedAt);
    if (base === null || (data.revision !== base.revision && !dirty)) {
      setBase(data);
      setDraft(null);
      if (base !== null) setLoads(loads + 1);
    }
  }

  // The truth for saving lives outside React state: saves are queued and may outlive a render.
  const ctl = useRef({ base, text: draft, queue: Promise.resolve(), discarded: false });
  useEffect(() => {
    ctl.current.base = base;
    ctl.current.text = draft;
  }, [base, draft]);
  useEffect(() => {
    ctl.current.discarded = gone;
  }, [gone]);

  const write = (overwrite = false) => {
    const c = ctl.current;
    c.queue = c.queue.then(async () => {
      const sent = c.text;
      if (c.discarded || !c.base || sent === null || sent === c.base.content) return;
      setSaving(true);
      try {
        const saved = await saveNote(path, sent, overwrite ? undefined : c.base.revision);
        c.base = { ...saved, content: sent };
        setBase(c.base);
        qc.setQueryData(noteKey(path), c.base); // the copies of this note open elsewhere show it
        setConflict(false);
        setError(null);
      } catch (e) {
        if (httpStatus(e) === 409) setConflict(true);
        else setError(errorText(e));
      } finally {
        setSaving(false);
      }
    });
    return c.queue;
  };
  const writeRef = useRef(write);
  useEffect(() => {
    writeRef.current = write;
  });

  const edit = (value: string) => {
    ctl.current.text = value;
    setDraft(value);
    setError(null);
  };

  useEffect(() => {
    if (!dirty || saving || conflict || error || gone) return;
    const t = setTimeout(() => void writeRef.current(), AUTOSAVE_MS);
    return () => clearTimeout(t);
  }, [draft, dirty, saving, conflict, error, gone]);

  // Closing the tab saves what the timer has not yet.
  useEffect(() => {
    if (viewer) return;
    const c = ctl.current;
    c.discarded = false;
    const entry = {
      flush: () => writeRef.current(),
      discard: () => void (c.discarded = true),
    };
    live.set(path, entry);
    return () => {
      if (live.get(path) === entry) live.delete(path);
      void writeRef.current();
    };
  }, [path, viewer]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const reload = async () => {
    ctl.current.text = null;
    setDraft(null);
    setConflict(false);
    setError(null);
    await file.refetch();
  };

  return {
    file, base, draft, dirty, saving, error, conflict, gone, loads, viewer, edit, reload,
    takeOver: () => takeOver(path, me),
    save: () => write(),
    overwrite: () => write(true),
  };
}

export type NoteEditorState = ReturnType<typeof useNoteEditor>;

/** One note: a header (path, save state, download, delete) over the editor or a preview. */
export function NoteView({
  path,
  onDirtyChange,
  actions,
  headerRef,
}: {
  path: string;
  /** The header as a drag handle, when the note is a pane. */
  headerRef?: React.Ref<HTMLDivElement>;
  onDirtyChange?: (dirty: boolean) => void;
  /** More buttons at the end of the header. */
  actions?: React.ReactNode;
}) {
  const editor = useNoteEditor(path);
  const { file, base, draft, dirty, saving, error, conflict, gone, loads, viewer, edit, reload, save, overwrite } =
    editor;
  const isText = base?.content != null;
  const [mode, setMode] = useState<ViewMode>("preview"); // markdown opens rendered (other files ignore it)
  const qc = useQueryClient();
  const { remove } = useNotesActions();
  const [deleting, setDeleting] = useState(false);
  const [savingAs, setSavingAs] = useState(false);
  const draftNote = isDraft(path);
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);
  const type = nameOf(path).toLowerCase().endsWith(".pdf") ? "pdf" : "image";

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PanelHeader ref={headerRef} className={headerRef ? "@container cursor-grab" : "@container"}>
        <NotebookText className="shrink-0" />
        <span
          className={cn("min-w-0 flex-1 truncate", gone && "line-through")}
          title={`${gone ? `${path} (deleted)` : path}${base ? ` · ${formatSize(base.size)}` : ""}`}
        >
          {nameOf(path)}
        </span>
        {gone ? (
          <span className="shrink-0 text-destructive">Deleted</span>
        ) : (
          base?.content != null && (
            <span className="shrink-0 text-muted-foreground">
              {viewer ? "Read only" : draftNote ? "Draft" : saving ? "Saving…" : dirty ? "Edited" : "Saved"}
            </span>
          )
        )}
        {!gone && draftNote && isText && (
          <Button
            size="xs"
            variant="outline"
            title="Save the draft as a file of the notes; from then on it saves itself"
            onClick={() => setSavingAs(true)}
          >
            Save as…
          </Button>
        )}
        {!gone && isText && isMarkdown(path) && (
          <MarkdownToggle mode={mode} onChange={setMode} />
        )}
        {!gone && viewer && isText && (
          <Button
            size="xs"
            variant="outline"
            title="This note is open for editing elsewhere: edit it here instead"
            onClick={() => void editor.takeOver()}
          >
            Edit
          </Button>
        )}
        {!gone && (
          <>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Download"
              title="Download"
              nativeButton={false}
              render={<a href={rawUrl(path)} download />}
            >
              <Download />
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Delete the note"
              title="Delete the note"
              onClick={() => setDeleting(true)}
            >
              <Trash2 />
            </Button>
          </>
        )}
        {actions}
      </PanelHeader>
      {deleting && (
        <ConfirmDialog
          title={`Delete ${path}?`}
          description="The file is deleted for good."
          confirmLabel="Delete"
          onConfirm={async () => {
            discardNotes(path);
            await remove.mutateAsync(path);
            void notesDeleted(qc, path); // closes it here and wherever else it is open
          }}
          onClose={() => setDeleting(false)}
        />
      )}

      {savingAs && <SaveAsDialog path={path} onClose={() => setSavingAs(false)} />}

      {conflict && (
        <Alert variant="destructive" className="m-2 w-auto shrink-0">
          <AlertTitle>The file changed since it was opened</AlertTitle>
          <AlertDescription>
            <p>Nothing was saved. Reload it (your changes are lost) or overwrite what is there.</p>
            <div className="mt-2 flex gap-2">
              <Button size="sm" variant="outline" disabled={saving} onClick={reload}>
                Reload
              </Button>
              <Button size="sm" variant="destructive" disabled={saving} onClick={overwrite}>
                Overwrite
              </Button>
            </div>
          </AlertDescription>
        </Alert>
      )}
      {error && (
        <p role="alert" className="shrink-0 border-b px-3 py-1.5 text-sm text-destructive">
          Not saved: {error}
        </p>
      )}

      <div className="flex min-h-0 flex-1 flex-col overflow-auto">
        {file.isPending && (
          <div className="flex h-40 items-center justify-center text-muted-foreground">
            <Loader2 className="animate-spin" />
          </div>
        )}
        {file.isError && !base && (
          <p role="alert" className="p-4 text-sm text-destructive">
            {errorText(file.error)}
          </p>
        )}
        {base?.content != null && (
          <WorkspaceEditor
            key={loads}
            mode={mode}
            name={nameOf(path)}
            value={draft ?? base.content}
            onChange={edit}
            onSave={() => void save()}
            readOnly={gone || viewer}
            autoFocus={focusOnOpen.has(path)}
            onAutoFocus={() => focusOnOpen.delete(path)}
          />
        )}
        {base && base.content === null && base.inline && type === "image" && (
          // eslint-disable-next-line @next/next/no-img-element -- streamed from our own API
          <img
            src={rawUrl(path, true)}
            alt={nameOf(path)}
            className="mx-auto max-h-full max-w-full object-contain p-2"
          />
        )}
        {base && base.content === null && base.inline && type === "pdf" && (
          <iframe src={rawUrl(path, true)} title={nameOf(path)} className="min-h-0 flex-1 border-0" />
        )}
        {base && base.content === null && !base.inline && (
          <p className="p-4 text-sm text-muted-foreground">
            {base.size > base.limit
              ? `This file is larger than ${formatSize(base.limit)}, the limit for editing here.`
              : "This is not a text file."}{" "}
            Download it to open it.
          </p>
        )}
      </div>
    </div>
  );
}

/** The folders of the notes a draft can go to: no dot names (`.drafts/` itself included). */
function noteFolders(nodes: FileNode[] | undefined): string[] {
  const out: string[] = [];
  const walk = (list: FileNode[]) => {
    for (const node of list) {
      if (node.type !== "dir" || node.name.startsWith(".")) continue;
      out.push(node.path);
      walk(node.children);
    }
  };
  walk(nodes ?? []);
  return out.sort((a, b) => a.localeCompare(b));
}

/** A draft becomes a file of the notes: moved from `.drafts/` to the folder and name chosen. */
function SaveAsDialog({ path, onClose }: { path: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { move } = useNotesActions();
  const folders = noteFolders(useNotesTree().data?.nodes);
  const [folder, setFolder] = useState("");
  const [name, setName] = useState(nameOf(path));
  const [error, setError] = useState("");
  const items = [
    { value: "", label: "/ (top of the notes)" },
    ...folders.map((f) => ({ value: f, label: `${f}/` })),
  ];
  const submit = async () => {
    const file = name.trim().replace(/^\/+/, "");
    const target = folder ? `${folder}/${file}` : file;
    if (!file || isDraft(target)) return setError("Type a name, e.g. disk.txt");
    try {
      await flushNotes(path); // what is typed goes into the draft before it moves
      await move.mutateAsync({ from: path, to: target });
    } catch (e) {
      return setError(httpStatus(e) === 409 ? `${target} already exists.` : errorText(e));
    }
    void notesMoved(qc, path, target);
    onClose();
  };
  return (
    <FormDialog
      title="Save the note as"
      submitLabel="Save"
      pending={move.isPending}
      onClose={onClose}
      onSubmit={() => void submit()}
    >
      <Field id="save-as-folder" label="Folder">
        <Select items={items} value={folder} onValueChange={(v) => setFolder(v ?? "")}>
          <SelectTrigger id="save-as-folder" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent alignItemWithTrigger={false}>
            {items.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <Field id="save-as-name" label="Name" hint="A / in the name makes a new folder: logs/today.txt">
        <Input
          id="save-as-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onFocus={(e) => {
            // The name is selected without its extension, ready to be typed over.
            const dot = e.target.value.lastIndexOf(".");
            e.target.setSelectionRange(0, dot > 0 ? dot : e.target.value.length);
          }}
          required
          autoFocus
        />
      </Field>
      <FormError message={error} />
    </FormDialog>
  );
}
