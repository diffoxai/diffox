"""`GET /api/v1/meta` names the release the deploy wrote into the package, and names none where nothing was written.

The console shows the name and links it to the release's notes, so what is pinned here is the server's half: the file
beside `diffox.service.release` is read once when the API is mounted, a name of the one shape is answered as it is, and
anything else (no file, an empty one, something that is not a release name) is `null` rather than a guess.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import api as api_mod
from diffox.service import release
from diffox.service.settings import Settings


def _meta(monkeypatch, tmp_path, written: "str | bytes | None") -> dict:
    """`/meta` from an API mounted over a package whose `release.txt` holds `written` (`None`: there is no file)."""
    path = tmp_path / release.FILE
    if isinstance(written, bytes):
        path.write_bytes(written)
    elif written is not None:
        path.write_text(written, encoding="utf-8")
    monkeypatch.setattr(release, "_file", lambda: path)
    app = FastAPI()
    api_mod.mount_api(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1"),
                      connect=lambda: pytest.fail("this test opens no database"))
    return TestClient(app, base_url="https://testserver").get("/api/v1/meta").json()


def test_the_name_the_deploy_wrote_is_answered_as_it_is(monkeypatch, tmp_path):
    assert _meta(monkeypatch, tmp_path, "v0.207\n")["release"] == "v0.207"


def test_without_the_file_the_release_is_null_and_not_a_made_up_name(monkeypatch, tmp_path):
    body = _meta(monkeypatch, tmp_path, None)

    assert "release" in body, "the key is there and says null; an absent key reads as an older server"
    assert body["release"] is None


@pytest.mark.parametrize("written", ["", "\n", "0.207", "v0.207.1", "v0.207<script>", "main", "v0.207 v0.208",
                                     b"\xff\xfe"])
def test_a_file_that_holds_no_release_name_is_said_and_answered_as_null(monkeypatch, tmp_path, capsys, written):
    assert _meta(monkeypatch, tmp_path, written)["release"] is None
    assert "release.txt" in capsys.readouterr().err, "a damaged file is said on the error stream"


def test_the_name_is_read_once_when_the_api_is_mounted(monkeypatch, tmp_path):
    """A file rewritten under a running server does not change what it answers: the name is the installation's."""
    path = tmp_path / release.FILE
    path.write_text("v0.207\n", encoding="utf-8")
    monkeypatch.setattr(release, "_file", lambda: path)
    app = FastAPI()
    api_mod.mount_api(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1"),
                      connect=lambda: pytest.fail("this test opens no database"))
    client = TestClient(app, base_url="https://testserver")
    assert client.get("/api/v1/meta").json()["release"] == "v0.207"

    path.write_text("v0.208\n", encoding="utf-8")

    assert client.get("/api/v1/meta").json()["release"] == "v0.207"

