from asgiref.sync import async_to_sync
from django.db.models import Count, ProtectedError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST
from rest_framework import viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from apps.terminals import ssh
from apps.terminals.hub import hub

from . import probe, tree
from .models import Credential, Group, Host, Node, Preferences, SSHKey
from .serializers import (
    BookmarkSerializer,
    CredentialSerializer,
    GroupSerializer,
    HostSerializer,
    MoveSerializer,
    NodeSerializer,
    SSHKeySerializer,
)


class GroupViewSet(viewsets.ModelViewSet):
    queryset = Group.objects.annotate(
        host_count=Count("hosts", distinct=True),
        node_count=Count("nodes", distinct=True),
    )
    serializer_class = GroupSerializer

    def perform_destroy(self, instance):
        host_ids = list(instance.hosts.values_list("id", flat=True))
        instance.delete()
        for host_id in host_ids:
            hub.invalidate(host_id)

    @action(detail=True, methods=["get"])
    def tree(self, request: Request, pk=None) -> Response:
        """Folders and hosts of the group, nested, for the sidebar."""
        return Response(tree.build_tree(self.get_object()))

    @action(detail=True, methods=["get"])
    def status(self, request: Request, pk=None) -> Response:
        """
        Which hosts of the group answer on their SSH port now, and when each last did:
        `{host id: {online: true|false|null, last_seen}}` (`probe.py`).
        """
        hosts = list(self.get_object().hosts.all())
        return Response(probe.report(hosts, async_to_sync(probe.online)(hosts)))


class NodeViewSet(viewsets.ModelViewSet):
    queryset = Node.objects.all()
    serializer_class = NodeSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if group := self.request.query_params.get("group"):
            qs = qs.filter(group_id=group)
        return qs

    def perform_destroy(self, instance):
        host_ids = list(
            Host.objects.filter(node_id__in=tree.descendant_node_ids(instance)).values_list(
                "id", flat=True
            )
        )
        instance.delete()
        for host_id in host_ids:
            hub.invalidate(host_id)


class SSHKeyViewSet(viewsets.ModelViewSet):
    """Generate (POST without ``private_key``), import (with it), rename, delete."""

    queryset = SSHKey.objects.annotate(credential_count=Count("credentials"))
    serializer_class = SSHKeySerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError(
                {"detail": "The key is used by credentials; switch or delete them first."}
            ) from None


class CredentialViewSet(viewsets.ModelViewSet):
    queryset = Credential.objects.select_related("ssh_key").annotate(host_count=Count("hosts"))
    serializer_class = CredentialSerializer

    def perform_update(self, serializer):
        credential = serializer.save()
        for host_id in credential.hosts.values_list("id", flat=True):
            hub.invalidate(host_id)


def _with_jumped(host: Host) -> list[int]:
    """The host and every host reached through it: they all connect anew when it changes."""
    ids, level = [host.pk], [host.pk]
    while level:
        level = list(
            Host.objects.filter(jump_host_id__in=level).exclude(pk__in=ids).values_list("pk", flat=True)
        )
        ids += level
    return ids


def _invalidate(host: Host) -> None:
    for host_id in _with_jumped(host):
        hub.invalidate(host_id)


class HostViewSet(viewsets.ModelViewSet):
    queryset = Host.objects.select_related("group", "node")
    serializer_class = HostSerializer

    def perform_update(self, serializer):
        _invalidate(serializer.save())

    def perform_destroy(self, instance):
        stale = _with_jumped(instance)
        instance.delete()
        for host_id in stale:
            hub.invalidate(host_id)

    @action(detail=True, methods=["post"], url_path="reset-host-key")
    def reset_host_key(self, request: Request, pk=None) -> Response:
        """Forget the pinned host key (e.g. after a reinstall); the next connect re-pins it."""
        host = self.get_object()
        host.host_key = ""
        host.save(update_fields=["host_key"])
        _invalidate(host)
        return Response(HostSerializer(host).data)


@require_POST
async def test_connection(request: HttpRequest, pk: int) -> JsonResponse:
    """Open a fresh SSH connection with the stored settings and close it: no command is run."""
    user = await request.auser()
    if not user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    try:
        target = await ssh.load_target(pk)
        conn = await ssh.connect(target)
    except (ssh.ConnectError, ssh.HostKeyMismatch) as e:
        return JsonResponse({"ok": False, "message": str(e)})
    conn.close()
    return JsonResponse(
        {"ok": True, "message": "Connected", "pinned": not target.pinned_host_key}
    )


@api_view(["POST"])
def move_item(request: Request) -> Response:
    """Relocate a folder or host (also to another group) and reorder its new siblings."""
    data = MoveSerializer(data=request.data)
    data.is_valid(raise_exception=True)
    try:
        tree.move(
            data.validated_data["type"], data.validated_data["id"],
            data.validated_data["parent_id"], data.validated_data["before_id"],
            data.validated_data["group_id"],
        )
    except tree.MoveError as e:
        raise ValidationError({"detail": str(e)}) from e
    return Response(status=204)


@api_view(["GET", "PUT"])
def bookmarks(request: Request) -> Response:
    """The sites above the tab bar: read, or replaced as a whole list (its order is the order)."""
    prefs = Preferences.current()
    if request.method == "PUT":
        serializer = BookmarkSerializer(data=request.data, many=True)
        serializer.is_valid(raise_exception=True)
        prefs.data = {**prefs.data, "bookmarks": [dict(b) for b in serializer.validated_data]}
        prefs.save()
    return Response(prefs.data.get("bookmarks", []))
