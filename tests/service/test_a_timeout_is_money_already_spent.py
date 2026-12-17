# tests/service/test_a_timeout_is_money_already_spent.py
"""A review whose engine timed out has been paid for, and the guard must see it.

🔴 THE ONE CASE THE RE-PAYMENT GUARD COULD NOT FIRE ON, AND IT IS THE EXPENSIVE ONE.
`_run` catches only `FileNotFoundError`, so a `subprocess.TimeoutExpired` from the
900-second child reaches `worker.run_once`, which releases the delivery back to `pending`.
`already_paid_for` then read `completed` — which a timed-out review never sets — so it
answered "never ran" about a review the model had already been paid for, and all five
`MAX_ATTEMPTS` ran the whole engine again.

Five clones and five paid engine runs, up to 75 minutes, on a worker that claims one
delivery at a time. That is our money and every other tenant's turn. Ordinary for a
monorepo; never reachable on this repository, where reviews measure 29–54 seconds.

WHAT SAYS THE MONEY LEFT is `engine_runs`, and it already exists for exactly this:
`record_engine_run` writes its row BEFORE the engine is spawned, and its own comment calls
that "the whole fence". `completed` says a review FINISHED. Ran and finished are two
facts, the same way ran and priced were when this guard moved off `dollars`.

THE CONTROL STILL HOLDS. A delivery failing BEFORE the engine — a clone that will not
clone, a base that cannot be resolved — records no engine run and is still retried, which
is what `test_the_guard_does_NOT_fire_on_a_row_that_never_completed` exists to protect.
The guard is about work already done, not about attempts.
"""
from __future__ import annotations

from diffox.service import records
from diffox.service.records import _ReviewKey
from tests.service.priced import priced


def _row(conn, head="abc"):
    return records.remember_review(
        conn, _ReviewKey(installation_id=1, repo="acme/api", pr=7, head_sha=head))


def test_an_engine_run_alone_means_the_model_was_paid(db):
    """The timed-out shape: the fence was written, the review never completed."""
    rid = _row(db)
    records.record_engine_run(db, rid, 1)

    assert records.already_paid_for(db, rid) is True


def test_a_COMPLETED_review_still_counts(db):
    """The original fact, unchanged."""
    rid = _row(db)
    priced(db, rid, 0.1, seconds=3)

    assert records.already_paid_for(db, rid) is True


def test_a_delivery_that_failed_BEFORE_the_engine_is_still_retried(db):
    """🔴 THE CONTROL, AND IT IS THE WHOLE REASON THIS IS NOT `attempts > 0`. A clone that
    will not clone, a base that cannot be resolved — none of that spends anything, and a
    guard that fired on it would refuse to ever retry a transient failure."""
    rid = _row(db)

    assert records.already_paid_for(db, rid) is False


def test_a_review_id_that_does_not_exist_is_not_paid_for(db):
    """The floor. A guard that answered True for an unknown id would refuse work that was
    never even filed."""
    assert records.already_paid_for(db, "no-such-review") is False


def test_the_guard_reads_THIS_reviews_run_and_not_another(db):
    """`engine_runs` is per installation as well as per review — a busy day for one tenant
    must not read as this head having been paid for."""
    mine = _row(db, head="mine")
    theirs = _row(db, head="theirs")
    records.record_engine_run(db, theirs, 1)

    assert records.already_paid_for(db, mine) is False
    assert records.already_paid_for(db, theirs) is True
