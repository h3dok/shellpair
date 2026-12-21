"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  ChevronRight,
  List,
  ListChevronsDownUp,
  ListChevronsUpDown,
  PanelTop,
  Pencil,
  RefreshCw,
  X,
  Zap,
} from "lucide-react";
import { useEffect, useState } from "react";

import { runInTerminal } from "@/components/terminal/terminal-view";
import { Button } from "@/components/ui/button";
import { Suggestion } from "@/components/ui/suggestion";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from "@/components/ui/empty";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { useSidebar } from "@/components/ui/sidebar";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PanelHeader, SidebarSearch } from "@/components/workspace/panel-header";
import { errorText } from "@/lib/agent-files";
import { useNotesTree } from "@/lib/notes";
import { useSessionTabs } from "@/lib/sessions";
import {
  SNIPPETS_DIR,
  type Snippet,
  type SnippetFolder,
  filterSnippets,
  snippetCount,
  snippetFolderPaths,
  snippetText,
  snippetTree,
  useSnippetPreview,
  useSnippetSearch,
} from "@/lib/snippets";
import { useWorkspace } from "@/lib/workspace-store";
import { cn } from "cn";

/** Lines of a snippet its preview shows. */
const PREVIEW_LINES = 15;

/**
 * The operator's snippets as a pane of the tab: a collapsible block per folder of `snippets/` in
 * the notes (nested as the folders are), a button per file. A click types the file into the terminal chosen last in the tab
 * (`activeTerminal`, the one with the marked header) and presses Enter; Shift+click types it
 * without Enter. With "type in all" on it goes to every terminal of the tab. Hovering a button
 * shows the text it types. The search box keeps the snippets whose name, folder or text has
 * what is typed, with their folders open; the button beside it collapses or expands all folders.
 * The other button beside it switches the view: one list, or the top folders as tabs under the
 * search (what is loose in `snippets/` is the "other" tab) with the open tab's contents below.
 * Reload in the header reads the snippets again (changed elsewhere: another device, the agent). The pencil in a preview opens that snippet in a new tab to edit it.
 * Nothing here talks to the agent.
 */
export function SnippetsPane({
  tabId,
  target,
  targetName,
  dragHandle,
  onClose,
}: {
  tabId: string;
  /** The terminal a click types into; null while the tab has none. */
  target: string | null;
  targetName: string;
  dragHandle: React.Ref<HTMLDivElement>;
  onClose: () => void;
}) {
  const tree = useNotesTree();
  const root = snippetTree(tree.data?.nodes);
  const count = snippetCount(root);
  const collapsed = useWorkspace((s) => s.collapsedSnippetFolders);
  const asTabs = useWorkspace((s) => s.snippetsAsTabs);
  const savedTab = useWorkspace((s) => s.snippetsTab);
  const toAll = useWorkspace((s) => Boolean(s.broadcast[tabId]));
  const {
    setSidebarView,
    setNotesScope,
    setCollapsedSnippetFolders,
    setSnippetsAsTabs,
    setSnippetsTab,
  } = useWorkspace();
  const sidebar = useSidebar();
  const [error, setError] = useState("");
  const qc = useQueryClient();
  const { openNoteTab } = useSessionTabs();

  /** Read the folders, the files and the previews again. */
  const reload = () => {
    void tree.refetch();
    void qc.invalidateQueries({ queryKey: ["notes", "snippet"] });
    void qc.invalidateQueries({ queryKey: ["notes", "search", SNIPPETS_DIR] });
  };

  /** A snippet in a tab of its own, as a note: edited there, saved to the same file. */
  const editSnippet = (snippet: Snippet) =>
    void openNoteTab(snippet.path).catch((e) => setError(errorText(e)));

  // The search: names and folders are matched here at once, the text by the server.
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setQ(typed.trim()), 250);
    return () => clearTimeout(t);
  }, [typed]);
  const found = useSnippetSearch(q);
  const needle = typed.trim().toLowerCase();
  const inText = new Set(
    q.length >= 2 && found.data ? [...found.data.files, ...found.data.matches.map((m) => m.path)] : [],
  );
  const shown = filterSnippets(
    root,
    (snippet, folder) =>
      !needle ||
      snippet.label.toLowerCase().includes(needle) ||
      folder.toLowerCase().includes(needle) ||
      inText.has(snippet.path),
  );

  // Tabs view: a tab per top folder that has a match (and "" for the loose ones). The open one is
  // the saved one if it is still there, else the first.
  const tabPaths = [...shown.folders.map((f) => f.path), ...(shown.snippets.length ? [""] : [])];
  const activeTab = tabPaths.includes(savedTab) ? savedTab : (tabPaths[0] ?? "");
  const inTab = (folder: SnippetFolder) =>
    activeTab ? (folder.folders.find((f) => f.path === activeTab) ?? folder) : { ...folder, folders: [] };
  const content = asTabs ? inTab(shown) : shown;
  // The folders the collapse button acts on: all of them, or those of the open tab.
  const folders = snippetFolderPaths(asTabs ? inTab(root) : root);
  const allCollapsed = folders.every((path) => collapsed.includes(path));

  /** The snippets folder in the sidebar, where they are made and edited. */
  const edit = () => {
    setNotesScope("snippets");
    setSidebarView("notes");
    sidebar.setOpen(true);
  };

  const run = async (snippet: Snippet, enter: boolean) => {
    if (!target) return;
    try {
      const text = await snippetText(snippet.path);
      setError(runInTerminal(tabId, target, text, enter) ? "" : `${targetName} is not connected.`);
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PanelHeader ref={dragHandle} title="Drag to move the snippets" className="cursor-grab">
        <Zap className="shrink-0" />
        <span>Snippets</span>
        <span className="truncate text-muted-foreground">
          {!target ? "no terminal" : toAll ? "→ all terminals" : `→ ${targetName}`}
        </span>
        <span className="ml-auto" />
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Reload the snippets"
          title="Reload the snippets"
          disabled={tree.isFetching}
          onClick={reload}
        >
          <RefreshCw className={cn(tree.isFetching && "animate-spin")} />
        </Button>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Edit the snippets"
          title="Edit the snippets (Notes → Snippets in the sidebar)"
          onClick={edit}
        >
          <Pencil />
        </Button>
        <Button size="icon-sm" variant="ghost" aria-label="Close the snippets" onClick={onClose}>
          <X />
        </Button>
      </PanelHeader>
      {error && (
        <div role="alert" className="flex shrink-0 items-center gap-2 border-b px-3 py-1 text-xs text-destructive">
          <span className="min-w-0 flex-1 truncate">{error}</span>
          <Button size="icon-sm" variant="ghost" aria-label="Dismiss" onClick={() => setError("")}>
            <X />
          </Button>
        </div>
      )}
      {tree.isError && <p className="p-3 text-xs text-destructive">Failed to load the snippets.</p>}
      {tree.data && count === 0 && (
        <Empty className="flex-1">
          <EmptyHeader>
            <EmptyTitle>No snippets yet</EmptyTitle>
            <EmptyDescription>
              Put commands and scripts in Notes → Snippets: a folder is a block here, a file is a
              button that types it into the terminal.
            </EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Button size="sm" variant="outline" onClick={edit}>
              <Pencil /> Open Snippets
            </Button>
          </EmptyContent>
        </Empty>
      )}
      {count > 0 && (
        <>
          <div className="pt-2">
            <SidebarSearch
              value={typed}
              onValueChange={setTyped}
              placeholder="Search snippets…"
              aria-label="Search the snippets by name or text"
            >
              {folders.length > 0 && (
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={allCollapsed ? "Expand all" : "Collapse all"}
                  title={allCollapsed ? "Expand all" : "Collapse all"}
                  disabled={Boolean(needle)}
                  onClick={() =>
                    setCollapsedSnippetFolders(
                      allCollapsed
                        ? collapsed.filter((path) => !folders.includes(path))
                        : [...new Set([...collapsed, ...folders])],
                    )
                  }
                >
                  {allCollapsed ? <ListChevronsUpDown /> : <ListChevronsDownUp />}
                </Button>
              )}
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={asTabs ? "Show all snippets in one list" : "Show the top folders as tabs"}
                title={asTabs ? "Show all snippets in one list" : "Show the top folders as tabs"}
                onClick={() => setSnippetsAsTabs(!asTabs)}
              >
                {asTabs ? <List /> : <PanelTop />}
              </Button>
            </SidebarSearch>
          </div>
          {asTabs && tabPaths.length > 0 && (
            <Tabs value={activeTab} onValueChange={(v) => setSnippetsTab(String(v))} className="shrink-0 px-2 pb-1">
              <TabsList className="w-full flex-wrap justify-start group-data-horizontal/tabs:h-auto">
                {tabPaths.map((path) => (
                  <TabsTrigger key={path} value={path} className="h-6 flex-none">
                    {path || "other"}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          )}
          <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto px-2 pt-1 pb-3">
            {snippetCount(shown) === 0 && (
              <p className="px-0.5 text-xs text-muted-foreground">No snippet matches.</p>
            )}
            <FolderContents
              folder={content}
              searching={Boolean(needle)}
              button={(snippet) => (
                <SnippetButton
                  key={snippet.path}
                  snippet={snippet}
                  disabled={!target}
                  onRun={(enter) => void run(snippet, enter)}
                  onEdit={() => editSnippet(snippet)}
                />
              )}
            />
          </div>
          {target && (
            <p className="shrink-0 border-t px-2.5 py-1.5 text-xs text-muted-foreground">
              Click runs a snippet, Shift+click types it without Enter.
            </p>
          )}
        </>
      )}
    </div>
  );
}

/** What is in a folder: its folders, then the buttons of its files. */
function FolderContents({
  folder,
  searching,
  button,
}: {
  folder: SnippetFolder;
  /** A search shows what it found: every folder is open, and what was collapsed stays so. */
  searching: boolean;
  button: (snippet: Snippet) => React.ReactNode;
}) {
  return (
    <>
      {folder.folders.map((child) => (
        <FolderBlock key={child.path} folder={child} searching={searching} button={button} />
      ))}
      {folder.snippets.length > 0 && (
        <div className="flex flex-wrap gap-1 py-0.5">{folder.snippets.map(button)}</div>
      )}
    </>
  );
}

/** A folder of snippets: its name opens and closes it; closed, it says how many are inside. */
function FolderBlock({
  folder,
  searching,
  button,
}: {
  folder: SnippetFolder;
  searching: boolean;
  button: (snippet: Snippet) => React.ReactNode;
}) {
  const collapsed = useWorkspace((s) => s.collapsedSnippetFolders.includes(folder.path));
  const setCollapsed = useWorkspace((s) => s.setCollapsedSnippetFolders);
  const open = searching || !collapsed;
  const toggle = (next: boolean) => {
    if (searching) return;
    const others = useWorkspace
      .getState()
      .collapsedSnippetFolders.filter((path) => path !== folder.path);
    setCollapsed(next ? others : [...others, folder.path]);
  };
  return (
    <Collapsible open={open} onOpenChange={toggle} className="shrink-0">
      <CollapsibleTrigger
        render={
          <Button
            variant="ghost"
            className="w-full justify-start px-1 font-medium text-foreground/70 hover:bg-transparent aria-expanded:bg-transparent aria-expanded:text-foreground/70 aria-expanded:hover:text-foreground dark:hover:bg-transparent"
          />
        }
      >
        <ChevronRight className="transition-transform group-data-panel-open/button:rotate-90" />
        <span className="truncate">{folder.name}</span>
        {!open && <span className="ml-auto tabular-nums">{snippetCount(folder)}</span>}
      </CollapsibleTrigger>
      <CollapsibleContent className="ml-3 flex flex-col gap-1 border-l pb-1.5 pl-2.5">
        <FolderContents folder={folder} searching={searching} button={button} />
      </CollapsibleContent>
    </Collapsible>
  );
}

/**
 * One snippet: a click runs it, Shift+click types it without Enter, hovering shows its text with
 * a pencil that opens it for editing.
 */
function SnippetButton({
  snippet,
  disabled,
  onRun,
  onEdit,
}: {
  snippet: Snippet;
  disabled: boolean;
  onRun: (enter: boolean) => void;
  onEdit: () => void;
}) {
  const [open, setOpen] = useState(false);
  const preview = useSnippetPreview(snippet.path, open);
  const lines = preview.data?.replace(/\s+$/, "").split("\n");
  return (
    <HoverCard open={open} onOpenChange={setOpen}>
      <HoverCardTrigger
        delay={500}
        render={
          <Suggestion disabled={disabled} onClick={(e) => onRun(!e.shiftKey)} />
        }
      >
        {snippet.label}
      </HoverCardTrigger>
      <HoverCardContent
        side="bottom"
        align="start"
        className="relative w-max max-w-[min(24rem,80vw)] pr-10"
      >
        <Button
          size="icon-xs"
          variant="ghost"
          className="absolute top-1.5 right-1.5"
          aria-label={`Edit ${snippet.label}`}
          title="Edit in a new tab"
          onClick={() => {
            setOpen(false);
            onEdit();
          }}
        >
          <Pencil />
        </Button>
        {preview.isError ? (
          <span className="text-xs text-destructive">{errorText(preview.error)}</span>
        ) : (
          <pre className="overflow-hidden font-mono text-xs whitespace-pre-wrap break-all">
            {lines ? lines.slice(0, PREVIEW_LINES).join("\n") : "…"}
            {lines && lines.length > PREVIEW_LINES && `\n… ${lines.length - PREVIEW_LINES} more lines`}
          </pre>
        )}
      </HoverCardContent>
    </HoverCard>
  );
}
