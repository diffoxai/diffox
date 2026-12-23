"""`/admin/growth` and the mark on the installation's page (spec 2026-09-21).

IDS ARE THIS FILE'S OWN (4831xx installations, 884xx accounts, logins `grow-*`): other files
commit installations into the same scratch database and the page lists every account on it, so
each assertion is about a row this file wrote being there or not — never about a total.
"""
from __future__ import annotations

import datetime as dt
import re
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import language, panel
from diffox.service.settings import Settings
from tests.service import operator_door

pytestmark = pytest.mark.usefixtures("_database_gate")

OPERATOR = 88401
UTC = dt.timezone.utc
_NOW = dt.datetime(2026, 9, 21, 14, 0, tzinfo=UTC)
H, D = dt.timedelta(hours=1), dt.timedelta(days=1)


def _open(conn):
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _client(db) -> "tuple[TestClient, dict]":
    operator_door.opened(db, who=OPERATOR)
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                    **{**operator_door.SETTINGS, "operator_ids": (OPERATOR,)}),
                      connect=_open(db), now=lambda: _NOW)
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    return c, operator_door.auth()


def _install(db, iid, login, account_id, *, at, status="allowed"):
    db.execute("INSERT INTO installations (installation_id, account_login, account_id, status, "
               "                           installed_at) VALUES (%s, %s, %s, %s, %s)",
               (iid, login, account_id, status, at))



def test_the_page_is_the_operators_alone(db):
    c, _auth = _client(db)
    refused = c.get("/admin/growth", follow_redirects=False)
    assert (refused.status_code, refused.text) == (302, "") and refused.headers["location"].startswith("/login?")
    assert c.get("/admin/growth", headers=_auth).status_code == 200, "POSITIVE CONTROL: the operator is let in"


def test_the_rail_rows_close_the_business_views_in_every_language():
    # THE SIDEBAR'S BUSINESS VIEWS (D27): Profitability, Model costs, Growth and Traffic, then Feedback — one run, with
    # no group heading between them since the design of 2026-11-14. Traffic is its own page since S6
    # (`/admin/traffic`), and the row lit there, so Growth is lit on its own views alone.
    items = panel._nav("", "growth")
    labels = [item["label"] for item in items]
    assert labels.index(language.t("nav.growth")) == labels.index(language.tx("Model costs")) + 1
    assert labels.index(language.t("view.traffic")) == labels.index(language.t("nav.growth")) + 1
    assert labels[labels.index(language.t("view.traffic")) + 1] == language.tx("Feedback")
    assert not [item["label"] for item in items if "group" in item], "no row carries a group heading"
    assert [item["on"] for item in items if item["label"] in (language.t("nav.growth"), language.t("view.traffic"))] \
        == [True, False]
    assert [item["on"] for item in panel._nav("", "traffic")
            if item["label"] in (language.t("nav.growth"), language.t("view.traffic"))] == [False, True]
    assert all("nav.growth" in table and "view.traffic" in table for table in language.TABLES.values())
    hrefs = {item["label"]: item["href"] for item in items}
    assert hrefs[language.t("view.traffic")] == "/admin/traffic?days=30"
    assert hrefs[language.t("nav.growth")] == "/admin/growth"


# THE LIST, THE TILES, THE CHIPS AND THE EMPTY SCOPE moved with their page (premium panels S5,
# Task 12). Büyüme's own are `test_the_growth_page.py`'s.


# ---- the mark, from the installation's own page ----------------------------------------------

FORM = operator_door.FORM


def _post(db, iid, **data):
    c, auth = _client(db)
    return c.post(f"/admin/i/{iid}/internal", headers=auth, data=data, follow_redirects=False)


def _marked(db, *ids) -> list:
    return [db.execute("SELECT internal_at IS NOT NULL FROM installations WHERE installation_id = %s",
                       (i,)).fetchone()[0] for i in ids]


def _actions(db, iid) -> list:
    return [tuple(row) for row in db.execute(
        "SELECT action, before, after FROM actions WHERE installation_id = %s ORDER BY seq",
        (iid,)).fetchall()]


def test_marking_from_the_page_marks_the_account_and_files_it_once(db):
    _install(db, 483111, "grow-org", 88411, at=_NOW - 40 * D)
    db.execute("UPDATE installations SET uninstalled_at = %s WHERE installation_id = 483111", (_NOW - 30 * D,))
    _install(db, 483112, "grow-org", 88411, at=_NOW - 29 * D)
    r = _post(db, 483112, token=FORM, internal="1")
    assert (r.status_code, r.headers["location"]) == (303, "/admin/i/483112")
    assert _marked(db, 483111, 483112) == [True, True], "the account, not the one installation"
    assert _actions(db, 483112) == [("internal", {"internal": False}, {"internal": True})]
    assert _post(db, 483112, token=FORM, internal="1").status_code == 303
    assert len(_actions(db, 483112)) == 1, "a mark that moved nothing files nothing"
    assert _post(db, 483111, token=FORM, internal="0").status_code == 303
    assert _marked(db, 483111, 483112) == [False, False]
    assert _actions(db, 483111) == [("internal", {"internal": True}, {"internal": False})]


def test_the_mark_refuses_a_forged_form_a_bad_value_and_an_unknown_account(db):
    _install(db, 483121, "grow-x", 88421, at=_NOW - 10 * D)
    assert _post(db, 483121, internal="1").status_code == 403
    assert _post(db, 483121, token="forged", internal="1").status_code == 403
    assert _post(db, 483121, token=FORM, internal="maybe").status_code == 400
    assert _post(db, 483199, token=FORM, internal="1").status_code == 404
    assert (_marked(db, 483121), _actions(db, 483121)) == ([False], [])


def _installation_page(db, iid) -> str:
    """The account's Settings tab: how Growth counts it is the "Internal account" row of its "Account" section (premium
    panels S4, Task 18) — a switch in a form that saves itself, and for an account internal by rule a locked one."""
    c, auth = _client(db)
    r = c.get(f"/admin/i/{iid}?tab=settings", headers=auth)
    assert r.status_code == 200, r.text[:300]
    return r.text


def test_the_installation_page_says_how_growth_counts_it(db):
    _install(db, 483131, "grow-cust", 88431, at=_NOW - 10 * D)
    _install(db, 483132, "grow-marked", 88432, at=_NOW - 10 * D)
    db.execute("UPDATE installations SET internal_at = now() WHERE installation_id = 483132")
    _install(db, 483133, "grow-op", OPERATOR, at=_NOW - 10 * D)
    customer, marked, own = (_installation_page(db, i) for i in (483131, 483132, 483133))

    def switch(page: str) -> str:
        """The row's switch (the checkbox, whose `checked` is the state) and nothing else of the page."""
        return re.search(r'<input type="checkbox" role="switch" class="switch" name="internal"[^>]*>', page).group(0)

    # A CUSTOMER'S SWITCH IS OFF, A MARKED ACCOUNT'S ON, and both post to the mark's route.
    assert 'action="/admin/i/483131/internal"' in customer and " checked" not in switch(customer)
    assert 'action="/admin/i/483132/internal"' in marked and " checked" in switch(marked)
    # AN ACCOUNT INTERNAL BY RULE has its switch on and locked, with the rule said, and no form over what a mark cannot undo.
    assert " checked" in switch(own) and " disabled" in switch(own)
    assert "This account counts as internal by rule." in own
    assert 'action="/admin/i/483133/internal"' not in own, "no button over a rule a mark cannot undo"
