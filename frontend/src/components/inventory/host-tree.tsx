"use client";

import { combine } from "@atlaskit/pragmatic-drag-and-drop/combine";
import {
  draggable,
  dropTargetForElements,
  monitorForElements,
} from "@atlaskit/pragmatic-drag-and-drop/element/adapter";
import {
  ChevronRight,
  Copy,
  FolderInput,
  FolderPlus,
  ListChevronsDownUp,
  ListChevronsUpDown,
  KeyRound,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Terminal,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  ConfirmDialog,
  FolderDialog,
  HostDialog,
  MoveToGroupDialog,
} from "@/components/inventory/dialogs";
import { HostPlusIcon, WebIcon } from "@/components/inventory/host-icons";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { SidebarContent } from "@/components/ui/sidebar";
import { SidebarPanelHeader, SidebarSearch } from "@/components/workspace/panel-header";
import type { GroupTree, TreeHost, TreeNode } from "@/lib/api";
import {
  type Move,
  folderIds,
  inventoryApi,
  useGroups,
  useGroupTree,
  useHostStatus,
  useMoveItem,
} from "@/lib/inventory";
import { useSessionTabs } from "@/lib/sessions";
import { formatAgo } from "@/lib/vpn";
import { useWorkspace } from "@/lib/workspace-store";
import { cn } from "cn";

// --- Drag and drop --------------------------------------------------------------------------

type Kind = "node" | "host";
type Zone = "above" | "below" | "inside";
type DragData = { kind: Kind; id: number };
type DropData =
  | { kind: "root" }
  | (DragData & { parentId: number | null; nextSiblingId: number | null; zone: Zone });

/**
 * Other things are dragged in the app too (a terminal tile) and a host may be dropped outside
 * the tree (on a terminal): the tree only deals with its own rows.
 */
const isTreeDrag = (data: Record<string, unknown>): boolean =>
  data.kind === "node" || data.kind === "host";
const isTreeDrop = (data: Record<string, unknown> | undefined): boolean =>
  !!data && (data.kind === "root" || isTreeDrag(data));

/** Where in a row the pointer is: top/bottom edge reorders, the middle of a folder nests. */
function zoneOf(el: Element, y: number, isFolder: boolean, expanded: boolean): Zone {
  const r = el.getBoundingClientRect();
  const rel = r.height ? (y - r.top) / r.height : 0.5;
  if (isFolder) {
    if (rel < 0.25) return "above";
    if (rel > 0.75 && !expanded) return "below";
    return "inside";
  }
  return rel < 0.5 ? "above" : "below";
}

/** Translates a drop into a backend move; null when nothing would change. */
function toMove(src: DragData, target: DropData): Move | null {
  if (target.kind === "root") {
    return { type: src.kind, id: src.id, parent_id: null, before_id: null };
  }
  if (target.id === src.id && target.kind === src.kind) return null;
  // A host dropped on a folder always goes inside it; hosts are listed after folders.
  if (target.kind === "node" && (target.zone === "inside" || src.kind === "host")) {
    return { type: src.kind, id: src.id, parent_id: target.id, before_id: null };
  }
  let before: number | null = null;
  if (src.kind === target.kind) before = target.zone === "above" ? target.id : target.nextSiblingId;
  if (before === src.id) return null; // already right before the next item
  return { type: src.kind, id: src.id, parent_id: target.parentId, before_id: before };
}

type RowOptions = {
  kind: Kind;
  id: number;
  parentId: number | null;
  nextSiblingId: number | null;
  expanded: boolean;
  canDrop: (source: DragData) => boolean;
};

function useTreeRow(options: RowOptions) {
  const ref = useRef<HTMLDivElement>(null);
  const latest = useRef(options);
  const [zone, setZone] = useState<Zone | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    latest.current = options;
  });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    return combine(
      draggable({
        element: el,
        getInitialData: () => ({ kind: latest.current.kind, id: latest.current.id }),
        onDragStart: () => setDragging(true),
        onDrop: () => setDragging(false),
      }),
      dropTargetForElements({
        element: el,
        canDrop: ({ source }) =>
          isTreeDrag(source.data) && latest.current.canDrop(source.data as DragData),
        getData: ({ input, element }) => {
          const o = latest.current;
          const data: DropData = {
            kind: o.kind,
            id: o.id,
            parentId: o.parentId,
            nextSiblingId: o.nextSiblingId,
            zone: zoneOf(element, input.clientY, o.kind === "node", o.expanded),
          };
          return data;
        },
        onDrag: ({ self }) => setZone((self.data as DropData & { zone: Zone }).zone),
        onDragEnter: ({ self }) => setZone((self.data as DropData & { zone: Zone }).zone),
        onDragLeave: () => setZone(null),
        onDrop: () => setZone(null),
      }),
    );
  }, []);

  return { ref, zone, dragging };
}

function DropIndicator({ zone }: { zone: Zone | null }) {
  if (zone === "above" || zone === "below") {
    return (
      <div
        className={cn(
          "pointer-events-none absolute inset-x-1 z-10 h-0.5 rounded bg-primary",
          zone === "above" ? "top-0" : "bottom-0",
        )}
      />
    );
  }
  return null;
}

// --- Tree -----------------------------------------------------------------------------------

type DialogState =
  | { kind: "folder"; parentId?: number | null; folder?: { id: number; name: string } }
  | { kind: "host"; hostId?: number; cloneId?: number; nodeId?: number | null }
  | { kind: "move"; item: { type: Kind; id: number; name: string } }
  | {
      kind: "confirm";
      title: string;
      description: string;
      confirmLabel: string;
      run: () => Promise<unknown>;
    };

type Open = (d: DialogState) => void;

/**
 * The rows a filter leaves (`n<id>`, `h<id>`): hosts whose name or address has the text, folders
 * whose name has it (with everything inside) and the folders on the way to either.
 */
function matching(tree: GroupTree, text: string): Set<string> {
  const found = new Set<string>();
  const has = (s: string) => s.toLowerCase().includes(text);
  const walk = (nodes: TreeNode[], hosts: TreeHost[], all: boolean): boolean => {
    let any = false;
    for (const node of nodes) {
      const named = all || has(node.name);
      if (walk(node.children, node.hosts, named) || named) {
        found.add(`n${node.id}`);
        any = true;
      }
    }
    for (const host of hosts) {
      if (all || has(host.name) || has(host.hostname)) {
        found.add(`h${host.id}`);
        any = true;
      }
    }
    return any;
  };
  walk(tree.nodes, tree.hosts, false);
  return found;
}

// Nested rows are shifted by one step, like in the shadcn File Tree block.
const INDENT = "ml-4";

/** `switcher` (the group picker) is the header's name, so it is passed in from the sidebar. */
export function HostTree({ groupId, switcher }: { groupId: number; switcher: React.ReactNode }) {
  const tree = useGroupTree(groupId);
  const status = useHostStatus(groupId);
  const move = useMoveItem(groupId);
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const close = () => setDialog(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const [rootOver, setRootOver] = useState(false);
  const setCollapsedFolders = useWorkspace((s) => s.setCollapsedFolders);
  const [typed, setTyped] = useState("");
  const text = typed.trim().toLowerCase();
  const visible = useMemo(
    () => (text && tree.data ? matching(tree.data, text) : null),
    [tree.data, text],
  );

  // Folder id → folder, to forbid dropping a folder into itself or its own subtree.
  const folders = useMemo(() => {
    const index = new Map<number, TreeNode>();
    const walk = (nodes: TreeNode[]) =>
      nodes.forEach((n) => {
        index.set(n.id, n);
        walk(n.children);
      });
    walk(tree.data?.nodes ?? []);
    return index;
  }, [tree.data]);

  const canDropOn = (targetNodeId: number | null) => (source: DragData) => {
    if (source.kind !== "node" || targetNodeId === null) return true;
    const own = folders.get(source.id);
    return !own || !folderIds(own).includes(targetNodeId);
  };

  const moveRef = useRef(move.mutate);
  useEffect(() => {
    moveRef.current = move.mutate;
  });
  useEffect(
    () =>
      monitorForElements({
        onDrop: ({ source, location }) => {
          const data = location.current.dropTargets[0]?.data;
          if (!isTreeDrag(source.data) || !isTreeDrop(data)) return;
          const target = data as DropData;
          const m = toMove(source.data as DragData, target);
          if (m) moveRef.current(m);
        },
      }),
    [],
  );

  // The empty area under the tree moves an item to the group root.
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    return dropTargetForElements({
      element: el,
      canDrop: ({ source }) => isTreeDrag(source.data),
      getData: () => ({ kind: "root" }) satisfies DropData,
      onDragEnter: () => setRootOver(true),
      onDragLeave: () => setRootOver(false),
      onDrop: () => setRootOver(false),
    });
  }, []);

  const openFolderDialog = () => setDialog({ kind: "folder", parentId: null });
  const openHostDialog = () => setDialog({ kind: "host", nodeId: null });

  return (
    <div className="flex min-h-0 flex-1 flex-col text-sm">
      <SidebarPanelHeader>
        <div className="min-w-0 flex-1">{switcher}</div>
      </SidebarPanelHeader>
      <SidebarSearch
        value={typed}
        onValueChange={setTyped}
        placeholder="Search…"
        aria-label="Search the hosts"
      >
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Check which hosts are online"
          title="Check which hosts are online"
          disabled={status.isFetching}
          onClick={() => void status.refetch()}
        >
          <RefreshCw className={cn(status.isFetching && "animate-spin")} />
        </Button>
        {folders.size > 0 && (
          <>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Expand all"
              title="Expand all"
              onClick={() => setCollapsedFolders([])}
            >
              <ListChevronsUpDown />
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Collapse all"
              title="Collapse all"
              onClick={() => setCollapsedFolders([...folders.keys()])}
            >
              <ListChevronsDownUp />
            </Button>
          </>
        )}
        <Button size="icon-sm" variant="ghost" aria-label="New folder" title="New folder" onClick={openFolderDialog}>
          <FolderPlus />
        </Button>
        <Button size="icon-sm" variant="ghost" aria-label="New host" title="New host" onClick={openHostDialog}>
          <HostPlusIcon />
        </Button>
      </SidebarSearch>

      <SidebarContent>
        <div className="px-1">
          {tree.isPending && <p className="px-1 py-1 text-muted-foreground">Loading…</p>}
          {tree.isError && <p className="px-1 py-1 text-destructive">Failed to load hosts.</p>}
          {move.isError && (
            <p role="alert" className="px-1 py-1 text-destructive">
              Could not move the item.
            </p>
          )}
          {tree.data && (
            <TreeLevel
              nodes={tree.data.nodes}
              hosts={tree.data.hosts}
              parentId={null}
              visible={visible}
              canDropOn={canDropOn}
              open={setDialog}
            />
          )}
          {visible?.size === 0 && <p className="px-2 py-1 text-xs text-muted-foreground">Nothing found.</p>}
          {tree.data && tree.data.nodes.length === 0 && tree.data.hosts.length === 0 && (
            <div className="space-y-2 px-2 py-4 text-center text-muted-foreground">
              <p>This group is empty.</p>
              <div className="flex flex-wrap justify-center gap-2">
                <Button size="sm" variant="outline" onClick={openHostDialog}>
                  <HostPlusIcon /> Add host
                </Button>
                <Button size="sm" variant="outline" onClick={openFolderDialog}>
                  <FolderPlus /> Add folder
                </Button>
              </div>
            </div>
          )}
        </div>
        <div
          ref={rootRef}
          className={cn("m-2 min-h-10 flex-1 rounded-md", rootOver && "bg-sidebar-accent")}
          aria-hidden
        />
      </SidebarContent>

      {dialog?.kind === "folder" && (
        <FolderDialog groupId={groupId} parentId={dialog.parentId} folder={dialog.folder} onClose={close} />
      )}
      {dialog?.kind === "host" && (
        <HostDialog
          hostId={dialog.hostId}
          cloneId={dialog.cloneId}
          defaults={{ groupId, nodeId: dialog.nodeId }}
          onClose={close}
        />
      )}
      {dialog?.kind === "move" && (
        <MoveToGroupDialog {...dialog.item} groupId={groupId} onClose={close} />
      )}
      {dialog?.kind === "confirm" && (
        <ConfirmDialog
          title={dialog.title}
          description={dialog.description}
          confirmLabel={dialog.confirmLabel}
          onConfirm={dialog.run}
          onClose={close}
        />
      )}
    </div>
  );
}

function TreeLevel({
  nodes,
  hosts,
  parentId,
  visible,
  canDropOn,
  open,
}: {
  nodes: TreeNode[];
  hosts: TreeHost[];
  parentId: number | null;
  /** What the filter leaves; null = no filter. */
  visible: Set<string> | null;
  canDropOn: (targetNodeId: number | null) => (source: DragData) => boolean;
  open: Open;
}) {
  return (
    <div className="flex flex-col">
      {nodes.map(
        (node, i) =>
          (!visible || visible.has(`n${node.id}`)) && (
            <FolderRow
              key={`n${node.id}`}
              node={node}
              parentId={parentId}
              nextSiblingId={nodes[i + 1]?.id ?? null}
              visible={visible}
              canDropOn={canDropOn}
              open={open}
            />
          ),
      )}
      {hosts.map(
        (host, i) =>
          (!visible || visible.has(`h${host.id}`)) && (
            <HostRow
              key={`h${host.id}`}
              host={host}
              parentId={parentId}
              nextSiblingId={hosts[i + 1]?.id ?? null}
              canDrop={canDropOn(null)}
              open={open}
            />
          ),
      )}
    </div>
  );
}

function countBelow(node: TreeNode): { hosts: number; folders: number } {
  return node.children.reduce(
    (n, c) => {
      const sub = countBelow(c);
      return { hosts: n.hosts + sub.hosts, folders: n.folders + sub.folders + 1 };
    },
    { hosts: node.hosts.length, folders: 0 },
  );
}

function FolderRow({
  node,
  parentId,
  nextSiblingId,
  visible,
  canDropOn,
  open,
}: {
  node: TreeNode;
  parentId: number | null;
  nextSiblingId: number | null;
  visible: Set<string> | null;
  canDropOn: (targetNodeId: number | null) => (source: DragData) => boolean;
  open: Open;
}) {
  const collapsed = useWorkspace((s) => s.collapsedFolders.includes(node.id));
  // A filter shows what it found: every folder left is open, and what was collapsed stays so.
  const expanded = !!visible || !collapsed;
  const setFolderOpen = useWorkspace((s) => s.setFolderOpen);
  const { ref, zone, dragging } = useTreeRow({
    kind: "node",
    id: node.id,
    parentId,
    nextSiblingId,
    expanded,
    canDrop: canDropOn(node.id),
  });
  const below = countBelow(node);

  return (
    <Collapsible open={expanded} onOpenChange={(o) => !visible && setFolderOpen(node.id, o)}>
      <div
        ref={ref}
        className={cn(
          "group/row relative flex h-6 items-center rounded-lg pr-1 hover:bg-sidebar-accent",
          zone === "inside" && "bg-sidebar-accent ring-1 ring-primary",
          dragging && "opacity-40",
        )}
      >
        <DropIndicator zone={zone} />
        <CollapsibleTrigger
          render={
            <Button
              variant="ghost"
              size="sm"
              className="h-6 min-w-0 flex-1 justify-start px-1.5 text-sm font-medium hover:bg-transparent aria-expanded:bg-transparent dark:hover:bg-transparent"
            />
          }
        >
          <ChevronRight className="size-4 transition-transform group-data-panel-open/button:rotate-90" />
          <span className="truncate">{node.name}</span>
        </CollapsibleTrigger>
        <RowMenu label={node.name}>
          <DropdownMenuItem
            onClick={() => open({ kind: "folder", folder: { id: node.id, name: node.name } })}
          >
            <Pencil /> Rename
          </DropdownMenuItem>
          <MoveToGroupItem item={{ type: "node", id: node.id, name: node.name }} open={open} />
          <DropdownMenuItem
            variant="destructive"
            onClick={() =>
              open({
                kind: "confirm",
                confirmLabel: "Delete",
                title: `Delete folder ${node.name}?`,
                description:
                  below.hosts + below.folders > 0
                    ? `This permanently deletes ${below.hosts} host(s) and ${below.folders} ` +
                      "subfolder(s) inside it."
                    : "The folder is empty.",
                run: () => inventoryApi.remove("nodes", node.id),
              })
            }
          >
            <Trash2 /> Delete folder
          </DropdownMenuItem>
        </RowMenu>
        <RowAction label="Add folder" onClick={() => open({ kind: "folder", parentId: node.id })}>
          <FolderPlus />
        </RowAction>
        <RowAction label="Add host" onClick={() => open({ kind: "host", nodeId: node.id })}>
          <HostPlusIcon />
        </RowAction>
      </div>
      <CollapsibleContent className={INDENT}>
        <TreeLevel
          nodes={node.children}
          hosts={node.hosts}
          parentId={node.id}
          visible={visible}
          canDropOn={canDropOn}
          open={open}
        />
      </CollapsibleContent>
    </Collapsible>
  );
}

/**
 * A row's buttons take no room until the row is hovered or focused: the name has the whole row.
 * On a touch screen, which has no hover, a host's console button is always shown.
 * They stay while the row's "⋯" menu is open: the menu hangs under its button, and buttons
 * hiding when the pointer goes to the menu would move it.
 */
const ROW_ACTION =
  "size-6 hidden group-focus-within/row:inline-flex group-hover/row:inline-flex group-has-[[data-popup-open]]/row:inline-flex group-has-[[data-keep]]/row:inline-flex";

/** Quick action shown on row hover, next to the "⋯" menu. */
function RowAction({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      size="icon-sm"
      variant="ghost"
      aria-label={label}
      title={label}
      className={ROW_ACTION}
      onClick={onClick}
    >
      {children}
    </Button>
  );
}

function RowMenu({ label, children }: { label: string; children: React.ReactNode }) {
  // `data-popup-open` goes at the start of the closing animation, and the buttons would hide while
  // the menu is still fading out: with its anchor gone it flashes in the top-left corner of the
  // page. `keep` lasts until the animation is over.
  const [keep, setKeep] = useState(false);
  return (
    <DropdownMenu
      onOpenChange={(o) => o && setKeep(true)}
      onOpenChangeComplete={(o) => !o && setKeep(false)}
    >
      <DropdownMenuTrigger
        render={
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={`Actions for ${label}`}
            data-keep={keep ? "" : undefined}
            className={cn(ROW_ACTION, "data-[popup-open]:inline-flex")}
          />
        }
      >
        <MoreHorizontal />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-48">
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** "Move to group" of a row's menu; not there while there is only one group. */
function MoveToGroupItem({
  item,
  open,
}: {
  item: { type: Kind; id: number; name: string };
  open: Open;
}) {
  const groups = useGroups().data ?? [];
  if (groups.length < 2) return null;
  return (
    <DropdownMenuItem onClick={() => open({ kind: "move", item })}>
      <FolderInput /> Move to group
    </DropdownMenuItem>
  );
}

function HostRow({
  host,
  parentId,
  nextSiblingId,
  canDrop,
  open,
}: {
  host: TreeHost;
  parentId: number | null;
  nextSiblingId: number | null;
  canDrop: (source: DragData) => boolean;
  open: Open;
}) {
  const { openHostTab } = useSessionTabs();
  const [error, setError] = useState(false);
  // Whether its SSH port answers (`useHostStatus`, one request for the whole group).
  const seen = useHostStatus(useWorkspace((s) => s.groupId)).data?.[host.id];
  const online = seen?.online;
  const state =
    online === true
      ? " · online"
      : online === false
        ? ` · offline, ${seen?.last_seen ? `last seen ${formatAgo(Date.parse(seen.last_seen) / 1000)}` : "never seen"}`
        : "";
  const { ref, zone, dragging } = useTreeRow({
    kind: "host",
    id: host.id,
    parentId,
    nextSiblingId,
    expanded: false,
    canDrop,
  });
  const connect = () => {
    setError(false);
    openHostTab(host.id).catch(() => setError(true));
  };

  return (
    <div
      ref={ref}
      className={cn(
        "group/row relative flex h-6 cursor-pointer items-center gap-1 rounded-lg pr-1 text-sm hover:bg-sidebar-accent",
        "pl-1.5",
        dragging && "opacity-40",
      )}
      title={
        error
          ? "Could not open a session"
          : `${host.hostname}:${host.port}${state}`
      }
      onDoubleClick={connect}
    >
      <DropIndicator zone={zone} />
      {/* The status bar: green = online, grey = offline, faint = not known.
          `ml-1` puts it exactly under the first letter of the folder above: that name starts
          26px into its row (6 padding, 16 arrow, 4 gap), this row is indented by 16 and padded
          by 6. */}
      <span
        aria-hidden
        className={cn(
          "ml-1 h-3.75 w-0.75 shrink-0 rounded-full bg-border",
          online === true && "bg-green-600",
          online === false && "bg-muted-foreground/40",
          error && "bg-destructive",
        )}
      />
      <span
        className={cn(
          "min-w-0 truncate",
          online === false && "text-muted-foreground",
          error && "text-destructive",
        )}
      >
        {host.name}
      </span>
      {/* Its web interfaces, right after the name: always shown, each opens in a new browser tab. */}
      <span className="flex">
      {host.web.map((link, i) => (
        <Button
          key={i}
          size="icon-sm"
          variant="ghost"
          className="size-5 text-muted-foreground"
          nativeButton={false}
          render={<a href={link.url} target="_blank" rel="noopener noreferrer" draggable={false} />}
          aria-label={`Open ${link.url}`}
          title={link.url}
          onDoubleClick={(e) => e.stopPropagation()}
        >
          <WebIcon name={link.icon} />
        </Button>
      ))}
      </span>
      <span className="flex-1" />
      <RowMenu label={host.name}>
        <DropdownMenuItem onClick={connect}>
          <Terminal /> Open console
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => open({ kind: "host", hostId: host.id })}>
          <Pencil /> Edit host
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => open({ kind: "host", cloneId: host.id })}>
          <Copy /> Clone host
        </DropdownMenuItem>
        <MoveToGroupItem item={{ type: "host", id: host.id, name: host.name }} open={open} />
        <DropdownMenuItem
          onClick={() =>
            open({
              kind: "confirm",
              confirmLabel: "Reset key",
              title: `Reset host key of ${host.name}?`,
              description:
                "Use this after the server was reinstalled. The key presented on the next " +
                "connection will be trusted and pinned again.",
              run: () => inventoryApi.resetHostKey(host.id),
            })
          }
        >
          <KeyRound /> Reset host key
        </DropdownMenuItem>
        <DropdownMenuItem
          variant="destructive"
          onClick={() =>
            open({
              kind: "confirm",
              confirmLabel: "Delete",
              title: `Delete ${host.name}?`,
              description: `${host.hostname}:${host.port} will be removed from the inventory.`,
              run: () => inventoryApi.remove("hosts", host.id),
            })
          }
        >
          <Trash2 /> Delete host
        </DropdownMenuItem>
      </RowMenu>
      <Button
        size="icon-sm"
        variant="ghost"
        className={cn(ROW_ACTION, "pointer-coarse:inline-flex")}
        aria-label={`Open console on ${host.name}`}
        title="Open console"
        onClick={connect}
      >
        <Terminal />
      </Button>
    </div>
  );
}
