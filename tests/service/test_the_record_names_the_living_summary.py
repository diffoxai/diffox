"""Which comment is the pull request's summary, by the record — and one review at a time deciding it.

D1 OF 2026-10-12, REVERSED BY THE ONE-REVIEW-BLOCK DESIGN INSIDE `DIFFOX_ONE_BLOCK_REPOS` ONLY (spec 2026-10-20, B1 and
R5): a round published into a block names NO issue comment, so the record cannot name the summary there, and the block
is found from GitHub instead of from a column. Every row below is a round published the way every round was before the
switch, and its assertions stand. The rows of a block round — `living_comment` answering `None` for it, every other
reader of the published mark still reading it as published — are
`tests/service/test_a_moved_finding_keeps_its_reactions.py::test_a_round_published_into_a_block_is_published_to_every_reader_of_the_mark`;
the hold that keeps one review at a time is unchanged and is the last test here.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import records
from tests.service import test_handler as th

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytestmark = pytest.mark.usefixtures("_database_gate")

seeded = th.seeded


def _row(conn, review_id, head, *, comment_id=None, completed=True, posted=True, settled=None,
         upgrade=None, minutes_ago=0, pr=12, installation_id=7, repo="acme/widgets"):
    funnel = {}
    if posted:
        funnel["posted"] = True
    if settled is not None:
        funnel["settled"] = settled
    conn.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, upgrade, comment_id,"
        "                     completed, funnel, created_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp() - make_interval(mins => %s))",
        (review_id, installation_id, repo, pr, head, upgrade, comment_id, completed, json.dumps(funnel),
         minutes_ago))


def _living(conn, review_id="mine", pr=12):
    return records.living_comment(conn, installation_id=7, repo="acme/widgets", pr=pr, review_id=review_id)


def test_the_newest_published_round_names_it(seeded):
    _row(seeded, "r1", "a" * 40, comment_id=501, minutes_ago=30)
    _row(seeded, "r2", "b" * 40, comment_id=777, minutes_ago=10)
    _row(seeded, "mine", "c" * 40, comment_id=900, completed=False, posted=False)
    assert _living(seeded) == 777


def test_a_first_round_has_none(seeded):
    _row(seeded, "mine", "c" * 40, comment_id=900, completed=False, posted=False)
    assert _living(seeded) is None
    _row(seeded, "r1", "a" * 40, comment_id=501, minutes_ago=30)
    assert _living(seeded) == 501, "POSITIVE CONTROL: the same question finds a round once one has published"


@pytest.mark.parametrize("why, over", [
    ("its summary never went up", {"posted": False}),
    ("the engine never finished", {"completed": False}),
    ("it was abandoned for a newer commit", {"settled": "abandoned"}),
    ("it was given up after it was paid", {"settled": "already_paid"}),
    ("it names no comment", {"comment_id": None}),
])
def test_a_round_that_did_not_publish_names_nothing(seeded, why, over):
    _row(seeded, "r1", "a" * 40, **{"comment_id": 501, "minutes_ago": 30, **over})
    assert _living(seeded) is None, why
    _row(seeded, "r0", "9" * 40, comment_id=444, minutes_ago=60)
    assert _living(seeded) == 444, "POSITIVE CONTROL: a published round beside it is still found"


def test_this_reviews_own_row_is_not_its_living_comment(seeded):
    _row(seeded, "mine", "c" * 40, comment_id=900)
    assert _living(seeded) is None
    _row(seeded, "earlier", "a" * 40, comment_id=501, minutes_ago=30)
    assert _living(seeded) == 501, "and an earlier round beside it is found, the newer own row still left out"


def test_another_pull_request_is_another_page(seeded):
    _row(seeded, "r1", "a" * 40, comment_id=501, pr=13)
    assert _living(seeded) is None
    assert _living(seeded, pr=13) == 501


def test_the_review_a_command_bought_names_it_when_it_is_the_newest(seeded):
    _row(seeded, "own", "a" * 40, comment_id=501, minutes_ago=30)
    _row(seeded, "ultra", "a" * 40, comment_id=777, upgrade="ultra", minutes_ago=10)
    assert _living(seeded) == 777, "any review of the pull request, whichever product ran it"


def test_another_repository_and_another_installation_are_other_pages(seeded):
    seeded.execute("INSERT INTO installations (installation_id, account_login, status)"
                   " VALUES (8, 'other', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    _row(seeded, "elsewhere", "a" * 40, comment_id=601, repo="acme/gadgets")
    _row(seeded, "theirs", "a" * 40, comment_id=602, installation_id=8)
    assert _living(seeded) is None, "the same pull-request number somewhere else is not this pull request"
    assert records.living_comment(seeded, installation_id=7, repo="acme/gadgets", pr=12, review_id="mine") == 601
    assert records.living_comment(seeded, installation_id=8, repo="acme/widgets", pr=12, review_id="mine") == 602


def test_a_second_review_of_the_pull_request_waits_for_the_first(seeded, another_connection, monkeypatch):
    monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 300)
    other = another_connection()
    records.hold_pull_request(seeded, installation_id=7, repo="acme/widgets", pr=12)
    with pytest.raises(psycopg.errors.LockNotAvailable):
        records.hold_pull_request(other, installation_id=7, repo="acme/widgets", pr=12)
    other.rollback()
    records.hold_pull_request(other, installation_id=7, repo="acme/widgets", pr=13)   # another PR does not wait
    other.rollback()
    seeded.rollback()                                    # the first review's transaction ends
    records.hold_pull_request(other, installation_id=7, repo="acme/widgets", pr=12)   # and the hold is free
    other.rollback()
