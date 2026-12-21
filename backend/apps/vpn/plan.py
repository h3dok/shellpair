"""What has to be run to make the kernel match the configuration. Pure: state in, commands out,
so it is tested without WireGuard or privileges (`tests/test_vpn.py`); `system.py` reads the
state and runs the commands.

Keys only ever travel on a command's stdin (`wg syncconf <if> /dev/stdin`), never in argv.
"""

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from ipaddress import ip_address, ip_interface, ip_network

# Interfaces this module owns: wgc<N> = outgoing tunnel N, wgs<N> = the server. Anything else
# in the namespace (eth0, somebody's own wg0) is never touched.
MANAGED = re.compile(r"^wg[cs]\d+$")

# WireGuard renews the handshake every ~2 minutes while traffic flows; older = not connected.
STALE_HANDSHAKE = 180


FIREWALL_TABLE = "shellpair_vpn"
# ShellPair's interface as a browser needs it: the frontend, and the backend for WebSockets.
UI_PORTS = (3000, 8000)


def firewall(ui_sources: Iterable[str] = ()) -> str:
    """The nftables ruleset for the tunnel interfaces.

    Only ShellPair starts connections: from a tunnel come answers to what the backend began, and
    ping. Otherwise everybody on the far side (a server we are a client of, a peer) could open
    the backend's own ports. Nothing is forwarded: peers do not see each other through ShellPair.
    ``ui_sources``: VPN addresses of the peers allowed to open ShellPair's interface (WireGuard
    only accepts a peer's packets from its own address, so the address is the peer).
    Loaded atomically (`nft -f`), so it is safe to load again.
    """
    ui_rule = ""
    sources = sorted(set(ui_sources))
    if sources:
        ports = ", ".join(str(port) for port in UI_PORTS)
        ui_rule = (
            f'        iifname "wgs*" ip saddr {{ {", ".join(sources)} }} '
            f"tcp dport {{ {ports} }} accept\n"
        )
    return f"""\
table inet {FIREWALL_TABLE}
delete table inet {FIREWALL_TABLE}
table inet {FIREWALL_TABLE} {{
    chain input {{
        type filter hook input priority filter; policy accept;
        iifname != "wgc*" iifname != "wgs*" accept
        ct state established,related accept
        icmp type echo-request accept
{ui_rule}        drop
    }}
    chain forward {{
        type filter hook forward priority filter; policy accept;
        iifname "wgc*" drop
        iifname "wgs*" drop
        oifname "wgc*" drop
        oifname "wgs*" drop
    }}
}}
"""


@dataclass(frozen=True, repr=False)
class Peer:
    public_key: str
    allowed_ips: tuple[str, ...]
    endpoint: str = ""
    preshared_key: str = ""
    keepalive: int = 0


@dataclass(frozen=True, repr=False)  # repr=False: never log keys by accident
class Interface:
    name: str
    private_key: str
    addresses: tuple[str, ...]
    peers: tuple[Peer, ...]
    listen_port: int | None = None
    mtu: int | None = None

    def wg_config(self) -> str:
        lines = ["[Interface]", f"PrivateKey = {self.private_key}"]
        if self.listen_port:
            lines.append(f"ListenPort = {self.listen_port}")
        for peer in self.peers:
            lines += ["[Peer]", f"PublicKey = {peer.public_key}"]
            if peer.preshared_key:
                lines.append(f"PresharedKey = {peer.preshared_key}")
            if peer.endpoint:
                lines.append(f"Endpoint = {peer.endpoint}")
            lines.append(f"AllowedIPs = {', '.join(peer.allowed_ips)}")
            if peer.keepalive:
                lines.append(f"PersistentKeepalive = {peer.keepalive}")
        return "\n".join(lines) + "\n"

    def digest(self) -> str:
        return hashlib.sha256(self.wg_config().encode()).hexdigest()

    def routes(self) -> set[str]:
        """Networks to route into the interface, minus those its own addresses already give
        (an address 10.8.0.2/24 makes the kernel add 10.8.0.0/24 itself)."""
        connected = [ip_interface(a).network for a in self.addresses]
        return {
            n
            for peer in self.peers
            for n in peer.allowed_ips
            if not any(ip_network(n).subnet_of(c) for c in connected)
        }


@dataclass
class LinkState:
    """An existing managed interface, as `ip` and `wg` report it."""

    up: bool = False
    mtu: int = 0
    addresses: set[str] = field(default_factory=set)
    # Routes we added (the kernel's own connected routes are not listed).
    routes: set[str] = field(default_factory=set)
    # Peer public key → unix time of the last handshake (0 = never).
    handshakes: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Command:
    iface: str
    argv: tuple[str, ...]
    input: str | None = field(default=None, repr=False)
    # Set on the command that loads the WireGuard configuration: remembered once it succeeded.
    digest: str = ""


def plan(
    desired: list[Interface],
    actual: dict[str, LinkState],
    applied: dict[str, str],
    now: float,
) -> list[Command]:
    """``applied``: interface → digest of the WireGuard configuration loaded last (the agent's
    memory; empty after a restart, so everything is loaded once more, which is harmless)."""
    commands: list[Command] = []
    wanted = {iface.name for iface in desired}
    for name in sorted(actual):
        if MANAGED.match(name) and name not in wanted:
            commands.append(Command(name, ("ip", "link", "del", name)))

    for iface in desired:
        name = iface.name
        state = actual.get(name)
        created = state is None
        if state is None:
            commands.append(Command(name, ("ip", "link", "add", name, "type", "wireguard")))
            state = LinkState()
        loaded = created or applied.get(name) != iface.digest()
        if loaded:
            commands.append(
                Command(
                    name,
                    ("wg", "syncconf", name, "/dev/stdin"),
                    input=iface.wg_config(),
                    digest=iface.digest(),
                )
            )
        for address in sorted(state.addresses - set(iface.addresses)):
            commands.append(Command(name, ("ip", "address", "del", address, "dev", name)))
        for address in sorted(set(iface.addresses) - state.addresses):
            commands.append(Command(name, ("ip", "address", "add", address, "dev", name)))
        if iface.mtu and state.mtu != iface.mtu:
            commands.append(Command(name, ("ip", "link", "set", name, "mtu", str(iface.mtu))))
        if not state.up:
            commands.append(Command(name, ("ip", "link", "set", name, "up")))
        routes = iface.routes()
        for route in sorted(state.routes - routes):
            commands.append(Command(name, ("ip", "route", "del", route, "dev", name)))
        for route in sorted(routes - state.routes):
            commands.append(Command(name, ("ip", "route", "replace", route, "dev", name)))
        if not loaded:
            commands += _resolve_again(iface, state, now)
    return commands


def _resolve_again(iface: Interface, state: LinkState, now: float) -> list[Command]:
    """WireGuard resolves an endpoint's DNS name once, when it is set. A server on a dynamic
    address (an office router behind DDNS) would be lost at its next address change, so a peer
    that stopped answering gets its endpoint set again, which resolves the name anew."""
    commands = []
    for peer in iface.peers:
        if not peer.endpoint or _is_ip(peer.endpoint):
            continue
        if now - state.handshakes.get(peer.public_key, 0) > STALE_HANDSHAKE:
            commands.append(
                Command(
                    iface.name,
                    ("wg", "set", iface.name, "peer", peer.public_key, "endpoint", peer.endpoint),
                )
            )
    return commands


def _is_ip(endpoint: str) -> bool:
    try:
        ip_address(endpoint.rpartition(":")[0].strip("[]"))
    except ValueError:
        return False
    return True
