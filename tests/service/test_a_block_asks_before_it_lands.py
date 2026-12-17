"""Panel denetimi, 2026-09-18: stopping a paying account asks for its name first.

The installation page put `Credit` and `Block` in its title band, eight pixels apart, with
the credit amount pre-filled at `10.00`. One writes money onto a balance; the other stops
every review for a customer who is paying. Both landed on a single click, and
`grep -c confirm src/diffox/service/panel.py` answered **0** while console.py — the surface
where nothing dangerous lives — answered 2.

WHY THE SERVER AND NOT THE BROWSER. These pages carry exactly one `<script>`, the theme
bootstrap in `ui.py`; an `onsubmit="return confirm(...)"` would be the only behaviour in the
panel that stops working with JavaScript off, and it guards nothing against a form posted
twice by a reload. The confirmation is a field the route reads, so the check is where the
write is.

WHY THE ACCOUNT'S OWN NAME. A second button is still one click away from the first. Typing
`acme` cannot be done by a misdirected cursor, and it is the fact the operator must already
have right — the account they believe they are stopping.

`allowed` and `pending` are NOT gated: they are recoveries, and the one this exists to slow
down is the one that takes a customer off the product.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel
from diffox.service.settings import Settings

pytestmark = pytest.mark.usefixtures("_database_gate")
TOKEN = "s3cret-admin-token-block"
FORM = panel.admin_form_token(TOKEN)
IID = 9310
LOGIN = "acme"


def _client(conn):
    @contextmanager
    def _open():
        yield conn
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w",
                                    app_id="1", admin_token=TOKEN), connect=_open)
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _auth():
    return {"Authorization": "Basic " + base64.b64encode(f"admin:{TOKEN}".encode()).decode()}


def _install(db, status="allowed", *, gone=False):
    db.execute("INSERT INTO installations (installation_id, account_login, status, uninstalled_at) "
               "VALUES (%s, %s, %s, CASE WHEN %s THEN now() ELSE NULL END)",
               (IID, LOGIN, status, gone))


def _status(db) -> str:
    with db.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = %s", (IID,))
        return cur.fetchone()[0]


def _block(db, **extra):
    data = {"token": FORM, "status": "blocked"}
    data.update(extra)
    return _client(db).post(f"/admin/i/{IID}/status", data=data, headers=_auth(),
                            follow_redirects=False)


def test_a_block_with_no_name_typed_is_refused_and_changes_nothing(db):
    _install(db)
    r = _block(db)
    assert r.status_code == 400, "a bare block still landed"
    assert _status(db) == "allowed", "refused with a 400 and blocked the account anyway"


def test_a_block_naming_the_wrong_account_is_refused_and_changes_nothing(db):
    """The misclick this exists for is on the RIGHT page for the WRONG account — an
    operator with two installation tabs open. A field that accepted any non-empty string
    would pass the test above and still not catch that."""
    _install(db)
    r = _block(db, confirm="beta")
    assert r.status_code == 400
    assert _status(db) == "allowed"


def test_a_block_naming_the_account_lands(db):
    _install(db)
    r = _block(db, confirm=LOGIN)
    assert r.status_code == 303, r.text[:400]
    assert _status(db) == "blocked"


def test_the_name_is_read_without_its_stray_whitespace(db):
    """A pasted account name brings a trailing space and the operator cannot see it."""
    _install(db)
    assert _block(db, confirm=f"  {LOGIN} ").status_code == 303
    assert _status(db) == "blocked"


def test_a_departed_account_can_still_be_blocked_from_its_own_page(db):
    """🔴 THE REGRESSION. The stop first read
    `if gone or status == "blocked"`, on the reasoning that an account which uninstalled
    has nothing left to take away. The ledger says the opposite in so many words —
    `blocked` is inherited by a reinstall, so blocking a departed account is how it STAYS
    out — and the account's own page is where it is done: Müşteriler's departed row (Ayrılan) carries no hand at all
    since premium panels S4, Task 10, and opens this page. Withholding the block left the page unable to do it, and the
    only way left was a POST written by hand.

    Both halves, because the page and the route are two places to get this wrong: the
    form is drawn, and the block it posts actually lands.

    ON THE SETTINGS TAB since the page took the study's order (panels-2026-10-08): the stop is the
    "Access and account scope" card there and no longer the last card of every tab, so the THIRD half
    is that the tab carries the anchor the stop is reached by.
    """
    _install(db, gone=True)
    page = _client(db).get(f"/admin/i/{IID}?tab=settings", headers=_auth()).text
    assert 'name="confirm"' in page, "a departed account's page offers no way to block it"
    assert ">Block the account</button>" in page, "the departed wording, not 'Stop reviews'"
    assert 'id="account"' in page, "the anchor the Block… links name"
    gone = _client(db).get("/admin/installations?status=gone", headers=_auth()).text
    row = gone.split(f'<tr data-href="/admin/i/{IID}"', 1)[1].split("</tr>", 1)[0]
    assert "<form" not in row, "the list's departed row opens its page; it blocks nothing itself"

    assert _block(db, confirm=LOGIN).status_code == 303
    assert _status(db) == "blocked"


def test_allowing_an_account_is_not_gated(db):
    """The gate is on the transition that takes a customer OFF the product, not on the
    one that puts them back. A confirmation on every status write would be a habit the
    operator learns to type through."""
    _install(db, status="blocked")
    r = _client(db).post(f"/admin/i/{IID}/status", data={"token": FORM, "status": "allowed"},
                         headers=_auth(), follow_redirects=False)
    assert r.status_code == 303, r.text[:400]
    assert _status(db) == "allowed"
