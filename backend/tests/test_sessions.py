import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.agent.models import AgentSession, AgentSettings
from apps.inventory.models import Group, Host

from .conftest import MODELS

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return get_user_model().objects.create_user("op", password="pw")


@pytest.fixture
def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def hosts(user):
    group = Group.objects.create(name="Acme")
    return (
        Host.objects.create(group=group, name="web-01", hostname="h1"),
        Host.objects.create(group=group, name="db-01", hostname="h2"),
    )


def create(api, session_id, host_ids=(), **extra):
    return api.post(
        "/api/agent/sessions/", {"id": session_id, "host_ids": list(host_ids), **extra}, format="json"
    )


def test_create_is_idempotent_and_returns_hosts(api, hosts):
    web, _ = hosts
    r = create(api, "s1", [web.id])
    assert r.status_code == 201, r.json()
    assert (r.json()["host_ids"], r.json()["host_names"]) == ([web.id], ["web-01"])
    assert create(api, "s1", [web.id]).status_code == 200
    assert AgentSession.objects.count() == 1


def test_a_session_takes_hosts_of_any_group(api, hosts, user):
    web, _ = hosts
    other = Group.objects.create(name="Other")
    far = Host.objects.create(group=other, name="far-01", hostname="h3")
    r = create(api, "s1", [web.id, far.id], group=other.id)
    assert r.status_code == 201 and set(r.json()["host_ids"]) == {web.id, far.id}


def test_patch_changes_hosts_and_title(api, hosts):
    web, db = hosts
    create(api, "s1", [web.id], group=web.group_id)
    r = api.patch("/api/agent/sessions/s1/", {"host_ids": [web.id, db.id], "title": "Nginx"},
                  format="json")
    assert r.status_code == 200, r.json()
    assert sorted(r.json()["host_ids"]) == sorted([web.id, db.id])
    assert AgentSession.objects.get(pk="s1").title == "Nginx"


def test_the_layout_is_saved_with_the_session_and_only_the_session_returns_it(api):
    create(api, "s1")
    layout = {"terminals": ["7", "7:2"], "sftpOpen": True, "agentOpen": True}
    assert api.patch("/api/agent/sessions/s1/", {"layout": layout}, format="json").status_code == 200
    assert api.get("/api/agent/sessions/s1/").json()["layout"] == layout
    # The history list has every session: it does not carry their layouts.
    assert "layout" not in api.get("/api/agent/sessions/").json()[0]


def test_bad_layouts_are_refused(api):
    create(api, "s1")
    for bad in ([1], "x", {"big": "x" * 70_000}):
        assert api.patch("/api/agent/sessions/s1/", {"layout": bad}, format="json").status_code == 400


def test_history_search_and_filters(api, user, hosts):
    web, db = hosts
    nginx = AgentSession.objects.create(id="a", title="Setup", group=web.group)
    nginx.hosts.set([web])
    nginx.set_messages([{"role": "user", "parts": [{"type": "text", "text": "configure nginx"}]}])
    nginx.save()
    pg = AgentSession.objects.create(id="b", title="Postgres replica")
    pg.hosts.set([db])
    pg.set_messages([{"role": "user", "parts": [{"type": "text", "text": "tune wal"}]}])
    pg.save()
    AgentSession.objects.create(id="empty")

    def ids(query):
        return sorted(s["id"] for s in api.get(f"/api/agent/sessions/?{query}").json())

    assert ids("q=nginx") == ["a"]  # conversation text
    assert ids("q=replica") == ["b"]  # title
    assert ids("q=db-01") == ["b"]  # host name
    assert ids(f"host={web.id}") == ["a"]
    assert ids(f"group={web.group_id}") == ["a"]
    assert ids("has_messages=1") == ["a", "b"]
    assert ids("") == ["a", "b", "empty"]


def test_the_list_is_paged_when_a_limit_is_asked(api, user):
    for session_id in ("a", "b", "c"):
        AgentSession.objects.create(id=session_id)

    def page(offset):
        data = api.get(f"/api/agent/sessions/?limit=2&offset={offset}").json()
        return [s["id"] for s in data["results"]], bool(data["next"])

    assert page(0) == (["c", "b"], True)  # the newest first
    assert page(2) == (["a"], False)


def test_detail_returns_messages_and_delete(api, user):
    s = AgentSession.objects.create(id="a")
    s.set_messages([{"role": "user", "parts": [{"type": "text", "text": "hi"}]}])
    s.save()
    detail = api.get("/api/agent/sessions/a/").json()
    assert detail["ui_messages"][0]["role"] == "user" and detail["message_count"] == 1
    assert "ui_messages" not in api.get("/api/agent/sessions/").json()[0]
    assert api.delete("/api/agent/sessions/a/").status_code == 204


def test_only_if_empty_delete_keeps_conversations(api, user):
    full = AgentSession.objects.create(id="full")
    full.set_messages([{"role": "user", "parts": [{"type": "text", "text": "hi"}]}])
    full.save()
    AgentSession.objects.create(id="empty")
    assert api.delete("/api/agent/sessions/full/?only_if_empty=1").status_code == 204
    assert api.delete("/api/agent/sessions/empty/?only_if_empty=1").status_code == 204
    assert list(AgentSession.objects.values_list("id", flat=True)) == ["full"]


def save_key(user, key="sk-ant-api03-not-a-real-key-wxyz"):
    row, _ = AgentSettings.objects.get_or_create()
    row.set_api_key(key)
    row.save()


def test_catalog_lists_the_models_of_the_users_key(api, user):
    save_key(user)
    data = api.get("/api/agent/catalog/").json()
    assert data["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert [m["id"] for m in data["models"]] == [m["id"] for m in MODELS]
    assert data["models"][1] == MODELS[1]  # id, label and the efforts the model supports
    # Nothing picked yet: a Sonnet, with the model's own effort.
    assert data["default"] == {"model": "claude-sonnet-5-5", "effort": ""}
    assert data["error"] == "" and "providers" not in data


def test_model_list_is_cached_for_a_day_and_refreshed_on_demand(api, user, monkeypatch):
    from apps.agent import catalog

    calls = []
    monkeypatch.setattr(
        catalog, "fetch_models", lambda key: calls.append(key) or [{"id": "m", "label": "M", "efforts": []}]
    )
    save_key(user, "key-one-0000000000000000")
    for _ in range(3):
        assert [m["id"] for m in api.get("/api/agent/catalog/").json()["models"]] == ["m"]
    assert calls == ["key-one-0000000000000000"] and catalog.MODELS_TTL == 24 * 60 * 60
    api.get("/api/agent/catalog/?refresh=1")
    assert len(calls) == 2
    # A new key may see other models: the cache is dropped with it.
    api.put("/api/agent/api-key/", {"api_key": "key-two-0000000000000000"}, format="json")
    api.get("/api/agent/catalog/")
    assert calls[-1] == "key-two-0000000000000000" and len(calls) == 3


def test_model_list_failure_is_reported_and_not_cached(api, user, monkeypatch):
    import httpx2 as httpx
    from anthropic import APIConnectionError, AuthenticationError

    from apps.agent import catalog

    save_key(user)
    request = httpx.Request("GET", "https://api.anthropic.com/v1/models")

    def rejected(key):
        raise AuthenticationError("bad key", response=httpx.Response(401, request=request), body=None)

    def offline(key):
        raise APIConnectionError(request=request)

    monkeypatch.setattr(catalog, "fetch_models", rejected)
    data = api.get("/api/agent/catalog/").json()
    assert data["models"] == [] and "rejected" in data["error"]
    assert data["default"]["model"] == catalog.FALLBACK_MODEL
    monkeypatch.setattr(catalog, "fetch_models", offline)
    assert "could not be loaded" in api.get("/api/agent/catalog/").json()["error"]
    monkeypatch.setattr(catalog, "fetch_models", lambda key: [dict(m) for m in MODELS])
    assert len(api.get("/api/agent/catalog/").json()["models"]) == 3  # works again at once


@pytest.mark.real_model_list
def test_only_the_newest_of_a_family_is_latest(monkeypatch):
    from types import SimpleNamespace as NS

    from apps.agent import catalog

    ids = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-sonnet-4-5-20250929",
           "claude-opus-4-1-20250805", "claude-3-5-haiku-20241022"]
    listed = [NS(id=i, display_name=i, lifecycle="active", capabilities=None, max_input_tokens=None)
              for i in ids]
    monkeypatch.setattr(
        catalog, "Anthropic", lambda **kw: NS(models=NS(list=lambda **k: listed))
    )
    latest = {m["id"]: m["latest"] for m in catalog.fetch_models("k")}
    assert latest == {"claude-opus-5-5": True, "claude-sonnet-5-5": True,
                      "claude-sonnet-4-5-20250929": False, "claude-opus-4-1-20250805": False,
                      "claude-3-5-haiku-20241022": True}


@pytest.mark.real_model_list
def test_fetch_models_reads_the_anthropic_list(monkeypatch):
    from types import SimpleNamespace as NS

    from apps.agent import catalog

    def info(model_id, lifecycle="active", effort=None, window=None):
        return NS(id=model_id, display_name=model_id.title(), lifecycle=lifecycle,
                  capabilities=NS(effort=effort) if effort else None, max_input_tokens=window)

    yes, no = NS(supported=True), NS(supported=False)
    listed = [
        info("new", effort=NS(supported=True, low=yes, medium=yes, high=yes, xhigh=None, max=no),
             window=1_000_000),
        info("plain", effort=NS(supported=False, low=no, medium=no, high=no, xhigh=None, max=no)),
        info("old", lifecycle="deprecated"),
        info("gone", lifecycle="retired"),
    ]
    seen = {}

    class FakeAnthropic:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.models = NS(list=lambda **kw: listed)

    monkeypatch.setattr(catalog, "Anthropic", FakeAnthropic)
    assert catalog.fetch_models("the-key") == [
        {"id": "new", "label": "New", "efforts": ["low", "medium", "high"], "latest": True,
         "context_window": 1_000_000},
        {"id": "plain", "label": "Plain", "efforts": [], "latest": True, "context_window": None},
        {"id": "old", "label": "Old", "efforts": [], "latest": True, "context_window": None},
    ]
    assert seen["api_key"] == "the-key"


def test_newest_model_of_each_family_is_marked_latest():
    from apps.agent.catalog import model_family

    assert model_family("claude-sonnet-4-5-20250929") == "sonnet"
    assert model_family("claude-3-5-sonnet-20241022") == "sonnet"
    assert model_family("claude-opus-5-5") == "opus"
    assert model_family("claude-haiku-5-5-latest") == "haiku"


def test_session_model_choice_is_validated_and_saved(api):
    create(api, "s1")
    ok = api.patch("/api/agent/sessions/s1/", {"model": "claude-opus-5-5", "effort": "xhigh"},
                   format="json")
    assert ok.status_code == 200, ok.json()
    assert (ok.json()["model"], ok.json()["effort"]) == ("claude-opus-5-5", "xhigh")
    assert "provider" not in ok.json()
    for bad in ({"model": "not a model"}, {"model": "x" * 201}, {"effort": "extreme"}):
        r = api.patch("/api/agent/sessions/s1/", bad, format="json")
        assert r.status_code == 400, bad


def test_the_last_choice_is_remembered_for_the_next_session(api, user):
    assert (create(api, "s1").json()["model"], create(api, "s1").json()["effort"]) == ("", "")
    api.patch("/api/agent/sessions/s1/", {"model": "claude-opus-5-5", "effort": "xhigh"}, format="json")
    second = create(api, "s2").json()
    assert (second["model"], second["effort"]) == ("claude-opus-5-5", "xhigh")
    assert api.get("/api/agent/catalog/").json()["default"] == {
        "model": "claude-opus-5-5", "effort": "xhigh"}

    # Changing only the effort keeps the model; "" means the model's own default.
    api.patch("/api/agent/sessions/s2/", {"effort": ""}, format="json")
    third = create(api, "s3").json()
    assert (third["model"], third["effort"]) == ("claude-opus-5-5", "")
    # Renaming a session or changing its hosts is not a model choice.
    api.patch("/api/agent/sessions/s1/", {"title": "old one"}, format="json")
    assert create(api, "s4").json()["effort"] == ""
    # A session that names its model keeps it.
    assert create(api, "s5", model="claude-haiku-5-5").json()["model"] == "claude-haiku-5-5"


def test_resolve_uses_the_session_choice_then_the_last_one_then_the_fallback(user):
    from apps.agent import catalog

    assert catalog.resolve("", "") == ("anthropic:claude-sonnet-5-5", None)
    assert catalog.resolve("claude-opus-5-5", "max") == ("anthropic:claude-opus-5-5", "max")
    assert catalog.resolve("claude-opus-5-5", "bogus") == ("anthropic:claude-opus-5-5", None)
    row = AgentSettings(model="claude-haiku-5-5", effort="low")
    assert catalog.resolve("", "", row) == ("anthropic:claude-haiku-5-5", "low")  # an old session
    assert catalog.resolve("claude-opus-5-5", "", row) == ("anthropic:claude-opus-5-5", None)
