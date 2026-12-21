"""The ChatGPT sign-in: how it is completed, what is stored, and a run on the plan."""

import json
from types import SimpleNamespace as NS
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.agent import catalog, chatgpt, claude, providers
from apps.agent.models import AgentSession, AgentSettings

from .test_agent import post_chat, submit
from .test_providers import responses_answer
from .test_web import login

pytestmark = pytest.mark.django_db(transaction=True)

URL = "/api/agent/chatgpt/"
SCOPE = "openid chatgpt.tokens.use.direct"


def credentials(n: int = 1, scope: str = SCOPE) -> chatgpt.OpenAIChatGPTCredentials:
    return chatgpt.OpenAIChatGPTCredentials(
        client_id="oaiapp_1", access_token=f"access-{n}", refresh_token=f"refresh-{n}",
        id_token="id-secret", scope=scope,
    )


@pytest.fixture(autouse=True)
def openai(monkeypatch):
    """OpenAI's side: requests end here. An access token in `expired` is refused."""
    monkeypatch.setattr(chatgpt, "_flow", None)
    monkeypatch.setattr(chatgpt, "_shared", None)
    seen: list[httpx.Request] = []
    expired: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        if url == chatgpt.DISCOVERY_URL:
            return httpx.Response(200, json={"revocation_endpoint": "https://auth.openai.com/revoke"})
        if url == "https://auth.openai.com/revoke":
            return httpx.Response(200)
        if url.endswith("/oauth/token"):
            return httpx.Response(200, json={
                "access_token": "access-2", "refresh_token": "refresh-2", "scope": SCOPE})
        if request.headers["authorization"].removeprefix("Bearer ") in expired:
            return httpx.Response(401, json={"error": {"message": "expired"}})
        if url == chatgpt.MODELS_URL:
            return httpx.Response(200, json={"models": [
                {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list", "context_window": 500000},
                {"slug": "gpt-6.1-sol", "visibility": "list"},
                {"slug": "gpt-reserve", "visibility": "hide"}]})
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=responses_answer("Hello from the plan"))

    def client(**kwargs):
        return httpx.AsyncClient(**{"transport": httpx.MockTransport(handler), **kwargs})

    monkeypatch.setattr(chatgpt, "httpx", NS(
        AsyncClient=client, Timeout=httpx.Timeout, HTTPError=httpx.HTTPError))
    return seen, expired


@pytest.fixture
def api():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("op", password="pw"))
    return c


@pytest.fixture
def exchange(monkeypatch):
    calls: list = []
    answers = [credentials()]

    async def exchange_code(self, code, *, client_id=None):
        calls.append((code, client_id))
        self.client_id = client_id
        return answers.pop(0)

    monkeypatch.setattr(chatgpt.OpenAIChatGPTOAuthFlow, "exchange_code", exchange_code)
    return calls, answers


def begin(api) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(api.post(URL).json()["url"]).query).items()}


def back(state: str, rest: str = "code=c1&client_id=oaiapp_1") -> dict:
    return {"address": f" http://127.0.0.1:1455/auth/callback?{rest}&state={state}\n"}


def test_sign_in_is_stored_encrypted_and_no_token_comes_back(api, exchange):
    assert api.get(URL).json() == {"signed_in": False}
    asked = begin(api)
    assert asked["redirect_uri"].startswith("http://127.0.0.1:")
    r = api.put(URL, back(asked["state"]), format="json")
    assert r.json() == {"signed_in": True} == api.get(URL).json()
    assert exchange[0] == [("c1", "oaiapp_1")]
    row = AgentSettings.objects.get()
    assert "refresh-1" not in row.chatgpt_encrypted
    assert json.loads(row.get_api_key("chatgpt"))["refresh_token"] == "refresh-1"
    assert asked["ext_agent_host_id"] == row.chatgpt_host_id
    assert APIClient().get(URL).status_code == 403


def test_a_wrong_address_is_refused_and_the_sign_in_stays_open(api, exchange):
    assert api.put(URL, back("x"), format="json").status_code == 400  # none begun
    state = begin(api)["state"]
    for bad in (back("other"), {"address": "hello"}, {"address": None}, {}, {"address": "http://[x"}):
        assert api.put(URL, bad, format="json").status_code == 400
    assert api.put(URL, back(state, "error=access_denied"), format="json").status_code == 400
    assert exchange[0] == []
    assert api.put(URL, back(state), format="json").json() == {"signed_in": True}


def test_a_sign_in_without_the_plan_is_asked_again(api, exchange):
    exchange[1].insert(0, credentials(scope="openid"))
    r = api.put(URL, back(begin(api)["state"]), format="json")
    assert r.status_code == 400 and "plan" in r.json()["detail"]
    assert api.get(URL).json() == {"signed_in": False}
    again = begin(api)
    assert again["prompt"] == "consent" and again["client_id"] == "oaiapp_1"


def signed_in() -> None:
    chatgpt._save(credentials(), refreshed=False)


def test_sign_out_forgets_and_revokes(api, openai):
    signed_in()
    assert api.delete(URL).json() == {"signed_in": False}
    assert b"refresh-1" in openai[0][-1].content
    chatgpt._save(credentials(2), refreshed=True)  # a chat that was still running
    assert api.get(URL).json() == {"signed_in": False}
    assert api.delete(URL).status_code == 200


def test_catalog_lists_the_models_of_the_plan(api):
    signed_in()
    models = api.get("/api/agent/catalog/").json()["models"]
    assert [(m["id"], m["latest"]) for m in models] == [
        ("chatgpt:gpt-6.2-sol", True), ("chatgpt:gpt-6.1-sol", False)]
    assert models[0]["label"] == "GPT-6.2 Sol" and models[0]["context_window"] == 500000
    assert "high" in models[0]["efforts"] and "max" not in models[0]["efforts"]
    assert catalog.resolve("chatgpt:gpt-6.2-sol", "high") == ("chatgpt:gpt-6.2-sol", "high")


def test_without_a_sign_in_the_run_says_where_to_sign_in():
    with pytest.raises(claude.ModelAuthError, match="Settings"):
        providers.build_model("chatgpt:gpt-6.2-sol", AgentSettings())


async def test_a_run_on_the_plan_refreshes_an_expired_token(openai):
    seen, expired = openai
    client = await login("cg-1")
    await sync_to_async(signed_in)()
    await AgentSession.objects.filter(pk="cg-1").aupdate(model="chatgpt:gpt-6.2-sol", effort="low")
    expired.add("access-1")
    assert "Hello from the plan" in await post_chat(client, submit("cg-1", "hi"))
    assert [str(r.url).rsplit("/", 1)[1] for r in seen] == ["responses", "token", "responses"]
    body = json.loads(seen[-1].content)
    assert seen[-1].headers["authorization"] == "Bearer access-2"
    assert body["model"] == "gpt-6.2-sol" and body["store"] is False and body["stream"] is True
    assert body["reasoning"]["effort"] == "low" and body["context_management"]
    assert "web_search" in {t["type"] for t in body["tools"]}
    stored = await sync_to_async(chatgpt._stored)()
    assert stored.refresh_token == "refresh-2"
