"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { UIMessage } from "ai";

import type { PlanStepView } from "@/components/chat/tool-views";
import { api, httpStatus } from "@/lib/api";
import type { LayoutData } from "@/lib/layouts";

/**
 * Where the agent of a session stands. The run is the backend's and goes on without a browser:
 * `waiting` = it ended asking the operator (an approval), `interrupted` = it failed or the
 * backend restarted in the middle of it (what it did is kept).
 */
export type RunState = "idle" | "running" | "waiting" | "interrupted";

/** A workspace tab on the backend: hosts + the agent conversation about them. */
export type SessionSummary = {
  id: string;
  group: number | null;
  title: string;
  host_ids: number[];
  host_names: string[];
  message_count: number;
  run_state: RunState;
  /** Blank model = the user's last choice (an old session); blank effort = the model's default. */
  model: string;
  effort: string;
  /** Token use so far; empty until the agent has answered once. */
  usage: SessionUsage;
  created_at: string;
  updated_at: string;
};

/**
 * `context_tokens` is what the conversation takes in the model's context window now; the rest
 * adds up over the session (`input_tokens` includes the cache reads and writes).
 */
export type SessionUsage = {
  context_tokens?: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  requests?: number;
};

export type SessionDetail = SessionSummary & {
  /** How the tab was arranged (the history list does not carry it): see `lib/layouts.ts`. */
  layout?: Partial<LayoutData>;
  /** The conversation as the backend holds it, the message of a run in progress included. */
  ui_messages: UIMessage[];
  /** What is open in the tab (`lib/panes.ts`); the backend's list, the same on every device. */
  panes: string[];
  /** The panes hidden from the agent. */
  hidden_panes: string[];
  /** Notes and files given to the agent without being open in the tab. */
  attached: string[];
  /** Why the last run was interrupted. */
  run_error: string;
  /** Messages sent while the agent works that the run has not taken yet. */
  queued: string[];
  /** The agent's plan (read-only; the agent keeps it with `update_plan`). */
  plan: PlanStepView[];
};

export type SessionFilters = { q?: string; hasMessages?: boolean };

const SESSIONS_PAGE = 50;

/** The sessions, newest first, a page at a time (`fetchNextPage`). */
export function useSessions(filters: SessionFilters = {}) {
  const params = new URLSearchParams();
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  if (filters.hasMessages) params.set("has_messages", "1");
  params.set("limit", String(SESSIONS_PAGE));
  const query = params.toString();
  return useInfiniteQuery({
    queryKey: ["sessions", "list", query],
    queryFn: ({ pageParam }) =>
      api<{ next: string | null; results: SessionSummary[] }>(
        `/agent/sessions/?${query}&offset=${pageParam}`,
      ),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.next ? pages.length * SESSIONS_PAGE : undefined),
    placeholderData: (previous) => previous,
  });
}

export function useSession(id: string) {
  return useQuery({
    queryKey: ["sessions", "detail", id],
    queryFn: () => api<SessionDetail>(`/agent/sessions/${id}/`),
    staleTime: Infinity,
    // A restart or network blip must not leave the tab broken forever; a missing session will
    // not come back, so give up on 403/404 at once.
    retry: (count, err) => ![403, 404].includes(httpStatus(err) ?? 0) && count < 4,
  });
}

/**
 * What the chat's picker offers: the models of every provider that is set up in Settings. The id
 * has the provider in front (`openai:gpt-5.5`, `local:qwen3:8b`); a bare id is a Claude model.
 */
export type CatalogModel = {
  id: string;
  label: string;
  /** Effort levels the model accepts; empty = it has no effort control. */
  efforts: string[];
  /** The newest model of its family (Opus, Sonnet, ...); the others are "older". Absent = latest. */
  latest?: boolean;
  /** Input tokens the model accepts; absent when the provider does not say. */
  context_window?: number | null;
};
export type Catalog = {
  efforts: string[];
  models: CatalogModel[];
  /** What a new session starts with: the model and effort picked last ("" = the model's default). */
  default: { model: string; effort: string };
  /** Whether any provider is set up (Settings → Models). */
  auth: { configured: boolean };
  /** Which provider did not give its models, or "". */
  error: string;
};

/**
 * Loaded once per page load: the server keeps the list for a day and re-reads it when the API
 * key changes (`refresh` asks the providers again).
 */
export function useCatalog() {
  return useQuery({
    queryKey: ["agent", "catalog"],
    queryFn: () => catalogApi(),
    staleTime: Infinity,
  });
}

export type SessionPatch = {
  layout?: LayoutData;
  title?: string;
  host_ids?: number[];
  model?: string;
  effort?: string;
};

export const catalogApi = (refresh = false) =>
  api<Catalog>(`/agent/catalog/${refresh ? "?refresh=1" : ""}`);

export const sessionsApi = {
  /** The server starts the session with the model and effort the user picked last. */
  create: (data: { id: string; group: number | null; host_ids: number[]; panes?: string[] }) =>
    api<SessionSummary>("/agent/sessions/", { method: "POST", body: JSON.stringify(data) }),
  update: (id: string, data: SessionPatch) =>
    api<SessionSummary>(`/agent/sessions/${id}/`, { method: "PATCH", body: JSON.stringify(data) }),
  remove: (id: string) => api<void>(`/agent/sessions/${id}/`, { method: "DELETE" }),
  /** The tab was closed here: the agent is stopped and the terminals are closed. */
  tabClosed: (id: string) => api<void>(`/agent/sessions/${id}/closed/`, { method: "POST" }),
  /** Closing a tab that never got a message should not leave an empty entry behind. */
  discardIfEmpty: (id: string) =>
    api<void>(`/agent/sessions/${id}/?only_if_empty=1`, { method: "DELETE" }),
};

export function useUpdateSession(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: SessionPatch) => sessionsApi.update(id, patch),
    onSuccess: (summary) => {
      // The summary has everything but the messages; merge it instead of refetching them.
      qc.setQueryData<SessionDetail>(["sessions", "detail", id], (old) =>
        old ? { ...old, ...summary } : old,
      );
      qc.invalidateQueries({ queryKey: ["sessions", "list"] });
    },
  });
}

/** The user's API keys: write-only, the server answers with a hint (last characters). */
const KEY_PATH = { anthropic: "api-key", openai: "openai-key" };
export type KeyProvider = keyof typeof KEY_PATH;
export type ApiKeyState = { configured: boolean; hint: string; updated_at: string | null };

export function useApiKey(provider: KeyProvider) {
  return useQuery({
    queryKey: ["agent", "api-key", provider],
    queryFn: () => api<ApiKeyState>(`/agent/${KEY_PATH[provider]}/`),
  });
}

/** Save (a string) or remove (null) the key; the chat's "no key" hint follows via the catalog. */
export function useSetApiKey(provider: KeyProvider) {
  const path = `/agent/${KEY_PATH[provider]}/`;
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (apiKey: string | null) =>
      apiKey === null
        ? api<ApiKeyState>(path, { method: "DELETE" })
        : api<ApiKeyState>(path, {
            method: "PUT",
            body: JSON.stringify({ api_key: apiKey }),
          }),
    onSuccess: (state) => {
      qc.setQueryData(["agent", "api-key", provider], state);
      qc.invalidateQueries({ queryKey: ["agent", "catalog"] });
    },
  });
}

/**
 * The server with an OpenAI-compatible API (Ollama, OpenRouter): its address, "" when there is none,
 * and a hint of its key (write-only, "" when it has none).
 */
export type LocalModels = { url: string; key_hint: string };

export function useLocalModels() {
  return useQuery({
    queryKey: ["agent", "local-models"],
    queryFn: () => api<LocalModels>("/agent/local-models/"),
  });
}

export function useSetLocalModels() {
  const qc = useQueryClient();
  return useMutation({
    /** Without `api_key` the saved key stays (it is dropped with a new address), "" removes it. */
    mutationFn: (data: { url: string; api_key?: string }) =>
      api<LocalModels>("/agent/local-models/", { method: "PUT", body: JSON.stringify(data) }),
    onSuccess: (state) => {
      qc.setQueryData(["agent", "local-models"], state);
      qc.invalidateQueries({ queryKey: ["agent", "catalog"] });
    },
  });
}

/** The ChatGPT sign-in: OpenAI models on the operator's plan instead of an API key. */
export type ChatGptState = { signed_in: boolean };

export function useChatGpt() {
  return useQuery({
    queryKey: ["agent", "chatgpt"],
    queryFn: () => api<ChatGptState>("/agent/chatgpt/"),
  });
}

/** Begin a sign-in: answers the address to open in the browser. */
export function useStartChatGpt() {
  return useMutation({
    mutationFn: () => api<{ url: string }>("/agent/chatgpt/", { method: "POST" }),
  });
}

/** Complete the sign-in with the address the browser ended on, or sign out (null). */
export function useSetChatGpt() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (address: string | null) =>
      address === null
        ? api<ChatGptState>("/agent/chatgpt/", { method: "DELETE" })
        : api<ChatGptState>("/agent/chatgpt/", { method: "PUT", body: JSON.stringify({ address }) }),
    onSuccess: (state) => {
      qc.setQueryData(["agent", "chatgpt"], state);
      qc.invalidateQueries({ queryKey: ["agent", "catalog"] });
    },
  });
}
