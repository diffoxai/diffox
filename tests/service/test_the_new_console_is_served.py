"""The new console's build is served at `/console` from the archive the wheel carries (`console_files`), inside
the real application: the site's 404 handler, the security headers, compression and the HEAD rule are all in play.

The build here is a small one of the real shape (the console's fetch script writes the archive the same way: the
page, the theme script, `build.json`, hashed files under `assets/`).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

import diffox.service.app as app_module
from diffox.service import console_files, indexing
from diffox.service.settings import Settings


#: The public site is a plugin the server serves when it is installed; a tree without it serves its own plain pages.
NEEDS_THE_SITE = pytest.mark.skipif(importlib.util.find_spec("diffox_site") is None,
                                    reason="the public site's package is not installed")

SOURCE = "c" * 40
PAGE = "<!doctype html><title>diffox</title><script src=\"/console/theme.js\"></script>"
SCRIPT = "console.log('the console');" * 200
FILES = {"index.html": PAGE, "theme.js": "1;", "build.json": json.dumps({"source": SOURCE}),
         "assets/index-abc123.js": SCRIPT, "assets/index-def456.css": "body{}",
         "assets/geist-latin-xyz.woff2": "font-bytes"}


def _archive(files: dict) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as out:
        for name, text in files.items():
            out.writestr(name, text)
    return packed.getvalue()


def _client(monkeypatch, build) -> TestClient:
    monkeypatch.setattr(app_module, "derived_identity", lambda s: ("@a-test-slug", 1))
    monkeypatch.setattr(app_module, "packaged_console", lambda: None)
    app = app_module.create_app(
        settings=Settings(database_url="postgresql://x/y", webhook_secret="s", app_id="1",
                          public_url="https://diffox.example"),
        connect=lambda: None, console=build)
    return TestClient(app)


@pytest.fixture
def served(monkeypatch) -> TestClient:
    return _client(monkeypatch, console_files.read(_archive(FILES)))


def _html(client: TestClient, path: str, **kw):
    return client.get(path, headers={"Accept": "text/html"}, follow_redirects=False, **kw)


def test_the_prefix_and_every_route_of_the_console_answer_the_page(served):
    for path in ("/console", "/console/", "/console/sign-in", "/console/a/21/home",
                 "/console/signed-in?code=x&state=y"):
        answer = _html(served, path)
        assert answer.status_code == 200, (path, answer.status_code, answer.headers.get("location"))
        assert answer.text == PAGE and answer.headers["content-type"] == "text/html; charset=utf-8", path
        assert answer.headers["cache-control"] == console_files.REVALIDATE, "the page names the hashed files"


def test_a_file_of_the_build_is_that_file_kept_as_long_as_its_name_allows(served):
    script = served.get("/console/assets/index-abc123.js")
    assert (script.status_code, script.text) == (200, SCRIPT)
    assert script.headers["content-type"] == "text/javascript; charset=utf-8"
    assert script.headers["cache-control"] == console_files.FOREVER
    assert served.get("/console/assets/index-def456.css").headers["content-type"] == "text/css; charset=utf-8"
    assert served.get("/console/assets/geist-latin-xyz.woff2").headers["content-type"] == "font/woff2"
    # a name that does not change when its content does is asked about on every use
    for fixed, kind in (("theme.js", "text/javascript; charset=utf-8"), ("build.json", "application/json")):
        answer = served.get(f"/console/{fixed}")
        assert (answer.status_code, answer.headers["content-type"]) == (200, kind)
        assert answer.headers["cache-control"] == console_files.REVALIDATE, fixed
    assert served.get("/console/build.json").json() == {"source": SOURCE}


def test_a_file_the_build_does_not_hold_is_a_plain_404_and_never_the_page(served):
    for gone in ("/console/assets/index-old999.js", "/console/assets/", "/console/favicon.ico",
                 "/console/a/21/report.csv", "/console/%2e%2e/schema.sql",
                 "/console/assets/..%2f..%2fschema.sql", "/console/.env"):
        answer = _html(served, gone)
        assert answer.status_code == 404 and answer.content == b"", (gone, answer.status_code, answer.text[:80])
        assert answer.headers["cache-control"] == "no-store", gone
    assert _html(served, "/console/a/21/report").text == PAGE, "control: a path with no dot is a console route"


def _raw(client: TestClient, path: str) -> tuple[int, bytes]:
    """`GET path` exactly as written. A client tidies `..` out of an address before it sends it; a hand-made request
    does not, so the application is called with the path it would really be handed."""
    import anyio

    got: dict = {"body": b""}

    async def _call():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                got["status"] = message["status"]
            elif message["type"] == "http.response.body":
                got["body"] += message.get("body", b"")

        await client.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
                          "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"",
                          "root_path": "", "headers": [(b"host", b"diffox.example"), (b"accept", b"*/*")],
                          "client": ("203.0.113.9", 1), "server": ("diffox.example", 443)}, receive, send)

    anyio.run(_call)
    return got["status"], got["body"]


def test_nothing_outside_the_build_is_reachable_through_the_prefix(served):
    """`schema.sql`, `ui.css` and the archive itself sit beside each other in the package, and none of them is a file
    of the build: a build's files are a dictionary's keys, so a path is looked up and never opened."""
    for path in ("/console/../schema.sql", "/console/assets/../../ui.css", "/console/assets/../../schema.sql",
                 "/console/../console_app.zip", "/console/console_app.zip", "/console/./schema.sql",
                 "/console//etc/passwd", "/console/../../../../etc/passwd"):
        status, body = _raw(served, path)
        assert status == 404 or body == PAGE.encode(), (path, status, body[:60])
        assert b"CREATE TABLE" not in body and not body.startswith(b"PK") and b"@font-face" not in body, path
    # control: the hand-made request does reach the build, and a real file of it comes back
    assert _raw(served, "/console/theme.js") == (200, b"1;")
    assert _raw(served, "/console/a/21/home") == (200, PAGE.encode())


def test_only_a_read_is_taken(served):
    head = served.head("/console/a/21/home")
    assert (head.status_code, head.content, head.headers["content-type"]) == (200, b"", "text/html; charset=utf-8")
    for method in ("post", "put", "patch", "delete"):
        assert getattr(served, method)("/console/a/21/home").status_code == 405, method
        assert getattr(served, method)("/console").status_code == 405, method


def test_an_unchanged_file_is_not_sent_again(served):
    first = served.get("/console/assets/index-abc123.js")
    etag = first.headers["etag"]
    assert etag == '"' + hashlib.sha256(SCRIPT.encode()).hexdigest()[:32] + '"'
    again = served.get("/console/assets/index-abc123.js", headers={"If-None-Match": f'"other", {etag}'})
    assert (again.status_code, again.content) == (304, b"")
    assert again.headers["cache-control"] == console_files.FOREVER
    assert served.get("/console/", headers={"If-None-Match": '"something-else"'}).status_code == 200


def test_every_answer_carries_the_policy_and_the_sites_headers(served):
    for path in ("/console", "/console/a/21/home", "/console/assets/index-abc123.js",
                 "/console/assets/gone.js"):
        headers = _html(served, path).headers
        assert headers["content-security-policy"] == console_files.CSP, path
        assert headers["x-robots-tag"] == "noindex", path
        assert headers["x-frame-options"] == "DENY" and headers["x-content-type-options"] == "nosniff", path
    policy = dict(part.strip().split(" ", 1) for part in console_files.CSP.split(";"))
    assert policy["script-src"] == "'self'" and policy["connect-src"] == "'self'" and policy["default-src"] == "'self'"
    assert policy["frame-ancestors"] == "'none'" and policy["object-src"] == "'none'"
    assert "unsafe" not in console_files.CSP and "*" not in console_files.CSP
    # control: the policy is this surface's alone; the site's pages still send none
    assert "content-security-policy" not in _html(served, "/").headers


def test_the_script_is_compressed_for_a_browser_that_asks(served):
    plain = served.get("/console/assets/index-abc123.js", headers={"Accept-Encoding": "identity"})
    packed = served.get("/console/assets/index-abc123.js", headers={"Accept-Encoding": "gzip"})
    assert packed.headers.get("content-encoding") == "gzip" and "content-encoding" not in plain.headers
    assert packed.text == plain.text == SCRIPT


def test_a_wheel_without_a_build_serves_no_such_address(monkeypatch):
    bare = _client(monkeypatch, None)
    for path in ("/console", "/console/", "/console/a/21/home", "/console/assets/index-abc123.js"):
        answer = _html(bare, path)
        assert answer.status_code == 404, (path, answer.status_code)
        assert PAGE not in answer.text and "content-security-policy" not in answer.headers, path
    paths = [getattr(route, "path", None) for route in bare.app.routes]
    assert console_files.PREFIX not in paths
    # UNDER THE PREFIX ONLY THE OLD CONSOLE'S ADDRESSES, each a redirect to where its screen went (`console_moved`)
    under = [route for route in bare.app.routes if (getattr(route, "path", None) or "").startswith(console_files.PREFIX)]
    assert under, "positive control: the old addresses are answered with a build or without one"
    assert {route.endpoint.__module__ for route in under} == {"diffox.service.console_moved"}
    # control: with a build the same application has the address
    with_build = _client(monkeypatch, console_files.read(_archive(FILES)))
    assert [getattr(r, "path", None) for r in with_build.app.routes].count(console_files.PREFIX) == 2


@NEEDS_THE_SITE
def test_the_address_is_kept_out_of_the_index_and_the_page_views(served):
    assert indexing._refused("/console") and indexing._refused("/console/a/21/home")
    assert not indexing._refused("/consoledoor"), "control: a prefix is a path segment, not a string"
    sitemap = served.get("/sitemap.xml")
    assert sitemap.status_code == 200 and "console-next" not in sitemap.text and "<loc>" in sitemap.text


def test_an_archive_that_is_no_build_is_refused():
    with pytest.raises(ValueError, match="no index.html"):
        console_files.read(_archive({k: v for k, v in FILES.items() if k != "index.html"}))
    for name in ("../schema.sql", "/etc/passwd", "assets/../../x.js", "a b.js", "assets\\x.js"):
        with pytest.raises(ValueError, match="names"):
            console_files.read(_archive({**FILES, name: "x"}))
    build = console_files.read(_archive(FILES))
    assert (build.source, sorted(build.files)) == (SOURCE, sorted(FILES))
    assert build.digest == hashlib.sha256(_archive(FILES)).hexdigest()
    assert console_files.read(_archive({**FILES, "build.json": "not json"})).source is None


def test_the_installation_carries_a_build_only_where_the_archive_is(monkeypatch, tmp_path, capsys):
    """`packaged` reads the package's own archive: none in a checkout, and the build where the deploy put one."""
    monkeypatch.setattr(console_files, "_archive_file", lambda: tmp_path / console_files.ARCHIVE)
    assert console_files.packaged() is None
    assert capsys.readouterr().err == "", "no archive is no fault, and nothing is said"
    (tmp_path / console_files.ARCHIVE).write_bytes(_archive(FILES))
    assert console_files.packaged().source == SOURCE


def _deflated(files: dict) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for name, text in files.items():
            out.writestr(name, text)
    return packed.getvalue()


def _with_a_damaged_stream(archive: bytes, name: str) -> bytes:
    """`archive` with the compressed bytes of `name` overwritten: its directory is whole and its content is not."""
    with zipfile.ZipFile(io.BytesIO(archive)) as packed:
        entry = packed.getinfo(name)
    start = entry.header_offset + 30 + len(entry.filename.encode()) + int.from_bytes(
        archive[entry.header_offset + 28:entry.header_offset + 30], "little")
    return archive[:start] + b"\xff" * entry.compress_size + archive[start + entry.compress_size:]


@NEEDS_THE_SITE
def test_an_archive_damaged_in_any_way_is_no_console_and_the_service_still_starts(monkeypatch, tmp_path, capsys):
    """EVERY KIND OF DAMAGE, NOT THE KINDS SOMEBODY LISTED: the list missed `zlib.error`, and the application would
    then have failed to build over a console on trial. Each archive here is damaged a
    different way, the application is built with it in the package, and the rest of the service answers."""
    import zlib

    whole = _deflated({**FILES, "assets/index-abc123.js": SCRIPT})
    stream = _with_a_damaged_stream(whole, "assets/index-abc123.js")
    # control: this fixture is the kind the old list did not catch, and a whole archive is a build
    with pytest.raises(zlib.error):
        console_files.read(stream)
    assert console_files.read(whole).source == SOURCE

    monkeypatch.setattr(app_module, "derived_identity", lambda s: ("@a-test-slug", 1))
    monkeypatch.setattr(console_files, "_archive_file", lambda: tmp_path / console_files.ARCHIVE)
    damaged = {"a compressed stream that is not one": stream, "half an archive": whole[:len(whole) // 2],
               "not an archive": b"not an archive", "an empty file": b"",
               "an archive with no page": _archive({k: v for k, v in FILES.items() if k != "index.html"})}
    for how, raw in damaged.items():
        (tmp_path / console_files.ARCHIVE).write_bytes(raw)
        app = app_module.create_app(
            settings=Settings(database_url="postgresql://x/y", webhook_secret="s", app_id="1",
                              public_url="https://diffox.example"), connect=lambda: None)
        client = TestClient(app)
        assert "present and unreadable" in capsys.readouterr().err, how
        assert _html(client, "/console").status_code == 404, how
        assert client.get("/api/v1/meta").status_code == 200, f"{how}: the rest of the service must answer"
    # control: the whole archive in the same place is served by the same application
    (tmp_path / console_files.ARCHIVE).write_bytes(whole)
    served = TestClient(app_module.create_app(
        settings=Settings(database_url="postgresql://x/y", webhook_secret="s", app_id="1",
                          public_url="https://diffox.example"), connect=lambda: None))
    assert _html(served, "/console").text == PAGE and capsys.readouterr().err == ""
