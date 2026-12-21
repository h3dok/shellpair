"""Checks for the addresses and routes of a tunnel. Everything raises ValueError with a message
for the operator.

Tunnels share one routing table with the backend, so two of them cannot route the same network,
and none may take the default route or a network the backend itself sits on (Docker's).
IPv4 only inside a tunnel for now; the endpoint may be IPv6.
"""

from collections.abc import Iterable, Mapping
from ipaddress import IPv4Network, ip_interface, ip_network


def split_ipv6(values: Iterable[str]) -> tuple[list[str], list[str]]:
    """(IPv4 or unparsable, IPv6): an import drops the IPv6 part and says so."""
    v4: list[str] = []
    v6: list[str] = []
    for value in values:
        try:
            is_v6 = ip_interface(value.strip()).version == 6
        except ValueError:
            is_v6 = False
        (v6 if is_v6 else v4).append(value)
    return v4, v6


def check_addresses(values: object) -> list[str]:
    """Interface addresses in canonical form, e.g. `10.8.0.2/32`."""
    items = _strings(values, "Address")
    if not items:
        raise ValueError("Address: at least one address is needed.")
    out = []
    for item in items:
        try:
            address = ip_interface(item)
        except ValueError:
            raise ValueError(f"Address: {item} is not an IP address.") from None
        if address.version != 4:
            raise ValueError(f"Address: {item} is IPv6, only IPv4 works inside a tunnel for now.")
        out.append(str(address))
    return _unique(out)


def check_allowed_ips(values: object, what: str = "AllowedIPs") -> list[str]:
    """Routed networks in canonical form. Host bits are dropped (10.0.0.5/24 → 10.0.0.0/24)."""
    items = _strings(values, what)
    if not items:
        raise ValueError(f"{what}: at least one network is needed.")
    out = []
    for item in items:
        try:
            network = ip_network(item, strict=False)
        except ValueError:
            raise ValueError(f"{what}: {item} is not a network.") from None
        if network.version != 4:
            raise ValueError(f"{what}: {item} is IPv6, only IPv4 works inside a tunnel for now.")
        if network.prefixlen == 0:
            raise ValueError(
                f"{what}: 0.0.0.0/0 would send all of the backend's traffic into the tunnel. "
                "Put the networks behind the server there instead, e.g. 192.168.1.0/24."
            )
        out.append(str(network))
    return _unique(out)


def check_endpoint(value: str) -> str:
    """`host:port`, `1.2.3.4:port` or `[v6]:port`."""
    value = (value or "").strip()
    host, sep, port = value.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("Endpoint must look like host:port, e.g. vpn.example.com:51820.")
    if host.startswith("[") != host.endswith("]") or any(c.isspace() for c in host):
        raise ValueError("Endpoint must look like host:port, e.g. vpn.example.com:51820.")
    return f"{host}:{int(port)}"


def check_free(
    allowed_ips: Iterable[str], taken: Mapping[str, Iterable[str]], what: str = "AllowedIPs"
) -> None:
    """Two tunnels cannot route the same network: the second would silently take the first
    one's traffic. ``taken``: who already routes what, {label: networks}."""
    networks = [IPv4Network(n) for n in allowed_ips]
    for label, others in taken.items():
        for other in others:
            other_network = IPv4Network(other, strict=False)
            clash = next((n for n in networks if n.overlaps(other_network)), None)
            if clash is not None:
                raise ValueError(f"{what}: {clash} overlaps {other_network} of {label}.")


def check_subnet(value: str) -> str:
    """The VPN server's own network, canonical."""
    try:
        return str(IPv4Network((value or "").strip(), strict=False))
    except ValueError:
        raise ValueError(f"Subnet: {value} is not an IPv4 network, e.g. 10.88.0.0/24.") from None


def server_address(subnet: str) -> str:
    """The server takes the first address of its subnet."""
    return str(next(IPv4Network(subnet).hosts()))


def next_address(subnet: str, used: Iterable[str]) -> str:
    """The lowest free address for a new peer."""
    taken = {server_address(subnet), *used}
    for host in IPv4Network(subnet).hosts():
        if str(host) not in taken:
            return str(host)
    raise ValueError(f"Subnet {subnet} has no free address left.")


def _strings(values: object, what: str) -> list[str]:
    if not isinstance(values, list | tuple) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"{what}: expected a list of strings.")
    return [v.strip() for v in values if v.strip()]


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))
