# src/diffox/govern/manifest.py
"""Governance G2/G4 — immutable, content-addressed per-review audit manifest.

Maps to OWASP AISVS AC.9-10 (signed provenance/attestation metadata: models,
inputs, human decision) and NIST TEVV evidence retention: the corridor already
produces the verdict trail, this module is what makes it an exportable,
tamper-evident record.

Determinism rules (load-bearing — the manifest is content-addressed):
  * no `datetime.now()`, no uuid, no set iteration in hashed content;
  * `review_id` is an explicit parameter supplied by the caller;
  * every dict is serialized with `canonical_json` (sorted keys, compact);
  * `content_hash` covers the whole manifest EXCEPT `content_hash` itself.
"""
from __future__ import annotations

from typing import Optional

import hashlib
from dataclasses import asdict

from diffox.govern.canonical import canonical_json
from diffox.config import Config
from diffox.arms import models_of
from diffox.models import (
    AuditManifest,
    Finding,
    GitContext,
    IndependenceAttestation,
    Intent,
    Provenance,
    ReviewInput,
)
from diffox.spec.ledger import LEDGER_NOTE_PREFIX, load_spec_ledger

#: Config fields the manifest and `review_id` both leave out: the judge is not a
#: reviewer. Kept beside the version so the two exclusions cannot drift apart.
_JUDGE_FIELDS = frozenset({"judge_model", "judge_models"})

#: "2" since 2026-08-15: the manifest gained a `policy` block. A schema addition is
#: additive for a reader that ignores unknown keys, but a version that does not move
#: cannot tell a v1 record (models only) from a v2 one (models + policy) — and the
#: whole point of the change is that a reader must be able to see which policy ran.
#: "3" since 2026-08-16: the manifest gained a `funnel` block, for the reason the
#: version keeps moving — a reader must be able to see what the record now contains.
#: This addition is the one that makes an EMPTY record readable: a v2 manifest with no
#: findings does not say whether the diff was clean or whether every lens call failed,
#: and those are the two most different outcomes the pipeline has.
#: "4" since 2026-08-16 (same day, second fix): `findings` widened from "what the
#: corridor ruled on" to "that plus every dedup-absorbed loser" (Task 4), and
#: `after_corridor` kept computing `len(findings)` — so on essentially every review
#: after Task 4 it read identical to `raw_candidates`, permanently, which is the same
#: "empty record vs. dead pipeline" confusion "3" exists to prevent, now aimed at the
#: single largest gate in the pipeline. A v3 reader treats `after_corridor` as "the
#: corridor's own input size"; a v4 reader must not, because the field's definition
#: changed under it without the key changing. `dedup_absorbed` is new alongside it.
#: "5" since 2026-08-16 (same day, third fix): the funnel gained `stages`, a
#: per-stage entered/killed breakdown derived from `Finding.trace`. Without it the
#: record named only two checkpoints (`raw_candidates`, `after_corridor`) and the
#: gate that kills the most TRUE findings — the cross-lens agreement FLOOR, 52 of 58
#: kills on the shipped holdout — never appeared anywhere in it. One version per
#: shape change, never two shapes under one number: "4" already changed what
#: `after_corridor` means, so this addition takes its own number rather than riding
#: along on that one.
#: "6" since 2026-08-17: the funnel gained `coverage`, the baseline the Layer 2
#: coverage sweep is judged against. 244 of 291 changed files (83.8%) received zero
#: anchored findings on the shipped holdout, and 9 of the 16 resolvable
#: never-produced goldens live in one of them — but that number came from an ad-hoc
#: replay and no artifact the engine writes carried it. `coverage` is `None` when
#: the caller did not report `changed_files`, for the same reason `lens_yields`
#: does: a caller that stayed silent has not told us zero files were covered, and
#: writing `0/0` would turn a missing measurement into a measured one. See
#: `_coverage` and `test_the_funnel_records_which_changed_files_got_attention`.
#: "7" since 2026-08-18, four fixes to the blocks "5" and "6" added, each of which
#: made the record say something the run did not do — so one version rather than
#: four, because they ship together and a reader cannot receive them apart.
#: `raw_candidates` now includes the deterministic detectors, which reach the
#: corridor without passing through `lens_yields`; before this it could read LOWER
#: than `after_corridor` and print `0 raw -> 1 published`. `stages` gained `rescued`
#: and takes its order from `corridor.STAGE_ORDER` instead of first encounter, which
#: was data-dependent and could publish an order the corridor cannot execute.
#: `coverage` no longer drops dedup-absorbed rows, which erased attention on
#: cross-file merges. `coverage.zero_yield_lens_calls` is renamed
#: `zero_yield_lenses`, which is what it counts.
#: "8" since 2026-08-25: the funnel gained `spec_source` and `spec_rules`. The record
#: could not answer "did this review have a spec, and from which file" — so "the
#: customer has no spec" and "we read their pointer file" were the same row, which is
#: the distinction the spec resolver added that day exists to make: the first spec name
#: is often a POINTER at the real one, and the ledger parsed a path string into zero
#: rules with no artifact able to say so. `spec_rules` is `None` when there was no spec
#: text to ask about and an int (`0` included) when the ledger read one; a v7 reader
#: cannot tell a record written without these keys from a run that had no spec, which
#: is why this addition takes its own number.
#: "9" since 2026-08-26: the funnel gained `context_delivery`. `changed_files` says
#: what the review was ABOUT and the summary said "N files read with content", and both
#: describe what `prepare` COLLECTED. Between collection and a lens sits
#: `hunt.ensemble._truncate`, cutting the rendered prefix at `max_context_chars` — on
#: one of this project's own pull requests that was 343,195 characters of file context
#: against a 60,000 budget, and no field named which files fell off the end. So "no
#: defect in this file" and "this file never reached a lens" were one row. A v8 reader
#: cannot tell a record written without the key from a run whose whole context was
#: delivered, which is why it takes its own number.
#: "10" since 2026-09-07: the funnel gained `corridor_failures`. VERIFY's own losses
#: used to be filed under `lens_failures`, where every reader counts LENSES — the
#: CLI's "N lens(es) did not run", the hosted service parsing that number into
#: `EngineRun.dead_lenses`, and the panel rendering it as a skipped agent — so a
#: review whose lenses all ran and whose K1 call died recorded a casualty nobody
#: could name. Splitting them means a v9 record's `lens_failures` and a v10 record's
#: are two different populations, which is exactly what a version exists to say.
#: "11" since 2026-09-16: the funnel gained `anchor_methods`, `spec_sha256` /
#: `rules_sha256`, and per-file rows under `coverage.items`. All three are the same
#: lesson, learned three ways on 2026-09-15: a record that keeps only a total cannot
#: answer the question the total was a summary OF.
#:   * `anchor_methods` — the field was present on 108 of 2851 stored runs (3.8%), so
#:     "how often does the ladder fail" could not be answered without buying an arm.
#:   * the two hashes — `spec_rules` counts rules and `spec_source` names a file, so
#:     two reviews with the same count and different TEXT were indistinguishable.
#:   * `coverage.items` — `files_with_findings` is a count, so "which changed file got
#:     no attention" needed a second source. Deliberately NOT a per-file
#:     `selected -> completed|failed` lifecycle: this engine dispatches one pack, not
#:     one call per file, so there is no per-file execution to succeed or fail and
#:     claiming otherwise would invent a record.
#: "12" since 2026-09-21: the funnel gained `grammar_missing`. From 2026-08-31 the
#: hosted worker loaded no tree-sitter grammar (its user's home named a directory the
#: move to `/opt/diffox` left behind), and every hosted review since recorded
#: `detector_yields: {}` and delivered an empty CHANGED SYMBOLS exactly as a diff with
#: nothing in it would. An eleven record without the key cannot say which it was.
#: "13" since 2026-10-08: the funnel gained `sensitivity` and `selector` — the tier the publish rule applied and the
#: score it decided by (`calibrate/sensitivity.py`). A twelve record cannot say whether a review ran at the
#: measured threshold or at an installation's raised one, and the service's gate reads which.
#: "14" since 2026-10-12: the manifest gained `intent`, the sentence and change type the review inferred before
#: it hunted. A thirteen record holds the corridor's kills and not what they were judged against.
#: "15" since 2026-10-15: the funnel gained `repo_check` — whether the repository check ran on what the review
#: published, why not when it was asked and did not, and what it found (`verify/repo_check.py`) — and `stages`
#: counts a `REPO_CHECK` refutation as `rescued`, never `killed`, because the refuted finding is still published.
#: A fourteen record cannot say whether a published finding was checked against the repository at all.
#: "16" since 2026-10-21: the funnel gained `units` and `unread_files` — how many units the lite pipeline read, and every
#: changed file whose change no model was shown; `None` on both for a review that read no units. Two kinds of file are in it:
#: the files of the units past its ceiling (`lite/units.units_of`), and a file whose own diff is over
#: `lite/units.MAX_FILE_DIFF_CHARS`, which is named in its unit and not shown (`lite/units.capped`,
#: `lite/units.oversize_files`). Each file is named once.
#: "17" since 2026-10-22: the funnel gained `dead_unit_files` — the files of each lite unit whose looks failed, keyed by the
#: label `lens_failures` records that unit under. The label is a working name no reader is shown; what a reader is told is
#: which files could not be read (`comment/badges.lost_reading`), and a sixteen record cannot say which files those were.
#: "18" since 2026-10-25: the funnel gained `spec_commit` — the commit the rules were read at (`ReviewInput.agents_md_commit`).
#: `spec_source` named the file and nothing named the tree: the hosted review moved the rules from the merge base to the base
#: branch's tip that day, and a seventeen record cannot say which of the two, or which commit of either, a review ran under.
#: "19" since 2026-10-26: a `REPO_CHECK` refutation is a kill. The refuted finding leaves the published list
#: (`review._assemble`: a refuted finding is posted nowhere), so `stages` counts it `killed` where a fifteen to
#: eighteen record counted the same refutation `rescued` — and published it. An eighteen record's `rescued` at
#: `REPO_CHECK` is a finding that reached the pull request; a nineteen record's `killed` there is one that did not.
#: "20" since 2026-11-07: the funnel gained `review_md_source` and `review_md_sha256`, and `input_hashes` gained `review_md`
#: — the root `REVIEW.md` the look sends beside the rules file from that day (`look.pipeline.rules_sections`). A nineteen
#: record cannot say whether a review ran under one: nothing read the file before.
#: "21" since 2026-11-24: `funnel.rules_sha256` is `None` on every review. It hashed the lens engine's per-language rule
#: documents (`hunt/rules.rules_for`, chosen by the changed files), and the look never sends them, so every look review
#: recorded the hash of a text it was not given. `None` is the field's own rule for a text a review had none of
#: (`_spec_hashes`). A twenty record's hash describes those documents, never what the look read; a twenty-one record's
#: `None` says nothing was hashed.
#: "22" since 2026-11-25: the `policy` block no longer names an engine and `models` names three seats. `Config.pipeline`
#: went with the lens engine's other settings (step 6b-5 of the one-engine removal): the look is the one engine, so a
#: twenty-two record's engine is the look, where an older record's `policy.pipeline` names `lenses` or `look`; and the
#: lens settings and seats left both blocks, so a twenty-two `policy` holds what `Config` still has and `models` its
#: finder, mechanical and verify seats, where an older record's carried a second finder, a dedup model, a judgment seat
#: and the repository check's two models beside them.
#: "23" since 2026-12-03: `funnel.dedup_absorbed` and `funnel.stages` are `None` on every review. They were derived from
#: the corridor's trace steps, and the corridor and dedup that stamped those steps went with the lens engine on
#: 2026-11-24, so every look review wrote `0` and `[]`: "the stage ran and removed nothing" for a stage that never ran,
#: which `CLAUDE.md` names the most expensive defect class here. `funnel.after_corridor` is `None` for the same reason:
#: it counted what the corridor ruled on, and every look review wrote its own count of findings there. A twenty-two
#: record's `0`, `[]` and count on a look review mean nothing ran; a twenty-three record's `None` says so. Its one reader
#: on a look review (the hosted service's stage row) asks `raw_candidates` alone since; the service's other reader
#: never reached it on one, a look review recording no corridor at all.
#: "24" since 2026-12-03: the `policy` block no longer holds `max_context_chars`, `max_dependency_chars`,
#: `file_window_radius` or `max_graph_callers`. They sized the lens engine's rendered prefix, nothing read them after
#: 2026-11-25, and they left `Config`; `policy` is `vars(config)`, so a twenty-three record holds the four with the
#: values nothing used, and a twenty-four record holds none of them.
#: "25" since 2026-12-04: the funnel gained `leads` — how many leads the look was sent, each kind with too many names to
#: search, and whether the stage's deadline cut it (`look.pipeline.leads_record`). The stage was unbounded until then: a
#: pull request that deleted 329 test files held its review past the engine's time limit inside it, and a twenty-four
#: record cannot say whether a review's look was sent none of its leads because none were found or because they were cut.
MANIFEST_VERSION: str = "25"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _enum_value(value):
    """Enums serialize by `.value`; plain strings/None pass through."""
    if value is None:
        return None
    return getattr(value, "value", value)


def _git_payload(review_input: ReviewInput, git: Optional[GitContext] = None) -> dict:
    """The git-derived context as a hashable dict.

    `git` is the `GitContext` the context pack ALREADY derived from these inputs; when
    it is handed in, nothing is re-derived. Without it the payload is rebuilt from the
    same inputs — same function, same arguments, same bytes — which is what the
    callers that have no pack (tests, `review_id_for` on its own) still do.

    🔴 IT USED TO BE REBUILT UNCONDITIONALLY, AND THREE TIMES PER REVIEW: here, in
    `review.review_id_for` and in `packer.build_context_pack`, each a fresh `git log`
    per file and a fresh `git blame` per changed range, sequentially, on the review's
    critical path — for a value that is byte-identical every time by this module's own
    determinism contract. `CLAUDE.md`: two halves of one operation are derived from one
    resolved value. `tests/context/test_git_context_is_derived_once_and_blamed_per_file.py`
    counts the subprocesses a whole review starts.
    """
    if git is None:
        from ..context.diff import changed_ranges, parse_diff
        from ..context.git_context import git_context

        git = git_context(review_input, changed_ranges(parse_diff(review_input.diff)))
    return {
        "blame": dict(git.blame),
        "file_history": {k: list(v) for k, v in git.file_history.items()},
        "prior_pr_comments": list(git.prior_pr_comments),
    }


def _finding_row(f: Finding, published: bool) -> dict:
    """Compact, audit-facing projection of a Finding (no prose, no fix patch).

    `published` is the attention-budget disposition, and it belongs in the hashed
    record. Without it, one diff reviewed at budget 5, 1 and 0 published three, one
    and zero findings while emitting BYTE-IDENTICAL manifests: an auditor holding a
    single export saw three findings with clean corridor traces and no way to tell
    that none reached a human. The sibling record `learn/capture` already carries
    this flag per row, and writing two runs of the same review into one capture file
    produced the same review_id + finding_id with contradictory published labels —
    the training-label poisoning `review()` says it exists to avoid.
    """
    return {
        "id": f.id,
        "file": f.file,
        "line": f.line,
        "severity": _enum_value(f.severity),
        "category": _enum_value(f.category),
        "verdict": _enum_value(f.verdict),
        "published": published,
        "tags": asdict(f.tags) if f.tags is not None else {},
        # WHICH STANDARD THIS FINDING WAS HELD TO. Two verdicts reading CONFIRMED can
        # now mean two different things — a defect confirmed by K3 walking an
        # execution, or a discrepancy confirmed by KQ finding its second span
        # verbatim — and an audit record that cannot distinguish them is claiming a
        # uniformity that does not exist. The corridor trace carries the stages, but
        # a reader should not have to reconstruct the standard from stage names.
        #
        # `_enum_value` is not used: this is a plain str on the dataclass, and it is
        # never None (the field is defaulted), so an old Finding built positionally
        # still projects to "defect" rather than to null.
        "evidence_class": f.evidence_class,
    }


def _assert_unique_ids(findings: list[Finding]) -> None:
    """The corridor map is keyed by finding id; collisions would silently drop evidence.

    An audit record that quietly loses a finding's verdict trail is worse than no
    record, so this is a hard failure rather than a best-effort merge.
    """
    seen: set[str] = set()  # membership only, never iterated -> stays deterministic
    for f in findings:
        if not f.id:
            raise ValueError(
                f"empty finding id for {f.file}:{f.line}; run dedup_cluster (Task 13) to "
                "assign stable ids before building the audit manifest"
            )
        if f.id in seen:
            raise ValueError(
                f"duplicate finding id {f.id!r}; the manifest corridor map would silently "
                "drop one finding's trace"
            )
        seen.add(f.id)


def _anchor_record(findings: list[Finding]) -> dict:
    """How every finding got its position, and how many were re-filed to get it.

    DERIVED, NEVER `None`: it is computed from the `findings` `build_manifest` requires,
    not reported by an optional keyword a caller may skip. A review with no
    findings writes a real, measured `{}` and `0`.

    WHAT ITS ABSENCE COST. `Anchor.method` has been on every finding for months and
    was recorded only by a script outside the package, so the question "how often does
    the deterministic ladder fail on the shipped finder seat" could not be answered from
    the record: counted 2026-09-15, the field was present on 108 of 2851 stored runs.
    An unanchored finding was killed by `k0_mechanical` (until 2026-11-24), so that
    number was a recall loss nobody could size — and the designed recovery sat
    unreachable the whole time because no measurement could argue for wiring it.

    `relocated` counts `relocate_across_files` firing. It is the only way to know what
    that arm buys: the finding it saves would otherwise be unanchored, which is to say
    absent from every count except this one.
    """
    methods: dict[str, int] = {}
    for f in findings:
        key = f.anchor.method if f.anchor is not None else "no-anchor"
        methods[key] = methods.get(key, 0) + 1
    return {
        "methods": methods,
        "relocated": sum(
            1 for f in findings
            if f.anchor is not None and f.anchor.relocated_from
        ),
    }


def _spec_hashes(review_input: ReviewInput) -> dict:
    """Content hashes of the rule texts this review was sent: the spec's, and `rules_sha256`, which is `None`.

    `spec_rules` counts and `spec_source` names, so two reviews that loaded different
    CLAUDE.md TEXT under the same rule count were indistinguishable in the record —
    and the rules are input to every lens, so that is the config most able to move a
    result while looking unchanged. A measurement was spent on exactly this absence:
    nine stored corridor arms recorded no configuration at all, and a rerun of one of
    them returned a third of its kills with nothing able to say why.

    EACH FIELD IS TAGGED WITH ITS ROLE BEFORE HASHING. Concatenating bare texts lets
    two structurally different configurations collide — a spec whose last rule is
    another's first, say — and a hash that can collide is worse than no hash, because
    it asserts sameness.

    `None` for a text this review had none of, never a hash of the empty string: an
    absent spec and an empty one are two different claims, and only one of them is
    about the repository under review.

    `rules_sha256` IS THAT `None` SINCE MANIFEST "21": it hashed the lens engine's
    per-language rule documents, and the look sends none of them. THE KEY STAYS, so
    the funnel keeps the shape every stored record has.
    """
    out: dict[str, Optional[str]] = {"spec_sha256": None, "rules_sha256": None}
    if review_input.agents_md.strip():
        rules = load_spec_ledger(review_input).rules
        # THE MARKER ELEMENT IS WHAT MAKES THIS INJECTIVE, and it is here because the
        # paragraph above was written and then broken two lines below it: `source or ""`
        # hashed an ABSENT source and an EMPTY one to the same digest, so the one field
        # `_spec_record` still reports separately became unreadable from the hash. A
        # name cannot be `absent`-and-also-a-path, so the pair is unambiguous whatever
        # the third element holds.
        source = review_input.agents_md_source
        out["spec_sha256"] = _sha256("\x00".join(
            ["spec", "absent" if source is None else "named", source or ""]
            + [f"rule\x00{r}" for r in rules]))
    return out


def _coverage(
    changed_files: Optional[list[str]],
    findings: list[Finding],
    lens_yields: Optional[dict[str, int]],
) -> Optional[dict]:
    """Attention coverage: how much of the change anyone actually looked at.

    A file counts as covered only when a finding ANCHORED there — `anchor.start_line
    > 0` is the engine's own sentinel for positioned (`report._positioned`), and an
    unanchored finding names a file without having found a place in it.

    `None` when the caller did not supply the changed-file list. Zero covered files
    out of a KNOWN N is a measurement; out of an unknown N it is not, and writing
    0/0 would turn a missing measurement into a measured value.

    DEDUP-ABSORBED ROWS COUNT, and an earlier revision excluded them on an argument
    that is false for the merge that matters. The argument was that an absorbed row is
    "a duplicate of something a lens ALSO reported as the winning representative", so
    counting it widens the population in a flattering direction. That holds for the
    same-file merges — and for those the exclusion also changes nothing, because the
    representative already covers the file. It did not hold for `_same_pattern`
    (`verify/k0_mechanical.py`, until 2026-11-24), whose FIRST LINE was `if a.file == b.file: return False`:
    a cross-file merge is by construction a finding anchored in a DIFFERENT file, and
    excluding it erased real attention. Measured on four changed files each carrying the
    same exact-anchored `forEach(async ...)` finding — the case k0_mechanical documents —
    the filtered answer was 1 of 4 where the honest one is 4 of 4, and a stored run
    holds a live instance (a finding whose evidence reads
    `dedup: same defect also at .../wipemycalother/lib/reschedule.ts:125`).
    The direction of the error is the damaging one: it INFLATES the "244 of 291 changed
    files got zero attention" figure the Layer 2 sweep is aimed at, sending it to hunt in
    files the engine already anchored in.

    The 83.8% baseline is unaffected and still reproducible: it was replayed from
    `record_version: 2` artifacts, which predate Task 4 and contain no absorbed rows at
    all, so no filter here can change what those files yield.
    """
    if changed_files is None:
        return None
    covered = {
        f.file for f in findings
        if f.anchor is not None and f.anchor.start_line > 0 and f.file
    }
    # PER FILE, because `files_with_findings` is a count and the question a reader
    # brings is "which changed file got no attention". Rows follow `changed_files`'
    # own order, so the record reads like the diff rather than like a dict.
    #
    # DELIVERY IS NOT REPEATED HERE. `funnel.context_delivery` already names which
    # files reached a lens whole, partially, or not at all; copying that per row would
    # be one derivation written twice, and the copy nobody exercises is the one that
    # rots. A reader joins the two by path.
    per_file = {p: {"findings": 0, "anchored": 0} for p in changed_files}
    off_diff = 0
    for f in findings:
        row = per_file.get(f.file)
        if row is None:
            # A finding filed on a file the diff never touched — a lens naming a
            # blast-radius or graph file. `files_with_findings` intersects it away
            # silently; counted here so the drop is a number rather than a silence.
            off_diff += 1
            continue
        row["findings"] += 1
        if f.anchor is not None and f.anchor.start_line > 0:
            row["anchored"] += 1
    return {
        "changed_files": len(changed_files),
        "files_with_findings": len(covered & set(changed_files)),
        "findings_off_diff": off_diff,
        "items": [{"file": p, **per_file[p]} for p in changed_files],
        # LENSES, NOT CALLS, and the name says so since it was measured saying
        # otherwise. `_merge_draw_telemetry` SUMS a lens's yield across draws, so a lens
        # that produced nothing on draw 1 and one finding on draw 2 lands here as a
        # non-zero and its dead call disappears. Reachable on the shipped default, not
        # only under `--hunt-samples 2`: `_hunt_with_redraw` draws a second time whenever
        # a lens died and the pool came back empty. Measured with `hunt_samples=2`: 10
        # zero-yield calls on draw 1 and 4 on draw 2 were recorded as "4" for 14 real
        # ones. The value is a per-lens union bounded by `lenses_run`, and calling it a
        # count of CALLS systematically under-reported exactly the lens deaths it exists
        # to surface.
        "zero_yield_lenses": (
            None if lens_yields is None
            else sum(1 for n in lens_yields.values() if n == 0)
        ),
    }


def _spec_record(review_input: ReviewInput) -> tuple[Optional[str], Optional[int]]:
    """(which file the spec came from, how many rules the ledger found in it).

    DERIVED HERE RATHER THAN REPORTED BY THE CALLER, because both halves are already
    on the required `ReviewInput` and a second channel for the same fact is how the
    two drift: `review()` would have to remember to pass a count that
    `spec/ledger.load_spec_ledger` computes from the very text the manifest already
    hashes as `input_hashes["spec"]`.

    THE COUNT IS `None` ONLY WHEN THERE WAS NO TEXT TO ASK ABOUT. A spec that exists
    and yields nothing is a measured `0` — an 11-byte `@`-import line is exactly that,
    and reading it as "no spec" is the confusion this pair was added to end. The name
    is passed through as reported: `harness/prepare._spec` returns `("", None)` for a
    repository with no spec file, so text and name go absent together on the shipped
    path, and a hand-built `ReviewInput` that names a file without carrying its text is
    recorded as it was given rather than repaired.

    THE CAP NOTE IS NOT A RULE AND IS NOT COUNTED. `_dedupe_and_cap` appends
    `[diffox ledger] N rule(s) omitted/truncated` INTO the list the ledger returns
    whenever `MAX_RULES` or `MAX_RULE_CHARS` fires, and `spec_conditions` popped that
    line before numbering (until it went on 2026-11-25) — so counting the raw length would make this the one reader
    in the tree that calls the note a rule, and the artifact would over-report by one
    exactly when a spec is big enough for the count to matter. Reachable, not
    theoretical: a customer spec several times the size of a typical one trips one cap
    or the other routinely. Pinned by
    `test_the_funnel_does_not_count_the_ledgers_cap_note_as_a_rule`.
    """
    text = review_input.agents_md
    if not text.strip():
        return review_input.agents_md_source, None
    rules = load_spec_ledger(review_input).rules
    return review_input.agents_md_source, sum(
        1 for rule in rules if not rule.startswith(LEDGER_NOTE_PREFIX)
    )


def _funnel(
    findings: list[Finding],
    published_count: int,
    lens_yields: Optional[dict[str, int]],
    lens_failures: Optional[list[tuple[str, str]]],
    lens_skipped: Optional[list[str]],
    finder_drops: Optional[list[tuple[str, str, int]]],
    redrew: bool,
    changed_files: Optional[list[str]] = None,
    detector_yields: Optional[dict[str, int]] = None,
    spec_source: Optional[str] = None,
    spec_rules: Optional[int] = None,
    context_delivery: Optional[dict] = None,
    corridor_failures: Optional[list[tuple[str, str]]] = None,
    spec_hashes: Optional[dict] = None,
    grammar_missing: Optional[list[str]] = None,
    sensitivity: Optional[str] = None,
    selector: Optional[str] = None,
    repo_check: Optional[dict] = None,
    units: Optional[int] = None,
    unread_files: Optional[list[str]] = None,
    dead_unit_files: Optional[dict[str, list[str]]] = None,
    leads: Optional[dict] = None,
    spec_commit: Optional[str] = None,
    review_md_source: Optional[str] = None,
    review_md_sha256: Optional[str] = None,
) -> dict:
    """The stage-by-stage counts that make an empty review readable.

    `None` RATHER THAN `0` FOR ANYTHING THE CALLER DID NOT REPORT, for exactly the
    reason `build_manifest` gives about `published=None`: a caller that stayed silent
    has not told us the finder produced nothing, and writing `0` would turn a missing
    measurement into a measured value. That substitution is a defect class this
    repository has paid for repeatedly — an absent key read as a value once printed
    "100% saving" next to 58 minutes of work.

    `after_corridor`, `dedup_absorbed` AND `stages` ARE `None` ON EVERY REVIEW, since manifest
    "23": the dedup and the corridor they counted went with the lens engine on 2026-11-24, so a
    count, a `0` or a `[]` would say "the stage ran" about a stage that never ran
    (`test_the_stages_the_look_never_runs_are_recorded_as_none`).

    `spec_source` and `spec_rules` are the ONE EXCEPTION to every field going `None` on a
    silent caller (`test_funnel_reports_none_not_zero_when_the_caller_stays_silent`), and they
    are exceptions in the derived fields' direction rather than in their own: `build_manifest` derives them from the
    required `review_input` (see `_spec_record`), so `None` there means "this review
    had no spec", never "nobody said". A caller reaching `_funnel` directly and passing
    neither still gets `None` for both, which is the honest answer for that caller too.
    `spec_commit` beside them is NOT one of the exceptions: its `None` is a payload that
    named no commit, which is "nobody said" exactly.
    """
    return {
        # The one number that separates a clean diff from an outage. A full roster run
        # with no failures and no candidates is clean code; zero run, or every one of
        # them failing, is a pipeline that never looked. NOT compared against a literal
        # count: `active_lenses` gates the roster on the evidence a diff carries, so
        # the honest reading is `lenses_run` beside `lens_failures`, never a magic 13.
        "lenses_run": None if lens_yields is None else len(lens_yields),
        "lens_yields": None if lens_yields is None else dict(lens_yields),
        # Kept as PAIRS, not a count: "which lens, and what did it say" is what turns a
        # zero into a diagnosis, and a bare number would need a second source to read.
        "lens_failures": None if lens_failures is None else [list(x) for x in lens_failures],
        # VERIFY's own losses, in their own column. They used to be filed under
        # `lens_failures`, where every reader counts LENSES — so a review whose lenses
        # all ran and whose K1 call died recorded a dead lens nobody could name. Pairs
        # rather than a count, for the reason above; `None` on a silent caller, for the
        # reason at the top.
        "corridor_failures": (
            None if corridor_failures is None else [list(x) for x in corridor_failures]),
        # WHAT A UNITS PIPELINE READ (the look's run; lite's and ultra-lean's until 2026-11-23), beside what died: the units it read — a dead one is in
        # `lens_failures` as `lite unit <i>` — and every changed file whose change no model was shown, NAMED for the reason the
        # failures are pairs: "which files went unread" is the reader's question. `[]` is every file read; `None` on
        # both for a review that reads no units, every lens review, and for a silent caller.
        "units": units,
        "unread_files": None if unread_files is None else list(unread_files),
        # AND THE FILES OF EACH UNIT THAT DIED, keyed by the label `lens_failures` records it under (`lite unit <i>`): the
        # label is a working name, and a reader is told which FILES could not be read (`comment/badges.lost_reading`). Kept
        # apart from `unread_files`, which no model was ever shown — these were sent, and the looks failed. `{}` is a lite
        # review that lost no unit; `None` a review that reads no units, and a silent caller.
        "dead_unit_files": (None if dead_unit_files is None
                            else {label: list(files) for label, files in dead_unit_files.items()}),
        # WHAT BOUNDED THE LEADS (`look.pipeline.leads_record`): `items` sent, the kinds `unsearched` for having more names
        # than `look.leads.MAX_SEARCHED`, and whether `look.leads.DEADLINE_S` `cut` the stage. A look sent no leads reads
        # `items` 0 however it came to none, and the other two say how. `None` for a silent caller.
        "leads": None if leads is None else {"items": leads["items"], "unsearched": list(leads["unsearched"]),
                                             "cut": leads["cut"]},
        # NAMED, not counted, for the same reason `lens_failures` keeps its pairs: the
        # question a reader has is "which subject went unexamined", and a bare number
        # needs a second source to answer it. `lenses_run + len(lens_skipped)` is the
        # config-eligible roster, so the two together say whether a small `lenses_run`
        # was a quiet diff or a gate.
        "lens_skipped": None if lens_skipped is None else list(lens_skipped),
        "finder_drops": None if finder_drops is None else [list(x) for x in finder_drops],
        # THE DETECTORS, counted separately from the lens roster. They are `Finding`s
        # like any other and take the whole corridor, but they are not lenses: folding
        # them into `lens_yields` would inflate `lenses_run`, which exists to separate a
        # clean diff from a dead roster. `None` when the caller did not report them, the
        # same rule every other optional field here follows.
        "detector_candidates": (
            None if detector_yields is None else sum(detector_yields.values())),
        "detector_yields": None if detector_yields is None else dict(detector_yields),
        # THE LANGUAGES WHOSE GRAMMAR DID NOT LOAD, which is what an empty
        # `detector_yields` and an empty CHANGED SYMBOLS could not say for themselves.
        # `[]` is every grammar this review needed having loaded; a name is a language
        # whose files reached no symbol, no caller and no detector.
        "grammar_missing": None if grammar_missing is None else list(grammar_missing),
        # THE TIER AND THE SCORE THE PUBLISH RULE RAN AT (`calibrate/sensitivity.py`, deleted with the lens engine on
        # 2026-11-24, so `None` on every look review): `high` for a review that ran a selector with no tier set, and
        # `single` or `union`. BOTH `None` WHEN NO SELECTOR RAN, which is not
        # High: a record that cannot tell "no tier applied" from "the stage never ran" is the class this block
        # exists against. `None` on a silent caller, the rule at the top.
        "sensitivity": sensitivity,
        "selector": selector,
        # THE REPOSITORY CHECK (`verify/repo_check.py` until 2026-11-24), as `ReviewOutput.repo_check` holds it: `None`
        # when the configuration did not ask for it, `{"ran": False, "why_not": ...}` when it asked and the review could
        # not run it, and the stage's counts and failures when it ran. Three records, because "nothing was refuted", "the
        # check was off" and "the check could not run" publish the same findings and are three different facts. `None` on
        # every review since the check went with the lens engine (`review._assemble`); `Config.repo_check`, which the
        # `policy` block recorded beside it, went on 2026-11-25.
        "repo_check": None if repo_check is None else dict(repo_check),
        # lenses + detectors -> raw -> deduped/verified -> published. Counted BEFORE
        # dedup collapsed duplicates.
        #
        # THE DETECTOR TERM IS NOT COSMETIC. Summing the lens yields alone let
        # `raw_candidates` read LOWER than `after_corridor`, because a detector finding
        # reaches the corridor without ever having been counted here. Reproduced through
        # the full `review()` on a diff adding a duplicate method, every lens returning
        # no findings, under the shipped `deterministic_detectors=True`: `raw_candidates:
        # 0` and `after_corridor: 1` and `published: 1`, rendered into the PR summary as
        # `11 lenses -> 0 raw -> 1 verified -> 1 published`. `raw_candidates: 0` is the
        # value this block reserves for a clean diff or a dead pipeline, printed beside a
        # comment a human was about to read — the exact confusion the funnel exists to
        # remove.
        "raw_candidates": (
            None if lens_yields is None
            else sum(lens_yields.values()) + sum((detector_yields or {}).values())),
        # WHAT THE CORRIDOR RULED ON (representatives only), WHAT DEDUP ABSORBED and, per
        # corridor stage, how many entered, were killed or were rescued — counted from the
        # findings and the trace steps dedup and the corridor stamped. Both went with the lens
        # engine on 2026-11-24 and nothing stamps a step since, so `None`: the stage did not
        # run, never a count, a `0` or a `[]`, which read as "it ran" (manifest "23"). A stored
        # record from before keeps its counts. The hosted service's stage row on a pull request
        # reads `raw_candidates` alone for that reason.
        "after_corridor": None,
        "dedup_absorbed": None,
        "stages": None,
        "published": published_count,
        "redrew": redrew,
        # None unless the caller reports `changed_files`, for the same reason
        # `lens_yields` and friends are — see `_coverage`.
        "coverage": _coverage(changed_files, findings, lens_yields),
        # WHICH FILE THE RULES CAME FROM, and how many the ledger parsed out of it.
        # The pair is what keeps "the customer has no spec" apart from "we read their
        # pointer file": until 2026-08-25 the resolver took the first spec NAME that
        # EXISTED, and the widespread convention leaves a pointer at that name, so the
        # ledger parsed zero rules out of a path string and no artifact said anything
        # about it. `spec_source` names the file the text actually came from, which is
        # not always the name that was asked for and is derivable from nothing
        # downstream; `spec_rules` is a MEASURED count, `0` included, and `None` only
        # when there was no spec text to ask the ledger about.
        # It counts what the ledger PUBLISHES as rules: the cap note the parser appends
        # when `MAX_RULES`/`MAX_RULE_CHARS` fires is excluded, exactly as
        # `spec_conditions` excluded it before numbering. See `_spec_record`.
        # WHAT REACHED A LENS. `changed_files` above says what the review was ABOUT;
        # this said which of those files a lens could actually read, because the
        # rendered prefix was cut at `max_context_chars` and the cut named nobody. The
        # look sends no prefix, and the packer renders none since 2026-11-25, so every
        # look review writes `None` (`review._assemble`). `None` when the caller did not
        # report — a review whose context nobody measured must not read as a review that
        # delivered nothing.
        "context_delivery": context_delivery,
        "spec_source": spec_source,
        "spec_rules": spec_rules,
        # AND THE COMMIT THE RULES WERE READ AT (`ReviewInput.agents_md_commit`), which neither
        # the name nor the count can say and which moves under the same text: a later round, a
        # retarget, a base branch that moved on. Without it a review's rules could not be traced
        # to the tree that held them, and an audit of "whose rules did this review run under"
        # had a file name and nothing to read it at. `None` for a payload that did not say.
        "spec_commit": spec_commit,
        # THE REVIEW INSTRUCTIONS THE LOOK WAS SENT (`ReviewInput.review_md`, read at `spec_commit` with the rules): the
        # file that held them and the hash of their text — both `None` when the review had none, as `spec_sha256` is
        # `None` for an absent spec rather than the hash of an empty string.
        "review_md_source": review_md_source,
        "review_md_sha256": review_md_sha256,
        # DERIVED FROM `findings`, so it joins the never-`None` trio rather than the
        # optional-keyword fields around it. See `_anchor_record`.
        "anchor_methods": _anchor_record(findings),
        # `None` for a caller that reached `_funnel` directly and passed nothing —
        # the rule every optional field here follows. `build_manifest` always passes
        # it, and its own two members are `None` per absent text.
        **(spec_hashes if spec_hashes is not None
           else {"spec_sha256": None, "rules_sha256": None}),
    }


def _intent_record(intent: Optional[Intent]) -> Optional[dict]:
    """The two fields, or `None` when nobody handed an intent — never an empty sentence standing in for one."""
    if intent is None:
        return None
    return {"summary": intent.summary, "change_type": intent.change_type}


def _content_addressed(manifest: AuditManifest) -> AuditManifest:
    payload = asdict(manifest)
    payload.pop("content_hash")
    manifest.content_hash = _sha256(canonical_json(payload))
    return manifest


def build_manifest(
    review_id: str,
    review_input: ReviewInput,
    findings: list[Finding],
    config: Config,
    prov: Provenance,
    att: IndependenceAttestation,
    published: Optional[list[Finding]] = None,
    *,
    lens_yields: Optional[dict[str, int]] = None,
    lens_failures: Optional[list[tuple[str, str]]] = None,
    lens_skipped: Optional[list[str]] = None,
    corridor_failures: Optional[list[tuple[str, str]]] = None,
    finder_drops: Optional[list[tuple[str, str, int]]] = None,
    redrew: bool = False,
    changed_files: Optional[list[str]] = None,
    detector_yields: Optional[dict[str, int]] = None,
    context_delivery: Optional[dict] = None,
    git: Optional[GitContext] = None,
    grammar_missing: Optional[list[str]] = None,
    sensitivity: Optional[str] = None,
    selector: Optional[str] = None,
    intent: Optional[Intent] = None,
    repo_check: Optional[dict] = None,
    units: Optional[int] = None,
    unread_files: Optional[list[str]] = None,
    dead_unit_files: Optional[dict[str, list[str]]] = None,
    leads: Optional[dict] = None,
) -> AuditManifest:
    """Build the content-addressed manifest for one review run.

    The funnel arguments are KEYWORD-ONLY and every one of them is optional, so the
    dozens of existing call sites (tests, tools) keep working and record `None` — an
    honest "not reported" — instead of a fabricated zero.

    `changed_files` is the list the diff itself resolved (`ContextPack.changed_ranges`
    at the `review.py` call site) — not re-parsed here, per CLAUDE.md: two halves of
    one operation must be derived from one resolved value.
    """
    # Identity first (a Finding is mutable and unhashable-by-value), id string as a
    # fallback for callers that rebuild objects. `published=None` means "caller did
    # not say", which records every row as unpublished rather than silently claiming
    # they all reached a human.
    published_ids = {id(f) for f in (published or [])}
    published_keys = {f.id for f in (published or []) if f.id}
    _assert_unique_ids(findings)
    manifest = AuditManifest(
        manifest_version=MANIFEST_VERSION,
        review_id=review_id,
        intent=_intent_record(intent),
        input_hashes={
            # Must cover every input that can change the review, so the audit record
            # never understates what it was derived from (see Task 30's review_id,
            # which hashes the same surface).
            "diff": _sha256(review_input.diff),
            "file_context": _sha256(canonical_json(review_input.file_context)),
            "base_file_context": _sha256(canonical_json(review_input.base_file_context)),
            "spec": _sha256(review_input.agents_md),
            # The review instructions reach the look's task text as the spec does (`look.pipeline.rules_sections`).
            "review_md": _sha256(review_input.review_md),
            "commit_trailers": _sha256(canonical_json(review_input.commit_trailers)),
            # `repo_root` is the only input channel that reached the finder prompts
            # and was hashed nowhere: `packer.render_prefix` emits a `## GIT` section
            # (blame shas, log subjects) into the cache prefix sent to every lens, so
            # two repos with byte-identical worktrees but different history produced
            # different prompts and an identical review_id — an immutable log keyed on
            # that id would treat a run against a different repo state as a replay.
            # Hash the DERIVED GitContext, never the raw repo_root path: the derived
            # value is documented byte-stable across machines, an absolute path is not.
            "git_context": _sha256(canonical_json(_git_payload(review_input, git))),
        },
        # 🔴 DERIVED, AND IT USED TO BE THREE OF SIX. This block listed `finder`,
        # `verify` and `mechanical` by hand while `Config` carried six `*_model` fields,
        # so a run on a different judge or a second-opinion model recorded a `models`
        # block that did not mention it — while the `policy` block twelve lines below,
        # derived from `vars(config)`, recorded it correctly. One artifact, disagreeing
        # with itself, on the field that answers "who reviewed".
        #
        # `arms.models_of` reads every field whose name ends in `_model`, so a stage
        # added next month is stamped the day it exists.
        models=models_of(config),
        # THE POLICY, IN FULL AND BY DERIVATION.
        #
        # `models` alone answered "who reviewed", never "under what rules", so two
        # manifests could agree on every recorded field while one had hunted 13
        # lenses behind an agreement floor of 2 and the other 8 behind a floor of 1.
        # MEASURED the same day: `review_id` was blind to 25 of `Config`'s 33 fields,
        # so the id could not separate them either.
        #
        # Derived from `vars(config)` rather than enumerated, for the reason
        # `review.py::review_id_for` gives: a field added next month is recorded the
        # day it exists instead of the day someone remembers. The judge fields are the
        # single deliberate exclusion — they score the arm afterwards and no path from
        # `review()` reaches them.
        #
        # NOTE the eval harness has stamped exactly this for months
        # (`parallel_eval._arm_fingerprint`), so until now the research tool kept a
        # better record of what ran than the product's own governance artifact.
        policy={
            field: value
            for field, value in sorted(vars(config).items())
            if field not in _JUDGE_FIELDS
        },
        findings=[
            _finding_row(f, id(f) in published_ids or (bool(f.id) and f.id in published_keys))
            for f in findings
        ],
        # Every finding gets an entry, even with an empty trace: "no corridor
        # step was recorded" is itself an auditable fact.
        corridor={f.id: [asdict(step) for step in f.trace] for f in findings},
        provenance=prov,
        independence=att,
        funnel=_funnel(
            findings, len(published or []), lens_yields, lens_failures,
            lens_skipped,
            finder_drops, redrew, changed_files, detector_yields,
            *_spec_record(review_input),
            context_delivery=context_delivery,
            corridor_failures=corridor_failures,
            spec_hashes=_spec_hashes(review_input),
            grammar_missing=grammar_missing, sensitivity=sensitivity, selector=selector,
            repo_check=repo_check, units=units, unread_files=unread_files, dead_unit_files=dead_unit_files, leads=leads,
            spec_commit=review_input.agents_md_commit,
            review_md_source=review_input.review_md_source,
            review_md_sha256=_sha256(review_input.review_md) if review_input.review_md.strip() else None,
        ),
    )
    return _content_addressed(manifest)
