"""The only place that talks to the kernel: runs `ip` / `wg` and reads their output.
Needs CAP_NET_ADMIN, so it is used by the `wg` service only (`manage.py wg_agent`)."""

import json
import os
import subprocess
from ipaddress import ip_interface, ip_network

from .plan import MANAGED, LinkState


class CommandError(Exception):
    pass


def run(argv: tuple[str, ...] | list[str], input: str | None = None, timeout: float = 20) -> str:
    """argv never holds a secret (keys go through ``input``), so it may appear in the error."""
    # `wg` retries an endpoint name that does not resolve 15 times with growing pauses; one
    # tunnel with a typo must not hold up the others, the agent comes back to it anyway.
    env = {**os.environ, "WG_ENDPOINT_RESOLUTION_RETRIES": "1"}
    try:
        proc = subprocess.run(
            list(argv),
            input=input,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise CommandError(f"{' '.join(argv)}: no answer in {timeout:.0f} s") from None
    except OSError as e:
        raise CommandError(f"{' '.join(argv)}: {e}") from None
    if proc.returncode:
        # `wg` ends with a generic line after the one that says what is wrong
        # ("Name or service not known: `host:port'", then "Configuration parsing error").
        detail = [line.strip() for line in proc.stderr.splitlines() if line.strip()]
        specific = [line for line in detail if line != "Configuration parsing error"]
        reason = "; ".join(specific or detail) or f"exit code {proc.returncode}"
        raise CommandError(f"{' '.join(argv)}: {reason}")
    return proc.stdout


def read_state() -> tuple[dict[str, LinkState], list[str], dict[str, dict]]:
    """(managed interfaces, the backend's own networks, what WireGuard shows per interface)."""
    links = json.loads(run(["ip", "-j", "link", "show", "type", "wireguard"]) or "[]")
    addresses = json.loads(run(["ip", "-j", "-4", "address", "show"]) or "[]")
    routes = json.loads(run(["ip", "-j", "-4", "route", "show"]) or "[]")
    shown = parse_dump(run(["wg", "show", "all", "dump"]))
    return link_states(links, addresses, routes, shown), local_networks(addresses), shown


def link_states(
    links: list[dict], addresses: list[dict], routes: list[dict], shown: dict[str, dict]
) -> dict[str, LinkState]:
    states: dict[str, LinkState] = {}
    for link in links:
        name = link.get("ifname", "")
        if MANAGED.match(name):
            states[name] = LinkState(up="UP" in link.get("flags", []), mtu=link.get("mtu", 0))
    for entry in addresses:
        state = states.get(entry.get("ifname", ""))
        if state is None:
            continue
        for info in entry.get("addr_info", []):
            if info.get("family") == "inet":
                state.addresses.add(f"{info['local']}/{info['prefixlen']}")
    for route in routes:
        state = states.get(route.get("dev", ""))
        # proto kernel = the connected route of an address: it comes and goes with the address.
        if state is None or route.get("protocol") == "kernel":
            continue
        state.routes.add(_network(route.get("dst", "")))
    for name, info in shown.items():
        if name in states:
            states[name].handshakes = {
                peer["public_key"]: peer["latest_handshake"] for peer in info["peers"]
            }
    return states


def local_networks(addresses: list[dict]) -> list[str]:
    """Networks the backend is attached to itself (Docker's): a tunnel must not route them."""
    found = []
    for entry in addresses:
        name = entry.get("ifname", "")
        if name == "lo" or MANAGED.match(name):
            continue
        for info in entry.get("addr_info", []):
            if info.get("family") == "inet":
                found.append(str(ip_interface(f"{info['local']}/{info['prefixlen']}").network))
    return sorted(set(found))


def parse_dump(text: str) -> dict[str, dict]:
    """`wg show all dump` without the keys that must stay here: an interface line carries its
    private key and a peer line its preshared key; neither is copied."""
    shown: dict[str, dict] = {}
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) == 5:
            name, _private, public, port, _fwmark = fields
            shown[name] = {
                "public_key": public,
                "listen_port": int(port) if port.isdigit() else 0,
                "peers": [],
            }
        elif len(fields) == 9 and fields[0] in shown:
            name, public, _preshared, endpoint, allowed, handshake, rx, tx, keepalive = fields
            shown[name]["peers"].append(
                {
                    "public_key": public,
                    "endpoint": "" if endpoint == "(none)" else endpoint,
                    "allowed_ips": [] if allowed == "(none)" else allowed.split(","),
                    "latest_handshake": int(handshake),
                    "rx": int(rx),
                    "tx": int(tx),
                    "keepalive": int(keepalive) if keepalive.isdigit() else 0,
                }
            )
    return shown


def _network(dst: str) -> str:
    return "0.0.0.0/0" if dst == "default" else str(ip_network(dst, strict=False))
