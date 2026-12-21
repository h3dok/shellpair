"""
Two fixes of the history, applied before each request to the model (`runs.py` adds them as history
processors; the stored conversation is not changed).

`drop_repeated_tool_returns`: a run that ended on an output tool (`suggest_replies`, which older
conversations have) stored the answer to that call as its last message, and the next run copied it
into its own first request, so the conversation holds it twice. The API refuses a call with two results.

`shorten_old_results`: old tool results are shortened before each request to the model: a long command output from an
earlier turn would otherwise be sent with every later request, for as long as the conversation
lasts. The stored conversation keeps them whole (`runs.py` adds this as a history processor).
"""

from collections.abc import Sequence
from dataclasses import replace

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    RetryPromptPart,
    ToolReturnPart,
    UserPromptPart,
)


def _starts_run(message: ModelMessage) -> bool:
    return isinstance(message, ModelRequest) and any(
        isinstance(p, UserPromptPart) for p in message.parts
    )


# A tool result longer than this, from an earlier turn, is cut to its start and end. What the agent
# needed from it, it already said or did in that turn; the current turn's results stay whole.
OLD_RESULT_MAX_CHARS = 8000
OLD_RESULT_KEEP_CHARS = 3000  # kept at each end of a cut text


# Files the agent reads in order to edit them are kept whole:
# a later patch or rewrite made from a cut copy would silently lose the middle of the file.
KEEP_WHOLE = frozenset({"read_file", "sandbox_read", "notes_read"})


def _cut(text: str) -> str:
    if len(text) <= OLD_RESULT_MAX_CHARS:
        return text
    cut = len(text) - 2 * OLD_RESULT_KEEP_CHARS
    return (
        f"{text[:OLD_RESULT_KEEP_CHARS]}\n… [{cut} characters of an earlier result left out; "
        f"call the tool again if you need them] …\n{text[-OLD_RESULT_KEEP_CHARS:]}"
    )


def _shorten(value):
    """Cut the long strings inside a tool result (a command's stdout, a file's content, …)."""
    if isinstance(value, str):
        return _cut(value)
    if isinstance(value, dict):
        return {key: _shorten(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shorten(item) for item in value]
    return value


def shorten_old_results(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """Cut long tool results of every turn before the last user message (the one being answered)."""
    last_prompt = max((i for i, m in enumerate(messages) if _starts_run(m)), default=-1)
    out: list[ModelMessage] = []
    for i, message in enumerate(messages):
        if i >= last_prompt or not isinstance(message, ModelRequest):
            out.append(message)
            continue
        parts = [
            replace(p, content=_shorten(p.content))
            if isinstance(p, ToolReturnPart) and p.tool_name not in KEEP_WHOLE
            else p
            for p in message.parts
        ]
        out.append(replace(message, parts=parts))
    return out


def drop_repeated_tool_returns(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """Keep the first answer to every tool call; a request left with nothing is dropped."""
    answered: set[str] = set()
    out: list[ModelMessage] = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            out.append(message)
            continue
        parts = []
        for p in message.parts:
            if isinstance(p, ToolReturnPart | RetryPromptPart) and p.tool_call_id:
                if p.tool_call_id in answered:
                    continue
                answered.add(p.tool_call_id)
            parts.append(p)
        if len(parts) == len(message.parts):
            out.append(message)
        elif parts:
            out.append(replace(message, parts=parts))
    return out
