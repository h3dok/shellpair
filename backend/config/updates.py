"""
Updates: which version runs, whether a newer release exists, and the "Update" button.

A release is a GitHub release with the tag `vX.Y.Z` (.github/workflows/release.yml). The backend never updates anything itself (it has no access to
Docker): it leaves an empty request file, systemd on the host sees it and runs `./upgrade.sh`,
which picks the version on its own. `SHELLPAIR_UPDATE_DIR` is mounted read-only except `request/`,
so nothing written here is read, or followed as a link, by the script that runs on the host.
"""

import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx2 as httpx
from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from apps.agent import runs

CHECK_EVERY = 3 * 3600
RETRY_AFTER = 10 * 60  # after a check that failed
STUCK_AFTER = 30 * 60  # an update that has written nothing for this long is dead (a reboot)
LOG_LINES = 30

Version = tuple[int, int, int]

_RELEASE = re.compile(r"/releases/tag/v(\d+)\.(\d+)\.(\d+)$")
_lock = threading.Lock()
_latest: Version | None = None
_next_check = 0.0


def _fetch_latest() -> Version | None:
    """The newest release: `releases/latest` redirects to its page (without one, to the list)."""
    url = settings.SHELLPAIR_REPO_URL + "/releases/latest"
    resp = httpx.head(url, timeout=5, follow_redirects=True).raise_for_status()
    release = _RELEASE.search(resp.url.path)
    return tuple(map(int, release.groups())) if release else None


def latest(now: bool = False) -> Version | None:
    """Asked at most once in CHECK_EVERY, or `now`, which raises if it fails; a failed check keeps
    the last answer."""
    global _latest, _next_check
    with _lock:
        if now or time.monotonic() >= _next_check:
            try:
                _latest = _fetch_latest()
                _next_check = time.monotonic() + CHECK_EVERY
            except httpx.HTTPError:
                _next_check = time.monotonic() + RETRY_AFTER
                if now:
                    raise
        return _latest


def _read(name: str) -> str:
    try:
        return (settings.SHELLPAIR_UPDATE_DIR / name).read_text(errors="replace").strip()
    except OSError:
        return ""


def _request_file() -> Path:
    return settings.SHELLPAIR_UPDATE_DIR / "request" / "now"


def _state() -> str:
    """`idle`, `running` (from the click to the end of the script) or `failed`."""
    if _request_file().exists():
        return "running"
    state = _read("status")
    if state == "running":
        try:
            written = (settings.SHELLPAIR_UPDATE_DIR / "log").stat().st_mtime
        except OSError:
            written = 0
        return "running" if time.time() - written < STUCK_AFTER else "failed"
    return "failed" if state == "failed" else "idle"


def _payload() -> dict:
    # Before the version, which the script writes first: an update that ends while `latest` waits
    # is still "running" here, and the page asks again. "Old version, idle" would stop it.
    state = _state()
    # The release, written by the scripts (`v0.2.0-3-gabc1234`, a commit after it, by those from
    # before the release archive). Empty in the dev stack, which is not updated from here.
    version = _read("version")
    tag = re.match(r"v(\d+)\.(\d+)\.(\d+)", version)
    current = tuple(map(int, tag.groups())) if tag else (0, 0, 0)
    newest = latest() if version else None
    newer = "v{}.{}.{}".format(*newest) if newest and newest > current else ""
    log = "\n".join(_read("log").splitlines()[-LOG_LINES:]) if state == "failed" else ""
    repo = urlsplit(settings.SHELLPAIR_REPO_URL)
    page = urlunsplit(repo._replace(netloc=repo.netloc.rpartition("@")[2]))
    return {
        "version": version,
        "available": newer,
        "release_url": f"{page}/releases/tag/{newer}" if newer else "",
        # install.sh leaves `button` once systemd watches for the request.
        "can_update": (settings.SHELLPAIR_UPDATE_DIR / "button").exists(),
        "state": state,
        # The log of an older upgrade.sh may name the git remote, with a token in its URL.
        "log": re.sub(r"://[^/@\s]+@", "://", log),
        "running_agents": runs.running(),
    }


@api_view(["GET", "POST"])
def update(request: Request) -> Response:
    if request.method == "GET":
        return Response(_payload())
    payload = _payload()
    if not payload["can_update"] or not payload["available"]:
        return Response({"detail": "There is nothing to update."}, status.HTTP_409_CONFLICT)
    if payload["state"] != "running":
        _request_file().touch()
        payload = _payload()
    return Response(payload, status.HTTP_202_ACCEPTED)


@api_view(["POST"])
def check(request: Request) -> Response:
    """Ask for the newest release now ("Check for updates")."""
    try:
        latest(now=True)
    except httpx.HTTPError:
        return Response(
            {"detail": "Could not check for updates. Try again later."},
            status.HTTP_502_BAD_GATEWAY,
        )
    return Response(_payload())
