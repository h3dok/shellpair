import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";

export type Runbook = { name: string; title: string; description: string };

export type RunbookGroup = {
  label: string;
  /** The MCP server the group's runbooks work through ("" = none). */
  mcp: string;
  /** False when that server is not connected: the runbooks cannot run yet. */
  connected: boolean;
  runbooks: Runbook[];
};

/** The runbooks the chat offers after a `/` (ours and the operator's), read when the menu opens. */
export function useRunbooks(enabled: boolean) {
  return useQuery({
    queryKey: ["runbooks"],
    queryFn: () => api<{ groups: RunbookGroup[] }>("/agent/runbooks/"),
    enabled,
    staleTime: 0,
  });
}
