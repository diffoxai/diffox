"""Turning a finding into the lines that would replace it.

TWO HALVES, AND ONLY THE SECOND ONE COSTS MONEY. `eligible` is deterministic and runs
first; `patches_for` calls a model only for what survived it. That order is the whole
design: 11.2% of anchored findings can be refused for free, and a free refusal is the
cheapest correct answer this stage has.

🔴 WHAT A SUGGESTION REPLACES IS NOT WHAT WE READ. `anchor.existing_code` is the slice
the FINDER re-emitted; a ```suggestion``` block replaces the READER'S lines
`start_line..end_line`. Those are two different objects that are usually the same text.
Measured over 25,369 stored anchored findings they agree on line count 99.94% of the time
— 14 disagreements, every one of them off by a single line — and 9.6% were anchored
`fuzzy`, where the file is matched with case or whitespace tolerance and so may not say
what we read at all. Both are refused here, before a call is made, because a patch built
on a slice we never saw deletes lines nobody was shown.

LIKE `translate/fields`, THIS MAY NOT RAISE, and for the same priced reason: it runs
between a review finishing and its comment being posted, where an exception costs a
second paid review and publishes nothing. Every failure is an envelope.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field as _field, replace as _replace

from diffox import fanout
from diffox.context.elide import carries_marker
from diffox.fix import gate


@dataclass(frozen=True)
class Patch:
    """What came back for ONE finding. Never an exception.

    `attempted` is False when the free half refused before anybody was charged, and True
    for everything that reached a client — including the deadline's skips, which the
    record has to be able to tell apart from a finding nobody tried.
    """

    attempted: bool
    replacement: "str | None" = None
    refused: tuple = ()
    #: WHAT THE MODEL SAID, before the gate judged it. Kept even when refused: CLAUDE.md
    #: settles a gate change by replaying stored answers at $0, and the first paid
    #: translate probe stored reasons without the text and could not be replayed.
    raw: "str | None" = None
    error: "str | None" = None
    #: The exception's CLASS, kept apart from the message so a funnel can count causes
    #: without republishing text nobody vetted — `worker._describe`'s rule, which allows a
    #: class name and refuses the message for the same reason.
    error_type: "str | None" = None
    #: Whether this refusal is the MODEL'S, taken through the channel `_SYSTEM` reserves
    #: for it, rather than a judgement `gate.check` passed on the text it answered with.
    #:
    #: A FLAG AND NOT A STRING MATCH. `publish` could read `_DECLINED` back out of
    #: `refused`, and then a reworded sentence would silently move a whole bucket of the
    #: funnel into the wrong column — the derivation written twice, which CLAUDE.md calls
    #: the defect rather than the duplication. One value, set where the ending is decided.
    declined: bool = False
    seconds: "float | None" = None
    fields: dict = _field(default_factory=dict)


def anchored_slice(row: dict) -> "tuple[str, int, int]":
    """`(existing_code, start_line, end_line)` for a row, with no opinion about it."""
    anchor = row.get("anchor") or {}
    return (anchor.get("existing_code") or "",
            anchor.get("start_line") or 0, anchor.get("end_line") or 0)


def eligible(row: dict) -> list[str]:
    """Why this finding may not be offered a patch. Empty means it may.

    Free, deterministic, and run BEFORE the client. See the module docstring for the
    measurement behind the two anchor rules.

    🔴 TOTAL, BECAUSE A MALFORMED ANCHOR IS A REFUSAL AND NOT A CRASH. Every field read
    below comes from a model's structured output by way of the capture file, and
    `anchored_slice` is defensive about ABSENCE but nothing was defensive about TYPE: an
    `anchor` that is a string answers `.get` with `AttributeError`, a `start_line` that
    is `"10"` makes `end - start` a `TypeError`, an `existing_code` that is a list has no
    `.splitlines`. Each of those escaped `patches_for` — whose docstring says it raises
    nothing — then `suggestions_for`, then `_suggest`, whose own docstring says it must
    raise nothing "because it sits in front of the post, where an exception returns the
    delivery to `pending` and buys the review twice". So one badly typed field failed a
    review the model had already been paid for, and did it AFTER the money was spent.

    A REASON AND NOT AN ERROR, deliberately: nothing was spent finding this out, so the
    funnel must count it under `refused` beside the other anchor rules rather than
    inflating the error taxonomy with a judgement.
    """
    try:
        return _reasons(row)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        return [f"the anchor could not be read ({type(exc).__name__}: {exc}): a "
                f"suggestion needs lines it can trust"]


def _reasons(row: dict) -> list[str]:
    reasons: list[str] = []
    anchor = row.get("anchor") or {}
    code, start, end = anchored_slice(row)
    if start <= 0 or end <= 0 or not code.strip():
        reasons.append("the finding is unanchored: there are no lines to attach a "
                       "suggestion to")
        return reasons
    method = anchor.get("method") or "unanchored"
    if method != "exact":
        reasons.append(f"the anchor is {method} and not exact: the file may not say "
                       f"what the finder re-emitted, and a suggestion replaces the "
                       f"FILE's lines")
    if carries_marker(code):
        reasons.append(
            "the anchored line carries an elided payload: the file's real content "
            "was never shown, and a suggestion replaces the FILE's lines"
        )
    span, lines = end - start + 1, len(code.splitlines())
    if span != lines:
        reasons.append(f"the anchor spans {span} lines and the snippet has {lines}: a "
                       f"suggestion would replace lines nobody was shown")
    if not (row.get("fix") or "").strip():
        reasons.append("the finding carries no fix to turn into code")
    return reasons


#: 🔴 "IF THE FIX CANNOT BE MADE WITHIN THESE LINES ALONE, ANSWER WITH AN EMPTY STRING"
#: WAS READ AS "DO NOT ADD LINES". Measured 2026-09-04 over 120 stored findings whose fix
#: ADDS something. Paired, row by row: 11 findings went from an empty answer to a button
#: and 2 went the other way, 15 rows disagreed in total, so a sign test on the
#: disagreements gives p ≈ 0.035. Buttons on that population: 61.7% → 69.2%.
#:
#: WHAT IT DOES NOT SAY. 22 of the 34 empty answers stayed empty when adding lines was
#: explicitly allowed — most of them are a model correctly reporting that the fix does not
#: fit — and the CORRECTNESS of the patches this recovers is unmeasured. What is measured
#: is that the gate refuses the same share of them (12 → 13 of 120), and a reader sees the
#: diff before committing it, which is the asymmetry `fix/gate` was built on.
_SYSTEM = (
    "You rewrite a short slice of source code so that a specific defect is fixed. You "
    "are given the exact lines as they appear in the file, the defect, and the fix that "
    "was recommended. Answer with a REPLACEMENT for those exact lines and nothing else: "
    "no explanation, no code fence, no ellipsis, and no line numbers. Keep the original "
    "indentation of every line — your answer replaces whole lines, so a lost indent "
    "moves the code out of its block. YOUR REPLACEMENT MAY BE LONGER THAN THE SLICE: "
    "adding lines is how an insertion is written — repeat the surrounding lines unchanged "
    "and put the new ones where they belong. Change only what the defect requires. Answer "
    "with an empty string ONLY when the fix cannot be made without touching code outside "
    "these lines.")

#: What an empty answer MEANS — the last sentence of `_SYSTEM`, read back. It is NOT
#: `gate.check`'s "the patch is empty", and the difference is a measurement rather than a
#: nicety: 23.6% of the findings this stage looked at ended that way in production on
#: 2026-09-12, second only to the 53.7% that got a button, with 61.8% of them anchored
#: to a single line. Under one sentence, a model obeying the prompt and a model producing
#: something dangerous were the same row.
#:
#: 🔴 IT MAY NEVER BEGIN "the patch is empty". `publish.suggestions_for` joins the reasons
#: and `records.record_fix_outcomes` writes the result into `findings.fix_refused`, so the
#: first words are what a `LIKE` reads — and the rows written before this split carry that
#: prefix. Sharing it would make the new record indistinguishable from the old one, which
#: is the defect this constant exists to end.
_DECLINED = ("the model declined: the prompt reserves an empty answer for a fix that "
             "cannot be made without touching code outside the anchored lines")

# Closed like the other two reader-seat schemas (`comment/titles.prompt`,
# `translate/fields._prompt`): the gateway's strict mode accepted this flat shape open,
# but the rule that `llm/schemas.open_objects` reads is one rule, and a shape that passes
# by the provider's leniency is a shape the next provider refuses.
_SCHEMA = {"type": "object", "additionalProperties": False,
           "properties": {"replacement": {"type": "string"}},
           "required": ["replacement"]}


def _user(row: dict) -> str:
    code, start, end = anchored_slice(row)
    return (f"<file>{row.get('file') or ''}</file>\n"
            f"<lines>{start}-{end}</lines>\n\n"
            f"<code>\n{code}\n</code>\n\n"
            f"<defect>\n{row.get('claim') or ''}\n</defect>\n\n"
            f"<recommended_fix>\n{row.get('fix') or ''}\n</recommended_fix>")


def patches_for(rows: list, *, client, model: "str | None" = None,
                effort: "str | None" = None, deadline_s: "float | None" = None,
                _now=time.monotonic) -> "list[Patch]":
    """One `Patch` per row, in order. Raises nothing.

    NO RETRY: this sits between a review finishing and its comment being posted, so a
    retry is a reader waiting.

    🔑 THAT SENTENCE WAS RE-EXAMINED ON 2026-09-04 AND KEPT, WHICH IS NOT THE SAME AS
    NEVER HAVING BEEN ASKED. The vendor's own `504 DEADLINE_EXCEEDED` had become the
    second-largest reason a reader gets no button — 16.9% of the findings that reached
    this stage, against 5.9% a day earlier — and each one is a call already paid for.
    Three things decided it:

    * THE DEADLINE WOULD HAVE ALLOWED IT. `fix.publish.DEADLINE_S` stops a worker STARTING
      work, never cuts a call in flight, so a retry begun before 45 s is abandoned by the
      SAME clock as the attempt it replaces. (A "composed ceiling of `DEADLINE_S` + one
      `handler.MECHANICAL_TIMEOUT_MS`" stood here and there is no such thing: that
      constant is httpx's per-read GAP, so it bounds no wall clock at all. What bounds the
      batch is this deadline.) The reader waits no longer than they already might.
    * THE FAILURES CLUSTER PER REVIEW. Of the 19 reviews that lost a finding to a deadline,
      9 lost two or more and one lost five. A batch runs concurrently against one vendor in
      one minute, so the shape says slow minute rather than slow call — and a retry issued
      inside that minute is the same request into the same weather.
    * AND A WORKER IS THE SCARCE THING, not the clock. `fanout.WORKERS` is 6; a retry takes
      a slot from a finding nobody has tried yet, and trading a second attempt for a first
      one is only right if second attempts succeed. That number does not exist.

    So the decision is unchanged and the reason is now the measured one. What would settle
    it is whether a SECOND attempt succeeds where the first was refused, which needs a
    probe this stage cannot answer from its own record.

    THE THREADING, THE CLOCK AND THE CATCHING LIVE IN `diffox.fanout` — see there for the
    593-second call that made the sequential version cost a review every button, and for
    why a spent deadline buys the right to stop waiting rather than the ability to cut a
    call off. What stays here is this stage's own vocabulary: which endings are refusals,
    which are errors, and what each is called in the funnel.
    """
    out: "list[Patch]" = [None] * len(rows)
    pending: list = []
    for index, row in enumerate(rows):
        refused = eligible(row)
        if refused:
            out[index] = Patch(attempted=False, refused=tuple(refused))
        else:
            pending.append((index, row))

    def _answer(row: dict) -> Patch:
        """The paid half for one row. `seconds` is stamped by the caller from `Ran`."""
        answer = client.complete_structured(system=_SYSTEM, user=_user(row),
                                            schema=_SCHEMA, model=model, effort=effort)
        # RAISED rather than returned, because a non-mapping is what an endpoint hands
        # back when it decoded something other than the schema — the same defect this
        # module's sibling took in production. See `translate/fields`.
        if not isinstance(answer, dict):
            raise TypeError(
                f"the patch model answered {type(answer).__name__} and not a dict")
        candidate = answer.get("replacement")
        if not isinstance(candidate, str):
            return Patch(attempted=True,
                         refused=(f"the model answered "
                                  f"{type(candidate).__name__} where a replacement "
                                  f"string was required",))
        # 🔴 BEFORE THE GATE, BECAUSE AN EMPTY ANSWER IS THIS MODULE'S OWN CHANNEL AND NOT
        # A PATCH THE GATE SHOULD JUDGE. `_SYSTEM` ends "if the fix cannot be made within
        # these lines alone, answer with an empty string" — so the model answering nothing
        # is the model doing as it was told. Passed on, `gate.check` called it "the patch
        # is empty: deleting the lines may be right, but an empty block is a change the
        # reader never saw", which is a true sentence about a dangerous patch and a false
        # one about what happened. Same outcome for the reader, a different fact for
        # whoever reads the record to decide what to build.
        #
        # THE SPLIT IS THIS MODULE'S JOB and the shape is the branch above it: a
        # non-string `replacement` already gets synth's own words rather than the gate's,
        # for the same reason `patches_for` states — "what stays here is this stage's own
        # vocabulary: which endings are refusals, which are errors, and what each is
        # called in the funnel". `gate.check` keeps its empty branch: it is a total
        # function over any caller's patch, and `tests/fix/test_patch_gate.py` holds it.
        if not candidate.strip():
            return Patch(attempted=True, raw=candidate, refused=(_DECLINED,),
                         declined=True)
        code, _, _ = anchored_slice(row)
        reasons = gate.check(code, candidate)
        if reasons:
            return Patch(attempted=True, raw=candidate, refused=tuple(reasons))
        return Patch(attempted=True, replacement=candidate, raw=candidate)

    ran = fanout.fan_out([row for _index, row in pending], _answer,
                         deadline_s=deadline_s, _now=_now)

    for (index, _row), outcome in zip(pending, ran):
        if outcome.state == fanout.DONE:
            out[index] = _replace(outcome.value, seconds=outcome.seconds)
        elif outcome.state == fanout.RAISED:
            out[index] = Patch(attempted=True, error=outcome.error,
                               error_type=outcome.error_type, seconds=outcome.seconds)
        # 🔴 ASKED-AND-ABANDONED IS NOT THE SAME AS NEVER-ASKED, AND THE BILL IS WHY.
        # The first was paid for and its answer thrown away; the second cost nothing.
        # `dollars` reads differently for each, so the funnel has to be able to tell
        # them apart — one word for both would report a price we did not pay.
        elif outcome.state == fanout.SKIPPED:
            out[index] = Patch(attempted=True, error_type="DeadlineBeforeStart",
                               error=f"deadline: {deadline_s}s for the batch was spent "
                                     f"before this finding was asked about")
        # THE WORD DEPENDS ON WHETHER THERE WAS A CLOCK. With `deadline_s=None` nothing
        # was ever timed, so an unfinished call cannot be a deadline — it is a thread that
        # ended without writing, which `fan_out` makes possible only for a
        # `BaseException` (a signal, an interpreter shutdown). Naming it honestly costs
        # one branch; naming it "deadline: Nones" sent a reader to a clock.
        elif deadline_s is not None:
            out[index] = Patch(attempted=True, error_type="Deadline",
                               error=f"deadline: {deadline_s}s for the batch was spent "
                                     f"while this finding was still being asked about")
        else:
            out[index] = Patch(attempted=True, error_type="ThreadDied",
                               error="the thread asking about this finding ended "
                                     "without an answer and no deadline was set")
    return out
