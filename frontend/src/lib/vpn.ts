"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";

/** An outgoing WireGuard tunnel: ShellPair is a client of a server and reaches the networks behind it. */
export type Tunnel = {
  id: number;
  name: string;
  enabled: boolean;
  /** Kernel interface on the backend, e.g. `wgc3`. */
  interface: string;
  /** Our public key: what the server lists as its peer. */
  public_key: string;
  addresses: string[];
  endpoint: string;
  /** Networks routed into the tunnel (the file's AllowedIPs). */
  allowed_ips: string[];
  /** The file had a PresharedKey. */
  has_preshared_key: boolean;
  /** IPv6 entries of the imported file that were left out; only in the answer to a save. */
  ignored: string[];
  created_at: string;
};

/** What the form sends: a name and the server's client `.conf`. A request without `config`
 * (the on/off switch) keeps the current one. */
export type TunnelInput = {
  id?: number;
  name?: string;
  enabled?: boolean;
  config?: string;
};

/**
 * up = handshake in the last 3 minutes; down = no answer from the server; pending = saved, not
 * brought up yet; unknown = the WireGuard agent is not running, so nobody can tell.
 */
export type TunnelState = "up" | "down" | "pending" | "error" | "disabled" | "unknown";

export type TunnelStatus = {
  id: number;
  state: TunnelState;
  error: string;
  /** Unix seconds; null = never. */
  latest_handshake: number | null;
  rx: number;
  tx: number;
};

export type PeerStatus = {
  id: number;
  /** up = connected; down = not connected (never, or the last handshake is old). */
  state: TunnelState;
  latest_handshake: number | null;
  /** Where the peer connects from, as the server sees it. */
  remote: string;
  rx: number;
  tx: number;
};

export type VpnStatus = {
  agent: {
    online: boolean;
    seen_at: string | null;
    error: string;
    /** Set = the rules that keep the far side out of the backend are not loaded, so the agent
     * keeps every tunnel down. */
    firewall_error: string;
  };
  tunnels: TunnelStatus[];
  /** null = the server is not set up. */
  server: { state: TunnelState; error: string } | null;
  peers: PeerStatus[];
};

const TUNNELS = ["vpn", "tunnels"];
const STATUS = ["vpn", "status"];

export function useTunnels() {
  return useQuery({ queryKey: TUNNELS, queryFn: () => api<Tunnel[]>("/vpn/tunnels/") });
}

/** Live state, polled: the agent reports every 10 s and reacts to a change within a few. */
export function useVpnStatus(enabled = true) {
  return useQuery({
    queryKey: STATUS,
    queryFn: () => api<VpnStatus>("/vpn/status/"),
    refetchInterval: 5000,
    enabled,
  });
}

/** The whole configuration of a connection, keys included, for the edit form. Asked for when
 * the form opens and dropped when it closes: it is in no list and not kept in the cache. */
export function useTunnelConfig(id: number | undefined) {
  return useQuery({
    queryKey: [...TUNNELS, id, "config"],
    queryFn: () => api<{ config: string }>(`/vpn/tunnels/${id}/config/`),
    enabled: id !== undefined,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useSaveTunnel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...data }: TunnelInput) =>
      api<Tunnel>(id ? `/vpn/tunnels/${id}/` : "/vpn/tunnels/", {
        method: id ? "PATCH" : "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: TUNNELS });
      qc.invalidateQueries({ queryKey: STATUS });
    },
  });
}

export function useDeleteTunnel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/vpn/tunnels/${id}/`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: TUNNELS }),
  });
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

/** "12 s ago", "4 min ago", "3 h ago", "2 d ago". */
export function formatAgo(unixSeconds: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round(now / 1000 - unixSeconds));
  if (seconds < 60) return `${seconds} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

// --- Incoming direction: ShellPair as a server, hosts and sites dial in ---------------------------

export type VpnServer = {
  enabled: boolean;
  /** The public name or address of this ShellPair, and the UDP port it listens on. */
  host: string;
  port: number;
  /** host:port, what peers dial. */
  endpoint: string;
  subnet: string;
  public_key: string;
  /** The server's own address inside the VPN. */
  address: string;
  peer_count: number;
};

/** A client of the server: a remote host, your laptop, anything; the name says which. */
export type Peer = {
  id: number;
  name: string;
  enabled: boolean;
  /** May open ShellPair's own interface through the VPN. Everything else only ShellPair starts. */
  ui_access: boolean;
  public_key: string;
  /** Its address inside the VPN. */
  address: string;
  /** The client's wg-quick file with its private key: only in the answer to a create or a
   * rotate, ShellPair does not keep the key. */
  config: string | null;
  created_at: string;
};

export type PeerInput = { id?: number; name?: string; enabled?: boolean; ui_access?: boolean };

const SERVER = ["vpn", "server"];
const PEERS = ["vpn", "peers"];

export function useVpnServer() {
  return useQuery({ queryKey: SERVER, queryFn: () => api<VpnServer | null>("/vpn/server/") });
}

export function useSaveVpnServer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: Partial<Pick<VpnServer, "enabled" | "host" | "port" | "subnet">>) =>
      api<VpnServer>("/vpn/server/", { method: "PUT", body: JSON.stringify(data) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vpn"] }),
  });
}

export function usePeers() {
  return useQuery({ queryKey: PEERS, queryFn: () => api<Peer[]>("/vpn/peers/") });
}

export function useSavePeer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...data }: PeerInput) =>
      api<Peer>(id ? `/vpn/peers/${id}/` : "/vpn/peers/", {
        method: id ? "PATCH" : "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vpn"] }),
  });
}

export function useDeletePeer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/vpn/peers/${id}/`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vpn"] }),
  });
}

/** New keys: the old configuration stops working, the answer carries the new one, once. */
export function useRotatePeer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<Peer>(`/vpn/peers/${id}/rotate/`, { method: "POST", body: "{}" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vpn"] }),
  });
}

/** Shell lines that install a peer configuration on a Linux machine with systemd. */
export function installCommands(config: string): string {
  return [
    "# needs wireguard-tools (Debian/Ubuntu: apt install wireguard-tools)",
    "sudo install -m 600 /dev/stdin /etc/wireguard/shellpair.conf <<'EOF'",
    config.trimEnd(),
    "EOF",
    "sudo systemctl enable --now wg-quick@shellpair",
  ].join("\n");
}
