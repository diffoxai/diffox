"""The operator's panels are a key-only fleet's: Onayla carries no amount and Kredi ekle is gone (step 6 of the own-key
program, PR 4; cleanup 8b).

Every account's work runs on its own Anthropic key or not at all (PR 2's gate, `records.held_back`), so the panel moves no
money: a crafted Onayla POST's amount credits nothing, and Kredi ekle's address answers 404 and writes nothing. Drawn through
the real routes of the operator's door, in Turkish, on two accounts planted through the product's writers.
"""
from __future__ import annotations

import dataclasses

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import records  # noqa: E402
from tests.service import operator_door
from tests.service.shell_rows import said  # noqa: E402
from tests.service.screens import EXAMPLE, _admin  # noqa: E402
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

FORM = operator_door.FORM
#: The example world's operator door, speaking Turkish as the panels' own world does.
TURKISH = dataclasses.replace(EXAMPLE, lang="tr")

#: This file's own installations: a block no other test file names (9_448_xxx).
FUNDED_NO_KEY, WAITING_NO_KEY = 9_448_102, 9_448_104
LOGINS = {FUNDED_NO_KEY: "pr4-funded", WAITING_NO_KEY: "pr4-waiting"}


def _install(db, iid: int, *, status: str) -> None:
    records.remember_installation(db, iid, account_login=LOGINS[iid], account_id=iid)
    db.execute("UPDATE installations SET status = %s WHERE installation_id = %s", (status, iid))


def _plant(db) -> None:
    """A funded account with no key, and one waiting for approval with no key, each through the product's writers."""
    _install(db, FUNDED_NO_KEY, status="allowed")
    _install(db, WAITING_NO_KEY, status="pending")
    ledger_before.credit(db, FUNDED_NO_KEY, "25.00")


def _money_rows(db, iid: int) -> list[tuple]:
    """The ledger rows of THIS test's planted account, scoped to it."""
    return [(float(a), k, r) for a, k, r in db.execute(
        "SELECT amount_usd, kind, reference FROM balance_events WHERE installation_id = %s ORDER BY seq", (iid,)).fetchall()]


def _approve_rows(db, iid: int) -> list[dict]:
    return [a for (a,) in db.execute("SELECT after FROM actions WHERE installation_id = %s AND action = 'approve' "
                                     "ORDER BY seq", (iid,)).fetchall()]


@pytest.mark.parametrize("amount", ["50", "abc", ""], ids=["an amount", "not an amount", "blank"])
def test_a_crafted_onayla_credits_nothing(db, amount):
    _plant(db)
    admin = _admin(db, TURKISH)
    r = admin.post(f"/admin/i/{WAITING_NO_KEY}/approve",
                   data={"token": FORM, "amount": amount, "back": "installations"}, follow_redirects=False)
    assert r.status_code == 303 and "done=approved" in r.headers["location"], (r.status_code, r.headers)
    status = db.execute("SELECT status FROM installations WHERE installation_id = %s", (WAITING_NO_KEY,)).fetchone()[0]
    assert status == "allowed"
    assert _money_rows(db, WAITING_NO_KEY) == [], "nothing on the ledger: no credit, and no meter (cleanup 8b)"
    assert _approve_rows(db, WAITING_NO_KEY) == [{"status": "allowed", "own_key_only": True}]
    # THE TOAST IS THE RECORD'S: approved, and no credit named — never "had their credit before".
    landed = admin.get(r.headers["location"], follow_redirects=False).text
    assert "pr4-waiting onaylandı" in said(landed) and "kredi" not in said(landed.split('class="toast"', 1)[1][:400])
    # THE AUDIT SAYS THE SAME, and no money moved.
    feed = admin.get("/admin/actions", follow_redirects=False).text
    assert "Müşteri onaylandı." in said(feed) and "karşılama kredisi daha önce verilmişti" not in said(feed)


def test_kredi_ekle_s_address_is_gone_and_writes_nothing(db):
    """The route left with the signup credit (cleanup 8b of the own-key program): its address is one the panel does not
    serve, with the page's token or without it, and nothing is written. THE CONTROL is a write the panel does serve, on
    the same door: the token's refusal is still the 403 it always was."""
    _plant(db)
    door = _admin(db, TURKISH)
    for token in (FORM, "x"):
        r = door.post(f"/admin/i/{FUNDED_NO_KEY}/credit", data={"token": token, "amount": "10,00", "back": "balance"},
                      follow_redirects=False)
        assert r.status_code == 404, (token, r.status_code)
    assert _money_rows(db, FUNDED_NO_KEY) == [(25.0, "credit", None)], "floor: the plant's one row, no more"
    credits = db.execute("SELECT count(*) FROM actions WHERE installation_id = %s AND action = 'credit'",
                         (FUNDED_NO_KEY,)).fetchone()[0]
    assert credits == 0
    assert door.post(f"/admin/i/{FUNDED_NO_KEY}/settings", data={"token": "x", "lang": "en"},
                     follow_redirects=False).status_code == 403
