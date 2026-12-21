# Deploy an application
A known application (Nextcloud, Gitea, Immich, ...) on the host, with Docker Compose when it can be.

## Parameters
- The application and the host. The domain, when it is to be reached by name.

## Before you start
- Search the web for how the application is deployed today, its own documentation first: the
  official compose file or image, the current stable version, the requirements, what changed
  lately. Do not deploy from memory.
- The host: OS, free memory and disk against the requirements, Docker and Compose (missing:
  offer `/install-docker`), what already listens on 80, 443 and the application's ports, a
  reverse proxy that is already there (use it, do not add a second one).
- Ask in one `ask_user` call, with your suggestion first in each:
  - which companions to deploy with it so the result is complete (Nextcloud: an office suite
    such as OnlyOffice or Collabora, Redis, a database instead of SQLite; Gitea: a runner),
    each with what it gives and what it costs in memory;
  - the domain and HTTPS (a reverse proxy with its own certificates, or the existing one);
  - where the data lives, when there is a choice;
  - anything else the documentation makes you choose.
- Without an official image or compose file say so and offer the documented way instead.

## Steps
1. Write the plan to a note and show it: the services, their versions, the ports, the data
   paths, the domain. Wait for the operator's yes.
2. `/opt/<app>/compose.yaml`, from the official file, changed as little as possible:
   - stable release tags, never `latest`, a branch or a release candidate;
   - only the reverse proxy publishes ports; the database and the rest stay in the compose
     network, anything else that must be published binds to `127.0.0.1`;
   - data in named volumes or under `/opt/<app>/`;
   - `restart: unless-stopped`, health checks where the images have them.
3. Secrets: generate them on the host into `/opt/<app>/.env` (0600) with `openssl rand`, in one
   command that does not print them. Never read that file back.
4. `docker compose config -q`, then `docker compose pull` and `up -d`.
5. The first-run steps of the documentation (the admin account is the operator's to create:
   give them the address), then connect the companions to each other.

## Verify
`docker compose ps` shows everything running and healthy, the logs have no errors, the
application answers on its address (`curl -I`), the certificate is valid, and from outside only
the intended ports are open.

## Report
The address, how to log in the first time, where the compose file and the data are, how to
update (`docker compose pull && docker compose up -d`, after changing the tags), what to back
up. Write the same to the host's notes.

## Undo
`docker compose down`; the volumes and `/opt/<app>` hold the data and are removed only when the
operator says so.
