FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

# Keep the venv outside /app so mounting the source in dev doesn't hide it.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# WireGuard tunnels: used by the `wg` service only (manage.py wg_agent, the one with NET_ADMIN).
# ripgrep: the search in the notes (apps/notes/store.py).
# ping, mtr, nmap, dig, openssl: the agent's network checks (apps/agent/net_tools.py). They run
# as `nobody`; the capability is what lets nmap find hosts with ARP and ICMP.
RUN apt-get update \
    && apt-get install -y --no-install-recommends wireguard-tools iproute2 nftables ripgrep \
        iputils-ping mtr-tiny nmap bind9-dnsutils openssl libcap2-bin \
    && setcap cap_net_raw+ep /usr/bin/nmap \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml uv.lock ./
ARG UV_SYNC_ARGS="--no-dev"
RUN uv sync --frozen --no-install-project $UV_SYNC_ARGS
COPY . .

EXPOSE 8000
# Single worker: the SSH SessionHub keeps live connections in process memory.
CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
