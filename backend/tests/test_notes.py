"""Notes: each user's own file tree on the backend."""

import shutil

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.notes import store

pytestmark = [pytest.mark.django_db]


def make(name):
    return get_user_model().objects.create_user(name, password="pw")


@pytest.fixture
def notes_dir(settings, tmp_path):
    settings.SHELLPAIR_NOTES_DIR = str(tmp_path / "notes")
    (tmp_path / "secret.txt").write_text("top secret")
    return tmp_path / "notes"


@pytest.fixture
def api(notes_dir):
    client = APIClient()
    client.force_authenticate(make("op"))
    return client


def put(api, path, content, **extra):
    return api.put("/api/notes/file/", {"path": path, "content": content, **extra}, format="json")


def test_create_read_and_tree(api):
    assert put(api, "runbooks/nginx.md", "# nginx\n", revision="").status_code == 200
    r = api.get("/api/notes/file/", {"path": "runbooks/nginx.md"}).json()
    assert r["content"] == "# nginx\n" and r["revision"]
    assert api.get("/api/notes/tree/").json()["nodes"] == [
        {
            "name": "runbooks", "path": "runbooks", "type": "dir",
            "children": [{"name": "nginx.md", "path": "runbooks/nginx.md", "type": "file", "size": 8}],
        }
    ]


def test_a_stale_save_is_a_conflict_and_create_never_replaces(api, notes_dir):
    first = put(api, "a.md", "one").json()
    assert put(api, "a.md", "x", revision="").status_code == 409
    assert put(api, "a.md", "two", revision=first["revision"]).status_code == 200
    r = put(api, "a.md", "three", revision=first["revision"])
    assert r.status_code == 409 and r.json()["content"] == "two"
    assert put(api, "a.md", "four").json()["content"] == "four"  # no revision = overwrite


def test_paths_cannot_leave_the_root(api, notes_dir):
    for path in ("../secret.txt", "/etc/passwd", "a/../../secret.txt"):
        assert api.get("/api/notes/file/", {"path": path}).status_code == 400
    put(api, "a.md", "x")
    (notes_dir / "link").symlink_to(notes_dir.parent / "secret.txt")
    assert api.get("/api/notes/file/", {"path": "link"}).status_code == 400
    assert [n["name"] for n in api.get("/api/notes/tree/").json()["nodes"]] == ["a.md"]


def test_move_folder_and_delete(api):
    put(api, "a/b.md", "x")
    assert api.post("/api/notes/folder/", {"path": "c"}, format="json").status_code == 201
    assert api.post("/api/notes/folder/", {"path": "c"}, format="json").status_code == 409

    def move(src, dst):
        return api.post("/api/notes/move/", {"from": src, "to": dst}, format="json")

    assert move("a", "c/a").json() == {"path": "c/a"}
    assert move("c", "c/a/c").status_code == 400
    put(api, "b.md", "y")
    assert move("b.md", "c/a/b.md").status_code == 409
    assert api.delete("/api/notes/file/?path=c").status_code == 204
    assert [n["name"] for n in api.get("/api/notes/tree/").json()["nodes"]] == ["b.md"]


def test_upload_keeps_anything_and_raw_serves_it(api):
    png = SimpleUploadedFile("shot.png", b"\x89PNG\0\0", content_type="image/png")
    assert api.post("/api/notes/upload/?path=img", {"file": png}).json() == {"uploaded": ["img/shot.png"]}
    again = SimpleUploadedFile("shot.png", b"new")
    assert api.post("/api/notes/upload/?path=img", {"file": again}).status_code == 409
    state = api.get("/api/notes/file/", {"path": "img/shot.png"}).json()
    assert state["content"] is None and state["inline"] is True
    shown = api.get("/api/notes/raw/", {"path": "img/shot.png", "inline": "1"})
    assert shown["Content-Type"] == "image/png" and b"".join(shown.streaming_content) == b"\x89PNG\0\0"
    # Not a type we show: always a download, whatever is asked.
    put(api, "page.html", "<script>1</script>")
    page = api.get("/api/notes/raw/", {"path": "page.html", "inline": "1"})
    assert page["Content-Disposition"].startswith("attachment")


def test_big_text_is_not_opened(api, notes_dir, monkeypatch):
    monkeypatch.setattr(store, "MAX_TEXT_BYTES", 10)
    assert put(api, "big.md", "x" * 11).status_code == 400
    put(api, "ok.md", "x" * 10)
    monkeypatch.setattr(store, "MAX_TEXT_BYTES", 5)
    assert api.get("/api/notes/file/", {"path": "ok.md"}).json()["content"] is None


def test_hidden_is_anything_with_a_dot_name():
    assert store.hidden(".env") and store.hidden(".private/a.md") and store.hidden("a/.x/b")
    assert not store.hidden("a/b.md") and not store.hidden("")


@pytest.mark.parametrize("engine", ["ripgrep", "python"])
def test_search_finds_names_and_lines(engine, monkeypatch, settings, tmp_path):
    import shutil

    from apps.notes import store

    if engine == "python":
        monkeypatch.setattr(store.shutil, "which", lambda name: None)
    elif shutil.which("rg") is None:
        pytest.skip("ripgrep is not installed")
    settings.SHELLPAIR_NOTES_DIR = str(tmp_path)
    s = store.Store()
    s.write_text("runbooks/Nginx.md", "# Reload\nsudo NGINX -s reload\n", expected_revision="")
    s.write_text(".private/keys.md", "nginx password\n", expected_revision="")
    s.write_text("-e.md", "a line with a dash\n", expected_revision="")
    (s.root / ".write-tmp").write_text("nginx")
    (s.root / "blob.bin").write_bytes(b"\0nginx\0")

    found = s.search("nginx")
    assert found["files"] == ["runbooks/Nginx.md"]
    assert found["matches"] == [
        {"path": ".private/keys.md", "line": 1, "text": "nginx password"},
        {"path": "runbooks/Nginx.md", "line": 2, "text": "sudo NGINX -s reload"},
    ]
    assert [m["path"] for m in s.search("nginx", include_hidden=False)["matches"]] == [
        "runbooks/Nginx.md"
    ]
    assert s.search("-e")["files"] == ["-e.md"]
    assert s.search("book")["folders"] == ["runbooks"]
    assert s.search("priv")["folders"] == [".private"]
    assert s.search("priv", include_hidden=False)["folders"] == []
    assert s.search("with a dash")["matches"][0]["path"] == "-e.md"
    # Only in a folder (the snippets pane): names and lines under it, nothing beside it.
    s.write_text("snippets/web/nginx-reload.sh", "sudo nginx -s reload\n", expected_revision="")
    under = s.search("nginx", under="snippets")
    assert under["files"] == ["snippets/web/nginx-reload.sh"]
    assert under["matches"] == [
        {"path": "snippets/web/nginx-reload.sh", "line": 1, "text": "sudo nginx -s reload"}
    ]
    assert s.search("web", under="snippets")["folders"] == ["snippets/web"]
    assert s.search("nginx", under="tmp")["matches"] == []
    with pytest.raises(store.NotesError):
        s.search("nginx", under="../x")
    assert s.search("  ") == {"files": [], "folders": [], "matches": [], "truncated": False}


@pytest.mark.agent_folders
def test_the_agents_folders_are_made_with_the_root(api, notes_dir):
    agent, snippets, readme = api.get("/api/notes/tree/").json()["nodes"]
    assert readme["path"] == "README.md"
    assert [n["path"] for n in snippets["children"]][-1] == "snippets/README.md"
    assert [n["path"] for n in agent["children"]] == [
        "agent/groups", "agent/mcp", "agent/plan", "agent/runbooks", "agent/skills",
        "agent/README.md",
    ]
    (notes_dir / "agent" / "mcp").rmdir()  # deleted by the operator: it is back on the next request
    assert len(api.get("/api/notes/tree/").json()["nodes"][0]["children"]) == 6
    # The snippets' README is written with its folder only: a deleted one stays deleted.
    (notes_dir / "snippets" / "README.md").unlink()
    assert "snippets/README.md" not in [
        n["path"] for n in api.get("/api/notes/tree/").json()["nodes"][1]["children"]
    ]


@pytest.mark.agent_folders
def test_snippets_are_seeded_only_while_there_are_none(api, notes_dir):
    def files():
        return sorted(
            p.relative_to(notes_dir / "snippets").as_posix()
            for p in (notes_dir / "snippets").rglob("*") if p.is_file()
        )

    api.get("/api/notes/tree/")  # a new install: the ready set, and the README beside it
    seeded = files()
    assert "README.md" in seeded and "Install/docker.sh" in seeded
    (notes_dir / "snippets" / "Install" / "docker.sh").write_text("mine")
    api.get("/api/notes/tree/")  # there are some: nothing is added or replaced
    assert (notes_dir / "snippets" / "Install" / "docker.sh").read_text() == "mine"
    shutil.rmtree(notes_dir / "snippets")
    (notes_dir / "snippets").mkdir()
    (notes_dir / "snippets" / "README.md").write_text("old install")
    api.get("/api/notes/tree/")  # an update of an install with none: the set comes, the README stays
    assert files() == seeded
    assert (notes_dir / "snippets" / "README.md").read_text() == "old install"
    (notes_dir / "snippets" / "mine.sh").write_text("ls")
    shutil.rmtree(notes_dir / "snippets" / "Install")
    api.get("/api/notes/tree/")  # one of the operator's own is enough: no more are added
    assert "Install/docker.sh" not in files()


@pytest.mark.agent_folders
def test_the_readmes_never_replace_a_file(api, notes_dir):
    notes_dir.mkdir()
    (notes_dir / "README.md").write_text("mine")
    api.get("/api/notes/tree/")
    assert (notes_dir / "README.md").read_text() == "mine"
    (notes_dir / "README.md").unlink()  # deleted by the operator: it stays deleted
    api.get("/api/notes/tree/")
    assert not (notes_dir / "README.md").exists()
