# ShellPair — guide for coding agents

Web app for server administration: humans work in SSH terminal tabs, and an AI agent
performs tasks on the same hosts through backend-provided tools (it never sees credentials).

## Layout
- `backend/` — Django 6.0 + DRF + Channels (ASGI), Pydantic AI agent. Managed with `uv`.
  - `config/` — settings (env-driven), ASGI routing, `/api/` root.
  - `apps/inventory` — groups, folder tree (`Node`), hosts, encrypted credentials.
  - `apps/terminals` — SSH SessionHub (asyncssh) + WebSocket consumers.
  - `apps/agent` — Pydantic AI agent, tools, MCP toolsets, chat API (Vercel AI data stream).
  - `apps/vpn` — WireGuard tunnels of the instance and the agent that applies them.
  - `apps/notes` — the operator's notes: a file tree on the backend.
- `frontend/` — Next.js 16 (App Router) + shadcn/ui (Base UI) + Tailwind v4. Managed with `pnpm`.
  Read `frontend/AGENTS.md` — this Next.js version differs from older training data.
- `workspace/` — holds only the agent's memory, `AGENTS.md` (`SHELLPAIR_WORKSPACE_DIR`). Not application code.
- `docs/` — details per area, read them before changing that area (see "Area docs").

## Core rules
- Credentials never leave the backend: no secrets in agent prompts, tool results, logs or API responses.
- Terminals are owned by the backend SessionHub under (session, key), not by WebSockets; a WS
  only attaches, and the agent opens the terminal it needs with nobody watching.
- Agent and operator share one shell: the agent's `run_command` is typed into the tab's first
  terminal on the host (`apps/terminals/shell.py`). There is no other way for it to run a command.
- Every tab is a session and everything in it is a pane (terminal, note, host file, file browser,
  chat). What is open is the backend's list (`AgentSession.panes`, `apps/agent/panes.py`): it
  changes only through the pane endpoints and the agent's `open_in_tab`, never in the browser
  alone. Nothing but a chat message talks to the model; the rest works without an API key.
- Frontend tabs stay mounted (hidden when inactive) so terminals survive tab switching.
- The agent runs in the backend (`apps/agent/runs.py`), not in a browser request: closing the
  browser does not stop it (closing the session's tab in the app does), any device attaches to its
  stream, and a run that needs an approval ends and waits. The backend holds the conversation; a
  browser sends only its new turn.
- A workspace tab is a backend `AgentSession` (hosts + conversation). Its hosts may come from any of
  the user's groups; the agent may only use the hosts attached to its session
  (`run_command`/`read_terminal` reject any other `host_id`). It sees the name and place in the tree of
  the hosts of the groups of its hosts only (`list_hosts`) and gets one more of them only with the operator's approval (`request_host`); a host of
  another group is added by the operator.
- The network checks (`apps/agent/net_tools.py`) are the one thing the agent runs on the backend
  itself: from checked values only, never a command line or a flag from the model, not as root.
- Commands run without approval; `Host.production` tells the agent to ask in plain words before a change.
  Sensitive files, overwriting copies and `request_host` go through Pydantic AI approval (`ApprovalRequired`).
- One installation is one user: nothing has an owner (inventory, credentials, SSH keys, notes,
  sessions, settings), and every endpoint only requires a login.
- The user is created in the browser, on the first visit, or by `./install.sh` if the operator says so (`createsuperuser`): `/setup` (`POST /api/auth/setup/`, `config/views.py`)
  works only while there are no users, then returns 404; it makes a superuser and logs them in.
  There is no token, no public registration and no Django admin. Not for an
  instance exposed to the internet without `SHELLPAIR_ALLOW_FROM` set to the operator's addresses.
- Do not add per-deployment host lists for the UI (see Same-origin checks).

## Commands
Everything runs in Docker. `docker-compose.dev.yml` is the dev stack (sources mounted with hot reload; put
`COMPOSE_FILE=docker-compose.dev.yml` in `.env`, plus `:docker-compose.override.yml` for a local override, so the
commands below work as written); `docker-compose.yml` is the real instance (built images, restart policies,
needs `POSTGRES_PASSWORD` in `.env`, see `.env.example`):
```
docker compose up --build                       # http://localhost:3000 (API proxied to backend:8000)
docker compose exec backend pytest              # backend tests
docker compose exec backend ruff check .
docker compose exec backend python manage.py makemigrations
docker compose exec frontend pnpm lint
docker compose exec frontend pnpm exec tsc --noEmit
```
`./dev.sh` starts the dev stack in the background (`docker compose up -d --build`, the dev file even without `COMPOSE_FILE`).
A real instance is updated to the newest release (git tag `vX.Y.Z`: CI builds the images and a small archive, no sources) with `./upgrade.sh` or the app's Update
button, which only leaves a request for the host: the backend never gets the Docker socket (`docs/deploy.md`).
A real instance is installed with `./install.sh` (secrets into `.env`, the stack, the user if wanted); `SHELLPAIR_ALLOW_FROM`
(Caddy, `private_ranges` by default) is the list of addresses that may open it at all.

Services: postgres, redis, migrate (one-shot), net (holds the network namespace that backend,
frontend and wg share; publishes ports 3000, 8000 and the WireGuard range, answers to the name `backend`), wg (WireGuard agent, the only
one with NET_ADMIN), backend (uvicorn --reload, single worker — SessionHub
state is in-process; there is no Celery), frontend (next dev), ssh-web (dev stack only: a disposable SSH
target, user and password `shellpair`, for the backend tests that need a real shell; they are skipped when it
is not running). Postgres and Redis are not published to the host (`ports:` go in the
git-ignored `docker-compose.override.yml`).

After changing dependencies rebuild the image: `docker compose up -d --build backend`, and for the
frontend `docker compose up -d --build -V frontend` (`-V` recreates the node_modules volume).
Without Docker the backend still runs locally (`uv run ...`): without `DATABASE_URL`/`REDIS_URL` it
falls back to SQLite + in-memory channel layer.

## Same-origin checks (`backend/config/same_origin.py`)
ShellPair is opened at several addresses (localhost, a public name, its address in a VPN subnet the
operator picks), so there is no list of hosts to compare an Origin with. A request is accepted
when its Origin is the page itself:
- HTTP: Next proxies to Django and puts the host the browser addressed into `X-Forwarded-Host`;
  `SameOriginCsrfMiddleware` (in `MIDDLEWARE`) and `SessionAuthentication` (DRF's default here:
  DRF checks CSRF itself, with Django's plain class) accept an Origin equal to it, on top of
  Django's own check and `CSRF_TRUSTED_ORIGINS`.
- WebSocket: `same_host_origin` (in `asgi.py`) accepts an Origin whose host is the host of the
  socket's own URL, or anything `ALLOWED_HOSTS` allows.
`ALLOWED_HOSTS` only has to cover what Next calls the backend (`localhost`). `next.config.ts` allows
`next dev` at any IPv4 address (`allowedDevOrigins: ["*.*.*.*"]`). Tests: `tests/test_same_origin.py`.

## Area docs
Read the one that matches what you change; each is the full description of that area.

- [`docs/inventory.md`](docs/inventory.md) — groups, folder tree, hosts, logins and SSH keys, jump hosts.
  Moves go through `apps/inventory/tree.py`; secrets are write-only; host `notes` is the agent's memory of the host.
- [`docs/install.md`](docs/install.md) — for the person who installs it: access, firewall, certificates, updates, backup.
- [`docs/deploy.md`](docs/deploy.md) — a real instance: `docker-compose.yml`, `.env`, Caddy (https, own
  certificate), the WebSocket URL (`lib/ws.ts`).
- [`docs/vpn.md`](docs/vpn.md) — WireGuard. Tunnels are routes inside `net`'s namespace, only `wg`
  has `NET_ADMIN`; only ShellPair starts connections (nftables, fails closed); a peer is only a name;
  the peer's private key is never stored; `wg` does not hot-reload (`docker compose restart wg`).
- [`docs/workspace.md`](docs/workspace.md) — tabs, sessions, panes, layouts. A tab is an `AgentSession`;
  every tile is a pane of one layout tree (`lib/terminal-layout.ts`, `reconcile` keeps it in sync),
  terminals are keyed (`terminalKey`) and never remount; the arrangement is stored with the session;
  the agent run and the conversation are the backend's, a device attaches to them (see `docs/agent.md`).
- [`docs/notes.md`](docs/notes.md) — the operator's notebook (`apps/notes`, no models, files under
  `SHELLPAIR_NOTES_DIR`). Every path goes through `Store.resolve`; dot names are hidden from
  the agent; no version history; the agent works in the same folder.
- [`docs/sftp.md`](docs/sftp.md) — file browser panel, file tabs, SFTP endpoints, host-to-host
  transfer. Panel for the human; the agent has its own file tools. Revision guards on every write.
- [`docs/agent.md`](docs/agent.md) — the Pydantic AI agent: every text it is told is a file in `backend/memory/`,
  the memory file, host file tools, `transfer`, plan, web, MCP, shared terminal
  (`shell.py`, OSC 133 marks), prompt cache (do not put per-request values in the instructions),
  compaction, history repair, steering, model providers (Claude, OpenAI, a local server; the user's own keys only).

## Conventions
- Python: ruff (line length 100), type hints, async for anything touching SSH.
- Frontend: shadcn components in `src/components/ui` (class merging via the `cn` package),
  feature components in `src/components/<feature>`, client state in zustand, server state in TanStack Query.
- **Icons**: lucide at the sizes the shadcn buttons give them (no custom sizes). Tried and
  dropped, no better: codicons, octicons, the Material Symbols font, lucide at 24px.
- **Use ready shadcn blocks as much as possible instead of hand-written markup.** Before building
  any UI, look for a shadcn component or pattern that covers it (components:
  https://ui.shadcn.com/docs/components, agent/chat patterns: https://ui.shadcn.com/docs/ai-elements)
  and compose from those; write custom markup only for what no block covers, and style it with the
  blocks' own parts and variants rather than one-off classes. Add blocks with the CLI, never by
  copying by hand, and do not edit files in `src/components/ui` to fit one screen (pass
  `className` at the call site). In Docker the CLI needs pnpm's store location and leaves
  root-owned files:
  ```
  docker compose exec -e pnpm_config_store_dir=/root/.local/share/pnpm/store frontend \
    sh -c 'pnpm exec shadcn add <block> --yes; chown -R 1000:1000 /app/src /app/package.json /app/pnpm-lock.yaml'
  ```
- Dialogs do not close on a click beside them (`disablePointerDismissal` on every `<Dialog>`):
  a missed click would lose what was typed. Esc, Cancel and the × close them.
- No `window.confirm`: a yes/no question goes through `askConfirm` (`lib/confirm.ts`), the app's dialog.
- Tests drive the agent with a scripted `FunctionModel` (`tests/test_agent.py`), no LLM calls.
- A change the user of an instance notices gets a line under "Unreleased" in `CHANGELOG.md`, in
  plain words; it becomes the text of the GitHub release.
- When you change an area, update its `docs/` file in the same change; keep `AGENTS.md` to
  invariants and pointers.
