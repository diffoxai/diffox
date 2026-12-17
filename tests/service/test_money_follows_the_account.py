"""Spending limits survive installation lifecycle changes, and a reinstalled account's settlements wait for nothing.

The account's money followed it too — the meter, the transfer a reinstall wrote, the charge and the refund that found
the meter's holder (`records.meter_holder`) — until nothing was charged (cleanup 8d of the own-key program): those tests
left with it, and the rows production holds stay. What a settlement still owes a reinstalled account is held here: it
writes no ledger line, and it does not block a block or a second review of the same account.
"""

import pytest

from diffox import pricing
from diffox.service import records
from diffox.service.bill import Bill
from tests.service import ledger_before  # noqa: E402


def _account(db, iid=91001, account=92001, amount="3"):
    records.remember_installation(db, iid, account_login=f"account{account}", account_id=account)
    records.approve(db, iid)
    ledger_before.credit(db, iid, amount)
    return iid


def _reinstall(db, old, new, account=92001):
    records.forget_installation(db, old)
    assert records.remember_installation(
        db, new, account_login=f"account{account}", account_id=account) == "allowed"


def _review(db, iid):
    return records.remember_review(db, records._ReviewKey(
        installation_id=iid, repo="account/repo", pr=1, head_sha="abc"))


def _bill():
    bill = Bill()
    bill.add("engine", "1", 1)
    return bill


def test_reinstall_preserves_daily_and_weekly_spending_history(db):
    old = _account(db)
    records.record_engine_run(db, "earlier-run", old, "earlier-delivery")
    _reinstall(db, old, 91002)
    assert records.runs_in_window(db, 91002) == (1, 1)
    reservation = records.reserve_engine_run(
        db, review_id="later-run", installation_id=91002,
        caps=records.Caps(daily=1, weekly=1, daily_is_chosen=True), delivery_id="later-delivery")
    assert reservation.refused_by is not None
    other = _account(db, iid=91003, account=92002)
    assert records.runs_in_window(db, other) == (0, 0)


def test_blocking_never_waits_for_a_claim_that_needs_to_settle_its_bill(
        another_connection, monkeypatch):
    from diffox.service import queue
    from tests.service.test_blocking_stops_what_is_in_flight import _accepted

    seed, worker, blocker = (another_connection() for _ in range(3))
    iid, account, delivery = 95001, 96001, "money-block-claimed"
    try:
        _account(seed, iid=iid, account=account)
        rid = _review(seed, iid)
        _accepted(seed, delivery, installation=iid)
        seed.commit()
        assert queue.claim_next(worker, worker="money-block-worker", installation=iid) is not None
        monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 50)
        assert records.set_status(blocker, iid, "blocked") == "allowed"
        blocker.commit()
        assert records.settle_price(worker, rid, _bill(), book=pricing.NORMAL).tag == pricing.NORMAL.tag
        worker.rollback()
        assert seed.execute("SELECT status FROM installations WHERE installation_id=%s", (iid,)).fetchone()[0] == "blocked"
    finally:
        worker.rollback()
        blocker.rollback()
        seed.execute("DELETE FROM webhook_deliveries WHERE delivery_id=%s", (delivery,))
        seed.execute("DELETE FROM balance_events WHERE installation_id=%s", (iid,))
        seed.execute("DELETE FROM reviews WHERE installation_id=%s", (iid,))
        seed.execute("DELETE FROM installations WHERE installation_id=%s", (iid,))
        seed.commit()


def test_reinstall_ids_share_one_reservation_lock_without_blocking_other_accounts(
        another_connection, monkeypatch):
    from psycopg.errors import LockNotAvailable

    seed, first, second = (another_connection() for _ in range(3))
    old, new, other, account = 97001, 97002, 97003, 98001
    caps = records.Caps(daily=1, weekly=1, daily_is_chosen=True)
    try:
        _account(seed, iid=old, account=account)
        _reinstall(seed, old, new, account=account)
        _account(seed, iid=other, account=98002)
        seed.commit()
        monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 50)
        assert records.reserve_engine_run(first, review_id="cap-old", installation_id=old,
                                          caps=caps, delivery_id="cap-old-d").refused_by is None
        assert records.reserve_engine_run(second, review_id="cap-other", installation_id=other,
                                          caps=caps, delivery_id="cap-other-d").refused_by is None
        second.commit()
        with pytest.raises(LockNotAvailable):
            records.reserve_engine_run(second, review_id="cap-new", installation_id=new,
                                       caps=caps, delivery_id="cap-new-d")
        second.rollback()
        first.commit()
        assert records.reserve_engine_run(second, review_id="cap-new", installation_id=new,
                                          caps=caps, delivery_id="cap-new-d").refused_by is not None
    finally:
        first.rollback()
        second.rollback()
        ids = [old, new, other]
        seed.execute("DELETE FROM engine_runs WHERE installation_id = ANY(%s)", (ids,))
        seed.execute("DELETE FROM balance_events WHERE installation_id = ANY(%s)", (ids,))
        seed.execute("DELETE FROM installations WHERE installation_id = ANY(%s)", (ids,))
        seed.commit()


def test_reinstalled_account_can_settle_a_second_review_while_first_is_publishing(
        another_connection, monkeypatch):
    from contextlib import contextmanager

    from diffox.service import queue, worker
    from tests.service.test_blocking_stops_what_is_in_flight import _accepted

    seed, publishing, installing, completing = (another_connection() for _ in range(4))
    old, new, account = 99001, 99002, 99101
    first_delivery, second_delivery = "parallel-money-old", "parallel-money-new"
    try:
        _account(seed, iid=old, account=account, amount="20")
        first_review = _review(seed, old)
        _accepted(seed, first_delivery, installation=old)
        seed.execute("UPDATE webhook_deliveries SET received_at='2000-01-01' WHERE delivery_id=%s",
                     (first_delivery,))
        records.record_engine_run(seed, first_review, old, first_delivery)
        seed.commit()
        # The first worker is already running when the customer reinstalls. Default
        # fairness permits the new installation's worker; its money is still one account.
        assert queue.claim_next_fairly(publishing, worker="publishing", slots=1).delivery_id == first_delivery
        _reinstall(installing, old, new, account=account)
        installing.commit()
        second_review = _review(seed, new)
        _accepted(seed, second_delivery, installation=new)
        seed.execute("UPDATE webhook_deliveries SET received_at='2000-01-02' WHERE delivery_id=%s",
                     (second_delivery,))
        records.record_engine_run(seed, second_review, new, second_delivery)
        seed.commit()
        monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 50)
        records.complete(publishing, first_review, {"dollars": 1})
        records.settle_price(publishing, first_review, _bill(), book=pricing.NORMAL)
        # Publishing to GitHub follows settlement and precedes the claim's commit.
        @contextmanager
        def connected(_settings):
            yield completing

        def finish(conn, delivery):
            assert delivery.delivery_id == second_delivery
            records.complete(conn, second_review, {"dollars": 1})
            records.settle_price(conn, second_review, _bill(), book=pricing.NORMAL)

        assert worker.run_once(object(), worker="completing", handler=finish,
                               connect=connected, slots=1) == "done"
        queue.release(publishing, first_delivery, queue.Outcome.done())
        completed, second_charge = seed.execute(
            "SELECT completed, charged_usd FROM reviews WHERE review_id=%s",
            (second_review,)).fetchone()
        assert completed is True and second_charge == 0
        # NO SETTLEMENT WRITES A LEDGER LINE (cleanup 8d): the account's credit is where `_account` put it.
        assert (ledger_before.balance(seed, old), ledger_before.balance(seed, new)) == (20, None)
    finally:
        publishing.rollback()
        installing.rollback()
        completing.rollback()
        ids = [old, new]
        seed.execute("DELETE FROM webhook_deliveries WHERE delivery_id=ANY(%s)",
                     ([first_delivery, second_delivery],))
        seed.execute("DELETE FROM engine_runs WHERE installation_id=ANY(%s)", (ids,))
        seed.execute("DELETE FROM balance_events WHERE installation_id=ANY(%s)", (ids,))
        seed.execute("DELETE FROM reviews WHERE installation_id=ANY(%s)", (ids,))
        seed.execute("DELETE FROM installations WHERE installation_id=ANY(%s)", (ids,))
        seed.commit()
