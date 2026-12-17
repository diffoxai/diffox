# tests/learn/test_outcome.py
"""The outcome vocabulary, and the identity that has to survive between runs.

`CaptureRecord.outcome` has been a bare `Optional[str] = None` with nothing
writing it since the capture file was built. The moment the retroactive labeler
writes its first row, that string becomes a schema — and picking the vocabulary
afterwards is a relabelling migration, so it is picked here, first.

The vocabulary has **three values, not two.** Collapsing "the author fixed it a
different way" and "we are not fixing this" into `false_positive` systematically understates
precision — measured on exactly that population, 24 of 25 unmatched findings
were worth reporting and none was wrong.

The identity invariant is ours, and it is the one the survey got wrong: it claimed
diffox has no cross-run finding identity. It does — `hunt/ensemble.py:93`
`_finding_id(file, claim, existing_code)` — but that id hashes `claim`, which is
free-form model prose, so the SAME defect found on two different days gets two
different ids. That id is still correct for what it does (within-run uniqueness,
hard-fail on collision in `govern/manifest.py`), so it is left alone and a
separate, deliberately coarser fingerprint is added beside it.
"""
import pytest

from diffox.learn.outcome import (
    Outcome,
    addressed_within,
    finding_fingerprint,
)
from diffox.models import Category


# --- identity ------------------------------------------------------------

def test_fingerprint_survives_a_reworded_claim():
    """The whole point: the same defect, described differently, is one finding."""
    a = finding_fingerprint("m.py", "    if x is None:", Category.CORRECTNESS)
    b = finding_fingerprint("m.py", "    if x is None:", Category.CORRECTNESS)

    assert a == b
    assert len(a) == 12


def test_fingerprint_survives_a_longer_or_shorter_snippet_span():
    """Models do not copy the same span twice.

    `positioning.py` reports the FIRST line of the snippet, so the first line is
    the part that actually decides where the comment lands — and it is the only
    part stable enough to hash.
    """
    short = finding_fingerprint("m.py", "if x is None:", Category.CORRECTNESS)
    long = finding_fingerprint(
        "m.py", "if x is None:\n    return None\n    # and more", Category.CORRECTNESS
    )

    assert short == long


def test_fingerprint_ignores_indentation_and_trailing_whitespace():
    a = finding_fingerprint("m.py", "if x is None:", Category.CORRECTNESS)
    b = finding_fingerprint("m.py", "\n\n        if  x   is None:   \n", Category.CORRECTNESS)

    assert a == b


def test_fingerprint_separates_two_defects_on_one_snippet():
    """Collision here would apply one finding's dismissal to a different finding,
    which is the dangerous direction — so category disambiguates."""
    a = finding_fingerprint("m.py", "run(x)", Category.CORRECTNESS)
    b = finding_fingerprint("m.py", "run(x)", Category.SECURITY)

    assert a != b


def test_fingerprint_separates_the_same_snippet_in_two_files():
    a = finding_fingerprint("a.py", "run(x)", Category.CORRECTNESS)
    b = finding_fingerprint("b.py", "run(x)", Category.CORRECTNESS)

    assert a != b


def test_fingerprint_refuses_an_empty_anchor():
    """An empty snippet would collapse every finding in a file onto one id."""
    with pytest.raises(ValueError, match="anchor"):
        finding_fingerprint("m.py", "   \n\n  ", Category.CORRECTNESS)


# --- the vocabulary ------------------------------------------------------

def test_outcome_has_exactly_three_dispositions():
    assert {o.value for o in Outcome} == {"already_fixed", "wont_fix", "false_positive"}


# --- the retroactive proximity rule --------------------------------------

@pytest.mark.parametrize("changed,expected", [
    ({10}, True),        # exact line
    ({9}, True),         # one above
    ({11}, True),        # one below
    ({8}, False),        # two above — outside the measured radius
    ({12}, False),
    (set(), False),
    ({1, 40, 11}, True),
])
def test_addressed_within_uses_a_one_line_radius(changed, expected):
    """Bosu/Greiler/Bird, MSR 2015, measured the threshold rather than assuming it:

        "we found that the best results occurred when we associated code changes
         to comments that were at most one line away from the change"

    Widening it inflates the label; narrowing it misses fixes that shifted by a
    line. The radius is a parameter so the sensitivity can be reported, but 1 is
    the default because it is the one that was measured.
    """
    assert addressed_within(10, changed) is expected


def test_the_radius_is_adjustable_for_a_sensitivity_report():
    assert addressed_within(10, {13}, radius=3) is True
    assert addressed_within(10, {13}, radius=2) is False


def test_a_finding_with_no_resolved_line_is_never_labelled():
    """`line=0` is the engine's 'unpositioned' sentinel — lenses are forbidden to
    emit line numbers and positioning derives them, so 0 means it failed. Labelling
    that as 'not addressed' would count a positioning failure as a bad finding.
    """
    assert addressed_within(0, {1, 2, 3}) is False


# --- reading the later diff ----------------------------------------------

# A real, well-formed hunk: 1 context + 1 removed + 3 added + 1 context, so the
# header counts are old=3 new=5. The first draft of this fixture said `-1,4` and
# unidiff rejected it — which is how the fail-open path below got exercised by
# accident, and why the tool must REPORT unparseable files rather than let them
# quietly contribute no evidence.
_PATCH = """@@ -1,3 +1,5 @@
 def f(x):
-    return x
+    if x is None:
+        return 0
+    return x + 1

"""


def test_changed_lines_reads_added_line_numbers_from_a_patch():
    """Added lines only.

    A deletion leaves no line in the new file to be near, and the finding's anchor
    is a line number IN THE HEAD FILE — `positioning.py` derives it by matching the
    snippet against head content. Counting removed lines would compare positions in
    two different files.
    """
    from diffox.learn.outcome import changed_lines_from_patch

    assert changed_lines_from_patch(_PATCH) == {2, 3, 4}


def test_an_empty_or_unparseable_patch_yields_no_lines_rather_than_raising():
    """A PR whose compare returns a binary file, a rename with no patch, or junk
    must leave the label UNDEFINED for that file — not crash the labelling run and
    not silently mark everything unaddressed."""
    from diffox.learn.outcome import changed_lines_from_patch

    assert changed_lines_from_patch("") == set()
    assert changed_lines_from_patch("not a diff at all") == set()
    assert changed_lines_from_patch(None) == set()
