import pytest
from channels.testing.websocket import WebsocketCommunicator

from config.asgi import application


def test_health(client):
    resp = client.get("/api/health/")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_me_requires_auth(client):
    assert client.get("/api/auth/me/").status_code == 403


@pytest.mark.django_db(transaction=True)
async def test_ws_terminal_rejects_anonymous():
    comm = WebsocketCommunicator(application, "/ws/terminal/", headers=[(b"origin", b"http://localhost")])
    connected, _ = await comm.connect()
    assert not connected
