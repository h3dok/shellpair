"""A host reached through another one (ProxyJump), against in-process SSH servers."""

import asyncssh
import pytest
from asgiref.sync import sync_to_async
from rest_framework.test import APIClient

from apps.inventory.models import Group, Host
from apps.terminals import ssh
from apps.terminals.hub import hub

from . import sftpkit

pytestmark = pytest.mark.django_db(transaction=True)


class _Jump(sftpkit._Server):
    """An SSH server that forwards TCP connections and counts them."""

    forwarded: list[tuple[str, int]] = []

    def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
        _Jump.forwarded.append((dest_host, dest_port))
        return True


async def _listen(factory):
    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=factory,
        server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
    )
    return server, server.sockets[0].getsockname()[1]


@pytest.fixture
async def hosts():
    _Jump.forwarded = []
    user = await sftpkit.make_user()
    bastion_srv, bastion_port = await _listen(_Jump)
    inner_srv, inner_port = await _listen(sftpkit._Server)
    bastion = await sftpkit.make_host(bastion_port, "bastion")
    inner = await sftpkit.make_host(inner_port, "inner", jump_host=bastion)
    yield user, bastion, inner
    await hub.close_all()
    for server in (bastion_srv, inner_srv):
        server.close()
        await server.wait_closed()


async def test_the_connection_goes_through_the_jump_host(hosts, monkeypatch):
    _user, _bastion, inner = hosts
    tunnels, plain = [], ssh._connect

    async def spy(target, tunnel):
        tunnels.append(tunnel)
        return await plain(target, tunnel)

    monkeypatch.setattr(ssh, "_connect", spy)
    conn = await hub.get_connection(inner.id)
    assert _Jump.forwarded == [("127.0.0.1", inner.port)]
    # Both host keys were pinned on the way, each on its own host.
    keys = await sync_to_async(lambda: set(Host.objects.values_list("host_key", flat=True)))()
    assert len(keys) == 2 and "" not in keys
    # The connection to the jump host is this one's own: it goes when this one does.
    assert tunnels[0] is None and not tunnels[1].is_closed()
    conn.close()
    await conn.wait_closed()
    await tunnels[1].wait_closed()


async def test_a_refusing_jump_host_is_a_connect_error(hosts):
    _user, bastion, inner = hosts
    # The inner server does not forward: reaching the bastion through it fails cleanly.
    await sync_to_async(Host.objects.filter(pk=inner.pk).update)(jump_host=None)
    await sync_to_async(Host.objects.filter(pk=bastion.pk).update)(jump_host=inner)
    with pytest.raises(ssh.ConnectError, match="through 127.0.0.1"):
        await hub.get_connection(bastion.id)


async def test_a_loop_in_the_database_does_not_hang(hosts):
    _user, bastion, inner = hosts
    await sync_to_async(Host.objects.filter(pk=bastion.pk).update)(jump_host=inner)
    with pytest.raises(ssh.ConnectError, match="loop"):
        await ssh.load_target(inner.id)


def test_the_api_refuses_loops(db, django_user_model):
    me = django_user_model.objects.create_user("me", password="pw")
    group = Group.objects.create(name="G")
    a = Host.objects.create(group=group, name="a", hostname="a")
    b = Host.objects.create(group=group, name="b", hostname="b", jump_host=a)
    c = Host.objects.create(group=group, name="c", hostname="c", jump_host=b)
    api = APIClient()
    api.force_authenticate(me)
    url = "/api/inventory/hosts/{}/"
    assert api.patch(url.format(a.id), {"jump_host": a.id}, format="json").status_code == 400
    assert api.patch(url.format(a.id), {"jump_host": c.id}, format="json").status_code == 400
    assert api.patch(url.format(a.id), {"jump_host": 999999}, format="json").status_code == 400
    r = api.patch(url.format(c.id), {"jump_host": a.id}, format="json")
    assert r.status_code == 200 and r.json()["jump_host"] == a.id
    assert api.patch(url.format(c.id), {"jump_host": None}, format="json").json()["jump_host"] is None


def test_a_host_is_marked_as_a_jump_host(db, django_user_model):
    api = APIClient()
    api.force_authenticate(django_user_model.objects.create_user("me", password="pw"))
    host = Host.objects.create(group=Group.objects.create(name="G"), name="a", hostname="a")
    url = f"/api/inventory/hosts/{host.id}/"
    assert api.get(url).json()["is_jump_host"] is False
    assert api.patch(url, {"is_jump_host": True}, format="json").json()["is_jump_host"] is True
