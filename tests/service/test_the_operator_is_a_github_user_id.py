"""The operator as a person: a console session whose GitHub id is in
`Settings.operator_ids` opens `/admin`, beside the password and never instead of it.

Two doors, one guard. What these tests pin: who gets in, whose form token each door's
forms must carry, that the doors cannot vouch for each other's forms, and that the
console shows the operator a "Fleet" link. No network: the console's GitHub calls are a
fake, and the sign-in is never exercised — a session row is opened directly.
"""
from __future__ import annotations

import base64
import datetime as dt
import urllib.parse
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import login as login_mod, panel as panel_mod, records
from diffox.service.settings import ConfigurationError, Settings, _operators
from tests.service.shell_rows import menu_of

pytestmark = pytest.mark.usefixtures("_database_gate")

PASSWORD = "the-operator-password"
SECRET = "s" * 32
FORM = panel_mod.admin_form_token(PASSWORD)


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                admin_token=PASSWORD, github_client_id="Iv1.client", github_client_secret="cs",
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


def _basic():
    return {"Authorization": "Basic " + base64.b64encode(f"op:{PASSWORD}".encode()).decode()}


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
    # THE ACCOUNT MENU NAMES THE PERSON AND THE DOOR (premium panels S1): "<login> · via GitHub" heads it, and its
    # last row is the sign-out the password door's menu does not have.
    menu = menu_of(page.text)
    assert "octo-lab · via GitHub" in menu
    assert 'action="/logout"' in menu, "the session door has a sign-out; the password door has none"
    token = login_mod.form_token(SECRET, login_mod._hash(raw))
    assert f'name="token" value="{token}"' in page.text and PASSWORD not in page.text
    r = c.post("/admin/i/42/status", data={"token": token, "status": "allowed"}, follow_redirects=False)
    assert r.status_code == 303
    assert db.execute("SELECT status FROM installations WHERE installation_id = 42").fetchone()[0] == "allowed"


def test_the_two_doors_cannot_vouch_for_each_other_s_forms(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (42, 'acme', 'pending')")
    c = _app(db, _settings())
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    r = c.post("/admin/i/42/status", data={"token": PASSWORD, "status": "allowed"}, follow_redirects=False)
    assert r.status_code == 403, "a session's form does not carry the password"
    session_token = login_mod.form_token(SECRET, login_mod._hash("sess-1"))
    c.cookies.clear()
    r = c.post("/admin/i/42/status", data={"token": session_token, "status": "allowed"},
               headers=_basic(), follow_redirects=False)
    assert r.status_code == 403, "the password's form does not carry a session token"
    r = c.post("/admin/i/42/status", data={"token": FORM, "status": "allowed"},
               headers=_basic(), follow_redirects=False)
    assert r.status_code == 303, "the positive control: the password door, with its own derived token"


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
    write = c.post("/admin/i/42/status", data={"token": FORM, "status": "allowed"}, follow_redirects=False)
    assert write.status_code == 302 and _sign_in(write.headers["location"]) == ("/login", {}), write.headers
    assert db.execute("SELECT status FROM installations WHERE installation_id = 42").fetchone()[0] == "pending"


def test_the_sign_in_s_address_survives_a_proxy_that_strips_a_prefix(db):
    """The prefix goes on the sign-in's own address and NOT into `next`: `/callback` joins it
    after the sign-in, so one carried there would be on the way back twice."""
    c = _app(db, _settings())
    r = c.get("/admin", headers={"x-forwarded-prefix": "/vipuna"}, follow_redirects=False)
    assert _sign_in(r.headers["location"]) == ("/vipuna/login", {"next": ["/admin"]}), r.headers


def test_a_wrong_password_is_asked_again_and_is_not_sent_to_github(db):
    """A request that brought an `Authorization` header is at the PASSWORD door, and the
    browser asks again only when it is challenged again. With an operator's session beside
    it the session still opens the page — the control that says the header alone refuses
    nothing."""
    c = _app(db, _settings())
    wrong = {"Authorization": "Basic " + base64.b64encode(b"op:not-the-password").decode()}
    r = c.get("/admin", headers=wrong, follow_redirects=False)
    assert r.status_code == 401 and r.headers.get("WWW-Authenticate") == panel_mod._REALM and r.text == ""
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    assert c.get("/admin", headers=wrong, follow_redirects=False).status_code == 200
    # AND WITH SOMEBODY ELSE'S SESSION BESIDE IT the wrong password is still asked again:
    # the header says which door this request is at, whoever the cookie belongs to.
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "stranger", raw="sess-wrong-pw", github_user_id=7))
    r = c.get("/admin", headers=wrong, follow_redirects=False)
    assert r.status_code == 401 and r.headers.get("WWW-Authenticate") == panel_mod._REALM and r.text == ""


def test_a_closed_password_door_still_lets_the_operator_s_session_in(db):
    """The brake closes the PASSWORD door only (`panel._PasswordBrake`). After a run of wrong passwords the right one waits, and
    the operator's GitHub session opens the panel as before — even from a browser still sending the wrong password."""
    c = _app(db, _settings())
    for i in range(panel_mod.PASSWORD_MISSES_BEFORE_CLOSE):
        guess = {"Authorization": "Basic " + base64.b64encode(f"op:guess-{i}".encode()).decode()}
        c.get("/admin", headers=guess, follow_redirects=False)
    assert c.get("/admin", headers=_basic(), follow_redirects=False).status_code == 429, "POSITIVE CONTROL: it is closed"
    wrong = {"Authorization": "Basic " + base64.b64encode(b"op:not-the-password").decode()}
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    assert c.get("/admin", follow_redirects=False).status_code == 200
    assert c.get("/admin", headers=wrong, follow_redirects=False).status_code == 200


def test_a_deployment_without_the_github_door_still_asks_for_the_password(db):
    """THE REDIRECT AND THE ROUTE IT NAMES ANSWER TO ONE PREDICATE. With no operator named,
    or without the sign-in's secrets, nobody can come back from a sign-in as the operator —
    and in the second case `/login` is not mounted at all — so the only door there is keeps
    its prompt. Without this a password-only deployment would send its operator to a 404."""
    for settings in (_settings(operator_ids=()), _settings(session_secret=None)):
        r = _app(db, settings).get("/admin", follow_redirects=False)
        assert r.status_code == 401 and r.headers.get("WWW-Authenticate") == panel_mod._REALM, r.headers
        assert "location" not in r.headers


def test_without_operators_or_without_the_session_secret_the_session_door_does_not_exist(db):
    for settings in (_settings(operator_ids=()), _settings(session_secret=None)):
        c = _app(db, settings)
        c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab", raw=f"raw-{id(settings)}"))
        assert c.get("/admin").status_code == 401
        assert c.get("/admin", headers=_basic()).status_code == 200, "the password still works"


def test_the_fleet_shows_the_session_door_the_way_back_and_the_password_door_none(db):
    """Both ways round, in the account menu since premium panels S1 — the one place the reader asks "who am I
    here, and where else can I be" — and no longer the hat switch beside the name.

    🔴 IT WAS A RAIL ITEM AND THE PERSON WHO OWNS THIS DEPLOYMENT COULD NOT FIND IT:
    "ben giriyorum direk admin olarak ama kullanıcı hesabıma geçiş yapamıyorum". The way back moved beside the name
    in 2026-09 and into the menu the name opens in S1; what is asserted is unchanged: the session door has it, with
    the operator surface ticked, and the password door has none.

    The password door has no console session, so it gets no way back — `/console` would answer it with the sign-in,
    and a hat you cannot wear is not a hat."""
    c = _app(db, _settings())
    c.cookies.set(login_mod.SESSION_COOKIE, _session(db, "octo-lab"))
    page = c.get("/admin")
    assert page.status_code == 200
    menu = menu_of(page.text)
    assert '<a href="/console?list=1" data-menu-item="my-accounts"' in menu, menu[:600]
    assert '<a href="/admin" data-menu-item="permission" class="mi mi-2" data-radio aria-current="true"' in menu, \
        "and says which one is on"
    c.cookies.clear()
    password = c.get("/admin", headers=_basic())
    assert password.status_code == 200, "the positive control: the password door still opens"
    assert 'id="account-menu"' in password.text, "positive control: the password door draws its own menu"
    assert 'href="/console"' not in password.text and 'data-menu-group="permission"' not in password.text
