from django.http import HttpResponse
from rest_framework import status as http
from rest_framework import viewsets
from rest_framework.decorators import action, api_view
from rest_framework.request import Request
from rest_framework.response import Response

from . import status as vpn_status
from .models import Peer, Server, Tunnel
from .serializers import PeerSerializer, ServerSerializer, TunnelSerializer


class TunnelViewSet(viewsets.ModelViewSet):
    """Outgoing tunnels (Settings → WG Client). They belong to the instance, not to a user: any
    signed-in operator manages them (see models.py)."""

    queryset = Tunnel.objects.all()
    serializer_class = TunnelSerializer

    @action(detail=True, methods=["get"])
    def config(self, request: Request, pk: str | None = None) -> Response:
        """The whole configuration with its keys, for the edit form. The operator pasted it
        here himself, so he may see it again; it is asked for when the form opens and is in
        no list."""
        return Response({"config": self.get_object().config_text()})


class PeerViewSet(viewsets.ModelViewSet):
    """Clients of this ShellPair's WireGuard server."""

    queryset = Peer.objects.all()
    serializer_class = PeerSerializer

    @action(detail=True, methods=["post"])
    def rotate(self, request: Request, pk: str | None = None) -> Response:
        """New keys for a peer whose configuration was lost or leaked. The old ones stop
        working at once; the answer carries the new configuration, once."""
        peer = self.get_object()
        server = Server.load()
        if server is None:
            return Response({"detail": "The server is not set up."}, status=http.HTTP_409_CONFLICT)
        private = peer.new_keys()
        peer.save()
        peer.config = peer.client_config(server, private)
        return Response(self.get_serializer(peer).data)


@api_view(["GET", "PUT", "DELETE"])
def server(request: Request) -> Response | HttpResponse:
    """The one WireGuard server of the instance. GET before it is set up answers `null`."""
    current = Server.load()
    if request.method == "GET":
        if current is None:
            # DRF renders None as an empty body; the client expects JSON.
            return HttpResponse("null", content_type="application/json")
        return Response(ServerSerializer(current).data)
    if request.method == "DELETE":
        if Peer.objects.exists():
            return Response(
                {"detail": "Delete the peers first: their configurations point at this server."},
                status=http.HTTP_409_CONFLICT,
            )
        if current:
            current.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)
    serializer = ServerSerializer(current, data=request.data, partial=current is not None)
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(serializer.data)


@api_view(["GET"])
def status(request: Request) -> Response:
    """Tunnels with their live state. No keys: the agent's report does not carry any."""
    return Response(vpn_status.payload())
