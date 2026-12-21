import json

from asgiref.sync import async_to_sync
from rest_framework import serializers

from apps.inventory.models import Host

from . import catalog, mcp_client, panes, runs
from .models import AgentSession, AgentSettings, MCPServer, SavedLayout


class AgentSessionSerializer(serializers.ModelSerializer):
    host_ids = serializers.PrimaryKeyRelatedField(
        source="hosts", many=True, queryset=Host.objects.all(), required=False
    )
    host_names = serializers.SerializerMethodField()

    class Meta:
        model = AgentSession
        fields = [
            "id", "group", "title", "host_ids", "host_names", "message_count", "run_state",
            "model", "effort", "usage", "layout", "panes", "hidden_panes", "attached", "created_at", "updated_at",
        ]
        read_only_fields = ["message_count", "run_state", "usage", "hidden_panes", "attached"]
        # The history list does not carry every session's layout; the single session does.
        extra_kwargs = {"layout": {"write_only": True}}

    MAX_LAYOUT_BYTES = 64 * 1024

    def validate_layout(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Send the layout as an object.")
        if len(json.dumps(value)) > self.MAX_LAYOUT_BYTES:
            raise serializers.ValidationError("The layout is too big.")
        return value

    def get_host_names(self, obj: AgentSession) -> list[str]:
        return [h.name for h in obj.hosts.all()]

    def validate(self, attrs):
        self._validate_model_choice(attrs)
        return attrs

    def _validate_model_choice(self, attrs) -> None:
        # The id is not checked against the model list (that would need the provider's API here);
        # a model that does not exist is reported by the chat request.
        errors = {}
        if attrs.get("model") and not catalog.MODEL_ID.fullmatch(attrs["model"]):
            errors["model"] = "Not a model id."
        if attrs.get("effort") and attrs["effort"] not in catalog.EFFORTS:
            errors["effort"] = f"Effort must be one of: {', '.join(catalog.EFFORTS)}."
        if errors:
            raise serializers.ValidationError(errors)

    def create(self, validated_data):
        # A new session starts with what the user picked last, unless it names a model itself.
        if not validated_data.get("model"):
            row = AgentSettings.current()
            if row and row.model:
                validated_data["model"], validated_data["effort"] = row.model, row.effort
        # A note with a dot name is open for the operator only (`panes.secret`).
        validated_data["hidden_panes"] = [p for p in validated_data.get("panes", []) if panes.secret(p)]
        session = super().create(validated_data)
        # What is open in the tab is what the agent may use.
        session.hosts.add(*panes.with_hosts(session.panes, []))
        return session

    def validate_panes(self, value):
        if not isinstance(value, list) or len(value) > panes.MAX_PANES:
            raise serializers.ValidationError("Send the panes as a list.")
        try:
            for pane in value:
                panes.kind(pane)
        except panes.PaneError:
            raise serializers.ValidationError("Not a pane.") from None
        return list(dict.fromkeys(value))

    def update(self, instance, validated_data):
        validated_data.pop("panes", None)  # after creation they change through the pane endpoints
        before = (
            set(instance.hosts.values_list("id", flat=True)) if "hosts" in validated_data else None
        )
        session = super().update(instance, validated_data)
        if session.model and ("model" in validated_data or "effort" in validated_data):
            catalog.remember_choice(session.model, session.effort)
        if before is not None:
            # A host that left the session takes its terminals and files out of the tab.
            for host_id in before - set(session.hosts.values_list("id", flat=True)):
                async_to_sync(panes.drop_host)(session.id, host_id)
        return session


class AgentSessionDetailSerializer(AgentSessionSerializer):
    ui_messages = serializers.SerializerMethodField()

    class Meta(AgentSessionSerializer.Meta):
        fields = [
            *AgentSessionSerializer.Meta.fields, "plan", "ui_messages", "run_error", "queued",
        ]
        read_only_fields = [
            *AgentSessionSerializer.Meta.read_only_fields, "plan", "run_error", "queued",
        ]
        extra_kwargs = {}

    def get_ui_messages(self, obj: AgentSession) -> list[dict]:
        return runs.shown(obj)


class HeadersField(serializers.Field):
    """
    Write-only values: in, an object of name -> value (an empty value keeps the stored one of that
    name, a name left out is removed); out, only the names, `[{name, has_value}]`.
    """

    def get_attribute(self, instance):
        return instance

    def to_representation(self, instance):
        return [{"name": name, "has_value": True} for name in instance.get_headers()]

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Send the headers as an object of name: value.")
        if len(data) > mcp_client.MAX_HEADERS:
            raise serializers.ValidationError(f"At most {mcp_client.MAX_HEADERS} headers.")
        return data


def merged_headers(sent: dict, stored: dict[str, str]) -> dict[str, str]:
    """The headers after an edit: blank value = keep the stored one, missing name = removed."""
    result = {}
    for name, value in sent.items():
        if value == "" and name in stored:
            result[name] = stored[name]
        elif value == "":
            raise serializers.ValidationError({"headers": f"Header {name} needs a value."})
        else:
            result[name] = value
    try:
        return mcp_client.validate_headers(result)
    except ValueError as e:
        raise serializers.ValidationError({"headers": str(e)}) from None


class MCPServerSerializer(serializers.ModelSerializer):
    headers = HeadersField(required=False)

    class Meta:
        model = MCPServer
        fields = [
            "id", "name", "description", "url", "enabled", "disabled_tools", "headers",
            "created_at", "updated_at",
        ]
        extra_kwargs = {"name": {"validators": []}}

    def validate_name(self, value: str) -> str:
        if not mcp_client.NAME_RE.fullmatch(value):
            raise serializers.ValidationError(
                "Use 1-20 lowercase letters, digits, '-' or '_', starting with a letter or digit: it prefixes the tool names."
            )
        taken = MCPServer.objects.filter(name=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError("A server with this name already exists.")
        return value

    def validate_description(self, value: str) -> str:
        # One short line: it goes into the agent's catalog of servers next to the tool names.
        return " ".join(value.split())

    def validate_url(self, value: str) -> str:
        try:
            return mcp_client.validate_url(value)
        except ValueError as e:
            raise serializers.ValidationError(str(e)) from None

    def validate_disabled_tools(self, value):
        if (
            not isinstance(value, list)
            or len(value) > 200
            or not all(isinstance(v, str) and 0 < len(v) <= 128 for v in value)
        ):
            raise serializers.ValidationError("A list of tool names (at most 200).")
        return sorted(set(value))

    def create(self, validated_data):
        headers = validated_data.pop("headers", {})
        instance = MCPServer(**validated_data)
        instance.set_headers(merged_headers(headers, {}))
        instance.save()
        return instance

    def update(self, instance, validated_data):
        headers = validated_data.pop("headers", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if headers is not None:  # a request without `headers` keeps them as they are
            instance.set_headers(merged_headers(headers, instance.get_headers()))
        instance.save()
        return instance


class SavedLayoutSerializer(serializers.ModelSerializer):
    MAX_BYTES = 64 * 1024

    class Meta:
        model = SavedLayout
        fields = ["id", "name", "data", "updated_at"]
        extra_kwargs = {"name": {"validators": []}}

    def validate_name(self, value: str) -> str:
        name = " ".join(value.split())
        # A rename never replaces another layout; saving (a POST) under a taken name does.
        if self.instance and SavedLayout.objects.exclude(pk=self.instance.pk).filter(name=name):
            raise serializers.ValidationError("There is already a layout with this name.")
        return name

    def validate_data(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Send the layout as an object.")
        if len(json.dumps(value)) > self.MAX_BYTES:
            raise serializers.ValidationError("The layout is too big.")
        return value
