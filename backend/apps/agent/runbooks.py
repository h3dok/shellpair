"""
Runbooks: procedures the operator calls by name, `/install-docker on web-01`.

A runbook is a markdown file: `# Title`, then a line that says what it does. Two places:
- ours, `backend/memory/runbooks/<group>/` (part of the code, a deploy changes them): every
  subfolder is a group of the menu, its `group.toml` names it (`label`) and may say that its
  runbooks drive an external system through an MCP server (`mcp = "<server name>"`: the runbooks
  call that server's tools, `mcp_<name>_<tool>`, so the name is the contract). A file right in
  `runbooks/` is not a runbook. `hidden = true` switches the group off: its runbooks are not in
  the menu and cannot be called.
- the operator's, `agent/runbooks/` in the notes (the agent writes them with `/new-runbook`),
  a subfolder there is a group too. A file of theirs wins over ours of the same name.

The command is the file name. Nothing about runbooks is in the prompt: `expand` puts the text of
the one that was called after the operator's message, so only that message pays for it.
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from apps.notes import store as notes

from . import memory
from .models import MCPServer

BUILTIN_DIR = memory.RULES_DIR / "runbooks"
NOTES_DIR = "agent/runbooks"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_CALL = re.compile(r"\s*/([a-z0-9][a-z0-9-]{0,39})(?=\s|$)")
_BLOCK = re.compile(r'\n*<runbook name="[^"]*">.*</runbook>\s*\Z', re.DOTALL)
MAX_BYTES = 64 * 1024
DESCRIPTION_MAX = 140
YOURS = "Yours"


@dataclass
class Runbook:
    name: str
    path: Path
    group: str  # the label of its group
    mcp: str = ""  # the MCP server it needs ("" = none)

    def text(self) -> str:
        return self.path.read_bytes()[:MAX_BYTES].decode("utf-8", errors="replace").strip()

    def summary(self) -> dict:
        """What the menu shows: the heading and the first line under it."""
        lines = [line.strip() for line in self.text()[:2048].splitlines() if line.strip()]
        title = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else self.name
        about = next((line for line in lines[1:] if not line.startswith("#")), "")
        return {"name": self.name, "title": title, "description": about[:DESCRIPTION_MAX]}


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("*.md") if p.is_file() and NAME_RE.fullmatch(p.stem))


def _folders(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))


def _builtin() -> list[Runbook]:
    found = []
    for folder in _folders(BUILTIN_DIR):
        meta = folder / "group.toml"
        group = tomllib.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
        if group.get("hidden"):
            continue
        label, mcp = group.get("label", folder.name), group.get("mcp", "")
        found += [Runbook(p.stem, p, label, mcp) for p in _files(folder)]
    return found


def _operators() -> list[Runbook]:
    root = notes.Store().root / NOTES_DIR
    found = [Runbook(p.stem, p, YOURS) for p in _files(root)]
    for folder in _folders(root):
        found += [Runbook(p.stem, p, folder.name) for p in _files(folder)]
    return found


def _all() -> dict[str, Runbook]:
    """Every runbook by its command; the operator's file wins over ours."""
    return {r.name: r for r in [*_builtin(), *_operators()]}


async def servers() -> set[str]:
    """The names of the MCP servers that are connected (enabled) now."""
    return {name async for name in MCPServer.objects.filter(enabled=True).values_list("name", flat=True)}


def catalog(connected: set[str]) -> list[dict]:
    """
    The groups of the menu, in its order: ours without an MCP server, ours that need one, the
    operator's. `connected: false` = the server is missing.
    """
    groups: dict[tuple, dict] = {}
    theirs = _operators()
    own = {r.name for r in theirs}
    for rank, source in enumerate((_builtin(), theirs)):
        for runbook in source:
            if rank == 0 and runbook.name in own:
                continue  # replaced by the operator's
            key = (rank, bool(runbook.mcp), runbook.group.lower())
            group = groups.setdefault(
                key,
                {
                    "label": runbook.group,
                    "mcp": runbook.mcp,
                    "connected": not runbook.mcp or runbook.mcp in connected,
                    "runbooks": [],
                },
            )
            group["runbooks"].append(runbook.summary())
    return [groups[key] for key in sorted(groups)]


def typed(text: str) -> str:
    """A message without the runbook `expand` put after it: what the operator wrote."""
    return _BLOCK.sub("", text)


def expand(text: str, connected: set[str]) -> str:
    """
    A message that starts with `/name` of a runbook, with the runbook after it; any other message
    as it is. A runbook whose MCP server is not connected is replaced by a line that says so.
    """
    called = _CALL.match(text)
    runbook = _all().get(called.group(1)) if called else None
    if runbook is None:
        return text
    if runbook.mcp and runbook.mcp not in connected:
        body = memory.rule("runbook-unavailable").format(server=runbook.mcp)
    else:
        body = f"{memory.rule('runbook')}\n\n{runbook.text()}"
    return f'{text}\n\n<runbook name="{runbook.name}">\n{body}\n</runbook>'
