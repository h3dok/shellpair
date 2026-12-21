"""The agent's memory: AGENTS.md, edited by the operator and by the agent."""

import pytest
from asgiref.sync import sync_to_async
from rest_framework.test import APIClient

from apps.agent import memory, tooling

from .conftest import make_user

pytestmark = pytest.mark.django_db(transaction=True)

API = "/api/agent/memory/"


@pytest.fixture
async def user():
    return await make_user("memory-user")


async def call(user, method: str, data=None):
    client = APIClient()
    client.force_authenticate(user)
    return await sync_to_async(getattr(client, method))(API, data, format="json")


@pytest.fixture
def ws(tmp_path, settings):
    root = tmp_path / "workspace"
    root.mkdir()
    settings.SHELLPAIR_WORKSPACE_DIR = str(root)
    return root


def test_the_text_is_in_the_prompt_and_edits_apply_without_a_restart(ws):
    assert "Answer in the language I write in." in tooling.base_instructions()  # no file yet: ours
    assert not (ws / "AGENTS.md").exists()
    (ws / "AGENTS.md").write_text("Answer in Polish.\n")
    assert '<standing-notes file="AGENTS.md">\nAnswer in Polish.\n' in tooling.base_instructions()
    (ws / "AGENTS.md").write_text("  \n")
    assert "<standing-notes file" not in tooling.base_instructions()


def test_write_is_guarded_by_the_revision(ws):
    memory.write("one")
    rev = memory.revision()
    memory.write("two", expected_revision=rev)
    with pytest.raises(memory.MemoryConflict):
        memory.write("three", expected_revision=rev)
    assert memory.read() == "two"
    with pytest.raises(memory.MemoryError_):
        memory.write("x" * (memory.MAX_BYTES + 1))
    assert not [p for p in ws.iterdir() if p.name.startswith(".write-")]


async def test_memory_patch_edits_exactly(ws, user):
    (ws / "AGENTS.md").write_text("# Notes\nlanguage: English\n")
    deps = tooling.AgentDeps()
    edits = [{"old": "English", "new": "Polish"}]
    await tooling.memory_patch(deps, edits)
    assert memory.read() == "# Notes\nlanguage: Polish\n"
    with pytest.raises(tooling.ToolRefused):
        await tooling.memory_patch(deps, [{"old": "missing", "new": "x"}])
    # an empty memory has nothing to match: one edit with an empty `old` sets it
    (ws / "AGENTS.md").write_text("")
    await tooling.memory_patch(deps, [{"old": "", "new": "first line\n"}])
    assert memory.read() == "first line\n"


async def test_the_first_change_starts_from_the_shipped_text(ws, user):
    await tooling.memory_patch(tooling.AgentDeps(), [{"old": "(empty)", "new": "- Use Podman."}])
    text = (ws / "AGENTS.md").read_text()
    assert "- Use Podman." in text and "Answer in the language I write in." in text


async def test_the_operator_reads_and_edits_it_over_the_api(ws, user):
    r = await call(user, "get")
    assert r.status_code == 200 and r.json()["content"] == memory.read() and r.json()["revision"] == ""
    r = await call(user, "put", {"content": "hello", "revision": ""})
    assert r.status_code == 200 and r.json()["content"] == "hello"
    stale = r.json()["revision"]
    r = await call(user, "put", {"content": "again", "revision": stale})
    assert r.status_code == 200
    r = await call(user, "put", {"content": "late", "revision": stale})
    assert r.status_code == 409 and r.json()["content"] == "again"
    r = await call(user, "put", {"content": 5})
    assert r.status_code == 400
