"""
Agent tests use a scripted FunctionModel (no LLM calls) against the real dev SSH target.
"""

import json

import pytest
from asgiref.sync import sync_to_async
from django.test import AsyncClient
from pydantic_ai.messages import ModelMessage, RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from apps.agent.agent import agent
from apps.agent.models import AgentSession, ToolCallAudit
from apps.terminals.hub import hub

from .conftest import make_ssh_host, make_user, requires_ssh

pytestmark = [pytest.mark.django_db(transaction=True)]


def scripted_model(command: str, sudo: bool = False) -> FunctionModel:
    """First turn: call run_command(first attached host, command). Second turn: summarize."""

    async def stream(messages: list[ModelMessage], info: AgentInfo):
        returns = [
            p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)
        ]
        if returns:
            yield f"Done: {json.dumps(returns[-1].content)[:200]}"
            return
        host_id = int(info.instructions.split("- id=")[1].split()[0])
        args = {"host_id": host_id, "command": command, "sudo": sudo}
        yield {0: DeltaToolCall(name="run_command", json_args=json.dumps(args), tool_call_id="c1")}

    return FunctionModel(stream_function=stream)


def submit(session_id: str, text: str) -> dict:
    return {
        "trigger": "submit-message",
        "id": session_id,
        "messages": [{"id": "u1", "role": "user", "parts": [{"type": "text", "text": text}]}],
    }


@sync_to_async
def make_session(user, *hosts, session_id: str = "s1") -> AgentSession:
    session = AgentSession.objects.create(id=session_id)
    session.hosts.set(hosts)
    return session


async def post_chat(client: AsyncClient, body: dict) -> str:
    resp = await client.post("/api/agent/chat/", body, content_type="application/json")
    assert resp.status_code == 200, resp.content
    assert resp["content-type"].startswith("text/event-stream")
    return b"".join([chunk async for chunk in resp.streaming_content]).decode()


@pytest.fixture(autouse=True)
async def _cleanup_hub():
    yield
    await hub.close_all()


async def test_chat_requires_auth():
    resp = await AsyncClient().post("/api/agent/chat/", {}, content_type="application/json")
    assert resp.status_code == 403


@requires_ssh
async def test_agent_runs_command_mirrors_to_terminal_and_saves_chat():
    user = await make_user()
    host = await make_ssh_host()
    await make_session(user, host, session_id="chat-1")
    client = AsyncClient()
    await client.aforce_login(user)

    # The agent types into the tab's own terminal: whoever watches it sees the command and output.
    session = await hub.terminal("chat-1", str(host.id))
    _, queue = session.attach()

    with agent.override(model=scripted_model("echo agent-$((20+22)); echo oops >&2")):
        stream = await post_chat(client, submit("chat-1", "say hi"))

    assert '"toolName":"run_command"' in stream
    assert "agent-42" in stream
    mirrored = b""
    while not queue.empty():
        kind, payload = queue.get_nowait()
        if kind == "data":
            mirrored += payload
    assert b"echo agent-" in mirrored and b"agent-42" in mirrored
    assert b"133;" not in mirrored  # the shell-integration marks never reach the screen

    session = await AgentSession.objects.aget(pk="chat-1")
    assert session.title == "say hi"
    assert session.message_count == len(session.ui_messages)
    assert "echo agent-" in session.search_text  # commands are searchable in the history
    roles = [m["role"] for m in session.ui_messages]
    assert roles[0] == "user" and set(roles[1:]) == {"assistant"}
    audit = await ToolCallAudit.objects.aget(session=session)
    assert (audit.tool, audit.exit_status, audit.host_id) == ("run_command", 0, host.id)


@requires_ssh
async def test_commands_run_without_an_approval():
    user = await make_user()
    host = await make_ssh_host()
    await make_session(user, host, session_id="chat-2")
    client = AsyncClient()
    await client.aforce_login(user)

    with agent.override(model=scripted_model("rm -rf /tmp/shellpair-approval-test")):
        stream = await post_chat(client, submit("chat-2", "clean up"))

    assert "tool-approval-request" not in stream
    assert await ToolCallAudit.objects.filter(session_id="chat-2", tool="run_command").aexists()


@requires_ssh
async def test_sudo_uses_stored_password_without_exposing_it():
    user = await make_user()
    host = await make_ssh_host()
    await make_session(user, host, session_id="chat-3")
    client = AsyncClient()
    await client.aforce_login(user)

    with agent.override(model=scripted_model("id -u", sudo=True)):
        stream = await post_chat(client, submit("chat-3", "whoami as root"))

    assert '"stdout":"0"' in stream or '\\"stdout\\": \\"0\\"' in stream
    assert "shellpair\\n" not in stream.split("tool-input")[0]  # password never echoed
    session = await AgentSession.objects.aget(pk="chat-3")
    assert "shellpair" not in json.dumps(session.ui_messages).replace('"shellpair"', "")


async def test_unknown_session_is_404():
    user = await make_user()
    client = AsyncClient()
    await client.aforce_login(user)
    resp = await client.post(
        "/api/agent/chat/", submit("nope", "hi"), content_type="application/json"
    )
    assert resp.status_code == 404


async def test_agent_cannot_use_a_host_outside_its_session():
    user = await make_user()
    attached, other = await make_ssh_host(), await make_ssh_host(name="other")
    await make_session(user, attached, session_id="chat-s")
    client = AsyncClient()
    await client.aforce_login(user)

    async def stream_fn(messages: list[ModelMessage], info: AgentInfo):
        if any(isinstance(p, RetryPromptPart) for m in messages for p in getattr(m, "parts", [])):
            yield "understood"
            return
        args = {"host_id": other.id, "command": "echo hi"}
        yield {0: DeltaToolCall(name="run_command", json_args=json.dumps(args), tool_call_id="c1")}

    with agent.override(model=FunctionModel(stream_function=stream_fn)):
        stream = await post_chat(client, submit("chat-s", "touch the other host"))

    assert "is not attached to this session" in stream
    assert not await ToolCallAudit.objects.filter(session_id="chat-s").aexists()


async def test_regenerate_replaces_the_answer_and_usage_adds_up():
    user = await make_user()
    await make_session(user, session_id="chat-r")
    client = AsyncClient()
    await client.aforce_login(user)
    answers = iter(["first answer", "second answer"])

    async def stream_fn(messages: list[ModelMessage], info: AgentInfo):
        yield next(answers)

    with agent.override(model=FunctionModel(stream_function=stream_fn)):
        await post_chat(client, submit("chat-r", "hello"))
        session = await AgentSession.objects.aget(pk="chat-r")
        first = dict(session.usage)
        assert first["requests"] == 1 and first["input_tokens"] > 0 and first["output_tokens"] > 0
        assert first["context_tokens"] == first["input_tokens"] + first["output_tokens"]

        user_message, answer = session.ui_messages
        stream = await post_chat(
            client,
            {
                "trigger": "regenerate-message",
                "id": "chat-r",
                "messageId": answer["id"],
                "messages": [user_message],
            },
        )

    assert "second answer" in stream
    session = await AgentSession.objects.aget(pk="chat-r")
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant"]
    assert "second answer" in session.search_text and "first answer" not in session.search_text
    # The tokens of the replaced answer were spent too; the context is the conversation as it is.
    assert session.usage["requests"] == 2
    assert session.usage["input_tokens"] == 2 * first["input_tokens"]
    assert session.usage["context_tokens"] == first["context_tokens"]


async def test_what_is_open_in_the_tab_reaches_the_prompt():
    from apps.agent import tooling

    from .sftpkit import make_host

    host = await make_host(1, "web-01")
    panes = ["agent", f"files:{host.id}", str(host.id), f"{host.id}:2", "note:Switches/EX.md", f"file:{host.id}:/etc/hosts"]
    await AgentSession.objects.acreate(id="tab-p", panes=panes)
    text = await tooling.tab_instructions(tooling.AgentDeps(session_id="tab-p", host_ids=[host.id]))
    assert "- note Switches/EX.md" in text and "notes_read" in text
    assert "- file /etc/hosts on web-01" in text
    assert "- terminal 1 on web-01 (your commands are typed here)" in text
    assert "- terminal 2 on web-01\n" in text + "\n"
    assert "agent" not in text.split("\n", 1)[1] and "files" not in text.split("\n", 1)[1]

    await AgentSession.objects.acreate(id="tab-e", panes=["agent"])
    assert await tooling.tab_instructions(tooling.AgentDeps(session_id="tab-e")) == ""
    assert await tooling.tab_instructions(tooling.AgentDeps()) == ""


async def test_suggest_replies_ends_the_answer_in_one_request():
    user = await make_user()
    await make_session(user, session_id="chat-sr")
    client = AsyncClient()
    await client.aforce_login(user)
    requests = []

    async def stream_fn(messages: list[ModelMessage], info: AgentInfo):
        requests.append(len(messages))
        if len(requests) > 1:
            yield "Cleaned."
            return
        yield "The disk is 91% full."
        args = {"replies": [" Find what fills the disk ", "Clean the apt cache"]}
        yield {1: DeltaToolCall(name="suggest_replies", json_args=json.dumps(args), tool_call_id="s1")}

    with agent.override(model=FunctionModel(stream_function=stream_fn)):
        stream = await post_chat(client, submit("chat-sr", "How is the disk?"))
        # What the model said is untouched, and nothing asked it again for the tool's result.
        assert "The disk is 91% full." in stream and '"toolName":"suggest_replies"' in stream
        assert len(requests) == 1
        session = await AgentSession.objects.aget(pk="chat-sr")
        assert session.run_state == "idle" and session.usage["requests"] == 1
        part = next(p for p in session.ui_messages[-1]["parts"] if p["type"] == "tool-suggest_replies")
        # As the model sent them: the chat trims and filters them itself.
        assert [r.strip() for r in part["input"]["replies"]] == [
            "Find what fills the disk",
            "Clean the apt cache",
        ]

        # The next message continues a conversation that has the call in it.
        second = {
            "trigger": "submit-message",
            "id": "chat-sr",
            "messages": [
                {"id": "u2", "role": "user", "parts": [{"type": "text", "text": "Clean the apt cache"}]}
            ],
        }
        assert "Cleaned." in await post_chat(client, second)


async def test_suggest_replies_refuses_too_many_or_empty_replies():
    user = await make_user()
    await make_session(user, session_id="chat-sx")
    client = AsyncClient()
    await client.aforce_login(user)
    calls = iter([["a", "b", "c", "d", "e"], ["  "], ["Fine"]])
    ids = iter(range(10))

    async def stream_fn(messages: list[ModelMessage], info: AgentInfo):
        args = {"replies": next(calls)}
        call_id = f"s{next(ids)}"  # every call of a model has an id of its own
        yield "Here is the answer."
        yield {1: DeltaToolCall(name="suggest_replies", json_args=json.dumps(args), tool_call_id=call_id)}

    with agent.override(model=FunctionModel(stream_function=stream_fn)):
        await post_chat(client, submit("chat-sx", "hi"))

    session = await AgentSession.objects.aget(pk="chat-sx")
    parts = [p for p in session.ui_messages[-1]["parts"] if p["type"] == "tool-suggest_replies"]
    # The two refused calls were retried; the one that passed is the last part and ended the answer.
    assert len(parts) == 3 and session.ui_messages[-1]["parts"][-1] == parts[-1]
    assert parts[-1]["input"]["replies"] == ["Fine"]


async def test_suggest_replies_cannot_stand_in_for_the_answer():
    user = await make_user()
    await make_session(user, session_id="chat-st")
    client = AsyncClient()
    await client.aforce_login(user)
    requests = []

    async def stream_fn(messages: list[ModelMessage], info: AgentInfo):
        requests.append(1)
        if len(requests) == 1:  # the answer went into the thinking, and only the buttons were sent
            args = {"replies": ["Yes, replace it", "No"]}
            yield {0: DeltaToolCall(name="suggest_replies", json_args=json.dumps(args), tool_call_id="a")}
            return
        yield "The 20 s pause comes from the script, not from your snippet. Replace it?"
        args = {"replies": ["Yes, replace it", "No"]}
        yield {1: DeltaToolCall(name="suggest_replies", json_args=json.dumps(args), tool_call_id="b")}

    with agent.override(model=FunctionModel(stream_function=stream_fn)):
        stream = await post_chat(client, submit("chat-st", "Can the pause go?"))

    assert len(requests) == 2 and "The 20 s pause comes from the script" in stream
    session = await AgentSession.objects.aget(pk="chat-st")
    parts = session.ui_messages[-1]["parts"]
    assert any(p["type"] == "text" and "20 s pause" in p["text"] for p in parts)
    assert parts[-1]["type"] == "tool-suggest_replies"


def test_the_result_of_a_call_is_sent_to_the_model_once():
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
    from pydantic_ai.messages import ToolReturnPart as Return

    from apps.agent.history import drop_repeated_tool_returns

    # What a run that ended on the output tool stored, and the next run's copy of its result.
    history = [
        ModelRequest(parts=[UserPromptPart(content="hi")]),
        ModelResponse(parts=[ToolCallPart(tool_name="suggest_replies", args={}, tool_call_id="s1")]),
        ModelRequest(parts=[Return(tool_name="suggest_replies", content="done", tool_call_id="s1")]),
        ModelRequest(
            parts=[
                Return(tool_name="suggest_replies", content="done", tool_call_id="s1"),
                UserPromptPart(content="go on"),
            ]
        ),
    ]
    out = drop_repeated_tool_returns(history)
    returns = [p.tool_call_id for m in out for p in m.parts if isinstance(p, Return)]
    assert returns == ["s1"]
    assert [type(p).__name__ for p in out[-1].parts] == ["UserPromptPart"]
    # A request that held nothing else disappears; nothing is repeated, nothing else is touched.
    assert len(drop_repeated_tool_returns(history[:3] + [history[2]])) == 3
    assert drop_repeated_tool_returns(history[:3]) == history[:3]
