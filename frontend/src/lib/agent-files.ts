"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";

/** A node of a file tree (the operator's notes, see `lib/notes.ts`). */
export type FileNode =
  | { type: "dir"; name: string; path: string; children: FileNode[] }
  | { type: "file"; name: string; path: string; size: number };

/** The agent's memory (AGENTS.md) and the `revision` it was read at: a save from a stale one is refused (409). */
export type Memory = { content: string; revision: string; max_bytes: number };

/**
 * Read once per visit to Settings (`gcTime: 0` drops it when the page closes, `staleTime` keeps a
 * refetch from changing the revision under a draft): the editor starts from this text and
 * revision, and a save made after the agent changed the file meanwhile is a 409, not an overwrite.
 */
export function useMemory() {
  return useQuery({
    queryKey: ["agent", "memory"],
    queryFn: () => api<Memory>("/agent/memory/"),
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
}

/** Save the memory. `revision` "" = the file must not exist yet, undefined = overwrite. */
export function useSaveMemory() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { content: string; revision?: string }) =>
      api<Memory>("/agent/memory/", { method: "PUT", body: JSON.stringify(v) }),
    onSuccess: (memory) => qc.setQueryData(["agent", "memory"], memory),
  });
}

/** The message of a failed call. */
export function errorText(error: unknown): string {
  // Duck-typed like `httpStatus`: `instanceof ApiError` breaks when a module is hot-reloaded.
  const body = (error as { body?: Record<string, unknown> | null } | null)?.body ?? null;
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  for (const value of Object.values(body ?? {})) {
    if (Array.isArray(value) && typeof value[0] === "string") return value[0];
  }
  return "The request failed.";
}

/** The folder a new entry goes into: the selected folder, or the folder of the selected file. */
export function parentOf(path: string, isDir: boolean): string {
  return isDir ? path : path.split("/").slice(0, -1).join("/");
}
