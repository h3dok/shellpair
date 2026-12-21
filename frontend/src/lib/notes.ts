"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { FileNode } from "@/lib/agent-files";
import { ApiError, api, csrfToken, httpStatus } from "@/lib/api";

/**
 * The user's notes: their own file tree on the backend (`/api/notes/`), shown in the sidebar.
 * `content` is null for what the editor cannot take (not UTF-8 text, or over `limit`).
 */
export type Note = {
  path: string;
  content: string | null;
  size: number;
  revision: string;
  /** The browser can show it as it is (an image or a PDF). */
  inline: boolean;
  limit: number;
};


/** Notes whose editor takes the cursor when it opens (a quick note); forgotten once it has. */
export const focusOnOpen = new Set<string>();

const TREE_KEY = ["notes", "tree"];
export const noteKey = (path: string) => ["notes", "file", path];

const query = (path: string) => `?path=${encodeURIComponent(path)}`;

/** The file's bytes: a download, or `inline` for an image / PDF to show. */
export const rawUrl = (path: string, inline = false) =>
  `/api/notes/raw/${query(path)}${inline ? "&inline=1" : ""}`;

export function useNotesTree() {
  return useQuery({
    queryKey: TREE_KEY,
    queryFn: () => api<{ nodes: FileNode[] }>("/notes/tree/"),
  });
}

/** Read fresh every time it is opened: the editor keeps its own copy while it is mounted. */
export function useNote(path: string) {
  return useQuery({
    queryKey: noteKey(path),
    queryFn: () => api<Note>(`/notes/file/${query(path)}`),
    retry: false,
    gcTime: 0,
  });
}

/** Save text. `revision` "" creates the file (409 when it exists), undefined overwrites. */
export const saveNote = (path: string, content: string, revision?: string) =>
  api<Note>("/notes/file/", { method: "PUT", body: JSON.stringify({ path, content, revision }) });

/**
 * A quick note is a draft until it is saved under a name ("Save as…" in its header): a file in
 * `.drafts/`, autosaved like any note but hidden from the agent (a dot name). Closing an empty
 * draft deletes it; one with text is deleted only when the operator says so (`settleDrafts`).
 */
export const DRAFTS_DIR = ".drafts";
export const isDraft = (path: string) => path.startsWith(`${DRAFTS_DIR}/`);

/** `.drafts/2026-01-31_14-05-09.txt`, by the clock of this device. */
function quickNotePath(now = new Date()): string {
  const two = (n: number) => String(n).padStart(2, "0");
  const date = [now.getFullYear(), two(now.getMonth() + 1), two(now.getDate())].join("-");
  const time = [now.getHours(), now.getMinutes(), now.getSeconds()].map(two).join("-");
  return `${DRAFTS_DIR}/${date}_${time}.txt`;
}

/** A new empty draft; the caller opens it (the cursor goes into it). */
export function useQuickNote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const path = quickNotePath();
      try {
        await saveNote(path, "", "");
      } catch (e) {
        if (httpStatus(e) !== 409) throw e; // made this very second: open that one
      }
      return path;
    },
    onSuccess: (path) => {
      focusOnOpen.add(path);
      void qc.invalidateQueries({ queryKey: TREE_KEY });
    },
  });
}

/** The tree calls of the sidebar; each one reads the tree again when it is done. */
export function useNotesActions() {
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries({ queryKey: TREE_KEY });
  const create = useMutation({ mutationFn: (path: string) => saveNote(path, "", ""), onSettled: done });
  const folder = useMutation({
    mutationFn: (path: string) =>
      api<{ path: string }>("/notes/folder/", { method: "POST", body: JSON.stringify({ path }) }),
    onSettled: done,
  });
  const remove = useMutation({
    mutationFn: (path: string) => api<void>(`/notes/file/${query(path)}`, { method: "DELETE" }),
    onSettled: done,
  });
  const move = useMutation({
    mutationFn: (v: { from: string; to: string }) =>
      api<{ path: string }>("/notes/move/", { method: "POST", body: JSON.stringify(v) }),
    onSettled: () => {
      done();
      // A tab opened at the new name while the move was in flight failed to read it: try again.
      void qc.invalidateQueries({ queryKey: ["notes", "file"] });
    },
  });
  const upload = useMutation({
    mutationFn: (v: { dir: string; files: File[]; overwrite?: boolean }) => uploadNotes(v),
    onSettled: done,
  });
  return { create, folder, remove, move, upload };
}

async function uploadNotes(v: { dir: string; files: File[]; overwrite?: boolean }): Promise<void> {
  const form = new FormData();
  v.files.forEach((f) => form.append("file", f, f.name));
  const resp = await fetch(`/api/notes/upload/${query(v.dir)}${v.overwrite ? "&overwrite=1" : ""}`, {
    method: "POST",
    body: form,
    headers: { "X-CSRFToken": csrfToken() },
    credentials: "same-origin",
  });
  if (!resp.ok) throw new ApiError(resp.status, await resp.json().catch(() => null));
}

export type NoteSearch = {
  /** Notes whose name contains the text. */
  files: string[];
  /** Folders whose name contains the text. */
  folders: string[];
  /** Lines that contain it. */
  matches: { path: string; line: number; text: string }[];
  truncated: boolean;
};

export function useNotesSearch(q: string) {
  return useQuery({
    queryKey: ["notes", "search", q],
    queryFn: () => api<NoteSearch>(`/notes/search/?q=${encodeURIComponent(q)}`),
    enabled: q.length >= 2,
    placeholderData: (previous) => previous,
  });
}

const BLOCK = /\n*<attached-note path="([^"]*)">[\s\S]*?<\/attached-note>/g;
const unquote = (path: string) => path.replaceAll("&quot;", '"').replaceAll("&amp;", "&");


/** A message's text as the operator wrote it, and the notes that were attached to it. */
export function splitAttachedNotes(raw: string): { text: string; notes: string[] } {
  // The backend puts the time a message was sent before its text, for the agent (`runs.py`).
  // ... and the runbook the operator called (`/name`) after it (`runbooks.expand`).
  const text = raw
    .replace(/^<sent>[^<]*<\/sent>\n?/, "")
    .replace(/\n*<runbook name="[^"]*">[\s\S]*<\/runbook>\s*$/, "");
  const notes = [...text.matchAll(BLOCK)].map((m) => unquote(m[1]));
  return { text: notes.length ? text.replace(BLOCK, "").trim() : text, notes };
}
