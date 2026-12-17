"""Which reviews show the change line (C4, C6), and the reason each of the others is recorded with."""
from __future__ import annotations

import pytest

from diffox.comment import change_line
from diffox.comment import summary as comment_summary
from diffox.comment.summary import CHANGE_SENTENCE_MAX

_INTENT = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}


def _decide(intent=_INTENT, *, first_round=True, changed=200, why_not=None):
    return change_line.decide(intent, this=change_line.Round(why_not, first_round), changed=changed)


def test_a_first_review_of_a_real_change_shows_the_engines_sentence_and_type():
    got = _decide()

    assert (got.show, got.why_not) == (True, None)
    assert (got.sentence, got.kind) == (_INTENT["summary"], "feature")


def test_a_round_nobody_could_count_writes_its_own_and_a_later_round_writes_none():
    """The line stays on every round — CARRIED on a later one, which is `follow`'s business
    and the handler asks it first. What is left for `decide` is the sentence a round writes ITSELF: a round
    nobody could count may be a first one and writes it; a later round's would be the last push's, so it writes
    none and the record says there was no earlier line to carry."""
    unknown = _decide(first_round=None)
    assert (unknown.show, unknown.why_not, unknown.sentence) == (True, None, _INTENT["summary"])

    later = _decide(first_round=False)
    assert (later.show, later.why_not, later.sentence) == (False, "no_earlier_line", None)


def test_a_small_change_shows_nothing_and_an_unmeasured_one_is_not_small():
    assert _decide(changed=change_line.SMALL_CHANGE_LINES - 1).why_not == "small_change"
    assert _decide(changed=change_line.SMALL_CHANGE_LINES).show is True, "the control: at the line it shows"
    assert _decide(changed=None).show is True, "an absent count is not a count of zero"


def test_the_size_of_a_later_rounds_push_is_never_what_keeps_its_line_away():
    """THE SIZE RULE ASKS WHETHER THE PULL REQUEST IS SMALL ENOUGH FOR ITS TITLE TO SAY IT. On a later round
    `changed` is the last push's lines, which says nothing about the pull request, and a fix-up push is nearly
    always small. A later round is never recorded `small_change`: with nothing to carry it has no line for
    another reason, whatever the size of its push — and a large push does not earn it a sentence either."""
    for changed in (0, 1, change_line.SMALL_CHANGE_LINES - 1, change_line.SMALL_CHANGE_LINES, 5000, None):
        assert _decide(first_round=False, changed=changed).why_not == "no_earlier_line", changed


def test_a_round_nobody_could_count_is_asked_the_size_rule_as_a_first_round_is():
    for changed in (0, 1, change_line.SMALL_CHANGE_LINES - 1):
        assert _decide(first_round=None, changed=changed).why_not == "small_change", changed
        assert _decide(first_round=True, changed=changed).why_not == "small_change", "the control: a first round"
    assert _decide(first_round=None, changed=change_line.SMALL_CHANGE_LINES).show is True


def test_an_intent_that_was_not_recorded_is_said_so():
    for missing in (None, {}, {"change_type": "bugfix"}, {"summary": None, "change_type": "bugfix"},
                    {"summary": "   ", "change_type": "bugfix"}, "a string"):
        got = _decide(missing)
        assert (got.show, got.why_not) == (False, "not_recorded"), missing


#: Sentences that are something to Python and nothing on the page: the summary's own marker, which `md_text`
#: strips whole, and characters that have no glyph (`str.strip` keeps a zero-width space; a browser shows none).
_PRINTS_NOTHING = ["<!-- diffox:summary -->", "\u200b", "\u200b \u200b", "\ufeff\u2060", "\u00a0",
                   "<!-- diffox:summary --> \u200b"]
#: The controls: each has one thing a reader can see.
_PRINTS_SOMETHING = ["x", "x <!-- diffox:summary -->", "\u200bx", "# x", "<b>"]


@pytest.mark.parametrize("sentence", _PRINTS_NOTHING)
def test_a_sentence_that_prints_nothing_is_not_recorded_as_one(sentence):
    """`decide` said yes to these, the record said `shown: True`, and the renderer drew nothing — a record of a
    line nobody saw. The renderer's own test of emptiness is applied here, to what `md_text` leaves."""
    got = _decide({"summary": sentence, "change_type": "bugfix"})

    assert (got.show, got.why_not) == (False, "not_recorded")


@pytest.mark.parametrize("sentence", _PRINTS_NOTHING + _PRINTS_SOMETHING)
def test_the_decision_and_the_renderer_agree_on_what_prints(sentence):
    """ONE TEST OF EMPTINESS, TWO CALLERS (`summary.prints_nothing`). A sentence the decision shows is one the
    renderer draws, and the other way round — over the hollow sentences and over their controls, so neither side
    can agree with the other by refusing everything."""
    shown = _decide({"summary": sentence, "change_type": "bugfix"}).show
    drawn = bool(comment_summary._change_line({"type": "bugfix", "text": sentence}))

    assert shown is drawn, (sentence, shown, drawn)
    assert shown is (sentence in _PRINTS_SOMETHING)


def test_a_sentence_over_the_renderers_limit_is_refused_here_not_drawn_and_dropped_there():
    got = _decide({"summary": "a" * (CHANGE_SENTENCE_MAX + 1), "change_type": "bugfix"})

    assert (got.show, got.why_not) == (False, "too_long")


# --- which reason is recorded when more than one applies ---------------------------------------------------------

_TOO_LONG = {"summary": "a" * (CHANGE_SENTENCE_MAX + 1), "change_type": "bugfix"}
_SMALL = change_line.SMALL_CHANGE_LINES - 1


@pytest.mark.parametrize("intent,kwargs,why", [
    # The switch is asked about first: a switched-off review is recorded under the switch's name, whatever else.
    (None, {"why_not": "off"}, "off"),
    (_TOO_LONG, {"why_not": "turned_off"}, "turned_off"),
    (_INTENT, {"why_not": "board", "changed": _SMALL}, "board"),
    # Then the sentence: a review with no sentence has nothing a size could hold back.
    (None, {"changed": _SMALL}, "not_recorded"),
    (_TOO_LONG, {"changed": _SMALL}, "too_long"),
    # On a round nobody could count, the same order as on a first one.
    (None, {"first_round": None, "changed": _SMALL}, "not_recorded"),
    (_TOO_LONG, {"first_round": None, "changed": _SMALL}, "too_long"),
    (_INTENT, {"first_round": None, "changed": _SMALL}, "small_change"),
    # A later round has no sentence of its own, and that is said before its intent is looked at...
    (None, {"first_round": False, "changed": _SMALL}, "no_earlier_line"),
    (_TOO_LONG, {"first_round": False}, "no_earlier_line"),
    (_INTENT, {"first_round": False, "changed": _SMALL}, "no_earlier_line"),
    # ...and after the switch.
    (_INTENT, {"first_round": False, "why_not": "off"}, "off"),
])
def test_the_reason_recorded_is_the_first_that_applies_in_one_fixed_order(intent, kwargs, why):
    """The switch, a later round, `not_recorded`, `too_long`, the size — the order `decide` asks in, and the record is read by
    people counting reasons: reordered, the same reviews move from one count to another and no test said so. Each
    case is a review that fails TWO of the questions, so the reason it is recorded with is the order and nothing
    else."""
    got = _decide(intent, **kwargs)

    assert (got.show, got.why_not) == (False, why)


def test_each_of_the_paired_reasons_is_the_one_recorded_when_it_stands_alone():
    """The controls of the test above: each second reason of a pair is what the review is recorded with once the
    first is taken away, so the pairs really were two reasons and not one."""
    assert _decide(_TOO_LONG).why_not == "too_long"
    assert _decide(changed=_SMALL).why_not == "small_change"
    assert _decide(None).why_not == "not_recorded"
    for why_not in ("off", "turned_off", "board"):
        assert _decide(why_not=why_not).why_not == why_not


def test_changed_lines_counts_added_and_removed_and_not_the_file_headers():
    diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,3 @@\n context\n-x = 0\n+x = 1\n+y = 2\n")

    assert change_line.changed_lines(diff) == 3
    assert change_line.changed_lines("") == 0
    assert change_line.changed_lines(None) == 0


def _file(name, *hunk_lines):
    """One file's section of a unified diff, headers first, then a single hunk of exactly `hunk_lines`."""
    return (f"diff --git a/{name} b/{name}\nindex 1111111..2222222 100644\n--- a/{name}\n+++ b/{name}\n"
            f"@@ -1,{len(hunk_lines)} +1,{len(hunk_lines)} @@\n" + "".join(f"{line}\n" for line in hunk_lines))


def test_a_line_is_counted_by_where_it_stands_and_not_by_what_it_begins_with():
    """A removed SQL or Lua comment `-- a comment` is the diff line `--- a comment`, and an added `++x = 1` is
    `+++x = 1`: both begin like a file header and both are lines of the change."""
    diff = _file("q.sql", "--- a comment", "+++x = 1", " context")

    assert change_line.changed_lines(diff) == 2


def test_a_change_made_of_removed_sql_comments_is_not_a_small_one():
    """THE REVIEWER'S SCENARIO: 22 removed `-- …` lines were counted as 0 and the review was treated as small."""
    diff = _file("q.sql", *[f"--- note {n}" for n in range(22)])
    counted = change_line.changed_lines(diff)

    assert counted == 22
    assert counted >= change_line.SMALL_CHANGE_LINES, "the point of the scenario: 22 is not under the line"
    assert _decide(changed=counted).show is True
    assert _decide(changed=0).why_not == "small_change", "the control: the old count of 0 was a small change"


def test_the_second_files_headers_are_not_counted_and_its_hunk_is():
    diff = _file("a.py", "-x = 0", "+x = 1") + _file("b.py", "-y = 0", "+y = 1", "+y = 2")

    assert change_line.changed_lines(diff) == 5


def test_a_bare_patch_without_a_diff_git_line_counts_its_hunk_and_not_its_two_headers():
    diff = "--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n-a\n+b\n context\n"

    assert change_line.changed_lines(diff) == 2


def test_a_no_newline_marker_is_not_a_line_of_the_change():
    diff = _file("a.txt", "-old", "\\ No newline at end of file", "+new", "\\ No newline at end of file")

    assert change_line.changed_lines(diff) == 2


def test_sections_without_a_hunk_count_nothing():
    """A binary file and a pure rename carry no `@@`: whatever `---`-shaped text sits in their headers is not a
    line of the change, and the file after them still counts."""
    binary = "diff --git a/i.png b/i.png\nindex 1111111..2222222 100644\nBinary files a/i.png and b/i.png differ\n"
    rename = ("diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
              "--- a/old.py\n+++ b/new.py\n")

    assert change_line.changed_lines(binary) == 0
    assert change_line.changed_lines(rename) == 0
    assert change_line.changed_lines(binary + rename + _file("a.py", "-x", "+y")) == 2
