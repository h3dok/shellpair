"""WireGuard configuration of this ShellPair instance.

Nothing here has an owner: the tunnels are routes of the one backend, so they belong to the
instance (like the agent's workspace), not to a user. The `wg` service (`manage.py wg_agent`)
is the only process that turns these rows into interfaces; see `agent.py`.

Two directions: a `Tunnel` is ShellPair dialing out to somebody's server; `Server` + `Peer` is the
other way round, hosts and sites behind NAT dialing in to ShellPair.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.inventory import crypto

from . import keys, networks
from .conf import ParsedConfig


class VPNState(models.Model):
    """One row: what the agent has to notice (`revision`) and what it reports (`status`)."""

    # Bumped on every change of the configuration; the agent polls it.
    revision = models.PositiveBigIntegerField(default=0)
    # Written by the agent: interfaces as WireGuard shows them, errors, the backend's networks.
    status = models.JSONField(default=dict)
    status_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def load(cls) -> "VPNState":
        return cls.objects.get_or_create(pk=1)[0]

    @classmethod
    def bump(cls) -> None:
        cls.objects.get_or_create(pk=1)
        cls.objects.filter(pk=1).update(revision=F("revision") + 1)


class Tunnel(models.Model):
    """An outgoing connection: ShellPair is a client of somebody's WireGuard server and reaches the
    networks behind it (`allowed_ips`), e.g. the LAN of an office with switches to configure."""

    name = models.CharField(max_length=100, unique=True)
    enabled = models.BooleanField(default=True)
    private_key_encrypted = models.TextField(editable=False)
    public_key = models.CharField(max_length=44, editable=False)
    # Our addresses inside the tunnel, e.g. ["10.8.0.2/32"].
    addresses = models.JSONField(default=list)
    mtu = models.PositiveIntegerField(null=True, blank=True)
    peer_public_key = models.CharField(max_length=44)
    preshared_key_encrypted = models.TextField(blank=True, editable=False)
    endpoint = models.CharField(max_length=255, help_text="host:port of the WireGuard server.")
    # Networks routed into the tunnel, e.g. ["192.168.1.0/24"].
    allowed_ips = models.JSONField(default=list)
    keepalive = models.PositiveSmallIntegerField(
        default=25, help_text="Seconds between keepalive packets, 0 = off."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def interface(self) -> str:
        return f"wgc{self.pk}"

    def set_private_key(self, value: str) -> None:
        value = keys.check_key(value, "private key")
        self.private_key_encrypted = crypto.encrypt(value)
        self.public_key = keys.public_key(value)

    def get_private_key(self) -> str:
        return crypto.decrypt(self.private_key_encrypted)

    def set_preshared_key(self, value: str) -> None:
        value = keys.check_key(value, "preshared key") if value else ""
        self.preshared_key_encrypted = crypto.encrypt(value) if value else ""

    def get_preshared_key(self) -> str:
        if not self.preshared_key_encrypted:
            return ""
        return crypto.decrypt(self.preshared_key_encrypted)

    def apply_config(self, parsed: ParsedConfig) -> list[str]:
        """Take everything from an imported `.conf`. Returns the IPv6 entries that were left out
        (only IPv4 works inside a tunnel for now). Raises ValueError on a bad key."""
        self.set_private_key(parsed.private_key)
        self.set_preshared_key(parsed.preshared_key)
        self.addresses, v6_addresses = networks.split_ipv6(parsed.addresses)
        self.allowed_ips, v6_allowed = networks.split_ipv6(parsed.allowed_ips)
        self.mtu = parsed.mtu
        self.peer_public_key = parsed.peer_public_key
        self.endpoint = parsed.endpoint
        self.keepalive = parsed.keepalive
        return [*v6_addresses, *v6_allowed]

    def config_text(self) -> str:
        """The configuration as it is used, keys included: what the edit form shows. Not the
        pasted text itself: lines WireGuard does not need (DNS, PostUp) and IPv6 entries are
        not kept."""
        lines = [
            "[Interface]",
            f"PrivateKey = {self.get_private_key()}",
            f"Address = {', '.join(self.addresses)}",
        ]
        if self.mtu:
            lines.append(f"MTU = {self.mtu}")
        lines += ["", "[Peer]", f"PublicKey = {self.peer_public_key}"]
        if self.preshared_key_encrypted:
            lines.append(f"PresharedKey = {self.get_preshared_key()}")
        lines += [f"Endpoint = {self.endpoint}", f"AllowedIPs = {', '.join(self.allowed_ips)}"]
        if self.keepalive:
            lines.append(f"PersistentKeepalive = {self.keepalive}")
        return "\n".join(lines) + "\n"

    def clean(self) -> None:
        try:
            self.addresses = networks.check_addresses(self.addresses)
            self.allowed_ips = networks.check_allowed_ips(self.allowed_ips)
            self.endpoint = networks.check_endpoint(self.endpoint)
            self.peer_public_key = keys.check_key(self.peer_public_key, "peer public key")
            if self.mtu is not None and not 576 <= self.mtu <= 9000:
                raise ValueError("MTU must be between 576 and 9000.")
            if self.keepalive > 3600:
                raise ValueError("Keepalive must be at most 3600 seconds.")
            networks.check_free(self.allowed_ips, routed_elsewhere(self))
        except ValueError as e:
            # Not keyed by field: the forms that edit a tunnel do not show every field.
            raise ValidationError(str(e)) from None


SERVER_INTERFACE = "wgs0"


class Server(models.Model):
    """One row: ShellPair as a WireGuard server that peers connect to."""

    enabled = models.BooleanField(default=True)
    private_key_encrypted = models.TextField(editable=False)
    public_key = models.CharField(max_length=44, editable=False)
    # What peers dial: the public name or address of this ShellPair, and the UDP port it listens on
    # (one of those docker-compose publishes, SHELLPAIR_WG_PORTS).
    host = models.CharField(max_length=255)
    port = models.PositiveIntegerField(default=51820)
    # Addresses inside the VPN: the server takes the first one, each peer gets the next free.
    subnet = models.CharField(max_length=18, default="10.88.0.0/24")

    def __str__(self) -> str:
        return f"WireGuard server {self.endpoint}"

    @classmethod
    def load(cls) -> "Server | None":
        return cls.objects.filter(pk=1).first()

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def address(self) -> str:
        return networks.server_address(self.subnet)

    @property
    def interface_address(self) -> str:
        return f"{self.address}/{self.subnet.partition('/')[2]}"

    def ensure_key(self) -> None:
        if not self.private_key_encrypted:
            private = keys.generate_private_key()
            self.private_key_encrypted = crypto.encrypt(private)
            self.public_key = keys.public_key(private)

    def get_private_key(self) -> str:
        return crypto.decrypt(self.private_key_encrypted)

    def clean(self) -> None:
        try:
            self.host = self.host.strip()
            if not 0 < self.port < 65536:
                raise ValueError("Port must be between 1 and 65535.")
            self.subnet = networks.check_subnet(self.subnet)
            stored = Server.objects.filter(pk=self.pk).values_list("subnet", flat=True).first()
            if stored and stored != self.subnet and Peer.objects.exists():
                raise ValueError(
                    f"Subnet: peers already have addresses in {stored}. Delete them before "
                    "changing it."
                )
            networks.check_free([self.subnet], routed_elsewhere(self), "Subnet")
        except ValueError as e:
            raise ValidationError(str(e)) from None


class Peer(models.Model):
    """A client of the server: a remote host to manage, the operator's laptop, anything. The
    name says which. Its private key is never stored: it is generated, shown once inside the
    client configuration, and can only be replaced (`new_keys`)."""

    name = models.CharField(max_length=100, unique=True)
    enabled = models.BooleanField(default=True)
    # The one thing a peer may start itself: opening ShellPair's own interface through the VPN (the
    # operator's laptop). Without it a peer only answers; every connection starts at ShellPair.
    ui_access = models.BooleanField(default=False)
    public_key = models.CharField(max_length=44, unique=True)
    preshared_key_encrypted = models.TextField(editable=False)
    address = models.GenericIPAddressField(protocol="IPv4", unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.address})"

    def new_keys(self) -> str:
        """Fresh key pair and preshared key. Returns the private key: the caller hands it out
        once, it is not kept."""
        private = keys.generate_private_key()
        self.public_key = keys.public_key(private)
        self.preshared_key_encrypted = crypto.encrypt(keys.generate_private_key())
        return private

    def get_preshared_key(self) -> str:
        return crypto.decrypt(self.preshared_key_encrypted)

    def client_config(self, server: Server, private_key: str) -> str:
        """The wg-quick file for the peer's side."""
        return "\n".join(
            [
                "[Interface]",
                f"PrivateKey = {private_key}",
                f"Address = {self.address}/32",
                "",
                "[Peer]",
                f"PublicKey = {server.public_key}",
                f"PresharedKey = {self.get_preshared_key()}",
                f"Endpoint = {server.endpoint}",
                f"AllowedIPs = {server.subnet}",
                # The peer is usually the one behind NAT: it keeps the path open.
                "PersistentKeepalive = 25",
                "",
            ]
        )


def routed_elsewhere(skip: models.Model | None = None) -> dict[str, list[str]]:
    """Networks that are routed already, {who: networks}, without ``skip`` itself. Disabled
    rows count too, so that switching one on later can never produce a conflict."""

    def other(row: models.Model) -> bool:
        return not (type(row) is type(skip) and row.pk == skip.pk)

    taken: dict[str, list[str]] = {}
    for tunnel in Tunnel.objects.all():
        if other(tunnel):
            taken[f"tunnel {tunnel.name}"] = tunnel.allowed_ips
    server = Server.load()
    if server is not None and other(server):
        taken["the VPN server's subnet"] = [server.subnet]
    state = VPNState.objects.filter(pk=1).first()
    local = (state.status or {}).get("local_networks") if state else None
    if local:
        taken["the backend's own network"] = local
    return taken


@receiver([post_save, post_delete], sender=Tunnel)
@receiver([post_save, post_delete], sender=Server)
@receiver([post_save, post_delete], sender=Peer)
def _changed(**_: object) -> None:
    VPNState.bump()
