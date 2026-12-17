# src/diffox/learn/outcome.py
"""What happened to a finding after we published it, and how to know it is the same finding.

`learn/capture.py` has been writing every finding to an append-only JSONL since
the distillation moat was built, with `CaptureRecord.outcome` reserved and nothing
filling it. This module supplies the vocabulary and the identity that filling it
requires — deliberately BEFORE the first row is written, because a vocabulary
chosen after the fact is a relabelling migration.

## Why an outcome signal at all

The benchmark asks "did a human write this comment too", which makes it a measure of
CONFORMITY rather than correctness, and the numbers agree: 93 of 164 published
comments matched no human comment, and an audit of 25 of them found 24 worth reporting
and none wrong. The axis we actually sell — both tiers — is "did the developer act on
it", and nothing in the pipeline measures it.

That signal does NOT require shipping to production. It is a diff between the first
and last commit of a PR, and the corpus here is made of merged PRs whose commit
history is fetchable. Bosu, Greiler & Bird (MSR 2015) measured the proximity threshold rather than assuming it:

    "we found that the best results occurred when we associated code changes to
     comments that were at most one line away from the change"

which is `addressed_within`'s default radius.

**The label is weak and must be reported as weak.** Our comment was never posted to
these PRs, so a later edit near its anchor may be coincidence. This is the same bias
the Martian online tracker documents for itself ("non-action != false positive").
It is a proxy, not a gold label — and it is the only signal available for the 93.

## The vocabulary, and why three values

Collapsing "the author fixed it another way" into "this was wrong" understates
precision, which is precisely the population `our-false-positives-are-not-false.md`
measured. Three values keep them apart.

## The invariant this module enforces

Identity survives rewording. `finding_ids.finding_id` (`hunt/ensemble.py:_finding_id` until it moved on
2026-11-23) hashes `claim`, which
is free-form model prose, so the same defect found twice gets two ids. That id is
correct for what it does — within-run uniqueness, hard-fail on collision in
`govern/manifest.py` — so it is left alone and this coarser fingerprint is added
beside it.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from enum import Enum
from typing import Optional

from diffox.models import Category

# MSR 2015's measured threshold. A parameter so a sensitivity report can vary it,
# a constant so nobody has to choose it per call site.
DEFAULT_RADIUS = 1


class Outcome(str, Enum):
    """What a human (or the commit history) decided about a published finding.

    `str` mixin so `asdict()` in `capture.py` serialises it without special-casing —
    the capture writer's `_plain` already flattens enums, and this keeps a record
    readable to a consumer that never imports this module.
    """

    #: The defect was real and the code changed. The strongest positive.
    ALREADY_FIXED = "already_fixed"
    #: Real, understood, and deliberately not fixed. NOT a false positive — folding
    #: it into one would understate precision, which is the error this enum exists
    #: to prevent.
    WONT_FIX = "wont_fix"
    #: The claim was wrong.
    FALSE_POSITIVE = "false_positive"


def finding_fingerprint(file: str, anchor: str, category: Category) -> str:
    """Cross-run identity for a defect: file + anchor's first line + category.

    Three deliberate choices, each of which is a trade:

    **The first line of the anchor, not the whole span.** Two runs do not copy the
    same number of lines into `existing_code`, so hashing the whole span makes the
    id depend on how verbose the model felt. The first line is also the line the
    anchor reports (`look/findings`), so it is the part that decides where the
    comment actually lands.

    **Whitespace collapsed.** Reindentation is not a new defect.

    **Category included.** Without it, two lenses reporting different defects on one
    line share an identity, and a dismissal of one would silence the other. That is
    the dangerous direction, so it is closed at the cost of the milder failure: a
    finding whose category drifts between runs reads as new. Category is a hard JSON
    schema enum, so that drift is bounded.

    NOT included: `claim`, `severity`, `lens`. All three move without the defect
    moving — claim is prose, severity agrees with humans only 34% of the time, and
    the same defect is routinely found by more than one lens.

    Raises on an empty anchor rather than hashing "": that would collapse every
    unanchored finding in a file onto one identity, and silently attach one
    finding's history to another.
    """
    first = _first_content_line(anchor)
    if not first:
        raise ValueError("cannot fingerprint a finding with an empty anchor")
    payload = f"{file}\x00{first}\x00{category.value}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _first_content_line(text: str) -> str:
    for line in (text or "").split("\n"):
        collapsed = " ".join(line.split())
        if collapsed:
            return collapsed
    return ""


def changed_lines_from_patch(patch: Optional[str]) -> set[int]:
    """Line numbers ADDED by a unified-diff patch, in the patch's target file.

    Added lines only. A deleted line leaves no position in the new file for a
    finding to be near, and the finding's own line number is a position in the HEAD
    file — the anchorer derives it by matching the snippet against head content
    (`look/findings`). Counting removals would compare coordinates from two
    different files and quietly inflate the label.

    Never raises. A compare response can carry a rename with no patch, a binary
    file, or a truncated body; for the labeller the honest result there is "this
    file contributes no evidence", which leaves the finding UNDEFINED rather than
    marking it unaddressed. Crashing would lose the whole run, and returning
    "unaddressed" would charge the finding for a gap in the input.
    """
    if not patch:
        return set()
    # `unidiff` wants a whole file diff; a bare hunk (what the GitHub compare API
    # returns per file) needs the two header lines prepended.
    text = patch if patch.startswith("--- ") else f"--- a/f\n+++ b/f\n{patch}"
    try:
        from unidiff import PatchSet

        parsed = PatchSet(text)
    except Exception:
        return set()
    lines: set[int] = set()
    for patched_file in parsed:
        for hunk in patched_file:
            for line in hunk:
                if line.is_added and line.target_line_no:
                    lines.add(line.target_line_no)
    return lines


def addressed_within(line: int, changed_lines: Iterable[int], *, radius: int = DEFAULT_RADIUS) -> bool:
    """Did a later commit touch within `radius` lines of this finding's anchor?

    `line <= 0` is the engine's unpositioned sentinel — the lens engine's lenses were
    forbidden to emit line numbers and a positioning step derived them from the
    snippet (until 2026-11-24), so 0 means positioning failed. Such a finding is
    never labelled: counting a positioning failure as "not addressed" would charge
    the finding for a defect in the anchoring code.
    """
    if line <= 0:
        return False
    return any(abs(changed - line) <= radius for changed in changed_lines)
