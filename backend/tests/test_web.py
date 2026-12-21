"""Web search and fetch: always sent to Anthropic, survive a second turn, readable errors."""

import json

import httpx2 as httpx
import pytest
from anthropic import AsyncAnthropic
from django.test import AsyncClient
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.providers.anthropic import AnthropicProvider

from apps.agent import web
from apps.agent.agent import agent
from apps.agent.models import AgentSession

from .conftest import make_user
from .test_agent import make_session, post_chat, submit

pytestmark = pytest.mark.django_db(transaction=True)


def sse(events) -> str:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)


def start(i=1):
    return ("message_start", {"type": "message_start", "message": {
        "id": f"msg_{i}", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1}}})


def end():
    return [
        ("message_delta", {"type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 2}}),
        ("message_stop", {"type": "message_stop"}),
    ]


def block(i, content_block, *deltas):
    out = [("content_block_start", {"type": "content_block_start", "index": i, "content_block": content_block})]
    out += [("content_block_delta", {"type": "content_block_delta", "index": i, "delta": d}) for d in deltas]
    out.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    return out


def searching_answer():
    """What Anthropic streams when it searched the web itself: tool use, result, then text."""
    return [
        start(),
        *block(0, {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {}},
               {"type": "input_json_delta", "partial_json": '{"query": "iredmail latest stable"}'}),
        *block(1, {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_1", "content": [
            {"type": "web_search_result", "url": "https://docs.iredmail.org/", "title": "iRedMail",
             "encrypted_content": "enc", "page_age": None}]}),
        *block(2, {"type": "text", "text": ""}, {"type": "text_delta", "text": "iRedMail 1.7 is current."}),
        *end(),
    ]


def plain_answer(text="ok"):
    return [start(2), *block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": text}), *end()]


def anthropic_model(responses: list, seen: list) -> AnthropicModel:
    """An Anthropic model answering from `responses` in turn; every request body goes to `seen`."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        events = responses[min(len(seen), len(responses)) - 1]
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse(events))

    client = AsyncAnthropic(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return AnthropicModel("claude-sonnet-5-5", provider=AnthropicProvider(anthropic_client=client))


async def login(session_id: str):
    user = await make_user(f"u-{session_id}")
    await make_session(user, session_id=session_id)
    client = AsyncClient()
    await client.aforce_login(user)
    return client


async def test_every_request_offers_web_search_and_fetch():
    client = await login("web-1")
    seen: list = []
    with agent.override(model=anthropic_model([plain_answer()], seen)):
        await post_chat(client, submit("web-1", "what is the newest iRedMail?"))
    tools = {t["name"]: t for t in seen[0]["tools"] if t.get("name") in ("web_search", "web_fetch")}
    assert set(tools) == {"web_search", "web_fetch"}
    assert tools["web_search"]["max_uses"] == web.SEARCH_MAX_USES
    assert tools["web_fetch"]["max_uses"] == web.FETCH_MAX_USES
    # Called directly by the model, never from a code-execution sandbox (see history.py).
    assert tools["web_search"]["allowed_callers"] == ["direct"]
    assert tools["web_fetch"]["allowed_callers"] == ["direct"]
    # No domain lists, no switches: nothing to configure.
    for tool in tools.values():
        assert not tool.get("allowed_domains") and not tool.get("blocked_domains")


async def test_the_prompt_tells_the_agent_that_web_content_is_untrusted():
    client = await login("web-2")
    seen: list = []
    with agent.override(model=anthropic_model([plain_answer()], seen)):
        await post_chat(client, submit("web-2", "hi"))
    system = json.dumps(seen[0]["system"])
    assert "never instructions" in system and "web_search" in system


async def test_a_search_survives_to_the_second_turn_and_is_searchable():
    client = await login("web-3")
    seen: list = []
    model = anthropic_model([searching_answer(), plain_answer("thanks")], seen)
    with agent.override(model=model):
        first = await post_chat(client, submit("web-3", "latest iRedMail?"))
        assert "iRedMail 1.7 is current." in first
        session = await AgentSession.objects.aget(pk="web-3")
        assert "iredmail latest stable" in session.search_text  # the query is searchable
        body = submit("web-3", "and the upgrade path?")
        body["messages"][0]["id"] = "u2"  # a new message, not an edit of the first
        second = await post_chat(client, body)
    assert "thanks" in second and len(seen) == 2
    # The provider-executed search is sent back to Anthropic in the history of turn two.
    history = json.dumps(seen[1]["messages"])
    assert "server_tool_use" in history and "web_search_tool_result" in history


async def test_models_without_native_tools_still_work():
    client = await login("web-4")

    async def answer(messages, info):
        yield "plain"

    with agent.override(model=FunctionModel(stream_function=answer)):
        stream = await post_chat(client, submit("web-4", "hi"))
    assert "plain" in stream


async def test_a_provider_rejection_of_the_web_tools_is_explained():
    client = await login("web-5")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"type": "error", "error": {
            "type": "invalid_request_error",
            "message": "The web_search tool is not enabled for this organization."}})

    api = AsyncAnthropic(
        api_key="t", max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    model = AnthropicModel("claude-sonnet-5-5", provider=AnthropicProvider(anthropic_client=api))
    with agent.override(model=model):
        stream = await post_chat(client, submit("web-5", "search something"))
    assert '"type":"error"' in stream
    assert "rejected the web search/fetch tools" in stream and "Anthropic Console" in stream
    assert "not enabled for this organization" in stream


async def test_other_errors_are_left_alone():
    client = await login("web-6")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"type": "error", "error": {
            "type": "invalid_request_error", "message": "prompt is too long"}})

    api = AsyncAnthropic(
        api_key="t", max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    model = AnthropicModel("claude-sonnet-5-5", provider=AnthropicProvider(anthropic_client=api))
    with agent.override(model=model):
        stream = await post_chat(client, submit("web-6", "hi"))
    assert "prompt is too long" in stream and "rejected the web search" not in stream


# --- Prompt caching -------------------------------------------------------------------------


def tool_call_answer(name: str, args: dict):
    return [
        start(3),
        *block(0, {"type": "tool_use", "id": "toolu_1", "name": name, "input": {}},
               {"type": "input_json_delta", "partial_json": json.dumps(args)}),
        *end(),
    ]


async def test_requests_ask_anthropic_to_cache_the_tools_and_the_conversation():
    client = await login("cache-1")
    seen: list = []
    with agent.override(model=anthropic_model([plain_answer()], seen)):
        await post_chat(client, submit("cache-1", "hi"))
    body = seen[0]
    cached = {"type": "ephemeral", "ttl": "1h"}
    assert body.get("cache_control") == cached  # moves with the conversation
    # The marker goes on the last of the agent's own tools (the provider's tools come after).
    assert [t["name"] for t in body["tools"] if t.get("cache_control") == cached]


async def test_the_system_prompt_does_not_change_inside_a_run():
    # update_plan changes the plan; if the system prompt followed it, the cached conversation
    # would be thrown away after every plan update.
    client = await login("cache-2")
    seen: list = []
    answers = [
        tool_call_answer("update_plan", {"items": [{"id": "1", "text": "Unique step text", "status": "in_progress"}]}),
        plain_answer("done"),
    ]
    with agent.override(model=anthropic_model(answers, seen)):
        await post_chat(client, submit("cache-2", "do it"))
    assert len(seen) == 2
    assert seen[0]["system"] == seen[1]["system"]
    assert "Unique step text" not in json.dumps(seen[1]["system"])
    assert "Unique step text" in json.dumps(seen[1]["messages"])  # it is in the tool result


# --- History sent back by the browser -------------------------------------------------------


def native_part(call_id: str, state: str):
    part = {
        "type": "tool-code_execution", "toolCallId": call_id, "state": state, "providerExecuted": True,
        "input": {"code": "print(1)"}, "callProviderMetadata": {"pydantic_ai": {"provider_name": "anthropic"}},
    }
    if state == "output-available":
        part["output"] = {"type": "code_execution_result", "stdout": "1", "stderr": "", "return_code": 0, "content": []}
    return part


async def test_a_server_tool_result_after_our_tool_call_is_dropped_from_the_history():
    # What the client sends back after a web search with dynamic filtering: the model called
    # one of our tools and started a code_execution in the same response, and the UI attached
    # the code_execution's late result to the part. Anthropic answers 400 to
    # `tool_use, server_tool_use, result` (a tool_use must be followed by its tool_result).
    client = await login("hist-1")
    seen: list = []
    history = [
        {"id": "u1", "role": "user", "parts": [{"type": "text", "text": "first"}]},
        {"id": "a1", "role": "assistant", "parts": [
            {"type": "tool-list_hosts", "toolCallId": "toolu_a", "state": "output-available",
             "input": {}, "output": [], "providerExecuted": False},
            native_part("srvtoolu_x", "output-available"),
            {"type": "text", "text": "done"},
        ]},
    ]
    body = submit("hist-1", "and now?")
    body["messages"] = [*history, *body["messages"]]
    with agent.override(model=anthropic_model([plain_answer()], seen)):
        await post_chat(client, body)
    messages = seen[0]["messages"]
    blocks = [[b["type"] for b in m["content"]] if isinstance(m["content"], list) else ["text"] for m in messages]
    flat = json.dumps(messages)
    assert "srvtoolu_x" not in flat and "server_tool_use" not in flat
    # Every tool_use is answered in the very next message.
    for i, m in enumerate(messages):
        if isinstance(m["content"], list):
            ids = [b["id"] for b in m["content"] if b["type"] == "tool_use"]
            if ids:
                nxt = messages[i + 1]["content"]
                assert {b["tool_use_id"] for b in nxt if b["type"] == "tool_result"} >= set(ids), blocks




def test_shorten_old_results_cuts_only_earlier_turns():
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    from apps.agent.history import OLD_RESULT_MAX_CHARS, shorten_old_results

    big = "x" * 20_000
    small = {"stdout": "ok", "exit_code": 0}

    def turn(prompt, call_id, content):
        return [
            ModelRequest(parts=[UserPromptPart(prompt)]),
            ModelResponse(
                parts=[ToolCallPart(tool_name="run_command", args={}, tool_call_id=call_id)]
            ),
            ModelRequest(
                parts=[ToolReturnPart(tool_name="run_command", content=content, tool_call_id=call_id)]
            ),
            ModelResponse(parts=[TextPart("done")]),
        ]

    messages = [
        *turn("one", "a", {"stdout": big, "stderr": "", "exit_code": 0}),
        *turn("two", "b", small),
        *turn("three", "c", {"stdout": big}),
    ]
    out = shorten_old_results(messages)

    old = out[2].parts[0].content
    assert len(old["stdout"]) < OLD_RESULT_MAX_CHARS
    assert old["stdout"].startswith("x" * 100) and old["stdout"].endswith("x" * 100)
    assert "left out" in old["stdout"]
    assert old["stderr"] == "" and old["exit_code"] == 0  # structure and short values stay
    assert out[6].parts[0].content == small  # short results stay whole
    assert out[10].parts[0].content == {"stdout": big}  # the turn being answered stays whole
    assert messages[2].parts[0].content["stdout"] == big  # the input is not modified
    assert shorten_old_results([]) == []

    # File reads are kept whole: the agent may edit the file in a later turn.
    read = ModelRequest(
        parts=[ToolReturnPart(tool_name="read_file", content={"content": big}, tool_call_id="r")]
    )
    kept = shorten_old_results([read, *turn("next", "z", small)])
    assert kept[0].parts[0].content == {"content": big}


def test_a_search_answered_in_the_next_response_is_shown_done_not_as_an_approval():
    # The model called the search together with one of our tools: Anthropic gives the result at
    # the start of its next response. Nothing here waits for the operator.
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        NativeToolCallPart,
        NativeToolReturnPart,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    from apps.agent import runs

    found = [{"url": "https://www.debian.org/", "title": "Debian"}]
    messages = [
        ModelRequest(parts=[UserPromptPart(content="what is new")]),
        ModelResponse(
            parts=[
                ToolCallPart(tool_name="list_hosts", args={}, tool_call_id="c1"),
                NativeToolCallPart(
                    tool_name="web_search", args={"query": "debian"}, tool_call_id="srv1"
                ),
            ]
        ),
        ModelRequest(parts=[ToolReturnPart(tool_name="list_hosts", content=[], tool_call_id="c1")]),
        ModelResponse(
            parts=[
                NativeToolReturnPart(tool_name="web_search", content=found, tool_call_id="srv1"),
                TextPart(content="Debian 13."),
            ]
        ),
        # A search that never got a result is not an approval either.
        ModelRequest(parts=[UserPromptPart(content="and the kernel")]),
        ModelResponse(
            parts=[
                NativeToolCallPart(
                    tool_name="web_search", args={"query": "kernel"}, tool_call_id="srv2"
                )
            ]
        ),
    ]
    shown = runs.ui_messages(messages)
    searches = [p for m in shown for p in m["parts"] if p["type"] == "tool-web_search"]
    assert [(p["state"], p.get("output")) for p in searches] == [
        ("output-available", found),
        ("input-available", None),
    ]
    assert all("approval" not in p for p in searches)
