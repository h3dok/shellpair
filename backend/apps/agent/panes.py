"""
What is open in a workspace tab. A tab is an agent session, and everything in it is a pane:

  "7", "7:2"            terminals on host 7 (the first is the one the agent types into)
  "note:runbooks/a.md"  a note
  "file:7:/etc/hosts"   a file on host 7
  "files:7", "files:7:2"  file browsers (SFTP) opened on host 7
  "agent"               the chat with the agent
  "snippets"            the operator's snippets: buttons that type a note into a terminal

The list (`AgentSession.panes`) is the backend's, so every device shows the same tab and the agent
can open a pane with nobody watching (`open_in_tab`); how the panes are arranged is
`AgentSession.layout`, the frontend's own JSON. A host that gets a terminal, a file or a file browser joins
the session's hosts: what is open in the tab is what the agent may use.

A pane can be hidden from the agent (`AgentSession.hidden_panes`, `hide`): the operator's own
terminal next to the agent's, a file the agent need not know about. The agent is not told about a
hidden pane, cannot read a hidden terminal and never types into one: its terminal on a host is the
first one that is not hidden (`agent_key`), and a new one is opened when all are.

A note or a file can also be given to the agent without opening it (`AgentSession.attached`,
`attach`): dropped on the chat, it is something the agent is told about and nothing more.

A note with a dot name (`notes.store.hidden`, e.g. a draft in `.drafts/`) can be a pane of the
operator's, but it is always hidden from the agent (`secret`): it is never shown again nor given.
"""

import re

from asgiref.sync import sync_to_async
from django.db import transaction

from apps.inventory.models import Host
from apps.notes import store as notes_store
from apps.terminals.hub import host_of, hub

from . import live
from .models import AgentSession

AGENT = "agent"
SNIPPETS = "snippets"
_TERMINAL = re.compile(r"[1-9]\d{0,9}(:[1-9]\d{0,3})?")
_FILE = re.compile(r"file:([1-9]\d{0,9}):(/.*)", re.DOTALL)
_BROWSER = re.compile(r"files:([1-9]\d{0,9})(:[1-9]\d{0,3})?")
MAX_PANES = 40
MAX_PATH = 1000


class PaneError(Exception):
    """The pane cannot be opened; the message is for whoever asked (the operator or the model)."""


def kind(pane: str) -> str:
    """"terminal", "note", "file", "files", "agent" or "snippets"; `PaneError` for anything else."""
    if not isinstance(pane, str) or not pane or len(pane) > MAX_PATH or "\n" in pane:
        raise PaneError("Not a pane.")
    if pane in (AGENT, SNIPPETS):
        return pane
    if _BROWSER.fullmatch(pane):
        return "files"
    if _TERMINAL.fullmatch(pane):
        return "terminal"
    if _FILE.fullmatch(pane):
        return "file"
    if pane.startswith("note:") and len(pane) > 5:
        return "note"
    raise PaneError("Not a pane.")


def secret(pane: str) -> bool:
    """A note the agent must never see (a dot name): its pane is hidden from it for good."""
    return pane.startswith("note:") and notes_store.hidden(pane[5:])


def host_id_of(pane: str) -> int | None:
    """The host a terminal, file or file browser pane is on."""
    what = kind(pane)
    if what == "terminal":
        return host_of(pane)
    if what == "files":
        return int(_BROWSER.fullmatch(pane).group(1))
    return int(_FILE.fullmatch(pane).group(1)) if what == "file" else None


def note(path: str) -> str:
    return f"note:{path}"


def file(host_id: int, path: str) -> str:
    return f"file:{host_id}:{path}"


def with_hosts(panes: list[str], host_ids: list[int]) -> list[int]:
    """`host_ids` plus the hosts the panes are on."""
    out = list(host_ids)
    for pane in panes:
        host_id = host_id_of(pane)
        if host_id is not None and host_id not in out:
            out.append(host_id)
    return out


@transaction.atomic
def _add(
    session_id: str, pane: str | None, terminal_host: int | None, browser_host: int | None
) -> tuple[str, list[str], bool]:
    session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None:
        raise PaneError("Session not found.")
    panes = list(session.panes)
    if pane is None:  # one more terminal or file browser on a host: the first free key
        base = str(terminal_host) if terminal_host is not None else f"files:{browser_host}"
        n = 1
        while (pane := base if n == 1 else f"{base}:{n}") in panes:
            n += 1
    host_id = host_id_of(pane)
    if host_id is not None:
        if not Host.objects.filter(pk=host_id).exists():
            raise PaneError(f"Host {host_id} does not exist.")
        session.hosts.add(host_id)
    if pane in panes:
        return pane, panes, False
    if len(panes) >= MAX_PANES:
        raise PaneError("Too many panes are open in this tab.")
    session.panes = [*panes, pane]
    if secret(pane) and pane not in session.hidden_panes:
        session.hidden_panes = [*session.hidden_panes, pane]
    session.save(update_fields=["panes", "hidden_panes", "updated_at"])
    return pane, session.panes, True


@transaction.atomic
def _remove(session_id: str, gone) -> bool:
    """Drop the panes `gone(pane)` says to; False when nothing changed."""
    session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None:
        return False
    kept = [p for p in session.panes if not gone(p)]
    if kept == session.panes:
        return False
    session.panes = kept
    session.hidden_panes = [p for p in session.hidden_panes if p in kept]
    session.save(update_fields=["panes", "hidden_panes", "updated_at"])
    return True


@transaction.atomic
def _attach(session_id: str, item: str, on: bool) -> bool:
    session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None:
        raise PaneError("Session not found.")
    if kind(item) not in ("note", "file"):
        raise PaneError("Only a note or a file of a host can be given to the agent this way.")
    if on and secret(item):
        raise PaneError("A note with a dot name is not given to the agent.")
    if (item in session.attached) == on:
        return False
    if on:
        host_id = host_id_of(item)
        if host_id is not None:
            if not Host.objects.filter(pk=host_id).exists():
                raise PaneError(f"Host {host_id} does not exist.")
            session.hosts.add(host_id)
        if len(session.attached) >= MAX_PANES:
            raise PaneError("Too many things are given to the agent in this tab.")
    session.attached = (
        [*session.attached, item] if on else [a for a in session.attached if a != item]
    )
    session.save(update_fields=["attached", "updated_at"])
    return True


@transaction.atomic
def _detach_host(session_id: str, host_id: int) -> bool:
    session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None:
        return False
    kept = [a for a in session.attached if host_id_of(a) != host_id]
    if kept == session.attached:
        return False
    session.attached = kept
    session.save(update_fields=["attached", "updated_at"])
    return True


@transaction.atomic
def _hide(session_id: str, pane: str, hidden: bool) -> bool:
    session = AgentSession.objects.select_for_update().filter(pk=session_id).first()
    if session is None or pane not in session.panes:
        raise PaneError("This pane is not open in the tab.")
    if kind(pane) in ("files", AGENT, SNIPPETS):
        raise PaneError("This pane cannot be hidden from the agent.")
    if not hidden and secret(pane):
        raise PaneError("A note with a dot name is not shown to the agent.")
    if (pane in session.hidden_panes) == hidden:
        return False
    session.hidden_panes = (
        [*session.hidden_panes, pane] if hidden else [p for p in session.hidden_panes if p != pane]
    )
    session.save(update_fields=["hidden_panes", "updated_at"])
    return True


async def _publish(session_id: str) -> None:
    await live.publish(session_id, {"type": "panes", **await state(session_id)})


async def add(
    session_id: str,
    pane: str | None = None,
    *,
    terminal_host: int | None = None,
    browser_host: int | None = None,
) -> str:
    """
    Open the pane `pane`, or one more terminal or file browser on a host; returns its id.
    Opening a pane that is open changes nothing.
    """
    pane, _, changed = await sync_to_async(_add)(session_id, pane, terminal_host, browser_host)
    if changed:
        await _publish(session_id)
    return pane


async def remove(session_id: str, pane: str) -> None:
    """Close a pane. A terminal's shell is closed with it."""
    changed = await sync_to_async(_remove)(session_id, lambda p: p == pane)
    if kind(pane) == "terminal":
        await hub.close(session_id, pane)
    if changed:
        await _publish(session_id)


async def hide(session_id: str, pane: str, hidden: bool) -> None:
    """Hide a pane from the agent, or show it again."""
    if await sync_to_async(_hide)(session_id, pane, hidden):
        await _publish(session_id)


async def attach(session_id: str, item: str, on: bool) -> None:
    """Give a note or a file to the agent without opening it in the tab, or take it back."""
    if await sync_to_async(_attach)(session_id, item, on):
        await _publish(session_id)


async def drop_host(session_id: str, host_id: int) -> None:
    """The host left the session: its terminals, files and file browsers leave the tab."""
    changed = await sync_to_async(_remove)(session_id, lambda p: host_id_of(p) == host_id)
    changed = await sync_to_async(_detach_host)(session_id, host_id) or changed
    await hub.close_of(session_id, host_id)
    if changed:
        await _publish(session_id)


@sync_to_async
def state(session_id: str) -> dict[str, list[str]]:
    """What is open in the tab (`panes`), which of it is `hidden` from the agent, what is `attached`."""
    row = (
        AgentSession.objects.filter(pk=session_id)
        .values_list("panes", "hidden_panes", "attached")
        .first()
    )
    panes, hidden, attached = row or ([], [], [])
    return {"panes": list(panes or []), "hidden": list(hidden or []), "attached": list(attached or [])}


async def visible(session_id: str) -> list[str]:
    """The panes the agent may know about."""
    now = await state(session_id)
    return [p for p in now["panes"] if p not in now["hidden"] and not secret(p)]


async def given(session_id: str) -> list[str]:
    """Notes and files the operator gave the agent that are not among its visible panes."""
    now = await state(session_id)
    shown = [p for p in now["panes"] if p not in now["hidden"]]
    return [a for a in now["attached"] if a not in shown and not secret(a)]


def agent_key(panes: list[str], host_id: int) -> str | None:
    """The agent's terminal on a host among `panes` (the visible ones): the first by number."""
    keys = [p for p in panes if kind(p) == "terminal" and host_of(p) == host_id]
    return min(keys, key=lambda k: int(k.partition(":")[2] or 1), default=None)


async def agent_terminal(session_id: str, host_id: int) -> str:
    """
    The key of the terminal the agent types into on a host: its first terminal there that the
    operator has not kept to themselves. One is opened (as a pane of the tab) when there is none.
    """
    key = agent_key(await visible(session_id), host_id)
    return key if key is not None else await add(session_id, terminal_host=host_id)
