"""Claude is reached with the user's own API key, stored encrypted and never returned."""

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from pydantic_ai.models.anthropic import AnthropicModel
from rest_framework.test import APIClient

from apps.agent import claude
from apps.agent.models import AgentSession, AgentSettings

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.stored_api_key]

KEY = "sk-ant-api03-not-a-real-key-wxyz"
URL = "/api/agent/api-key/"


@pytest.fixture
def user():
    return get_user_model().objects.create_user("op", password="pw")


@pytest.fixture
def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


def test_no_key_by_default(api):
    assert api.get(URL).json() == {"configured": False, "hint": "", "updated_at": None}
    data = api.get("/api/agent/catalog/").json()
    assert data["auth"] == {"configured": False} and data["models"] == []  # nothing to list with


def test_key_is_saved_encrypted_and_only_a_hint_comes_back(api, user):
    r = api.put(URL, {"api_key": f"  {KEY}\n"}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["configured"] is True and r.json()["hint"] == "…wxyz"
    assert KEY not in r.content.decode() and KEY not in api.get(URL).content.decode()
    row = AgentSettings.objects.get()
    assert KEY not in row.api_key_encrypted and row.get_api_key() == KEY  # stripped, encrypted
    assert api.get("/api/agent/catalog/").json()["auth"] == {"configured": True}


def test_key_can_be_replaced_and_removed(api, user):
    api.put(URL, {"api_key": KEY}, format="json")
    assert api.put(URL, {"api_key": "sk-ant-api03-another-key-0000"}, format="json").json()[
        "hint"] == "…0000"
    assert AgentSettings.objects.filter().count() == 1
    assert api.delete(URL).json() == {"configured": False, "hint": "", "updated_at": None}
    assert AgentSettings.objects.get().get_api_key() == ""
    assert api.delete(URL).status_code == 200  # removing twice is fine


@pytest.mark.parametrize("bad", ["", "   ", "two words", None, 42, "x" * 513])
def test_invalid_key_is_rejected(api, bad):
    r = api.put(URL, {"api_key": bad}, format="json")
    assert r.status_code == 400 and "api_key" in r.json()
    assert not AgentSettings.objects.exists()


def test_a_short_key_is_fully_masked(api):
    assert api.put(URL, {"api_key": "short-key"}, format="json").json()["hint"] == "••••"


def test_api_key_endpoint_needs_a_login():
    assert APIClient().get(URL).status_code == 403
    assert APIClient().put(URL, {"api_key": KEY}, format="json").status_code == 403


def test_model_uses_the_given_key_and_ignores_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "env-token")
    with pytest.raises(claude.ModelAuthError, match="Settings"):
        claude.build_model("anthropic:claude-sonnet-5-5", "")

    model = claude.build_model("anthropic:claude-opus-5-5", KEY)
    assert isinstance(model, AnthropicModel) and model.model_name == "claude-opus-5-5"
    assert model.client.api_key == KEY and model.client.auth_token is None


async def test_chat_without_a_key_tells_the_operator_where_to_add_it(user, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")  # a key in the environment is not used
    await AgentSession.objects.acreate(id="s1")
    client = AsyncClient()
    await client.aforce_login(user)
    body = {
        "trigger": "submit-message", "id": "s1",
        "messages": [{"id": "m1", "role": "user", "parts": [{"type": "text", "text": "hi"}]}],
    }
    r = await client.post("/api/agent/chat/", body, content_type="application/json")
    assert r.status_code == 503
    assert "Settings" in r.json()["detail"]


def test_request_shape_keeps_ids_and_types_but_no_text():
    body = {
        "model": "m", "tools": [{}, {}], "system": [{"type": "text", "text": "secret prompt"}],
        "messages": [
            {"role": "user", "content": "hello secret"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_1", "name": "x", "input": {"k": "v"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "out"}]},
        ],
    }
    shape = claude.request_shape(body)
    assert shape["tools"] == 2 and shape["system_blocks"] == 1
    assert shape["messages"][1] == ["assistant", [("tool_use", "toolu_1")]]
    assert shape["messages"][2] == ["user", [("tool_result", "toolu_1")]]
    assert "secret" not in str(shape) and "out" not in str(shape["messages"][2])
