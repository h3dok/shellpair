/**
 * Arrangement of a tab's panes (tiles): a tree of splits whose leaves are terminal keys (see
 * `terminalKey` in the workspace store), notes, files, file browsers and `AGENT`. A `row` puts its
 * children side by side, a `column` stacks them; `weights` are their relative sizes. All
 * functions are pure and return a new tree.
 */
export type Side = "left" | "right" | "top" | "bottom";
export type Split = { dir: "row" | "column"; children: Layout[]; weights: number[] };
export type Layout = string | Split;
/** Where a pane goes: on `side` of the pane `target` (null = of everything). */
export type Place = { target: string | null; side: Side };

/** The agent chat: kept in the tree while closed. */
export const AGENT = "agent";
/** A file browser (SFTP), a tile like a terminal: `files:<host id>`, one more `files:<host id>:<n>`. */
export const isBrowserLeaf = (id: string) => id.startsWith("files:");
export const browserHost = (leaf: string) => Number(leaf.split(":")[1]);
/** The operator's snippets: one per tab, a column of its own like a file browser. */
export const SNIPPETS = "snippets";
/** Panes that open as a column of the whole tab, not as cells of the grid of tiles. */
const isColumnLeaf = (id: string) => isBrowserLeaf(id) || id === SNIPPETS;
/** A note of the user open as a pane: a tile like a terminal, named by the note's path. */
export const noteLeaf = (path: string) => `note:${path}`;
export const isNoteLeaf = (id: string) => id.startsWith("note:");
export const noteOf = (leaf: string) => leaf.slice("note:".length);
/** Stands where the terminals are while none is open. */
export const EMPTY = "empty";
/** The room the chat gets until the operator drags it, as a share of the tab. */
const AGENT_SHARE = 1 / 3;
export const isPanel = (id: string) => id === AGENT;

/** Position and size as fractions (0..1) of the tab. */
export type Rect = { x: number; y: number; w: number; h: number };
export type Pane = { id: string; rect: Rect };
/** The border between children `index` and `next` (the next one shown) of the split at `path`. */
export type Divider = {
  path: number[];
  index: number;
  next: number;
  dir: Split["dir"];
  parent: Rect;
  at: number;
};

const dirOf = (side: Side): Split["dir"] => (side === "left" || side === "right" ? "row" : "column");
const isBefore = (side: Side) => side === "left" || side === "top";
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

export function leaves(layout: Layout | null): string[] {
  if (layout === null) return [];
  return typeof layout === "string" ? [layout] : layout.children.flatMap(leaves);
}

/** The arrangement used until the operator makes their own: up to 3 in a row, else 2 columns. */
export function grid(hosts: string[]): Layout | null {
  if (hosts.length === 0) return null;
  if (hosts.length === 1) return hosts[0];
  const row = (ids: string[]): Layout =>
    ids.length === 1 ? ids[0] : { dir: "row", children: ids, weights: ids.map(() => 1) };
  if (hosts.length <= 3) return row(hosts);
  const rows: Layout[] = [];
  for (let i = 0; i < hosts.length; i += 2) rows.push(row(hosts.slice(i, i + 2)));
  return { dir: "column", children: rows, weights: rows.map(() => 1) };
}

function pair(target: Layout, id: string, side: Side): Split {
  return {
    dir: dirOf(side),
    children: isBefore(side) ? [id, target] : [target, id],
    weights: [1, 1],
  };
}

/** Add `id` (not yet in the tree). It takes half of the target's room, or a share of the whole. */
export function insert(layout: Layout | null, id: string, place?: Place): Layout {
  if (layout === null) return id;
  const side = place?.side ?? "right";
  const target = place?.target ?? null;
  if (target === null || !leaves(layout).includes(target)) {
    if (typeof layout === "string" || layout.dir !== dirOf(side)) return pair(layout, id, side);
    const share = sum(layout.weights) / layout.weights.length;
    return isBefore(side)
      ? { ...layout, children: [id, ...layout.children], weights: [share, ...layout.weights] }
      : { ...layout, children: [...layout.children, id], weights: [...layout.weights, share] };
  }
  const walk = (node: Layout): Layout => {
    if (node === target) return pair(node, id, side);
    if (typeof node === "string") return node;
    const i = node.children.indexOf(target);
    if (i < 0 || node.dir !== dirOf(side)) return { ...node, children: node.children.map(walk) };
    // Same direction as the parent: a sibling next to the target, sharing its room.
    const at = isBefore(side) ? i : i + 1;
    const half = node.weights[i] / 2;
    return {
      ...node,
      children: node.children.toSpliced(at, 0, id),
      weights: node.weights.with(i, half).toSpliced(at, 0, half),
    };
  };
  return walk(layout);
}

/** Drop `id`; a split left with one child is replaced by it, nested same-way splits are merged. */
export function remove(layout: Layout | null, id: string): Layout | null {
  if (layout === null || layout === id) return null;
  if (typeof layout === "string") return layout;
  const children: Layout[] = [];
  const weights: number[] = [];
  layout.children.forEach((child, i) => {
    const kept = remove(child, id);
    if (kept === null) return;
    if (typeof kept !== "string" && kept.dir === layout.dir) {
      const total = sum(kept.weights);
      kept.children.forEach((c, k) => {
        children.push(c);
        weights.push((layout.weights[i] * kept.weights[k]) / total);
      });
    } else {
      children.push(kept);
      weights.push(layout.weights[i]);
    }
  });
  if (children.length === 0) return null;
  if (children.length === 1) return children[0];
  // The room of what left goes to the tiles and the chat keeps its size (the reverse of `beside`).
  const own = children.map((c) => !leaves(c).some(isPanel));
  const room = sum(weights.filter((_, i) => own[i]));
  const grow = room > 0 ? 1 + (sum(layout.weights) - sum(weights)) / room : 1;
  return { ...layout, children, weights: weights.map((w, i) => (own[i] ? w * grow : w)) };
}

/** Move `id` next to another pane (or add it when it is not in the tree yet). */
export function place(layout: Layout | null, id: string, where?: Place): Layout {
  return insert(remove(layout, id), id, where);
}

/** The same tree with leaf `from` called `to`. */
export function rename(layout: Layout, from: string, to: string): Layout {
  if (typeof layout === "string") return layout === from ? to : layout;
  return { ...layout, children: layout.children.map((c) => rename(c, from, to)) };
}

/**
 * A file browser gets a column of the whole tab, as wide as one column of tiles: they all give
 * up room for it. It goes to the right, before the chat if that is there.
 */
function addColumn(layout: Layout, id: string): Split {
  const own = typeof layout === "string" ? [] : layout.children.map((c) => !leaves(c).some(isPanel));
  if (typeof layout === "string" || layout.dir !== "row" || !own.includes(true)) {
    return { dir: "row", children: [layout, id], weights: [span(layout, "row"), 1] };
  }
  const count = sum(layout.children.map((c, i) => (own[i] ? span(c, "row") : 0)));
  const room = sum(layout.weights.filter((_, i) => own[i]));
  const at = layout.children.length - (layout.children.at(-1) === AGENT ? 1 : 0);
  return {
    ...layout,
    children: layout.children.toSpliced(at, 0, id),
    weights: layout.weights
      .map((w, i) => (own[i] ? (w * count) / (count + 1) : w))
      .toSpliced(at, 0, room / (count + 1)),
  };
}

/** A new tile goes to the right of tile `anchor`. */
function beside(layout: Layout, anchor: string, id: string): Layout {
  if (typeof layout === "string") return layout === anchor ? pair(layout, id, "right") : layout;
  const i = layout.children.indexOf(anchor);
  if (i < 0) return { ...layout, children: layout.children.map((c) => beside(c, anchor, id)) };
  if (layout.dir !== "row") return insert(layout, id, { target: anchor, side: "right" });
  // The room comes from the tiles of the row, in equal measure; the chat keeps its size.
  const own = layout.children.map((c) => !leaves(c).some(isPanel));
  const count = own.filter(Boolean).length;
  const room = sum(layout.weights.filter((_, k) => own[k]));
  return {
    ...layout,
    children: layout.children.toSpliced(i + 1, 0, id),
    weights: layout.weights
      .map((w, k) => (own[k] ? (w * count) / (count + 1) : w))
      .toSpliced(i + 1, 0, room / (count + 1)),
  };
}

/**
 * Make the tree show exactly `terminals` (the tiles: terminal keys and note leaves; the `EMPTY`
 * placeholder when there are none) plus the chat. Without a tree it is the automatic arrangement:
 * the grid of terminals, then the file browsers and the snippets, then the agent, left to right.
 */
export function reconcile(layout: Layout | null, terminals: string[]): Layout {
  const want = terminals.length > 0 ? terminals : [EMPTY];
  // File browsers and the snippets are not cells of the automatic grid: each gets its column below.
  const cells = want.filter((id) => !isColumnLeaf(id));
  let out: Layout = layout ?? grid(cells) ?? grid(want) ?? EMPTY;
  const have = leaves(out).filter((id) => !isPanel(id));
  const gone = have.filter((id) => !want.includes(id));
  const missing = want.filter((id) => !have.includes(id));
  // The first terminal takes the placeholder's place, and gives it back when it closes.
  if (gone.length > 0 && missing.length > 0 && (gone[0] === EMPTY || missing[0] === EMPTY)) {
    out = rename(out, gone.shift()!, missing.shift()!);
  }
  for (const id of gone) out = remove(out, id) ?? EMPTY;
  for (const id of missing) {
    const tiles = leaves(out).filter((leaf) => !isPanel(leaf));
    // Other tiles go next to each other, not next to a file browser.
    const anchor = tiles.findLast((leaf) => !isColumnLeaf(leaf)) ?? tiles.at(-1);
    if (isColumnLeaf(id)) out = addColumn(out, id);
    else if (anchor === undefined) out = insert(out, id, { target: null, side: "left" });
    else out = beside(out, anchor, id);
  }
  if (leaves(out).includes(AGENT)) return out;
  return { dir: "row", children: [out, AGENT], weights: [1 - AGENT_SHARE, AGENT_SHARE] };
}

const NONE: ReadonlySet<string> = new Set();

/**
 * Rectangles of the panes and the dividers between them. Panes in `hidden` (the closed chat) stay
 * in the tree, so they come back where they were, but take no room.
 */
export function arrange(
  layout: Layout | null,
  hidden: ReadonlySet<string> = NONE,
): { panes: Pane[]; dividers: Divider[] } {
  const panes: Pane[] = [];
  const dividers: Divider[] = [];
  const shown = (node: Layout): boolean =>
    typeof node === "string" ? !hidden.has(node) : node.children.some(shown);
  const walk = (node: Layout, rect: Rect, path: number[]) => {
    if (typeof node === "string") {
      panes.push({ id: node, rect });
      return;
    }
    const visible = node.children.map((_, i) => i).filter((i) => shown(node.children[i]));
    // The room of what is hidden goes to the terminals next to it (to the panels when there
    // are none), in proportion to their size.
    const terminals = visible.filter((i) => !leaves(node.children[i]).every(isPanel));
    const heirs = terminals.length > 0 ? terminals : visible;
    const spare = sum(node.weights) - sum(visible.map((i) => node.weights[i]));
    const grow = 1 + spare / Math.max(sum(heirs.map((i) => node.weights[i])), 1e-9);
    const weights = node.weights.map((w, i) => (heirs.includes(i) ? w * grow : w));
    const total = sum(node.weights);
    let offset = 0;
    visible.forEach((i, k) => {
      const share = weights[i] / total;
      const row = node.dir === "row";
      walk(
        node.children[i],
        row
          ? { x: rect.x + offset * rect.w, y: rect.y, w: share * rect.w, h: rect.h }
          : { x: rect.x, y: rect.y + offset * rect.h, w: rect.w, h: share * rect.h },
        [...path, i],
      );
      offset += share;
      if (k < visible.length - 1) {
        dividers.push({
          path,
          index: i,
          next: visible[k + 1],
          dir: node.dir,
          parent: rect,
          at: row ? rect.x + offset * rect.w : rect.y + offset * rect.h,
        });
      }
    });
  };
  if (layout !== null && shown(layout)) walk(layout, { x: 0, y: 0, w: 1, h: 1 }, []);
  return { panes, dividers };
}

function update(layout: Layout, path: number[], fn: (split: Split) => Split): Layout {
  if (typeof layout === "string") return layout;
  if (path.length === 0) return fn(layout);
  const [head, ...rest] = path;
  return { ...layout, children: layout.children.map((c, i) => (i === head ? update(c, rest, fn) : c)) };
}

/**
 * Move a divider by `delta` (a fraction of the tab along the divider's axis). Only the panes that
 * touch it change: the ones before it grow by `delta`, the ones after it shrink by `delta`, and
 * every other pane keeps its size, however deep the splits are nested (a plain "two children of
 * one split trade room" would resize everything beyond the divider too). Neither side gets
 * narrower than `min` (same unit). The weights are then fitted to the new sizes.
 */
export function moveDivider(
  layout: Layout,
  hidden: ReadonlySet<string>,
  divider: Divider,
  delta: number,
  min: number,
): Layout {
  const EPS = 1e-6;
  const row = divider.dir === "row";
  const start = (r: Rect) => (row ? r.x : r.y);
  const size = (r: Rect) => (row ? r.w : r.h);
  const across = (r: Rect) => (row ? r.y : r.x);
  const acrossSize = (r: Rect) => (row ? r.h : r.w);
  const { panes } = arrange(layout, hidden);
  const within = ({ rect }: Pane) =>
    across(rect) >= across(divider.parent) - EPS &&
    across(rect) + acrossSize(rect) <= across(divider.parent) + acrossSize(divider.parent) + EPS;
  const before = panes.filter((p) => within(p) && Math.abs(start(p.rect) + size(p.rect) - divider.at) < EPS);
  const after = panes.filter((p) => within(p) && Math.abs(start(p.rect) - divider.at) < EPS);
  const room = (ps: Pane[]) => Math.max(0, Math.min(...ps.map((p) => size(p.rect) - min)));
  const d = Math.max(-room(before), Math.min(delta, room(after)));
  if (Math.abs(d) < EPS) return layout;

  const now = new Map(panes.map((p) => [p.id, p.rect]));
  const target = new Map(now);
  for (const { id, rect } of before) {
    target.set(id, row ? { ...rect, w: rect.w + d } : { ...rect, h: rect.h + d });
  }
  for (const { id, rect } of after) {
    target.set(
      id,
      row ? { ...rect, x: rect.x + d, w: rect.w - d } : { ...rect, y: rect.y + d, h: rect.h - d },
    );
  }

  /** Extent along the split's own direction of what is shown under `node`, null when nothing is. */
  const extent = (node: Layout, rects: Map<string, Rect>, dir: Split["dir"]): number | null => {
    const found = leaves(node).flatMap((id) => rects.get(id) ?? []);
    if (found.length === 0) return null;
    const lo = Math.min(...found.map((r) => (dir === "row" ? r.x : r.y)));
    const hi = Math.max(...found.map((r) => (dir === "row" ? r.x + r.w : r.y + r.h)));
    return hi - lo;
  };
  const fit = (node: Layout): Layout => {
    if (typeof node === "string") return node;
    const children = node.children.map(fit);
    const shown = node.children.map((_, i) => i).filter((i) => extent(node.children[i], now, node.dir) !== null);
    const was = shown.map((i) => extent(node.children[i], now, node.dir)!);
    const wants = shown.map((i) => extent(node.children[i], target, node.dir)!);
    if (was.every((w, k) => Math.abs(w - wants[k]) < EPS)) return { ...node, children };
    // The inverse of `arrange`: the room of what is hidden goes to the terminals, so their
    // weights are the shown size scaled back by what they get from it.
    const total = sum(node.weights);
    const whole = sum(wants);
    const terminals = shown.filter((i) => !leaves(node.children[i]).every(isPanel));
    const heirs = terminals.length > 0 ? terminals : shown;
    const spare = total - sum(shown.map((i) => node.weights[i]));
    const given = (k: number) => (wants[k] / whole) * total;
    const heirRoom = sum(shown.flatMap((i, k) => (heirs.includes(i) ? given(k) : [])));
    // What is hidden keeps its weight unless that would leave the terminals next to nothing
    // (they are dragged small): then it shrinks too, so the panel comes back at a sane size.
    const kept = Math.min(spare, heirRoom / 2);
    const scale = (heirRoom - kept) / heirRoom;
    const weights = node.weights.map((w, i) => (shown.includes(i) || spare === 0 ? w : (w * kept) / spare));
    shown.forEach((i, k) => {
      weights[i] = heirs.includes(i) ? given(k) * scale : given(k);
    });
    return { ...node, children, weights };
  };
  return fit(layout);
}

/** The path to the row split that has `id` as a child of its own, null when no row does. */
function rowOf(node: Layout, id: string, path: number[] = []): number[] | null {
  if (typeof node === "string") return null;
  if (node.dir === "row" && node.children.includes(id)) return path;
  for (const [i, child] of node.children.entries()) {
    const found = rowOf(child, id, [...path, i]);
    if (found) return found;
  }
  return null;
}

/**
 * `layout` with the pane `id` `width` wide (a fraction of the tab, the room of `arrange`). When it
 * is a child of a row (where a column such as the snippets opens), the room comes from the other
 * tiles of that row in proportion, so a row of terminals stays even and the chat keeps its size;
 * otherwise the divider on its left moves (`moveDivider`). No other tile gets narrower than
 * `min`. Unchanged when the pane is not shown.
 */
export function withWidth(
  layout: Layout,
  hidden: ReadonlySet<string>,
  id: string,
  width: number,
  min: number,
): Layout {
  const EPS = 1e-6;
  const { panes, dividers } = arrange(layout, hidden);
  const rect = panes.find((p) => p.id === id)?.rect;
  if (!rect) return layout;
  const path = rowOf(layout, id);
  if (path) {
    let row = layout as Split;
    for (const i of path) row = row.children[i] as Split;
    // The width of the row on screen: the pane's shares are of it.
    const xs = panes.filter((p) => leaves(row).includes(p.id)).map((p) => p.rect);
    const span = Math.max(...xs.map((r) => r.x + r.w)) - Math.min(...xs.map((r) => r.x));
    return update(layout, path, (split) => fitIn(split, hidden, id, width / span, min / span));
  }
  // The divider along the whole left edge of the pane (the outermost one, if splits are nested).
  const left = dividers
    .filter(
      (d) =>
        d.dir === "row" &&
        Math.abs(d.at - rect.x) < EPS &&
        d.parent.y <= rect.y + EPS &&
        d.parent.y + d.parent.h >= rect.y + rect.h - EPS,
    )
    .sort((a, b) => b.parent.h - a.parent.h)[0];
  return left ? moveDivider(layout, hidden, left, rect.w - width, min) : layout;
}

/** The row `split` with its child `id` taking `share` of it, from the other tiles in proportion. */
function fitIn(split: Split, hidden: ReadonlySet<string>, id: string, share: number, min: number): Split {
  const { children, weights } = split;
  const i = children.indexOf(id);
  const visible = children.map((_, k) => k).filter((k) => leaves(children[k]).some((l) => !hidden.has(l)));
  // As in `arrange`: the room of what is hidden goes to the tiles (`heirs`), the pane among them.
  const heirs = visible.filter((k) => !leaves(children[k]).every(isPanel));
  const others = heirs.filter((k) => k !== i);
  if (others.length === 0) return split;
  const total = sum(weights);
  const room = sum(heirs.map((k) => weights[k]));
  const grow = (room + total - sum(visible.map((k) => weights[k]))) / room;
  // What the tiles have of the row together, less what the others must keep of it.
  const wanted = Math.min(share, (room * grow) / total - min * others.length);
  if (wanted <= 0) return split;
  const mine = (wanted * total) / grow;
  const scale = (room - mine) / (room - weights[i]);
  return { ...split, weights: weights.map((w, k) => (k === i ? mine : others.includes(k) ? w * scale : w)) };
}

/** How many panes lie one after another along `dir` under `node`. */
function span(node: Layout, dir: Split["dir"]): number {
  if (typeof node === "string") return 1;
  const spans = node.children.map((c) => span(c, dir));
  return node.dir === dir ? sum(spans) : Math.max(...spans);
}

/** A child holding two columns of panes gets the room of two. */
const even = (split: Split): Split => ({
  ...split,
  weights: split.children.map((c) => span(c, split.dir)),
});

/** Give the panes of the split at `path` equal room again. */
export function equalize(layout: Layout, path: number[]): Layout {
  return update(layout, path, even);
}

/** Equal room in every split: the arrangement stays, the dragged sizes go. */
export function equalizeAll(layout: Layout): Layout {
  if (typeof layout === "string") return layout;
  return even({ ...layout, children: layout.children.map(equalizeAll) });
}
