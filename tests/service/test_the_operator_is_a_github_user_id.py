"""The operator as a person: a console session whose GitHub id is in `Settings.operator_ids` opens `/admin`, and
nothing else does.

What these tests pin: who gets in, whose form token a form must carry, where everybody else is sent, and that a password
opens nothing. No network: the exchange with GitHub is a fake, and most tests open a session row directly.
"""
from __future__ import annotations

import base64
import datetime as dt
import urllib.parse
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox import naming
from diffox.service import login as login_mod, panel as panel_mod, records
from diffox.service.settings import ConfigurationError, Settings, _operators, load
from tests.service.shell_rows import menu_of

pytestmark = pytest.mark.usefixtures("_database_gate")

SECRET = "s" * 32


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                github_client_id="Iv1.client", github_client_secret="cs",
                session_secret=SECRET, operator_ids=(1000001,))
    base.update(over)
    return Settings(**base)


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _app(conn, settings):
    """The panel, the sign-in and the console on ONE app, the way `create_app` mounts them:
    a redirect to the sign-in is only worth asserting on an app that would answer it. The
    exchange with GitHub is a fake that hands back the operator."""
    app = FastAPI()
    panel_mod.mount_panel(app, settings, connect=_connect(conn))
    login_mod.mount_login(app, settings, connect=_connect(conn),
                          exchange=lambda **_: {"access_token": "ghu_tok", "expires_in": 28800},
                          whoami=lambda _token: (1000001, "octo-lab"))
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _session(conn, login, raw="sess-1", github_user_id=1000001):
    """A session row for `login`, under `github_user_id` — the operator's id by default,
    since most of this file's sessions are the operator's. `is_operator` now reads the id
    and not the login, so a stranger or a customer session passes a different id here;
    the login string it still carries is display only."""
    records.open_session(conn, token_id_hash=login_mod._hash(raw), github_user_id=github_user_id,
                         login=login, token="ghu_tok",
                         expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8))
    return raw


def test_the_setting_is_numeric_ids_deduplicated_and_blank_free():
    """A GitHub login is renameable and re-registrable: an operator who renames or deletes
    their account frees a name anybody can take, and that name opened `/admin`
    (dev @ adf67234). The numeric id is the identity GitHub never reuses."""
    assert _operators(" 1000001, 7 ,1000001,, ") == (1000001, 7)
    assert _operators(None) == () and _operators("  ") == ()
    with pytest.raises(ConfigurationError):
        _operators("octo-lab")
    with pytest.raises(ConfigurationError):
        # "²" (superscript two) is `str.isdigit()` but not `str.isdecimal()`, so
        # `int("²")` raises a bare `ValueError` the `isdigit()` pre-check never sees —
        # this must still surface as `load()`'s own `ConfigurationError`, not crash it.
        _operators("²")
    assert login_mod.is_operator(_settings(), 1000001) is True
    assert login_mod.is_operator(_settings(), 8) is False
    assert login_mod.is_operator(_settings(operator_ids=()), 1000001) is False


def test_an_operator_s_session_opens_the_panel_with_its_own_form_token(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (42, 'acme', 'pending')")
    settings = _settings()
    c = _app(db, settings)
    raw = _session(db, "octo-lab")
    c.cookies.set(login_mod.SESSION_COOKIE, raw)
    # A PAGE THAT DRAWS A FORM: the waiting account's own page and its approve form — the overview draws none since
    # premium panels S4, Task 8, and Müşteriler's Onayla opens this page until Task 11's dialog.
    page = c.get("/admin/i/42")
    assert page.status_code == 200
    # THE ACCOUNT MENU NAMES THE PERSON (premium panels S1): "<login> · via GitHub" heads it, and its last row is the
    # sign-out.
    menu = menu_of(page.text)
    assert "octo-lab · via GitHub" in menu
    assert 'action="/logout"' in menu
    token = login_mod.form_token(SECRET, login_mod._hash(raw))
    assert f'name="token" value="{token}"' in page.text
    r = c.post("/admin/i/42/status", data={"token": token, "status": "allowed"}, follow_redirects=False)
    assert r.status_code == 303
    assert db.execute("SELECT status FROM installations WHERE installation_id = 42").fetchone()[0] == "allowed"


def test_one_session_s_form_does_not_carry_another_s_token(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (42, 'acme', 'pending')")
    c = _app(db, _settings())
    own, other = _session(db, "octo-lab"), _session(db, "octo-lab", raw="sess-2")
    c.cookies.set(login_mod.SESSION_COOKIE, own)
    foreign, mine = (login_mod.form_token(SECRET, login_mod._hash(raw)) for raw in (other, own))
    data = {"status": "allowed"}
    r = c.post("/admin/i/42/status", data={"token": foreign, **data}, follow_redirects=False)
    assert r.status_code == 403, "a token of the same person's other session"
    r = c.post("/admin/i/42/status", data={"token": mine, **data}, follow_redirects=False)
    assert r.status_code == 303, "the positive control: the session's own token"


def _sign_in(location):
    """`(path, query)` of a redirect, read the way the browser reads it."""
    where = urllib.parse.urlsplit(location)
    return where.path, urllib.parse.parse_qs(where.query)


def test_a_browser_with_no_session_goes_to_the_sign_in_and_comes_back_to_the_page_it_asked_for(db):
    """THE OPERATOR SIGNS IN WITH GITHUB AND HAS NO PASSWORD TO TYPE. Reported 2026-10-12
    with a screenshot: the session had run out, and `/admin` answered with the browser's
    own username-and-password box — the other door, which the person standing there has
    never used. The console's answer to the same request is the sign-in with the page asked
    for as `next`, and this is that answer here.

    FOLLOWED TO THE END, not read off one header: the address is walked through the
    sign-in and GitHub's callback on an app that mounts them, and what is asserted last is
    the page itself, opened as the operator. A redirect to a route nobody mounted, or one
    that dropped the page, passes a test that stops at the `Location`."""
    c = _app(db, _settings())
    asked = "/admin/queue?days=7"
    r = c.get(asked, follow_redirects=False)
    assert r.status_code == 302 and r.text == "", (r.status_code, r.text)
    assert "WWW-Authenticate" not in r.headers, "this header is the password box"
    assert _sign_in(r.headers["location"]) == ("/login", {"next": [asked]})
    to_github = c.get(r.headers["location"], follow_redirects=False)
    github, query = _sign_in(to_github.headers["location"])
    assert to_github.status_code == 302 and github == "/login/oauth/authorize", to_github.headers
    back = c.get(f"/callback?code=c&state={query['state'][0]}", follow_redirects=False)
    assert back.status_code == 302 and back.headers["location"] == asked, back.headers
    page = c.get(back.headers["location"], follow_redirects=False)
    assert page.status_code == 200 and "<b>octo-lab</b>" in page.text, page.status_code


def test_a_cookie_whose_session_is_gone_and_a_write_with_none_both_go_to_the_sign_in(db):
    """The two other shapes of "the sign-in ran out". A cookie outliving its row is one — the
    console closes a session GitHub has revoked — and a form posted from a page left open
    overnight is the other. The write carries no `next`: the sign-in returns by GET and the
    address of a write answers one with 405 (`login.asked_for`)."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (42, 'acme', 'pending')")
    c = _app(db, _settings())
    c.cookies.set(login_mod.SESSION_COOKIE, "a-session-nobody-opened")
    stale = c.get("/admin", follow_redirects=False)
    assert stale.status_code == 302 and _sign_in(stale.headers["location"]) == ("/login", {"next": ["/admin"]})
    c.cookies.clear()
    write = c.post("/admin/i/42/status", data={"token": "x", "status": "allowed"}, follow_redirects=False)
    assert write.status_code == 302 and _sign_in(write.headers["location"]) == ("/login", {}), write.headers
    assert db.execute("SELECT status FROM installations WHERE installation_id = 42").fetchone()[0] == "pending"


def test_the_sign_in_s_address_survives_a_proxy_that_strips_a_prefix(db):
    """The prefix goes on the sign-in's own address and NOT into `next`: `/callback` joins it
    after the sign-in, so one carried there would be on the way back twice."""
    c = _app(db, _settings())
    r = c.get("/admin", headers={"x-forwarded-prefix": "/vipuna"}, follow_redirects=False)
    assert _sign_in(r.headers["location"]) == ("/vipuna/login", {"next": ["/admin"]}), r.headers


def test_a_password_opens_nothing_and_asks_for_nothing(db, monkeypatch, capsys):
    """THE SHARED PASSWORD IS GONE. A box that still sets it starts, says so without printing it, and a request carrying
    it is a request with no session: sent to the sign-in, never asked for a password and never let in. With the
    operator's session beside it the header is not read at all."""
    for name, value in (("DATABASE_URL", "postgresql:///x"), ("GITHUB_WEBHOOK_SECRET", "w"), ("GITHUB_APP_ID", "1"),
                        ("GITHUB_CLIENT_ID", "Iv1.client"), ("GITHUB_CLIENT_SECRET", "cs"),
                        (naming.name("SESSION_SECRET"), SECRET), (naming.name("OPERATORS"), "1000001"),
                        (naming.name("ADMIN_TOKEN"), "the-old-password")):
        monkeypatch.setenv(name, value)
    settings = load()
    said = capsys.readouterr().err
    assert f"{naming.name('ADMIN_TOKEN')} is set and opens nothing" in said and "the-old-password" not in said, said
    assert "the-old-password" not in repr(vars(settings)).replace(SECRET, ""), "no field holds it"
    c = _app(db, settings)
    basic = {"Authorization": "Basic " + base64.b64encode(b"admin:the-old-password").decode()}
    r = c.get("/admin", headers=basic, follow_redirects=False)
    assert (r.status_code, r.text) == (302, "") and "WWW-Authenticate" not in r.headers, r.headers
    assert _sign_in(r.headers["location"]) == ("/login", {"next": ["/admin"]})
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    assert c.get("/admin", headers=basic, follow_redirects=False).status_code == 200


def test_a_box_that_set_the_password_and_names_no_operator_is_told_what_to_set(monkeypatch, capsys):
    """Its panel is a 404 from this release on, so the line it starts with has to name the setting that brings it back."""
    for name, value in (("DATABASE_URL", "postgresql:///x"), ("GITHUB_WEBHOOK_SECRET", "w"), ("GITHUB_APP_ID", "1")):
        monkeypatch.setenv(name, value)
    for suffix in ("OPERATORS", "ADMIN_TOKEN"):
        for spelling in naming.spellings(suffix):
            monkeypatch.delenv(spelling, raising=False)
    load()
    assert "opens nothing" not in capsys.readouterr().err, "POSITIVE CONTROL: a box without it is told nothing"
    monkeypatch.setenv(naming.name("ADMIN_TOKEN"), "the-old-password")
    load()
    said = capsys.readouterr().err
    assert f"It reads {naming.name('OPERATORS')}, and there is no panel until it names one" in said, said


def test_somebody_else_s_session_goes_to_the_console_and_reads_nothing(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (42, 'acme', 'pending')")
    c = _app(db, _settings())
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "stranger", github_user_id=7))
    r = c.get("/admin/i/42", follow_redirects=False)
    assert (r.status_code, r.headers.get("location"), r.text) == (302, "/console", "")
    # AN OPERATOR'S LOGIN ON ANOTHER ID IS SOMEBODY ELSE: the id is what is compared, never the name.
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab", raw="sess-namesake", github_user_id=8))
    r = c.get("/admin/i/42", follow_redirects=False)
    assert (r.status_code, r.headers.get("location"), r.text) == (302, "/console", "")
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab", raw="sess-op"))
    assert "acme" in c.get("/admin/i/42").text, "POSITIVE CONTROL: there was a page to read"


def test_the_fleet_shows_the_way_back(db):
    """In the account menu since premium panels S1, the one place the reader asks "who am I here, and where else can I
    be": the way back to their own accounts, and the operator surface ticked. It was a sidebar row once, and an
    operator with an account of their own did not find it."""
    c = _app(db, _settings())
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    page = c.get("/admin")
    assert page.status_code == 200
    menu = menu_of(page.text)
    assert '<a href="/console?list=1" data-menu-item="my-accounts"' in menu, menu[:600]
    assert '<a href="/admin" data-menu-item="permission" class="mi mi-2" data-radio aria-current="true"' in menu, \
        "and says which one is on"
