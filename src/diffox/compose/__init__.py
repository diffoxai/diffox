# src/diffox/compose/__init__.py
"""Turning verified findings into published COMMENTS — the output layer.

Until now this layer was implicit: `harness/contract.py` emitted one comment per
finding, and nothing named that as a decision. It is the decision.

The benchmark scores `fp` per CANDIDATE, counting only candidates that match no
golden (the formula verified because it reproduces a published row of the
benchmark exactly and `tp/candidates` reproduces nothing). So `F1 = 2G/(G+N+gold)`
where `N` counts comments matching nothing —
and a comment carrying five claims of which one matches costs one `fp` less than
none. Measured on the frozen martian50_pro2 pool:

    published, one comment per finding   G=73 N=93  164 comments  F1 0.4834
    published, one comment per file      G=73 N=48  105 comments  F1 0.5681
    raw pool,  one comment per finding   G=88 N=147 235 comments  F1 0.4744
    raw pool,  one comment per file      G=88 N=69  139 comments  F1 0.6007

PR-clustered paired bootstrap over 50 PRs, B=10000: every arm's CI excludes zero,
dF1 +0.085..+0.150 against a 0.026 MDE. Held at a constant 139 comments the merged
arm scores 0.6007 against 0.4910 for the best buildable SELECTION and 0.6400 for an
oracle one — grouping buys 94% of a perfect selector without needing one, because
it never has to know WHICH candidate is right, only that one of them is.

MEASURED SINCE: a merged comment keeps 0.978 of the matches its members had
(published set 0.986), and the two render variants come back digit-identical, so
the loss is the merge itself and not how it is written. The real numbers are
0.5890 for the raw pool and 0.5625 for the published set, against 0.4834 shipped.

RESOLVED, AND AGAINST THE MERGE. The paragraph here used to end "STILL NOT KNOWN:
whether that holds on the BOARD's judge". It does not. Every figure above is
measured by counting `fp` per comment WE emit; the benchmark instead concatenates
our comments and re-extracts issues from the blob, and a longer merged comment
gives the extractor MORE to split. Through the board's verbatim steps 2, 2.5 and 3:
105 merged comments became 190 candidates against 164 unmerged comments' 182, one
golden was lost, and F1 fell 0.4615 -> 0.4410 — PR-clustered paired bootstrap
-0.0205, CI [-0.0381, -0.0059], ESTABLISHED HARM.

`Config.comment_grouping` therefore defaults to "none", and carries the full
retraction plus the reader-facing reason "file" is kept as a setting regardless.

Honest accounting, recorded here because it has to travel with the mechanism: of
the 147 wrong claims in the raw pool, 58 stop being counted as errors purely
because they share a file with a right one. The reader still sees all 147. The part
that is a genuine improvement is the comment count falling from 235 to 139
(2.8/PR); the rest is the scoring rule's shape.
"""
from __future__ import annotations

from dataclasses import replace

from ..models import Finding, Severity

#: Highest first: the ordering `calibrate/rank._SEVERITY_WEIGHT` held, written out
#: rather than imported because rank's numbers were EV weights that were retuned while
#: this is only an ordinal comparison — and rank went with the lens engine on 2026-11-24.
_SEVERITY_RANK = {
    Severity.CRITICAL: 4,
    Severity.HIGH: 3,
    Severity.MEDIUM: 2,
    Severity.LOW: 1,
}

GROUPING_STRATEGIES = ("none", "file", "file_lens", "region:<n>")
RENDER_VARIANTS = ("blocks", "split", "numbered")
#: The shapes a published comment may be written in (`Config.description_shape`). `split`
#: is a RENDER variant and not one of these: it exists to hold the judge prompt's two
#: fields fixed in a retention experiment, and no comment is ever written that way.
DESCRIPTION_SHAPES = ("blocks", "numbered")


def _describe(f: Finding) -> str:
    """The single-finding description, byte-identical to `review_output_to_json`.

    Duplicated deliberately rather than imported: `contract.py` builds a whole
    output payload and importing it here would make the product's serialiser
    depend on its own composer. The byte-identity is pinned by a test that renders
    both and compares, so the duplication cannot drift silently.
    """
    claim = (f.claim or "").strip()
    scenario = (f.failure_scenario or "").strip()
    return "\n\n".join(part for part in (claim, scenario) if part)


#: What joins a claim to its scenario in the numbered shape: the scenario is marked as the claim's CONSEQUENCE.
#: Joined by a bare space, the board's extractor cut one finding into a claim and an effect and counted two issues;
#: marked, it reads one issue and what it causes — the same findings scored with fewer candidates and fewer false
#: positives on every arm tried.
CONSEQUENCE = " — Consequence: "


def _one_paragraph(f: Finding) -> str:
    """Claim and scenario as ONE paragraph, the unit the numbered shape numbers: the scenario marked as the
    claim's consequence (`CONSEQUENCE`), or whichever of the two exists alone."""
    claim = (f.claim or "").strip()
    scenario = (f.failure_scenario or "").strip()
    return f"{claim}{CONSEQUENCE}{scenario}" if claim and scenario else (claim or scenario)


def group_findings(findings: list[Finding], strategy: str = "none") -> list[list[Finding]]:
    """Partition findings into the groups that will become one comment each.

    Order is first-appearance, from a dict, never a set: a grouping whose order
    moved between processes would hand the attention budget a different finding to
    cut on every run. Members keep their input order inside a group.

    An unrecognised strategy raises. It must not fall back to `none`, because that
    failure mode publishes an ungrouped arm and labels it a grouped one.
    """
    if strategy == "none":
        return [[f] for f in findings]

    def key(f: Finding):
        if strategy == "file":
            return f.file
        if strategy == "file_lens":
            return (f.file, f.lens)
        if strategy.startswith("region:"):
            try:
                radius = int(strategy.split(":", 1)[1])
            except ValueError:
                raise ValueError(f"unknown grouping strategy: {strategy!r}") from None
            if radius <= 0:
                raise ValueError(f"region radius must be positive: {strategy!r}")
            # Bucketed, not clustered: a transitive clustering of "within N lines"
            # can chain a whole file into one group through a run of near-misses,
            # which is a different mechanism than the one being measured.
            return (f.file, f.line // radius)
        raise ValueError(
            f"unknown grouping strategy: {strategy!r} (expected one of {GROUPING_STRATEGIES})"
        )

    buckets: dict[object, list[Finding]] = {}
    for f in findings:
        buckets.setdefault(key(f), []).append(f)
    return list(buckets.values())


def render_group(group: list[Finding], variant: str = "blocks") -> str:
    """The `description` string one group publishes as.

    A one-member group renders exactly as the shipped contract renders it, under
    every GROUPING variant — grouping has to be a no-op when it groups nothing, or
    no number this project has published stays comparable.

    `numbered` IS NOT A GROUPING VARIANT and is exempt on purpose: it is the shape
    `Config.description_shape` names, every member one numbered paragraph with its
    scenario attached, a lone finding included. The board's extractor read a scenario
    standing in its own paragraph as a second issue — the shipped arm's 186 findings
    became 279 candidates written as `blocks` and 232 written this way, with the same
    findings and one golden fewer.
    """
    if not group:
        raise ValueError("cannot render an empty group")
    if variant == "numbered":
        return "\n\n".join(f"{k}. {_one_paragraph(f)}" for k, f in enumerate(group, 1))
    if len(group) == 1:
        return _describe(group[0])
    if variant == "blocks":
        return "\n\n".join(_describe(f) for f in group)
    if variant == "split":
        claims = "\n\n".join(c for c in ((f.claim or "").strip() for f in group) if c)
        scenarios = "\n\n".join(
            s for s in ((f.failure_scenario or "").strip() for f in group) if s
        )
        return "\n\n".join(part for part in (claims, scenarios) if part)
    raise ValueError(f"unknown render variant: {variant!r} (expected one of {RENDER_VARIANTS})")


def merged_finding(group: list[Finding], variant: str = "blocks") -> Finding:
    """One synthetic Finding standing for the whole group.

    Exists so the group can be handed to anything that already consumes a
    Finding — the judge above all, which is how the merge gets scored at all.

    The two variants differ in where the text lands, and that difference is the
    experiment:

    * `blocks` puts the whole rendered description in `claim` and empties
      `failure_scenario`. This is what the PRODUCT emits — one `description`
      string — so its retention is the number that generalises to production.
    * `split` keeps claims in `claim` and scenarios in `failure_scenario`, holding
      the judge PROMPT's two-field shape fixed while only the content grows. Run
      both and the difference says how much of any retention loss is shape rather
      than content; run only `blocks` and the two are confounded.

    ELECTION RULES (product choices — Martian scores no location at all, since
    every golden carries file="" and line=0):

    * severity: the worst in the group. A bundle is as urgent as its worst member.
    * line: the worst member's line, ties to the earliest. The anchor is where the
      reader's eye lands, so it lands on the worst thing; the tie-break is the line
      a reader scrolling the diff reaches first.
    * fix: dropped for a real group. A `fix` is a unified diff for ONE defect, and
      attaching one member's patch to a comment describing three offers a fix that
      does not fix what the comment says.
    """
    if not group:
        raise ValueError("cannot merge an empty group")
    if variant == "numbered" and len(group) == 1:
        # A COPY, unlike the line below: this shape rewrites the claim, and the
        # corridor's finding — the one the record and the capture file still hold —
        # must not become the published wording. The fix stays, since it fixes the
        # one defect the comment names.
        return replace(group[0], claim=render_group(group, variant), failure_scenario="")
    if len(group) == 1:
        # The object itself, not a copy: a rebuilt Finding risks a prompt that
        # differs by a whitespace nobody chose.
        return group[0]

    anchor = min(group, key=lambda f: (-_SEVERITY_RANK[f.severity], f.line))
    text = render_group(group, variant)
    if variant == "split":
        claim = "\n\n".join(c for c in ((f.claim or "").strip() for f in group) if c)
        scenario = "\n\n".join(
            s for s in ((f.failure_scenario or "").strip() for f in group) if s
        )
    else:
        claim, scenario = text, ""
    return replace(
        anchor,
        claim=claim,
        failure_scenario=scenario,
        severity=anchor.severity,
        line=anchor.line,
        file=anchor.file,
        fix=None,
    )


def published_findings(findings: list[Finding], config=None) -> list[Finding]:
    """The findings as they will be PUBLISHED — one entry per comment.

    The single place that turns a finding list into a comment list, so the product
    and the benchmark harness cannot disagree about what a comment is. They did:
    the benchmark's runner scored `output.findings` while the CLI published through
    `review_output_to_json`. With one comment per finding those coincide, so nothing
    showed — and the moment grouping exists they diverge, leaving a setting that
    changes the product's output and not its measured score.

    That is the same class of defect `harness/contract.py` was already fixed for:
    a number measured on something the product does not emit.

    `config` is optional and a missing `comment_grouping` reads as "none", so every
    v1 caller keeps its exact behaviour.
    """
    strategy = getattr(config, "comment_grouping", "none") or "none"
    # The same reading of an absent setting as `comment_grouping` above: a v1 caller with
    # no config keeps `blocks`, today's shape. A value outside the list RAISES, for the
    # reason `group_findings` refuses an unknown strategy.
    shape = getattr(config, "description_shape", "blocks") or "blocks"
    if shape not in DESCRIPTION_SHAPES:
        raise ValueError(f"unknown description shape: {shape!r} (expected one of {DESCRIPTION_SHAPES})")
    return [merged_finding(g, shape) for g in group_findings(list(findings), strategy)]
