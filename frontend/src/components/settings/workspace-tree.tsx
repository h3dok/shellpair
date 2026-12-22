"use client";

import { FileTree, useFileTree } from "@pierre/trees/react";
import { type CSSProperties, type Ref, useEffect, useImperativeHandle, useRef } from "react";

import type { FileNode } from "@/lib/agent-files";
import { TREE_CSS } from "@/lib/tree-css";

export type TreePick = { path: string; dir: boolean };

/** The tree wants folders as `dir/` (that is how an empty one exists) and files as plain paths. */
function toPaths(nodes: FileNode[]): string[] {
  return nodes.flatMap((n) => (n.type === "dir" ? [`${n.path}/`, ...toPaths(n.children)] : [n.path]));
}

const bare = (path: string) => path.replace(/\/$/, ""); // a folder's path without its `/`
const dirOf = (path: string) => bare(path).split("/").slice(0, -1).join("/");
const nameOf = (path: string) => bare(path).split("/").at(-1) ?? "";

const pickOf = (path: string): TreePick => ({ path: bare(path), dir: path.endsWith("/") });

/** The git colours of VS Code (Dark+ / Light+): changed yellow, new green, deleted red. */
const vscodeGit = {
  "--trees-status-modified-override": "light-dark(#895503, #e2c08d)",
  "--trees-status-added-override": "light-dark(#587c0c, #81b88b)",
  "--trees-status-untracked-override": "light-dark(#007100, #73c991)",
  "--trees-status-deleted-override": "light-dark(#ad0707, #c74e39)",
  "--trees-status-renamed-override": "light-dark(#007100, #73c991)",
};

/** `padding-inline` is the library's 16px around the rows: too wide for a narrow side panel. */
const style = (background: string) =>
  ({
    height: "100%",
    "--trees-padding-inline-override": "4px",
    "--trees-bg-override": background,
    ...vscodeGit,
  }) as CSSProperties;

/** What the parent can ask of the tree: a new row with the name being typed in place. */
export type WorkspaceTreeHandle = {
  create: (kind: "file" | "folder", parent: string) => void;
  expandAll: () => void;
  collapseAll: () => void;
};

/**
 * The workspace folder as a file tree (`@pierre/trees`) in the library's own look, worked like
 * VS Code: F2 renames, Delete deletes, rows are dragged into folders. Mount it once the files are
 * loaded; a later change of `nodes` is applied to the tree without collapsing it. `selected` is
 * the row to show as chosen (null = none).
 * - `onSelect` may answer `false` to refuse (unsaved edits): the tree then goes back to `selected`.
 * - `create` adds a row to type the name into (Esc drops it); the name goes to `onCreate`, which
 *   makes the file or folder on the server and answers whether it worked (else the row goes away).
 * - A rename or a drop is already done in the tree when `onMove(from, to)` is called (folders end
 *   with `/`); it answers whether the server did it, and the tree is put back when it did not.
 */
export function WorkspaceTree({
  nodes,
  selected,
  onSelect,
  onDelete,
  onCreate,
  onMove,
  onError,
  background = "var(--background)",
  ref,
}: {
  nodes: FileNode[];
  selected: string | null;
  onSelect: (pick: TreePick | null) => boolean | void;
  onDelete: (pick: TreePick) => void;
  onCreate: (pick: TreePick) => Promise<boolean>;
  onMove: (from: string, to: string) => Promise<boolean>;
  onError: (message: string) => void;
  /** What the tree stands on (it draws in a shadow root and needs to be told). */
  background?: string;
  ref?: Ref<WorkspaceTreeHandle>;
}) {
  const paths = toPaths(nodes);
  // The model reads its options once, so the handlers go through a ref to see current props.
  const handlers = useRef({ onSelect, selected, onCreate, onMove, onError });
  useEffect(() => {
    handlers.current = { onSelect, selected, onCreate, onMove, onError };
  });
  const known = useRef(new Set(paths)); // what the tree has, as it was last told
  // The file list is read after what we do to the tree, so for a moment it is behind it: rows we
  // added or moved to are kept, rows we moved away from are hidden, until the list agrees.
  const made = useRef(new Set<string>());
  const dropped = useRef(new Set<string>());
  const applying = useRef(false); // our own select() / move() calls must not come back as clicks
  const pending = useRef<string | null>(null); // the new row whose name is being typed
  const renameFailed = useRef(false); // the tree refused the typed name (it exists, ...)
  const making = useRef(new Set<string>()); // named rows the server has not made yet: not selectable
  const moving = useRef(new Set<string>()); // where a move in flight goes: the row there is not a click either

  /** Entries at and under `from` are now at `to` (a folder ends with `/`). */
  const shift = (from: string, to: string) => {
    const under = (p: string) => p === from || (from.endsWith("/") && p.startsWith(from));
    for (const p of [...known.current].filter(under)) {
      const q = to + p.slice(from.length);
      known.current.delete(p);
      known.current.add(q);
      made.current.delete(p);
      made.current.add(q);
      dropped.current.add(p);
      dropped.current.delete(q);
    }
  };

  const commitMove = (from: string, to: string) => {
    shift(from, to);
    moving.current.add(to);
    void handlers.current.onMove(from, to).then((ok) => {
      moving.current.delete(to);
      if (ok) return;
      queueMicrotask(() => {
        shift(to, from);
        applying.current = true;
        try {
          model.move(to, from);
        } finally {
          applying.current = false;
        }
      });
    });
  };

  const setAllFolders = (open: boolean) => {
    for (const p of known.current) {
      if (!p.endsWith("/")) continue;
      const item = model.getItem(p);
      if (!item || !("expand" in item)) continue;
      if (open) item.expand();
      else item.collapse();
    }
  };

  const { model } = useFileTree({
    unsafeCSS: TREE_CSS,
    paths,
    initialExpansion: "open",
    flattenEmptyDirectories: false, // a folder with one folder in it keeps its own row
    density: "compact",
    icons: { set: "complete", colored: true },
    renaming: {
      onError: (message) => {
        renameFailed.current = true;
        handlers.current.onError(message);
      },
      onRename: ({ sourcePath, destinationPath, isFolder }) => {
        const slash = isFolder ? "/" : "";
        if (pending.current === null || bare(sourcePath) !== bare(pending.current)) {
          // F2 on an existing row.
          const from = bare(sourcePath) + slash;
          const to = bare(destinationPath) + slash;
          if (from !== to) commitMove(from, to);
          return;
        }
        // The new row got its name.
        named(bare(destinationPath) + slash, sourcePath);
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
      onDropError: (message) => handlers.current.onError(message),
    },
    onSelectionChange: (chosen) => {
      if (applying.current) return;
      const path = chosen.at(-1);
      // A drop selects the row where it landed before `onDropComplete` says it is a move:
      // look again once that has run.
      setTimeout(() => {
        if (path && (bare(path) === bare(pending.current ?? "\0") || making.current.has(path))) return;
        // The row follows a rename or a drop on its own: that is not the operator choosing a file.
        if (path && [...moving.current].some((m) => path === m || (m.endsWith("/") && path.startsWith(m)))) return;
        const { onSelect, selected } = handlers.current;
        const accepted = onSelect(path ? pickOf(path) : null);
        if (accepted === false) syncSelection(selected);
      }, 0);
    },
  });

  /**
   * The new row got its name (`path`; `source` is the name it was added with): make it on the
   * server, and take the row away again when that fails.
   */
  const named = (path: string, source: string) => {
    pending.current = null;
    const undo = () =>
      queueMicrotask(() => {
        made.current.delete(path);
        known.current.delete(path);
        model.remove(path, { recursive: true });
      });
    if (dirOf(path) !== dirOf(source)) {
      undo();
      handlers.current.onError("Type a name, not a path.");
      return;
    }
    known.current.add(path);
    made.current.add(path);
    making.current.add(path);
    void handlers.current.onCreate(pickOf(path)).then((ok) => {
      making.current.delete(path);
      if (!ok) undo();
    });
  };

  /** Make the tree show `path` (a file path or a folder path without the slash) as the only chosen row. */
  const syncSelection = (path: string | null) => {
    const wanted = path === null ? null : (model.getItem(path) ?? model.getItem(`${path}/`));
    const current = model.getSelectedPaths();
    if (current.length === (wanted ? 1 : 0) && (!wanted || current[0] === wanted.getPath())) return;
    applying.current = true;
    try {
      for (const p of current) model.getItem(p)?.deselect();
      wanted?.select();
    } finally {
      applying.current = false;
    }
  };

  useImperativeHandle(ref, () => ({
    expandAll: () => setAllFolders(true),
    collapseAll: () => setAllFolders(false),
    create: (kind, parent) => {
      handlers.current.onError("");
      if (pending.current && model.getItem(pending.current)) {
        model.startRenaming(pending.current, { removeIfCanceled: true });
        return;
      }
      const dir = kind === "folder";
      const prefix = parent ? `${parent}/` : "";
      const [stem, ext] = dir ? ["new-folder", ""] : ["new-file", ".md"];
      let path = "";
      for (let n = 1; ; n++) {
        path = `${prefix}${stem}${n > 1 ? `-${n}` : ""}${ext}${dir ? "/" : ""}`;
        if (!known.current.has(path)) break;
      }
      const folder = parent ? model.getItem(`${parent}/`) : null;
      if (folder && "expand" in folder) folder.expand();
      pending.current = path;
      renameFailed.current = false;
      model.add(path);
      if (!model.startRenaming(path, { removeIfCanceled: true })) {
        pending.current = null;
        model.remove(path, { recursive: true });
      }
    },
  }));

  // The file list changed (or the row to show): add and remove only what differs, so folders stay as they are.
  useEffect(() => {
    const server = new Set(paths);
    for (const p of made.current) if (server.has(p)) made.current.delete(p);
    for (const p of dropped.current) if (!server.has(p)) dropped.current.delete(p);
    const next = new Set([...server].filter((p) => !dropped.current.has(p)));
    for (const p of made.current) next.add(p);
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
      model.resetPaths([...next]); // the tree and the server disagree in a way a patch cannot fix
    }
    syncSelection(selected);
    if (selected) model.scrollToPath(selected, { focus: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `paths` is rebuilt each render; `nodes` is the real input
  }, [nodes, selected]);

  return (
    <FileTree
      model={model}
      style={style(background)}
      onClickCapture={(e) => {
        // A click on the row that is already chosen is no change of selection, so the tree says
        // nothing: tell `onSelect` ourselves (a note that is a pane opens its tab this way).
        if (e.shiftKey || e.ctrlKey || e.metaKey || pending.current) return;
        if ((e.nativeEvent.composedPath()[0] as HTMLElement | undefined)?.tagName === "INPUT") return; // renaming
        const row = (e.nativeEvent.composedPath() as HTMLElement[]).find((el) => el.dataset?.itemPath);
        const path = row?.dataset.itemPath;
        if (!path || path.endsWith("/") || making.current.has(path)) return;
        if (model.getSelectedPaths().length === 1 && model.getSelectedPaths()[0] === path) {
          handlers.current.onSelect(pickOf(path));
        }
      }}
      onKeyDown={(e) => {
        const typing = (e.nativeEvent.composedPath()[0] as HTMLElement | undefined)?.tagName === "INPUT";
        if (e.key === "Enter" && typing && pending.current) {
          // Enter on the name as it was offered is not a rename for the tree: it just ends the
          // typing and tells nobody. A named row has cleared `pending` by now (`onRename`).
          const path = pending.current;
          setTimeout(() => {
            if (pending.current === path && !renameFailed.current && model.getItem(path)) {
              named(path, path);
            }
          });
          return;
        }
        if (e.key !== "Delete" || pending.current) return;
        // Typing a name in a rename field must not delete the row.
        if ((e.nativeEvent.composedPath()[0] as HTMLElement | undefined)?.tagName === "INPUT") return;
        const path = model.getFocusedPath();
        if (!path) return;
        e.preventDefault();
        onDelete(pickOf(path));
      }}
    />
  );
}
