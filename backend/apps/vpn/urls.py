from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("tunnels", views.TunnelViewSet)
router.register("peers", views.PeerViewSet)

urlpatterns = [
    path("status/", views.status, name="vpn-status"),
    path("server/", views.server, name="vpn-server"),
    *router.urls,
]
