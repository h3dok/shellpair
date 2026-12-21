"""The notes API: the signed-in user's own file tree (`store.Store`), nothing shared."""

from pathlib import PurePosixPath

from django.http import FileResponse
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from . import store


def _store(request: Request) -> store.Store:
    notes = store.Store()
    notes.ensure()
    return notes


def _error(e: store.NotesError) -> Response:
    if isinstance(e, store.NotesMissing):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(e, (store.NotesConflict, store.NotesExists)):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return Response({"detail": str(e)}, status=code)


def _path(request: Request, key: str = "path") -> str:
    value = request.data.get(key) if request.method not in ("GET", "DELETE") else None
    value = value if value is not None else request.query_params.get(key)
    if not isinstance(value, str) or not value.strip():
        raise store.NotesError(f"`{key}` is required.")
    return value


@api_view(["GET"])
def tree(request: Request) -> Response:
    return Response({"nodes": _store(request).tree()})


@api_view(["GET"])
def search(request: Request) -> Response:
    """
    `?q=`: notes by name and by a line of their text (the operator sees hidden ones too);
    `&under=<folder>`: only in that folder.
    """
    try:
        found = _store(request).search(
            request.query_params.get("q", ""), under=request.query_params.get("under", "")
        )
    except store.NotesError as e:
        return Response({"detail": str(e)}, status=400)
    return Response(found)


@api_view(["GET", "PUT", "DELETE"])
def file(request: Request) -> Response:
    """
    `?path=` is relative to the user's notes. GET returns the text (`content: null` when the
    file is not editable text) and its `revision`. PUT `{"path", "content", "revision"}` creates
    or replaces it (`revision` "" = it must not exist yet; omitted = overwrite): a stale one is
    a 409 that carries the current state. DELETE removes a file or a folder with its content.
    """
    notes = _store(request)
    try:
        path = _path(request)
        if request.method == "DELETE":
            notes.delete(path)
            return Response(status=status.HTTP_204_NO_CONTENT)
        if request.method == "PUT":
            content = request.data.get("content")
            if not isinstance(content, str):
                return Response({"detail": "Send the file as text."}, status=400)
            try:
                notes.write_text(path, content, expected_revision=request.data.get("revision"))
            except store.NotesConflict as e:
                return Response({"detail": str(e), **notes.read(path)}, status=409)
        return Response(notes.read(path))
    except store.NotesError as e:
        return _error(e)


@api_view(["GET"])
def raw(request: Request) -> Response | FileResponse:
    """The file's bytes: a download, or with `?inline=1` an image / PDF for display."""
    notes = _store(request)
    try:
        path = notes.file(_path(request))
    except store.NotesError as e:
        return _error(e)
    kind = store.inline_type(path.name) if request.query_params.get("inline") else None
    response = FileResponse(
        path.open("rb"),
        as_attachment=kind is None,
        filename=path.name,
        content_type=kind or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    if kind:
        response["X-Frame-Options"] = "SAMEORIGIN"  # a PDF is shown in a frame of our own page
    return response


@api_view(["POST"])
def upload(request: Request) -> Response:
    """Multipart `file` parts into the folder `?path=` ("" = the root); `?overwrite=1` replaces."""
    notes = _store(request)
    files = request.FILES.getlist("file")
    if not files:
        return Response({"detail": "No file in the request."}, status=400)
    folder = request.query_params.get("path", "")
    overwrite = request.query_params.get("overwrite") == "1"
    try:
        names = [PurePosixPath((f.name or "").replace("\\", "/")).name for f in files]
        if not all(names):
            raise store.NotesError("A file has no name.")
        targets = [f"{folder}/{n}" if folder else n for n in names]
        if not overwrite:
            existing = [n for n, t in zip(names, targets, strict=True) if notes.resolve(t).exists()]
            if existing:
                return Response({"detail": "File already exists.", "exists": existing}, status=409)
        for f, target in zip(files, targets, strict=True):
            notes.write_chunks(target, f.chunks(), overwrite=True)
    except store.NotesError as e:
        return _error(e)
    return Response({"uploaded": targets})


@api_view(["POST"])
def folder(request: Request) -> Response:
    """Create a folder `{"path"}` (with its parents)."""
    notes = _store(request)
    try:
        return Response({"path": notes.display(notes.make_dir(_path(request)))}, status=201)
    except store.NotesError as e:
        return _error(e)


@api_view(["POST"])
def move(request: Request) -> Response:
    """Rename or move `{"from", "to"}`; an existing `to` is never replaced."""
    notes = _store(request)
    try:
        return Response({"path": notes.display(notes.move(_path(request, "from"), _path(request, "to")))})
    except store.NotesError as e:
        return _error(e)
