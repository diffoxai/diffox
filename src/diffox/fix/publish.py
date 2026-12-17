"""Which findings in a review get a button, and what the record says about the rest.

THE SHAPE IS `translate/publish`'S, and the two differences are the interesting part.

FIRST, THERE IS NO THIRD STATE FOR THE READER. A translation that could not be attempted
owes the reader `x.untranslated`, because a comment silently in English reads as an
English installation. A patch owes nothing: a finding without a button is what every
finding was yesterday, and there is no wrong impression to correct.

SECOND, THE RECORD STILL NEEDS ALL THREE. An empty `by_id` is byte-identical for a review
whose findings were all unanchored, a client that could not be built, and a gate that
refused everything — CLAUDE.md's most expensive defect class, seven instances in one day.
So `Suggestions` carries the funnel: how many were eligible for free, how many were paid
for, how many the gate refused, how many the MODEL declined, how many errored. The
decline is separate from the refusal because they are different repairs — one is a fix
that needs code outside the anchored lines, the other is a patch that came back unsafe —
and they were one counter until production showed declines ending nearly a quarter of
the findings this stage looked at, against a gate whose remaining refusals did not reach
the top ten reasons.

`only` BOUNDS THE SPEND, and it is not an optimisation. A capture that accumulates across
pushes — the Actions path's did, until it retired on 2026-09-13 — would have a review pay to
patch every finding the pull request ever produced, and pay for findings nobody is shown. The bound that
matters most is upstream of this file anyway: only a finding placed on its own diff hunk
can carry a suggestion at all, because a suggestion replaces the lines its comment is
attached to and a summary has none.
"""
from __future__ import annotations

import time
from collections import Counter

from dataclasses import dataclass, field as _field

from diffox.comment.fingerprint import SHORT
from diffox.fix import synth
from diffox.look.labels import LENS_PREFIX

#: The whole batch, not one call. A reader is waiting behind this: the comment is not
#: posted until it returns.
#:
#: 🔴 AND THIS NUMBER IS WHAT ACTUALLY BOUNDS THE WALL CLOCK. The deadline stops STARTING
#: a call and never cuts one in flight — deliberately, because cutting spends the money
#: and throws the answer away — so what it buys is the right to stop waiting, which is the
#: whole bound a reader waiting behind the post cares about. Measured in production
#: 2026-08-29, on the first hosted review after this module shipped: the six before it
#: took 29-54 s, and that one had not posted after 27 minutes.
#:
#: 🔴 `handler.MECHANICAL_TIMEOUT_MS` IS NOT A SECOND HALF OF THIS BOUND, AND A SENTENCE
#: HERE CLAIMED IT WAS: "with it at 25 s this is 45, so the composed ceiling is 70 s".
#: There is no such ceiling. That constant is httpx's per-read GAP — `openrouter.py`'s own
#: comment says a bare float sets all four timeouts alike and `read` measures the interval
#: BETWEEN received bytes — so it never fires on an answer that keeps streaming, and
#: stored runs hold `ok` calls of 2994, 2774 and 2201 s made under a 600 s client. Two
#: comments describing one timeout as two different instruments is how a bound nobody had
#: came to be written down twice. This deadline, and `handler.READER_STAGE_DEADLINE_S`
#: behind it, are the wall clock; the client's timeout guards a HANG.
#:
#: It is POLICY and not a measurement; the funnel's `elapsed=` in the journal is what it
#: should be revisited from.
DEADLINE_S = 45.0


@dataclass(frozen=True)
class Suggestions:
    """The buttons, and the funnel that explains the ones that are missing."""

    by_id: dict = _field(default_factory=dict)
    #: Survived `synth.eligible` — the free half. Not the same as `attempted`.
    eligible: int = 0
    #: Reached a client. Zero with a non-zero `eligible` is what "we could not ask"
    #: looks like, and it is the state a bare empty dict cannot express.
    attempted: int = 0
    #: A patch came back and `gate.check` would not let it through.
    refused: int = 0
    #: The MODEL said the fix needs code outside the anchored lines, through the empty
    #: answer `synth._SYSTEM` reserves for saying exactly that.
    #:
    #: 🔴 SPLIT OUT OF `refused` ON 2026-09-12, AND THE NUMBER IS WHY. Read from
    #: production that day over the findings this stage looked at: 53.7% got a button,
    #: 23.6% ended here, and no OTHER gate refusal reached the top ten reasons at all — so
    #: `refused` was reporting an overwhelmingly different event from the one it is named
    #: for. (How far down those refusals actually sit is NOT measured: the gate's size
    #: reason spells the numbers into its sentence, so one cause spreads across many
    #: one-count rows and a `GROUP BY` on the text cannot add them up. What is measured is
    #: that none of them reached the top ten.) This is
    #: the ambiguity in the class docstring above, reappearing inside one of its own
    #: counters: whether widening the anchor is worth anything is a question only this
    #: split can answer, because a correct decline (a `cross_file` finding, say) and a
    #: lost button were one number.
    declined: int = 0
    #: A patch came back, `gate.check` let it through, and it would not run: applied to the file at the reviewed head it
    #: uses a name nothing there defines, or breaks the syntax (`names.introduced`). Its button is withheld and the
    #: finding goes up without it. A counter of its own for `declined`'s reason: a click that commits failing code is
    #: not the event a gate refusal is. Measured 2026-11-05 before this existed: about one published button in eleven.
    broken: int = 0
    errored: int = 0
    #: Exception CLASS -> how many. Empty is a measurement (calls were made, none failed),
    #: which `attempted` tells apart from a stage nobody ran.
    #:
    #: 🔴 `errored` ALONE COULD NOT SAY WHY. Three consecutive production runs on
    #: 2026-08-30 each errored once while the button offer rate fell from 78.6% to about
    #: 17%, and whether the 25s per-call ceiling was cutting real work or the endpoint was
    #: refusing was unreadable — leaving a dial as the only thing to touch, on no evidence.
    errors: dict = _field(default_factory=dict)
    #: `{error_type: the first message of that type}` — see `suggestions_for`.
    examples: dict = _field(default_factory=dict)
    #: 🔴 WHY THIS FINDING GOT NO BUTTON — `{short_id: one sentence}`. The counts above
    #: say how many were refused and the types say what class of thing failed; neither
    #: answers the question a reader actually asks, which is about ONE finding in front of
    #: them. `synth.eligible` and `gate.check` have always answered in sentences and
    #: `Patch.refused` has always carried them; this is where they stop being discarded.
    reasons: dict = _field(default_factory=dict)
    #: The SUM of the per-call durations. Since `patches_for` runs its calls at once this
    #: is no longer elapsed time — four 20-second calls that finish together sum to 80 —
    #: so it prices attribution and cannot be compared to a wall-clock ceiling.
    seconds: float = 0.0
    #: 🔴 WHAT THE CEILING IS ACTUALLY SIZED AGAINST, and the field that did not exist
    #: when the stage went concurrent. `DEADLINE_S` names the funnel's `seconds=` as the
    #: evidence to revise it from; it is wall clock, and `seconds` stopped being wall
    #: clock. An operator reading `80` beside a 45-second deadline would raise a ceiling
    #: on a stage that took 20 seconds. (`handler.MECHANICAL_TIMEOUT_MS` was named here
    #: as a second wall-clock ceiling and is not one: it is httpx's per-read gap.)
    elapsed_s: "float | None" = None
    #: What the stage cost, or `None` when nobody asked and when the client could not
    #: price its own calls.
    #:
    #: 🔴 `None` IS NOT `0.0`. A review with no client made no calls and cannot be said
    #: to have cost nothing; `GeminiClient.dollars()` also answers `None` when a cache
    #: entry did not report a token count, because its own docstring refuses to
    #: under-bill silently. Both must survive into the record — CLAUDE.md: a missing
    #: measurement is recorded as `None`, never as `0`.
    #:
    #: IT EXISTS BECAUSE THE ESTIMATE WAS BEING QUOTED. This stage's cost was published
    #: as "about $0.02 a review", derived from translation's measured per-finding price
    #: and never checked. The journal recorded seconds and everything else; the money was
    #: the one number nobody could read back.
    dollars: "float | None" = None


def _with_a_fix(finding: dict) -> dict:
    """`finding`, with its claim as its fix when the look (or the lite pipeline before it) wrote it. The measured schema
    asks for a message and no fix (`look/findings.to_finding`), so every such finding would be refused by the free gate
    ("carries no fix"); product check 1 asked the patch stage with the message as the fix. A COPY: the capture row stays
    as the engine wrote it. Every other finding is handed over untouched, so nothing else about the patch gate changes."""

    if str(finding.get("lens") or "").startswith(LENS_PREFIX):
        return {**finding, "fix": finding.get("claim")}
    return finding


def _would_not_run(finding: dict, replacement: str, head_text) -> list:
    """What `replacement` would break on the finding's anchored lines of the file at the reviewed head, as phrases for
    its refusal sentence. Empty when nothing would, when nobody passed a reader or it cannot read the file, and when the
    check cannot tell (`names.introduced`'s `None`): every one of those keeps the button."""
    if head_text is None:
        return []
    from diffox.fix import names  # noqa: PLC0415

    path = str(finding.get("file") or "")
    _code, start, end = synth.anchored_slice(finding)
    try:
        text = head_text(path) if path else None
    except Exception:  # noqa: BLE001 - a file nobody can read keeps the button, as before the check
        text = None
    found = names.introduced(path, text, start, end, replacement) if text else None
    return ["breaks the file's syntax" if name == "syntax" else f"uses `{name}`, which nothing defines where it is used"
            for name in found or ()]


def suggestions_for(capture_rows: list, *, client, model: "str | None" = None,
                    only: "set | None" = None,
                    deadline_s: "float | None" = DEADLINE_S,
                    head_text=None, _now=None) -> Suggestions:
    """`Suggestions` for a review. Raises nothing.

    `client=None` means we could not build one. The eligible count still comes back, so
    the record can say "there were three we could have patched and we asked about none".

    `head_text`, when given, reads a file at the reviewed head (`path -> text`, `None` when it cannot). Every button is
    checked against it first (`names.introduced`), and one that would not run is withheld (`Suggestions.broken`). A file
    it cannot read, or a check that cannot tell, keeps the button, as before the check existed.

    `_now` is threaded through to `synth` so a test can put the clock where it needs it.
    Without it `seconds` was a field nothing could assert — and an unasserted field in a
    record is the shape of the two green tests in this repository that asserted nothing.
    """
    wanted = [row for row in capture_rows
              if row.get("published") and (row.get("fingerprint") or "")
              and (only is None or row["fingerprint"][:SHORT] in only)]
    findings = [(row["fingerprint"][:SHORT], _with_a_fix(row.get("finding") or {})) for row in wanted]
    # 🔴 ONE ID, ONE ROW. `by_id` is keyed by the short id and the last row would win, so
    # two capture rows sharing one — the collision `learn/outcome.py` measures — put
    # the OTHER finding's replacement behind a button, and one click writes the
    # twin's lines over this finding's anchor. The handler refuses the button for twins
    # it can still see (`dupes`), but a twin a hold kept off (a 👎 given before, and the agents
    # dial's until 2026-11-06) is out of `diagnostics` while its capture row is still
    # `published`. The consumer gates on the set it reads.
    shared = {fid for fid, n in Counter(fid for fid, _ in findings).items() if n > 1}
    findings = [(fid, finding) for fid, finding in findings if fid not in shared]
    # THE FREE HALF'S ANSWER IS A SENTENCE AND IT IS KEPT. `eligible` was called for its
    # emptiness alone, so an unanchored finding and a fuzzy one were the same silence.
    free = {fid: synth.eligible(finding) for fid, finding in findings}
    reasons = {fid: "; ".join(why) for fid, why in free.items() if why}
    reasons.update({fid: "fingerprint collision: two findings share this id, so no "
                         "patch can be told apart" for fid in shared})
    ready = [(fid, finding) for fid, finding in findings if not free[fid]]
    if not ready or client is None:
        if client is None and ready:
            # NOT A REFUSAL BY THE GATE — nobody was asked. Said in its own words so the
            # record cannot read as "the model answered badly" for a stage that never ran.
            for fid, _ in ready:
                reasons[fid] = "no client could be built for this review: nobody was asked"
        return Suggestions(eligible=len(ready), reasons=reasons)

    clock = {"_now": _now} if _now is not None else {}
    began = (_now or time.monotonic)()
    done = synth.patches_for([finding for _, finding in ready], client=client,
                             model=model, deadline_s=deadline_s, **clock)
    elapsed = round((_now or time.monotonic)() - began, 3)
    by_id: dict = {}
    refused = declined = broken = errored = 0
    errors: dict = {}
    #: 🔴 ONE EXAMPLE MESSAGE PER TYPE, because the count alone could not be acted on.
    #: Measured 2026-08-31, the first night the shipped seat was `z-ai/glm-5.3-flash`:
    #: every hosted review logged `errored=4 ... errors={'RuntimeError': 1}` and the
    #: suggestion buttons were silently gone. WHICH RuntimeError was nowhere — not in the
    #: journal, not in a manifest, not in the row — so the funnel could say that four
    #: calls failed and nothing about why, and the defect could not be diagnosed from
    #: production at all. A record that cannot distinguish one failure from another is a
    #: record of the wrong thing.
    #:
    #: FIRST OCCURRENCE AND NOT THE LAST, so the example is stable across a batch rather
    #: than describing whichever call happened to finish last.
    examples: dict = {}
    seconds = 0.0
    for (fid, finding), patch in zip(ready, done):
        seconds += patch.seconds or 0.0
        breaks = _would_not_run(finding, patch.replacement, head_text) if patch.replacement else []
        if breaks:
            broken += 1
            reasons[fid] = ("the suggestion would not run: it " + "; ".join(breaks)
                            + " — a click would commit code that fails, so the finding goes up without its button")
        elif patch.replacement:
            by_id[fid] = patch.replacement
        elif patch.error:
            errored += 1
            reasons[fid] = f"the patch call failed ({patch.error_type}): {patch.error}"
            if patch.error_type:
                errors[patch.error_type] = errors.get(patch.error_type, 0) + 1
                examples.setdefault(patch.error_type, patch.error)
        else:
            # 🔴 THE MODEL'S OWN ENDING IS NOT THE GATE'S, and this counter was carrying
            # both. See `Suggestions.declined` for the production shape that made the
            # conflated number useless; the SENTENCE is recorded either way, because
            # `reasons` is what reaches `findings.fix_refused` and a reader of that column
            # is owed the same distinction the funnel now draws.
            if patch.declined:
                declined += 1
            else:
                refused += 1
            reasons[fid] = "; ".join(patch.refused) or (
                "the model answered with nothing to apply")
    # THE CLIENT'S OWN PRICE, and this client served only this stage — `_mechanical_client`
    # mints a fresh one per caller, so nothing else's calls are in it. Asked by name rather
    # than through `getattr(..., None)`: a default there turns a rename into silence, which
    # is a defect class this repository has already paid for.
    # 🔴 A PRICE WE CANNOT KNOW IS `None`, NOT A LOW NUMBER. A call abandoned at the
    # deadline is still running; the gateway bills it, and its usage row lands in the
    # client MINUTES after this line has read `dollars()`. Reporting the sum of the rows
    # that happened to arrive would publish a figure that is silently short by exactly
    # the largest call — in the record whose entire job is the bill, on precisely the runs
    # that motivated making this stage concurrent. `DeadlineBeforeStart` is not the same
    # thing: nothing was started, so nothing is missing.
    abandoned = any(patch.error_type == "Deadline" for patch in done)
    return Suggestions(by_id=by_id, eligible=len(ready), attempted=len(ready),
                       refused=refused, declined=declined, broken=broken,
                       errored=errored, errors=errors,
                       examples=examples, reasons=reasons, elapsed_s=elapsed,
                       seconds=round(seconds, 3),
                       dollars=None if abandoned else client.dollars())
