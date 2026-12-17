# src/diffox/models.py
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Category(str, Enum):
    CORRECTNESS = "correctness"
    CONCURRENCY = "concurrency"
    SILENT_FAILURE = "silent_failure"
    DATA_INTEGRITY = "data_integrity"
    SECURITY = "security"
    CROSS_FILE = "cross_file"
    REGRESSION = "regression"
    TEST_COVERAGE = "test_coverage"
    PERFORMANCE = "performance"


class Verdict(str, Enum):
    CONFIRMED = "confirmed"
    PLAUSIBLE = "plausible"
    REFUTED = "refuted"


@dataclass
class Hunk:
    file: str
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    header: str
    lines: list[str]  # +/-/' ' prefixed diff lines
    #: The `--- ` path of the section, which for a rename is the OLD name; `None` for a
    #: file the branch added. `file` is the `+++ ` path (or the old one for a deletion).
    old_file: "str | None" = None
    #: `+++ /dev/null`: the file has no new side at all. `+0,0` alone cannot say so — an
    #: emptied-but-kept file prints the same header.
    deleted: bool = False


@dataclass
class ChangedRange:
    file: str
    start_line: int
    end_line: int  # 1-indexed in the new file


@dataclass
class ChangedSymbol:
    file: str
    name: str
    kind: str  # function|class|method|type|const
    start_line: int
    end_line: int


@dataclass
class BlastRadius:
    symbol: str  # "file:name"
    callers: list[str] = field(default_factory=list)  # "file:name" refs
    callees: list[str] = field(default_factory=list)


@dataclass
class GitContext:
    blame: dict[str, str] = field(default_factory=dict)  # "file:line" -> sha
    file_history: dict[str, list[str]] = field(default_factory=dict)  # file -> commit summaries
    prior_pr_comments: list[str] = field(default_factory=list)


@dataclass
class ReviewInput:  # Martian-compatible INPUT contract
    diff: str
    pr_description: str = ""
    file_context: dict[str, str] = field(default_factory=dict)  # path -> head content
    base_file_context: dict[str, str] = field(default_factory=dict)  # path -> base content
    repo_context: dict = field(default_factory=dict)
    # Whichever of AGENTS.md/CLAUDE.md the REVIEWED repo carries first; the field does
    # not record which one won. THIS repo deleted its own AGENTS.md on 2026-08-24,
    # which changes nothing here: `harness/prepare._SPEC_FILES` still looks for both,
    # because most repos spell the convention with the name this one dropped.
    agents_md: str = ""  # spec text handed to the ledger
    issue_links: list[str] = field(default_factory=list)
    commit_messages: list[str] = field(default_factory=list)
    repo_root: Optional[str] = None  # local path for git ops (if any)
    # --- v2 ---
    commit_trailers: list[str] = field(default_factory=list)  # "Co-Authored-By: Claude <...>" etc.
    # One hop of forward dependencies: files the changed files import, which the PR
    # itself does not touch. Kept SEPARATE from `file_context` rather than merged
    # into it because the two have opposite review semantics — `file_context` is
    # the code under review, this is code that must not be reported on — and
    # because `blast_radius` and the FILE CONTEXT density ordering both treat
    # everything in `file_context` as changed.
    dependency_context: dict[str, str] = field(default_factory=dict)
    # WHICH FILE HELD the `agents_md` text above, and `None` when there was no spec at
    # all — so `("", None)` is what "this repository has no spec" looks like and a
    # pointer file is a different row. NOT derivable downstream: the first spec file is
    # often a POINTER at the real one (discourse ships both names as 12-byte symlink
    # blobs naming `AI-AGENTS.md`, grafana and sentry an 11-byte `@`-import line; the
    # counts and the population live once, in `diffox/spec/pointer.py`, because the "30
    # public repositories" this comment used to quote has since been retracted as
    # unreproducible), so the name that was asked for and the name that answered are
    # different strings and only `harness/prepare._spec` ever sees both. APPENDED rather
    # than inserted.
    agents_md_source: Optional[str] = None
    # THE COMMIT `diff` WAS TAKEN AT (`harness/prepare.build_payload`, resolved once), and `None`
    # when the producer had none — every research harness payload. The repository check reads
    # the pull request's files at this commit and does not run without it. APPENDED.
    head_sha: Optional[str] = None
    # THE COMMIT `agents_md` WAS READ AT (`harness/prepare.build_payload`'s `spec_at`), and
    # `None` when the producer did not say. The manifest records it as `spec_commit`; the repository
    # check served the rules files at it instead of at `head_sha`, and refused them when it was `None`
    # (`verify/repo_check.RulesAt`), until the check went with the lens engine on 2026-11-24. APPENDED.
    agents_md_commit: Optional[str] = None
    # THE REPOSITORY'S REVIEW INSTRUCTIONS: its root `REVIEW.md`, read at `agents_md_commit` with the rules file
    # (`harness/prepare._review`) so the pull request did not write it, and the name of the file that held it — `None`
    # when there was none, and for a payload written before 2026-11-07. The look sends it to the model that writes the
    # comments, beside the rules file (`look.pipeline.rules_sections`). APPENDED.
    review_md: str = ""
    review_md_source: Optional[str] = None


# --- v2: positioning + governance value objects. These are declared BEFORE Finding
# --- because TaxonomyTags is used as a default_factory and the name must already be
# --- bound when the Finding class body executes.


@dataclass
class Anchor:
    """Snippet-derived position (OCR port). start_line == 0 => unanchored."""

    existing_code: str  # verbatim code slice reported by the finder (added/new lines)
    start_line: int = 0  # 0 = could not be anchored
    end_line: int = 0
    #: "exact" | "fuzzy" | "reanchor" | "line" | "unanchored". "line" is a detector that
    #: read its position off the diff (`DeterministicFinding.exact_line`) — there
    #: `existing_code` is NOT verbatim: `leaked-credential` masks the key in it.
    method: str = "unanchored"
    #: The file the finder FILED this against, when the anchor was later found in a
    #: different one (`positioning.relocate_across_files`). `None` on every anchor
    #: that never moved, which is the overwhelming majority — so a reader counting
    #: relocations counts a set, not a flag on every row.
    #:
    #: SEPARATE FROM `method`, which says how the TEXT matched (exact/fuzzy) and is
    #: asserted on by the corridor. A move is a different fact about the same anchor,
    #: and folding it into `method` would both lose the match quality and break those
    #: assertions.
    relocated_from: Optional[str] = None


@dataclass
class TaxonomyTags:
    """Governance G1 — per-finding regulator/security taxonomy."""

    cwe: list[str] = field(default_factory=list)  # ["CWE-476"]
    owasp: list[str] = field(default_factory=list)  # ["A03:2021"]
    owasp_llm: list[str] = field(default_factory=list)  # ["LLM09"]
    aisvs: list[str] = field(default_factory=list)  # ["AC.4.1"]
    eu_ai_act: list[str] = field(default_factory=list)  # ["Art.12"]


@dataclass
class CorridorStep:
    """Governance G4 — a single corridor verification decision (audit-manifest evidence).

    WRITTEN BY THE LENS ENGINE'S CORRIDOR, deleted on 2026-11-24: the look runs no corridor and its findings carry an
    empty `trace`. The type stays because the stored captures and manifests carry these steps (`Finding.trace`,
    `learn/capture`) and the hosted service reads them back."""

    # Not an enum, and the set is not enumerated here on purpose: this comment was
    # `"K0" | "K1" | "K2" | "K3"` — four of the eleven values `verify.corridor`
    # wrote — and was already the fourth stale roster in this file family when it
    # was replaced (Task 5 review, Finding 4). The stage words a stored row may hold
    # are the ones its reader in the hosted service names; the manifest's copy of the
    # corridor's order went with the stage counts it ordered (manifest "23").
    stage: str
    passed: bool
    reason: str = ""
    evidence: list[str] = field(default_factory=list)


@dataclass
class Provenance:
    """Governance G3 — was the change AI-authored."""

    ai_authored: Optional[bool] = None  # None = unknown (never fabricate)
    author_model: Optional[str] = None  # detected from commit trailers, if any
    signals: list[str] = field(default_factory=list)


@dataclass
class IndependenceAttestation:
    """Governance G3 — AISVS AC.4.1/AC.8: author-model != reviewer-model (machine checkable)."""

    author_model: Optional[str]
    reviewer_models: list[str]
    independent: bool
    basis: str


@dataclass
class AuditManifest:
    """Governance G2 — immutable per-review record; content_hash = sha256 of the canonical JSON."""

    manifest_version: str  # "1"
    review_id: str
    input_hashes: dict[str, str] = field(default_factory=dict)  # diff/file_context/base_file_context/spec/commit_trailers -> sha256
    models: dict[str, str] = field(default_factory=dict)  # "finder"/"verify"/"mechanical" -> model id
    #: The POLICY that produced this review — every `Config` field except the judge,
    #: which scores an arm afterwards and is not part of the review. Recorded rather
    #: than only hashed into `review_id`, because a governance record whose reader
    #: cannot SEE that 8 lenses ran instead of 13 is a record of the wrong thing.
    policy: dict = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)  # {id,file,line,severity,category,verdict,tags}
    corridor: dict[str, list[dict]] = field(default_factory=dict)  # finding_id -> [CorridorStep dict]
    provenance: Optional[Provenance] = None
    independence: Optional[IndependenceAttestation] = None
    #: THE FUNNEL — so a review that published nothing records WHICH nothing it was.
    #:
    #: `findings: []` plus `corridor: {}` is byte-identical for "the diff was clean" and
    #: "every lens call failed", and that is not hypothetical: three commits in this
    #: repository's own dogfood run returned zero findings and NOTHING in the record
    #: could separate the two readings. A governance record whose reader cannot tell a
    #: clean review from an outage is a record of the wrong thing — the same objection
    #: `policy` was added for.
    #:
    #: `lenses_run` with `lens_failures` empty and `raw_candidates: 0` is a clean diff.
    #: `lens_failures` holding an entry per lens is an outage wearing a clean diff's
    #: clothes. Neither is inferable from the counts that were here before.
    funnel: dict = field(default_factory=dict)
    #: WHAT THE REVIEW TOOK THE CHANGE TO BE — `{"summary", "change_type"}` from `understand/intent.infer_intent`.
    #: The lens engine's K2 refuted a finding as deliberate on the strength of this sentence (until 2026-11-24), so a
    #: record of the kills without it was a record of verdicts with the question missing; the look's risk score reads
    #: its change type. `None` is a manifest nobody handed one: every record before version 14, and every caller that
    #: builds a manifest outside a review.
    intent: Optional[dict] = None
    content_hash: str = ""


@dataclass
class Finding:
    file: str
    line: int
    claim: str  # what is wrong
    failure_scenario: str  # concrete input -> wrong output (REQUIRED, non-empty)
    severity: Severity
    category: Category
    fix: Optional[str] = None  # proposed unified-diff patch
    evidence: list[str] = field(default_factory=list)
    verdict: Optional[Verdict] = None
    confidence: float = 0.0  # 0..1 calibrated
    lens: str = ""  # producing finder key
    id: str = ""  # stable id (hash based)
    # 🔴 THE LENS ENGINE FILLED MOST OF WHAT FOLLOWS, and it was deleted on 2026-11-24: its stages (the corridor's K0–K3,
    # `verify.quote_gate`, the dedup passes, `calibrate`'s floor, rank and selector, `hunt`'s folded calls) are what the
    # notes below describe, in the tense they were written in. THE FIELDS STAY: every capture row is `asdict` of a finding (`learn/capture._record`) and the manifest
    # records them, so dropping one would change every new record, and the stored rows the service reads back carry them.
    # --- v2 (appended, all defaulted: v1 construction stays valid) ---
    anchor: Optional[Anchor] = None
    tags: TaxonomyTags = field(default_factory=TaxonomyTags)
    trace: list[CorridorStep] = field(default_factory=list)
    # The finder's OWN P(real), as it reported it — kept separate from
    # `confidence`, which the corridor overwrites with the calibrated value. Two
    # different quantities: one is what the model believed before verification,
    # the other is what the pipeline concluded after it. Collapsing them would
    # make the distillation capture file mean two things under one key, the same
    # label poisoning `calibrated_confidence` was written to avoid.
    self_confidence: float = 0.0
    # Which HUNT draws produced this defect, ascending and unique. Empty until
    # `review()` assigns one, so a single-sample run carries [0] on everything.
    #
    # A list, not a set: nothing in this package lets set iteration order reach
    # ordered output or the audit manifest, and this field is no exception.
    #
    # It exists so the k=1 control is recoverable from a k=2 run — "the review we
    # would have shipped with one sample" is `0 in hunt_samples`. Without it,
    # comparing k=1 to k=2 means comparing two separate runs, and two runs of the
    # SAME config differ by 50-100% in raw pool size (one PR: 6 vs 12 candidates).
    # That confound is larger than any effect a sampling change could show.
    hunt_samples: list[int] = field(default_factory=list)
    # --- v3: evidence class ---------------------------------------------------
    #
    # WHICH BAR THIS FINDING WAS HELD TO. Two are recognised and they are not a
    # severity scale — they are two different KINDS of proof:
    #
    #   "defect"      a failing input produces a wrong output. Proof is a causal
    #                 story, so it can only be checked by reasoning: K1 grounding,
    #                 K2 skeptics, K3 execution walk.
    #   "discrepancy" two spans in the code cannot both be right. Proof is the two
    #                 spans, so it can be checked MECHANICALLY — see
    #                 `verify.quote_gate`.
    #
    # Why the distinction had to become a field rather than a prompt nuance:
    # `_DISCIPLINE` requires every finding to carry a failing input, and measured
    # on this corpus that requirement structurally excludes a large, scored class of
    # human review comment. Of the 48 goldens in `martian50_pro2` that NO lens
    # produced, 22 are low severity and 16 medium; the board leader produces 29 of
    # the 48, and reading its published candidates, ~13 are unreachable for us by
    # construction rather than by capability — unreachable dead code, a docstring
    # contradicting its own signature, a vendor CSS property that does not exist, a
    # test that never populates the parameter it passes. None of those has a failing
    # input. Every one of them has two quotable spans.
    #
    # A discrepancy is NOT a nitpick, and the field exists partly to keep that line
    # drawn: a nitpick is taste ("this name is unclear") and has no second span, so
    # it cannot satisfy the discrepancy standard either. The bar moved sideways, not
    # down.
    evidence_class: str = "defect"
    # The producing lens's TITLE, as distinct from `lens` which carries its
    # Category and therefore collides: Logic & Correctness, Nullability and
    # Convention all report `lens == "correctness"`, so per-lens hit rates cannot
    # separate them and the Convention lens's measured reliability gap was only
    # findable by hand. Three discrepancy lenses would collide the same way.
    #
    # Added rather than changing `lens`, because `lens` is the grouping key in
    # every saved arm; renaming it would make the new pool incomparable with the
    # frozen one it must be measured against.
    lens_title: str = ""
    # Every lens TITLE that produced this finding, unioned across both dedup passes,
    # sorted and unique. `len()` of it is cross-lens agreement.
    #
    # Empty until a merge happens, so `lens_title` alone means agreement 1 — readers
    # must use `merge_lenses(f)` or `max(1, len(f.contributing_lenses))` rather than
    # `len()` directly, because a finding no other lens duplicated is agreement ONE,
    # not zero.
    #
    # Measured on `disc50` (18 PR / 53 gold, HUNT-only): clusters with >= 2 lenses
    # score P 0.561 / F1 0.5818 against the whole pool's P 0.321 / F1 0.4599 — the
    # largest selection effect this project has measured, and free, because the lenses
    # already ran. Cross-DRAW agreement buys a comparable precision gain (+0.194,
    # p=0.002) and costs a second finder bill.
    contributing_lenses: list[str] = field(default_factory=list)
    # The SECOND verbatim span, for `evidence_class == "discrepancy"` only: the text
    # that `existing_code` contradicts. Copied character-for-character from the diff
    # or from the head file, because `verify.quote_gate` looks for it there and kills
    # the finding when it is absent. That check is the whole precision mechanism of
    # the discrepancy track — a model that invents the docstring it claims to have
    # read cannot get past it, and it costs no tokens to catch.
    #
    # None for defect findings, where the proof is a scenario rather than a quote.
    contradicted_by: Optional[str] = None
    # --- v4: the reader's language, written by the finder in its own call -----------
    #
    # THE SAME THREE FIELDS, IN THE LANGUAGE THE INSTALLATION READS. The finder writes
    # them alongside the English ones when `run_finder` is given a `lang`; nothing
    # between the finder and the comment reads them, which is the point. Five corridor
    # stages ask a model about `claim` / `failure_scenario` / `fix` and their
    # calibration is this product's precision, measured on English claims against an
    # English-golden corpus — so the pipeline judges English and the reader is shown
    # these. `_finding_id` is the other reason: it keys off the claim TEXT, so putting
    # the reader's language in `claim` would give one defect a different id per language
    # and unjoin every 👍/👎 already recorded against it.
    #
    # `None` AND NOT `""`, in all three — an empty string would be a third thing the
    # comment layer cannot tell from either, and it picks a reader's language by reading
    # these.
    #
    # 🔴 AND `None` MEANS EXACTLY ONE STATE ON THE FIRST TWO, which this comment used to
    # get wrong: it said "never asked OR asked and did not answer", and the schema
    # forbids the second. `claim_reader` and `failure_scenario_reader` are REQUIRED and
    # NON-NULLABLE in `llm.schemas.finding_list_schema`, so a conformant answer always
    # carries a string — absence is "the finder was never asked": an English
    # installation, or a run older than this field.
    #
    # THERE IS A SECOND PRODUCER AND IT IS A BUG, NOT A SECOND MEANING — the distinction
    # the sentence above turns on. A `None` on a review that DID ask means the provider
    # broke a schema that forbids it, so a reader must not treat `asked="tr"` with
    # `with_claim` short of `findings` as impossible: it is exactly what `usage_report`'s
    # `reader_language` block was added to make visible. `fix_reader` is the exception
    # and is nullable, because the field it restates is optional in the domain: `None`
    # there means the same as `fix` being None, which is "no fix was proposed".
    claim_reader: Optional[str] = None
    failure_scenario_reader: Optional[str] = None
    fix_reader: Optional[str] = None
    # --- v5: the severity the FINDER judged, before any deterministic floor ---------
    #
    # `severity` is the POST-floor value and every consumer reads it as such, so this
    # field is added beside it rather than changing what it means — the same move
    # `lens_title` made beside `lens`, and for the same reason: `severity` is the
    # grouping key in every arm already saved.
    #
    # WHY IT HAS TO BE A FIELD. `calibrate.severity.apply_severity_floor` already
    # records its own raise, but as PROSE appended to `evidence`
    # ("severity-floor: raised medium -> high"), so the only way to recover the
    # finder's own judgement is to regex a sentence out of a list. That sentence is
    # reader-facing text nobody has promised to keep stable, and a measurement whose
    # input is a log line's wording breaks on a rewording rather than on a change in
    # what it measures.
    #
    # 🔴 THE FIRST DRAFT OF THIS PARAGRAPH JUSTIFIED THE FIELD WITH A MEASUREMENT IT
    # DOES NOT HAVE. It claimed the prose recovery "already fails on 1 of the 21
    # published gold-matched rows the floor touched", citing the `unknown` row a
    # replay outside the package prints with `--blame`. It does not: that replay
    # reports 21 of 21 origins recovered from the sentence, and `unknown` is emitted
    # by `floor_source()`, which recomputes WHICH HALF of the module imposed the
    # floor — a different question, and one this field does not answer either. So the
    # number was real, attached to the wrong claim, and pointed at a defect this
    # change does not fix. The honest case for the field is the paragraph above and
    # the one below; it does not need a failure that has not happened yet.
    #
    # WHAT IT IS FOR, measured. On 441 published gold-matched findings across nine
    # arms and three corpora, the engine OVER-rates 36.7% against the human label and
    # under-rates 20.2%, and over exceeds under on every one of the nine; of the 162
    # over-rates, 19.8% are rows where the finder matched the human and the floor
    # raised it past them. Splitting the number is what makes that 19.8% addressable
    # without touching the floor's other job — severity is `calibrate.rank`'s only
    # Phase-0 signal, so a raise also decides whether a finding is published at all,
    # and the +0.046 F1 the floor was built on came from exactly that.
    #
    # `None` MEANS THE FLOOR DID NOT RAISE THIS FINDING, which is not the same as "the
    # finder said `severity`" — it is the same state for a reader, but writing
    # `severity` into it unconditionally would make a floor that never fired
    # indistinguishable from one that fired and agreed. Read it as
    # `f.model_severity or f.severity`.
    model_severity: Optional[Severity] = None
    # WHICH HALF OF `calibrate.severity` IMPOSED A FLOOR on this finding:
    # `"claim-regex"`, `"category-map"`, or `None` when no floor applies at all.
    #
    # Set whenever a floor APPLIES, not only when it raises — that is what separates
    # the two states `model_severity is None` otherwise merges. A finding the category
    # map floors at HIGH which the finder already called CRITICAL, and a finding no
    # rule touches, are both `model_severity=None`; only this field tells a reader that
    # the first was considered and the second was not.
    #
    # It is RECORDED rather than recomputed for the same reason the field above is:
    # an earlier replay that ran outside the package derived it by re-running
    # `_floor_of`'s two checks in its own file, in an order it had to keep in step
    # by hand. That copy already reports `unknown` on a stored row neither half
    # reproduces — a drift this field makes impossible going forward, while the
    # recomputation stays as the fallback for artifacts written before it.
    severity_floor_source: Optional[str] = None
    # --- v6: the member a FOLDED call says a finding answers --------------------------
    #
    # A folded call (`hunt.lenses.fold_by_class`) asks one model for every member lens's
    # hunt at once, so `lens_title` names the fold — "All defects" — and not the
    # specialist whose checklist the finding answers. This is that specialist's TITLE, as
    # the model picked it from the fold's `### ` headings; `""` for an ordinary lens,
    # whose `lens_title` already names the specialist.
    #
    # FOR THE READER, AND KEPT OUT OF `lens_title` ON PURPOSE. `lens_title` and
    # `contributing_lenses` are ENGINE inputs: `contributing_lenses` is cross-lens
    # agreement in `calibrate.rank`, and two members of one call are not two independent
    # producers; `verify.corridor` also treats `NARROW_LENS_TITLES` apart. The fold was
    # measured with every finding titled by the fold, so writing the member there would
    # ship a pipeline nobody measured. `reader_lens` is what reads it — the badge and the
    # rows the console names an agent by — and so do the per-member yields.
    hunt: str = ""
    # --- v7: the probability the publish rule decided by ------------------------------
    #
    # Set by `calibrate/f2_select.select_for_f2` (and the union's selector, until it was deleted on 2026-11-23) on
    # EVERY candidate they score — the killed, the merged-away and the withheld included —
    # and `None` when no selector ran: an absent probability is nobody having asked, where
    # `0.0` would be a score saying "certainly not". FULL PRECISION, where the `F2_SELECT`
    # step's reason keeps three decimals of prose, and THE ONE THAT DECIDED, never
    # recomputed: under J1 the union's probability depends on the judgment seat's answers,
    # which moved between identical calls. The service stores it
    # (`findings.select_p`) for the gate's sensitivity preview, and a stored draw can be
    # re-selected at any threshold from it.
    selection_p: Optional[float] = None
    # WHAT THE REPOSITORY CHECK FOUND (`verify/repo_check.py`, deleted with the lens engine on 2026-11-24, so
    # `None` on every finding since; stored rows carry it): `{verdict, refuted, evidence, reason,
    # reason_reader, tool_calls}`, and `None` when the check did not run on this finding — the stage
    # was off, could not reach a commit, ran out of time before it, or failed on it. `refuted` is
    # stage one's REFUTED confirmed by stage two; the service moves such a non-blocking finding out
    # of the inline comments into the summary and never deletes it. APPENDED.
    repo_check: Optional[dict] = None


def reader_lens(hunt: Optional[str], lens_title: Optional[str], lens: Optional[str]) -> str:
    """The lens a READER is shown for a finding: the member a folded call named, else the
    producing lens's title, else its key (a row written before titles existed).

    ONE PRECEDENCE, TWO WRITERS. The rdjson code a PR comment is built from
    (`harness/report.py`) and the row the console reads must name the same agent for the
    same finding — the badge and the console's rows are joined on it — and they take
    their inputs from two shapes, a `Finding` and a capture row's dict. So the order
    lives here and each writer passes three values.
    """
    return hunt or lens_title or lens or ""


@dataclass
class Intent:
    summary: str
    change_type: str  # bugfix|feature|refactor|migration|performance|security|docs|test|chore


@dataclass
class RiskProfile:
    #: The change's risk, 0..1 (`understand/risk.score_risk`): what the look records as the review's `risk_score`. The
    #: profile's other three fields went on 2026-11-25 (step 8 of the one-engine removal): `depth` and `k3_budget` were the
    #: lens engine's corridor depth and K3 budget, and `signals` the inputs of its lens predicates, and nothing read them
    #: once that engine was deleted on 2026-11-24.
    score: float


@dataclass
class SpecLedger:
    # Parsed out of ReviewInput.agents_md, so the source file is whichever of
    # AGENTS.md/CLAUDE.md the reviewed repo carries — see the field above.
    rules: list[str] = field(default_factory=list)  # explicit rules from the spec file
    raw: str = ""


@dataclass
class ContextPack:  # the deterministic context a review reads the change through (`context/packer.build_context_pack`)
    review_input: ReviewInput
    hunks: list[Hunk]
    changed_ranges: list[ChangedRange]
    changed_symbols: list[ChangedSymbol]
    blast: list[BlastRadius]
    git: GitContext
    # `rendered_prefix`, the lens calls' shared cache prefix, went with its renderer on 2026-11-25 (`context/packer`).


@dataclass
class ReviewOutput:  # Martian-compatible OUTPUT contract
    findings: list[Finding]  # published, ranked findings
    summary: str
    risk_score: float
    all_findings: list[Finding] = field(default_factory=list)  # collapsed/refuted included (debug)
    # --- v2 ---
    manifest: Optional[AuditManifest] = None
    provenance: Optional[Provenance] = None
    # 🔴 THE FIELDS BELOW WERE THE LENS ENGINE'S FUNNEL, and it was deleted on 2026-11-24; the notes beside them describe
    # it in the tense they were written in. The look writes each of them, mostly as its "did not run" value
    # (`review._assemble`), because the command line's usage record is read off them and the record is append-only.
    # (lens_label, reason) for finders that raised. The label is the lens TITLE
    # with its Category key appended in parentheses when the two differ —
    # `Prose vs Code (correctness)` — the title alone when they match, and the
    # key alone for a lens carrying no title.
    # The bare KEY was not enough to name the casualty: a key is a Category, and
    # four of the lenses selectable under shipped defaults answer to `correctness`
    # (five are registered), straddling the defect/discrepancy boundary, so a
    # record reading `correctness` identified neither the dead lens nor even its
    # evidence class. The pair stays one string because every consumer unpacks a
    # 2-tuple and treats this element as an opaque label (the labelling site was
    # `hunt/ensemble.py`, and its rule is `lens_roster.failure_label`). Additive with a
    # default, so the frozen construction form is unchanged. It exists because a
    # dead lens has no other symptom: the review completes, the count is quietly
    # lower, and a PR whose finders half failed reads exactly like a clean one.
    lens_failures: list[tuple[str, str]] = field(default_factory=list)
    #: (lens, reason, count) for findings the finder DISCARDED — a malformed
    #: response, a missing failure_scenario, a missing claim. Distinct from
    #: `lens_failures`, which records only raised exceptions.
    finder_drops: list[tuple[str, str, int]] = field(default_factory=list)
    #: {lens: findings returned}, recorded even when zero. An empty result is not
    #: a drop, so without this a provider returning nothing looks exactly like a
    #: clean PR — measured 2026-08-05 at 7 of 10 PRs during an Anthropic
    #: `overloaded_error` window, with no other trace anywhere.
    lens_yields: dict[str, int] = field(default_factory=dict)
    #: True when the first HUNT draw lost a lens, came back empty, and was drawn once
    #: more (`review._hunt_with_redraw`). This has its OWN field rather than riding in
    #: `lens_failures` because that list means "finders that raised" and the CLI turned
    #: any entry in it into exit 2 and "this review is INCOMPLETE" (until 2026-11-25) — so when every
    #: empty pool was redrawn, a genuinely clean PR reported itself as a broken review
    #: while stdout said "No issues found." A redraw changes the run's cost and pool
    #: and must stay visible; it is simply not a failure. Additive with a default, so
    #: the frozen construction form is unchanged.
    redrew: bool = False
    #: What the two-reviewer agreement gate did, or None when it did not run — which is
    #: every review since that gate and `--second-opinion` were deleted on 2026-11-24. THE
    #: FIELD STAYS, for the frozen construction form below.
    #:
    #: `None` rather than an empty dict, and the distinction is the whole point: a review
    #: with no second reviewer and a review whose second reviewer co-signed nothing
    #: publish exactly the same thing, and only this field separates them. Keys:
    #: `secondary_model`, `secondary_total`, `co_signed`, `dropped`, `window`,
    #: `secondary_error`.
    #:
    #: APPENDED, not inserted beside `manifest` where it reads more naturally. Field
    #: order here is a contract: a field slotted mid-record silently rebinds every
    #: positional argument after it.
    agreement: Optional[dict] = None

    #: THE ROSTER THAT DID NOT RUN, by title. APPENDED LAST, because this record is
    #: append-only: positional construction and every existing reader bind by
    #: position, and a field slotted mid-record silently rebinds an argument — the
    #: mistake a sibling record made on 2026-08-16 and this one is pinned against.
    #: THE ROSTER THAT DID NOT RUN, by title. Its own field, beside `lens_yields`,
    #: because the two answer different questions and only one of them was answerable:
    #: a lens whose deterministic precondition was False produced no yield entry, no
    #: failure and no drop, so the review read exactly like one where it ran and found
    #: nothing. Three lenses gained such preconditions on 2026-08-19
    #: (`hunt/lenses._security_active`, `_cross_file_active`, `_data_integrity_active`),
    #: which turns that silence from rare into routine.
    #:
    #: Config-disabled lenses are NOT here — `discrepancy_track` and `nullability_lens`
    #: were stamped in the arm fingerprint until they left `Config` on 2026-11-25, and a
    #: configuration reported as a property of the diff is a different lie.
    #:
    #: `None` ON A LOOK REVIEW, which has no lens gate to skip anything (`review._assemble`), as on a lite one before it.
    lens_skipped: Optional[list[str]] = field(default_factory=list)

    #: (stage, reason) for a VERIFY pass a provider error truncated. APPENDED LAST,
    #: the same rule `lens_skipped` states above.
    #:
    #: Its own field because the corridor is not a lens, and the entries used to
    #: ride in `lens_failures` where three readers turned them into a lens count:
    #: the CLI's "N lens(es) did not run", the hosted service parsing that number
    #: into `EngineRun.dead_lenses`, and the operator panel rendering it as an
    #: agent that was skipped. A review whose lenses all ran and whose K1 call
    #: died reported a dead lens nobody could name.
    #:
    #: It carried the SAME weight as `lens_failures`: exit 2, a named stderr line, and
    #: a hosted review read as INCOMPLETE — until 2026-11-25, when the command line's
    #: lines and the service's reading of them went with the lens engine, the one engine
    #: that could fill either list. The look records `None` here and `[]` there.
    #:
    #: `None` ON A LOOK REVIEW, as on a lite one before it, which runs no corridor: `[]` would say verification ran and
    #: lost nothing.
    corridor_failures: Optional[list[tuple[str, str]]] = field(default_factory=list)

    #: WHAT THE JUDGMENT SEAT'S STAGES DID THAT NO OTHER FIELD CAN SHOW, `[]` ON EVERY REVIEW SINCE THE SEAT WAS
    #: DELETED ON 2026-11-23; the field stays for the records it wrote. APPENDED LAST,
    #: for the reason the fields above give. One shape: the lens router stepping
    #: aside on a diff over its budget — without it an
    #: empty `judge_skips` read the same for "router off", "router ran and kept every
    #: lens" and "router never looked", which is the record class `CLAUDE.md` calls the
    #: most expensive in this repository. A stage that DIED is in `lens_failures`, not
    #: here: stepping aside is the router working as specified.
    judgment_notes: list[str] = field(default_factory=list)

    #: WHAT THE TWO-FINDER UNION DID, or `None` when the review ran one finder — `None` on every review since the union
    #: was deleted on 2026-11-23; the field stays for the records it wrote. APPENDED LAST, for the
    #: reason the fields above give. `None` and not an empty dict: a review of one finder and a union
    #: review that published nothing look alike everywhere else on this record, and only this field
    #: separates them. Keys, ALL present on a union review: `finders` (the
    #: pair, in the order the weights name them), `errors` (why a finder's review did not complete, `None`
    #: where it did), `candidates` and `published` (per finder, `None` where it did not complete — never
    #: `0`), `rule` (`union`, or the one finder `first` / `second` whose own ranking published when the
    #: other did not complete) and `deduped` (what the same-root-cause stage absorbed, `None` when it did
    #: not run). A finder that did not complete is ALSO in `lens_failures`, which is what makes the review
    #: exit 2 and read as INCOMPLETE; this says which.
    union: Optional[dict] = None
    #: The intent this review inferred, or `None` when the caller ran no pipeline. Of a two-finder review, the
    #: one the union kept; `union["intents"]` holds both. Appended last: `ReviewOutput` is built
    #: positionally and held to an append-only field order.
    intent: Optional["Intent"] = None
    #: WHAT THE REPOSITORY CHECK DID (`verify/repo_check.py`, deleted with the lens engine on 2026-11-24, so `None` on
    #: every review since), or `None` when the configuration does not ask for it.
    #: `{"ran": False, "why_not": ...}` is a review that asked and could not run it — the board's surface (until 2026-11-23), no head
    #: commit, no repository, a head the repository cannot read (`repo_check.why_not`). When it ran: `ran`,
    #: `checked`, `holds`, `refuted`, `unsure`, `no_verdict`, `errors`, `not_reached`, `seconds`, and `failures`, one
    #: line per finding the check failed on. Each finding it checked carries its own answer in `Finding.repo_check`.
    #: Appended last, for the reason `intent` gives.
    repo_check: Optional[dict] = None
