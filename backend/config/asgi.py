"""ASGI entrypoint: HTTP via Django, WebSocket via Channels."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Initialise Django before importing anything that touches models.
django_asgi_app = get_asgi_application()

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter

from apps.agent.routing import websocket_urlpatterns as agent_websocket_urlpatterns
from apps.terminals.routing import websocket_urlpatterns
from config.same_origin import same_host_origin

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": same_host_origin(
            AuthMiddlewareStack(URLRouter([*websocket_urlpatterns, *agent_websocket_urlpatterns]))
        ),
    }
)
