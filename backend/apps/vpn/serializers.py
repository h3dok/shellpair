from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from . import conf, networks
from .models import Peer, Server, Tunnel


def clean_or_400(instance, field: str) -> None:
    """Model.clean() speaks in whole messages; show them at ``field`` of the form."""
    try:
        instance.full_clean(validate_unique=False)  # unique names: the serializer's validators
    except DjangoValidationError as e:
        raise serializers.ValidationError({field: e.messages}) from None


class TunnelSerializer(serializers.ModelSerializer):
    """A tunnel is a pasted `.conf` with a name. The keys arrive inside `config` and are not
    in these answers; the edit form reads the whole file back from `…/<id>/config/`."""

    config = serializers.CharField(
        write_only=True, required=False, allow_blank=True, trim_whitespace=False
    )
    # The file had a PresharedKey line (stored encrypted and used; never returned).
    has_preshared_key = serializers.SerializerMethodField()
    # IPv6 entries of the imported file that were left out; only in the answer to a save.
    ignored = serializers.SerializerMethodField()

    class Meta:
        model = Tunnel
        fields = [
            "id", "name", "enabled", "interface", "public_key", "addresses", "endpoint",
            "allowed_ips", "has_preshared_key", "config", "ignored", "created_at",
        ]
        read_only_fields = ["interface", "public_key", "addresses", "endpoint", "allowed_ips"]

    def get_has_preshared_key(self, obj: Tunnel) -> bool:
        return bool(obj.preshared_key_encrypted)

    def get_ignored(self, obj: Tunnel) -> list[str]:
        return getattr(obj, "ignored", [])

    def validate(self, attrs: dict) -> dict:
        if self.instance is None and not attrs.get("config", "").strip():
            raise serializers.ValidationError(
                {"config": "Paste the client configuration from the WireGuard server."}
            )
        return attrs

    def create(self, validated_data: dict) -> Tunnel:
        return self._save(Tunnel(), validated_data)

    def update(self, instance: Tunnel, validated_data: dict) -> Tunnel:
        return self._save(instance, validated_data)

    def _save(self, tunnel: Tunnel, data: dict) -> Tunnel:
        text = data.pop("config", "")
        ignored: list[str] = []
        if text.strip():
            try:
                ignored = tunnel.apply_config(conf.parse(text))
            except ValueError as e:
                raise serializers.ValidationError({"config": [str(e)]}) from None
        for attr, value in data.items():
            setattr(tunnel, attr, value)
        clean_or_400(tunnel, "config")
        tunnel.save()
        tunnel.ignored = ignored
        return tunnel


class ServerSerializer(serializers.ModelSerializer):
    address = serializers.CharField(read_only=True)
    endpoint = serializers.CharField(read_only=True)
    peer_count = serializers.SerializerMethodField()

    class Meta:
        model = Server
        fields = [
            "enabled", "host", "port", "subnet", "endpoint", "public_key", "address", "peer_count",
        ]
        read_only_fields = ["public_key"]
        extra_kwargs = {
            "subnet": {"required": False},
            "port": {"required": False, "min_value": 1, "max_value": 65535},
        }

    def get_peer_count(self, obj: Server) -> int:
        return Peer.objects.count()

    def save(self, **kwargs) -> Server:
        server = self.instance or Server(pk=1)
        for attr, value in self.validated_data.items():
            setattr(server, attr, value)
        server.ensure_key()
        clean_or_400(server, "subnet")
        server.save()
        self.instance = server
        return server


class PeerSerializer(serializers.ModelSerializer):
    """`config` (the client's wg-quick file, with its private key) is in the answer to a create
    and to `rotate` only: the private key is not stored, so it cannot be shown again."""

    config = serializers.SerializerMethodField()

    class Meta:
        model = Peer
        fields = [
            "id", "name", "enabled", "ui_access", "public_key", "address", "config", "created_at",
        ]
        read_only_fields = ["public_key", "address"]

    def get_config(self, obj: Peer) -> str | None:
        return getattr(obj, "config", None)

    def create(self, data: dict) -> Peer:
        server = Server.load()
        if server is None:
            raise serializers.ValidationError({"name": ["Set up the server first."]})
        peer = Peer(**data)
        private = peer.new_keys()
        try:
            peer.address = networks.next_address(
                server.subnet, Peer.objects.values_list("address", flat=True)
            )
        except ValueError as e:
            raise serializers.ValidationError({"name": [str(e)]}) from None
        peer.save()
        peer.config = peer.client_config(server, private)
        return peer
