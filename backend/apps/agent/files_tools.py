"""
The agent's file tools: text files on hosts over SFTP (`read_file`, `write_file`, `patch_file`),
host to host (`transfer`), and between a host and the user's notes on the backend (`get_file`,
`put_file`, `notes_*`; see `sandbox.py`).

They run over the host's shared SSH connection with the permissions of the stored login, so there
is no sudo: a path the login cannot touch is refused with a hint to use `run_command(sudo=True)`.
Hosts without SFTP (network gear) have no file tools. What needs the operator's approval is decided
before anything is changed (`NeedsApproval`, see `file_policy.py`).
"""

import asyncio
import contextlib
import difflib
import hashlib
import posixpath
import re
import secrets
import stat as stat_mod
import time
from collections.abc import AsyncIterator, Callable

import asyncssh
from django.conf import settings
from pydantic_ai import ApprovalRequired, ModelRetry, RunContext

from apps.terminals import sftp as sftp_mod
from apps.terminals import transfer as transfer_mod
from apps.terminals.sftp import SftpError

from . import file_policy, sandbox, textedit
from .tooling import AgentDeps, NeedsApproval, ToolRefused, audit, load_host, require_attached

STREAM_CHUNK = transfer_mod.STREAM_CHUNK
READ_SCAN_LIMIT = 4 * 1024 * 1024  # largest file read_file scans for a line window
MAX_EDIT_BYTES = 8 * 1024 * 1024  # largest text file write_file / patch_file handle
DIFF_MAX = 16 * 1024
SHOWN_FILES = transfer_mod.SHOWN_FILES


# --- Shared pieces --------------------------------------------------------------------------


async def _host(deps: AgentDeps, host_id: int):
    require_attached(deps, host_id)
    host = await load_host(host_id)
    if host is None:
        raise ToolRefused(f"Host {host_id} does not exist; call list_hosts.")
    return host


def _explain(e: SftpError) -> str:
    message = str(e)
    if e.status == 403:
        return (
            f"{message}. The file tools only have the permissions of the stored login (no sudo): "
            "use run_command with sudo=True for this path."
        )
    if e.status == 502:
        return (
            f"{message}. If this host has no SFTP (network equipment, appliances), there are no "
            "file tools for it: use run_command."
        )
    return message


@contextlib.asynccontextmanager
async def _client(deps: AgentDeps, host_id: int):
    """An SFTP client for a tool call; every failure becomes a ToolRefused the model can read."""
    try:
        async with sftp_mod.open_client(host_id) as client:
            yield client
    except SftpError as e:
        raise ToolRefused(_explain(e)) from e
    except (asyncssh.Error, OSError) as e:
        raise ToolRefused(f"SFTP failed: {e}") from e


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(int(value), high))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _read_text_file(
    sftp: asyncssh.SFTPClient, real: str, limit: int
) -> tuple[asyncssh.SFTPAttrs, bytes, str]:
    """(attrs, bytes, text) of a UTF-8 text file; refuses binary, invalid UTF-8 and big files."""
    attrs = await sftp_mod.stat_file(sftp, real)
    size = attrs.size or 0
    if size > limit:
        raise ToolRefused(
            f"{real} is {size} bytes; this tool handles text files up to {limit}. "
            "Use run_command (sed -n, split, head/tail) for bigger ones."
        )
    data = await sftp_mod.read_head(sftp, real, 0, size)
    if b"\0" in data[:8192]:
        raise ToolRefused(f"{real} looks binary; the file tools only work on text files.")
    try:
        return attrs, data, data.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolRefused(f"{real} is not valid UTF-8 text.") from None


# --- read_file ------------------------------------------------------------------------------


async def read_file(
    deps: AgentDeps,
    host_id: int,
    path: str,
    start_line: int = 1,
    max_lines: int = 400,
    offset: int | None = None,
    max_bytes: int = 65536,
    approved: bool = False,
) -> dict:
    await _host(deps, host_id)
    started = time.monotonic()
    max_bytes = _clamp(max_bytes, 1, 256 * 1024)
    max_lines = _clamp(max_lines, 1, 2000)
    start_line = max(1, int(start_line))
    async with _client(deps, host_id) as sftp:
        real = await sftp_mod.real_target(sftp, path)
        if not approved and file_policy.read_needs_approval(real):
            raise NeedsApproval
        attrs = await sftp_mod.stat_file(sftp, real)
        size = attrs.size or 0
        result: dict = {"path": real, "total_bytes": size, "revision": sftp_mod.revision_of(attrs)}
        if offset is not None:
            start = max(0, int(offset))
            data = await sftp_mod.read_head(sftp, real, start, max_bytes)
            if b"\0" in data[:8192]:
                raise ToolRefused(f"{real} looks binary; the file tools only work on text files.")
            result |= {
                "content": data.decode("utf-8", errors="replace"),
                "offset": start,
                "end_offset": start + len(data),
                "truncated": start + len(data) < size,
            }
        else:
            if size > READ_SCAN_LIMIT:
                raise ToolRefused(
                    f"{real} is {size} bytes, too big to page by lines. Read it by byte range "
                    "(offset + max_bytes) or filter it with run_command (grep, sed -n, tail)."
                )
            _, raw, text = await _read_text_file(sftp, real, READ_SCAN_LIMIT)
            result["revision"] = sftp_mod.revision_of(attrs, raw)
            lines = text.splitlines(keepends=True)
            window = lines[start_line - 1 : start_line - 1 + max_lines]
            content = "".join(window)
            cut = False
            if len(content.encode("utf-8")) > max_bytes:
                kept, used = [], 0
                for line in window:
                    used += len(line.encode("utf-8"))
                    if used > max_bytes:
                        break
                    kept.append(line)
                window, cut = kept, True
                content = "".join(kept)
            result |= {
                "content": content,
                "start_line": start_line,
                "end_line": start_line + len(window) - 1 if window else start_line - 1,
                "total_lines": len(lines),
                "truncated": cut or start_line - 1 + len(window) < len(lines),
            }
    await audit(
        deps, "read_file", {"path": real, "bytes": len(result["content"].encode("utf-8"))},
        host_id=host_id, duration_ms=int((time.monotonic() - started) * 1000),
    )
    return result


# --- write_file / patch_file ----------------------------------------------------------------


async def _backup(sftp: asyncssh.SFTPClient, real: str, data: bytes) -> str:
    """
    Copy the old content to `$HOME/.shellpair-backups/<time>__<path>` (0600). Not next to the file:
    conf.d, cron.d and sudoers.d directories load or run whatever is in them. Only when the home
    directory is not writable does the copy go beside the file.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    flat = real.strip("/").replace("/", "_")[-150:]
    home = sftp_mod._text(await sftp.realpath("."))
    folder = posixpath.join(home, ".shellpair-backups")
    for target in (posixpath.join(folder, f"{stamp}__{flat}"), f"{real}.shellpair-bak-{stamp}"):
        try:
            if target.startswith(folder + "/"):
                await sftp.makedirs(folder, asyncssh.SFTPAttrs(permissions=0o700), exist_ok=True)
            async with sftp.open(target, "wb", asyncssh.SFTPAttrs(permissions=0o600)) as f:
                await f.write(data)
            return target
        except asyncssh.SFTPError:
            continue
    raise ToolRefused(
        f"Could not save a backup of {real} (neither ~/.shellpair-backups nor next to the file is "
        "writable). Pass backup=false to change it without one, or fix the permissions."
    )


async def _store(
    sftp: asyncssh.SFTPClient, real: str, data: bytes, old: asyncssh.SFTPAttrs | None
) -> tuple[bool, bool]:
    """
    Write `data` to `real`. Best effort atomic: a temporary file in the same folder, the old mode
    and owner applied, then renamed over the target. When that is not possible (folder not
    writable, no rename extension) the file is rewritten in place. Returns (atomic, owner_changed).
    """
    mode = (
        stat_mod.S_IMODE(old.permissions) if old and old.permissions is not None else 0o644
    )
    folder, name = posixpath.split(real)
    tmp = posixpath.join(folder, f".{name}.shellpair-{secrets.token_hex(4)}")
    atomic = False
    try:
        async with sftp.open(tmp, "wb", asyncssh.SFTPAttrs(permissions=mode)) as f:
            await f.write(data)
        with contextlib.suppress(asyncssh.SFTPError):
            await sftp.chmod(tmp, mode)  # the server's umask may have cut it
        if old and old.uid is not None and old.gid is not None:
            with contextlib.suppress(asyncssh.SFTPError):
                await sftp.chown(tmp, old.uid, old.gid)
        await sftp.posix_rename(tmp, real)
        atomic = True
    except asyncssh.SFTPError:
        with contextlib.suppress(asyncssh.SFTPError):
            await sftp.remove(tmp)
    if not atomic:
        async with sftp.open(real, "wb") as f:  # in place: keeps the inode, mode and owner
            await f.write(data)
        if not old:
            with contextlib.suppress(asyncssh.SFTPError):
                await sftp.chmod(real, mode)
    owner_changed = False
    if old and old.uid is not None:
        with contextlib.suppress(asyncssh.SFTPError):
            new = await sftp.stat(real)
            owner_changed = (new.uid, new.gid) != (old.uid, old.gid)
    return atomic, owner_changed


def _diff(path: str, old: str, new: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f"a{path}", tofile=f"b{path}",
    )
    text = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
    if len(text) > DIFF_MAX:
        text = text[:DIFF_MAX] + "\n… diff truncated …\n"
    return text


async def _change_file(
    deps: AgentDeps,
    host_id: int,
    path: str,
    build: Callable[[str | None], str],
    *,
    tool: str,
    backup: bool,
    expected_revision: str | None,
    approved: bool,
) -> dict:
    """Common path of write_file and patch_file: policy, revision check, backup, store, audit."""
    await _host(deps, host_id)
    started = time.monotonic()
    async with _client(deps, host_id) as sftp:
        real = await sftp_mod.real_target(sftp, path)
        if not approved and file_policy.write_needs_approval(real):
            raise NeedsApproval
        old_attrs: asyncssh.SFTPAttrs | None = None
        old_bytes, old_text = b"", None
        if await sftp.lexists(real):
            old_attrs, old_bytes, old_text = await _read_text_file(sftp, real, MAX_EDIT_BYTES)
            revisions = (
                sftp_mod.revision_of(old_attrs, old_bytes), sftp_mod.revision_of(old_attrs)
            )
            if expected_revision and expected_revision not in revisions:
                raise ToolRefused(
                    f"{real} changed since you read it (it is at revision {revisions[0]}, you "
                    f"have {expected_revision}). Read it again and redo the change."
                )
        else:
            if expected_revision:
                raise ToolRefused(f"{real} does not exist, but expected_revision was given.")
            folder = posixpath.dirname(real)
            if not await sftp.isdir(folder):
                raise ToolRefused(
                    f"The folder {folder} does not exist; create it first (run_command mkdir -p)."
                )
        new_text = build(old_text)
        new_bytes = new_text.encode("utf-8")
        if len(new_bytes) > MAX_EDIT_BYTES:
            raise ToolRefused(f"The new content would be over {MAX_EDIT_BYTES} bytes.")
        if old_attrs is not None and new_bytes == old_bytes:
            return {"path": real, "changed": False, "message": "The file already has this content."}
        backup_path = await _backup(sftp, real, old_bytes) if backup and old_attrs else None
        error = None
        try:
            atomic, owner_changed = await _store(sftp, real, new_bytes, old_attrs)
        except BaseException as e:
            error = e
            raise
        finally:
            await audit(
                deps, tool,
                {
                    "path": real, "bytes": len(new_bytes), "sha256_before": _sha(old_bytes) if old_attrs else None,
                    "sha256_after": _sha(new_bytes) if error is None else None, "backup": backup_path,
                },
                host_id=host_id, exit_status=0 if error is None else 1,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        new_attrs = await sftp.stat(real)
    return {
        "path": real,
        "changed": True,
        "created": old_attrs is None,
        "bytes": len(new_bytes),
        "backup_path": backup_path,
        "atomic": atomic,
        "owner_changed": owner_changed,
        "revision": sftp_mod.revision_of(new_attrs, new_bytes),
        "diff": _diff(real, old_text or "", new_text),
    }


async def write_file(
    deps: AgentDeps,
    host_id: int,
    path: str,
    content: str,
    backup: bool = True,
    expected_revision: str | None = None,
    approved: bool = False,
) -> dict:
    if not isinstance(content, str):
        raise ToolRefused("content must be text.")
    return await _change_file(
        deps, host_id, path, lambda _old: content, tool="write_file", backup=backup,
        expected_revision=expected_revision, approved=approved,
    )


def apply_edits(text: str, edits: list[dict]) -> str:
    """Exact-match replacements on the ORIGINAL text, all or none (see `textedit`)."""
    try:
        return textedit.apply_edits(text, edits)
    except textedit.EditError as e:
        raise ToolRefused(str(e).replace("write it whole", "use write_file")) from e


async def patch_file(
    deps: AgentDeps,
    host_id: int,
    path: str,
    edits: list[dict],
    backup: bool = True,
    expected_revision: str | None = None,
    approved: bool = False,
) -> dict:
    def build(old: str | None) -> str:
        if old is None:
            raise ToolRefused(f"{path} does not exist; use write_file to create it.")
        return apply_edits(old, edits)

    return await _change_file(
        deps, host_id, path, build, tool="patch_file", backup=backup,
        expected_revision=expected_revision, approved=approved,
    )


# --- Streaming ------------------------------------------------------------------------------


_remote_chunks = transfer_mod.remote_chunks
_remove_quietly = transfer_mod.remove_quietly
_rename_over = transfer_mod.rename_over


async def _local_chunks(path) -> AsyncIterator[bytes]:
    f = await asyncio.to_thread(open, path, "rb")
    try:
        while chunk := await asyncio.to_thread(f.read, STREAM_CHUNK):
            yield chunk
    finally:
        await asyncio.to_thread(f.close)


async def _pump(source: AsyncIterator[bytes], write, limit: int) -> int:
    """`transfer.pump` with the agent's refusal: a file that grew past the limit."""
    try:
        return await transfer_mod.pump(source, write, limit)
    except transfer_mod.LimitExceeded as e:
        raise ToolRefused(str(e)) from e


# --- The user's notes: get_file / put_file / notes_* -----------------------------------------------


def _sandbox_error(e: sandbox.SandboxError) -> ToolRefused:
    return ToolRefused(str(e))


async def get_file(
    deps: AgentDeps,
    host_id: int,
    remote_path: str,
    notes_path: str = "",
    approved: bool = False,
) -> dict:
    """Download a file (any content) from a host into the user's notes (`agent/` by default)."""
    await _host(deps, host_id)
    started = time.monotonic()
    async with _client(deps, host_id) as sftp:
        real = await sftp_mod.real_target(sftp, remote_path)
        if not approved and file_policy.read_needs_approval(real):
            raise NeedsApproval
        attrs = await sftp_mod.stat_file(sftp, real)
        size = attrs.size or 0
        try:
            limit = await asyncio.to_thread(sandbox.max_file_bytes)
            name = notes_path or f"{sandbox.AGENT_DIR}/"
            target = await asyncio.to_thread(sandbox.resolve, name)
            if target.is_dir() or name.endswith("/"):
                # A dot name would be hidden from the agent itself: `.bashrc` lands as `bashrc`.
                target = target / (posixpath.basename(real).lstrip(".") or "file")
            if target.exists():
                raise ToolRefused(
                    f"{sandbox.display(target)} already exists in the notes; "
                    "pick another notes_path."
                )
        except sandbox.SandboxError as e:
            raise _sandbox_error(e) from e
        if size > limit:
            raise ToolRefused(
                f"{real} is {size} bytes; the notes allow {limit} for this file "
                "(the per-file limit)."
            )
        fd, part = await asyncio.to_thread(sandbox.new_part, target)
        out = await asyncio.to_thread(open, fd, "wb")
        total, error = 0, None
        try:
            async with sftp.open(real, "rb") as f:
                total = await _pump(
                    _remote_chunks(f), lambda c: asyncio.to_thread(out.write, c), limit
                )
            await asyncio.to_thread(out.close)
            await asyncio.to_thread(part.replace, target)
        except BaseException as e:
            error = e
            raise
        finally:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(out.close)
            if error is not None:
                part.unlink(missing_ok=True)
            shown = sandbox.display(target)
            await audit(
                deps, "get_file", {"path": real, "notes_path": shown, "bytes": total},
                host_id=host_id, exit_status=0 if error is None else 1,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
    return {"remote_path": real, "notes_path": shown, "bytes": total}


async def put_file(
    deps: AgentDeps,
    notes_path: str,
    host_id: int,
    remote_path: str,
    overwrite: bool = False,
    approved: bool = False,
) -> dict:
    """Upload a file from the user's notes to a host."""
    await _host(deps, host_id)
    started = time.monotonic()
    try:
        source = await asyncio.to_thread(sandbox.resolve, notes_path)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    if not source.is_file():
        raise ToolRefused(f"{notes_path!r} is not a file in the notes.")
    size = source.stat().st_size
    async with _client(deps, host_id) as sftp:
        real = await sftp_mod.real_target(sftp, remote_path)
        exists = await sftp.lexists(real)
        if exists and not overwrite:
            raise ToolRefused(f"{real} already exists; pass overwrite=true to replace it.")
        if not approved and (exists or file_policy.write_needs_approval(real)):
            raise NeedsApproval
        old = await sftp.stat(real) if exists else None
        if old is not None and old.permissions is not None and not stat_mod.S_ISREG(old.permissions):
            raise ToolRefused(f"{real} is not a regular file.")
        folder, name = posixpath.split(real)
        tmp = posixpath.join(folder, f".{name}.shellpair-{secrets.token_hex(4)}")
        total, error = 0, None
        mode = stat_mod.S_IMODE(old.permissions) if old and old.permissions is not None else 0o644
        try:
            async with sftp.open(tmp, "wb", asyncssh.SFTPAttrs(permissions=mode)) as f:
                total = await _pump(_local_chunks(source), f.write, size + STREAM_CHUNK)
            with contextlib.suppress(asyncssh.SFTPError):
                await sftp.chmod(tmp, mode)
            await _rename_over(sftp, tmp, real)
        except BaseException as e:
            error = e
            await _remove_quietly(sftp, tmp)
            raise
        finally:
            await audit(
                deps, "put_file", {"path": real, "notes_path": notes_path, "bytes": total},
                host_id=host_id, exit_status=0 if error is None else 1,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
    return {"remote_path": real, "notes_path": notes_path, "bytes": total, "replaced": exists}


async def notes_list(deps: AgentDeps, path: str = "") -> dict:
    try:
        entries = await asyncio.to_thread(sandbox.list_dir, path)
        used = await asyncio.to_thread(sandbox.usage)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    return {"path": path.strip("/"), "entries": entries, "used_bytes": used}


async def notes_read(deps: AgentDeps, path: str) -> dict:
    try:
        content = await asyncio.to_thread(sandbox.read_text, path)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    target = sandbox.resolve(path)
    return {"path": path.strip("/"), "content": content, "revision": sandbox.revision(target)}


async def notes_patch(deps: AgentDeps, path: str, edits: list[dict]) -> dict:
    """Change part of a note: exact find-and-replace edits, all or nothing."""
    try:
        target = await asyncio.to_thread(sandbox.resolve, path)
        before = sandbox.revision(target)
        text = await asyncio.to_thread(sandbox.read_text, path)
        new_text = textedit.apply_edits(text, edits)
        # The operator may have the note open: a save of theirs in between must not be lost.
        if sandbox.revision(target) != before:
            raise ToolRefused(f"{path!r} changed while it was being edited; read it again.")
        await asyncio.to_thread(sandbox.write_text, path, new_text, True)
    except textedit.EditError as e:
        raise ToolRefused(str(e).replace("write it whole", "use notes_write")) from e
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    shown = sandbox.display(target)
    await audit(deps, "notes_patch", {"path": shown, "edits": len(edits)})
    return {"path": shown, "edits": len(edits), "revision": sandbox.revision(target)}


async def notes_move(deps: AgentDeps, src: str, dst: str) -> dict:
    try:
        target = await asyncio.to_thread(sandbox.move, src, dst)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    shown = sandbox.display(target)
    await audit(deps, "notes_move", {"path": src.strip("/"), "to": shown})
    return {"moved": src.strip("/"), "to": shown}


async def notes_search(deps: AgentDeps, query: str) -> dict:
    try:
        return await asyncio.to_thread(sandbox.search, query)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e


async def notes_write(
    deps: AgentDeps, path: str, content: str, overwrite: bool = False
) -> dict:
    try:
        target = await asyncio.to_thread(sandbox.write_text, path, content, overwrite)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    shown = sandbox.display(target)
    await audit(deps, "notes_write", {"path": shown, "bytes": len(content.encode("utf-8"))})
    return {"path": shown, "bytes": len(content.encode("utf-8"))}


async def notes_delete(deps: AgentDeps, path: str) -> dict:
    try:
        await asyncio.to_thread(sandbox.delete, path)
    except sandbox.SandboxError as e:
        raise _sandbox_error(e) from e
    await audit(deps, "notes_delete", {"path": path.strip("/")})
    return {"deleted": path.strip("/")}


# --- clean_backups --------------------------------------------------------------------------

BACKUP_NAME = re.compile(r"\d{8}-\d{6}__.+")


async def clean_backups(
    deps: AgentDeps, host_id: int, older_than_days: int | None = None
) -> dict:
    """
    Delete the backups write_file / patch_file left in `~/.shellpair-backups` on a host: all of them,
    or those older than `older_than_days`. Only files that carry the backup naming are touched.
    No approval card: the agent calls it only when the operator asked for the cleanup (the tool
    description says so).
    """
    await _host(deps, host_id)
    if older_than_days is not None and not 0 <= older_than_days <= 36500:
        raise ToolRefused("older_than_days must be between 0 and 36500 (or left out for all).")
    started = time.monotonic()
    removed: list[str] = []
    kept = freed = 0
    error: BaseException | None = None
    try:
        async with _client(deps, host_id) as sftp:
            folder = posixpath.join(sftp_mod._text(await sftp.realpath(".")), ".shellpair-backups")
            try:
                entries = await sftp.readdir(folder)
            except asyncssh.SFTPNoSuchFile:
                entries = []
            cutoff = None if older_than_days is None else time.time() - older_than_days * 86400
            for entry in sorted(entries, key=lambda e: sftp_mod._text(e.filename)):
                name = sftp_mod._text(entry.filename)
                attrs = entry.attrs
                regular = attrs.type == asyncssh.FILEXFER_TYPE_REGULAR
                if not (regular and BACKUP_NAME.fullmatch(name)):
                    continue
                if cutoff is not None and (attrs.mtime or 0) >= cutoff:
                    kept += 1
                    continue
                await sftp.remove(posixpath.join(folder, name))
                removed.append(name)
                freed += attrs.size or 0
    except BaseException as e:
        error = e
        raise
    finally:
        await audit(
            deps, "clean_backups",
            {"older_than_days": older_than_days, "removed": len(removed), "bytes": freed},
            host_id=host_id, exit_status=0 if error is None else 1,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    return {
        "folder": "~/.shellpair-backups", "removed": removed[:SHOWN_FILES], "removed_count": len(removed),
        "bytes_freed": freed, "kept_count": kept,
    }


# --- transfer -------------------------------------------------------------------------------


async def transfer(
    deps: AgentDeps,
    src_host_id: int,
    dst_host_id: int,
    paths: list[str],
    dst_dir: str,
    overwrite: bool = False,
    approved: bool = False,
) -> dict:
    """Copy files and folders from one attached host to another, streaming through the backend."""
    if src_host_id == dst_host_id:
        raise ToolRefused("Source and destination are the same host: use cp/rsync with run_command.")
    await _host(deps, src_host_id)
    await _host(deps, dst_host_id)
    started = time.monotonic()
    cap = int(settings.SHELLPAIR_TRANSFER_MAX_BYTES)
    async with _client(deps, src_host_id) as s, _client(deps, dst_host_id) as d:
        try:
            plan = await transfer_mod.plan(
                s, d, paths, dst_dir, cap=cap, explain=_explain
            )
        except transfer_mod.TooLarge as e:
            raise ToolRefused(
                f"{e} Do not pull this through the backend: move it directly between the hosts "
                "(the \"Moving data between servers\" rule describes the direct-key "
                "method, which needs the operator's approval)."
            ) from e
        except transfer_mod.TransferRefused as e:
            raise ToolRefused(str(e)) from e
        if plan.conflicts and not overwrite:
            shown = ", ".join(plan.conflicts[:10]) + (" …" if len(plan.conflicts) > 10 else "")
            raise ToolRefused(
                f"These already exist on the destination: {shown}. Nothing was copied. "
                "Pass overwrite=true to replace them (needs the operator's approval)."
            )
        sensitive = any(file_policy.write_needs_approval(real) for real in plan.real_dsts)
        if not approved and (plan.conflicts or sensitive):
            raise NeedsApproval
        result = await transfer_mod.run(
            s, d, plan, cap=cap, timeout=int(settings.SHELLPAIR_TRANSFER_TIMEOUT)
        )
        await audit(
            deps, "transfer",
            {
                "src_host_id": src_host_id, "paths": paths, "dst_dir": plan.dst_dir,
                "files": len(result.files), "planned_files": len(plan.files),
                "bytes": result.bytes, "skipped": len(plan.skipped), "overwrite": overwrite,
            },
            host_id=dst_host_id, exit_status=0 if result.error is None else 1,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    return {
        "ok": result.error is None,
        "error": result.error,
        "dst_dir": plan.dst_dir,
        "files": len(result.files),
        "planned_files": len(plan.files),
        "bytes": result.bytes,
        "copied": result.files[:SHOWN_FILES],
        "skipped": plan.skipped,
    }


# --- Tool registration ----------------------------------------------------------------------


async def _guarded(call):
    """Turn a tool's refusals into model retries and approval needs into Pydantic AI approvals."""
    try:
        return await call
    except ToolRefused as e:
        raise ModelRetry(str(e)) from e
    except NeedsApproval:
        raise ApprovalRequired() from None


def register(agent) -> None:
    """Add the file tools to the agent."""

    @agent.tool(name="read_file")
    async def _read_file_tool(
        ctx: RunContext[AgentDeps],
        host_id: int,
        path: str,
        start_line: int = 1,
        max_lines: int = 400,
        offset: int | None = None,
        max_bytes: int = 65536,
    ) -> dict:
        """
        Read a text file on a host. By default a window of lines: start_line and max_lines. For a
        very large file read a byte range with offset and max_bytes instead. The result has the
        real path, line or byte range, whether more follows (truncated), and a revision to pass
        to write_file / patch_file as expected_revision.

        Args:
            host_id: Id of a host attached to this session.
            path: Absolute path on the host (relative starts at the login directory).
            start_line: First line to return (1-based).
            max_lines: How many lines (max 2000).
            offset: Byte offset; switches to byte-range mode.
            max_bytes: Cap on the returned text (max 262144).
        """
        return await _guarded(
            read_file(
                ctx.deps, host_id, path, start_line, max_lines, offset, max_bytes,
                approved=ctx.tool_call_approved,
            )
        )

    @agent.tool(name="write_file")
    async def _write_file_tool(
        ctx: RunContext[AgentDeps],
        host_id: int,
        path: str,
        content: str,
        backup: bool = True,
        expected_revision: str | None = None,
    ) -> dict:
        """
        Create a text file or replace its whole content on a host. Writes atomically when it can,
        keeps the mode, saves the old content to ~/.shellpair-backups/ on the host, and returns a
        unified diff.

        Args:
            host_id: Id of a host attached to this session.
            path: Absolute path on the host.
            content: The complete new content.
            backup: Keep a copy of the old content (default true).
            expected_revision: The revision from read_file; the write is refused if the file
                changed since.
        """
        return await _guarded(
            write_file(
                ctx.deps, host_id, path, content, backup, expected_revision,
                approved=ctx.tool_call_approved,
            )
        )

    @agent.tool(name="patch_file")
    async def _patch_file_tool(
        ctx: RunContext[AgentDeps],
        host_id: int,
        path: str,
        edits: list[dict],
        backup: bool = True,
        expected_revision: str | None = None,
    ) -> dict:
        """
        Change part of a text file: exact find-and-replace edits applied together. Each edit's
        'old' text must appear in the file exactly once (include surrounding lines to make it
        unique) and edits must not overlap; if any edit fails nothing is changed. Same backup and
        diff as write_file.

        Args:
            host_id: Id of a host attached to this session.
            path: Absolute path of an existing file.
            edits: List of {"old": "text to find", "new": "replacement"}.
            backup: Keep a copy of the old content (default true).
            expected_revision: The revision from read_file; refused if the file changed since.
        """
        return await _guarded(
            patch_file(
                ctx.deps, host_id, path, edits, backup, expected_revision,
                approved=ctx.tool_call_approved,
            )
        )

    @agent.tool(name="transfer")
    async def _transfer_tool(
        ctx: RunContext[AgentDeps],
        src_host_id: int,
        dst_host_id: int,
        paths: list[str],
        dst_dir: str,
        overwrite: bool = False,
    ) -> dict:
        """
        Copy files or folders from one host of this session to another, streaming through the
        backend (SFTP to SFTP, nothing is stored; keeps mode and modification time, skips symbolic
        links and lists them). The whole call is refused up front when the total size is over the
        limit (512 MiB by default): for bigger data see "Moving data between servers" in your
        rules. Permissions are those of each host's login (no sudo): for root-only files tar them
        to a readable place first. Ownership is NOT carried over: every copied file belongs to
        the destination login.

        Args:
            src_host_id: Host to read from.
            dst_host_id: Host to write to (must differ from the source).
            paths: Files or folders on the source host.
            dst_dir: Folder on the destination host that receives them (created if absolute).
            overwrite: Replace files that already exist (needs approval).
        """
        return await _guarded(
            transfer(
                ctx.deps, src_host_id, dst_host_id, paths, dst_dir, overwrite,
                approved=ctx.tool_call_approved,
            )
        )

    @agent.tool(name="clean_backups")
    async def _clean_backups_tool(
        ctx: RunContext[AgentDeps], host_id: int, older_than_days: int | None = None
    ) -> dict:
        """
        Delete the backups that write_file / patch_file keep in ~/.shellpair-backups on a host (all of
        them, or only those older than older_than_days). Runs without an approval card: call it
        ONLY when the operator has asked for the cleanup or agreed to your offer.

        Args:
            host_id: Id of a host attached to this session.
            older_than_days: Only backups older than this many days; leave out for all of them.
        """
        return await _guarded(clean_backups(ctx.deps, host_id, older_than_days))

    @agent.tool(name="get_file")
    async def _get_file_tool(
        ctx: RunContext[AgentDeps], host_id: int, remote_path: str, notes_path: str = ""
    ) -> dict:
        """
        Download a file from a host into the user's notes on the backend (any content, big files
        are fine within the size limit). Never overwrites. Secret files need the
        operator's approval.

        Args:
            host_id: Id of a host attached to this session.
            remote_path: Absolute path of the file on the host.
            notes_path: Where in the notes (a name, or a folder ending with "/"); default:
                the folder agent/ under the file's own name.
        """
        return await _guarded(
            get_file(ctx.deps, host_id, remote_path, notes_path, approved=ctx.tool_call_approved)
        )

    @agent.tool(name="put_file")
    async def _put_file_tool(
        ctx: RunContext[AgentDeps],
        notes_path: str,
        host_id: int,
        remote_path: str,
        overwrite: bool = False,
    ) -> dict:
        """
        Upload a file from the user's notes to a host (atomic; the target folder must exist).
        Replacing an existing file and sensitive paths need the operator's approval.

        Args:
            notes_path: File in the notes.
            host_id: Id of a host attached to this session.
            remote_path: Absolute target path on the host.
            overwrite: Replace the target if it exists (needs approval).
        """
        return await _guarded(
            put_file(
                ctx.deps, notes_path, host_id, remote_path, overwrite,
                approved=ctx.tool_call_approved,
            )
        )

    @agent.tool(name="notes_list")
    async def _notes_list_tool(ctx: RunContext[AgentDeps], path: str = "") -> dict:
        """List a folder of the user's notes ("" = the top)."""
        return await _guarded(notes_list(ctx.deps, path))

    @agent.tool(name="notes_read")
    async def _notes_read_tool(ctx: RunContext[AgentDeps], path: str) -> dict:
        """Read a UTF-8 text file from the user's notes (at most 256 KiB)."""
        return await _guarded(notes_read(ctx.deps, path))

    @agent.tool(name="notes_search")
    async def _notes_search_tool(ctx: RunContext[AgentDeps], query: str) -> dict:
        """
        Find notes: `files` whose name contains the text and `matches`, lines that contain it
        (case ignored, plain text, not a pattern).
        """
        return await _guarded(notes_search(ctx.deps, query))

    @agent.tool(name="notes_write")
    async def _notes_write_tool(
        ctx: RunContext[AgentDeps], path: str, content: str, overwrite: bool = False
    ) -> dict:
        """
        Write a text file into the user's notes (at most 1 MiB): a new note, a draft or a
        generated config to upload with put_file. An existing file needs overwrite=true; to
        change part of one use notes_patch.
        """
        return await _guarded(notes_write(ctx.deps, path, content, overwrite))

    @agent.tool(name="notes_patch")
    async def _notes_patch_tool(ctx: RunContext[AgentDeps], path: str, edits: list[dict]) -> dict:
        """
        Change part of a note without rewriting it: each edit is {"old": text that occurs
        exactly once, "new": its replacement}; all are applied or none.
        """
        return await _guarded(notes_patch(ctx.deps, path, edits))

    @agent.tool(name="notes_move")
    async def _notes_move_tool(ctx: RunContext[AgentDeps], src: str, dst: str) -> dict:
        """Rename or move a file or folder in the user's notes; never replaces what is there."""
        return await _guarded(notes_move(ctx.deps, src, dst))

    @agent.tool(name="notes_delete")
    async def _notes_delete_tool(ctx: RunContext[AgentDeps], path: str) -> dict:
        """
        Delete a file or folder from the user's notes, for good. These are the operator's own
        files: only when the operator asked for it, or for a file you made yourself in this
        conversation.
        """
        return await _guarded(notes_delete(ctx.deps, path))
