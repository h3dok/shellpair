"""read_file / write_file / patch_file against an in-process SFTP server."""

import pytest
from asgiref.sync import sync_to_async

from apps.agent import files_tools as ft
from apps.agent.models import ToolCallAudit
from apps.agent.tooling import NeedsApproval, ToolRefused
from apps.inventory.models import Host

from .sftpkit import environment

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
async def env(tmp_path):
    async with environment(tmp_path) as e:
        (e.roots[0] / "home").mkdir()
        yield e


def numbered(n: int) -> str:
    return "".join(f"line {i}\n" for i in range(1, n + 1))


# --- read_file ------------------------------------------------------------------------------


async def test_read_a_window_of_lines(env):
    (env.roots[0] / "home" / "a.txt").write_text(numbered(10))
    r = await ft.read_file(env.deps(), env.hosts[0].id, "/home/a.txt", start_line=3, max_lines=2)
    assert r["content"] == "line 3\nline 4\n"
    assert (r["start_line"], r["end_line"], r["total_lines"], r["truncated"]) == (3, 4, 10, True)
    assert r["path"] == "/home/a.txt" and r["revision"]
    tail = await ft.read_file(env.deps(), env.hosts[0].id, "/home/a.txt", start_line=9)
    assert tail["content"] == "line 9\nline 10\n" and tail["truncated"] is False


async def test_read_a_byte_range(env):
    (env.roots[0] / "home" / "a.txt").write_text("0123456789")
    r = await ft.read_file(env.deps(), env.hosts[0].id, "/home/a.txt", offset=3, max_bytes=4)
    assert (r["content"], r["offset"], r["end_offset"], r["truncated"]) == ("3456", 3, 7, True)


async def test_the_byte_cap_cuts_whole_lines(env):
    (env.roots[0] / "home" / "a.txt").write_text(numbered(100))
    r = await ft.read_file(env.deps(), env.hosts[0].id, "/home/a.txt", max_bytes=30)
    assert r["content"] == "line 1\nline 2\nline 3\nline 4\n" and r["truncated"]


async def test_binary_and_invalid_text_are_refused(env):
    (env.roots[0] / "home" / "b.bin").write_bytes(b"\x00\x01\x02")
    (env.roots[0] / "home" / "l1.txt").write_bytes(b"caf\xe9\n")
    with pytest.raises(ToolRefused, match="binary"):
        await ft.read_file(env.deps(), env.hosts[0].id, "/home/b.bin")
    with pytest.raises(ToolRefused, match="UTF-8"):
        await ft.read_file(env.deps(), env.hosts[0].id, "/home/l1.txt")


async def test_missing_file_and_directory_are_refused(env):
    with pytest.raises(ToolRefused):
        await ft.read_file(env.deps(), env.hosts[0].id, "/home/nope.txt")
    with pytest.raises(ToolRefused):
        await ft.read_file(env.deps(), env.hosts[0].id, "/home")


async def test_secret_files_need_approval_even_through_a_symlink(env):
    home = env.roots[0] / "home"
    (home / ".env").write_text("TOKEN=abc\n")
    (home / "innocent.txt").symlink_to(".env")
    for path in ("/home/.env", "/home/innocent.txt"):
        with pytest.raises(NeedsApproval):
            await ft.read_file(env.deps(), env.hosts[0].id, path)
    r = await ft.read_file(env.deps(), env.hosts[0].id, "/home/innocent.txt", approved=True)
    assert r["content"] == "TOKEN=abc\n" and r["path"] == "/home/.env"


async def test_public_keys_do_not_need_approval(env):
    (env.roots[0] / "home" / ".ssh").mkdir()
    (env.roots[0] / "home" / ".ssh" / "id_ed25519.pub").write_text("ssh-ed25519 AAAA\n")
    r = await ft.read_file(env.deps(), env.hosts[0].id, "/home/.ssh/id_ed25519.pub")
    assert "ssh-ed25519" in r["content"]


async def test_a_host_outside_the_session_is_refused(env):
    other = await sync_to_async(Host.objects.get)(pk=env.hosts[0].id)
    deps = env.deps()
    deps.host_ids = []
    with pytest.raises(ToolRefused, match="not attached"):
        await ft.read_file(deps, other.id, "/home/a.txt")


async def test_a_host_without_sftp_points_to_run_command(tmp_path):
    async with environment(tmp_path, sftp=False) as env:
        with pytest.raises(ToolRefused, match="run_command"):
            await ft.read_file(env.deps(), env.hosts[0].id, "/etc/hostname")


async def test_reads_are_audited_without_content(env):
    (env.roots[0] / "home" / "a.txt").write_text("secret-ish content\n")
    await ft.read_file(env.deps(), env.hosts[0].id, "/home/a.txt")
    audit = await ToolCallAudit.objects.aget(tool="read_file")
    assert audit.host_id == env.hosts[0].id and audit.args["path"] == "/home/a.txt"
    assert "secret-ish" not in str(audit.args)


# --- write_file -----------------------------------------------------------------------------


async def test_write_creates_a_file_and_returns_a_diff(env):
    r = await ft.write_file(env.deps(), env.hosts[0].id, "/home/new.txt", "hello\n")
    assert r["created"] and r["changed"] and r["backup_path"] is None
    assert (env.roots[0] / "home" / "new.txt").read_text() == "hello\n"
    assert "+hello" in r["diff"]
    assert (env.roots[0] / "home" / "new.txt").stat().st_mode & 0o777 == 0o644


async def test_write_replaces_atomically_keeps_the_mode_and_backs_up(env):
    target = env.roots[0] / "home" / "app.conf"
    target.write_text("a=1\nb=2\n")
    target.chmod(0o640)
    r = await ft.write_file(env.deps(), env.hosts[0].id, "/home/app.conf", "a=1\nb=3\n")
    assert r["atomic"] is True and r["owner_changed"] is False and not r["created"]
    assert target.read_text() == "a=1\nb=3\n" and target.stat().st_mode & 0o777 == 0o640
    assert "-b=2" in r["diff"] and "+b=3" in r["diff"]
    # The backup lives in the login's ~/.shellpair-backups (the served root), not beside the file.
    backup = env.roots[0] / r["backup_path"].lstrip("/")
    assert r["backup_path"].startswith("/.shellpair-backups/") and backup.read_text() == "a=1\nb=2\n"
    assert backup.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in target.parent.iterdir()) == ["app.conf"]  # no temp file left


async def test_write_without_backup_and_unchanged_content(env):
    target = env.roots[0] / "home" / "x.txt"
    target.write_text("same\n")
    r = await ft.write_file(env.deps(), env.hosts[0].id, "/home/x.txt", "new\n", backup=False)
    assert r["backup_path"] is None and not (env.roots[0] / ".shellpair-backups").exists()
    r = await ft.write_file(env.deps(), env.hosts[0].id, "/home/x.txt", "new\n")
    assert r["changed"] is False


async def test_write_follows_a_symlink_and_keeps_it(env):
    home = env.roots[0] / "home"
    (home / "real.conf").write_text("old\n")
    (home / "link.conf").symlink_to("real.conf")
    r = await ft.write_file(env.deps(), env.hosts[0].id, "/home/link.conf", "new\n")
    assert r["path"] == "/home/real.conf"
    assert (home / "link.conf").is_symlink() and (home / "real.conf").read_text() == "new\n"


async def test_write_refuses_a_stale_revision(env):
    (env.roots[0] / "home" / "r.txt").write_text("one\n")
    read = await ft.read_file(env.deps(), env.hosts[0].id, "/home/r.txt")
    await ft.write_file(env.deps(), env.hosts[0].id, "/home/r.txt", "two\n")
    with pytest.raises(ToolRefused, match="changed since"):
        await ft.write_file(
            env.deps(), env.hosts[0].id, "/home/r.txt", "three\n",
            expected_revision=read["revision"],
        )
    assert (env.roots[0] / "home" / "r.txt").read_text() == "two\n"
    fresh = await ft.read_file(env.deps(), env.hosts[0].id, "/home/r.txt")
    await ft.write_file(
        env.deps(), env.hosts[0].id, "/home/r.txt", "three\n", expected_revision=fresh["revision"]
    )


async def test_write_into_a_missing_folder_is_refused(env):
    with pytest.raises(ToolRefused, match="does not exist"):
        await ft.write_file(env.deps(), env.hosts[0].id, "/home/nope/x.txt", "x")


async def test_write_never_touches_binary_files(env):
    (env.roots[0] / "home" / "b.bin").write_bytes(b"\x00\x01")
    with pytest.raises(ToolRefused, match="binary"):
        await ft.write_file(env.deps(), env.hosts[0].id, "/home/b.bin", "text")
    assert (env.roots[0] / "home" / "b.bin").read_bytes() == b"\x00\x01"


async def test_sensitive_paths_need_approval_and_nothing_is_written(env):
    (env.roots[0] / "etc" / "ssh").mkdir(parents=True)
    conf = env.roots[0] / "etc" / "ssh" / "sshd_config"
    conf.write_text("PermitRootLogin no\n")
    with pytest.raises(NeedsApproval):
        await ft.write_file(env.deps(), env.hosts[0].id, "/etc/ssh/sshd_config", "x\n")
    assert conf.read_text() == "PermitRootLogin no\n"
    assert not await ToolCallAudit.objects.filter(tool="write_file").aexists()
    await ft.write_file(
        env.deps(), env.hosts[0].id, "/etc/ssh/sshd_config", "PermitRootLogin yes\n", approved=True
    )
    assert conf.read_text() == "PermitRootLogin yes\n"


async def test_extra_sensitive_patterns_come_from_settings(env, settings):
    settings.SHELLPAIR_SENSITIVE_PATHS = ["/home/prod/*"]
    (env.roots[0] / "home" / "prod").mkdir()
    with pytest.raises(NeedsApproval):
        await ft.write_file(env.deps(), env.hosts[0].id, "/home/prod/app.yml", "a: 1\n")
    await ft.write_file(env.deps(), env.hosts[0].id, "/home/other.yml", "a: 1\n")


async def test_writes_are_audited_with_hashes_but_not_content(env):
    (env.roots[0] / "home" / "a.txt").write_text("before\n")
    await ft.write_file(env.deps(), env.hosts[0].id, "/home/a.txt", "after-secret\n")
    audit = await ToolCallAudit.objects.aget(tool="write_file")
    assert audit.exit_status == 0 and audit.args["path"] == "/home/a.txt"
    assert audit.args["sha256_before"] and audit.args["sha256_after"] and audit.args["backup"]
    assert "after-secret" not in str(audit.args)


# --- patch_file -----------------------------------------------------------------------------


async def patch(env, edits, path="/home/p.txt", **kw):
    return await ft.patch_file(env.deps(), env.hosts[0].id, path, edits, **kw)


async def test_patch_applies_several_edits_at_once(env):
    f = env.roots[0] / "home" / "p.txt"
    f.write_text("alpha\nbeta\ngamma\n")
    r = await patch(env, [{"old": "alpha", "new": "A"}, {"old": "gamma", "new": "G\nG2"}])
    assert f.read_text() == "A\nbeta\nG\nG2\n" and r["changed"] and "-alpha" in r["diff"]
    assert r["backup_path"]


async def test_patch_is_all_or_nothing(env):
    f = env.roots[0] / "home" / "p.txt"
    f.write_text("one\ntwo\ntwo\n")
    for edits, message in (
        ([{"old": "one", "new": "1"}, {"old": "missing", "new": "x"}], "not found"),
        ([{"old": "one", "new": "1"}, {"old": "two", "new": "2"}], "matches 2 places"),
        ([{"old": "one\ntwo", "new": "x"}, {"old": "two\n", "new": "y"}], "matches 2 places"),
        ([{"old": "", "new": "x"}], "empty"),
        ([], "non-empty"),
        ([{"old": "one"}], "'old' and 'new'"),
    ):
        with pytest.raises(ToolRefused, match=message):
            await patch(env, edits)
        assert f.read_text() == "one\ntwo\ntwo\n"
    assert not (env.roots[0] / ".shellpair-backups").exists()


async def test_patch_refuses_overlapping_edits(env):
    (env.roots[0] / "home" / "p.txt").write_text("abcdef\n")
    with pytest.raises(ToolRefused, match="overlap"):
        await patch(env, [{"old": "abcd", "new": "x"}, {"old": "cdef", "new": "y"}])


async def test_patch_needs_an_existing_file(env):
    with pytest.raises(ToolRefused, match="write_file"):
        await patch(env, [{"old": "a", "new": "b"}], path="/home/missing.txt")


async def test_patch_checks_the_revision(env):
    f = env.roots[0] / "home" / "p.txt"
    f.write_text("a\n")
    rev = (await ft.read_file(env.deps(), env.hosts[0].id, "/home/p.txt"))["revision"]
    f.write_text("a changed elsewhere\n")
    with pytest.raises(ToolRefused, match="changed since"):
        await patch(env, [{"old": "a", "new": "b"}], expected_revision=rev)


def test_apply_edits_uses_the_original_positions():
    # The second edit's text only exists because of the first one's replacement: it must not match.
    with pytest.raises(ToolRefused, match="not found"):
        ft.apply_edits("a\n", [{"old": "a", "new": "b"}, {"old": "b", "new": "c"}])


# --- Through the agent ----------------------------------------------------------------------


def _calls(tool: str, args_for):
    """A model that calls `tool` once (args built from the attached host id), then says ok."""
    import json

    from pydantic_ai.messages import RetryPromptPart, ToolReturnPart
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    async def stream(messages, info: AgentInfo):
        parts = [p for m in messages for p in getattr(m, "parts", [])]
        if any(isinstance(p, ToolReturnPart | RetryPromptPart) for p in parts):
            yield "ok"
            return
        host_id = int(info.instructions.split("- id=")[1].split()[0])
        yield {0: DeltaToolCall(name=tool, json_args=json.dumps(args_for(host_id)), tool_call_id="c1")}

    return FunctionModel(stream_function=stream)


async def test_the_agent_reads_a_file_and_asks_before_a_sensitive_write(env):
    from django.test import AsyncClient

    from apps.agent.agent import agent

    from .test_agent import make_session, post_chat, submit

    (env.roots[0] / "home" / "a.txt").write_text("hello from the host\n")
    (env.roots[0] / "etc" / "ssh").mkdir(parents=True)
    await make_session(env.user, env.hosts[0], session_id="ft-1")
    client = AsyncClient()
    await client.aforce_login(env.user)

    with agent.override(model=_calls("read_file", lambda h: {"host_id": h, "path": "/home/a.txt"})):
        stream = await post_chat(client, submit("ft-1", "read it"))
    assert "hello from the host" in stream

    await make_session(env.user, env.hosts[0], session_id="ft-2")
    args = lambda h: {"host_id": h, "path": "/etc/ssh/sshd_config", "content": "x\n"}
    with agent.override(model=_calls("write_file", args)):
        stream = await post_chat(client, submit("ft-2", "harden ssh"))
    assert "tool-approval-request" in stream
    assert not (env.roots[0] / "etc" / "ssh" / "sshd_config").exists()
    assert not await ToolCallAudit.objects.filter(tool="write_file").aexists()


# --- clean_backups --------------------------------------------------------------------------


def make_backups(env):
    import os
    import time

    folder = env.roots[0] / ".shellpair-backups"
    folder.mkdir()
    old = folder / "20240101-101010__etc_app.conf"
    new = folder / "20990101-101010__etc_app.conf"
    other = folder / "notes.txt"
    for path, age_days in ((old, 40), (new, 0), (other, 400)):
        path.write_text("x" * 10)
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
    return old, new, other


async def test_clean_backups_removes_only_backup_files(env):
    old, new, other = make_backups(env)
    r = await ft.clean_backups(env.deps(), env.hosts[0].id)
    assert r["removed_count"] == 2 and r["bytes_freed"] == 20 and r["kept_count"] == 0
    assert not old.exists() and not new.exists() and other.exists()  # notes.txt is not a backup
    audit = await ToolCallAudit.objects.aget(tool="clean_backups")
    assert audit.args["removed"] == 2 and audit.host_id == env.hosts[0].id


async def test_clean_backups_by_age(env):
    old, new, _ = make_backups(env)
    r = await ft.clean_backups(env.deps(), env.hosts[0].id, older_than_days=30)
    assert r["removed"] == [old.name] and r["kept_count"] == 1
    assert not old.exists() and new.exists()


async def test_clean_backups_without_a_folder_and_bad_days(env):
    r = await ft.clean_backups(env.deps(), env.hosts[0].id)
    assert r["removed_count"] == 0
    with pytest.raises(ToolRefused, match="older_than_days"):
        await ft.clean_backups(env.deps(), env.hosts[0].id, older_than_days=-1)
