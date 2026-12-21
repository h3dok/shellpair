"""The WireGuard agent: makes the kernel match the database and reports back.

Runs as its own service (`manage.py wg_agent`, the `wg` container), the only one with
CAP_NET_ADMIN. The backend shares its network namespace, so a tunnel is just a route for
them and the SSH code does not know about VPNs at all. Nothing is pushed to the agent: it polls
`VPNState.revision` (one tiny query), which also works without Redis.
"""

import hashlib
import logging
import time

from django.utils import timezone

from . import models, system
from .models import Server, Tunnel, VPNState
from .plan import FIREWALL_TABLE, Command, Interface, Peer, firewall, plan

log = logging.getLogger(__name__)

POLL = 2  # seconds between looks at the revision
RECONCILE_EVERY = 30  # also without a change: repairs drift, retries failures, re-resolves DNS
REPORT_EVERY = 10


def desired_state() -> list[Interface]:
    """Enabled tunnels and the server as interfaces. Keys are decrypted only here, in the
    agent's process."""
    interfaces = [
        Interface(
            name=tunnel.interface,
            private_key=tunnel.get_private_key(),
            addresses=tuple(tunnel.addresses),
            mtu=tunnel.mtu,
            peers=(
                Peer(
                    public_key=tunnel.peer_public_key,
                    allowed_ips=tuple(tunnel.allowed_ips),
                    endpoint=tunnel.endpoint,
                    preshared_key=tunnel.get_preshared_key(),
                    keepalive=tunnel.keepalive,
                ),
            ),
        )
        for tunnel in Tunnel.objects.filter(enabled=True)
    ]
    server = Server.load()
    if server is not None and server.enabled:
        interfaces.append(
            Interface(
                name=models.SERVER_INTERFACE,
                private_key=server.get_private_key(),
                addresses=(server.interface_address,),
                listen_port=server.port,
                # Peers dial in, so they have no endpoint here, and they send the keepalives.
                peers=tuple(
                    Peer(
                        public_key=peer.public_key,
                        allowed_ips=(f"{peer.address}/32",),
                        preshared_key=peer.get_preshared_key(),
                    )
                    for peer in models.Peer.objects.filter(enabled=True)
                ),
            )
        )
    return interfaces


def ui_sources() -> list[str]:
    """VPN addresses of the peers that may open ShellPair's interface."""
    return list(
        models.Peer.objects.filter(enabled=True, ui_access=True).values_list("address", flat=True)
    )


def execute(commands: list[Command], applied: dict[str, str]) -> dict[str, str]:
    """Run the plan. A failure stops the rest of that interface only; returns its error."""
    errors: dict[str, str] = {}
    for command in commands:
        if command.iface in errors:
            continue
        try:
            system.run(command.argv, command.input)
        except system.CommandError as e:
            errors[command.iface] = str(e)
            applied.pop(command.iface, None)  # load the configuration again next time
            log.warning("vpn: %s", e)
            continue
        log.info("vpn: %s", " ".join(command.argv))
        if command.digest:
            applied[command.iface] = command.digest
        elif command.argv[:3] == ("ip", "link", "del"):
            applied.pop(command.iface, None)
    return errors


class Agent:
    def __init__(self) -> None:
        self.applied: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self.firewall = ""  # digest of the ruleset loaded by this process
        self.local_networks: list[str] = []
        self.revision: int | None = None
        self.reconciled_at = 0.0
        self.reported_at = 0.0

    def reconcile(self) -> None:
        try:
            actual, self.local_networks, _ = system.read_state()
            firewall_error = self.ensure_firewall()
            # Fail closed: without the firewall a tunnel would expose the backend's own ports
            # to the far side, so nothing stays up.
            desired = [] if firewall_error else desired_state()
            commands = plan(desired, actual, self.applied, time.time())
            self.errors = execute(commands, self.applied)
            if firewall_error:
                self.errors["firewall"] = firewall_error
        except system.CommandError as e:
            # `ip` / `wg` themselves do not work (no CAP_NET_ADMIN, no kernel module).
            self.errors = {"": str(e)}
            log.error("vpn: %s", e)

    def ensure_firewall(self) -> str:
        """Load the ruleset when it is not the one in the kernel. Returns the error, if any."""
        ruleset = firewall(ui_sources())
        digest = hashlib.sha256(ruleset.encode()).hexdigest()
        try:
            if self.firewall == digest:
                # Still there? Somebody may have flushed the ruleset.
                system.run(["nft", "list", "table", "inet", FIREWALL_TABLE])
                return ""
        except system.CommandError:
            pass
        try:
            system.run(["nft", "-f", "/dev/stdin"], input=ruleset)
        except system.CommandError as e:
            self.firewall = ""
            log.error("vpn: firewall: %s", e)
            return str(e)
        self.firewall = digest
        log.info("vpn: firewall loaded")
        return ""

    def report(self) -> None:
        try:
            interfaces = system.parse_dump(system.run(["wg", "show", "all", "dump"]))
        except system.CommandError as e:
            interfaces, self.errors = {}, {**self.errors, "": str(e)}
        VPNState.objects.filter(pk=1).update(
            status={
                "interfaces": interfaces,
                "errors": self.errors,
                "local_networks": self.local_networks,
            },
            status_at=timezone.now(),
        )

    def step(self) -> None:
        """One turn of the loop."""
        revision = VPNState.load().revision
        now = time.monotonic()
        changed = revision != self.revision
        if changed or now - self.reconciled_at >= RECONCILE_EVERY:
            self.revision = revision
            self.reconciled_at = now
            self.reconcile()
        if changed or now - self.reported_at >= REPORT_EVERY:
            self.reported_at = now
            self.report()
