"""The handler reads the earlier rounds and hands them to the publisher — and a failure to
read them costs the recap and never the review.

The query's half is `tests/service/test_the_rounds_before_are_read_from_the_record.py`.
This is the wire between the query and the renderer, which is where `inline_placed` once
went missing and took production down (`comment.post_review`'s docstring): each half
green, the join never run.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from tests.service.test_handler import _USAGE, _completed, _review, seeded  # noqa: F401

pytestmark = pytest.mark.usefixtures("_database_gate")


def _posting(seen: list):
    def post(*a, **k):
        seen.append(k)
        return 4242
    return post


def test_a_FIRST_round_hands_None(seeded, tmp_path, monkeypatch):  # noqa: F811
    seen: list = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_posting(seen))

    assert seen and "previous" in seen[0], seen
    assert seen[0]["previous"] is None


def test_an_EARLIER_round_hands_what_it_published(seeded, tmp_path, monkeypatch):  # noqa: F811
    _completed(seeded, head="an-earlier-head")
    rid = seeded.execute("SELECT review_id FROM reviews WHERE head_sha = 'an-earlier-head'"
                         ).fetchone()[0]
    seeded.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, "
        "published) VALUES (%s, 'feedfacecafe', 'a.py', 1, 'c', 'c', 'error', true)", (rid,))
    seen: list = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_posting(seen))

    assert seen[0]["previous"] == {"feedfacecafe": 1}, seen[0]["previous"]


def test_a_lookup_that_RAISES_costs_the_recap_and_not_the_review(
        seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "findings_published_before", boom)
    seen: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=_posting(seen))

    assert got == 4242, "the review was lost to a recap"
    assert seen[0]["previous"] is None
    assert "no round recap" in capsys.readouterr().err
    # THE SAVEPOINT HELD: the failed statement did not abort the review's transaction, so
    # the connection still answers.
    assert seeded.execute("SELECT 1").fetchone() == (1,)
