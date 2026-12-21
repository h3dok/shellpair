#!/bin/sh
# Start the dev stack (sources mounted, hot reload): http://localhost:3000
# Stop it with `docker compose stop`.
set -e
cd "$(dirname "$0")"

# Without COMPOSE_FILE in .env `docker compose` would take docker-compose.yml, the real instance.
grep -qs '^COMPOSE_FILE=' .env || export COMPOSE_FILE=docker-compose.dev.yml

docker compose up -d --build
docker compose ps
