"use client";

import { useQuery } from "@tanstack/react-query";

import { api, ApiError, csrfToken } from "@/lib/api";

export type SftpEntry = {
  name: string;
  /** Absolute remote path. */
  path: string;
  /** `link` is a symlink that does not lead to a directory. */
  type: "dir" | "file" | "link";
  size: number;
  mtime: number | null;
  mode: number | null;
};

export type SftpListing = { path: string; parent: string | null; entries: SftpEntry[] };

/** `large` is an image over the server's preview `limit` (bytes); long text is cut at it. */
export type SftpPreview =
  | {
      kind: "text";
      name: string;
      size: number;
      limit: number;
      truncated: boolean;
      /** Valid UTF-8 shown in full: safe to save back. */
      editable: boolean;
      /** Names this content; a save that sends it back is refused if the file changed since. */
      revision: string | null;
      content: string;
    }
  | { kind: "image" | "binary" | "large"; name: string; size: number; limit: number };

const hostBase = (hostId: number) => `/sftp/hosts/${hostId}`;
const query = (path: string, extra: Record<string, string> = {}) =>
  new URLSearchParams({ path, ...extra }).toString();

/** Plain link: the browser downloads the stream itself (session cookie, no JS buffering). */
export const downloadUrl = (hostId: number, path: string, inline = false) =>
  `/api${hostBase(hostId)}/download/?${query(path, inline ? { inline: "1" } : {})}`;

/** Largest file (bytes) opened in an editor or a tab; the server's `PREVIEW_LIMIT` is the same. */
export const OPEN_LIMIT = 8 * 1024 * 1024;

export const sftpKey = (hostId: number) => ["sftp", hostId] as const;

/** Query of a directory's entries; an empty path is the login directory. */
export const directoryQuery = (hostId: number, path: string) => ({
  queryKey: [...sftpKey(hostId), "list", path],
  queryFn: () => api<SftpListing>(`${hostBase(hostId)}/list/?${query(path)}`),
  staleTime: 15_000,
  retry: false,
});

export function useDirectory(hostId: number, path: string, enabled = true) {
  return useQuery({ ...directoryQuery(hostId, path), enabled });
}

export const fileKey = (hostId: number, path: string) => ["sftp-file", hostId, path] as const;

/**
 * A file open in a tab or in the viewer modal. It is read once and stays as it was read (its key
 * is outside `sftpKey`, so a refresh of the tree does not swap the text under an edit); the
 * editor reloads it itself, and nothing is kept once it is closed (it can be megabytes).
 */
export function useFile(hostId: number, path: string) {
  return useQuery({
    queryKey: fileKey(hostId, path),
    queryFn: () => api<SftpPreview>(`${hostBase(hostId)}/read/?${query(path)}`),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}

/** Saves text into an existing file; with `revision` only if the file is still that one (else 409). */
export function writeFile(hostId: number, path: string, content: string, revision?: string | null) {
  return api<{ size: number; revision: string }>(`${hostBase(hostId)}/write/`, {
    method: "POST",
    body: JSON.stringify({ path, content, ...(revision ? { revision } : {}) }),
  });
}

export type SftpAction = "mkdir" | "delete" | "move" | "copy";

/** A file operation on the host. Rejects with the API error (use `sftpError` for its message). */
export function sftpPost(hostId: number, action: SftpAction, body: Record<string, string>) {
  return api<unknown>(`${hostBase(hostId)}/${action}/`, { method: "POST", body: JSON.stringify(body) });
}

export type TransferResult = {
  ok: boolean;
  /** Why the copy stopped (what was copied before is kept). */
  error: string | null;
  dst_dir: string;
  files: number;
  planned_files: number;
  bytes: number;
  skipped: string[];
};

/**
 * Copies files and folders from one host to another through the backend. Rejects with the API
 * error: 409 lists what already exists (`existingNames`) until repeated with `overwrite`.
 */
export function transferFiles(body: {
  src_host: number;
  dst_host: number;
  paths: string[];
  dst_dir: string;
  overwrite?: boolean;
}) {
  return api<TransferResult>("/sftp/transfer/", { method: "POST", body: JSON.stringify(body) });
}

/** Parent of a remote absolute path ("/" for top-level entries). */
export function dirname(path: string): string {
  const i = path.replace(/\/+$/, "").lastIndexOf("/");
  return i <= 0 ? "/" : path.slice(0, i);
}

/** Human-readable message of a failed SFTP call. */
export function sftpError(error: unknown): string {
  const detail = (error as { body?: { detail?: unknown } } | null)?.body?.detail;
  return typeof detail === "string" ? detail : "Request failed.";
}

/** Names that already exist in the target (409), for the overwrite prompt. */
export function existingNames(error: unknown): string[] | null {
  if ((error as { status?: unknown } | null)?.status !== 409) return null;
  const exists = (error as { body?: { exists?: unknown } }).body?.exists;
  return Array.isArray(exists) ? exists.map(String) : null;
}

/** Uploads into the remote directory `dir`. XHR rather than fetch: it reports upload progress. */
export function uploadFiles(
  hostId: number,
  dir: string,
  files: File[],
  opts: { overwrite?: boolean; onProgress?: (fraction: number) => void } = {},
): Promise<void> {
  const form = new FormData();
  files.forEach((f) => form.append("file", f, f.name));
  const params = query(dir, opts.overwrite ? { overwrite: "1" } : {});
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${hostBase(hostId)}/upload/?${params}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-CSRFToken", csrfToken());
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) opts.onProgress?.(e.loaded / e.total);
    };
    xhr.onerror = () => reject(new ApiError(0, { detail: "Network error." }));
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        // non-JSON error page
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new ApiError(xhr.status, body));
    };
    xhr.send(form);
  });
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i++;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[i]}`;
}
