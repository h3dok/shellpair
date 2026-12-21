/**
 * The backend's WebSocket URL for `path` (`/ws/...`). Next cannot proxy sockets. Behind the reverse
 * proxy (Caddy, the page is on a standard port) `/ws/` is on the page's own origin; otherwise
 * (`next dev` on :3000, a VPN address) the backend is port 8000 of the same host.
 */
export function wsUrl(path: string): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const base =
    process.env.NEXT_PUBLIC_WS_URL ??
    (location.port ? `${scheme}://${location.hostname}:8000` : `${scheme}://${location.host}`);
  return base + path;
}
