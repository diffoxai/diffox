# tests/service/test_reaction_columns.py
"""The three columns that let the hosted service keep the comment's promise.

Real Postgres, because the properties under test are what the DATABASE does with a
nullable column and a partial index — a fake would assert what the author believes, which
is the belief under test. Skips (naming `DATABASE_URL_TEST`) where there is no database.

THE SHAPE THIS PINS. `comment_id NULL` = nothing was posted; an id with NULL counts =
posted and nobody has looked; an id with integer counts = looked, and this is what was
there. Zero is a measurement and NULL is not, and the scan's slice depends on being able
to tell them apart.
"""
from __future__ import annotations

import json

import pytest

from diffox.service.records import (
    record_comment_id,
    record_reaction,
    reviews_awaiting_reaction,
)

_INSTALLATION = 90_077


def _seed(admin, review_id: str, *, repo: str = "acme/widgets") -> None:
    """One review row. `head_sha` is derived from `review_id` and that is not cosmetic:
    `reviews_one_per_head_sha` is UNIQUE over `(installation_id, repo, pr, head_sha)`,
    so a fixture that seeded several rows with one sha would fail on the second insert
    — which is the constraint doing its job, and a fixture's job is to respect it."""
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, 12, %s, %s)",
        (review_id, _INSTALLATION, repo, f"sha-{review_id}", json.dumps({"queued": True})),
    )


def _cols(admin, review_id: str):
    return admin.execute(
        "SELECT comment_id, reaction_up, reaction_down FROM reviews WHERE review_id = %s",
        (review_id,),
    ).fetchone()


@pytest.fixture()
def seeded(admin, another_connection):
    _seed(admin, "thumb-1")
    yield another_connection()
    admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_a_review_starts_with_no_comment_and_no_reading(admin, seeded):
    assert _cols(admin, "thumb-1") == (None, None, None)


def test_the_comment_id_is_recorded_and_the_counts_stay_null(admin, seeded):
    """Posting is not reading. The id says the ask went out; the NULLs say nobody has
    answered the question of whether anyone answered it."""
    assert record_comment_id(seeded, "thumb-1", 4242) is True
    seeded.commit()
    assert _cols(admin, "thumb-1") == (4242, None, None)


def test_a_recorded_reaction_of_zero_is_a_MEASUREMENT_and_not_an_absence(admin, seeded):
    """🔴 THE WHOLE POINT OF THREE NULLABLE COLUMNS. `0` means the scan asked GitHub and
    nobody had reacted; NULL means nobody asked. Collapsing them would put "nobody
    reacted" in the record for every review the scan has not reached yet."""
    record_comment_id(seeded, "thumb-1", 4242)
    assert record_reaction(seeded, "thumb-1", comment_id=4242, up=0, down=0) is True
    seeded.commit()
    assert _cols(admin, "thumb-1") == (4242, 0, 0)


@pytest.mark.parametrize("up, down", [(None, 0), (0, None), (None, None)])
def test_an_unread_reaction_is_REFUSED_rather_than_written_as_zero(seeded, up, down):
    """The only way to reach here with `None` is a caller that lost the distinction.

    A silent coercion would consume the row's one chance to be measured: the partial
    index stops returning a row once `reaction_up` is written, so a zero written on a
    failed read is a permanent loss dressed as a measurement.

    NOTHING IS WRITTEN FIRST, and that is load-bearing rather than terse. An `UPDATE`
    before the raise leaves this connection holding a row lock in an open transaction,
    and the fixture teardown's `DELETE` — on the autocommit `admin` connection — then
    waits on it forever. Found by this test hanging the suite; the refusal happens before
    `record_reaction` touches the database, so there is nothing to set up.
    """
    with pytest.raises(TypeError):
        record_reaction(seeded, "thumb-1", comment_id=4242, up=up, down=down)


def test_the_slice_returns_only_reviews_that_were_posted_and_never_asked_about(
        admin, another_connection):
    """A discriminating fixture: one of each state, and only one may come back.

    Scoped to the rows this test wrote — a whole-table query here would pass or fail on
    whatever else the database happens to hold, which is the shape `CLAUDE.md` names.
    """
    _seed(admin, "thumb-never-posted")
    _seed(admin, "thumb-awaiting")
    _seed(admin, "thumb-already-read")
    conn = another_connection()
    try:
        record_comment_id(conn, "thumb-awaiting", 111)
        record_comment_id(conn, "thumb-already-read", 222)
        record_reaction(conn, "thumb-already-read", comment_id=222, up=3, down=0)
        conn.commit()

        mine = {r for r in reviews_awaiting_reaction(conn, limit=50)
                if r[0].startswith("thumb-")}
        assert mine == {("thumb-awaiting", "acme/widgets", 111)}
    finally:
        admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_the_slice_is_bounded(admin, another_connection):
    """The scan runs on a timer against a rate-limited API, so it takes a slice.

    A limit that did not bind would turn one backlogged hour into a burst competing with
    the reviews themselves.
    """
    for i in range(4):
        _seed(admin, f"thumb-many-{i}")
    conn = another_connection()
    try:
        for i in range(4):
            record_comment_id(conn, f"thumb-many-{i}", 500 + i)
        conn.commit()
        assert len(reviews_awaiting_reaction(conn, limit=2)) == 2
    finally:
        admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_recording_against_a_review_that_is_not_there_answers_false(seeded):
    """False, not an exception and not a silent success. A comment id arriving for a
    review row that does not exist is a fact the caller has to be able to act on."""
    assert record_comment_id(seeded, "thumb-does-not-exist", 1) is False
    assert record_reaction(seeded, "thumb-does-not-exist", comment_id=1, up=1, down=0) is False
