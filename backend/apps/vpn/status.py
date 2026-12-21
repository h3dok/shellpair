"""What the UI shows about the VPN, built from the agent's last report (`VPNState.status`)."""

from django.utils import timezone

from .models import SERVER_INTERFACE, Peer, Server, Tunnel, VPNState
from .plan import STALE_HANDSHAKE

# The agent reports every 10 s; three missed reports = it is not running.
AGENT_TIMEOUT = 30


def payload() -> dict:
    state = VPNState.load()
    now = timezone.now()
    online = (
        state.status_at is not None and (now - state.status_at).total_seconds() < AGENT_TIMEOUT
    )
    report = state.status or {}
    interfaces = report.get("interfaces", {})
    errors = report.get("errors", {})
    stamp = now.timestamp()
    return {
        "agent": {
            "online": online,
            "seen_at": state.status_at,
            # Not about one tunnel: `wg` / `ip` do not work at all (no kernel module …).
            "error": errors.get("", "") if online else "",
            # The ruleset that keeps the far side out of the backend's ports is not loaded;
            # the agent keeps every tunnel down until it is.
            "firewall_error": errors.get("firewall", "") if online else "",
        },
        "tunnels": [
            _tunnel(tunnel, interfaces.get(tunnel.interface), errors, online, stamp)
            for tunnel in Tunnel.objects.all()
        ],
        "server": _server(interfaces.get(SERVER_INTERFACE), errors, online),
        "peers": [
            _peer(peer, interfaces.get(SERVER_INTERFACE), online, stamp)
            for peer in Peer.objects.all()
        ],
    }


def _server(shown: dict | None, errors: dict, online: bool) -> dict | None:
    server = Server.load()
    if server is None:
        return None
    error = errors.get(SERVER_INTERFACE, "") or errors.get("firewall", "")
    if not server.enabled:
        state = "disabled"
    elif not online:
        state = "unknown"
    elif error:
        state = "error"
    elif shown is None:
        state = "pending"
    else:
        state = "up"  # listening; whether a peer is connected is the peer's state
    return {"state": state, "error": error if server.enabled and online else ""}


def _peer(peer: Peer, shown: dict | None, online: bool, now: float) -> dict:
    seen = next(
        (p for p in (shown or {}).get("peers", []) if p["public_key"] == peer.public_key), None
    )
    handshake = seen["latest_handshake"] if seen else 0
    if not peer.enabled:
        state = "disabled"
    elif not online:
        state = "unknown"
    elif seen is None:
        state = "pending"  # the server is off or has not taken the peer in yet
    elif now - handshake <= STALE_HANDSHAKE:
        state = "up"
    else:
        state = "down"
    return {
        "id": peer.pk,
        "state": state,
        "latest_handshake": handshake or None,
        # Where the peer connects from, as the server sees it.
        "remote": seen["endpoint"] if seen else "",
        "rx": seen["rx"] if seen else 0,
        "tx": seen["tx"] if seen else 0,
    }


def _tunnel(
    tunnel: Tunnel, shown: dict | None, errors: dict, online: bool, now: float
) -> dict:
    peer = next(
        (p for p in (shown or {}).get("peers", []) if p["public_key"] == tunnel.peer_public_key),
        None,
    )
    handshake = peer["latest_handshake"] if peer else 0
    error = errors.get(tunnel.interface, "") or errors.get("firewall", "")
    if not tunnel.enabled:
        state = "disabled"
    elif not online:
        state = "unknown"  # no agent: nobody can tell
    elif error:
        state = "error"
    elif shown is None:
        state = "pending"  # saved, the agent has not brought it up yet
    elif now - handshake <= STALE_HANDSHAKE:
        state = "up"
    else:
        state = "down"  # the interface exists, the server does not answer
    return {
        "id": tunnel.pk,
        "name": tunnel.name,
        "enabled": tunnel.enabled,
        "interface": tunnel.interface,
        "endpoint": tunnel.endpoint,
        "allowed_ips": tunnel.allowed_ips,
        "state": state,
        "error": error if tunnel.enabled and online else "",
        "latest_handshake": handshake or None,
        "rx": peer["rx"] if peer else 0,
        "tx": peer["tx"] if peer else 0,
    }
