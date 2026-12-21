# ShellPair

**Your servers, your terminal, and an AI agent working next to you in the same shell.**

ShellPair is a self-hosted web app for server administration. You open SSH terminals in browser
tabs, as in any terminal client. Next to them is an AI agent: you tell it what needs doing, and it
types the commands into the same terminal you are looking at. You see every command and every
line of output, you can type in between, stop it, or take over. It never sees a password or a key.

Not a chat that tells you what to paste, and not an agent that works somewhere out of sight: a
colleague at your keyboard.

## What it is like

> **You:** nginx on web-01 returns 502 since the morning, find out why.
>
> The agent opens a terminal on web-01 in your tab, runs `systemctl status nginx`, reads the error
> log, sees `connect() failed (111) to upstream 127.0.0.1:8080`, checks the app behind it with
> `ss -ltnp` and `journalctl -u app`, finds it was killed by the OOM killer, and tells you so,
> with the lines that show it. Restarting it is a change, so it asks first.

> **You:** install Docker on the three new hosts and open port 443 on them.
>
> It writes a plan you see as a checklist, works through the hosts one by one in their own
> terminals and ticks the steps off. If something is unclear (ufw or nftables? the stable
> channel or the distribution's package?) it asks a question with ready answers to click.

> **You:** copy the last backup from db-01 to the storage server.
>
> It finds the file and copies it host to host, without passing it through your computer.

> **You:** `/install-docker on web-04`
>
> Your own procedure, written once as a runbook, run by name.

And without the agent at all: SSH terminals that survive closing the browser, files over SFTP,
ready commands one click away, notes. Everything except the chat works without an API key.

## What it can do

**Terminals**
- SSH terminals in tabs, split side by side and stacked any way you like; layouts can be saved.
- They live on the server, not in the browser: close the laptop, open the page on another device,
  and the session and its output are still there.
- Search in a terminal's output, type in all terminals of a tab at once.
- Snippets: your ready commands and scripts as buttons next to the terminals.

**Hosts**
- Groups and a folder tree, logins and SSH keys stored encrypted, jump hosts.
- An online mark for every host, links to a host's web interfaces, bookmarks.
- WireGuard tunnels to reach hosts in private networks, configured in the interface.

**The agent** (Claude or GPT with your own API key, GPT on your ChatGPT plan, a local model through Ollama, or any
OpenAI-compatible service such as OpenRouter)
- Works in your terminals; you see everything it does and can step in at any moment.
- Uses only the hosts you attached to its tab; asks before it takes another one.
- Runs commands without a confirmation each; on hosts you mark as Production it is told to ask
  before it changes anything. You can send it messages while it works.
- Remembers: notes on every host, a memory of what it learned, your notes folder to read and
  write.
- Reads and edits files on hosts, copies between hosts, searches the web, uses your MCP servers.
- Runbooks: your procedures, called by name in the chat.
- Keeps working when you close the browser; any device can come back to it.

**Files and notes**
- An SFTP file browser and editor, uploads and downloads, host-to-host transfer.
- A notebook with folders, quick drafts and search, which the agent can use too.

## Safe by design

- **Credentials never leave the server.** The agent asks the backend to run a command; it never
  gets a password, a key, or a way to read them.
- **Only your addresses.** The instance answers only the addresses and networks you list; for the
  rest the connection is closed as if nothing were there.
- **HTTPS out of the box**: a Let's Encrypt certificate for a domain, its own one for an IP
  address.
- **One installation is one user**: no registration, no shared accounts, a limit on sign-in
  attempts.
- Self-hosted: your hosts, your notes and your conversations stay on your server.

## Deploy

You need a Linux machine with Docker (with the compose plugin) and git, and a domain or address the
interface will be opened at. Ports 80 and 443 (the interface) and 51820-51829/udp (WireGuard) are
published.

```
git clone https://github.com/h3dok/shellpair.git
cd shellpair
./install.sh
```

It asks three things and writes them to `.env`:

- **Address**: the domain or IP address you open ShellPair at. With a domain the certificate comes
  from Let's Encrypt and there is nothing more to do.
- **Who may open it**: addresses and networks, separated by spaces. For everyone
  else the connection is closed without an answer: nothing shows that ShellPair is there.
  `private_ranges` (the default) is your local networks; on a server with a public address list
  your own addresses: your office, your home (if it does not change).
- **Time zone**.

Then it generates the secrets, builds and starts everything (the first build takes a few minutes)
and asks for the name and password of your user. `SHELLPAIR_CREDENTIALS_KEY` in `.env` encrypts the
stored logins, SSH keys and the API key: keep a copy of it with your backups.

Open `https://<SHELLPAIR_HOST>` and sign in, then add an Anthropic or OpenAI API key, or the address of
your Ollama, in Settings → Models;
everything except the agent chat works without it.

- Another address may open it: add it to `SHELLPAIR_ALLOW_FROM`, then `docker compose up -d caddy`.
  Locked yourself out? The same, over SSH.
- A forgotten password: `docker compose exec backend python manage.py changepassword <username>`.
- After 10 failed sign-ins in 15 minutes, sign-in waits until the oldest of them is 15 minutes old.

### A firewall in front of the server

`SHELLPAIR_ALLOW_FROM` closes the connection for strangers, but they still see that ports 80 and
443 are open. To hide the server completely, allow only your own addresses in the firewall in
front of it (the hypervisor's, the provider's, or the server's own):

- **IP address** in `SHELLPAIR_HOST`: close everything except your addresses. The certificate is
  made on the server itself and needs no connection from outside.
- **Domain**: open port 80 to everyone and port 443 only to your addresses. Let's Encrypt checks
  that the domain is yours by connecting to port 80 from addresses that are not known in advance
  (to get the certificate and to renew it every two months). Caddy answers only that check there;
  everyone else on port 80 gets the connection closed, so nothing about ShellPair shows. With port
  80 closed the certificate is not issued and the browser shows an error.
- The WireGuard ports (51820-51829/udp) are needed only for tunnels that other machines connect
  to; ShellPair's own connections go out and need nothing open.

### The certificate of an IP address

For an IP address (or a local name) the certificate is ShellPair's own: install its root once on
each computer that opens ShellPair, or the browser warns and keeps breaking the session.
`./install.sh` saves it as `shellpair-root.crt` (or copy it out:
`docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt shellpair-root.crt`).

- Linux (Debian, Ubuntu): `sudo cp shellpair-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`;
  Chrome and Firefox keep their own list: Settings → Privacy and security → Certificates → Authorities → Import.
- macOS: open the file, add it to the System keychain, then in Keychain Access set it to Always Trust.
- Windows: open the file → Install Certificate → Local Machine → Trusted Root Certification Authorities.

### Update

```
./upgrade.sh
```

Or press **Update** in the top bar: it appears when there is a new release (checked every few
hours). Both install the newest release, after a dump of the database into `update/`; open terminals
are closed when ShellPair restarts. The button needs systemd, which `./install.sh` sets up (it asks
for sudo).

### Backup

What to keep:

- `.env` (above all `SHELLPAIR_CREDENTIALS_KEY`);
- the database, in the Docker volume `pgdata`:
  `docker compose exec postgres pg_dump -U shellpair shellpair > shellpair.sql`;
- the folders `notes/` (your notebook) and `workspace/` (the agent's memory) next to the compose
  file.

`docker compose down` keeps the volumes; `docker compose down -v` deletes the database.

## Development

The development stack mounts the sources and reloads on change. Put this in `.env`:

```
COMPOSE_FILE=docker-compose.dev.yml
```

```
docker compose up --build                       # http://localhost:3000
docker compose exec backend pytest
docker compose exec backend ruff check .
docker compose exec frontend pnpm lint
docker compose exec frontend pnpm exec tsc --noEmit
```

The backend is Django 6 with DRF and Channels, the agent is Pydantic AI; the frontend is Next.js 16
with shadcn/ui. [`AGENTS.md`](AGENTS.md) describes the layout and the rules of the code,
[`docs/`](docs) each area in detail, [`docs/deploy.md`](docs/deploy.md) the deployment.
