"""The plan: storage, limits, server-enforced checkpoints, the prompt block, the API."""

import asyncio

import pytest
from asgiref.sync import sync_to_async
from django.test import AsyncClient
from rest_framework.test import APIClient

from apps.agent import memory
from apps.agent import plan as planmod
from apps.agent.agent import agent
from apps.agent.models import AgentSession
from apps.agent.plan import PlanStep
from apps.agent.tooling import AgentDeps, NeedsApproval, ToolRefused

from .conftest import make_user
from .test_agent import make_session, post_chat, submit

pytestmark = pytest.mark.django_db(transaction=True)


def S(id, text=None, status=None, checkpoint=None):
    return PlanStep(id=id, text=text, status=status, checkpoint=checkpoint)


@pytest.fixture
async def ctx():
    user = await make_user("planner")
    session = await make_session(user, session_id="p1")
    return AgentDeps(session_id=session.id), session, user


async def stored(session_id="p1"):
    return await sync_to_async(lambda: AgentSession.objects.get(pk=session_id).plan)()


async def test_a_plan_is_created_merged_by_id_and_persisted(ctx):
    deps, *_ = ctx
    r = await planmod.update_plan(deps, [S("1", "Back up mail"), S("2", "Install iRedMail")])
    assert [(s["id"], s["status"]) for s in r["plan"]] == [("1", "pending"), ("2", "pending")]
    await planmod.update_plan(deps, [S("1", status="done"), S("2", status="in_progress")])
    await planmod.update_plan(deps, [S("3", "Migrate mailboxes")])
    plan = await stored()
    assert [(s["id"], s["status"], s["text"]) for s in plan] == [
        ("1", "done", "Back up mail"),
        ("2", "in_progress", "Install iRedMail"),
        ("3", "pending", "Migrate mailboxes"),
    ]


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([], "empty"),
        ([S("new")], "give its text"),
        ([S("a b", "x")], "Bad step id"),
        ([S("1", "x" * 201)], "1-200"),
        ([S("1", "  ")], "1-200"),
        ([S("1", "a", "in_progress"), S("2", "b", "in_progress")], "Only one step"),
    ],
)
async def test_bad_updates_are_refused_and_change_nothing(ctx, items, message):
    deps, *_ = ctx
    with pytest.raises(ToolRefused, match=message):
        await planmod.update_plan(deps, items)
    assert await stored() == []


async def test_the_step_limit(ctx):
    deps, *_ = ctx
    await planmod.update_plan(deps, [S(str(i), f"step {i}") for i in range(30)])
    with pytest.raises(ToolRefused, match="at most 30"):
        await planmod.update_plan(deps, [S("31", "one too many")])
    assert len(await stored()) == 30


async def test_a_checkpoint_blocks_its_step_and_every_later_one_until_approved(ctx):
    deps, *_ = ctx
    await planmod.update_plan(
        deps, [S("1", "Copy data", "done"), S("2", "Switch MX", checkpoint=True), S("3", "Clean up")]
    )
    for step in ("2", "3"):
        with pytest.raises(ToolRefused, match="not approved"):
            await planmod.update_plan(deps, [S(step, status="in_progress")])
    with pytest.raises(ToolRefused, match="not approved"):
        await planmod.update_plan(deps, [S("3", status="done")])

    with pytest.raises(NeedsApproval):  # always asks
        await planmod.plan_checkpoint(deps, "2", "Data copied; next the MX switch; undo: old MX.")
    assert not (await stored())[1]["checkpoint_approved"]

    await planmod.plan_checkpoint(deps, "2", "Data copied; next MX switch.", approved=True)
    await planmod.update_plan(deps, [S("2", status="in_progress")])
    await planmod.update_plan(deps, [S("2", status="done"), S("3", status="in_progress")])
    assert [s["status"] for s in await stored()] == ["done", "done", "in_progress"]


async def test_the_model_cannot_approve_remove_or_sneak_past_a_checkpoint(ctx):
    deps, *_ = ctx
    await planmod.update_plan(deps, [S("1", "Cutover", checkpoint=True)])
    with pytest.raises(ToolRefused, match="cannot be removed"):
        await planmod.update_plan(deps, [S("1", checkpoint=False)])
    assert "checkpoint_approved" not in PlanStep.model_fields  # not something the model can send
    with pytest.raises(ToolRefused, match="not approved"):
        await planmod.update_plan(deps, [S("1", status="done")])
    # A step the model skips does not block the rest, but that is visible in the plan.
    await planmod.update_plan(deps, [S("2", "After")])
    await planmod.update_plan(deps, [S("1", status="skipped"), S("2", status="in_progress")])


async def test_changing_an_approved_checkpoint_resets_the_approval(ctx):
    deps, *_ = ctx
    await planmod.update_plan(deps, [S("1", "Switch MX to the new server", checkpoint=True)])
    await planmod.plan_checkpoint(deps, "1", "ok", approved=True)
    assert (await stored())[0]["checkpoint_approved"]
    await planmod.update_plan(deps, [S("1", "Switch MX AND delete the old server")])
    assert not (await stored())[0]["checkpoint_approved"]
    with pytest.raises(ToolRefused, match="not approved"):
        await planmod.update_plan(deps, [S("1", status="in_progress")])


async def test_checkpoint_of_an_unknown_step_or_empty_summary_is_refused(ctx):
    deps, *_ = ctx
    await planmod.update_plan(deps, [S("1", "x")])
    with pytest.raises(ToolRefused, match="no step 'zz'"):
        await planmod.plan_checkpoint(deps, "zz", "s")
    with pytest.raises(ToolRefused, match="summary"):
        await planmod.plan_checkpoint(deps, "1", "  ")


async def test_the_plan_needs_a_session(ctx):
    with pytest.raises(ToolRefused, match="no session"):
        await planmod.update_plan(AgentDeps(session_id="missing"), [S("1", "x")])
    with pytest.raises(ToolRefused, match="no session"):
        await planmod.update_plan(AgentDeps(), [S("1", "x")])


async def test_parallel_updates_do_not_lose_steps(ctx):
    deps, *_ = ctx
    await asyncio.gather(*(planmod.update_plan(deps, [S(f"s{i}", f"step {i}")]) for i in range(6)))
    assert sorted(s["id"] for s in await stored()) == [f"s{i}" for i in range(6)]


async def test_a_finished_plan_is_closed_and_the_next_task_starts_a_new_one(ctx):
    deps, *_ = ctx
    await planmod.update_plan(deps, [S("1", "Back up", "done"), S("2", "Old extra", "skipped")])
    assert planmod.closed(await stored()) and planmod.render(await stored()) == ""
    # Same id as a finished step: it is a step of the new plan, not a change to the old one.
    await planmod.update_plan(deps, [S("1", "Upgrade"), S("3", "Verify")])
    plan = await stored()
    assert [(s["id"], s["text"], s["status"]) for s in plan] == [
        ("1", "Upgrade", "pending"), ("3", "Verify", "pending"),
    ]
    assert not planmod.closed(plan) and not planmod.closed([])


# --- Prompt ---------------------------------------------------------------------------------


async def test_the_plan_is_in_the_instructions_and_comes_last(ctx):
    deps, _, user = ctx
    await planmod.update_plan(
        deps, [S("1", "Back up", "done"), S("2", "Switch MX", "pending", True)]
    )
    block = planmod.render(await stored())
    assert "[x] 1. Back up" in block and "[checkpoint: needs approval]" in block
    # The rule and the block reach the real agent prompt, after everything else (the host line).
    seen = {}

    async def capture(messages, info):
        seen["instructions"] = info.instructions
        yield "ok"

    from pydantic_ai.models.function import FunctionModel

    client = AsyncClient()
    await client.aforce_login(user)
    with agent.override(model=FunctionModel(stream_function=capture)):
        await post_chat(client, submit("p1", "hi"))
    prompt = seen["instructions"]
    assert memory.rule("plan") in prompt and prompt.rstrip().endswith(block.rstrip())
    assert prompt.index("No host is attached") < prompt.index("Current plan")


async def test_a_long_plan_is_trimmed_to_the_budget_keeping_open_steps(ctx):
    deps, *_ = ctx
    await planmod.update_plan(
        deps, [*(S(str(i), "x" * 150, "done") for i in range(20)), S("t", "the open one")]
    )
    block = planmod.render(await stored())
    assert len(block) <= planmod.PROMPT_MAX and "the open one" in block
    assert "20 finished or skipped steps not shown" in block
    assert planmod.render([]) == ""


# --- Through the agent and the API ----------------------------------------------------------


def _calls(tool, args):
    import json

    from pydantic_ai.messages import RetryPromptPart, ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    async def stream(messages, info):
        parts = [p for m in messages for p in getattr(m, "parts", [])]
        if any(isinstance(p, ToolReturnPart | RetryPromptPart) for p in parts):
            yield "ok"
            return
        yield {0: DeltaToolCall(name=tool, json_args=json.dumps(args), tool_call_id="c1")}

    return FunctionModel(stream_function=stream)


async def test_the_agent_saves_a_plan_and_a_checkpoint_waits_for_the_operator(ctx):
    _, _, user = ctx
    client = AsyncClient()
    await client.aforce_login(user)
    items = [{"id": "1", "text": "Copy mail"}, {"id": "2", "text": "Switch MX", "checkpoint": True}]
    with agent.override(model=_calls("update_plan", {"items": items})):
        stream = await post_chat(client, submit("p1", "plan it"))
    assert "Switch MX" in stream
    assert [s["id"] for s in await stored()] == ["1", "2"]

    with agent.override(
        model=_calls("plan_checkpoint", {"step_id": "2", "summary": "Data is copied."})
    ):
        stream = await post_chat(client, submit("p1", "go on"))
    assert "tool-approval-request" in stream
    assert not (await stored())[1]["checkpoint_approved"]


async def test_a_refused_update_comes_back_as_a_retry_not_a_crash(ctx):
    _, _, user = ctx
    client = AsyncClient()
    await client.aforce_login(user)
    with agent.override(model=_calls("update_plan", {"items": [{"id": "9"}]})):
        stream = await post_chat(client, submit("p1", "plan"))
    assert "give its text" in stream and "ok" in stream
    assert await stored() == []


async def test_the_plan_is_in_the_session_detail_and_read_only(ctx):
    deps, session, user = ctx
    await planmod.update_plan(deps, [S("1", "Back up")])
    api = APIClient()
    api.force_authenticate(user)
    detail = await sync_to_async(api.get)(f"/api/agent/sessions/{session.id}/")
    assert detail.status_code == 200 and detail.json()["plan"][0]["text"] == "Back up"
    patched = await sync_to_async(api.patch)(
        f"/api/agent/sessions/{session.id}/", {"plan": []}, format="json"
    )
    assert patched.status_code == 200
    assert len(await stored()) == 1  # the API cannot rewrite the plan
    listed = await sync_to_async(api.get)("/api/agent/sessions/")
    assert "plan" not in listed.json()[0] if isinstance(listed.json(), list) else True


async def test_search_text_indexes_paths_and_queries_but_not_contents(ctx):
    from apps.agent.models import messages_text

    text = messages_text(
        [
            {
                "role": "assistant",
                "parts": [
                    {"type": "tool-read_file", "input": {"path": "/etc/nginx/nginx.conf"}},
                    {"type": "tool-web_search", "input": {"query": "iredmail 1.7 upgrade"}},
                    {"type": "tool-write_file", "input": {"path": "/a", "content": "SECRET"}},
                ],
            }
        ]
    )
    assert "/etc/nginx/nginx.conf" in text and "iredmail 1.7 upgrade" in text
    assert "SECRET" not in text
