"""
The agent's access to the user's notes (`apps/notes`): the folder the operator sees in the
sidebar, `SHELLPAIR_NOTES_DIR`. The agent reads and writes there like in a file system,
and it is where files it moves between hosts and the backend land (by default under `agent/`; the rules in
`backend/memory` name its subfolders: `plan/`, `runbooks/`, `mcp/`, `skills/`, `groups/<group id>/`).

Paths are relative to the user's notes and go through `resolve`, which refuses `..`, absolute
paths, links that lead out, and everything the operator hid from the agent: a path with a name
that starts with a dot (`notes.store.hidden`). What the agent adds is bounded per file
(`SHELLPAIR_FILES_MAX_BYTES`); the folder as a whole is not limited.
"""

import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from django.conf import settings

from apps.notes import store as notes

# Where a file fetched from a host goes when no place is named.
AGENT_DIR = "agent"
_HIDDEN = "{!r} is hidden from you by the operator (a name that starts with a dot)."


class SandboxError(Exception):
    """The request cannot be done; the message is for the model."""


def root() -> Path:
    """The notes folder (created on first use)."""
    mine = notes.Store()
    mine.ensure()
    return mine.root


def resolve(rel: str) -> Path:
    rel = (rel or "").strip().replace("\\", "/")
    if "\0" in rel:
        raise SandboxError("Invalid path.")
    posix = PurePosixPath(rel or ".")
    if posix.is_absolute() or ".." in posix.parts:
        raise SandboxError(
            "Paths are relative to the user's notes (no leading '/', no '..')."
        )
    base = root()
    target = (base / posix).resolve()
    if target != base and not target.is_relative_to(base):
        raise SandboxError("That path is outside the notes.")
    if notes.hidden(posix.as_posix()) or notes.hidden(target.relative_to(base).as_posix()):
        raise SandboxError(_HIDDEN.format(rel))
    return target


def display(path: Path) -> str:
    rel = path.relative_to(root()).as_posix()
    return "" if rel == "." else rel


def usage() -> int:
    """Bytes the user's notes take."""
    total = 0
    for dirpath, _dirs, names in os.walk(root()):
        for name in names:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def max_file_bytes() -> int:
    """The most a single new file may take."""
    return int(settings.SHELLPAIR_FILES_MAX_BYTES)


def list_dir(rel: str = "") -> list[dict]:
    path = resolve(rel)
    if not path.is_dir():
        raise SandboxError(f"{rel or '.'!r} is not a directory.")
    base = root()
    entries = []
    for child in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name.startswith("."):
            continue  # hidden from the agent, and our own temp files
        real = child.resolve()
        if real != base and not real.is_relative_to(base):
            continue
        entry = {"name": child.name, "type": "dir" if real.is_dir() else "file"}
        if entry["type"] == "file":
            entry["size"] = real.stat().st_size
        entries.append(entry)
        if len(entries) >= 500:
            break
    return entries


def read_text(rel: str, max_bytes: int = 256 * 1024) -> str:
    path = resolve(rel)
    if not path.is_file():
        raise SandboxError(f"{rel!r} is not a file in the notes.")
    size = path.stat().st_size
    if size > max_bytes:
        raise SandboxError(f"{rel!r} is {size} bytes; reading text is limited to {max_bytes}.")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise SandboxError(f"{rel!r} is not a UTF-8 text file.") from None


def new_part(target: Path) -> tuple[int, Path]:
    """A temporary file next to `target` (0600) to stream into; rename it when complete."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=".part-")
    return fd, Path(name)


MAX_TEXT_BYTES = 1024 * 1024  # a text write comes from one tool call: keep it small


def write_text(rel: str, content: str, overwrite: bool = False) -> Path:
    path = resolve(rel)
    if path == root() or path.is_dir():
        raise SandboxError(f"{rel or '.'!r} is a directory.")
    if path.exists() and not overwrite:
        raise SandboxError(f"{rel!r} already exists; pass overwrite=true to replace it.")
    data = content.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise SandboxError(f"Text writes are limited to {MAX_TEXT_BYTES} bytes.")
    fd, part = new_part(path)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return path


def delete(rel: str) -> None:
    posix = PurePosixPath((rel or "").strip().replace("\\", "/") or ".")
    if notes.hidden(posix.as_posix()):
        raise SandboxError(_HIDDEN.format(rel))
    if posix == PurePosixPath("."):
        raise SandboxError("Name what to delete; the notes themselves stay.")
    if posix.is_absolute() or ".." in posix.parts or "\0" in str(posix):
        raise SandboxError("Invalid path.")
    entry = resolve(posix.parent.as_posix()) / posix.name  # the leaf is not followed
    if entry.is_symlink() or entry.is_file():
        entry.unlink()
    elif entry.is_dir():
        shutil.rmtree(entry)
    else:
        raise SandboxError(f"{rel!r} does not exist in the notes.")


def move(src: str, dst: str) -> Path:
    """Rename or move; nothing is replaced. Both ends must be visible to the agent."""
    for rel in (src, dst):
        resolve(rel)
    try:
        return notes.Store().move(src, dst)
    except notes.NotesError as e:
        raise SandboxError(str(e)) from e


def revision(path: Path) -> str:
    return notes.revision(path)


def search(query: str) -> dict:
    root()
    return notes.Store().search(query, include_hidden=False)
