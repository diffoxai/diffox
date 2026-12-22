"""The API's edge, with no database: `/meta`, the one shape of every error, the request id, and who gets a CORS answer.

What each test pins is a rule of `api`'s module docstring, asked of the application `mount_api` builds and not of the
helpers it is made of.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import api as api_mod
from diffox.service import language
from diffox.service.settings import ConfigurationError, Settings, _console_origins, load

CONSOLE = "https://diffox.ai"
SIGN_IN = dict(github_client_id="Iv1.client", github_client_secret="cs", session_secret="s" * 32)


def _settings(**over) -> Settings:
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1")
    base.update(over)
    return Settings(**base)


def _client(settings: Settings, *, mention=lambda: "@diffox-ai") -> tuple[TestClient, FastAPI]:
    app = FastAPI()
    api = api_mod.mount_api(app, settings, connect=lambda: pytest.fail("this test opens no database"),
                            mention=mention)
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False), api


def _is_a_problem(response, status: int, code: str) -> dict:
    """The contract's one error shape, with the request id the header carries repeated in the body."""
    assert response.status_code == status, (response.status_code, response.text)
    assert response.headers["content-type"] == api_mod.PROBLEM, response.headers["content-type"]
    body = response.json()
    assert body["code"] == code, body
    assert body["status"] == status and body["type"] == "about:blank" and body["title"], body
    assert body["request_id"] == response.headers["x-request-id"], (body, response.headers)
    return body


def test_meta_names_the_sign_in_the_languages_and_the_products():
    client, _ = _client(_settings(**SIGN_IN, ultra_selectable=True))

    body = client.get("/api/v1/meta").json()

    assert body == {
        "api_version": api_mod.API_VERSION,
        "release": None,
        "site_pages": [],
        "sign_in": {"provider": "github", "app_slug": "diffox-ai",
                    "install_url": "https://github.com/apps/diffox-ai/installations/new"},
        "languages": list(language.AVAILABLE),
        "products": ["diffox", "ultra"],
        "capabilities": {},
    }
    assert len(body["languages"]) >= 2, "control: the list is read off the site's tables"


def test_meta_says_a_server_without_the_sign_in_has_none_and_an_unknown_handle_is_not_a_server_without_one():
    without, _ = _client(_settings())
    unknown, _ = _client(_settings(**SIGN_IN), mention=lambda: None)

    assert without.get("/api/v1/meta").json()["sign_in"] is None
    assert unknown.get("/api/v1/meta").json()["sign_in"] == {"provider": "github", "app_slug": None,
                                                           "install_url": None}
    assert without.get("/api/v1/meta").json()["products"] == ["diffox"], "ultra is offered only where it is selectable"


def test_without_the_three_secrets_the_sign_in_is_not_there_at_all():
    client, _ = _client(_settings(github_client_secret="cs", session_secret="s" * 32))

    for path in ("/api/v1/auth/authorize", "/api/v1/auth/callback", "/api/v1/me"):
        _is_a_problem(client.get(path), 404, "not_found")
    _is_a_problem(client.post("/api/v1/auth/token", json={}), 404, "not_found")
    assert client.get("/api/v1/meta").status_code == 200, "control: the API itself is mounted"


def test_every_error_under_the_prefix_is_the_one_shape_and_carries_the_request_id(capsys):
    client, api = _client(_settings(**SIGN_IN))

    @api.get("/boom")
    def _boom():
        raise RuntimeError("a message that must stay out of the journal: ghu_secret")

    _is_a_problem(client.get("/api/v1/no-such-thing"), 404, "not_found")
    refused = client.post("/api/v1/meta")
    _is_a_problem(refused, 405, "method_not_allowed")
    assert "GET" in refused.headers["allow"], refused.headers
    _is_a_problem(client.post("/api/v1/auth/token", content=b"{not json",
                              headers={"content-type": "application/json"}), 400, "validation_failed")
    _is_a_problem(client.get("/api/v1/me"), 401, "unauthenticated")
    crashed = _is_a_problem(client.get("/api/v1/boom"), 500, "internal_error")

    err = capsys.readouterr().err
    assert crashed["request_id"] in err and "RuntimeError" in err, err
    assert "ghu_secret" not in err and "ghu_secret" not in str(crashed), "a 500 never repeats what the request carried"


def test_two_requests_get_two_ids():
    client, _ = _client(_settings())

    first, second = client.get("/api/v1/meta"), client.get("/api/v1/meta")

    assert first.headers["x-request-id"] != second.headers["x-request-id"]
    assert len(first.headers["x-request-id"]) == 16


def test_only_a_console_origin_gets_a_cors_answer_and_nobody_gets_credentials():
    client, _ = _client(_settings(console_origins=(CONSOLE, "http://localhost:5173")))
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization"}

    ours = client.get("/api/v1/meta", headers={"Origin": CONSOLE})
    local = client.get("/api/v1/meta", headers={"Origin": "http://localhost:5173"})
    theirs = client.get("/api/v1/meta", headers={"Origin": "https://diffox.ai.elsewhere.example"})
    asked = client.options("/api/v1/auth/token", headers={"Origin": CONSOLE, **preflight})
    refused = client.options("/api/v1/auth/token", headers={"Origin": "https://elsewhere.example", **preflight})

    assert ours.headers["access-control-allow-origin"] == CONSOLE
    assert "X-Request-Id" in ours.headers["access-control-expose-headers"]
    assert local.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert theirs.status_code == 200 and "access-control-allow-origin" not in theirs.headers, \
        "another origin is answered, and its browser is not told it may read the answer"
    assert asked.status_code == 204 and asked.headers["access-control-allow-origin"] == CONSOLE
    assert "Authorization" in asked.headers["access-control-allow-headers"]
    assert "POST" in asked.headers["access-control-allow-methods"]
    _is_a_problem(refused, 403, "origin_not_allowed")
    assert "access-control-allow-origin" not in refused.headers
    for response in (ours, local, theirs, asked, refused):
        assert "Origin" in response.headers["vary"], response.headers
        assert "access-control-allow-credentials" not in response.headers


def test_a_500_still_carries_the_request_id_and_the_cors_answer():
    """`_Edge` sits outside `ServerErrorMiddleware`: the one answer a middleware added inside it would miss."""
    client, api = _client(_settings())

    @api.get("/boom")
    def _boom():
        raise RuntimeError("boom")

    response = client.get("/api/v1/boom", headers={"Origin": CONSOLE})

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == CONSOLE
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_the_site_s_own_pages_keep_their_own_answers():
    """The API's handlers are its own application's: a 404 outside the prefix is not turned into JSON."""
    app = FastAPI()

    @app.get("/page")
    def _page():
        return "page"

    api_mod.mount_api(app, _settings())
    client = TestClient(app)

    assert client.get("/missing").json() == {"detail": "Not Found"}, "FastAPI's own 404, untouched"
    assert "x-request-id" not in client.get("/page").headers
    assert client.get("/api/v1/meta").headers["x-request-id"], "control: the API's answers carry one"


def test_a_server_that_names_no_console_takes_the_one_at_its_own_address(_min_env, monkeypatch):
    """THE PACKAGE CARRIES THE CONSOLE AND SERVES IT BESIDE THE API, so `DIFFOX_PUBLIC_URL` alone is enough for a sign-in
    to return to it. Read through `load()`, which is where the two settings meet."""
    assert load().console_origins == (CONSOLE,), "neither set: the shipped address, which is its own console's"

    monkeypatch.setenv("DIFFOX_PUBLIC_URL", "https://Reviews.example.com:8443/diffox/")
    assert load().console_origins == ("https://reviews.example.com:8443",), "the origin, without the proxy's prefix"
    monkeypatch.setenv("DIFFOX_CONSOLE_ORIGINS", " , ")
    assert load().console_origins == ("https://reviews.example.com:8443",), "a list of nothing names none"
    monkeypatch.setenv("DIFFOX_CONSOLE_ORIGINS", "http://localhost:5173")
    assert load().console_origins == ("http://localhost:5173",), "a list that names one is the whole list"


@pytest.mark.parametrize("written, sent", [
    ("https://reviews.example.com:443", "https://reviews.example.com"), ("http://localhost:80", "http://localhost"),
    ("http://[::1]:80", "http://[::1]"),
    # controls: a port the scheme does not imply is part of the origin, one that ends in the same digits included
    ("https://reviews.example.com:8443", "https://reviews.example.com:8443"),
    ("https://reviews.example.com:80", "https://reviews.example.com:80"),
    ("http://localhost:443", "http://localhost:443")])
def test_an_origin_is_kept_without_the_port_a_browser_leaves_out(_min_env, monkeypatch, written, sent):
    """A BROWSER SENDS `https://host` FOR `https://host:443`, and the comparison is a string's: the port kept as it was typed
    would refuse every sign-in to a server that started without a word. Both settings an origin comes from."""
    monkeypatch.setenv("DIFFOX_PUBLIC_URL", written + "/")
    assert load().console_origins == (sent,)
    monkeypatch.setenv("DIFFOX_PUBLIC_URL", "https://elsewhere.example.com")
    monkeypatch.setenv("DIFFOX_CONSOLE_ORIGINS", written)
    assert load().console_origins == (sent,)


@pytest.mark.parametrize("unset", [None, "", " / "])
def test_a_server_not_told_its_address_says_which_one_it_took_and_one_told_says_nothing(_min_env, monkeypatch, capsys, unset):
    """THE SHIPPED ADDRESS IS ANOTHER SERVER'S ON EVERY SERVER BUT ONE, where nobody can sign in and the links in a comment
    lead away, so taking it is said at the start, by the setting's name."""
    def said() -> list[str]:
        capsys.readouterr()
        assert load().public_url == address
        return [line for line in capsys.readouterr().err.splitlines() if "PUBLIC_URL" in line]

    address = CONSOLE
    if unset is not None:
        monkeypatch.setenv("DIFFOX_PUBLIC_URL", unset)
    line, = said()
    assert line.startswith("diffox: DIFFOX_PUBLIC_URL is not set") and CONSOLE in line, line

    address = "https://reviews.example.com"
    monkeypatch.setenv("DIFFOX_PUBLIC_URL", address)
    assert said() == []


@pytest.mark.parametrize("address", ["http://reviews.example.com", "reviews.example.com", "https://[bad"])
def test_a_sign_in_that_could_return_nowhere_stops_the_server_and_one_not_set_up_does_not(_min_env, monkeypatch, address):
    """NO ORIGIN, AND NEVER THE SHIPPED ADDRESS, which is another server's console. A server set up to sign people in
    refuses to start over it, naming the setting, instead of refusing every person who tries; one that signs nobody in
    needs none and starts. The control is the same sign-in at an address it may return to."""
    monkeypatch.setenv("DIFFOX_PUBLIC_URL", address)
    assert load().console_origins == ()
    api_mod.mount_api(FastAPI(), load(), connect=lambda: None)

    for name in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "DIFFOX_SESSION_SECRET"):
        monkeypatch.setenv(name, "set")
    with pytest.raises(ConfigurationError, match="no sign-in could return to this server's console") as refused:
        api_mod.mount_api(FastAPI(), load(), connect=lambda: None)
    assert refused.value.names == ("DIFFOX_PUBLIC_URL",) and address not in str(refused.value)

    monkeypatch.setenv("DIFFOX_PUBLIC_URL", "https://reviews.example.com")
    api_mod.mount_api(FastAPI(), load(), connect=lambda: None)


def test_the_console_origins_setting_takes_origins_and_refuses_anything_else(monkeypatch):
    assert _console_origins(None) == (CONSOLE,)
    assert _console_origins(" https://console.example.com/ , http://localhost:5173,https://console.example.com") == \
        ("https://console.example.com", "http://localhost:5173")
    assert _console_origins("HTTPS://Console.Example.com:8443") == ("https://console.example.com:8443",)
    monkeypatch.setenv("DIFFOX_CONSOLE_ORIGINS", "set")
    for wrong in ("https://diffox.ai/console", "http://diffox.ai", "diffox.ai", "https://", "ftp://diffox.ai",
                  "https://diffox.ai?x=1", "https://user@diffox.ai"):
        with pytest.raises(ConfigurationError) as refused:
            _console_origins(wrong)
        assert refused.value.names == ("DIFFOX_CONSOLE_ORIGINS",), (wrong, refused.value.names)
