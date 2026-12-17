"""A review that read only the commits after an earlier one says so, and its clean answer is "No new findings".

"NO FINDINGS" WAS SAID ABOUT A RANGE AS THOUGH IT WERE THE PULL REQUEST. From its second round a review reads
the commits pushed since the last published one, and a clean one closed with the heading a whole read earns.
Measured on this repository's own pull requests on 2026-10-11 (a description of the surface, not a score): of
19 that ended on a clean last round, 13 still had a finding from an earlier round whose lines nobody had
changed or resolved. The review was right about what it read and the heading claimed more.

ONE VALUE, THREE PLACES — `summary.read_since`, on `settings_held`'s pattern: the heading, the footer's
"reviewed" and the merge box's row each read the commit the review started after from the report, so none of
them can say "new" about a whole read or drop it from a partial one. ABSENT WHEN THE REVIEW READ THE WHOLE PULL
REQUEST, and absent is not guessed: the handler writes the key only when git says the range is exactly that
commit to this one.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n, summary

SINCE = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
HEAD = "05af8dc0e276d04396a9fb6f1b22aa0123456789"
_CLEAN = {"seconds": 1.0, "calls": 1, "cost_usd": 0.44,
          "funnel": {"lenses_run": 9, "raw_candidates": 2, "after_corridor": 0, "published": 0}}
_FINDING = {"message": "x", "severity": "WARNING",
            "location": {"path": "a.py", "range": {"start": {"line": 1}}}}


def _body(report: dict, *, code: str = "en", diagnostics=()) -> str:
    return summary.render(dict(report), len(diagnostics), diagnostics=list(diagnostics), lang=code, sha=HEAD)


def _opening(body: str) -> "tuple[str, str]":
    """The verdict's heading and the first sentence under it — the body opens with its machine stamps."""
    lines = body.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("### "))
    return lines[at], next(ln for ln in lines[at + 1:] if ln.strip())


def _footer(body: str) -> str:
    found = [ln for ln in body.splitlines() if ln.startswith("<sub>")]
    assert found, body
    return found[-1]


def test_a_clean_later_round_says_no_NEW_findings_and_says_where_it_started_in_words():
    for code in i18n.TABLES:
        body = _body({**_CLEAN, "since": SINCE}, code=code)
        heading, lead = _opening(body)
        assert heading == f"### 🟢 {i18n.t('s.no_new_findings_lead', code)}", (code, heading)
        assert lead == i18n.t("s.clean_since", code), (code, lead)
        # IN WORDS AND NOT AS A COMMIT: the range is the footer's to name, and it still does.
        assert SINCE[:7] not in lead and HEAD[:7] not in lead and "{" not in lead, (code, lead)
        assert i18n.t("x.reviewed_since", code, base=SINCE[:7], sha=HEAD[:7]) in _footer(body), (code, _footer(body))
    assert _opening(_body({**_CLEAN, "since": SINCE})) == (
        "### 🟢 No new findings", "Nothing in the changes since the last review needed a comment.")


def test_a_review_of_the_whole_pull_request_still_says_no_findings():
    """The control, and the half a first review depends on: no key, the heading every clean review had."""
    for code in i18n.TABLES:
        heading, lead = _opening(_body(_CLEAN, code=code))
        assert heading == f"### 🟢 {i18n.t('s.no_findings_lead', code)}", (code, heading)
        assert lead == i18n.t("s.clean", code), (code, lead)
        assert i18n.t("s.no_new_findings_lead", code) != i18n.t("s.no_findings_lead", code), code


@pytest.mark.parametrize("since", ["", "   ", None, 5, True, ["a1b2c3d"], {"sha": "a1b2c3d"}])
def test_a_key_that_is_not_a_commit_is_a_whole_read(since):
    """READ WITH `in` AND TYPE-CHECKED, `_held_count`'s rule: a report is a dict anything can have written,
    and "new" is a claim about a range somebody has to have named."""
    assert summary.read_since({"since": since}) is None
    body = _body({**_CLEAN, "since": since})
    assert _opening(body)[0] == "### 🟢 No findings", _opening(body)
    assert ".." not in _footer(body), _footer(body)


def test_read_since_answers_only_for_a_report_that_names_the_commit():
    assert summary.read_since({"since": SINCE}) == SINCE
    assert summary.read_since({}) is None and summary.read_since(None) is None


@pytest.mark.parametrize("unclean", [
    {"funnel": {"lenses_run": 0, "raw_candidates": 0, "after_corridor": 0, "published": 0}},
    {"funnel": {"published": 0}},  # no reading recorded; a lost verification stood here until 2026-11-25
    {"held_by_reactions": {"count": 2}},  # the customer's own hold (the band's left 2026-10-27, the quiet agents' 2026-11-06)
])
def test_since_never_turns_a_review_that_is_not_clean_into_one(unclean):
    """`verdict_head`'s order is unchanged: nothing read, no reading recorded, the settings held something — each still
    outranks the green heading, and none of them borrows its new words."""
    report = {**_CLEAN, **unclean, "since": SINCE}
    with_it, without = _body(report), _body({k: v for k, v in report.items() if k != "since"})
    assert not _opening(with_it)[0].startswith("### 🟢"), _opening(with_it)
    assert _opening(with_it)[0] == _opening(without)[0], (_opening(with_it), _opening(without))
    # NOTHING BUT THE FOOTER MAY DIFFER: the sentence under the heading is the footer itself since the held-finding lines
    # left the comment (2026-11-01), and that is the one line a range is meant to move.
    body_of = lambda text: [ln for ln in text.splitlines() if not ln.startswith("<sub>")]  # noqa: E731
    assert body_of(with_it) == body_of(without)
    assert _footer(with_it) != _footer(without), "POSITIVE CONTROL: the range reached the footer"
    assert "No new findings" not in with_it, with_it


def test_a_later_round_with_findings_keeps_its_heading_and_says_the_range_in_the_footer():
    for code in i18n.TABLES:
        partial = _body({**_CLEAN, "since": SINCE}, code=code, diagnostics=[_FINDING])
        whole = _body(_CLEAN, code=code, diagnostics=[_FINDING])
        # THE ROWS DECIDE THE HEADING, whatever was read.
        assert _opening(partial)[0] == _opening(whole)[0], (code, _opening(partial))
        said = i18n.t("x.reviewed_since", code, base=SINCE[:7], sha=HEAD[:7])
        assert said in _footer(partial), (code, said, _footer(partial))
        assert f"`{SINCE[:7]}..{HEAD[:7]}`" in said, (code, said)
        # AND THE CONTROL: a whole read names its one commit, as it always did.
        assert i18n.t("x.reviewed", code, sha=HEAD[:7]) in _footer(whole), (code, _footer(whole))
        assert f"{SINCE[:7]}.." not in whole, code


def test_the_range_is_one_code_span_and_cannot_be_broken_out_of():
    hostile = "a1b`c3d4e5f6"
    footer = _footer(_body({**_CLEAN, "since": hostile}))
    assert footer.count("`") % 2 == 0, footer
    assert "a1b`c3d" not in footer, footer
