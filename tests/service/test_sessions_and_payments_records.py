"""The two tables the customer panel wrote: sessions, and what still reads the payments.

Sessions carry the customer's GitHub token on the SERVER (identity spec §4); no function
here commits: the caller owns the transaction, which is `records.py`'s rule throughout.
Payments carried Paddle's transaction id as the primary key so a replayed webhook credited
once (customer-panel spec §2). NOTHING WRITES ONE SINCE CLEANUP 8c OF THE OWN-KEY PROGRAM,
which took Paddle's writers away with the webhook: their rows stay, and what reads them —
the operator's fee (`paddle_fees`) — is held here on rows written as the webhook left them
(`tests/service/paid_before.py`). (The price book's share, `payment_share`, read them too, until
nothing was charged: cleanup 8d.)
"""
from __future__ import annotations

import datetime as dt

import decimal

import pytest

from diffox.service import records
from tests.service import paid_before

pytestmark = pytest.mark.usefixtures("_database_gate")

_NOW = dt.datetime(2026, 9, 2, 12, 0, tzinfo=dt.timezone.utc)


def _install(db, installation_id=42, login="acme", status="pending"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, %s)", (installation_id, login, status))


def test_a_session_round_trips_and_carries_the_token_only_in_the_row(db):
    records.open_session(db, token_id_hash="h" * 64, github_user_id=7, login="mert",
                         token="ghu_secret", expires_at=_NOW + dt.timedelta(hours=8))
    got = records.session_by_token_id(db, "h" * 64, now=_NOW)
    assert got == (7, "mert", "ghu_secret", _NOW + dt.timedelta(hours=8))


def test_an_EXPIRED_session_reads_as_absent_and_is_deleted(db):
    records.open_session(db, token_id_hash="h" * 64, github_user_id=7, login="mert",
                         token="ghu_secret", expires_at=_NOW - dt.timedelta(seconds=1))
    assert records.session_by_token_id(db, "h" * 64, now=_NOW) is None
    assert db.execute("SELECT count(*) FROM user_sessions").fetchone()[0] == 0


def test_an_unknown_session_is_None_not_an_error(db):
    assert records.session_by_token_id(db, "nope", now=_NOW) is None


def test_close_session_deletes_the_row(db):
    records.open_session(db, token_id_hash="h" * 64, github_user_id=7, login="mert",
                         token="t", expires_at=_NOW + dt.timedelta(hours=8))
    records.close_session(db, "h" * 64)
    assert records.session_by_token_id(db, "h" * 64, now=_NOW) is None


def test_sweep_deletes_only_what_expired(db):
    records.open_session(db, token_id_hash="a" * 64, github_user_id=1, login="a",
                         token="t", expires_at=_NOW - dt.timedelta(minutes=1))
    records.open_session(db, token_id_hash="b" * 64, github_user_id=2, login="b",
                         token="t", expires_at=_NOW + dt.timedelta(minutes=1))
    assert records.sweep_sessions(db, now=_NOW) == 1
    assert records.session_by_token_id(db, "b" * 64, now=_NOW) is not None


# --- paddle_fees: what Paddle itself reported, never estimated ---------------------

def test_paddle_fees_sums_the_REPORTED_fee_over_credited_payments(db):
    _install(db, 42, status="allowed")
    paid_before.checkout(db, transaction_id="txn_fee_1", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="25.00",
                           currency="USD", status="credited",
                           raw={"totals": {"subtotal": "2500", "fee": "175"}})
    paid_before.checkout(db, transaction_id="txn_fee_2", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="10.00",
                           currency="USD", status="credited",
                           raw={"totals": {"subtotal": "1000", "fee": "80"}})

    assert records.paddle_fees(db, 42, days=30) == decimal.Decimal("2.55")


def test_paddle_fees_is_NONE_when_no_payment_carries_a_fee(db):
    """A missing measurement is `None`, never `0` — CLAUDE.md. A credited payment whose
    `raw` names no fee (every payment the webhook credited before the raw-merge fix kept
    none) must not read as "Paddle charged nothing"."""
    _install(db, 42, status="allowed")
    paid_before.checkout(db, transaction_id="txn_nofee", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="25.00",
                           currency="USD", status="credited", raw={})

    assert records.paddle_fees(db, 42, days=30) is None


def test_paddle_fees_is_NONE_when_there_is_no_CREDITED_payment_at_all(db):
    _install(db, 42, status="allowed")
    paid_before.checkout(db, transaction_id="txn_refused", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="0",
                           currency="USD", status="refused",
                           raw={"totals": {"fee": "175"}})

    assert records.paddle_fees(db, 42, days=30) is None, (
        "a refused payment's fee must not count even when the raw carries one")


def test_paddle_fees_ignores_a_credited_payment_OUTSIDE_the_window(db):
    _install(db, 42, status="allowed")
    paid_before.checkout(db, transaction_id="txn_old", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="25.00",
                           currency="USD", status="credited",
                           raw={"totals": {"fee": "175"}})
    db.execute("UPDATE payments SET created_at = now() - interval '40 days' "
              "WHERE transaction_id = 'txn_old'")

    assert records.paddle_fees(db, 42, days=30) is None


def test_paddle_fees_scopes_to_the_INSTALLATION(db):
    _install(db, 42, status="allowed")
    _install(db, 43, login="other", status="allowed")
    paid_before.checkout(db, transaction_id="txn_mine", installation_id=42,
                           github_user_id=7, login="mert", amount_usd="25.00",
                           currency="USD", status="credited",
                           raw={"totals": {"fee": "175"}})
    paid_before.checkout(db, transaction_id="txn_theirs", installation_id=43,
                           github_user_id=8, login="other", amount_usd="25.00",
                           currency="USD", status="credited",
                           raw={"totals": {"fee": "999"}})

    assert records.paddle_fees(db, 42, days=30) == decimal.Decimal("1.75")
