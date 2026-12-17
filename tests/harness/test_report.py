# tests/harness/test_report.py
"""Machine-readable output: reviewdog RDFormat and SARIF 2.1.0.

The engine has shipped exactly one output shape — the Martian JSON contract — which
is the shape of the benchmark that scores it and of nothing else. Every CI that would
actually consume a review speaks one of two other dialects, and reviewdog's design
decision is the reason to speak them rather than to build reporters: it separated the
linter from the reporting infrastructure, so a tool that emits RDFormat inherits
GitHub PR review, GitLab MR discussions, Bitbucket, Gerrit and local output without
writing a line of API code.

Three mappings below are decisions rather than transcriptions, and each has a test:

  UNANCHORED FINDINGS GET NO RANGE. `Anchor.start_line == 0` is the engine's word for
  "could not be positioned". Emitting line 0 — or falling back to `Finding.line`,
  which the positioning port exists precisely to distrust — would place a comment on
  code it is not about. RDFormat's `range` is optional, so the honest emission is a
  path with no range, which reporters render at file level.

  `fix` DOES NOT BECOME A SUGGESTION. `Finding.fix` is a unified diff;
  `Suggestion` is `{range, text}`, a replacement. The conversion is not free, and
  reviewdog's `github-pr-review` reporter renders suggestions as ONE-CLICK COMMITTABLE
  patches — so a wrong conversion does not produce bad output, it produces a wrong
  patch in someone's repository. The field stays empty until the conversion is built
  and tested, and this file pins that so it cannot be quietly "completed".

  SEVERITY COLLAPSES FOUR LEVELS INTO THREE. RDFormat has ERROR/WARNING/INFO and no
  fourth. critical and high both map to ERROR because both are things reviewdog's
  `-fail-level=error` should stop a merge for; medium is WARNING, low is INFO.
"""
from __future__ import annotations

import dataclasses
import json

from diffox.harness import report
from diffox.harness.report import (
    FORMATS,
    gate_exit_code,
    render,
    to_rdjson,
    to_rdjsonl,
    to_sarif,
)
from diffox.models import (
    Anchor,
    Category,
    Finding,
    ReviewOutput,
    Severity,
)


def _f(
    file="src/a.py",
    line=7,
    claim="Null deref on empty list",
    scenario="items=[] -> IndexError at line 7",
    sev=Severity.HIGH,
    lens="Nullability",
    anchor=Anchor(existing_code="x = items[0]", start_line=7, end_line=7, method="exact"),
    fix=None,
):
    return Finding(
        file=file,
        line=line,
        claim=claim,
        failure_scenario=scenario,
        severity=sev,
        category=Category.CORRECTNESS,
        lens=lens,
        anchor=anchor,
        fix=fix,
    )


def _out(findings):
    return ReviewOutput(findings=findings, summary="s", risk_score=0.5)


# --- RDFormat -------------------------------------------------------------------


def test_rdjson_carries_the_diagnostic_result_envelope():
    """rdjson is a `DiagnosticResult`, not a bare list — reviewdog reads `diagnostics`."""
    payload = json.loads(to_rdjson(_out([_f()])))
    assert payload["source"]["name"] == "diffox"
    assert len(payload["diagnostics"]) == 1


def test_both_report_formats_send_their_reader_to_an_address_a_stranger_can_open():
    """rdjson's `source.url` and SARIF's `informationUri` are where a reader of the report goes to learn what wrote it.
    Until 2026-11-18 both carried the address of the repository the product is developed in, which is private: a page
    that does not exist for anybody else. The address is the product's own site, not a repository path, in BOTH
    formats. POSITIVE CONTROL: each format really carries an address, so the comparison is not of two missing keys."""
    rd = json.loads(to_rdjson(_out([_f()])))["source"]["url"]
    sarif = json.loads(report.to_sarif(_out([_f()])))["runs"][0]["tool"]["driver"]["informationUri"]
    assert rd == sarif == report.TOOL_URL and rd.startswith("https://")
    assert "github.com" not in rd and "code-review" not in rd


def test_an_anchored_finding_carries_the_anchor_range_not_the_reported_line():
    """The anchor is derived from a verbatim snippet; `Finding.line` is the model's word."""
    anchor = Anchor(existing_code="x = items[0]", start_line=42, end_line=44, method="exact")
    diagnostic = json.loads(to_rdjson(_out([_f(line=7, anchor=anchor)])))["diagnostics"][0]
    location = diagnostic["location"]
    assert location["path"] == "src/a.py"
    assert location["range"]["start"]["line"] == 42
    assert location["range"]["end"]["line"] == 44


def test_an_unanchored_finding_gets_a_path_and_no_range():
    """The gate. A range here would point a reviewer at code the finding is not about."""
    unanchored = Anchor(existing_code="", start_line=0, end_line=0, method="unanchored")
    diagnostic = json.loads(to_rdjson(_out([_f(anchor=unanchored)])))["diagnostics"][0]
    assert diagnostic["location"]["path"] == "src/a.py"
    assert "range" not in diagnostic["location"]


def test_a_finding_with_no_anchor_at_all_also_gets_no_range():
    """v1 findings carry `anchor=None`; they must not fall back to `Finding.line`."""
    diagnostic = json.loads(to_rdjson(_out([_f(anchor=None)])))["diagnostics"][0]
    assert "range" not in diagnostic["location"]


def test_severity_collapses_to_the_three_rdformat_levels():
    findings = [
        _f(sev=Severity.CRITICAL),
        _f(sev=Severity.HIGH),
        _f(sev=Severity.MEDIUM),
        _f(sev=Severity.LOW),
    ]
    levels = [d["severity"] for d in json.loads(to_rdjson(_out(findings)))["diagnostics"]]
    assert levels == ["ERROR", "ERROR", "WARNING", "INFO"]


def test_the_message_carries_the_failure_scenario():
    """The judge reads `failure_scenario`; a reader who only gets `claim` gets less."""
    message = json.loads(to_rdjson(_out([_f()])))["diagnostics"][0]["message"]
    assert "Null deref on empty list" in message
    assert "items=[] -> IndexError at line 7" in message


def test_the_lens_is_the_diagnostic_code():
    diagnostic = json.loads(to_rdjson(_out([_f(lens="Nullability")])))["diagnostics"][0]
    assert diagnostic["code"]["value"] == "Nullability"


def test_the_diagnostic_code_is_the_lens_TITLE_when_the_finding_carries_one():
    """Several finder lenses share the key `correctness` (`models.Finding.lens_title`
    says why), and every service surface that names an agent is keyed by the TITLE
    (`comment/badges.AGENTS`). A code carrying the key named all of them as one agent — in
    the days the console had a switch per agent, a customer who ticked "Naming Agent"
    quieted nothing.
    """
    finding = dataclasses.replace(_f(lens="correctness"), lens_title="Convention")
    diagnostic = json.loads(to_rdjson(_out([finding])))["diagnostics"][0]
    assert diagnostic["code"]["value"] == "Convention"


def test_a_proposed_fix_does_not_become_a_committable_suggestion():
    """Pinned deliberately. See this module's docstring — the risk is a wrong patch."""
    patch = "--- a/src/a.py\n+++ b/src/a.py\n@@ -7 +7 @@\n-x = items[0]\n+x = items[0] if items else None\n"
    diagnostic = json.loads(to_rdjson(_out([_f(fix=patch)])))["diagnostics"][0]
    assert "suggestions" not in diagnostic


def test_rdjsonl_is_one_bare_diagnostic_per_line():
    """The `l` format drops the envelope; reviewdog reads a stream of Diagnostics."""
    lines = to_rdjsonl(_out([_f(), _f(file="src/b.py")])).splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert "diagnostics" not in first
    assert first["location"]["path"] == "src/a.py"


def test_an_empty_review_still_emits_a_valid_envelope():
    """A clean PR is a result, not an absence — a reporter must not read it as a crash."""
    payload = json.loads(to_rdjson(_out([])))
    assert payload["diagnostics"] == []
    assert to_rdjsonl(_out([])) == ""


# --- SARIF ----------------------------------------------------------------------


def test_sarif_declares_version_and_one_run():
    payload = json.loads(to_sarif(_out([_f()])))
    assert payload["version"] == "2.1.0"
    assert len(payload["runs"]) == 1
    assert payload["runs"][0]["tool"]["driver"]["name"] == "diffox"


def test_sarif_levels_use_the_sarif_vocabulary():
    findings = [_f(sev=Severity.CRITICAL), _f(sev=Severity.MEDIUM), _f(sev=Severity.LOW)]
    results = json.loads(to_sarif(_out(findings)))["runs"][0]["results"]
    assert [r["level"] for r in results] == ["error", "warning", "note"]


def test_sarif_omits_the_region_when_the_finding_is_unanchored():
    unanchored = Anchor(existing_code="", start_line=0, end_line=0, method="unanchored")
    result = json.loads(to_sarif(_out([_f(anchor=unanchored)])))["runs"][0]["results"][0]
    physical = result["locations"][0]["physicalLocation"]
    assert physical["artifactLocation"]["uri"] == "src/a.py"
    assert "region" not in physical


def test_a_discrepancy_publishes_the_span_it_contradicts():
    """The one piece of evidence in this engine that needs no model to check.

    `contradicted_by` is a VERBATIM span, required on every discrepancy finding
    (`hunt/ensemble.py` drops the finding without it) and verified by
    `verify/quote_gate.py` to exist in the diff or a supplied file. It is the reason
    the discrepancy class is mechanically checkable at all — and until now it reached
    no output at all, so a reader got the assertion without the proof.
    """
    finding = _f(claim="The docstring says the list is sorted")
    finding.contradicted_by = "return list(items)  # unsorted"
    message = json.loads(to_rdjson(_out([finding])))["diagnostics"][0]["message"]
    assert "return list(items)  # unsorted" in message


def test_a_contradicting_quote_cannot_become_a_heading():
    """FOUND IN A SCREENSHOT, and every assertion about this block was passing.

    The evidence is a VERBATIM line of the reader's own file, and it was inserted into a
    markdown comment raw. On this project's own pull request the quote was a YAML comment —
    `# Same value as the diagram step above: ...` — so GitHub rendered it as an `<h1>` in
    the middle of a finding, twice the size of the section heading above it, with the rest
    of the quote falling into an accidental indented code block beneath. The claim still
    read correctly; it just looked like a banner someone had shouted.

    Fenced UNCONDITIONALLY, not only when multi-line: `#`, `-`, `>` and `1.` all
    reinterpret a single line, and a fix that only covered multi-line quotes would have
    left the exact case that was reported.
    """
    for quote in ("# Same value as the diagram step above",
                  "- item", "> quoted", "1. first", "| cell |"):
        finding = _f(claim="The comment contradicts the code")
        finding.contradicted_by = quote
        message = json.loads(to_rdjson(_out([finding])))["diagnostics"][0]["message"]
        body = message.split("Quoted from the file, verbatim:\n", 1)[1]
        assert body.startswith("```"), (quote, body[:40])
        assert quote in body
        # NO LINE *OUTSIDE* A FENCE MAY OPEN A MARKDOWN BLOCK, which is the property the
        # reader actually cares about — checking only that the block starts with a fence
        # would pass while a short fence let the rest of the quote back out onto the page.
        # The first draft of this loop skipped fence LINES instead of tracking fence
        # STATE, so it failed on the quote it was written for.
        inside = False
        for line in message.split("\n"):
            if line.startswith("```"):
                inside = not inside
                continue
            if inside:
                continue
            assert not line.lstrip().startswith(("#", ">", "- ", "| ")), (quote, line)


def test_a_single_line_fix_is_fenced():
    """The other half of the quote fix, left out for a reason that has expired.

    `_fenced` covers the contradicting quote unconditionally because `#`, `-`, `>`,
    `1.` and `|` each reinterpret the line they start — and the reported case was a
    SINGLE line. `fix` went through `_fenced_if_multiline`, so a one-line fix
    beginning with any of them still rendered as a block in the middle of a finding.
    """
    for fix in ("# rename the flag to --strict", "- drop the branch",
                "> see the RFC", "1. rename it", "| a | b |"):
        message = json.loads(to_rdjson(_out([_f(fix=fix)])))["diagnostics"][0]["message"]
        body = message.split("Suggested fix:\n", 1)[1]
        assert body.startswith("```"), (fix, body[:40])
        assert fix in body
        # THE PROPERTY IS FENCE STATE, NOT FENCE PRESENCE. Skipping fence LINES
        # instead of tracking whether we are inside one is the mistake the quote
        # test above records making; a short fence would otherwise let the rest of
        # the text back out onto the page unnoticed.
        inside = False
        for line in message.split("\n"):
            if line.startswith("```"):
                inside = not inside
                continue
            if inside:
                continue
            assert not line.lstrip().startswith(("#", ">", "- ", "| ")), (fix, line)


def test_a_quote_containing_a_fence_gets_a_longer_one():
    """A quoted line may itself contain backticks — three of them would close the fence
    early and dump the rest of the evidence into the page as markdown."""
    finding = _f()
    finding.contradicted_by = "```\nnested\n```"
    message = json.loads(to_rdjson(_out([finding])))["diagnostics"][0]["message"]
    body = message.split("Quoted from the file, verbatim:\n", 1)[1]
    assert body.startswith("````"), body[:30]


def test_a_defect_message_is_unchanged_by_the_discrepancy_branch():
    """Pinned including the trailing marker (Task 3): every anchored finding carries one,
    so "unchanged" now means "unchanged apart from the invisible join key"."""
    f = _f()
    message = json.loads(to_rdjson(_out([f])))["diagnostics"][0]["message"]
    fingerprint = report._fingerprint12(f)
    assert message == (
        "Null deref on empty list\n\nitems=[] -> IndexError at line 7"
        f"\n\n<!-- diffox:f={fingerprint} -->"
    )


def test_the_martian_contract_does_not_gain_the_span():
    """Deliberate asymmetry. Every published number describes the Martian comment
    text, and widening it would change what the board's extractor splits — the exact
    mechanism that made `comment_grouping` score backwards."""
    finding = _f()
    finding.contradicted_by = "return list(items)  # unsorted"
    payload = json.loads(render(_out([finding]), "martian"))
    assert "unsorted" not in json.dumps(payload)


# --- format selection -----------------------------------------------------------


def test_the_default_format_is_still_the_martian_contract():
    """The regression guard. Every published number describes this stdout shape."""
    payload = json.loads(render(_out([_f()]), "martian"))
    assert set(payload) == {"comments", "summary", "risk_score"}


def test_every_advertised_format_renders():
    """A name in `--format`'s choices that no branch handles is a crash at the seam."""
    for name in FORMATS:
        assert isinstance(render(_out([_f()]), name), str)


# --- the merge gate -------------------------------------------------------------


def test_no_fail_level_never_gates():
    """reviewdog's default, and this CLI's: a reporter that blocks by surprise is worse
    than one that never blocks."""
    assert gate_exit_code(_out([_f(sev=Severity.CRITICAL)]), fail_level="none") == 0


def test_a_finding_at_the_threshold_gates():
    assert gate_exit_code(_out([_f(sev=Severity.HIGH)]), fail_level="error") == 3


def test_a_finding_below_the_threshold_does_not_gate():
    assert gate_exit_code(_out([_f(sev=Severity.MEDIUM)]), fail_level="error") == 0


def test_the_threshold_is_inclusive_downward():
    """`-fail-level=warning` means warning AND error, not warning only."""
    assert gate_exit_code(_out([_f(sev=Severity.CRITICAL)]), fail_level="warning") == 3
    assert gate_exit_code(_out([_f(sev=Severity.LOW)]), fail_level="warning") == 0


def test_the_gate_uses_exit_3_because_1_and_2_are_taken():
    """1 is "the review did not happen", 2 is "the review ran short". A gate hit is a
    third thing: the review succeeded and its content is the reason to stop."""
    assert gate_exit_code(_out([_f(sev=Severity.CRITICAL)]), fail_level="info") == 3


# ---- the remedy the engine already wrote, and where it may appear ----

def _finding_with_fix(fix="Read the key with `in`, not `.get(...) or default`."):
    return Finding(
        file="m.py", line=3, claim="absent key reads as a value",
        failure_scenario="a missing 'cost' prints $0.00",
        severity=Severity.HIGH, category=Category.CORRECTNESS, fix=fix,
        anchor=Anchor(start_line=3, end_line=3, existing_code="x = d.get('cost') or 0",
                      method="exact"),
    )


def test_the_machine_readable_message_carries_the_suggested_fix():
    """The engine produced "what to do about it" on every finding and no reader saw it.

    MEASURED on a real capture: 16 of 16 findings carried a `fix`, all prose, averaging
    162 characters. A reader given a claim and a failure scenario still had to work out
    the remedy the finder had already written down.
    """
    out = json.loads(render(_out([_finding_with_fix()]), "rdjson"))
    message = out["diagnostics"][0]["message"]

    assert "Suggested fix:" in message
    assert "Read the key with `in`" in message
    # Labelled, not appended bare: without a header it reads as more of the same argument.
    assert message.index("Suggested fix:") > message.index("absent key reads as a value")


def test_a_finding_without_a_fix_gains_no_empty_section():
    for empty in (None, "", "   "):
        out = json.loads(render(_out([_finding_with_fix(fix=empty)]), "rdjson"))
        assert "Suggested fix" not in out["diagnostics"][0]["message"], repr(empty)


def test_every_machine_readable_format_carries_it():
    """`rdjson`, `rdjsonl` and `sarif` all render through `_message`."""
    findings = [_finding_with_fix()]

    assert "Suggested fix:" in render(_out(findings), "rdjson")
    assert "Suggested fix:" in render(_out(findings), "rdjsonl")
    assert "Suggested fix:" in render(_out(findings), "sarif")


def test_the_MARTIAN_comment_text_is_unchanged():
    """THE FROZEN CONTRACT, and the whole reason the split is safe.

    Every published number describes the Martian comment text, and the board's extractor
    splits a comment into parts — the mechanism that once made `comment_grouping` score
    backwards. Enriching the daily-use comment must not touch the benchmark's, or the
    two goals start fighting: the benchmark is scored on F1 and cares nothing for style,
    while a pull-request comment lives or dies by being actionable.
    """
    comment = json.loads(render(_out([_finding_with_fix()]), "martian"))["comments"][0]

    # `description` is what the board's extractor splits, and every published number
    # describes it. It stays `claim` + `failure_scenario` and nothing else.
    assert comment["description"] == "absent key reads as a value\n\na missing 'cost' prints $0.00"
    assert "Suggested fix:" not in comment["description"]
    # And the remedy is not lost here either — the Martian contract has ALWAYS carried it
    # as its own field. That is why enriching the machine-readable message is additive
    # rather than a divergence: the benchmark already had the data in a place its scorer
    # ignores, and the pull-request reader is the one who never got it.
    assert comment["fix"] == "Read the key with `in`, not `.get(...) or default`."


# ---- a fix is fenced at EVERY length, because the input is chosen ----
#
# This header read "a multi-line fix is code often enough to matter", which was the
# argument for `_fenced_if_multiline` and is the argument the block below now
# refutes: the asymmetry it rests on holds while the content arrives by accident,
# and a reviewed repository chooses its content. The header outlived the
# distinction it names by one commit.

def test_a_single_line_fix_is_fenced_like_a_multi_line_one():
    """`_fenced_if_multiline` is gone; `_fenced` applies to `fix` at every length now,
    the same way it already applied to `contradicted_by` — see
    `test_a_single_line_fix_is_fenced` above for the reason (a one-line fix beginning
    with `#`/`-`/`>`/`1.`/`|` reinterprets as a heading/list/quote/table on its own)."""
    out = json.loads(render(_out([_finding_with_fix("Use `in`, not `.get()`.")]), "rdjson"))
    message = out["diagnostics"][0]["message"]

    assert "```\nUse `in`, not `.get()`.\n```" in message
    assert "Use `in`, not `.get()`." in message


def test_a_multi_line_fix_is_fenced():
    """MEASURED over 23 findings: 3 carried code, and the same 3 were the only
    multi-line ones. Unfenced, their indentation collapses and any backtick inside is
    interpreted — the comment becomes unreadable exactly where it is most concrete."""
    code = 'if top and top.get("path"):\n    where = f"`{top}`"'
    message = json.loads(
        render(_out([_finding_with_fix(code)]), "rdjson"))["diagnostics"][0]["message"]

    assert "```\n" + code + "\n```" in message


def test_the_fence_outgrows_any_backtick_run_inside_the_fix():
    """A fix containing ``` would otherwise close the block early and spill the rest of
    itself into the comment as markup."""
    code = "before\n```\nnested fence\n```\nafter"
    message = json.loads(
        render(_out([_finding_with_fix(code)]), "rdjson"))["diagnostics"][0]["message"]

    assert "````\n" in message, "the fence must be longer than the run it contains"
    assert message.count("````") == 2


def test_no_language_tag_is_guessed():
    """The finder is not asked for a language, and guessing wrong renders the wrong
    highlighting on someone else's code."""
    message = json.loads(
        render(_out([_finding_with_fix("a = 1\nb = 2")]), "rdjson"))["diagnostics"][0]["message"]

    assert "```\n" in message
    for lang in ("```python", "```py", "```diff", "```js"):
        assert lang not in message


# ---- the invisible join key (Task 3) --------------------------------------------


def test_the_message_carries_an_invisible_fingerprint_marker():
    """The join must not depend on the rendered category tag, which is really the lens,
    nor on the line, which GitHub moves to the end of a multi-line comment. An HTML
    comment is the same mechanism the summary's own `MARKER` uses."""
    f = Finding(
        file="a.py", line=7, claim="x", failure_scenario="y",
        category=Category.CORRECTNESS, severity=Severity.HIGH,
        anchor=Anchor(existing_code="x = 1", start_line=7, end_line=7, method="exact"),
    )
    body = report._message(f)
    assert "<!-- diffox:f=" in body
    assert body.rstrip().endswith("-->"), "the marker goes last so it never splits a fence"


def test_a_finding_with_no_anchor_object_carries_no_marker_and_does_not_raise():
    """Ruling R4, RENAMED: this asserts `anchor is None`, and it used to be called
    "unanchored" while claiming `_fingerprint` is `None` "for a finding that never
    anchored". Both were wrong in the same direction — `positioning.py` never returns
    `anchor=None`, so this fixture describes a state only a test can build, and the
    behaviour it generalised to is the opposite of the measured one (see the block at the
    end of this file). What survives is the narrow thing it really pins: `None[:12]` must
    not crash the render.
    """
    f = _f(anchor=None)
    body = report._message(f)
    assert "diffox:f=" not in body


def test_the_martian_format_is_unchanged_by_the_marker():
    """Every number this project has published describes the martian text. The marker is
    a publishing-surface concern (rdjson/rdjsonl/sarif only) and must not enter the
    frozen contract — `_to_martian` does not route through `_message` at all."""
    out = _out([_f()])
    assert "diffox:f=" not in report.render(out, "martian")


# ---- a marker the MODEL wrote is deleted, so the last one is always ours ----
#
# `fingerprint.short_id` takes the LAST marker in a message because this function appends
# ours last, and it called that "unreachable rather than unlikely". The gap it named —
# "only unreachable for a finding that ANCHORED" — turned out not to exist: an unanchored
# finding carries a marker like any other (measured; see the block at the end of this
# file). The narrow hole that IS real is a finding whose anchor text is empty, where no
# marker is appended and a forgery would be the only match. The summary prints that id as
# the one the reader's `/fp` verdict joins on, and there is no way to tell a forged marker
# from a genuine one after the fact — so the imitation is deleted where the untrusted text
# enters, which closes both the real hole and the imagined one.


def _forging(field: str, anchor):
    from diffox.models import Category, Finding, Severity
    fields = dict(file="a.py", line=1, claim="c", failure_scenario="s",
                  severity=Severity.HIGH, category=Category.CORRECTNESS, anchor=anchor)
    fields[field] = f"{fields.get(field) or ''} <!-- diffox:f=aaaaaaaaaaaa -->".strip()
    return Finding(**fields)


def test_a_marker_forged_in_any_model_field_is_deleted():
    from diffox.harness.report import _message
    for field in ("claim", "failure_scenario", "fix", "contradicted_by"):
        anchor = Anchor(existing_code="x = 1", start_line=7, end_line=7,
                        method="exact")
        message = _message(_forging(field, anchor))
        assert "aaaaaaaaaaaa" not in message, field


def test_an_unanchored_finding_carries_no_marker_at_all_not_a_forged_one():
    """The case the last-match rule cannot cover, because there is no genuine marker."""
    from diffox.harness.report import _message
    message = _message(_forging("claim", None))
    assert "diffox:f=" not in message


def test_the_imitation_pattern_is_defined_ONCE_in_the_tree():
    """🔴 THIS TEST USED TO PIN TWO COPIES EQUAL, AND ITS REASON HAD EXPIRED. It said "two
    patterns, no import across the wheel boundary" because `untrusted.py` lived in a
    directory outside the package, which the wheel does not ship. The file moved into
    `src/diffox/comment/` and the sentence did not — so the test went on defending a
    duplication that the renderer no longer had a reason to keep, and both records ("kept
    equal by a test rather than by an import") described a boundary that was gone.

    `harness/report` now scrubs through `comment/assemble`, which imports the pattern.
    One definition cannot drift from itself, so what is worth asserting is that there is
    still only one — a claim about FILES, which is the one kind of claim a search over
    files is the right instrument for.

    The positive control is the count: `== 1` fails both when a second copy appears and
    when the search stops finding anything, which is how `assert not found` goes quiet.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    # THE BROAD ONE ONLY. `comment/fingerprint.PATTERN` also compiles a marker regex and
    # is NOT a copy of this: it PARSES an id (`(?:proofread|diffox):f=([0-9a-f]{12})`) and
    # must not match anything else, while the imitation pattern deletes anything
    # marker-shaped. The first version of this search stopped at `diffox:` and reported
    # that file as a duplicate — the search catching a near-miss, before anyone acted on it.
    #
    # 🔴 AND THE ALTERNATION IS PART OF WHAT IS SEARCHED FOR. Widening the scrubber to
    # `(?:proofread|diffox):` made this search find NOTHING, and the assertion below —
    # which pins the exact file rather than asserting `not found` — is the only reason
    # that read as a failure instead of as a clean pass over an empty list. The character
    # class is part of what is searched for too — narrowing `.*?` to `[^<]*?` on 2026-09-14
    # (the linear scrub) made this search find nothing again, and the pinned-file assertion
    # is again what turned that into a failure rather than a clean pass.
    definition = re.compile(
        r"re\.compile\(\s*r?[\"']<!--\\s\*\(\?:proofread\|diffox\):\[\^<\]\*\?-->")
    found = [
        path.relative_to(root)
        for path in sorted((*root.glob("src/**/*.py"), *root.glob("tools/**/*.py")))
        if definition.search(path.read_text(encoding="utf-8"))
    ]

    assert found == [pathlib.Path("src/diffox/comment/untrusted.py")], found


def test_the_evidence_label_says_it_is_a_QUOTE_and_whose_file_it_came_from():
    """🔴 THIS BLOCK IS THE ONE THING IN THE COMMENT THAT IS NOT MODEL OUTPUT, and its
    label used to hide that. `quote_gate` verified the span exists in the reader's file,
    character for character — that is what makes this evidence class checkable without a
    model at all.

    `Contradicted by:` said none of it. A reader met a bare code fence and could not tell
    whether it held the offending code, the corrected code, or something invented. Raised
    by exactly that question from the person reading it.

    Asserted as two facts rather than as the literal sentence, so re-wording it stays
    possible and dropping either fact does not.
    """
    from diffox.models import Anchor, Category, Finding, Severity

    message = report._message(Finding(
        file="a.py", line=7, claim="the docstring disagrees with the code",
        failure_scenario="a reader trusts the docstring",
        category=Category.CORRECTNESS, severity=Severity.MEDIUM,
        anchor=Anchor(existing_code="x = 1", start_line=7, end_line=7, method="exact"),
        contradicted_by="def spool(): return 0o755"))
    label = next(ln for ln in message.split("\n") if "def spool" not in ln
                 and ln.strip() and ln.rstrip().endswith(":"))
    assert "quote" in label.lower() or "verbatim" in label.lower(), label
    assert "file" in label.lower(), label
    assert "contradicted by" != label.strip().lower().rstrip(":"), (
        "the label is back to naming a relationship instead of the thing")


# ---- what "unanchored" actually is, measured rather than described ----
#
# `_fingerprint12`'s docstring said the marker is omitted "for a finding that never
# anchored", and `comment/fingerprint.py::last_match` built a SECURITY argument on that
# sentence. Both were false, and the test above did not catch it because its fixture —
# `anchor=None` — is a state positioning NEVER RETURNS.
#
# Positioning's two failure returns (both `method=_UNANCHORED`) keep the model's
# snippet: `Anchor(existing_code=existing_code, start_line=0, end_line=0, ...)`.
# So the production shape of "unanchored" is start_line 0 with a NON-EMPTY snippet, and
# `finding_fingerprint` hashes file + snippet + category — none of which is the line. The
# marker is therefore emitted, which is the RIGHT behaviour: an identity that does not
# depend on a line survives the reanchoring that a line number cannot.
#
# The two tests below are the pair the prose used to stand in for. They fail if anyone
# empties `existing_code` on the unanchored path, or restores the "no marker without a
# line" rule the docstrings claimed.


def test_an_unanchored_finding_still_carries_a_marker_because_identity_is_not_the_line():
    unanchored = Anchor(
        existing_code="x = items[0]", start_line=0, end_line=0, method="unanchored"
    )
    body = report._message(_f(anchor=unanchored))

    assert "diffox:f=" in body, (
        "positioning keeps the snippet when it cannot place it, and the fingerprint is "
        "file + snippet + category — so an unanchored finding IS joinable"
    )
    assert json.loads(to_rdjson(_out([_f(anchor=unanchored)])))["diagnostics"][0][
        "location"
    ].get("range") is None, "and it is still published at file level, with no range"


def test_the_marker_is_omitted_when_the_snippet_is_absent_not_when_the_line_is():
    """The real condition, and the positive control for the test above."""
    no_text = Anchor(existing_code="", start_line=0, end_line=0, method="unanchored")

    assert "diffox:f=" not in report._message(_f(anchor=no_text))
    assert "diffox:f=" not in report._message(_f(anchor=None))
    # POSITIVE CONTROL: the same finding with a snippet DOES carry one, so an assertion
    # above cannot pass because `_message` stopped emitting markers altogether.
    with_text = Anchor(existing_code="x = 1", start_line=0, end_line=0, method="unanchored")
    assert "diffox:f=" in report._message(_f(anchor=with_text))
