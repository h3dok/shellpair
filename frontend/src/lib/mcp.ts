"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, httpStatus } from "@/lib/api";

export type McpServer = {
  id: number;
  name: string;
  /** What the server is for, in the operator's words: the agent reads it before loading the server. */
  description: string;
  url: string;
  enabled: boolean;
  /** Tools of this server the user turned off. */
  disabled_tools: string[];
  /** Header values are write-only: the API says only which names are set. */
  headers: { name: string; has_value: boolean }[];
  created_at: string;
  updated_at: string;
};

/** What the form sends. `headers`: a blank value keeps the stored one, a missing name removes it. */
export type McpServerInput = {
  id?: number;
  name: string;
  /** Left out = unchanged. */
  description?: string;
  url: string;
  enabled: boolean;
  /** Tools the agent does not get. Left out = unchanged. */
  disabled_tools?: string[];
  /** Left out = the stored headers stay as they are. */
  headers?: Record<string, string>;
};

export type McpTool = { name: string; description: string };

export type McpTestResult = {
  ok: boolean;
  message: string;
  tools: McpTool[];
  server: { name: string | null; version: string | null } | null;
};

const KEY = ["agent", "mcp-servers"];

export function useMcpServers() {
  return useQuery({ queryKey: KEY, queryFn: () => api<McpServer[]>("/agent/mcp-servers/") });
}

export function useSaveMcpServer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: McpServerInput) =>
      api<McpServer>(data.id ? `/agent/mcp-servers/${data.id}/` : "/agent/mcp-servers/", {
        method: data.id ? "PATCH" : "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

export function useDeleteMcpServer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/agent/mcp-servers/${id}/`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}

/** Connect with what is in the form (not yet saved); `id` lets blank header values use the stored ones. */
export const testMcpServer = (data: { id?: number; url: string; headers: Record<string, string> }) =>
  api<McpTestResult>("/agent/mcp-servers/test/", { method: "POST", body: JSON.stringify(data) });

/** Connect to a saved server and list its tools (what the server offers right now). */
export function useMcpTools(id: number) {
  return useQuery({
    queryKey: [...KEY, id, "tools"],
    queryFn: () =>
      api<McpTestResult>(`/agent/mcp-servers/${id}/test/`, { method: "POST", body: "{}" }),
    staleTime: 30_000,
    retry: false,
  });
}

/** What a failed request means to the operator: a status the backend answered with, or no answer. */
export function describeError(error: unknown): string {
  const status = httpStatus(error);
  if (status === undefined) return "The backend did not answer. Check that it is running and try again.";
  if (status >= 500) return `The backend failed (HTTP ${status}). Its log has the details.`;
  if (status === 401 || status === 403) return "You are signed out. Sign in again.";
  return `The backend refused the request (HTTP ${status}).`;
}
