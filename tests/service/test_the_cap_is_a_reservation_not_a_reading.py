# tests/service/test_the_cap_is_a_reservation_not_a_reading.py
"""A ceiling read on the claim's connection is a ceiling no other worker can see.

🔴 THE DEFECT THE FLEET MADE REACHABLE. `record_engine_run` wrote its row on the CLAIM's
connection, and a claim is one transaction held open for the whole review — 17 minutes on
the shipped model. So the row that says this money is spent was invisible to every other
worker until the review ENDED, and the count each worker compared against the ceiling was
a count of runs that had already FINISHED. With one worker that is exact. With six it is
short by up to five, for seventeen minutes at a time.

MEASURED ON A REAL DATABASE BEFORE THE FIX, and the measurement is the first test below:
a ceiling of 3 with one run in flight admitted a fourth. The overshoot is bounded by the
fleet size rather than unbounded, which is why this was a latent defect on 2026-08-31 and
a live one on 2026-09-01.

WHY A SECOND CONNECTION AND NOT A COMMIT. Committing the claim's transaction ENDS the
claim and hands the delivery back to the queue — the reason `record_engine_run`'s own
docstring gives for not committing. The count and the insert therefore move to a
connection of their own, where they are one locked decision that commits at once.

WHAT THIS FILE DOES NOT CLAIM. The customer's BALANCE has the same shape and is not fixed
here: a balance is spent in dollars that are not known until the review ends, so it cannot
be reserved before the run the way a countable ceiling can. The cap is the fence; the
balance is a ledger read afterwards.
"""
from __future__ import annotations

import pytest

from diffox.service import queue, records

INSTALLATION = 909


def _caps(daily: int, weekly: "int | None" = None) -> records.Caps:
    return records.Caps(daily=daily, weekly=weekly, daily_is_chosen=True)


def _spent(admin, n: int) -> None:
    """`n` runs already recorded and COMMITTED — work that finished, not work in flight."""
    for i in range(n):
        admin.execute(
            "INSERT INTO engine_runs (review_id, installation_id) VALUES (%s, %s)",
            (f"done-{i}", INSTALLATION))


def _today(admin) -> int:
    return records.runs_in_window(admin, INSTALLATION)[0]


def test_two_workers_at_the_LAST_SLOT_cannot_both_take_it(admin, another_connection):
    """The measurement, replayed. Under the old shape this ended at 4 against a cap of 3.

    THE POSITIVE CONTROL IS THE SECOND HALF: raise the ceiling by one and the SAME two
    calls both succeed. Without it, a `reserve_engine_run` that refused everything — a
    comparison inverted, a lock that never released — would pass the first assertion.
    """
    _spent(admin, 2)
    first, second = another_connection(), another_connection()

    a = records.reserve_engine_run(first, review_id="r8", installation_id=INSTALLATION,
                                   caps=_caps(3))
    first.commit()
    b = records.reserve_engine_run(second, review_id="r9", installation_id=INSTALLATION,
                                   caps=_caps(3))
    second.commit()

    assert a.taken and not b.taken, (a, b)
    assert b.refused_by == ("day", 3, "d.capped")
    assert _today(admin) == 3, "the ceiling was crossed"

    third, fourth = another_connection(), another_connection()
    c = records.reserve_engine_run(third, review_id="r10", installation_id=INSTALLATION,
                                   caps=_caps(5))
    third.commit()
    d = records.reserve_engine_run(fourth, review_id="r11", installation_id=INSTALLATION,
                                   caps=_caps(5))
    fourth.commit()
    assert c.taken and d.taken, "a ceiling with room refused a run (control)"
    assert _today(admin) == 5


def test_the_lock_is_held_across_the_count_AND_the_insert(admin, another_connection):
    """The count and the insert are ONE decision, and this is what makes them one.

    `READ COMMITTED` lets two transactions read the same count and both insert. The
    assertion is made from a SECOND connection while the first is still inside its
    reservation: the key must be taken. Remove the lock and this connection gets it.
    """
    _spent(admin, 1)
    reserving, watcher = another_connection(), another_connection()

    records.reserve_engine_run(reserving, review_id="r1", installation_id=INSTALLATION,
                               caps=_caps(9))
    taken = watcher.execute("SELECT pg_try_advisory_xact_lock(%s)",
                            (queue.cap_key(INSTALLATION),)).fetchone()[0]
    watcher.rollback()
    assert taken is False, "the spend decision was made without holding the lock"

    reserving.commit()
    free = watcher.execute("SELECT pg_try_advisory_xact_lock(%s)",
                           (queue.cap_key(INSTALLATION),)).fetchone()[0]
    watcher.rollback()
    assert free is True, "the commit that published the row did not release the lock"


def test_the_lock_ENDS_WITH_THE_TRANSACTION_and_not_the_connection(admin,
                                                                   another_connection):
    """A worker that died mid-reservation must not hold the installation forever.

    🔴 THE MUTATION THIS EXISTS FOR: `pg_advisory_xact_lock` → `pg_advisory_lock` passes
    every other test in this file, because closing the connection releases both scopes.
    Only a ROLLBACK on a live connection tells them apart, and a rollback is what a
    worker's failure actually does.
    """
    reserving, watcher = another_connection(), another_connection()
    records.reserve_engine_run(reserving, review_id="r1", installation_id=INSTALLATION,
                               caps=_caps(9))
    reserving.rollback()

    free = watcher.execute("SELECT pg_try_advisory_xact_lock(%s)",
                           (queue.cap_key(INSTALLATION),)).fetchone()[0]
    watcher.rollback()
    assert free is True, "a rolled-back reservation kept the installation's lock"
    assert _today(admin) == 0, "a rolled-back reservation left its row behind"


def test_a_REFUSED_reservation_writes_nothing(admin, another_connection):
    """A refusal is a decision, not a failure — and it must cost the customer nothing."""
    _spent(admin, 4)
    conn = another_connection()
    refused = records.reserve_engine_run(conn, review_id="r1",
                                         installation_id=INSTALLATION, caps=_caps(4))
    conn.commit()
    assert not refused.taken
    assert _today(admin) == 4, "a refused run was counted against the customer"


def test_the_WEEK_refuses_before_the_day_and_says_so(admin, another_connection):
    """Both ceilings spent: the record has to name the one that will still refuse
    tomorrow. A refusal that says "come back tomorrow" when the week is what stopped them
    is accurate and points the reader at the wrong action."""
    _spent(admin, 5)
    conn = another_connection()
    both = records.reserve_engine_run(conn, review_id="r1", installation_id=INSTALLATION,
                                      caps=_caps(5, weekly=5))
    conn.commit()
    assert both.refused_by == ("week", 5, "d.capped_week")


def test_an_AUTOCOMMIT_connection_is_refused_rather_than_silently_unlocked(admin):
    """On autocommit `SET LOCAL` is a warning and the lock is released before the count is
    read — a reservation that is neither bounded nor atomic and looks exactly like one
    that is. The one shape where a loud refusal is cheaper than a correct-looking answer.
    """
    with pytest.raises(ValueError, match="autocommit"):
        records.reserve_engine_run(admin, review_id="r1", installation_id=INSTALLATION,
                                   caps=_caps(9))
    assert _today(admin) == 0


def test_the_cap_key_can_never_be_a_seat(admin, another_connection):
    """The two locks share one 64-bit namespace, and a collision would be silent both
    ways: a worker holding a seat would block a different worker's spend decision, and
    `pg_locks` would show one number with nothing on it to say which lock it was.

    THE POSITIVE CONTROL IS THE RELATIONSHIP ITSELF — slot 0 IS the cap key. So the whole
    guarantee is that `claim_next_fairly` counts `range(1, slots + 1)`, and the last
    assertion is that claim: seat 1 and the cap key are two different locks in Postgres.
    """
    for installation in (1, 7, INSTALLATION, 2 ** 31 - 1, 2 ** 31 + 1):
        assert queue.cap_key(installation) == queue._fairness_key(installation, 0), (
            "the cap key stopped being the slot the fairness loop skips")
        seats = {queue._fairness_key(other, slot)
                 for other in (installation - 1, installation, installation + 1)
                 for slot in range(1, queue.MAX_SLOTS + 1)}
        assert queue.cap_key(installation) not in seats

    seat, watcher = another_connection(), another_connection()
    seat.execute("SELECT pg_advisory_xact_lock(%s)",
                 (queue._fairness_key(INSTALLATION, 1),))
    free = watcher.execute("SELECT pg_try_advisory_xact_lock(%s)",
                           (queue.cap_key(INSTALLATION),)).fetchone()[0]
    seat.rollback()
    watcher.rollback()
    assert free is True, "holding a seat blocked the same installation's spend decision"


def test_the_consoles_seat_is_no_review_seat_and_no_cap_key():
    """`queue.CONSOLE_SLOT` shares the namespace too: a running question holds it, so it must be no review
    seat of any installation — or the question would keep a review waiting again — and not the cap key."""
    assert queue.CONSOLE_SLOT > queue.MAX_SLOTS and queue.CONSOLE_SLOT < (1 << queue._SLOT_BITS), \
        "the console's seat left the slot bits, or sits among the review seats"
    for installation in (1, 7, INSTALLATION, 2 ** 31 - 1, 2 ** 31 + 1):
        console = queue._fairness_key(installation, queue.CONSOLE_SLOT)
        seats = {queue._fairness_key(other, slot)
                 for other in (installation - 1, installation, installation + 1)
                 for slot in range(1, queue.MAX_SLOTS + 1)}
        assert console not in seats and console not in {queue.cap_key(i) for i in
                                                        (installation - 1, installation, installation + 1)}


def test_the_fleets_question_seats_are_no_installations_key():
    """The fleet's question seats (`queue.CONSOLE_FLEET_KEYS`, the values the claim locks) sit below every real
    installation's keys: installation ids start at 1, so their keys start at `1 << _SLOT_BITS`."""
    fleet = set(queue.CONSOLE_FLEET_KEYS)
    assert len(fleet) == queue.CONSOLE_FLEET_SEATS >= 1, "the fleet's seats are fewer keys than seats"
    assert 0 not in fleet and max(fleet) < (1 << queue._SLOT_BITS), "a fleet seat reached a real installation's keys"
    lowest = min(queue._fairness_key(1, 1), queue._fairness_key(1, queue.CONSOLE_SLOT), queue.cap_key(1))
    assert lowest >= (1 << queue._SLOT_BITS), "control: the lowest real installation's keys start above the fleet's"
