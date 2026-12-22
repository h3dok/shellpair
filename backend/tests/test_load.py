"""The load of a host in the corner of its terminals (`apps/terminals/load.py`)."""

import asyncio

import pytest

from apps.terminals.hub import hub
from apps.terminals.load import parse

from .conftest import make_ssh_host, make_user, requires_ssh


@pytest.fixture(autouse=True)
async def _cleanup_hub():
    yield
    await hub.close_all()


def test_a_line_of_numbers():
    line = "cpu  10 0 20 60 10 0 0 0 5 0|0.80 0.50 0.30 1/200 4242|1000|590\n"
    assert parse(line) == (100, 70, 41, 0.8)  # the guest time is not counted twice
    with pytest.raises(ValueError):
        parse("% Invalid command\n")


async def next_load(queue: asyncio.Queue) -> dict | None:
    async with asyncio.timeout(20):
        while True:
            kind, payload = await queue.get()
            if kind == "load":
                return payload


@requires_ssh
@pytest.mark.django_db(transaction=True)
async def test_terminals_of_a_host_share_one_monitor_that_ends_with_them():
    await make_user()
    host = await make_ssh_host()
    first = await hub.terminal("tab-1", str(host.id))
    second = await hub.terminal("tab-1", f"{host.id}:2")
    (_, one), (_, two) = first.attach(), second.attach()
    load = await next_load(one)
    assert 0 <= load["cpu"] <= 100 and 0 < load["memory"] <= 100 and load["load"] >= 0
    await next_load(two)
    assert len(hub._monitors) == 1
    assert b"/proc" not in bytes(first.scrollback)  # not in the operator's shell

    _, late = first.attach()  # another device sees the last numbers at once
    assert late.get_nowait()[0] == "load"

    monitor = hub._monitors[first.conn]
    await hub.close("tab-1", first.key)
    await hub.close("tab-1", second.key)
    await asyncio.wait_for(monitor, 10)
    assert hub._monitors == {} and first.conn.is_closed()
