# Installing and running ShellPair

The short version is in the [README](../README.md#quick-start). How the deployment is built is in
[`deploy.md`](deploy.md).

## What you need

- A Linux machine (amd64 or arm64) with Docker (with the compose plugin) and curl. The Update button needs systemd.
- A domain, or just an IP address, to open ShellPair at.
- Free ports: 80 and 443 (the interface) and 51820-51829/udp (WireGuard).

## Install

```bash
mkdir shellpair && cd shellpair
curl -fsSL https://github.com/h3dok/shellpair/releases/latest/download/shellpair.tar.gz | tar xz
./install.sh
```

If your user is not in the `docker` group, it goes on with `sudo` by itself (the `docker compose` commands
below then need `sudo` too). It asks three things and writes them to `.env`:

- **Address**: the domain or IP address you open ShellPair at. With a domain the certificate comes
  from Let's Encrypt and there is nothing more to do.
- **Who may open it**: addresses and networks, separated by spaces. For everyone else the
  connection is closed without an answer. `private_ranges` (the default) is your local networks; on
  a server with a public address list your own addresses: your office, your home (if it does not
  change).
- **Time zone**.

Then it generates the secrets, downloads the images and starts everything. At the end it shows the link where you
create your user in the browser, and offers to create it in the console instead. Choose the console
on a server with a public address, or when you cannot open ShellPair yet (access only through a
VPN): until there is a user, anyone allowed to open ShellPair could create it. `SHELLPAIR_CREDENTIALS_KEY` in `.env` encrypts the
stored logins, SSH keys and API keys: keep a copy of it with your backups.

To change an answer later, edit `.env` and run `./install.sh` again.

## Access

- Another address may open it: add it to `SHELLPAIR_ALLOW_FROM`, then `docker compose up -d caddy`.
  Locked yourself out? The same, over SSH.
- A forgotten password: `docker compose exec backend python manage.py changepassword <username>`.
- After 10 failed sign-ins in 15 minutes, sign-in waits until the oldest of them is 15 minutes old.

## A firewall in front of the server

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

## The certificate of an IP address

For an IP address (or a local name) the certificate is ShellPair's own: install its root once on
each computer that opens ShellPair, or the browser warns and keeps breaking the session.
`./install.sh` saves it as `shellpair-root.crt` (or copy it out:
`docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt shellpair-root.crt`).

- Linux (Debian, Ubuntu): `sudo cp shellpair-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`;
  Chrome and Firefox keep their own list: Settings → Privacy and security → Certificates → Authorities → Import.
- macOS: open the file, add it to the System keychain, then in Keychain Access set it to Always Trust.
- Windows: open the file → Install Certificate → Local Machine → Trusted Root Certification Authorities.

Then quit the browser completely and start it again: a browser that was told to proceed past the
warning keeps that exception, and shows "Not secure" and asks again from time to time, until it
restarts. The root changes only if the `caddy_data` volume is removed (`docker compose down -v`, a
reinstall); then install the new one and remove the old one from the browser.

## Update

Press **Update** at the bottom of the sidebar, beside your name: it appears when there is a new
release (checked every few hours). Until then an icon is there that checks right away.
Or, on the server:

```bash
./upgrade.sh
```

Both install the newest release, after a dump of the database into `update/`. The files of
ShellPair itself (`docker-compose.yml`, `Caddyfile`, the scripts) are replaced: your own changes to
the compose file go into `docker-compose.override.yml`. Open terminals are closed when ShellPair restarts.

## Backup

What to keep:

- `.env` (above all `SHELLPAIR_CREDENTIALS_KEY`);
- the database, in the Docker volume `pgdata`:
  `docker compose exec postgres pg_dump -U shellpair shellpair > shellpair.sql`;
- the folders `notes/` (your notebook) and `workspace/` (the agent's memory) next to the compose
  file.

`docker compose down` keeps the volumes; `docker compose down -v` deletes the database.
