"""The console's review page says what the pull request comment no longer does: how the review ran.

THE COMMENT LOST FOUR THINGS ON 2026-10-08: the coverage band, the funnel, the model-call count and a
question. The numbers are not gone — `reviews.funnel` and `reviews.usage` keep every one — and this card is where
a reader who wants them goes (the comment's "details" link names this page). It states what the record SAYS and
nothing it does not: a row appears only when its measurement was recorded (`CLAUDE.md`: a missing measurement is
`None`, never `0`), so a review from before a record shows fewer rows, never a row of zeros.

WHAT IT NEVER SHOWS: what the review cost us to run (no `dollars`, no per-stage dollars — the price the customer
paid and the time it took are in the page's head already) and any model's name.
"""
from __future__ import annotations

import json

import pytest

from diffox.harness import prepare
from diffox.service import panel, records

#: THE TWO NAMES A REVIEW LOOKS FOR, FROM THE ENGINE'S OWN LIST and never typed here: the rules rows below print
#: whichever file was read.
_FIRST_NAME, _SECOND_NAME = prepare._SPEC_FILES

#: The `review_for` row has 24 columns; the card reads three that this change appended (`funnel`, `usage->'coverage'`,
#: `usage->'corridor_failures'`) and three older ones. A test builds the row by position, so a test below holds the
#: positions to the real function over a real row.
_COLUMNS = 24

FUNNEL = {"sensitivity": "medium", "lenses_run": 14, "raw_candidates": 5, "after_corridor": 4,
          "context_delivery": {"files_delivered": ["a.py", "b.py"], "files_lost": ["c.py"], "files_partial": None}}
COVERAGE = {"files_in_diff": 4, "files_with_context": 4, "files_without_context": ["d.py"]}
STAGES = {"engine": {"dollars": 0.2, "calls": 20}, "translation": {"dollars": 0.1, "calls": 1},
          "titles": {"dollars": 0.01, "calls": 1}, "suggestions": {"dollars": 0.02, "calls": 9}}


def _row(*, funnel=None, coverage=None, corridor=None, stages=None, stages_partial=None, dead=None):
    """A `review_for` row with only the columns the card reads varied."""
    row = [None] * _COLUMNS
    row[13], row[18], row[19] = dead, stages, stages_partial
    row[21], row[22], row[23] = funnel, coverage, corridor
    return tuple(row)


def _full(**over):
    base = dict(funnel=FUNNEL, coverage=COVERAGE, corridor=[], stages=STAGES, stages_partial=None, dead=[])
    base.update(over)
    return _row(**base)


# ── the record, read ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_whole_record_gives_every_row():
    d = panel.review_details(_full(), agents=True)
    assert (d.agents_ran, d.agents_dead) == (14, 0)
    # THE FILES: 4 in the diff, 2 named unread — `d.py` never collected, `c.py` cut — so 2 were read.
    assert (d.files_read, d.files_total) == (2, 4)
    assert (d.calls, d.calls_whole) == (31, True)
    assert d.verified is True


def test_a_record_that_says_nothing_gives_no_row_and_no_zero():
    d = panel.review_details(_row(), agents=True)
    assert all(value is None for value in d), d


def test_a_row_built_before_the_columns_existed_still_reads_and_says_nothing():
    """The same defensive reading `_stages_of` has: a 14-column row is a test built by
    hand before the columns were appended, and a customer's old review is the same shape in spirit."""
    d = panel.review_details(tuple([None] * 14), agents=True)
    assert all(value is None for value in d), d


@pytest.mark.parametrize("bad", ["x", ["a"], 7, True, 0.5])
def test_a_funnel_coverage_stages_or_failure_record_of_any_shape_costs_the_page_nothing(bad):
    d = panel.review_details(_row(funnel=bad, coverage=bad, corridor=bad, stages=bad, stages_partial=bad, dead=bad), agents=True)
    assert d.agents_ran is None and d.files_read is None and d.calls is None, d
    # A LIST IS THE SHAPE THE ENGINE WRITES FOR A FAILURE RECORD, so a non-empty one counts its entries (as
    # `render_review_head` has always counted `dead`); anything that is no list at all says nothing.
    listed = isinstance(bad, list)
    assert d.agents_dead == (1 if listed else None) and d.verified == (False if listed else None), d


@pytest.mark.parametrize("ran", [None, True, -1, "14", 1.5])
def test_an_agent_count_that_is_no_count_is_not_a_count(ran):
    assert panel.review_details(_full(funnel={**FUNNEL, "lenses_run": ran}), agents=True).agents_ran is None
    assert panel.review_details(_full(funnel={**FUNNEL, "lenses_run": 0}), agents=True).agents_ran == 0, \
        "a review whose agents all failed to start ran zero — a measurement"


def test_the_dead_agents_are_counted_from_the_list_the_engine_wrote():
    dead = [["Security", "boom"], ["Concurrency", "boom"]]
    assert panel.review_details(_full(dead=dead), agents=True).agents_dead == 2
    assert panel.review_details(_full(dead=[]), agents=True).agents_dead == 0, "an empty list is the engine saying none died"
    assert panel.review_details(_full(dead=None), agents=True).agents_dead is None


def test_files_read_needs_both_halves_of_the_record_or_it_says_nothing():
    """`_files_unread` unions what `prepare` never collected with what the cut lost, and an absent half does not
    make a gap: it makes a smaller list. So a record missing either half is not drawn as "N of N"."""
    assert panel.review_details(_full(coverage={"files_in_diff": 4}), agents=True).files_read is None
    assert panel.review_details(_full(funnel={"sensitivity": "medium"}), agents=True).files_read is None
    assert panel.review_details(_full(coverage={**COVERAGE, "files_without_context": "d.py"}), agents=True).files_read is None
    assert panel.review_details(_full(funnel={**FUNNEL, "context_delivery": None}), agents=True).files_read is None
    assert panel.review_details(_full(coverage={**COVERAGE, "files_in_diff": None}), agents=True).files_read is None
    assert panel.review_details(_full(coverage={**COVERAGE, "files_in_diff": True}), agents=True).files_read is None
    assert panel.review_details(_full(coverage={**COVERAGE, "files_in_diff": 1}), agents=True).files_read is None, \
        "more files named unread than the diff has: the record contradicts itself, so nothing is claimed"


@pytest.mark.parametrize("lost", [5, "abc", [1, None], {"a": 1}, None, True])
def test_a_malformed_list_inside_the_delivery_record_says_nothing_and_never_raises(lost):
    """🔴 THE OUTER SHAPE WAS CHECKED AND THE INNER ONE WAS NOT (the final review of this change). `files_lost=5`
    raised `TypeError` out of `_files_unread` — a 500 on the review page — and `files_lost="abc"` invented three
    unread files, so the card said "0 of 4" over a record that said nothing of the kind. Anything but a list of file
    names is a half the record did not carry, and a record missing a half is not drawn as a reading."""
    record = _full(funnel={**FUNNEL, "context_delivery": {"files_delivered": ["a.py"], "files_lost": lost,
                                                          "files_partial": None}})
    d = panel.review_details(record, agents=True)
    assert d.files_read is None and d.files_total is None, d
    assert d.calls == 31, "and the rest of the card is where it was"


@pytest.mark.parametrize("named", [5, "abc", [1, None], {"a": 1}, None])
def test_a_malformed_collection_list_says_nothing_either(named):
    d = panel.review_details(_full(coverage={**COVERAGE, "files_without_context": named}), agents=True)
    assert d.files_read is None, d


def test_every_file_read_is_n_of_n():
    d = panel.review_details(_full(coverage={"files_in_diff": 3, "files_without_context": []},
                                   funnel={**FUNNEL, "context_delivery": {"files_delivered": ["a", "b", "c"],
                                                                          "files_lost": [], "files_partial": None}}), agents=True)
    assert (d.files_read, d.files_total) == (3, 3)


def test_model_calls_are_summed_over_the_stages_and_a_missing_count_makes_it_a_floor():
    assert panel.review_details(_full(), agents=True).calls == 31
    floor = panel.review_details(_full(stages={**STAGES, "summary": {"dollars": None, "calls": None}}), agents=True)
    assert (floor.calls, floor.calls_whole) == (31, False), "a stage that ran and was not counted is not zero calls"
    early = panel.review_details(_full(stages_partial=True), agents=True)
    assert (early.calls, early.calls_whole) == (31, False), "a bill that closed early is a floor"
    assert panel.review_details(_full(stages={"engine": {"dollars": 0.1, "calls": None}}), agents=True).calls is None
    assert panel.review_details(_full(stages={}), agents=True).calls is None
    only = panel.review_details(_full(stages={"engine": {"calls": True}, "titles": {"calls": -2}, "x": "y"}), agents=True)
    assert only.calls is None, "a bool, a negative and a non-dict are not counts"


def test_verification_is_completed_unfinished_or_unrecorded():
    assert panel.review_details(_full(corridor=[]), agents=True).verified is True
    assert panel.review_details(_full(corridor=[["K2", "boom"]]), agents=True).verified is False
    assert panel.review_details(_full(corridor=None), agents=True).verified is None
    assert panel.review_details(_full(corridor="none"), agents=True).verified is None


@pytest.mark.parametrize("funnel", [
    {"raw_candidates": 0, "after_corridor": 0},          # nothing reached verification: nothing was verified
    {"after_corridor": 4},                               # the corridor's input was never recorded
    {"raw_candidates": 5},                               # and neither was its output
    {"raw_candidates": 5, "after_corridor": None},
    {"raw_candidates": True, "after_corridor": 4}, {"raw_candidates": -1, "after_corridor": 0},
    {"raw_candidates": "5", "after_corridor": 4}, {"raw_candidates": 5, "after_corridor": True},
    {},
])
def test_an_empty_failure_list_is_not_proof_that_verification_ran(funnel):
    """🔴 "NO FAILURES RECORDED" IS NOT "IT RAN" (the product's own review of the release, 2026-10-08, and the
    final review of this change before it). `corridor_failures == []` read as "completed" over a corridor that
    never had a candidate, or whose input and output were never recorded — the conflation `CLAUDE.md` calls the
    most expensive defect class here: nothing wrong and the stage never ran, indistinguishable. Completed needs
    evidence the corridor had work and reported what it did."""
    d = panel.review_details(_full(funnel={**FUNNEL, "raw_candidates": None, "after_corridor": None, **funnel},
                                   corridor=[]), agents=True)
    assert d.verified is None, d


def test_a_corridor_that_killed_every_candidate_still_completed():
    """POSITIVE CONTROL for the test above: five candidates in, none out is a verification that did its job."""
    d = panel.review_details(_full(funnel={**FUNNEL, "raw_candidates": 5, "after_corridor": 0}, corridor=[]), agents=True)
    assert d.verified is True, d


def test_a_failure_is_said_even_when_nothing_else_about_the_funnel_is_recorded():
    """A verification that did not finish is a fact on its own: the failure list needs no evidence of work."""
    assert panel.review_details(_row(corridor=[["K2", "boom"]]), agents=True).verified is False


# ── the rules the review read ────────────────────────────────────────────────────────────────────────────────────
#
# 🔴 THE THREE SHAPES BELOW ARE REAL, read out of stored review records on 2026-10-12 (the runs' usage records,
# 113 records that carry the key): `spec_source: None, spec_rules: None` for a repository with no rules file (54),
# the second of the two names with an integer (35, one of them 30) and the first with an integer (24, one of them 16).


def _rules(funnel):
    d = panel.review_details(_row(funnel=funnel), agents=True)
    return d.rules_file, d.rules


def test_the_rules_file_and_how_many_rules_it_gave_are_read_from_the_record():
    assert _rules({"spec_source": _SECOND_NAME, "spec_rules": 30}) == (_SECOND_NAME, 30)
    assert _rules({"spec_source": _FIRST_NAME, "spec_rules": 16}) == (_FIRST_NAME, 16)
    # A FILE THAT GAVE NO RULE IS A ZERO THE RECORD STATES — the one zero this card prints, because it is the answer
    # to "why did my rules change nothing": the file was read and none of its sentences became a rule.
    assert _rules({"spec_source": _FIRST_NAME, "spec_rules": 0}) == (_FIRST_NAME, 0)


def test_a_review_that_looked_and_found_no_rules_file_says_so_and_a_record_without_the_answer_says_nothing():
    """`None` in the record is an ANSWER (the review looked, there was none); a record with no such key is from
    before the engine wrote it down. The first is `""`, the second `None` — a card that drew "not found" for both
    would tell every customer with an old review that they have no rules."""
    assert _rules({"spec_source": None, "spec_rules": None}) == ("", None)
    assert _rules({"sensitivity": "high"}) == (None, None)
    assert _rules(None) == (None, None)


@pytest.mark.parametrize("bad", [7, True, [_FIRST_NAME], {"a": 1}, 0.5, "", "   "])
def test_a_rules_file_that_is_not_a_name_is_not_named(bad):
    assert _rules({"spec_source": bad, "spec_rules": 3}) == (None, None)


@pytest.mark.parametrize("bad", ["3", -1, True, 2.5, [3], None])
def test_a_rule_count_that_is_no_count_is_not_a_count(bad):
    assert _rules({"spec_source": _FIRST_NAME, "spec_rules": bad}) == (_FIRST_NAME, None)


def test_a_count_without_a_file_is_not_printed():
    """Rules come out of a file. A count beside "no file" is a record contradicting itself, and the card says the
    half it can stand behind."""
    assert _rules({"spec_source": None, "spec_rules": 4}) == ("", None)


# ── the card, drawn ──────────────────────────────────────────────────────────────────────────────────────────────


# ── the positions are the real function's ────────────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("_database_gate")
def test_the_columns_this_card_reads_are_the_ones_review_for_returns(db):
    """A FIXTURE IS HELD TO THE ARTIFACT (`CLAUDE.md`): the tuple the tests above build by position is only as
    good as the positions. Over a real row written through the real columns, the real `review_for` gives the card
    the same answers."""
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (42, 'acme', 'allowed', 'en')")
    usage = {"coverage": COVERAGE, "corridor_failures": [], "lens_failures": [["Security", "boom"]],
             "stages": STAGES, "calls": 20}
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, usage, dollars, seconds, "
               "  completed, created_at) VALUES ('rd-1', 42, 'acme/api', 1, 'sha-1', %s::jsonb, %s::jsonb, 0.3, 10, "
               "  true, now())", (json.dumps(FUNNEL), json.dumps(usage)))
    review = records.review_for(db, 42, "rd-1")
    assert len(review) == _COLUMNS, "a column was added or removed: re-derive the positions this file builds by"
    d = panel.review_details(review, agents=True)
    assert (d.agents_ran, d.agents_dead) == (14, 1)
    assert (d.files_read, d.files_total) == (2, 4) and (d.calls, d.calls_whole) == (31, True) and d.verified is True


# ── the rules, drawn ─────────────────────────────────────────────────────────────────────────────────────────────
