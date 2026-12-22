"use client";

import { FileTree, useFileTree } from "@pierre/trees/react";
import { useQueryClient } from "@tanstack/react-query";

import { FILE_DRAG } from "@/lib/panes";
import { type CSSProperties, type Ref, useEffect, useImperativeHandle, useRef, useState } from "react";

import {
  type SftpEntry,
  type SftpListing,
  directoryQuery,
  formatSize,
  sftpError,
  sftpPost,
} from "@/lib/sftp";
import { TREE_CSS } from "@/lib/tree-css";

export type SftpStatus = { text: string; error?: boolean };

const bare = (path: string) => path.replace(/\/$/, ""); // a folder's path without its `/`
const dirOf = (path: string) => bare(path).split("/").slice(0, -1).join("/");
const nameOf = (path: string) => bare(path).split("/").at(-1) ?? "";
const join = (dir: string, name: string) => (dir ? `${dir}/${name}` : name);

/** `padding-inline` is the library's 16px around the rows: too wide for a narrow side panel. */
const STYLE = {
  height: "100%",
  "--trees-padding-inline-override": "4px",
  "--trees-bg-override": "var(--background)", // the app's background, not the library's own
} as CSSProperties;

/** The tree's paths (folders end with `/`) of every folder listed so far, plus rows we added ourselves. */
function treePaths(listings: Map<string, SftpEntry[]>, extra: Set<string>): Set<string> {
  const out = new Set(extra);
  const walk = (dir: string) => {
    for (const e of listings.get(dir) ?? []) {
      const rel = join(dir, e.name);
      if (e.type === "dir") {
        out.add(`${rel}/`);
        walk(rel);
      } else {
        out.add(rel);
      }
    }
  };
  walk("");
  return out;
}

/** The path of the tree row an event came from (the rows live in the tree's shadow root). */
function rowPath(event: Event): string | null {
  const row = event
    .composedPath()
    .find((n) => n instanceof HTMLElement && n.dataset.itemPath !== undefined);
  return (row as HTMLElement | undefined)?.dataset.itemPath ?? null;
}

/** What the parent can ask of the tree. */
export type SftpTreeHandle = {
  /** A new folder row in `parent` (an absolute path) with its name typed in place. */
  create: (parent: string) => void;
  /** Read the listed folders again (after something changed on the host). */
  reload: () => Promise<void>;
};

/**
 * The folders of a host as a file tree (`@pierre/trees`), shown from the folder `root` was listed
 * for: a folder's content is read when it is opened. Worked like VS Code: F2 renames, Delete asks
 * to delete (`onDelete`), rows are dragged into folders (a rename or a drop is done in the tree
 * first, asked of the host with the move call, and put back when the host refuses), Enter or a
 * double click on a file opens it (`onOpen`). Files from the computer dropped on a row go to
 * `onUpload`. Mount it with a new `key` to show another folder.
 */
export function SftpTree({
  hostId,
  top,
  root,
  onSelect,
  onOpen,
  onDelete,
  onUpload,
  onStatus,
  ref,
}: {
  hostId: number;
  /** What `root` was asked for ("" = the login folder): its cache key. */
  top: string;
  root: SftpListing;
  /** The chosen row, with its absolute path (null = none). */
  onSelect: (entry: SftpEntry | null) => void;
  onOpen: (entry: SftpEntry) => void;
  onDelete: (entry: SftpEntry) => void;
  onUpload: (dir: string, files: File[]) => void;
  onStatus: (status: SftpStatus | null) => void;
  ref?: Ref<SftpTreeHandle>;
}) {
  const qc = useQueryClient();
  const rootPath = root.path;
  const abs = (rel: string) => (!rel ? rootPath : rootPath === "/" ? `/${rel}` : `${rootPath}/${rel}`);
  const relOf = (path: string) => {
    if (path === rootPath) return "";
    const prefix = rootPath === "/" ? "/" : `${rootPath}/`;
    return path.startsWith(prefix) ? path.slice(prefix.length) : null;
  };

  const listings = useRef(new Map<string, SftpEntry[]>([["", root.entries]])); // folder (relative) → its entries
  const extra = useRef(new Set<string>()); // rows the tree has that no listing shows yet
  const [initial] = useState(() => treePaths(new Map([["", root.entries]]), new Set()));
  const known = useRef(new Set(initial)); // what the tree has, as it was last told
  const loading = useRef(new Set<string>());
  const pending = useRef<string | null>(null); // the new folder row whose name is being typed
  const making = useRef(new Set<string>()); // named rows the host has not made yet: not selectable
  const moving = useRef(new Set<string>()); // where a move in flight goes: the row there is not a click either
  const applying = useRef(false); // our own move() calls must not come back as clicks
  const handlers = useRef({ onSelect, onOpen, onDelete, onUpload, onStatus });
  useEffect(() => {
    handlers.current = { onSelect, onOpen, onDelete, onUpload, onStatus };
  });

  const entryOf = (rel: string): SftpEntry | null => {
    const e = listings.current.get(dirOf(rel))?.find((x) => x.name === nameOf(rel));
    return e ? { ...e, name: nameOf(rel), path: abs(rel) } : null;
  };
  const failed = (e: unknown) => handlers.current.onStatus({ text: sftpError(e), error: true });

  const report = () => {
    const chosen = model.getSelectedPaths().at(-1);
    handlers.current.onSelect(chosen ? entryOf(bare(chosen)) : null);
  };

  /** Bring the tree to what the listings say, touching only what differs (open folders stay open). */
  const sync = () => {
    const next = treePaths(listings.current, extra.current);
    const prev = known.current;
    const gone = [...prev].filter((p) => !next.has(p));
    // A removed folder takes what was inside with it: removing those again would fail.
    const top = gone.filter((p) => !gone.some((d) => d !== p && d.endsWith("/") && p.startsWith(d)));
    const ops = [
      ...top.map((p) => ({ type: "remove" as const, path: p, recursive: true })),
      ...[...next].filter((p) => !prev.has(p)).map((p) => ({ type: "add" as const, path: p })),
    ];
    known.current = next;
    try {
      if (ops.length) model.batch(ops);
    } catch {
      model.resetPaths([...next]); // the tree and the listings disagree in a way a patch cannot fix
    }
    report();
  };

  /** A folder was opened: read it. */
  const load = async (dir: string) => {
    if (loading.current.has(dir)) return;
    loading.current.add(dir);
    try {
      listings.current.set(dir, (await qc.fetchQuery(directoryQuery(hostId, abs(dir)))).entries);
    } catch (e) {
      listings.current.set(dir, []); // not asked again until a reload
      failed(e);
    } finally {
      loading.current.delete(dir);
    }
    sync();
  };

  /** Read the given listed folders again (default: all of them). */
  const reload = async (only?: string[]) => {
    const dirs = (only ?? [...listings.current.keys()]).filter((d) => listings.current.has(d));
    await Promise.all(
      dirs.map(async (d) => {
        try {
          const query = directoryQuery(hostId, d === "" ? top : abs(d));
          listings.current.set(d, (await qc.fetchQuery({ ...query, staleTime: 0 })).entries);
        } catch (e) {
          if (d === "") failed(e);
          else listings.current.delete(d); // the folder is gone: its parent's listing drops the row
        }
      }),
    );
    sync();
  };

  /** Rows at and under `from` are now at `to` (a folder ends with `/`), in the listings and in `known`. */
  const shift = (from: string, to: string) => {
    const under = (p: string) => p === from || (from.endsWith("/") && p.startsWith(from));
    for (const p of [...known.current].filter(under)) {
      known.current.delete(p);
      known.current.add(to + p.slice(from.length));
    }
    const [f, t] = [bare(from), bare(to)];
    const map = listings.current;
    const entry = map.get(dirOf(f))?.find((e) => e.name === nameOf(f));
    if (entry) {
      map.set(dirOf(f), map.get(dirOf(f))!.filter((e) => e !== entry));
      const target = map.get(dirOf(t));
      if (target) map.set(dirOf(t), [...target, { ...entry, name: nameOf(t) }]);
    }
    for (const key of [...map.keys()]) {
      if (key === f || key.startsWith(`${f}/`)) {
        const entries = map.get(key)!;
        map.delete(key);
        map.set(t + key.slice(f.length), entries);
      }
    }
    sync();
  };

  const commitMove = (from: string, to: string) => {
    shift(from, to);
    moving.current.add(to);
    const [f, t] = [bare(from), bare(to)];
    sftpPost(hostId, "move", { path: abs(f), to: abs(t) })
      .then(
        () => true,
        (e) => {
          failed(e);
          return false;
        },
      )
      .then((ok) => {
        moving.current.delete(to);
        if (ok) {
          handlers.current.onStatus({ text: `Moved to ${abs(t)}` });
          void reload([dirOf(f), dirOf(t)]);
          return;
        }
        queueMicrotask(() => {
          shift(to, from);
          applying.current = true;
          try {
            model.move(to, from);
          } catch {
            model.resetPaths([...known.current]);
          } finally {
            applying.current = false;
          }
        });
      });
  };

  const { model } = useFileTree({
    unsafeCSS: TREE_CSS,
    paths: [...initial],
    initialExpansion: "closed",
    flattenEmptyDirectories: false, // a folder with one folder in it keeps its own row
    density: "compact",
    icons: { set: "complete", colored: true },
    renderRowDecoration: ({ item }) => {
      const entry = item.kind === "file" ? entryOf(item.path) : null;
      return entry ? { text: formatSize(entry.size) } : null;
    },
    renaming: {
      onError: (message) => handlers.current.onStatus({ text: message, error: true }),
      onRename: ({ sourcePath, destinationPath, isFolder }) => {
        const slash = isFolder ? "/" : "";
        if (pending.current === null || bare(sourcePath) !== bare(pending.current)) {
          // F2 on an existing row.
          const from = bare(sourcePath) + slash;
          const to = bare(destinationPath) + slash;
          if (from !== to) commitMove(from, to);
          return;
        }
        // The new folder got its name.
        pending.current = null;
        const path = `${bare(destinationPath)}/`;
        const undo = () =>
          queueMicrotask(() => {
            extra.current.delete(path);
            known.current.delete(path);
            try {
              model.remove(path, { recursive: true });
            } catch {
              // already gone
            }
          });
        if (dirOf(path) !== dirOf(sourcePath)) {
          undo();
          handlers.current.onStatus({ text: "Type a name, not a path.", error: true });
          return;
        }
        extra.current.add(path);
        known.current.add(path);
        making.current.add(path);
        sftpPost(hostId, "mkdir", { path: abs(bare(path)) })
          .then(
            () => handlers.current.onStatus({ text: `Created ${abs(bare(path))}` }),
            (e) => {
              failed(e);
              undo();
            },
          )
          .then(async () => {
            making.current.delete(path);
            if (known.current.has(path)) {
              await reload([dirOf(path)]);
              extra.current.delete(path); // the listing shows it now
              model.getItem(path)?.focus(); // the rename put the focus nowhere: keys work again
            }
          });
      },
    },
    dragAndDrop: {
      onDropComplete: ({ draggedPaths, target }) => {
        const into = target.directoryPath ? `${bare(target.directoryPath)}/` : "";
        for (const from of draggedPaths) {
          const to = into + nameOf(from) + (from.endsWith("/") ? "/" : "");
          if (to !== from) commitMove(from, to);
        }
      },
      onDropError: (message) => handlers.current.onStatus({ text: message, error: true }),
    },
    onSelectionChange: (chosen) => {
      if (applying.current) return;
      const path = chosen.at(-1);
      if (path) {
        if (bare(path) === bare(pending.current ?? "\0") || making.current.has(path)) return;
        // The row follows a rename or a drop on its own: that is not the operator choosing a file.
        if ([...moving.current].some((m) => path === m || (m.endsWith("/") && path.startsWith(m)))) return;
      }
      handlers.current.onSelect(path ? entryOf(bare(path)) : null);
    },
  });

  // A folder was opened (the model tells of every change, so look at the ones not read yet).
  useEffect(
    () =>
      model.subscribe(() => {
        for (const p of known.current) {
          const dir = bare(p);
          if (!p.endsWith("/") || listings.current.has(dir) || loading.current.has(dir)) continue;
          const item = model.getItem(p);
          if (item && "isExpanded" in item && item.isExpanded()) void load(dir);
        }
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `load` only reads refs and this instance's props
    [model],
  );

  useImperativeHandle(ref, () => ({
    reload: () => reload(),
    create: (parentPath) => {
      handlers.current.onStatus(null);
      if (pending.current && model.getItem(pending.current)) {
        model.startRenaming(pending.current, { removeIfCanceled: true });
        return;
      }
      const parent = relOf(parentPath) ?? "";
      const prefix = parent ? `${parent}/` : "";
      let path = "";
      for (let n = 1; ; n++) {
        path = `${prefix}new-folder${n > 1 ? `-${n}` : ""}/`;
        if (!known.current.has(path)) break;
      }
      const folder = parent ? model.getItem(`${parent}/`) : null;
      if (folder && "expand" in folder) folder.expand();
      pending.current = path;
      model.add(path);
      if (!model.startRenaming(path, { removeIfCanceled: true })) {
        pending.current = null;
        model.remove(path, { recursive: true });
      }
    },
  }));

  return (
    <div
      className="h-full"
      onDragStart={(e) => {
        // The tree started dragging a row (it puts the path in as text): a file may also be
        // dropped on a tab, where it opens as a pane.
        const path = e.dataTransfer.getData("text/plain");
        if (path && !path.endsWith("/")) {
          e.dataTransfer.setData(FILE_DRAG, JSON.stringify({ hostId, path: abs(path) }));
        }
      }}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes("Files") || rowPath(e.nativeEvent) === null) return;
        e.preventDefault(); // a row takes the files; between rows the panel puts them in the chosen folder
        e.stopPropagation();
      }}
      onDrop={(e) => {
        const path = rowPath(e.nativeEvent);
        if (path === null || !e.dataTransfer.files.length) return;
        e.preventDefault();
        e.stopPropagation();
        handlers.current.onUpload(abs(path.endsWith("/") ? bare(path) : dirOf(path)), [...e.dataTransfer.files]);
      }}
    >
      <FileTree
        model={model}
        style={STYLE}
        onDoubleClick={(e) => {
          const path = rowPath(e.nativeEvent);
          const entry = path && !path.endsWith("/") ? entryOf(path) : null;
          if (entry?.type === "file") handlers.current.onOpen(entry);
        }}
        onKeyDown={(e) => {
          if (e.key !== "Delete" && e.key !== "Enter") return;
          if (pending.current) return;
          // Typing a name in a rename field is not for us.
          if ((e.nativeEvent.composedPath()[0] as HTMLElement | undefined)?.tagName === "INPUT") return;
          const path = model.getFocusedPath();
          const entry = path ? entryOf(bare(path)) : null;
          if (!entry) return;
          if (e.key === "Delete") {
            e.preventDefault();
            handlers.current.onDelete(entry);
          } else if (entry.type === "file") {
            e.preventDefault();
            handlers.current.onOpen(entry);
          }
        }}
      />
    </div>
  );
}
