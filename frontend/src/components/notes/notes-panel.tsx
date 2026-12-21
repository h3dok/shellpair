"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  FilePlus,
  Folder,
  FolderPlus,
  ListChevronsDownUp,
  ListChevronsUpDown,
  NotebookText,
  Upload,
} from "lucide-react";
import { type DragEvent, useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/inventory/dialogs";
import { discardNotes, flushNotes } from "@/components/notes/note-editor";
import { WorkspaceTree, type WorkspaceTreeHandle } from "@/components/settings/workspace-tree";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SidebarPanelHeader, SidebarSearch } from "@/components/workspace/panel-header";
import { askConfirm } from "@/lib/confirm";
import { errorText, parentOf } from "@/lib/agent-files";
import { httpStatus } from "@/lib/api";
import { useNotesActions, useNotesSearch, useNotesTree } from "@/lib/notes";
import { notesDeleted, notesMoved } from "@/lib/panes";
import { useSessionTabs } from "@/lib/sessions";
import { SNIPPETS_DIR } from "@/lib/snippets";
import { type NotesScope, useWorkspace } from "@/lib/workspace-store";

type Pick = { path: string; dir: boolean };

/**
 * Top folders of the notes that have their own place in the switch: the agent's own files
 * (`sandbox.AGENT_DIR` on the backend) and the operator's snippets (`store.SNIPPETS_DIR`).
 */
const SCOPE_DIRS = { agent: "agent", snippets: SNIPPETS_DIR } as const;
const scopeOf = (path: string): NotesScope =>
  (Object.keys(SCOPE_DIRS) as (keyof typeof SCOPE_DIRS)[]).find(
    (scope) => path === SCOPE_DIRS[scope] || path.startsWith(`${SCOPE_DIRS[scope]}/`),
  ) ?? "notes";

/** A file dragged out of the notes tree carries its path under this type (see `SessionPanes`). */
export const NOTE_DRAG = "application/x-shellpair-note";

/**
 * The user's notes in the sidebar, worked like the explorer of VS Code: a click on a file opens
 * it in a tab, F2 renames, Delete deletes, rows are dragged into folders, files dropped from
 * the desktop are uploaded. Names that start with a dot are hidden from the agent.
 * The switch on top is a filter over the one folder: "Snippets" shows `snippets/`, "Agent"
 * `agent/`, "Notes" the rest.
 */
export function NotesPanel() {
  const tree = useNotesTree();
  const { create, folder, remove, move, upload } = useNotesActions();
  const qc = useQueryClient();
  const { openNoteTab } = useSessionTabs();
  const openNote = (path: string) => void openNoteTab(path).catch((e) => setError(errorText(e)));
  const [current, setCurrent] = useState<Pick | null>(null);
  const [deleting, setDeleting] = useState<Pick | null>(null);
  const [error, setError] = useState("");
  const treeRef = useRef<WorkspaceTreeHandle>(null);
  const input = useRef<HTMLInputElement>(null);
  const scope = useWorkspace((s) => s.notesScope);
  const setScope = useWorkspace((s) => s.setNotesScope);
  const shown = (path: string) => scopeOf(path) === scope;
  const top = scope === "notes" ? "" : SCOPE_DIRS[scope]; // where a new file goes when nothing is chosen
  // A row chosen under another scope (switched from outside: a pane's "Edit") does not count.
  const parent = current && shown(current.path) ? parentOf(current.path, current.dir) : top;
  const nodes = tree.data?.nodes.filter((n) => shown(n.path));
  // The search box: while it has text, what it found is shown in place of the tree.
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setQ(typed.trim()), 250);
    return () => clearTimeout(t);
  }, [typed]);
  const search = useNotesSearch(q);
  const found = search.data && {
    ...search.data,
    files: search.data.files.filter(shown),
    folders: search.data.folders.filter(shown),
    matches: search.data.matches.filter((m) => shown(m.path)),
  };
  const searching = typed.trim().length >= 2;

  // Choosing a row only marks it: the tree also chooses the row a drag starts on, and a note
  // being dragged somewhere must not open a tab of its own. A click (or Enter) opens.
  const select = (pick: Pick | null) => setCurrent(pick);
  const openClicked = (e: React.MouseEvent) => {
    if (e.shiftKey || e.ctrlKey || e.metaKey) return;
    const path = e.nativeEvent.composedPath() as HTMLElement[];
    if (path[0]?.tagName === "INPUT") return; // a name being typed
    const row = path.find((el) => el.dataset?.itemPath)?.dataset.itemPath;
    if (row && !row.endsWith("/")) openNote(row);
  };
  const createEntry = async (pick: Pick) => {
    try {
      await (pick.dir ? folder : create).mutateAsync(pick.path);
    } catch (e) {
      setError(errorText(e));
      return false;
    }
    setError("");
    select(pick);
    if (!pick.dir) openNote(pick.path);
    return true;
  };
  /** The tree renamed or moved a row (folders end with `/`); false = the server refused. */
  const moveEntry = async (from: string, to: string) => {
    const [src, dst] = [from.replace(/\/$/, ""), to.replace(/\/$/, "")];
    try {
      await flushNotes(src); // what is typed goes to the old name before it changes
      await move.mutateAsync({ from: src, to: dst });
    } catch (e) {
      setError(errorText(e));
      return false;
    }
    setError("");
    void notesMoved(qc, src, dst);
    if (current && (current.path === src || current.path.startsWith(`${src}/`))) {
      setCurrent({ ...current, path: dst + current.path.slice(src.length) });
    }
    return true;
  };
  /** A row dropped on the empty space of the tree (not on a row): it goes to the top folder. */
  const moveToTop = (path: string) => {
    const src = path.replace(/\/$/, "");
    const dst = [top, src.slice(src.lastIndexOf("/") + 1)].filter(Boolean).join("/");
    if (src !== top && src !== dst) void moveEntry(src, dst);
  };
  const onEmptySpace = (e: DragEvent<HTMLElement>) =>
    !e.dataTransfer.types.includes("Files") &&
    !(e.nativeEvent.composedPath()[0] as Element | undefined)?.closest?.('[data-type="item"]');
  const send = async (files: File[], dir: string) => {
    if (files.length === 0) return;
    setError("");
    try {
      await upload.mutateAsync({ dir, files });
    } catch (e) {
      const exists = (e as { body?: { exists?: string[] } | null }).body?.exists;
      if (httpStatus(e) !== 409 || !exists) return setError(errorText(e));
      const replace = await askConfirm({
        title: `Replace ${exists.join(", ")}?`,
        description: "A file with this name is already there: it is overwritten.",
        confirmLabel: "Replace",
      });
      if (!replace) return;
      await upload.mutateAsync({ dir, files, overwrite: true }).catch((err) => setError(errorText(err)));
    }
  };

  return (
    <div
      className="flex min-h-0 flex-1 flex-col"
      onDragStart={(e) => {
        // The tree started dragging a row (it puts the path in as text): a file may also be
        // dropped on a session tab, where it opens as a pane.
        const path = e.dataTransfer.getData("text/plain");
        if (path && !path.endsWith("/")) e.dataTransfer.setData(NOTE_DRAG, path);
      }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) e.preventDefault();
      }}
      onDrop={(e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        void send([...e.dataTransfer.files], parent);
      }}
    >
      <SidebarPanelHeader>
        <Tabs
          value={scope}
          onValueChange={(value) => setScope(value as NotesScope)}
          className="min-w-0 flex-1 gap-0"
        >
          {/* A click on either also selects the top folder. */}
          <TabsList className="w-full" onClick={() => setCurrent(null)}>
            <TabsTrigger value="notes" title="Your notes">
              Notes
            </TabsTrigger>
            <TabsTrigger value="snippets" title="Commands and scripts typed into a terminal from its Snippets pane">
              Snippets
            </TabsTrigger>
            <TabsTrigger value="agent" title="The agent's own files">
              Agent
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </SidebarPanelHeader>
      <SidebarSearch
        value={typed}
        onValueChange={setTyped}
        placeholder="Search…"
        aria-label="Search the notes"
      >
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Expand all"
          title="Expand all"
          onClick={() => treeRef.current?.expandAll()}
        >
          <ListChevronsUpDown />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Collapse all"
          title="Collapse all"
          onClick={() => treeRef.current?.collapseAll()}
        >
          <ListChevronsDownUp />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="New file"
          title="New file"
          onClick={() => treeRef.current?.create("file", parent)}
        >
          <FilePlus />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="New folder"
          title="New folder"
          onClick={() => treeRef.current?.create("folder", parent)}
        >
          <FolderPlus />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Upload files"
          title="Upload files"
          disabled={upload.isPending}
          onClick={() => input.current?.click()}
        >
          <Upload />
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            void send([...(e.target.files ?? [])], parent);
            e.target.value = "";
          }}
        />
      </SidebarSearch>
      {error && (
        <p role="alert" className="px-3 py-1.5 text-xs text-destructive">
          {error}
        </p>
      )}
      {searching && (
        <div className="min-h-0 flex-1 overflow-y-auto px-1 pb-2 text-xs">
          {found &&
            found.files.length === 0 &&
            found.folders.length === 0 &&
            found.matches.length === 0 && (
            <p className="px-2 py-1 text-muted-foreground">Nothing found.</p>
          )}
          {found?.folders.map((path) => (
            <Button
              key={path}
              variant="ghost"
              size="xs"
              className="w-full justify-start"
              title={path}
              onClick={() => {
                // Back to the tree with the folder chosen.
                setTyped("");
                setQ("");
                setCurrent({ path, dir: true });
              }}
            >
              <Folder />
              <span className="truncate">{path}</span>
            </Button>
          ))}
          {found?.files.map((path) => (
            <Button
              key={path}
              variant="ghost"
              size="xs"
              className="w-full justify-start"
              title={path}
              onClick={() => openNote(path)}
            >
              <NotebookText />
              <span className="truncate">{path}</span>
            </Button>
          ))}
          {found?.matches.map((m) => (
            <button
              key={`${m.path}:${m.line}`}
              type="button"
              title={`${m.path}:${m.line}`}
              className="block w-full rounded-md px-2 py-1 text-left hover:bg-sidebar-accent"
              onClick={() => openNote(m.path)}
            >
              <span className="block truncate text-muted-foreground">
                {m.path}:{m.line}
              </span>
              <span className="block truncate font-mono">{m.text}</span>
            </button>
          ))}
          {found?.truncated && (
            <p className="px-2 py-1 text-muted-foreground">More was found; narrow the search.</p>
          )}
        </div>
      )}
      <div
        className={searching ? "hidden" : "min-h-0 flex-1"}
        onDragOver={(e) => {
          if (onEmptySpace(e) && e.dataTransfer.types.includes("text/plain")) e.preventDefault();
        }}
        onDrop={(e) => {
          if (!onEmptySpace(e)) return;
          e.preventDefault();
          moveToTop(e.dataTransfer.getData("text/plain"));
        }}
      >
        {tree.isPending && <p className="p-3 text-xs text-muted-foreground">Loading…</p>}
        {tree.isError && <p className="p-3 text-xs text-destructive">Failed to load the notes.</p>}
        {nodes?.length === 0 && (
          <p className="px-3 pt-2 text-xs text-muted-foreground">
            {scope === "agent"
              ? "What the agent writes for itself: plans, its notes on skills, MCP servers and groups. Nothing yet."
              : scope === "snippets"
                ? "Commands and scripts of your own: a folder is a block of the Snippets pane of a terminal, a file is a button that types it into the terminal."
                : "Notes, runbooks and scripts of your own. Create a file above or drop files here. A name that starts with a dot is hidden from the agent."}
          </p>
        )}
        {nodes && (
          <div
            className="contents"
            onClick={openClicked}
            onKeyDown={(e) => {
              const typing = (e.nativeEvent.composedPath()[0] as HTMLElement | undefined)?.tagName === "INPUT";
              if (e.key === "Enter" && !typing && current && !current.dir) openNote(current.path);
            }}
          >
          <WorkspaceTree
            key={scope}
            ref={treeRef}
            nodes={nodes}
            selected={current?.path ?? null}
            onSelect={select}
            onDelete={setDeleting}
            onCreate={createEntry}
            onMove={moveEntry}
            onError={setError}
            background="var(--sidebar)"
          />
          </div>
        )}
      </div>

      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.path}?`}
          description={
            deleting.dir
              ? "The folder and everything in it are deleted for good."
              : "The file is deleted for good."
          }
          confirmLabel="Delete"
          onConfirm={async () => {
            discardNotes(deleting.path);
            await remove.mutateAsync(deleting.path);
            void notesDeleted(qc, deleting.path);
            setCurrent(null);
          }}
          onClose={() => setDeleting(null)}
        />
      )}
    </div>
  );
}
