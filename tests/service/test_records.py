"""Filling in a `reviews` row: what NULL still means, and what a missed row must do.

The pure half — which fields an artifact contributes — runs everywhere. The write runs
against a real PostgreSQL, because "the update matched no row" is a statement about what
the server did.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import metrics
from diffox.service.records import (
    ReviewRowMissing,
    complete,
    completion,
    record_abandoned,
    record_reader_language,
    settle,
)

# 🔴 NO MODULE-LEVEL `importorskip`. It used to sit here and it skipped EVERY test in
# this file — including `completion`, which is dictionary handling and
# need no database and no extra. A guard that only runs where the extra is installed
# guards the one machine that was never at risk, and 86 of this package's tests already
# learned that lesson the expensive way. The database half asks for `psycopg` through the
# `db`/`admin` fixtures, which skip on their own.


# --- what an artifact contributes: no database -------------------------------


_USAGE = {
    "funnel": {"published": 1, "after_corridor": 1},
    "dollars": 0.22815,
    "seconds": 47.7,
    "lens_failures": [],
    "review_id": "bc65b27c",
}


def test_a_clean_run_reports_ZERO_failures_and_that_is_a_MEASUREMENT():
    """`lens_failures` is a LIST in the artifact, so its length is measured — a clean
    review did establish that no lens died. That is a different fact from the column
    being NULL, which means the review has not run at all."""
    got = completion(_USAGE)
    assert got["lens_failures"] == 0
    assert got["partial"] is False


def test_a_run_that_lost_lenses_is_PARTIAL_and_says_how_many():
    got = completion({**_USAGE, "lens_failures": [("Bugs", "timeout"), ("Perf", "429")]})
    assert got["lens_failures"] == 2
    assert got["partial"] is True


def test_a_run_that_lost_only_the_CORRIDOR_is_still_PARTIAL():
    """`partial` is about the REVIEW; `lens_failures` is about the lenses.

    The two were one expression until VERIFY's losses moved into their own artifact key
    on 2026-09-07 — a corridor provider error used to arrive inside `lens_failures`, so
    this column stayed true for it by accident. Once the engine stopped miscounting a
    dead K1 CALL as a dead lens, reading only that list would have recorded
    `partial=False` about a review the engine itself calls INCOMPLETE, which is the
    durable half of the loss and the only half a query can see.
    """
    got = completion({**_USAGE,
                      "corridor_failures": [["verify_corridor", "RuntimeError: 502"]]})

    assert got["partial"] is True
    assert got["lens_failures"] == 0, "no lens died, and that is still a measurement"


@pytest.mark.parametrize("absent", ["dollars", "seconds", "funnel", "lens_failures"])
def test_a_field_the_ARTIFACT_did_not_report_is_left_out_entirely(absent):
    """🔴 NOT ZERO, NOT FALSE — ABSENT. A `dollars` of 0 says the review cost nothing;
    NULL says nobody has asked yet. Writing the first for the second is the substitution
    that once printed "100% saving" next to 58 minutes of work."""
    trimmed = {k: v for k, v in _USAGE.items() if k != absent}
    got = completion(trimmed)
    assert absent not in got
    if absent == "lens_failures":
        assert "partial" not in got, "partial is derived from the same absent field"


def test_a_lens_failures_that_is_not_a_LIST_contributes_nothing():
    """A count taken from something that is not a list would be a number nobody
    measured."""
    got = completion({**_USAGE, "lens_failures": "two"})
    assert "lens_failures" not in got and "partial" not in got


def test_the_whole_artifact_is_kept_beside_the_columns_derived_from_it():
    """The local run folder is not in git and a hosted review has no other copy."""
    assert completion(_USAGE)["usage"] == _USAGE


@pytest.mark.parametrize(
    "fields, why",
    [
        ({"unknown": 1}, "one unknown field"),
        ({"dollars": 1.0, "typo_seconds": 2}, "a known field beside a misspelled one"),
        ({"DOLLARS": 1.0}, "the right name in the wrong case"),
        ({"charged_usd": 1}, "the price is the book's"),
    ],
)
def test_a_field_the_ROW_does_not_have_is_REFUSED_rather_than_dropped(fields, why):
    """🔴 `{"unknown": 1}` is non-empty, so the emptiness check passes it — and the
    column list then comes out EMPTY, producing `UPDATE reviews SET  WHERE ...` which
    PostgreSQL rejects a long way from the caller that caused it.

    A mixed dict is worse: the known fields are written and the unknown ones vanish, so a
    caller that misspelled `dollars` gets a SUCCESSFUL update that recorded no cost.
    Needs no database — the refusal happens before any statement is built.
    """
    with pytest.raises(ValueError) as caught:
        complete(object(), "rec-1", fields)
    assert "unknown completion field" in str(caught.value), why


# --- the write: needs the database -------------------------------------------


def _seed_review(admin, review_id: str, installation_id: int) -> None:
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, 'acme/widgets', 12, 'abc123', %s)",
        (review_id, installation_id, json.dumps({"queued": True})),
    )


def _row(admin, review_id: str):
    return admin.execute(
        "SELECT funnel, usage, partial, lens_failures, dollars, seconds "
        "FROM reviews WHERE review_id = %s",
        (review_id,),
    ).fetchone()


@pytest.fixture()
def seeded(admin, another_connection):
    """A queued review row, and a connection of the worker's own."""
    _seed_review(admin, "rec-1", 90_001)
    yield another_connection()
    admin.execute("DELETE FROM reviews WHERE installation_id = %s", (90_001,))


def test_a_completed_review_replaces_the_queued_funnel_and_fills_the_columns(admin, seeded):
    complete(seeded, "rec-1", completion(_USAGE))
    seeded.commit()
    funnel, usage, partial, failures, dollars, seconds = _row(admin, "rec-1")
    assert funnel == _USAGE["funnel"], "the queued placeholder is still there"
    assert usage == _USAGE
    assert partial is False and failures == 0
    assert float(dollars) == pytest.approx(_USAGE["dollars"])
    assert float(seconds) == pytest.approx(_USAGE["seconds"])


def test_an_UNMEASURED_column_is_left_NULL_rather_than_written(admin, seeded):
    """The row keeps saying "has not run" for the half nobody measured."""
    complete(seeded, "rec-1", completion({k: v for k, v in _USAGE.items()
                                          if k not in ("dollars", "seconds")}))
    seeded.commit()
    _f, _u, _p, _lf, dollars, seconds = _row(admin, "rec-1")
    assert dollars is None and seconds is None


def test_an_update_that_matches_NO_ROW_raises_rather_than_passing_quietly(seeded):
    """🔴 "The review completed and its row is written" and "the review completed and we
    updated nobody" look identical from a return value nobody inspects. The front door
    inserts the row before the delivery is claimable, so its absence means the identity
    drifted between the two halves."""
    with pytest.raises(ReviewRowMissing):
        complete(seeded, "no-such-review", completion(_USAGE))


def test_a_completion_with_NOTHING_measured_is_refused(seeded):
    """Silently leaving the row saying "has not run" is the outcome this prevents."""
    with pytest.raises(ValueError):
        complete(seeded, "rec-1", {})


def test_it_does_NOT_commit_so_the_review_and_the_delivery_settle_together(admin, seeded):
    """A commit here would let a crash between the two leave a review the record says
    both finished and never happened."""
    complete(seeded, "rec-1", completion(_USAGE))
    # Read from a DIFFERENT connection before the worker commits.
    assert _row(admin, "rec-1")[2] is None, "the update was committed by `complete`"
    seeded.commit()
    assert _row(admin, "rec-1")[2] is False


# --- installations: what an uninstall must not erase ---------------------------


def _installation(admin, installation_id: int):
    return admin.execute(
        "SELECT account_login, account_id, status, uninstalled_at "
        "FROM installations WHERE installation_id = %s",
        (installation_id,),
    ).fetchone()


@pytest.fixture()
def fresh_install(admin, another_connection):
    """A connection of the installer's own, RELEASED before the table is emptied.

    🔴 THE ROLLBACK IS NOT TIDINESS. `test_queue.py`'s `worker` fixture writes the hazard
    down: a connection still holding a transaction holds row locks, and `admin`'s closing
    `DELETE` blocks on them for as long as the fixture stays open. Measured here the hard
    way — the suite hung for ten minutes on exactly this before the rollback was added.
    """
    conn = another_connection()
    try:
        yield conn
    finally:
        conn.rollback()
        admin.execute("DELETE FROM installations WHERE installation_id >= %s", (95_000,))


def test_a_new_installation_lands_PENDING_and_buys_nothing(admin, fresh_install):
    """🔴 §4.4: a pending installation's webhook is recorded, answers 202, and NOTHING
    runs. Installing does not buy a review — an operator flipping the column does. That
    is the invite-only gate, and the column default is what enforces it."""
    from diffox.service.records import remember_installation

    status = remember_installation(fresh_install, 95_001, account_login="acme")
    fresh_install.commit()
    assert status == "pending"
    login, _account_id, stored, uninstalled = _installation(admin, 95_001)
    assert (login, stored, uninstalled) == ("acme", "pending", None)


def test_a_BLOCKED_installation_that_reinstalls_stays_BLOCKED(admin, fresh_install):
    """🔴 THE SECURITY PROPERTY. Uninstalling and reinstalling needs no credentials. If
    it reset the row to `pending`, a blocked account would come back looking like a new
    one — and an operator working through a list of pending installations would allow it.
    """
    from diffox.service.records import forget_installation, remember_installation

    remember_installation(fresh_install, 95_002, account_login="bad-actor")
    fresh_install.execute(
        "UPDATE installations SET status = 'blocked' WHERE installation_id = %s",
        (95_002,),
    )
    forget_installation(fresh_install, 95_002)
    fresh_install.commit()

    status = remember_installation(fresh_install, 95_002, account_login="bad-actor")
    fresh_install.commit()
    assert status == "blocked"
    assert _installation(admin, 95_002)[2] == "blocked"


def test_an_ALLOWED_installation_that_reinstalls_stays_ALLOWED(admin, fresh_install):
    """The other direction: an invited customer who reinstalls is not sent back to the
    end of the queue."""
    from diffox.service.records import remember_installation

    remember_installation(fresh_install, 95_003, account_login="invited")
    fresh_install.execute(
        "UPDATE installations SET status = 'allowed' WHERE installation_id = %s",
        (95_003,),
    )
    fresh_install.commit()
    assert remember_installation(
        fresh_install, 95_003, account_login="invited"
    ) == "allowed"


def test_a_reinstall_clears_uninstalled_at_because_the_row_describes_a_LIVE_one(
    admin, fresh_install
):
    from diffox.service.records import forget_installation, remember_installation

    remember_installation(fresh_install, 95_004, account_login="returning")
    forget_installation(fresh_install, 95_004)
    fresh_install.commit()
    assert _installation(admin, 95_004)[3] is not None

    remember_installation(fresh_install, 95_004, account_login="returning")
    fresh_install.commit()
    assert _installation(admin, 95_004)[3] is None


def test_a_renamed_account_is_FOLLOWED(admin, fresh_install):
    """A login can be renamed on GitHub. A row that keeps the old one sends a human
    looking for an account that no longer answers to that name."""
    from diffox.service.records import remember_installation

    remember_installation(fresh_install, 95_005, account_login="old-name")
    remember_installation(fresh_install, 95_005, account_login="new-name")
    fresh_install.commit()
    assert _installation(admin, 95_005)[0] == "new-name"


def test_an_account_id_once_known_is_not_LOST_to_a_later_delivery_without_one(
    admin, fresh_install
):
    """`installation.id` is stable and a login is not, so the id is the thing worth
    keeping. A payload that omits it must not erase what an earlier one carried."""
    from diffox.service.records import remember_installation

    remember_installation(fresh_install, 95_006, account_login="acme", account_id=777)
    remember_installation(fresh_install, 95_006, account_login="acme")
    fresh_install.commit()
    assert _installation(admin, 95_006)[1] == 777


def test_forgetting_an_installation_KEEPS_the_row(admin, fresh_install):
    """Deleting it would erase a `blocked` status — the one thing here that exists to
    survive the account's own actions."""
    from diffox.service.records import forget_installation, remember_installation

    remember_installation(fresh_install, 95_007, account_login="gone")
    assert forget_installation(fresh_install, 95_007) is True
    fresh_install.commit()
    row = _installation(admin, 95_007)
    assert row is not None and row[3] is not None


def test_forgetting_twice_reports_that_the_second_time_changed_NOTHING(fresh_install):
    """Idempotent, and it SAYS so: a caller that cannot tell "marked" from "already
    marked" cannot tell a duplicate delivery from a first one."""
    from diffox.service.records import forget_installation, remember_installation

    remember_installation(fresh_install, 95_008, account_login="twice")
    assert forget_installation(fresh_install, 95_008) is True
    assert forget_installation(fresh_install, 95_008) is False


def test_forgetting_an_installation_nobody_recorded_says_so(fresh_install):
    from diffox.service.records import forget_installation

    assert forget_installation(fresh_install, 95_999) is False


# --- the forged rows nobody was sweeping -------------------------------------
#
# 🔴 A `forged` ROW IS A STRANGER'S REQUEST, KEPT FOREVER. The front door stores the raw
# body before the signature is checked and then flips the row to `forged`; nothing in
# `src/diffox/service` ever ran a `DELETE FROM webhook_deliveries`, so every unsigned
# request that reached the public route left a durable row — and the bytes it sent — on
# the box that also holds production Postgres. The cap in `webhook.py` bounds how big
# each one is; this bounds how long they stay.


def _forged_at(db, guid, age, *, state="forged"):
    """One delivery row, backdated. `age` is a `timedelta`; `received_at` is what the
    sweep reads, so it is the column that has to be controlled."""
    db.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at) "
        "VALUES (%s, %s, %s, %s, now() - %s)",
        (guid, "pull_request", b'{"action": "opened"}', state, age),
    )


def _delivery_ids(db, wrote):
    """Which of the rows THIS TEST wrote are still there.

    SCOPED TO `wrote` AND NOT A WHOLE-TABLE READ, which is CLAUDE.md's own rule from
    2026-08-27. The `db` fixture empties `webhook_deliveries` between tests today, so an
    unscoped read happens to be safe — and that is exactly the kind of guarantee that
    changes in a different file: a leftover row would then fail this assertion while the
    sweep was correct, and a membership check over two ids would silently ignore a third.
    """
    return {row[0] for row in db.execute(
        "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id = ANY(%s)",
        (list(wrote),)).fetchall()}


def test_the_sweep_removes_a_forged_row_past_the_window_and_KEEPS_a_newer_one(db):
    """The window is GitHub's own manual-redelivery retention, and it is the reason this
    is not "delete on sight": inside it a row can still be asked about, and `reconcile`
    reads the table to decide what to ask for.

    BOTH DIRECTIONS IN ONE TEST because a sweep that deleted everything and a sweep that
    deleted nothing each satisfy half of it. The newer row is one second inside the
    window, not a day inside it, so an off-by-one in the comparison fails here.
    """
    import datetime as _dt

    from diffox.service.reconcile import REDELIVERY_WINDOW
    from diffox.service.records import sweep_forged

    _forged_at(db, "forged-old", REDELIVERY_WINDOW + _dt.timedelta(seconds=1))
    _forged_at(db, "forged-new", REDELIVERY_WINDOW - _dt.timedelta(seconds=1))

    assert sweep_forged(db) == 1
    assert _delivery_ids(db, ("forged-old", "forged-new")) == {"forged-new"}, (
        "the sweep took a row GitHub can still be asked to re-send, or left one it cannot")


def test_the_sweep_touches_NO_OTHER_STATE_however_old_it_is(db):
    """The positive control against a `DELETE` that forgot its `WHERE state`. A `done`
    row is the record that a review happened and a `received` row is what
    `reconcile.scan_stranded` reports; a sweep that took either would delete the history
    this service is asked to explain itself from.
    """
    import datetime as _dt

    from diffox.service.reconcile import REDELIVERY_WINDOW
    from diffox.service.records import sweep_forged

    ancient = REDELIVERY_WINDOW + _dt.timedelta(days=365)
    kept = [f"keep-{state}" for state in
            ("done", "received", "no_trigger", "capped", "failed")]
    for guid in kept:
        _forged_at(db, guid, ancient, state=guid.removeprefix("keep-"))

    assert sweep_forged(db) == 0
    assert _delivery_ids(db, kept) == set(kept)


# --- a head the queue has already passed, and a review that posted nothing ----


def test_an_ABANDONED_review_is_told_apart_from_one_that_PUBLISHED(admin, seeded):
    """🔴 THE ROW COULD NOT SAY IT, AND THE BILL WAS ALREADY TAKEN.

    A review whose head moves while it runs is abandoned after the engine: nothing is
    posted and `settle_price` charges for it anyway — "ABANDONED IS NOT FREE", which is a
    defensible position about a model we really did pay for. What was not defensible is
    that the row said nothing: `completed = true`, `charged_usd` set, and no field
    separating it from a review that published. `handler.review_delivery` even records the
    intent — "Recorded by returning cleanly. The `reviews` row still says what it said."

    That is this repository's most expensive defect class on the axis that decides whether
    a customer was billed for something they never received, and it is why nobody — not a
    session, not the panel — can price the fix that prevents it.

    MERGED INTO `funnel`, WHICH IS WHERE `settle` PUTS AN ENDING, and beside the engine's
    own funnel rather than over it: what the engine found is still true of this review.
    """
    complete(seeded, "rec-1", completion(_USAGE))
    record_abandoned(seeded, "rec-1", overtaken_by="newer-head")
    seeded.commit()

    funnel, usage, _p, _lf, _d, _s = _row(admin, "rec-1")
    assert funnel["abandoned"] == "head_moved"
    assert funnel["overtaken_by"] == "newer-head"
    # THE FLOOR: the engine's own funnel survived the merge.
    for key, value in _USAGE["funnel"].items():
        assert funnel[key] == value, f"recording the abandonment dropped {key}"
    assert usage == _USAGE


def test_recording_an_abandonment_against_NO_ROW_raises_rather_than_passing_quietly(seeded):
    """`complete`'s argument, one function over: "wrote the ending" and "updated nobody"
    are one return value nobody inspects."""
    with pytest.raises(ReviewRowMissing):
        record_abandoned(seeded, "rec-nope", overtaken_by="newer-head")


def test_ONE_ENUMERATION_COUNTS_BOTH_ENDINGS_including_the_late_abandonment(admin, seeded):
    """🔴 THE LATE ENDING HAD A VOCABULARY OF ITS OWN AND NO READER SPOKE IT.

    `settle` writes `funnel.settled` and every operator surface keys on it — the metrics
    histogram groups by `funnel->>'settled'`, and `console` renders that value as the
    row's pill. `record_abandoned` wrote `abandoned` alone, so an abandoned review was
    absent from the histogram and, because it also carries `completed = true`, the console
    fell through to its LAST branch and drew a green `clean` pill on a review that
    published nothing and was charged for it.

    Worse than the "renders as running" first predicted — that branch is guarded by
    `NOT completed` and never saw this row.

    ASSERTED THROUGH THE REAL READER, not through a copy of its SQL. An earlier draft of
    this test wrote the histogram query out by hand and its docstring called it "the query
    `metrics` runs" — a second derivation of one fact, which is the drift `CLAUDE.md` names
    as the defect itself, and it would have gone on passing after any change to the real
    one. It now calls `metrics.totals` and reads the `settled` map that the panel renders.

    ⚠️ AND THE CONSOLE PILL IS NOT COVERED HERE, which an earlier docstring implied. This
    asserts the ENUMERATION; the pill is `console`'s branch over the same value, and a test
    for it belongs beside `console`. What makes the pill correct is that the value exists
    at all, which is what this test pins.

    `SETTLEMENTS` DELIBERATELY DOES NOT GAIN `abandoned`: that tuple is what `settle`
    ACCEPTS, and `settle`'s contract is an ending reached before the engine ran. A caller
    passing `"abandoned"` there would be recording the wrong thing. The column is the
    shared surface; the two writers are not interchangeable.
    """
    settle(seeded, "rec-1", "paused")
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES ('rec-late', 90001, 'acme/widgets', 13, 'abc999', %s)",
        (json.dumps({"queued": True}),),
    )
    complete(seeded, "rec-late", completion(_USAGE))
    record_abandoned(seeded, "rec-late", overtaken_by="newer-head")
    seeded.commit()

    endings = metrics.totals(admin, installation_id=90001)["settled"]

    # BOTH ENDINGS FROM ONE PASS, which is the whole claim: the pre-engine one `settle`
    # writes and the post-engine one `record_abandoned` writes.
    assert endings.get("paused") == 1, endings
    assert endings.get("abandoned") == 1, endings

    # AND `SETTLEMENTS` STAYS WHAT `settle` ACCEPTS.
    with pytest.raises(ValueError):
        settle(seeded, "rec-1", "abandoned")
# --- the reader-language funnel: a record that outlives its process ----------


_READER = {
    "from": "finder",
    "lang": "tr",
    "funnel": {"asked": 3, "written": 1, "missing": 1, "refused": 1,
               "collided": 0, "unanchored": 0},
    "held": {"asked": 15, "written": 15, "missing": 0, "refused": 0, "no_id": 0},
}


def test_the_reader_language_funnel_OUTLIVES_the_process_that_wrote_it(admin, seeded):
    """🔴 IT WAS A `print` TO STDERR AND NOTHING ELSE. `comment/reader_language` counts
    six endings per published finding and five per held one, and `handler._translations`
    journalled them — so the only copy of "why did this finding reach a reader in English"
    lived in a worker's journal, on a box, until the unit rotated it. `CLAUDE.md`: a
    governance record must outlive the process that wrote it.

    MERGED, NOT ASSIGNED. The engine's own artifact is already in this column and this
    stage runs AFTER `complete` wrote it, so a plain assignment would drop the whole
    review's usage to record one funnel. The other keys are asserted to survive here
    because that is the failure this shape exists to prevent.
    """
    complete(seeded, "rec-1", completion(_USAGE))
    record_reader_language(seeded, "rec-1", _READER)
    seeded.commit()

    _f, usage, _p, _lf, _d, _s = _row(admin, "rec-1")
    assert usage["reader_language"] == _READER
    # THE FLOOR: the engine's artifact is still all there. Without this the test passes
    # on an UPDATE that replaced `usage` with the funnel alone.
    for key, value in _USAGE.items():
        assert usage[key] == value, f"recording the funnel dropped {key}"


def test_a_funnel_that_names_no_ENDING_is_still_a_record_and_not_silence(admin, seeded):
    """"Nothing was in front of this reader" and "the stage never ran" are two facts, and
    an absent key makes them one byte. `handler._translations` already separates them on
    its journal line — `population=empty` rather than a funnel of zeros — so the durable
    record has to keep the same distinction rather than writing nothing.

    A FUNNEL OF ZEROS IS NOT THE ANSWER EITHER, which is why this asserts the shape the
    caller passed rather than a count: `CLAUDE.md` writes a missing measurement as `None`
    and never as `0`.
    """
    empty = {"from": "finder", "lang": "tr", "population": "empty", "rows": 0}
    complete(seeded, "rec-1", completion(_USAGE))
    record_reader_language(seeded, "rec-1", empty)
    seeded.commit()

    _f, usage, _p, _lf, _d, _s = _row(admin, "rec-1")
    assert usage["reader_language"] == empty
    assert "funnel" not in usage["reader_language"], "a funnel was invented"


def test_recording_a_funnel_against_NO_ROW_raises_rather_than_passing_quietly(seeded):
    """The same argument `complete` makes one function up: an UPDATE that matched nobody
    and an UPDATE that recorded the funnel are one return value nobody inspects. An
    absorbed error must reach the caller."""
    with pytest.raises(ReviewRowMissing):
        record_reader_language(seeded, "rec-does-not-exist", _READER)
