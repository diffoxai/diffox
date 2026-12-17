"""The permission switch's security requirements (spec 2026-10-25 §4.3), pinned on today's code
before the account menu changed (S0), and the S1 halves once it did: the menu's Yetki section for an operator alone
(requirement 2), its tick from the page and never from the hat (5), its rows as plain addresses (6), and the password
door's menu, which has none of a GitHub identity's rows.

WALKED FROM THE ROUTE TABLE, NEVER FROM A LIST. Every route below is read from `app.routes` on
the one app `create_app` would build out of the panel, the sign-in and the console, so a route a
later slice adds (Trafik, requeue) joins the walk by existing, and a count is never typed here.

THE READERS. One fake GitHub answers per token `ghu_<reader>`: the operator lists `acme` as its
admin; a member lists `acme` and one account the table has not met yet (`ARRIVING`); a personal
reader owns `acme` as a user account; nobody lists nothing; and one reader's membership question
is never answered (502), which is the console's 503 page. No network: the package's conftest
refuses `urlopen`, and a question this fake does not know is an `AssertionError`.
"""
from __future__ import annotations

import base64
import datetime as dt
import itertools
import re
import urllib.parse
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql

from diffox.service import diary_store, language, records
from diffox.service import login as login_mod
from diffox.service import panel as panel_mod
from diffox.service.settings import Settings
from tests.service.shell_rows import menu_of
from tests.service.preview_seed import IID, LOGIN, seed
from tests.service import proto_seed

pytestmark = pytest.mark.usefixtures("_database_gate")

OPERATOR = 1000001
MEMBER = 7
PERSONAL = 8
NOBODY = 9
UNANSWERED = 10
PASSWORD = "the-operator-password"
SECRET = "s" * 32

#: github user id -> (the reader's word in its token, its session login). PERSONAL's login is the
#: seeded account's own, so the user-account installation is its own.
_READERS = {OPERATOR: ("operator", "octo-lab"), MEMBER: ("member", "mina"), PERSONAL: ("personal", LOGIN),
            NOBODY: ("nobody", "nobody"), UNANSWERED: ("unanswered", "unanswered")}


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _app(db, *, operator_ids=(OPERATOR,), whoami=(MEMBER, "mina")) -> "tuple[FastAPI, TestClient]":
    """The panel, the sign-in and the console on ONE app, as `create_app` mounts them. Over
    https: every cookie is `secure=True` (`login._cookie`), so over http the state and session
    cookies would never come back."""
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                        admin_token=PASSWORD, github_client_id="Iv1.client", github_client_secret="cs",
                        session_secret=SECRET, operator_ids=operator_ids)
    app = FastAPI()
    panel_mod.mount_panel(app, settings, connect=_connect(db))
    login_mod.mount_login(app, settings, connect=_connect(db),
                          exchange=lambda **_: {"access_token": "ghu_member", "expires_in": 28800},
                          whoami=lambda _token: whoami)
    return app, TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


#: Raw session ids are numbered by this process, so two sign-ins of one reader never collide.
_SESSIONS = itertools.count(1)


def _sign_in(db, client: TestClient, who: int) -> str:
    """Open a session row for `who` (token `ghu_<reader>`, the reader's login), set its cookie,
    and answer the raw id."""
    reader, login = _READERS[who]
    raw = f"sess-{who}-{next(_SESSIONS)}"
    records.open_session(db, token_id_hash=login_mod._hash(raw), github_user_id=who, login=login,
                         token=f"ghu_{reader}",
                         expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8))
    client.cookies.set(login_mod.SESSION_COOKIE, raw)
    return raw


def _form_token(raw: str) -> str:
    """The form token a page opened by this session carries."""
    return login_mod.form_token(SECRET, login_mod._hash(raw))


def _routes(app: FastAPI, prefix: str) -> "tuple[list[str], list[str]]":
    """(GET paths, POST paths) under `prefix`, from `app.routes`."""
    gets: set = set()
    posts: set = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        if not path.startswith(prefix):
            continue
        if "GET" in methods:
            gets.add(path)
        if "POST" in methods:
            posts.add(path)
    return sorted(gets), sorted(posts)


_PLACEHOLDER = re.compile(r"\{([^}:]+)(?::[^}]*)?\}")
_WALK_SHA = "e" * 40


def _concrete(db, path: str) -> str:
    """`path` with its placeholders filled from the seed. One this walk does not know is a
    `KeyError`: a route it cannot fill is a route it would not have walked."""
    # A TRANSACTION NOBODY RECORDED: the invoice route (premium panels S3, Task 4) answers it 404 before it asks Paddle, which
    # is all this walk needs of it — it reads each route's headers and its body, and a refusal draws no HTML at all.
    # THE SEED'S GIVEN-UP DELIVERY for "Yeniden dene" (premium panels S4, Task 6): the one row its route would move, so a
    # write the walk lets through would show in `_state`.
    # A CONVERSATION AND A QUESTION NOBODY ASKED (build plan part 1, the console's questions): their routes answer 404 before
    # they draw anything, as the invoice route does for a transaction nobody recorded.
    # AND A REPOSITORY OF THE SEED'S GITHUB (build plan part 2, the console's security report): its report and its
    # "check again" are walked with the switch off, so they answer 404 before they draw, as the questions' routes do.
    fills = {"installation_id": str(IID), "review_id": "pv-1", "transaction_id": "txn_walk", "guid": "pv-whd-failed",
             "conversation_id": "999999", "question_id": "999999", "repository_id": str(proto_seed.repo_id("acme/web"))}

    def fill(match: "re.Match") -> str:
        name = match.group(1)
        if name == "seq":
            return str(db.execute("SELECT seq FROM findings WHERE review_id = 'pv-1' AND fingerprint = 'f-2'")
                       .fetchone()[0])
        if name == "sha":
            # A CHANGE OF THE SEED'S ACCOUNT in a repository its GitHub lists (repo diary P3, Task 6), so the change page is
            # walked as a page that draws and not as a bare 404, which carries no headers worth reading. Idempotent.
            diary_store.write_change(db, diary_store.Change(
                installation_id=IID, repository_id=proto_seed.repo_id("acme/web"), repo="acme/web", sha=_WALK_SHA,
                branch="main", kind="pr", state="final", source="backfill", pr_number=1, pending_pr=None,
                title="A change the walk opens", author_login="ada", author_name=None, author_is_bot=False,
                merged_by_login=None, occurred_at=dt.datetime.now(dt.timezone.utc), utc_offset=None, files_changed=1,
                additions=1, deletions=0, paths=("src/a.py",), change_kind="other", review_id=None))
            return _WALK_SHA
        return fills[name]
    return _PLACEHOLDER.sub(fill, path)


def _state(db, iid: int) -> tuple:
    """The installation's row whole, then how many rows of every table that carries an
    `installation_id` belong to it — what any write to that installation would move."""
    row = db.execute("SELECT to_jsonb(i) FROM installations i WHERE installation_id = %s", (iid,)).fetchone()
    tables = [name for (name,) in db.execute(
        "SELECT DISTINCT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND column_name = 'installation_id' ORDER BY table_name")]
    counts = []
    for name in tables:
        query = sql.SQL("SELECT count(*) FROM {} WHERE installation_id = %s").format(sql.Identifier(name))
        counts.append((name, db.execute(query, (iid,)).fetchone()[0]))
    return row, tuple(counts)


# ---- requirements 3 and 4: `/admin` keeps its own authority ---------------------------------

def test_every_admin_route_refuses_a_customer_session_and_draws_nothing(db):
    seed(db)
    app, c = _app(db)
    raw = _sign_in(db, c, MEMBER)
    gets, posts = _routes(app, "/admin")
    assert gets and posts  # floor, derived from app.routes
    for prefix in ("", "/vipuna"):
        for path in gets:
            headers = {"x-forwarded-prefix": prefix} if prefix else {}
            r = c.get(_concrete(db, path), headers=headers, follow_redirects=False)
            assert (r.status_code, r.headers.get("location"), r.text) == (302, f"{prefix}/console", ""), path
    before = _state(db, IID)
    for path in posts:
        r = c.post(_concrete(db, path), data={"token": _form_token(raw)}, follow_redirects=False)
        assert (r.status_code, r.headers.get("location")) == (302, "/console"), path
    assert _state(db, IID) == before
    c.cookies.clear()
    for path in gets:  # no cookie: the sign-in, never the page
        r = c.get(_concrete(db, path), follow_redirects=False)
        assert r.status_code == 302 and urllib.parse.urlsplit(r.headers["location"]).path == "/login", path
    _sign_in(db, c, OPERATOR)  # positive control: the operator is let in
    opened = {p: c.get(_concrete(db, p), follow_redirects=False).status_code for p in gets}
    # THE BOOK'S ADDRESS LEADS THE OPERATOR ON TO ÖZET (cleanup 8d of the own-key program: Kârlılık and Fiyat ayrıntısı left
    # with the charge), past the same door: let in, and sent on; every other route draws its page.
    assert opened.pop("/admin/book") == 303 and set(opened.values()) == {200}, opened


def test_every_admin_write_refuses_a_missing_or_foreign_token(db):
    seed(db)
    app, c = _app(db)
    raw = _sign_in(db, c, OPERATOR)
    _gets, posts = _routes(app, "/admin")
    assert posts
    before = _state(db, IID)
    for path in posts:
        for data in ({}, {"token": panel_mod.admin_form_token(PASSWORD)}):
            r = c.post(_concrete(db, path), data=data, follow_redirects=False)
            assert r.status_code == 403, (path, data)
    assert _state(db, IID) == before
    status = db.execute("SELECT status FROM installations WHERE installation_id = %s", (IID,)).fetchone()[0]
    other = "pending" if status != "pending" else "allowed"
    r = c.post(f"/admin/i/{IID}/status", data={"token": _form_token(raw), "status": other}, follow_redirects=False)
    assert r.status_code == 303 and _state(db, IID) != before  # positive control: its own token writes


def test_the_walk_covers_the_traffic_page(db):
    """S6, Task 2: Trafik's own address is among the GETs the walk above draws for the operator and refuses a customer
    session, so `_guard` on it is held by that walk and not by this line."""
    app, _c = _app(db)
    gets = _routes(app, "/admin")[0]
    assert len(gets) >= 2 and "/admin/growth" in gets                   # floor: the walk found the pages (control)
    assert "/admin/traffic" in gets


def test_a_customer_session_gets_the_console_redirect_on_the_traffic_page(db):
    """S6, Task 15: the walk above holds `_guard` on the route; this names the page it is held on, and the window it is
    asked for, so removing the guard from Trafik alone fails by name."""
    seed(db)
    _app_, c = _app(db)
    _sign_in(db, c, MEMBER)
    asked = ["/admin/traffic", "/admin/traffic?days=7"]
    refused = [c.get(path, follow_redirects=False) for path in asked]
    assert len(refused) == len(asked) >= 1, "floor: the walk got an answer for every address"
    for path, r in zip(asked, refused):
        assert (r.status_code, r.headers.get("location"), r.text) == (302, "/console", ""), path
    c.cookies.clear()
    _sign_in(db, c, OPERATOR)             # the positive control: the operator is let in, to the same addresses
    assert [c.get(path, follow_redirects=False).status_code for path in asked] == [200] * len(asked)


def test_the_walk_refuses_a_route_parameter_it_cannot_fill(db):
    with pytest.raises(KeyError):
        _concrete(db, "/admin/x/{nothing_fills_this}")


# ---- requirements 5 and 6: the hat is a landing preference, and only that ------------------

def _finish(c: TestClient, r):
    """GitHub's half of the sign-in: the state from the `/login` redirect, back to `/callback`."""
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["state"][0]
    return c.get(f"/callback?code=abc&state={state}", follow_redirects=False)


def test_a_customer_carrying_the_operator_s_hat_lands_on_its_own_console_and_cannot_open_the_panel(db):
    seed(db)
    clients = {}
    for operator_ids, landing in (((999,), "/console"), ((MEMBER,), "/admin")):  # second row: positive control
        _a, clients[landing] = _app(db, operator_ids=operator_ids, whoami=(MEMBER, "mina"))
        clients[landing].cookies.set(login_mod.HAT_COOKIE, "admin")
        done = _finish(clients[landing], clients[landing].get("/login", follow_redirects=False))
        assert done.headers["location"] == landing
    r = clients["/console"].get("/admin", follow_redirects=False)  # the customer, signed in by the callback
    assert (r.status_code, r.headers.get("location"), r.text) == (302, "/console", "")


def _session_row(db, raw: str):
    """The user_sessions row of one raw session id."""
    return db.execute("SELECT * FROM user_sessions WHERE token_id_hash = %s", (login_mod._hash(raw),)).fetchone()


def test_switching_hats_writes_only_the_hat_cookie_and_leaves_the_session_row_as_it_was(db):
    seed(db)
    app, c = _app(db)
    raw = _sign_in(db, c, OPERATOR)
    before = _session_row(db, raw)
    assert before is not None
    # NOTHING OF THE SESSION IS WRITTEN: only the hat, and the landing preference an account's page remembers for the
    # console's door (`login.ACCOUNT_COOKIE`, 2026-11-14 — a cookie no decision about access reads; which pages write it
    # is held in `test_the_console_frame_after_the_opening_page.py`).
    written = set()
    for path in ("/console", "/admin", f"/console/i/{IID}"):
        r = c.get(path, follow_redirects=False)
        names = {h.split("=", 1)[0].strip() for h in r.headers.get_list("set-cookie")}
        assert names <= {login_mod.HAT_COOKIE, login_mod.ACCOUNT_COOKIE}, (path, names)
        written |= names
    assert login_mod.HAT_COOKIE in written, "control: a hat is written by one of them"
    assert _session_row(db, raw) == before
    cols = {n for (n,) in db.execute("SELECT column_name FROM information_schema.columns "
                                     "WHERE table_schema = current_schema() AND table_name = 'user_sessions'")}
    assert cols == {"token_id_hash", "github_user_id", "login", "token", "created_at", "expires_at"}
    c.post("/logout", follow_redirects=False)  # positive control: a sign-out does move it
    assert _session_row(db, raw) is None


# ---- requirement 2, today's half: no customer page links to `/admin` -----------------------


# ---- the S1 halves: the account menu (requirements 5 and 6, and the password door) ---------

def _basic() -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"op:{PASSWORD}".encode()).decode()}


def test_the_password_door_renders_its_rows_and_no_others(db):
    """The password holder has no GitHub identity: no accounts, no permission switch, no personal preferences and
    no sign-out — the header, the six languages, Yardım, Yasal and diffox.ai, and nothing else."""
    seed(db)
    _a, c = _app(db)
    door = menu_of(c.get("/admin", headers=_basic()).text)
    assert "admin · with the password" in door
    assert re.findall(r'href="/lang/([a-z]{2})\?next=', door) == list(language.AVAILABLE)
    for absent in ('data-menu-group="accounts"', 'data-menu-group="permission"', 'data-menu-item="prefs"', "<form"):
        assert absent not in door, absent
    _sign_in(db, c, OPERATOR)  # positive control: the GitHub door's menu carries every one of them
    github = menu_of(c.get("/admin").text)
    assert all(p in github for p in ('data-menu-group="accounts"', 'data-menu-group="permission"',
                                     'data-menu-item="prefs"', f'href="{panel_mod.PREFERENCES}"', 'action="/logout"'))
