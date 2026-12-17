"""One question, three answers that must agree: did the installation's own settings keep anything off the pull request?

The heading (`summary.verdict_head`, `_HELD_MARK` when yes), the merge-box label (`comment.review_description`) and the 👍
(`comment.nothing_to_say`, read by `handler._settle_reactions`) each read a different slice of the report. The heading
read the sensitivity's holds and the quiet agents'; the label and the thumb read the posted list, the dead agents and
the unfinished run — so on 2026-10-08, at Medium, ten pull requests were labelled `no findings` and thumbed beside a
comment that said, in blue, that the settings had held findings back. Two halves of one operation, derived from two
values (CLAUDE.md). `summary.settings_held` is the one value, and this file holds the three to it.

The report key is what the handler really writes: `held_by_reactions` (the customer's earlier 👎,
`handler._hold_declined_before`: `{count, earlier}`). `held_by_you`, the level's count, was written until 2026-10-27, and
`held_by_settings`, the quiet agents' hold, until the agents dial left on 2026-11-06; reports from before carry them, and
they are read as nothing."""
from __future__ import annotations

import inspect

import pytest

from diffox.comment import i18n
from diffox.comment import summary as comment_summary
from diffox.service.comment import nothing_to_say, review_description

_LANGS = tuple(i18n.TABLES)

#: A complete run that read the diff and raised candidates; whatever was posted is the caller's to say.
_FUNNEL = {"lenses_run": 14, "raw_candidates": 4, "after_corridor": 4, "published": 0}

#: Every shape the keys can take, by what it means. The expected count is `_HELD.get(name, 0)`: the sets are disjoint (a
#: sensitivity hold lives in the capture, a 👎's after the engine), so a review can have both.
_REPORTS = {
    "nothing held": {},
    "the sensitivity held two": {"held_by_you": 2},
    "a 👎 held one": {"held_by_reactions": {"count": 1}},
    "both held something": {"held_by_you": 2, "held_by_reactions": {"count": 1}},
    "a measured zero": {"held_by_you": 0},
    "a bool is not a count": {"held_by_you": True},
    "a string is not a count": {"held_by_you": "2"},
    "a negative is not a count": {"held_by_you": -1},
    "a 👎 record that is not a dict": {"held_by_reactions": "Nullability"},
    "a 👎 record whose count is a bool": {"held_by_reactions": {"count": True}},
    "a quiet agents' record, read as nothing since the dial left": {"held_by_settings": {"count": 1, "agents": ["Nullability"]}},
}
#: THE SENSITIVITY'S COUNT IS NOT READ SINCE 2026-10-27: the level left the product, so what the band held is the product's cut
#: and not the customer's (the one-setting design). A report that still carries it
#: is counted by its other holds alone.
_HELD = {"a 👎 held one": 1, "both held something": 1}


def _report(extra: dict) -> dict:
    return {"seconds": 30.0, "dollars": 0.5, "calls": 3, "by_stage": {}, "funnel": dict(_FUNNEL),
            "coverage": {"files_in_diff": 3, "files_with_context": 3, "files_without_context": []},
            "lens_failures": [], **extra}


@pytest.mark.parametrize("name", _REPORTS)
def test_settings_held_counts_only_real_counts(name):
    assert comment_summary.settings_held(_report(_REPORTS[name])) == _HELD.get(name, 0)


def test_settings_held_of_no_report_is_zero_and_never_raises():
    """`_label` may be handed `report=None` — an artifact `_read_usage` could not read — and a count nobody took
    is not a claim that anything was held."""
    assert comment_summary.settings_held(None) == 0
    assert comment_summary.settings_held({}) == 0


@pytest.mark.parametrize("name", _REPORTS)
def test_the_heading_the_thumb_and_the_label_answer_one_question(name):
    """The three, over every shape the report can take: the held heading (⚪) ⟺ not clean ⟺ a label that is not `no
    findings`. A mutation that makes any one of them read a different slice breaks a row here."""
    report = _report(_REPORTS[name])
    held = name in _HELD
    body = comment_summary.render(report, n_comments=0, lang="en")
    assert body.splitlines()[1].startswith("### ⚪ ") is held, body
    assert nothing_to_say([], report) is (not held)
    clean = i18n.t("d.no_findings", "en")
    label = review_description([], report, lang="en")
    assert (label == clean) is (not held), label


@pytest.mark.parametrize("lang", _LANGS)
def test_the_label_says_nothing_was_posted_and_counts_nothing_in_every_language(lang):
    """Said in the reader's language and short enough for the merge box (GitHub cuts a status at 140). Since 2026-11-01 the
    label names no count and no setting: what was held is not the customer's to read, so every count reads the one phrase."""
    for held in (1, 3, 40):
        label = review_description([], _report({"held_by_reactions": {"count": held}}), lang=lang)
        assert label != i18n.t("d.no_findings", lang), label
        assert label == i18n.t("d.none_posted", lang), label
        assert str(held) not in label and len(label) <= 140, label
    clean = review_description([], _report({}), lang=lang)
    assert clean == i18n.t("d.no_findings", lang), "POSITIVE CONTROL: a review that held nothing still reads clean"


def test_the_label_is_the_approved_turkish_and_english_sentence():
    """The two sentences a person chose, pinned as written: they use the heading's own words ("PR'a yazılan bulgu yok"),
    so the merge box and the comment speak alike, and the count and the setting are not in them."""
    tr = review_description([], _report({"held_by_reactions": {"count": 3}}), lang="tr")
    assert tr == "PR'a yazılan bulgu yok"
    one = review_description([], _report({"held_by_reactions": {"count": 1}}), lang="en")
    many = review_description([], _report({"held_by_reactions": {"count": 3}}), lang="en")
    assert one == many == "no findings posted"


def test_a_quiet_agents_record_is_no_hold_in_the_label_since_the_dial_left():
    label = review_description([], _report({"held_by_settings": {"count": 2, "agents": ["Nullability"]}}),
                               lang="en")
    assert label == i18n.t("d.no_findings", "en"), label
    held = review_description([], _report({"held_by_reactions": {"count": 2}}), lang="en")
    assert held == "no findings posted", "POSITIVE CONTROL: the hold that stays is in the label"


def test_what_was_posted_is_labelled_by_what_was_posted_and_the_held_count_changes_nothing():
    """The control on the other side: with findings on the pull request the label says what they are, held or not."""
    posted = [{"severity": "WARNING", "location": {"path": "a.py"}}]
    plain = review_description(posted, _report({}), lang="en")
    held = review_description(posted, _report({"held_by_you": 4}), lang="en")
    assert held == plain and "held" not in held, held


def test_diagnostics_nobody_read_are_never_clean_whatever_the_report_says():
    """`None` is not an empty list (`nothing_to_say`'s own rule), and a held count must not turn it into one."""
    assert nothing_to_say(None, _report({})) is False
    assert nothing_to_say(None, _report({"held_by_you": 2})) is False


def test_the_report_has_no_default():
    """A caller that does not hold the report cannot be handed "nothing was held"."""
    for fn in (nothing_to_say, review_description):
        parameter = inspect.signature(fn).parameters["report"]
        assert parameter.default is inspect.Parameter.empty, f"{fn.__name__} gives `report` a default"
