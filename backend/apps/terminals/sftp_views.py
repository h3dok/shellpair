"""HTTP API of the file browser (`/api/sftp/hosts/<id>/…`). Session auth; POST needs CSRF."""

import json
import logging
from contextlib import AsyncExitStack

import asyncssh
from django.conf import settings
from django.http import HttpRequest, JsonResponse, StreamingHttpResponse
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST

from . import sftp, ssh, transfer

log = logging.getLogger(__name__)


def _error(message: str, status: int, **extra) -> JsonResponse:
    return JsonResponse({"detail": message, **extra}, status=status)


async def _refusal(request: HttpRequest, host_id: int) -> JsonResponse | None:
    user = await request.auser()
    if not user.is_authenticated:
        return _error("Authentication required.", 403)
    if not await ssh.host_exists(host_id):
        return _error("Host not found.", 404)
    return None


def _path(request: HttpRequest) -> str:
    return request.GET.get("path", "")


@require_GET
async def list_dir(request: HttpRequest, host_id: int) -> JsonResponse:
    if refusal := await _refusal(request, host_id):
        return refusal
    try:
        async with sftp.open_client(host_id) as client:
            return JsonResponse(await sftp.list_dir(client, _path(request)))
    except sftp.SftpError as e:
        return _error(str(e), e.status)


@require_GET
async def read_file(request: HttpRequest, host_id: int) -> JsonResponse:
    """Content for the viewer modal."""
    if refusal := await _refusal(request, host_id):
        return refusal
    path = _path(request)
    try:
        async with sftp.open_client(host_id) as client:
            return JsonResponse(await sftp.preview(client, path))
    except sftp.SftpError as e:
        return _error(str(e), e.status)


@require_GET
async def download(request: HttpRequest, host_id: int) -> StreamingHttpResponse | JsonResponse:
    """Streams a file; `?inline=1` serves images for display instead of as a download."""
    if refusal := await _refusal(request, host_id):
        return refusal
    path = _path(request)
    inline_type = sftp.image_type(path) if request.GET.get("inline") else None

    # The SFTP channel must outlive this function: the generator below closes it.
    stack = AsyncExitStack()
    try:
        client = await stack.enter_async_context(sftp.open_client(host_id))
        attrs = await sftp.stat_file(client, path)
        f = await client.open(path, "rb")
    except (sftp.SftpError, asyncssh.SFTPError) as e:
        await stack.aclose()
        err = sftp.translate(e) if isinstance(e, asyncssh.SFTPError) else e
        return _error(str(err), err.status)
    except BaseException:
        await stack.aclose()
        raise

    async def body():
        try:
            async for chunk in sftp.read_chunks(f):
                yield chunk
        finally:
            await f.close()
            await stack.aclose()

    response = StreamingHttpResponse(body(), content_type=inline_type or "application/octet-stream")
    if attrs.size is not None:
        response["Content-Length"] = str(attrs.size)
    response["Content-Disposition"] = content_disposition_header(
        as_attachment=inline_type is None, filename=sftp.file_name(path)
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@require_POST
async def upload(request: HttpRequest, host_id: int) -> JsonResponse:
    """Multipart upload of one or more `file` parts into the directory `?path=`."""
    if refusal := await _refusal(request, host_id):
        return refusal
    files = request.FILES.getlist("file")
    if not files:
        return _error("No file in the request.", 400)
    overwrite = request.GET.get("overwrite") == "1"
    try:
        names = [sftp.clean_filename(f.name or "") for f in files]
        async with sftp.open_client(host_id) as client:
            directory = await sftp.resolve_dir(client, _path(request))
            targets = [f"{directory.rstrip('/')}/{n}" for n in names]
            if not overwrite:
                existing = [n for n, t in zip(names, targets, strict=True) if await client.exists(t)]
                if existing:
                    return _error("File already exists.", 409, exists=existing)
            for upload_file, target in zip(files, targets, strict=True):
                async with client.open(target, "wb") as out:
                    for chunk in upload_file.chunks(sftp.CHUNK):
                        await out.write(chunk)
        log.info("sftp upload host=%s files=%s dir=%s", host_id, names, directory)
    except sftp.SftpError as e:
        return _error(str(e), e.status)
    return JsonResponse({"uploaded": names, "path": directory})


def _post_action(name: str, op):
    """A JSON POST that runs ``op(client, body)`` on the host's SFTP channel."""

    @require_POST
    async def view(request: HttpRequest, host_id: int) -> JsonResponse:
        if refusal := await _refusal(request, host_id):
            return refusal
        try:
            body = json.loads(request.body or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return _error("Invalid JSON body.", 400)
        try:
            async with sftp.open_client(host_id) as client:
                result = await op(client, body)
        except sftp.SftpError as e:
            return _error(str(e), e.status)
        log.info("sftp %s host=%s path=%s", name, host_id, body.get("path"))
        return JsonResponse(result)

    view.__name__ = name
    return view


async def _mkdir(client, body) -> dict:
    await sftp.make_dir(client, body.get("path"))
    return {}


async def _delete(client, body) -> dict:
    await sftp.remove(client, body.get("path"))
    return {}


async def _move(client, body) -> dict:
    await sftp.move(client, body.get("path"), body.get("to"))
    return {}


async def _copy(client, body) -> dict:
    await sftp.copy(client, body.get("path"), body.get("to"))
    return {}


async def _write(client, body) -> dict:
    return await sftp.write_text(
        client, body.get("path"), body.get("content"), body.get("revision")
    )


mkdir = _post_action("mkdir", _mkdir)
delete = _post_action("delete", _delete)
move = _post_action("move", _move)
copy = _post_action("copy", _copy)
write = _post_action("write", _write)


@require_POST
async def transfer_files(request: HttpRequest) -> JsonResponse:
    """
    Copy files and folders from one host to another (`{src_host, dst_host, paths,
    dst_dir, overwrite}`), through the backend. Files that already exist on the destination are a
    409 listing them (`exists`) until the request is repeated with `overwrite`.
    """
    user = await request.auser()
    if not user.is_authenticated:
        return _error("Authentication required.", 403)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _error("Invalid JSON body.", 400)
    src, dst = body.get("src_host"), body.get("dst_host")
    if not all(isinstance(h, int) and not isinstance(h, bool) for h in (src, dst)):
        return _error("src_host and dst_host are required.", 400)
    if src == dst:
        return _error("Source and destination are the same host.", 400)
    for host_id in (src, dst):
        if not await ssh.host_exists(host_id):
            return _error("Host not found.", 404)
    paths, dst_dir, overwrite = body.get("paths"), body.get("dst_dir"), bool(body.get("overwrite"))
    cap = int(settings.SHELLPAIR_TRANSFER_MAX_BYTES)
    try:
        async with (
            sftp.open_client(src) as s,
            sftp.open_client(dst) as d,
        ):
            try:
                plan = await transfer.plan(s, d, paths, dst_dir, cap=cap)
            except transfer.TooLarge as e:
                return _error(str(e), 413)
            except transfer.TransferRefused as e:
                return _error(str(e), 400)
            if plan.conflicts and not overwrite:
                return _error("Files already exist.", 409, exists=plan.conflicts[:50])
            result = await transfer.run(
                s, d, plan, cap=cap, timeout=int(settings.SHELLPAIR_TRANSFER_TIMEOUT)
            )
    except sftp.SftpError as e:
        return _error(str(e), e.status)
    log.info(
        "sftp transfer %s -> %s dir=%s files=%s/%s error=%s",
        src, dst, plan.dst_dir, len(result.files), len(plan.files), result.error,
    )
    return JsonResponse(
        {
            "ok": result.error is None,
            "error": result.error,
            "dst_dir": plan.dst_dir,
            "files": len(result.files),
            "planned_files": len(plan.files),
            "bytes": result.bytes,
            "skipped": plan.skipped,
        }
    )
