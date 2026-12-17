# src/diffox/harness/contract.py
from __future__ import annotations

import re
from dataclasses import asdict
from typing import Optional

from diffox.models import ReviewInput, ReviewOutput


#: A git object id as `rev-parse` prints one: 40 hex digits for SHA-1, 64 for SHA-256.
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _object_id(value: object) -> Optional[str]:
    """`value` when it is a full object id, else `None`."""
    return value if isinstance(value, str) and _OBJECT_ID.fullmatch(value) else None


def review_input_from_json(obj: dict) -> ReviewInput:
    """Parse a Martian-compatible PR object into a ReviewInput.

    Key-tolerant: accepts snake_case plus a couple of aliases; missing or
    explicitly-null container keys fall back to the dataclass defaults.

    A missing/blank `diff` is a HARD FAILURE, not a default. `diff = obj.get("diff",
    "") or ""` used to turn a malformed record into an empty change, which the
    engine happily reviewed: exit 0, a valid three-key Martian JSON, a plausible
    risk_score — indistinguishable from a genuinely clean PR, and a silent 0-recall
    for that PR on the eval path. Task 29's loader refuses exactly this failure mode
    ("never a silent empty list, which would masquerade as a legitimate 0.0 F1");
    this is the primary ingress, so it must refuse it too.

    `commit_trailers` is the governance G3 ingress: `detect_provenance` (Task 25)
    reads `ReviewInput.commit_trailers` to decide whether the change was
    AI-authored, and this parser is the only production path that can populate
    it. Dropping the key here would leave provenance permanently blind on the CLI.
    """
    diff = obj.get("diff")
    if not isinstance(diff, str) or not diff.strip():
        raise ValueError(
            "Martian PR object has no 'diff'; refusing to review an empty change"
        )
    return ReviewInput(
        diff=diff,
        pr_description=obj.get("pr_description") or obj.get("description") or "",
        file_context=obj.get("file_context") or {},
        base_file_context=obj.get("base_file_context") or {},
        repo_context=obj.get("repo_context") or {},
        agents_md=obj.get("agents_md") or obj.get("agents") or "",
        # WHICH FILE THAT TEXT CAME FROM. `prepare` records it because the name it
        # asked for and the name that answered are not always the same string — the
        # first spec file is often a pointer — and a key the ingress drops is a field
        # that never fires: the manifest's `spec_source` would read `None` for every
        # repository on the one path a customer runs. `or None` because an empty
        # string is not a file name, and `None` is what "no spec at all" prints.
        agents_md_source=obj.get("agents_md_source") or None,
        issue_links=obj.get("issue_links") or [],
        commit_messages=obj.get("commit_messages") or [],
        repo_root=obj.get("repo_root"),
        commit_trailers=list(obj.get("commit_trailers") or []),
        # `None` for a payload written before 2026-10-15 or by a harness that has no commit:
        # "unknown", which keeps the repository check from reading a guessed tree.
        head_sha=obj.get("head_sha") or None,
        # The commit the rules were read at, on the same terms: `None` for a payload that did
        # not say, which the repository check answers by refusing the rules files rather than
        # reading them at `head_sha`, and the manifest records as unknown. ONLY A FULL OBJECT ID
        # COMES IN: the value reaches `git show <commit>:<path>` (`prepare._reader_at`) unchecked,
        # and anything else — a name, or text that opens with `-` and reads as an option — is
        # the same unknown, so the check refuses the rules files instead of asking git about it.
        agents_md_commit=_object_id(obj.get("agents_md_commit")),
        # THE REVIEW INSTRUCTIONS `prepare` read at that same commit, and the file that held them: a key the ingress
        # dropped would be a `REVIEW.md` the look never sends. `""` and `None` for a payload written before 2026-11-07,
        # which the look then reads as a repository without one.
        review_md=obj.get("review_md") or "",
        review_md_source=obj.get("review_md_source") or None,
    )


def review_output_to_json(out: ReviewOutput, config=None) -> dict:
    """Serialize a ReviewOutput to the Martian output contract.

    {comments:[{file,line,description,severity,fix?}], summary, risk_score}

    `config` is optional and keyword-friendly so the frozen v1 call form
    `review_output_to_json(out)` stays byte-identical — it is used by the CLI,
    the eval runner and a dozen tests, and none of them should have to learn
    about a setting whose default is the behaviour they already had.

    `config.comment_grouping` decides how findings become COMMENTS, which used to
    be an unnamed decision: one comment per finding.

    THE NUMBERS THAT USED TO BE QUOTED HERE ARE RETRACTED. This docstring said
    grouping per file "scores F1 0.5625 against 0.4834 (precision 0.440 -> 0.600)"
    and that "none" stays "until the second-judge gate reports". Both statements
    are dead: the gate reported, and the measurement behind those figures counted
    `fp` per comment WE emit, which is not what the benchmark scores. Run through
    the board's own extractor, merging RAISES the candidate count (105 comments
    became more candidates than 164 did) and F1 falls 0.4615 -> 0.4410, a
    PR-clustered paired bootstrap putting it at -0.0205, CI [-0.0381, -0.0059],
    established harm.

    `Config.comment_grouping` carries the full retraction and the reason "file" is
    kept as a setting anyway. Do not re-derive a case for it from this file.

    Deliberately narrow: the governance payload (`manifest`, `provenance`) is NOT
    part of the benchmark contract and is exported separately via
    `manifest_to_json` / the CLI's `--manifest` flag.

    `description` is `claim` and `failure_scenario`, one blank line apart. It used
    to be `claim` alone, which meant the product published strictly less text than
    the benchmark scored: the judge's prompt hands the adjudicator both fields, so
    every number this project has reported described a comment that was never
    emitted.

    Closing the gap on this side costs no measurement — the judge's view is
    unchanged, so the cached `(claim, golden)` matrix stays valid. Narrowing the
    judge instead would have discarded it.

    No label is added between the two ("Why this matters:", "Impact:"): the text is
    read by other people's judges as well as ours, and inventing a header is a
    style choice the contract has no basis to make.
    """
    # One path, so the harness scores exactly what ships.
    # `published_findings` raises on an unknown strategy rather than falling
    # back to "none": a typo in a config value must not publish the
    # ungrouped arm and let the run be reported as a grouped one.
    from ..compose import published_findings

    published = published_findings(list(out.findings), config)

    comments = []
    for f in published:
        scenario = (f.failure_scenario or "").strip()
        claim = (f.claim or "").strip()
        comment = {
            "file": f.file,
            "line": f.line,
            # A Finding built directly can carry an empty scenario even though the
            # finder schema requires one; join only what is actually there so a
            # missing field never becomes a trailing separator.
            "description": "\n\n".join(part for part in (claim, scenario) if part),
            "severity": f.severity.value,
        }
        if f.fix is not None:
            comment["fix"] = f.fix
        comments.append(comment)
    return {
        "comments": comments,
        "summary": out.summary,
        "risk_score": out.risk_score,
    }


def manifest_to_json(out: ReviewOutput) -> Optional[dict]:
    """Plain-JSON projection of the audit manifest, or None when absent.

    Every field of `AuditManifest` is already primitive by the time Task 26 builds
    it (findings rows flatten enums via `_enum_value`, corridor steps are dicts),
    so `asdict` alone yields a `json.dumps`-safe payload — no custom encoder, no
    wall-clock time, nothing non-deterministic.
    """
    if out.manifest is None:
        return None
    payload = asdict(out.manifest)
    # THE AGREEMENT GATE'S OWN RECORD, beside the manifest rather than folded into it.
    #
    # The manifest describes what the PRIMARY review did — its funnel's `published` is
    # the primary's count, and its `content_hash` covers that. Rewriting those to the
    # post-gate numbers would overwrite one true measurement with another and break the
    # hash; keeping both is the same "two independent sources side by side" that catches
    # self-confirming records elsewhere in this repository.
    #
    # Written here rather than left on the returned object because a record held only in
    # a returned object is not a record: a run that published nothing has to leave behind
    # something that says whether the second reviewer disagreed or never ran.
    if out.agreement is not None:
        payload["agreement"] = dict(out.agreement)
    return payload
