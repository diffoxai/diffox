"""`/admin/back`'s door and its rail row (premium panels S5, Task 13).

The page itself is Geri bildirim (`admin_feedback`). What stays here is what the page did not change: the operator's door,
which no customer page reaches, and the sidebar's row that leads to it — now without the `?days=` the page no longer
reads. The tests of the old page's text (the per-agent table, the retired verdicts, the health note) retired with the
code that drew it; the data they read stayed.

IDS ARE THIS FILE'S OWN (4791xx): other files COMMIT installations and reviews into the same scratch database.
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import language, panel
from diffox.service.settings import Settings
from tests.service import operator_door

pytestmark = pytest.mark.usefixtures("_database_gate")



def _install(db, iid, login="wcb"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, 'allowed')", (iid, login))


def _open(conn):
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _client(db) -> "tuple[TestClient, dict]":
    operator_door.opened(db)
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                    **operator_door.SETTINGS), connect=_open(db))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    return c, operator_door.auth()


def _get(db, query: str = "") -> str:
    c, auth = _client(db)
    r = c.get(f"/admin/back{query}", headers=auth)
    assert r.status_code == 200, r.text[:400]
    return r.text


# ---- the door: operator only, the same guard as every other fleet page ----------------------

def test_the_page_refuses_an_unauthenticated_or_wrongly_authenticated_request(db):
    _install(db, 479101)
    c, _auth = _client(db)
    for headers in ({}, {"Cookie": "diffox_session=nobodys"}):
        refused = c.get("/admin/back", headers=headers, follow_redirects=False)
        assert (refused.status_code, refused.text) == (302, "") and "/login" in refused.headers["location"], headers
    # POSITIVE CONTROL: the right credentials on the same route DO get in.
    ok, auth = _client(db)
    assert ok.get("/admin/back", headers=auth).status_code == 200


def test_the_page_does_not_exist_where_no_operator_is_named(db):
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1"),
                      connect=_open(db))
    assert TestClient(app, raise_server_exceptions=False).get("/admin/back").status_code == 404
    assert _client(db)[0].get("/admin/back", headers=_client(db)[1]).status_code == 200


# ---- the rail and the language tables ---------------------------------------------------------

def test_the_rail_carries_feedback_before_audit_and_marks_it_here():
    # NO GROUP HEADING ON THE ROW (the design of 2026-11-14 draws the sections as one run): it is the row's own keys
    # and nothing else, which the whole-dict comparison holds.
    items = panel._nav("", "back", days=30)
    assert items[-2:] == [{"label": "Feedback", "href": "/admin/back", "on": True, "icon": "thumbs-up"},
                          {"label": "Audit", "href": "/admin/actions", "on": False, "icon": "scroll-text"}]
    # THE PAGE READS NO WINDOW, so the row carries none: whatever window the page the reader comes from has.
    assert [i for i in panel._nav("", "fleet", days=7) if i["label"] == "Feedback"] == \
        [{"label": "Feedback", "href": "/admin/back", "on": False, "icon": "thumbs-up"}]


@pytest.mark.parametrize("code", sorted(language.TABLES))
def test_the_rail_label_is_translated_in_every_language(code, db):
    """The rail names the page as the approved study does (`tx("Feedback")`); the page's own heading is the
    `nav.back` key, so every table still carries that one too."""
    assert "nav.back" in language.TABLES[code], code
    with language.speaking(code):
        rail = _get(db).split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
        label = language.tx("Feedback")
    assert f'<span class="lbl">{label}</span>' in rail, (code, rail)
    assert code == "en" or label != "Feedback", "a translated rail does not say the English word"
