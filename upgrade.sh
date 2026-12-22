#!/bin/sh
# Update this instance to the newest release: its files and its images. Run it by hand
# (it goes on with sudo if this user may not use Docker), or press Update in the app: systemd then
# runs it with --requested (see install.sh, backend/config/updates.py).
set -e
cd "$(dirname "$0")"

if grep -qs '^COMPOSE_FILE=.*dev' .env; then
  echo "This is the development stack (COMPOSE_FILE in .env): update it with git." >&2
  exit 1
fi
mkdir -p update/request

if [ "$1" = --requested ]; then
  exec >update/log 2>&1
  echo running >update/status
  trap 'if [ $? = 0 ]; then echo done; else echo failed; fi >update/status' EXIT
  rm -rf update/request/now # last: until `status` says running the app goes by this file
else
  if [ "$(id -u)" != 0 ] && ! docker ps >/dev/null 2>&1; then
    echo "This user has no access to Docker: going on with sudo."
    exec sudo ./upgrade.sh
  fi
  rm -f update/status
fi

# The files of the newest release, next to the current ones until its images are here.
rm -rf update/new
mkdir update/new
curl -fsSL -o update/new.tar.gz \
  https://github.com/h3dok/shellpair/releases/latest/download/shellpair.tar.gz
tar xzf update/new.tar.gz -C update/new
rm update/new.tar.gz
version=$(cat update/new/VERSION)
current=$(cat update/version 2>/dev/null || true)
if [ "$(printf '%s\n' "$current" "$version" | sort -V | tail -n 1)" != "$version" ]; then
  echo "ShellPair $current is newer than the last release, $version."
  exit 0
fi

# Everything that can fail goes first, while the old version still runs: the images, a dump of the
# database (the last three are kept), its migrations.
docker compose --project-directory . -f update/new/docker-compose.yml pull migrate frontend
# Moved, not copied over: the shell is still reading the old upgrade.sh.
mv -f update/new/* update/new/.env.example .
rmdir update/new
docker compose up -d --wait postgres
(umask 077 && docker compose exec -T postgres pg_dump -U shellpair shellpair \
  >"update/database-$(date +%Y%m%d-%H%M%S).sql")
ls -t update/database-*.sql | tail -n +4 | xargs -r rm -f
docker compose run --rm -T migrate

# Containers of services that are no longer in the compose file go too.
docker compose up -d --remove-orphans

# The Caddyfile is a bind mount: Caddy reads it only when it starts.
docker compose up -d --no-deps --force-recreate caddy

tries=0
until docker compose exec -T backend python -c \
  "import urllib.request as r; r.urlopen('http://localhost:8000/api/health/', timeout=5)" 2>/dev/null; do
  tries=$((tries + 1))
  if [ $tries = 30 ]; then
    echo "The backend does not answer: docker compose logs backend" >&2
    exit 1
  fi
  sleep 2
done
cp VERSION update/version

# ShellPair's images of the versions before.
docker image prune -af --filter label=org.opencontainers.image.source=https://github.com/h3dok/shellpair

docker compose ps
