"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";

/** The running version and the newer release, if there is one (`backend/config/updates.py`). */
export type Update = {
  /** Empty in the dev stack. */
  version: string;
  /** The tag of the newer release, or "". */
  available: string;
  release_url: string;
  /** The host watches for the button; without it the update is `./upgrade.sh` by hand. */
  can_update: boolean;
  state: "idle" | "running" | "failed";
  /** The end of the log of a failed update. */
  log: string;
  running_agents: number;
};

const KEY = ["update"];

export function useUpdate() {
  return useQuery({
    queryKey: KEY,
    queryFn: () => api<Update>("/update/"),
    retry: false,
    staleTime: 60_000,
    // The backend asks for new releases every 3 hours. While it updates it goes away for a
    // moment: the last answer stays, so this keeps asking until the new version replies.
    refetchInterval: ({ state }) => (state.data?.state === "running" ? 3000 : 3_600_000),
  });
}

export function useStartUpdate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api<Update>("/update/", { method: "POST" }),
    onSuccess: (update) => qc.setQueryData(KEY, update),
  });
}
