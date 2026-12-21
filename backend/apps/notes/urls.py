from django.urls import path

from . import views

urlpatterns = [
    path("tree/", views.tree, name="notes-tree"),
    path("search/", views.search, name="notes-search"),
    path("file/", views.file, name="notes-file"),
    path("raw/", views.raw, name="notes-raw"),
    path("upload/", views.upload, name="notes-upload"),
    path("folder/", views.folder, name="notes-folder"),
    path("move/", views.move, name="notes-move"),
]
