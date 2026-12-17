"""The summary's pure gate: what settles a change's ledger and whether a change is summarised (P2 plan, Task 5).

No database and no `service` extra: `diary_summary` is stdlib and `diary` only, and this file imports nothing else of the service
package. Every expected value is derived from the constants the code reads, never copied from them.
"""
import itertools

import pytest

from diffox.service import diary
from diffox.service import diary_summary as ds
from diffox.service.diary_summary import Call, Decision, Facts, decide, settled


def _c(outcome, attempt, reason=None):
    return Call(attempt=attempt, outcome=outcome, reason=reason)


@pytest.mark.parametrize("calls, expected", [
    ([], False),
    ([_c("invalid", 1, "words")], False),
    ([_c("invalid", 1, "words"), _c("invalid", 2, "language")], True),
    ([_c("ok", 1)], True),
    ([_c("skipped", 0, "automatic")], True),
    ([_c("refused", 1, "refusal")], True),
    ([_c("error", -1, "ReadTimeout")], False),
    ([_c("error", -1, "ReadTimeout"), _c("skipped", 0, "no_patch")], True),
    ([_c("error", -1, "ReadTimeout"), _c("invalid", 1, "words")], False),
])
def test_settled_table(calls, expected):
    assert settled(calls) is expected


def test_the_calls_that_settle_a_change_are_the_models_calls_the_diary_allows():
    """The second `invalid` settles because `diary.SUMMARY_CALLS` says two; the table above is read at two, so a change to the
    constant must be answered here and not by a silent pass."""
    invalids = [_c("invalid", n, "words") for n in range(1, diary.SUMMARY_CALLS + 1)]
    assert settled(invalids[:-1]) is False
    assert settled(invalids) is True
    # the error row is no call: it never counts toward the limit
    assert settled(invalids[:-1] + [_c("error", -1, "X")]) is False


def _facts(**over):
    base = dict(status="allowed", reviews_off=False, backfill_in_repository=0, backfill_in_installation=0)
    base.update(over)
    return Facts(**base)


def _why(facts, *, source="live", automatic=False):
    d = decide(facts, source=source, automatic=automatic)
    assert d.summarise is (d.reason is None)
    return d.reason


def test_decide_names_each_reason_the_gate_owns_and_the_job_owns_the_other_two():
    cases = {
        "automatic": _why(_facts(), automatic=True),
        "not_installed": _why(_facts(status=None)),
        "pending": _why(_facts(status="pending")),
        "blocked": _why(_facts(status="blocked")),
        "reviews_off": _why(_facts(reviews_off=True)),
        "ceiling_repository": _why(_facts(backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY), source="backfill"),
        "ceiling_installation": _why(_facts(backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION),
                                     source="backfill"),
    }
    assert tuple(cases) == ds.SKIP_REASONS[:7]
    assert all(cases[reason] == reason for reason in cases)
    assert ds.SKIP_REASONS[7:] == ("no_files", "no_patch")  # the job's, written after the read: `decide` never returns them
    assert _why(_facts()) is None and decide(_facts(), source="live", automatic=False) == Decision(True, None)


@pytest.mark.parametrize("status", ["suspended", "", "ALLOWED", "paused", "future-status"])
def test_a_status_outside_the_three_reads_blocked(status):
    assert _why(_facts(status=status)) == "blocked"


def test_with_every_later_reason_also_on_the_earliest_one_wins():
    """Precedence is the tuple's order: each reason is switched on with every later one also on, and the earliest wins."""
    def facts_for(reasons):
        return _facts(
            status={"not_installed": None, "pending": "pending", "blocked": "blocked"}.get(
                next((r for r in ("not_installed", "pending", "blocked") if r in reasons), None), "allowed"),
            reviews_off="reviews_off" in reasons,
            backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY if "ceiling_repository" in reasons else 0,
            backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION if "ceiling_installation" in reasons else 0,
        )

    order = ds.SKIP_REASONS[:7]
    for start in range(len(order)):
        on = order[start:]
        got = _why(facts_for(on), source="backfill", automatic="automatic" in on)
        # the three status reasons are one field, so among them the first of the tuple that is on is the status given
        assert got == order[start], (on, got)


def test_a_bot_in_a_switched_off_repository_is_automatic_and_not_reviews_off():
    assert _why(_facts(reviews_off=True), automatic=True) == "automatic"
    assert _why(_facts(reviews_off=True), automatic=False) == "reviews_off"  # the positive control: same facts, not a bot


def test_the_live_source_ignores_both_ceilings():
    full = _facts(backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY * 10,
                  backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION * 10)
    assert _why(full, source="live") is None
    assert _why(full, source="backfill") == "ceiling_repository"  # control: the same counts do stop a backfill


def test_the_repository_ceiling_is_exclusive_at_its_limit():
    below = _facts(backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY - 1)
    at = _facts(backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY)
    assert _why(below, source="backfill") is None
    assert _why(at, source="backfill") == "ceiling_repository"


def test_the_installation_ceiling_is_exclusive_at_its_limit():
    below = _facts(backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION - 1)
    at = _facts(backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION)
    assert _why(below, source="backfill") is None
    assert _why(at, source="backfill") == "ceiling_installation"


def test_the_repository_ceiling_is_read_before_the_installation_one():
    both = _facts(backfill_in_repository=diary.SUMMARY_CEILING_PER_REPOSITORY,
                  backfill_in_installation=diary.SUMMARY_CEILING_PER_INSTALLATION)
    assert _why(both, source="backfill") == "ceiling_repository"


def test_every_reason_decide_returns_is_one_the_ledger_vocabulary_names():
    returned = set()
    for status, off, rep, inst, source, auto in itertools.product(
            (None, "pending", "blocked", "allowed", "x"), (False, True),
            (0, diary.SUMMARY_CEILING_PER_REPOSITORY), (0, diary.SUMMARY_CEILING_PER_INSTALLATION),
            ("live", "backfill"), (False, True)):
        returned.add(_why(Facts(status, off, rep, inst), source=source, automatic=auto))
    assert returned - {None} == set(ds.SKIP_REASONS[:7])  # all seven are reachable, and no eighth exists
