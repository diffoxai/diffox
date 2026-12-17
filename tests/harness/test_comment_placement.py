# tests/harness/test_comment_placement.py
"""A finding must be emitted at a line a reviewer can actually be shown.

reviewdog and GitHub place a comment only on a line the DIFF contains. A line that is
valid in the head file but falls in no hunk is dropped silently — the tool reports five
findings and the PR shows four, and no artifact records the difference. That is this
repo's most expensive defect class wearing the output layer's clothes.

MEASURED across four arms / 347 published findings: 346 placeable, one not. The one
is a MECHANISM, not noise, and it is what these tests pin:

    K0 validates the anchor's SPAN — `cr.start_line <= end and start <= cr.end_line` —
    while the renderers report its START. A multi-line snippet whose first line sits in
    a hunk's context and whose last line is the changed one passes scope and is then
    emitted at a line GitHub cannot accept.

NOT FIXED IN THE ENGINE. `line` is part of the frozen Martian contract and the
benchmark's judge renders `file:line` into its PROMPT, so moving it invalidates every
cached verdict — 27k paid judgements to recover 0.3% of comments. These tests keep
the behaviour honest and named instead, so an anchoring change that pushed 0.3%
toward 30% would arrive as a failure rather than as quietly missing comments.
"""
from __future__ import annotations

import json

from diffox.context.diff import changed_ranges, parse_diff
from diffox.harness.report import render
from diffox.models import (
    Anchor, Category, Finding, ReviewOutput, Severity,
)

_FILE = "svc.py"
# One hunk, new side starting at line 10. Lines 10-14 are what a comment may address.
_DIFF = (
    f"diff --git a/{_FILE} b/{_FILE}\n"
    f"--- a/{_FILE}\n"
    f"+++ b/{_FILE}\n"
    "@@ -10,3 +10,5 @@\n"
    " keep_one()\n"
    " keep_two()\n"
    "+added_three()\n"
    "+added_four()\n"
    " keep_five()\n"
)


def _out(anchor: Anchor) -> ReviewOutput:
    finding = Finding(
        file=_FILE, line=anchor.start_line, claim="c", failure_scenario="s",
        severity=Severity.HIGH, category=Category.CORRECTNESS, anchor=anchor,
        lens="correctness",
    )
    return ReviewOutput(findings=[finding], summary="1", risk_score=0.5)


def _rdjson_line(output: ReviewOutput) -> int:
    diagnostics = json.loads(render(output, "rdjson"))["diagnostics"]
    return diagnostics[0]["location"]["range"]["start"]["line"]


def test_the_renderer_reports_the_anchor_start_not_the_overlapping_end():
    """The mechanism, stated as an assertion so it cannot be rediscovered by
    surprise: a span that STARTS outside the diff is still emitted at that start."""
    output = _out(Anchor(existing_code="x", start_line=8, end_line=12, method="fuzzy"))

    assert _rdjson_line(output) == 8


def test_that_start_really_is_outside_the_diff_while_the_span_is_not():
    """Both halves of the mechanism, from the diff itself rather than by assertion.

    Without this the test above would pass for a diff where 8 happens to be legal,
    and would stop describing the defect the moment the fixture changed.
    """
    hunks = parse_diff(_DIFF)
    ranges = [(r.start_line, r.end_line) for r in changed_ranges(hunks)]
    hunk_span = (hunks[0].new_start,
                 hunks[0].new_start + hunks[0].new_lines - 1)

    assert hunk_span == (10, 14)
    # 8 is in no hunk, so GitHub cannot take a comment there...
    assert not (hunk_span[0] <= 8 <= hunk_span[1])
    # ...while the SPAN 8-12 overlaps a changed range, which is why K0 lets it past.
    assert any(a <= 12 and 8 <= b for a, b in ranges)


def test_an_anchor_inside_the_diff_is_placeable():
    """The 99.7% case, pinned so a fix for the above cannot break the normal path."""
    output = _out(Anchor(existing_code="x", start_line=12, end_line=12, method="exact"))
    hunks = parse_diff(_DIFF)
    span = (hunks[0].new_start, hunks[0].new_start + hunks[0].new_lines - 1)

    line = _rdjson_line(output)

    assert span[0] <= line <= span[1]


def test_an_unanchored_finding_carries_no_range_at_all():
    """Better no position than a wrong one: reviewdog falls back to a file-level
    comment, which is placeable, while line 0 is not a line."""
    output = _out(Anchor(existing_code="x", start_line=0, end_line=0, method="none"))

    location = json.loads(render(output, "rdjson"))["diagnostics"][0]["location"]

    assert "range" not in location
    assert location["path"] == _FILE


def test_sarif_agrees_with_rdjson_about_the_line():
    """Two formats, one position. A dashboard and a PR comment disagreeing about
    where a defect is would be worse than either being wrong alone."""
    output = _out(Anchor(existing_code="x", start_line=12, end_line=13, method="exact"))

    region = json.loads(render(output, "sarif"))["runs"][0]["results"][0][
        "locations"][0]["physicalLocation"]["region"]

    assert region["startLine"] == _rdjson_line(output) == 12
    assert region["endLine"] == 13
