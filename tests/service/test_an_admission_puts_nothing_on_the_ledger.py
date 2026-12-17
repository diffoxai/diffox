"""An admission puts nothing on the ledger, and an account nothing meters is reviewed exactly as one metered at zero.

Cleanup 8b of the own-key program. An admission — Onayla, a plain Allow, the automatic gate — used to start the meter:
a row of zero (`start_meter`) that turned "nobody is counting" into "counted, and spent", so an approved account could
not review for free while a balance gated reviews. No work waits on a balance since every account's work runs on its
own Anthropic key (cleanup 8a), so the row had nothing left to do, and it is gone with the signup credit. Two claims
hold the removal:

* A FRESHLY APPROVED ACCOUNT THAT STORES A KEY is reviewed and settles at no charge, and its ledger stays empty: no row
  from the admission and none from the review (`records.approve`, `records.settle_price`).
* AN ACCOUNT METERED AT ZERO — every admission before this cleanup left one — AND AN ACCOUNT NOTHING METERS read the
  same wherever the difference could still be read: the review's charge and its ledger line, and the console's account
  menu and Hesaplarım. (The operator's rows carried the balance's state too, `metrics.balance_state`, which told the two
  apart and was drawn nowhere, until it left with the charge: cleanup 8d.)
"""
from __future__ import annotations

from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("anthropic")

from diffox.service import records  # noqa: E402

from tests.service import test_handler as _h  # noqa: E402
from tests.service import ledger_before  # noqa: E402

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _h.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")

#: The installation `seeded` files its review under.
ACME = 7


def _ledger_rows(conn, installation_id: int) -> int:
    return conn.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (installation_id,)).fetchone()[0]


def _reviewed(conn) -> tuple:
    """`(charged_usd, dollars, key_owner, waived)` of ACME's review: `waived` is the word the settlement wrote until
    cleanup 8d, read so a settlement that still wrote one is seen."""
    return conn.execute("SELECT charged_usd, dollars, key_owner, funnel->>'waived' FROM reviews "
                        "WHERE installation_id = %s AND head_sha = 'abc123'", (ACME,)).fetchone()


def _metered_at_zero(conn, installation_id: int) -> None:
    """The row every admission wrote before cleanup 8b (`start_meter`'s): a credit of zero, marked `approved`."""
    conn.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, reference) "
                 "VALUES (%s, 0, 'credit', 'approved')", (installation_id,))


def test_a_freshly_approved_account_with_a_key_is_reviewed_free_and_its_ledger_stays_empty(seeded, tmp_path, monkeypatch):
    seeded.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'pending') "
                   "ON CONFLICT (installation_id) DO UPDATE SET status = 'pending', uninstalled_at = NULL", (ACME,))
    seeded.execute("DELETE FROM balance_events WHERE installation_id = %s", (ACME,))

    assert records.approve(seeded, ACME) == 1, "control: the account waited and was admitted"
    assert ledger_before.balance(seeded, ACME) is None and _ledger_rows(seeded, ACME) == 0, "the admission started a meter"

    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE)   # on the key `_review` stores for it

    charged, dollars, owner, waived = _reviewed(seeded)
    assert dollars is not None and float(dollars) > 0, "control: the review ran, and what it cost is recorded"
    assert (charged, owner, waived) == (Decimal("0.00"), records.KEY_OWNER_CUSTOMER, None)
    assert _ledger_rows(seeded, ACME) == 0, "the review wrote a ledger line"


@pytest.mark.parametrize("metered", [True, False], ids=["metered at zero", "not metered"])
def test_a_review_on_an_own_key_settles_the_same_on_a_meter_at_zero_and_on_none(seeded, tmp_path, monkeypatch, metered):
    """`settle_price`: a review settles at no charge and writes no ledger line, whether its account was admitted before
    cleanup 8b (a meter at zero) or after it (no meter). It wrote a line on a metered account while diffox charged, so a
    review that wrote one anyway would show on the first and not the second — which is why both are here."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed') "
                   "ON CONFLICT (installation_id) DO UPDATE SET status = 'allowed', uninstalled_at = NULL", (ACME,))
    seeded.execute("DELETE FROM balance_events WHERE installation_id = %s", (ACME,))
    if metered:
        _metered_at_zero(seeded, ACME)
    before = (ledger_before.balance(seeded, ACME), _ledger_rows(seeded, ACME))
    assert before == ((0.0, 1) if metered else (None, 0)), "fixture"

    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE)

    charged, dollars, owner, waived = _reviewed(seeded)
    assert dollars is not None and float(dollars) > 0, "control: the review ran"
    assert (charged, owner, waived) == (Decimal("0.00"), records.KEY_OWNER_CUSTOMER, None)
    assert (ledger_before.balance(seeded, ACME), _ledger_rows(seeded, ACME)) == before, "the review moved the ledger"
    assert records.held_back(seeded, ACME) is None, "and nothing holds the account's work"
