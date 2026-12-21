# VPN (WireGuard)

Details moved out of `AGENTS.md` (read when working in this area).

One instance is one trust zone, so VPN objects, like everything else, have no owner: tunnels are
routes of the one backend.
- **How a tunnel reaches the SSH code**: it does not. `net` (busybox, `sleep infinity`) owns a network
  namespace; `backend` and `wg` join it (`network_mode: service:net`). The agent in `wg`
  creates kernel WireGuard interfaces there, so for the backend a tunnel is a route and a host behind
  it is just an address in `Host.hostname`. Only `wg` has `NET_ADMIN`. The interfaces live in `net`'s
  namespace and survive restarts and rebuilds of the other three; if `net` itself is recreated, a
  plain `docker compose up -d` recreates the ones joined to it. Needs the host kernel's WireGuard
  module (Linux ≥ 5.6).
- `Tunnel` (`apps/vpn/models.py`): ShellPair as a **client** of somebody's WireGuard server; interface
  `wgc<id>`, private and preshared key Fernet-encrypted at rest, `addresses` and `allowed_ips`
  as JSON lists. `conf.parse` reads a wg-quick `.conf` and takes only what WireGuard needs (`DNS`,
  `PostUp` … are ignored, nothing from it is executed); `Tunnel.apply_config` drops IPv6 entries and
  returns them (IPv4 only inside a tunnel for now). `Tunnel.clean` (`networks.py`) refuses a default
  route, a network another tunnel routes (disabled ones count) and the backend's own Docker network
  (reported by the agent as `local_networks`).
- `Server` (one row) + `Peer`: the other direction, for a ShellPair with a public address. Interface
  `wgs0`; `Server.host` + `port` is what peers dial and the port it listens on (compose publishes
  the UDP range `SHELLPAIR_WG_PORTS`, default 51820-51829, on `net`; keep it small, Docker starts two
  proxy processes per published port: 1000 ports took 18 s and 2000 processes). `subnet` (default
  10.88.0.0/24): the server takes the first address, each peer the next free one
  (`networks.next_address`); it cannot change while peers exist. **A peer is only a name**: a
  remote host, the operator's laptop, anything; there are no kinds, no link to the inventory (the
  operator adds a host with the peer's address himself) and no routed networks. Keys and a
  preshared key are generated; **the private key is never stored**: `Peer.new_keys()` returns it,
  `client_config()` puts it into the wg-quick file, and that file is in the answer to a create
  and to `POST …/peers/<id>/rotate/` only. `routed_elsewhere()` is the one list of who routes what
  (tunnels, the server's subnet, the backend's own network); `clean()` checks overlaps against it
  because a second route to the same network would silently take the first one's traffic.
- **Only ShellPair starts connections** (`plan.firewall()`, nftables table `inet shellpair_vpn`, loaded
  by the agent before anything else): from a `wgc*` / `wgs*` interface only answers to what the
  backend began and ping come in, and nothing is forwarded (`net` also runs with `ip_forward=0`).
  So the far side of any tunnel cannot open the backend's ports, and peers neither see each other
  nor anything else. The one exception is `Peer.ui_access` (checkbox "Can open ShellPair" when a peer
  is added, for the operator's own devices): the addresses of those peers may reach `UI_PORTS`
  (3000 the frontend, 8000 the backend for WebSockets) on ShellPair's VPN address; WireGuard accepts
  a peer's packets only from its own address, so the address is the peer. The ruleset is rendered
  from the database and reloaded when it changes. It fails closed: if `nft` does not work the
  agent takes every interface down and the status carries `agent.firewall_error`.
- **The interface at the VPN address**: `frontend` joins `net`'s namespace too (ports 3000 and
  8000 are published on `net`; `BACKEND_URL=http://localhost:8000`), so a peer with `ui_access`
  opens `http://<the server's VPN address>:3000` and the web port need not be public. There is no
  `NEXT_PUBLIC_WS_URL` in compose: the page opens WebSockets at port 8000 of the host it was
  loaded from. **No setting knows that address**: the subnet is picked in the server form and
  nothing else has to change, because of `config/same_origin.py` (below).
- API (`serializers.py`, `views.py`, any signed-in user): `/api/vpn/tunnels/` (create = `name` +
  `config`, the pasted `.conf`; an edit changes `name` / `enabled`, or replaces everything with a
  new `config`; the keys are in no list, but `GET …/tunnels/<id>/config/` returns the whole file
  with them (`Tunnel.config_text()`, rebuilt from the stored fields) for the edit form: the
  operator pasted it himself, so on his word it is shown back. This is the one place a stored
  secret is returned by the API; it is not reachable by the agent, and peers' private keys are
  still not stored at all; `0.0.0.0/0` in AllowedIPs is refused, the operator edits the
  pasted text; `has_preshared_key` says the file had one; `ignored` lists dropped IPv6 entries),
  `GET|PUT|DELETE /api/vpn/server/` (GET answers `null` until it is set up), `/api/vpn/peers/`
  (create = `name` + `ui_access`), `GET /api/vpn/status/` (`status.py`): agent online (a report in the last
  30 s), and per tunnel / server / peer a `state` = `up` (handshake in the last 3 min) / `down` /
  `pending` / `error` / `disabled` / `unknown` (no agent), last handshake, traffic.
- UI: two Settings sections, **WG Server** (`settings/wg-server.tsx`: the server and its peers)
  and **WG Client** (`settings/wg-client.tsx`: connections to servers elsewhere; a `Tunnel` is
  called a "connection" in the interface), both on `lib/vpn.ts` and both starting with
  `VpnAlerts` (`settings/vpn-alerts.tsx`: the agent is down, WireGuard or the firewall does not
  work). Each opens with a plain explanation of what it is for and the three steps to use it;
  keep that text in the operator's words, not WireGuard's. `Item` rows with a state badge,
  switch, edit and delete; the status is polled every 5 s. The forms are deliberately minimal
  (connection: name + file, and the edit form shows the stored file to change; peer: name + the "Can open ShellPair" checkbox; server: address, port,
  subnet): do not add modes or options nobody asked for. A new or rotated peer opens
  `PeerConfigDialog` (the file, copy, download, install commands for Linux), which cannot be
  opened again.
- The agent does not hot-reload: after changing `apps/vpn` code run `docker compose restart wg`
  (tunnels stay up meanwhile).
- Tests (`tests/test_vpn.py`) never bring a tunnel up: the plan is pure and `system` is fed canned
  `ip -j` / `wg show all dump` output.

