# src/diffox/learn/capture.py
"""Distillation data moat: append-only JSONL capture of every finding a review produced.

One line per finding in ``ReviewOutput.all_findings`` — published findings are positives,
collapsed ones are the negatives a distilled reviewer model needs. Deterministic on purpose:
sorted keys, enums flattened to their values, no timestamps inside the record.

⚠️ GROUP BY ``lens_title``, NOT BY ``lens``. Both fields are on every row and they are not
the same cardinality: ``lens`` was the Lens's ``key``, which is a ``Category`` value, and
SIX of the seventeen finder lenses shared ``"correctness"`` — Logic & Correctness,
Nullability, Convention, Spec Compliance, Prose vs Code and Dead & Redundant. (Those are
the lens engine's lenses, deleted on 2026-11-24 with ``ensemble.run_finder``; the stored
captures hold their rows, and the look writes ``lite:<category>`` and no title.) Only
``lens_title`` is distinct per lens, which is also why ``contributing_lenses`` was built
from the TITLE: the agreement floor counts producers, and
keying it on ``lens`` would silently report six lenses as one. The floor is correct; an
ANALYST reading this file is the one at risk. Measured 2026-08-26: an attribution over
this record grouped by ``lens`` and reported "correctness 32" for what was two different
lenses pulling in opposite directions — one worth +0.0198 F1 and the other -0.0160.

The negatives are the whole point, so the record must keep them *distinguishable*. It does
that with two independent axes, both carried verbatim off the Finding:

* ``finding["verdict"]`` — the corridor stamps ``refuted`` on K1/K2 kills only. A K0 scope
  kill deliberately leaves the verdict alone (out of scope != claim is false).
* ``trace`` — the CorridorSteps, each with its ``stage``/``passed``. A K0 kill shows
  ``{"stage": "K0", "passed": false}``; a K1/K2 refutation shows the failing step at its own
  stage. Nothing else in the record encodes *why* a finding died, so a caller that hands us
  findings with an empty trace and no verdict produces training rows where "out of scope" and
  "not a real bug" are indistinguishable. That is the caller's bug, but it is silent here.

A THIRD ROW CLASS exists in the captures the lens engine wrote, from Task 4, which widened ``all_findings`` to
include dedup's casualties (``dedup_cluster``'s ``collect_absorbed``), until that engine was deleted on 2026-11-24
(step 6b-3 of the one-engine removal; the look clusters nothing, so it writes none, and the stored rows are still
read): a finding that never reached the corridor at all because the election gave the cluster's one seat to a
near-duplicate. Its ``published`` is
always ``False``, but that ``False`` is not a quality judgement the way a K0/K1/K2 kill's is —
it means "this wording lost an election to a sibling claim", and the sibling (published or
not, on its own merits) is what a human actually saw.

Fingerprint equality between a representative and what it absorbed is the COMMON case, not a
construction guarantee. `finding_fingerprint` (``learn/outcome.py``) hashes file + the
anchor's first line + category, and nothing about clustering requires any of the three to
match — ``dedup_cluster`` merges on normalized claim text plus position, which is a different
question. At least three of its merge paths routinely or always produce a DIFFERENT
fingerprint, or none at all:

* Cross-file merges (``_same_pattern`` in ``verify/k0_mechanical.py``, which went with the lens engine) required
  ``a.file != b.file`` — different file, so a different fingerprint is GUARANTEED, never
  merely possible. Driven through the real ``dedup_cluster`` and pinned, until both were deleted, by
  a test in ``tests/learn/test_capture.py`` at ``1b6a52d5``.
* Same-file overlapping spans with different start lines (``_same_code``'s span-overlap
  branch in ``verify/k0_mechanical.py``, whose own comment calls this "the same code
  by definition") hash a different first line whenever the two spans start with different
  text, so the fingerprint can differ even though the merge itself is correct.
* A member absorbed by proximity alone because it never anchored
  (``_same_code``'s proximity branch, same module) has no anchor for ``_fingerprint`` to hash: it
  records ``fingerprint: None`` (``_fingerprint`` below, this module), so there is no shared
  identity to compare — not even a coincidental one.

So this is not "many rows, one fingerprint" so much as its opposite, and both shapes are real:
an absorbed row just as routinely carries its OWN, unique fingerprint under ``published:
false``, naming a site the pipeline never ruled on. Read naively, that row is an
uncontradicted NEGATIVE for a defect the same review may have published elsewhere, under a
different fingerprint, on the same underlying claim. And even where the fingerprint IS
shared, the rows are not interchangeable for the outcome loop: a ``/fixed`` or ``/fp`` label
is recorded against ONE fingerprint, so it
reaches an absorbed sibling only when that sibling happens to hash to the same value — it
does NOT reach one that hashed differently, which the cross-file case above guarantees will
happen. A consumer must exclude this class first —
``any(s["stage"] == "DEDUP" and not s["passed"] for s in row["trace"])`` on the raw JSON, the predicate
``verify/corridor.is_dedup_absorbed`` applied until it went with the lens engine and ``govern/manifest`` keeps a copy of —
never a positional ``trace[0]``/``trace[-1]`` check (a representative also carries a passing
DEDUP step, so ``stage`` alone does not separate the two).

``CaptureRecord.outcome`` is reserved for a later human/ground-truth label (merged, reverted,
production incident); nothing writes it yet, so it is always ``None``.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
from typing import Any, Optional

from diffox.learn.outcome import Outcome, finding_fingerprint
from diffox.models import Finding, ReviewOutput

# Characters that JSON leaves raw under ensure_ascii=False but that Python's own
# str.splitlines() (and several JS/Java line readers) treat as line terminators. A claim
# containing one of them would silently split a single record across "two lines" for any
# consumer that splits on line breaks rather than on "\n" — corrupting the training set
# without raising. Escaping them keeps the JSON semantically identical (they parse back to
# the same code point) while guaranteeing one physical line per finding.
# Control chars < 0x20 (\n, \t, \r, NUL, \x0b, \x0c, \x1c-\x1e) are already escaped by
# json.dumps regardless of ensure_ascii, so they are not listed here.
# Keyed by code point so this source file stays pure ASCII (the characters are invisible).
_LINE_BREAKERS = {
    0x85: "\\u0085",  # NEL
    0x2028: "\\u2028",  # LINE SEPARATOR
    0x2029: "\\u2029",  # PARAGRAPH SEPARATOR
}


@dataclass
class CaptureRecord:
    review_id: str
    finding_id: str
    finding: dict
    trace: list[dict]
    published: bool
    #: Filled in later — by the retroactive labeler or by a human — never at review
    #: time. `Outcome` is a str-Enum so a consumer of the JSONL never has to import
    #: this package.
    outcome: Optional[Outcome] = None
    #: Cross-run identity. `finding_id` hashes `claim`, which is model prose, so the
    #: same defect found on two days gets two ids — useless for attaching an outcome
    #: recorded on the first day to the finding produced on the second. See
    #: `learn/outcome.py:finding_fingerprint`. `None` when the finding never
    #: anchored: no identity is honest, an invented one attaches one unanchored
    #: finding's history to the next.
    #:
    #: APPENDED, not inserted. The first revision put this between `published` and
    #: `outcome`, which silently rebinds any caller that passes `outcome`
    #: positionally — a defect diffox found reviewing its own commit. Every new
    #: field goes at the end.
    fingerprint: Optional[str] = None


def _plain(value: Any) -> Any:
    """Recursively convert to JSON-safe primitives (enums -> .value)."""
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


def _fingerprint(finding: Finding) -> Optional[str]:
    """Cross-run identity, or None when the finding never anchored.

    `finding_fingerprint` RAISES on an empty anchor, which is right for a caller
    deciding identity. It is wrong here: a capture must never drop a row, because
    the negatives are the whole point of the file. So the raise is converted into a
    recorded absence — the row still lands, and it says plainly that it cannot be
    matched to anything.
    """
    anchor = getattr(finding, "anchor", None)
    if anchor is None:
        return None
    try:
        return finding_fingerprint(finding.file, anchor.existing_code, finding.category)
    except ValueError:
        return None


def _record(review_id: str, finding: Finding, published: bool) -> CaptureRecord:
    return CaptureRecord(
        review_id=review_id,
        finding_id=finding.id,
        finding=_plain(asdict(finding)),
        trace=[_plain(asdict(step)) for step in finding.trace],
        published=published,
        fingerprint=_fingerprint(finding),
    )


def _repair_prefix(path: str) -> str:
    """``"\\n"`` when an existing log does not end in a newline, else ``""``.

    Appending to a file whose last line was never terminated — a crash mid-write, or a file
    produced by some other tool — would otherwise glue our first record onto that stump and
    make the joined line unparseable, silently losing BOTH records from the training set.
    Starting on a fresh line keeps the damage to the pre-existing stump.
    """
    try:
        if os.path.getsize(path) == 0:
            return ""
        with open(path, "rb") as probe:
            probe.seek(-1, os.SEEK_END)
            return "" if probe.read(1) == b"\n" else "\n"
    except OSError:
        # No file yet (or unreadable): "a" mode creates it, so there is nothing to repair.
        return ""


def capture_review(review_id: str, out: ReviewOutput, path: str) -> int:
    """Append one JSON line per finding in ``out.all_findings``; return the line count."""
    published_objects = {id(f) for f in out.findings}
    published_ids = {f.id for f in out.findings if f.id}
    # all_findings is the superset the moat wants; fall back to the published list so a caller
    # that never populated all_findings captures something instead of silently nothing.
    source = out.all_findings or out.findings

    lines: list[str] = []
    for finding in source:
        # Membership in out.findings decides `published`, never a field on the finding:
        # rank_findings drops a finding from the published list without mutating it, so any
        # per-finding flag would label collapsed rows as positives. Identity first (the same
        # object appears in both lists); the stable id is only a fallback for callers that
        # rebuilt the objects, and is skipped for the empty default id, which is not unique
        # (the `if f.id` above already filters it out; this guard restates it at the point of
        # use, so neither edit alone can turn "" into a match — each mutant on its own is
        # therefore behaviour-preserving, dropping BOTH is what a test catches).
        published = id(finding) in published_objects or (
            bool(finding.id) and finding.id in published_ids
        )
        record = _record(review_id, finding, published)
        lines.append(
            json.dumps(asdict(record), sort_keys=True, ensure_ascii=False).translate(
                _LINE_BREAKERS
            )
        )

    if not lines:
        # Return before touching the filesystem: an empty review must not leave an empty
        # directory behind as its only trace.
        return 0

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    # Mode "a" (O_APPEND), one write for the whole batch: a second review appends after the
    # first instead of truncating it, and the batch is not interleaved with itself.
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(_repair_prefix(path) + "\n".join(lines) + "\n")
    return len(lines)
