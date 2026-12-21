"""
Context compaction: when a conversation grows past a threshold, Anthropic summarizes it and the
summary replaces everything before it.

Without this every request of a long run re-reads the whole history (a 150K-token context times
dozens of tool calls). The API does the summarizing server-side (`context_management`, the
`compact` edit): when a request's input passes `SHELLPAIR_COMPACT_TOKENS` the response starts with a
`compaction` block, and the API ignores, and does not bill, everything before it on later requests.

The block travels like any other part of the answer: Pydantic AI streams it to the chat as a
`data-compaction` UI part, the browser keeps it in the conversation and sends it back, and
`VercelAIAdapter` turns it into the same block again. So the browser's copy still holds the full
conversation (what the operator reads), while the model sees the summary and what came after it.

OpenAI does the same with a block of its own, encrypted and without our prompt. Each provider reads
only its own blocks: after a switch to another one the model gets the whole conversation again. A
local model has no compaction.

Compacting changes the prompt prefix once, so the next request writes the cache again; from then on
it reads the (much shorter) prefix at the cache price.
"""

from django.conf import settings
from pydantic_ai.models.anthropic import AnthropicCompaction
from pydantic_ai.models.openai import OpenAICompaction

from . import memory, providers

# The API refuses anything lower.
MIN_THRESHOLD = 50_000

# Replaces Anthropic's own summarization prompt: what matters in a server-administration session is
# different from a coding chat. The agent's standing instructions, the host notes and the plan are
# in the system prompt, which compaction does not touch, so the summary need not repeat them.
# The text is `memory/compaction.md`.


def threshold() -> int:
    """Tokens at which a request compacts; 0 (or below the API's minimum) turns it off."""
    value = int(getattr(settings, "SHELLPAIR_COMPACT_TOKENS", 0) or 0)
    return value if value >= MIN_THRESHOLD else 0


def capabilities(provider: str) -> list:
    """The compaction capability for every run, or nothing when it is switched off."""
    if provider == providers.LOCAL or not (limit := threshold()):
        return []
    if provider in (providers.OPENAI, providers.CHATGPT):
        return [OpenAICompaction(token_threshold=limit)]
    return [AnthropicCompaction(token_threshold=limit, instructions=memory.rule("compaction"))]
