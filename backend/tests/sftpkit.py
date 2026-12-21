"""In-process SSH/SFTP servers for the file-tool tests (no docker needed)."""

import contextlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import asyncssh
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model

from apps.agent.tooling import AgentDeps
from apps.inventory.models import Credential, Group, Host
from apps.terminals.hub import hub


class _Server(asyncssh.SSHServer):
    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return (username, password) == ("shellpair", "shellpair")


async def serve(root: Path, *, sftp: bool = True):
    """Serve `root` as the chrooted file system of an SSH server; returns (server, port)."""
    root.mkdir(parents=True, exist_ok=True)
    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=_Server,
        server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
        sftp_factory=(lambda chan: asyncssh.SFTPServer(chan, chroot=os.fsencode(root)))
        if sftp
        else None,
    )
    return server, server.sockets[0].getsockname()[1]


@sync_to_async
def make_host(port: int, name: str, **extra) -> Host:
    group, _ = Group.objects.get_or_create(name="Dev")
    cred = Credential(username="shellpair")
    cred.set_secret("shellpair")
    cred.save()
    return Host.objects.create(
        group=group, name=name, hostname="127.0.0.1", port=port, credential=cred, **extra
    )


@sync_to_async
def make_user(username: str = "op"):
    return get_user_model().objects.create_user(username, password="pw")


@dataclass
class Env:
    """A user and one or more hosts, each backed by its own directory (`roots[i]`)."""

    user: object
    hosts: list[Host] = field(default_factory=list)
    roots: list[Path] = field(default_factory=list)
    servers: list = field(default_factory=list)

    def deps(self, *hosts: Host) -> AgentDeps:
        chosen = hosts or tuple(self.hosts)
        return AgentDeps(session_id=None, host_ids=[h.id for h in chosen])


@contextlib.asynccontextmanager
async def environment(tmp_path: Path, names=("web",), *, sftp: bool = True, **host_extra):
    user = await make_user()
    env = Env(user=user)
    try:
        for name in names:
            root = tmp_path / f"srv-{name}"
            server, port = await serve(root, sftp=sftp)
            env.servers.append(server)
            env.roots.append(root)
            env.hosts.append(await make_host(port, name, **host_extra))
        yield env
    finally:
        await hub.close_all()  # before the servers: wait_closed() waits for open connections
        for server in env.servers:
            server.close()
            await server.wait_closed()
