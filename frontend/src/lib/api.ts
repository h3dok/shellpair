/** Thin fetch wrapper for the Django API (same origin via Next rewrites, session cookie auth). */

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(`API ${status}`);
  }
}

/** HTTP status of a failed API call, or undefined for network errors. Duck-typed on purpose:
 * `instanceof ApiError` breaks when a module is duplicated by hot reload. */
export function httpStatus(error: unknown): number | undefined {
  const status = (error as { status?: unknown } | null)?.status;
  return typeof status === "number" ? status : undefined;
}

export function csrfToken(): string {
  return document.cookie.match(/(?:^|; )csrftoken=([^;]*)/)?.[1] ?? "";
}

async function ensureCsrf(): Promise<void> {
  if (!csrfToken()) await fetch("/api/auth/csrf/", { credentials: "same-origin" });
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (method !== "GET" && method !== "HEAD") {
    await ensureCsrf();
    headers.set("X-CSRFToken", csrfToken());
  }
  const resp = await fetch(`/api${path}`, { ...init, headers, credentials: "same-origin" });
  if (resp.status === 204) return undefined as T;
  const body = await resp.json().catch(() => null);
  if (!resp.ok) throw new ApiError(resp.status, body);
  return body as T;
}

export type User = { id: number; username: string };

/** A link to a web interface of a host; `icon` is a name of `WEB_ICONS`. */
export type WebLink = { url: string; icon: string };

export type TreeHost = {
  id: number;
  name: string;
  hostname: string;
  port: number;
  web: WebLink[];
};

export type TreeNode = {
  id: number;
  name: string;
  children: TreeNode[];
  hosts: TreeHost[];
};

/** A group's host tree: folders (nested) plus hosts sitting directly under the group root. */
export type GroupTree = { nodes: TreeNode[]; hosts: TreeHost[] };
