"""
Copy files and folders from one host to another through the backend (SFTP to SFTP).

Shared by the agent's `transfer` tool and the file browser (`POST /api/sftp/transfer/`): the
caller opens two SFTP clients, asks for a `plan` (what would be copied, what already exists),
decides about overwriting and approvals itself, then `run`s it. Nothing is stored on the backend:
chunks go through a small queue, every file is written under a temporary name and renamed into
place, and a failed copy leaves no temporary file behind. Symbolic links are skipped, mode and
modification time are kept, ownership is not (the files belong to the destination login).
"""

import asyncio
import contextlib
import posixpath
import secrets
import stat as stat_mod
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import asyncssh

from . import sftp as sftp_mod

STREAM_CHUNK = 256 * 1024
QUEUE_DEPTH = 8  # chunks in flight between the reader and the writer: ~2 MiB of memory per file
MAX_FILES = 5000
SHOWN_FILES = 50


class TransferRefused(Exception):
    """The copy cannot be done (or went wrong); the message is meant to be read."""


class LimitExceeded(TransferRefused):
    """A file grew past the size limit while it was copied."""


class TooLarge(TransferRefused):
    """The whole copy is over the size limit; nothing was copied."""


@dataclass
class File:
    src: str
    dst: str
    size: int
    mode: int | None
    mtime: float | None


@dataclass
class Plan:
    files: list[File] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)  # destination folders to create (parents first)
    skipped: list[str] = field(default_factory=list)  # sources that are not copied, and why
    total: int = 0
    dst_dir: str = ""  # the real destination folder
    create: bool = False  # ... and whether it has to be created
    conflicts: list[str] = field(default_factory=list)  # destination files that already exist
    real_dsts: list[str] = field(default_factory=list)  # real path of every destination file


@dataclass
class Result:
    files: list[dict] = field(default_factory=list)  # copied so far: {src, dst, bytes}
    bytes: int = 0
    error: str | None = None


# --- Streaming ------------------------------------------------------------------------------


async def remote_chunks(f: asyncssh.SFTPClientFile) -> AsyncIterator[bytes]:
    while chunk := await f.read(STREAM_CHUNK):
        yield chunk


async def pump(source: AsyncIterator[bytes], write, limit: int) -> int:
    """
    Copy chunks from `source` into `write` through a small queue, so reading and writing overlap
    and memory stays at about QUEUE_DEPTH chunks. Stops with LimitExceeded above `limit` bytes.
    """
    queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=QUEUE_DEPTH)

    async def produce() -> None:
        try:
            async for chunk in source:
                await queue.put(chunk)
        finally:
            await queue.put(None)

    producer = asyncio.create_task(produce())
    total = 0
    try:
        while (chunk := await queue.get()) is not None:
            total += len(chunk)
            if total > limit:
                raise LimitExceeded(
                    f"The file grew past the size limit ({limit} bytes) while it was copied."
                )
            await write(chunk)
        await producer  # re-raises a read error
    except BaseException:
        producer.cancel()
        with contextlib.suppress(BaseException):
            await producer
        raise
    return total


async def remove_quietly(sftp: asyncssh.SFTPClient, path: str) -> None:
    with contextlib.suppress(asyncssh.Error, OSError):
        await asyncio.shield(sftp.remove(path))


async def rename_over(sftp: asyncssh.SFTPClient, tmp: str, dst: str) -> None:
    try:
        await sftp.posix_rename(tmp, dst)
    except asyncssh.SFTPError:
        if await sftp.lexists(dst):  # no rename-over extension: replace in two steps
            await sftp.remove(dst)
        await sftp.rename(tmp, dst)


# --- Plan -----------------------------------------------------------------------------------


async def _walk(sftp: asyncssh.SFTPClient, src: str, dst: str, plan: Plan, max_files: int) -> None:
    attrs = await sftp.lstat(src)
    mode = attrs.permissions
    if mode is not None and stat_mod.S_ISLNK(mode):
        plan.skipped.append(f"{src} (symbolic link)")
    elif mode is not None and stat_mod.S_ISDIR(mode):
        plan.dirs.append(dst)
        names = sorted(
            sftp_mod._text(i.filename)
            for i in await sftp.readdir(src)
            if sftp_mod._text(i.filename) not in (".", "..")
        )
        for name in names:
            await _walk(sftp, posixpath.join(src, name), posixpath.join(dst, name), plan, max_files)
            if len(plan.files) > max_files:
                raise TransferRefused(
                    f"More than {max_files} files: pack them first (tar) and move the archive."
                )
    elif mode is not None and stat_mod.S_ISREG(mode):
        size = attrs.size or 0
        plan.files.append(File(src, dst, size, stat_mod.S_IMODE(mode), attrs.mtime))
        plan.total += size
    else:
        plan.skipped.append(f"{src} (not a regular file)")


async def plan(
    s: asyncssh.SFTPClient,
    d: asyncssh.SFTPClient,
    paths: list[str],
    dst_dir: str,
    *,
    cap: int,
    max_files: int = MAX_FILES,
    explain: Callable[[sftp_mod.SftpError], str] = str,
) -> Plan:
    """
    Look at both sides before anything is written: what would be copied and where, and which
    destination files already exist (`conflicts`; replacing them is the caller's decision).
    Raises TransferRefused (TooLarge over `cap` bytes).
    """
    if not paths or not all(isinstance(p, str) and p.strip() for p in paths):
        raise TransferRefused("paths must be a non-empty list of remote paths on the source host.")
    dst_dir = sftp_mod._need(dst_dir, "dst_dir")
    result = Plan(create=not await d.lexists(dst_dir))
    if result.create:
        if not dst_dir.startswith("/"):
            raise TransferRefused("dst_dir does not exist; give an absolute path so it can be created.")
        result.dst_dir = posixpath.normpath(dst_dir)
    else:
        result.dst_dir = await sftp_mod.resolve_dir(d, dst_dir)
    for p in paths:
        name = posixpath.basename(p.rstrip("/"))
        if not name:
            raise TransferRefused(f"Cannot transfer {p!r}.")
        try:
            await _walk(s, p, posixpath.join(result.dst_dir, name), result, max_files)
        except asyncssh.SFTPError as e:
            raise TransferRefused(f"Source {p}: {explain(sftp_mod.translate(e))}") from e
    if result.total > cap:
        raise TooLarge(f"{result.total} bytes to transfer, over the limit of {cap}.")
    if not result.files and not result.dirs:
        raise TransferRefused("Nothing to transfer: " + ("; ".join(result.skipped) or "no files found."))
    for file in result.files:
        if await d.lexists(file.dst):
            result.conflicts.append(file.dst)
            result.real_dsts.append(sftp_mod._text(await d.realpath(file.dst)))
        else:
            result.real_dsts.append(file.dst)
    return result


# --- Copy -----------------------------------------------------------------------------------


async def _copy_one(
    s: asyncssh.SFTPClient, d: asyncssh.SFTPClient, item: File, budget: int
) -> int:
    """One file: stream into a temporary name next to the target, then rename it into place."""
    folder, name = posixpath.split(item.dst)
    tmp = posixpath.join(folder, f".{name}.shellpair-xfer-{secrets.token_hex(4)}")
    try:
        async with s.open(item.src, "rb") as fin, d.open(
            tmp, "wb", asyncssh.SFTPAttrs(permissions=0o600)
        ) as fout:
            total = await pump(remote_chunks(fin), fout.write, budget)
        if item.mode is not None:
            with contextlib.suppress(asyncssh.SFTPError):
                await d.chmod(tmp, item.mode)
        if item.mtime is not None:
            with contextlib.suppress(asyncssh.SFTPError):
                await d.utime(tmp, (item.mtime, item.mtime))
        await rename_over(d, tmp, item.dst)
        return total
    except BaseException:
        await remove_quietly(d, tmp)
        raise


async def run(
    s: asyncssh.SFTPClient, d: asyncssh.SFTPClient, plan: Plan, *, cap: int, timeout: int
) -> Result:
    """
    Do what `plan` says. Never raises for a failed copy: the result carries `error` and what was
    copied before it (a partial copy is reported, not rolled back).
    """
    result = Result()
    try:
        async with asyncio.timeout(timeout):
            if plan.create:
                await d.makedirs(plan.dst_dir, exist_ok=True)
            for folder in plan.dirs:
                await d.makedirs(folder, exist_ok=True)
            for item in plan.files:
                result.bytes += await _copy_one(s, d, item, cap - result.bytes)
                result.files.append({"src": item.src, "dst": item.dst, "bytes": item.size})
    except TimeoutError:
        result.error = f"Timed out after {timeout} s."
    except TransferRefused as e:
        result.error = str(e)
    except (asyncssh.Error, OSError) as e:
        result.error = f"Copy failed: {e}"
    return result

