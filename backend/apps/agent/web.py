"""
Web search and page fetching for the agent: the provider's own server-side tools, billed to the
user's API key and run by the provider, so there is nothing to host and nothing to configure. They
are always on: no switch, no domain lists. OpenAI has the search only (it opens pages itself), a
local model has neither.
"""

import re
from collections.abc import AsyncIterator

from pydantic_ai import RunContext
from pydantic_ai.capabilities import NativeTool
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.native_tools import WebFetchTool, WebSearchTool
from pydantic_ai.ui.vercel_ai.response_types import ErrorChunk

from . import memory, providers

# Per answer. Generous for research (docs, release notes, a migration guide), bounded for cost.
SEARCH_MAX_USES = 10
FETCH_MAX_USES = 10


def capabilities(provider: str) -> list:
    """The provider-side tools for every run. `optional`: a model without them just goes without."""
    if provider == providers.LOCAL:
        return []
    if provider in (providers.OPENAI, providers.CHATGPT):  # takes no limit on the number of searches
        return [NativeTool(WebSearchTool(optional=True))]
    return [
        NativeTool(WebSearchTool(max_uses=SEARCH_MAX_USES, optional=True)),
        NativeTool(WebFetchTool(max_uses=FETCH_MAX_USES, optional=True)),
    ]


def register(agent) -> None:
    @agent.instructions
    def _web_rule(ctx: RunContext) -> str:
        return "" if isinstance(ctx.model, OpenAIChatModel) else memory.rule("web")


_WEB_TOOL = re.compile(r"web[_ ](search|fetch)", re.IGNORECASE)


async def explain_errors(events: AsyncIterator) -> AsyncIterator:
    """
    Pass the chat stream through, but make a provider rejection of the web tools readable: an API
    key whose organization has web search switched off fails every request, and the raw 400 does
    not say what to do about it.
    """
    async for event in events:
        if isinstance(event, ErrorChunk) and "400" in event.error_text and _WEB_TOOL.search(
            event.error_text
        ):
            event = ErrorChunk(
                error_text=(
                    "The provider rejected the web search/fetch tools for this API key; they may be "
                    "disabled for your organization (for Claude an admin can enable them in the "
                    f"Anthropic Console). Provider message: {event.error_text}"
                )
            )
        yield event
