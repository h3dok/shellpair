"use client";

import type { QueryClient } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";

import { discardNotes, flushNotes } from "@/components/notes/note-editor";
import { type SessionDetail, sessionsApi } from "@/lib/agent";
import { api } from "@/lib/api";
import { askConfirm } from "@/lib/confirm";
import { type Note, isDraft, noteKey } from "@/lib/notes";
import { type Place, isNoteLeaf, noteLeaf, noteOf } from "@/lib/terminal-layout";
import { panesOf, useWorkspace } from "@/lib/workspace-store";

/**
 * What is open in a tab is the backend's (`AgentSession.panes`, `apps/agent/panes.py`): a pane
 * is opened and closed there, and the answer (like the `panes` event other devices get) is the
 * new list, which the tab then shows. A terminal or a file browser is asked for by its host; the
 * backend picks the key (one more on a host that has one already).
 */
/** What to open: a pane by its id, or one more terminal or file browser on a host. */
export type Opening = string | { terminal: number } | { browser: number };

/** A file dragged out of the file browser's tree carries `{hostId, path}` under this type. */
export const FILE_DRAG = "application/x-shellpair-file";

const detailKey = (tabId: string) => ["sessions", "detail", tabId];

/** Show the backend's list in the tab and keep the cached session in step. */
export type Panes = { panes: string[]; hidden: string[]; attached: string[] };

export function showPanes(qc: QueryClient, tabId: string, now: Panes) {
  qc.setQueryData<SessionDetail>(detailKey(tabId), (old) =>
    old ? { ...old, panes: now.panes, hidden_panes: now.hidden, attached: now.attached } : old,
  );
  useWorkspace.getState().applyPanes(tabId, now.panes, now.hidden, now.attached);
  for (const pane of now.panes) {
    const key = arrangeKey(tabId, pane);
    const arrange = arranging.get(key);
    if (!arrange) continue;
    arranging.delete(key);
    arrange();
  }
}

/**
 * What to do with a pane being opened as soon as the tab shows it. The list comes either with
 * the answer to the request or, often before it, as the session's `panes` event: whichever is
 * first runs it, in the same update, so the pane is first drawn already arranged.
 */
const arranging = new Map<string, () => void>();
const arrangeKey = (tabId: string, pane: string) => `${tabId}\n${pane}`;

/** `arrange` (for a pane asked for by its id) runs when the tab first shows it (`arranging`). */
export async function openPane(
  qc: QueryClient,
  tabId: string,
  what: Opening,
  where?: Place,
  arrange?: () => void,
): Promise<string> {
  const key = typeof what === "string" && arrange ? arrangeKey(tabId, what) : null;
  if (key && arrange) arranging.set(key, arrange);
  let opened;
  try {
    opened = await api<Panes & { pane: string }>(`/agent/sessions/${tabId}/panes/`, {
      method: "POST",
      body: JSON.stringify(typeof what === "string" ? { pane: what } : what),
    });
  } catch (error) {
    if (key) arranging.delete(key);
    throw error;
  }
  const { pane, ...now } = opened;
  showPanes(qc, tabId, now);
  if (key) arranging.delete(key);
  const store = useWorkspace.getState();
  if (where) store.movePane(tabId, pane, where);
  // What the operator opens is what they want to see, also in a tab showing one pane at a time.
  store.setFocused(tabId, pane);
  if (typeof what !== "string") {
    if ("terminal" in what) store.setActiveTerminal(tabId, pane);
    // A host that is new to the session joined it with the pane.
    void qc.invalidateQueries({ queryKey: detailKey(tabId) });
  }
  return pane;
}

export async function closePane(qc: QueryClient, tabId: string, pane: string): Promise<void> {
  const now = await api<Panes>(`/agent/sessions/${tabId}/panes/close/`, {
    method: "POST",
    body: JSON.stringify({ pane }),
  });
  showPanes(qc, tabId, now);
  // A tab with nothing in it is of no use: closing its last pane closes it.
  if (now.panes.length === 0) await requestCloseTab(qc, tabId);
}

/**
 * Draft notes (`isDraft`) that closing `panes` of a tab leaves open nowhere: an empty one goes,
 * for one with text the operator is asked. null = the operator keeps them, nothing closes;
 * otherwise the function to call once the panes are closed (it deletes the files).
 */
export async function settleDrafts(
  qc: QueryClient,
  tabId: string,
  panes: string[],
): Promise<(() => void) | null> {
  const tabs = useWorkspace.getState().tabs;
  const elsewhere = (path: string) =>
    tabs.some((t) => t.id !== tabId && (t.notes ?? []).includes(path));
  const drafts = panes
    .filter(isNoteLeaf)
    .map(noteOf)
    .filter((path) => isDraft(path) && !elsewhere(path));
  for (const path of drafts) {
    await flushNotes(path).catch(() => undefined);
    const text = qc.getQueryData<Note>(noteKey(path))?.content;
    if (text === "") continue;
    const name = path.split("/").at(-1) ?? path;
    const discard = await askConfirm({
      title: `Discard ${name}?`,
      description:
        "This draft was never saved under a name: its text is lost. Cancel and use Save as… in its header to keep it.",
      confirmLabel: "Discard",
    });
    if (!discard) return null;
  }
  // Nothing is saved any more: closing the editor would write the file again.
  for (const path of drafts) discardNotes(path);
  return () => {
    for (const path of drafts) {
      void api<void>(`/notes/file/?path=${encodeURIComponent(path)}`, { method: "DELETE" })
        .catch(() => undefined)
        .finally(() => qc.invalidateQueries({ queryKey: ["notes", "tree"] }));
    }
  };
}

/** Close a pane the operator closes: a draft note in it is settled first (`settleDrafts`). */
export async function closePaneAsked(qc: QueryClient, tabId: string, pane: string) {
  const done = await settleDrafts(qc, tabId, [pane]);
  if (!done) return;
  await closePane(qc, tabId, pane);
  done();
}

/**
 * Close a tab, asking first while its agent works (`closingTab`): closing stops it. Its draft
 * notes are settled before (`settleDrafts`).
 */
export async function requestCloseTab(qc: QueryClient, tabId: string): Promise<void> {
  // Asked now, not read from the cache: the run may have been started on another device.
  const working = await api<SessionDetail>(`/agent/sessions/${tabId}/`).then(
    (session) => session.run_state === "running",
    () => false,
  );
  // Its drafts stay in `.drafts/` when it closes from that question.
  if (working) return useWorkspace.getState().setClosingTab(tabId);
  const tab = useWorkspace.getState().tabs.find((t) => t.id === tabId);
  const done = tab ? await settleDrafts(qc, tabId, panesOf(tab)) : () => undefined;
  if (!done) return;
  closeSessionTab(qc, tabId);
  done();
}

/**
 * Close a tab: its agent run and terminals end. Its session stays in the history, unless nothing
 * was ever said in it.
 */
export function closeSessionTab(qc: QueryClient, tabId: string) {
  useWorkspace.getState().closeTab(tabId);
  sessionsApi
    .tabClosed(tabId)
    .catch(() => undefined)
    .then(() => sessionsApi.discardIfEmpty(tabId))
    .catch(() => undefined)
    .finally(() => qc.invalidateQueries({ queryKey: ["sessions"] }));
}

/**
 * Hide a pane from the agent, or show it again. The agent is not told about a hidden pane, cannot
 * read a hidden terminal and never types into one (its commands go to another terminal).
 */
export async function hidePane(qc: QueryClient, tabId: string, pane: string, hide: boolean) {
  const now = await api<Panes>(`/agent/sessions/${tabId}/panes/hide/`, {
    method: "POST",
    body: JSON.stringify({ pane, hidden: hide }),
  });
  showPanes(qc, tabId, now);
}

/**
 * Give a note or a file of a host to the agent without opening it in the tab (`item` is its
 * `noteLeaf` / `fileLeaf` id), or take it back. The agent is told about it with the next message.
 */
export async function attachItem(qc: QueryClient, tabId: string, item: string, attached: boolean) {
  const now = await api<Panes>(`/agent/sessions/${tabId}/attach/`, {
    method: "POST",
    body: JSON.stringify({ item, attached }),
  });
  showPanes(qc, tabId, now);
  // A file's host joined the session with it.
  if (attached) void qc.invalidateQueries({ queryKey: detailKey(tabId) });
}

export function usePanes(tabId: string) {
  const qc = useQueryClient();
  return useMemo(
    () => ({
      open: (what: Opening, where?: Place, arrange?: () => void) =>
        openPane(qc, tabId, what, where, arrange),
      close: (pane: string) => closePaneAsked(qc, tabId, pane),
      hide: (pane: string, hide: boolean) => hidePane(qc, tabId, pane, hide),
      attach: (item: string, attached: boolean) => attachItem(qc, tabId, item, attached),
    }),
    [qc, tabId],
  );
}

const under = (path: string, prefix: string) => path === prefix || path.startsWith(`${prefix}/`);

/** A note (or a folder of notes) was renamed or moved: the tabs that show it follow. */
export async function notesMoved(qc: QueryClient, from: string, to: string) {
  const before = useWorkspace.getState().tabs.map((t) => ({
    id: t.id,
    paths: (t.notes ?? []).filter((p) => under(p, from)),
  }));
  const given = useWorkspace.getState().tabs.map((t) => ({
    id: t.id,
    items: (t.attached ?? []).filter((a) => isNoteLeaf(a) && under(noteOf(a), from)),
  }));
  useWorkspace.getState().moveNotes(from, to); // the panes keep their places under the new names
  const moved = (path: string) => noteLeaf(to + path.slice(from.length));
  for (const { id, paths } of before) {
    for (const path of paths) {
      await openPane(qc, id, moved(path)).catch(() => undefined);
      await closePane(qc, id, noteLeaf(path)).catch(() => undefined);
    }
  }
  for (const { id, items } of given) {
    for (const item of items) {
      await attachItem(qc, id, moved(noteOf(item)), true).catch(() => undefined);
      await attachItem(qc, id, item, false).catch(() => undefined);
    }
  }
}

/** A note (or a folder of notes) was deleted: its panes close. */
export async function notesDeleted(qc: QueryClient, path: string) {
  for (const tab of useWorkspace.getState().tabs) {
    for (const note of (tab.notes ?? []).filter((p) => under(p, path))) {
      await closePane(qc, tab.id, noteLeaf(note)).catch(() => undefined);
    }
    for (const item of (tab.attached ?? []).filter((a) => isNoteLeaf(a) && under(noteOf(a), path))) {
      await attachItem(qc, tab.id, item, false).catch(() => undefined);
    }
  }
}
