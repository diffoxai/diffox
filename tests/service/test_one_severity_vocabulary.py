"""One severity vocabulary across both panels, read from one definition (plan 2, task 8b).

🔴 EVERY PRODUCTION REVIEW COUNTED 0 BLOCKING. `findings.severity` holds the ENGINE's word —
`records.finding_row` writes the capture's `finding.severity`, a `models.Severity` value, and
`capture_rows.json` (a real capture artifact) carries `low`, `high` and `medium` — while the
Reviews tab's pill (`console._REVIEW_COLUMNS`), the Findings tab's severity chips and filter,
the held row's pill and the published-findings count (`metrics.published_by_class`) compared the column to
`'blocking'` and `'minor'`. The tests stayed green because their fixtures seeded the words the
design uses, which no writer has ever stored: a fixture the author imagined, proving the
author's idea of the schema.

THE ONE DEFINITION is `comment/badges.py`: `severity_word` (moved there from `panel.py`) is the
customer's word for a stored severity, composed from `harness/report._RD_SEVERITY` and the
comment's own rule `is_blocking`, and `stored_severities` is that function run over what a writer
stores — which `records.SEVERITY_WHERE` turns into the SQL every count and filter reads.

THE THIRD WORD (2026-10-21): `INFO` is a suggestion on every arm, so the engine's `low` —
rdjson's `INFO` — is `suggestion`, not `minor`: the pill, the chip, the filter and the
category note count it apart from `medium`.

The positive control below is the real artifact through the real writer, never a hand-typed row.
"""
from __future__ import annotations

import re

import pytest

from diffox.comment import badges
from diffox.harness.report import _RD_SEVERITY
from diffox.models import Severity
from diffox.service import console as console_mod
from diffox.service import kit, records
from diffox.service import panel as panel_mod

pytestmark = pytest.mark.usefixtures("_database_gate")


# --- the word, the rule and the sets: no database -------------------------------------------

@pytest.mark.parametrize("stored, word", [
    (None, ""), ("", ""), ("bogus", ""), ("note", ""),
    ("critical", "blocking"), ("high", "blocking"), ("ERROR", "blocking"),
    ("medium", "minor"), ("low", "suggestion"), ("WARNING", "minor"), ("INFO", "suggestion"),
    ("blocking", "blocking"), ("minor", "minor"), ("suggestion", "suggestion"),
    # ANOTHER SPELLING OF ONE VALUE (fix round 1, M1), which the SQL must count the same way:
    ("HIGH", "blocking"), (" High ", "blocking"), ("error", "blocking"), ("Blocking", "blocking"),
    (" Low", "suggestion"),
    # and a spelling the SQL's `btrim` cannot match, which is therefore not drawn either
    ("high\n", ""), ("\thigh", ""),
])
def test_the_customer_s_word_for_every_severity_the_product_has_spelled(stored, word):
    """The engine's four words, rdjson's three, the customer's own three passing through — in any
    case, spaces trimmed — and `""` (no pill) for a value nothing maps, SARIF's `note` included: it
    is a word of the SARIF dialect, which no writer stores and `held_severity` does not read."""
    assert badges.severity_word(stored) == word


def test_both_consoles_read_the_one_word_function_and_panel_keeps_no_copy():
    assert panel_mod.severity_word is badges.severity_word
    # THE CONSOLE'S REBUILT PAGES DRAW A CLASS THROUGH THE CATALOGUE'S PILL (`kit.severity_pill`, premium panels S2),
    # which reads the badges' own function; the console keeps no word function of its own.
    assert kit.badges.severity_word is badges.severity_word
    assert getattr(console_mod, "severity_word", badges.severity_word) is badges.severity_word
    # THE COMPOSITION LEFT WITH THE FUNCTION: `panel` imported `held_severity` only to write the
    # mapping a second time.
    assert not hasattr(panel_mod, "held_severity")


def test_the_merge_box_label_follows_the_rule_rather_than_a_copy_of_it(monkeypatch):
    """`serious` in the merge box is the comment's `blocking`, counted in the badge's class word
    (`d.serious`, "critical" since 2026-10-23), and it counted `== "ERROR"` by hand. The positive control is today's answer; then a
    swapped rule must move it — a label keeping its own copy would not."""
    from diffox.service import comment as service_comment

    def label(severity):
        return service_comment.review_description(
            [{"severity": severity, "location": {"path": "src/a.py"}, "message": "x"}], {}, lang="en")

    assert service_comment.is_blocking is badges.is_blocking
    assert (label("ERROR"), label("WARNING")) == ("1 critical · 1 file", "1 warning · 1 file")
    monkeypatch.setattr(service_comment, "is_blocking", lambda severity: severity == "WARNING")
    assert (label("WARNING"), label("ERROR")) == ("1 critical · 1 file", "1 warning · 1 file")


def test_the_sql_sets_are_what_the_engine_s_table_says_and_every_stored_word_lands_in_one():
    """Stated from `harness/report._RD_SEVERITY` and `summary._SEVERITY_MARK` — the engine's table
    and the rdjson words the summary reads, not the code under test: what reaches `ERROR` reads
    `blocking`, what reaches `WARNING` `minor`, what reaches `INFO` `suggestion`, and each customer word
    stays in its own set so a row written in those words still counts. Keys are lower-case, as the SQL compares `lower(btrim(...))`."""
    from diffox.comment.summary import _SEVERITY_MARK

    blocking = set(badges.stored_severities("blocking"))
    minor = set(badges.stored_severities("minor"))
    suggestion = set(badges.stored_severities("suggestion"))
    engine_blocking = {sev.value for sev, rd in _RD_SEVERITY.items() if rd == "ERROR"}
    engine_minor = {sev.value for sev, rd in _RD_SEVERITY.items() if rd == "WARNING"}
    engine_suggestion = {sev.value for sev, rd in _RD_SEVERITY.items() if rd == "INFO"}
    rd_blocking = {mark.lower() for mark in _SEVERITY_MARK if mark == "ERROR"}
    rd_minor = {mark.lower() for mark in _SEVERITY_MARK if mark == "WARNING"}
    rd_suggestion = {mark.lower() for mark in _SEVERITY_MARK if mark == "INFO"}
    assert {"critical", "high"} <= engine_blocking and {"medium"} <= engine_minor and {"low"} <= engine_suggestion, \
        "the engine's table no longer says what this test was written against"
    assert (rd_blocking, rd_minor, rd_suggestion) == ({"error"}, {"warning"}, {"info"}), "the rdjson words moved"
    assert blocking == engine_blocking | rd_blocking | {"blocking"}
    assert minor == engine_minor | rd_minor | {"minor"}
    assert suggestion == engine_suggestion | rd_suggestion | {"suggestion"}
    # EVERY VALUE THE WRITER CAN STORE COUNTS UNDER ONE WORD: a severity added to the engine
    # without an rdjson mapping would otherwise be counted by no chip at all.
    assert {sev.value for sev in Severity} <= blocking | minor | suggestion
    assert not (blocking & minor or blocking & suggestion or minor & suggestion)


def test_a_stored_word_is_refused_as_a_filter_rather_than_narrowing_to_nothing():
    """`severity="high"` is how the records API was called before the words were translated; a
    set of nothing would answer 0 held findings, which reads exactly like an account holding
    none."""
    with pytest.raises(ValueError, match="high"):
        badges.stored_severities("high")
    assert badges.stored_severities("minor"), "positive control: a customer word is accepted"


def test_the_sql_names_exactly_the_stored_set_and_refuses_what_it_cannot_quote(monkeypatch):
    """`records.SEVERITY_WHERE` inlines the values as SQL literals (so `_REVIEW_COLUMNS` stays a
    parameterless fragment its four callers concatenate), which is safe only for values it has
    checked."""
    assert set(records.SEVERITY_WHERE) == set(badges.SEVERITY_WORDS)
    for word, sql in records.SEVERITY_WHERE.items():
        # THE COLUMN NORMALISED AS `badges.severity_key` NORMALISES WHAT THE PILL READS (M1).
        assert sql.startswith("lower(btrim(f.severity)) IN ("), sql
        assert re.findall(r"'([^']*)'", sql) == list(badges.stored_severities(word)), sql
    assert "'high'" in records.SEVERITY_WHERE["blocking"], "positive control: the engine's word is named"
    monkeypatch.setattr(records, "stored_severities", lambda word: ("o'hare",))
    with pytest.raises(ValueError):
        records._severity_sql("blocking")


# --- the page and the metric, over rows the real writer wrote -------------------------------
