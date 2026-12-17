"""`records.earlier_round_ran` — whether this pull request has a round before the head under review.

ONE DERIVATION FOR TWO READERS: `findings_published_before` answers `None` for a first round by this same
question, and the change line asks it before the reader stage starts. Written twice they would be two sets.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.test_handler import _completed, seeded  # noqa: F401

pytestmark = pytest.mark.usefixtures("_database_gate")

#: The seeded pull request, as `test_the_rounds_before_are_read_from_the_record._before` names it.
_INSTALLATION, _REPO, _PR = 7, "acme/widgets", 12


def test_a_pull_request_with_no_completed_round_has_none(seeded):  # noqa: F811
    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is False


def test_a_completed_round_on_another_head_is_one(seeded):  # noqa: F811
    _completed(seeded, head="an-earlier-head")

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is True


def test_the_head_under_review_is_not_the_round_before_itself(seeded):  # noqa: F811
    _completed(seeded, head="the-head-now")

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is False


def test_a_review_on_another_head_that_did_not_complete_is_not_a_round(seeded):  # noqa: F811
    """The row is the one `_completed` writes with `completed = false`: queued, or died before it ran."""
    seeded.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
        "VALUES ('did-not-run', %s, %s, %s, 'a-head-that-died', '{}', false)",
        (_INSTALLATION, _REPO, _PR))

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is False


# --- a round that RAN is not a round that PUBLISHED (`published_only=True`, the change line's question) ----------

def _ended(conn, *, head: str, ending: str) -> None:
    """A completed review on `head` that published nothing, written by the ending's REAL writer the way
    `test_handler`'s incremental-base test and `test_publish_command` build one: `record_abandoned` for a head
    that moved while the engine ran, `settle(..., "already_paid")` for a paid run that was given up."""
    _completed(conn, head=head)
    review_id = review_id_for_delivery(_ReviewKey(installation_id=_INSTALLATION, repo=_REPO, pr=_PR, head_sha=head))
    if ending == "abandoned":
        records.record_abandoned(conn, review_id, overtaken_by="a-newer-head")
    else:
        records.settle(conn, review_id, ending)


@pytest.mark.parametrize("ending", ["abandoned", "already_paid"])
def test_a_round_that_ran_and_published_nothing_is_a_round_only_to_the_reader_who_counts_runs(seeded, ending):  # noqa: F811
    """Both endings keep `completed = true` (`records.PUBLISHED_ENDING`). The recap's reader asks whether a round
    RAN and gets yes; the change line asks whether a round PUBLISHED, because an abandoned review showed nobody a
    line that the next one could be repeating."""
    _ended(seeded, head="an-earlier-head", ending=ending)

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is True
    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now", published_only=True) is False


def test_a_published_round_is_a_round_to_both_readers(seeded):  # noqa: F811
    """The positive control of the test above: a filter that refused every row would pass it."""
    _completed(seeded, head="an-earlier-head")

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now") is True
    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now", published_only=True) is True


def test_a_published_round_beside_an_abandoned_one_is_still_a_published_round(seeded):  # noqa: F811
    """The filter is per row: one abandoned head does not hide the published one beside it."""
    _completed(seeded, head="a-published-head")
    _ended(seeded, head="an-abandoned-head", ending="abandoned")

    assert records.earlier_round_ran(seeded, _INSTALLATION, _REPO, _PR, "the-head-now", published_only=True) is True
