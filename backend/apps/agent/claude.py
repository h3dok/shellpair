"""
Claude on the Anthropic API, with the operator's own API key.

The key is the only way in: each user saves theirs in Settings, it is stored encrypted
(`AgentSettings`) and handed to the client explicitly, so nothing from the server's environment
(`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, an `ant auth login` profile) is ever picked up.
Claude.ai subscription logins are not supported: Anthropic does not allow other applications to
use them.
"""

import json
import logging

import httpx2 as httpx
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.providers.anthropic import AnthropicProvider

log = logging.getLogger(__name__)


class ModelAuthError(RuntimeError):
    """The model's provider is not set up; the message tells the operator what to do."""


NO_KEY_HINT = "No Anthropic API key. Add yours under Settings → Models, then try again."


def request_shape(body: dict) -> dict:
    """
    What a request to the API looks like without what it says: the model, the number of tools and
    system blocks, and for every message its role and the types and ids of its blocks. Enough to
    see a malformed conversation (a `tool_use` without its `tool_result`); no text, no secrets.
    """
    messages = []
    for message in body.get("messages") or []:
        content = message.get("content")
        blocks = (
            [(b.get("type"), b.get("id") or b.get("tool_use_id")) for b in content]
            if isinstance(content, list)
            else [("text", None)]
        )
        messages.append([message.get("role"), blocks])
    system = body.get("system")
    return {
        "model": body.get("model"),
        "tools": len(body.get("tools") or []),
        "system_blocks": len(system) if isinstance(system, list) else int(bool(system)),
        "messages": messages,
    }


async def _log_rejected_request(response: httpx.Response) -> None:
    """A 400 from the API means our request was malformed: keep its shape in the log."""
    if response.status_code != 400:
        return
    try:
        shape = request_shape(json.loads(response.request.content))
        detail = (await response.aread()).decode(errors="replace")[:500]
    except Exception:  # noqa: BLE001 - diagnostics must never break the request
        return
    log.warning("Anthropic rejected a request (400): %s; shape: %s", detail, json.dumps(shape))


def build_model(model_string: str, api_key: str) -> AnthropicModel:
    """`anthropic:<model>` → a model that authenticates with `api_key` and nothing else."""
    if not api_key:
        raise ModelAuthError(NO_KEY_HINT)
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(600, connect=5), event_hooks={"response": [_log_rejected_request]}
    )
    return AnthropicModel(
        model_string.partition(":")[2],
        provider=AnthropicProvider(api_key=api_key, http_client=http_client),
    )
