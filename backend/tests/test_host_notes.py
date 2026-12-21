"""The agent's host notes: the tool, the context it sees, and the approve-all flag."""

import pytest
from asgiref.sync import sync_to_async

from apps.agent import tooling
from apps.agent.models import ToolCallAudit
from apps.agent.tooling import AgentDeps, ToolRefused
from apps.inventory.models import Host

from .conftest import make_ssh_host

pytestmark = [pytest.mark.django_db(transaction=True)]


async def setup(notes: str = "") -> tuple[AgentDeps, Host]:
    host = await make_ssh_host()
    host.notes = notes
    await host.asave()
    return AgentDeps(host_ids=[host.id]), host


@sync_to_async
def notes_of(host: Host) -> str:
    return Host.objects.get(pk=host.pk).notes


async def test_append_adds_a_dated_entry():
    deps, host = await setup("Role: web server")
    result = await tooling.update_host_notes(deps, host.id, "Installed nginx 1.26")
    notes = await notes_of(host)
    assert result["notes"] == notes
    first, second = notes.splitlines()
    assert first == "Role: web server"
    assert second.startswith("[20") and second.endswith("] Installed nginx 1.26")


async def test_append_to_empty_notes_has_no_leading_blank_line():
    deps, host = await setup()
    await tooling.update_host_notes(deps, host.id, "Ubuntu 24.04")
    assert (await notes_of(host)).startswith("[20")


async def test_replace_rewrites_the_notes():
    deps, host = await setup("old\nstuff")
    await tooling.update_host_notes(deps, host.id, "  Summary  ", mode="replace")
    assert await notes_of(host) == "Summary"


async def test_rejects_other_hosts_empty_text_and_bad_mode():
    deps, host = await setup()
    with pytest.raises(ToolRefused, match="not attached"):
        await tooling.update_host_notes(deps, host.id + 100, "x")
    with pytest.raises(ToolRefused, match="empty"):
        await tooling.update_host_notes(deps, host.id, "   ")
    with pytest.raises(ToolRefused, match="mode"):
        await tooling.update_host_notes(deps, host.id, "x", mode="delete")
    assert await notes_of(host) == ""


async def test_too_long_notes_are_refused_and_left_untouched():
    deps, host = await setup("keep me")
    with pytest.raises(ToolRefused, match="Condense"):
        await tooling.update_host_notes(deps, host.id, "x" * tooling.NOTES_MAX_CHARS)
    assert await notes_of(host) == "keep me"
    # `replace` can shrink them again.
    await tooling.update_host_notes(deps, host.id, "short", mode="replace")
    assert await notes_of(host) == "short"


async def test_update_is_audited():
    deps, host = await setup()
    await tooling.update_host_notes(deps, host.id, "Docker 27 installed")
    audit = await sync_to_async(lambda: ToolCallAudit.objects.get(tool="update_host_notes"))()
    assert audit.host_id == host.id
    assert audit.args == {"mode": "append", "text": "Docker 27 installed"}


async def test_notes_and_rule_are_in_the_agent_context():
    deps, host = await setup("Role: database\nPostgres 17 on :5432")
    text = await tooling.full_instructions(deps)
    assert "Postgres 17 on :5432" in text
    assert "update_host_notes" in text
    assert "before it next connects to this host" in text
    listed = await tooling.list_hosts(deps)
    assert "notes" not in listed[0]  # they are in the prompt already
    assert "os" not in listed[0] and "tags" not in listed[0]
    # Address and login come with the host (the prompt), not with the list of all hosts.
    assert "login" not in listed[0] and "address" not in listed[0]

    host.notes = ""
    await host.asave()
    assert "no notes yet" in await tooling.full_instructions(deps)


async def test_the_agent_is_told_which_hosts_are_production():
    deps, host = await setup()
    assert "PRODUCTION" not in await tooling.hosts_instructions(deps)
    host.production = True
    await host.asave()
    assert "PRODUCTION" in await tooling.hosts_instructions(deps)
