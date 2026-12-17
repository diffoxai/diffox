# src/diffox/review.py
from __future__ import annotations

import hashlib
import sys
from typing import Optional

from diffox.models import ReviewInput, ReviewOutput, Finding, Severity, ContextPack, GitContext
from diffox.config import Config
from diffox.llm.client import LLMClient
from diffox.pipeline_run import PipelineRun as _Pipeline, pack_of as _pack_of  # noqa: F401 - re-exported
from diffox.context.symbols import record_grammar_failures, stop_recording_grammar_failures
from diffox.govern.provenance import detect_provenance, attest_independence
from diffox.govern.manifest import _git_payload, build_manifest, canonical_json
from diffox.learn.capture import capture_review


_SEV_ORDER = (Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW)

#: Config fields that are NOT part of the review and must not enter its id. The judge
#: scores an arm after the fact, through a client the eval tools build for themselves.
_JUDGE_FIELDS = frozenset({"judge_model", "judge_models"})


def _build_summary(published: list[Finding]) -> str:
    """One-line summary derived purely from published-finding counts."""
    if not published:
        return "No issues found."
    counts = {s: 0 for s in _SEV_ORDER}
    for f in published:
        counts[f.severity] += 1
    segments = [f"{counts[s]} {s.value}" for s in _SEV_ORDER if counts[s] > 0]
    return f"{len(published)} finding(s): " + ", ".join(segments)


def _changed_files_in_pack(pack: ContextPack) -> list[str]:
    """The changed-file set as the diff itself resolved it — `build_manifest`'s
    coverage denominator, not re-parsed from `review_input.diff`, per CLAUDE.md: two
    halves of one operation must be derived from one resolved value. Same `pack`
    `score_risk` (`understand/risk.py`) already reads for its own `changed_files`
    risk signal.

    UNION of both sources, not an all-or-nothing fallback. A hunk with no `+`/`-`
    line produces no `ChangedRange` (`context/diff.py::changed_ranges`) — that is a
    PER-FILE gap, not a whole-pack one, so falling back to `pack.hunks` only when
    `pack.changed_ranges` is entirely empty silently dropped that one file from the
    denominator while every other file's ranges were present and counted. The union
    counts every file either source names, whichever files happen to hit the gap.

    MINUS THE FULLY DELETED FILES, because coverage asks where an anchored finding was
    possible and there is nowhere to anchor in a file that no longer exists. `parse_diff`
    deliberately keeps the `--- a/<old>` path for a deletion (`+++ /dev/null` is not a
    path), and `changed_ranges` emits a clamped range for the `-` lines, so both sources
    name it; `_file_at_head` then returns None, the file never enters `file_context`, and
    `resolve_anchor` returns `method='unanchored'`. Measured on a real deletion+edit
    diff: the denominator was `['kept.py', 'old.py']` where only `kept.py` could ever be
    covered — a PR deleting 40 files and editing 10 reported 10/50 and called 40 files
    "zero attention" that no engine change could ever close.

    Detected from the `+++ /dev/null` header (`Hunk.deleted`, applied by
    `diff.deleted_outright`) and NOT from `+0,0`: git writes that hunk header for an
    emptied-but-kept file too, which still exists at head and is still a changed file.

    `if h.file` for the same reason the sibling derivations carry it (`harness/cli.py`,
    `harness/prepare.py`): `parse_diff` builds `Hunk(file="")` when a hunk header arrives
    before any `+++` line, and an empty path inflates the denominator by one file that can
    never be covered.
    """
    from diffox.context.diff import changed_files  # noqa: PLC0415

    return changed_files(pack.hunks, pack.changed_ranges)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def review_id_for(review_input: ReviewInput, config: Config, *,
                  git: "GitContext | None" = None) -> str:
    """Deterministic, content-addressed review id.

    `git` is the `GitContext` the context pack already derived; see
    `manifest._git_payload` for why it is handed in rather than re-derived, and what
    the re-derivation cost. The id is the same either way.

    sha256 over canonical JSON of the input hashes plus the model ids that will
    produce the review. NO uuid, NO timestamp, NO wall clock — identical inputs
    always yield the same id, which is what makes the audit manifest replayable
    (AISVS AC.9-10 / ISO 42001 immutable log). `canonical_json` takes a dict, so
    list-valued inputs are wrapped as {"v": [...]} before hashing.
    """
    payload = {
        "v": "1",
        "diff": _sha256(review_input.diff),
        "pr_description": _sha256(review_input.pr_description),
        "file_context": _sha256(canonical_json(dict(review_input.file_context))),
        "base_file_context": _sha256(canonical_json(dict(review_input.base_file_context))),
        "agents_md": _sha256(review_input.agents_md),
        # THE REVIEW INSTRUCTIONS reach the look's text beside the spec (`look.pipeline.rules_sections`), so they reach the
        # id — named only when there are some, so a review without a `REVIEW.md` keeps the id it had before the file was read.
        **({"review_md": _sha256(review_input.review_md)} if review_input.review_md else {}),
        "commit_messages": _sha256(canonical_json({"v": list(review_input.commit_messages)})),
        "commit_trailers": _sha256(canonical_json({"v": list(review_input.commit_trailers)})),
        # Same surface the manifest covers. `manifest.py` claims review_id "hashes the
        # same surface" as input_hashes; git was missing from both, and the two lists
        # were not in fact identical. Hash the DERIVED context, never repo_root: the
        # derived value is byte-stable across machines, an absolute path is not.
        "git_context": _sha256(canonical_json(_git_payload(review_input, git))),
        "models": {
            "finder": config.finder_model,
            "verify": config.verify_model,
            "mechanical": config.mechanical_model,
        },
        # THE WHOLE POLICY, not one field of it.
        #
        # This used to hash the three models plus `attention_budget` alone, with the
        # right reason attached to the wrong scope: "the attention budget decides how
        # many findings reach a human, so two runs that differ only in it are not the
        # same review and must not share an id." That argument covers almost every
        # field on `Config`, and MEASURED 2026-08-15 it covered none of them: 25 of
        # the 33 fields left the id unchanged, including
        #
        #   discrepancy_track   13 lenses against 8
        #   agreement_floor     the strongest selection result in the project
        #   k2_adversarial      flipped twice in one day
        #   semantic_dedup, effort, comment_grouping, type_refute, ...
        #
        # So two reviews that hunted a different number of lenses, filtered on a
        # different floor and published a different set shared one "content-addressed"
        # id — and the docstring above calls that id what "makes the audit manifest
        # replayable". A replay needs the policy as much as the input.
        #
        # DERIVED FROM `vars(config)`, never an enumerated list, so a NEW field is
        # hashed the day it is added rather than the day someone remembers. That is
        # the property `tests/test_review_governance.py` asserts field-by-field, and
        # it is what makes this fix outlive the person who wrote it.
        #
        # THE JUDGE IS DELIBERATELY EXCLUDED. `judge_model` / `judge_models` score an
        # arm afterwards through a client the eval tools build for themselves; no path
        # from `review()` reaches them, so folding them in would give two byte-identical
        # reviews different ids — breaking the other half of the contract for a field
        # that changes nothing.
        "policy": {
            field: value
            for field, value in sorted(vars(config).items())
            if field not in _JUDGE_FIELDS
        },
    }
    return _sha256(canonical_json(payload))


def refuse_before_any_call(config: Config, llm: Optional[LLMClient]) -> None:
    """Everything `review()` refuses by name before its first call, as `config.Refused`. ONE LIST, read by `review()` and
    by the command line's dry run (`harness/cli.main`), so a dry run cannot print what the review would refuse. `llm=None`
    is the dry run's: it builds no client, so the questions asked of a seat are skipped and every question asked of the
    configuration is asked.

    The look's own refusals (`look.pipeline.refuse_unrunnable`), imported only here: the look checks its measured schema
    at import. Every one of them asks the seat, so a dry run is refused nothing here: what it refuses is asked of what
    `build_client` would build (`harness/cli._dry_run_refusal`), and a missing checkout by the look and its dry run alike
    (`look.pipeline.refuse_without_checkout`). The questions asked of the configuration alone went on 2026-11-25 (step
    6b-5) with the settings they refused — an engine other than the look, a deleted engine's setting, a sensitivity the
    look applies none of — because a setting `Config` does not have cannot be set: `Config` refuses it at construction."""
    from diffox.look.pipeline import refuse_unrunnable  # noqa: PLC0415 - look.pipeline is lazy, as the look is

    refuse_unrunnable(config, llm)


def review(
    review_input: ReviewInput,
    llm: LLMClient,
    config: Config,
    capture_path: Optional[str] = None,
    lang: Optional[str] = None,
) -> ReviewOutput:
    """Top-level orchestrator: the look (`look.pipeline.run_look`), then GOVERN.

    `capture_path` is an ADDITIVE optional parameter: the frozen v1 call form
    `review(review_input, llm, config)` behaves exactly as before (no file is
    written). When set, the run's findings are appended as JSONL for the
    distillation data moat.

    `lang` IS THE READER'S LANGUAGE. The look accepts it and does not read it: it writes English, and the reader seat
    translates. `None` — an English installation, a CLI run — is the behaviour that shipped, which is why the parameter
    is additive and last.

    NOT ON `Config`: `parallel_eval._arm_fingerprint` stamps `vars(config)` and compares
    it on `--resume`, so a new field there refuses to resume every arm already on disk.

    THE LOOK IS THE ONE ENGINE since 2026-11-24, when the lens pipeline was deleted (step 6b-3 of the one-engine
    removal), and `review()` runs it on every configuration: `Config.pipeline`, which chose between the two, went on
    2026-11-25 (step 6b-5).
    """
    # EVERYTHING REFUSED BY NAME BEFORE ANY CALL, in one function the command line's dry run asks too
    # (`refuse_before_any_call`).
    refuse_before_any_call(config, llm)
    # Every grammar that fails to load while the body runs is recorded where the symbol stage
    # absorbs it, and read into the funnel as `grammar_missing`. Closed in
    # `finally`, so a review that raises leaves nothing collecting for whatever runs next.
    grammar_failures = record_grammar_failures()
    try:
        from diffox.look.pipeline import run_look  # noqa: PLC0415 - look.pipeline is lazy, as the look is

        run = run_look(review_input, llm, config, lang)
        return _assemble(review_input, config, run, grammar_failures, capture_path)
    finally:
        stop_recording_grammar_failures()



def _assemble(
    review_input: ReviewInput,
    config: Config,
    run: "_Pipeline",
    grammar_failures,
    capture_path: Optional[str],
) -> ReviewOutput:
    """GOVERN, and the output: the audit manifest, the `ReviewOutput` and the capture, from one run.

    `grammar_failures` is every language whose grammar failed to load while the run's stages ran;
    `capture_path`, when set, is written once, here, after every paid stage has finished. `ReviewOutput.union` stays
    `None`: the two-finder union that wrote it was deleted on 2026-11-23, and the field stays for the records it wrote.

    THE FUNNEL KEEPS EVERY KEY IT HAD, with the values a look review wrote before the lens engine was deleted
    on 2026-11-24: the worker of the release before reads a new engine's records during a deploy, and a stored
    row is read by the same comment, badge and metrics code (`comment/summary`, `comment/badges`, the hosted
    service's metrics), which read an absent key as a stage that did not run. So `sensitivity`, `selector`,
    `repo_check` and `context_delivery` are written as `None` here — no tier, no selector, no repository
    check, no prefix — and not dropped.

    THE SAME FOR THE STAGES THE LOOK DOES NOT RUN, since 2026-11-25 (step 8 of the one-engine removal), when the run
    stopped carrying them (`pipeline_run.PipelineRun`): no corridor (`corridor_failures` `None`), no lens gate
    (`lens_skipped` `None`), no detectors (`detector_yields` `None`), no judgment seat (`judgment_notes` `[]`), no redraw
    (`redrew` `False`), and nothing sorted beside the published list — the values the look's run held, written here."""
    published = run.published
    pack, lens_failures = run.pack, run.lens_failures
    finder_drops, lens_yields = run.finder_drops, run.lens_yields

    # EVERY FINDING THE RECORD HOLDS IS A PUBLISHED ONE: the look publishes what it keeps and keeps no other list. The
    # lens engine's collapsed, deferred, killed and absorbed findings rode here after the published ones, marked
    # `published=False` by `capture_review`, until it was deleted on 2026-11-24.
    all_findings = list(published)

    # GOVERN (b)+(c): G3 — provenance + machine-checkable reviewer independence.
    prov = detect_provenance(review_input)
    att = attest_independence(prov, config)

    # GOVERN (d): G2/G4 — immutable, content-addressed audit manifest.
    # THE PACK ALREADY DERIVED THE GIT CONTEXT. Both hashes below are over that same
    # value, so it is handed down rather than rebuilt — it used to be rebuilt twice
    # here, each time a `git log` per file and a `git blame` per range.
    review_id = review_id_for(review_input, config, git=pack.git)
    changed_files = _changed_files_in_pack(pack)
    manifest = build_manifest(
        review_id, review_input, all_findings, config, prov, att, published=published,
        git=pack.git,
        # The funnel these four already carry, recorded rather than only returned.
        # `ReviewOutput` has held them for months and the MANIFEST — the artefact that
        # outlives the process and is what anyone reads afterwards — did not, so a run
        # that published nothing left behind a record that could not say whether the
        # lenses had found nothing or never run. Three of this repo's own commits hit
        # exactly that ambiguity on 2026-08-16.
        lens_yields=lens_yields, lens_failures=lens_failures,
        # NO LENS GATE: `None`, "did not run", and not `[]`, "ran and skipped nothing".
        lens_skipped=None,
        # NO CORRIDOR: `None` for the same reason. Its own key since the corridor's losses stopped riding in
        # `lens_failures`, because a governance record must outlive the process that wrote it.
        corridor_failures=None,
        finder_drops=finder_drops, redrew=False, changed_files=changed_files,
        # NO DETECTORS: they were the second producer, the one `lens_yields` cannot see, and went with the lens engine
        # on 2026-11-24. `None`: none ran.
        detector_yields=None,
        # THE GRAMMARS THE STAGES MET AS MISSING, collected where they were absorbed.
        # `symbols._collect_symbols` (and the detectors, until 2026-11-24) degrade to empty when a grammar
        # will not load, which is the right thing for the review and was the wrong thing
        # for the record: three weeks of hosted reviews had none. Not a second
        # `get_parser` here — that is another question, and it can answer "loaded".
        grammar_missing=sorted(grammar_failures),
        # NO TIER AND NO SELECTOR: the look applies no level, and the lens engine's selector that wrote them went with it on
        # 2026-11-24. `None`, the value every look review wrote, and not an absent key (`_assemble`'s docstring).
        sensitivity=None, selector=None,
        intent=run.intent,
        # NO REPOSITORY CHECK, which went with the lens engine on 2026-11-24 (and `Config.repo_check` on 2026-11-25):
        # `None`, "not asked", as every look review recorded it.
        repo_check=None,
        # WHAT THE LOOK READ: the units, and every file whose change no model was shown (past the ceiling, or a diff over
        # the cap) — named, so the reader can be told what went unread.
        units=run.units, unread_files=run.unread_files,
        # AND WHICH FILES EACH DEAD UNIT HELD (`_Pipeline.dead_unit_files`): the reader is told those, never the unit's label.
        dead_unit_files=run.dead_unit_files,
        # AND WHAT BOUNDED THE LEADS IT WAS SENT (`_Pipeline.leads`): a review sent none reads the same whether none were
        # found, the names were too many to search, or the deadline cut the stage, and these say which.
        leads=run.leads,
        # `None`: THE LOOK SENDS NO PREFIX. It reads the units, and `units` / `unread_files` say what they read; the
        # lens engine's cut of its rendered prefix, which this recorded, went with it on 2026-11-24.
        context_delivery=None,
    )

    # GOVERN (e): return the v1 contract plus the governance payload.
    out = ReviewOutput(
        findings=published,
        summary=_build_summary(published),
        risk_score=run.risk_score,
        intent=run.intent,
        all_findings=all_findings,
        lens_failures=lens_failures,
        corridor_failures=None,
        finder_drops=finder_drops,
        lens_yields=lens_yields,
        lens_skipped=None,
        judgment_notes=[],
        redrew=False,
        manifest=manifest,
        provenance=prov,
        repo_check=None,
    )

    # LEARN: day-1 distillation capture (opt-in, append-only JSONL).
    if capture_path:
        _capture_or_say(review_id, out, capture_path)

    return out


def _capture_or_say(review_id: str, out: ReviewOutput, capture_path: str) -> None:
    """Write the capture, or say on stderr why it could not be — never throw the review
    away over its side file.

    The capture is written INSIDE `review()`, after every paid stage has finished, and
    the hosted worker always asks for it. An `OSError` out of it (a full disk, a
    read-only mount, a path whose parent is a file) escaped `review()` and `run_review`:
    traceback, exit 1, no findings — and no manifest or usage either, because those are
    written after `review_fn` returns. The identical unwritable `--manifest` path has
    been absorbed since `harness/cli.py` learned that lesson; this is the same rule at
    the one side file written from in here.
    """
    try:
        capture_review(review_id, out, capture_path)
    except OSError as exc:
        print(f"diffox: could not write the capture to {capture_path} "
              f"({type(exc).__name__}: {exc}); the review continues without it",
              file=sys.stderr)
