"""The readers behind İşlem geçmişi (`/admin/actions`; plan 2, task 14, gap table operator §7) and what the approve route writes into it.

The page itself — the sentences, the chips, the day groups, the window — is `test_the_audit_page.py`'s (premium panels S5, Task 15); what
stays here are the SQL readers (`records.action_tallies`'s counts and money, which are SQL-only precisely because `records.actions_for`
stops at its `limit` and would silently undercount a window busier than that) and the concurrency of the writer the money comes from,
each asserted against rows THIS FILE writes, beside a row that must not be counted.
"""
from __future__ import annotations

import decimal
import threading
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel, records
from diffox.service.settings import Settings
from tests.service import operator_door
from tests.service import paid_before

pytestmark = pytest.mark.usefixtures("_database_gate")

_FORM = operator_door.FORM

#: Installations no other test file uses — grepped across `tests/` 2026-09-15 (zero hits for
#: `471[0-9][0-9]`). One block, one id per scenario below.
A, B, C = 47101, 47102, 47103
#: How long the concurrent test's second connection may wait on a statement before it is cancelled (Mechanics): longer
#: than the second it is held blocked on purpose, so the wait is the test's and a hang is a failure.
_RACE_CEILING_MS = 5000


def _install(db, iid, login="acme", status="allowed"):
    """An installation row. `status="pending"` for the tests that approve it through the real route: the writer admits
    only what waits (`records.approve`, premium panels S4, defect 1), as `remember_installation` leaves a new row."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, %s)", (iid, login, status))


def _review(db, rid, iid, *, repo="acme/api", pr=1):
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
        "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, true)",
        (rid, iid, repo, pr, f"sha-{rid}"))


def _act(db, iid, action, *, kind="operator", target=None, before=None, after=None,
         days_ago=0, login=None, github_id=None) -> int:
    """One row through the real writer, `records.record_action`. `days_ago` moves the row's
    `at` back afterwards — inside one test transaction `now()` is a single instant."""
    seq = records.record_action(db, actor_kind=kind, actor_login=login, actor_github_id=github_id,
                                installation_id=iid, action=action, target=target,
                                before=before, after=after)
    if days_ago:
        db.execute("UPDATE actions SET at = at - make_interval(days => %s) WHERE seq = %s",
                   (days_ago, seq))
    return seq


@contextmanager
def _open(conn):
    yield conn


def _client(db):
    operator_door.opened(db)
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                    **operator_door.SETTINGS), connect=(lambda: _open(db)))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    return c, operator_door.auth()


def _get(db):
    c, auth = _client(db)
    r = c.get("/admin/actions", headers=auth)
    assert r.status_code == 200, r.text
    return r.text


# ---- authentication: the same door as every other fleet page -------------------------------

def test_the_page_refuses_an_unauthenticated_or_wrongly_authenticated_request(db):
    _install(db, A)
    c, _auth = _client(db)
    for headers in ({}, {"Cookie": "diffox_session=nobodys"}):
        refused = c.get("/admin/actions", headers=headers, follow_redirects=False)
        assert (refused.status_code, refused.text) == (302, "") and "/login" in refused.headers["location"], headers
    # POSITIVE CONTROL: the right credentials on the same route DO get in.
    ok, auth = _client(db)
    assert ok.get("/admin/actions", headers=auth).status_code == 200


# ---- SQL counts, one resolved window --------------------------------------------------------

def test_action_tallies_is_a_sql_count_not_len_of_the_capped_feed(db):
    """`records.actions_for` stops at its `limit` (200 by default); `action_tallies` must
    not. Seeded past that limit, on one installation, all inside the window."""
    _install(db, A)
    for _ in range(205):
        _act(db, A, "credit", after={"amount_usd": "1.00"})

    tallies = records.action_tallies(db, since_days=30)
    assert tallies["actions"] == 205
    assert len(records.actions_for(db, since_days=30)) == 200, "the feed itself still caps at 200"

    # THE CHIP'S COUNT IS THIS READER'S, not the list's: the page draws one batch and its "Tümü"/All chip says 205.
    page = _get(db)
    assert records.action_counts(db, since_days=30)["total"] == 205
    assert '>All <span class="n">205</span>' in page and page.count('<div class="lrow">') == 25


def test_a_window_that_is_not_a_positive_number_of_days_is_refused_by_name(db):
    for bad in (0, -7, None, True, "30"):
        with pytest.raises(ValueError, match="positive number of days"):
            records.action_tallies(db, since_days=bad)


# ---- money moved: both keys, both directions, exact Decimals --------------------------------

def test_money_moved_sums_credit_and_signup_grant_as_exact_decimals(db):
    """0.10 (a `credit`) + 0.20 (an `approve`'s signup grant, `amount_usd` itself `0`) must be
    exactly 0.30 — a `Decimal` sum, never a float's."""
    _install(db, A)
    _act(db, A, "credit", after={"amount_usd": "0.10"})
    _act(db, A, "approve", after={"status": "allowed", "amount_usd": "0", "signup_grant_usd": "0.20"})

    tallies = records.action_tallies(db, since_days=30)
    assert tallies["money_moved"] == decimal.Decimal("0.30")
    assert isinstance(tallies["money_moved"], decimal.Decimal)
    assert records.action_counts(db, since_days=30)["money_moved"] == decimal.Decimal("0.30"), "the page's reader sums the same"


def test_a_funded_approval_counts_its_own_amount_once_never_doubled_with_a_grant(db):
    """A FUNDED approval (`amount_usd` > 0) grants no signup credit — `signup_grant_usd` is
    `None` on that row — and its own amount is a real balance change money moved must see
    (task 14 fix round 1, I1: the reviewer's own caution that the two keys are mutually
    exclusive WITHIN one `approve` row, so adding `amount_usd` to the same sum cannot double
    it there). Proved against a SEPARATE row that really does carry a grant, plus a `credit`,
    so all three sources are summed and none is lost or doubled."""
    _install(db, A)
    _install(db, B)
    _act(db, A, "approve", after={"status": "allowed", "amount_usd": "50.00", "signup_grant_usd": None})
    _act(db, B, "approve", after={"status": "allowed", "amount_usd": "0", "signup_grant_usd": "3.00"})
    _act(db, A, "credit", after={"amount_usd": "1.00"})

    tallies = records.action_tallies(db, since_days=30)
    assert tallies["money_moved"] == decimal.Decimal("54.00")


def test_a_checkout_that_was_only_started_is_not_money_that_moved(db):
    """The console writes a `top_up` action when a checkout is STARTED — its own comment says so: "a checkout
    started, not money landed". The figure summed its amount anyway, under a note that reads "every balance
    change these actions recorded": an abandoned checkout of $100 was $100 of money moved. A checkout counts
    when its payment was credited, and only then; the join is the transaction id the action carries as `target`.

    Three checkouts of three different amounts, so no two of them can stand in for each other in the sum."""
    _install(db, A)
    _act(db, A, "credit", after={"amount_usd": "1.00"})
    for txn, amount, status in (("txn_started", "100.00", "created"), ("txn_refused", "40.00", "refused"),
                                ("txn_landed", "25.00", "credited")):
        paid_before.checkout(db, transaction_id=txn, installation_id=A, github_user_id=7, login="mert",
                               amount_usd=amount, currency="USD", status=status, raw={})
        _act(db, A, "top_up", kind="customer", target=txn, login="mert", github_id=7,
             after={"amount_usd": amount, "payment": "created"})
    # A CHECKOUT WHOSE PAYMENT ROW IS MISSING is not one that landed either.
    _act(db, A, "top_up", kind="customer", target="txn_nowhere", login="mert", github_id=7,
         after={"amount_usd": "7.00", "payment": "created"})

    tallies = records.action_tallies(db, since_days=30)
    assert tallies["money_moved"] == decimal.Decimal("26.00"), tallies["money_moved"]
    assert tallies["actions"] == 5, "positive control: all five rows are in the window and counted as actions"


# ---- I2 (fix round 1): a repeated approval must not double-count its earlier grant ----------
#
# Through the REAL route, not `_act`: the bug is in what `panel._approve` writes, so the
# fixture has to exercise the same code path the reviewer measured it against.

def test_two_sequential_approvals_record_one_row_and_move_no_money(db):
    """A second `/admin/i/{id}/approve` on an already-allowed installation writes no row (premium panels S4, defect 1): the
    installation no longer waits, so `records.approve` admits nothing and the route says so. And the one that admitted
    moved no money: an admission comes with no credit since step 6 of the own-key program, and puts nothing on the ledger
    since cleanup 8b (the grant the two rows once both claimed, task 14 review, I2, left with the credit)."""
    _install(db, A, status="pending")
    c, auth = _client(db)
    for _ in range(2):
        r = c.post(f"/admin/i/{A}/approve", data={"token": _FORM}, headers=auth, follow_redirects=False)
        assert r.status_code in (302, 303)
    assert "done=approve-stale" in r.headers["location"], "the second call found nothing waiting"

    assert db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (A,)).fetchone()[0] == 0
    rows = db.execute(
        "SELECT after FROM actions WHERE installation_id = %s AND action = 'approve' "
        "ORDER BY seq", (A,)).fetchall()
    assert len(rows) == 1, "the second call admitted nothing, so it recorded nothing"
    assert rows[0][0]["status"] == "allowed" and "signup_grant_usd" not in rows[0][0], rows[0][0]
    assert records.action_tallies(db, since_days=30)["money_moved"] == 0


# ---- I2 continued (fix round 2): CONCURRENT approvals, two real connections, no timing luck -

def test_two_concurrent_approvals_admit_once(another_connection):
    """Two real connections, against `records.approve` directly, since the race is not reachable through one connection at
    all: the second call blocks on the first's row lock, and once the first commits it re-reads the row under its `WHERE`
    — `allowed`, no longer `pending` — and admits nothing (premium panels S4, defect 1). The race was first found on the
    signup credit, which a concurrent second call claimed as its own (task 14 fix round 2, I2); no admission gives one
    since step 6 of the own-key program, and none puts anything on the ledger since cleanup 8b.
    """
    a = another_connection()
    b = another_connection()
    a.execute("INSERT INTO installations (installation_id, account_login, status) "
              "VALUES (990, 'race', 'pending')")
    a.commit()
    t = None
    try:
        # A WAIT IS A FAILURE, NEVER A HANG: `b`'s statements are cancelled past the ceiling.
        b.execute(f"SET statement_timeout = {_RACE_CEILING_MS}")
        assert records.approve(a, 990) == 1, "positive control: the first call DID admit"
        # `a` HAS NOT COMMITTED — its `UPDATE`'s row lock is still held.

        result: dict = {}

        def _second():
            result["value"] = records.approve(b, 990)

        t = threading.Thread(target=_second)
        t.start()
        t.join(timeout=1.0)
        assert t.is_alive(), "positive control: b is genuinely blocked on a's row lock"

        a.commit()  # releases the row lock; the admission becomes visible to b
        t.join(timeout=5.0)
        assert not t.is_alive(), "b never unblocked after a committed"

        changed_b = result["value"]
        b.commit()
        # THE RACE THE GUARD CLOSES (premium panels S4, defect 1; Review Focus 1): `b` re-read the row `a` left under its
        # `WHERE` — `allowed`, no longer `pending` — so the second of two concurrent approvals admits nothing at all.
        assert changed_b == 0, "the second, concurrent call admitted an installation that no longer waited"
        assert a.execute("SELECT count(*) FROM balance_events WHERE installation_id = 990").fetchone()[0] == 0, (
            "an admission put something on the ledger")
    finally:
        a.rollback()                                # a waiting second call is let through before its rows are taken
        if t is not None:
            t.join(timeout=5.0)
        b.rollback()
        for table in ("webhook_deliveries", "reviews", "balance_events", "actions", "installations"):
            a.execute(f"DELETE FROM {table} WHERE installation_id = 990")
        a.commit()


def test_an_amount_a_stale_form_carries_moves_no_money(db):
    _install(db, B, status="pending")
    c, auth = _client(db)
    r = c.post(f"/admin/i/{B}/approve", data={"token": _FORM, "amount": "15.00"}, headers=auth,
              follow_redirects=False)
    assert r.status_code in (302, 303)
    tallies = records.action_tallies(db, since_days=30)
    assert tallies["money_moved"] == 0 and tallies["actions"] == 1, "control: the admission itself is recorded"
    assert db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (B,)).fetchone()[0] == 0
    assert "$15.00" not in _get(db)


# ---- M5: the new rail row's own position and on-state, not only the book row's shift --------

def test_the_rail_carries_the_audit_page_last_and_marks_it_here():
    # THE SIDEBAR'S LAST ROW: the page that was "What changed" closes the sections, named "Audit" there while its
    # own heading keeps the page's title (`nav.actions`).
    # THE PAGE READS ONE FIXED WINDOW (premium panels S5, Task 15), so its row carries no `?days=`.
    items = panel._nav("", "actions", days=7)
    assert items[-1] == {"label": "Audit", "href": "/admin/actions", "on": True, "icon": "scroll-text"}
    assert [i for i in panel._nav("", "book", days=30) if i["label"] == "Audit"] == \
        [{"label": "Audit", "href": "/admin/actions", "on": False, "icon": "scroll-text"}]
