#!/bin/sh
# Install ShellPair on this server, or apply a changed .env: run it again any time.
#   1. no .env yet: asks where ShellPair is opened and who may open it, and writes .env
#      (from .env.example); with .env there it asks nothing
#   2. the secrets in .env generated (kept once made)
#   3. the images downloaded and everything started
#   4. the "Update" button of the app connected to ./upgrade.sh (systemd; needs root or sudo)
#   5. the user, if there is none yet: created in the browser, or here if you say so
# It goes on with sudo if this user may not use Docker. Updates later: ./upgrade.sh
set -e
cd "$(dirname "$0")"

command -v docker >/dev/null || {
  echo "Docker is needed: https://docs.docker.com/engine/install/" >&2
  exit 1
}
# Before any question: may this user use Docker, and does it run?
if ! docker ps >/dev/null 2>&1; then
  if [ "$(id -u)" != 0 ]; then
    echo "This user has no access to Docker: going on with sudo."
    exec sudo ./install.sh
  fi
  docker ps >/dev/null # says what is wrong, and set -e ends here
fi

if grep -qs '^COMPOSE_FILE=.*dev' .env; then
  echo "This .env is the development stack's (COMPOSE_FILE): use ./dev.sh there." >&2
  exit 1
fi

value() { sed -n "s/^$1=//p" .env | tail -n 1; }
# Set a key in .env, keeping its place when it is there.
put() {
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  else
    printf '%s=%s\n' "$1" "$2" >>.env
  fi
}
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }
random() { head -c "$1" /dev/urandom | base64 | tr -d '\n'; }

# The first run: the settings a person decides, asked once and written to .env.
if [ ! -f .env ]; then
  if [ ! -t 0 ]; then
    echo "No .env: run ./install.sh in a terminal, or copy .env.example to .env and fill it." >&2
    exit 1
  fi
  echo "Where will ShellPair be opened? The domain or IP address you type in the browser:"
  echo "  shellpair.example.com  a domain pointing here: a real certificate (ports 80, 443 open)"
  echo "  203.0.113.10           a public IP address"
  echo "  192.168.1.20           an address in your local network"
  # This server's own addresses, without Docker's bridges.
  mine=$(ip -4 -o addr show scope global 2>/dev/null |
    awk '$2 !~ /^(docker|br-|veth)/ {split($4, a, "/"); printf " %s", a[1]}')
  [ -n "$mine" ] && echo "This server's addresses:$mine"
  while :; do
    printf "Address: "
    read -r host
    case "$host" in
      "") continue ;;
      *://* | */* | *" "*) echo "Only the domain or IP address, without https:// or a path." ;;
      *[!0-9.]*:*) echo "Without a port: ShellPair is on 443." ;; # a name with :port
      *) break ;;
    esac
  done
  echo
  echo "Who may open it? Addresses and networks separated by spaces; for anyone else"
  echo "the connection is just closed, as if nothing were there."
  echo "  private_ranges         your local networks (10.x, 172.16-31.x, 192.168.x)"
  echo "  203.0.113.7            one address (your office, your home if it does not change)"
  echo "  198.51.100.0/24        a whole network"
  echo "On a server with a public address list only your own addresses."
  allow=""
  while :; do
    printf "Allowed [private_ranges]: "
    read -r allow
    allow=${allow:-private_ranges}
    # Every word: private_ranges, an IPv4 / IPv6 address, or one with /prefix.
    bad=$(printf '%s\n' $allow | grep -Evx 'private_ranges|[0-9.]+(/[0-9]+)?|[0-9a-fA-F:]+:[0-9a-fA-F:.]*(/[0-9]+)?' || true)
    [ -z "$bad" ] && break
    echo "Not an address or a network: $bad"
  done
  zone=$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || true)
  zone=${zone:-Europe/Warsaw}
  echo
  printf "Time zone [%s]: " "$zone"
  read -r answer
  zone=${answer:-$zone}

  cp .env.example .env
  chmod 600 .env
  put SHELLPAIR_HOST "$host"
  put SHELLPAIR_ALLOW_FROM "$allow"
  put TIME_ZONE "$zone"
  echo
  echo "Written to .env: change it there later, then run ./install.sh again."
fi

# The secrets: made once; never replaced, the data depends on them.
[ -n "$(value DJANGO_SECRET_KEY)" ] || put DJANGO_SECRET_KEY "$(random 48 | tr -d '=+/')"
[ -n "$(value POSTGRES_PASSWORD)" ] || put POSTGRES_PASSWORD "$(random 24 | tr -d '=+/')"
# A Fernet key: 32 random bytes in URL-safe base64.
[ -n "$(value SHELLPAIR_CREDENTIALS_KEY)" ] || put SHELLPAIR_CREDENTIALS_KEY "$(random 32 | tr '+/' '-_')"

host=$(value SHELLPAIR_HOST)
if [ -z "$host" ]; then
  echo "Set SHELLPAIR_HOST in .env (the domain or IP address ShellPair is opened at)." >&2
  exit 1
fi

# The folder shared with the backend (config/updates.py). Docker would make it root's.
mkdir -p update/request
[ -w update ] && [ -w update/request ] || as_root chown "$(id -un)" update update/request
rm -f update/button
docker compose up -d --remove-orphans
# From the release archive; a git checkout has none.
if [ -f VERSION ]; then cp VERSION update/version; fi

# The "Update" button: systemd runs upgrade.sh, as the user who runs this script, when the
# backend leaves update/request/now.
install_button() {
  as_root tee /etc/systemd/system/shellpair-update.service >/dev/null <<EOF &&
[Unit]
Description=Update ShellPair

[Service]
Type=oneshot
User=$(id -un)
WorkingDirectory=$PWD
ExecStart=/bin/sh ./upgrade.sh --requested
EOF
    as_root tee /etc/systemd/system/shellpair-update.path >/dev/null <<EOF &&
[Unit]
Description=Update ShellPair when its Update button is pressed

[Path]
PathExists=$PWD/update/request/now

[Install]
WantedBy=multi-user.target
EOF
    as_root systemctl daemon-reload &&
    as_root systemctl enable --quiet shellpair-update.path &&
    as_root systemctl restart shellpair-update.path
}
if [ -d /run/systemd/system ] && install_button; then
  touch update/button
else
  echo "No Update button in the app: update with ./upgrade.sh."
fi

echo
echo "ShellPair: https://$host"
echo "Open to: $(value SHELLPAIR_ALLOW_FROM)   (SHELLPAIR_ALLOW_FROM in .env)"

# An IP address or a local name: the certificate is Caddy's own, its root goes to the computers.
# A domain gets one from Let's Encrypt.
case "$host" in
  *[!0-9.:]*.*) own_cert=false ;; # a name with a dot
  *) own_cert=true ;;             # an IP address or a single-word name
esac
case "$host" in
  *.local | *.lan | *.home | *.internal | *.home.arpa | *.localhost) own_cert=true ;;
esac
case $own_cert in
  true)
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt shellpair-root.crt \
        >/dev/null 2>&1 && break
      sleep 2
    done
    if [ -f shellpair-root.crt ]; then
      echo
      echo "The certificate is ShellPair's own. Install shellpair-root.crt once on each computer"
      echo "that opens ShellPair as a trusted authority (see docs/install.md), or the browser keeps warning."
    fi
    ;;
esac

# The user, while there is none (one installation is one user). Last: all the rest is done if this
# is interrupted. Here and not in the browser when nobody else may get to the page first, or when
# it cannot be opened yet (a VPN still to be set up).
if docker compose exec -T backend python manage.py shell --no-imports -c \
  "import sys; from django.contrib.auth import get_user_model; sys.exit(get_user_model().objects.exists())"; then
  echo
  echo "There is no user yet. Create it in the browser: https://$host/setup"
  if [ -t 0 ]; then
    printf "Or create it here, in the console? [y/N]: "
    read -r answer
    case "$answer" in
      [yY]*) docker compose exec backend python manage.py createsuperuser --email "" ;;
    esac
  fi
fi
