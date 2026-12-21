"""
OpenAI models on the operator's ChatGPT plan ("Sign in with ChatGPT") instead of an API key.

OpenAI sends the browser back to `127.0.0.1` of the computer it runs on, never to a server. Nothing
listens there: the operator copies the address of that page into Settings (`finish`), the same for
an instance on this computer and on a remote one.

The refresh token is good for one use, so all chats share one provider (`provider`), which refreshes
once for all of them. The credentials are JSON in `AgentSettings`, encrypted like the API keys.
"""

import asyncio
import json
import logging
import uuid
from dataclasses import asdict
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
from asgiref.sync import sync_to_async
from django.db import transaction
from pydantic_ai.providers.openai_chatgpt import (
    CredentialsRefreshError,
    OpenAIChatGPTCredentials,
    OpenAIChatGPTCredentialSource,
    OpenAIChatGPTOAuthFlow,
    OpenAIChatGPTProvider,
)

from .models import AgentSettings

log = logging.getLogger(__name__)

APP_NAME = "ShellPair"
MODELS_URL = "https://api.openai.com/v1/models"
DISCOVERY_URL = "https://auth.openai.com/.well-known/openid-configuration"
SIGN_IN_AGAIN = "The ChatGPT sign-in is no longer valid. Sign out and in again in Settings → Models."

# The sign-in in progress; a restart of the backend means starting it again.
_flow: OpenAIChatGPTOAuthFlow | None = None
_shared: tuple[asyncio.AbstractEventLoop, OpenAIChatGPTProvider, httpx.AsyncClient] | None = None


class SignInError(Exception):
    """The sign-in did not work; the message tells the operator what to do."""


def _stored() -> OpenAIChatGPTCredentials:
    row = AgentSettings.current()
    data = row.get_api_key("chatgpt") if row else ""
    if not data:
        raise CredentialsRefreshError(SIGN_IN_AGAIN, "openai-chatgpt")
    return OpenAIChatGPTCredentials(**json.loads(data))


def _save(credentials: OpenAIChatGPTCredentials, *, refreshed: bool) -> None:
    with transaction.atomic():
        row = AgentSettings.objects.select_for_update().order_by("pk").first() or AgentSettings()
        if refreshed:
            # A chat that was still running when the operator signed out must not undo that.
            data = row.get_api_key("chatgpt")
            if not data or json.loads(data)["client_id"] != credentials.client_id:
                return
        row.set_api_key(json.dumps(asdict(credentials)), "chatgpt")
        row.save()


class _Store(OpenAIChatGPTCredentialSource):
    async def load(self) -> OpenAIChatGPTCredentials:
        return await sync_to_async(_stored)()

    async def save(self, credentials: OpenAIChatGPTCredentials) -> None:
        await sync_to_async(_save)(credentials, refreshed=True)


def _connect() -> tuple[OpenAIChatGPTProvider, httpx.AsyncClient]:
    """The provider all chats share and its HTTP client (they belong to one event loop)."""
    global _shared
    loop = asyncio.get_running_loop()
    if _shared is None or _shared[0] is not loop:
        client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5))
        _shared = (loop, OpenAIChatGPTProvider(credential_source=_Store(), http_client=client), client)
    return _shared[1], _shared[2]


def provider() -> OpenAIChatGPTProvider:
    return _connect()[0]


async def list_models() -> list[dict]:
    """The models of the plan as OpenAI lists them (`slug`, `display_name`, `context_window`)."""
    response = await _connect()[1].get(MODELS_URL, timeout=15)
    response.raise_for_status()
    return [m for m in response.json()["models"] if m.get("visibility") == "list"]


def start() -> str:
    """Begin a sign-in: the address to open in the browser."""
    global _flow
    row = AgentSettings.current() or AgentSettings()
    if not row.chatgpt_host_id:  # names this installation to OpenAI, for good
        row.chatgpt_host_id = uuid.uuid4().urn
        row.save()
    # Set when the last attempt got as far as registering, e.g. the plan was not allowed: ask again.
    client_id = _flow.client_id if _flow else None
    _flow = OpenAIChatGPTOAuthFlow(
        app_name=APP_NAME, host_id=row.chatgpt_host_id, client_id=client_id
    )
    return _flow.authorization_url(extra_params={"prompt": "consent"} if client_id else None)


async def finish(address: str) -> None:
    """Complete the sign-in with the address of the page the browser ended on."""
    global _flow, _shared
    flow = _flow
    if flow is None:
        raise SignInError("Start the sign-in again: this one is no longer open.")
    try:
        params = {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}
    except ValueError:
        params = {}
    if params.get("state") != flow.state:
        raise SignInError("This is not the address of the page that opened after this sign-in.")
    if not params.get("code"):
        raise SignInError("OpenAI did not allow the sign-in. Start again.")
    try:
        credentials = await flow.exchange_code(params["code"], client_id=params.get("client_id"))
    except Exception as e:  # noqa: BLE001 - rejected, unreachable, malformed: the way on is the same
        log.warning("ChatGPT sign-in failed: %s", type(e).__name__)
        raise SignInError("OpenAI did not accept the sign-in. Start again.") from None
    if not credentials.plan_usage_granted:
        raise SignInError("Start again and allow the use of your ChatGPT plan.")
    await sync_to_async(_save)(credentials, refreshed=False)
    _flow = _shared = None


async def sign_out() -> None:
    """Forget the credentials and revoke them at OpenAI (as far as it can be reached)."""
    global _flow, _shared

    @sync_to_async
    def forget() -> OpenAIChatGPTCredentials | None:
        with transaction.atomic():
            row = AgentSettings.objects.select_for_update().order_by("pk").first()
            data = row.get_api_key("chatgpt") if row else ""
            if not data:
                return None
            row.set_api_key("", "chatgpt")
            row.save()
            return OpenAIChatGPTCredentials(**json.loads(data))

    credentials = await forget()
    _flow = _shared = None
    if credentials is None:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            endpoint = (await client.get(DISCOVERY_URL)).json()["revocation_endpoint"]
            data = {"token": credentials.refresh_token, "token_type_hint": "refresh_token",
                    "client_id": credentials.client_id}
            (await client.post(endpoint, data=data)).raise_for_status()
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("Revoking the ChatGPT sign-in failed: %s", type(e).__name__)
