# src/diffox/harness/report.py
"""Machine-readable review output: reviewdog RDFormat and SARIF 2.1.0.

## Why this exists

Until now the engine emitted one shape, the Martian JSON contract in `contract.py`.
That is the shape of the benchmark that scores this project and of nothing else: no
CI consumes it, no code host renders it, and a review nobody can read is a review
nobody acts on — which is also the axis the product is sold on ("did the developer
act on it"), not F1.

reviewdog's design decision is the reason to emit its format rather than to build
reporters. It split the linter from the reporting infrastructure and standardised the
seam, so a tool that speaks RDFormat inherits GitHub PR review (with inline comments),
GitHub Checks, GitLab MR discussions, Bitbucket Code Insights, Gerrit and local
console output, plus the `added` / `diff_context` / `file` / `nofilter` diff-filter
modes and `-fail-level`, without this repository owning a single API client, token
scope or pagination loop.

SARIF is the second dialect for the same reason: GitHub code scanning, Azure DevOps
and most security dashboards ingest it directly.

## The three mappings that are decisions, not transcriptions

POSITION COMES FROM THE ANCHOR, OR NOWHERE. `Finding.line` is what the model said;
`Anchor` is what the anchorer derives from a verbatim snippet (`look/findings.to_finding`),
and it exists precisely because the model's line number drifts. When the anchor is
absent or `start_line == 0` this emits a path and no range, which every reporter
renders at file level. The alternative — falling back to `Finding.line` — would put a
comment on code the finding is not about, silently, and look correct in the output.

`fix` IS SHOWN AS TEXT, AND IS STILL NOT A `Suggestion`. Those are two decisions and
only the second is a refusal.

MEASURED 2026-08-16 over a real capture: 16 of 16 findings carried a `fix`, and 0 of
16 were unified-diff shaped — every one was prose, averaging 162 characters ("Update
the docstring in `comment_lines` to clarify that…"). So this module's previous claim
that `Finding.fix` "is a unified diff" was false: the lens prompt asked for the field
with no format constraint and the model answered in English.

That makes the field WORTH SHOWING and IMPOSSIBLE to convert. RDFormat's `Suggestion`
is `{range, text}`, a replacement over a span; prose has no span and no replacement
text, so there is nothing to convert — and `github-pr-review` renders a suggestion as a
ONE-CLICK COMMITTABLE patch, where an off-by-one does not degrade output, it commits
wrong code. Rendering the same prose inside the message body carries neither risk.

It reached no reader at all until now: the engine generated "what to do about it" on
every finding and threw it away.

## Validated against the binary, not against a reading of the spec (2026-08-09)

The mappings below were written from reviewdog's published `.proto`, and a format
checked only against someone's reading of a spec is not checked. `reviewdog 0.21.0`
was installed and fed all three outputs of the LOCAL AND PARSING reporters —
`-f=rdjson`, `-f=rdjsonl`, `-f=sarif`:

  * `-f=rdjson` printed the PARSED proto back with our values in the right fields —
    `location:{path:... range:{start:{line:10}}}`, `severity:ERROR`,
    `code:{value:"Nullability"}` — including the unanchored finding arriving with a
    path and no range.
  * `-f=rdjsonl` and `-f=sarif` were checked the harder way, because reviewdog's
    JSON parsing is LENIENT: `{"nonsense": 1}` passes through it silently at exit 0,
    so acceptance alone proves nothing about field names. Running each with
    `-fail-level=error` forces it to read `severity`; both exited 1, and the negative
    control (the same stream filtered to INFO only) exited 0.

So reviewdog's gate and this module's `--fail-level` agree on the same three levels,
and the field names are the ones it actually reads FOR THOSE THREE REPORTERS. None of
this is a test in the suite: CI would then depend on an external binary, which is a
worse trade than recording the check here.

THAT VALIDATION NEVER TOUCHED `github-pr-review`, the reporter that actually posts to
a pull request — the one a developer reads. This module has no control over its
rendering, and for a long time nothing here said so, which is how a false premise
("severity never reaches the reader") once motivated a change this module did not
need. Checked 2026-08-17 against reviewdog v0.21.0's pinned source
(`service/commentutil/commentutil.go`'s `MarkdownComment`, called from
`service/github/github.go`'s `buildBody`) matching the installed binary
byte-for-byte: `github-pr-review` prepends a severity emoji — 🚫 for `ERROR`, ⚠️ for
`WARNING`, 📝 for `INFO` — plus `**[diffox]**` and the `<lens>` code, ahead of the
`_message()` text this module builds, which is appended untouched after reviewdog's
own "reported by reviewdog" prefix line. So severity already reaches the reader
visually, through a mechanism entirely outside this module; nothing here emits or
controls the emoji.

FOUR SEVERITIES BECOME THREE. RDFormat has ERROR/WARNING/INFO. `critical` and `high`
both map to ERROR because both are what `-fail-level=error` should block a merge for;
`medium` is WARNING and `low` is INFO, which keeps the nit class visible without
letting it gate anything — including, downstream, which emoji `github-pr-review`
prepends to it.
"""
from __future__ import annotations

import json
from typing import Optional

from diffox.comment import assemble
from diffox.models import Anchor, Finding, ReviewOutput, Severity, reader_lens

TOOL_NAME = "diffox"
#: Where a reader of a report can learn what wrote it: the product's own site. Until 2026-11-18 this was the address
#: of the repository the product is developed in, which is private, so every rdjson `source.url` and every SARIF
#: `informationUri` sent its reader to a page that does not exist for them.
TOOL_URL = "https://diffox.ai"

# RDFormat's `Severity` enum. Four engine levels, three wire levels — see module docs.
_RD_SEVERITY = {
    Severity.CRITICAL: "ERROR",
    Severity.HIGH: "ERROR",
    Severity.MEDIUM: "WARNING",
    Severity.LOW: "INFO",
}

# SARIF's `result.level` vocabulary is lowercase and calls INFO "note".
_SARIF_LEVEL = {
    Severity.CRITICAL: "error",
    Severity.HIGH: "error",
    Severity.MEDIUM: "warning",
    Severity.LOW: "note",
}


def _positioned(anchor: Optional[Anchor]) -> Optional[tuple[int, int]]:
    """The anchor's line span, or None when the finding was never positioned.

    `start_line == 0` is the engine's sentinel for unanchored, and `end_line` may
    trail it on a fuzzy match, so the end is clamped up rather than emitted below
    the start — a reversed range is malformed in both formats.
    """
    if anchor is None or anchor.start_line <= 0:
        return None
    return anchor.start_line, max(anchor.end_line, anchor.start_line)




def _message(finding: Finding, *, marker: bool = True) -> str:
    """Claim plus the failing input.

    The benchmark's judge reads `failure_scenario`, and a reader who gets only the
    claim gets strictly less than the instrument scoring us does.

    `marker=False` for surfaces where the join key is not invisible and buys nothing.
    The HTML-comment trick works because GitHub renders markdown; SARIF
    `message.text` is PLAIN TEXT by the 2.1.0 spec (`message.markdown` is the
    markdown slot), so every SARIF viewer and GitHub code scanning printed
    `<!-- diffox:f=… -->` literally on every alert — to readers who have no way to
    join on it, since no SARIF consumer is a PR review comment the collector reads.
    SARIF has `result.partialFingerprints` for exactly this, and `_sarif_result` uses
    it. Verified by running all four formatters, and against the real reviewdog
    0.21.0 binary through the workflow's dry-run step.
    """
    # ASSEMBLED FROM THE FIELDS, and the assembly lives in `comment/assemble.py`. It
    # moved there so that translation has a seam: it replaces `claim`, `failure_scenario`
    # and `fix` and must never touch `contradicted_by`, the fences, the labels or the
    # marker. Written twice — once here for a `Finding` and once there for a row — the
    # two would drift, and the copy the reviewer reads least is the one that rots.
    #
    # Verified byte-identical over 26,115 real captured findings (7,733 carrying a quote,
    # 25,333 a fix) before the call replaced the body: zero disagreement.
    return assemble.message(
        claim=finding.claim,
        failure_scenario=finding.failure_scenario,
        contradicted_by=getattr(finding, "contradicted_by", None),
        fix=getattr(finding, "fix", None),
        fingerprint=_fingerprint12(finding) if marker else None,
    )


def _fingerprint12(finding: Finding) -> Optional[str]:
    """The first 12 hex characters of the finding's capture fingerprint, or `None`.

    THE CONDITION IS THE SNIPPET, NOT THE LINE, and this sentence used to say the
    opposite: "it returns `None` for a finding that never anchored". Measured against
    `positioning.py`'s own failure returns, which keep the model's text —
    `Anchor(existing_code=existing_code, start_line=0, end_line=0, method=_UNANCHORED)`
    — so the production shape of "unanchored" is line 0 with a NON-EMPTY snippet, and
    `finding_fingerprint` hashes file + snippet + category. None of those is the line.
    An unanchored finding therefore DOES carry a marker, which is the right behaviour:
    an identity that never depended on a line is the only kind that survives the
    reanchoring a line number cannot.

    `learn.capture._fingerprint` is `Optional[str]` for a narrower reason: it converts
    `finding_fingerprint`'s raise on an EMPTY anchor into a recorded absence (see that
    module), and returns `None` when the anchor object itself is missing. Both are real
    and neither is "was not positioned".

    Pinned by `tests/harness/test_report.py::
    test_an_unanchored_finding_still_carries_a_marker_because_identity_is_not_the_line`
    and its sibling, because this paragraph is a claim about behaviour and the last one
    rotted undetected — the test that should have caught it used `anchor=None`, a state
    positioning never returns.

    Imported lazily: `harness.report` must stay importable without `learn`, which
    `harness/contract.py` relies on.
    """
    from diffox.learn.capture import _fingerprint

    fingerprint = _fingerprint(finding)
    return fingerprint[:12] if fingerprint else None


def _diagnostic(finding: Finding) -> dict:
    location: dict = {"path": finding.file}
    span = _positioned(finding.anchor)
    if span is not None:
        start, end = span
        location["range"] = {"start": {"line": start}, "end": {"line": end}}

    diagnostic: dict = {
        "message": _message(finding),
        "location": location,
        "severity": _RD_SEVERITY.get(finding.severity, "WARNING"),
    }
    # THE TITLE, NOT THE KEY. Several finder lenses share the key `correctness`
    # (`models.Finding.lens_title` says why), and every service surface that names an
    # agent is keyed by the title (`comment/badges.AGENTS`). A code carrying the key named
    # all of them as one agent — on 2026-09-13 a customer's tick on "Naming Agent" quieted
    # nothing, in the days the console had that switch. The key remains for a finding no lens
    # titled, and a folded call's finding names its MEMBER (`models.Finding.hunt`) ahead of both.
    code = reader_lens(finding.hunt, finding.lens_title, finding.lens)
    if code:
        diagnostic["code"] = {"value": code}
    return diagnostic


def to_rdjson(output: ReviewOutput) -> str:
    """A reviewdog `DiagnosticResult`: `reviewdog -f=rdjson`."""
    payload = {
        "source": {"name": TOOL_NAME, "url": TOOL_URL},
        "diagnostics": [_diagnostic(f) for f in output.findings],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def to_rdjsonl(output: ReviewOutput) -> str:
    """One bare `Diagnostic` per line: `reviewdog -f=rdjsonl`.

    No envelope, and no trailing newline on an empty review — an empty string is a
    valid empty stream, whereas a lone `\\n` is a blank record.
    """
    return "\n".join(
        json.dumps(_diagnostic(f), ensure_ascii=False) for f in output.findings
    )


def _sarif_result(finding: Finding) -> dict:
    physical: dict = {"artifactLocation": {"uri": finding.file}}
    span = _positioned(finding.anchor)
    if span is not None:
        start, end = span
        physical["region"] = {"startLine": start, "endLine": end}

    result: dict = {
        "level": _SARIF_LEVEL.get(finding.severity, "warning"),
        # NO COMMENT MARKER HERE. `message.text` is plain text in SARIF 2.1.0, so the
        # HTML comment that is invisible on GitHub markdown is rendered LITERALLY on
        # every alert in every SARIF viewer — and to a reader who cannot use it,
        # because the collector joins PR review comments, not code-scanning alerts.
        "message": {"text": _message(finding, marker=False)},
        "locations": [{"physicalLocation": physical}],
    }
    # THE SPEC'S OWN SLOT for the same idea, so the identity is still exported —
    # machine-readable, and never shown to a human as text.
    fingerprint = _fingerprint12(finding)
    if fingerprint:
        result["partialFingerprints"] = {"diffox/v1": fingerprint}
    if finding.lens:
        result["ruleId"] = finding.lens
    return result


def _to_martian(output: ReviewOutput) -> str:
    """The frozen stdout contract. Imported here rather than at module scope so the
    two output families stay independently importable."""
    from diffox.harness.contract import review_output_to_json

    return json.dumps(review_output_to_json(output), ensure_ascii=False)


def to_sarif(output: ReviewOutput) -> str:
    """SARIF 2.1.0, one run.

    `rules` is populated from the lenses that actually fired rather than from the
    full lens registry: a rule declared and never used tells a dashboard that a check
    ran and found nothing, which is a different claim from "that check did not run".
    """
    lenses = sorted({f.lens for f in output.findings if f.lens})
    payload = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{
            "tool": {"driver": {
                "name": TOOL_NAME,
                "informationUri": TOOL_URL,
                "rules": [{"id": lens, "name": lens} for lens in lenses],
            }},
            "results": [_sarif_result(f) for f in output.findings],
        }],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


# `martian` first and default: every number this project has published describes that
# stdout shape, and a flag that silently changed it would invalidate the comparison
# rather than extend the tool.
FORMATS = {
    "martian": _to_martian,
    "rdjson": to_rdjson,
    "rdjsonl": to_rdjsonl,
    "sarif": to_sarif,
}


def render(output: ReviewOutput, fmt: str) -> str:
    try:
        return FORMATS[fmt](output)
    except KeyError:
        raise ValueError(f"unknown output format {fmt!r}; known: {sorted(FORMATS)}") from None


# reviewdog's `-fail-level` vocabulary, ordered. `none` never gates.
_FAIL_ORDER = {"info": 1, "warning": 2, "error": 3}
_RD_RANK = {"INFO": 1, "WARNING": 2, "ERROR": 3}


def gate_exit_code(
    output: ReviewOutput,
    *,
    fail_level: str = "none",
) -> int:
    """Process exit code for a review that ran.

    Codes are disjoint on purpose, because this CLI had already spent 1 and 2:

        0  reviewed, nothing meets the threshold (or no threshold was set)
        3  reviewed, and something at or above `fail_level` was published

    2 IS NOT A REVIEW THAT RAN SINCE 2026-11-25. It was one that ran SHORT — one or more lenses died, so its findings were
    a lower bound — and it outranked 3, until the lens engine, the one engine that could lose a lens, was deleted. 2 is
    still argparse's usage error and a refusal before any call (`config.Refused`), and 1 every other failure: neither ran
    a review, and 3 stays where it was, so no caller's reading of a code moved. 4 AND 5 (2026-11-25) are not this
    function's either: the model's vendor refused the key, or its organisation had no credit (`cli.KEY_REFUSAL_EXITS`).
    """
    threshold = _FAIL_ORDER.get(fail_level, 0)
    if not threshold:
        return 0
    for finding in output.findings:
        rank = _RD_RANK.get(_RD_SEVERITY.get(finding.severity, "WARNING"), 0)
        if rank >= threshold:
            return 3
    return 0
