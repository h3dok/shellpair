import { create } from "zustand";

import { useIsMobile } from "@/hooks/use-mobile";
import { createJSONStorage, persist } from "zustand/middleware";

import {
  type Layout,
  type Place,
  AGENT,
  SNIPPETS,
  isBrowserLeaf,
  isNoteLeaf,
  isPanel,
  noteLeaf,
  noteOf,
  place,
  reconcile,
  rename,
} from "@/lib/terminal-layout";

/**
 * A terminal of a tab is named by its host: `"7"` is the first terminal on host 7, the one the
 * agent of the tab types into; `"7:2"`, `"7:3"` … are more terminals on the same host. The
 * backend gives the keys out (`lib/panes.ts`).
 */
export const terminalKey = (hostId: number, n = 1) => (n > 1 ? `${hostId}:${n}` : `${hostId}`);
export const hostOf = (key: string) => Number(key.split(":")[0]);
/** 1 for the first terminal on a host, 2… for the others. */
export const ordinalOf = (key: string) => Number(key.split(":")[1] ?? 1);

/** A file on a host open as a pane: `file:<host id>:<absolute path>`. */
export const fileLeaf = (hostId: number, path: string) => `file:${hostId}:${path}`;
export const isFileLeaf = (id: string) => id.startsWith("file:");
export const fileOf = (leaf: string) => {
  const rest = leaf.slice("file:".length);
  const at = rest.indexOf(":");
  return { hostId: Number(rest.slice(0, at)), path: rest.slice(at + 1) };
};
const isTerminal = (pane: string) => /^\d+(:\d+)?$/.test(pane);

/**
 * A workspace tab is a backend agent session (its id is the session id), and everything in it is
 * a pane: terminals, notes, files of hosts, the file browser, the agent chat. WHAT is open is the
 * backend's (`AgentSession.panes`: every device shows the same tab, and the agent can open a
 * pane); this is the copy the components render, replaced by `applyPanes` whenever the backend's
 * list changes. Which tabs are open is per device (localStorage).
 */
export type SessionTab = {
  /** Backend AgentSession id. */
  id: string;
  /** The chat was shown in this tab: it stays mounted (and keeps its state) for the life of the tab. */
  agentOpen: boolean;
  /** The chat is not a pane now; the conversation keeps running in the background. */
  agentHidden: boolean;
  /** File browsers (SFTP) open as panes (`isBrowserLeaf` ids). */
  browsers?: string[];
  /** The snippets pane is open (`SNIPPETS`): its buttons type into `activeTerminal`. */
  snippets?: boolean;
  /**
   * How the panes are arranged. Missing = the automatic arrangement (`reconcile` without a tree).
   * Stored with the session (`lib/layouts.ts`).
   */
  layout?: Layout;
  /** Notes open as panes (paths). */
  notes?: string[];
  /** Files of hosts open as panes (`fileLeaf` ids). */
  files?: string[];
  /**
   * Panes the operator keeps to themselves (pane ids): the agent is not told about them, does not
   * read them and never types into them.
   */
  hidden?: string[];
  /** Notes and files given to the agent without being open in the tab (`noteLeaf`/`fileLeaf` ids). */
  attached?: string[];
  /** Open terminals, by key. */
  terminals: string[];
  activeTerminal: string | null;
  /**
   * The tab shows one pane at a time, picked from a list in the session bar, instead of all of
   * them side by side (`useOnePane`: always so on a small screen). Per tab and per device.
   */
  onePane?: boolean;
  /** The pane shown while the tab shows one pane at a time; read it with `focusOf`. */
  focused?: string;
  /** The saved layout this tab was opened from or last saved as (its name). */
  savedAs?: string;
};

const under = (path: string, prefix: string) => path === prefix || path.startsWith(`${prefix}/`);

/** `activeId` while the settings tab (a singleton, always the last tab) is in front. */
export const SETTINGS_TAB = "settings";

export type SidebarView = "hosts" | "notes" | "history";
/** The switch over the notes tree: the top folders `snippets/` and `agent/`, or everything else. */
export type NotesScope = "notes" | "snippets" | "agent";

type WorkspaceState = {
  /** Width in px of the file tree in Settings → Workspace (null = the default). */
  treeWidth: number | null;
  setTreeWidth: (px: number) => void;
  /** Width in px the snippets pane was last dragged to (null = the default): it opens at it. */
  snippetsWidth: number | null;
  setSnippetsWidth: (px: number) => void;
  /** Width in px of the tree in the file browser while its editor is open (null = the default). */
  sftpTreeWidth: number | null;
  setSftpTreeWidth: (px: number) => void;
  /** Width in px of the left sidebar (null = the default). */
  sidebarWidth: number | null;
  setSidebarWidth: (px: number | null) => void;
  /** What the sidebar shows: the hosts of a group, the user's notes, or the session history. */
  sidebarView: SidebarView;
  setSidebarView: (view: SidebarView) => void;
  /** What the notes view of the sidebar shows (not persisted). */
  notesScope: NotesScope;
  setNotesScope: (scope: NotesScope) => void;
  groupId: number | null;
  setGroup: (id: number | null) => void;
  /** Folders the user collapsed in the sidebar tree (open by default). */
  collapsedFolders: number[];
  setFolderOpen: (id: number, open: boolean) => void;
  /** Replace the whole set of collapsed folders: all of them, or none (expand all). */
  setCollapsedFolders: (ids: number[]) => void;
  /** Folders collapsed in the snippets pane, by their path under `snippets/`. */
  collapsedSnippetFolders: string[];
  setCollapsedSnippetFolders: (paths: string[]) => void;
  /** The snippets pane shows its top folders as tabs instead of one list; `snippetsTab` is the open one. */
  snippetsAsTabs: boolean;
  setSnippetsAsTabs: (on: boolean) => void;
  snippetsTab: string;
  setSnippetsTab: (path: string) => void;

  tabs: SessionTab[];
  /** The user's settings tab is open (not a session: it has no backend counterpart). */
  settingsOpen: boolean;
  openSettings: () => void;
  closeSettings: () => void;
  /** File panes with unsaved text, by pane id (not persisted: the text does not survive a reload). */
  dirtyFiles: Record<string, true>;
  setFileDirty: (id: string, dirty: boolean) => void;
  /** `from` (a note or a folder of notes) was renamed or moved to `to`: its leaves follow. */
  moveNotes: (from: string, to: string) => void;
  activeId: string | null;
  /** Show the tab of a session, opening it with these panes when it has none yet. */
  openTab: (id: string, panes?: string[], init?: { layout?: Layout; savedAs?: string }) => void;
  /** The backend's list of what is open in the tab (`AgentSession.panes`). */
  applyPanes: (tabId: string, panes: string[], hidden?: string[], attached?: string[]) => void;
  setSavedAs: (tabId: string, name: string) => void;
  closeTab: (id: string) => void;
  setActive: (id: string) => void;
  setLayout: (tabId: string, layout: Layout | undefined) => void;
  /** Put a pane that is open next to another one. */
  movePane: (tabId: string, id: string, where: Place) => void;
  setActiveTerminal: (tabId: string, key: string) => void;
  setOnePane: (tabId: string, on: boolean) => void;
  /** The pane to show while the tab shows one pane at a time. */
  setFocused: (tabId: string, pane: string) => void;

  /** Tabs where typing in one terminal goes to all of them. Not stored: it is off after a reload. */
  broadcast: Record<string, true>;
  setBroadcast: (tabId: string, on: boolean) => void;
  /** The session tab whose layout is being saved: the dialog asking for a name (not persisted). */
  savingLayout: string | null;
  setSavingLayout: (tabId: string | null) => void;
  /** The tab with a working agent that the operator is asked about before it closes (not persisted). */
  closingTab: string | null;
  setClosingTab: (tabId: string | null) => void;
  /** The question the app's confirm dialog asks now (`askConfirm`; not persisted). */
  confirming: Confirming | null;
  setConfirming: (ask: Confirming | null) => void;
};

/** A yes/no question for the confirm dialog; `answer` is called once, true for the confirm button. */
export type Confirming = {
  title: string;
  description: string;
  confirmLabel: string;
  answer: (yes: boolean) => void;
};

/**
 * The tiles of a tab: its terminals, notes, files, file browsers and snippets, as leaves of the
 * layout.
 */
export const tilesOf = (
  t: Pick<SessionTab, "terminals" | "notes" | "files" | "browsers" | "snippets">,
) => [
  ...t.terminals,
  ...(t.notes ?? []).map(noteLeaf),
  ...(t.files ?? []),
  ...(t.browsers ?? []),
  ...(t.snippets ? [SNIPPETS] : []),
];

/** What is open in the tab, as the backend names it (see `apps/agent/panes.py`). */
export const panesOf = (t: SessionTab) => [
  ...tilesOf(t),
  ...(t.agentOpen && !t.agentHidden ? [AGENT] : []),
];

/**
 * The pane a tab shows while it shows one pane at a time: the one picked, else the terminal last
 * used, else the first pane (null for a tab with nothing open).
 */
export function focusOf(t: SessionTab): string | null {
  const panes = panesOf(t);
  if (t.focused !== undefined && panes.includes(t.focused)) return t.focused;
  return t.activeTerminal ?? panes[0] ?? null;
}

/**
 * `t` showing exactly `panes`; an arrangement the operator made keeps its shape. A pane that
 * comes (opened by the agent or on another device) is shown when the tab shows one pane at a
 * time, but not over the chat: the operator reading or writing to the agent stays there.
 */
function withPanes(t: SessionTab, panes: string[]): SessionTab {
  const before = panesOf(t);
  const added = panes.filter((p) => !before.includes(p)).at(-1);
  // A new tab starts at its default (`focusOf`).
  const focused =
    before.length > 0 && added !== undefined && focusOf(t) !== AGENT ? added : t.focused;
  const terminals = panes.filter(isTerminal);
  const shown = panes.includes(AGENT);
  const next: SessionTab = {
    ...t,
    terminals,
    notes: panes.filter(isNoteLeaf).map(noteOf),
    files: panes.filter(isFileLeaf),
    browsers: panes.filter(isBrowserLeaf),
    snippets: panes.includes(SNIPPETS),
    agentOpen: t.agentOpen || shown,
    agentHidden: !shown,
    activeTerminal:
      t.activeTerminal !== null && terminals.includes(t.activeTerminal)
        ? t.activeTerminal
        : (terminals.at(-1) ?? null),
    focused,
  };
  return { ...next, layout: t.layout === undefined ? undefined : reconcile(t.layout, tilesOf(next)) };
}

/** Tab ids in the order the tab bar shows them: sessions, then settings. */
const tabOrder = (s: Pick<WorkspaceState, "tabs" | "settingsOpen">) => [
  ...s.tabs.map((t) => t.id),
  ...(s.settingsOpen ? [SETTINGS_TAB] : []),
];

/** The tab to show once `id` is closed: the one before it, or the next when it was the first. */
function neighbour(before: string[], id: string): string | null {
  const rest = before.filter((x) => x !== id);
  const idx = before.indexOf(id);
  return rest[Math.max(0, idx - 1)] ?? null;
}

const patchTab = (tabs: SessionTab[], id: string, fn: (t: SessionTab) => SessionTab) =>
  tabs.map((t) => (t.id === id ? fn(t) : t));

const blank = (id: string): SessionTab => ({
  id,
  agentOpen: false,
  agentHidden: true,
  terminals: [],
  activeTerminal: null,
});

export const useWorkspace = create<WorkspaceState>()(
  persist(
    (set) => ({
      treeWidth: null,
      setTreeWidth: (treeWidth) => set((s) => (s.treeWidth === treeWidth ? s : { treeWidth })),
      snippetsWidth: null,
      setSnippetsWidth: (snippetsWidth) =>
        set((s) => (s.snippetsWidth === snippetsWidth ? s : { snippetsWidth })),
      sftpTreeWidth: null,
      setSftpTreeWidth: (sftpTreeWidth) =>
        set((s) => (s.sftpTreeWidth === sftpTreeWidth ? s : { sftpTreeWidth })),
      sidebarWidth: null,
      setSidebarWidth: (sidebarWidth) =>
        set((s) => (s.sidebarWidth === sidebarWidth ? s : { sidebarWidth })),
      sidebarView: "hosts",
      setSidebarView: (sidebarView) => set({ sidebarView }),
      notesScope: "notes",
      setNotesScope: (notesScope) => set({ notesScope }),
      groupId: null,
      setGroup: (groupId) => set({ groupId }),
      collapsedFolders: [],
      setCollapsedFolders: (collapsedFolders) => set({ collapsedFolders }),
      setFolderOpen: (id, open) =>
        set((s) => ({
          collapsedFolders: open
            ? s.collapsedFolders.filter((f) => f !== id)
            : s.collapsedFolders.includes(id)
              ? s.collapsedFolders
              : [...s.collapsedFolders, id],
        })),

      collapsedSnippetFolders: [],
      setCollapsedSnippetFolders: (collapsedSnippetFolders) => set({ collapsedSnippetFolders }),
      snippetsAsTabs: true,
      setSnippetsAsTabs: (snippetsAsTabs) => set({ snippetsAsTabs }),
      snippetsTab: "",
      setSnippetsTab: (snippetsTab) => set({ snippetsTab }),

      tabs: [],
      settingsOpen: false,
      openSettings: () => set({ settingsOpen: true, activeId: SETTINGS_TAB }),
      closeSettings: () =>
        set((s) => ({
          settingsOpen: false,
          activeId:
            s.activeId === SETTINGS_TAB ? neighbour(tabOrder(s), SETTINGS_TAB) : s.activeId,
        })),
      dirtyFiles: {},
      setFileDirty: (id, dirty) =>
        set((s) => {
          if (Boolean(s.dirtyFiles[id]) === dirty) return s;
          const dirtyFiles = { ...s.dirtyFiles };
          if (dirty) dirtyFiles[id] = true;
          else delete dirtyFiles[id];
          return { dirtyFiles };
        }),
      moveNotes: (from, to) =>
        set((s) => {
          const moved = (p: string) => (under(p, from) ? to + p.slice(from.length) : p);
          return {
            tabs: s.tabs.map((t) => {
              const paths = (t.notes ?? []).filter((p) => under(p, from));
              if (paths.length === 0) return t;
              const layout = paths.reduce<Layout | undefined>(
                (l, p) => (l === undefined ? l : rename(l, noteLeaf(p), noteLeaf(moved(p)))),
                t.layout,
              );
              return { ...t, notes: [...new Set(t.notes!.map(moved))], layout };
            }),
          };
        }),
      activeId: null,
      // Opening a session that already has a tab just brings that tab to the front.
      openTab: (id, panes = [], init = {}) =>
        set((s) => {
          if (s.tabs.some((t) => t.id === id)) return { activeId: id };
          const tab = withPanes({ ...blank(id), layout: init.layout, savedAs: init.savedAs }, panes);
          return { tabs: [...s.tabs, tab], activeId: id };
        }),
      applyPanes: (tabId, panes, hidden = [], attached = []) =>
        set((s) => {
          const tab = s.tabs.find((t) => t.id === tabId);
          if (!tab) return s;
          const same = (a: string[], b: string[]) => a.join("\n") === b.join("\n");
          if (
            same(panesOf(tab), panes) &&
            same(tab.hidden ?? [], hidden) &&
            same(tab.attached ?? [], attached)
          ) {
            return s;
          }
          return {
            tabs: patchTab(s.tabs, tabId, (t) => ({ ...withPanes(t, panes), hidden, attached })),
          };
        }),
      setSavedAs: (tabId, savedAs) =>
        set((s) => ({ tabs: patchTab(s.tabs, tabId, (t) => ({ ...t, savedAs })) })),
      closeTab: (id) =>
        set((s) => {
          const tabs = s.tabs.filter((t) => t.id !== id);
          const fallback = neighbour(tabOrder(s), id);
          const activeId = s.activeId === id ? fallback : s.activeId;
          return { tabs, activeId };
        }),
      setActive: (id) => set({ activeId: id }),
      setLayout: (tabId, layout) =>
        set((s) => ({ tabs: patchTab(s.tabs, tabId, (t) => ({ ...t, layout })) })),
      movePane: (tabId, id, where) =>
        set((s) => ({
          tabs: patchTab(s.tabs, tabId, (t) => {
            if (where.target === id) return t;
            if (!isPanel(id) && !tilesOf(t).includes(id)) return t;
            const moved = { ...t, layout: place(reconcile(t.layout ?? null, tilesOf(t)), id, where) };
            return t.terminals.includes(id) ? { ...moved, activeTerminal: id } : moved;
          }),
        })),
      setActiveTerminal: (tabId, key) =>
        set((s) => ({
          tabs: patchTab(s.tabs, tabId, (t) =>
            t.activeTerminal === key ? t : { ...t, activeTerminal: key },
          ),
        })),
      setOnePane: (tabId, on) =>
        set((s) => ({ tabs: patchTab(s.tabs, tabId, (t) => ({ ...t, onePane: on })) })),
      setFocused: (tabId, pane) =>
        set((s) => ({
          tabs: patchTab(s.tabs, tabId, (t) => (t.focused === pane ? t : { ...t, focused: pane })),
        })),

      broadcast: {},
      setBroadcast: (tabId, on) =>
        set((s) => {
          const broadcast = { ...s.broadcast };
          if (on) broadcast[tabId] = true;
          else delete broadcast[tabId];
          return { broadcast };
        }),
      savingLayout: null,
      setSavingLayout: (savingLayout) => set({ savingLayout }),
      closingTab: null,
      setClosingTab: (closingTab) => set({ closingTab }),
      confirming: null,
      setConfirming: (confirming) => set({ confirming }),
    }),
    {
      name: "shellpair-workspace-v2",
      storage: createJSONStorage(() => localStorage),
      version: 2,
      // Before version 2 the browser held what was open in a tab, and files and notes had tabs
      // of their own. Now the backend holds it: only which sessions are open carries over.
      migrate: (stored, version) => {
        const state = stored as { tabs?: { id: string }[]; activeId?: string | null };
        if (version >= 2) return state;
        const tabs = (state.tabs ?? []).map((t) => blank(t.id));
        const open = tabs.some((t) => t.id === state.activeId) || state.activeId === SETTINGS_TAB;
        return { ...state, tabs, activeId: open ? state.activeId : (tabs[0]?.id ?? null) };
      },
      partialize: (s) => ({
        treeWidth: s.treeWidth,
        snippetsWidth: s.snippetsWidth,
        sftpTreeWidth: s.sftpTreeWidth,
        sidebarWidth: s.sidebarWidth,
        sidebarView: s.sidebarView,
        groupId: s.groupId,
        collapsedFolders: s.collapsedFolders,
        collapsedSnippetFolders: s.collapsedSnippetFolders,
        snippetsAsTabs: s.snippetsAsTabs,
        snippetsTab: s.snippetsTab,
        tabs: s.tabs,
        settingsOpen: s.settingsOpen,
        activeId: s.activeId,
      }),
    },
  ),
);

/** The tab shows one pane at a time: the operator's choice for it, and always on a small screen. */
export function useOnePane(tab: SessionTab): boolean {
  return useIsMobile() || !!tab.onePane;
}
