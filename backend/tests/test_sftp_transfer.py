"""`POST /api/sftp/transfer/`: copy between two hosts from the file browser."""

import json

import pytest
from django.test import AsyncClient

from .sftpkit import environment

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
async def two(tmp_path):
    async with environment(tmp_path, names=("src", "dst")) as env:
        for root in env.roots:
            (root / "home").mkdir()
        yield env


async def post(env, **body):
    client = AsyncClient()
    await client.aforce_login(env.user)
    body = {"src_host": env.hosts[0].id, "dst_host": env.hosts[1].id, "dst_dir": "/home", **body}
    return await client.post(
        "/api/sftp/transfer/", json.dumps(body), content_type="application/json"
    )


def src(env):
    return env.roots[0] / "home"


def dst(env):
    return env.roots[1] / "home"


async def test_a_file_is_copied_to_the_other_host(two):
    (src(two) / "a.txt").write_text("hello")
    resp = await post(two, paths=["/home/a.txt"])
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data["ok"] and data["files"] == 1 and data["bytes"] == 5 and data["dst_dir"] == "/home"
    assert (dst(two) / "a.txt").read_text() == "hello" and (src(two) / "a.txt").exists()


async def test_a_folder_is_copied_with_its_content_and_links_are_skipped(two):
    tree = src(two) / "site"
    (tree / "sub").mkdir(parents=True)
    (tree / "index.html").write_text("<h1>")
    (tree / "sub" / "link").symlink_to("../index.html")
    resp = await post(two, paths=["/home/site"], dst_dir="/srv/www")
    assert resp.status_code == 200, resp.content
    assert resp.json()["skipped"] == ["/home/site/sub/link (symbolic link)"]
    out = two.roots[1] / "srv" / "www" / "site"
    assert (out / "index.html").read_text() == "<h1>" and not (out / "sub" / "link").exists()


async def test_existing_files_are_listed_and_replaced_only_on_request(two):
    (src(two) / "a.txt").write_text("new")
    (dst(two) / "a.txt").write_text("old")
    resp = await post(two, paths=["/home/a.txt"])
    assert resp.status_code == 409 and resp.json()["exists"] == ["/home/a.txt"]
    assert (dst(two) / "a.txt").read_text() == "old"
    resp = await post(two, paths=["/home/a.txt"], overwrite=True)
    assert resp.status_code == 200 and (dst(two) / "a.txt").read_text() == "new"


async def test_refusals_are_readable(two, settings):
    (src(two) / "a.txt").write_text("x" * 600)
    assert (await post(two, paths=["/home/nope"])).status_code == 400
    assert (await post(two, paths=[])).status_code == 400
    assert (await post(two, paths=["/home/a.txt"], dst_dir="relative/missing")).status_code == 400
    settings.SHELLPAIR_TRANSFER_MAX_BYTES = 100
    resp = await post(two, paths=["/home/a.txt"])
    assert resp.status_code == 413 and "limit of 100" in resp.json()["detail"]
    assert list(dst(two).iterdir()) == []


async def test_same_host_missing_hosts_and_anonymous_are_refused(two):
    (src(two) / "a.txt").write_text("x")
    same = await post(two, paths=["/home/a.txt"], dst_host=two.hosts[0].id)
    assert same.status_code == 400
    missing = await post(two, paths=["/home/a.txt"], dst_host="1")
    assert missing.status_code == 400
    assert (await post(two, paths=["/home/a.txt"], dst_host=999999)).status_code == 404
    resp = await AsyncClient().post(
        "/api/sftp/transfer/", json.dumps({}), content_type="application/json"
    )
    assert resp.status_code == 403
    assert list(dst(two).iterdir()) == []
