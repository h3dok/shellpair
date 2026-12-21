"""
The agent's plan for a long task, kept on the session (`AgentSession.plan`), with checkpoints.

The plan lives in the database, not in the conversation: it is rebuilt into the prompt on every
run, shown to the operator next to the chat, and survives a page reload. A step may be marked as a
checkpoint: the SERVER then refuses to start it (or any later step) until the operator approved
it through `plan_checkpoint`, so the pause does not depend on the model remembering to stop.
"""

import re
from typing import Literal

from asgiref.sync import sync_to_async
from django.db import transaction
from pydantic import BaseModel, Field
from pydantic_ai import ApprovalRequired, ModelRetry, RunContext

from . import memory
from .models import AgentSession
from .tooling import AgentDeps, NeedsApproval, ToolRefused, snapshot

MAX_STEPS = 30
TEXT_MAX = 200
SUMMARY_MAX = 1500
PROMPT_MAX = 2000  # characters of the plan block in the prompt
STATUSES = ("pending", "in_progress", "done", "skipped")
STARTED = ("in_progress", "done")
ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,20}")


class PlanStep(BaseModel):
    """One step as the model sends it. Fields left out keep their current value."""

    id: str = Field(description="Short id, unique in the plan, e.g. '1' or 'backup'.")
    text: str | None = Field(
        default=None, description=f"What the step is (max {TEXT_MAX} chars); needed for a new step."
    )
    status: Literal["pending", "in_progress", "done", "skipped"] | None = None
    checkpoint: bool | None = Field(
        default=None, description="True: the operator must approve before this step starts."
    )


def _view(plan: list[dict]) -> list[dict]:
    return [dict(step) for step in plan]


def closed(plan: list[dict]) -> bool:
    """Every step is done or skipped: the task the plan was for is over."""
    return bool(plan) and all(s["status"] in ("done", "skipped") for s in plan)


def merge(plan: list[dict], items: list[PlanStep]) -> list[dict]:
    """The plan after applying `items` (by id; unknown ids are appended). Raises ToolRefused."""
    if not items:
        raise ToolRefused("items is empty: send the steps to add or change.")
    # A plan belongs to a task, not to the session: the next task starts a new one.
    steps = [] if closed(plan) else _view(plan)
    by_id = {s["id"]: s for s in steps}
    for item in items:
        if not ID_RE.fullmatch(item.id):
            raise ToolRefused(f"Bad step id {item.id!r}: use 1-20 letters, digits, '-', '_' or '.'.")
        text = item.text.strip() if item.text is not None else None
        if text is not None and not 0 < len(text) <= TEXT_MAX:
            raise ToolRefused(f"Step {item.id}: text must be 1-{TEXT_MAX} characters.")
        step = by_id.get(item.id)
        if step is None:
            if not text:
                raise ToolRefused(f"Step {item.id} is new: give its text.")
            step = {
                "id": item.id, "text": text, "status": "pending",
                "checkpoint": False, "checkpoint_approved": False,
            }
            steps.append(step)
            by_id[item.id] = step
        elif text is not None and text != step["text"]:
            step["text"] = text
            step["checkpoint_approved"] = False  # an approval covers the step as it was shown
        if item.checkpoint:
            step["checkpoint"] = True
        elif item.checkpoint is False and step["checkpoint"]:
            raise ToolRefused(f"Step {item.id} is a checkpoint; a checkpoint cannot be removed.")
        if item.status is not None:
            step["status"] = item.status
    if len(steps) > MAX_STEPS:
        raise ToolRefused(f"A plan has at most {MAX_STEPS} steps; mark finished ones and condense.")
    _validate(steps)
    return steps


def _validate(steps: list[dict]) -> None:
    if sum(s["status"] == "in_progress" for s in steps) > 1:
        raise ToolRefused("Only one step can be in_progress at a time.")
    for i, step in enumerate(steps):
        if step["status"] not in STARTED:
            continue
        for earlier in steps[: i + 1]:
            if (
                earlier["checkpoint"]
                and not earlier["checkpoint_approved"]
                and earlier["status"] != "skipped"
            ):
                raise ToolRefused(
                    f"Step {earlier['id']} ({earlier['text']}) is a checkpoint the operator has "
                    f"not approved, so step {step['id']} cannot start. Call "
                    f"plan_checkpoint(step_id={earlier['id']!r}, summary=...) and wait for the answer."
                )


# --- Storage --------------------------------------------------------------------------------


@sync_to_async
def _locked(session_id: str, change) -> list[dict]:
    """Apply `change(plan) -> plan` to the session's plan under a row lock and save it."""
    with transaction.atomic():
        session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
        if session is None:
            raise ToolRefused("There is no session to keep a plan in.")
        plan = change(list(session.plan or []))
        session.plan = plan
        session.save(update_fields=["plan"])
        return _view(plan)


@sync_to_async
def load_plan(session_id: str | None) -> list[dict]:
    if not session_id:
        return []
    row = AgentSession.objects.filter(pk=session_id).values_list("plan", flat=True).first()
    return list(row or [])


def render(plan: list[dict]) -> str:
    """The plan as the prompt shows it (at most PROMPT_MAX characters); a closed one is not shown."""
    if not plan or closed(plan):
        return ""
    marks = {"pending": " ", "in_progress": ">", "done": "x", "skipped": "-"}
    lines = []
    for step in plan:
        flag = ""
        if step["checkpoint"]:
            flag = " [checkpoint: approved]" if step["checkpoint_approved"] else " [checkpoint: needs approval]"
        lines.append(f"[{marks[step['status']]}] {step['id']}. {step['text']}{flag}")
    title = "Current plan (stored on the session; [x] done, [>] in progress, [-] skipped):\n"
    body = "\n".join(lines)
    if len(title) + len(body) > PROMPT_MAX:
        # Too long for the prompt: the finished steps are the ones the model needs least.
        open_lines = [
            line for line, s in zip(lines, plan, strict=True) if s["status"] in ("pending", "in_progress")
        ]
        hidden = len(plan) - len(open_lines)
        body = (f"({hidden} finished or skipped steps not shown)\n" if hidden else "") + "\n".join(open_lines)
        body = body[: PROMPT_MAX - len(title)]
    return title + body


# --- Tools ----------------------------------------------------------------------------------


async def update_plan(deps: AgentDeps, items: list[PlanStep]) -> dict:
    if not deps.session_id:
        raise ToolRefused("There is no session to keep a plan in.")
    plan = await _locked(deps.session_id, lambda p: merge(p, items))
    return {"plan": plan}


async def plan_checkpoint(
    deps: AgentDeps, step_id: str, summary: str, approved: bool = False
) -> dict:
    """Ask the operator to approve a step. Marks it as a checkpoint; approval is recorded."""
    if not deps.session_id:
        raise ToolRefused("There is no session to keep a plan in.")
    summary = summary.strip()
    if not summary or len(summary) > SUMMARY_MAX:
        raise ToolRefused(f"summary must be 1-{SUMMARY_MAX} characters.")
    plan = await load_plan(deps.session_id)
    if not any(s["id"] == step_id for s in plan):
        raise ToolRefused(f"There is no step {step_id!r} in the plan; add it with update_plan first.")
    if not approved:
        raise NeedsApproval

    def approve(current: list[dict]) -> list[dict]:
        for step in current:
            if step["id"] == step_id:
                step["checkpoint"] = step["checkpoint_approved"] = True
                return current
        raise ToolRefused(f"There is no step {step_id!r} in the plan.")

    return {"plan": await _locked(deps.session_id, approve), "approved": step_id}


def register(agent) -> None:
    """Add the plan tools and the plan block of the prompt (the last part of the instructions)."""

    @agent.instructions
    async def _plan_instructions(ctx: RunContext[AgentDeps]) -> str:
        async def produce() -> str:
            block = render(await load_plan(ctx.deps.session_id))
            return memory.rule("plan") + ("\n\n" + block if block else "")

        # Read once per run: the plan changes through update_plan, whose result is in the
        # conversation, and a changing system prompt would break the prompt cache (see snapshot).
        return await snapshot(ctx.deps, "plan", produce)

    @agent.tool(name="update_plan")
    async def _update_plan_tool(ctx: RunContext[AgentDeps], items: list[PlanStep]) -> dict:
        """
        Create or change the plan of the current task.
        Send only the steps that are new or changed; steps are matched by id and the others stay.
        Returns the whole plan. Once every step is done or skipped the plan is closed: the next
        call starts a new one.

        Args:
            items: Steps to add or change: id, text (new steps), status, checkpoint.
        """
        try:
            return await update_plan(ctx.deps, items)
        except ToolRefused as e:
            raise ModelRetry(str(e)) from e

    @agent.tool(name="plan_checkpoint")
    async def _plan_checkpoint_tool(ctx: RunContext[AgentDeps], step_id: str, summary: str) -> dict:
        """
        Ask the operator to approve a checkpoint step of the plan before you start it.

        Args:
            step_id: Id of the plan step to approve.
            summary: One or two sentences: what this step will do and how to undo it. The
                operator sees the plan, so not what was done before.
        """
        try:
            return await plan_checkpoint(
                ctx.deps, step_id, summary, approved=ctx.tool_call_approved
            )
        except ToolRefused as e:
            raise ModelRetry(str(e)) from e
        except NeedsApproval:
            raise ApprovalRequired() from None
