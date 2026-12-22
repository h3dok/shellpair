"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  FileCode,
  FolderTree,
  History,
  LayoutGrid,
  type LucideIcon,
  NotebookText,
  Plus,
  Settings,
  SquareTerminal,
  Terminal,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/inventory/dialogs";
import { SessionBar, SessionTab, sessionLabel } from "@/components/session/session-tab";
import { Logo } from "@/components/logo";
import { SettingsTab } from "@/components/settings/settings-tab";
import { fileName } from "@/components/sftp/file-tab";
import { Button } from "@/components/ui/button";
import { useSidebar } from "@/components/ui/sidebar";
import { TopBar } from "@/components/workspace/top-bar";
import { type RunState, useSession } from "@/lib/agent";
import { askConfirm } from "@/lib/confirm";
import { closeSessionTab } from "@/lib/panes";
import { useSessionEvents } from "@/lib/session-events";
import { useSessionTabs } from "@/lib/sessions";
import {
  SETTINGS_TAB,
  type SessionTab as TabState,
  fileOf,
  useWorkspace,
} from "@/lib/workspace-store";
import { cn } from "cn";

/** A tab is a small tile on the canvas; the one in front has the background of the panes. */
const tabClass = (active: boolean) =>
  cn(
    "flex h-7 max-w-52 shrink-0 cursor-pointer items-center gap-1.5 rounded-md border border-transparent pr-0 pl-2 text-xs",
    active
      ? "border-border bg-background text-foreground"
      : "text-muted-foreground hover:text-foreground",
  );

/** The × of a tab: a ghost button's own hover is the fill of the tab in front. */
const tabClose = "hover:bg-foreground/10 dark:hover:bg-foreground/10";

/**
 * Dynamic tabs. Every tab is an agent session and shows panes (a console, a note or a file is a
 * tab with that one pane); Settings is the one tab that is not. All stay mounted so terminals
 * survive tab switching.
 */
export function TabArea() {
  const tabs = useWorkspace((s) => s.tabs);
  const activeId = useWorkspace((s) => s.activeId);
  const settingsOpen = useWorkspace((s) => s.settingsOpen);
  const setSidebarView = useWorkspace((s) => s.setSidebarView);
  const sidebar = useSidebar();
  const sidebarShown = sidebar.isMobile ? sidebar.openMobile : sidebar.open;
  const { openAgentTab } = useSessionTabs();
  const newTab = () => void openAgentTab([]);
  const strip = useEdgeScroll(activeId);
  const activeTab = tabs.find((t) => t.id === activeId);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <TopBar />
      <div className="flex h-8 shrink-0 items-stretch">
        <div
          ref={strip}
          role="tablist"
          aria-label="Open tabs"
          // No scrollbar: the strip moves by itself (see `useEdgeScroll`).
          className="flex min-w-0 flex-1 items-center gap-1 px-(--tile-gap) scrollbar-none overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {tabs.map((tab) => (
            <TabHeader
              key={tab.id}
              tab={tab}
              active={tab.id === activeId}
            />
          ))}
          {settingsOpen && <SettingsTabHeader active={activeId === SETTINGS_TAB} />}
          {/* Always the last one: a new tab with the agent chat; the rest is added in the tab. */}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="New tab"
            title="New tab with the agent (add hosts, notes and files to it)"
            // After the last tab; with more tabs than fit it stays at the end of the strip.
            className="sticky right-0 z-10 shrink-0 self-center bg-sidebar px-1"
            onClick={newTab}
          >
            <Plus />
          </Button>
        </div>
        {activeTab && !sidebar.isMobile && <SessionBar tab={activeTab} />}
        <CloseWorkingTab />
        <ConfirmHost />
      </div>
      {/* A small screen has no room for both on one row: the tab's controls get a row of their own. */}
      {activeTab && sidebar.isMobile && (
        <div className="flex h-8 shrink-0 items-stretch empty:hidden">
          <SessionBar tab={activeTab} className="flex-1 border-l-0" />
        </div>
      )}

      <div className="relative min-h-0 flex-1">
        {tabs.map((tab) => (
          <div
            key={tab.id}
            role="tabpanel"
            id={`panel-${tab.id}`}
            aria-labelledby={`tab-${tab.id}`}
            className={cn("absolute inset-0", tab.id !== activeId && "hidden")}
          >
            <SessionTab tab={tab} />
          </div>
        ))}
        {settingsOpen && (
          <div
            role="tabpanel"
            id={`panel-${SETTINGS_TAB}`}
            aria-labelledby={`tab-${SETTINGS_TAB}`}
            className={cn(
              "absolute inset-x-(--tile-gap) top-[calc(var(--tile-gap)/2)] bottom-(--tile-gap) overflow-hidden border bg-background max-md:border-x-0 md:rounded-lg",
              activeId !== SETTINGS_TAB && "hidden",
            )}
          >
            <SettingsTab />
          </div>
        )}
        {tabs.length === 0 && !settingsOpen && (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-4 text-center text-sm text-muted-foreground">
            <Logo className="size-10" />
            <p>Open a console from a host in the sidebar, or open a tab with the agent.</p>
            <div className="flex gap-2">
              <Button size="sm" variant="outline" onClick={newTab}>
                <Bot /> New tab with the agent
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setSidebarView("history");
                  if (!sidebarShown) sidebar.toggleSidebar();
                }}
              >
                <History /> History
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/** The one question before a close: the tab's agent is working, and closing stops it. */
function CloseWorkingTab() {
  const qc = useQueryClient();
  const tabId = useWorkspace((s) => s.closingTab);
  const setClosingTab = useWorkspace((s) => s.setClosingTab);
  if (tabId === null) return null;
  return (
    <ConfirmDialog
      title="Close this tab?"
      description="The agent is working. Closing the tab stops it and ends the SSH sessions of this tab. The chat stays in the history."
      confirmLabel="Stop and close"
      onConfirm={async () => closeSessionTab(qc, tabId)}
      onClose={() => setClosingTab(null)}
    />
  );
}

/** The question `askConfirm` asks (discard a draft, unsaved changes, replace files…). */
function ConfirmHost() {
  const ask = useWorkspace((s) => s.confirming);
  const setAsk = useWorkspace((s) => s.setConfirming);
  if (ask === null) return null;
  return (
    <ConfirmDialog
      key={ask.title + ask.description}
      title={ask.title}
      description={ask.description}
      confirmLabel={ask.confirmLabel}
      onConfirm={async () => ask.answer(true)}
      onClose={() => {
        ask.answer(false); // after a confirm this changes nothing: the answer is given
        if (useWorkspace.getState().confirming === ask) setAsk(null);
      }}
    />
  );
}

/** Within this many px of an end of the tab strip the pointer makes it scroll that way. */
const EDGE_ZONE = 48;
/** Px per frame at the very edge; slower further in. */
const EDGE_SPEED = 14;

/**
 * The tab strip has no scrollbar. With more tabs than fit it scrolls while the pointer is near
 * one of its ends (faster the closer), with the mouse wheel, and by itself to keep the tab in
 * front in view.
 */
function useEdgeScroll(activeId: string | null) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let frame = 0;
    let speed = 0;
    const step = () => {
      frame = 0;
      if (speed === 0) return;
      const before = el.scrollLeft;
      el.scrollLeft += speed;
      if (el.scrollLeft !== before) frame = requestAnimationFrame(step); // not at the end yet
    };
    const move = (e: PointerEvent) => {
      const box = el.getBoundingClientRect();
      const fromLeft = e.clientX - box.left;
      const fromRight = box.right - e.clientX;
      speed =
        fromLeft < EDGE_ZONE
          ? -Math.ceil(EDGE_SPEED * (1 - fromLeft / EDGE_ZONE))
          : fromRight < EDGE_ZONE
            ? Math.ceil(EDGE_SPEED * (1 - fromRight / EDGE_ZONE))
            : 0;
      if (speed !== 0 && frame === 0) frame = requestAnimationFrame(step);
    };
    const leave = () => {
      speed = 0;
    };
    // A wheel that scrolls down moves the strip sideways.
    const wheel = (e: WheelEvent) => {
      if (el.scrollWidth <= el.clientWidth || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      e.preventDefault();
      el.scrollLeft += e.deltaY;
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerleave", leave);
    el.addEventListener("wheel", wheel, { passive: false });
    return () => {
      cancelAnimationFrame(frame);
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerleave", leave);
      el.removeEventListener("wheel", wheel);
    };
  }, []);

  useEffect(() => {
    if (activeId === null) return;
    document.getElementById(`tab-${activeId}`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [activeId]);

  return ref;
}

function SettingsTabHeader({ active }: { active: boolean }) {
  const setActive = useWorkspace((s) => s.setActive);
  const closeSettings = useWorkspace((s) => s.closeSettings);

  return (
    <div
      role="tab"
      id={`tab-${SETTINGS_TAB}`}
      aria-selected={active}
      aria-controls={`panel-${SETTINGS_TAB}`}
      tabIndex={active ? 0 : -1}
      className={tabClass(active)}
      onClick={() => setActive(SETTINGS_TAB)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") setActive(SETTINGS_TAB);
      }}
    >
      <Settings className="size-4 shrink-0" />
      <span className="truncate">Settings</span>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        className={tabClose}
        aria-label="Close Settings"
        onClick={(e) => {
          e.stopPropagation();
          closeSettings();
        }}
      >
        <X />
      </Button>
    </div>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/**
 * What a tab holds, for its icon: one kind of pane (terminals, a note, a file, a file browser,
 * the chat) or a mix. The snippets go with the terminals and do not make it a mix.
 */
function tabKind(tab: TabState): { icon: LucideIcon; what: string } {
  const t = tab.terminals.length;
  const notes = tab.notes?.length ?? 0;
  const files = tab.files?.length ?? 0;
  const browsers = tab.browsers?.length ?? 0;
  const chat = tab.agentOpen && !tab.agentHidden;
  const parts = [
    t && plural(t, "terminal"),
    notes && plural(notes, "note"),
    files && plural(files, "file"),
    browsers && plural(browsers, "file browser"),
    chat && "chat",
  ].filter(Boolean);
  const what = parts.join(", ") || "empty";
  if (parts.length > 1) return { icon: LayoutGrid, what };
  if (t) return { icon: t === 1 ? Terminal : SquareTerminal, what };
  if (notes) return { icon: NotebookText, what };
  if (files) return { icon: FileCode, what };
  if (browsers) return { icon: FolderTree, what };
  return { icon: Bot, what };
}

function TabHeader({
  tab,
  active,
}: {
  tab: TabState;
  active: boolean;
}) {
  const setActive = useWorkspace((s) => s.setActive);
  const { closeTab } = useSessionTabs();
  const session = useSession(tab.id).data;
  // A tab without hosts is named by what it shows: its first note or file.
  const note = tab.notes?.[0];
  const file = tab.files?.[0];
  const label =
    session?.host_names.join(", ") ||
    (note !== undefined
      ? fileName(note)
      : file !== undefined
        ? fileName(fileOf(file).path)
        : sessionLabel(session));
  // Text in a file pane that is not saved would be lost with the tab.
  const unsaved = useWorkspace((s) => (tab.files ?? []).some((id) => s.dirtyFiles[id]));
  const { icon: Icon, what } = tabKind(tab);
  const [run, setRun] = useState<RunState | null>(null);
  useSessionEvents(tab.id, (event) => {
    if (event.type === "state") setRun(event.run_state);
    else if (event.type === "run") setRun(event.state);
  });
  const turn =
    run === "running" ? "the agent is working" : run === "waiting" ? "the agent waits for you" : null;

  return (
    <div
      role="tab"
      id={`tab-${tab.id}`}
      title={`${label}: ${what}${turn ? `; ${turn}` : ""}`}
      aria-selected={active}
      aria-controls={`panel-${tab.id}`}
      tabIndex={active ? 0 : -1}
      className={tabClass(active)}
      onClick={() => setActive(tab.id)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") setActive(tab.id);
      }}
    >
      {turn ? (
        // Whose turn it is, in place of the icon: the agent's cursor blinks while it works, the
        // operator's stands still while the agent waits for an answer.
        <span role="img" aria-label={turn} className="flex size-4 shrink-0 items-center justify-center">
          <span
            className={cn(
              "h-3.5 w-1.75 rounded-[1px]",
              run === "running" ? "bg-agent motion-safe:animate-cursor" : "bg-you",
            )}
          />
        </span>
      ) : (
        <Icon className="size-4 shrink-0" aria-hidden />
      )}
      <span className="truncate">{label}</span>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        className={tabClose}
        aria-label={`Close ${label}`}
        onClick={async (e) => {
          e.stopPropagation();
          if (
            unsaved &&
            !(await askConfirm({
              title: `Close ${label}?`,
              description: "A file in this tab has unsaved changes. They are lost when it closes.",
              confirmLabel: "Close",
            }))
          ) {
            return;
          }
          closeTab(tab.id);
        }}
      >
        <X />
      </Button>
    </div>
  );
}
