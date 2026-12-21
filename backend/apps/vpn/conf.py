"""Reading a WireGuard client configuration (the `.conf` a server hands out for wg-quick).

Only the keys WireGuard itself needs are taken. wg-quick extras (`DNS`, `Table`, `PostUp` …) are
ignored: nothing from a pasted file is ever executed.
"""

from dataclasses import dataclass


class ConfigError(ValueError):
    pass


@dataclass(frozen=True, repr=False)  # repr=False: never log keys by accident
class ParsedConfig:
    private_key: str
    addresses: list[str]
    mtu: int | None
    peer_public_key: str
    preshared_key: str
    endpoint: str
    allowed_ips: list[str]
    keepalive: int


def parse(text: str) -> ParsedConfig:
    interface: dict[str, list[str]] = {}
    peers: list[dict[str, list[str]]] = []
    section: dict[str, list[str]] | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            name = line.strip("[] \t").lower()
            if name == "interface":
                section = interface
            elif name == "peer":
                section = {}
                peers.append(section)
            else:
                raise ConfigError(f"Line {number}: unknown section {line}.")
            continue
        key, sep, value = line.partition("=")
        if not sep or section is None:
            raise ConfigError(f"Line {number}: expected `Key = value` inside a section.")
        section.setdefault(key.strip().lower(), []).append(value.strip())

    if "privatekey" not in interface:
        raise ConfigError("No PrivateKey in [Interface].")
    if len(peers) != 1:
        raise ConfigError(f"Expected exactly one [Peer] section, found {len(peers)}.")
    peer = peers[0]
    for key, label in (("publickey", "PublicKey"), ("endpoint", "Endpoint")):
        if key not in peer:
            raise ConfigError(f"No {label} in [Peer].")
    return ParsedConfig(
        private_key=interface["privatekey"][-1],
        addresses=_items(interface.get("address", [])),
        mtu=_number(interface, "mtu", "MTU"),
        peer_public_key=peer["publickey"][-1],
        preshared_key=peer.get("presharedkey", [""])[-1],
        endpoint=peer["endpoint"][-1],
        allowed_ips=_items(peer.get("allowedips", [])),
        keepalive=_number(peer, "persistentkeepalive", "PersistentKeepalive") or 0,
    )


def _items(values: list[str]) -> list[str]:
    """`Address` and `AllowedIPs` are comma separated and may be repeated."""
    return [item.strip() for value in values for item in value.split(",") if item.strip()]


def _number(section: dict[str, list[str]], key: str, label: str) -> int | None:
    if key not in section:
        return None
    value = section[key][-1]
    if value.lower() == "off":
        return None
    if not value.isdigit():
        raise ConfigError(f"{label} must be a number.")
    return int(value)
