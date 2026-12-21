"""
Agent runs. A run belongs to the backend, not to the browser that asked for it: it is a task of
this process that goes on when the browser is closed, and any device can watch it. Closing the
session's tab in the app ends it (`end`).

- `start` begins a run for a chat request. The conversation is read from the store
  (`conversation_store.py`); the request only carries the new turn (a message, or the answers to
  approvals). What the run streams is kept in a buffer, so a device that connects later gets it
  from the beginning (`Run.subscribe`, the AI SDK's `resumeStream`).
- A run that needs the operator (an approval) ENDS with the request stored: the session is
  `waiting`, for as long as it takes and across restarts; the answer starts the next run.
- Before every request to the model the run's new messages are written to `AgentSession.wip`. A
  run that fails, or that the process did not live to finish, keeps that much (`_recover`) and
  the session is `interrupted`; the operator tells the agent to go on.
- `steer`: a message for the run in progress, delivered before its next request to the model;
  one that came too late starts the next run.

The registry is in memory, like the terminals: the backend is a single process.
"""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace

from asgiref.sync import async_to_sync, sync_to_async
from django.db import transaction
from django.utils import timezone
from pydantic_ai import CancellationToken, DeferredToolRequests, DeferredToolResults, ToolDenied
from pydantic_ai.capabilities import Hooks, ProcessHistory
from pydantic_ai.conversation import Conversation
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelResponse,
    NativeToolReturnPart,
    TextPart,
    ThinkingPart,
)
from pydantic_ai.ui.vercel_ai import VercelAIAdapter

# The adapter's own ids for everything but the assistant's messages (it restores the id the
# browser gave a user message). Private: pydantic-ai is pinned to an exact version.
from pydantic_ai.ui.vercel_ai._adapter import _generate_message_id
from pydantic_ai.ui.vercel_ai.response_types import (
    ErrorChunk,
    ReasoningDeltaChunk,
    ReasoningEndChunk,
    ReasoningStartChunk,
    TextDeltaChunk,
    TextEndChunk,
    TextStartChunk,
    ToolOutputDeniedChunk,
)
from pydantic_ai.usage import UsageLimits
from pydantic_core import to_jsonable_python

from . import (
    catalog,
    compaction,
    conversation_store,
    live,
    mcp_client,
    providers,
    runbooks,
    skills,
    web,
)
from .agent import AgentDeps, agent
from .history import drop_repeated_tool_returns, shorten_old_results
from .models import AgentSession, AgentSettings

log = logging.getLogger(__name__)

# Matches the AI SDK major used by the frontend (`ai` v7 speaks the v6 data-stream protocol).
SDK_VERSION = 7
# How long closing a tab waits for its stopped run before the terminals are closed anyway.
END_TIMEOUT = 10
State = AgentSession.RunState
RESTARTED = "The backend restarted while the agent was working. What it did until then is kept."


# When a message of the operator was sent, in front of its text: the agent's only clock. It is
# part of the stored message (so the conversation reads the same on every request and the prompt
# cache holds) and is left out wherever the message is shown (`ui_messages`, the frontend).
_SENT = re.compile(r"^<sent>[^<]*</sent>\n?")


def sent_now() -> str:
    """`<sent>2026-11-25 20:55 Wed, Europe/Warsaw (UTC+01:00)</sent>` for the moment of the call."""
    now = timezone.localtime()
    offset = now.strftime("%z")
    return (
        f"<sent>{now:%Y-%m-%d %H:%M %a}, {timezone.get_current_timezone_name()} "
        f"(UTC{offset[:3]}:{offset[3:]})</sent>\n"
    )


def _stamped(body: bytes, servers: set[str]) -> bytes:
    """
    The chat request as the model gets it: the time it arrived before the text of the operator's
    message, and the runbook they called (`/name`) after it.
    """
    data = json.loads(body)
    last = (data.get("messages") or [None])[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return body
    parts = last.setdefault("parts", [])
    text = next((p for p in parts if isinstance(p, dict) and p.get("type") == "text"), None)
    if text is None:
        parts.append({"type": "text", "text": sent_now().rstrip("\n")})
    else:
        typed = _SENT.sub("", str(text.get("text", "")))
        text["text"] = sent_now() + runbooks.expand(typed, servers)
    return json.dumps(data).encode()


def _unstamped(message: dict) -> dict:
    """A user UI message as the operator wrote it."""
    for part in message.get("parts", []):
        if part.get("type") == "text":
            part["text"] = runbooks.typed(_SENT.sub("", part.get("text", "")))
    return message


# What the agent is told when the operator wrote a message instead of answering `ask_user`.
SKIPPED_QUESTIONS = (
    "The operator skipped these questions and sent a message instead. "
    "Drop the questions: do nothing about them and answer the message."
)


class Busy(Exception):
    """A run of this session is already going."""


@dataclass(eq=False)
class Run:
    session_id: str
    # The message that started the run. It is stored with the rest when the run ends; until then
    # a device that loads the session gets it from here.
    opening: list[dict] = field(default_factory=list)
    # For a run that continues an assistant message (after an approval): the chunks that build
    # the stored part of that message again.
    prefix: list[str] = field(default_factory=list)
    chunks: list[str] = field(default_factory=list)
    done: bool = False
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    token: CancellationToken = field(default_factory=CancellationToken)
    task: asyncio.Task | None = None

    async def subscribe(self, *, joining: bool = False) -> AsyncIterator[str]:
        """
        The run's stream from its start, then live. `joining`: a device that reconnects. The AI
        SDK starts the assistant message afresh on a reconnect, so it first gets what earlier
        runs wrote into that message; the device that sent the request already shows it.
        """
        for chunk in self.prefix if joining else []:
            yield chunk
        sent = 0
        while True:
            async with self.changed:
                await self.changed.wait_for(lambda sent=sent: len(self.chunks) > sent or self.done)
            while sent < len(self.chunks):
                yield self.chunks[sent]
                sent += 1
            if self.done:
                return

    async def _add(self, chunk: str | None) -> None:
        async with self.changed:
            if chunk is None:
                self.done = True
            else:
                self.chunks.append(chunk)
            self.changed.notify_all()


_runs: dict[str, Run] = {}
_follow_ups: set[asyncio.Task] = set()  # asyncio keeps only weak references to tasks
_swept = False


def active(session_id: str) -> Run | None:
    return _runs.get(session_id)


def running() -> int:
    """How many runs an update would interrupt."""
    return sum(not run.done for run in list(_runs.values()))


# --- The conversation as the browser shows it ---------------------------------------------------


def _message_id(message: ModelMessage, role: str, index: int) -> str:
    # Known before the answer exists, so the stream can announce it (`server_message_id`).
    return f"a-{message.run_id}" if role == "assistant" else _generate_message_id(message, role, index)


def _notes_as_text(message: ModelMessage) -> ModelMessage:
    """The agent's notes before its tool calls (`catalog.writes_notes`) as the text they are."""
    if not isinstance(message, ModelResponse) or not catalog.writes_notes(message.model_name):
        return message
    return replace(
        message,
        parts=[
            # The dump joins neighbouring texts into one: the blank line keeps them apart.
            TextPart(p.content.rstrip() + "\n\n") if isinstance(p, ThinkingPart) and p.content.strip() else p
            for p in message.parts
        ],
    )


async def _stream_notes_as_text(stream: AsyncIterator) -> AsyncIterator:
    """`_notes_as_text` for the stream. A block without text is thinking: nothing is sent."""
    started: set[str] = set()
    async for event in stream:
        if isinstance(event, ReasoningStartChunk):
            continue
        if isinstance(event, ReasoningDeltaChunk):
            if not event.delta:
                continue
            if event.id not in started:
                started.add(event.id)
                yield TextStartChunk(id=event.id)
            yield TextDeltaChunk(id=event.id, delta=event.delta)
        elif isinstance(event, ReasoningEndChunk):
            if event.id in started:
                yield TextEndChunk(id=event.id)
        else:
            yield event


def ui_messages(messages: list[ModelMessage]) -> list[dict]:
    """
    Model messages as AI SDK UI messages. The dump has one assistant message per model response,
    the stream one per turn with steps: they are joined here, so a conversation loaded from the
    backend has the shape and the ids of the one a browser built from the stream.
    """
    out: list[dict] = []
    messages = [_notes_as_text(m) for m in messages]
    dumped = VercelAIAdapter.dump_messages(
        messages, sdk_version=SDK_VERSION, generate_message_id=_message_id
    )
    # A web search called in one response with our own tools gets its result in the next
    # response. The dump pairs a provider's call with a result of the same response only, and
    # shows one without as waiting for an approval, which it never is: nobody can answer it.
    results = {
        part.tool_call_id: part
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, NativeToolReturnPart)
    }
    for message in dumped:
        item = message.model_dump(mode="json", by_alias=True, exclude_none=True)
        for part in item["parts"]:
            if part.get("providerExecuted") and part.get("state") == "approval-requested":
                del part["approval"]
                result = results.get(part["toolCallId"])
                part["state"] = "output-available" if result else "input-available"
                if result:
                    part["output"] = to_jsonable_python(result.content)
        if item["role"] != "assistant":
            out.append(_unstamped(item))
        elif out and out[-1]["role"] == "assistant":
            out[-1]["parts"] += [{"type": "step-start"}, *item["parts"]]
        else:
            out.append({**item, "parts": [{"type": "step-start"}, *item["parts"]]})
    return out


def shown(session: AgentSession) -> list[dict]:
    """The session's conversation for a browser, the message of the run in progress included."""
    run = _runs.get(session.id)
    return [*session.ui_messages, *(run.opening if run else [])]


def _as_chunks(message: dict) -> list[str]:
    """A stored assistant UI message as the stream chunks that build it again."""
    out: list[dict] = [{"type": "start", "messageId": message["id"]}]
    for n, part in enumerate(message["parts"]):
        kind = part["type"]
        if kind == "step-start":
            out.append({"type": "start-step"})
        elif kind in ("text", "reasoning"):
            part_id = f"{message['id']}-{n}"
            out += [
                {"type": f"{kind}-start", "id": part_id},
                {"type": f"{kind}-delta", "id": part_id, "delta": part.get("text", "")},
                {"type": f"{kind}-end", "id": part_id},
            ]
        elif kind.startswith("tool-"):
            call = {"toolCallId": part["toolCallId"]}
            out.append(
                {"type": "tool-input-available", **call, "toolName": kind.removeprefix("tool-"),
                 "input": part.get("input")}
            )
            state = part.get("state")
            if state == "output-available":
                out.append({"type": "tool-output-available", **call, "output": part.get("output")})
            elif state == "output-error":
                out.append({"type": "tool-output-error", **call, "errorText": part.get("errorText", "")})
            elif state == "output-denied":
                out.append({"type": "tool-output-denied", **call})
            elif state == "approval-requested":
                out.append({"type": "tool-approval-request", **call, "approvalId": part["approval"]["id"]})
    return [f"data: {json.dumps(chunk)}\n\n" for chunk in out]


def _title_from(messages: list[dict]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            for part in msg.get("parts", []):
                if part.get("type") == "text" and part.get("text", "").strip():
                    return part["text"].strip().splitlines()[0][:80]
    return ""


def _context_tokens(messages: list) -> int | None:
    """
    How much of the context window the conversation takes now: the last model request's input
    (the whole history, cached or not) plus the answer it produced.
    """
    for message in reversed(messages):
        if isinstance(message, ModelResponse):
            return message.usage.input_tokens + message.usage.output_tokens
    return None


# --- The session row ----------------------------------------------------------------------------


@sync_to_async
def _begin(session_id: str, opening: list[dict]) -> None:
    with transaction.atomic():
        session = AgentSession.objects.select_for_update().get(pk=session_id)
        session.run_state, session.run_error, session.wip = State.RUNNING, "", None
        session.message_count = len(session.ui_messages) + len(opening)
        session.title = session.title or _title_from(opening)
        session.save(update_fields=["run_state", "run_error", "wip", "message_count", "title", "updated_at"])


@sync_to_async
def _settle(session_id: str, state: str, *, error: str = "", usage=None, context=None) -> None:
    """A run is over: the conversation as it is stored now becomes what browsers load."""
    with transaction.atomic():
        session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
        if session is None:  # deleted while the agent worked
            return
        session.set_messages(ui_messages(conversation_store.history(session_id)))
        session.title = session.title or _title_from(session.ui_messages)
        session.run_state, session.run_error, session.wip = state, error, None
        if usage is not None:
            session.set_usage(usage, context)
        session.save(
            update_fields=[
                "ui_messages", "message_count", "search_text", "title", "usage", "run_state",
                "run_error", "wip", "updated_at",
            ]
        )


@sync_to_async
def _save_wip(session_id: str, messages: list) -> None:
    AgentSession.objects.filter(pk=session_id).update(wip=messages)


@sync_to_async
def _take_queued(session_id: str) -> list[str]:
    with transaction.atomic():
        session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
        if session is None or not session.queued:
            return []
        taken, session.queued = session.queued, []
        session.save(update_fields=["queued"])
        return taken


@sync_to_async
def _wip(session_id: str) -> list | None:
    return AgentSession.objects.filter(pk=session_id).values_list("wip", flat=True).first()


@sync_to_async
def _model_choice(session: AgentSession) -> tuple[str, str | None, AgentSettings | None]:
    """(model string, effort, the settings with the keys) for a run of this session."""
    row = AgentSettings.current()
    model_string, effort = catalog.resolve(session.model, session.effort, row)
    return model_string, effort, row


@sync_to_async
def _host_ids(session: AgentSession) -> list[int]:
    return list(session.hosts.values_list("id", flat=True))


@sync_to_async
def _stale_ids() -> list[str]:
    return list(AgentSession.objects.filter(run_state=State.RUNNING).values_list("pk", flat=True))


# --- Hooks of a run -----------------------------------------------------------------------------

hooks = Hooks()


@hooks.on.before_model_request
async def _checkpoint(ctx, request_context):
    """Before each request to the model: hand over the operator's messages, save the progress."""
    session_id = ctx.deps.session_id
    if session_id not in _runs:
        return request_context
    if queued := await _take_queued(session_id):
        connected = await runbooks.servers()
        for text in queued:
            ctx.enqueue(sent_now() + runbooks.expand(text, connected))
        await live.publish(session_id, {"type": "queued", "items": []})
    new = [m for m in request_context.messages if m.run_id == ctx.run_id]
    await _save_wip(session_id, ModelMessagesTypeAdapter.dump_python(new, mode="json"))
    return request_context


async def _capabilities(provider: str) -> dict:
    """Per-run extras for `run_stream`: capabilities and the instructions that come with them."""
    mcp, instructions = await mcp_client.capabilities_for()
    kwargs: dict = {
        "capabilities": [
            *web.capabilities(provider),
            *compaction.capabilities(provider),
            ProcessHistory(drop_repeated_tool_returns),
            ProcessHistory(shorten_old_results),
            hooks,
            *skills.capabilities(),
            *mcp,
        ]
    }
    if instructions:
        kwargs["instructions"] = instructions
    return kwargs


# --- Starting, stopping, recovering -------------------------------------------------------------


async def start(session: AgentSession, body: bytes) -> Run:
    """
    Begin a run for a chat request (the AI SDK body: `messages` holds the new turn). Raises
    `Busy`, `pydantic.ValidationError` for a bad body, `claude.ModelAuthError` without a key.
    """
    await sweep()
    run_input = VercelAIAdapter.build_run_input(body)
    model_string, effort, row = await _model_choice(session)
    model = providers.build_model(model_string, row)
    host_ids = await _host_ids(session)
    extras = await _capabilities(providers.split(model_string)[0])
    connected = await runbooks.servers()
    session = await AgentSession.objects.aget(pk=session.id)  # its state as of now

    last = run_input.messages[-1] if run_input.messages else None
    # Answers to approvals ride on the assistant message that asked: the run goes on in it.
    continues = (
        last is not None
        and last.role == "assistant"
        and session.run_state == State.WAITING
        and bool(session.ui_messages)
        and session.ui_messages[-1]["role"] == "assistant"
    )
    run_id = str(uuid.uuid4())
    before = session.ui_messages[-1] if continues else None
    opening = (
        [last.model_dump(mode="json", by_alias=True, exclude_none=True)]
        if last is not None and last.role == "user"
        else []
    )
    adapter = VercelAIAdapter(
        agent=agent,
        run_input=VercelAIAdapter.build_run_input(_stamped(body, connected)),
        sdk_version=SDK_VERSION,
        conversation_store=conversation_store.store,
        server_message_id=before["id"] if before else f"a-{run_id}",
    )
    # A new message while an approval is pending is the operator's "no" to it: the call is
    # answered as denied, or it would stay open in the conversation, asking forever.
    denied = None
    if opening and session.run_state == State.WAITING:
        stored = await conversation_store.store.load(session.id)
        pending = stored.deferred_tool_requests if stored else None
        if pending and pending.approvals:
            denied = DeferredToolResults(
                approvals={
                    call.tool_call_id: ToolDenied(
                        SKIPPED_QUESTIONS
                        if call.tool_name == "ask_user"
                        else "The operator sent a new message instead."
                    )
                    for call in pending.approvals
                }
            )
    # No await between the check and the registration: two requests cannot both pass.
    if session.id in _runs:
        raise Busy
    run = Run(session_id=session.id, opening=opening, prefix=_as_chunks(before) if before else [])
    _runs[session.id] = run
    try:
        await _begin(session.id, opening)
    except BaseException:
        del _runs[session.id]
        raise
    await live.publish(session.id, {"type": "run", "state": State.RUNNING})
    deps = AgentDeps(session_id=session.id, host_ids=host_ids)
    run.task = asyncio.create_task(
        _work(
            run,
            adapter,
            catalog.writes_notes(model_string),
            dict(
                model=model, model_settings=catalog.model_settings_for(model_string, effort), deps=deps,
                run_id=run_id, deferred_tool_results=denied or _answers(adapter),
                # Pydantic AI stops a run at 50 model requests by default, and with a
                # conversation store it counts the whole conversation: every session would die
                # at its 50th step. The operator sees the work and has Stop.
                usage_limits=UsageLimits(request_limit=None), **extras,
            ),
        )
    )
    return run


def _answers(adapter: VercelAIAdapter) -> DeferredToolResults | None:
    """
    The operator's answers to the approvals of the request. A yes may carry a text (the answers
    given on an `ask_user` card): it reaches the tool as `ctx.tool_call_metadata["answer"]`.
    """
    results = adapter.deferred_tool_results
    if results is None:
        return None
    for message in adapter.run_input.messages:
        for part in message.parts:
            approval = getattr(part, "approval", None)
            responded = getattr(part, "state", "") == "approval-responded"
            if responded and approval.approved and approval.reason:
                results.metadata[part.tool_call_id] = {"answer": approval.reason}
    return results


async def _work(run: Run, adapter: VercelAIAdapter, notes: bool, kwargs: dict) -> None:
    session_id = run.session_id
    # Calls closed by a new message belong to the previous answer, and this run streams a new
    # one: the AI SDK fails on a chunk about a call its message does not have. The browser that
    # sent the message has closed them itself; the others read the stored conversation.
    results = kwargs.get("deferred_tool_results")
    closed = set(results.approvals) if run.opening and results else set()
    outcome: dict = {}
    error = ""

    async def on_complete(result) -> None:
        waits = isinstance(result.output, DeferredToolRequests)
        outcome.update(
            state=State.WAITING if waits else State.IDLE,
            usage=result.usage,
            context=_context_tokens(result.all_messages()),
        )

    async def on_cancel(exc) -> None:  # Stop: what the run did so far is the conversation now
        if exc.conversation is not None:
            await conversation_store.store.save(exc.conversation)
            outcome.update(usage=exc.conversation.usage)
        outcome.update(state=State.IDLE)

    async def events():
        nonlocal error
        stream = adapter.run_stream(
            cancellation_token=run.token, on_complete=on_complete, on_cancel=on_cancel, **kwargs
        )
        if notes:
            stream = _stream_notes_as_text(stream)
        async for event in web.explain_errors(stream):
            if isinstance(event, ErrorChunk):
                error = event.error_text
            if isinstance(event, ToolOutputDeniedChunk) and event.tool_call_id in closed:
                continue
            yield event

    try:
        async for chunk in adapter.encode_stream(events()):
            await run._add(chunk)
    except Exception as e:
        log.exception("agent run of session %s failed", session_id)
        error = error or f"{type(e).__name__}: {e}"
    finally:
        try:
            if outcome:
                await _settle(session_id, **outcome)
            else:
                await _recover(session_id, error or "The run ended unexpectedly.")
        finally:
            _runs.pop(session_id, None)
            await run._add(None)
            state = outcome.get("state", State.INTERRUPTED)
            await live.publish(session_id, {"type": "run", "state": state})
    if state == State.IDLE:
        task = asyncio.create_task(_follow_up(session_id))
        _follow_ups.add(task)
        task.add_done_callback(_follow_ups.discard)


async def _follow_up(session_id: str) -> None:
    """Messages that came too late for the run that just ended start the next one."""
    queued = await _take_queued(session_id)
    if not queued:
        return
    await live.publish(session_id, {"type": "queued", "items": []})
    message = {
        "id": uuid.uuid4().hex,
        "role": "user",
        "parts": [{"type": "text", "text": "\n\n".join(queued)}],
    }
    body = {"id": session_id, "trigger": "submit-message", "messages": [message]}
    try:
        session = await AgentSession.objects.aget(pk=session_id)
        await start(session, json.dumps(body).encode())
    except Exception:
        log.exception("could not start a run for the queued messages of session %s", session_id)


async def _recover(session_id: str, error: str) -> None:
    """A run ended without being stored: keep what it had done, mark the session interrupted."""
    wip = await _wip(session_id)
    if wip:
        try:
            store = conversation_store.store
            conversation = await store.load(session_id) or Conversation(conversation_id=session_id)
            conversation.messages.extend(ModelMessagesTypeAdapter.validate_python(wip))
            await store.save(conversation)
        except Exception:
            log.exception("could not keep the progress of session %s", session_id)
    await _settle(session_id, State.INTERRUPTED, error=error)


async def sweep() -> None:
    """Once per process: sessions a previous process left `running` did not finish."""
    global _swept
    if _swept:
        return
    _swept = True
    for session_id in await _stale_ids():
        if session_id not in _runs:
            await _recover(session_id, RESTARTED)
            await live.publish(session_id, {"type": "run", "state": State.INTERRUPTED})


def stop(session_id: str) -> bool:
    """Stop the run in progress, keeping what it did. False when there is none."""
    run = _runs.get(session_id)
    if run is None:
        return False
    run.token.cancel()
    return True


async def end(session_id: str) -> None:
    """
    The session's tab was closed: stop the run, keeping what it did, and drop the messages that
    wait for it (they would start the next one). Returns when the run is over.
    """
    if await _take_queued(session_id):
        await live.publish(session_id, {"type": "queued", "items": []})
    run = _runs.get(session_id)
    if run is None:
        return
    run.token.cancel()
    if run.task is not None:
        await asyncio.wait({run.task}, timeout=END_TIMEOUT)


def steer(session_id: str, text: str) -> bool:
    """Hand a message to the run in progress (blocking). False when no run is going."""
    if session_id not in _runs:
        return False
    with transaction.atomic():
        session = AgentSession.objects.select_for_update().get(pk=session_id)
        session.queued = [*session.queued, text]
        session.save(update_fields=["queued"])
    async_to_sync(live.publish)(session_id, {"type": "queued", "items": session.queued})
    return True
