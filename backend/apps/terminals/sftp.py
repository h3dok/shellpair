"""
SFTP for the file browser: short-lived SFTP channels on the host's shared SSH connection.

Everything runs with the permissions of the host's credential (same as the terminal). Paths are
absolute remote paths; the browser never sees credentials.
"""

import contextlib
import hashlib
import mimetypes
import posixpath
import stat as stat_mod
from collections.abc import AsyncIterator
from dataclasses import dataclass

import asyncssh

from . import ssh
from .hub import hub

CHUNK = 64 * 1024
PREVIEW_LIMIT = 8 * 1024 * 1024  # largest file (bytes) the viewer modal shows
# SVG is left out on purpose: served inline from our origin it could run scripts.
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
}


class SftpError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Entry:
    name: str
    path: str
    type: str  # "dir" | "file" | "link" (a link that does not lead to a directory)
    size: int
    mtime: int | None
    mode: int | None


def translate(e: asyncssh.SFTPError) -> SftpError:
    status = {
        asyncssh.FX_NO_SUCH_FILE: 404,
        asyncssh.FX_NO_SUCH_PATH: 404,
        asyncssh.FX_PERMISSION_DENIED: 403,
        asyncssh.FX_FILE_ALREADY_EXISTS: 409,
    }.get(e.code, 400)
    return SftpError(e.reason or "SFTP error", status)


@contextlib.asynccontextmanager
async def open_client(host_id: int) -> AsyncIterator[asyncssh.SFTPClient]:
    """An SFTP client on the host's connection; SFTP errors become :class:`SftpError`."""
    async with contextlib.AsyncExitStack() as stack:
        try:
            conn = await stack.enter_async_context(hub.lease(host_id))
            sftp = await conn.start_sftp_client()
        except (ssh.ConnectError, ssh.HostKeyMismatch) as e:
            raise SftpError(str(e), 502) from e
        except (asyncssh.Error, OSError) as e:
            raise SftpError(f"SFTP is not available on this host: {e}", 502) from e
        try:
            yield sftp
        except asyncssh.SFTPError as e:
            raise translate(e) from e
        finally:
            sftp.exit()


def _text(value: str | bytes | None) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else (value or "")


async def resolve_dir(sftp: asyncssh.SFTPClient, path: str) -> str:
    """Real path (symlinks and ``..`` resolved) of an existing directory; empty = login directory."""
    real = _text(await sftp.realpath(path or "."))
    attrs = await sftp.stat(real)
    if attrs.permissions is not None and not stat_mod.S_ISDIR(attrs.permissions):
        raise SftpError("Not a directory", 400)
    return real


async def list_dir(sftp: asyncssh.SFTPClient, path: str) -> dict:
    """Entries of a directory (folders first). An empty path means the login directory."""
    real = await resolve_dir(sftp, path)
    entries: list[Entry] = []
    for item in await sftp.readdir(real):
        name = _text(item.filename)
        if name in (".", ".."):
            continue
        attrs = item.attrs
        full = posixpath.join(real, name)
        mode = attrs.permissions
        kind = "file"
        if mode is not None and stat_mod.S_ISLNK(mode):
            kind = "link"
            # A link behaves like what it points to; a broken or special one stays a plain link.
            with contextlib.suppress(asyncssh.SFTPError):
                target = await sftp.stat(full)
                if target.permissions is not None and stat_mod.S_ISDIR(target.permissions):
                    kind = "dir"
                elif target.permissions is not None and stat_mod.S_ISREG(target.permissions):
                    kind, attrs = "file", target
        elif (mode is not None and stat_mod.S_ISDIR(mode)) or attrs.type == asyncssh.FILEXFER_TYPE_DIRECTORY:
            kind = "dir"
        entries.append(
            Entry(
                name=name,
                path=full,
                type=kind,
                size=attrs.size or 0,
                mtime=int(attrs.mtime) if attrs.mtime is not None else None,
                mode=stat_mod.S_IMODE(mode) if mode is not None else None,
            )
        )
    entries.sort(key=lambda e: (e.type != "dir", e.name.lower()))
    return {
        "path": real,
        "parent": None if real == "/" else posixpath.dirname(real),
        "entries": [e.__dict__ for e in entries],
    }


async def stat_file(sftp: asyncssh.SFTPClient, path: str) -> asyncssh.SFTPAttrs:
    """Attributes of a regular file (links are followed); anything else is rejected."""
    attrs = await sftp.stat(path)
    if attrs.permissions is not None and not stat_mod.S_ISREG(attrs.permissions):
        raise SftpError("Not a regular file", 400)
    return attrs


def file_name(path: str) -> str:
    return posixpath.basename(path.rstrip("/")) or "file"


def image_type(path: str) -> str | None:
    return IMAGE_TYPES.get(posixpath.splitext(path)[1].lower())


def guess_type(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


async def preview(sftp: asyncssh.SFTPClient, path: str) -> dict:
    """
    What the viewer modal shows: text (cut at the limit), an image, "binary", or "large" for an
    image over the limit.
    """
    attrs = await stat_file(sftp, path)
    size = attrs.size or 0
    info = {"size": size, "name": file_name(path), "limit": PREVIEW_LIMIT}
    if image_type(path):
        return {**info, "kind": "image" if size <= PREVIEW_LIMIT else "large"}
    async with sftp.open(path, "rb") as f:
        data = await f.read(PREVIEW_LIMIT + 1)
    truncated = len(data) > PREVIEW_LIMIT
    data = data[:PREVIEW_LIMIT]
    if b"\0" in data[:8192]:
        return {**info, "kind": "binary"}
    try:
        content, valid = data.decode("utf-8"), True
    except UnicodeDecodeError:
        content, valid = data.decode("utf-8", errors="replace"), False
    return {
        **info,
        "kind": "text",
        "truncated": truncated,
        "content": content,
        # Saving what the viewer shows must not change bytes it could not show faithfully.
        "editable": valid and not truncated,
        # What a save is checked against (`write_text`); only the whole content has one.
        "revision": None if truncated else revision_of(attrs, data),
    }


def _need(path: object, what: str = "path") -> str:
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise SftpError(f"A {what} is required", 400)
    return path


async def _ensure_absent(sftp: asyncssh.SFTPClient, path: str) -> None:
    if await sftp.lexists(path):
        raise SftpError(f"{path} already exists", 409)


async def make_dir(sftp: asyncssh.SFTPClient, path: object) -> None:
    path = _need(path)
    await _ensure_absent(sftp, path)
    await sftp.mkdir(path)


async def remove(sftp: asyncssh.SFTPClient, path: object) -> None:
    """Delete a file or link, or a folder with everything in it. Links are never followed."""
    path = _need(path)
    if posixpath.normpath(path) == "/":
        raise SftpError("Refusing to delete the root directory", 400)
    attrs = await sftp.lstat(path)
    if attrs.permissions is not None and stat_mod.S_ISDIR(attrs.permissions):
        await sftp.rmtree(path)
    else:
        await sftp.remove(path)


async def move(sftp: asyncssh.SFTPClient, src: object, dst: object) -> None:
    """Rename or move; never replaces an existing destination."""
    src, dst = _need(src), _need(dst, "destination")
    await sftp.lstat(src)
    await _ensure_absent(sftp, dst)
    await sftp.rename(src, dst)


async def copy(sftp: asyncssh.SFTPClient, src: object, dst: object) -> None:
    """Copy a file or folder (recursively) to a path that does not exist yet."""
    src, dst = _need(src), _need(dst, "destination")
    await sftp.stat(src)
    await _ensure_absent(sftp, dst)
    inside = posixpath.normpath(dst).startswith(posixpath.normpath(src).rstrip("/") + "/")
    if inside:
        raise SftpError("Cannot copy a folder into itself", 400)
    await sftp.copy(src, dst, recurse=True)


async def write_text(
    sftp: asyncssh.SFTPClient, path: object, content: object, expected: object = None
) -> dict:
    """
    Replace the content of an existing file in place (keeps its mode and owner). With `expected`
    (the `revision` the editor got from `preview`) a file that changed since is left alone (409).
    """
    path = _need(path)
    if not isinstance(content, str):
        raise SftpError("content must be text", 400)
    data = content.encode()
    if len(data) > PREVIEW_LIMIT:
        raise SftpError(f"Too large to save from the editor (limit {PREVIEW_LIMIT} bytes)", 413)
    attrs = await stat_file(sftp, path)
    if expected:
        async with sftp.open(path, "rb") as f:
            current = await f.read(PREVIEW_LIMIT + 1)
        if revision_of(attrs, current) != expected:
            raise SftpError("The file changed on the host since it was opened", 409)
    async with sftp.open(path, "wb") as f:
        await f.write(data)
    return {"size": len(data), "revision": revision_of(attrs, data)}


async def read_chunks(f: asyncssh.SFTPClientFile) -> AsyncIterator[bytes]:
    while chunk := await f.read(CHUNK):
        yield chunk


def clean_filename(name: str) -> str:
    """Browsers may send a path; only the last component is ever written."""
    base = posixpath.basename(name.replace("\\", "/"))
    if base in ("", ".", ".."):
        raise SftpError("Invalid file name", 400)
    return base


# --- Helpers for the agent's file tools ------------------------------------------------------


async def real_target(sftp: asyncssh.SFTPClient, path: str) -> str:
    """
    The real absolute path a read or write of `path` ends up on: symlinks resolved, and for a file
    that does not exist yet its (resolved) folder plus the name. A relative path starts at the
    login directory.
    """
    path = _need(path)
    if await sftp.lexists(path):
        return _text(await sftp.realpath(path))
    parent, name = posixpath.split(path.rstrip("/"))
    if not name:
        raise SftpError("Invalid path", 400)
    try:
        folder = _text(await sftp.realpath(parent or "."))
    except asyncssh.SFTPError:
        raise SftpError(f"The folder {parent or '.'} does not exist", 404) from None
    return posixpath.join(folder, name)


async def read_head(sftp: asyncssh.SFTPClient, path: str, start: int, count: int) -> bytes:
    """Up to `count` bytes of a file starting at byte `start`."""
    async with sftp.open(path, "rb") as f:
        if start:
            await f.seek(start)
        out = bytearray()
        while len(out) < count:
            chunk = await f.read(min(CHUNK, count - len(out)))
            if not chunk:
                break
            out += chunk
    return bytes(out)


def revision_of(attrs: asyncssh.SFTPAttrs, data: bytes | None = None) -> str:
    """
    Changes whenever the file does; guards concurrent edits. A hash of the content when the whole
    file is at hand ("h..."), else size and modification time ("s...", one-second resolution, so
    it can miss a same-size edit made within the same second).
    """
    if data is not None:
        return "h" + hashlib.sha256(data).hexdigest()[:16]
    return f"s{attrs.size or 0}-{int(attrs.mtime or 0)}"
