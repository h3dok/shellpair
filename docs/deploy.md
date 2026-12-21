# Deploying a real instance

`docker-compose.yml` is the real instance, `docker-compose.dev.yml` the development stack.

- **Install**: `./install.sh` (`install.md` has the steps). Without `.env` it asks for `SHELLPAIR_HOST`,
  `SHELLPAIR_ALLOW_FROM` (each word checked: `private_ranges`, an address, a network) and
  `TIME_ZONE` and writes `.env` from `.env.example` (in a terminal only; under the address question it lists the server's own IPv4 addresses, without Docker's bridges); with `.env` it asks
  nothing. It generates the empty secrets (`DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, the Fernet
  `SHELLPAIR_CREDENTIALS_KEY`; never replaced once set), stops while `SHELLPAIR_HOST` is empty,
  runs `docker compose up -d --build`, creates the user with `createsuperuser` while there is none
  and, for an IP address or a local name, saves Caddy's root as `shellpair-root.crt`. It runs again
  safely and refuses the dev stack's `.env` (`COMPOSE_FILE`). The only settings a person sets are
  `SHELLPAIR_HOST`, `SHELLPAIR_ALLOW_FROM` and `TIME_ZONE`; `ALLOWED_HOSTS` and the CSRF origins
  need nothing (compose sets the first, see `config/same_origin.py` for the second). A new
  password: `manage.py changepassword`. To update: see "Updates" below.
  The frontend image has the app built in (`frontend/Dockerfile`, the last stage; the dev stack
  uses its `dev` stage, the dependencies only): the build is the slow part of `--build`, and a new
  container answers within seconds of its start, so an update leaves the page down only for that.
- **Releases** are git tags `vX.Y.Z` (any other tag, such as `v0.2.0-beta`, is ignored); commits on `main`
  reach no instance. To release: `git tag v0.2.0 && git push origin v0.2.0`; the text behind "What is
  new" is the release page of the git server. The running version is `git describe`, written to
  `update/version` by the scripts; no file has a version to edit. A tag runs as root on every
  instance that updates to it: protect `v*` on the git server.
- **Updates**: `./upgrade.sh` checks out the newest release (never one older than what runs; while there are
  no tags at all it pulls the branch), builds the images, dumps the database to `update/database-*.sql` (the last
  three), runs the migrations, and only then replaces the containers, starts Caddy again and waits
  for the backend: a failed build or migration leaves the old version running. There is no automatic way back
  after that: check out the old tag, restore the dump, `docker compose up -d --build`.
- **The Update button** (`config/updates.py`, `workspace/update-button.tsx`): `GET /api/update/` asks
  the repository (`SHELLPAIR_REPO_URL`) for its tags at most every 3 hours, over git's own HTTP protocol,
  so any git server works; a failed check is silent. `POST` leaves an empty `update/request/now`; systemd on the host
  (`shellpair-update.path`, written by `install.sh`) sees it and runs `upgrade.sh --requested` as
  the user who ran `install.sh`, with its output in `update/log` and `running` / `done` / `failed` in
  `update/status`. The backend has no Docker socket, and its containers mount `update/` read-only
  except `request/`, whose content the script never reads: keep it so, the script may be root.
  Without systemd (no `update/button`) the app only shows the message. An instance installed before this needs
  `./upgrade.sh` and then `./install.sh` once. The repository has to be readable without a login, by the backend
  and by the host's git; when it moves, change the default of `SHELLPAIR_REPO_URL`, and `git remote set-url
  origin` on every instance.
- **HTTPS** is Caddy (`Caddyfile`): 443 for `https://$SHELLPAIR_HOST`, port 80 redirects. `/ws/*` goes to
  the backend (port 8000), everything else to Next (3000); both are published nowhere else, only
  Caddy and the WireGuard range are. Caddy's automatic HTTPS picks the certificate: Let's Encrypt
  for a public domain, its own CA for an IP address or a local name (kept in the `caddy_data`
  volume; the root is installed once per computer, `install.md`). There is no `tls internal`. Over
  https the browser has `navigator.clipboard` and `crypto.randomUUID`, which a plain-http page does
  not (`lib/utils.ts` `newId` and `copyText` work around that for the VPN address, which is http).
- **Who may open it**: `SHELLPAIR_ALLOW_FROM` (Caddy's `remote_ip`, default `private_ranges`):
  for anything else Caddy closes the connection without an answer (`abort`, on 80 and 443, inside
  `route` so it runs before `redir`/`handle`): no status, nothing that shows ShellPair is there, and
  the sign-in page and `/setup` are out of reach. Caddy answers Let's Encrypt's checks before its routes.
  A firewall in front (`install.md`) may close 443 to all but the operator; with a domain port 80 stays
  open to everyone for the HTTP-01 check (Let's Encrypt's addresses are not published). Ports 80 and 443 are published on
  IPv4 only: Docker passes IPv6 clients through its userland proxy, and Caddy would see the proxy's
  private address, which the default list lets in. A request for another name (the bare IP of a
  server with a domain) matches no site and gets an empty answer.
- **Sign-in** (`login_view`): after `LOGIN_MAX_FAILS` (10) failures in `LOGIN_WINDOW` (15 min)
  it answers 429 with `Retry-After` until the oldest ages out; one counter for the instance (one
  user, one backend worker, in memory). The login page shows the server's text for a 429.
- The page's WebSocket URL is `lib/ws.ts`: on a standard port the page's own origin (Caddy), on any
  other port (`next dev`, a VPN address) port 8000 of the same host.
- Postgres and Redis are not published; for `psql` on the host put `ports:` in a local
  `docker-compose.override.yml` (git-ignored).
