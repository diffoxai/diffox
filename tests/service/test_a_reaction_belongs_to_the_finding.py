# tests/service/test_a_reaction_belongs_to_the_finding.py
"""The per-FINDING half of the thumb loop.

WHY IT IS NOT THE REVIEW'S COLUMNS ONE LEVEL DOWN. A thumb on the summary says "this
review was worth reading". A thumb on an inline comment says "THIS FINDING was right" —
and only the second one can be joined to a lens, a severity or a confidence. Signal is
this project's measured bottleneck (about thirteen published findings to each typed
verdict in production), and a reaction is the only cheap signal that scales with the number of
FINDINGS rather than with the reader's willingness to write a sentence.

Real Postgres, because what is under test is what the DATABASE does with a nullable
column, a partial index and an UPDATE that must touch exactly the rows it names.

R1 TO R3 OF THE ONE-REVIEW-BLOCK DESIGN CHANGE WHAT A FINDING'S COMMENT IS, INSIDE `DIFFOX_ONE_BLOCK_REPOS` ONLY (spec
2026-10-20): a moving block deletes the inline comment and re-posts the finding, so the comment a finding's row names
can be gone, and its reaction is read once, before the delete, and kept. What this file asserts — an id belongs to the
fingerprint that earned it, a row with an id awaits its reading, zero is a measurement — is the lifecycle of a comment
that stays, which is every comment outside the switch and every comment a block has not moved. The lifecycle of one
a block moved (the final reading, the second comment's rows, a 👎 that keeps holding) is
`tests/service/test_a_moved_finding_keeps_its_reactions.py`, and the 404 that ends its reading is
`tests/service/test_one_block_on_the_page.py::test_a_deleted_findings_comment_is_asked_nothing_more`.
"""
from __future__ import annotations

import json

import pytest

from diffox.service.records import (
    findings_awaiting_reaction,
    record_finding_comment_ids,
    record_finding_reaction,
)

_INSTALLATION = 90_078


def _seed(admin, review_id: str, fingerprints, *, repo: str = "acme/widgets") -> None:
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, 12, %s, %s)",
        (review_id, _INSTALLATION, repo, f"sha-{review_id}", json.dumps({"queued": True})),
    )
    for fingerprint in fingerprints:
        admin.execute(
            "INSERT INTO findings (fingerprint, review_id, file, published) "
            "VALUES (%s, %s, 'src/a.py', true)",
            (fingerprint, review_id),
        )


def _cols(admin, fingerprint: str):
    return admin.execute(
        "SELECT comment_id, reaction_up, reaction_down FROM findings WHERE fingerprint = %s",
        (fingerprint,),
    ).fetchone()


@pytest.fixture()
def seeded(admin, another_connection):
    _seed(admin, "react-1", ["aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"])
    yield another_connection()
    admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_a_finding_starts_with_nothing_to_ask_about(admin, seeded):
    # `comment_id NULL` is a FOURTH state this table has and `reviews` does not: the
    # finding was never placed inline. Not "nobody reacted" — most rows in the record
    # predate inline comments entirely.
    assert _cols(admin, "aaaaaaaaaaaa") == (None, None, None)


def test_the_ids_are_recorded_against_the_fingerprints_that_earned_them(admin, seeded):
    # 🔴 THE THIRD ID NAMES A FINGERPRINT THIS REVIEW NEVER FOUND, and it is what makes
    # the count an assertion. With three ids offered and two rows updated, `written == 2`
    # can only come from `cursor.rowcount`; a version that counted ATTEMPTS would say 3.
    # The first draft passed two ids that both existed and survived exactly that mutation.
    written = record_finding_comment_ids(
        seeded, "react-1",
        {"aaaaaaaaaaaa": 5001, "cccccccccccc": 5003, "ffffffffffff": 5099})
    seeded.commit()
    assert written == 2
    assert _cols(admin, "aaaaaaaaaaaa") == (5001, None, None)
    assert _cols(admin, "cccccccccccc") == (5003, None, None)
    # 🔴 THE ROW NOBODY NAMED IS UNTOUCHED. An UPDATE that widened to the whole review
    # would put one comment's id on three findings and every reaction after it would be
    # counted against the wrong defect.
    assert _cols(admin, "bbbbbbbbbbbb") == (None, None, None)


def test_a_fingerprint_from_ANOTHER_review_is_not_touched(admin, another_connection):
    # The fingerprint is stable across reviews BY DESIGN — that is what makes the dedupe
    # work — so an UPDATE keyed on the fingerprint alone would reach back into an earlier
    # review's rows and overwrite ids that belong to comments on a different pull request.
    _seed(admin, "react-old", ["dddddddddddd"])
    _seed(admin, "react-new", ["dddddddddddd"])
    conn = another_connection()
    try:
        assert record_finding_comment_ids(conn, "react-new", {"dddddddddddd": 6001}) == 1
        conn.commit()
        rows = admin.execute(
            "SELECT review_id, comment_id FROM findings WHERE fingerprint = %s "
            "ORDER BY review_id", ("dddddddddddd",)).fetchall()
        assert [(r[0], r[1]) for r in rows] == [("react-new", 6001), ("react-old", None)]
    finally:
        admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_only_the_findings_with_a_comment_are_waiting(admin, seeded):
    record_finding_comment_ids(seeded, "react-1", {"aaaaaaaaaaaa": 5001})
    seeded.commit()
    waiting = findings_awaiting_reaction(seeded, limit=10)
    assert [(repo, cid) for _seq, repo, cid in waiting] == [("acme/widgets", 5001)]


def test_the_waiting_filter_keys_on_the_column_the_INDEX_keys_on(admin, seeded):
    # 🔴 `reaction_up`, NOT `reaction_down`. The two are written together by
    # `record_finding_reaction`, so today either column returns the same rows — and a
    # filter reading the wrong one would stop using `findings_awaiting_reaction`'s
    # partial index the moment either is ever written alone. That is exactly what this
    # test writes: `reaction_down` by hand, `reaction_up` still NULL. The row is STILL
    # waiting, because nobody has recorded an up-count for it.
    record_finding_comment_ids(seeded, "react-1", {"aaaaaaaaaaaa": 5001})
    seeded.commit()
    admin.execute(
        "UPDATE findings SET reaction_down = 3 WHERE fingerprint = %s", ("aaaaaaaaaaaa",))
    waiting = findings_awaiting_reaction(seeded, limit=10)
    assert [cid for _seq, _repo, cid in waiting] == [5001]


def test_the_newest_finding_is_asked_about_first(admin, seeded):
    # NEWEST FIRST, and bounded — a reaction arrives soon after the comment far more
    # often than long after it, so a scan that started at the oldest row would spend its
    # slice on comments nobody is looking at any more. Asserted with a LIMIT smaller than
    # the backlog, because that is the only shape where the order decides anything.
    record_finding_comment_ids(
        seeded, "react-1",
        {"aaaaaaaaaaaa": 5001, "bbbbbbbbbbbb": 5002, "cccccccccccc": 5003})
    seeded.commit()
    assert [cid for _s, _r, cid in findings_awaiting_reaction(seeded, limit=2)] == \
        [5003, 5002]


def test_a_read_row_stops_waiting_and_zero_is_a_MEASUREMENT(admin, seeded):
    record_finding_comment_ids(seeded, "react-1", {"aaaaaaaaaaaa": 5001})
    seeded.commit()
    seq = findings_awaiting_reaction(seeded, limit=10)[0][0]
    record_finding_reaction(seeded, seq, comment_id=5001, up=0, down=0)
    seeded.commit()
    assert _cols(admin, "aaaaaaaaaaaa") == (5001, 0, 0)
    assert findings_awaiting_reaction(seeded, limit=10) == []


@pytest.mark.parametrize("up,down", [(None, 0), (0, None), (None, None)])
def test_an_unread_reaction_is_REFUSED_rather_than_written_as_zero(seeded, up, down):
    # The columns are nullable so "nobody has looked" and "somebody looked and found
    # nothing" are different rows. A caller that could not read must write NOTHING.
    #
    # 🔴 THE MESSAGE IS THE ASSERTION, and without it this test SURVIVED deleting the
    # guard it names. `int(None)` raises `TypeError` on its own, one line further down —
    # so `pytest.raises(TypeError)` passed either way and proved nothing. What the guard
    # actually buys is a refusal that says WHY, in a service whose journal is the only
    # place a caller's mistake surfaces.
    with pytest.raises(TypeError) as caught:
        record_finding_reaction(seeded, 1, comment_id=5001, up=up, down=down)
    assert "could not be read" in str(caught.value), str(caught.value)


def test_the_query_default_and_the_scan_slice_are_ONE_NUMBER():
    """🔴 THEY WERE TWO, AND THEY DISAGREED. `findings_awaiting_reaction` defaulted to
    200 while `thumbs.FINDING_SLICE` was 300 — the number derived from a measurement (50
    reviews an hour × 6.61 published findings per review) sat in one file and a stale
    hand-typed copy sat in the other, so a caller that omitted `limit` drained at two
    thirds of the designed rate and nothing said so.

    THE SAME DUPLICATION ALREADY EXISTED FOR THE REVIEW HALF — `SLICE = 50` beside
    `limit: int = 50` — and it was correct only by coincidence of nobody having edited
    either. CLAUDE.md: where the same derivation is written by hand in several places,
    the duplication IS the defect. Asserted as identity, not as a value: pinning the
    numbers here would be a third copy.
    """
    import inspect

    from diffox.service import records, thumbs

    for name, slice_name in (("findings_awaiting_reaction", "FINDING_SLICE"),
                             ("reviews_awaiting_reaction", "SLICE")):
        got = inspect.signature(getattr(records, name)).parameters["limit"].default
        assert got == getattr(thumbs, slice_name), name
