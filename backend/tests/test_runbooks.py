"""Runbooks: ours and the operator's, the `/` menu and what a `/name` message becomes."""

import shutil
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from pydantic_ai.models.function import AgentInfo, FunctionModel
from rest_framework.test import APIClient

from apps.agent import runbooks
from apps.agent.agent import agent
from apps.agent.models import AgentSession, MCPServer

from .conftest import make_user
from .test_agent import make_session, post_chat, submit

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def mine(settings) -> Path:
    """The operator's runbook folder in the notes."""
    folder = Path(settings.SHELLPAIR_NOTES_DIR) / runbooks.NOTES_DIR
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def acme(tmp_path, monkeypatch) -> Path:
    """Our runbooks plus a group that needs an MCP server and one that is switched off."""
    shutil.copytree(runbooks.BUILTIN_DIR / "built-in", tmp_path / "built-in")
    for folder, name in (("acme", "acme-new-vm"), ("netbox", "netbox-new-device")):
        (tmp_path / folder).mkdir()
        meta = f'label = "{folder}.cloud"\nmcp = "{folder}"\nhidden = {str(folder == "netbox").lower()}\n'
        (tmp_path / folder / "group.toml").write_text(meta)
        (tmp_path / folder / f"{name}.md").write_text("# New\nMakes one.\n\n## Steps\n1. Do it.")
    monkeypatch.setattr(runbooks, "BUILTIN_DIR", tmp_path)
    return tmp_path


def names(group: dict) -> list[str]:
    return [r["name"] for r in group["runbooks"]]


def by_label(connected=()) -> dict[str, dict]:
    return {g["label"]: g for g in runbooks.catalog(set(connected))}


def test_ours_come_in_groups_and_say_which_server_they_need(acme):
    groups = runbooks.catalog(set())
    assert [g["label"] for g in groups] == ["Built-in", "acme.cloud"]
    host, acme = groups[0], groups[1]
    assert host["connected"] and {"install-docker", "new-runbook"} <= set(names(host))
    assert acme["mcp"] == "acme" and acme["connected"] is False
    assert by_label({"acme"})["acme.cloud"]["connected"] is True
    docker = next(r for r in host["runbooks"] if r["name"] == "install-docker")
    assert docker["title"] == "Install Docker" and docker["description"].startswith("Docker Engine")


def test_the_operators_are_listed_after_ours_and_win_by_name(mine):
    (mine / "install-immich.md").write_text("# Immich\nImmich with Postgres.\n\nSteps…")
    (mine / "install-docker.md").write_text("# Docker, our way\nFrom our mirror.")
    (mine / "Not A Command.md").write_text("# x\ny")
    (mine / "db").mkdir()
    (mine / "db" / "pg-upgrade.md").write_text("no heading here")
    groups = by_label()
    assert names(groups["Yours"]) == ["install-docker", "install-immich"]
    assert "install-docker" not in names(groups["Built-in"])
    assert groups["db"]["runbooks"] == [
        {"name": "pg-upgrade", "title": "pg-upgrade", "description": ""}
    ]
    assert "From our mirror." in runbooks.expand("/install-docker web-01", set())


def test_a_message_that_calls_a_runbook_gets_its_text():
    text = runbooks.expand("/install-docker on web-01", set())
    assert text.startswith("/install-docker on web-01\n\n<runbook name=\"install-docker\">")
    assert "The operator called this runbook" in text and "docker-compose-plugin" in text
    for plain in ("/etc/nginx is broken", "install-docker", "see /install-docker", "/install-dockerx"):
        assert runbooks.expand(plain, set()) == plain


def test_a_runbook_of_a_missing_server_is_not_handed_over(acme):
    text = runbooks.expand("/acme-new-vm db-1", set())
    assert "MCP server `acme`, which is not connected" in text and "## Steps" not in text
    assert "## Steps" in runbooks.expand("/acme-new-vm db-1", {"acme"})


def test_a_hidden_group_is_switched_off(acme):
    assert set(by_label({"netbox"})) == {"Built-in", "acme.cloud"}
    call = "/netbox-new-device sw-1"
    assert runbooks.expand(call, {"netbox"}) == call


async def test_the_model_gets_the_runbook_and_the_chat_keeps_what_was_typed():
    user = await make_user("runbook-user")
    await make_session(user, session_id="rb1")
    seen = []

    async def reply(messages, info: AgentInfo):
        seen.append(str(messages))
        yield "done"

    client = AsyncClient()
    await client.aforce_login(user)
    with agent.override(model=FunctionModel(stream_function=reply)):
        await post_chat(client, submit("rb1", "/analyze-host web-01"))
    assert '<runbook name="analyze-host">' in seen[0] and "Reads only" in seen[0]
    session = await AgentSession.objects.aget(pk="rb1")
    shown = session.ui_messages[0]["parts"][0]["text"]
    assert shown == "/analyze-host web-01"


def test_the_menu_endpoint(mine, acme):
    MCPServer.objects.create(name="acme", url="https://mcp.example/mcp")
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_user("menu-user"))
    groups = client.get("/api/agent/runbooks/").json()["groups"]
    assert {g["label"]: g["connected"] for g in groups}["acme.cloud"] is True
    assert APIClient().get("/api/agent/runbooks/").status_code in (401, 403)
