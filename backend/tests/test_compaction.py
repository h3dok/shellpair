"""Context compaction: switched on by default, configurable, and the summary survives the browser."""

import json

import pytest
from django.test import override_settings

from apps.agent import compaction
from apps.agent.agent import agent
from apps.agent.models import AgentSession

from .test_agent import post_chat, submit
from .test_web import anthropic_model, block, end, login, plain_answer, start

pytestmark = pytest.mark.django_db(transaction=True)


def compacting_answer(summary="Installed nginx on web-01; next: enable TLS."):
    """What Anthropic streams when a request crossed the threshold: the summary, then the reply."""
    return [
        start(),
        *block(0, {"type": "compaction", "content": ""},
               {"type": "compaction_delta", "content": summary}),
        *block(1, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Carrying on."}),
        *end(),
    ]


def edits(body: dict) -> list[dict]:
    return (body.get("context_management") or {}).get("edits") or []


def test_threshold_is_clamped_to_what_the_api_accepts():
    with override_settings(SHELLPAIR_COMPACT_TOKENS=120_000):
        assert compaction.threshold() == 120_000
    for off in (0, -1, 49_999):
        with override_settings(SHELLPAIR_COMPACT_TOKENS=off):
            assert compaction.threshold() == 0 and compaction.capabilities("anthropic") == []


async def test_every_request_asks_for_compaction_at_the_threshold():
    client = await login("compact-1")
    seen: list = []
    with override_settings(SHELLPAIR_COMPACT_TOKENS=90_000), agent.override(
        model=anthropic_model([plain_answer()], seen)
    ):
        await post_chat(client, submit("compact-1", "hi"))
    [edit] = edits(seen[0])
    assert edit["type"].startswith("compact_")
    assert edit["trigger"] == {"type": "input_tokens", "value": 90_000}
    # Our own summarization prompt, not Anthropic's generic one.
    assert "server-administration session" in edit["instructions"]


async def test_switched_off_sends_no_context_management():
    client = await login("compact-2")
    seen: list = []
    with override_settings(SHELLPAIR_COMPACT_TOKENS=0), agent.override(
        model=anthropic_model([plain_answer()], seen)
    ):
        await post_chat(client, submit("compact-2", "hi"))
    assert edits(seen[0]) == []


async def test_the_summary_is_kept_and_sent_back_on_the_next_turn():
    client = await login("compact-3")
    seen: list = []
    model = anthropic_model([compacting_answer(), plain_answer("done")], seen)
    with override_settings(SHELLPAIR_COMPACT_TOKENS=90_000), agent.override(model=model):
        first = await post_chat(client, submit("compact-3", "install nginx"))
        assert "data-compaction" in first and "Carrying on." in first
        session = await AgentSession.objects.aget(pk="compact-3")
        stored = json.dumps(session.ui_messages)
        assert "Installed nginx on web-01" in stored  # the browser's copy holds the summary
        body = submit("compact-3", "and TLS?")
        body["messages"][0]["id"] = "u2"  # a new message, not an edit of the first
        await post_chat(client, body)
    # Turn two: the compaction block goes back to Anthropic, so it can drop what came before.
    second = seen[1]["messages"]
    sent = [
        b
        for m in second
        if isinstance(m["content"], list)
        for b in m["content"]
        if b.get("type") == "compaction"
    ]
    assert [b["content"] for b in sent] == ["Installed nginx on web-01; next: enable TLS."], second
