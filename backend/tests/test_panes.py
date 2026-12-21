"""
What is open in a tab is the backend's (`apps/agent/panes.py`): the pane endpoints, the hosts that
come and go with panes, and the agent's `open_in_tab`.
"""

import json

import pytest
from channels.testing.websocket import WebsocketCommunicator
from django.test import AsyncClient
from rest_framework.test import APIClient

from apps.agent import panes, tooling
from apps.agent.models import AgentSession, ToolCallAudit
from config.asgi import application

from .conftest import make_user, session_cookie
from .sftpkit import make_host

pytestmark = [pytest.mark.django_db(transaction=True)]

ORIGIN = (b"origin", b"http://localhost")


async def setup(session_id: str = "t1", **fields):
    user = await make_user()
    await AgentSession.objects.acreate(id=session_id, **fields)
    client = AsyncClient()
    await client.aforce_login(user)
    return user, client


async def post(client: AsyncClient, path: str, body: dict):
    return await client.post(
        f"/api/agent/sessions/{path}", json.dumps(body), content_type="application/json"
    )


async def stored(session_id: str = "t1") -> AgentSession:
    return await AgentSession.objects.prefetch_related("hosts").aget(pk=session_id)


@pytest.mark.parametrize(
    "pane, kind",
    [("7", "terminal"), ("7:2", "terminal"), ("note:a/b.md", "note"), ("file:7:/etc/hosts", "file"),
     ("files:7", "files"), ("files:7:2", "files"), ("agent", "agent"),
     ("snippets", "snippets")],
)
def test_pane_ids(pane, kind):
    assert panes.kind(pane) == kind


@pytest.mark.parametrize(
    "pane", ["", "x", "0", "7:0", "note:", "file:7:etc", "file:x:/a", "files", "files:0", 7, None, "a\nb"]
)
def test_what_is_not_a_pane(pane):
    with pytest.raises(panes.PaneError):
        panes.kind(pane)


async def test_panes_open_and_close_and_every_device_hears():
    user, client = await setup()
    host = await make_host(1, "web-01")
    comm = WebsocketCommunicator(
        application, "/ws/sessions/t1/", headers=[ORIGIN, (b"cookie", await session_cookie(user))]
    )
    assert (await comm.connect())[0]
    await comm.receive_json_from()  # the state on connect

    first = await post(client, "t1/panes/", {"terminal": host.id})
    assert first.json() == {"pane": str(host.id), "panes": [str(host.id)], "hidden": [], "attached": []}
    assert await comm.receive_json_from() == {"type": "panes", "panes": [str(host.id)], "hidden": [], "attached": []}
    # One more terminal on the host gets the next key; a pane that is open is not added twice.
    assert (await post(client, "t1/panes/", {"terminal": host.id})).json()["pane"] == f"{host.id}:2"
    await post(client, "t1/panes/", {"pane": "note:plan.md"})
    again = await post(client, "t1/panes/", {"pane": "note:plan.md"})
    assert again.json()["panes"] == [str(host.id), f"{host.id}:2", "note:plan.md"]
    # A terminal brings its host into the session: the agent may use what is open in the tab.
    assert [h.id for h in (await stored()).hosts.all()] == [host.id]

    closed = await post(client, "t1/panes/close/", {"pane": f"{host.id}:2"})
    assert closed.json() == {"panes": [str(host.id), "note:plan.md"], "hidden": [], "attached": []}
    assert (await client.get("/api/agent/sessions/t1/")).json()["panes"] == [str(host.id), "note:plan.md"]
    await comm.disconnect()


async def test_file_browsers_are_opened_one_more_at_a_time():
    _, client = await setup()
    web, db = await make_host(1, "web-01"), await make_host(2, "db-01")
    opened = [
        (await post(client, "t1/panes/", {"browser": host.id})).json()["pane"]
        for host in (web, web, db)
    ]
    assert opened == [f"files:{web.id}", f"files:{web.id}:2", f"files:{db.id}"]
    assert sorted([h.id for h in (await stored()).hosts.all()]) == sorted([web.id, db.id])
    await panes.drop_host("t1", web.id)
    assert (await stored()).panes == [f"files:{db.id}"]


async def test_bad_panes_missing_hosts_and_strangers_are_refused():
    _, client = await setup()
    assert (await post(client, "t1/panes/", {"pane": "nonsense"})).status_code == 400
    assert (await post(client, "t1/panes/", {"terminal": 999999})).status_code == 400
    assert (await post(client, "t1/panes/", {"pane": "file:999999:/etc/hosts"})).status_code == 400
    assert (await post(client, "t1/panes/close/", {"pane": "nonsense"})).status_code == 400
    assert (await post(client, "nope/panes/", {"pane": "agent"})).status_code == 404
    assert (await post(AsyncClient(), "t1/panes/", {"pane": "agent"})).status_code == 403
    assert (await stored()).panes == []


def test_a_tab_is_created_with_its_panes_and_a_host_that_leaves_takes_its_panes(db, django_user_model):
    from apps.inventory.models import Credential, Group, Host

    api = APIClient()
    api.force_authenticate(django_user_model.objects.create_user("op", password="pw"))
    group = Group.objects.create(name="G")
    cred = Credential.objects.create(username="root")
    web = Host.objects.create(group=group, name="web", hostname="w", credential=cred)
    db_ = Host.objects.create(group=group, name="db", hostname="d", credential=cred)
    tab = [str(web.id), f"file:{db_.id}:/etc/hosts", "note:a.md", "agent"]
    created = api.post("/api/agent/sessions/", {"id": "t2", "panes": tab}, format="json")
    assert created.status_code == 201 and created.json()["panes"] == tab
    assert sorted(created.json()["host_ids"]) == sorted([web.id, db_.id])
    assert api.post("/api/agent/sessions/", {"id": "t3", "panes": ["x"]}, format="json").status_code == 400

    # After creation the list changes through the pane endpoints only.
    api.patch("/api/agent/sessions/t2/", {"panes": []}, format="json")
    assert AgentSession.objects.get(pk="t2").panes == tab
    api.patch("/api/agent/sessions/t2/", {"host_ids": [web.id]}, format="json")
    assert AgentSession.objects.get(pk="t2").panes == [str(web.id), "note:a.md", "agent"]


async def test_the_agent_opens_panes_in_the_tab(settings, tmp_path):
    settings.SHELLPAIR_NOTES_DIR = str(tmp_path / "notes")
    await setup()
    host = await make_host(1, "web-01")
    other = await make_host(2, "db-01")
    deps = tooling.AgentDeps(session_id="t1", host_ids=[host.id])
    (tmp_path / "notes" / "plans").mkdir(parents=True, exist_ok=True)
    (tmp_path / "notes" / "plans" / "migration.md").write_text("# Plan")

    assert await tooling.open_in_tab(deps, "note", "plans/migration.md") == {"opened": "note:plans/migration.md"}
    assert (await tooling.open_in_tab(deps, "file", "/etc/hosts", host.id))["opened"] == f"file:{host.id}:/etc/hosts"
    assert (await tooling.open_in_tab(deps, "terminal", host_id=host.id))["opened"] == str(host.id)
    assert (await stored()).panes == [
        "note:plans/migration.md", f"file:{host.id}:/etc/hosts", str(host.id),
    ]
    assert await ToolCallAudit.objects.filter(tool="open_in_tab").acount() == 3

    for bad in (
        ("note", "plans/missing.md", None),
        ("note", "../outside.md", None),
        ("file", "relative/path", host.id),
        ("file", "/etc/hosts", other.id),  # not a host of this session
        ("terminal", "", None),
        ("window", "x", None),
    ):
        with pytest.raises(tooling.ToolRefused):
            await tooling.open_in_tab(deps, *bad)
    with pytest.raises(tooling.ToolRefused):
        await tooling.open_in_tab(tooling.AgentDeps(), "note", "plans/migration.md")


async def test_closing_the_tab_keeps_the_panes():
    _, client = await setup(panes=["agent", "note:a.md"])
    await AgentSession.objects.filter(pk="t1").aupdate(run_state="waiting")
    assert (await post(client, "t1/closed/", {})).status_code == 204
    session = await stored()
    assert session.panes == ["agent", "note:a.md"]
    assert session.run_state == "waiting"  # the question is still there to be answered


async def test_a_hidden_pane_is_not_the_agents_business():
    _, client = await setup()
    host = await make_host(1, "web-01")
    first, second = str(host.id), f"{host.id}:2"
    for _ in range(2):
        await post(client, "t1/panes/", {"terminal": host.id})
    await post(client, "t1/panes/", {"pane": "note:secret-plan.md"})
    await post(client, "t1/panes/", {"pane": "note:shared.md"})
    deps = tooling.AgentDeps(session_id="t1", host_ids=[host.id])

    hidden = await post(client, "t1/panes/hide/", {"pane": "note:secret-plan.md", "hidden": True})
    assert hidden.json()["hidden"] == ["note:secret-plan.md"]
    await post(client, "t1/panes/hide/", {"pane": first, "hidden": True})
    detail = (await client.get("/api/agent/sessions/t1/")).json()
    assert detail["hidden_panes"] == ["note:secret-plan.md", first]

    # The agent is not told about them, and its terminal is the next one that is not hidden.
    text = await tooling.tab_instructions(deps)
    assert "secret-plan" not in text and "shared.md" in text
    assert "- terminal 2 on web-01 (your commands are typed here)" in text
    assert "terminal 1" not in text
    assert await panes.agent_terminal("t1", host.id) == second
    assert "not open" in await tooling.read_terminal(deps, host.id, terminal=1)

    # All of them hidden: the agent gets a terminal of its own, as a new pane.
    await post(client, "t1/panes/hide/", {"pane": second, "hidden": True})
    assert await panes.agent_terminal("t1", host.id) == f"{host.id}:3"
    assert (await stored()).panes[-1] == f"{host.id}:3"

    # Shown again, and a closed pane is forgotten.
    shown = await post(client, "t1/panes/hide/", {"pane": first, "hidden": False})
    assert first not in shown.json()["hidden"]
    assert await panes.agent_terminal("t1", host.id) == first
    closed = await post(client, "t1/panes/close/", {"pane": "note:secret-plan.md"})
    assert closed.json()["hidden"] == [second]


async def test_a_dot_note_is_the_operators_alone():
    """A draft (`.drafts/…`) opens as a pane, always hidden from the agent."""
    _, client = await setup()
    draft = "note:.drafts/2026-12-11_15-39-12.txt"
    opened = await post(client, "t1/panes/", {"pane": draft})
    assert opened.json()["hidden"] == [draft]
    assert (await post(client, "t1/panes/hide/", {"pane": draft, "hidden": False})).status_code == 400
    assert (await post(client, "t1/attach/", {"item": draft, "attached": True})).status_code == 400
    assert await panes.visible("t1") == []
    text = await tooling.tab_instructions(tooling.AgentDeps(session_id="t1", host_ids=[]))
    assert ".drafts" not in text

    # A new tab with the draft as its one pane (the Note button): hidden from the start.
    created = await client.post(
        "/api/agent/sessions/",
        json.dumps({"id": "t2", "panes": [draft]}),
        content_type="application/json",
    )
    assert created.status_code == 201, created.content
    assert (await stored("t2")).hidden_panes == [draft]


async def test_what_cannot_be_hidden():
    _, client = await setup(panes=["agent", "files:1", "note:a.md", "snippets"])
    for pane in ("agent", "files:1", "snippets", "note:not-open.md", "nonsense"):
        resp = await post(client, "t1/panes/hide/", {"pane": pane, "hidden": True})
        assert resp.status_code == 400, pane
    assert (await stored()).hidden_panes == []


async def test_a_note_or_file_is_given_to_the_agent_without_opening_it():
    _, client = await setup(panes=["agent", "note:open.md"])
    host = await make_host(1, "web-01")
    deps = tooling.AgentDeps(session_id="t1", host_ids=[host.id])

    given = await post(client, "t1/attach/", {"item": "note:runbooks/nginx.md", "attached": True})
    assert given.json()["attached"] == ["note:runbooks/nginx.md"]
    await post(client, "t1/attach/", {"item": f"file:{host.id}:/etc/nginx/nginx.conf", "attached": True})
    await post(client, "t1/attach/", {"item": "note:open.md", "attached": True})
    session = await stored()
    assert session.panes == ["agent", "note:open.md"]  # nothing was opened
    assert [h.id for h in session.hosts.all()] == [host.id]  # the file's host joined the session

    text = await tooling.tab_instructions(deps)
    opened, handed = text.split("\n\n")
    assert "- note open.md" in opened and "open.md" not in handed  # told once, as open
    assert "- note runbooks/nginx.md" in handed and "- file /etc/nginx/nginx.conf on web-01" in handed

    taken = await post(client, "t1/attach/", {"item": "note:runbooks/nginx.md", "attached": False})
    assert "note:runbooks/nginx.md" not in taken.json()["attached"]
    assert "runbooks/nginx.md" not in await tooling.tab_instructions(deps)
    for bad in ("agent", "7", "nonsense", "file:999999:/etc/hosts"):
        resp = await post(client, "t1/attach/", {"item": bad, "attached": True})
        assert resp.status_code == 400, bad
    # The host leaves the session: what was given from it goes too.
    await panes.drop_host("t1", host.id)
    assert (await stored()).attached == ["note:open.md"]


async def test_a_note_written_and_opened_in_one_response_is_opened():
    """Tool calls of one response run at once; `open_in_tab` waits for the ones before it."""
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    from apps.agent.agent import agent

    await AgentSession.objects.acreate(id="p-seq")

    def model(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])):
            return ModelResponse(parts=[TextPart("done")])
        return ModelResponse(parts=[
            ToolCallPart("notes_write", {"path": "agent/report.md", "content": "x" * 500_000}, "c1"),
            ToolCallPart("open_in_tab", {"kind": "note", "path": "agent/report.md"}, "c2"),
        ])

    deps = tooling.AgentDeps(session_id="p-seq")
    with agent.override(model=FunctionModel(model)):
        await agent.run("write and show", deps=deps)
    assert (await AgentSession.objects.aget(pk="p-seq")).panes == ["note:agent/report.md"]
