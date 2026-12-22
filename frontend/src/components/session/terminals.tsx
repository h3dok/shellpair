"use client";

import {
  draggable,
  dropTargetForElements,
} from "@atlaskit/pragmatic-drag-and-drop/element/adapter";
import { Bot, BotOff, FolderTree, Keyboard, Plus, Search, Terminal, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { NoteView } from "@/components/notes/note-editor";
import { NOTE_DRAG } from "@/components/notes/notes-panel";
import { FileTab } from "@/components/sftp/file-tab";
import { SnippetsPane } from "@/components/snippets/snippets-pane";
import { TerminalView, openTerminalSearch } from "@/components/terminal/terminal-view";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from "@/components/ui/empty";
import { askConfirm } from "@/lib/confirm";
import type { SessionDetail } from "@/lib/agent";
import { errorText } from "@/lib/agent-files";
import { useHosts } from "@/lib/inventory";
import { FILE_DRAG, type Opening, usePanes } from "@/lib/panes";
import { PanelHeader } from "@/components/workspace/panel-header";
import { resizeHandle } from "@/lib/resize-handle";
import {
  type Divider,
  type Layout,
  type Place,
  type Rect,
  type Side,
  AGENT,
  EMPTY,
  SNIPPETS,
  arrange,
  equalize,
  moveDivider,
  noteLeaf,
  reconcile,
  withWidth,
} from "@/lib/terminal-layout";
import {
  type SessionTab as TabState,
  fileLeaf,
  fileOf,
  focusOf,
  hostOf,
  ordinalOf,
  tilesOf,
  useOnePane,
  useWorkspace,
} from "@/lib/workspace-store";
import { cn } from "cn";

/** Smallest a tile may be dragged to, in px. */
const TILE_MIN = { width: 160, height: 80 };

/**
 * What is dragged: a host from the sidebar tree (a new terminal), a pane by its header, a note
 * from the notes tree or a file from the file browser's tree (they open as panes). The first
 * two are pragmatic-drag-and-drop drags; the trees do their own native drag, told apart by the
 * `NOTE_DRAG` and `FILE_DRAG` types.
 */
type FromTree = { kind: "note"; path: string } | { kind: "file"; hostId: number; path: string };
type Dragged = { kind: "host"; id: number } | { kind: "pane"; id: string } | FromTree;
const carriesNote = (e: React.DragEvent) =>
  e.dataTransfer.types.includes(NOTE_DRAG) || e.dataTransfer.types.includes(FILE_DRAG);
/** The note or file a native drop carries. */
function fromTree(e: React.DragEvent): FromTree | null {
  const note = e.dataTransfer.getData(NOTE_DRAG);
  if (note) return { kind: "note", path: note };
  try {
    const file = JSON.parse(e.dataTransfer.getData(FILE_DRAG)) as { hostId: number; path: string };
    return typeof file.hostId === "number" && typeof file.path === "string"
      ? { kind: "file", hostId: file.hostId, path: file.path }
      : null;
  } catch {
    return null;
  }
}
const asDragged = (data: Record<string, unknown>): Exclude<Dragged, FromTree> | null =>
  (data.kind === "host" && typeof data.id === "number") ||
  (data.kind === "pane" && typeof data.id === "string")
    ? (data as Exclude<Dragged, FromTree>)
    : null;

/**
 * The agent's composer takes hosts and folders itself (`AgentDrop` in `session-chat.tsx`): a
 * drag over it is not about the pane it sits in.
 */
export const AGENT_DROP = "agent-drop";
const overComposer = (location: { current: { dropTargets: { data: Record<string | symbol, unknown> }[] } }) =>
  location.current.dropTargets[0]?.data.kind === AGENT_DROP;

/** A ref for the header of a panel: the pane is moved by dragging it, like a terminal tile. */
const paneDrag = (id: string) => (el: HTMLElement | null) =>
  el ? draggable({ element: el, getInitialData: () => ({ kind: "pane", id }) }) : undefined;
export const dragAgent = paneDrag(AGENT);
const dragSnippets = paneDrag(SNIPPETS);

/** Bring a pane of a tab to the operator's eye: a short outline, and the cursor into its editor. */
export function showPane(tabId: string, id: string) {
  useWorkspace.getState().setFocused(tabId, id);
  const pane = document
    .getElementById(`panel-${tabId}`)
    ?.querySelector<HTMLElement>(`[data-pane="${CSS.escape(id)}"]`);
  if (!pane) return;
  pane.animate(
    [
      { outline: "2px solid var(--primary)", outlineOffset: "-2px" },
      { outline: "2px solid transparent", outlineOffset: "-2px" },
    ],
    { duration: 800 },
  );
  pane.querySelector<HTMLElement>('[contenteditable="true"], textarea')?.focus();
}

/**
 * Give the snippets pane of a tab, just opened, the width it was last dragged to
 * (`snippetsWidth`, see `commit` in `SessionPanes`): the room comes from the tiles beside it.
 */
export function fitSnippets(tabId: string) {
  const { snippetsWidth, tabs, setLayout } = useWorkspace.getState();
  const tab = tabs.find((t) => t.id === tabId);
  const px = document.getElementById(`panel-${tabId}`)?.clientWidth ?? 0;
  if (!snippetsWidth || !tab?.snippets || px <= 0) return;
  const base = reconcile(tab.layout ?? null, tilesOf(tab));
  setLayout(
    tabId,
    withWidth(base, hiddenOf(tab), SNIPPETS, Math.min(snippetsWidth / px, 0.8), TILE_MIN.width / px),
  );
}

/** Dropped this close (px) to an edge of the tab, a pane takes that whole side of it. */
const EDGE = 28;
/** The edge of the tab's area the pointer is at, if any (the nearest one in a corner). */
function edgeOf(area: Element | null, x: number, y: number): Side | null {
  if (!area) return null;
  const r = area.getBoundingClientRect();
  const distance: [Side, number][] = [
    ["left", x - r.left],
    ["right", r.right - x],
    ["top", y - r.top],
    ["bottom", r.bottom - y],
  ];
  const [side, d] = distance.reduce((a, b) => (b[1] < a[1] ? b : a));
  return d <= EDGE ? side : null;
}

const percent = (v: number) => `${v * 100}%`;
/** A tile leaves half of the gap free on each of its sides. */
const start = (v: number) => `calc(${percent(v)} + var(--tile-gap) / 2)`;
const size = (v: number) => `calc(${percent(v)} - var(--tile-gap))`;

/**
 * The leaves of a tab's tree that take no room now: the closed chat, and the "nothing open"
 * placeholder unless the tab shows nothing at all (with the chat open it is hidden like the
 * closed chat, so a single pane fills the tab).
 */
function hiddenOf(tab: TabState): Set<string> {
  const hidden = new Set<string>();
  if (!tab.agentOpen || tab.agentHidden) hidden.add(AGENT);
  if (tilesOf(tab).length > 0 || !hidden.has(AGENT)) hidden.add(EMPTY);
  return hidden;
}

/**
 * Opens panes in the tab (the backend's list, see `lib/panes.ts`). A terminal is asked for by its
 * host: the backend opens the first one there, or one more, and a host new to the session joins
 * it, so the agent of the tab may use it too.
 */
function useOpen(tab: TabState) {
  const panes = usePanes(tab.id);
  const [error, setError] = useState<string | null>(null);
  const open = async (what: Opening, where?: Place) => {
    setError(null);
    try {
      await panes.open(what, where);
    } catch (e) {
      setError(`Could not open it in this tab: ${errorText(e)}`);
    }
  };
  const close = (pane: string) => {
    panes.close(pane).catch((e) => setError(`Could not close it: ${errorText(e)}`));
  };
  const hide = (pane: string, hidden: boolean) => {
    panes.hide(pane, hidden).catch((e) => setError(`Could not change it: ${errorText(e)}`));
  };
  return { open, close, hide, add: (hostId: number, where?: Place) => open({ terminal: hostId }, where), error, setError };
}

/**
 * The panes of a tab: terminals, notes, files of hosts, file browsers, the snippets and the agent chat, all
 * tiles of one arrangement (a single pane fills the tab). A pane is moved by dragging its header
 * onto another pane (the nearest edge decides the side) and resized by the borders between them.
 * Anything can be dropped into a tab: a host from the sidebar (a terminal on it), a note, a file
 * from the file browser. The first terminal on a host is the one the agent types into; adding
 * the host again opens one more.
 */
export function SessionPanes({
  tab,
  session,
  browser,
  agent,
}: {
  tab: TabState;
  session: SessionDetail;
  /** The content of a file browser pane; `dragHandle` is for its header. */
  browser: (id: string, dragHandle: React.Ref<HTMLDivElement>) => React.ReactNode;
  /** The agent chat once connected; it stays mounted while `tab.agentHidden`. */
  agent: React.ReactNode;
}) {
  const { movePane, setActiveTerminal, setLayout, setSnippetsWidth } = useWorkspace();
  const { open, close, hide, add: addHost, error, setError } = useOpen(tab);
  const isHidden = (id: string) => tab.hidden?.includes(id) ?? false;
  /** The switch in a pane's header that keeps the pane to the operator. */
  const hideToggle = (id: string) => (
    <HideToggle hidden={isHidden(id)} onChange={(hidden) => hide(id, hidden)} />
  );
  // A host that just joined the session is named from the inventory until the session is read.
  const { data: allHosts } = useHosts();
  const hostName = (id: number) => {
    const i = session.host_ids.indexOf(id);
    return (
      (i >= 0 ? session.host_names[i] : allHosts?.find((h) => h.id === id)?.name) ?? `host #${id}`
    );
  };
  /** "web-01", and "web-01 (2)" for more terminals on it. */
  const nameOf = (key: string) =>
    hostName(hostOf(key)) + (ordinalOf(key) > 1 ? ` (${ordinalOf(key)})` : "");
  const hosts = tab.terminals;
  // Every open pane is visible at once. Only the positions change (same elements, same keys, all
  // children of one container), so no terminal remounts and no SSH session is touched, whatever
  // is moved where.
  const areaRef = useRef<HTMLDivElement>(null);
  const dragStart = useRef({ x: 0, y: 0, base: null as Layout | null });
  const [dragLayout, setDragLayout] = useState<Layout | null>(null);
  const notes = tab.notes ?? [];
  const fileTiles = tab.files ?? [];
  const layout = dragLayout ?? reconcile(tab.layout ?? null, tilesOf(tab));
  const hidden = hiddenOf(tab);
  const empty = !hidden.has(EMPTY);
  const arranged = arrange(layout, hidden);
  // One pane at a time: the focused one fills the tab, the others stay mounted but not shown
  // (no rect), so their terminals keep running. Nothing to move or resize then.
  const onePane = useOnePane(tab);
  const pick = onePane && arranged.panes.length > 1 ? focusOf(tab) : null;
  const focused = arranged.panes.find((p) => p.id === pick)?.id ?? (pick ? arranged.panes[0].id : null);
  const { panes, dividers } = focused
    ? { panes: [{ id: focused, rect: { x: 0, y: 0, w: 1, h: 1 } }], dividers: [] }
    : arranged;
  const rects = new Map(panes.map((p) => [p.id, p.rect]));
  const tiled = panes.length > 1;
  // Where a drop would take a whole side of the tab (the pointer is at an edge of the area).
  const [edge, setEdge] = useState<Side | null>(null);
  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const at = (input: { clientX: number; clientY: number }) => edgeOf(el, input.clientX, input.clientY);
    return dropTargetForElements({
      element: el,
      canDrop: ({ source }) => asDragged(source.data) !== null,
      onDragEnter: ({ location }) => setEdge(overComposer(location) ? null : at(location.current.input)),
      onDrag: ({ location }) => setEdge(overComposer(location) ? null : at(location.current.input)),
      onDragLeave: () => setEdge(null),
      onDrop: () => setEdge(null),
    });
  }, []);

  const add = (hostId: number, where?: Place) => addHost(hostId, where);

  /**
   * Keep an arrangement the operator made by moving a divider. When it changed the width of the
   * snippets, that width is remembered: the snippets open at it next time (`fitSnippets`).
   */
  const commit = (before: Layout, next: Layout) => {
    setLayout(tab.id, next);
    const width = (l: Layout) => arrange(l, hidden).panes.find((p) => p.id === SNIPPETS)?.rect.w;
    const [was, now, px] = [width(before), width(next), areaRef.current?.clientWidth ?? 0];
    if (was !== undefined && now !== undefined && px > 0 && Math.abs(now - was) > 1e-4) {
      setSnippetsWidth(Math.round(now * px));
    }
  };

  /** Something dropped on a pane: a host opens a terminal there, a pane moves. */
  const dropped = (drag: Dragged, where: Place) => {
    // The first terminal takes the placeholder's place, whatever side it was dropped on.
    if (drag.kind === "host") void add(drag.id, where.target === EMPTY ? undefined : where);
    else if (drag.kind === "note" || drag.kind === "file") {
      const to = where.target === EMPTY ? undefined : where;
      void open(drag.kind === "note" ? noteLeaf(drag.path) : fileLeaf(drag.hostId, drag.path), to);
    }
    // A single pane has no sides to take.
    else if (where.target === null && !tiled) return;
    else movePane(tab.id, drag.id, where);
  };

  // Move a divider by `px`: only the panes beside it change (`moveDivider`). The divider is found
  // again in `base`, the arrangement the drag started from.
  const moved = (base: Layout, d: Divider, px: number): Layout => {
    const area = areaRef.current;
    const row = d.dir === "row";
    const px0 = Math.max((row ? area?.clientWidth : area?.clientHeight) ?? 1, 1);
    const same = arrange(base, hidden).dividers.find(
      (x) => x.path.join(".") === d.path.join(".") && x.index === d.index && x.next === d.next,
    );
    if (!same) return base;
    return moveDivider(base, hidden, same, px / px0, (row ? TILE_MIN.width : TILE_MIN.height) / px0);
  };

  return (
    <div className="flex h-full flex-col">
      {error && (
        <div role="alert" className="flex shrink-0 items-center gap-2 border-b px-3 py-1 text-xs text-destructive">
          <span className="min-w-0 flex-1 truncate">{error}</span>
          <Button size="icon-sm" variant="ghost" aria-label="Dismiss" onClick={() => setError(null)}>
            <X />
          </Button>
        </div>
      )}

      <div
        ref={areaRef}
        // With the half gap each tile leaves around itself: a whole one at the sides and below.
        className={cn(
          "relative mx-[calc(var(--tile-gap)/2)] mb-[calc(var(--tile-gap)/2)] min-h-0 flex-1",
          dragLayout && "select-none",
        )}
        onDragOver={(e) => {
          if (carriesNote(e)) setEdge(edgeOf(e.currentTarget, e.clientX, e.clientY));
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setEdge(null);
        }}
        onDrop={() => setEdge(null)}
      >
        {hosts.map((id) => (
          <Tile
            key={id}
            tab={tab}
            terminalId={id}
            name={nameOf(id)}
            rect={rects.get(id) ?? null}
            movable={tiled}
            onFiles={() => void open({ browser: hostOf(id) })}
            hideToggle={hideToggle(id)}
            onDuplicate={() => add(hostOf(id), { target: id, side: "right" })}
            onDropped={dropped}
            onClose={() => close(id)}
            onActivate={() => setActiveTerminal(tab.id, id)}
          />
        ))}
        {dividers.map((d) => {
          const row = d.dir === "row";
          const step = (key: string) =>
            row
              ? key === "ArrowLeft" ? -24 : key === "ArrowRight" ? 24 : 0
              : key === "ArrowUp" ? -24 : key === "ArrowDown" ? 24 : 0;
          return (
            <div
              key={`${d.path.join(".")}:${d.index}`}
              role="separator"
              aria-orientation={row ? "vertical" : "horizontal"}
              aria-label="Resize panes (double click to reset)"
              tabIndex={0}
              className={cn(
                "absolute z-10",
                row ? "-translate-x-1/2" : "-translate-y-1/2",
                resizeHandle(row ? "vertical" : "horizontal", !!dragLayout),
              )}
              style={
                row
                  ? { left: percent(d.at), top: percent(d.parent.y), height: percent(d.parent.h) }
                  : { top: percent(d.at), left: percent(d.parent.x), width: percent(d.parent.w) }
              }
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                dragStart.current = { x: e.clientX, y: e.clientY, base: layout };
                setDragLayout(layout);
              }}
              onPointerMove={(e) => {
                const { x, y, base } = dragStart.current;
                if (dragLayout && base) setDragLayout(moved(base, d, row ? e.clientX - x : e.clientY - y));
              }}
              onPointerUp={() => {
                if (dragLayout) commit(dragStart.current.base ?? dragLayout, dragLayout);
                setDragLayout(null);
              }}
              onPointerCancel={() => setDragLayout(null)}
              onDoubleClick={() => commit(layout, equalize(layout, d.path))}
              onKeyDown={(e) => {
                const px = step(e.key);
                if (!px) return;
                e.preventDefault();
                commit(layout, moved(layout, d, px));
              }}
            />
          );
        })}
        {notes.map((path) => (
          <NotePane
            key={noteLeaf(path)}
            path={path}
            rect={rects.get(noteLeaf(path)) ?? null}
            onDropped={dropped}
            hideToggle={hideToggle(noteLeaf(path))}
            onClose={() => close(noteLeaf(path))}
          />
        ))}
        {fileTiles.map((id) => (
          <FilePane
            key={id}
            id={id}
            rect={rects.get(id) ?? null}
            onDropped={dropped}
            hideToggle={hideToggle(id)}
            onClose={() => close(id)}
          />
        ))}
        {empty && (
          <Pane id={EMPTY} rect={rects.get(EMPTY) ?? null} onDropped={dropped}>
            <Empty className="h-full">
              <EmptyHeader>
                <EmptyTitle>Nothing is open in this tab</EmptyTitle>
                <EmptyDescription>
                  Drag a host or a note here from the sidebar.
                </EmptyDescription>
              </EmptyHeader>
              {session.host_ids.length > 0 && (
                <EmptyContent className="flex-row flex-wrap justify-center">
                  {session.host_ids.map((id) => (
                    <Button key={id} size="sm" variant="outline" onClick={() => void add(id)}>
                      <Terminal /> {hostName(id)}
                    </Button>
                  ))}
                </EmptyContent>
              )}
            </Empty>
          </Pane>
        )}
        {(tab.browsers ?? []).map((id) => (
          <BrowserPane key={id} id={id} rect={rects.get(id) ?? null} onDropped={dropped} content={browser} />
        ))}
        {tab.snippets && (
          <Pane id={SNIPPETS} rect={rects.get(SNIPPETS) ?? null} onDropped={dropped}>
            <SnippetsPane
              tabId={tab.id}
              target={tab.activeTerminal}
              targetName={tab.activeTerminal ? nameOf(tab.activeTerminal) : ""}
              dragHandle={dragSnippets}
              onClose={() => close(SNIPPETS)}
            />
          </Pane>
        )}
        {agent && (
          <Pane id={AGENT} rect={rects.get(AGENT) ?? null} onDropped={dropped}>
            {agent}
          </Pane>
        )}
        {edge && tiled && (
          <div
            className={cn(
              cn("pointer-events-none absolute z-30", DROP_MARK),
              STRIP[edge],
            )}
          />
        )}
      </div>
    </div>
  );
}

/** The nearest edge of `el` to the pointer. */
function nearestSide(el: Element, x: number, y: number): Side {
  const r = el.getBoundingClientRect();
  const nx = r.width ? (x - r.left) / r.width : 0.5;
  const ny = r.height ? (y - r.top) / r.height : 0.5;
  const distance: [Side, number][] = [
    ["left", nx],
    ["right", 1 - nx],
    ["top", ny],
    ["bottom", 1 - ny],
  ];
  return distance.reduce((a, b) => (b[1] < a[1] ? b : a))[0];
}

/** Where a drop would land: a quiet tint, so it guides without shouting. */
const DROP_MARK = "border border-foreground/20 bg-foreground/[0.06]";

/** Half of a tile, where a dropped host would open. */
const HALF: Record<Side, string> = {
  left: "inset-y-0 left-0 w-1/2",
  right: "inset-y-0 right-0 w-1/2",
  top: "inset-x-0 top-0 h-1/2",
  bottom: "inset-x-0 bottom-0 h-1/2",
};

/** A whole side of the tab, where a pane dropped at that edge would go. */
const STRIP: Record<Side, string> = {
  left: "inset-y-0 left-0 w-1/4",
  right: "inset-y-0 right-0 w-1/4",
  top: "inset-x-0 top-0 h-1/4",
  bottom: "inset-x-0 bottom-0 h-1/4",
};

/**
 * One tile of the tab: its place (`rect`; without one it is mounted but not shown) and what can
 * be dropped on it, a host or another pane, on the side of the nearest edge.
 */
function Pane({
  id,
  rect,
  onDropped,
  onFocusCapture,
  children,
}: {
  id: string;
  rect: Rect | null;
  onDropped: (drag: Dragged, where: Place) => void;
  onFocusCapture?: () => void;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [dropSide, setDropSideState] = useState<Side | null>(null);
  /** Height in px of the agent's composer at the bottom of this pane (0 in any other pane). */
  const [composer, setComposer] = useState(0);
  const setDropSide = (side: Side | null) => {
    const el = ref.current;
    const zone = side && el ? el.querySelector<HTMLElement>("[data-agent-drop]") : null;
    setComposer(zone && el ? el.getBoundingClientRect().bottom - zone.getBoundingClientRect().top : 0);
    setDropSideState(side);
  };
  const droppedRef = useRef(onDropped);
  useEffect(() => {
    droppedRef.current = onDropped;
  });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // At an edge of the tab the drop is about the whole tab (`target: null`), not this pane.
    const placeOf = (data: Record<string | symbol, unknown>): Place =>
      data.edge ? { target: null, side: data.edge as Side } : { target: id, side: data.side as Side };
    /** The half to highlight: none at an edge of the tab, none for the pane itself. */
    const hover = (source: { data: Record<string, unknown> }, data: Record<string | symbol, unknown>) => {
      const drag = asDragged(source.data);
      const self = drag?.kind === "pane" && drag.id === id;
      setDropSide(data.edge || self ? null : (data.side as Side));
    };
    return dropTargetForElements({
      element: el,
      canDrop: ({ source }) => asDragged(source.data) !== null,
      getData: ({ input, element }) => ({
        kind: "pane-target",
        side: nearestSide(element, input.clientX, input.clientY),
        edge: edgeOf(element.parentElement, input.clientX, input.clientY),
      }),
      onDragEnter: ({ source, self, location }) =>
        overComposer(location) ? setDropSide(null) : hover(source, self.data),
      onDrag: ({ source, self, location }) =>
        overComposer(location) ? setDropSide(null) : hover(source, self.data),
      onDragLeave: () => setDropSide(null),
      onDrop: ({ source, self, location }) => {
        setDropSide(null);
        if (overComposer(location)) return;
        const drag = asDragged(source.data);
        if (drag) droppedRef.current(drag, placeOf(self.data));
      },
    });
  }, [id]);

  // A note or a file from a tree is a native drag: the same sides and edges, by hand.
  // Not over the chat composer: there a note is attached to the message instead.
  const elsewhere = (e: React.DragEvent) => (e.target as Element).closest?.("[data-note-drop]") != null;
  const noteOver = (e: React.DragEvent<HTMLDivElement>) => {
    if (!carriesNote(e)) return;
    if (elsewhere(e)) return setDropSide(null);
    e.preventDefault();
    e.dataTransfer.dropEffect = "move"; // the tree allows nothing else
    const atEdge = edgeOf(e.currentTarget.parentElement, e.clientX, e.clientY);
    setDropSide(atEdge ? null : nearestSide(e.currentTarget, e.clientX, e.clientY));
  };
  const noteDrop = (e: React.DragEvent<HTMLDivElement>) => {
    const carried = fromTree(e);
    if (!carried || elsewhere(e)) return;
    e.preventDefault();
    setDropSide(null);
    const atEdge = edgeOf(e.currentTarget.parentElement, e.clientX, e.clientY);
    onDropped(
      carried,
      atEdge ? { target: null, side: atEdge } : { target: id, side: nearestSide(e.currentTarget, e.clientX, e.clientY) },
    );
  };

  return (
    <div
      ref={ref}
      data-pane={id}
      onDragOver={noteOver}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropSide(null);
      }}
      onDrop={noteDrop}
      className={cn(
        "absolute flex min-h-0 min-w-0 flex-col overflow-hidden border bg-background max-md:border-x-0 md:rounded-lg",
        !rect && "hidden",
      )}
      style={
        rect
          ? { left: start(rect.x), top: start(rect.y), width: size(rect.w), height: size(rect.h) }
          : undefined
      }
      onFocusCapture={onFocusCapture}
    >
      {children}
      {dropSide && (
        // The mark covers the pane but not the agent's composer in it, which takes drops of
        // its own and shows that itself.
        <div className="pointer-events-none absolute inset-x-0 top-0 z-20" style={{ bottom: composer }}>
          <div className={cn("absolute", DROP_MARK, HALF[dropSide])} />
        </div>
      )}
    </div>
  );
}

/**
 * Keeps a pane to the operator: the agent is not told about it, cannot read it and never types
 * into it. Pressed (and marked) while the pane is hidden.
 */
function HideToggle({ hidden, onChange }: { hidden: boolean; onChange: (hidden: boolean) => void }) {
  return (
    <Button
      type="button"
      size={hidden ? "xs" : "icon-sm"}
      variant={hidden ? "secondary" : "ghost"}
      aria-pressed={hidden}
      aria-label={hidden ? "Hidden from the agent: show it to the agent" : "Hide from the agent"}
      title={
        hidden
          ? "Hidden from the agent: it does not know about this pane and cannot use it. Click to show it."
          : "Hide from the agent: it will not know about this pane or use it"
      }
      onClick={(e) => {
        e.stopPropagation();
        onChange(!hidden);
      }}
    >
      {hidden ? (
        <>
          <BotOff /> No agent
        </>
      ) : (
        <Bot />
      )}
    </Button>
  );
}

/** A note of the user as a pane: the same editor as in its own tab, moved by its header. */
function NotePane({
  path,
  rect,
  onDropped,
  hideToggle,
  onClose,
}: {
  path: string;
  rect: Rect | null;
  onDropped: (drag: Dragged, where: Place) => void;
  hideToggle: React.ReactNode;
  onClose: () => void;
}) {
  const id = noteLeaf(path);
  const drag = useMemo(() => paneDrag(id), [id]);
  return (
    <Pane id={id} rect={rect} onDropped={onDropped}>
      <NoteView
        path={path}
        headerRef={drag}
        actions={
          <>
            {hideToggle}
            <Button size="icon-sm" variant="ghost" aria-label="Close the note" title="Close the note" onClick={onClose}>
              <X />
            </Button>
          </>
        }
      />
    </Pane>
  );
}

/** A file of a host as a pane: the editor, moved by its header. */
function FilePane({
  id,
  rect,
  onDropped,
  hideToggle,
  onClose,
}: {
  id: string;
  rect: Rect | null;
  onDropped: (drag: Dragged, where: Place) => void;
  hideToggle: React.ReactNode;
  onClose: () => void;
}) {
  const drag = useMemo(() => paneDrag(id), [id]);
  const { hostId, path } = fileOf(id);
  const dirty = useWorkspace((s) => Boolean(s.dirtyFiles[id]));
  return (
    <Pane id={id} rect={rect} onDropped={onDropped}>
      <FileTab
        hostId={hostId}
        path={path}
        headerRef={drag}
        actions={
          <>
            {hideToggle}
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="Close the file"
              title="Close the file"
              onClick={async () => {
                if (
                  !dirty ||
                  (await askConfirm({
                    title: "Discard unsaved changes?",
                    description: "What was typed in this file and not saved is lost.",
                    confirmLabel: "Discard",
                  }))
                ) {
                  onClose();
                }
              }}
            >
              <X />
            </Button>
          </>
        }
      />
    </Pane>
  );
}

/** A file browser as a pane, moved by its header. */
function BrowserPane({
  id,
  rect,
  onDropped,
  content,
}: {
  id: string;
  rect: Rect | null;
  onDropped: (drag: Dragged, where: Place) => void;
  content: (id: string, dragHandle: React.Ref<HTMLDivElement>) => React.ReactNode;
}) {
  const drag = useMemo(() => paneDrag(id), [id]);
  return (
    <Pane id={id} rect={rect} onDropped={onDropped}>
      {content(id, drag)}
    </Pane>
  );
}

/** One terminal under its header: the tile is dragged by it when it is not the only pane. */
function Tile({
  tab,
  terminalId,
  name,
  rect,
  movable,
  onFiles,
  hideToggle,
  onDuplicate,
  onDropped,
  onClose,
  onActivate,
}: {
  tab: TabState;
  terminalId: string;
  name: string;
  rect: Rect | null;
  movable: boolean;
  /** One more file browser (SFTP), on this terminal's host. */
  onFiles: () => void;
  hideToggle: React.ReactNode;
  /** One more terminal on the same host, next to this one. */
  onDuplicate: () => void;
  onDropped: (drag: Dragged, where: Place) => void;
  onClose: () => void;
  onActivate: () => void;
}) {
  const headerRef = useRef<HTMLDivElement>(null);
  const active = terminalId === tab.activeTerminal;
  // What is typed here goes to every terminal of the tab (the switch in the session bar).
  const typingInAll = useWorkspace((s) => !!s.broadcast[tab.id]) && tab.terminals.length > 1;

  // A tile is moved by its header.
  useEffect(() => {
    const el = headerRef.current;
    if (!el || !movable) return;
    return draggable({ element: el, getInitialData: () => ({ kind: "pane", id: terminalId }) });
  }, [terminalId, movable]);

  return (
    <Pane
      id={terminalId}
      rect={rect}
      onDropped={onDropped}
      onFocusCapture={() => {
        if (!active) onActivate();
      }}
    >
      {(
        <PanelHeader
          ref={headerRef}
          title={movable ? "Drag to move this terminal" : undefined}
          className={cn(
            movable && "cursor-grab",
            active
              ? "text-foreground shadow-[inset_0_-1px_0_var(--you)]"
              : "text-muted-foreground",
          )}
          onClick={onActivate}
        >
          <Terminal className="shrink-0" />
          <span className="truncate">{name}</span>
          {typingInAll && (
            <Badge
              variant="destructive"
              role="status"
              aria-label="Typing in all terminals"
              title="What you type here goes to every terminal of this tab. Turn it off in the session bar."
            >
              <Keyboard />
              All
            </Badge>
          )}
          <span className="ml-auto" />
          {hideToggle}
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={`Files on ${name} (SFTP)`}
            title="Browse, upload and download files (SFTP)"
            onClick={(e) => {
              e.stopPropagation();
              onFiles();
            }}
          >
            <FolderTree />
          </Button>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={`Find in the terminal on ${name}`}
            title="Find in this terminal (Ctrl+Shift+F)"
            onClick={(e) => {
              e.stopPropagation();
              openTerminalSearch(tab.id, terminalId);
            }}
          >
            <Search />
          </Button>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={`Open another terminal on ${name}`}
            title="Open another terminal on this host"
            onClick={(e) => {
              e.stopPropagation();
              onDuplicate();
            }}
          >
            <Plus />
          </Button>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={`Close terminal on ${name}`}
            onClick={(e) => {
              e.stopPropagation();
              onClose();
            }}
          >
            <X />
          </Button>
        </PanelHeader>
      )}
      <div className="relative min-h-0 flex-1">
        <div className="absolute inset-0">
          <TerminalView
            tabId={tab.id}
            terminalId={terminalId}
            title={name}
            autoFocus={!tab.agentOpen || tab.agentHidden}
          />
        </div>
      </div>
    </Pane>
  );
}
