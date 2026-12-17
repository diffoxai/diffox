# tests/test_review.py
"""The changed-file set a review's coverage is counted over (`review._changed_files_in_pack`).

THE END-TO-END TESTS OF THE LENS PIPELINE THAT STOOD HERE WENT WITH IT on 2026-11-24 (step 6b-3 of the one-engine
removal): a published finding through the corridor, the ranker's floor, the shared cacheable block, the degenerate inputs.
The record the look's review is assembled into is tested in `tests/test_review_governance.py`.
"""
from diffox.models import ReviewInput


def test_changed_files_in_pack_unions_ranges_and_hunks_per_file():
    """`pack.changed_ranges` can be empty for ONE file while every other file's
    ranges are present — a hunk with no `+`/`-` line produces no `ChangedRange`
    (`context/diff.py::changed_ranges`). An all-or-nothing fallback ('use hunks only
    when changed_ranges is empty ACROSS THE WHOLE PACK') would have counted `a.py`
    correctly and silently dropped `b.py` from the denominator, because the pack as
    a whole is non-empty. The union must count both."""
    from diffox.models import ContextPack, Hunk, ChangedRange, GitContext
    from diffox.review import _changed_files_in_pack

    pack = ContextPack(
        review_input=ReviewInput(diff=""),
        hunks=[
            Hunk(file="a.py", old_start=1, old_lines=1, new_start=1, new_lines=2,
                 header="@@ -1,1 +1,2 @@", lines=["+x = 1"]),
            # b.py has a hunk but (by construction, standing in for the context-only
            # case `changed_ranges` cannot itself produce) NO entry in changed_ranges.
            Hunk(file="b.py", old_start=1, old_lines=1, new_start=1, new_lines=1,
                 header="@@ -1,1 +1,1 @@", lines=[" unchanged"]),
        ],
        changed_ranges=[ChangedRange(file="a.py", start_line=1, end_line=1)],
        changed_symbols=[],
        blast=[],
        git=GitContext(),
    )

    assert _changed_files_in_pack(pack) == ["a.py", "b.py"]


def test_a_fully_deleted_file_is_not_in_the_coverage_denominator():
    """Coverage counts files where an ANCHORED finding was possible, and there is nowhere
    to anchor in a file that no longer exists. Both sources still name it — `parse_diff`
    keeps the `--- a/<old>` path because `+++ /dev/null` is not one, and `changed_ranges`
    emits a clamped range for the `-` lines — so the denominator counted every deleted
    file as a file nobody looked at. A PR deleting 40 files and editing 10 reported
    10/50, an irreducible "zero attention" floor no engine change can close.

    Built from a REAL diff through `parse_diff`, not from hand-made `Hunk`s: the
    detection reads `new_lines == 0`, which is git's `+0,0` for a whole-file deletion,
    and a hand-made fixture would prove only that the author knows what they wrote.
    """
    from diffox.context.diff import changed_ranges, parse_diff
    from diffox.models import ContextPack, GitContext
    from diffox.review import _changed_files_in_pack

    hunks = parse_diff(
        "diff --git a/old.py b/old.py\ndeleted file mode 100644\n"
        "--- a/old.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-def gone():\n-    return 1\n"
        "diff --git a/kept.py b/kept.py\n--- a/kept.py\n+++ b/kept.py\n"
        "@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2\n"
    )
    # Sanity: both files really are named by the parse, or this passes vacuously.
    assert sorted({h.file for h in hunks}) == ["kept.py", "old.py"]
    assert sorted({cr.file for cr in changed_ranges(hunks)}) == ["kept.py", "old.py"]

    pack = ContextPack(review_input=ReviewInput(diff=""), hunks=hunks,
                       changed_ranges=changed_ranges(hunks), changed_symbols=[],
                       blast=[], git=GitContext())

    assert _changed_files_in_pack(pack) == ["kept.py"]


def test_a_hunk_with_no_path_does_not_inflate_the_denominator():
    """`parse_diff` builds `Hunk(file="")` when a hunk header arrives before any `+++`
    line. An empty path is a file that can never be covered, so counting it adds a
    permanent point of uncoverable denominator. The three sibling derivations,
    `harness/cli.py` and `harness/prepare.py` among them, all filter `if h.file`; this
    one did not."""
    from diffox.models import ChangedRange, ContextPack, GitContext, Hunk
    from diffox.review import _changed_files_in_pack

    pack = ContextPack(
        review_input=ReviewInput(diff=""),
        hunks=[Hunk(file="", old_start=1, old_lines=1, new_start=1, new_lines=1,
                    header="@@ -1,1 +1,1 @@", lines=["+x = 1"]),
               Hunk(file="a.py", old_start=1, old_lines=1, new_start=1, new_lines=1,
                    header="@@ -1,1 +1,1 @@", lines=["+x = 1"])],
        changed_ranges=[ChangedRange(file="a.py", start_line=1, end_line=1)],
        changed_symbols=[], blast=[], git=GitContext(),
    )

    assert _changed_files_in_pack(pack) == ["a.py"]
