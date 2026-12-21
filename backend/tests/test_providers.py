"""OpenAI and a local model server next to Claude: settings, the model list, what a run sends."""

import json
from types import SimpleNamespace as NS

import httpx2 as httpx
import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.agent import catalog, claude, providers
from apps.agent.models import AgentSession, AgentSettings

from .conftest import MODELS
from .test_agent import post_chat, submit
from .test_web import login, sse

pytestmark = pytest.mark.django_db(transaction=True)

KEY = "sk-proj-not-a-real-key-abcd"
LOCAL = "http://ollama:11434"


@pytest.fixture
def api():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("op", password="pw"))
    return c


def listing(monkeypatch, seen: list, models: list):
    class FakeOpenAI:
        def __init__(self, **kwargs):
            seen.append(kwargs)
            self.models = NS(list=lambda: models)

    monkeypatch.setattr(catalog, "OpenAI", FakeOpenAI)


def test_split_keeps_the_colon_of_an_ollama_tag():
    assert providers.split("local:qwen3:8b") == ("local", "qwen3:8b")
    assert providers.split("openai:gpt-5.5") == ("openai", "gpt-5.5")
    assert providers.split("claude-opus-5-5") == ("anthropic", "claude-opus-5-5")
    assert catalog.resolve("local:hf.co/org/m:Q4", "") == ("local:hf.co/org/m:Q4", None)


def test_local_address_gets_the_api_path():
    assert providers.local_base_url("http://h:11434/") == "http://h:11434/v1"
    assert providers.local_base_url("http://h:8080/api/v1") == "http://h:8080/api/v1"


def test_openai_key_is_kept_apart_from_the_anthropic_one(api):
    r = api.put("/api/agent/openai-key/", {"api_key": KEY}, format="json")
    assert r.json()["hint"] == "…abcd" and KEY not in r.content.decode()
    row = AgentSettings.objects.get()
    assert KEY not in row.openai_key_encrypted and row.get_api_key("openai") == KEY
    assert api.get("/api/agent/api-key/").json()["configured"] is False
    assert api.delete("/api/agent/openai-key/").json()["configured"] is False


def test_local_address_is_saved_checked_and_removed(api):
    url = "/api/agent/local-models/"
    assert api.get(url).json() == {"url": "", "key_hint": ""}
    assert api.put(url, {"url": f" {LOCAL} "}, format="json").json()["url"] == LOCAL
    for bad in ("ollama:11434", "ftp://x", "http://a b", None, 5):
        assert api.put(url, {"url": bad}, format="json").status_code == 400, bad
    assert api.put(url, {"url": ""}, format="json").json()["url"] == ""
    assert APIClient().get(url).status_code == 403


def test_the_server_key_is_optional_write_only_and_stays_with_its_address(api, monkeypatch):
    url = "/api/agent/local-models/"
    service = "https://openrouter.ai/api/v1"
    r = api.put(url, {"url": service, "api_key": KEY}, format="json")
    assert r.json() == {"url": service, "key_hint": "…abcd"} and KEY not in r.content.decode()
    row = AgentSettings.objects.get()
    assert KEY not in row.local_key_encrypted and row.get_api_key("local") == KEY
    seen: list = []
    listing(monkeypatch, seen, [NS(id="deepseek/deepseek-chat")])
    models = api.get("/api/agent/catalog/").json()["models"]
    assert models[0]["id"] == "local:deepseek/deepseek-chat"
    assert seen[0]["base_url"] == service and seen[0]["api_key"] == KEY

    assert api.put(url, {"url": service}, format="json").json()["key_hint"] == "…abcd"  # kept
    for bad in ("two words", 5, "x" * 513):
        assert api.put(url, {"url": service, "api_key": bad}, format="json").status_code == 400
    # Another address does not get the key.
    assert api.put(url, {"url": LOCAL}, format="json").json()["key_hint"] == ""
    api.put(url, {"url": LOCAL, "api_key": KEY}, format="json")
    assert api.put(url, {"url": LOCAL, "api_key": ""}, format="json").json()["key_hint"] == ""


def test_catalog_joins_the_providers_and_survives_one_that_is_down(api, monkeypatch):
    row = AgentSettings(local_url=LOCAL)
    row.set_api_key("sk-ant-test-key-0000000000")
    row.save()
    seen: list = []
    listing(monkeypatch, seen, [NS(id="qwen3:8b")])
    data = api.get("/api/agent/catalog/").json()
    assert [m["id"] for m in data["models"]] == [*(m["id"] for m in MODELS), "local:qwen3:8b"]
    assert seen[0]["base_url"] == f"{LOCAL}/v1"

    def down(url, key):
        raise catalog.OpenAIError("connection refused")

    monkeypatch.setattr(catalog, "fetch_local_models", down)
    data = api.get("/api/agent/catalog/?refresh=1").json()
    assert len(data["models"]) == len(MODELS) and LOCAL in data["error"]


def test_a_session_without_a_model_runs_what_the_picker_shows(api, monkeypatch):
    row = AgentSettings.objects.create(local_url=LOCAL)
    listing(monkeypatch, [], [NS(id="qwen3:8b")])
    data = api.get("/api/agent/catalog/").json()
    assert data["auth"] == {"configured": True}
    assert data["default"]["model"] == "local:qwen3:8b" == catalog.resolve("", "", row)[0]


def test_openai_list_has_only_chat_models_newest_of_a_family_first(monkeypatch):
    ids = ["gpt-5.5", "gpt-5.5-2026-04-23", "gpt-5.5-mini", "gpt-5.4", "o3", "gpt-4.1",
           "gpt-realtime-2", "gpt-5-search-api", "gpt-4o-transcribe", "text-embedding-3-large",
           "gpt-3.5-turbo", "gpt-image-2"]
    seen: list = []
    listing(monkeypatch, seen, [NS(id=i, created=100 - n) for n, i in enumerate(ids)])
    models = {m["id"]: m for m in catalog.fetch_openai_models(KEY)}
    assert list(models) == [f"openai:{i}" for i in ids[:6]]
    assert [i for i, m in models.items() if m["latest"]] == [
        "openai:gpt-5.5", "openai:gpt-5.5-mini", "openai:o3"]
    assert models["openai:o3"]["efforts"] == ["low", "medium", "high"]
    assert models["openai:gpt-4.1"]["efforts"] == []
    assert seen[0]["api_key"] == KEY and seen[0]["base_url"] == providers.OPENAI_URL


def test_a_provider_that_is_not_set_up_says_so():
    for model in ("openai:gpt-5.5", "local:qwen3:8b"):
        for row in (None, AgentSettings()):
            with pytest.raises(claude.ModelAuthError, match="Settings"):
                providers.build_model(model, row)


@pytest.fixture
def wire(monkeypatch):
    """Requests of the real model classes end here; the answers come from `answers` in turn."""
    seen: list = []
    answers: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=answers.pop(0)
        )

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(providers, "httpx", NS(AsyncClient=client, Timeout=httpx.Timeout))
    return seen, answers


@sync_to_async
def configure(session_id: str, model: str, effort: str = "") -> None:
    row = AgentSettings.current() or AgentSettings(local_url=LOCAL)
    row.set_api_key(KEY, "openai")
    row.save()
    AgentSession.objects.filter(pk=session_id).update(model=model, effort=effort)


def chat_answer(text: str) -> bytes:
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "qwen3:8b"}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
        {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def responses_answer(text: str) -> bytes:
    message = {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": text, "annotations": []}]}
    response = {"id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-5.5",
                "status": "completed", "output": [message], "parallel_tool_calls": True,
                "tool_choice": "auto", "tools": [],
                "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7,
                          "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 0}}}
    place = {"item_id": "msg_1", "output_index": 0, "content_index": 0}
    events = [
        {"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": {**message, "content": []}},
        {"type": "response.output_text.delta", **place, "delta": text, "logprobs": []},
        {"type": "response.output_text.done", **place, "text": text, "logprobs": []},
        {"type": "response.output_item.done", "output_index": 0, "item": message},
        {"type": "response.completed", "response": response},
    ]
    return sse([(e["type"], {**e, "sequence_number": n}) for n, e in enumerate(events)]).encode()


async def test_a_run_on_openai(wire):
    seen, answers = wire
    client = await login("oa-1")
    await configure("oa-1", "openai:gpt-5.5", "high")
    answers.append(responses_answer("Hello from GPT"))
    assert "Hello from GPT" in str(await post_chat(client, submit("oa-1", "hi")))
    url, headers, body = seen[0]
    assert url == "https://api.openai.com/v1/responses"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "gpt-5.5" and body["reasoning"]["effort"] == "high"
    assert body["store"] is False
    assert body["context_management"] == [{"type": "compaction", "compact_threshold": 100_000}]
    names = {t.get("name") or t["type"] for t in body["tools"]}
    assert {"run_command", "web_search"} <= names and "web_fetch" not in names


async def test_a_conversation_moves_from_openai_to_a_local_model(wire):
    seen, answers = wire
    client = await login("lo-1")
    await configure("lo-1", "openai:gpt-5.5")
    answers += [responses_answer("Hello from GPT"), chat_answer("Hello from Qwen")]
    await post_chat(client, submit("lo-1", "first"))
    await configure("lo-1", "local:qwen3:8b", "high")
    second = submit("lo-1", "second")
    second["messages"][0]["id"] = "u2"  # the same id would replace the first message
    assert "Hello from Qwen" in str(await post_chat(client, second))
    url, headers, body = seen[1]
    assert url == f"{LOCAL}/v1/chat/completions" and KEY not in str(headers)
    assert body["model"] == "qwen3:8b" and "reasoning_effort" not in body
    text = json.dumps(body["messages"])
    assert "Hello from GPT" in text and "second" in text
    assert "web_search" not in text and "run_command" in {t["function"]["name"] for t in body["tools"]}


async def test_a_run_on_a_service_with_a_key(wire):
    seen, answers = wire
    client = await login("or-1")

    @sync_to_async
    def setup():
        row = AgentSettings(local_url="https://openrouter.ai/api/v1")
        row.set_api_key(KEY, "local")
        row.save()
        AgentSession.objects.filter(pk="or-1").update(model="local:deepseek/deepseek-chat")

    await setup()
    answers.append(chat_answer("Hello from DeepSeek"))
    assert "Hello from DeepSeek" in await post_chat(client, submit("or-1", "hi"))
    url, headers, body = seen[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "deepseek/deepseek-chat"
    assert "web_search" not in json.dumps(body["messages"])
