# Install Docker
Docker Engine and the Compose plugin from Docker's own repository, on Debian or Ubuntu.

## Parameters
- The host (one of the session's hosts). A user to add to the `docker` group, if the operator
  named one.

## Before you start
- `. /etc/os-release; echo $ID $VERSION_CODENAME` must be Debian or Ubuntu: on anything else
  stop and say so.
- `docker --version` and `dpkg -l | grep -E 'docker|containerd|podman'`: when Docker is already
  there, report the version and stop; when distribution packages (`docker.io`, `podman-docker`)
  are there, ask before you remove them.

## Steps
1. `apt-get update` and `apt-get install -y ca-certificates curl`.
2. The repository key into `/etc/apt/keyrings/docker.asc` (0644) from
   `https://download.docker.com/linux/<id>/gpg`.
3. `/etc/apt/sources.list.d/docker.list`: one `deb [arch=<dpkg arch> signed-by=…] https://download.docker.com/linux/<id> <codename> stable` line.
4. `apt-get update`, then
   `apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin`.
5. The user, when one was named: `usermod -aG docker <user>` (say that it gives them root on the
   host, and that it applies at their next login).

## Verify
`systemctl is-active docker`, `docker --version`, `docker compose version`,
`docker run --rm hello-world`.

## Undo
`apt-get purge` the five packages; `/var/lib/docker` holds the images and volumes and is removed
only when the operator says so.
