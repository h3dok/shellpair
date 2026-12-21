"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError, type User } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace-store";

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api<User>("/auth/me/"),
    retry: (count, err) => !(err instanceof ApiError && err.status === 403) && count < 2,
  });
}

export function useNeedsSetup() {
  return useQuery({
    queryKey: ["needs-setup"],
    queryFn: () => api<{ needs_setup: boolean }>("/auth/setup/").then((r) => r.needs_setup),
  });
}

export function useSetup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (creds: { username: string; password: string }) =>
      api<User>("/auth/setup/", { method: "POST", body: JSON.stringify(creds) }),
    onSuccess: (user) => {
      qc.setQueryData(["me"], user);
      qc.setQueryData(["needs-setup"], false);
    },
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (creds: { username: string; password: string }) =>
      api<User>("/auth/login/", { method: "POST", body: JSON.stringify(creds) }),
    onSuccess: (user) => qc.setQueryData(["me"], user),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/auth/logout/", { method: "POST" }),
    onSuccess: () => {
      qc.clear();
      // Open tabs, the selected group and the like belong to the user who just left.
      useWorkspace.setState({ tabs: [], activeId: null, settingsOpen: false, groupId: null });
    },
  });
}
