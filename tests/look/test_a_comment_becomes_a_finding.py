"""A comment becomes the `Finding` every stage after the engine reads (`look/findings.to_finding`;
`lite/findings` until 2026-11-23).

The table of categories is written out here by hand, as the plan states it, and NOT read from `findings.CATEGORY_OF`:
a test that reads the table it checks agrees with any table. What IS read from the source is the measured schema's
own list of categories and severities, so a word the schema gains without a row here fails rather than reaching a
reader as a crash.
"""
from __future__ import annotations

import pytest

from diffox.finding_ids import finding_id as _finding_id
from diffox.look import findings, tools
from diffox.models import Category, Severity
from tests.look.review_fixtures import comment

#: The plan's table (Task 5): the lite category on the left, the `Category` it is filed under on the right.
TABLE = {
    "correctness": Category.CORRECTNESS, "documentation": Category.CORRECTNESS,
    "maintainability": Category.CORRECTNESS, "accessibility": Category.CORRECTNESS,
    "reliability": Category.SILENT_FAILURE, "security": Category.SECURITY, "performance": Category.PERFORMANCE,
    "api": Category.CROSS_FILE, "tests": Category.TEST_COVERAGE, "dependencies": Category.REGRESSION,
}

_ITEM = tools.SCHEMA["properties"]["comments"]["items"]["properties"]
FILE = "app/pay.py"
TEXT = "def pay(amount):\n    if amount < 0:\n        raise ValueError(amount)\n    return charge(amount)\n"


#: `FILE` added whole: the diff of a file that has a new version.
ADDED = (f"diff --git a/{FILE} b/{FILE}\nnew file mode 100644\n--- /dev/null\n+++ b/{FILE}\n@@ -0,0 +1,4 @@\n"
         + "".join("+" + line + "\n" for line in TEXT.splitlines()))


def unit(new: dict, base: "dict | None" = None, diff: str = "") -> dict:
    """A unit as `units.units_of` makes one, holding what `to_finding` quotes a comment from."""
    return {"file_context": new, "base_file_context": base or {}, "diff": diff}


def test_the_table_covers_exactly_the_categories_the_measured_schema_asks_for():
    assert set(TABLE) == set(_ITEM["category"]["enum"])
    assert len(TABLE) == 10, "POSITIVE CONTROL: the design names ten (E7)"


@pytest.mark.parametrize("category", sorted(TABLE))
def test_each_category_is_filed_by_the_table_and_names_itself_in_the_lens(category):
    got = findings.to_finding(comment(FILE, 2, "m", category=category), unit({FILE: TEXT}))
    assert got.category == TABLE[category]
    # The reader's label is lite's own word, never the `Category` it is filed under: four words share one.
    assert got.lens == "lite:" + category


@pytest.mark.parametrize("severity", ["high", "medium", "low"])
def test_severity_is_kept_one_to_one(severity):
    assert severity in _ITEM["severity"]["enum"]
    assert findings.to_finding(comment(FILE, 2, "m", severity=severity), unit({FILE: TEXT})).severity == Severity(severity)


def test_the_severities_are_the_schemas_and_no_more():
    assert set(_ITEM["severity"]["enum"]) == {"high", "medium", "low"}


def test_the_claim_is_the_message_with_no_scenario_and_no_fix():
    got = findings.to_finding(comment(FILE, 2, "A negative amount is refused only here."), unit({FILE: TEXT}))
    assert (got.claim, got.failure_scenario, got.fix) == ("A negative amount is refused only here.", "", None)
    assert got.file == FILE and got.line == 2


def test_the_anchor_quotes_the_lines_it_names_from_the_new_file():
    got = findings.to_finding(comment(FILE, 2, "m", end=3), unit({FILE: TEXT}))
    assert (got.anchor.start_line, got.anchor.end_line, got.anchor.method) == (2, 3, "exact")
    assert got.anchor.existing_code == "    if amount < 0:\n        raise ValueError(amount)"


def test_the_id_is_made_from_the_claim_and_the_quoted_lines():
    """The id `hunt.ensemble` makes for every finding, from what lite wrote — before anything appends to the claim
    (`fold.fold_across_files` does, and leaves the id as it came)."""
    got = findings.to_finding(comment(FILE, 4, "Charged twice."), unit({FILE: TEXT}))
    assert got.id == _finding_id(FILE, "Charged twice.", "    return charge(amount)")
    other = findings.to_finding(comment(FILE, 4, "Charged once."), unit({FILE: TEXT}))
    assert other.id != got.id, "POSITIVE CONTROL: the claim moves the id"


def test_a_comment_past_the_end_of_its_file_is_unanchored_not_a_crash():
    """Line 0 is the engine's own sentinel for "never positioned" (`harness/report._positioned`): the comment is
    filed at file level, never at a line GitHub would refuse, and the line the model gave stays on `line`. It is
    known by the first line of its file's diff, the only text the change gives for a line past the end."""
    lines = TEXT.count("\n")
    got = findings.to_finding(comment(FILE, lines + 1, "m", end=lines + 4), unit({FILE: TEXT}, diff=ADDED))
    assert (got.anchor.start_line, got.anchor.end_line, got.anchor.method) == (0, 0, "unanchored")
    assert got.anchor.existing_code == f"diff --git a/{FILE} b/{FILE}" and got.line == lines + 1
    last = findings.to_finding(comment(FILE, lines, "m"), unit({FILE: TEXT}, diff=ADDED))
    assert last.anchor.method == "exact" and last.anchor.start_line == lines, "POSITIVE CONTROL: the last line is in"


def test_a_span_that_runs_past_the_end_is_cut_at_the_last_line():
    lines = TEXT.count("\n")
    got = findings.to_finding(comment(FILE, lines - 1, "m", end=lines + 5), unit({FILE: TEXT}))
    assert (got.anchor.start_line, got.anchor.end_line, got.anchor.method) == (lines - 1, lines, "exact")
    assert got.anchor.existing_code == "        raise ValueError(amount)\n    return charge(amount)"


# --- A FILE WITH NO NEW VERSION IS STILL KNOWN BY SOMETHING (the final review's Important 1) -------------------------
# A deleted file, or one `prepare` did not collect, has no line to post on — and an empty quote is no fingerprint, so
# such a finding had no marker, no translation, no 👍/👎 and no hold. What it is known by instead, in order:

#: A deleted file whose diff shows no line of it: an elided deletion, the shape in which the old version is the only
#: text that has the lines the model named.
GONE = "gone.py"
OLD = "def refund(amount):\n    return charge(-amount)\n"
DELETED_ELIDED = f"diff --git a/{GONE} b/{GONE}\ndeleted file mode 100644\nindex 3b18e51..0000000\n"


def test_a_deleted_file_is_quoted_from_its_old_version():
    got = findings.to_finding(comment(GONE, 2, "m"), unit({FILE: TEXT}, {GONE: OLD}, DELETED_ELIDED))
    assert (got.anchor.start_line, got.anchor.end_line, got.anchor.method) == (0, 0, "unanchored")
    assert got.anchor.existing_code == "    return charge(-amount)"
    without = findings.to_finding(comment(GONE, 2, "m"), unit({FILE: TEXT}, {}, DELETED_ELIDED))
    assert without.anchor.existing_code == f"diff --git a/{GONE} b/{GONE}", (
        "POSITIVE CONTROL: without the old version the same comment is known by its diff's first line")


#: A file `prepare` did not collect (past the file cap): its diff is all the model was shown of it.
BIG = "src/big.py"
NOT_COLLECTED = (f"diff --git a/{BIG} b/{BIG}\nindex 1111111..2222222 100644\n--- a/{BIG}\n+++ b/{BIG}\n"
                 "@@ -10,3 +10,4 @@ def run():\n     setup()\n-    go()\n+    go(retries=3)\n+    report()\n"
                 "     teardown()\n")


def test_a_file_prepare_did_not_collect_is_quoted_from_the_lines_its_diff_shows():
    got = findings.to_finding(comment(BIG, 11, "m", end=12), unit({FILE: TEXT}, {}, NOT_COLLECTED))
    assert (got.anchor.start_line, got.anchor.method) == (0, "unanchored")
    assert got.anchor.existing_code == "    go(retries=3)\n    report()", "the new side of the span, as numbered"
    removed = findings.to_finding(comment(BIG, 50, "m"), unit({FILE: TEXT}, {}, NOT_COLLECTED))
    assert removed.anchor.existing_code == f"diff --git a/{BIG} b/{BIG}", "a line the diff does not show"


def test_a_line_only_the_old_side_shows_is_quoted_from_it():
    """A deleted file with no old version collected: its diff's removed lines, numbered as the old file was."""
    deleted = (f"diff --git a/{GONE} b/{GONE}\ndeleted file mode 100644\n--- a/{GONE}\n+++ /dev/null\n"
               "@@ -1,2 +0,0 @@\n-def refund(amount):\n--- a removed comment, not a header\n")
    got = findings.to_finding(comment(GONE, 2, "m"), unit({FILE: TEXT}, {}, deleted))
    assert got.anchor.existing_code == "-- a removed comment, not a header"


def test_a_binary_file_is_known_by_the_first_line_of_its_diff():
    png = "img/card.png"
    binary = (f"diff --git a/{png} b/{png}\nnew file mode 100644\nindex 0000000..f20a3aa\n"
              f"Binary files /dev/null and b/{png} differ\n")
    got = findings.to_finding(comment(png, 1, "m"), unit({FILE: TEXT}, {}, binary))
    assert got.anchor.existing_code == f"diff --git a/{png} b/{png}"
    assert got.id != findings.to_finding(comment(png, 1, "m"), unit({FILE: TEXT}, {}, "")).id, (
        "POSITIVE CONTROL: the identity text reaches the id as well")


def test_a_quote_of_blank_lines_is_passed_over_for_one_that_says_something():
    blank = "a\n\n\nb\n"
    got = findings.to_finding(comment(GONE, 2, "m", end=3), unit({FILE: TEXT}, {GONE: blank}, DELETED_ELIDED))
    assert got.anchor.existing_code == f"diff --git a/{GONE} b/{GONE}"


def test_lines_are_counted_as_git_counts_them():
    """A form feed is part of a line to git, not the end of one (`textlines.split_lines`): `str.splitlines` would put
    line 3 a line early."""
    text = "a\n\x0cb\nc\n"
    assert findings.to_finding(comment(FILE, 3, "m"), unit({FILE: text})).anchor.existing_code == "c"


@pytest.mark.parametrize("field, value", [("category", "style"), ("severity", "critical")])
def test_a_word_the_schema_does_not_have_is_refused_by_name(field, value):
    with pytest.raises(ValueError, match=repr(value)):
        findings.to_finding(dict(comment(FILE, 2, "m"), **{field: value}), unit({FILE: TEXT}))
