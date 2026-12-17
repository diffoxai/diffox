# tests/comment/test_placement.py
"""Where GitHub will accept a comment, decided BEFORE the review is posted.

🔴 ONE BAD LINE LOSES THE WHOLE REVIEW. `POST /pulls/{n}/reviews` takes every inline
comment in one call and answers 422 for the batch if any of them names a line the diff
does not contain — so a single unplaceable finding would cost every other finding in the
same review. Placement is therefore decided here, and what cannot be placed falls back to
the summary comment rather than being dropped.

MEASURED (347 published findings over four arms): 346 are placeable, 99.7%. The other 0.3%
is what the fallback exists for.

WIDER THAN `changed_ranges`, deliberately: that function narrows to the lines a hunk
CHANGED, because K0 uses it to decide scope. GitHub accepts a comment anywhere inside a
hunk, context lines included, and this answers GitHub's question.
"""
from __future__ import annotations

from diffox.comment import placement
from diffox.context.diff import parse_diff

_DIFF = """diff --git a/app/pay.py b/app/pay.py
--- a/app/pay.py
+++ b/app/pay.py
@@ -10,4 +10,6 @@ def charge(amount):
 def charge(amount):
-    return max(amount, 0)
+    if amount < 0:
+        raise ValueError("negative")
+    return amount
 
 def refund(x):
"""


def _spans():
    return placement.spans_from_hunks(parse_diff(_DIFF))


def test_a_line_inside_a_hunk_is_placeable():
    got = placement.placement("app/pay.py", 12, 12, _spans())

    assert got == {"path": "app/pay.py", "line": 12, "side": "RIGHT"}


def test_a_line_outside_every_hunk_is_not():
    """A comment on a line the diff does not show is a 422 for the whole review."""
    assert placement.placement("app/pay.py", 900, 900, _spans()) is None


def test_a_file_the_diff_does_not_touch_is_not():
    assert placement.placement("other.py", 12, 12, _spans()) is None


def test_an_UNANCHORED_finding_is_not_placeable():
    """`positioning` returns start_line 0 when it cannot place a finding, and 0 is not a
    line. This is the shape that reaches here most often after a real anchor.

    🔴 AND `None` IS THE SHAPE THAT ACTUALLY ARRIVES. An unanchored finding is published
    with a path and NO range (`report._positioned` emits one deliberately), so
    `_finding_rows` sets `line` to `None` — and `start <= None` raises `TypeError`, which
    on this path would take the whole review down before a single comment was posted.
    The 0 case is caught by the span check anyway; the `None` case is what the guard is
    for, and only this assertion pins it.
    """
    assert placement.placement("app/pay.py", 0, 0, _spans()) is None
    assert placement.placement("app/pay.py", None, None, _spans()) is None
    assert placement.placement("app/pay.py", None, 12, _spans()) == {
        "path": "app/pay.py", "line": 12, "side": "RIGHT"}


def test_a_MULTI_LINE_anchor_asks_for_the_range():
    """The screenshot that started this work says "Comment on lines +63 to +68" — a range
    is what makes a comment about a block read as being about the block."""
    got = placement.placement("app/pay.py", 11, 13, _spans())

    assert got == {"path": "app/pay.py", "start_line": 11, "line": 13,
                   "start_side": "RIGHT", "side": "RIGHT"}


def test_a_range_whose_START_is_outside_the_hunk_collapses_to_one_line():
    """🔴 BOTH ENDS HAVE TO BE IN THE DIFF, and a half-placeable range is a 422 that costs
    every other comment in the review. Collapsing to the end line keeps the finding inline
    where it can be seen; refusing the whole thing would move a placeable finding into the
    summary for a reason the reader cannot see."""
    got = placement.placement("app/pay.py", 2, 12, _spans())

    assert got == {"path": "app/pay.py", "line": 12, "side": "RIGHT"}


def test_the_spans_are_WIDER_than_the_changed_lines():
    """Context lines inside a hunk are commentable, and `changed_ranges` excludes them —
    using the narrow set here would push placeable findings into the summary."""
    spans = _spans()

    assert spans["app/pay.py"], spans
    start, end = spans["app/pay.py"][0]
    assert start <= 10 and end >= 15, (start, end)


def test_a_range_may_not_SPAN_TWO_HUNKS():
    """🔴 THE 422 THIS MODULE EXISTS TO PREVENT, ONE LEVEL DOWN.

    `_inside` asked whether each end is inside ANY span. Two ends in two DIFFERENT hunks
    both answer yes, so the range was emitted — and GitHub refuses a comment range that
    crosses a hunk boundary with the same batch 422 as an unplaceable line, taking every
    other comment in the review with it.

    Measured before it was believed: lines 11 and 101 of a two-hunk diff produced
    `start_line: 11, line: 101`.

    The fix is the one the docstring already promised: both ends in the SAME hunk, or the
    range collapses to its end line.
    """
    two_hunks = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -10,3 +10,3 @@
 x
-y
+z
@@ -100,3 +100,3 @@
 p
-q
+r
"""
    spans = placement.spans_from_hunks(parse_diff(two_hunks))

    assert placement.placement("a.py", 11, 101, spans) == {
        "path": "a.py", "line": 101, "side": "RIGHT"}
    # AND A RANGE INSIDE ONE HUNK STILL ASKS FOR THE RANGE — the positive control, or
    # collapsing everything would pass this test and lose the feature.
    assert placement.placement("a.py", 100, 102, spans) == {
        "path": "a.py", "start_line": 100, "line": 102,
        "start_side": "RIGHT", "side": "RIGHT"}


def test_a_DELETION_ONLY_hunk_has_no_placeable_line():
    """🔴 A HUNK WITH NOTHING ON THE NEW SIDE, reported as one placeable line.

    `@@ -10,3 +10,0 @@` deletes three lines and adds none, so `new_lines` is 0 and the
    new side of that hunk is EMPTY. `new_start + max(new_lines - 1, 0)` collapsed to
    `new_start`, which named line 10 — a line the head file does not have there. GitHub
    answers 422 and takes the whole review batch with it, which is the outcome this
    module exists to prevent.

    Measured before it was believed.
    """
    deletion_only = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -10,3 +10,0 @@
-x
-y
-z
"""
    spans = placement.spans_from_hunks(parse_diff(deletion_only))

    assert spans.get("a.py", []) == [], spans
    assert placement.placement("a.py", 10, 10, spans) is None


# --- what a suggestion may be attached to -----------------------------------------
#
# 🔴 THE DEFECT THIS CLOSES. A ```suggestion``` block replaces THE LINES ITS COMMENT IS
# ANCHORED TO. `placement` is allowed to COLLAPSE a range to its end line — that is the
# right call for a comment, which stays visible either way — but a multi-line replacement
# attached to a collapsed anchor deletes one line and writes several, leaving the rest of
# the original slice in the file. Found by rendering one and reading it, not by a test.

def test_a_full_range_covers_the_lines_the_patch_replaces():
    where = placement.placement("a.py", 10, 12, {"a.py": [(8, 20)]})
    assert placement.covers(where, 10, 12) is True


def test_a_collapsed_range_does_not_cover_them():
    # Two hunks: the ends are both in the diff and NOT in the same hunk, so `placement`
    # collapses to the end line. The comment is still posted; the button is not.
    where = placement.placement("a.py", 10, 60, {"a.py": [(8, 20), (55, 70)]})
    assert "start_line" not in where
    assert placement.covers(where, 10, 60) is False


def test_a_single_line_finding_covers_itself():
    where = placement.placement("a.py", 12, 12, {"a.py": [(8, 20)]})
    assert placement.covers(where, 12, 12) is True


def test_a_placement_for_other_lines_does_not_cover_them():
    # Positive control against a function that answers True for anything with a range.
    where = placement.placement("a.py", 10, 12, {"a.py": [(8, 20)]})
    assert placement.covers(where, 9, 12) is False
    assert placement.covers(where, 10, 13) is False
