import json

from django.db import models

from apps.inventory import crypto


def messages_text(ui_messages: list[dict]) -> str:
    """Searchable plain text of a conversation: what was said and which commands ran."""
    lines: list[str] = []
    for msg in ui_messages:
        for part in msg.get("parts", []):
            if part.get("type") == "text" and part.get("text"):
                lines.append(part["text"])
            elif str(part.get("type", "")).startswith("tool-"):
                args = part.get("input") or {}
                # What was run, touched or searched for; never file contents.
                for key in ("command", "path", "remote_path", "sandbox_path", "notes_path", "query"):
                    if args.get(key):
                        lines.append(str(args[key]))
    return "\n".join(lines)


class AgentSession(models.Model):
    """
    One workspace tab: a set of hosts plus the agent conversation about them. The id is generated
    by the frontend (it doubles as the AI SDK `useChat` id). Terminal history is not stored,
    only the conversation, so a session can be reopened later and continued.

    The conversation itself is the log of `ConversationEntry` rows (`conversation_store.py`); the
    agent runs in the backend (`runs.py`), whether or not a browser is watching.
    """

    class RunState(models.TextChoices):
        IDLE = "idle"
        RUNNING = "running"
        # The run ended asking the operator (an approval); their answer starts the next one.
        WAITING = "waiting"
        # The run failed, or the backend stopped in the middle of it; what it did is kept.
        INTERRUPTED = "interrupted"

    id = models.CharField(primary_key=True, max_length=64)
    group = models.ForeignKey(
        "inventory.Group", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="agent_sessions",
    )
    title = models.CharField(max_length=200, blank=True)
    # The conversation as the browser shows it (AI SDK UI messages): derived from the stored log
    # whenever a run ends (`runs.py`), never written by a client.
    ui_messages = models.JSONField(default=list, blank=True)
    message_count = models.PositiveIntegerField(default=0)
    run_state = models.CharField(max_length=12, choices=RunState, default=RunState.IDLE)
    run_error = models.TextField(blank=True)
    # Messages the operator sent while the agent works, until the run takes them.
    queued = models.JSONField(default=list, blank=True)
    # What the run in progress has added so far (model messages), saved before each request to the
    # model: all that survives if the backend stops in the middle of the run.
    wip = models.JSONField(null=True, blank=True)
    # The record of the conversation store (where the log ends, pending approvals, …) and the
    # token a save is checked against.
    conversation = models.JSONField(null=True, blank=True)
    conversation_revision = models.CharField(max_length=40, blank=True)
    # Plain text of the conversation, for history search.
    search_text = models.TextField(blank=True, editable=False)
    # Model choice for this session (see catalog.py). A new session starts with the user's last
    # choice; blank effort = the model's own default.
    model = models.CharField(max_length=200, blank=True)
    effort = models.CharField(max_length=16, blank=True)
    # Token use, updated after every agent run: `context_tokens` is what the conversation takes
    # in the model's context window now (the last request's input + output); the other numbers
    # add up over the session (`input_tokens` includes the cache reads and writes).
    usage = models.JSONField(default=dict, blank=True)
    # The agent's plan for the current task (see plan.py): a list of steps with a status and
    # optional checkpoints. Written only by the plan tools, so it is read-only in the API.
    plan = models.JSONField(default=list, blank=True)
    # The only hosts the agent may touch in this session.
    hosts = models.ManyToManyField("inventory.Host", blank=True, related_name="agent_sessions")
    # What is open in the tab (`panes.py`): terminals, notes, files, the file browser, the chat.
    panes = models.JSONField(default=list, blank=True)
    # Panes the operator keeps to themselves: the agent is not told about them, does not read
    # them and never types into them (a terminal of their own next to the agent's).
    hidden_panes = models.JSONField(default=list, blank=True)
    # Notes and files of hosts the operator gave the agent without opening them in the tab
    # (`note:<path>`, `file:<host>:<path>`): the agent is told about them like about open panes.
    attached = models.JSONField(default=list, blank=True)
    # How those panes are arranged and sized: the frontend's own JSON, the same as
    # `SavedLayout.data`. Every device shows the tab so.
    layout = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return self.title or self.id

    USAGE_TOTALS = (
        "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "requests",
    )

    def set_usage(self, total, context_tokens: int | None) -> None:
        """After a run: `total` is the usage of the whole conversation (the store adds it up)."""
        usage = dict(self.usage or {})
        for key in self.USAGE_TOTALS:
            usage[key] = int(getattr(total, key, 0) or 0)
        if context_tokens is not None:
            usage["context_tokens"] = context_tokens
        self.usage = usage

    def set_messages(self, ui_messages: list[dict]) -> None:
        self.ui_messages = ui_messages
        self.message_count = len(ui_messages)
        self.search_text = messages_text(ui_messages)


class ConversationEntry(models.Model):
    """One model message of a session's conversation, linked to the one before it."""

    id = models.CharField(primary_key=True, max_length=40)
    session = models.ForeignKey(AgentSession, on_delete=models.CASCADE, related_name="entries")
    parent_id = models.CharField(max_length=40, null=True, blank=True)
    message = models.JSONField()


class AgentSettings(models.Model):
    """
    The agent settings of the installation, one row (`current`): the API keys the chats are billed
    to, the address of a local model server (see `providers.py`), and the model and effort picked last (the starting point of the next session).
    """

    # Encrypted at rest (Fernet, like host credentials); never returned by the API.
    api_key_encrypted = models.TextField(blank=True, editable=False)  # Anthropic
    openai_key_encrypted = models.TextField(blank=True, editable=False)
    # A server with an OpenAI-compatible API (Ollama, OpenRouter): `http://host:11434`; the key is
    # for a server that asks for one.
    local_url = models.CharField(max_length=200, blank=True)
    local_key_encrypted = models.TextField(blank=True, editable=False)
    # The ChatGPT sign-in (`chatgpt.py`): its tokens as JSON, and the id of this installation there.
    chatgpt_encrypted = models.TextField(blank=True, editable=False)
    chatgpt_host_id = models.CharField(max_length=100, blank=True, editable=False)
    model = models.CharField(max_length=200, blank=True)
    effort = models.CharField(max_length=16, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "agent settings"

    def __str__(self) -> str:
        return "Agent settings"

    @classmethod
    def current(cls) -> "AgentSettings | None":
        return cls.objects.order_by("pk").first()

    KEY_FIELDS = {
        "anthropic": "api_key_encrypted",
        "openai": "openai_key_encrypted",
        "local": "local_key_encrypted",
        "chatgpt": "chatgpt_encrypted",
    }

    def set_api_key(self, value: str, provider: str = "anthropic") -> None:
        setattr(self, self.KEY_FIELDS[provider], crypto.encrypt(value) if value else "")

    def get_api_key(self, provider: str = "anthropic") -> str:
        encrypted = getattr(self, self.KEY_FIELDS[provider])
        return crypto.decrypt(encrypted) if encrypted else ""

    def api_key_hint(self, provider: str = "anthropic") -> str:
        """The last four characters: enough to recognise the key, not to use it."""
        key = self.get_api_key(provider)
        if not key:
            return ""
        return f"…{key[-4:]}" if len(key) >= 20 else "••••"


class ToolCallAudit(models.Model):
    """Every action the agent performed on infrastructure."""

    session = models.ForeignKey(AgentSession, on_delete=models.SET_NULL, null=True, blank=True)
    host = models.ForeignKey("inventory.Host", on_delete=models.SET_NULL, null=True, blank=True)
    tool = models.CharField(max_length=100)
    args = models.JSONField(default=dict)
    exit_status = models.IntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class MCPServer(models.Model):
    """
    An external MCP server (streamable HTTP or SSE) whose tools the user's agent may call, managed
    in Settings. The headers (typically an `Authorization` token) are encrypted at rest and never
    returned by the API. Adding a server is the user's decision to trust it: its tools run
    without a per-call approval (every call is still audited).
    """

    # Short, lowercase letters, digits, "-" and "_": it prefixes the tool names (`mcp_<name>_<tool>`).
    name = models.CharField(max_length=20)
    url = models.URLField(max_length=500)
    enabled = models.BooleanField(default=True)
    # One line from the operator on what the server is for: the agent sees it (with the tool names)
    # in the catalog of servers whose tools it loads on demand.
    description = models.CharField(max_length=200, blank=True, default="")
    # Tools of this server the user turned off: the agent does not get them.
    disabled_tools = models.JSONField(default=list, blank=True)
    headers_encrypted = models.TextField(blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["name"], name="unique_mcp_server_name")
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.url})"

    def set_headers(self, headers: dict[str, str]) -> None:
        self.headers_encrypted = crypto.encrypt(json.dumps(headers)) if headers else ""

    def get_headers(self) -> dict[str, str]:
        if not self.headers_encrypted:
            return {}
        return json.loads(crypto.decrypt(self.headers_encrypted))


class SavedLayout(models.Model):
    """
    A workspace tab the user saved under a name: its hosts, open terminals, panels, notes and the
    arrangement of the panes (`data`, written and read by the frontend only). Opening one starts a
    new session with those hosts; nothing of a conversation is kept. Saving under a name the user
    already has replaces that layout.
    """

    name = models.CharField(max_length=100)
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["name"], name="unique_saved_layout_name")
        ]

    def __str__(self) -> str:
        return self.name
