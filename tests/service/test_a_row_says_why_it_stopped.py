# tests/service/test_a_row_says_why_it_stopped.py
"""A review row that ended before the engine ran says WHICH ending it was.

🔴 FOUND BY THE PANEL ON ITS FIRST DAY, WHICH IS WHY THE PANEL EXISTS. Measured in
production 2026-08-30: **6.7% of review rows** sit permanently at
`funnel = {"queued": true}`, `completed = false` — byte-identical, forever. The control
surface renders all of them as `running`, and three different things are hiding in there:

  - a review genuinely in flight right now
  - a review the auto-pause deliberately declined (`AUTO_PAUSE_AFTER_REVIEWED_COMMITS`)
  - a review that died before it started

`engine_runs` for all fifteen is ZERO, so none of them is the third case as it happens —
they are all early exits. But the RECORD cannot say that, which is exactly the defect
class `CLAUDE.md` calls the most expensive one here: a record that cannot distinguish
"nothing was wrong" from "the stage never ran".

`handler.py` says the right thing twice and does not do it. Both early returns carry the
comment *"NOT A FAILURE, and it must not read as one … a customer who cannot tell 'paused'
from 'broken' is the distinction this service refuses to collapse"* — true of the SURFACE,
where a GitHub commit status says why, and false of the ROW, which collapses it entirely.

WHY NOT `completed = true`. `records.complete` stamps that flag itself, on the argument
that *calling it IS the review having run*. A paused review did not run and must not claim
to have. So the settlement goes into `funnel`, beside the `queued` the front door wrote.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from diffox.service.records import _ReviewKey

#: 🔴 DERIVED FROM THE VOCABULARY, NEVER TYPED OUT. This was a hand-written triple, and
#: `out_of_money` was added to `records.SETTLEMENTS` the same day without reaching it — so
#: the newest ending was the one nothing covered, which is the ending most likely to be
#: wrong. A comment beside the constant said "exactly three" and went stale in the same
#: hour; this repository's rule about not hard-coding a derivable number is the same rule.
_SETTLEMENTS = records.SETTLEMENTS


def _row(conn, head="abc"):
    """A row exactly as the FRONT DOOR files it — `remember_review`, not a hand-written
    INSERT. The identity is derived from the four columns, so a fixture that invented a
    review_id would be testing an id this service never produces."""
    return records.remember_review(
        conn, _ReviewKey(installation_id=1, repo="acme/api", pr=7, head_sha=head))


def _funnel(conn, review_id):
    with conn.cursor() as cur:
        cur.execute("SELECT funnel, completed FROM reviews WHERE review_id = %s",
                    (review_id,))
        return cur.fetchone()


def test_a_settled_row_is_TOLD_APART_from_one_still_running(db):
    """The whole point: two rows, neither completed, and a reader can say which is which."""
    running_id = _row(db, head="sha-running")
    paused_id = _row(db, head="sha-paused")
    records.settle(db, paused_id, "paused")

    running, _ = _funnel(db, running_id)
    paused, _ = _funnel(db, paused_id)

    assert "settled" not in running, running
    assert paused["settled"] == "paused", paused


def test_the_QUEUED_fact_the_front_door_wrote_survives(db):
    """`start` writes `{"queued": true}` and that is the record of having been accepted.
    A settlement that replaced the funnel would lose it."""
    rid = _row(db)
    records.settle(db, rid, "capped")

    funnel, _ = _funnel(db, rid)
    assert funnel["queued"] is True, funnel
    assert funnel["settled"] == "capped"


def test_a_settlement_does_NOT_claim_the_review_ran(db):
    """🔴 `completed` MEANS A REVIEW RAN. `records.complete` stamps it itself, on the
    argument that calling it IS the review having run — so a paused review must not reach
    for it. The two facts are different and the row keeps them apart."""
    rid = _row(db)
    records.settle(db, rid, "paused")

    _, completed = _funnel(db, rid)
    assert completed is False


@pytest.mark.parametrize("reason", _SETTLEMENTS)
def test_every_early_exit_has_a_name(db, reason):
    """Three early returns in `_review_in` leave a row, and a fix that reached two of them
    would be the same defect with a smaller population. `engine_runs` is zero for all
    fifteen production rows precisely because every one of them is one of these."""
    rid = _row(db)
    records.settle(db, rid, reason)

    funnel, _ = _funnel(db, rid)
    assert funnel["settled"] == reason


def test_a_reason_OUTSIDE_the_vocabulary_is_refused(db):
    """The value is read back by a surface that renders it. A free-text reason would be a
    fourth state nobody wrote a branch for — the same argument `records.complete` makes
    about its own field list, which refuses rather than drops."""
    rid = _row(db)
    with pytest.raises(ValueError):
        records.settle(db, rid, "whatever-happened")

    funnel, _ = _funnel(db, rid)
    assert "settled" not in funnel


def test_settling_a_row_that_does_not_exist_is_LOUD(db):
    """`complete` raises `ReviewRowMissing` for this, and a settlement that shrugged would
    let a typo in a review id record nothing at all."""
    with pytest.raises(Exception):
        records.settle(db, "no-such-review", "paused")


def _settled(conn, review_id):
    with conn.cursor() as cur:
        cur.execute("SELECT funnel FROM reviews WHERE review_id = %s", (review_id,))
        row = cur.fetchone()
    return (row[0] or {}).get("settled") if row else None
