"""
Models and effort levels the operator may pick for a session.

The model list is not kept in the code: it is what every provider that is set up (`providers.py`)
offers (`GET /v1/models`), fetched on demand and cached for a day. The model and effort picked
last are remembered in `AgentSettings`, so a new session starts with them.
"""

import logging
import re

import httpx2 as httpx
from anthropic import Anthropic, AnthropicError
from asgiref.sync import async_to_sync
from django.core.cache import cache
from openai import OpenAI, OpenAIError
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models.anthropic import AnthropicModelSettings
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.profiles.openai import openai_model_profile
from pydantic_ai.settings import ModelSettings

from . import chatgpt, providers
from .models import AgentSettings

log = logging.getLogger(__name__)

EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]{0,199}")

# Used only until the user has picked something and while the model list is unknown (no key yet,
# or the API could not be reached).
FALLBACK_MODEL = "claude-sonnet-5-5"

MODELS_TTL = 24 * 60 * 60
FETCH_TIMEOUT = 15
LOCAL_FETCH_TIMEOUT = 5  # a machine that is switched off must not hold up the list


CACHE_KEY = "agent-models"  # one entry per provider: `agent-models:openai`


_NOT_A_FAMILY = {"claude", "latest", "preview", "beta"}


def model_family(model_id: str) -> str:
    """`claude-sonnet-4-5-20250929` and `claude-3-5-sonnet-20241022` are both `sonnet`."""
    words = [w for w in re.split(r"[-_.:@]", model_id.lower()) if w.isalpha()]
    return next((w for w in words if w not in _NOT_A_FAMILY), model_id)


def fetch_models(api_key: str) -> list[dict]:
    """
    The models this key can use right now, newest first, as the API lists them. `latest` marks
    the newest model of each family (Opus, Sonnet, Haiku, ...): the picker shows those and keeps
    the older ones behind a switch.
    """
    client = Anthropic(api_key=api_key, timeout=FETCH_TIMEOUT, max_retries=1)
    models = []
    families: set[str] = set()
    for info in client.models.list(limit=1000):
        if info.lifecycle == "retired":
            continue
        family = model_family(info.id)
        latest = family not in families
        families.add(family)
        effort = info.capabilities.effort if info.capabilities else None
        levels = (
            [e for e in EFFORTS if getattr(getattr(effort, e, None), "supported", False)]
            if effort and effort.supported
            else []
        )
        models.append(
            {
                "id": info.id,
                "label": info.display_name or info.id,
                "efforts": levels,
                "latest": latest,
                # Input tokens the model accepts; the chat shows the conversation against it.
                "context_window": getattr(info, "max_input_tokens", None),
            }
        )
    return models


# What OpenAI lists next to the chat models: they cannot run the agent.
_OPENAI_CHAT = re.compile(r"gpt-[4-9]|gpt-\d\d|o\d")
_OPENAI_OTHER = re.compile(r"audio|realtime|image|tts|transcribe|search|live|instruct|translate")
_SNAPSHOT = re.compile(r"-(\d{4}-\d{2}-\d{2}|\d{4})$")


def _family(model_id: str) -> str:
    """`gpt-5.5-mini` and `gpt-5.4-mini` are one family."""
    return re.sub(r"[\d.-]+", "-", model_id)


def _openai_efforts(model_id: str) -> list[str]:
    profile = openai_model_profile(model_id)
    if not profile.get("supports_thinking"):
        return []
    levels = profile.get("openai_reasoning_efforts") or ("low", "medium", "high")
    return [e for e in EFFORTS if e in levels]


def fetch_openai_models(api_key: str) -> list[dict]:
    """The chat models of an OpenAI key, newest first. `latest` as in `fetch_models`."""
    client = OpenAI(
        api_key=api_key, base_url=providers.OPENAI_URL, timeout=FETCH_TIMEOUT, max_retries=1
    )
    models = []
    families: set[str] = set()
    for info in sorted(client.models.list(), key=lambda m: m.created, reverse=True):
        if not _OPENAI_CHAT.match(info.id) or _OPENAI_OTHER.search(info.id):
            continue
        # A dated snapshot is listed next to its plain name.
        family = _family(info.id)
        latest = not _SNAPSHOT.search(info.id) and family not in families
        if latest:
            families.add(family)
        models.append(
            {
                "id": f"{providers.OPENAI}:{info.id}",
                "label": info.id,
                "efforts": _openai_efforts(info.id),
                "latest": latest,
            }
        )
    return models


def fetch_chatgpt_models(_credentials: str) -> list[dict]:
    """The models of the ChatGPT plan, in OpenAI's order. `latest` as in `fetch_models`."""
    models = []
    families: set[str] = set()
    for info in async_to_sync(chatgpt.list_models)():
        family = _family(info["slug"])
        models.append(
            {
                "id": f"{providers.CHATGPT}:{info['slug']}",
                "label": info.get("display_name") or info["slug"],
                # `max` is not known to work on a plan.
                "efforts": [e for e in _openai_efforts(info["slug"]) if e != "max"],
                "latest": family not in families,
                "context_window": info.get("context_window"),
            }
        )
        families.add(family)
    return models


def fetch_local_models(url: str, key: str = "") -> list[dict]:
    """What the OpenAI-compatible server has."""
    client = OpenAI(
        api_key=key or providers.NO_KEY,
        base_url=providers.local_base_url(url),
        timeout=LOCAL_FETCH_TIMEOUT,
        max_retries=0,
    )
    return [
        {"id": f"{providers.LOCAL}:{info.id}", "label": info.id, "efforts": []}
        for info in client.models.list()
    ]


def sources(row: AgentSettings | None) -> dict[str, tuple[str, ...]]:
    """The providers that are set up: provider → what it is reached with."""
    if row is None:
        return {}
    found = {
        providers.ANTHROPIC: (row.get_api_key(),),
        providers.OPENAI: (row.get_api_key(providers.OPENAI),),
        providers.CHATGPT: (row.get_api_key(providers.CHATGPT),),
        providers.LOCAL: (row.local_url, row.get_api_key(providers.LOCAL)),
    }
    return {provider: access for provider, access in found.items() if access[0]}


def _fetch(provider: str, access: tuple[str, ...]) -> tuple[list[dict], str]:
    """(models, error) from the provider itself; the error is a short message for the picker."""
    fetch = {
        providers.ANTHROPIC: fetch_models,
        providers.OPENAI: fetch_openai_models,
        providers.CHATGPT: fetch_chatgpt_models,
        providers.LOCAL: fetch_local_models,
    }[provider]
    try:
        return fetch(*access), ""
    except (AnthropicError, OpenAIError, ModelAPIError, httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("Listing the models of %s failed: %s", provider, type(e).__name__)
        if provider == providers.CHATGPT:
            return [], "The ChatGPT models could not be loaded. If it stays so, sign in again in Settings."
        name = {providers.ANTHROPIC: "Anthropic", providers.OPENAI: "OpenAI"}.get(provider, access[0])
        if getattr(e, "status_code", None) in (401, 403):
            return [], f"{name} rejected the API key. Check it in Settings."
        return [], f"The model list could not be loaded from {name}."


def available(row: AgentSettings | None, *, refresh: bool = False) -> tuple[list[dict], str]:
    """
    (models, error) of all providers that are set up: from the cache, else from their APIs. A
    failure is not cached and does not hide the models of the other providers.
    """
    models: list[dict] = []
    errors = []
    for provider, access in sources(row).items():
        key = f"{CACHE_KEY}:{provider}"
        listed = None if refresh else cache.get(key)
        if listed is None:
            listed, error = _fetch(provider, access)
            if error:
                errors.append(error)
            else:
                cache.set(key, listed, MODELS_TTL)
        models += listed
    return models, " ".join(errors)


def forget_models() -> None:
    """Drop the cached lists, e.g. when an API key changes."""
    cache.delete_many(
        [f"{CACHE_KEY}:{provider}" for provider in AgentSettings.KEY_FIELDS]
    )


def default_choice(row: AgentSettings | None, models: list[dict]) -> tuple[str, str]:
    """
    (model, effort) a session without its own choice runs: what the user picked last, else a
    Sonnet from the list (the everyday model), else the first listed, else the fallback.
    """
    if row and row.model:
        return row.model, row.effort if row.effort in EFFORTS else ""
    ids = [m["id"] for m in models]
    return next((i for i in ids if "sonnet" in i), ids[0] if ids else FALLBACK_MODEL), ""


def resolve(model: str, effort: str, row: AgentSettings | None = None) -> tuple[str, str | None]:
    """
    Session choice → (Pydantic AI model string, effort or None). A session without a model (an
    old one) uses the user's last choice, else the one the picker shows. A model that no longer
    exists is reported by the chat request itself.
    """
    if not model:
        models = [] if row and row.model else available(row)[0]
        model, effort = default_choice(row, models)
    return ":".join(providers.split(model)), effort if effort in EFFORTS else None


def remember_choice(model: str, effort: str) -> None:
    """Make this the starting point of the next session."""
    # Only these fields: a chat may be saving refreshed ChatGPT tokens at the same time.
    if not AgentSettings.objects.update(model=model, effort=effort):
        AgentSettings.objects.create(model=model, effort=effort)


# The API returns what these models write before a tool call as a `thinking` block, not as text.
# With `display: "updates"` such a block has the note's text and the reasoning itself stays empty,
# so every thinking block with text is something the agent says to the operator (`runs.py`).
_NOTES_IN_THINKING = ("claude-fable-5", "claude-mythos-5", "claude-opus-5-5", "claude-sonnet-5-5")


def writes_notes(model: str | None) -> bool:
    """Whether the thinking of this model, as we ask for it, is its notes to the operator."""
    return (model or "").split(":")[-1].startswith(_NOTES_IN_THINKING)


def model_settings_for(model_string: str, effort: str | None) -> ModelSettings | None:
    """Per-run model settings for the model and the chosen effort (None = its own default)."""
    provider = providers.split(model_string)[0]
    if provider == providers.LOCAL:
        return None
    if provider in (providers.OPENAI, providers.CHATGPT):
        return OpenAIResponsesModelSettings(openai_reasoning_effort=effort) if effort else None
    settings = AnthropicModelSettings()
    if effort:
        settings["anthropic_effort"] = effort
    if writes_notes(model_string):
        settings["anthropic_thinking"] = {"type": "adaptive", "display": "updates"}
        settings["anthropic_betas"] = ["thinking-display-updates-2026-08-18"]
    return settings or None
