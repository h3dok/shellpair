"use client";

import { useQuery } from "@tanstack/react-query";

import type { FileNode } from "@/lib/agent-files";
import { api } from "@/lib/api";
import type { Note, NoteSearch } from "@/lib/notes";

/**
 * The operator's snippets: the notes under `snippets/` (`store.SNIPPETS_DIR` on the backend).
 * A folder is a collapsible block of the Snippets pane, a file a button that types it into a terminal.
 */
export const SNIPPETS_DIR = "snippets";

/** What the folder is for, told to the operator (`store.FOLDER_READMES`): not a button. */
const README = `${SNIPPETS_DIR}/README.md`;

export type Snippet = { path: string; label: string };
/** `path` is the path under `snippets/` ("" for the folder itself), e.g. "install/web". */
export type SnippetFolder = {
  path: string;
  name: string;
  folders: SnippetFolder[];
  snippets: Snippet[];
};

/** The file name without its last extension: `docker.sh` is "docker". */
const labelOf = (name: string) => name.replace(/(?<=.)\.[^.]*$/, "");

/** The folders and buttons of the pane, in the tree's order; a folder with nothing in it is left out. */
export function snippetTree(nodes: FileNode[] | undefined): SnippetFolder {
  const walk = (children: FileNode[], path: string, name: string): SnippetFolder => ({
    path,
    name,
    folders: children
      .filter((n) => n.type === "dir")
      .map((n) => walk(n.children, path ? `${path}/${n.name}` : n.name, n.name))
      .filter((f) => snippetCount(f) > 0),
    snippets: children
      .filter((n) => n.type === "file" && n.path !== README)
      .map((n) => ({ path: n.path, label: labelOf(n.name) })),
  });
  const root = nodes?.find((n) => n.type === "dir" && n.path === SNIPPETS_DIR);
  return walk(root?.type === "dir" ? root.children : [], "", "");
}

/** The buttons in a folder and everything under it. */
export const snippetCount = (folder: SnippetFolder): number =>
  folder.folders.reduce((sum, f) => sum + snippetCount(f), folder.snippets.length);

/** The paths of all folders under `folder`. */
export const snippetFolderPaths = (folder: SnippetFolder): string[] =>
  folder.folders.flatMap((f) => [f.path, ...snippetFolderPaths(f)]);

/** `folder` with only the buttons `keep` accepts, without the folders left empty. */
export function filterSnippets(
  folder: SnippetFolder,
  keep: (snippet: Snippet, folder: string) => boolean,
): SnippetFolder {
  return {
    ...folder,
    folders: folder.folders
      .map((f) => filterSnippets(f, keep))
      .filter((f) => snippetCount(f) > 0),
    snippets: folder.snippets.filter((snippet) => keep(snippet, folder.path)),
  };
}

/** The text of a snippet, read anew at every click (it may have been edited meanwhile). */
export async function snippetText(path: string): Promise<string> {
  const note = await api<Note>(`/notes/file/?path=${encodeURIComponent(path)}`);
  if (note.content === null) throw new Error(`${path} is not a text file.`);
  return note.content;
}

/** Snippets by name and by a line of their text (the notes search, only under `snippets/`). */
export function useSnippetSearch(q: string) {
  return useQuery({
    queryKey: ["notes", "search", SNIPPETS_DIR, q],
    queryFn: () =>
      api<NoteSearch>(`/notes/search/?q=${encodeURIComponent(q)}&under=${SNIPPETS_DIR}`),
    enabled: q.length >= 2,
    placeholderData: (previous) => previous,
  });
}

/** The text of a snippet for its preview, read while the preview is open (`enabled`). */
export function useSnippetPreview(path: string, enabled: boolean) {
  return useQuery({
    queryKey: ["notes", "snippet", path],
    queryFn: () => snippetText(path),
    enabled,
    retry: false,
  });
}
