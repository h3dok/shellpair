"use client";

import { useQueryClient } from "@tanstack/react-query";
import { History, Trash2 } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SidebarGroupLabel } from "@/components/ui/sidebar";
import { Spinner } from "@/components/ui/spinner";
import { SidebarPanelHeader, SidebarSearch } from "@/components/workspace/panel-header";
import { type RunState, type SessionSummary, sessionsApi, useSessions } from "@/lib/agent";
import { errorText } from "@/lib/agent-files";
import { askConfirm } from "@/lib/confirm";
import { useSessionTabs } from "@/lib/sessions";
import { useWorkspace } from "@/lib/workspace-store";

/** What the agent of a session is doing, in front of its hosts in the list. */
const RUN_LABEL: Record<RunState, string> = {
  idle: "",
  running: "working · ",
  waiting: "waiting for you · ",
  interrupted: "interrupted · ",
};

/** The day groups of the list, by the device's clock: each starts this many days before today. */
const PERIODS = [
  { label: "Today", daysAgo: 0 },
  { label: "Yesterday", daysAgo: 1 },
  { label: "Last 7 days", daysAgo: 6 },
];

function periodOf(updatedAt: string, now = new Date()): string {
  const at = new Date(updatedAt);
  // Calendar days, not spans of 24 hours: a day with a clock change is longer or shorter.
  const since = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - days);
  return PERIODS.find((p) => at >= since(p.daysAgo))?.label ?? "Older";
}

/** The last row of the list while there is more: asks for it when it scrolls into view. */
function LoadMore({ onVisible }: { onVisible: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) onVisible();
    });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [onVisible]);
  return (
    <div ref={ref} className="flex justify-center py-2">
      <Spinner />
    </div>
  );
}

/**
 * The session history, a view of the sidebar: search past sessions (title, conversation, host
 * names) and reopen one to continue with the agent where it stopped. The tab comes back with
 * what was open in it; terminals connect anew.
 */
export function SessionHistory() {
  const qc = useQueryClient();
  const { resumeSession } = useSessionTabs();
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [error, setError] = useState("");

  // Debounce so each keystroke does not hit the search endpoint.
  useEffect(() => {
    const t = setTimeout(() => setQ(text), 250);
    return () => clearTimeout(t);
  }, [text]);

  const sessions = useSessions({ q, hasMessages: true });
  const { fetchNextPage, isFetching } = sessions;
  // A session updated between two pages moves them: it must not show twice.
  const list = sessions.data && [
    ...new Map(sessions.data.pages.flatMap((page) => page.results).map((s) => [s.id, s])).values(),
  ];
  // Nothing while a fetch is going: asking then would cancel it.
  const loadMore = useCallback(() => {
    if (!isFetching) void fetchNextPage();
  }, [isFetching, fetchNextPage]);

  const resume = (s: SessionSummary) => {
    setError("");
    resumeSession(s).catch((e) => setError(errorText(e)));
  };
  const remove = async (s: SessionSummary) => {
    const sure = await askConfirm({
      title: `Delete ${s.title || "Untitled"}?`,
      description: "The conversation is deleted for good. If its tab is open, it closes.",
      confirmLabel: "Delete",
    });
    if (!sure) return;
    await sessionsApi.remove(s.id);
    useWorkspace.getState().closeTab(s.id);
    qc.invalidateQueries({ queryKey: ["sessions"] });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col text-sm">
      {/* A name only, but a button's size and font, like the names of the other views. */}
      <SidebarPanelHeader>
        <div className="flex items-center gap-1.5 px-2.5 text-sm">
          <History />
          Session history
        </div>
      </SidebarPanelHeader>
      <SidebarSearch
        value={text}
        onValueChange={setText}
        placeholder="Search…"
        aria-label="Search sessions"
      />
      {error && <p className="px-3 py-1.5 text-xs text-destructive">{error}</p>}
      {/* The scrollbar lies over the list and shows only while it is scrolled or pointed at. */}
      <ScrollArea className="min-h-0 flex-1 px-1 [&_[data-slot=scroll-area-scrollbar]]:opacity-0 [&_[data-slot=scroll-area-scrollbar]]:transition-opacity [&_[data-slot=scroll-area-scrollbar][data-hovering]]:opacity-100 [&_[data-slot=scroll-area-scrollbar][data-scrolling]]:opacity-100">
        {list?.length === 0 && (
          <p className="px-1 py-2 text-muted-foreground">
            {q ? "No sessions match." : "No sessions yet."}
          </p>
        )}
        {list?.map((s, i) => (
          <Fragment key={s.id}>
            {(i === 0 || periodOf(list[i - 1].updated_at) !== periodOf(s.updated_at)) && (
              <SidebarGroupLabel>{periodOf(s.updated_at)}</SidebarGroupLabel>
            )}
            <div className="flex items-center gap-1 rounded-md hover:bg-sidebar-accent">
              <button
                type="button"
                title={s.title || "Untitled"}
                onClick={() => resume(s)}
                className="flex min-w-0 flex-1 flex-col items-start px-2 py-1.5 text-left"
              >
                <span className="w-full truncate">{s.title || "Untitled"}</span>
                <span className="w-full truncate text-xs text-muted-foreground">
                  {RUN_LABEL[s.run_state]}
                  {s.host_names.join(", ") || "no hosts"} · {new Date(s.updated_at).toLocaleString()}
                </span>
              </button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={`Delete ${s.title || "session"}`}
                title="Delete session"
                className="text-muted-foreground"
                onClick={() => void remove(s)}
              >
                <Trash2 />
              </Button>
            </div>
          </Fragment>
        ))}
        {/* A failed page is not asked for again by itself. */}
        {sessions.isFetchNextPageError ? (
          <Button size="xs" variant="ghost" className="w-full" onClick={() => void fetchNextPage()}>
            Could not load more. Try again
          </Button>
        ) : (
          sessions.hasNextPage && !sessions.isPlaceholderData && <LoadMore onVisible={loadMore} />
        )}
      </ScrollArea>
    </div>
  );
}
