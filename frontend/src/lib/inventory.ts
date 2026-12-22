"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError, type GroupTree, type TreeHost, type TreeNode, type WebLink } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace-store";

// --- Entities -------------------------------------------------------------------------------

export type Group = {
  id: number;
  name: string;
  description: string;
  host_count: number;
  node_count: number;
};

export type Folder = { id: number; group: number; parent: number | null; name: string };

export type AuthType = "password" | "key";

/** A user's SSH login (user name + password or key); any number of hosts can share it. */
export type Credential = {
  id: number;
  username: string;
  auth_type: AuthType;
  ssh_key: number | null;
  ssh_key_name: string | null;
  has_secret: boolean;
  /** Password: first/last char; key: fingerprint. For telling credentials apart. */
  secret_hint: string;
  host_count: number;
};

/** A key pair of the user; the private half never leaves the backend. */
export type SshKey = {
  id: number;
  name: string;
  /** OpenSSH line to add to ~/.ssh/authorized_keys on the remote host. */
  public_key: string;
  fingerprint: string;
  credential_count: number;
  created_at: string;
};

export type Host = {
  id: number;
  group: number;
  node: number | null;
  name: string;
  hostname: string;
  port: number;
  credential: number | null;
  /** The host this one is reached through (SSH jump host); null = directly. */
  jump_host: number | null;
  /** Offered in other hosts' forms as the host to connect through. */
  is_jump_host: boolean;
  /** Links to its web interfaces, shown as icons next to its name in the tree. */
  web: WebLink[];
  notes: string;
  /** The agent is told so and asks before it changes anything. */
  production: boolean;
  host_key: string;
};

export type TestResult = { ok: boolean; message: string; pinned?: boolean };

// --- Queries --------------------------------------------------------------------------------

export function useGroups() {
  return useQuery({
    queryKey: ["inventory", "groups"],
    queryFn: () => api<Group[]>("/inventory/groups/"),
  });
}

export function useGroup(id: number | null) {
  return useQuery({
    queryKey: ["inventory", "group", id],
    queryFn: () => api<Group>(`/inventory/groups/${id}/`),
    enabled: id !== null,
  });
}

export const treeKey = (groupId: number | null) => ["inventory", "tree", groupId] as const;

export function useGroupTree(groupId: number | null) {
  return useQuery({
    queryKey: treeKey(groupId),
    queryFn: () => api<GroupTree>(`/inventory/groups/${groupId}/tree/`),
    enabled: groupId !== null,
  });
}

/**
 * Which hosts of the group answer on their SSH port right now (the backend tries them all at
 * once, a second at most): asked when a group is shown and again on the tree's Refresh button.
 * `online: null` = not checked (a host behind a jump host); `last_seen` = when it last answered.
 * While the tree is on screen it is asked again every two minutes. Its key is outside
 * ["inventory"] on purpose: a save waits for those, and must not wait for the probe (the host
 * dialog asks again on its own, without waiting).
 */
export type HostStatus = { online: boolean | null; last_seen: string | null };
export function useHostStatus(groupId: number | null) {
  return useQuery({
    queryKey: ["host-status", groupId],
    queryFn: () => api<Record<string, HostStatus>>(`/inventory/groups/${groupId}/status/`),
    enabled: groupId !== null,
    refetchInterval: 120_000,
  });
}

export function useHost(id: number | null) {
  return useQuery({
    queryKey: ["inventory", "host", id],
    queryFn: () => api<Host>(`/inventory/hosts/${id}/`),
    enabled: id !== null,
  });
}

/** Every host of the user, whatever its group: a session may hold hosts of several groups. */
export const hostsQuery = {
  queryKey: ["inventory", "hosts"],
  queryFn: () => api<Host[]>("/inventory/hosts/"),
};
export function useHosts() {
  return useQuery(hostsQuery);
}

/** Every folder of the user, whatever its group: the pickers show a host under its full path. */
export function useFolders() {
  return useQuery({
    queryKey: ["inventory", "nodes"],
    queryFn: () => api<Folder[]>("/inventory/nodes/"),
  });
}

/**
 * A host as the pickers show it: `path` is the heading it is listed under ("Group / Folder / Sub"),
 * `group` and `folder` ("Folder / Sub", empty at the group root) are its two halves.
 */
export type PickHost = {
  id: number;
  name: string;
  hostname: string;
  isJumpHost: boolean;
  path: string;
  group: string;
  folder: string;
};

/**
 * Every host of the user for a picker, under the full path of its folder ("Group / Folder"); the
 * group shown in the sidebar comes first. A session may take hosts of any group.
 */
export function useAllHosts(): PickHost[] {
  const hosts = useHosts().data ?? [];
  const groups = useGroups().data ?? [];
  const folders = useFolders().data ?? [];
  const current = useWorkspace((s) => s.groupId);
  const groupName = new Map(groups.map((g) => [g.id, g.name]));
  const folder = new Map(folders.map((f) => [f.id, f]));
  const pathOf = (h: Host) => {
    const parts: string[] = [];
    for (let f = h.node === null ? undefined : folder.get(h.node); f; f = f.parent === null ? undefined : folder.get(f.parent)) {
      parts.unshift(f.name);
    }
    return parts.join(" / ");
  };
  return hosts
    .map((h) => {
      const group = groupName.get(h.group) ?? "Hosts";
      const folder = pathOf(h);
      return {
        groupId: h.group,
        id: h.id,
        name: h.name,
        hostname: h.hostname,
        isJumpHost: h.is_jump_host,
        group,
        folder,
        path: folder ? `${group} / ${folder}` : group,
      };
    })
    .sort(
      (a, b) =>
        Number(b.groupId === current) - Number(a.groupId === current) ||
        a.path.localeCompare(b.path) ||
        a.name.localeCompare(b.name),
    )
    .map(({ id, name, hostname, isJumpHost, group, folder, path }) => ({
      id, name, hostname, isJumpHost, group, folder, path,
    }));
}

export function useSshKeys() {
  return useQuery({
    queryKey: ["inventory", "ssh-keys"],
    queryFn: () => api<SshKey[]>("/inventory/ssh-keys/"),
  });
}

export function useCredentials() {
  return useQuery({
    queryKey: ["inventory", "credentials"],
    queryFn: () => api<Credential[]>("/inventory/credentials/"),
  });
}

/** How a login is shown in lists: "root · p••••d" or "deploy · key laptop". */
export function loginLabel(c: Credential): string {
  return `${c.username} · ${c.auth_type === "key" ? `key ${c.ssh_key_name}` : c.secret_hint}`;
}

// --- Tree helpers ---------------------------------------------------------------------------

/** A host with its location in the tree, e.g. "Prod / Web" (empty at the group root). */
export type FlatHost = TreeHost & { path: string };

export function flattenHosts(tree: GroupTree | undefined): FlatHost[] {
  if (!tree) return [];
  const out: FlatHost[] = [];
  const walk = (nodes: TreeNode[], prefix: string[]) => {
    for (const n of nodes) {
      const path = [...prefix, n.name];
      walk(n.children, path);
      for (const h of n.hosts) out.push({ ...h, path: path.join(" / ") });
    }
  };
  walk(tree.nodes, []);
  for (const h of tree.hosts) out.push({ ...h, path: "" });
  return out;
}

/** Folders as a flat list with their full path, for pickers. */
export function flattenFolders(tree: GroupTree | undefined): { id: number; path: string }[] {
  const out: { id: number; path: string }[] = [];
  const walk = (nodes: TreeNode[], prefix: string[]) => {
    for (const n of nodes) {
      const path = [...prefix, n.name];
      out.push({ id: n.id, path: path.join(" / ") });
      walk(n.children, path);
    }
  };
  walk(tree?.nodes ?? [], []);
  return out;
}

/** Ids of the hosts in a folder and in every folder below it. */
export function hostsUnder(tree: GroupTree | undefined, folderId: number): number[] {
  const all = (node: TreeNode): number[] => [
    ...node.hosts.map((h) => h.id),
    ...node.children.flatMap(all),
  ];
  const find = (nodes: TreeNode[]): TreeNode | undefined => {
    for (const node of nodes) {
      const found = node.id === folderId ? node : find(node.children);
      if (found) return found;
    }
    return undefined;
  };
  const folder = find(tree?.nodes ?? []);
  return folder ? all(folder) : [];
}

/** Ids of a folder and all folders below it. */
export function folderIds(node: TreeNode): number[] {
  return [node.id, ...node.children.flatMap(folderIds)];
}

export type Move = {
  type: "node" | "host";
  id: number;
  parent_id: number | null;
  before_id: number | null;
};

/** Pure counterpart of the backend `move`, used for the optimistic update. */
export function applyMove(tree: GroupTree, move: Move): GroupTree {
  let moved: { id: number } | undefined;
  const strip = <T extends { id: number }>(items: T[]): T[] =>
    items.filter((i) => {
      if (i.id !== move.id) return true;
      moved = i;
      return false;
    });
  const clean = (nodes: TreeNode[]): TreeNode[] =>
    (move.type === "node" ? strip(nodes) : nodes).map((n) => ({
      ...n,
      children: clean(n.children),
      hosts: move.type === "host" ? strip(n.hosts) : n.hosts,
    }));
  const base: GroupTree = {
    nodes: clean(tree.nodes),
    hosts: move.type === "host" ? strip(tree.hosts) : tree.hosts,
  };
  if (!moved) return tree;

  const insert = <T extends { id: number }>(items: T[], item: T): T[] => {
    const at = move.before_id === null ? -1 : items.findIndex((i) => i.id === move.before_id);
    return at < 0 ? [...items, item] : [...items.slice(0, at), item, ...items.slice(at)];
  };
  const place = (nodes: TreeNode[]): TreeNode[] =>
    nodes.map((n) => {
      const next = { ...n, children: place(n.children) };
      if (n.id !== move.parent_id) return next;
      return move.type === "node"
        ? { ...next, children: insert(next.children, moved as TreeNode) }
        : { ...next, hosts: insert(next.hosts, moved as TreeHost) };
    });
  if (move.parent_id === null) {
    return move.type === "node"
      ? { ...base, nodes: insert(base.nodes, moved as TreeNode) }
      : { ...base, hosts: insert(base.hosts, moved as TreeHost) };
  }
  return { ...base, nodes: place(base.nodes) };
}

// --- Mutations ------------------------------------------------------------------------------

/** Generic save/delete against a DRF resource; refreshes everything under ["inventory"]. */
export function useInventoryMutation<T>(fn: (payload: T) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["inventory"] }),
  });
}

/** Drag-and-drop move with an optimistic tree update; rolls back if the backend refuses. */
export function useMoveItem(groupId: number | null) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (move: Move) =>
      api<void>("/inventory/tree/move/", { method: "POST", body: JSON.stringify(move) }),
    onMutate: async (move) => {
      await qc.cancelQueries({ queryKey: treeKey(groupId) });
      const previous = qc.getQueryData<GroupTree>(treeKey(groupId));
      if (previous) qc.setQueryData(treeKey(groupId), applyMove(previous, move));
      return { previous };
    },
    onError: (_e, _m, ctx) => {
      if (ctx?.previous) qc.setQueryData(treeKey(groupId), ctx.previous);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["inventory"] }),
  });
}

export const inventoryApi = {
  /** To the root of another group, a folder with everything inside. */
  moveToGroup: (type: Move["type"], id: number, groupId: number) =>
    api<void>("/inventory/tree/move/", {
      method: "POST",
      body: JSON.stringify({ type, id, group_id: groupId }),
    }),
  save: (resource: string, data: { id?: number; [field: string]: unknown }) =>
    api<{ id: number }>(data.id ? `/inventory/${resource}/${data.id}/` : `/inventory/${resource}/`, {
      method: data.id ? "PATCH" : "POST",
      body: JSON.stringify(data),
    }),
  remove: (resource: string, id: number) =>
    api<void>(`/inventory/${resource}/${id}/`, { method: "DELETE" }),
  testConnection: (hostId: number) =>
    api<TestResult>(`/inventory/hosts/${hostId}/test/`, { method: "POST" }),
  resetHostKey: (hostId: number) =>
    api<Host>(`/inventory/hosts/${hostId}/reset-host-key/`, { method: "POST" }),
};

/** DRF validation errors → { field: "message" }; non-field errors under "_". */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError) || typeof error.body !== "object" || !error.body) {
    return error ? { _: "Request failed." } : {};
  }
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(error.body as Record<string, unknown>)) {
    const msg = Array.isArray(value) ? value.join(" ") : String(value);
    out[key === "non_field_errors" || key === "detail" ? "_" : key] = msg;
  }
  return out;
}
