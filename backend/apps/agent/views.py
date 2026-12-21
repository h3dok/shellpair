import json
import re

from asgiref.sync import async_to_sync, sync_to_async
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse
from django.views.decorators.http import require_GET, require_POST
from pydantic import ValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.request import Request
from rest_framework.response import Response

from apps.terminals.hub import hub

from . import catalog, chatgpt, claude, mcp_client, panes, runbooks, runs, sse
from .models import AgentSession, AgentSettings, MCPServer, SavedLayout
from .serializers import (
    AgentSessionDetailSerializer,
    AgentSessionSerializer,
    MCPServerSerializer,
    SavedLayoutSerializer,
    merged_headers,
)


@require_POST
async def chat_stream(request: HttpRequest) -> HttpResponse:
    """
    AI SDK `useChat` endpoint: starts an agent run in the backend (`runs.py`) and streams it in the
    Vercel AI data-stream protocol. The body carries only the new turn; the conversation is the
    backend's. Closing the connection does not stop the run. Session auth + Django CSRF.
    """
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    body = request.body
    try:
        session_id = str(json.loads(body).get("id") or "")
    except (ValueError, AttributeError):
        return JsonResponse({"detail": "Invalid JSON body."}, status=422)
    session = await _get_session(session_id)
    if session is None:
        return JsonResponse({"detail": "Session not found."}, status=404)
    try:
        run = await runs.start(session, body)
    except ValidationError as e:
        return JsonResponse({"detail": e.errors(include_url=False)}, status=422)
    except claude.ModelAuthError as e:
        return JsonResponse({"detail": str(e)}, status=503)
    except runs.Busy:
        return JsonResponse(
            {"detail": "The agent is already working in this session.", "code": "busy"}, status=409
        )
    return _streaming_response(run.subscribe())


@require_GET
async def chat_resume(request: HttpRequest, session_id: str) -> HttpResponse:
    """
    The AI SDK's `resumeStream`: the stream of the run in progress from its beginning (a device
    that opened the session later, or lost its connection), or 204 when no run is going.
    """
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    run = runs.active(session_id)
    if run is None:
        return HttpResponse(status=204)
    return _streaming_response(run.subscribe(joining=True))


def _streaming_response(chunks) -> StreamingHttpResponse:
    response = StreamingHttpResponse(sse.with_heartbeat(chunks), content_type="text/event-stream")
    response["x-vercel-ai-ui-message-stream"] = "v1"
    # `no-transform`: the Next.js proxy gzips responses it does not see this on, and gzip holds
    # the stream back until it ends, so the chat would show everything at once.
    response["Cache-Control"] = "no-cache, no-transform"
    response["X-Accel-Buffering"] = "no"
    return response


@sync_to_async
def _get_session(session_id: str) -> AgentSession | None:
    return AgentSession.objects.filter(pk=session_id).first()


async def _session_post(request: HttpRequest, session_id: str):
    """(session, JSON body) of a POST about a session, or the refusal to answer with."""
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    session = await _get_session(session_id)
    if session is None:
        return JsonResponse({"detail": "Session not found."}, status=404)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JsonResponse({"detail": "Invalid JSON body."}, status=400)
    return session, body


@require_POST
async def pane_open(request: HttpRequest, session_id: str) -> JsonResponse:
    """
    Open a pane in the tab: `{"pane": "note:a.md"}`, or `{"terminal": <host id>}` /
    `{"browser": <host id>}` for one more terminal or file browser on a host (the backend picks
    its key). Answers `{pane, panes}`.
    """
    found = await _session_post(request, session_id)
    if isinstance(found, JsonResponse):
        return found
    session, body = found
    hosts = {
        f"{what}_host": host
        for what in ("terminal", "browser")
        if isinstance(host := body.get(what), int) and not isinstance(host, bool)
    }
    try:
        if len(hosts) == 1:
            pane = await panes.add(session.id, **hosts)
        else:
            panes.kind(body.get("pane"))
            pane = await panes.add(session.id, body["pane"])
    except panes.PaneError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    return JsonResponse({"pane": pane, **await _panes(session.id)})


@require_POST
async def pane_close(request: HttpRequest, session_id: str) -> JsonResponse:
    """Close a pane (`{"pane": "7:2"}`); a terminal's shell ends with it. Answers `{panes}`."""
    found = await _session_post(request, session_id)
    if isinstance(found, JsonResponse):
        return found
    session, body = found
    try:
        panes.kind(body.get("pane"))
    except panes.PaneError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    await panes.remove(session.id, body["pane"])
    return JsonResponse(await _panes(session.id))


@require_POST
async def pane_hide(request: HttpRequest, session_id: str) -> JsonResponse:
    """
    Hide a pane from the agent or show it again: `{"pane": "7:2", "hidden": true}`. The agent is
    not told about a hidden pane, cannot read a hidden terminal and never types into one.
    """
    found = await _session_post(request, session_id)
    if isinstance(found, JsonResponse):
        return found
    session, body = found
    try:
        panes.kind(body.get("pane"))
        await panes.hide(session.id, body["pane"], bool(body.get("hidden")))
    except panes.PaneError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    return JsonResponse(await _panes(session.id))


@require_POST
async def pane_attach(request: HttpRequest, session_id: str) -> JsonResponse:
    """
    Give a note or a file of a host to the agent without opening it in the tab, or take it back:
    `{"item": "note:a.md", "attached": true}`. The agent is told about it with the next message.
    """
    found = await _session_post(request, session_id)
    if isinstance(found, JsonResponse):
        return found
    session, body = found
    try:
        panes.kind(body.get("item"))
        await panes.attach(session.id, body["item"], bool(body.get("attached")))
    except panes.PaneError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    return JsonResponse(await _panes(session.id))


async def _panes(session_id: str) -> dict:
    return await panes.state(session_id)


@require_POST
async def tab_closed(request: HttpRequest, session_id: str) -> HttpResponse:
    """
    The tab was closed in a browser: the agent is stopped and the terminals are closed. The
    conversation and the panes stay, so the tab comes back when the session is opened again; a
    question the agent was waiting on stays there to be answered.
    """
    found = await _session_post(request, session_id)
    if isinstance(found, JsonResponse):
        return found
    session, _ = found
    await _end_session(session.id)
    return HttpResponse(status=204)


async def _end_session(session_id: str) -> None:
    await runs.end(session_id)  # first: a run in progress would open its terminal again
    await hub.close_of(session_id)


class AgentSessionViewSet(viewsets.ModelViewSet):
    """
    Sessions (workspace tabs). Create when a tab opens; list/search for the history dialog.
    Query params: ?q= (title, conversation text, host names), ?group=, ?host=, ?has_messages=1.
    The list is the newest first; with ?limit= (and ?offset=) it is a page: `{count, next, results}`.
    """

    pagination_class = LimitOffsetPagination  # no default size: without ?limit= the whole list

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        async_to_sync(runs.sweep)()  # sessions a previous backend process left "running"

    def get_queryset(self):
        qs = AgentSession.objects.prefetch_related("hosts")
        params = self.request.query_params
        if group := params.get("group"):
            qs = qs.filter(group_id=group)
        if host := params.get("host"):
            qs = qs.filter(hosts__id=host)
        if params.get("has_messages") in ("1", "true"):
            qs = qs.filter(message_count__gt=0)
        if q := params.get("q", "").strip():
            qs = qs.filter(
                Q(title__icontains=q) | Q(search_text__icontains=q) | Q(hosts__name__icontains=q)
            )
        # `pk` settles equal times, so a page boundary never repeats or skips a session.
        return qs.order_by("-updated_at", "pk").distinct()

    def get_serializer_class(self):
        return AgentSessionDetailSerializer if self.action == "retrieve" else AgentSessionSerializer

    def destroy(self, request, *args, **kwargs):
        # ?only_if_empty=1: tab cleanup that must never delete a conversation.
        session = self.get_object()
        if request.query_params.get("only_if_empty") and session.message_count > 0:
            return Response(status=status.HTTP_204_NO_CONTENT)
        async_to_sync(_end_session)(session.id)  # nothing of a deleted session goes on
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def steer(self, request, pk=None):
        """
        A message for the run in progress (`runs.steer`): `{"text": "..."}`. 409 `idle` when no
        run is going, so the client sends it as an ordinary message instead.
        """
        session = self.get_object()
        text = request.data.get("text")
        if not isinstance(text, str) or not text.strip():
            return Response({"detail": "Text is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not runs.steer(session.id, text):
            return Response(
                {"detail": "The agent is not working now.", "code": "idle"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def stop(self, request, pk=None):
        """Stop the run in progress; what it did so far stays in the conversation."""
        if not runs.stop(self.get_object().id):
            return Response(
                {"detail": "The agent is not working now.", "code": "idle"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def create(self, request, *args, **kwargs):
        # Idempotent: a retried create of a session returns it instead of failing.
        existing = AgentSession.objects.filter(pk=request.data.get("id")).first()
        if existing is not None:
            return Response(self.get_serializer(existing).data)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def runbook_catalog(request: Request) -> Response:
    """The runbooks for the `/` menu of the chat, in groups (`runbooks.catalog`)."""
    connected = set(MCPServer.objects.filter(enabled=True).values_list("name", flat=True))
    return Response({"groups": runbooks.catalog(connected)})


@api_view(["GET"])
def model_catalog(request: Request) -> Response:
    """
    The chat's model picker: the models of every provider that is set up (cached for a day;
    `?refresh=1` asks again), the effort levels and the choice a new session starts with.
    """
    row = AgentSettings.current()
    models, error = catalog.available(
        row, refresh=request.query_params.get("refresh") in ("1", "true")
    )
    model, effort = catalog.default_choice(row, models)
    return Response(
        {
            "efforts": list(catalog.EFFORTS),
            "models": models,
            "default": {"model": model, "effort": effort},
            "auth": {"configured": bool(catalog.sources(row))},
            "error": error,
        }
    )


def _api_key_state(row: AgentSettings | None, provider: str) -> dict:
    configured = bool(row and row.get_api_key(provider))
    return {
        "configured": configured,
        "hint": row.api_key_hint(provider) if configured else "",
        "updated_at": row.updated_at if configured else None,
    }


@api_view(["GET", "PUT", "DELETE"])
def api_key(request: Request, provider: str) -> Response:
    """
    The user's API key of Anthropic or OpenAI. Write-only: responses carry a hint (last four characters),
    never the key. PUT `{"api_key": "..."}` saves or replaces it, DELETE removes it.
    """
    row = AgentSettings.current()
    if request.method == "PUT":
        value = request.data.get("api_key")
        value = value.strip() if isinstance(value, str) else ""
        if not value or len(value) > 512 or any(c.isspace() for c in value):
            return Response(
                {"api_key": ["Enter the API key as one line, without spaces."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        row = row or AgentSettings()
        row.set_api_key(value, provider)
        row.save()
        catalog.forget_models()
    elif request.method == "DELETE" and row is not None:
        row.set_api_key("", provider)
        row.save()
        catalog.forget_models()
    return Response(_api_key_state(row, provider))


@api_view(["GET", "POST", "PUT", "DELETE"])
def chatgpt_sign_in(request: Request) -> Response:
    """
    The ChatGPT sign-in (`chatgpt.py`). POST begins one and answers `{url}` to open; PUT
    `{"address": "http://127.0.0.1:1455/auth/callback?..."}` completes it; DELETE signs out.
    """
    if request.method == "POST":
        return Response({"url": chatgpt.start()})
    if request.method == "PUT":
        address = request.data.get("address")
        try:
            async_to_sync(chatgpt.finish)(address.strip() if isinstance(address, str) else "")
        except chatgpt.SignInError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        catalog.forget_models()
    elif request.method == "DELETE":
        async_to_sync(chatgpt.sign_out)()
        catalog.forget_models()
    row = AgentSettings.current()
    return Response({"signed_in": bool(row and row.get_api_key("chatgpt"))})


@api_view(["GET", "PUT"])
def local_models(request: Request) -> Response:
    """
    The server with an OpenAI-compatible API. PUT `{"url": "http://host:11434", "api_key": "..."}`;
    an empty url removes it. The key is optional and write-only: left out it stays, "" removes it,
    and it never goes along to another address.
    """
    row = AgentSettings.current()
    if request.method == "PUT":
        url = request.data.get("url")
        url = url.strip() if isinstance(url, str) else None
        if url is None or len(url) > 200 or (url and not re.fullmatch(r"https?://[^\s/]+\S*", url)):
            return Response(
                {"url": ["Enter an address like http://192.168.1.10:11434."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        key = request.data.get("api_key")
        key = key.strip() if isinstance(key, str) else key
        if key is not None and (
            not isinstance(key, str) or len(key) > 512 or any(c.isspace() for c in key)
        ):
            return Response(
                {"api_key": ["Enter the API key as one line, without spaces."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        row = row or AgentSettings()
        if key is not None or url != row.local_url:
            row.set_api_key(key if key and url else "", "local")
        row.local_url = url
        row.save()
        catalog.forget_models()
    return Response(
        {
            "url": row.local_url if row else "",
            "key_hint": row.api_key_hint("local") if row else "",
        }
    )


class MCPServerViewSet(viewsets.ModelViewSet):
    """The external MCP servers (Settings). Header values are write-only."""

    queryset = MCPServer.objects.all()
    serializer_class = MCPServerSerializer


class SavedLayoutViewSet(viewsets.ModelViewSet):
    """The saved layouts. A POST with a name that is taken replaces that layout; PATCH renames."""

    queryset = SavedLayout.objects.all()
    serializer_class = SavedLayoutSerializer
    http_method_names = ["get", "post", "patch", "delete"]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row, created = SavedLayout.objects.update_or_create(
            name=serializer.validated_data["name"],
            defaults={"data": serializer.validated_data["data"]},
        )
        return Response(
            self.get_serializer(row).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


async def _json_body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


@require_POST
async def mcp_test(request: HttpRequest, pk: int | None = None) -> JsonResponse:
    """
    Connect to an MCP server and list its tools. For a saved server (`pk`) the stored settings are
    used; otherwise the body's `url` and `headers`, where a blank header value falls back to the
    stored one when `id` names a saved server (so an edit can be tested without retyping secrets).
    """
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    body = await _json_body(request)
    saved_id = pk or body.get("id")
    saved = None
    if saved_id:
        saved = await MCPServer.objects.filter(pk=saved_id).afirst()
        if saved is None:
            return JsonResponse({"detail": "Not found."}, status=404)
    if pk is not None:
        url, headers = saved.url, saved.get_headers()
    else:
        url = body.get("url") or (saved.url if saved else "")
        sent = body.get("headers")
        if sent is None:
            headers = saved.get_headers() if saved else {}
        else:
            try:
                headers = merged_headers(sent, saved.get_headers() if saved else {})
            except Exception as e:  # noqa: BLE001 - a validation error becomes the test's answer
                return JsonResponse({"ok": False, "message": str(getattr(e, "detail", e)), "tools": [], "server": None})
    return JsonResponse(await mcp_client.probe(url, headers))
