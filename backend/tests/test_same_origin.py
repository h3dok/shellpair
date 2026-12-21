"""The interface works at any address it is opened at, and only for its own pages
(config/same_origin.py)."""

import pytest
from channels.testing.websocket import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import Client

from config.asgi import application

from .conftest import make_user, session_cookie
from .test_agent import make_session

VPN = "10.11.12.1"  # ShellPair inside a subnet the operator picked; nothing in the settings knows it


@pytest.fixture
def browser(db) -> Client:
    """A signed-in browser that sends a CSRF token, as the frontend does."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(get_user_model().objects.create_superuser("op", password="pw"))
    client.get("/api/auth/csrf/")
    return client


def post(client: Client, path: str, origin: str, forwarded: str | None, data=None):
    headers = {"Origin": origin, "X-CSRFToken": client.cookies["csrftoken"].value}
    if forwarded:
        headers["X-Forwarded-Host"] = forwarded
    return client.post(path, data or {}, content_type="application/json", headers=headers)


def test_api_accepts_its_own_page_at_any_address(browser):
    # 400 = got past CSRF and into validation (there is no config in the request).
    assert post(browser, "/api/vpn/tunnels/", f"http://{VPN}:3000", f"{VPN}:3000").status_code == 400
    assert post(browser, "/api/vpn/tunnels/", "https://shellpair.example.com", "shellpair.example.com").status_code == 400
    assert post(browser, "/api/vpn/tunnels/", "http://localhost:3000", None).status_code == 400  # listed


@pytest.mark.parametrize(
    ("origin", "forwarded"),
    [
        ("http://evil.example", f"{VPN}:3000"),  # a foreign page posting to the interface
        (f"http://{VPN}:3000", None),  # straight to the backend, not through the interface
        (f"http://{VPN}:3000", f"{VPN}:8000"),  # another port is another origin
    ],
)
def test_api_refuses_foreign_pages(browser, origin, forwarded):
    response = post(browser, "/api/vpn/tunnels/", origin, forwarded)
    assert response.status_code == 403 and "CSRF" in response.json()["detail"]


def test_plain_django_views_follow_the_same_rule(browser):
    # The SFTP calls are plain Django views, not DRF ones: they go through the middleware.
    def sftp_post(origin: str, forwarded: str):
        return post(browser, "/api/sftp/hosts/1/mkdir/", origin, forwarded)

    assert sftp_post("http://evil.example", f"{VPN}:3000").status_code == 403
    assert sftp_post(f"http://{VPN}:3000", f"{VPN}:3000").status_code != 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("origin", "host", "accepted"),
    [
        (f"http://{VPN}:3000", f"{VPN}:8000", True),  # the page and its socket, same host
        ("http://localhost:3000", "localhost:8000", True),
        ("http://evil.example", f"{VPN}:8000", False),  # a foreign page opening our socket
        ("", f"{VPN}:8000", False),
    ],
)
async def test_websocket_accepts_the_host_it_is_opened_at(origin, host, accepted):
    user = await make_user()
    await make_session(user, session_id="so1")
    headers = [(b"host", host.encode()), (b"cookie", await session_cookie(user))]
    if origin:
        headers.append((b"origin", origin.encode()))
    comm = WebsocketCommunicator(application, "/ws/sessions/so1/", headers=headers)
    connected, _ = await comm.connect()
    assert connected is accepted
    await comm.disconnect()
