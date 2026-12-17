"""`records.findings_published_before` — what the summary's round recap is built from.

`None` and `{}` ARE TWO ANSWERS, and the difference is the repository's most expensive
defect class held off: `None` is "no earlier round ran" (the summary then says nothing
about rounds), `{}` is "earlier rounds ran and published nothing this round could repeat"
(it says every finding is new). A function that answered `{}` for both would print a
recap on every first review.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from tests.service.test_handler import _completed, seeded  # noqa: F401 - fixture, by name

pytestmark = pytest.mark.usefixtures("_database_gate")


def _review_at(conn, head, *, completed=True, pr=12):
    if completed and pr == 12:
        _completed(conn, head=head)
    else:
        conn.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
            "completed) VALUES (%s, 7, 'acme/widgets', %s, %s, '{}'::jsonb, %s)",
            (f"r-{pr}-{head}", pr, head, completed))
    return conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND pr = %s",
                        (head, pr)).fetchone()[0]


def _finding(conn, review_id, fingerprint, *, published=True):
    conn.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, category, lens, "
        "severity, published) VALUES (%s, %s, 'a.py', 1, 'c', 'c', 'error', %s)",
        (review_id, fingerprint, published))


def _before(conn, head="now"):
    return records.findings_published_before(conn, 7, "acme/widgets", 12, head)


def test_a_FIRST_round_is_None_and_not_an_empty_history(seeded):  # noqa: F811
    assert _before(seeded) is None


def test_the_review_AT_THIS_HEAD_is_not_an_earlier_round(seeded):  # noqa: F811
    """A re-review of the same head (`@diffoxai review`) is not the round before itself."""
    _finding(seeded, _review_at(seeded, "now"), "aaaaaaaaaaaa")
    assert _before(seeded) is None


def test_each_fingerprint_counts_the_EARLIER_HEADS_that_published_it(seeded):  # noqa: F811
    first, second = _review_at(seeded, "h1"), _review_at(seeded, "h2")
    _finding(seeded, first, "aaaaaaaaaaaa")
    _finding(seeded, second, "aaaaaaaaaaaa")
    _finding(seeded, second, "bbbbbbbbbbbb")

    assert _before(seeded) == {"aaaaaaaaaaaa": 2, "bbbbbbbbbbbb": 1}


def test_a_HELD_finding_is_not_one_a_reader_was_shown(seeded):  # noqa: F811
    _finding(seeded, _review_at(seeded, "h1"), "cccccccccccc", published=False)
    assert _before(seeded) == {}, "earlier rounds ran, and published nothing"


def test_a_round_that_did_not_COMPLETE_is_not_a_round(seeded):  # noqa: F811
    _finding(seeded, _review_at(seeded, "h1", completed=False), "dddddddddddd")
    assert _before(seeded) is None


def test_another_PULL_REQUESTS_rounds_are_not_this_ones(seeded):  # noqa: F811
    _finding(seeded, _review_at(seeded, "h1", pr=99), "eeeeeeeeeeee")
    assert _before(seeded) is None


def test_TWINS_in_one_earlier_round_are_one_round_and_not_two(seeded):  # noqa: F811
    """Two findings of one review can share a fingerprint — two `@Test` methods of one file,
    4.05% of stored reviews (`summary._render`). They are one ROUND, and a count of rows
    would report the finding as seen in a round that never happened."""
    first = _review_at(seeded, "h1")
    _finding(seeded, first, "ffffffffffff")
    _finding(seeded, first, "ffffffffffff")

    assert _before(seeded) == {"ffffffffffff": 1}
