"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";

import { type SessionDetail, sessionsApi } from "@/lib/agent";
import { api } from "@/lib/api";
import { hostsQuery } from "@/lib/inventory";
import {
  type Layout,
  AGENT,
  browserHost,
  isBrowserLeaf,
  noteLeaf,
} from "@/lib/terminal-layout";
import {
  type SessionTab,
  fileOf,
  hostOf,
  isFileLeaf,
  panesOf,
  useWorkspace,
} from "@/lib/workspace-store";
import { newId } from "@/lib/utils";

/**
 * How a tab looks: what is open in it (`panes`), the arrangement of the panes (`layout`) and,
 * for a layout saved under a name, the hosts of its session. Nothing of the conversation or of a
 * terminal's output is in it. The backend stores it as it is: with the session
 * (`AgentSession.layout`, where only the arrangement matters: the panes are the session's own
 * list) and as a saved layout.
 */
export type LayoutData = {
  hosts: number[];
  panes: string[];
  layout?: Layout;
  /** Layouts saved before a tab had panes: terminals, notes and the two panels apart. */
  terminals?: string[];
  notes?: string[];
  agentOpen?: boolean;
  agentHidden?: boolean;
};
export type SavedLayout = { id: number; name: string; data: Partial<LayoutData>; updated_at: string };

/** The panes a stored layout opens. */
export const panesOfSaved = (data: Partial<LayoutData>): string[] =>
  data.panes ?? [
    ...(data.terminals ?? []),
    ...(data.notes ?? []).map(noteLeaf),
    ...(data.agentOpen && !data.agentHidden ? [AGENT] : []),
  ];

const KEY = ["layouts"];

export const snapshot = (tab: SessionTab, session: SessionDetail): LayoutData => ({
  hosts: session.host_ids,
  panes: panesOf(tab),
  layout: tab.layout,
});

export function useLayouts() {
  return useQuery({ queryKey: KEY, queryFn: () => api<SavedLayout[]>("/agent/layouts/") });
}

/** Save under a name; a name the user already has replaces that layout. */
export function useSaveLayout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; data: LayoutData }) =>
      api<SavedLayout>("/agent/layouts/", { method: "POST", body: JSON.stringify(body) }),
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

/** A taken name is refused. Tabs saved under the old name follow, so saving them again finds it. */
export function useRenameLayout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ layout, name }: { layout: SavedLayout; name: string }) =>
      api<SavedLayout>(`/agent/layouts/${layout.id}/`, {
        method: "PATCH",
        body: JSON.stringify({ name }),
      }),
    onSuccess: (saved, { layout }) => {
      const { tabs, setSavedAs } = useWorkspace.getState();
      tabs.filter((t) => t.savedAs === layout.name).forEach((t) => setSavedAs(t.id, saved.name));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function useDeleteLayout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/agent/layouts/${id}/`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

/**
 * Open a layout: a new session with its hosts and panes (those whose host still exists) and an
 * empty conversation, in a tab arranged as it was saved. Terminals connect anew.
 */
export function useOpenLayout() {
  const qc = useQueryClient();
  return useCallback(
    async ({ name, data }: SavedLayout) => {
      const known = new Set((await qc.fetchQuery(hostsQuery)).map((h) => h.id));
      const hostOfPane = (pane: string) =>
        isFileLeaf(pane)
          ? fileOf(pane).hostId
          : isBrowserLeaf(pane)
            ? browserHost(pane)
            : /^\d/.test(pane)
              ? hostOf(pane)
              : null;
      const panes = panesOfSaved(data).filter((pane) => {
        const host = hostOfPane(pane);
        return host === null || known.has(host);
      });
      const id = newId();
      await sessionsApi.create({
        id,
        group: useWorkspace.getState().groupId,
        host_ids: (data.hosts ?? []).filter((h) => known.has(h)),
        panes,
      });
      useWorkspace.getState().openTab(id, panes, { layout: data.layout, savedAs: name });
    },
    [qc],
  );
}

/**
 * Keeps the arrangement stored with the session (`AgentSession.layout`) as the tab is rearranged:
 * every device opens the tab the way it was left. It is saved a second after the last change,
 * and when the tab closes. The first look at a tab is taken as what the backend has: opening a
 * session (or reloading the page) saves nothing until the operator changes something.
 */
export function useSyncLayout(tab: SessionTab, session: SessionDetail | undefined) {
  const id = tab.id;
  const body = session ? JSON.stringify(snapshot(tab, session)) : null;
  const saved = useRef<string | null>(null);
  const pending = useRef<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    const wanted = pending.current;
    pending.current = null;
    if (wanted === null) return;
    saved.current = wanted;
    // A session that is gone (the tab closes after a delete) is not an error here.
    sessionsApi.update(id, { layout: JSON.parse(wanted) }).catch(() => undefined);
  }, [id]);

  useEffect(() => {
    if (body === null) return;
    if (saved.current === null) {
      saved.current = body;
      return;
    }
    clearTimeout(timer.current);
    if (body === saved.current) {
      pending.current = null;
      return;
    }
    pending.current = body;
    timer.current = setTimeout(flush, 1000);
  }, [body, flush]);

  useEffect(() => flush, [flush]);
}
