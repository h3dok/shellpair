"""
Where the models come from: Anthropic (`claude.py`), OpenAI with an API key
or on a ChatGPT plan (`chatgpt.py`), and a server with an
OpenAI-compatible API: the operator's own (Ollama and the like) or a service with a key (OpenRouter).

A model id carries its provider in front: `openai:gpt-5.5`, `local:qwen3:8b`. A bare id is a Claude
model. What each provider needs is in `AgentSettings`; nothing is read from the environment.
"""

from urllib.parse import urlsplit

import httpx2 as httpx
from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import (
    OpenAIChatModel,
    OpenAIResponsesModel,
    OpenAIResponsesModelSettings,
)
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

from . import chatgpt, claude
from .models import AgentSettings

ANTHROPIC, OPENAI, CHATGPT, LOCAL = "anthropic", "openai", "chatgpt", "local"

OPENAI_URL = "https://api.openai.com/v1"
# The client insists on a key; a server without one ignores it.
NO_KEY = "none"


def split(model: str) -> tuple[str, str]:
    """(provider, the provider's own model id). Ollama ids have a colon too: `qwen3:8b`."""
    provider, _, name = model.partition(":")
    return (provider, name) if provider in (ANTHROPIC, OPENAI, CHATGPT, LOCAL) else (ANTHROPIC, model)


def local_base_url(url: str) -> str:
    """`http://host:11434` → `http://host:11434/v1`; an address with a path is taken as it is."""
    url = url.strip().rstrip("/")
    return url if urlsplit(url).path else f"{url}/v1"


def build_model(model_string: str, row: AgentSettings | None) -> Model:
    """The model of a run. Raises `ModelAuthError` when its provider is not set up."""
    provider, name = split(model_string)
    if provider == ANTHROPIC:
        return claude.build_model(model_string, row.get_api_key() if row else "")
    if provider == CHATGPT:
        if not (row and row.get_api_key(CHATGPT)):
            raise claude.ModelAuthError(
                "Not signed in to ChatGPT. Sign in under Settings → Models, then try again."
            )
        return OpenAIResponsesModel(name, provider=chatgpt.provider())
    http_client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5))
    if provider == LOCAL:
        if not (row and row.local_url):
            raise claude.ModelAuthError(
                "No model server. Add its address under Settings → Models, then try again."
            )
        base_url = local_base_url(row.local_url)
        if key := row.get_api_key(LOCAL):  # a service: model names like `deepseek/deepseek-chat`
            return OpenAIChatModel(
                name,
                provider=OpenAICompatibleProvider(
                    "compatible", base_url=base_url, api_key=key, http_client=http_client
                ),
            )
        return OllamaModel(
            name,
            provider=OllamaProvider(base_url=base_url, api_key=NO_KEY, http_client=http_client),
        )
    key = row.get_api_key(OPENAI) if row else ""
    if not key:
        raise claude.ModelAuthError(
            "No OpenAI API key. Add yours under Settings → Models, then try again."
        )
    return OpenAIResponsesModel(
        name,
        provider=OpenAIProvider(base_url=OPENAI_URL, api_key=key, http_client=http_client),
        # OpenAI would keep every response for 30 days; the conversation is stored here.
        settings=OpenAIResponsesModelSettings(openai_store=False),
    )
