"""File browser API against an in-process asyncssh SFTP server (no docker needed)."""

import json
import os

import asyncssh
import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import AsyncClient

from apps.inventory.models import Credential, Group, Host
from apps.terminals.hub import hub

pytestmark = pytest.mark.django_db(transaction=True)


class _Server(asyncssh.SSHServer):
    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return (username, password) == ("shellpair", "shellpair")


@pytest.fixture
async def root(tmp_path):
    """Directory served over SFTP (chrooted); returns (server_dir, port)."""
    served = tmp_path / "srv"
    served.mkdir()
    server = await asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=_Server,
        server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
        sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=os.fsencode(served)),
    )
    yield served, server.sockets[0].getsockname()[1]
    await hub.close_all()  # before the server: wait_closed() waits for open connections
    server.close()
    await server.wait_closed()


@sync_to_async
def _make_host(port: int, username: str = "op"):
    user = get_user_model().objects.create_user(username, password="pw")
    group = Group.objects.create(name="Dev")
    cred = Credential(username="shellpair")
    cred.set_secret("shellpair")
    cred.save()
    host = Host.objects.create(
        group=group, name="local", hostname="127.0.0.1", port=port, credential=cred
    )
    return user, host


@pytest.fixture
async def browser(root):
    """The login directory is the server root; /home holds the files, the rest is outside it."""
    served, port = root
    home = served / "home"
    home.mkdir()
    (served / "secret.txt").write_text("top secret")
    (served / "outside").mkdir()
    (home / "etc").mkdir()
    (home / "etc" / "motd").write_text("hello\nworld\n")
    (home / "readme.txt").write_text("top level")
    (home / "blob.bin").write_bytes(b"\x00\x01\x02" * 100)
    (home / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (home / "link-to-etc").symlink_to("etc")
    (home / "link-out").symlink_to("../outside")
    (home / "link-secret").symlink_to("../secret.txt")
    user, host = await _make_host(port)
    client = AsyncClient()
    await client.aforce_login(user)
    return client, host, home


def url(name: str, host) -> str:
    return f"/api/sftp/hosts/{host.id}/{name}/"


async def test_list_login_directory_folders_first(browser):
    client, host, _ = browser
    resp = await client.get(url("list", host))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["path"] == "/" and body["parent"] is None
    assert {e["name"]: e["type"] for e in body["entries"]} == {
        "home": "dir", "outside": "dir", "secret.txt": "file",
    }
    home = (await client.get(url("list", host), {"path": "/home"})).json()
    assert home["parent"] == "/"
    kinds = {e["name"]: e["type"] for e in home["entries"]}
    assert kinds == {
        "etc": "dir",
        "link-to-etc": "dir",  # a link to a directory behaves like one
        "link-out": "dir",  # also when it leads out of /home
        "link-secret": "file",
        "blob.bin": "file",
        "pic.png": "file",
        "readme.txt": "file",
    }
    assert [e["name"] for e in home["entries"][:3]] == ["etc", "link-out", "link-to-etc"]


async def test_list_subdirectory_and_missing(browser):
    client, host, _ = browser
    body = (await client.get(url("list", host), {"path": "/home/etc"})).json()
    assert body["parent"] == "/home"
    assert [(e["name"], e["path"], e["size"]) for e in body["entries"]] == [
        ("motd", "/home/etc/motd", 12)
    ]
    assert (await client.get(url("list", host), {"path": "/home/nope"})).status_code == 404
    assert (await client.get(url("list", host), {"path": "/home/readme.txt"})).status_code == 400


async def test_the_whole_file_system_is_reachable(browser):
    client, host, home = browser
    up = (await client.get(url("list", host), {"path": "/home/.."})).json()
    assert up["path"] == "/" and up["parent"] is None
    via_link = (await client.get(url("list", host), {"path": "/home/link-out"})).json()
    assert via_link["path"] == "/outside"
    secret = await client.get(url("read", host), {"path": "/secret.txt"})
    assert secret.json()["content"] == "top secret"
    dl = await client.get(url("download", host), {"path": "/home/../secret.txt"})
    assert b"".join([c async for c in dl.streaming_content]) == b"top secret"
    resp = await client.post(
        url("upload", host) + "?path=/outside", {"file": SimpleUploadedFile("x.txt", b"x")}
    )
    assert resp.status_code == 200
    assert (home.parent / "outside" / "x.txt").read_bytes() == b"x"


async def test_read_text_binary_and_image(browser):
    client, host, _ = browser
    text = (await client.get(url("read", host), {"path": "/home/etc/motd"})).json()
    assert text == {
        "kind": "text", "size": 12, "name": "motd", "truncated": False,
        "content": "hello\nworld\n", "limit": 8 * 1024 * 1024, "editable": True,
        "revision": text["revision"],
    }
    assert text["revision"].startswith("h")
    blob = await client.get(url("read", host), {"path": "/home/blob.bin"})
    assert blob.json()["kind"] == "binary"
    pic = await client.get(url("read", host), {"path": "/home/pic.png"})
    assert pic.json()["kind"] == "image"
    assert (await client.get(url("read", host), {"path": "/home/etc"})).status_code == 400


async def test_read_truncates_large_text(browser, monkeypatch):
    client, host, home = browser
    monkeypatch.setattr("apps.terminals.sftp.PREVIEW_LIMIT", 10)
    (home / "big.log").write_text("x" * 50)
    body = (await client.get(url("read", host), {"path": "/home/big.log"})).json()
    assert body["truncated"] is True and body["content"] == "x" * 10 and body["size"] == 50


async def test_image_over_the_preview_limit_is_not_shown(browser, monkeypatch):
    client, host, _ = browser
    monkeypatch.setattr("apps.terminals.sftp.PREVIEW_LIMIT", 4)
    body = (await client.get(url("read", host), {"path": "/home/pic.png"})).json()
    assert body["kind"] == "large" and body["limit"] == 4


async def test_download_streams_file(browser):
    client, host, home = browser
    payload = os.urandom(300_000)
    (home / "data.bin").write_bytes(payload)
    resp = await client.get(url("download", host), {"path": "/home/data.bin"})
    assert resp.status_code == 200
    body = b"".join([chunk async for chunk in resp.streaming_content])
    assert body == payload
    assert resp["Content-Length"] == str(len(payload))
    assert resp["Content-Disposition"].startswith("attachment")
    assert (await client.get(url("download", host), {"path": "/home/missing"})).status_code == 404
    assert (await client.get(url("download", host), {"path": "/home/etc"})).status_code == 400


async def test_download_inline_only_for_images(browser):
    client, host, _ = browser
    img = await client.get(url("download", host), {"path": "/home/pic.png", "inline": "1"})
    assert img["Content-Type"] == "image/png" and img["Content-Disposition"].startswith("inline")
    _ = [c async for c in img.streaming_content]
    txt = await client.get(url("download", host), {"path": "/home/readme.txt", "inline": "1"})
    assert txt["Content-Disposition"].startswith("attachment")
    _ = [c async for c in txt.streaming_content]


async def test_upload_writes_files_and_refuses_overwrite(browser):
    client, host, home = browser
    first = SimpleUploadedFile("up.txt", b"v1")
    resp = await client.post(url("upload", host) + "?path=/home/etc", {"file": first})
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"uploaded": ["up.txt"], "path": "/home/etc"}
    assert (home / "etc" / "up.txt").read_bytes() == b"v1"

    again = SimpleUploadedFile("up.txt", b"v2")
    resp = await client.post(url("upload", host) + "?path=/home/etc", {"file": again})
    assert resp.status_code == 409 and resp.json()["exists"] == ["up.txt"]
    assert (home / "etc" / "up.txt").read_bytes() == b"v1"

    third = SimpleUploadedFile("up.txt", b"v3")
    resp = await client.post(url("upload", host) + "?path=/home/etc&overwrite=1", {"file": third})
    assert resp.status_code == 200
    assert (home / "etc" / "up.txt").read_bytes() == b"v3"


async def test_upload_never_escapes_the_target_directory(browser):
    client, host, home = browser
    sneaky = SimpleUploadedFile("../../evil.txt", b"x")
    resp = await client.post(url("upload", host) + "?path=/home/etc", {"file": sneaky})
    assert resp.status_code == 200
    assert (home / "etc" / "evil.txt").exists()
    assert not (home.parent / "evil.txt").exists()
    assert (await client.post(url("upload", host) + "?path=/home/etc", {})).status_code == 400


async def test_requires_login_and_an_existing_host(browser):
    client, host, _ = browser
    assert (await AsyncClient().get(url("list", host))).status_code == 403
    path = {"path": "/home/readme.txt"}
    assert (await AsyncClient().get(url("download", host), path)).status_code == 403
    missing = "/api/sftp/hosts/999999/list/"
    assert (await client.get(missing)).status_code == 404


async def act(client, host, action: str, **body):
    return await client.post(url(action, host), json.dumps(body), content_type="application/json")


async def test_mkdir(browser):
    client, host, home = browser
    assert (await act(client, host, "mkdir", path="/home/new")).status_code == 200
    assert (home / "new").is_dir()
    assert (await act(client, host, "mkdir", path="/home/new")).status_code == 409
    assert (await act(client, host, "mkdir", path="")).status_code == 400
    assert (await act(client, host, "mkdir", path="/home/missing/deep")).status_code == 404


async def test_delete_file_folder_and_link_without_following(browser):
    client, host, home = browser
    assert (await act(client, host, "delete", path="/home/readme.txt")).status_code == 200
    assert not (home / "readme.txt").exists()
    # A folder goes with its content.
    assert (await act(client, host, "delete", path="/home/etc")).status_code == 200
    assert not (home / "etc").exists()
    # Deleting a link removes the link, not what it points to.
    assert (await act(client, host, "delete", path="/home/link-out")).status_code == 200
    assert not (home / "link-out").is_symlink() and (home.parent / "outside").is_dir()
    assert (await act(client, host, "delete", path="/home/nope")).status_code == 404
    assert (await act(client, host, "delete", path="/")).status_code == 400
    assert (await act(client, host, "delete", path="/home/..")).status_code == 400
    assert (home.parent / "secret.txt").exists()


async def test_move_renames_and_never_replaces(browser):
    client, host, home = browser
    resp = await act(client, host, "move", path="/home/readme.txt", to="/home/etc/moved.txt")
    assert resp.status_code == 200, resp.content
    assert (home / "etc" / "moved.txt").read_text() == "top level"
    assert not (home / "readme.txt").exists()
    clash = await act(client, host, "move", path="/home/blob.bin", to="/home/pic.png")
    assert clash.status_code == 409
    assert (await act(client, host, "move", path="/home/nope", to="/home/x")).status_code == 404


async def test_copy_file_and_folder(browser):
    client, host, home = browser
    assert (await act(client, host, "copy", path="/home/readme.txt", to="/home/copy.txt")).status_code == 200
    assert (home / "copy.txt").read_text() == "top level" and (home / "readme.txt").exists()
    resp = await act(client, host, "copy", path="/home/etc", to="/home/etc2")
    assert resp.status_code == 200, resp.content
    assert (home / "etc2" / "motd").read_text() == "hello\nworld\n"
    assert (await act(client, host, "copy", path="/home/etc", to="/home/etc/inner")).status_code == 400
    assert (await act(client, host, "copy", path="/home/etc", to="/home/etc2")).status_code == 409


async def test_write_replaces_content_of_an_existing_text_file(browser):
    client, host, home = browser
    resp = await act(client, host, "write", path="/home/etc/motd", content="new ✓\n")
    assert resp.status_code == 200 and resp.json()["size"] == len("new ✓\n".encode())
    assert (home / "etc" / "motd").read_text() == "new ✓\n"
    assert (await act(client, host, "write", path="/home/nope.txt", content="x")).status_code == 404
    assert (await act(client, host, "write", path="/home/etc", content="x")).status_code == 400
    assert (await act(client, host, "write", path="/home/etc/motd", content=5)).status_code == 400


async def test_write_with_a_revision_refuses_a_file_that_changed(browser):
    client, host, home = browser
    motd = {"path": "/home/etc/motd"}
    opened = (await client.get(url("read", host), motd)).json()["revision"]
    saved = await act(client, host, "write", **motd, content="mine\n", revision=opened)
    assert saved.status_code == 200
    # The answer carries the revision of what was written: the editor can save again.
    again = await act(
        client, host, "write", **motd, content="mine 2\n", revision=saved.json()["revision"]
    )
    assert again.status_code == 200
    assert again.json()["revision"] == (await client.get(url("read", host), motd)).json()["revision"]

    (home / "etc" / "motd").write_text("someone else\n")
    stale = await act(
        client, host, "write", **motd, content="mine 3\n", revision=again.json()["revision"]
    )
    assert stale.status_code == 409
    assert (home / "etc" / "motd").read_text() == "someone else\n"
    # Without a revision the save overwrites (the editor's "Overwrite" after the warning).
    assert (await act(client, host, "write", **motd, content="mine 3\n")).status_code == 200
    assert (home / "etc" / "motd").read_text() == "mine 3\n"


async def test_write_respects_the_size_limit(browser, monkeypatch):
    client, host, _ = browser
    monkeypatch.setattr("apps.terminals.sftp.PREVIEW_LIMIT", 4)
    resp = await act(client, host, "write", path="/home/etc/motd", content="12345")
    assert resp.status_code == 413


async def test_only_fully_shown_utf8_text_is_editable(browser, monkeypatch):
    client, host, home = browser
    ok = (await client.get(url("read", host), {"path": "/home/etc/motd"})).json()
    assert ok["editable"] is True
    (home / "latin.txt").write_bytes("café".encode("latin-1"))
    latin = (await client.get(url("read", host), {"path": "/home/latin.txt"})).json()
    assert latin["kind"] == "text" and latin["editable"] is False
    monkeypatch.setattr("apps.terminals.sftp.PREVIEW_LIMIT", 5)
    cut = (await client.get(url("read", host), {"path": "/home/etc/motd"})).json()
    assert cut["truncated"] is True and cut["editable"] is False


async def test_actions_need_login(browser):
    _, host, home = browser
    for action, body in {
        "delete": {"path": "/home/readme.txt"},
        "mkdir": {"path": "/home/x"},
        "write": {"path": "/home/readme.txt", "content": "x"},
    }.items():
        assert (await act(AsyncClient(), host, action, **body)).status_code == 403, action
    assert (home / "readme.txt").read_text() == "top level" and not (home / "x").exists()


async def test_closing_the_last_terminal_keeps_a_connection_sftp_is_using(tmp_path):
    from types import SimpleNamespace

    from apps.terminals import sftp

    from .sftpkit import environment

    async with environment(tmp_path) as env:
        host = env.hosts[0]
        (env.roots[0] / "a.txt").write_text("hello")
        async with sftp.open_client(host.id) as client:
            conn = hub._connections[host.id]
            # A terminal on the same connection, closed while the SFTP client is at work.
            hub.terminals[("tab", "t")] = SimpleNamespace(
                conn=conn, host_id=host.id, process=SimpleNamespace(close=lambda: None),
                _pump_task=None,
            )
            await hub.close("tab", "t")
            assert not conn.is_closed()
            assert await client.exists("/a.txt")
        assert not hub._in_use(conn)
