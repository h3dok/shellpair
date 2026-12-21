import socket

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.test import Client as DjangoClient

from apps.inventory.models import Credential, Group, Host

# docker-compose dev SSH target (see docker-compose.dev.yml).
SSH_HOST, SSH_PORT = "ssh-web", 2222


def _reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


requires_ssh = pytest.mark.skipif(
    not _reachable(SSH_HOST, SSH_PORT), reason="dev SSH target not reachable (run in docker compose)"
)


@sync_to_async
def make_user(username: str = "op"):
    return get_user_model().objects.create_user(username, password="pw")


@sync_to_async
def session_cookie(user) -> bytes:
    c = DjangoClient()
    c.force_login(user)
    return f"sessionid={c.cookies['sessionid'].value}".encode()


@sync_to_async
def make_ssh_host(host_key: str = "", name: str = "web") -> Host:
    """A host on the docker-compose SSH target."""
    group, _ = Group.objects.get_or_create(name="Dev")
    cred = Credential(username="shellpair")
    cred.set_secret("shellpair")
    cred.save()
    return Host.objects.create(
        group=group, name=name, hostname=SSH_HOST, port=SSH_PORT, credential=cred,
        host_key=host_key,
    )


# What the stubbed Anthropic model list returns (see `_no_anthropic`).
MODELS = [
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "efforts": ["low", "medium", "high", "xhigh", "max"]},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "efforts": ["low", "medium", "high"]},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "efforts": []},
]


@pytest.fixture(autouse=True)
def _no_anthropic(monkeypatch, request):
    """Tests never call Anthropic: the model list is canned and chats do not need a saved key."""
    from django.core.cache import cache

    from apps.agent import catalog, claude

    cache.clear()
    if not request.node.get_closest_marker("real_model_list"):
        monkeypatch.setattr(catalog, "fetch_models", lambda api_key: [dict(m) for m in MODELS])
    if request.node.get_closest_marker("stored_api_key"):
        return  # the test is about the key itself
    build_model = claude.build_model
    # The key is never used: tests script the model.
    monkeypatch.setattr(claude, "build_model", lambda name, key: build_model(name, key or "test-key"))


@pytest.fixture(autouse=True)
def _bare_notes(monkeypatch, request):
    """The notes start empty in tests: the agent's folders and the READMEs are made only where a test asks."""
    from apps.notes import store

    if not request.node.get_closest_marker("agent_folders"):
        monkeypatch.setattr(store, "FOLDERS", ())
        monkeypatch.setattr(store, "READMES", ())


@pytest.fixture(autouse=True)
def _own_notes_dir(settings, tmp_path):
    """
    Tests run in the dev container, where `SHELLPAIR_NOTES_DIR` is the operator's real notes and a test
    user gets the same id as the real one: every test works in a folder of its own instead.
    """
    settings.SHELLPAIR_NOTES_DIR = str(tmp_path / "notes")
