from django.urls import path

from . import sftp_views

urlpatterns = [
    path("transfer/", sftp_views.transfer_files, name="sftp-transfer"),
    path("hosts/<int:host_id>/list/", sftp_views.list_dir, name="sftp-list"),
    path("hosts/<int:host_id>/read/", sftp_views.read_file, name="sftp-read"),
    path("hosts/<int:host_id>/download/", sftp_views.download, name="sftp-download"),
    path("hosts/<int:host_id>/upload/", sftp_views.upload, name="sftp-upload"),
    path("hosts/<int:host_id>/mkdir/", sftp_views.mkdir, name="sftp-mkdir"),
    path("hosts/<int:host_id>/delete/", sftp_views.delete, name="sftp-delete"),
    path("hosts/<int:host_id>/move/", sftp_views.move, name="sftp-move"),
    path("hosts/<int:host_id>/copy/", sftp_views.copy, name="sftp-copy"),
    path("hosts/<int:host_id>/write/", sftp_views.write, name="sftp-write"),
]
