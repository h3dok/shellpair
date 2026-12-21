"""Opening SSH connections from inventory data. Credentials are decrypted only here, in-process."""

import asyncio
import contextlib
from dataclasses import dataclass

import asyncssh
from asgiref.sync import sync_to_async

from apps.inventory.models import Credential, Host


class HostKeyMismatch(Exception):
    pass


class ConnectError(Exception):
    pass


@dataclass(frozen=True, repr=False)  # repr=False: never log secrets by accident
class ConnectTarget:
    host_id: int
    hostname: str
    port: int
    username: str
    password: str | None
    private_key: str | None
    pinned_host_key: str
    # The host this one is reached through (ProxyJump), itself possibly behind another.
    jump: "ConnectTarget | None" = None


@sync_to_async
def load_target(host_id: int) -> ConnectTarget:
    return _load_target(host_id, frozenset())


def _load_target(host_id: int, seen: frozenset[int]) -> ConnectTarget:
    host = Host.objects.select_related("credential__ssh_key").filter(pk=host_id).first()
    if host is None:
        raise ConnectError(f"Host {host_id} not found")
    if host_id in seen:
        raise ConnectError(f"Host {host.name} is reached through itself (jump hosts form a loop)")
    cred = host.credential
    if cred is None:
        raise ConnectError(f"Host {host.name} has no credential configured")
    is_key = cred.auth_type == Credential.AuthType.KEY
    if is_key and cred.ssh_key is None:
        raise ConnectError(f"Login {cred.username} of host {host.name} has no SSH key")
    return ConnectTarget(
        host_id=host.pk,
        hostname=host.hostname,
        port=host.port,
        username=cred.username,
        password=None if is_key else cred.get_secret(),
        private_key=cred.ssh_key.get_private_key() if is_key and cred.ssh_key else None,
        pinned_host_key=host.host_key,
        jump=_load_target(host.jump_host_id, seen | {host_id})
        if host.jump_host_id
        else None,
    )


@sync_to_async
def host_exists(host_id: int) -> bool:
    return Host.objects.filter(pk=host_id).exists()


@sync_to_async
def _pin_host_key(host_id: int, key: str) -> None:
    # Only pin if still empty, so a concurrent reset/pin isn't overwritten.
    Host.objects.filter(pk=host_id, host_key="").update(host_key=key)


class _TofuClient(asyncssh.SSHClient):
    """Trust-on-first-use host key check against the key pinned in the inventory."""

    def __init__(self, pinned: str) -> None:
        self.pinned = pinned
        self.presented: str | None = None

    def validate_host_public_key(self, host, addr, port, key: asyncssh.SSHKey) -> bool:
        presented = key.export_public_key("openssh").decode().strip()
        self.presented = presented
        if not self.pinned:
            return True
        return _key_body(presented) == _key_body(self.pinned)


def _key_body(openssh_key: str) -> str:
    # "<type> <base64> [comment]" → compare type + key material, ignore the comment.
    return " ".join(openssh_key.split()[:2])


async def connect(target: ConnectTarget) -> asyncssh.SSHClientConnection:
    """
    A connection to the host. Behind a jump host it gets a connection to that one first, of its
    own (not the hub's shared one, which closes with its last terminal), closed with this one.
    """
    if target.jump is None:
        return await _connect(target, None)
    tunnel = await connect(target.jump)
    try:
        conn = await _connect(target, tunnel)
    except BaseException:
        tunnel.close()
        raise
    asyncio.ensure_future(_close_after(conn, tunnel))
    return conn


async def _close_after(conn: asyncssh.SSHClientConnection, tunnel: asyncssh.SSHClientConnection):
    with contextlib.suppress(Exception):
        await conn.wait_closed()
    tunnel.close()


async def _connect(
    target: ConnectTarget, tunnel: asyncssh.SSHClientConnection | None
) -> asyncssh.SSHClientConnection:
    client = _TofuClient(target.pinned_host_key)
    kwargs: dict = {
        "username": target.username,
        # A non-empty "known hosts" with no trusted keys makes asyncssh defer to the client hook.
        "known_hosts": ([], [], []),
        "agent_path": None,
        "client_keys": [],
        "connect_timeout": 15,
        "keepalive_interval": 30,
    }
    if tunnel is not None:
        kwargs["tunnel"] = tunnel
    if target.private_key:
        kwargs["client_keys"] = [asyncssh.import_private_key(target.private_key)]
    else:
        kwargs["password"] = target.password
    try:
        conn, _ = await asyncssh.create_connection(
            lambda: client, target.hostname, target.port, **kwargs
        )
    except asyncssh.HostKeyNotVerifiable as e:
        raise HostKeyMismatch(
            f"Host key for {target.hostname}:{target.port} does not match the pinned key. "
            "If the server was reinstalled, use Reset host key in the host's ⋯ menu."
        ) from e
    except (OSError, asyncssh.Error) as e:
        via = f" (through {target.jump.hostname})" if target.jump else ""
        raise ConnectError(f"{target.hostname}:{target.port}{via}: {e}") from e
    if not target.pinned_host_key and client.presented:
        await _pin_host_key(target.host_id, client.presented)
    return conn
