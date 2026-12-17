"""Sign in with GitHub — the App's own OAuth, a server-side session, an opaque cookie.

`tests/service/conftest.py` refuses the network, so the two calls that leave this box —
the code exchange at github.com and `GET /user` — are injected. What the tests pin is
what the identity spec §8 asked for: no session → 302, `state` checked, token never in a
cookie, `HttpOnly` and `Secure` set.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import console_files
from diffox.service import login as login_mod
from diffox.service.settings import Settings


#: The public site is a plugin the server serves when it is installed; a tree without it serves its own plain pages.
NEEDS_THE_SITE = pytest.mark.skipif(importlib.util.find_spec("diffox_site") is None,
                                    reason="the public site's package is not installed")

pytestmark = pytest.mark.usefixtures("_database_gate")

_NOW = dt.datetime(2026, 9, 2, 12, 0, tzinfo=dt.timezone.utc)


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                github_client_id="Iv1.client", github_client_secret="cs",
                session_secret="s" * 32)
    base.update(over)
    return Settings(**base)


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _app(conn, *, exchange=None, whoami=None, settings=None):
    app = FastAPI()
    mounted = login_mod.mount_login(
        app, settings or _settings(), connect=_connect(conn),
        exchange=exchange or (lambda **kw: {"access_token": "ghu_tok", "expires_in": 28800}),
        whoami=whoami or (lambda token: (7, "mert")),
        now=lambda: _NOW)
    return app, mounted


def _client(app):
    # https, or httpx refuses to send back a `Secure` cookie
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _state_of(response) -> str:
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def test_WITHOUT_the_three_secrets_nothing_is_mounted(db):
    app, mounted = _app(db, settings=_settings(github_client_secret=None))
    assert mounted is False
    assert _client(app).get("/login", follow_redirects=False).status_code == 404


def test_login_redirects_to_github_with_state_pkce_and_a_signed_cookie(db):
    app, _ = _app(db)
    r = _client(app).get("/login", follow_redirects=False)
    assert r.status_code == 302
    url = urlsplit(r.headers["location"])
    assert (url.scheme, url.netloc, url.path) == ("https", "github.com",
                                                  "/login/oauth/authorize")
    q = parse_qs(url.query)
    assert q["client_id"] == ["Iv1.client"]
    assert q["code_challenge_method"] == ["S256"]
    assert len(q["state"][0]) >= 32
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(login_mod.STATE_COOKIE + "=")
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()


def test_callback_with_the_WRONG_state_opens_no_session(db):
    app, _ = _app(db)
    c = _client(app)
    c.get("/login", follow_redirects=False)
    r = c.get("/callback?code=abc&state=forged", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith(console_files.SIGN_IN_NOT_STARTED), \
        "the console's door, saying the sign-in did not start here"
    assert db.execute("SELECT count(*) FROM user_sessions").fetchone()[0] == 0


def test_callback_with_NO_state_cookie_is_refused(db):
    app, _ = _app(db)
    r = _client(app).get("/callback?code=abc&state=whatever", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith(console_files.SIGN_IN_NOT_STARTED)


@pytest.mark.parametrize("malformed", ["cookie", "query"])
def test_callback_with_non_ASCII_state_is_refused_without_exchanging_a_code(db, malformed):
    def no_exchange(**kwargs):
        pytest.fail("an invalid state reached the OAuth exchange")

    app, _ = _app(db, exchange=no_exchange)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    headers = {}
    if malformed == "cookie":
        headers = {b"cookie": b"diffox_login=AA.\xe9"}
    else:
        state = "\u00e9"
    response = c.get("/callback", params={"code": "abc", "state": state},
                     headers=headers, follow_redirects=False)
    assert response.status_code == 302 and response.headers["location"].endswith(console_files.SIGN_IN_NOT_STARTED)
    assert db.execute("SELECT count(*) FROM user_sessions").fetchone()[0] == 0


def test_callback_exchanges_the_code_stores_the_token_SERVER_SIDE_and_sets_the_cookie(db):
    seen = {}

    def _exchange(**kw):
        seen.update(kw)
        return {"access_token": "ghu_tok", "expires_in": 28800}

    app, _ = _app(db, exchange=_exchange)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    r = c.get(f"/callback?code=abc&state={state}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith("/console")
    assert seen["code"] == "abc" and seen["client_id"] == "Iv1.client"
    assert seen["code_verifier"], "PKCE verifier must travel with the code"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(login_mod.SESSION_COOKIE + "=")
    assert "ghu_tok" not in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie
    rows = db.execute("SELECT github_user_id, login, token FROM user_sessions").fetchall()
    assert rows == [(7, "mert", "ghu_tok")]


def test_the_session_cookie_is_an_opaque_id_whose_HASH_is_the_row(db):
    app, _ = _app(db)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    c.get(f"/callback?code=abc&state={state}", follow_redirects=False)
    raw = c.cookies.get(login_mod.SESSION_COOKIE)
    stored = db.execute("SELECT token_id_hash FROM user_sessions").fetchone()[0]
    assert stored == login_mod._hash(raw) and stored != raw


def test_a_failed_exchange_is_the_console_s_door_and_no_session(db):
    def _boom(**kw):
        raise login_mod.ExchangeFailed("github said no")

    app, _ = _app(db, exchange=_boom)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    r = c.get(f"/callback?code=abc&state={state}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith(console_files.sign_in_door("unavailable"))
    assert db.execute("SELECT count(*) FROM user_sessions").fetchone()[0] == 0


def test_logout_deletes_the_row_and_clears_the_cookie(db):
    app, _ = _app(db)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    c.get(f"/callback?code=abc&state={state}", follow_redirects=False)
    r = c.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert db.execute("SELECT count(*) FROM user_sessions").fetchone()[0] == 0
    cleared = r.headers["set-cookie"].lower()
    assert "max-age=0" in cleared or "expires" in cleared


def test_current_session_reads_the_row_behind_the_cookie(db):
    app, _ = _app(db)
    c = _client(app)
    state = _state_of(c.get("/login", follow_redirects=False))
    c.get(f"/callback?code=abc&state={state}", follow_redirects=False)
    raw = c.cookies.get(login_mod.SESSION_COOKIE)

    class _Req:
        cookies = {login_mod.SESSION_COOKIE: raw}

    got = login_mod.current_session(_Req(), db, now=_NOW)
    assert (got.github_user_id, got.login, got.token) == (7, "mert", "ghu_tok")
    assert login_mod.current_session(type("R", (), {"cookies": {}})(), db, now=_NOW) is None


@NEEDS_THE_SITE
def test_create_app_mounts_the_login_and_the_console_together(db):
    """THE CONSOLE IS THE BUILD THE RELEASE PINS (`console_files`) since 2026-12-11, and it asks the API who is signed
    in, so its page is served to anyone and the sign-in is this server's `/login` beside it."""
    import io
    import zipfile

    from diffox.service import console_files
    from diffox.service.app import create_app
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as out:
        out.writestr("index.html", "<!doctype html><title>the console</title>")
    app = create_app(_settings(), our_bot_id=1, our_mention="@diffoxai",
                     connect=_connect(db), console=console_files.read(packed.getvalue()))
    c = _client(app)
    assert c.get("/login", follow_redirects=False).status_code == 302
    r = c.get("/console", follow_redirects=False)
    assert r.status_code == 200 and "<title>the console</title>" in r.text
    # THE FRONT DOOR'S CONSOLE LINKS ARE THE SIGN-IN (the open-source page, 2026-11-24: "Start in the console")
    assert 'href="/login"' in c.get("/").text


def test_create_app_without_the_secrets_has_no_login_and_no_sign_in_link(db):
    from diffox.service.app import create_app
    app = create_app(_settings(github_client_id=None), our_bot_id=1,
                     our_mention="@diffoxai", connect=_connect(db))
    c = _client(app)
    assert c.get("/login", follow_redirects=False).status_code == 404
    assert "Sign in" not in c.get("/").text and 'href="/login"' not in c.get("/").text
