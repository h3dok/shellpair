from django.urls import include, path

from . import updates, views

urlpatterns = [
    path("health/", views.health, name="health"),
    path("auth/csrf/", views.csrf, name="auth-csrf"),
    path("auth/setup/", views.setup, name="auth-setup"),
    path("auth/login/", views.login_view, name="auth-login"),
    path("auth/logout/", views.logout_view, name="auth-logout"),
    path("auth/me/", views.me, name="auth-me"),
    path("update/", updates.update, name="update"),
    path("update/check/", updates.check, name="update-check"),
    path("inventory/", include("apps.inventory.urls")),
    path("agent/", include("apps.agent.urls")),
    path("sftp/", include("apps.terminals.urls")),
    path("vpn/", include("apps.vpn.urls")),
    path("notes/", include("apps.notes.urls")),
]
