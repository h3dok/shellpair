"""The operator's view of the agent's memory (Settings → Agent): read and edit AGENTS.md."""

from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from . import memory


def _state() -> dict:
    return {"content": memory.read(), "revision": memory.revision(), "max_bytes": memory.MAX_BYTES}


@api_view(["GET", "PUT"])
def memory_file(request: Request) -> Response:
    """
    GET returns the text and its `revision`. PUT `{"content", "revision"}` replaces it
    (`revision` "" = the file must not exist yet; omitted = overwrite): a stale one is a 409
    that carries the current text.
    """
    try:
        if request.method == "PUT":
            content = request.data.get("content")
            if not isinstance(content, str):
                return Response({"content": ["Send the file as text."]}, status=400)
            try:
                memory.write(content, expected_revision=request.data.get("revision"))
            except memory.MemoryConflict as e:
                return Response({"detail": str(e), **_state()}, status=status.HTTP_409_CONFLICT)
        return Response(_state())
    except memory.MemoryError_ as e:
        return Response({"detail": str(e)}, status=400)
