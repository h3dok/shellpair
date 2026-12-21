import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

URL = "/api/agent/layouts/"
DATA = {"hosts": [1, 2], "terminals": ["1", "1:2"], "notes": ["runbook.md"]}


def client(username: str) -> APIClient:
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user(username, password="pw"))
    return c


def test_saving_under_the_same_name_replaces_the_layout():
    api = client("op")
    first = api.post(URL, {"name": "  Deploy   web ", "data": DATA}, format="json")
    assert first.status_code == 201
    assert first.json()["name"] == "Deploy web"

    again = api.post(URL, {"name": "Deploy web", "data": {"hosts": [3]}}, format="json")
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert api.post(URL, {"name": "Other", "data": DATA}, format="json").status_code == 201
    assert [(row["name"], row["data"]) for row in api.get(URL).json()] == [
        ("Deploy web", {"hosts": [3]}),
        ("Other", DATA),
    ]


def test_bad_layouts_are_refused():
    api = client("op")
    assert api.post(URL, {"name": "   ", "data": DATA}, format="json").status_code == 400
    assert api.post(URL, {"name": "x", "data": [1]}, format="json").status_code == 400
    big = {"notes": ["n" * 70_000]}
    assert api.post(URL, {"name": "x", "data": big}, format="json").status_code == 400
    assert api.put(f"{URL}1/", {"name": "x", "data": {}}, format="json").status_code == 405


def test_renaming_a_layout_never_replaces_another():
    api = client("op")
    web = api.post(URL, {"name": "Web", "data": DATA}, format="json").json()
    api.post(URL, {"name": "Db", "data": {}}, format="json")
    url = f"{URL}{web['id']}/"

    assert api.patch(url, {"name": "Db"}, format="json").status_code == 400
    assert api.patch(url, {"name": "   "}, format="json").status_code == 400
    assert api.patch(url, {"name": "Web"}, format="json").status_code == 200

    renamed = api.patch(url, {"name": " Web   servers "}, format="json")
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["data"]) == ("Web servers", DATA)
    assert [row["name"] for row in api.get(URL).json()] == ["Db", "Web servers"]
