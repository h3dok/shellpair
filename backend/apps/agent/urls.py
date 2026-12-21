from django.urls import path
from rest_framework.routers import DefaultRouter

from . import memory_views, views

router = DefaultRouter()
router.register("sessions", views.AgentSessionViewSet, basename="session")
router.register("layouts", views.SavedLayoutViewSet, basename="layout")
router.register("mcp-servers", views.MCPServerViewSet, basename="mcp-server")

urlpatterns = [
    path("chat/", views.chat_stream, name="agent-chat"),
    path("chat/<str:session_id>/stream/", views.chat_resume, name="agent-chat-resume"),
    path("sessions/<str:session_id>/panes/", views.pane_open, name="agent-pane-open"),
    path("sessions/<str:session_id>/panes/close/", views.pane_close, name="agent-pane-close"),
    path("sessions/<str:session_id>/panes/hide/", views.pane_hide, name="agent-pane-hide"),
    path("sessions/<str:session_id>/attach/", views.pane_attach, name="agent-pane-attach"),
    path("sessions/<str:session_id>/closed/", views.tab_closed, name="agent-tab-closed"),
    path("catalog/", views.model_catalog, name="agent-catalog"),
    path("api-key/", views.api_key, {"provider": "anthropic"}, name="agent-api-key"),
    path("openai-key/", views.api_key, {"provider": "openai"}, name="agent-openai-key"),
    path("chatgpt/", views.chatgpt_sign_in, name="agent-chatgpt"),
    path("local-models/", views.local_models, name="agent-local-models"),
    # Before the router: "test" would otherwise be taken for a server id.
    path("mcp-servers/test/", views.mcp_test, name="mcp-test"),
    path("mcp-servers/<int:pk>/test/", views.mcp_test, name="mcp-test-saved"),
    path("memory/", memory_views.memory_file, name="memory"),
    path("runbooks/", views.runbook_catalog, name="runbooks"),
    *router.urls,
]
