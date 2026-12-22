"use client";

import {
  Bot,
  ChevronsUpDown,
  FileCode,
  FolderTree,
  Keyboard,
  LayoutGrid,
  type LucideIcon,
  Maximize2,
  NotebookText,
  PanelRightClose,
  PanelRightOpen,
  Save,
  Terminal,
  X,
  Zap,
} from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";
import { cn } from "cn";

import { SessionChat } from "@/components/session/session-chat";
import { SessionPanes, dragAgent, fitSnippets } from "@/components/session/terminals";
import { SftpPanel } from "@/components/sftp/sftp-panel";
import { PanelHeader } from "@/components/workspace/panel-header";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useIsMobile } from "@/hooks/use-mobile";
import { httpStatus } from "@/lib/api";
import { type SessionDetail, useSession } from "@/lib/agent";
import { useSyncLayout } from "@/lib/layouts";
import { showPanes, usePanes } from "@/lib/panes";
import { useSessionEvents } from "@/lib/session-events";
import { useSessionTabs } from "@/lib/sessions";
import {
  AGENT,
  SNIPPETS,
  browserHost,
  equalizeAll,
  isBrowserLeaf,
  isNoteLeaf,
  noteOf,
  reconcile,
} from "@/lib/terminal-layout";
import {
  type SessionTab as TabState,
  fileOf,
  focusOf,
  hostOf,
  isFileLeaf,
  ordinalOf,
  panesOf,
  terminalKey,
  tilesOf,
  useOnePane,
  useWorkspace,
} from "@/lib/workspace-store";

/** Label of a tab: the session title, else its hosts. */
export function sessionLabel(session: { title: string; host_names: string[] } | undefined): string {
  if (!session) return "Session";
  return session.title || session.host_names.join(", ") || "New session";
}

/**
 * Content of one tab: everything in it is a pane of one arrangement (`SessionPanes`), and what
 * is open is the backend's list (`session.panes`): the tab shows it, also when another device or
 * the agent changed it. The chat has a switch in the session bar and stays mounted while it is not a pane, so a streaming answer is not lost.
 */
export function SessionTab({ tab }: { tab: TabState }) {
  const query = useSession(tab.id);
  const qc = useQueryClient();
  const panes = usePanes(tab.id);
  const { closeTab } = useSessionTabs();
  useFollowBackend(tab.id, query.data);
  useSyncLayout(tab, query.data);
  // A note may be open in other tabs and on other devices, and the agent edits notes too: a
  // tab that comes to the front reads its notes again (an editor with unsaved text keeps it and
  // meets the usual conflict at its next save).
  const active = useWorkspace((s) => s.activeId === tab.id);
  useEffect(() => {
    if (active) void qc.invalidateQueries({ queryKey: ["notes", "file"] });
  }, [active, qc]);
  // The tab hears about its session whether or not the chat is open.
  useSessionEvents(tab.id, (event) => {
    if (event.type === "panes") showPanes(qc, tab.id, event);
    // A (re)connect: what was open may have changed while this browser was away.
    else if (event.type === "state" || event.type === "hosts")
      void qc.invalidateQueries({ queryKey: ["sessions", "detail", tab.id] });
  });

  if (query.isPending) {
    return <Centered>Loading…</Centered>;
  }
  if (query.isError || !query.data) {
    const gone = httpStatus(query.error) === 404;
    return (
      <Centered>
        <div className="space-y-2">
          <p>{gone ? "This session no longer exists." : "Could not load this session."}</p>
          {gone ? (
            <Button size="xs" variant="outline" onClick={() => closeTab(tab.id)}>
              Close tab
            </Button>
          ) : (
            <Button size="xs" variant="outline" onClick={() => query.refetch()}>
              Retry
            </Button>
          )}
        </div>
      </Centered>
    );
  }
  const session = query.data;

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1">
        <SessionPanes
          tab={tab}
          session={session}
          browser={(id, dragHandle) => (
            <SftpPanel
              hostIds={session.host_ids}
              hostNames={session.host_names}
              openedOn={browserHost(id)}
              onClose={() => void panes.close(id)}
              dragHandle={dragHandle}
            />
          )}
          agent={
            tab.agentOpen && (
              // A size container: the composer's growth is capped as a share of this pane (cqh).
              <div className="flex h-full flex-col [container-type:size]">
                {/* Alone in the tab the chat needs no header of its own: there is nothing to move it
                    next to, and the session bar (in the tab strip) already has the switch that closes it. */}
                {panesOf(tab).length > 1 && (
                  <PanelHeader
                    ref={dragAgent}
                    title="Drag to move the agent chat"
                    className="cursor-grab"
                  >
                    <Bot className="shrink-0 text-agent" />
                    <span className="flex-1 text-agent">Agent</span>
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label="Close the agent chat"
                      title="Close the agent chat"
                      onClick={() => void panes.close(AGENT)}
                    >
                      <X />
                    </Button>
                  </PanelHeader>
                )}
                <AgentChat session={session} tabId={tab.id} />
              </div>
            )
          }
        />
      </div>
    </div>
  );
}

/**
 * The controls of the tab in front, in the tab strip (`TabArea`): the
 * arrangement (equal panes, save as a layout), the typing-in-all switch, the snippets switch and
 * the agent chat switch. The conditional ones come first, so the agent switch never moves.
 */
export function SessionBar({ tab, className }: { tab: TabState; className?: string }) {
  const session = useSession(tab.id).data;
  const panes = usePanes(tab.id);
  const shown = tab.agentOpen && !tab.agentHidden;
  const setLayout = useWorkspace((s) => s.setLayout);
  const setSavingLayout = useWorkspace((s) => s.setSavingLayout);
  const typingInAll = useWorkspace((s) => !!s.broadcast[tab.id]);
  const setBroadcast = useWorkspace((s) => s.setBroadcast);
  const chosen = !!tab.onePane;
  const setOnePane = useWorkspace((s) => s.setOnePane);
  const setFocused = useWorkspace((s) => s.setFocused);
  const mobile = useIsMobile();
  const onePane = useOnePane(tab);
  if (!session) return null;
  const many = panesOf(tab).length > 1;
  // Showing one pane at a time, the Agent switch first brings a chat that is open but not shown.
  const agentBehind = onePane && many && shown && focusOf(tab) !== AGENT;

  return (
    <div
      role="toolbar"
      aria-label="Session"
      className={cn("flex shrink-0 items-center gap-0.5 border-l px-1", className)}
    >
      {onePane && many && (
        // On a row of its own (a small screen) the list takes the room the buttons leave.
        <PanePicker tab={tab} hostNames={hostNamesOf(session)} wide={mobile} />
      )}
      {/* A small screen always shows one pane at a time: no switch there. */}
      {!mobile && (many || chosen) && (
        <Button
          size="icon-sm"
          variant={chosen ? "secondary" : "ghost"}
          aria-pressed={chosen}
          aria-label="One pane at a time"
          title={chosen ? "Show all panes of this tab side by side" : "This tab: one pane at a time, picked from a list"}
          onClick={() => setOnePane(tab.id, !chosen)}
        >
          <Maximize2 />
        </Button>
      )}
      {/* Arranging makes sense once there is more than one pane. */}
      {many && (
        <>
          {!onePane && (
            <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Make all panes equal"
            title="Make all panes equal"
            // Without a stored layout the automatic arrangement (unequal shares) is made equal.
            onClick={() => setLayout(tab.id, equalizeAll(reconcile(tab.layout ?? null, tilesOf(tab))))}
          >
            <LayoutGrid />
            </Button>
          )}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Save layout"
            title={tab.savedAs ? `Save layout (now "${tab.savedAs}")…` : "Save layout…"}
            onClick={() => setSavingLayout(tab.id)}
          >
            <Save />
          </Button>
        </>
      )}
      {(tab.terminals.length > 1 || typingInAll) && (
        <Button
          size="xs"
          variant={typingInAll ? "secondary" : "outline"}
          aria-pressed={typingInAll}
          aria-label="Type in all terminals"
          title="Type in all: what you type in one terminal of this tab goes to all of them"
          onClick={() => setBroadcast(tab.id, !typingInAll)}
        >
          <Terminal />
          <Keyboard />
        </Button>
      )}
      {/* The snippets type into a terminal of the tab: of use once there is one. */}
      {(tab.terminals.length > 0 || tab.snippets) && (
        <Button
          size="xs"
          variant={tab.snippets ? "secondary" : "outline"}
          aria-pressed={!!tab.snippets}
          title={
            tab.snippets
              ? "Hide the snippets"
              : "Snippets: your commands and scripts, a click types one into the chosen terminal"
          }
          onClick={() =>
            void (tab.snippets
              ? panes.close(SNIPPETS)
              : panes.open(SNIPPETS, undefined, () => fitSnippets(tab.id)))
          }
        >
          <Zap />
          Snippets
        </Button>
      )}
      <Button
        size="xs"
        variant={shown ? "secondary" : "outline"}
        aria-pressed={shown}
        title={agentBehind ? "Show the agent chat" : shown ? "Hide the agent chat" : "Show the agent chat"}
        onClick={() =>
          agentBehind
            ? setFocused(tab.id, AGENT)
            : void (shown ? panes.close(AGENT) : panes.open(AGENT))
        }
      >
        {shown ? <PanelRightClose /> : tab.agentOpen ? <PanelRightOpen /> : <Bot />}
        Agent
      </Button>
    </div>
  );
}

/** Host names of a session by host id. */
const hostNamesOf = (session: SessionDetail) =>
  new Map(session.host_ids.map((id, i) => [id, session.host_names[i]]));

/** The name and icon of a pane in the list of `PanePicker`. */
function paneLabel(pane: string, hostNames: Map<number, string>): { icon: LucideIcon; label: string } {
  const host = (id: number) => hostNames.get(id) ?? `host #${id}`;
  const nth = (key: string) => (ordinalOf(key) > 1 ? ` (${ordinalOf(key)})` : "");
  if (pane === AGENT) return { icon: Bot, label: "Agent" };
  if (pane === SNIPPETS) return { icon: Zap, label: "Snippets" };
  if (isNoteLeaf(pane)) return { icon: NotebookText, label: noteOf(pane).split("/").at(-1) ?? pane };
  if (isFileLeaf(pane)) {
    const { hostId, path } = fileOf(pane);
    return { icon: FileCode, label: `${path.split("/").at(-1)} on ${host(hostId)}` };
  }
  if (isBrowserLeaf(pane)) {
    const key = pane.slice("files:".length);
    return { icon: FolderTree, label: `Files on ${host(browserHost(pane))}${nth(key)}` };
  }
  return { icon: Terminal, label: host(hostOf(pane)) + nth(pane) };
}

/** The list of the tab's panes while it shows one pane at a time: the one picked is shown. */
function PanePicker({
  tab,
  hostNames,
  wide,
}: {
  tab: TabState;
  hostNames: Map<number, string>;
  wide?: boolean;
}) {
  const setFocused = useWorkspace((s) => s.setFocused);
  const focused = focusOf(tab);
  const current = focused ? paneLabel(focused, hostNames) : null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button
            size="xs"
            variant="outline"
            title="Pick the pane to show"
            className={wide ? "mr-auto min-w-0 flex-1 justify-start" : "max-w-48"}
          />
        }
      >
        {current && <current.icon />}
        <span className="truncate">{current?.label ?? "Panes"}</span>
        <ChevronsUpDown className="ml-auto text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-auto min-w-48 max-w-80">
        <DropdownMenuRadioGroup value={focused} onValueChange={(pane) => setFocused(tab.id, pane)}>
          {panesOf(tab).map((pane) => {
            const { icon: Icon, label } = paneLabel(pane, hostNames);
            return (
              <DropdownMenuRadioItem key={pane} value={pane} closeOnClick>
                <Icon />
                <span className="truncate">{label}</span>
              </DropdownMenuRadioItem>
            );
          })}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function AgentChat({ session, tabId }: { session: SessionDetail; tabId: string }) {
  const panes = usePanes(tabId);
  /** A host's chip in the chat: its first terminal, opened if it is not. */
  const onHostActivity = useCallback(
    (hostId: number) => {
      const key = terminalKey(hostId);
      const { tabs, setActiveTerminal, setFocused } = useWorkspace.getState();
      if (tabs.find((t) => t.id === tabId)?.terminals.includes(key)) {
        setActiveTerminal(tabId, key);
        setFocused(tabId, key);
      } else void panes.open(key);
    },
    [panes, tabId],
  );
  return <SessionChat session={session} onHostActivity={onHostActivity} />;
}

/**
 * The tab shows what the backend says is open in the session, whenever the session is read
 * (opening the tab, a reload, an event). The arrangement is taken from the backend once, when
 * the tab is first shown here: after that this device's changes are the ones being saved.
 */
function useFollowBackend(tabId: string, session: SessionDetail | undefined) {
  const applied = useRef(false);
  const panes = session?.panes;
  const hidden = session?.hidden_panes;
  const attached = session?.attached;
  const layout = session?.layout?.layout;
  useEffect(() => {
    if (panes === undefined) return;
    const store = useWorkspace.getState();
    if (!applied.current) {
      applied.current = true;
      if (layout !== undefined) store.setLayout(tabId, layout);
    }
    store.applyPanes(tabId, panes, hidden, attached);
  }, [tabId, panes, hidden, attached, layout]);
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center px-4 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}
