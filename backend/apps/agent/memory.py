"""
What the agent is told, as files.

- `backend/memory/*.md`: the texts we wrote (the rules, the rule of each capability, the compaction
  prompt). Part of the code and of git; neither the operator nor the agent edits them. `rule(name)`.
- `AGENTS.md` in `SHELLPAIR_WORKSPACE_DIR`: the agent's memory, one text file. Its text goes into every
  prompt (`<standing-notes>`); the operator edits it in Settings → Memory and the agent with
  `memory_patch`. Until the first change there is no file and the text is `standing-notes.md` of ours.
"""

import os
import tempfile
from pathlib import Path

from django.conf import settings

FILE = "AGENTS.md"
# Read whole into every prompt: keep it small.
MAX_BYTES = 64 * 1024


# Every text of ours that reaches the model, one file per part of the prompt.
RULES_DIR = Path(settings.BASE_DIR) / "memory"


def rule(name: str) -> str:
    """The text of `backend/memory/<name>.md`. Read on every use: an edit needs no restart."""
    return (RULES_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


class MemoryError_(Exception):
    """The request cannot be done; the message is for the model or the operator."""


class MemoryConflict(MemoryError_):
    """The file was changed by someone else after it was read."""


def path() -> Path:
    return Path(settings.SHELLPAIR_WORKSPACE_DIR).resolve() / FILE


def revision() -> str:
    """Changes whenever the file does ("" when it does not exist); guards concurrent edits."""
    try:
        return str(path().stat().st_mtime_ns)
    except FileNotFoundError:
        return ""


def read() -> str:
    """The text; the one we ship when there is no file yet (an emptied file stays empty)."""
    try:
        return path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return rule("standing-notes") + "\n"
    except UnicodeDecodeError:
        raise MemoryError_(f"{FILE} is not a UTF-8 text file.") from None


def write(content: str, *, expected_revision: str | None = None) -> None:
    """Replace the text. With `expected_revision` the write is refused when the file changed since."""
    if len(content.encode("utf-8")) > MAX_BYTES:
        raise MemoryError_(f"{FILE} would exceed {MAX_BYTES} bytes.")
    target = path()
    if expected_revision is not None and revision() != expected_revision:
        raise MemoryConflict(f"{FILE} changed since it was opened.")
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".write-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, target)  # atomic: a reader never sees half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
