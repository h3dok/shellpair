"""
The agent and the groups of its hosts: it sees the hosts of those groups only (`list_hosts`), asks for
one that is not attached (`request_host`, the operator approves) and keeps the group's description.
"""

import json

import pytest
from asgiref.sync import sync_to_async
from django.test import AsyncClient
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from apps.agent import tooling
from apps.agent.agent import agent
from apps.agent.models import AgentSession
from apps.agent.tooling import AgentDeps, NeedsApproval, ToolRefused
from apps.inventory.models import Group, Host, Node

from .conftest import make_user
from .test_agent import make_session, submit

pytestmark = [pytest.mark.django_db(transaction=True)]


@sync_to_async
def make_inventory() -> tuple[Host, Host, Host]:
    """Prod: web (root) and db (in DB / Main, with notes); Lab: a host of another group."""
    prod = Group.objects.create(name="Prod", description="Behind lb-01.\nMap: agent/prod-net.md")
    folder = Node.objects.create(group=prod, name="Main", parent=Node.objects.create(group=prod, name="DB"))
    web = Host.objects.create(group=prod, name="web", hostname="10.0.0.1")
    db = Host.objects.create(group=prod, node=folder, name="db", hostname="10.0.0.2", notes="pg 17")
    lab = Host.objects.create(group=Group.objects.create(name="Lab"), name="lab", hostname="10.9.0.1")
    return web, db, lab


async def description_of(host: Host) -> str:
    return (await Group.objects.aget(pk=host.group_id)).description


async def test_list_hosts_shows_the_hosts_of_the_session_groups_and_which_are_attached():
    web, db, lab = await make_inventory()
    listed = await tooling.list_hosts(AgentDeps(host_ids=[web.id]))
    assert [(h["id"], h["group"], h["path"], h["attached"]) for h in listed] == [
        (db.id, "Prod", "DB / Main / db", False),
        (web.id, "Prod", "web", True),
    ]
    assert all("notes" not in h for h in listed)
    # A host of another group brings its group.
    both = await tooling.list_hosts(AgentDeps(host_ids=[web.id, lab.id]))
    assert [h["id"] for h in both] == [lab.id, db.id, web.id]
    # Nothing attached: nothing to see, whatever group the tab was opened in.
    await AgentSession.objects.acreate(id="g6", group_id=web.group_id)
    assert await tooling.list_hosts(AgentDeps(session_id="g6")) == []


async def test_the_group_the_tab_was_opened_in_is_not_in_the_prompt():
    web, _, _ = await make_inventory()
    await AgentSession.objects.acreate(id="g7", group_id=web.group_id)
    empty = await tooling.hosts_instructions(AgentDeps(session_id="g7"))
    assert "No host is attached" in empty
    assert "Prod" not in empty and "Behind lb-01." not in empty


async def test_the_group_description_is_in_the_prompt():
    web, _, lab = await make_inventory()
    prompt = await tooling.hosts_instructions(AgentDeps(host_ids=[web.id, lab.id]))
    groups = prompt.split("Their groups:\n")[1]
    assert f"- id={lab.group_id} Lab; no description yet" in groups
    assert f"- id={web.group_id} Prod\n  Description:\n    Behind lb-01.\n    Map: agent/prod-net.md" in groups
    assert "pg 17" not in prompt  # the notes of a host that is not attached


async def test_update_group_description_rewrites_and_clears():
    web, _, lab = await make_inventory()
    deps = AgentDeps(host_ids=[web.id])
    result = await tooling.update_group_description(deps, web.group_id, " Two DCs. \n")
    assert result == {"group_id": web.group_id, "description": "Two DCs."}
    assert await description_of(web) == "Two DCs."
    await tooling.update_group_description(deps, web.group_id, "")
    assert await description_of(web) == ""

    with pytest.raises(ToolRefused, match="limit"):
        await tooling.update_group_description(
            deps, web.group_id, "x" * (tooling.GROUP_DESCRIPTION_MAX_CHARS + 1)
        )
    with pytest.raises(ToolRefused, match="not a group of this session"):
        await tooling.update_group_description(deps, lab.group_id, "mine now")
    assert await description_of(lab) == ""


async def test_request_host_needs_the_operator_and_takes_a_host_of_the_session_groups():
    web, db, lab = await make_inventory()
    session = await make_session(None, web, session_id="g1")
    deps = AgentDeps(session_id="g1", host_ids=[web.id])

    with pytest.raises(ToolRefused, match="already attached"):
        await tooling.request_host(deps, web.id, "again", approved=True)
    with pytest.raises(ToolRefused, match="no host"):
        await tooling.request_host(deps, 10**6, "curious", approved=True)
    with pytest.raises(ToolRefused, match="no host"):
        await tooling.request_host(deps, lab.id, "another group", approved=True)
    with pytest.raises(NeedsApproval):
        await tooling.request_host(deps, db.id, "check replication")
    assert deps.host_ids == [web.id]

    result = await tooling.request_host(deps, db.id, "check replication", approved=True)
    assert "DB / Main / db" in result["attached"] and "pg 17" in result["attached"]
    assert deps.host_ids == [web.id, db.id]
    assert {h.id async for h in session.hosts.all()} == {web.id, db.id}
    tooling.require_attached(deps, db.id)


async def test_the_agent_asks_for_a_host_and_the_approval_attaches_it():
    web, db, _ = await make_inventory()
    user = await make_user()
    await make_session(user, web, session_id="g2")
    client = AsyncClient()
    await client.aforce_login(user)
    args = json.dumps({"host_id": db.id, "reason": "check replication"})

    async def model(messages, info: AgentInfo):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])):
            yield "Attached."
            return
        yield {0: DeltaToolCall(name="request_host", json_args=args, tool_call_id="c1")}

    async def post(body: dict) -> str:
        resp = await client.post("/api/agent/chat/", body, content_type="application/json")
        return b"".join([chunk async for chunk in resp.streaming_content]).decode()

    with agent.override(model=FunctionModel(stream_function=model)):
        await post(submit("g2", "is replication fine?"))
        session = await AgentSession.objects.aget(pk="g2")
        assert session.run_state == "waiting"
        assert [h.id async for h in session.hosts.all()] == [web.id]
        asked = session.ui_messages[-1]
        answered = {
            **asked,
            "parts": [
                {**p, "state": "approval-responded", "approval": {**p["approval"], "approved": True}}
                if p.get("state") == "approval-requested"
                else p
                for p in asked["parts"]
            ],
        }
        stream = await post({"trigger": "submit-message", "id": "g2", "messages": [answered]})

    assert "Attached." in stream
    session = await AgentSession.objects.aget(pk="g2")
    assert session.run_state == "idle"
    assert {h.id async for h in session.hosts.all()} == {web.id, db.id}
