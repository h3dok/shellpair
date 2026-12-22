import os
import time

import httpx2 as httpx
import pytest

from config import updates

REPO = "https://git.example.com/x/ShellPair"


def released(path: str):
    """httpx.head for a repository whose `releases/latest` redirects to `path`."""

    def head(url, **kwargs):
        assert url.endswith("/x/ShellPair/releases/latest")
        return httpx.Response(200, request=httpx.Request("HEAD", REPO + path))

    return head


@pytest.fixture
def folder(tmp_path, settings, monkeypatch):
    """The folder as install.sh leaves it, with v0.9.0 running and v0.10.0 released."""
    (tmp_path / "request").mkdir()
    (tmp_path / "button").touch()
    (tmp_path / "version").write_text("v0.9.0\n")
    settings.SHELLPAIR_UPDATE_DIR = tmp_path
    settings.SHELLPAIR_REPO_URL = "https://user:secret@git.example.com/x/ShellPair"
    monkeypatch.setattr(updates, "_latest", None)
    monkeypatch.setattr(updates, "_next_check", 0.0)

    monkeypatch.setattr(updates.httpx, "head", released("/releases/tag/v0.10.0"))
    return tmp_path


def test_requires_login(client, db):
    assert client.get("/api/update/").status_code == 403
    assert client.post("/api/update/").status_code == 403
    assert client.post("/api/update/check/").status_code == 403


def test_a_newer_release_is_offered(admin_client, folder):
    body = admin_client.get("/api/update/").json()
    assert (body["version"], body["available"], body["state"]) == ("v0.9.0", "v0.10.0", "idle")
    # The link has no login of the repository in it.
    assert body["release_url"] == "https://git.example.com/x/ShellPair/releases/tag/v0.10.0"


@pytest.mark.parametrize("version", ["v0.10.0", "v0.10.0-3-gabc1234", "v0.11.0", ""])
def test_nothing_to_offer(admin_client, folder, version):
    (folder / "version").write_text(version)
    assert admin_client.get("/api/update/").json()["available"] == ""
    assert admin_client.post("/api/update/").status_code == 409
    assert not (folder / "request" / "now").exists()


@pytest.mark.parametrize("path", ["/releases", "/releases/tag/v0.11.0-beta.1"])
def test_no_release_yet(admin_client, folder, monkeypatch, path):
    monkeypatch.setattr(updates.httpx, "head", released(path))
    assert admin_client.get("/api/update/").json()["available"] == ""


def test_a_failed_check_is_quiet_and_not_repeated_at_once(admin_client, folder, monkeypatch):
    calls = []

    def fail(url, **kwargs):
        calls.append(url)
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(updates.httpx, "head", fail)
    assert admin_client.get("/api/update/").json()["available"] == ""
    admin_client.get("/api/update/")
    assert len(calls) == 1


def test_a_check_on_demand_does_not_wait(admin_client, folder, monkeypatch):
    assert admin_client.get("/api/update/").json()["available"] == "v0.10.0"
    monkeypatch.setattr(updates.httpx, "head", released("/releases/tag/v0.12.0"))
    assert admin_client.get("/api/update/").json()["available"] == "v0.10.0"
    assert admin_client.post("/api/update/check/").json()["available"] == "v0.12.0"
    assert admin_client.get("/api/update/").json()["available"] == "v0.12.0"


def test_a_failed_check_on_demand_says_so(admin_client, folder, monkeypatch):
    admin_client.get("/api/update/")

    def fail(url, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(updates.httpx, "head", fail)
    assert admin_client.post("/api/update/check/").status_code == 502
    assert admin_client.get("/api/update/").json()["available"] == "v0.10.0"


def test_the_button_leaves_a_request(admin_client, folder):
    resp = admin_client.post("/api/update/")
    assert (resp.status_code, resp.json()["state"]) == (202, "running")
    assert (folder / "request" / "now").read_bytes() == b""


def test_no_button_without_systemd(admin_client, folder):
    (folder / "button").unlink()
    assert admin_client.get("/api/update/").json()["can_update"] is False
    assert admin_client.post("/api/update/").status_code == 409


def test_a_failed_update_shows_its_log_without_logins(admin_client, folder):
    (folder / "status").write_text("failed\n")
    (folder / "log").write_text("fatal: unable to access 'https://user:secret@git.example.com/x/'")
    body = admin_client.get("/api/update/").json()
    assert body["state"] == "failed"
    assert body["log"] == "fatal: unable to access 'https://git.example.com/x/'"


def test_an_update_cut_off_by_a_reboot_has_failed(admin_client, folder):
    (folder / "status").write_text("running\n")
    (folder / "log").write_text("building")
    assert admin_client.get("/api/update/").json()["state"] == "running"
    old = time.time() - updates.STUCK_AFTER - 1
    os.utime(folder / "log", (old, old))
    assert admin_client.get("/api/update/").json()["state"] == "failed"


def test_an_update_that_ends_during_the_answer_is_not_over_yet(admin_client, folder, monkeypatch):
    """The new backend asks for releases first: "old version, idle" would stop the page's polling."""
    (folder / "status").write_text("running\n")
    (folder / "log").write_text("health")

    def finish(url, **kwargs):
        (folder / "version").write_text("v0.10.0\n")
        (folder / "status").write_text("done\n")
        return released("/releases/tag/v0.10.0")(url)

    monkeypatch.setattr(updates.httpx, "head", finish)
    body = admin_client.get("/api/update/").json()
    assert (body["version"], body["state"]) == ("v0.9.0", "running")
    body = admin_client.get("/api/update/").json()
    assert (body["version"], body["state"]) == ("v0.10.0", "idle")
