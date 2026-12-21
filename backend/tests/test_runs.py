"""
Agent runs belong to the backend (`apps/agent/runs.py`): they go on without a browser, any device
can join one from its beginning, an approval is waited for with the run ended and stored, Stop
keeps what was done, and a run cut short by a failure or a restart keeps its progress.
"""

import asyncio
import json
import re

import pytest
from asgiref.sync import sync_to_async
from channels.testing.websocket import WebsocketCommunicator
from django.test import AsyncClient
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from apps.agent import runs
from apps.agent.agent import agent
from apps.agent.models import AgentSession
from apps.inventory.models import Group, Host
from config.asgi import application

from .conftest import make_user, session_cookie
from .test_agent import make_session, submit

pytestmark = [pytest.mark.django_db(transaction=True)]

ORIGIN = (b"origin", b"http://localhost")


@pytest.fixture(autouse=True)
async def _no_runs_left():
    runs._swept = False
    yield
    for run in list(runs._runs.values()):
        run.task.cancel()
        await asyncio.gather(run.task, return_exceptions=True)
    for task in list(runs._follow_ups):
        await asyncio.gather(task, return_exceptions=True)


async def setup(session_id: str) -> AsyncClient:
    user = await make_user()
    await make_session(user, session_id=session_id)
    client = AsyncClient()
    await client.aforce_login(user)
    return client


async def post(client: AsyncClient, body: dict):
    return await client.post("/api/agent/chat/", body, content_type="application/json")


async def drain(resp) -> str:
    return b"".join([chunk async for chunk in resp.streaming_content]).decode()


async def session_of(session_id: str) -> AgentSession:
    return await AgentSession.objects.aget(pk=session_id)


@sync_to_async
def another_host(session_id: str) -> Host:
    """Attaches a host to the session and returns a second one of its group, for `request_host`."""
    group = Group.objects.create(name="Prod")
    AgentSession.objects.get(pk=session_id).hosts.add(
        Host.objects.create(group=group, name="web", hostname="10.0.0.1")
    )
    return Host.objects.create(group=group, name="db", hostname="10.0.0.2")


@sync_to_async
def host_ids(session_id: str) -> set[int]:
    return set(AgentSession.objects.get(pk=session_id).hosts.values_list("id", flat=True))


async def until(condition, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not await condition():
            await asyncio.sleep(0.02)


def user_texts(messages) -> list[str]:
    """What the operator wrote, without the time each message was sent at."""
    return [
        runs._SENT.sub("", part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]


def tool_then_gate(gate: asyncio.Event, reached: asyncio.Event):
    """A tool call first; the second request waits at `gate`, then answers "done"."""

    async def model(messages, info: AgentInfo):
        if not any(isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])):
            yield {0: DeltaToolCall(name="list_hosts", json_args="{}", tool_call_id="c1")}
            return
        reached.set()
        await gate.wait()
        yield "done"

    return FunctionModel(stream_function=model)


async def test_a_run_goes_on_without_the_browser_and_another_device_joins_it():
    client = await setup("r1")
    gate, reached = asyncio.Event(), asyncio.Event()
    with agent.override(model=tool_then_gate(gate, reached)):
        resp = await post(client, submit("r1", "do it"))
        reading = asyncio.create_task(drain(resp))
        await asyncio.wait_for(reached.wait(), 5)
        reading.cancel()  # the browser is closed
        await asyncio.gather(reading, return_exceptions=True)

        assert (await session_of("r1")).run_state == "running"
        # A device that opens the session now sees the question, and gets the answer as a stream.
        detail = (await client.get("/api/agent/sessions/r1/")).json()
        assert detail["run_state"] == "running"
        assert [m["role"] for m in detail["ui_messages"]] == ["user"]
        busy = await post(client, submit("r1", "again"))
        assert busy.status_code == 409 and json.loads(busy.content)["code"] == "busy"

        joined = await client.get("/api/agent/chat/r1/stream/")
        assert joined.status_code == 200
        joining = asyncio.create_task(drain(joined))
        await asyncio.sleep(0.1)
        gate.set()
        stream = await asyncio.wait_for(joining, 5)

    # From the beginning: the tool call made before this device connected, then the answer.
    assert stream.index('"type":"start"') < stream.index("tool-input-available") < stream.index("done")
    session = await session_of("r1")
    assert session.run_state == "idle" and session.wip is None
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant"]
    # One answer with both steps, under the id the stream announced.
    assert f'"messageId":"{session.ui_messages[1]["id"]}"' in stream
    kinds = [p["type"] for p in session.ui_messages[1]["parts"]]
    assert kinds == ["step-start", "tool-list_hosts", "step-start", "text"]
    assert (await client.get("/api/agent/chat/r1/stream/")).status_code == 204


async def test_an_approval_is_waited_for_with_the_run_ended_and_the_answer_continues_it():
    client = await setup("r2")
    wanted = await another_host("r2")
    gate = asyncio.Event()
    args = json.dumps({"host_id": wanted.id, "reason": "the database is there"})

    async def model(messages, info: AgentInfo):
        if not any(isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])):
            yield "I need one more. "
            yield {0: DeltaToolCall(name="request_host", json_args=args, tool_call_id="c1")}
            return
        await gate.wait()
        yield "Attached."

    with agent.override(model=FunctionModel(stream_function=model)):
        await drain(await post(client, submit("r2", "check the database")))
        session = await session_of("r2")
        assert session.run_state == "waiting" and runs.active("r2") is None
        asked = session.ui_messages[-1]
        part = next(p for p in asked["parts"] if p.get("state") == "approval-requested")

        # Any device answers: the assistant message with the approval, nothing else.
        answered = {
            **asked,
            "parts": [
                {**p, "state": "approval-responded", "approval": {**p["approval"], "approved": True}}
                if p is part
                else p
                for p in asked["parts"]
            ],
        }
        body = {"trigger": "submit-message", "id": "r2", "messages": [answered]}
        answering = asyncio.create_task(drain(await post(client, body)))
        await until(lambda: asyncio.sleep(0, runs.active("r2") is not None))
        joining = asyncio.create_task(drain(await client.get("/api/agent/chat/r2/stream/")))
        await asyncio.sleep(0.1)
        gate.set()
        own, joined = await asyncio.wait_for(asyncio.gather(answering, joining), 5)

    # The device that answered already shows the first part of the message; one that joins is
    # sent it again before the continuation, under the same message id.
    assert "I need one more." not in own and "Attached." in own
    assert joined.index("I need one more.") < joined.index("tool-output-available") < joined.index("Attached.")
    assert f'"messageId": "{asked["id"]}"' in joined and f'"messageId":"{asked["id"]}"' in own
    session = await session_of("r2")
    assert session.run_state == "idle"
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant"]
    states = [p.get("state") for p in session.ui_messages[1]["parts"] if p["type"].startswith("tool-")]
    assert states == ["output-available"]
    assert wanted.id in await host_ids("r2")


async def test_stop_keeps_what_was_done_and_the_conversation_goes_on():
    client = await setup("r3")
    gate, reached = asyncio.Event(), asyncio.Event()
    with agent.override(model=tool_then_gate(gate, reached)):
        reading = asyncio.create_task(drain(await post(client, submit("r3", "do it"))))
        await asyncio.wait_for(reached.wait(), 5)
        assert (await client.post("/api/agent/sessions/r3/stop/")).status_code == 204
        await asyncio.wait_for(reading, 5)
        await until(lambda: asyncio.sleep(0, runs.active("r3") is None))

        session = await session_of("r3")
        assert session.run_state == "idle"
        parts = [p["type"] for m in session.ui_messages for p in m["parts"]]
        assert "tool-list_hosts" in parts
        assert (await client.post("/api/agent/sessions/r3/stop/")).status_code == 409

        gate.set()
        body = submit("r3", "go on")
        body["messages"][0]["id"] = "u2"
        assert "done" in await drain(await post(client, body))
    session = await session_of("r3")
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant", "user", "assistant"]


async def test_a_run_that_fails_keeps_its_progress_and_is_marked_interrupted():
    client = await setup("r4")

    async def model(messages, info: AgentInfo):
        if not any(isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])):
            yield {0: DeltaToolCall(name="list_hosts", json_args="{}", tool_call_id="c1")}
            return
        raise RuntimeError("the provider is down")
        yield ""

    with agent.override(model=FunctionModel(stream_function=model)):
        stream = await drain(await post(client, submit("r4", "do it")))
    assert '"type":"error"' in stream
    session = await session_of("r4")
    assert session.run_state == "interrupted" and "provider is down" in session.run_error
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant"]
    assert "tool-list_hosts" in [p["type"] for p in session.ui_messages[1]["parts"]]


async def test_a_run_the_backend_did_not_live_to_finish_is_recovered_on_the_next_start():
    client = await setup("r5")
    wip = ModelMessagesTypeAdapter.dump_python(
        [ModelRequest(parts=[UserPromptPart(content="upgrade the kernel")])], mode="json"
    )
    await AgentSession.objects.filter(pk="r5").aupdate(run_state="running", wip=wip)

    detail = (await client.get("/api/agent/sessions/r5/")).json()
    assert detail["run_state"] == "interrupted" and "restarted" in detail["run_error"]
    assert detail["ui_messages"][0]["parts"][0]["text"] == "upgrade the kernel"
    seen: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        seen.append(user_texts(messages))
        yield "going on"

    with agent.override(model=FunctionModel(stream_function=model)):
        await drain(await post(client, submit("r5", "continue")))
    assert seen == [["upgrade the kernel", "continue"]]
    assert (await session_of("r5")).run_state == "idle"


async def steer(client: AsyncClient, session_id: str, text: str):
    return await client.post(
        f"/api/agent/sessions/{session_id}/steer/", {"text": text}, content_type="application/json"
    )


async def test_a_message_sent_during_a_run_reaches_the_agent_and_the_conversation():
    client = await setup("r6")
    gate = asyncio.Event()
    seen: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        seen.append(user_texts(messages))
        if len(seen) == 1:
            await gate.wait()  # the operator writes while the agent is busy
            yield {0: DeltaToolCall(name="list_hosts", json_args="{}", tool_call_id="c1")}
        else:
            yield "done"

    assert (await steer(client, "r6", "too early")).status_code == 409
    with agent.override(model=FunctionModel(stream_function=model)):
        reading = asyncio.create_task(drain(await post(client, submit("r6", "start"))))
        await until(lambda: asyncio.sleep(0, len(seen) == 1))
        assert (await steer(client, "r6", "use the other host")).status_code == 204
        assert (await session_of("r6")).queued == ["use the other host"]
        gate.set()
        stream = await asyncio.wait_for(reading, 5)

    assert seen == [["start"], ["start", "use the other host"]]
    assert "data-enqueued-messages" in stream and "use the other host" in stream
    session = await session_of("r6")
    assert session.queued == []
    # Saved, it is a message of the user between two parts of the answer.
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant", "user", "assistant"]
    assert session.ui_messages[2]["parts"][0]["text"] == "use the other host"


async def test_a_message_that_came_too_late_for_the_run_starts_the_next_one():
    client = await setup("r7")
    gate = asyncio.Event()
    seen: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        seen.append(user_texts(messages))
        if len(seen) == 1:
            await gate.wait()  # writing the final answer: no request follows in this run
        yield f"answer {len(seen)}"

    with agent.override(model=FunctionModel(stream_function=model)):
        reading = asyncio.create_task(drain(await post(client, submit("r7", "start"))))
        await until(lambda: asyncio.sleep(0, len(seen) == 1))
        assert (await steer(client, "r7", "one more thing")).status_code == 204
        gate.set()
        await asyncio.wait_for(reading, 5)

        async def answered_twice():
            return len(seen) == 2 and (await session_of("r7")).run_state == "idle"

        await until(answered_twice)
    assert seen[1] == ["start", "one more thing"]
    session = await session_of("r7")
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant", "user", "assistant"]
    assert session.queued == []


async def test_closing_the_tab_stops_the_run_and_drops_what_waited_for_it():
    client = await setup("r8")
    gate, reached = asyncio.Event(), asyncio.Event()
    with agent.override(model=tool_then_gate(gate, reached)):
        reading = asyncio.create_task(drain(await post(client, submit("r8", "do it"))))
        await asyncio.wait_for(reached.wait(), 5)
        assert (await steer(client, "r8", "and then this")).status_code == 204
        closed = await client.post("/api/agent/sessions/r8/closed/", {}, content_type="application/json")
        assert closed.status_code == 204
        assert runs.active("r8") is None  # over by the time the request is answered
        await asyncio.wait_for(reading, 5)
        await asyncio.gather(*runs._follow_ups)

    assert runs.active("r8") is None
    session = await session_of("r8")
    assert session.run_state == "idle" and session.queued == []
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant"]


async def test_the_browsers_hear_about_runs():
    user = await make_user()
    await make_session(user, session_id="r8")
    client = AsyncClient()
    await client.aforce_login(user)
    comm = WebsocketCommunicator(
        application, "/ws/sessions/r8/", headers=[ORIGIN, (b"cookie", await session_cookie(user))]
    )
    assert (await comm.connect())[0]
    assert await comm.receive_json_from() == {"type": "state", "run_state": "idle", "queued": []}

    async def say(messages, info: AgentInfo):
        yield "hello"

    with agent.override(model=FunctionModel(stream_function=say)):
        await drain(await post(client, submit("r8", "hi")))
    events = [await comm.receive_json_from(timeout=5) for _ in range(2)]
    assert events == [{"type": "run", "state": "running"}, {"type": "run", "state": "idle"}]
    await comm.disconnect()


async def test_ask_user_waits_for_the_operator_and_returns_their_answers():
    client = await setup("r9")
    args = json.dumps(
        {
            "questions": [
                {"question": "Which release?", "options": [{"label": "stable"}, {"label": "testing"}]},
                {"question": "Reboot after?", "options": [{"label": "yes"}, {"label": "no"}]},
                {"question": "Which hosts?", "options": [{"label": "web1"}, {"label": "web2"}], "multiple": True},
                {"question": "Keep the old kernel?", "options": [{"label": "yes"}, {"label": "no"}]},
            ]
        }
    )
    seen: list = []

    async def model(messages, info: AgentInfo):
        returns = [
            p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)
        ]
        if not returns:
            yield {0: DeltaToolCall(name="ask_user", json_args=args, tool_call_id="q1")}
            return
        seen.append(returns[-1].content)
        yield "Going with it."

    with agent.override(model=FunctionModel(stream_function=model)):
        await drain(await post(client, submit("r9", "upgrade it")))
        session = await session_of("r9")
        assert session.run_state == "waiting"
        asked = session.ui_messages[-1]
        part = next(p for p in asked["parts"] if p.get("state") == "approval-requested")
        assert part["input"]["questions"][1]["question"] == "Reboot after?"

        reason = json.dumps(["testing", "at night", ["web1", "web2"], ""])
        picked = {**part["approval"], "approved": True, "reason": reason}
        answered = {
            **asked,
            "parts": [
                {**p, "state": "approval-responded", "approval": picked} if p is part else p
                for p in asked["parts"]
            ],
        }
        body = {"trigger": "submit-message", "id": "r9", "messages": [answered]}
        await asyncio.wait_for(drain(await post(client, body)), 5)

    answers = {
        "answers": [
            {"question": "Which release?", "answer": "testing"},
            {"question": "Reboot after?", "answer": "at night"},
            {"question": "Which hosts?", "answer": ["web1", "web2"]},
            {"question": "Keep the old kernel?", "answer": ""},
        ]
    }
    assert seen == [answers]
    session = await session_of("r9")
    assert session.run_state == "idle"
    part = next(p for p in session.ui_messages[-1]["parts"] if p["type"] == "tool-ask_user")
    assert part["state"] == "output-available" and part["output"] == answers


async def test_a_new_message_instead_of_an_answer_closes_the_pending_approval():
    client = await setup("r9")
    wanted = await another_host("r9")
    args = json.dumps({"host_id": wanted.id, "reason": "the database is there"})
    seen: list[list[str]] = []

    async def model(messages, info: AgentInfo):
        seen.append(user_texts(messages))
        if len(seen) == 1:
            yield {0: DeltaToolCall(name="request_host", json_args=args, tool_call_id="c1")}
        else:
            yield "as you wish"

    with agent.override(model=FunctionModel(stream_function=model)):
        await drain(await post(client, submit("r9", "check the database")))
        assert (await session_of("r9")).run_state == "waiting"
        body = submit("r9", "no, forget it")
        body["messages"][0]["id"] = "u2"
        stream = await drain(await post(client, body))

    assert "as you wish" in stream, stream
    session = await session_of("r9")
    assert session.run_state == "idle"
    assert [m["role"] for m in session.ui_messages] == ["user", "assistant", "user", "assistant"]
    assert wanted.id not in await host_ids("r9")
    states = [p.get("state") for p in session.ui_messages[1]["parts"] if p["type"].startswith("tool-")]
    assert "approval-requested" not in states


async def test_a_long_conversation_is_not_stopped_by_a_request_limit():
    # Pydantic AI's default is 50 model requests, counted over the stored conversation.
    client = await setup("r13")
    asked = 0

    async def model(messages, info: AgentInfo):
        nonlocal asked
        asked += 1
        if asked <= 55:
            yield {0: DeltaToolCall(name="list_hosts", json_args="{}", tool_call_id=f"c{asked}")}
        else:
            yield "done"

    with agent.override(model=FunctionModel(stream_function=model)):
        stream = await drain(await post(client, submit("r13", "work")))

    assert "request_limit" not in stream and '"done"' in stream
    assert (await session_of("r13")).run_state == "idle"


async def test_a_message_instead_of_answers_tells_the_agent_the_questions_were_skipped():
    client = await setup("r12")
    args = json.dumps(
        {"questions": [{"question": "Which?", "options": [{"label": "a"}, {"label": "b"}]}]}
    )
    told: list[str] = []

    async def model(messages, info: AgentInfo):
        returns = [
            p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)
        ]
        if not returns:
            yield {0: DeltaToolCall(name="ask_user", json_args=args, tool_call_id="q1")}
            return
        told.append(str(returns[-1].content))
        yield "ok"

    with agent.override(model=FunctionModel(stream_function=model)):
        await drain(await post(client, submit("r12", "ask me")))
        body = submit("r12", "never mind")
        body["messages"][0]["id"] = "u2"
        stream = await drain(await post(client, body))

    assert told == [runs.SKIPPED_QUESTIONS]
    # The call is in the previous answer: a chunk about it would break the browser's new one.
    assert "tool-output-denied" not in stream and '"ok"' in stream
    part = (await session_of("r12")).ui_messages[1]["parts"][-1]
    assert part["state"] == "output-denied"


async def test_the_agent_is_told_when_each_message_was_sent_and_nobody_else_sees_it(settings):
    settings.TIME_ZONE = "Europe/Warsaw"
    client = await setup("r10")
    seen: list[str] = []

    async def model(messages, info: AgentInfo):
        seen.extend(
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
        )
        yield "ok"

    with agent.override(model=FunctionModel(stream_function=model)):
        stream = await drain(await post(client, submit("r10", "what time is it?")))

    stamp, text = seen[0].split("\n", 1)
    assert text == "what time is it?"
    assert re.fullmatch(
        r"<sent>\d{4}-\d\d-\d\d \d\d:\d\d \w{3}, Europe/Warsaw \(UTC[+-]\d\d:\d\d\)</sent>", stamp
    ), stamp
    # It is for the model only: not in the stream, not in what a browser loads or searches.
    session = await session_of("r10")
    assert "<sent>" not in stream
    assert session.ui_messages[0]["parts"][0]["text"] == "what time is it?"
    assert "<sent>" not in session.search_text and session.title == "what time is it?"
