"""
Which hosts are online (`apps/inventory/probe.py`): a TCP connection to the SSH port, for the
sidebar (`GET /api/inventory/groups/<id>/status/`) and for the agent's `list_hosts`.
"""

import socket

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.agent import tooling
from apps.agent.tooling import AgentDeps
from apps.inventory import probe
from apps.inventory.models import Group, Host

pytestmark = [pytest.mark.django_db(transaction=True)]


@pytest.fixture
def listening():
    """A port that answers: a listening socket takes the connection without anyone accepting it."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


@pytest.fixture
def closed():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    return port


def make_hosts(listening: int, closed: int) -> tuple[Host, Host, Host]:
    group = Group.objects.create(name="Probe")
    up = Host.objects.create(group=group, name="up", hostname="127.0.0.1", port=listening)
    down = Host.objects.create(group=group, name="down", hostname="127.0.0.1", port=closed)
    behind = Host.objects.create(
        group=group, name="behind", hostname="127.0.0.1", port=listening, jump_host=up
    )
    return up, down, behind


async def test_a_host_is_online_when_its_port_answers_and_that_is_remembered(listening, closed):
    up, down, behind = await sync_to_async(make_hosts)(listening, closed)
    status = await probe.online([up, down, behind])
    # A host behind a jump host is not tried: only an SSH connection through that host reaches it.
    assert status == {up.id: True, down.id: False, behind.id: None}
    assert (await Host.objects.aget(pk=up.id)).last_seen == up.last_seen is not None
    assert (await Host.objects.aget(pk=down.id)).last_seen is None

    listed = {h["name"]: h for h in await tooling.list_hosts(AgentDeps(host_ids=[up.id]))}
    assert listed["up"]["online"] is True and listed["up"]["last_seen"]
    assert listed["down"]["online"] is False and listed["down"]["last_seen"] is None
    assert listed["behind"]["online"] is None


def test_the_sidebar_asks_for_the_status_of_a_group(listening, closed):
    up, down, behind = make_hosts(listening, closed)
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_user("op", password="pw"))
    body = client.get(f"/api/inventory/groups/{up.group_id}/status/").json()
    assert body[str(up.id)]["online"] is True and body[str(up.id)]["last_seen"]
    assert body[str(down.id)] == {"online": False, "last_seen": None}
    assert body[str(behind.id)]["online"] is None
