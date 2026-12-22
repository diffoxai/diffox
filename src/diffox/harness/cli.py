# src/diffox/harness/cli.py
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import json
import os
import shlex
import signal
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Optional

from diffox import naming
from diffox.comment.i18n import reader_language as reader_language_of
from diffox.arms import ARMS, DEFAULT as DEFAULT_ARM, UnknownArm, apply_arm
from diffox.config import Refused
from diffox.harness.contract import (
    manifest_to_json,
    review_input_from_json,
    review_output_to_json,
)
from diffox.harness.report import FORMATS, gate_exit_code, render
from diffox.llm.envfile import ANTHROPIC_KEYS, MissingKeyError, load_env, require_key
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED, key_refusal
from diffox.llm.exec_client import DelegationError
from diffox.models import ReviewOutput

#: THE EXIT CODE OF A REVIEW THE MODEL'S VENDOR REFUSED BY ITS KEY (`llm.client.key_refusal`; 2026-11-25, step 4 of the
#: own-key program): the key was not accepted, or its organisation had no credit left. One code for each, because the
#: hosted worker says each on the pull request in its own words when the key was the account's own and has nothing to
#: read but this code: the engine's stderr is a traceback it masks for the journal.
#: Codes this command had not spent: 1 is every other failure, 2 a refusal before any call, 0 and 3 a review that ran
#: (`report.gate_exit_code`, whose docstring lists them all).
KEY_REFUSAL_EXITS = {KEY_REFUSED: 4, KEY_NO_CREDIT: 5}


def _write_manifest(out: ReviewOutput, path: str) -> None:
    """Write the content-addressed audit manifest as deterministic JSON.

    sort_keys + fixed indent keep the file byte-stable for identical inputs, which
    is what makes the record diffable and the content_hash independently checkable.
    """
    payload = manifest_to_json(out)
    if payload is None:
        raise ValueError(
            "a manifest path was requested but this ReviewOutput carries no "
            "AuditManifest; the governance wiring in review() (Task 30) must run "
            "for a manifest to exist"
        )
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


#: The three fields a finder writes for a reader. Named once so a fourth cannot be added
#: to `models.Finding` and forgotten by the record that looks for them.
_READER_ATTRS = ("claim_reader", "failure_scenario_reader", "fix_reader")


def _reader_text_anywhere(out: ReviewOutput) -> bool:
    """Does ANY finding on this output carry a reader-language field?

    BOTH LISTS, because they are different populations and either can hold the one that
    matters: `all_findings` is the pool and `findings` is what was published, and a
    denominator chosen for counting is not a reason to stop looking. See the note beside
    `inconsistent`, which this exists to serve.
    """
    for rows in (out.findings, out.all_findings):
        for finding in rows or ():
            if any(getattr(finding, name, None) for name in _READER_ATTRS):
                return True
    return False


def usage_report(out: ReviewOutput, llm, config, *, seconds: float, lang: Optional[str],
                 review_input=None) -> dict:
    """What the run COST, and how much of the diff it actually saw.

    A SEPARATE CHANNEL FROM THE MANIFEST, and that is a hard constraint rather than a
    preference. The manifest is content-addressed: identical inputs must produce an
    identical `content_hash`, which is what makes it usable as a replay key. Cost is the
    most run-varying fact there is — retries, tier fallbacks and cache hits all move it —
    so putting it there would break the guarantee for the sake of convenience.

    🔴 `lang` IS REQUIRED AND HAS NO DEFAULT. As `lang: Optional[str] = None` it recorded
    `asked=None` for a caller that simply forgot — so a `tr` review whose findings carried
    `claim_reader` produced `asked=None` beside `with_claim=1`, a record contradicting
    itself, and the English-vs-dead-stage ambiguity the `reader_language` block exists to
    remove came back through an optional parameter. A runtime guard was the wrong shape:
    this function sits inside `run_review`, in front of the post, where an exception
    returns the delivery to `pending` and buys the review a second time. A required keyword
    makes the omission a `TypeError` at the call site instead — a development-time failure.
    `None` is still sayable, by a caller that says it.

    THE FIELDS ARE CHOSEN FOR WHAT GOES MISSING SILENTLY, not for what is interesting.
    A wrong number gets noticed; a loss does not:

      * `funnel` separates "the diff was clean" from "every lens call failed". Without
        it, `published: 0` has two opposite readings and looks identical in both.
      * `coverage` reports the files in the diff against the files whose contents the
        engine was given. `prepare` caps at 25, so a 40-file pull request is reviewed on
        25 files' context and nothing in the output says so.
      * `lens_failures` makes a PARTIAL review legible. 7.6% of 488 recorded runs
        finished with at least one lens dead while emitting a well-formed document.
      * `dollars: null` when a vendor cannot price itself, WITH the reason — never 0.0.
        `RoutingClient.dollars()` raises for exactly this case, and turning that refusal
        into a zero is the absent-key-as-value defect this repo pays for most.
      * `call_dollars` is the SUM OF `by_stage[*]["dollars"]`, published under its own
        name rather than left implicit. `dollars` is the run total `llm.dollars()`
        reports, and since `d8c29ff` that total also carries Gemini context-cache
        STORAGE — a cost with no stage, because storage is billed per cache entry over
        its TTL, not per call. `by_stage`'s per-row sum was never going to include it, so
        without this key the artifact published two dollar figures that differ (measured
        +26.72% on the shipped arm) with nothing to say which one the per-stage
        percentages describe. `CLAUDE.md`'s "98.72% of the CALL COST" reads against this
        key; `dollars` is not the denominator that sentence uses.
    """
    ledger = _usage_rows(llm)
    # UNMETERED IS SAID ONCE, ON `calls`, AND THE LOOPS BELOW SEE AN EMPTY LIST. `by_stage`
    # and `call_dollars` keep their measured-empty shape for such a client because their
    # reader — `metrics.by_stage`'s `jsonb_each` — does not take a null; `calls: None`
    # beside them is what separates "not counted" from "zero calls".
    rows = [] if ledger is None else ledger

    by_stage: dict[str, dict] = {}
    for row in rows:
        stage = row.get("stage") or "unknown"
        agg = by_stage.setdefault(stage, {"calls": 0, "thoughts": 0, "dollars": 0.0,
                                          "seconds": 0.0, "unpriced": 0})
        agg["calls"] += 1
        agg["thoughts"] += row.get("thoughts") or 0
        # 🔴 A COST THAT WAS NEVER MEASURED IS NOT A MEASURED ZERO, and this line read
        # `row.get("cost") or 0.0` until it was counted. `OpenRouterClient` records
        # `"cost": None` on purpose when the gateway answers without a price, because its
        # own `dollars()` prices that row from the table afterwards — an aggregate that
        # adds 0.0 instead reports the call as free and the stage's share as smaller than
        # it was, in the same artifact whose run total IS corrected. `CLAUDE.md`: a
        # missing measurement must be recorded as `None`, never as `0`.
        #
        # AND THE GUARD ALREADY EXISTED AND COULD NOT FIRE. A since-retired dashboard
        # counted `unpriced` when a `by_stage` row's money is absent — but this function
        # is the only producer of `by_stage` in the repository, and it seeded the key at
        # `0.0` and added to it, so the value that guard watches for was unreachable by
        # construction. A gate and the value it selects must search the same set; this
        # writes the key the guard was already written to read.
        cost = row.get("cost")
        if cost is None:
            agg["unpriced"] += 1
        else:
            agg["dollars"] += float(cost)
        agg["seconds"] += row.get("seconds") or 0.0

    # THE SAME ARITHMETIC AS `by_stage`, summed once more here rather than left for a
    # reader to add up themselves — a total a reader has to reconstruct is a total that
    # silently drifts from what `by_stage` actually holds the moment either changes.
    #
    # STILL A SUM AND NOT `None` WHEN SOMETHING IS UNPRICED, deliberately: `dollars`
    # below is the run total and carries the vendor's own correction, so this stays the
    # LOWER BOUND of what the calls cost and `unpriced` beside it says how many rows are
    # missing from it. Two figures that disagree are the record; one figure that hides
    # which rows it could not see is not.
    # 🔴 WHICH ENDPOINT ANSWERED, and which call closed the wave. Both were on every
    # row the OpenRouter client writes and on nothing the record kept, so a 1,687s
    # production review could be timed and priced and not ATTRIBUTED — the 2026-09-02
    # routing measurement had to be re-run on the benchmark to learn what the box had
    # already seen. `by_provider` is `None` when no row names one (Gemini rows do not):
    # absent, not "measured and empty". `slowest_call` is the review's duration in the
    # lens wave's `max()` sense, so it is the first thing to read about a slow review.
    by_provider: Optional[dict[str, dict]] = None
    if any("provider" in row for row in rows):
        by_provider = {}
        for row in rows:
            name = row.get("provider") or "unknown"
            agg = by_provider.setdefault(name, {"calls": 0, "output": 0, "seconds": 0.0,
                                                "tok_s": 0.0, "dollars": 0.0, "failed": 0,
                                                "unpriced": 0})
            agg["calls"] += 1
            agg["output"] += row.get("output") or 0
            agg["seconds"] += row.get("seconds") or 0.0
            # THE SAME ARITHMETIC AS `by_stage` ABOVE, and it was not: this line read
            # `float(row.get("cost") or 0.0)` while the per-stage loop 30 lines up counts
            # the very same `cost is None` under `unpriced`. One artifact, the same rows,
            # two answers — the per-endpoint half calling a call free where the per-stage
            # half says it could not be priced. A gate and the value it selects must
            # search the same set, and the two halves of one figure are that too.
            cost = row.get("cost")
            if cost is None:
                agg["unpriced"] += 1
            else:
                agg["dollars"] += float(cost)
            # `discarded` IS NEITHER WORK NOR A FAILURE. The provider answered and billed
            # us; `_call_and_read` threw the answer away. Counting it here would merge a
            # burned call with a provider that refused — the distinction this column
            # exists to make. The row itself carries it, with its money beside it.
            outcome = row["outcome"] if "outcome" in row else "ok"
            agg["failed"] += 1 if outcome not in ("ok", "retried", "discarded") else 0
        for agg in by_provider.values():
            agg["tok_s"] = round(agg["output"] / agg["seconds"], 1) if agg["seconds"] else 0.0
            agg["dollars"] = round(agg["dollars"], 6)
            agg["seconds"] = round(agg["seconds"], 1)
    slowest_call = None
    if rows:
        slow = max(rows, key=lambda r: r.get("seconds") or 0.0)
        secs = slow.get("seconds") or 0.0
        slowest_call = {
            "stage": slow.get("stage"), "label": slow.get("label"),
            "provider": slow.get("provider"), "seconds": secs,
            "thoughts": slow.get("thoughts") or 0,
            "tok_s": (round((slow.get("output") or 0) / secs, 1)
                      if secs and "output" in slow else None),
        }

    call_dollars = sum(agg["dollars"] for agg in by_stage.values())
    call_dollars_unpriced = sum(agg["unpriced"] for agg in by_stage.values())

    dollars: Optional[float] = None
    dollars_note = None
    getter = getattr(llm, "dollars", None)
    if callable(getter):
        try:
            dollars = getter()
        except NotImplementedError as exc:
            # Recorded, not swallowed and not zeroed: the refusal carries WHICH vendor
            # cannot be priced, and that sentence is the whole value of the raise.
            dollars_note = str(exc)
        else:
            # A SECOND WAY TO COME BACK EMPTY, alongside the raise above. `dollars()`
            # RETURNS `None` (rather than raising) when a client CAN price itself but
            # one recorded fact was missing — `GeminiClient.dollars()` since
            # 2026-08-16, when a context-cache entry never reported a token count.
            # Without this branch that `None` would reach the report with no
            # `dollars_note` at all: a caller reading `dollars is None` would see an
            # unexplained gap, the same silence the raise/note pair above exists to
            # close for the unmetered case.
            if dollars is None:
                dollars_note = (
                    "a context-cache entry did not report a token count, so this "
                    "run's storage bill is unknown (see GeminiClient.dollars())"
                )
    else:
        dollars_note = "this client does not meter its calls"

    funnel = dict(getattr(out.manifest, "funnel", None) or {})
    # WHAT THE REVIEW TOOK THE CHANGE TO BE, by the path the funnel takes: the manifest holds it and this is the
    # copy the service reads (`reviews.usage` stores this report whole). A dict or `None`, never a guess.
    recorded_intent = getattr(out.manifest, "intent", None)
    intent = recorded_intent if isinstance(recorded_intent, dict) else None
    # 🔴 WHAT WAS ASKED, BESIDE WHAT CAME BACK. `Finding.claim_reader is None` means two
    # different things — the finder was never asked (an English review) and it was asked
    # and nothing arrived — and in the capture the two are byte-identical, so a dead
    # language stage read exactly like a clean English run. That is the most expensive
    # defect class in this repository, and `asked` is what separates them: `asked=None`
    # is English, `asked="tr"` with `with_claim` short of `findings` is a stage that ran
    # and lost. Each field is counted rather than a single boolean, because `fix` is
    # OPTIONAL in the domain — `with_fix < findings` is normal and `with_claim <
    # findings` is not, and one flag could not say which had happened.
    #
    # HERE AND NOT THE MANIFEST: the manifest is content-addressed and this is a per-run
    # fact, the same line `dollars` lives on the other side of.
    # 🔴 THE DENOMINATOR IS NAMED, WHICH IS THE HALF OF THE REVIEWER'S FINDING THAT HELD.
    # It said `out.all_findings or out.findings` merges "an explicit zero total" with "no
    # total recorded" and asked for `is not None`. That branch is wrong for this type:
    # `ReviewOutput.all_findings` is `field(default_factory=list)`, so `[]` is what a
    # caller that set NOTHING gets — an explicit zero is not expressible and `is not None`
    # would report 0 for every ordinary construction. The half that stands is its last
    # sentence: a reader could not tell whether `findings` counted the whole pool or only
    # the published set. So `counted` says which, and the number stops being ambiguous
    # without pretending the type can carry a distinction it cannot.
    _counted = "all" if out.all_findings else "published"
    _reader_rows = list(out.all_findings or out.findings or [])
    _asked = reader_language_of(lang)
    _with_claim = sum(1 for f in _reader_rows if getattr(f, "claim_reader", None))
    _with_scenario = sum(
        1 for f in _reader_rows if getattr(f, "failure_scenario_reader", None))
    _with_fix = sum(1 for f in _reader_rows if getattr(f, "fix_reader", None))
    reader_language = {
        "asked": _asked,
        # 🔴 THE CONTRADICTION IS NAMED RATHER THAN LEFT FOR A READER TO SPOT. A reader
        # field exists ONLY because the finder was asked, so `asked is None` with any of
        # them present is a caller error — and a required-but-nullable `lang` still
        # permits it. Not reachable through `run_review`, which hands the finder and this
        # record the same value two lines apart; reachable by a direct caller, and "a
        # reader would notice" is not a record. ALWAYS PRESENT, so it cannot become the
        # absent-key-read-as-a-value defect it exists to close.
        #
        # 🔴 AND IT MUST NOT REUSE THE COUNTED SUMS, which the first version did.
        # `_with_claim` is a sum over `_reader_rows`, and that is the POOL when a pool
        # was recorded, so a translated claim sitting in `findings` while the pool
        # carried none reported `inconsistent: False`: the flag's own subject, in the
        # one shape it could not see. `counted` and this answer DIFFERENT questions —
        # one is a choice about what to count, the other is whether the record can be
        # trusted — so they may not share a population.
        "inconsistent": _asked is None and _reader_text_anywhere(out),
        "counted": _counted,
        "findings": len(_reader_rows),
        "with_claim": _with_claim,
        "with_scenario": _with_scenario,
        "with_fix": _with_fix,
    }
    coverage = None
    if review_input is not None:
        from diffox.context.diff import changed_files, parse_diff
        from diffox.context.elide import carries_marker

        # THE MANIFEST'S OWN DERIVATION (`changed_files`), with no ranges to add: a file
        # deleted outright has nowhere to anchor, and counting it here raised the
        # missing-context alert on every PR that deleted one.
        in_diff = changed_files(parse_diff(review_input.diff))
        given = sorted(review_input.file_context or {})
        # INTERSECTED WITH THE DIFF, not `len(given)`. `file_context` may carry files the
        # diff never touched, and counting all of its keys inflated `files_with_context`
        # until it reached `files_in_diff` — which is exactly the condition the summary
        # uses to decide there is NO coverage gap. So extra context could SUPPRESS the
        # warning about missing context, while `files_without_context` below still listed
        # the missing files: two fields describing one thing and disagreeing.
        with_context = [f for f in in_diff if f in set(given)]
        coverage = {
            "files_in_diff": len(in_diff),
            "files_with_context": len(with_context),
            # Named, not counted: "3 files were truncated" sends the reader hunting.
            "files_without_context": [f for f in in_diff if f not in set(given)],
            # THE THIRD STATE, DERIVED AND NOT TRANSPORTED. `contract.review_input_from_json`
            # builds `ReviewInput` from an explicit key list, so a new key on the payload
            # would be dropped silently at the ingress — at exit 0, with the record reading
            # as though nothing was elided. The bodies are already here; ask the elider.
            "files_elided": [f for f in with_context
                             if carries_marker(review_input.file_context[f])],
        }

    return {
        "seconds": round(seconds, 1),
        "dollars": dollars,
        "dollars_note": dollars_note,
        "call_dollars": call_dollars,
        # HOW MANY ROWS `call_dollars` COULD NOT SEE. Present even when zero, so a reader
        # never has to guess whether an absent key means "everything priced" or "this
        # writer predates the key" — the same rule `by_stage` now follows per stage.
        "call_dollars_unpriced": call_dollars_unpriced,
        # THE THREE SEATS: readers join these values into a sentence (`tools/pr_summary`). A union review named its
        # second finder here too, until the union was deleted on 2026-11-23.
        "models": {"finder": config.finder_model, "mechanical": config.mechanical_model,
                   "verify": config.verify_model},
        "calls": None if ledger is None else len(rows),
        "by_stage": by_stage,
        "by_provider": by_provider,
        "anthropic_keys": _anthropic_keys(rows),
        # THE JUDGMENT SEAT'S TRANSPORT HANDOVERS, `None`: "this run carried no seat", which is every run since the seat
        # was deleted on 2026-11-23. THE KEY STAYS so the usage record keeps the shape every stored one has; its readers
        # read `None` as they always did.
        "judge_handovers": None,
        "slowest_call": slowest_call,
        "funnel": funnel,
        "intent": intent,
        # WHO FOUND WHAT, for a review that ran two finders (`ReviewOutput.union`): `None` on every review since the
        # union was deleted on 2026-11-23. THE KEY STAYS for the shape every stored usage record has.
        "union": getattr(out, "union", None),
        "reader_language": reader_language,
        "coverage": coverage,
        "lens_failures": [list(x) for x in (out.lens_failures or [])],
        # VERIFY's losses, in their own key. The panel renders `lens_failures` as the
        # agents that were skipped, so a corridor provider error filed there named a
        # casualty that never existed. Always present, like `call_dollars_unpriced`
        # above, so an absent key cannot be read as "this review had none". AND `None` STAYS `None`: the look runs
        # no verification (`review._assemble` writes `None`, as the lite pipeline did), and `[]` here is what the
        # console reads as one that ran and lost nothing.
        "corridor_failures": (None if out.corridor_failures is None
                              else [list(x) for x in out.corridor_failures]),
        # WHICH TIER ANSWERED, and it is load-bearing rather than bookkeeping.
        # `GeminiClient.PRICE_BY_MODEL`'s own comment says a wrong tier assumption is
        # "visible rather than silent" because "`tiers_used` records which tier
        # answered" -- and the field never reached this artifact, so a 100-PR run that
        # cost $18.65 left nothing on disk able to say it. Data held only in the
        # client object is not a record.
        #
        # The price it decides, re-read 2026-08-29 from the vendor's own pricing page
        # AND from OpenRouter's per-endpoint listing, which agree to the cent:
        # `gemini-3.7-flash` is $0.750/$3.750 on AI-Studio-STANDARD and $0.375/$1.875 on
        # AI-Studio-FLEX. `GeminiClient` builds `genai.Client(api_key=...)`, which is AI
        # Studio, and this module defaults the tier to "standard" a few hundred lines up
        # -- so whether a published figure is right or 2x low turns on this one string.
        #
        # 🔴 THIS PARAGRAPH USED TO END "unless the 50% campaign is live", AND THAT
        # CLAUSE IS THE MUDDLE THAT BOUGHT THE 2x. The campaign is not a discount
        # waiting to be applied to $0.750/$3.750; it is WHY standard is $0.750/$3.750
        # rather than the $1.50/$7.50 the vendor's page dates to 2027-01-01. Halving it
        # a second time lands exactly on the FLEX row, which is why the wrong constant
        # read like a real number for as long as it did. What settles it is the price
        # audit, never a sentence here.
        #
        # A COUNT PER TIER, not a list: a tier fallback is the thing worth reading and
        # 1,358 positional entries would bury it. `None` rather than `{}` when the
        # client cannot report one, because an empty mapping reads as "measured, and
        # nothing was served" -- the absent-key-as-value defect this repository has
        # shipped twice.
        "tiers_used": (dict(Counter(tiers)) if (tiers := list(
            getattr(llm, "tiers_used", None) or [])) else None),
        "review_id": getattr(out.manifest, "review_id", None),
    }


def _anthropic_keys(rows: list) -> Optional[dict]:
    """`{key name: attempts}` over the rows that name the Anthropic key they went out on
    (`llm/client.LLMClient._row`'s `key_name`), or `None` when no row names one — no
    Anthropic seat ran, which is not "zero calls on each key".

    WHICH KEY PAID, PER RUN, ON THE ONE CHANNEL THAT OUTLIVES IT: `llm_calls` has a fixed
    column set and no column for the key, while this report is stored whole
    (`reviews.usage`). A run with calls on both keys is a run that failed over; the refused
    attempt on the first key is counted too, because it is a row — what it cost is the row's."""
    named = Counter(row["key_name"] for row in rows if "key_name" in row and row["key_name"] in ANTHROPIC_KEYS)
    return dict(named) if named else None


def _write_usage(report: dict, path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


def _usage_rows(llm) -> "list[dict] | None":
    """Every attempt row the client kept, from whichever accessor it offers.

    ONE DERIVATION, TWO READERS. `usage_report` aggregates these rows and `_write_calls`
    stores them; the same `usage_rows`-then-`usage` fallback written twice is the
    duplication `CLAUDE.md` names as the defect, and the two would drift the first time a
    client grows a third accessor.
    """
    # 🔴 PRESENCE, NOT TRUTHINESS. `usage_rows() or usage` read a MEASURED zero — a router
    # whose vendors made no call answers `[]` — as "this accessor is absent" and fell
    # through to the next one. No client today carries both (`RoutingClient` has no
    # `.usage`), but it is the `.get(...) or default` shape `CLAUDE.md` bans, and this one
    # function now feeds both `usage_report` and `--calls`.
    #
    # 🔴 AND A CLIENT WITH NO LEDGER IS `None`, NEVER `[]`. `ExecClient` (`--agent-command`)
    # keeps no `usage` at all, and `[]` for it read exactly like a run that measured zero
    # calls — `calls: 0` beside a review the delegated agent made dozens of calls for, and an
    # empty `--calls` file that loads as "nothing was retried". `None` is "nobody counted".
    # BOTH ACCESSORS SAY "NOBODY COUNTED" THE SAME WAY: a `usage_rows()` answering `None`
    # used to raise `TypeError` in `list(None)` while a `usage` of `None` answered `None`.
    usage_rows = getattr(llm, "usage_rows", None)
    rows = usage_rows() if callable(usage_rows) else getattr(llm, "usage", None)
    return None if rows is None else list(rows)


def _write_calls(rows: list[dict], path: str) -> None:
    """The per-attempt ledger, one JSON object per line.

    JSONL RATHER THAN JSON, for `--capture`'s reason: these are a stream a reader
    consumes line by line, so one unreadable line costs one row instead of the file.
    `sort_keys` so two runs of one review produce comparable bytes.
    """
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


# The settings a stage can name a model in. Used for VENDOR DETECTION — which clients to
# build. This once read "being generous is free: an unused client costs nothing", and that
# was wrong: an idle seat whose client cannot price itself makes `RoutingClient.dollars()`
# refuse, so the shipped stack could not report what a review cost. A missing seat still
# fails mid-review, so both directions are real and the condition has to be right rather
# than generous — see `_dispatched_claude_setting`.
_MODEL_SETTINGS = ("finder_model", "verify_model", "mechanical_model", "judge_model")


def _dispatched_model_settings(config) -> tuple[str, ...]:
    """The settings `review()` can actually send a call to, under THIS config.

    NOT `_MODEL_SETTINGS`. The two lists answer different questions and the tuple
    above used to answer both, which cost the product its ability to run:

    * `judge_model` is scored BY the benchmark, never called by `review()`. It has
      defaulted to a `claude-` id since long before the engine moved off Anthropic,
      so the shipped configuration — every stage on `openai/gpt-5.6-luna` — refused
      to start without an ANTHROPIC_API_KEY it would never spend. Measured by
      running it: with only OPENROUTER_API_KEY set, `build_client(Config())` raised
      `MissingKeyError ... because Config.judge_model names a Claude model`.

    * `verify_model` was called only from K2 (`k2_adversarial`) and K3
      (`k3_confirmation`), which both shipped off, so the preflight read those flags
      rather than demand a credential for a stage the corridor returned before
      reaching. Both stages went with the lens engine on 2026-11-24 and their flags
      with `Config`'s lens settings on 2026-11-25, so no stage dispatches it now.

    So the question is not "which settings name a model" but "which models can this
    configuration put on the wire". The seats a configuration could add to that set —
    a second reviewer, a second finder, ultra-lean's second seat, the repository
    check's two models — left `Config` on 2026-11-25 too; `mechanical_model` stays
    the second answer it was, until step 7 removes the client that reads it.
    """
    return ("finder_model", "mechanical_model")


#: THE PREFIX `build_client` ROUTES TO ANTHROPIC'S CLIENT, the one client that holds a tool loop (`LLMClient.run_tools`):
#: one constant for the seat it registers, the credential it demands (`_dispatched_claude_setting`) and the answer a dry
#: run gives without building a client (`_dry_run_refusal`), so the three cannot come to search different sets.
_ANTHROPIC_PREFIX = "claude-"


def _tool_loop_prefixes() -> tuple[str, ...]:
    """THE PREFIXES WHOSE SEAT HOLDS A TOOL LOOP, which is what the look reads the repository through: Anthropic's
    (`LLMClient.run_tools`) and OpenAI's own platform (`openai_platform.OpenAIClient.run_tools`). One answer for the seat
    `build_client` registers and the refusal a dry run gives without building one (`_dry_run_refusal`)."""
    from diffox.llm.openai_platform import OPENAI_PREFIX  # noqa: PLC0415 - lazily, like every client this module builds

    return (_ANTHROPIC_PREFIX, OPENAI_PREFIX)


def _unpriced_openai_refusal(config) -> Optional[str]:
    """Why OpenAI's own platform client would refuse this configuration before the review starts, or `None`: a setting a
    review sends calls to (`_dispatched_model_settings`) names a `gpt-` id the client has no price for. ONE ANSWER for the
    seat `build_client` builds, the refusal it raises and the refusal a dry run gives, so the three search one set."""
    from diffox.llm.openai_platform import OPENAI_PREFIX, PRICE_BY_MODEL, serves  # noqa: PLC0415 - lazily, as above

    unpriced = [f"Config.{name}={getattr(config, name)!r}" for name in _dispatched_model_settings(config)
                if (getattr(config, name, "") or "").startswith(OPENAI_PREFIX) and not serves(getattr(config, name))]
    if not unpriced:
        return None
    return (f"{', '.join(unpriced)}: OpenAI's own platform client has no price for it; it serves "
            f"{', '.join(sorted(PRICE_BY_MODEL))}")


def _dry_run_refusal(config, agent_command: Optional[list[str]]) -> Optional[str]:
    """Why the look could not run this invocation, asked of the configuration alone, or `None`.

    A DRY RUN BUILDS NO CLIENT, so it cannot ask a seat the way the review does (`look.pipeline.refuse_unrunnable`,
    whose seat questions `llm=None` skips). Without this a dry run printed "what the look would send" for an invocation
    the review then refuses, exit 0 against exit 2. It asks what `build_client` would build instead: an agent command
    builds an `ExecClient`, which holds no tool loop, and a finder outside `_tool_loop_prefixes()` goes to a client that
    holds none either."""
    if agent_command:
        return ("--agent-command delegates every call to an agent, which runs no tool loop, and the look reads the "
                "repository through one (`LLMClient.run_tools`)")
    if not (config.finder_model or "").startswith(_tool_loop_prefixes()):
        return (f"Config.finder_model={config.finder_model!r}: no seat this command builds runs a tool loop for it, "
                "and the look reads the repository through one (`run_tools`, on a "
                f"{' or '.join(repr(p) for p in _tool_loop_prefixes())} model)")
    return _unpriced_openai_refusal(config)


def _dispatched_claude_setting(config) -> Optional[str]:
    """The dispatched stage setting that names a `claude-` model, or None.

    ONE RULE, TWO READERS: whether to REGISTER the Anthropic seat, and whether to demand
    its credential. They were separate — the seat unconditional, the preflight
    conditional — and the mismatch had a measured cost, below.
    """
    return next(
        (name for name in _dispatched_model_settings(config)
         if (getattr(config, name, "") or "").startswith(_ANTHROPIC_PREFIX)),
        None,
    )


def _require_anthropic_credential(config, client) -> None:
    """MissingKeyError before the first paid call, not a TypeError after HUNT.

    Only one of the two providers was ever preflighted. `GeminiClient.__init__` calls
    `require_key`, so a missing GOOGLE_API_KEY has always failed while the clients
    were being built — but `anthropic.Anthropic()` constructs happily with
    `api_key=None` and refuses only when a request is issued. When the finder was
    Gemini and the verifier Claude, a missing ANTHROPIC_API_KEY surfaced mid-review,
    after the whole HUNT stage had been billed: the operator paid the finder and got
    nothing.

    Three gates, all there to avoid refusing a run that would have worked:

    * a DISPATCHED setting must name a `claude-` model — see
      `_dispatched_model_settings`, which reads the stage flags rather than the
      static settings tuple. `clients` always carries an Anthropic entry, and a
      configuration that never routes a call to it must not need its key.
    * the SDK object must have resolved no credential of its own. ANTHROPIC_AUTH_TOKEN
      is a valid answer that an `os.environ["ANTHROPIC_API_KEY"]` check cannot see,
      which is why this interrogates the constructed client rather than the
      environment.

    `sdk is None` is the third way out, and it exempts a STUBBED FACADE, not an
    injected client: a test that replaces `LLMClient` or its `__init__` with a no-op
    never assigns `_client`, so there is no SDK object to interrogate and no paid call
    to protect. `LLMClient(config, client=…)` injection is NOT exempt — an injected
    client is interrogated like any other, and the bare stub shape the unit tests pass
    (neither `api_key` nor `auth_token`) would be gated. It cannot arise here anyway:
    the one call site below always hands over the `LLMClient(config)` this module
    builds for its own client table, a few lines above the call.
    """
    # OVER THE DISPATCHED SETTINGS ONLY. `judge_models` used to be consulted here
    # too, on the same mistaken premise as `judge_model`: the judge scores an arm
    # offline, through a client the eval tools build for themselves, and no path
    # from `review()` reaches it. Requiring its credential blocked a review that
    # would have run.
    setting = _dispatched_claude_setting(config)
    if setting is None:
        return
    sdk = getattr(client, "_client", None)
    if sdk is None or getattr(sdk, "api_key", None) or getattr(sdk, "auth_token", None):
        return
    require_key("ANTHROPIC_API_KEY", setting=setting, provider="Claude")


def build_client(config, agent_command: Optional[list[str]] = None):
    """One client per vendor named in `config`, behind the LLMClient-shaped facade.

    `agent_command` REPLACES the vendor clients rather than joining them: once an
    installed coding agent owns the call there is no model id left to route on, and
    the operator's agent config — not `Config` — decides what actually answers. See
    `diffox.llm.exec_client` for why that is a cost mechanism and not an arm.

    The entry point used to build a bare `LLMClient`, which speaks only to
    Anthropic — while `Config.mechanical_model` defaults to `gemini-3.6-flash`. So
    `diffox review` could not run the configuration it ships, and nobody noticed
    because every measurement went through a separate tool that built its own
    router. The first non-benchmark invocation of this CLI found it.

    Vendor detection is by model-id prefix, matching `RoutingClient`'s own rule.
    The Gemini client is imported lazily and only when a `gemini-` model is
    actually configured, so an all-Anthropic config still runs with no Google SDK
    present.
    """
    from diffox.llm.client import LLMClient
    from diffox.llm.router import RoutingClient

    if agent_command:
        from diffox.llm.exec_client import ExecClient

        # Loud, on stderr, and here rather than in `main` so every entry point that
        # builds a client gets it — the eval runners build their own. Commit 22a8e1c
        # in this tree walked back a flag that measured a stack the product does not
        # ship; this is the same hazard with the model chosen by someone else.
        print(
            "diffox: DELEGATING every completion to "
            f"{' '.join(agent_command)!r}. Whatever model that agent is configured "
            "with is what reviews this change — no published score describes it, so "
            "a delegated run is not a measured arm and its cost is billed to that "
            "agent's account, not reported by --manifest.",
            file=sys.stderr,
        )
        return ExecClient(config, agent_command)

    models = {
        getattr(config, name, "") or ""
        for name in _MODEL_SETTINGS
    }
    models |= set(getattr(config, "judge_models", None) or [])

    # THE ANTHROPIC SEAT IS CONDITIONAL, and "an unused client costs nothing" — what the
    # comment above `_MODEL_SETTINGS` used to claim — was measurably false. `LLMClient` had
    # no `dollars()`, and `RoutingClient.dollars()` REFUSES to total a run when any
    # registered route cannot price itself, because a total missing a vendor looks exactly
    # like a correct one. So an idle Anthropic seat cost the shipped stack its ability to
    # report what a review cost.
    #
    # MEASURED 2026-08-16 on this repository's own diff: 23 calls, per-stage totals
    # summing to $0.279, and `dollars: null` with the note "the client(s) behind
    # ['claude-'] do not meter their calls". `dollars()`'s own docstring predicted this
    # exact moment — "the moment a stage names a `claude-` model, OR SOMEONE REPORTS COST
    # FROM THE CLI, the number comes back missing a vendor".
    #
    # The seat is still dropped when nothing routes to it. When something does, it
    # prices itself since 2026-10-01 (`LLMClient.dollars`). Its rates are constants in
    # `src/`, and a wrong constant is how this project reported Opus at three times its
    # real rate for a year.
    anthropic_client = LLMClient(config) if _dispatched_claude_setting(config) else None
    clients: dict[str, object] = {}
    if anthropic_client is not None:
        clients[_ANTHROPIC_PREFIX] = anthropic_client
    # OPENAI'S OWN PLATFORM, ON A DISPATCHED SETTING ONLY, by the rule the Anthropic seat keeps (`_dispatched_claude_setting`):
    # its constructor demands `OPENAI_API_KEY`, so a seat built for a setting no call reaches would refuse a review that would
    # have run. THE SAME SETTINGS ARE THE ONES ASKED whether the client can price their model, before the review starts: a
    # setting no call reaches is neither given a seat nor refused for one.
    from diffox.llm.openai_platform import OPENAI_PREFIX

    on_openai = [name for name in _dispatched_model_settings(config)
                 if (getattr(config, name, "") or "").startswith(OPENAI_PREFIX)]
    if on_openai:
        from diffox.llm.openai_platform import OpenAIClient, UnservedModel

        refusal = _unpriced_openai_refusal(config)
        if refusal is not None:
            raise UnservedModel(refusal)
        clients[OPENAI_PREFIX] = OpenAIClient(config)
    if any(m.startswith("gemini-") for m in models):
        from diffox.llm.gemini import GeminiClient, gemini_model_in

        # THE TIER, EXPLICITLY. `GeminiClient(config)` left `service_tier` at None,
        # which bills the account default — while every dollar figure this project
        # has published came from a client the measurement harness constructed with
        # `service_tier="flex"`. `PRICE` is exactly 2x `PRICE_FLEX`, so the shipped
        # product could be paying twice the number that describes it: ~$1.88/PR against
        # the measured $1.27.
        #
        # Same defect class as `finder_model` before 3e9601f — a shipped
        # configuration no benchmark had ever scored, invisible because the request
        # still succeeds and the client prices whatever tier actually served it.
        #
        # The deeper fault was the absence of a CHOICE: `Config` had no tier field
        # and this function read no environment, so an operator could not select flex
        # even knowing it was half price. Flex is best-effort capacity — measured, 3
        # of 16 large calls came back 503 and one eight-call burst took 975s against
        # another's 83s — so the latency trade belongs to whoever runs the review,
        # not to this line. Default to what was measured; let them override.
        #
        # `fallback_tier` only for flex: it converts a capacity denial into full
        # price for that one call instead of a lost lens. On standard there is no
        # cheaper tier to fall back FROM, and passing one would only widen the retry
        # budget (`gemini.py`: `self.retries + (1 if self.fallback_tier else 0)`).
        # THE DEFAULT IS `standard`, AND IT USED TO BE `flex`. The paragraph above
        # ends "Default to what was measured", which was right when it was written and
        # was falsified by a later measurement that never reached this line: flex was
        # re-measured at 100% 503 refusal, and turning it off was recorded as 1.90x
        # faster AT THE SAME COST — same cost because a refused flex call falls back to
        # standard and is billed there anyway, so what flex was buying was not half
        # price but the retry latency in front of it.
        #
        # THAT DECISION LIVED ONLY IN PROSE, and this line is what it cost. Nothing set
        # `PROOFREAD_SERVICE_TIER` — not the environment, not `.env`, and no workflow —
        # so every review shipped on the tier a measurement had already refused.
        # Measured end to end on 2026-08-25: a review of a 37 KB payload ran 1121s and
        # produced NOTHING, dying in `infer_intent`, which is the pipeline's FIRST and
        # CHEAPEST call (309-byte prompt, 171-byte schema, `effort="low"`). The same
        # call, same key, same minute, through a client built without the tier: 3.7s.
        # Isolated by construction — identical prompt, schema and effort, one probe per
        # tier:
        #
        #     service_tier="standard"  -> 2.2s
        #     service_tier=None        -> 2.1s
        #     service_tier="flex"      -> still hanging at 45s
        #
        # The mechanism is that `503` is IN `_RETRYABLE`, so a refusal is not a fast
        # failure — it is `retries` attempts plus the flex-only `fallback_tier`, each
        # bounded only by the client's 600s request timeout. A tier that refuses is
        # therefore strictly more expensive in time than one that serves, and free of
        # any saving in money.
        #
        # THE OVERRIDE IS UNCHANGED AND STILL THE POINT: the latency trade belongs to
        # whoever runs the review. `PROOFREAD_SERVICE_TIER=flex` still selects it. What
        # changes is which way the default falls when nobody chooses, and it now falls
        # to the tier that answers.
        _tier = (naming.usable("SERVICE_TIER") or "standard").strip() or "standard"
        # THE MODEL THE CONFIG NAMES, not the constructor's default. Calls would
        # reach the right model anyway — `RoutingClient._resolve` forwards
        # `finder_model` for unnamed calls and every stage that names one is
        # honoured — but `self.model` is NOT only a fallback: `_cache_for` creates
        # the context cache with `caches.create(model=self.model)`, and Gemini binds
        # cached content to one model. Left at the default this builds a
        # `gemini-3.6-flash` cache and hands it to `gemini-3.7-flash` calls.
        #
        # That is not a small loss to shrug at: the cache serves 94.6% of input
        # tokens at a tenth of the rate on the shipped arm.
        # SEARCHED OVER THE SAME SET THAT OPENED THE SEAT. The gate above tests
        # `models`, which includes the judge ids; this picker looked only at the three
        # stage settings. A config naming a `gemini-` model ONLY as the judge therefore
        # passed the gate, resolved `_gem` to None, and `GeminiClient` raised at CLI
        # STARTUP — a crash before any review began. Measured 2026-08-16 with
        # `judge_models=["gemini-3.7-flash"]` and three `claude-` stages. Removing the
        # literal default is what turned a wrong-cache bug into a hard failure.
        #
        # Stage order first, because `self.model` is what `_cache_for` binds the context
        # cache to and the review's own calls are what the cache serves; a judge id is
        # the fallback, not the preference. `sorted` on the tail so the choice is
        # deterministic — `models` is a set, and this project hashes its config.
        #
        # NO LITERAL FALLBACK. This read `"gemini-3.6-flash"`, an id that stopped being
        # shipped on 2026-08-13; a stale id written as the sensible answer is what the
        # next reader copies. `GeminiClient` still raises on None rather than guessing,
        # which is now reachable only if the gate itself is wrong.
        _gem = gemini_model_in(config.finder_model, config.mechanical_model,
                               config.verify_model, *sorted(models))
        clients["gemini-"] = GeminiClient(
            config,
            model=_gem,
            service_tier=_tier,
            fallback_tier="standard" if _tier == "flex" else None,
        )
    # AFTER the Gemini client, deliberately: that constructor is where GOOGLE_API_KEY
    # is checked, and with both keys missing the operator should hear about the stage
    # that would have failed FIRST — the finder runs before the verifier.
    # The `flash` tier names every stage `deepseek/...`, and `RoutingClient`
    # dispatches on the id's prefix — without this the calls fall through to the
    # Anthropic client, which would send an OpenRouter model id upstream and fail on
    # a model that does not exist there, mid-review.
    #
    # EVERY GATEWAY PREFIX, not just the one the flash tier used. OpenRouter is a
    # gateway rather than a vendor, so one client answers for all of them
    # (`openrouter.py::_resolve_model` honours the per-call model) — but a prefix
    # that is not REGISTERED never reaches it. Measured 2026-08-14: `openai/` and
    # `x-ai/` were both missing here while a separate evaluation tool had them, so
    # every arm this project ran on those vendors went around the entry point and the
    # product could not have served the model it was being asked to adopt. That is
    # this repo's own worst error class.
    #
    # SO THE ROSTER IS READ FROM THE CLIENT THAT ANSWERS FOR IT, not written again here.
    # It was a hand-written literal beside a second hand-written literal in that
    # evaluation tool, and the pull request that added `openrouter/` to both claimed
    # they already derived from one constant when neither did. A parity test over two
    # literals proves the copies agree today and still leaves two places to edit; one
    # definition leaves none.
    from diffox.llm.openrouter import GATEWAY_VENDOR_PREFIXES

    if any(m.startswith(GATEWAY_VENDOR_PREFIXES) for m in models):
        from diffox.llm.openrouter import OpenRouterClient

        gateway = OpenRouterClient(config)
        for prefix in GATEWAY_VENDOR_PREFIXES:
            if any(m.startswith(prefix) for m in models):
                clients[prefix] = gateway
    if anthropic_client is not None:
        _require_anthropic_credential(config, anthropic_client)
    return RoutingClient(config, clients)


def run_review(
    obj: dict,
    *,
    review_fn,
    llm,
    config,
    manifest_path: Optional[str] = None,
    capture_path: Optional[str] = None,
    usage_path: Optional[str] = None,
    calls_path: Optional[str] = None,
    collect_output: Optional[list] = None,
    lang: Optional[str] = None,
) -> dict:
    """Pure wiring: parse Martian JSON -> review_fn -> Martian JSON.

    `manifest_path` is a keyword-only, default-None ADDITIVE extension: the
    original call form `run_review(obj, review_fn=…, llm=…, config=…)` behaves
    exactly as before and the returned dict shape never changes.

    `collect_output` is the same kind of extension, and exists because the returned dict IS the Martian contract:
    widening it would change what the benchmark reader parses. (`collect_failures` beside it carried a review's dead
    lenses out the same way, for the command line's "incomplete" line, until that line went with the lens engine on
    2026-11-25.)
    """
    review_input = review_input_from_json(obj)
    # THE THREE-ARGUMENT CALL FORM IS PRESERVED WHEN CAPTURE IS OFF, and that is not
    # fussiness: `review_fn` is injected, and the fakes throughout the suite accept
    # exactly `(review_input, llm, config)`. Passing a fourth argument unconditionally
    # would break every one of them for a feature they never asked for. Same reasoning
    # `manifest_path` is documented with above.
    extra = {"capture_path": capture_path} if capture_path else {}
    # THE SAME RULE FOR THE SAME REASON, and `en` counts as "not asked": passing it
    # would put a fourth argument in front of every injected fake for a language that
    # changes nothing, and `finding_list_schema` would answer with the English schema
    # anyway — one derivation of "is there a second language", not two.
    reader = reader_language_of(lang)
    if reader is not None:
        extra["lang"] = reader
    # `monotonic`, not `time()`: a clock adjustment mid-review would otherwise report a
    # negative duration, and this number is read as "is the reviewer slow today".
    _started = time.monotonic()
    out = review_fn(review_input, llm, config, **extra)
    _elapsed = time.monotonic() - _started
    if usage_path:
        try:
            _write_usage(
                usage_report(out, llm, config, seconds=_elapsed,
                             review_input=review_input,
                             # THE SAME VALUE THE FINDER WAS GIVEN, read off `extra`
                             # rather than off `lang`: `extra` is what was actually
                             # sent, so the record cannot claim a language the call
                             # did not carry. `reader_language_of` already normalised
                             # it there, and asking it twice is the duplication that
                             # rule exists to stop.
                             lang=extra.get("lang")),
                usage_path,
            )
        except OSError as exc:
            # Same rule as the manifest above: the review is finished and PAID FOR, and
            # a cost report is an opt-in side file. An unwritable path must not throw
            # away findings the operator already bought.
            print(f"diffox: could not write usage to {usage_path}: {exc}",
                  file=sys.stderr)
    if calls_path:
        try:
            # RESOLVED INSIDE THE GUARD, where `_write_calls(_usage_rows(llm), ...)` always
            # was: moving the read out in front of `try` let an `OSError` from a client's
            # ledger escape and throw the paid-for review away.
            ledger = _usage_rows(llm)
            if ledger is None:
                # NO FILE RATHER THAN AN EMPTY ONE: an empty `calls.jsonl` loads as "this
                # review made no call", while a missing one is what `_keep_calls` already
                # journals as "no call ledger". The client kept none, so nothing is claimed.
                print(f"diffox: {type(llm).__name__} keeps no per-call ledger; "
                      f"--calls {calls_path} not written", file=sys.stderr)
            else:
                _write_calls(ledger, calls_path)
        except OSError as exc:
            # The same ranking `--usage` and `--manifest` state above, and it is not
            # boilerplate: the review is finished and PAID FOR by the time this runs and
            # this is an opt-in side file. An unwritable path must not throw away
            # findings the operator already bought.
            print(f"diffox: could not write calls to {calls_path}: {exc}",
                  file=sys.stderr)
    if manifest_path:
        try:
            _write_manifest(out, manifest_path)
        except OSError as exc:
            # The review is finished and already paid for by the time this runs, and
            # the manifest is an OPT-IN side file: an unwritable path (read-only
            # mount, a parent that is a regular file, a full disk) used to propagate
            # and throw the whole review away before it reached stdout. Named on
            # stderr instead, where the delegation and dead-lens losses already go.
            #
            # OSError only. The ValueError `_write_manifest` raises for a ReviewOutput
            # with no AuditManifest is a wiring bug in review(), not the operator's
            # filesystem, and swallowing it would hide the governance stage failing.
            print(
                f"diffox: could not write manifest to {manifest_path}: {exc}",
                file=sys.stderr,
            )
    if collect_output is not None:
        # An out-parameter, for the reason the docstring gives: the
        # returned dict IS the Martian contract and must not widen. `--format` needs
        # the ReviewOutput itself, because rdjson and SARIF carry the anchor span and
        # the severity, neither of which survives the Martian projection.
        collect_output.append(out)
    # THE SHAPE, AND NOT THE GROUPING. The contract is called in its v1 form — one comment per
    # finding — because every published number describes that output and `comment_grouping`'s default
    # is the hosted reviewer's choice, not this file's. What an arm may change here is how each
    # comment is written (`Config.description_shape`); with none set this is the v1 call exactly.
    shape = getattr(config, "description_shape", None)
    if shape and shape != "blocks":
        return review_output_to_json(out, SimpleNamespace(comment_grouping="none", description_shape=shape))
    return review_output_to_json(out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="diffox")
    sub = parser.add_subparsers(dest="command", required=True)
    # `prepare` OWNS ITS OWN PARSER, in `harness/prepare.py`. Registered here only so
    # `diffox prepare` exists as a subcommand; its arguments live next to the code
    # that reads them, which keeps `review`'s frozen contract from acquiring flags that
    # belong to a different stage.
    sub.add_parser("prepare", add_help=False,
                   help=("Emit review's input JSON from a local git checkout. "
                         "Pipe it: diffox prepare | diffox review --format rdjson"))
    # Same arrangement as `prepare`: its parser is `touch_main`'s own and `main` routes it
    # before this one is built; registered so `diffox --help` lists it.
    sub.add_parser("touch", add_help=False,
                   help=("Write which files outside the pull request call the code it changes. "
                         "Reads the prepared payload on stdin; needs no key."))
    review_cmd = sub.add_parser("review", help="Review a PR from Martian JSON")
    review_cmd.add_argument(
        "--dry-run", action="store_true",
        help=("Say what the look would be sent and stop: its instructions, its task text "
              "and which changed files it is shown, built as the review builds them. No "
              "model call, no API key, nothing written."),
    )
    review_cmd.add_argument(
        "path",
        nargs="?",
        default=None,
        help="JSON file path; reads stdin when omitted",
    )
    review_cmd.add_argument(
        "--manifest",
        dest="manifest_path",
        default=None,
        metavar="PATH",
        help=(
            "Also write the governance audit manifest (models, input hashes, "
            "per-finding corridor trace, provenance, content hash) as JSON to PATH. "
            "Opt-in; stdout stays the plain Martian contract."
        ),
    )
    review_cmd.add_argument(
        "--usage",
        dest="usage_path",
        default=None,
        metavar="PATH",
        help=(
            "Also write what the run cost and how much of the diff it saw as JSON to "
            "PATH: dollars, per-stage calls and thinking tokens, wall seconds, the lens "
            "funnel, and which changed files got no context. Separate from --manifest "
            "because cost varies between runs and the manifest must not."
        ),
    )
    review_cmd.add_argument(
        "--capture",
        dest="capture_path",
        default=None,
        metavar="PATH",
        help=(
            "Also append this run's findings and corridor traces as JSONL to PATH, "
            "each row carrying the cross-run `finding_fingerprint`. Opt-in; stdout "
            "stays the chosen dialect. This is the join key an outcome — was the "
            "finding fixed, dismissed, or wrong — is later attached to."
        ),
    )
    review_cmd.add_argument(
        "--calls",
        dest="calls_path",
        default=None,
        metavar="PATH",
        help=(
            "Also write one JSONL row per LLM ATTEMPT to PATH — retried and failed "
            "attempts included, each with its stage, provider, outcome, reason, "
            "seconds, backoff and cost. --usage carries only the totals, where a retry "
            "and a successful call are the same number; this is what a retry count can "
            "be computed from at all."
        ),
    )
    # NO `--board` SINCE 2026-11-24. The benchmark board's comment was deleted on 2026-11-23, and the flag stayed accepted
    # and unread for one release, because the worker of every release before that one passed `--board PATH` on every review
    # and a deploy installs the wheel before it restarts the workers: a worker draining its review in between starts THIS
    # engine with ITS command, and a flag refused here would end that review with argparse's exit 2 and no comment. The
    # worker of `v0.148`, the release live when the flag went, passes none.
    review_cmd.add_argument(
        "--lang",
        dest="lang",
        default=None,
        metavar="CODE",
        help=(
            "Also write each finding's claim, failure scenario and fix in this language "
            "(an ISO code: tr, de, fr, es, it), in the finder call that was already "
            "being paid for. The ENGLISH fields are unchanged and are what every "
            "verification stage reads, so nothing about the review's ranking, its "
            "verdicts or its scores moves; only three extra fields per finding are "
            "added, for a reader. OMITTING IT IS NOT THE SAME AS SWITCHING IT OFF: "
            "with no flag the language is read from the environment, which is how "
            "the hosted worker passes it. To send exactly what shipped before this "
            "flag existed, pass 'en' — or leave that variable unset."
        ),
    )
    review_cmd.add_argument(
        "--format",
        dest="output_format",
        default="martian",
        choices=sorted(FORMATS),
        help=(
            "stdout dialect. 'martian' (default) is the frozen benchmark contract and "
            "the shape every published number describes. 'rdjson'/'rdjsonl' feed "
            "reviewdog, which posts inline comments to GitHub, GitLab, Bitbucket and "
            "Gerrit; 'sarif' feeds GitHub code scanning and most security dashboards."
        ),
    )
    review_cmd.add_argument(
        "--fail-level",
        dest="fail_level",
        default="none",
        choices=("none", "info", "warning", "error"),
        help=(
            "exit 3 when a published finding reaches this level (critical/high map to "
            "error, medium to warning, low to info). Default 'none' never gates — a "
            "reviewer that blocks a merge by surprise gets removed from the pipeline "
            "rather than obeyed."
        ),
    )
    # THE MODEL, ON THE COMMAND LINE. Until this existed `main` built a bare
    # `Config()` and there was no way to review with anything but the shipped
    # default — so the only entry point the product actually ships could not be
    # pointed at the cheap model the research runs on, and every comparison between
    # "what we measured" and "what the CLI does" had to go through `parallel_eval`.
    #
    # FLAGS RATHER THAN ENVIRONMENT VARIABLES, and that is this repo's own lesson
    # rather than a style preference: `openrouter.py` records that
    # `PROOFREAD_PROVIDER` "is not a configuration — it is a number that happened to
    # be true while someone was watching". A flag is in the shell history, in the CI
    # job, and in the operator's own scrollback.
    #
    # The record stays honest without further work: `--manifest` writes the three
    # ids under `models`, and `review_id_for` hashes them, so two runs that differ
    # only in the model get different review ids rather than colliding.
    #
    # It also removed a foot-gun of its day: `Config.finder_model` defaulted to a gateway
    # model, so a bare `diffox review` spent on OpenRouter, and an operator whose budget
    # lived with a different vendor had to edit `config.py` to avoid it.
    review_cmd.add_argument(
        "--arm", default=None, metavar="NAME",
        help=(
            "run a named arm: " + ", ".join(sorted(ARMS)) + ". Each is a small set of "
            "settings that were measured together; with no arm and none of the flags "
            "below, a review runs " + DEFAULT_ARM + ". Refused beside the individual "
            "model flags it sets. The hosted service passes one through DIFFOX_ARM, "
            "which this flag overrides."
        ),
    )
    for flag, field in (("--finder-model", "finder_model"),
                        ("--mechanical-model", "mechanical_model"),
                        ("--verify-model", "verify_model")):
        review_cmd.add_argument(
            flag, dest=field, default=None, metavar="MODEL",
            help=(
                f"override Config.{field} for this run. Vendor is taken from the id "
                "prefix, exactly as the router does it: 'gemini-*' -> Google, "
                "'claude-*' -> Anthropic, anything with a '/' -> OpenRouter. NOT a "
                "measured configuration unless it matches an arm you have scored — "
                "the published numbers describe the defaults."
            ),
        )
    review_cmd.add_argument(
        "--router-cost-tier",
        dest="router_cost_tier",
        default=None,
        choices=("low", "medium", "high", "xhigh", "max"),
        help=(
            "cost band for OpenRouter's Auto Router slugs, REQUIRED whenever a stage "
            "names openrouter/auto or openrouter/auto-beta and refused otherwise. The "
            "slug is a router, not a model: the band decides which model answers, and "
            "one probe prompt landed on three models across four bands at a 17x price "
            "spread. NOT a measured configuration — the router was rejected as a "
            "candidate (3.4x the shipped cost AND 6x the clock on a paired run) and no "
            "score in this repository describes it."
        ),
    )
    review_cmd.add_argument(
        "--agent-command",
        dest="agent_command",
        default=None,
        metavar="CMD",
        help=(
            "delegate every completion to an installed coding agent instead of an "
            "API key (e.g. 'claude -p'). The agent reads one JSON request on stdin "
            "and writes the answer on stdout; its own authentication and model "
            "config apply, so the spend moves to that account. NOT a measured "
            "configuration: no score in this repository describes it."
        ),
    )
    return parser


def _arm_from_env() -> Optional[str]:
    """`DIFFOX_ARM` as `--arm`'s default, read across accepted spellings.

    THE HOSTED SERVICE'S CHANNEL, `--lang`'s shape: the review subprocess builds `Config()` from
    defaults, so a seat the service chose and did not export does not exist for it. Blank is
    absent. AN UNKNOWN NAME IS REFUSED BY NAME rather than read as no arm: a review that ran on
    the defaults while its caller asked for Sonnet is the absorbed error `CLAUDE.md` names. A
    deleted arm's name is an unknown name (the lens arms went on 2026-11-24).
    """
    from diffox import naming  # noqa: PLC0415

    for spelling in naming.spellings("ARM"):
        got = (os.environ.get(spelling) or "").strip()
        if not got:
            continue
        if got not in ARMS:
            raise SystemExit(f"{spelling}={got!r} is not an arm; it is one of "
                             f"{', '.join(sorted(ARMS))}")
        return got
    return None


def config_for(args):
    """The `diffox.config.Config` this invocation runs with — flags, arm, environment.

    UNANNOTATED ON PURPOSE. `Config` is imported inside the body, like everything else
    this module reaches for, so that a missing gateway client cannot make the CLI
    unimportable; a quoted return annotation would name a symbol the module scope does
    not have and the lint gate reads that as undefined.

    A FUNCTION AND NOT A BLOCK IN `main`, for the reason
    `parallel_eval._refuse_inapplicable_policy` gives about its own extraction: the
    refusals below are the right place to RUN a guard and a place no test could
    reach without running a review. `CLAUDE.md`: a test must be mutation-verified,
    and a guard nothing can call cannot be mutated.
    """
    from dataclasses import replace
    from diffox.config import Config

    # `dataclasses.replace`, not attribute assignment, so an unknown field name here
    # raises at construction instead of quietly adding an attribute nothing reads —
    # the shape of a flag that is accepted, ignored, and then recorded as the
    # configuration that ran (`parallel_eval` refuses model overrides on the wrong
    # stack for exactly this reason).
    overrides = {
        field: value
        for field, value in (
            ("finder_model", args.finder_model),
            ("mechanical_model", args.mechanical_model),
            ("verify_model", args.verify_model),
            ("router_cost_tier", args.router_cost_tier),
        )
        if value
    }
    # NO PUBLISHING FLOOR AND NO SENSITIVITY, from a flag or the environment: both were the lens engine's publish rule,
    # and the look publishes what it wrote. Their flags were deleted on 2026-11-24, and a `DIFFOX_PUBLISH_FLOOR` or
    # `DIFFOX_SENSITIVITY` left in a shell is read by nothing, as `DIFFOX_JUDGMENT_MODEL` has been since its seat went.

    # `--arm` IS A NAME FOR A SET OF SEATS, and it is refused beside the seats it names: a
    # half-applied arm is a HYBRID, a configuration no number in this repository describes,
    # recorded as the one that ran.
    #
    # 🔴 IT REPLACES A SENTENCE PEOPLE HAD TO REMEMBER. Running the shipped policy on
    # another model was `--finder-model X --mechanical-model X --verify-model X`, three
    # flags that have to agree, and the eval harness's `--shipped` branch silently
    # DROPPED a dozen others while stamping the configuration it dropped them from. A
    # name is what makes an arm diffable and re-runnable.
    #
    # THE FLAG FIRST AND THE ENVIRONMENT BEHIND IT, `--lang`'s shape: the service sets
    # `DIFFOX_ARM`, the flag is for an operator running this by hand.
    flagged = getattr(args, "arm", None)
    # A FLAG THAT WAS GIVEN IS NEVER READ AS ONE THAT WAS NOT. `--arm ""` is most often
    # `--arm "$ARM"` with the variable unset, and falling through to the environment or the
    # defaults would run an arm nobody named on the line.
    if flagged is not None and not flagged.strip():
        raise SystemExit(f"--arm {flagged!r} names no arm; it is one of {', '.join(sorted(ARMS))}")
    # NOTHING NAMED IS THE LIVE ENGINE (`arms.DEFAULT`): what a stranger runs from the README is what the box serves.
    # (`--arm shipped` asked for `Config()` by name until the lens arms were deleted on 2026-11-24.)
    #
    # A MODEL FLAG OR AN AGENT COMMAND CONFIGURES THE SAME ENGINE. Until 2026-11-24 an invocation that named its own
    # models, the router's band or an agent command ran `Config()` untouched — the lens engine — rather than the default
    # arm; since `Config()` became the look that day, both answers are one engine, and the default arm sets nothing a
    # flag could clash with. A finder the look cannot read with, or an agent command, which runs no tool loop, is refused
    # by the look before any call (`look.pipeline.refuse_unrunnable`).
    arm = flagged if flagged is not None else (_arm_from_env() or DEFAULT_ARM)
    if arm:
        # NAMED BY WHERE IT CAME FROM: told that `--arm` clashes, an operator who never typed
        # it goes looking for a flag that is not on the line.
        from diffox import naming  # noqa: PLC0415

        said = f"--arm {arm}" if flagged else f"{naming.name('ARM')}={arm}"
        clash = sorted(f for f in ARMS.get(arm, {}) if f in overrides)
        if clash:
            raise SystemExit(
                f"{said} sets {', '.join(sorted(ARMS[arm]))}; "
                f"{', '.join('--' + f.replace('_', '-') for f in clash)} would make it a "
                f"hybrid. Drop one or the other."
            )
        try:
            overrides.update(ARMS[arm])
        except KeyError:
            raise SystemExit(
                f"--arm {arm!r} is not an arm; it is one of {', '.join(sorted(ARMS))}"
            ) from None
        # AN ARM THAT SETS A FIELD `Config` DOES NOT HAVE IS REFUSED BY NAME, by the rule `arms.apply_arm` applies,
        # and not by the bare `TypeError` `replace` raises below — a traceback. An arm that still names one of the lens
        # engine's settings, which left `Config` on 2026-11-25 (step 6b-5), is refused here.
        try:
            apply_arm(Config(), arm)
        except UnknownArm as exc:
            raise SystemExit(f"{said}: {exc.args[0]}") from None

    return replace(Config(), **overrides) if overrides else Config()


#: Seconds past its budget at which `diffox touch` is killed by its own alarm. The budget
#: bounds the walk; the grace is for the index, which has no clock, and for the write.
_TOUCH_GRACE_S = 5

#: The address space `diffox touch` leaves itself: 2 GiB. The caps in `context/touch.py`
#: bound what the index is handed (16 MB of text), so a child that reaches this is one a
#: repository has found a way to inflate, and it should fail rather than take the memory of
#: the worker beside it.
_TOUCH_MEMORY_BYTES = 2 * 1024 ** 3


def _touch_budget(given: Optional[str], default: float) -> float:
    """A positive, finite number of seconds, else `default`.

    NOT AN ARGPARSE ERROR. A budget the command cannot read would otherwise exit 2 and the
    service would treat a missing picture as a failed stage; the picture is the one part of
    a review that is allowed not to exist, so a bad figure costs the default and nothing else.
    """
    try:
        seconds = float(given)
    except (TypeError, ValueError):
        return default
    return seconds if 0 < seconds < float("inf") else default


def _touch_error(error: str) -> dict:
    """The picture's shape with nothing in it and the reason it is empty.

    `error` is a CLASS NAME and never a message: the payload on stdin is a customer's code,
    and an exception message about it can quote a line of it. The key is also what separates
    "nothing is called from outside" from "the stage did not get to look": a clean picture
    has none, and an empty one with a reason is not a clean picture. `asked` and `unread`
    are the picture's own two lists (`context.touch.edges`), empty because nothing was
    either.

    `more` IS `None`, AND WAS `0`. It counts the callers that were found and not drawn, and
    here nobody looked for any: a zero would be a measurement nobody made (`CLAUDE.md`), and
    it is what `context.touch._not_whole` writes for the same reason. `indexed` stays 0
    because that is how many files were indexed. `reached` — the changed files a caller was
    found for — is `None` for `more`'s reason. `seconds` IS `None` TOO, AND WAS `0.0`: no
    walk was timed, and a zero in the column a slow checkout is read from says one took no
    time at all.
    """
    return {"changed": [], "asked": [], "unread": [], "callers": {}, "indexed": 0, "reached": None,
            "more": None, "truncated": False, "seconds": None, "error": error}


@contextlib.contextmanager
def _touch_bounds(seconds: float):
    """Bound the process for as long as the picture is being drawn: an alarm `seconds` from
    now, and 2 GiB of address space.

    WHY THE COMMAND BOUNDS ITSELF. `--budget` is consulted by the walk, entry by entry, and
    by nothing after it: the index (`graph.build_graph`) cannot be interrupted from inside,
    and one bare run under a 20-second budget was recorded at 35. The service runs this
    command under a timeout of its own, but a command whose own flag does not bound it is
    wrong when it is run by hand too. So: `ITIMER_REAL`, with the signal's DEFAULT ACTION
    left in place. When it fires the process is killed — exit by signal, nothing written —
    which is the one way out of this command that is not exit 0 or the usage error, and is
    meant to be: a result written by a process that overran its bound would be a result
    nobody is waiting for any more.

    THE MEMORY LIMIT IS THE SOFT ONE, lowered and never raised, and a platform that refuses
    it is left as it was (macOS often refuses `RLIMIT_AS`; one with no `resource` module
    has no limit to set). It is a second belt, not the job.

    BOTH ARE TAKEN BACK ON THE WAY OUT. In the real command that is the instruction before
    the process ends. It matters to a caller in the same process — the tests of this
    command are one — which would otherwise be killed by an alarm it never set, some
    seconds after a call that returned normally.
    """
    undo: list = []
    if hasattr(signal, "setitimer"):
        try:
            delay, interval = signal.setitimer(signal.ITIMER_REAL, seconds)
            undo.append(lambda: signal.setitimer(signal.ITIMER_REAL, delay, interval))
        except (OSError, ValueError, OverflowError):    # a figure the timer cannot hold
            pass
    try:
        import resource  # noqa: PLC0415 - absent on the platforms with no limits to set

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > _TOUCH_MEMORY_BYTES:
            resource.setrlimit(resource.RLIMIT_AS, (_TOUCH_MEMORY_BYTES, hard))
            undo.append(lambda: resource.setrlimit(resource.RLIMIT_AS, (soft, hard)))
    except (ImportError, OSError, ValueError):
        pass
    try:
        yield
    finally:
        for step in reversed(undo):
            try:
                step()
            except (OSError, ValueError):
                pass


def _changed_from(path: str) -> "tuple[list[str], list[str]] | None":
    """`(changed, gone)` from the file `--changed` names, or `None` when it does not hold them.

    `{"changed": [...], "gone": [...]}`, both lists of strings and both there: the hosted service writes
    exactly that (from git's own list of what the pull request changes). Held like every other input of this
    command — it is a file in a workspace, and anything else in it is a payload that cannot say what changed.
    A file larger than memory or nested past the decoder's depth is the same answer.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            given = json.load(handle)
    except (OSError, ValueError, RecursionError, MemoryError):
        return None
    if not isinstance(given, dict) or set(given) != {"changed", "gone"}:
        return None
    lists = (given["changed"], given["gone"])
    if not all(isinstance(names, list) and all(isinstance(name, str) and name for name in names)
               for names in lists):
        return None
    return sorted(set(lists[0])), sorted(set(lists[1]) - set(lists[0]))


def _touch_result(stdin: "str | None", root: str, budget: float, touch,
                  changed_file: "str | None" = None) -> dict:
    """The picture for the prepared payload `stdin` holds, or the reason there is none.

    `changed_file` (`--changed`) REPLACES THE SET THE PAYLOAD'S DIFF NAMES, and then the payload is not read
    for the picture at all: the hosted service passes it on every round, because a later round's payload is the
    last push and the picture is the pull request's. Without it — a run by hand — the payload's diff is asked,
    as below. A file that does not hold the two lists is `UnreadablePayload`, and both lists empty is
    `NoChangedFiles`, the same two answers.

    🔴 THE CHANGED FILES ARE THE ONES THE DIFF NAMES (`context.diff.changed_and_gone`), AND THEY WERE THE KEYS
    OF `file_context`. `prepare` puts a file there only when it ADMITTED its body — not past `--max-files`, not
    over the size gate — so a changed file that was not admitted was, to this command, a file outside the pull
    request, and was drawn as an outside caller of the files changed beside it. Measured on this repository's
    own pull request, with these two commands and nothing else: a file of the hosted service, changed by 386
    lines and too large to admit, drawn as the caller of three changed files under "from 5 files outside this
    pull request". The diff names every changed file whatever was admitted: `prepare` elides payloads INSIDE a
    section and never removes one (read on a real payload, 2026-10-13).

    THREE ANSWERS THAT ARE NOT A PICTURE. `UnreadablePayload`: no JSON object, or one whose `diff` is not a
    string — a payload that cannot say what changed. `NoChangedFiles`: the diff names no file at all. And a
    diff that names only files that are gone (a pull request that deletes) is neither: `touch` is asked about
    no file, and answers with a whole picture of nothing — nothing was asked, which is not a failure.
    """
    import pathlib  # noqa: PLC0415

    from diffox.context.diff import changed_and_gone  # noqa: PLC0415

    if changed_file is not None:
        given = _changed_from(changed_file)
        if given is None:
            return _touch_error("UnreadablePayload")
        changed, gone = given
        if not changed and not gone:
            return _touch_error("NoChangedFiles")
        return touch(pathlib.Path(root), changed, budget_s=budget, gone=gone)
    try:
        payload = json.loads(stdin) if stdin is not None else None
    # `UnicodeDecodeError` and `JSONDecodeError` are both `ValueError`s. THE OTHER TWO ARE
    # NOT, and each was a traceback and exit 1: 200,000 opening brackets raise
    # `RecursionError` in the decoder, and a payload larger than memory raises `MemoryError`.
    except (ValueError, RecursionError, MemoryError):
        payload = None
    if not isinstance(payload, dict) or "diff" not in payload or not isinstance(payload["diff"], str):
        return _touch_error("UnreadablePayload")
    changed, gone = changed_and_gone(payload["diff"])
    if not changed and not gone:
        return _touch_error("NoChangedFiles")
    return touch(pathlib.Path(root), changed, budget_s=budget, gone=gone)


def _touch_picture(root: str, budget: float, touch, changed_file: "str | None" = None) -> dict:
    """`_touch_result` for the payload on stdin. Never raises for a payload or a tree: what it does not
    foresee, its caller records by class name. A stdin that cannot be READ — gone, undecodable, larger than
    memory — is a payload that cannot be read; one that is not there at all (`None`) is nobody's foresight and
    is recorded under its own class."""
    try:
        stdin = sys.stdin.read()
    except (OSError, ValueError, RecursionError, MemoryError):
        stdin = None
    return _touch_result(stdin, root, budget, touch, changed_file)


def _write_whole(out: str, result: dict) -> None:
    """Write `result` to `out` as JSON — all of it, or none of it. Never raises.

    BESIDE `out`, THEN MOVED ONTO IT. Written in place, a write that stops halfway (a full
    disk, the alarm, the service's kill) leaves the first half of a JSON document where the
    service is about to parse one, and a truncated document is a different failure from a
    missing one only to someone reading the traceback. `os.replace` within one directory is
    one step: `out` holds the whole new result or whatever it held before. The scratch file
    is removed when the write fails; a process KILLED mid-write cannot remove it, and what
    it leaves is a name ending `.tmp` in a workspace the service deletes.

    A result that could not be written is one line on stderr — the path and the exception's
    class, never its message — and exit 0 all the same: nothing reads a result that is not
    there, and the review must not fail for it.

    THAT LINE IS WRITTEN FROM INSIDE THE HANDLER, so it has a guard of its own. It was a bare
    `print(..., file=sys.stderr)`: a closed stderr (`ValueError`) or a reader that had gone
    away (`OSError`) raised out of the handler and the command exited 1 on the one path
    that had just promised not to. And `sys.stderr.write`, not `print`: with no stderr at
    all `print(file=None)` writes to STDOUT, which this command never uses, where `.write`
    on `None` is an `AttributeError` that is caught with the other two. The guard is those
    three and nothing wider, and the scratch file is removed whether or not the line got out.
    """
    import pathlib  # noqa: PLC0415

    scratch = None
    try:
        target = pathlib.Path(out)
        text = json.dumps(result, indent=1)
        handle, scratch = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(scratch, target)
    except Exception as exc:  # noqa: BLE001 - the picture is optional by contract
        try:
            sys.stderr.write(f"diffox touch: could not write {out} ({type(exc).__name__})\n")
        except (OSError, ValueError, AttributeError):
            pass
        if scratch is not None:
            try:
                os.unlink(scratch)
            except OSError:
                pass


def touch_main(argv: list[str]) -> int:
    """`diffox touch --root ABS --out PATH [--budget SECONDS] [--changed FILE]`, the prepared payload on stdin.

    WHAT IT IS NOT ALLOWED TO DO, which is why it has its own entry and is dispatched in
    `main` before `build_parser` and before `load_env()`: it reads a customer's files, so it
    must not read a `.env` that sits among them, call a provider, or look at a single
    environment variable. The service runs it with `touch_env` (the engine's `PATH` and a
    few locale keys), and this function is the half of that promise the environment cannot
    keep.

    EXIT 0 FOR EVERYTHING BUT A USAGE ERROR AND ITS OWN ALARM. A review that already ran
    does not fail because a picture of what it touches did not get drawn: an unreadable
    payload, a module that would not import and a failed walk are each recorded in the file
    as `error`, and a file that could not be written is one line on stderr, since nothing
    reads a result that is not there. A relative `--root` is the one refusal (exit 2), for
    `prepare_command`'s reason: it is resolved against whatever the working directory
    happens to be. And the command is killed by signal, writing nothing, when it runs
    `_TOUCH_GRACE_S` seconds past its budget (`_touch_bounds`).
    """
    parser = argparse.ArgumentParser(
        prog="diffox touch",
        description=("Write which files outside this pull request call or import the code it "
                     "changes, as JSON. Reads the prepared payload on stdin; needs no key."),
    )
    parser.add_argument("--root", required=True,
                        help="Absolute path of the checkout to read.")
    parser.add_argument("--out", required=True, help="Where to write the JSON.")
    parser.add_argument(
        "--budget", default=None,
        help=("Seconds the tree walk may take (a float is fine). Absent, or not a positive "
              "number, it is the picture's own default, never an error: a missing picture "
              f"never fails a review. The command is killed {_TOUCH_GRACE_S} seconds past it."),
    )
    parser.add_argument(
        "--changed", default=None,
        help=('A JSON file `{"changed": [...], "gone": [...]}` naming the files the pull request changes and '
              "the ones it removes. Given, it replaces what the payload's diff names: the hosted service "
              "passes git's own list, because a later round's payload names the last push only."),
    )
    args = parser.parse_args(argv)
    if not args.root.startswith("/"):
        print(f"diffox touch: --root must be absolute, not {args.root!r}", file=sys.stderr)
        return 2

    try:
        # INSIDE THE `try`, and it was not: a wheel missing this module, or one of the
        # modules it imports, raised here and the command exited 1 with a traceback — the
        # one failure a broken install produces, on the one path that promised exit 0.
        # Imported here at all because nothing else in this file needs the code index.
        from diffox.context.touch import DEFAULT_BUDGET_S, touch  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001 - the picture is optional by contract
        _write_whole(args.out, _touch_error(type(exc).__name__))
        return 0

    # ONE DEFAULT, the module's: the hosted service passes the same object as
    # `--budget`, so a bare run and the service's are one run.
    budget = _touch_budget(args.budget, DEFAULT_BUDGET_S)
    with _touch_bounds(budget + _TOUCH_GRACE_S):
        try:
            result = _touch_picture(args.root, budget, touch, args.changed)
        except Exception as exc:  # noqa: BLE001 - the picture is optional by contract
            result = _touch_error(type(exc).__name__)
        _write_whole(args.out, result)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    # DISPATCHED BEFORE `build_parser`, because `prepare` parses its own arguments and
    # routing them through the `review` parser would either reject them or silently
    # accept flags that stage does not honour — the "accepted, ignored, then recorded as
    # the configuration that ran" shape this repo pays for most.
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "prepare":
        from diffox.harness.prepare import main as prepare_main

        return prepare_main(raw[1:])
    # `touch` IS DISPATCHED HERE FOR A STRONGER REASON THAN `prepare`'s: it must not reach
    # `load_env()` below, because it runs inside the customer's clone with no credential.
    if raw and raw[0] == "touch":
        return touch_main(raw[1:])

    parser = build_parser()
    args = parser.parse_args(argv)
    # ROUTED EXPLICITLY, not by falling through. `build_parser` advertises `prepare`, and
    # the namespace it produces for it holds ONLY `command` — no `--finder-model`, no
    # `--format` — so everything below would raise `AttributeError` on it. The dispatch
    # above makes that unreachable TODAY, which is exactly the kind of "safe by accident"
    # this repo keeps paying for: the next subcommand added to the parser inherits
    # review's tail and fails on the first attribute it does not have.
    #
    # Reported by this reviewer against the commit that added `prepare`: "direct
    # attribute access `args.finder_model` raises AttributeError for any subcommand other
    # than review".
    if args.command != "review":
        print(f"diffox: {args.command!r} is not dispatched — see main()'s router",
              file=sys.stderr)
        return 1

    if args.path is None:
        raw = sys.stdin.read()
    else:
        with open(args.path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    obj = json.loads(raw)

    # review() is authored in Task 18 and rewritten in Task 30 (diffox.review);
    # imported lazily so this module is importable and unit-testable (via
    # run_review) without the full engine.
    from diffox.review import review
    # Lazily, like `build_client`'s own import of this module: a table of two vendor
    # strings must not make the CLI unimportable when the gateway client is not
    # installable. It is imported rather than restated because a second copy of a
    # vendor mapping can disagree with the shipped one and both spellings return 200.
    from diffox.llm.openrouter import _ROUTER_PLUGIN

    # BEFORE any client is built. Every published measurement in this project loaded
    # its provider keys through a separate tool's import-time loader, so the CLI —
    # the only shipped entry point — had never read `.env` at all and died on a bare
    # KeyError from the Gemini constructor that `Config.mechanical_model` requires.
    load_env()

    config = config_for(args)

    # THE BAND AND THE MODELS MUST NAME THE SAME RUN, REFUSED BEFORE THE FIRST CALL.
    #
    # `openrouter/` is a registered gateway prefix here, so `--finder-model
    # openrouter/auto-beta` builds a client and then dies inside
    # `OpenRouterClient._body` — at the first LENS call, after the diff has been read
    # and the context packed. An evaluation tool grew this pre-flight for exactly
    # that reason and the shipped entry point had none, which is the same "the eval tool
    # is ahead of the CLI on routing" asymmetry `build_client` above is annotated with,
    # one layer up: the prefix was made routable and the setting it requires was not
    # made expressible.
    #
    # BOTH DIRECTIONS, because the reverse is the worse one. A band accepted with no
    # router to apply it to is stamped by `--manifest` and hashed into the review id as
    # the configuration that ran, having changed no call — the self-confirming record
    # this repository names as its most expensive defect class.
    #
    # Searched over the same fields `build_client` routes on, since a gate and the value
    # it selects must search the same set.
    _named = [m for m in (config.finder_model, config.mechanical_model, config.verify_model) if m]
    _routers = sorted({m for m in _named if m in _ROUTER_PLUGIN})
    if _routers and config.router_cost_tier is None:
        print(
            f"diffox: {', '.join(_routers)} is a router, not a model: it picks a "
            "model per request from a cost band, and an unset band routes as 'roughly "
            "low' plus whatever your OpenRouter workspace has saved. Pass "
            "--router-cost-tier (low|medium|high|xhigh|max).",
            file=sys.stderr,
        )
        return 2
    if config.router_cost_tier is not None and not _routers:
        print(
            "diffox: --router-cost-tier only applies to a router slug "
            f"({', '.join(sorted(_ROUTER_PLUGIN))}), and no stage names one: "
            f"{', '.join(sorted(set(_named)))}. It would be recorded in the manifest "
            "and hashed into the review id without having changed a single call.",
            file=sys.stderr,
        )
        return 2
    # shlex, not str.split: an agent invocation carries quoted arguments
    # ("--system-prompt 'you are a reviewer'") and splitting on spaces would hand
    # the quotes to the binary as literal characters.
    agent_command = shlex.split(args.agent_command) if args.agent_command else None
    # The no-delegation call form is left EXACTLY as it was. Several tests replace
    # `build_client` with a one-argument stub to pin defects this entry point really
    # had (the Gemini-model/Anthropic-client mismatch, the dead-lens exit code), and
    # widening the call unconditionally would break those pins for a branch they are
    # not about.
    if getattr(args, "dry_run", False):
        # BEFORE `build_client`, deliberately: a question about what the prompt will
        # carry must not require the key that pays for sending it. THE LOOK ANSWERS WITH
        # ITS OWN TEXT, and it is the one engine since 2026-11-24, so every dry run is the
        # look's, and what the review refuses is refused here by the same function the
        # review asks first (`refuse_before_any_call`).
        from diffox.look.pipeline import dry_run_text  # noqa: PLC0415 - lazy, like build_client's
        from diffox.review import refuse_before_any_call  # noqa: PLC0415

        # WHAT THE REVIEW WOULD REFUSE, REFUSED HERE TOO: the same function `review()` asks first, with no client
        # (a dry run builds none, so no seat is asked), and the seat's answer asked of what `build_client` would
        # build (`_dry_run_refusal`). NARROW, as the review's own branch below: only `Refused`.
        unrunnable = _dry_run_refusal(config, agent_command)
        if unrunnable is not None:
            print(f"diffox: {unrunnable}", file=sys.stderr)
            return 2
        try:
            refuse_before_any_call(config, None)
            text = dry_run_text(review_input_from_json(obj))
        except Refused as exc:
            print(f"diffox: {exc}", file=sys.stderr)
            return 2
        print(text, end="")
        return 0
    outputs: list[ReviewOutput] = []
    try:
        # INSIDE the try. The missing-key failure happens here, in a constructor, not
        # during the review — building the client outside left the one error an
        # operator is most likely to hit as the only one that still printed a
        # traceback.
        llm = (
            build_client(config, agent_command=agent_command)
            if agent_command else build_client(config)
        )
        result = run_review(
            obj,
            review_fn=review,
            llm=llm,
            config=config,
            manifest_path=args.manifest_path,
            capture_path=args.capture_path,
            usage_path=args.usage_path,
            calls_path=args.calls_path,
            # THE FLAG FALLS BACK TO THE ENVIRONMENT, so there is ONE channel for the
            # reader's language and not two. The hosted worker already exports
            # `<PREFIX>_LANG` into this subprocess, and `comment/i18n.speaking` reads
            # the same variable for the headings — so a second way to tell the engine
            # the same fact is the duplication CLAUDE.md names, and the two channels
            # would disagree the first time one was edited. The flag is for an operator
            # running this by hand.
            lang=args.lang or naming.usable("LANG"),
            collect_output=outputs,
        )
    except DelegationError as exc:
        # An unauthenticated or missing agent is the most likely first experience of
        # `--agent-command`, and a traceback buries the one line that explains it.
        # Exit 1: the review did not happen, which is what 1 already means here.
        print(f"diffox: delegation failed: {exc}", file=sys.stderr)
        return 1
    except MissingKeyError as exc:
        # Narrow on purpose. Catching RuntimeError here would relabel every genuine
        # bug in the engine as a configuration problem, which is worse than a
        # traceback because it sends the reader to the wrong file.
        print(f"diffox: {exc}", file=sys.stderr)
        return 1
    except Refused as exc:
        # The engine refused the review by name before any model call (`config.Refused`): a tier with nothing to act
        # on, a look with no checkout. The sentence and exit 2, as argparse and a dry run answer. NARROW FOR THE REASON
        # ABOVE: a bare `ValueError` raised during the review is a bug and keeps its traceback.
        print(f"diffox: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # THE VENDOR REFUSED THE KEY ITSELF (2026-11-25): a code of its own for each way (`KEY_REFUSAL_EXITS`), because the
        # worker tells an account whose own key this was what to do about it. Everything else is re-raised untouched and
        # keeps its traceback, for the reason the narrow catches above give. The line names the class and the status, never
        # the vendor's message, which is unvetted.
        refusal = key_refusal(exc)
        if refusal is None:
            raise
        print(f"diffox: the model's vendor refused the key ({refusal}: {type(exc).__name__}, status "
              f"{getattr(exc, 'status_code', None)}); no review was made", file=sys.stderr)
        return KEY_REFUSAL_EXITS[refusal]
    if args.output_format == "martian":
        # Byte-identical to what this line printed before `--format` existed: the
        # published numbers describe this stream, and re-rendering it through the
        # format table would put a second code path under the frozen contract.
        print(json.dumps(result, ensure_ascii=False))
    else:
        rendered = render(outputs[0], args.output_format)
        # NOT `print(render(...))`. `to_rdjsonl` returns "" for a clean PR on purpose —
        # its docstring: an empty string is a valid empty stream, "whereas a lone \n is
        # a blank record" — and print() put the newline straight back, so every
        # zero-finding review handed reviewdog the one byte the format cannot parse.
        # rdjsonl is the only format that can render empty; the others always carry an
        # envelope.
        if rendered:
            print(rendered)
    # NO "INCOMPLETE" LINE AND NO EXIT 2 FOR A REVIEW THAT RAN SINCE 2026-11-25. A review that lost a lens or a verification
    # stage printed `diffox: N lens(es) did not run` (or `N verify stage(s) did not finish`) here and exited 2, and the
    # hosted worker read the line to tell a published lower bound from a run that published nothing. Only the lens engine
    # could lose either; the look runs one pass and raises when it answers nothing, so a review it returns is whole, and
    # its record still says so (`lens_failures: []`, `corridor_failures: null`, `usage_report`).
    return gate_exit_code(outputs[0], fail_level=args.fail_level)


if __name__ == "__main__":
    raise SystemExit(main())
