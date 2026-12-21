from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("groups", views.GroupViewSet)
router.register("nodes", views.NodeViewSet, basename="node")
router.register("ssh-keys", views.SSHKeyViewSet, basename="ssh-key")
router.register("credentials", views.CredentialViewSet, basename="credential")
router.register("hosts", views.HostViewSet)

urlpatterns = [
    path("bookmarks/", views.bookmarks, name="bookmarks"),
    path("tree/move/", views.move_item, name="inventory-move"),
    path("hosts/<int:pk>/test/", views.test_connection, name="host-test"),
    *router.urls,
]
