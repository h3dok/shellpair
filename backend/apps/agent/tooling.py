"""
What the agent can do on hosts: host scoping, the approval policy and the audit trail. `agent.py`
wraps these functions as Pydantic AI tools. The agent never sees credentials: commands run through
the SessionHub.
"""

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Annotated

from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone
from pydantic import BaseModel, Field, StringConstraints

from apps.inventory import probe
from apps.inventory.models import Group, Host, Node
from apps.terminals.hub import hub
from apps.terminals.shell import TerminalError

from . import live, memory, panes, sandbox, textedit
from .models import AgentSession, ToolCallAudit

# Upper bound for a host's notes: they are part of every prompt that includes the host.
NOTES_MAX_CHARS = 8000
# A group's description is part of every prompt of every session that uses one of its hosts.
GROUP_DESCRIPTION_MAX_CHARS = 2000


@dataclass
class AgentDeps:
    session_id: str | None = None
    # The only hosts this session may touch.
    host_ids: list[int] = field(default_factory=list)
    # Parts of the prompt read once per run, see `snapshot`.
    snapshots: dict[str, str] = field(default_factory=dict)


async def snapshot(deps: AgentDeps, key: str, produce) -> str:
    """
    A part of the system prompt that the agent itself changes during a run (host notes, the plan)
    is read once, when the run starts. Anthropic's prompt cache matches the prompt prefix exactly,
    so a system prompt that differs between the requests of one run would throw the cached
    conversation away after every `update_host_notes` / `update_plan`. What changed meanwhile is
    in the conversation (the tool calls and their results); the next run reads it afresh.
    """
    if key not in deps.snapshots:
        deps.snapshots[key] = await produce()
    return deps.snapshots[key]


class ToolRefused(Exception):
    """The call cannot be done; the message is for the model, which may adjust and retry."""


class NeedsApproval(Exception):
    """The call must be approved by the operator before it does anything."""


# --- Tools ----------------------------------------------------------------------------------


async def list_hosts(deps: AgentDeps) -> list[dict]:
    """
    The hosts of the session's groups (id, name, group, location); `attached` says which of them
    the agent may use, `online` whether its SSH port answers now and `last_seen` when it last did
    (`inventory/probe.py`). No address, login or notes: those of the attached hosts are in the
    prompt, the others come with `request_host`.
    """
    hosts = await load_group_hosts(deps)
    seen = probe.report(hosts, await probe.online(hosts))
    return [
        {
            "id": h.id,
            "name": h.name,
            "group": h.group.name,
            "path": host_path(h),
            "attached": h.id in deps.host_ids,
            **seen[h.id],
        }
        for h in hosts
    ]


async def request_host(
    deps: AgentDeps, host_id: int, reason: str, approved: bool = False
) -> dict:
    """
    Attach one more host to the session. Which hosts the agent may touch
    is the operator's decision, so they approve every request.
    """
    if host_id in deps.host_ids:
        raise ToolRefused(f"Host {host_id} is already attached to this session.")
    host = next((h for h in await load_group_hosts(deps) if h.id == host_id), None)
    if host is None:
        raise ToolRefused(
            f"There is no host {host_id} in the groups of this session; call list_hosts. "
            "A host of another group is added by the operator."
        )
    if not approved:
        raise NeedsApproval
    if deps.session_id:
        await attach_host(deps.session_id, host_id)
        await live.publish(deps.session_id, {"type": "hosts"})
    deps.host_ids.append(host_id)
    await audit(deps, "request_host", {"reason": reason[:200]}, host_id=host_id)
    return {"attached": describe(host)}


class Option(BaseModel):
    label: str = Field(description="What the operator sees and picks: 1-5 words.")
    description: str = Field(
        default="",
        description="What this option means or what happens if it is chosen: the trade-offs.",
    )


class Question(BaseModel):
    question: str = Field(
        description=(
            "The complete question: clear, specific, ending with a question mark. "
            "With `multiple`, phrase it accordingly (\"Which features do you want to enable?\")."
        )
    )
    options: list[Option] = Field(
        description=(
            "The choices, 2-4. Each a distinct, mutually exclusive choice (unless `multiple`). "
            "No \"other\" option: the operator can always write their own answer."
        )
    )
    multiple: bool = Field(
        default=False,
        description=(
            "True lets the operator select several options instead of one. "
            "Use when the choices are not mutually exclusive."
        ),
    )


REPLY_MAX = 80  # characters of one suggested reply
MAX_REPLIES = 3
Reply = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=REPLY_MAX)]


class ReplySuggestions(BaseModel):
    """
    The agent's last word of an answer: replies the operator may send with one click. An output
    tool of the agent (`agent.py`), so calling it ends the run at once, with no further request to
    the model; the chat shows them above the composer (`SessionChat`), and a click sends the text
    as the operator's next message.
    """

    replies: list[Reply] = Field(
        min_length=1,
        max_length=MAX_REPLIES,
        description=(
            f"Usually 2 replies, at most {MAX_REPLIES}, each under {REPLY_MAX} characters, written as the operator "
            "would write them, in their language: a request you can carry out at once, or an "
            "answer to what you just said. Distinct, the most likely one first."
        ),
    )


async def ask_user(deps: AgentDeps, questions: list[Question], answer: str | None = None) -> dict:
    """
    Questions to the operator, each with answers to pick from. They ride on the approval
    machinery: the run ends with the card shown, and what the operator sent comes back as
    `answer`, a JSON list with one answer per question (a list of them where several were picked).
    """
    if not questions:
        raise ToolRefused("Give at least one question.")
    for q in questions:
        if not q.question.strip() or len([o for o in q.options if o.label.strip()]) < 2:
            raise ToolRefused("Every question needs a text and at least two options.")
    if answer is None:
        raise NeedsApproval
    try:
        given = json.loads(answer)
    except ValueError:
        given = None
    if not isinstance(given, list):
        given = [answer]
    answers = []
    for i, q in enumerate(questions):
        a = given[i] if i < len(given) else ""
        a = [str(x) for x in a] if isinstance(a, list) else str(a)
        answers.append({"question": q.question, "answer": a})
    await audit(deps, "ask_user", {"answers": [str(a["answer"])[:200] for a in answers]})
    return {"answers": answers}


@sync_to_async
def attach_host(session_id: str, host_id: int) -> None:
    session = AgentSession.objects.filter(pk=session_id).first()
    if session is not None:
        session.hosts.add(host_id)


async def run_command(
    deps: AgentDeps,
    host_id: int,
    command: str,
    timeout_seconds: int = 300,
    sudo: bool = False,
    terminal: int = 0,
    wait: bool = True,
) -> dict:
    """
    Run a command over SSH on an attached host.
    `terminal`: which terminal of the tab on that host (0 = the agent's own). `wait=False`: type
    it and return at once.
    """
    require_attached(deps, host_id)
    if await load_host(host_id) is None:
        raise ToolRefused(f"Host {host_id} does not exist; call list_hosts.")

    started = time.monotonic()
    try:
        # Its terminal is a tile of the tab (the operator sees it type), and never one of the
        # terminals they keep to themselves.
        key = await agent_terminal_key(deps, host_id, terminal)
        result = await hub.agent_run(
            deps.session_id,
            host_id,
            command,
            key=key,
            timeout=max(1, min(timeout_seconds, 3600)),
            sudo=sudo,
            wait=wait,
        )
    except TerminalError as e:
        raise ToolRefused(str(e)) from e
    number = int((key or "").partition(":")[2] or 1)
    await write_audit(
        session_id=deps.session_id,
        host_id=host_id,
        tool="run_command",
        args={"command": command, "sudo": sudo, "terminal": number, "wait": wait},
        exit_status=result.exit_status,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    if not wait:
        return {
            "started": True,
            "terminal": number,
            "note": (
                "The command is running in that terminal, which is busy until it ends. Check it "
                f"with read_terminal(host_id, terminal={number}); use another terminal meanwhile."
            ),
        }
    return {
        "exit_status": result.exit_status,
        "timed_out": result.timed_out,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "output_truncated": result.truncated,
        "terminal": number,
        # The folder the command ended in: the terminal is the operator's, its state persists.
        **({"cwd": result.cwd} if result.cwd else {}),
        **(
            {"note": "This terminal reports no exit status: judge the result by the output."}
            if result.exit_status is None and not result.timed_out
            else {}
        ),
    }


async def agent_terminal_key(deps: AgentDeps, host_id: int, terminal: int) -> str | None:
    """
    The terminal a command of the agent goes into: its own on the host (0: the first that the
    operator has not hidden, opened when there is none), or the one with that number, which must
    be open in the tab and not hidden from the agent.
    """
    if not deps.session_id:
        return None
    if terminal <= 0:
        return await panes.agent_terminal(deps.session_id, host_id)
    key = str(host_id) if terminal == 1 else f"{host_id}:{terminal}"
    if key not in await panes.visible(deps.session_id):
        raise ToolRefused(
            f"Terminal {terminal} on this host is not open in the tab. Open one with "
            'open_in_tab(kind="terminal", host_id=...): it answers with its number.'
        )
    return key


async def open_in_tab(
    deps: AgentDeps, kind: str, path: str = "", host_id: int | None = None
) -> dict:
    """
    Show something to the operator as a pane of the tab: a note, a file on a host of the session,
    or a terminal on one. Nothing is changed and nobody has to be watching: the pane is there when
    the tab is looked at.
    """
    if not deps.session_id:
        raise ToolRefused("This run has no tab to open anything in.")
    try:
        if kind == "note":
            target = await asyncio.to_thread(sandbox.resolve, path)
            if not target.is_file():
                raise ToolRefused(f"{path} is not a file in the notes.")
            pane = panes.note(sandbox.display(target))
        elif kind in ("file", "terminal"):
            if host_id is None:
                raise ToolRefused(f"host_id is required to open a {kind}.")
            require_attached(deps, host_id)
            if kind == "file" and not path.startswith("/"):
                raise ToolRefused("path must be an absolute path on the host.")
            pane = panes.file(host_id, path) if kind == "file" else None
        else:
            raise ToolRefused('kind must be "note", "file" or "terminal".')
        if pane is None:  # a terminal: the host's first one, or one more if that is open already
            opened = await panes.add(deps.session_id, terminal_host=host_id)
        else:
            opened = await panes.add(deps.session_id, pane)
    except (panes.PaneError, sandbox.SandboxError) as e:
        raise ToolRefused(str(e)) from e
    await audit(deps, "open_in_tab", {"pane": opened}, host_id=host_id)
    if kind == "terminal":  # its number, for run_command and read_terminal
        return {"opened": opened, "terminal": int(opened.partition(":")[2] or 1)}
    return {"opened": opened}


async def read_terminal(
    deps: AgentDeps, host_id: int, max_lines: int = 100, terminal: int = 0
) -> str:
    """
    Recent output of a terminal of this tab on a host: the one the agent's commands are typed into
    (`terminal` 0) or another by its number, as "Open in the operator's tab" lists them. A
    terminal the operator hid from the agent is, for the agent, not there.
    """
    require_attached(deps, host_id)
    shown = await panes.visible(deps.session_id) if deps.session_id else []
    key = (
        panes.agent_key(shown, host_id)
        if terminal <= 0
        else (str(host_id) if terminal == 1 else f"{host_id}:{terminal}")
    )
    found = hub.find(deps.session_id, key) if key in shown else None
    if found is None:
        which = "Your terminal" if terminal <= 0 else f"Terminal {terminal}"
        return f"{which} on this host is not open in the tab."
    text = strip_ansi(bytes(found.scrollback).decode(errors="replace"))
    return "\n".join(text.splitlines()[-max(1, min(max_lines, 1000)) :])


WAIT_MAX_SECONDS = 300


async def wait(deps: AgentDeps, seconds: float, reason: str = "") -> dict:
    """Pause the run on the backend (no host involved)."""
    seconds = max(1.0, min(float(seconds), WAIT_MAX_SECONDS))
    started = time.monotonic()
    await asyncio.sleep(seconds)
    await audit(
        deps,
        "wait",
        {"seconds": seconds, "reason": reason[:200]},
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return {"waited_seconds": seconds}


async def update_host_notes(
    deps: AgentDeps, host_id: int, text: str, mode: str = "append"
) -> dict:
    """Record what the host is and what was installed/configured. See the tool docstrings."""
    require_attached(deps, host_id)
    if mode not in ("append", "replace"):
        raise ToolRefused("mode must be 'append' or 'replace'.")
    text = text.strip()
    if not text:
        raise ToolRefused("text is empty.")
    notes = await save_notes(host_id, text, mode)
    if notes is None:
        raise ToolRefused(f"Host {host_id} does not exist; call list_hosts.")
    await write_audit(
        session_id=deps.session_id,
        host_id=host_id,
        tool="update_host_notes",
        args={"mode": mode, "text": text},
        exit_status=0,
        duration_ms=0,
    )
    return {"host_id": host_id, "notes": notes}


@sync_to_async
def save_notes(host_id: int, text: str, mode: str) -> str | None:
    with transaction.atomic():
        host = Host.objects.select_for_update().filter(pk=host_id).first()
        if host is None:
            return None
        if mode == "append":
            stamp = timezone.localdate().isoformat()
            entry = f"[{stamp}] {text}"
            notes = f"{host.notes.rstrip()}\n{entry}".strip()
        else:
            notes = text
        if len(notes) > NOTES_MAX_CHARS:
            raise ToolRefused(
                f"The notes would be {len(notes)} characters (limit {NOTES_MAX_CHARS}). "
                "Condense them with mode='replace': keep the facts, drop the history that no "
                "longer matters."
            )
        host.notes = notes
        host.save(update_fields=["notes"])
        return notes


async def update_group_description(deps: AgentDeps, group_id: int, text: str) -> dict:
    """Rewrite the description of a group of the session's hosts; an empty text clears it."""
    text = text.strip()
    if len(text) > GROUP_DESCRIPTION_MAX_CHARS:
        raise ToolRefused(
            f"The description would be {len(text)} characters (limit "
            f"{GROUP_DESCRIPTION_MAX_CHARS}). Keep it short: put the details into a note and "
            "leave its path here."
        )
    if not await save_group_description(deps.host_ids, group_id, text):
        raise ToolRefused(f"Group {group_id} is not a group of this session's hosts.")
    await audit(deps, "update_group_description", {"group_id": group_id, "text": text})
    return {"group_id": group_id, "description": text}


@sync_to_async
def save_group_description(host_ids: list[int], group_id: int, text: str) -> bool:
    groups = Group.objects.filter(pk=group_id, hosts__in=host_ids)
    return bool(groups.update(description=text))


# --- Memory ---------------------------------------------------------------------------------
# The agent's memory is one file (see `memory.py`); its text is in the prompt, so there is no read.


async def memory_patch(deps: AgentDeps, edits: list[dict]) -> dict:
    """
    Change the agent's memory (AGENTS.md): exact find-and-replace edits, all or nothing. No
    approval: the operator sees the change in the chat and can edit the file in Settings.
    """
    try:
        before = await asyncio.to_thread(memory.revision)
        text = await asyncio.to_thread(memory.read)
        if not text and len(edits) == 1 and edits[0].get("old") == "":
            new_text = str(edits[0].get("new", ""))  # an empty memory: nothing to match, so set it
        else:
            new_text = textedit.apply_edits(text, edits)
        # The revision guards against a change by the operator (Settings editor) while we edit.
        await asyncio.to_thread(memory.write, new_text, expected_revision=before)
    except textedit.EditError as e:
        raise ToolRefused(str(e)) from e
    except memory.MemoryError_ as e:
        raise ToolRefused(str(e)) from e
    size = len(new_text.encode("utf-8"))
    await write_audit(
        session_id=deps.session_id,
        tool="memory_patch",
        args={"edits": len(edits), "bytes": size},
        exit_status=0,
        duration_ms=0,
    )
    return {"edits": len(edits), "bytes": size}


# --- Instructions ---------------------------------------------------------------------------


def base_instructions() -> str:
    """The rules, then `AGENTS.md`: the standing notes of the operator and the agent."""
    rules = memory.rule("instructions")
    # Read on every run so edits in Settings apply without a restart.
    try:
        notes = memory.read().strip()
    except memory.MemoryError_:
        notes = ""
    if not notes:
        return rules
    return f'{rules}\n\n<standing-notes file="{memory.FILE}">\n{notes}\n</standing-notes>'


async def hosts_instructions(deps: AgentDeps) -> str:
    hosts = await load_hosts(deps.host_ids)
    groups = {h.group_id: h.group for h in hosts}
    if not hosts:
        return (
            "No host is attached to this session, so you cannot run commands yet. Ask the "
            "operator to add the host(s) you need."
        )
    return (
        "Hosts attached to this session (the only ones you may use):\n"
        + "\n".join(f"- {describe(h)}" for h in hosts)
        + "\n\nTheir groups:\n"
        + "\n".join(f"- {describe_group(g)}" for g in sorted(groups.values(), key=lambda g: g.name))
    )


async def tab_instructions(deps: AgentDeps) -> str:
    """What the operator has open in the tab besides this chat: what "this file" or "here" means."""
    if not deps.session_id:
        return ""
    # Not the panes the operator hid from the agent.
    open_panes = await panes.visible(deps.session_id)
    names = {h.id: h.name for h in await load_hosts(deps.host_ids)}
    lines: list[str] = []

    def document(item: str) -> str | None:
        host = names.get(panes.host_id_of(item) or 0)
        if panes.kind(item) == "note":
            return f"- note {item.removeprefix('note:')} (read it with `notes_read`)"
        if panes.kind(item) == "file" and host:
            return f"- file {item.split(':', 2)[2]} on {host} (read it with `read_file`)"
        return None

    for pane in open_panes:
        kind = panes.kind(pane)
        host = names.get(panes.host_id_of(pane) or 0)
        if kind in ("note", "file"):
            if line := document(pane):
                lines.append(line)
        elif kind == "terminal" and host:
            number = pane.partition(":")[2] or "1"
            mine = pane == panes.agent_key(open_panes, panes.host_id_of(pane))
            lines.append(
                f"- terminal {number} on {host}" + (" (your commands are typed here)" if mine else "")
            )
    blocks: list[str] = []
    if lines:
        blocks.append(
            "Open in the operator's tab right now, next to this chat (they are looking at these; "
            'when they say "this file", "the note" or "here", they mean these; read a file again '
            "before you rely on it, its text may have changed):\n" + "\n".join(lines)
        )
    # Given to the agent without being open: dropped on the chat.
    handed = [line for item in await panes.given(deps.session_id) if (line := document(item))]
    if handed:
        blocks.append(
            "The operator gave you these for this conversation (not open in the tab; read them "
            "when the task is about them):\n" + "\n".join(handed)
        )
    return "\n\n".join(blocks)


async def full_instructions(deps: AgentDeps) -> str:
    parts = [
        base_instructions(),
        memory.rule("host-notes"),
        memory.rule("groups"),
        memory.rule("operator-notes"),
        await hosts_instructions(deps),
        await tab_instructions(deps),
    ]
    return "\n\n".join(p for p in parts if p)


# --- Helpers --------------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def require_attached(deps: AgentDeps, host_id: int) -> None:
    if host_id not in deps.host_ids:
        raise ToolRefused(
            f"Host {host_id} is not attached to this session. Attached host ids: "
            f"{deps.host_ids or 'none'}. If the task needs it, ask with request_host."
        )


def host_path(h: Host) -> str:
    """Location in the group's tree, e.g. "Prod / Web / web-01" (set by `load_hosts`)."""
    return h.tree_path  # type: ignore[attr-defined]


def describe(h: Host) -> str:
    # The login is the user the platform logs in as: it tells whether a command needs sudo.
    login = f", login {h.credential.username}" if h.credential else ""
    where = f"group {h.group.name}, at {host_path(h)}"
    parts = [f"id={h.id} {h.name} ({h.hostname}:{h.port}{login}), {where}"]
    if not h.notes:
        parts.append("no notes yet")
    if h.production:
        parts.append("PRODUCTION")
    head = "; ".join(parts)
    if h.notes:
        indented = h.notes.strip().replace("\n", "\n    ")
        head += f"\n  Notes:\n    {indented}"
    return head


def describe_group(g: Group) -> str:
    head = f"id={g.id} {g.name}"
    if not g.description.strip():
        return f"{head}; no description yet"
    indented = g.description.strip().replace("\n", "\n    ")
    return f"{head}\n  Description:\n    {indented}"


def _with_paths(hosts: list[Host]) -> list[Host]:
    """Set `tree_path` on each host; the folders of their groups are read once."""
    nodes = {
        n["id"]: n
        for n in Node.objects.filter(group_id__in={h.group_id for h in hosts}).values(
            "id", "name", "parent_id"
        )
    }
    for h in hosts:
        names, node = [h.name], nodes.get(h.node_id)
        while node is not None:
            names.append(node["name"])
            node = nodes.get(node["parent_id"])
        h.tree_path = " / ".join(reversed(names))
    return hosts


@sync_to_async
def load_hosts(ids: list[int]) -> list[Host]:
    hosts = Host.objects.select_related("group", "credential").filter(pk__in=ids).order_by("name")
    return _with_paths(list(hosts))


@sync_to_async
def load_group_hosts(deps: AgentDeps) -> list[Host]:
    """
    The hosts of the groups of the session's hosts, by group and then in the order of the tree's
    paths. The agent sees no other group: the operator adds a host of it. Not the group the tab
    was opened in (`AgentSession.group`): that is whatever the sidebar showed, often not the one
    the operator works in.
    """
    groups = Group.objects.filter(hosts__pk__in=deps.host_ids)
    hosts = _with_paths(
        list(Host.objects.select_related("group", "credential").filter(group__in=groups))
    )
    return sorted(hosts, key=lambda h: (h.group.name, h.tree_path))


@sync_to_async
def load_host(host_id: int) -> Host | None:
    return Host.objects.filter(pk=host_id).first()


@sync_to_async
def write_audit(**kwargs) -> None:
    ToolCallAudit.objects.create(**kwargs)


async def audit(
    deps: AgentDeps,
    tool: str,
    args: dict,
    *,
    host_id: int | None = None,
    exit_status: int | None = 0,
    duration_ms: int = 0,
) -> None:
    """Audit-trail entry for one tool call of this session (the shared shape for new tools)."""
    await write_audit(
        session_id=deps.session_id,
        host_id=host_id,
        tool=tool,
        args=args,
        exit_status=exit_status,
        duration_ms=duration_ms,
    )
