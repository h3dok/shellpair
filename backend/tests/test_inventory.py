import time
from collections import deque

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.inventory.models import Credential, Group, Host, Node
from config import views

SECRET = "s3cr3t-password"


@pytest.fixture
def user():
    return get_user_model().objects.create_user("op", password="pw")


@pytest.fixture
def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def demo(user):
    group = Group.objects.create(name="Acme")
    folder = Node.objects.create(group=group, name="Prod")
    cred = Credential(username="root")
    cred.set_secret(SECRET)
    cred.save()
    web = Host.objects.create(group=group, node=folder, name="web-01", hostname="10.0.0.1",
                              credential=cred)
    misc = Host.objects.create(group=group, name="misc", hostname="10.0.0.2")
    return {"group": group, "folder": folder, "cred": cred, "web": web, "misc": misc}


@pytest.mark.django_db
def test_secret_is_encrypted_at_rest(demo):
    cred = Credential.objects.get(pk=demo["cred"].pk)
    assert SECRET not in cred.secret_encrypted
    assert cred.get_secret() == SECRET


@pytest.mark.django_db
def test_credential_api_never_returns_secret(api, demo):
    resp = api.get(f"/api/inventory/credentials/{demo['cred'].pk}/")
    assert resp.status_code == 200
    body = resp.content.decode()
    assert SECRET not in body
    assert "secret_encrypted" not in body
    assert resp.json()["has_secret"] is True


@pytest.mark.django_db
def test_credential_create_and_keep_secret_on_empty_update(api, demo):
    resp = api.post("/api/inventory/credentials/",
                    {"username": "u", "auth_type": "password", "secret": "abc"},
                    format="json")
    assert resp.status_code == 201, resp.json()
    assert "abc" not in resp.content.decode()
    pk = resp.json()["id"]
    api.patch(f"/api/inventory/credentials/{pk}/", {"username": "u2", "secret": ""}, format="json")
    cred = Credential.objects.get(pk=pk)
    assert (cred.username, cred.get_secret()) == ("u2", "abc")


@pytest.mark.django_db
def test_host_rejects_folder_from_other_group(api, demo):
    other = Group.objects.create(name="Other")
    resp = api.post("/api/inventory/hosts/",
                    {"group": other.pk, "node": demo["folder"].pk, "name": "x", "hostname": "x"},
                    format="json")
    assert resp.status_code == 400
    assert "node" in resp.json()


@pytest.mark.django_db
def test_group_tree_nests_folders_and_hosts(api, demo):
    sub = Node.objects.create(group=demo["group"], parent=demo["folder"], name="Web")
    Host.objects.create(group=demo["group"], node=sub, name="web-02", hostname="10.0.0.3")
    resp = api.get(f"/api/inventory/groups/{demo['group'].pk}/tree/")
    assert resp.status_code == 200
    [prod] = resp.json()["nodes"]
    assert prod["name"] == "Prod"
    assert [h["name"] for h in prod["hosts"]] == ["web-01"]
    assert [c["name"] for c in prod["children"]] == ["Web"]
    assert [h["name"] for h in prod["children"][0]["hosts"]] == ["web-02"]
    assert [h["name"] for h in resp.json()["hosts"]] == ["misc"]
    assert "credential" not in resp.content.decode()


def move(api, **body):
    return api.post("/api/inventory/tree/move/", body, format="json")


@pytest.mark.django_db
def test_move_host_into_folder_and_reorder(api, demo):
    g = demo["group"]
    other = Host.objects.create(group=g, node=demo["folder"], name="web-00", hostname="h", position=1)
    assert move(api, type="host", id=demo["misc"].pk, parent_id=demo["folder"].pk,
                before_id=demo["web"].pk).status_code == 204
    demo["misc"].refresh_from_db()
    assert demo["misc"].node_id == demo["folder"].pk
    names = [h.name for h in Host.objects.filter(node=demo["folder"])]
    assert names == ["misc", "web-01", "web-00"]
    assert other.group_id == g.pk


@pytest.mark.django_db
def test_move_folder_to_root_and_cycle_protection(api, demo):
    g = demo["group"]
    sub = Node.objects.create(group=g, parent=demo["folder"], name="Web")
    assert move(api, type="node", id=demo["folder"].pk, parent_id=sub.pk).status_code == 400
    assert move(api, type="node", id=demo["folder"].pk, parent_id=demo["folder"].pk).status_code == 400
    assert move(api, type="node", id=sub.pk, parent_id=None).status_code == 204
    sub.refresh_from_db()
    assert sub.parent_id is None


@pytest.mark.django_db
def test_move_rejects_other_group_and_bad_before(api, demo):
    other = Group.objects.create(name="Other")
    foreign = Node.objects.create(group=other, name="F")
    assert move(api, type="host", id=demo["misc"].pk, parent_id=foreign.pk).status_code == 400
    assert move(api, type="host", id=demo["misc"].pk, parent_id=demo["folder"].pk,
                before_id=demo["misc"].pk).status_code == 400


@pytest.mark.django_db
def test_move_host_to_another_group(api, demo):
    other = Group.objects.create(name="Other")
    Host.objects.create(group=other, name="first", hostname="h")
    web = demo["web"]
    assert move(api, type="host", id=web.pk, group_id=other.pk).status_code == 204
    web.refresh_from_db()
    assert (web.group_id, web.node_id, web.position) == (other.pk, None, 1)
    assert move(api, type="host", id=web.pk, group_id=0).status_code == 400


@pytest.mark.django_db
def test_move_folder_to_another_group_takes_everything_inside(api, demo):
    other = Group.objects.create(name="Other")
    sub = Node.objects.create(group=demo["group"], parent=demo["folder"], name="Web")
    deep = Host.objects.create(group=demo["group"], node=sub, name="deep", hostname="h")
    assert move(api, type="node", id=demo["folder"].pk, group_id=other.pk).status_code == 204
    tree = api.get(f"/api/inventory/groups/{other.pk}/tree/").json()
    [prod] = tree["nodes"]
    assert [h["name"] for h in prod["hosts"]] == ["web-01"]
    assert [h["id"] for h in prod["children"][0]["hosts"]] == [deep.pk]
    left = api.get(f"/api/inventory/groups/{demo['group'].pk}/tree/").json()
    assert left["nodes"] == [] and [h["name"] for h in left["hosts"]] == ["misc"]


@pytest.mark.django_db
def test_move_to_another_group_refuses_taken_names(api, demo):
    other = Group.objects.create(name="Other")
    taken = Host.objects.create(group=other, name="web-01", hostname="h")
    for kind, obj in (("host", demo["web"]), ("node", demo["folder"])):
        r = move(api, type=kind, id=obj.pk, group_id=other.pk)
        assert r.status_code == 400 and "web-01" in r.json()["detail"]
    taken.delete()
    # A folder of the same name: refused too, and nothing inside has moved.
    Node.objects.create(group=other, name="Prod")
    assert move(api, type="node", id=demo["folder"].pk, group_id=other.pk).status_code == 400
    demo["web"].refresh_from_db()
    assert demo["web"].group_id == demo["group"].pk


@pytest.mark.django_db
def test_node_api_create_rename_and_delete_counts(api, demo):
    g = demo["group"]
    r = api.post("/api/inventory/nodes/", {"group": g.pk, "parent": demo["folder"].pk, "name": "Sub"},
                 format="json")
    assert r.status_code == 201, r.json()
    sub = r.json()["id"]
    assert api.post("/api/inventory/nodes/", {"group": g.pk, "parent": demo["folder"].pk,
                                              "name": "Sub"}, format="json").status_code == 400
    assert api.patch(f"/api/inventory/nodes/{sub}/", {"name": "Sub2"}, format="json").status_code == 200
    assert api.patch(f"/api/inventory/nodes/{sub}/", {"parent": None}, format="json").status_code == 400
    data = api.get(f"/api/inventory/nodes/{demo['folder'].pk}/").json()
    assert (data["host_count"], data["node_count"]) == (1, 1)
    assert api.delete(f"/api/inventory/nodes/{demo['folder'].pk}/").status_code == 204
    assert not Host.objects.filter(pk=demo["web"].pk).exists()


@pytest.mark.django_db
def test_new_host_is_appended_to_its_folder(api, demo):
    r = api.post("/api/inventory/hosts/", {"group": demo["group"].pk, "node": demo["folder"].pk,
                                           "name": "z", "hostname": "z"}, format="json")
    assert r.status_code == 201
    assert r.json()["position"] == demo["web"].position + 1


@pytest.mark.django_db
def test_inventory_requires_auth():
    assert APIClient().get("/api/inventory/groups/").status_code == 403


@pytest.mark.django_db
def test_login_logout_flow():
    get_user_model().objects.create_user("op", password="pw")
    c = APIClient()
    assert c.post("/api/auth/login/", {"username": "op", "password": "bad"}).status_code == 400
    assert c.post("/api/auth/login/", {"username": "op", "password": "pw"}).json()["username"] == "op"
    assert c.get("/api/auth/me/").status_code == 200
    c.post("/api/auth/logout/")
    assert c.get("/api/auth/me/").status_code == 403


@pytest.mark.django_db
def test_sign_in_stops_after_too_many_failures(monkeypatch):
    monkeypatch.setattr(views, "_failures", deque())
    get_user_model().objects.create_user("op", password="pw")
    c = APIClient()
    for _ in range(views.LOGIN_MAX_FAILS):
        assert c.post("/api/auth/login/", {"username": "op", "password": "bad"}).status_code == 400
    # Now even the right password waits: guessing stays slow.
    locked = c.post("/api/auth/login/", {"username": "op", "password": "pw"})
    assert locked.status_code == 429 and "Try again" in locked.json()["detail"]
    assert int(locked["Retry-After"]) > 0
    # The oldest failure ages out: sign-in is open again.
    views._failures[0] = time.monotonic() - views.LOGIN_WINDOW - 1
    assert c.post("/api/auth/login/", {"username": "op", "password": "pw"}).status_code == 200


@pytest.mark.django_db
def test_setup_creates_first_user_once():
    c = APIClient()
    assert c.get("/api/auth/setup/").json() == {"needs_setup": True}
    weak = c.post("/api/auth/setup/", {"username": "admin", "password": "123"})
    assert weak.status_code == 400
    ok = c.post("/api/auth/setup/", {"username": "admin", "password": "s3cret-Pass-phrase"})
    assert ok.status_code == 201
    assert get_user_model().objects.get(username="admin").is_superuser
    assert c.get("/api/auth/me/").json()["username"] == "admin"  # logged in right away
    assert c.get("/api/auth/setup/").json() == {"needs_setup": False}
    again = APIClient().post("/api/auth/setup/", {"username": "x", "password": "s3cret-Pass-phrase"})
    assert again.status_code == 404
    assert get_user_model().objects.count() == 1
