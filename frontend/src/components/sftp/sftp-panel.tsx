"use client";

import {
  Copy,
  Download,
  FolderInput,
  FolderPlus,
  FolderTree,
  Loader2,
  PanelLeft,
  PanelRight,
  RefreshCw,
  Columns2,
  Save,
  SquareArrowOutUpRight,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { type CSSProperties, type Ref, useEffect, useImperativeHandle, useRef, useState } from "react";

import { MarkdownToggle, isMarkdown } from "@/components/settings/markdown-toggle";
import { FileEditorBody, fileName, useFileEditor } from "@/components/sftp/file-editor";
import { SftpTree, type SftpStatus, type SftpTreeHandle } from "@/components/sftp/sftp-tree";
import { DeleteDialog, PathDialog } from "@/components/sftp/sftp-dialogs";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  OPEN_LIMIT,
  type SftpAction,
  type SftpEntry,
  dirname,
  formatSize,
  downloadUrl,
  existingNames,
  sftpError,
  sftpPost,
  transferFiles,
  uploadFiles,
  useDirectory,
} from "@/lib/sftp";
import { askConfirm } from "@/lib/confirm";
import { useSessionTabs } from "@/lib/sessions";
import { useWorkspace } from "@/lib/workspace-store";
import { PanelHeader } from "@/components/workspace/panel-header";
import { resizeHandle } from "@/lib/resize-handle";
import { cn } from "cn";

/** The tree next to the editor: its width until dragged, and how narrow each of the two may get. */
const TREE = { default: 256, min: 140, editorMin: 200 };
/** With two panels a click on a file opens the editor by itself in a panel at least this wide (px). */
const AUTO_EDITOR_MIN = 560;

/** Files that already exist where they should go: asked once, then `retry` replaces them. */
type Pending = { dir: string; exists: string[]; verb: string; retry: () => void };
/** `progress` is a fraction (shown as a percentage); `busy` a wait of unknown length. */
type Status = SftpStatus & { progress?: number; busy?: boolean };
type HostChoice = { id: number; name: string };
/** What the other panel lets this one do: where a copy should land, and a refresh afterwards. */
export type PanelHandle = { targetDir: () => string; refresh: () => Promise<void> };
type Peer = { hostId: number; name: string; handle: () => PanelHandle | null };
/** Every tree starts at the root of the host; the login folder is one of its folders. */
const ROOT = "/";
type Dialog = "copy" | "delete";

/**
 * A file browser pane of a tab, next to its terminals and the agent: lazy directory tree over
 * SFTP, and next to it the editor with the file that was clicked. Click selects a row; the
 * action bar works on the selection. Files are reachable on the hosts of the session and of its
 * open terminals.
 */
export function SftpPanel({
  hostIds,
  hostNames,
  openedOn,
  onClose,
  dragHandle,
}: {
  hostIds: number[];
  hostNames: string[];
  /** The host this pane was opened for: shown until another one is picked. */
  openedOn: number;
  onClose: () => void;
  /** For the header: dragged, it moves the panel among the tab's panes. */
  dragHandle?: React.Ref<HTMLDivElement>;
}) {
  // Two panels hold a host each. Panels are alike: closing either keeps the other.
  const [picked, setPicked] = useState<number | null>(null);
  const [pair, setPair] = useState<number[]>([]);
  const usable = (id: number | null) => (id !== null && hostIds.includes(id) ? id : null);
  const dual = pair.length === 2 && pair.every((id) => hostIds.includes(id));
  const hostId = usable(picked) ?? usable(openedOn) ?? hostIds[0] ?? null;
  const panels = dual ? pair : hostId === null ? [] : [hostId];
  const handles = useRef(new Map<number, PanelHandle | null>());
  // The share of the width the left panel takes, set by the border between the two.
  const [share, setShare] = useState(0.5);
  const [dragging, setDragging] = useState(false);
  const row = useRef<HTMLDivElement>(null);
  const clampShare = (x: number) => Math.min(0.85, Math.max(0.15, x));
  const hosts: HostChoice[] = hostIds.map((id, i) => ({ id, name: hostNames[i] ?? `host #${id}` }));
  const named = (id: number) => hosts.find((h) => h.id === id)?.name ?? `host #${id}`;
  const addable = hosts.filter((h) => !panels.includes(h.id));

  return (
    <div className="flex h-full flex-col">
      <FilesHeader
        onClose={onClose}
        dragHandle={dragHandle}
        add={
          hostId !== null && !dual && addable.length > 0
            ? { hosts: addable, onPick: (id) => setPair([hostId, id]) }
            : undefined
        }
      />
      {panels.length === 0 ? (
        <p className="p-4 text-center text-sm text-muted-foreground">No hosts in this session.</p>
      ) : (
        <div ref={row} className={cn("relative flex min-h-0 flex-1", dragging && "select-none")}>
          {panels.map((id, i) => {
            const other = dual ? panels[1 - i] : null;
            return (
              // Another host is another tree: start it from scratch.
              <HostFiles
                key={id}
                ref={(h) => {
                  handles.current.set(id, h);
                }}
                hostId={id}
                hosts={hosts.filter((h) => h.id !== other)}
                onPick={(to) => {
                  if (dual) setPair((p) => p.map((x) => (x === id ? to : x)));
                  else setPicked(to);
                }}
                onClosePanel={
                  dual
                    ? () => {
                        setPicked(panels[1 - i]);
                        setPair([]);
                      }
                    : undefined
                }
                peer={
                  other === null
                    ? null
                    : { hostId: other, name: named(other), handle: () => handles.current.get(other) ?? null }
                }
                className={i > 0 ? "border-l" : undefined}
                style={dual ? { flexGrow: i === 0 ? share : 1 - share } : undefined}
              />
            );
          })}
          {dual && (
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize the panels"
              aria-valuenow={Math.round(share * 100)}
              tabIndex={0}
              className={cn("absolute inset-y-0 z-10 -ml-1", resizeHandle("vertical", dragging))}
              style={{ left: `${share * 100}%` }}
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                setDragging(true);
              }}
              onPointerMove={(e) => {
                const box = row.current?.getBoundingClientRect();
                if (dragging && box) setShare(clampShare((e.clientX - box.left) / box.width));
              }}
              onPointerUp={() => setDragging(false)}
              onPointerCancel={() => setDragging(false)}
              onKeyDown={(e) => {
                if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
                e.preventDefault();
                setShare((x) => clampShare(x + (e.key === "ArrowRight" ? 0.03 : -0.03)));
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}

/**
 * The one header row of the pane, all of it the drag handle like the terminals' and the chat's:
 * the "SFTP" label, a button that opens a second panel on another host, and close.
 */
function FilesHeader({
  onClose,
  dragHandle,
  add,
}: {
  onClose: () => void;
  dragHandle?: React.Ref<HTMLDivElement>;
  add?: { hosts: HostChoice[]; onPick: (hostId: number) => void };
}) {
  return (
    <PanelHeader ref={dragHandle} title="Drag to move SFTP" className="cursor-grab">
      <FolderTree className="shrink-0" />
      <span className="flex-1">SFTP</span>
      {add && (
        <DropdownMenu>
          <DropdownMenuTrigger
            render={
              <Button
                size="xs"
                variant="outline"
                title="SFTP of another host, in a second panel"
              />
            }
          >
            <Columns2 /> Second panel
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-40">
            <DropdownMenuGroup>
              <DropdownMenuLabel className="text-xs text-muted-foreground">Second panel</DropdownMenuLabel>
              {add.hosts.map((h) => (
                <DropdownMenuItem key={h.id} onClick={() => add.onPick(h.id)}>
                  {h.name}
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <Button size="icon-sm" variant="ghost" aria-label="Close SFTP" title="Close SFTP" onClick={onClose}>
        <X />
      </Button>
    </PanelHeader>
  );
}

function HostFiles({
  hostId,
  hosts,
  onPick,
  onClosePanel,
  peer,
  className,
  style,
  ref,
}: {
  hostId: number;
  /** The hosts this panel may show (the other panel's host is not among them). */
  hosts: HostChoice[];
  onPick: (hostId: number) => void;
  /** Closes this panel (the second one only). */
  onClosePanel?: () => void;
  /** The other panel, when there are two. */
  peer: Peer | null;
  className?: string;
  style?: CSSProperties;
  ref?: Ref<PanelHandle>;
}) {
  const root = useDirectory(hostId, ROOT);
  const rootPath = root.data?.path ?? "";
  const [selected, setSelected] = useState<SftpEntry | null>(null);
  // Where uploads and new folders go: the selected folder, the folder of the selected file, or the top.
  const targetDir = selected
    ? selected.type === "dir"
      ? selected.path
      : dirname(selected.path)
    : rootPath;
  const { openFileTab } = useSessionTabs();
  const openFile = (host: number, path: string) => void openFileTab(host, path);
  const input = useRef<HTMLInputElement>(null);
  const inputDir = useRef("");
  const treeRef = useRef<SftpTreeHandle>(null);
  // The file in the editor next to the tree, and whether that editor is shown (the button
  // after Refresh): hidden, it keeps its file and unsaved text.
  const [editing, setEditing] = useState<string | null>(null);
  // A panel that comes up as the second one starts with the editor closed: a click on a file opens
  // it only in a panel wide enough for it (`roomy`) and only until the operator has hidden it.
  const dual = peer !== null;
  const [editorOn, setEditorOn] = useState(!dual);
  const [hiddenByUser, setHiddenByUser] = useState(false);
  const [wasDual, setWasDual] = useState(dual);
  if (dual !== wasDual) {
    // Splitting keeps what the panel shows (a panel that was open before stays as it was); going
    // back to one panel shows the editor again.
    setWasDual(dual);
    setHiddenByUser(false);
    if (!dual) setEditorOn(true);
  }
  const rootRef = useRef<HTMLDivElement>(null);
  const [roomy, setRoomy] = useState(false);
  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setRoomy(el.clientWidth >= AUTO_EDITOR_MIN));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const editDirty = useRef(false);
  /** A file over the limit is not read into an editor or a tab: the status says so. */
  const openable = (entry: SftpEntry) => {
    if (entry.size <= OPEN_LIMIT) return true;
    setStatus({
      text: `${entry.name} is ${formatSize(entry.size)}: over the ${formatSize(OPEN_LIMIT)} limit for opening. Download it instead.`,
      error: true,
    });
    return false;
  };
  const open = (entry: SftpEntry) => {
    if (openable(entry)) openFile(hostId, entry.path);
  };
  const edit = async (path: string) => {
    if (path === editing) return;
    if (
      editDirty.current &&
      !(await askConfirm({
        title: `Discard unsaved changes to ${fileName(editing ?? "")}?`,
        description: "What was typed in this file and not saved is lost.",
        confirmLabel: "Discard",
      }))
    ) {
      return;
    }
    editDirty.current = false;
    setEditing(path);
  };
  /** A click on a file shows it in the editor. */
  const select = (entry: SftpEntry | null) => {
    setSelected(entry);
    if (entry?.type !== "file") return;
    if (editorOn) {
      if (openable(entry)) edit(entry.path);
    } else if (dual && roomy && !hiddenByUser && openable(entry)) {
      setEditorOn(true);
      edit(entry.path);
    }
  };
  // The tree can be hidden too (the first button of the action bar); never both at once.
  const [treeOn, setTreeOn] = useState(true);
  const editorShown = editorOn && editing !== null;
  const split = treeOn && editorShown;
  const treeWidth = useWorkspace((s) => s.sftpTreeWidth);
  const setTreeWidth = useWorkspace((s) => s.setSftpTreeWidth);
  const [drag, setDrag] = useState<number | null>(null); // width while the handle is held
  const dragStart = useRef({ x: 0, width: 0 });
  const width = drag ?? treeWidth ?? TREE.default;
  /** `handle` is the separator: its parent is the tree column, the parent of that the whole row. */
  const clamp = (px: number, handle: HTMLElement) => {
    const room = handle.parentElement?.parentElement?.clientWidth ?? Infinity;
    return Math.round(Math.max(TREE.min, Math.min(px, room - TREE.editorMin)));
  };
  const [status, setStatus] = useState<Status | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [dropping, setDropping] = useState(false);

  const refresh = async () => {
    if (treeRef.current) await treeRef.current.reload();
    else await root.refetch();
  };

  /** One file operation; a failure rejects so the dialog can show it. */
  const act = async (action: SftpAction, body: Record<string, string>, done: string) => {
    await sftpPost(hostId, action, body);
    setStatus({ text: done });
    await refresh();
  };

  const upload = async (to: string, files: File[], overwrite = false) => {
    if (!files.length || !to) return;
    const label = files.length === 1 ? files[0].name : `${files.length} files`;
    setStatus({ text: `Uploading ${label}…`, progress: 0 });
    try {
      await uploadFiles(hostId, to, files, {
        overwrite,
        onProgress: (progress) => setStatus({ text: `Uploading ${label}…`, progress }),
      });
      setStatus({ text: `Uploaded ${label} to ${to}` });
      void refresh();
    } catch (err) {
      const exists = existingNames(err);
      if (exists) {
        setStatus(null);
        setPending({ dir: to, exists, verb: "uploaded", retry: () => void upload(to, files, true) });
      } else {
        setStatus({ text: sftpError(err), error: true });
      }
    }
  };

  const pickFiles = (to: string) => {
    inputDir.current = to;
    input.current?.click();
  };

  useImperativeHandle(ref, () => ({ targetDir: () => targetDir, refresh }));

  /** Copy the selected file or folder to the other panel's folder (the other host, through the backend). */
  const sendToPeer = async (entry: SftpEntry, overwrite = false) => {
    const to = peer?.handle()?.targetDir();
    if (!peer || !to) {
      setStatus({ text: "The other panel has no folder yet.", error: true });
      return;
    }
    setStatus({ text: `Copying ${entry.name} to ${peer.name}…`, busy: true });
    try {
      const r = await transferFiles({
        src_host: hostId,
        dst_host: peer.hostId,
        paths: [entry.path],
        dst_dir: to,
        overwrite,
      });
      setStatus(
        r.ok
          ? { text: `Copied ${entry.name} to ${peer.name}:${r.dst_dir}` }
          : { text: `Copied ${r.files} of ${r.planned_files} files: ${r.error}`, error: true },
      );
    } catch (err) {
      const exists = existingNames(err);
      if (exists) {
        setStatus(null);
        setPending({
          dir: `${peer.name}:${to}`,
          exists: exists.map((p) => p.split("/").at(-1) ?? p),
          verb: "copied",
          retry: () => void sendToPeer(entry, true),
        });
      } else {
        setStatus({ text: sftpError(err), error: true });
      }
    }
    void peer.handle()?.refresh();
  };

  const isFile = selected?.type === "file";

  return (
    <div
      className={cn("relative flex min-h-0 min-w-0 flex-1 flex-col", dropping && "bg-accent/40", className)}
      style={style}
      ref={rootRef}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDropping(true);
        }
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropping(false);
      }}
      onDrop={(e) => {
        setDropping(false);
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        void upload(targetDir, [...e.dataTransfer.files]);
      }}
    >
      <div role="toolbar"
        aria-label="File actions"
        className="flex h-8 shrink-0 items-center gap-0.5 overflow-x-auto border-b px-1 *:shrink-0">
        <ToolButton
          label={treeOn ? "Hide the file tree" : "Show the file tree"}
          pressed={treeOn}
          onClick={() => {
            if (treeOn) setEditorOn(true);
            setTreeOn(!treeOn);
          }}
        >
          <PanelLeft />
        </ToolButton>
        <ToolButton
          label={targetDir ? `Upload to ${targetDir}` : "Upload"}
          disabled={!targetDir}
          onClick={() => pickFiles(targetDir)}
        >
          <Upload />
        </ToolButton>
        <ToolButton
          label="Download"
          disabled={!isFile}
          href={isFile ? downloadUrl(hostId, selected.path) : undefined}
        >
          <Download />
        </ToolButton>
        <ToolButton label="New folder" disabled={!targetDir} onClick={() => treeRef.current?.create(targetDir)}>
          <FolderPlus />
        </ToolButton>
        <ToolButton
          label="Open in a tab (view and edit)"
          disabled={!isFile}
          onClick={() => isFile && open(selected)}
        >
          <SquareArrowOutUpRight />
        </ToolButton>
        <ToolButton label="Copy" disabled={!selected} onClick={() => setDialog("copy")}>
          <Copy />
        </ToolButton>
        {peer && (
          <ToolButton
            label={`Copy to ${peer.name}`}
            disabled={!selected}
            onClick={() => selected && void sendToPeer(selected)}
          >
            <FolderInput />
          </ToolButton>
        )}
        <ToolButton label="Delete" disabled={!selected} onClick={() => setDialog("delete")}>
          <Trash2 />
        </ToolButton>
        <ToolButton label="Refresh" className="ml-auto" onClick={refresh}>
          <RefreshCw />
        </ToolButton>
        <ToolButton
          label={editorOn ? "Hide the editor" : "Show the editor"}
          pressed={editorOn}
          onClick={() => {
            if (!editorOn && isFile && openable(selected)) edit(selected.path);
            if (editorOn) setTreeOn(true);
            setHiddenByUser(editorOn);
            setEditorOn(!editorOn);
          }}
        >
          <PanelRight />
        </ToolButton>
        {onClosePanel && (
          <ToolButton label="Close this panel" onClick={onClosePanel}>
            <X />
          </ToolButton>
        )}
      </div>

      <div className={cn("flex min-h-0 flex-1", drag !== null && "select-none")}>
      <div
        className={cn("relative min-h-0", split ? "shrink-0 border-r" : "flex-1", !treeOn && "hidden")}
        // Never wider than the pane leaves for the editor.
        style={split ? { width, maxWidth: `calc(100% - ${TREE.editorMin}px)`, minWidth: TREE.min } : undefined}
      >
        {split && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize the file tree"
            aria-valuenow={width}
            aria-valuemin={TREE.min}
            tabIndex={0}
            className={cn("absolute inset-y-0 -right-1 z-10", resizeHandle("vertical", drag !== null))}
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              // What is on screen: the stored width may be squeezed by a narrow pane.
              const shown = e.currentTarget.parentElement?.getBoundingClientRect().width ?? width;
              dragStart.current = { x: e.clientX, width: shown };
              setDrag(clamp(shown, e.currentTarget));
            }}
            onPointerMove={(e) => {
              if (drag === null) return;
              setDrag(clamp(dragStart.current.width + e.clientX - dragStart.current.x, e.currentTarget));
            }}
            onPointerUp={() => {
              if (drag !== null) setTreeWidth(drag);
              setDrag(null);
            }}
            onPointerCancel={() => setDrag(null)}
            onKeyDown={(e) => {
              if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
              e.preventDefault();
              setTreeWidth(clamp(width + (e.key === "ArrowRight" ? 24 : -24), e.currentTarget));
            }}
          />
        )}
        <div className="flex h-full min-h-0 flex-col">
          <div className="flex h-6 shrink-0 items-center gap-1 px-1">
            {hosts.length > 1 ? (
              <Select
                items={hosts.map((h) => ({ value: h.id, label: h.name }))}
                value={hostId}
                onValueChange={(v) => onPick(v as number)}
              >
                {/* Flat like a row of the tree below it: no border, no fill until hovered. */}
                <SelectTrigger
                  size="sm"
                  aria-label="Host"
                  className="h-6 min-w-0 flex-1 gap-1 rounded-md border-0 bg-transparent px-1.5 text-sm hover:bg-accent focus-visible:ring-1 data-popup-open:bg-accent dark:bg-transparent dark:hover:bg-accent *:[svg]:size-3.5"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent alignItemWithTrigger={false}>
                  {hosts.map((h) => (
                    <SelectItem key={h.id} value={h.id}>
                      {h.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : (
              <span className="min-w-0 flex-1 truncate px-1.5 text-sm">{hosts[0]?.name}</span>
            )}
            {root.isFetching && <Loader2 className="size-3 shrink-0 animate-spin text-muted-foreground" />}
          </div>
          <div className="relative min-h-0 flex-1">
            {root.isPending && <Loader2 className="m-2 size-3.5 animate-spin text-muted-foreground" />}
            {root.isError && (
              <Hint error>
                {sftpError(root.error)}{" "}
                <button type="button" className="underline" onClick={() => root.refetch()}>
                  Retry
                </button>
              </Hint>
            )}
            {root.data && (
              <SftpTree
                // Another folder at the top is another tree: start it from scratch.
                key={root.data.path}
                ref={treeRef}
                hostId={hostId}
                top={ROOT}
                root={root.data}
                onSelect={select}
                onOpen={open}
                onDelete={(entry) => {
                  setSelected(entry);
                  setDialog("delete");
                }}
                onUpload={upload}
                onStatus={setStatus}
              />
            )}
          </div>
        </div>
      </div>
      {!treeOn && !editorShown && (
        <Hint>No file is open. Show the tree and click a file.</Hint>
      )}
      {editing !== null && (
        <InlineEditor
          // Another file is another editor: the draft belongs to the file.
          key={editing}
          hostId={hostId}
          path={editing}
          hidden={!editorOn}
          onOpenTab={() => openFile(hostId, editing)}
          onDirtyChange={(dirty) => {
            editDirty.current = dirty;
          }}
        />
      )}
      </div>

      {status && (
        <div
          role={status.error ? "alert" : "status"}
          className={cn(
            "flex shrink-0 items-center gap-1.5 border-t px-2 py-1 text-xs",
            status.error ? "text-destructive" : "text-muted-foreground",
          )}
        >
          {(status.busy || (status.progress !== undefined && status.progress < 1)) && (
            <Loader2 className="size-3 shrink-0 animate-spin" />
          )}
          <span className="min-w-0 flex-1 truncate" title={status.text}>
            {status.text}
            {status.progress !== undefined && ` ${Math.round(status.progress * 100)}%`}
          </span>
          {status.progress === undefined && !status.busy && (
            <Button type="button" size="icon-sm" variant="ghost" aria-label="Dismiss" onClick={() => setStatus(null)}>
              <X />
            </Button>
          )}
        </div>
      )}

      <input
        ref={input}
        type="file"
        multiple
        hidden
        onChange={(e) => {
          const files = [...(e.target.files ?? [])];
          e.target.value = ""; // the same file can be picked again
          void upload(inputDir.current, files);
        }}
      />

      {dialog === "copy" && selected && (
        <PathDialog
          title={`Copy ${selected.name}`}
          description="Full path of the copy. A folder is copied with its content."
          initial={`${selected.path}.copy`}
          confirmLabel="Copy"
          onSubmit={(to) => act("copy", { path: selected.path, to }, `Copied to ${to}`)}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "delete" && selected && (
        <DeleteDialog
          name={selected.name}
          isDir={selected.type === "dir"}
          onConfirm={() => act("delete", { path: selected.path }, `Deleted ${selected.name}`)}
          onClose={() => setDialog(null)}
        />
      )}

      {pending && (
        <AlertDialog open onOpenChange={(open) => !open && setPending(null)}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Overwrite existing files?</AlertDialogTitle>
              <AlertDialogDescription>
                {pending.exists.join(", ")} already {pending.exists.length === 1 ? "exists" : "exist"} in{" "}
                {pending.dir}. Nothing was {pending.verb}.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <Button
                onClick={() => {
                  const { retry } = pending;
                  setPending(null);
                  retry();
                }}
              >
                Overwrite
              </Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}

function Hint({ children, error }: { children: React.ReactNode; error?: boolean }) {
  return (
    <p className={cn("px-2 py-1 text-xs", error ? "text-destructive" : "text-muted-foreground")}>
      {children}
    </p>
  );
}

/**
 * The file clicked in the tree, to the right of it: text is edited in place and saved back over
 * SFTP (the button or Ctrl+S), anything else is shown as in the file tab.
 */
function InlineEditor({
  hostId,
  path,
  hidden,
  onOpenTab,
  onDirtyChange,
}: {
  hostId: number;
  path: string;
  hidden: boolean;
  onOpenTab: () => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const editor = useFileEditor(hostId, path);
  const { text, dirty, saving, mode, setMode, save } = editor;
  useEffect(() => {
    onDirtyChange(dirty);
    return () => onDirtyChange(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the callback only writes a ref
  }, [dirty]);

  return (
    <div className={cn("flex min-h-0 min-w-0 flex-1 flex-col", hidden && "hidden")}>
      <PanelHeader>
        <span className="min-w-0 flex-1 truncate font-mono text-muted-foreground" title={path}>
          {path}
        </span>
        {dirty && <span className="shrink-0 text-muted-foreground">Unsaved changes</span>}
        {text && isMarkdown(path) && (
          <MarkdownToggle mode={mode} onChange={setMode} editable={text.editable} />
        )}
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Open in a tab"
          title="Open in a tab"
          onClick={onOpenTab}
        >
          <SquareArrowOutUpRight />
        </Button>
        {text?.editable && (
          <Button size="xs" disabled={!dirty || saving} onClick={() => save()}>
            {saving ? <Loader2 className="animate-spin" /> : <Save />}
            Save
          </Button>
        )}
      </PanelHeader>
      <FileEditorBody hostId={hostId} path={path} editor={editor} />
    </div>
  );
}

/** Icon button of the action bar; with `href` it is a plain download link. */
function ToolButton({
  label,
  disabled,
  pressed,
  href,
  onClick,
  className,
  children,
}: {
  label: string;
  disabled?: boolean;
  /** A switch: shown as on / off. */
  pressed?: boolean;
  href?: string;
  onClick?: () => void;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <Button
      size="icon-sm"
      variant={pressed ? "secondary" : "ghost"}
      aria-pressed={pressed}
      className={className}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      {...(href ? { nativeButton: false, render: <a href={href} download /> } : {})}
    >
      {children}
    </Button>
  );
}
