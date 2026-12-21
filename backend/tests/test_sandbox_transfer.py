"""Sandbox, get_file / put_file and transfer against in-process SFTP servers."""

import os

import pytest

from apps.agent import files_tools as ft
from apps.agent import sandbox
from apps.agent.models import ToolCallAudit
from apps.agent.tooling import AgentDeps, NeedsApproval, ToolRefused
from apps.terminals import transfer as tr

from .sftpkit import environment

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def ws(tmp_path, settings):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "AGENTS.md").write_text("# Agent\n")
    settings.SHELLPAIR_WORKSPACE_DIR = str(root)
    settings.SHELLPAIR_NOTES_DIR = str(tmp_path / "notes")
    return root


@pytest.fixture
async def one(tmp_path, ws):
    async with environment(tmp_path) as env:
        (env.roots[0] / "home").mkdir()
        yield env


@pytest.fixture
async def two(tmp_path, ws):
    async with environment(tmp_path, names=("src", "dst")) as env:
        for root in env.roots:
            (root / "home").mkdir()
        yield env


def sandbox_file(env, rel):
    return sandbox.root() / rel


# --- Sandbox --------------------------------------------------------------------------------


async def test_the_agent_works_in_the_notes_folder(ws):
    (sandbox.root() / "mine.txt").write_text("x")
    assert oct(sandbox.root().stat().st_mode & 0o777) == "0o700"
    assert [e["name"] for e in sandbox.list_dir()] == ["mine.txt"]


async def test_dot_names_are_hidden_from_the_agent(ws):
    deps = AgentDeps()
    base = sandbox.root()
    (base / ".private").mkdir()
    (base / ".private" / "keys.md").write_text("the password is hunter2")
    (base / ".env").write_text("TOKEN=hunter2")
    (base / "plain.md").write_text("see hunter2 elsewhere")
    assert [e["name"] for e in (await ft.notes_list(deps))["entries"]] == ["plain.md"]
    for path in (".env", ".private/keys.md", ".private"):
        with pytest.raises(ToolRefused, match="hidden"):
            await ft.notes_read(deps, path)
        with pytest.raises(ToolRefused, match="hidden"):
            await ft.notes_delete(deps, path)
    with pytest.raises(ToolRefused, match="hidden"):
        await ft.notes_write(deps, ".private/new.md", "x")
    with pytest.raises(ToolRefused, match="hidden"):
        await ft.notes_move(deps, "plain.md", ".private/plain.md")
    found = await ft.notes_search(deps, "hunter2")
    assert [m["path"] for m in found["matches"]] == ["plain.md"] and found["files"] == []


async def test_notes_patch_move_and_search(ws):
    deps = AgentDeps()
    await ft.notes_write(deps, "runbooks/nginx.md", "# Nginx\nreload: nginx -s reload\n")
    await ft.notes_patch(deps, "runbooks/nginx.md", [{"old": "nginx -s reload", "new": "systemctl reload nginx"}])
    assert "systemctl" in (await ft.notes_read(deps, "runbooks/nginx.md"))["content"]
    with pytest.raises(ToolRefused):
        await ft.notes_patch(deps, "runbooks/nginx.md", [{"old": "absent", "new": "x"}])
    await ft.notes_move(deps, "runbooks/nginx.md", "web/nginx.md")
    found = await ft.notes_search(deps, "NGINX")
    assert found["files"] == ["web/nginx.md"]
    assert {"path": "web/nginx.md", "line": 1, "text": "# Nginx"} in found["matches"]
    with pytest.raises(ToolRefused, match="already exists"):
        await ft.notes_move(deps, "web", "web")


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "a/../../x", "\0"])
async def test_sandbox_paths_cannot_leave_it(ws, path):
    with pytest.raises(sandbox.SandboxError):
        sandbox.resolve(path)


async def test_sandbox_links_out_are_refused(ws, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    (sandbox.root() / "link").symlink_to(outside)
    with pytest.raises(sandbox.SandboxError):
        sandbox.read_text("link")
    assert sandbox.list_dir() == []


async def test_sandbox_tools_write_read_list_delete(ws):
    deps = AgentDeps()
    await ft.notes_write(deps, "drafts/a.conf", "x=1\n")
    assert (await ft.notes_read(deps, "drafts/a.conf"))["content"] == "x=1\n"
    listing = await ft.notes_list(deps, "drafts")
    assert listing["entries"] == [{"name": "a.conf", "type": "file", "size": 4}]
    with pytest.raises(ToolRefused, match="already exists"):
        await ft.notes_write(deps, "drafts/a.conf", "y")
    await ft.notes_write(deps, "drafts/a.conf", "y=2\n", overwrite=True)
    await ft.notes_delete(deps, "drafts")
    assert (await ft.notes_list(deps))["entries"] == []
    with pytest.raises(ToolRefused):
        await ft.notes_delete(deps, "")


# --- get_file / put_file --------------------------------------------------------------------


async def test_a_binary_file_survives_get_then_put(one):
    data = bytes(range(256)) * 2000  # 512 000 bytes, several chunks
    (one.roots[0] / "home" / "blob.bin").write_bytes(data)
    deps = one.deps()
    got = await ft.get_file(deps, one.hosts[0].id, "/home/blob.bin")
    assert got == {"remote_path": "/home/blob.bin", "notes_path": "agent/blob.bin", "bytes": len(data)}
    assert sandbox_file(one, "agent/blob.bin").read_bytes() == data
    assert sandbox_file(one, "agent/blob.bin").stat().st_mode & 0o777 == 0o600
    put = await ft.put_file(deps, "agent/blob.bin", one.hosts[0].id, "/home/copy.bin")
    assert put["bytes"] == len(data) and not put["replaced"]
    assert (one.roots[0] / "home" / "copy.bin").read_bytes() == data
    assert sorted(p.name for p in (one.roots[0] / "home").iterdir()) == ["blob.bin", "copy.bin"]
    tools = [a.tool async for a in ToolCallAudit.objects.order_by("id")]
    assert tools == ["get_file", "put_file"]


async def test_get_file_never_overwrites_and_can_pick_a_name_or_folder(one):
    (one.roots[0] / "home" / "a.txt").write_text("a")
    deps = one.deps()
    await ft.get_file(deps, one.hosts[0].id, "/home/a.txt", "backup/")
    assert sandbox_file(one, "backup/a.txt").read_text() == "a"
    await ft.get_file(deps, one.hosts[0].id, "/home/a.txt", "named.txt")
    with pytest.raises(ToolRefused, match="already exists"):
        await ft.get_file(deps, one.hosts[0].id, "/home/a.txt", "named.txt")


async def test_get_file_respects_the_file_limit(one, settings):
    (one.roots[0] / "home" / "big.bin").write_bytes(b"x" * 5000)
    settings.SHELLPAIR_FILES_MAX_BYTES = 1000
    with pytest.raises(ToolRefused, match="allow 1000"):
        await ft.get_file(one.deps(), one.hosts[0].id, "/home/big.bin")
    settings.SHELLPAIR_FILES_MAX_BYTES = 10_000
    await ft.get_file(one.deps(), one.hosts[0].id, "/home/big.bin")
    assert not [p for p in sandbox_file(one, "").rglob(".part-*")]


async def test_a_failed_download_leaves_no_partial_file(one, monkeypatch):
    (one.roots[0] / "home" / "a.bin").write_bytes(b"x" * 1000)

    async def boom(source, write, limit):
        await write(b"partial")
        raise ToolRefused("boom")

    monkeypatch.setattr(ft, "_pump", boom)
    with pytest.raises(ToolRefused):
        await ft.get_file(one.deps(), one.hosts[0].id, "/home/a.bin")
    assert [p for p in sandbox_file(one, "").rglob("*") if p.is_file()] == []


async def test_get_file_of_secrets_needs_approval(one):
    (one.roots[0] / "home" / ".env").write_text("TOKEN=1")
    with pytest.raises(NeedsApproval):
        await ft.get_file(one.deps(), one.hosts[0].id, "/home/.env")
    await ft.get_file(one.deps(), one.hosts[0].id, "/home/.env", approved=True)
    # A dot name would be hidden from the agent itself, so it lands without the dot.
    assert sandbox_file(one, "agent/env").is_file()


async def test_put_file_overwrite_asks_and_never_replaces_silently(one):
    (one.roots[0] / "home" / "t.conf").write_text("old")
    (one.roots[0] / "home" / "t.conf").chmod(0o640)
    await ft.notes_write(one.deps(), "t.conf", "new")
    with pytest.raises(ToolRefused, match="already exists"):
        await ft.put_file(one.deps(), "t.conf", one.hosts[0].id, "/home/t.conf")
    with pytest.raises(NeedsApproval):
        await ft.put_file(one.deps(), "t.conf", one.hosts[0].id, "/home/t.conf", overwrite=True)
    assert (one.roots[0] / "home" / "t.conf").read_text() == "old"
    r = await ft.put_file(
        one.deps(), "t.conf", one.hosts[0].id, "/home/t.conf", overwrite=True, approved=True
    )
    assert r["replaced"] and (one.roots[0] / "home" / "t.conf").read_text() == "new"
    assert (one.roots[0] / "home" / "t.conf").stat().st_mode & 0o777 == 0o640


async def test_put_file_to_a_sensitive_path_asks(one):
    (one.roots[0] / "etc" / "systemd" / "system").mkdir(parents=True)
    await ft.notes_write(one.deps(), "u.service", "[Unit]\n")
    with pytest.raises(NeedsApproval):
        await ft.put_file(one.deps(), "u.service", one.hosts[0].id, "/etc/systemd/system/u.service")


async def test_put_file_refuses_missing_sources_and_paths_outside_the_notes(one):
    (sandbox.root().parent / "outside.txt").write_text("x")
    with pytest.raises(ToolRefused, match="not a file"):
        await ft.put_file(one.deps(), "missing.txt", one.hosts[0].id, "/home/x")
    with pytest.raises(ToolRefused):
        await ft.put_file(one.deps(), "../outside.txt", one.hosts[0].id, "/home/x")


# --- transfer -------------------------------------------------------------------------------


def src_home(env):
    return env.roots[0] / "home"


def dst_home(env):
    return env.roots[1] / "home"


async def test_transfer_a_file_keeps_mode_and_mtime(two):
    f = src_home(two) / "app.tar"
    f.write_bytes(b"data" * 200_000)  # 800 000 bytes, several chunks
    f.chmod(0o640)
    os.utime(f, (1_600_000_000, 1_600_000_000))
    s, d = two.hosts
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/app.tar"], "/home")
    assert r["ok"] and r["files"] == 1 and r["bytes"] == 800_000 and r["error"] is None
    out = dst_home(two) / "app.tar"
    assert out.read_bytes() == f.read_bytes()
    assert out.stat().st_mode & 0o777 == 0o640 and int(out.stat().st_mtime) == 1_600_000_000
    assert [p.name for p in dst_home(two).iterdir()] == ["app.tar"]  # no temp files
    audit = await ToolCallAudit.objects.aget(tool="transfer")
    assert audit.host_id == d.id and audit.args["src_host_id"] == s.id and audit.args["files"] == 1


async def test_transfer_a_folder_skips_links_and_creates_the_destination(two):
    tree = src_home(two) / "site"
    (tree / "sub").mkdir(parents=True)
    (tree / "index.html").write_text("<h1>")
    (tree / "sub" / "a.txt").write_text("a")
    (tree / "sub" / "link").symlink_to("../index.html")
    (tree / "empty").mkdir()
    s, d = two.hosts
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/site"], "/srv/www")
    assert r["ok"] and r["files"] == 2
    assert r["skipped"] == ["/home/site/sub/link (symbolic link)"]
    out = two.roots[1] / "srv" / "www" / "site"
    assert (out / "index.html").read_text() == "<h1>" and (out / "sub" / "a.txt").read_text() == "a"
    assert (out / "empty").is_dir() and not (out / "sub" / "link").exists()


async def test_transfer_of_many_paths(two):
    (src_home(two) / "a").write_text("1")
    (src_home(two) / "b").write_text("2")
    s, d = two.hosts
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/a", "/home/b"], "/home")
    assert r["files"] == 2 and (dst_home(two) / "b").read_text() == "2"


async def test_transfer_over_the_limit_is_refused_before_copying(two, settings):
    (src_home(two) / "a").write_bytes(b"x" * 600)
    (src_home(two) / "b").write_bytes(b"x" * 600)
    settings.SHELLPAIR_TRANSFER_MAX_BYTES = 1000
    s, d = two.hosts
    with pytest.raises(ToolRefused, match="1200 bytes.*limit of 1000.*directly"):
        await ft.transfer(two.deps(), s.id, d.id, ["/home/a", "/home/b"], "/home")
    assert list(dst_home(two).iterdir()) == []


async def test_existing_destination_files_are_never_replaced_silently(two):
    (src_home(two) / "a.txt").write_text("new")
    (dst_home(two) / "a.txt").write_text("old")
    s, d = two.hosts
    with pytest.raises(ToolRefused, match="already exist.*a.txt.*Nothing was copied"):
        await ft.transfer(two.deps(), s.id, d.id, ["/home/a.txt"], "/home")
    with pytest.raises(NeedsApproval):
        await ft.transfer(two.deps(), s.id, d.id, ["/home/a.txt"], "/home", overwrite=True)
    assert (dst_home(two) / "a.txt").read_text() == "old"
    r = await ft.transfer(
        two.deps(), s.id, d.id, ["/home/a.txt"], "/home", overwrite=True, approved=True
    )
    assert r["ok"] and (dst_home(two) / "a.txt").read_text() == "new"


async def test_transfer_into_sensitive_paths_asks(two):
    (src_home(two) / "u.service").write_text("[Unit]\n")
    s, d = two.hosts
    with pytest.raises(NeedsApproval):
        await ft.transfer(two.deps(), s.id, d.id, ["/home/u.service"], "/etc/systemd/system")
    assert not (two.roots[1] / "etc").exists()


async def test_transfer_needs_two_attached_hosts(two):
    s, d = two.hosts
    with pytest.raises(ToolRefused, match="same host"):
        await ft.transfer(two.deps(), s.id, s.id, ["/home/a"], "/home")
    with pytest.raises(ToolRefused, match="not attached"):
        await ft.transfer(two.deps(s), s.id, d.id, ["/home/a"], "/home")


async def test_transfer_source_errors_are_readable(two):
    s, d = two.hosts
    with pytest.raises(ToolRefused, match="Source /home/nope"):
        await ft.transfer(two.deps(), s.id, d.id, ["/home/nope"], "/home")
    with pytest.raises(ToolRefused, match="absolute"):
        (src_home(two) / "a").write_text("1")
        await ft.transfer(two.deps(), s.id, d.id, ["/home/a"], "relative/missing")


async def test_a_failed_copy_leaves_no_temp_file_and_reports_partial_progress(two, monkeypatch):
    (src_home(two) / "a.txt").write_text("1")
    (src_home(two) / "b.txt").write_text("2")
    real_pump = tr.pump
    calls = []

    async def flaky(source, write, limit):
        calls.append(1)
        if len(calls) == 2:
            await write(b"half")
            raise tr.TransferRefused("link dropped")
        return await real_pump(source, write, limit)

    monkeypatch.setattr(tr, "pump", flaky)
    s, d = two.hosts
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/a.txt", "/home/b.txt"], "/home")
    assert r["ok"] is False and "link dropped" in r["error"] and r["files"] == 1
    assert sorted(p.name for p in dst_home(two).iterdir()) == ["a.txt"]
    audit = await ToolCallAudit.objects.aget(tool="transfer")
    assert audit.exit_status == 1 and audit.args["files"] == 1 and audit.args["planned_files"] == 2


async def test_a_timeout_stops_the_copy_and_cleans_up(two, monkeypatch, settings):
    import asyncio

    (src_home(two) / "a.txt").write_text("1")
    settings.SHELLPAIR_TRANSFER_TIMEOUT = 1

    async def stuck(source, write, limit):
        await write(b"x")
        await asyncio.sleep(30)

    monkeypatch.setattr(tr, "pump", stuck)
    s, d = two.hosts
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/a.txt"], "/home")
    assert r["ok"] is False and "Timed out" in r["error"]
    assert list(dst_home(two).iterdir()) == []


async def test_a_file_that_grows_past_the_limit_aborts_the_copy(two, settings, monkeypatch):
    (src_home(two) / "a.txt").write_bytes(b"x" * 900)
    s, d = two.hosts
    settings.SHELLPAIR_TRANSFER_MAX_BYTES = 1000
    original = tr.plan

    async def grown(*args, **kwargs):
        plan = await original(*args, **kwargs)
        (src_home(two) / "a.txt").write_bytes(b"x" * 5000)  # grows after it was measured
        return plan

    monkeypatch.setattr(tr, "plan", grown)
    r = await ft.transfer(two.deps(), s.id, d.id, ["/home/a.txt"], "/home")
    assert r["ok"] is False and "grew past" in r["error"]
    assert list(dst_home(two).iterdir()) == []
