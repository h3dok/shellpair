#!/bin/sh
# Update this instance to the newest release (the tag vX.Y.Z) and rebuild it. Run it by hand
# (with sudo if this user is not in the docker group), or press Update in the app: systemd then
# runs it with --requested (see install.sh, backend/config/updates.py).
set -e
cd "$(dirname "$0")"
mkdir -p update/request

if [ "$1" = --requested ]; then
  exec >update/log 2>&1
  echo running >update/status
  trap 'if [ $? = 0 ]; then echo done; else echo failed; fi >update/status' EXIT
  rm -rf update/request/now # last: until `status` says running the app goes by this file
else
  rm -f update/status
fi

git fetch --tags --force
release=$(git tag -l 'v*' | grep -Ex 'v[0-9]+\.[0-9]+\.[0-9]+' | sort -V | tail -n 1)
if [ -z "$release" ]; then
  git pull --ff-only # nothing released yet: the branch
elif ! git merge-base --is-ancestor "$release" HEAD; then
  git checkout --quiet "$release" # never back to a release older than what runs
fi

# Everything that can fail goes first, while the old version still runs: the images, a dump of the
# database (the last three are kept), its migrations.
docker compose build
docker compose up -d --wait postgres
(umask 077 && docker compose exec -T postgres pg_dump -U shellpair shellpair \
  >"update/database-$(date +%Y%m%d-%H%M%S).sql")
ls -t update/database-*.sql | tail -n +4 | xargs -r rm -f
docker compose run --rm -T migrate

# Containers of services that are no longer in the compose file go too.
docker compose up -d --remove-orphans

# The Caddyfile is a bind mount: Caddy reads it only when it starts (the dev stack has no Caddy).
if docker compose config --services | grep -qx caddy; then
  docker compose up -d --no-deps --force-recreate caddy
fi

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
git describe --tags --match 'v*' --always >update/version

# The images the rebuild has just replaced.
docker image prune -f

docker compose ps
