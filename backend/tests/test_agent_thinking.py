"""The thinking the agent asks Anthropic for, and how it reaches the chat."""

import json

import httpx2 as httpx
import pytest
from anthropic import AsyncAnthropic
from django.test import AsyncClient
from pydantic_ai.messages import ThinkingPart
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider

from apps.agent.agent import AgentDeps, agent
from apps.agent.models import AgentSession

from .conftest import make_user
from .test_agent import make_session, post_chat, submit

pytestmark = pytest.mark.django_db(transaction=True)


def thinking_model(seen: dict, name: str = "claude-sonnet-5-5") -> AnthropicModel:
    """Anthropic model backed by a canned stream: one thinking block, then text."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        events = [
            ("message_start", {"type": "message_start", "message": {
                "id": "msg_1", "type": "message", "role": "assistant",
                "model": name, "content": [], "stop_reason": None,
                "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "Check the disk first."}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                "delta": {"type": "signature_delta", "signature": "sig"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("content_block_start", {"type": "content_block_start", "index": 1,
                "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 1,
                "delta": {"type": "text_delta", "text": "ok"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            ("message_delta", {"type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 2}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = AsyncAnthropic(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return AnthropicModel(name, provider=AnthropicProvider(anthropic_client=client))


async def test_request_asks_for_summarized_adaptive_thinking():
    seen: dict = {}
    model = thinking_model(seen)

    result = await agent.run("hi", model=model, deps=AgentDeps())

    assert seen["thinking"]["type"] == "adaptive"
    assert seen["thinking"]["display"] == "summarized"
    assert "budget_tokens" not in seen["thinking"]  # rejected (400) on this model
    thinking = [p for m in result.all_messages() for p in m.parts if isinstance(p, ThinkingPart)]
    assert [p.content for p in thinking] == ["Check the disk first."]


@pytest.mark.parametrize(
    ("name", "kind"), [("claude-opus-4-8", "reasoning"), ("claude-sonnet-5-5", "text")]
)
async def test_thinking_reaches_the_chat_as_reasoning_or_as_a_note(name, kind):
    user = await make_user()
    session = await make_session(user, session_id="think-1")
    session.model = name
    await session.asave()
    client = AsyncClient()
    await client.aforce_login(user)

    with agent.override(model=thinking_model({}, name)):
        stream = await post_chat(client, submit("think-1", "check the disk"))

    assert ('"type":"reasoning-delta"' in stream) == (kind == "reasoning")
    assert "Check the disk first." in stream
    session = await AgentSession.objects.aget(pk="think-1")
    parts = [p for m in session.ui_messages for p in m["parts"]]
    assert any(p["type"] == kind and p["text"].split("\n\n")[0] == "Check the disk first." for p in parts)


async def test_chat_sends_the_sessions_effort_to_anthropic():
    user = await make_user()
    session = await make_session(user, session_id="eff-1")
    session.model, session.effort = "claude-opus-5-5", "xhigh"
    await session.asave()
    client = AsyncClient()
    await client.aforce_login(user)
    seen: dict = {}

    with agent.override(model=thinking_model(seen)):
        await post_chat(client, submit("eff-1", "check the disk"))

    assert seen["output_config"]["effort"] == "xhigh"
    assert seen["thinking"]["display"] == "updates"  # what this model is asked for


async def test_pasted_image_reaches_the_model_as_an_image_block():
    png = (  # 1x1 transparent PNG
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    )
    user = await make_user()
    await make_session(user, session_id="img-1")
    client = AsyncClient()
    await client.aforce_login(user)
    seen: dict = {}
    body = submit("img-1", "what is in this screenshot?")
    body["messages"][0]["parts"].append(
        {"type": "file", "mediaType": "image/png", "filename": "shot.png",
         "url": f"data:image/png;base64,{png}"}
    )

    with agent.override(model=thinking_model(seen)):
        await post_chat(client, body)

    blocks = seen["messages"][0]["content"]
    image = next(b for b in blocks if b["type"] == "image")
    assert image["source"]["media_type"] == "image/png" and image["source"]["data"] == png
    session = await AgentSession.objects.aget(pk="img-1")
    assert any(p["type"] == "file" for m in session.ui_messages for p in m["parts"])
