import asyncssh
from django.db import models

from . import crypto


class Group(models.Model):
    """A top-level workspace (customer, project, environment) that owns a tree of hosts."""

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["name"], name="uniq_group_name")]

    def __str__(self) -> str:
        return self.name


class Node(models.Model):
    """A folder in a group's host tree (adjacency list; siblings ordered by ``position``)."""

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="nodes")
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="children"
    )
    name = models.CharField(max_length=200)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "name"]
        constraints = [
            models.UniqueConstraint(fields=["group", "parent", "name"], name="uniq_node_name"),
            # NULLs are distinct in unique constraints, so root folders need their own rule.
            models.UniqueConstraint(
                fields=["group", "name"],
                condition=models.Q(parent__isnull=True),
                name="uniq_root_node_name",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class SSHKey(models.Model):
    """A key pair. The private half is stored encrypted and never leaves the backend."""

    name = models.CharField(max_length=200)
    # OpenSSH public key line, to be added to ~/.ssh/authorized_keys on the remote host.
    public_key = models.TextField(editable=False)
    fingerprint = models.CharField(max_length=100, editable=False)
    private_key_encrypted = models.TextField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["name"], name="uniq_ssh_key_name")]

    def __str__(self) -> str:
        return f"{self.name} ({self.fingerprint})"

    def set_key(self, key: asyncssh.SSHKey) -> None:
        """Store ``key`` (decrypted, OpenSSH format; encrypted at rest here)."""
        self.private_key_encrypted = crypto.encrypt(key.export_private_key("openssh").decode())
        self.public_key = key.export_public_key("openssh").decode().strip()
        self.fingerprint = key.get_fingerprint()

    def get_private_key(self) -> str:
        return crypto.decrypt(self.private_key_encrypted)


class Credential(models.Model):
    """An SSH login: a user name plus a password or one of the SSH keys.

    Not tied to a host or group: any number of hosts can use the same login.
    """

    class AuthType(models.TextChoices):
        PASSWORD = "password", "Password"
        KEY = "key", "SSH key"

    username = models.CharField(max_length=200)
    auth_type = models.CharField(max_length=20, choices=AuthType, default=AuthType.PASSWORD)
    # auth_type=password: the password, encrypted at rest.
    secret_encrypted = models.TextField(blank=True, editable=False)
    # auth_type=key: the key the user installed on the remote host.
    ssh_key = models.ForeignKey(
        SSHKey, on_delete=models.PROTECT, null=True, blank=True, related_name="credentials"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["username", "id"]

    def __str__(self) -> str:
        return self.username

    def set_secret(self, value: str) -> None:
        self.secret_encrypted = crypto.encrypt(value) if value else ""

    def get_secret(self) -> str:
        return crypto.decrypt(self.secret_encrypted) if self.secret_encrypted else ""

    @property
    def has_secret(self) -> bool:
        if self.auth_type == self.AuthType.KEY:
            return self.ssh_key_id is not None
        return bool(self.secret_encrypted)

    @property
    def secret_hint(self) -> str:
        """Enough to tell credentials apart in a picker, not enough to guess the secret.

        Password: first and last character, only from 8 characters on (shorter ones are fully
        masked). Key: the public-key fingerprint, which is not a secret.
        """
        if self.auth_type == self.AuthType.KEY:
            return self.ssh_key.fingerprint if self.ssh_key else ""
        secret = self.get_secret()
        if not secret:
            return ""
        if len(secret) >= 8:
            return f"{secret[0]}••••{secret[-1]}"
        return "••••"


class Host(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="hosts")
    # Folder the host lives in; null = directly under the group root.
    node = models.ForeignKey(
        Node, on_delete=models.CASCADE, null=True, blank=True, related_name="hosts"
    )
    position = models.PositiveIntegerField(default=0)
    name = models.CharField(max_length=200, help_text="Display name, e.g. web-01.")
    hostname = models.CharField(max_length=255, help_text="DNS name or IP address.")
    port = models.PositiveIntegerField(default=22)
    credential = models.ForeignKey(
        Credential, on_delete=models.SET_NULL, null=True, blank=True, related_name="hosts"
    )
    # Reached through another host of the same user (SSH ProxyJump) instead of directly.
    jump_host = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="jumped_hosts"
    )
    is_jump_host = models.BooleanField(
        default=False, help_text="Offered in other hosts' forms as the host to connect through."
    )
    notes = models.TextField(
        blank=True,
        help_text="What the host is, what runs and is configured on it. Visible to the agent, "
        "which keeps it up to date.",
    )
    production = models.BooleanField(
        default=False,
        help_text="The agent is told so, and asks in plain words before it changes anything here.",
    )
    # Trust-on-first-use: pinned on the first successful connection; clear it to accept a new key.
    host_key = models.TextField(blank=True, help_text="Pinned SSH host public key (OpenSSH format).")
    # Everything about the host that is not SSH, one key per feature. `web`: links to its web
    # interfaces, `[{"url": ..., "icon": ...}]`, shown as icons next to its name in the tree.
    extra = models.JSONField(default=dict, blank=True)
    # When its SSH port last answered a probe (`probe.py`); null = never seen.
    last_seen = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "name"]
        constraints = [models.UniqueConstraint(fields=["group", "name"], name="uniq_host_per_group")]

    def __str__(self) -> str:
        return f"{self.name} ({self.hostname}:{self.port})"


class Preferences(models.Model):
    """What the operator set up in the interface, one row (``current``), one key per feature.

    ``bookmarks``: the sites above the tab bar, in their order, ``[{"name": ..., "url": ...}]``.
    """

    data = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name_plural = "preferences"

    @classmethod
    def current(cls) -> "Preferences":
        return cls.objects.order_by("pk").first() or cls.objects.create()
