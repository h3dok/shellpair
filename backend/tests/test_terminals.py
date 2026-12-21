import asyncio
import json

import pytest
from asgiref.sync import sync_to_async
from channels.testing.websocket import WebsocketCommunicator
from django.test import AsyncClient

from apps.agent.models import AgentSession
from apps.inventory.models import Host
from apps.terminals.hub import hub
from config.asgi import application

from .conftest import make_ssh_host, make_user, requires_ssh, session_cookie

pytestmark = [pytest.mark.django_db(transaction=True), requires_ssh]

ORIGIN = (b"origin", b"http://localhost")


async def ws(cookie: bytes) -> WebsocketCommunicator:
    comm = WebsocketCommunicator(application, "/ws/terminal/", headers=[ORIGIN, (b"cookie", cookie)])
    connected, _ = await comm.connect()
    assert connected
    return comm


async def read_until(comm: WebsocketCommunicator, needle: bytes, timeout: float = 10) -> bytes:
    buf = b""
    async with asyncio.timeout(timeout):
        while needle not in buf:
            msg = await comm.receive_output()
            if msg["type"] == "websocket.send" and msg.get("bytes"):
                buf += msg["bytes"]
    return buf


async def json_msg(comm: WebsocketCommunicator) -> dict:
    while True:
        msg = await comm.receive_output(timeout=15)
        if msg.get("text"):
            return json.loads(msg["text"])


@sync_to_async
def make_tab(*panes: str, session_id: str = "tab-1") -> None:
    AgentSession.objects.create(id=session_id, panes=list(panes))


def attach(key, session_id: str = "tab-1") -> str:
    return json.dumps({"type": "attach", "session_id": session_id, "key": str(key)})


@pytest.fixture(autouse=True)
async def _cleanup_hub():
    yield
    await hub.close_all()


async def test_attach_run_command_and_reattach_with_scrollback():
    user = await make_user()
    cookie = await session_cookie(user)
    host = await make_ssh_host()
    await make_tab(str(host.id))

    comm = await ws(cookie)
    await comm.send_to(text_data=attach(host.id))
    hello = await json_msg(comm)
    assert hello == {"type": "session", "host_id": host.id}, hello

    await comm.send_to(bytes_data=b"echo marker-$((40+2))\n")
    await read_until(comm, b"marker-42")
    await comm.disconnect()  # browser gone; the terminal must survive
    assert hub.find("tab-1", str(host.id)) is not None

    comm2 = await ws(cookie)
    await comm2.send_to(text_data=attach(host.id))
    assert (await json_msg(comm2))["type"] == "session"
    await read_until(comm2, b"marker-42")  # replayed from scrollback
    await comm2.disconnect()

    # The pane is closed through the session: the shell ends with it.
    client = AsyncClient()
    await client.aforce_login(user)
    resp = await client.post(
        "/api/agent/sessions/tab-1/panes/close/",
        json.dumps({"pane": str(host.id)}),
        content_type="application/json",
    )
    assert resp.status_code == 200 and resp.json() == {"panes": [], "hidden": [], "attached": []}
    assert hub.find("tab-1", str(host.id)) is None


async def test_only_a_pane_of_the_tab_gets_a_terminal():
    user = await make_user()
    host = await make_ssh_host()
    await make_tab("agent")

    comm = await ws(await session_cookie(user))
    await comm.send_to(text_data=attach(host.id))
    assert await json_msg(comm) == {"type": "exit", "status": None, "gone": True}
    await comm.send_to(text_data=attach(host.id, session_id="nope"))
    assert (await json_msg(comm))["gone"] is True
    await comm.disconnect()
    assert hub.terminals == {}


async def test_reattach_on_the_same_socket_after_shell_exit():
    user = await make_user()
    host = await make_ssh_host()
    await make_tab(str(host.id))

    comm = await ws(await session_cookie(user))
    await comm.send_to(text_data=attach(host.id))
    assert (await json_msg(comm))["type"] == "session"
    await comm.send_to(bytes_data=b"exit\n")
    while (await json_msg(comm))["type"] != "exit":
        pass

    # "press Enter to reconnect": the client attaches again over the same socket.
    await comm.send_to(text_data=attach(host.id))
    assert (await json_msg(comm))["type"] == "session"
    await comm.disconnect()


async def test_host_key_is_pinned_on_first_connect():
    host = await make_ssh_host()
    await hub.terminal("tab-1", str(host.id))
    await hub.close("tab-1", str(host.id))
    pinned = await sync_to_async(lambda: Host.objects.get(pk=host.pk).host_key)()
    assert pinned.startswith(("ssh-ed25519 ", "ecdsa-", "ssh-rsa "))


async def test_host_key_mismatch_is_rejected():
    user = await make_user()
    cookie = await session_cookie(user)
    fake = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
    host = await make_ssh_host(host_key=fake)
    await make_tab(str(host.id))

    comm = await ws(cookie)
    await comm.send_to(text_data=attach(host.id))
    msg = await json_msg(comm)
    assert msg["type"] == "error"
    assert "does not match" in msg["message"]
    await comm.disconnect()
