import asyncio

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from rest_framework.test import APIClient

from apps.inventory.models import Credential, Group, Host, Node
from apps.terminals.hub import hub

from .conftest import make_ssh_host, make_user, requires_ssh


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("op", password="pw")


@pytest.fixture
def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def two_groups(user):
    a, b = Group.objects.create(name="A"), Group.objects.create(name="B")
    Node.objects.create(group=a, name="Prod")
    Node.objects.create(group=b, name="Dev")
    return a, b


def test_filters_by_group(api, two_groups):
    a, _ = two_groups
    nodes = api.get(f"/api/inventory/nodes/?group={a.id}").json()
    assert [n["name"] for n in nodes] == ["Prod"]


def test_credential_requires_secret_and_valid_key(api, db):
    r = api.post("/api/inventory/credentials/", {"username": "u"}, format="json")
    assert r.status_code == 400 and "secret" in r.json()
    r = api.post(
        "/api/inventory/credentials/",
        {"username": "u", "auth_type": "key"},
        format="json",
    )
    assert r.status_code == 400 and "ssh_key" in r.json()


def test_one_login_serves_hosts_of_different_groups(api, user, two_groups):
    a, b = two_groups
    cred = Credential(username="root")
    cred.set_secret("x")
    cred.save()
    for group in (a, b):
        r = api.post(
            "/api/inventory/hosts/",
            {"group": group.id, "name": "h", "hostname": "h", "credential": cred.id},
            format="json",
        )
        assert r.status_code == 201, r.json()
    assert api.get(f"/api/inventory/credentials/{cred.id}/").json()["host_count"] == 2
    assert [c["id"] for c in api.get("/api/inventory/credentials/").json()] == [cred.id]


def test_duplicate_host_name_per_group_rejected(api, two_groups):
    a, _ = two_groups
    body = {"group": a.id, "name": "web", "hostname": "10.0.0.1"}
    assert api.post("/api/inventory/hosts/", body, format="json").status_code == 201
    assert api.post("/api/inventory/hosts/", body, format="json").status_code == 400


def test_address_change_resets_pinned_key_and_reset_action(api, two_groups):
    a, _ = two_groups
    host = Host.objects.create(group=a, name="h", hostname="1.1.1.1", host_key="ssh-ed25519 AAA")
    api.patch(f"/api/inventory/hosts/{host.id}/", {"notes": "x"}, format="json")
    host.refresh_from_db()
    assert host.host_key == "ssh-ed25519 AAA"  # unrelated change keeps the key
    api.patch(f"/api/inventory/hosts/{host.id}/", {"hostname": "2.2.2.2"}, format="json")
    host.refresh_from_db()
    assert host.host_key == ""
    host.host_key = "ssh-ed25519 BBB"
    host.save()
    r = api.post(f"/api/inventory/hosts/{host.id}/reset-host-key/")
    assert r.status_code == 200 and r.json()["host_key"] == ""


def test_web_links_of_a_host(api, two_groups):
    a, _ = two_groups
    body = {"group": a.id, "name": "zabbix", "hostname": "10.0.0.5",
            "web": [{"url": "http://zabbix/", "icon": "activity"}, {"url": "https://z.example.com"}]}
    host = api.post("/api/inventory/hosts/", body, format="json").json()
    links = [{"url": "http://zabbix/", "icon": "activity"},
             {"url": "https://z.example.com", "icon": "globe"}]
    assert host["web"] == links
    tree = api.get(f"/api/inventory/groups/{a.id}/tree/").json()
    assert tree["hosts"][0]["web"] == links

    # Another key of `extra` survives an edit of the links; an edit of something else keeps them.
    Host.objects.filter(pk=host["id"]).update(extra={"web": links, "other": 1})
    url = f"/api/inventory/hosts/{host['id']}/"
    assert api.patch(url, {"notes": "x"}, format="json").json()["web"] == links
    assert api.patch(url, {"web": []}, format="json").json()["web"] == []
    assert Host.objects.get(pk=host["id"]).extra == {"web": [], "other": 1}

    for bad in ("javascript:alert(1)", "zabbix.example.com", "http://"):
        r = api.patch(url, {"web": [{"url": bad}]}, format="json")
        assert r.status_code == 400, bad
    assert api.get("/api/inventory/hosts/").json()[0]["web"] == []


def test_bookmarks_are_one_list_replaced_as_a_whole(api, db):
    url = "/api/inventory/bookmarks/"
    assert api.get(url).json() == []
    rows = [{"name": "Zabbix", "url": "http://zabbix/"}, {"name": "Git", "url": "https://g.example"}]
    assert api.put(url, rows, format="json").json() == rows
    assert api.put(url, rows[::-1], format="json").status_code == 200
    assert api.get(url).json() == rows[::-1]
    for bad in ([{"name": "x", "url": "javascript:alert(1)"}], [{"url": "http://x/"}], {"a": 1}):
        assert api.put(url, bad, format="json").status_code == 400, bad
    assert api.get(url).json() == rows[::-1]
    assert APIClient().get(url).status_code == 403


def test_counts_for_delete_confirmation(api, two_groups):
    a, _ = two_groups
    Host.objects.create(group=a, name="h1", hostname="h1")
    data = api.get(f"/api/inventory/groups/{a.id}/").json()
    assert (data["host_count"], data["node_count"]) == (1, 1)


@requires_ssh
@pytest.mark.django_db(transaction=True)
async def test_test_connection_endpoint():
    user = await make_user()
    host = await make_ssh_host()
    client = AsyncClient()
    await client.aforce_login(user)
    r = await client.post(f"/api/inventory/hosts/{host.id}/test/")
    data = r.json()
    assert data["ok"] is True and data["message"] == "Connected" and data["pinned"] is True

    await sync_to_async(Host.objects.filter(pk=host.pk).update)(port=1)
    r = await client.post(f"/api/inventory/hosts/{host.id}/test/")
    assert r.json()["ok"] is False


@requires_ssh
@pytest.mark.django_db(transaction=True)
async def test_invalidate_keeps_open_session_and_reconnects_new_ones():
    host = await make_ssh_host()
    try:
        first = await hub.terminal("tab-1", str(host.id))
        hub.invalidate(host.id)
        second = await hub.terminal("tab-1", f"{host.id}:2")
        assert second.conn is not first.conn
        assert not first.conn.is_closed()  # still serving the first session
        await hub.close("tab-1", str(host.id))
        # closed once its last session ended
        await asyncio.wait_for(first.conn.wait_closed(), timeout=5)
        assert not second.conn.is_closed()
    finally:
        await hub.close_all()


def test_credential_hint_never_exposes_short_secret(api, db):
    def hint(secret, **extra):
        r = api.post(
            "/api/inventory/credentials/",
            {"username": "u", "secret": secret, **extra},
            format="json",
        )
        assert r.status_code == 201, r.json()
        assert secret not in r.content.decode()
        return r.json()["secret_hint"]

    assert hint("hunter2-long") == "h••••g"
    assert hint("short") == "••••"


@pytest.mark.parametrize("kind, field", [("hosts", "notes"), ("groups", "description")])
def test_a_form_does_not_overwrite_what_the_agent_wrote_meanwhile(api, two_groups, kind, field):
    a, _ = two_groups
    item = Host.objects.create(group=a, name="h", hostname="1.1.1.1") if kind == "hosts" else a
    url = f"/api/inventory/{kind}/{item.id}/"
    type(item).objects.filter(pk=item.pk).update(**{field: "by the agent"})
    r = api.patch(url, {field: "mine", f"{field}_was": ""}, format="json")
    assert r.status_code == 400 and "agent changed" in str(r.json()[field])
    assert api.patch(url, {"name": "renamed"}, format="json").json()[field] == "by the agent"
    r = api.patch(url, {field: "mine", f"{field}_was": "by the agent"}, format="json")
    assert r.status_code == 200 and r.json()[field] == "mine" and f"{field}_was" not in r.json()
