"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { type SessionDetail, type SessionSummary, sessionsApi } from "@/lib/agent";
import { api } from "@/lib/api";
import { panesOfSaved } from "@/lib/layouts";
import { openPane, requestCloseTab } from "@/lib/panes";
import { AGENT, noteLeaf } from "@/lib/terminal-layout";
import { fileLeaf, panesOf, terminalKey, useWorkspace } from "@/lib/workspace-store";
import { newId } from "@/lib/utils";

/**
 * Actions that create / open / close workspace tabs. Every tab is a backend session and what is
 * open in it is a list of panes: a console is a tab with one terminal, a note a tab with that
 * note, and anything else can be added to either.
 */
export function useSessionTabs() {
  const qc = useQueryClient();
  const openTab = useWorkspace((s) => s.openTab);

  /** A new session (it starts with the model the operator used last) and its tab. */
  const newTab = useCallback(
    async (panes: string[], hostIds: number[] = []) => {
      const id = newId();
      await sessionsApi.create({
        id,
        group: useWorkspace.getState().groupId,
        host_ids: hostIds,
        panes,
      });
      openTab(id, panes);
      return id;
    },
    [openTab],
  );

  /** Console to a host: a tab with its terminal. The agent is asked nothing until it is written to. */
  const openHostTab = useCallback((hostId: number) => newTab([terminalKey(hostId)]), [newTab]);

  /** Agent-first session: the chat is open and the agent may use these hosts. */
  const openAgentTab = useCallback(
    (hostIds: number[]) =>
      newTab([...(hostIds.length === 1 ? [terminalKey(hostIds[0])] : []), AGENT], hostIds),
    [newTab],
  );

  /**
   * A note: its own tab (the note alone), or a new one. A tab that shows it next to other panes
   * is not it: the note is in front of the operator there already, a click asks for more room.
   */
  const openNoteTab = useCallback(
    async (path: string) => {
      const { tabs, setActive } = useWorkspace.getState();
      const open = tabs.find((t) => panesOf(t).join() === noteLeaf(path));
      if (open) return setActive(open.id);
      await newTab([noteLeaf(path)]);
    },
    [newTab],
  );

  /** A file of a host in a tab of its own. */
  const openFileTab = useCallback(
    (hostId: number, path: string) => newTab([fileLeaf(hostId, path)]),
    [newTab],
  );

  /**
   * Reopen a session from the history: the conversation comes back and the tab shows what was
   * open in it, arranged as it was (terminals connect anew). A session with nothing open (one
   * from before the panes were stored) opens with the chat.
   */
  const resumeSession = useCallback(
    async (session: SessionSummary) => {
      // A tab that is already open keeps its live chat and its arrangement.
      if (useWorkspace.getState().tabs.some((t) => t.id === session.id)) return openTab(session.id);
      qc.removeQueries({ queryKey: ["sessions", "detail", session.id] });
      // Reading the session here also fills the cache the chat reads its messages from.
      const detail = await qc.fetchQuery({
        queryKey: ["sessions", "detail", session.id],
        queryFn: () => api<SessionDetail>(`/agent/sessions/${session.id}/`),
        staleTime: 0,
      });
      const panes = detail.panes.length > 0 ? detail.panes : panesOfSaved(detail.layout ?? {});
      openTab(session.id, panes, { layout: detail.layout?.layout });
      if (!panes.includes(AGENT)) await openPane(qc, session.id, AGENT);
    },
    [openTab, qc],
  );

  const closeTab = useCallback((id: string) => void requestCloseTab(qc, id), [qc]);

  return {
    openHostTab,
    openAgentTab,
    openNoteTab,
    openFileTab,
    resumeSession,
    closeTab,
  };
}
