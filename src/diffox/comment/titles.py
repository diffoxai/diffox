"""A title for each published finding — three to six words, ONE call for the whole review.

WHY A TITLE AT ALL. Read across eleven competitors' live comments on 2026-09-04, every
one opens a finding with a bold title (`Unarchive skips live shell restore`, `Auditor
versions can diverge`); ours opened with an 80–200 character claim sentence, and the
summary's index showed its first 95 characters cut mid-word. A title is what a reader
scans in the Files tab and what the index can show whole.

WHY NOT A SCHEMA FIELD ON THE FINDER. Every published number describes the finder's
current schema, and `memory/the-comment-surface-plan-2026-08-28.md` records the cost of
touching it: "emir kipi bir ŞEMA işi → yayımlanmış F1'i geçersizler". The title is written
AFTER the review, from the published claim, by the reader seat that already writes the
suggestions and the translations — so the measured review is byte-identical with and
without it.

ONE CALL, NOT ONE PER FINDING. The suggestion stage pays one call per placed finding
because each needs its own anchor; a title needs only the claim, and eight claims fit in
one prompt. The cost is one short call per review, and the latency rides beside the
translator's in the same pool.

THE GATE IS THE HONEST HALF. A model asked for six words will sometimes answer with the
claim again, with a paragraph, or with a title for an id it was not given. `check`
refuses each of those with a reason the funnel can count, and a refused title costs the
reader nothing: the claim is still there, as it always was.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from dataclasses import field as _field

from diffox import fanout
from diffox.comment import i18n
from diffox.translate import gate

#: This batch's budget, and the whole batch is ONE call (see the header).
#:
#: 🔴 THIS STAGE SHIPPED WITHOUT A CLOCK WHILE BOTH ITS SIBLINGS HAD ONE —
#: `translate/publish.DEADLINE_S` 90 s, `fix/publish.DEADLINE_S` 45 s — and the client's
#: `timeout` is not a substitute: httpx measures the gap BETWEEN received bytes, so a
#: slow-but-streaming answer never trips it. `ok` calls of 2994, 2774 and 2201 s were
#: recorded under a 600 s client, and the handler settled this stage's `Future` with no
#: timeout at all, directly in front of the post. A title call that kept streaming
#: therefore held the customer's comment for as long as the endpoint talked, while the
#: worker's only delivery slot stayed claimed — `queue.py` takes no lease.
#:
#: 45 s, the suggester's number rather than the translator's, because this is ONE short
#: call for the whole review: the seat's measured band on the lens engine's K1 stage (deleted
#: 2026-11-24) was p90 32 s / max 63 s, and a title prompt is smaller than a K1 one was. Like both siblings it is a POLICY and not
#: a measurement, and what it is worth is readable from the `seconds=` this stage already
#: prints on its own journal line.
DEADLINE_S = 45.0

#: The longest title the surfaces will print. Not derived — a judgement about a bold line
#: above a claim: `Boş privacy değeri NULL sözleşmesini kırıyor` is 44.
TITLE_MAX = 60

#: More words than this is a sentence wearing bold, which is what the claim already is.
TITLE_WORDS_MAX = 9

#: Fewer than this is a label (`Bug`, `Race`) — the category the prompt forbids. Two is
#: the floor and not the prompt's three: `Race condition` says what is wrong.
TITLE_WORDS_MIN = 2

_FENCE = re.compile(r"`{3,}")


@dataclass(frozen=True)
class Titled:
    """What came back for the whole review. Never an exception.

    `attempted` is TRUE whenever the model was asked, whatever the outcome — the journal
    binds "asked and refused" to it rather than to `by_id` being empty, because an empty
    dict is also what a review nobody asked about looks like.
    """
    attempted: bool
    by_id: dict = _field(default_factory=dict)
    refused: dict = _field(default_factory=dict)
    error_type: "str | None" = None
    error: "str | None" = None
    seconds: "float | None" = None
    dollars: "float | None" = None
    #: Titles for ids the model was NOT given. Never published; counted, because a model
    #: that invents ids is misbehaving and a funnel that cannot see it cannot say so.
    invented: int = 0
    #: `{id: label}` for every title that opened with a label naming a translation
    #: ("Türkçe çeviri: Boş değer hatası"), taken off before the title was checked
    #: (`gate.without_label`, the field translator's rule). The title that is
    #: checked and published is what follows the label.
    stripped: dict = _field(default_factory=dict)


def prompt(rows: list, lang: str) -> "tuple[str, str, dict]":
    """System, user and schema for every finding at once. Only the id and the claim
    travel: the scenario and the fix would make the model title the fix.

    THE LANGUAGE AGAIN, LAST, ON EVERY REVIEW SINCE 2026-11-25. It was asked only of an arm that brings its own reader seat
    (`arms.reader_seat_of`, lite's Haiku and then the look's), where it was measured, and every other arm was asked byte for
    byte what it was asked before lite existed; once every arm left brought its own, the flag that chose (`language_last`)
    had one answer on every live review and went."""
    language = i18n.LANGUAGE_IN_ENGLISH.get(lang, lang)
    system = (
        f"You write the one-line title of a code-review finding, in {language}. Three to "
        f"six words: a short sentence saying WHAT IS WRONG, never a category label, never "
        f"the fix, no trailing period. Keep identifiers exactly as written and only in "
        f"backticks when the claim has them. Answer with one title per id you were given "
        f"and no other ids.")
    # THE LANGUAGE AGAIN, LAST, AFTER THE FINDINGS (the engine design's E2). Named once at the top of the system turn, it
    # lost to the claims: a finder that writes English (lite, E1) got English titles from Haiku on four of eight pull
    # requests, and with this line at the end of the user turn every title came back in the reader's language. The
    # line is the one that was checked, word for word.
    user = "\n\n".join(f'<finding id="{r["id"]}">\n{r["claim"]}\n</finding>' for r in rows)
    user += f"\n\nWrite every title in {language}, even when the finding above is written in another language."
    # 🔴 CLOSED, OR IT IS A 400 ON EVERY REVIEW. The gateway's strict structured output
    # refuses an object without `additionalProperties: false`, and the seat this stage
    # moved to on 2026-09-06 (muse-spark via the gateway) is behind that gate: from 10:45
    # UTC every review's journal read `titled=0 error=RuntimeError seconds=0.4` — a 400 in
    # under a second, absorbed here as "every title refused", no title above any finding,
    # $0.0000 — and nothing said so until the stage table was read for another reason. The
    # translation schema had the same defect the same morning (`translate/fields._prompt`).
    # `llm/schemas.open_objects` is the one reading of the rule.
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "titles": {
                "type": "array",
                "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
                    "required": ["id", "title"],
                },
            },
        },
        "required": ["titles"],
    }
    return system, user, schema


def check(claim: str, title: str, *, lang: "str | None" = None) -> list[str]:
    """Why `title` may not stand above `claim`. Empty means it may.

    EVERY REASON IS A SHAPE A MODEL HAS PRODUCED for a sibling stage — the translator
    answering with the field it was given, the patch model answering with prose. None of
    these is hypothetical, which is why each is its own sentence rather than one regex.
    """
    reasons: list[str] = []
    text = str(title or "")
    if not text.strip():
        reasons.append("the model returned no title")
        return reasons
    if "\n" in text.strip():
        reasons.append("a title is one line")
    if _FENCE.search(text):
        reasons.append("a title carries no code fence")
    if "<!--" in text:
        reasons.append("a title carries no marker")
    if len(text.strip()) > TITLE_MAX:
        reasons.append(f"longer than {TITLE_MAX} characters")
    # The same seat writes the titles, and mangles the same letters (`translate/gate`
    # says where that was measured); a title is one line the reader meets first.
    #
    # 🔴 BOTH SHAPES, AND THIS CALLED ONLY ONE. The mangling has a digit-in-word form and
    # a control-character form, and the second is invisible to the first — a control
    # character is a word boundary, so `bo\x015fluk` matches no letters-digits-letters
    # pattern. So a title carrying it was accepted while a FIELD carrying it was refused:
    # one gate family, two callers, two different sets, which is the defect CLAUDE.md
    # names by name.
    #
    # AND THAT PREDICTION CAME TRUE ONE CALLER LATER, which is why the pair is no longer
    # spelled here: `comment/reader_language` shipped with NEITHER of the two, and
    # `gate.mangled` is now the one place the family is enumerated.
    reasons.extend(gate.mangled(claim, text, lang=lang))
    if len(text.split()) > TITLE_WORDS_MAX:
        reasons.append(f"more than {TITLE_WORDS_MAX} words")
    if len(text.split()) < TITLE_WORDS_MIN:
        reasons.append(f"fewer than {TITLE_WORDS_MIN} words")
    if gate.unchanged(claim, text):
        reasons.append("the title is the claim again")
    return reasons


def titles_for(rows: list, lang: str, *, client, model: "str | None" = None,
               effort: "str | None" = None, deadline_s: "float | None" = DEADLINE_S,
               _now=time.monotonic) -> Titled:
    """One `Titled` for the batch. Raises nothing.

    `rows` is `[{"id": short_id, "claim": text}, ...]`. A `client` of `None` is a stage
    that could not be built, and is recorded as not attempted rather than as a batch
    that was asked and answered nothing.

    ONE WORK ITEM, THE WHOLE REVIEW, AND `fan_out` RATHER THAN A BARE CALL — the same
    argument `translate/fields` records: everything around the call is what that module
    owns, and the piece this stage was missing is the clock. A synchronous client cannot
    be cut off, so what the deadline buys is the right to STOP WAITING; the abandoned call
    is paid for and thrown away, and it is abandoned on a DAEMON thread so it cannot hold
    the worker's shutdown either.
    """
    asked = {str(r.get("id")): str(r.get("claim") or "") for r in rows
             if r.get("id") and str(r.get("claim") or "").strip()}
    if not asked or client is None:
        return Titled(attempted=False)
    system, user, schema = prompt([{"id": k, "claim": v} for k, v in asked.items()], lang)

    def _ask(_item):
        return client.complete_structured(system=system, user=user, schema=schema,
                                          model=model, effort=effort)

    outcome = fanout.fan_out([asked], _ask, deadline_s=deadline_s, _now=_now)[0]
    if outcome.state == fanout.RAISED:
        # A title may not cost a review: the caller sits in front of the post, where an
        # exception returns the delivery to `pending` and buys the whole review again.
        return Titled(attempted=True, error=outcome.error,
                      error_type=outcome.error_type, seconds=outcome.seconds,
                      dollars=_dollars(client))
    if outcome.state == fanout.SKIPPED:
        # 🔴 NEVER STARTED, SO NOTHING WAS SPENT, SO THIS IS NOT AN ATTEMPT. `fan_out`
        # keeps SKIPPED apart from UNFINISHED for exactly this reason — "THE TWO ARE
        # SEPARATE BECAUSE THE BILL IS" — and the first version of this branch collapsed
        # them under `attempted=True`, which would have made `_titles` write
        # `{"dollars": 0.0, "calls": 1}` for a call nobody made. Reachable only with a
        # `deadline_s` of zero or less, which no caller passes today; a state that costs
        # money to get wrong is not one to leave to the call sites.
        return Titled(attempted=False, error_type="DeadlineBeforeStart",
                      error=f"deadline: {deadline_s}s for the batch was spent before the "
                            f"review's titles were asked about")
    if outcome.state != fanout.DONE:
        # ASKED-AND-ABANDONED, WHICH IS NOT NEVER-ASKED. `attempted` stays True because
        # the call WAS made and the money is spent — the distinction `Titled`'s own
        # docstring binds the journal to, and the one the bill reads.
        #
        # 🔴 AND THE COST IS UNKNOWN, NOT ZERO. The call is still running on its daemon
        # thread, so `client.usage` is empty and `client.dollars()` answers 0.0 for a call
        # the gateway will bill. `None` is what `fix/publish` and `translate/publish`
        # answer on the same branch; this one read the client and wrote a priced
        # `{"dollars": 0.0, "calls": 1}`, which the bill counted as a stage that ran
        # and cost nothing.
        return Titled(attempted=True, error_type="Deadline",
                      error=f"deadline: {deadline_s}s for the batch was spent while the "
                            f"review's titles were still being asked about",
                      seconds=outcome.seconds, dollars=None,
                      refused={k: ["no title returned"] for k in asked})
    answer = outcome.value
    # FROM THE OUTCOME AND NOT FROM A SECOND CLOCK: `fan_out` times the whole of `work`,
    # which is the reader's question, and a hand-rolled span here would be the same
    # derivation written twice.
    seconds = outcome.seconds
    items = answer.get("titles") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        return Titled(attempted=True, error="the model answered without a `titles` list",
                      error_type="TypeError", seconds=seconds, dollars=_dollars(client),
                      refused={k: ["no title returned"] for k in asked})
    by_id: dict = {}
    refused: dict = {}
    stripped: dict = {}
    invented = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("id") or "")
        if fid not in asked:
            invented += 1
            continue
        if fid in by_id or fid in refused:
            continue
        title = item.get("title")
        if not isinstance(title, str):
            refused[fid] = ["the model returned no title"]
            continue
        # THE SEAT'S ANNOUNCEMENT IS NOT THE TITLE. A review once published "Türkçe çeviri: "
        # as a finding's first words; the same seat writes these titles, and every check below
        # would pass "Türkçe çeviri: Boş değer hatası". What follows the label is the title.
        title, label = gate.without_label(asked[fid], title)
        if label is not None:
            stripped[fid] = label
        reasons = check(asked[fid], title, lang=lang)
        if reasons:
            refused[fid] = reasons
        else:
            by_id[fid] = " ".join(title.split()).strip().rstrip(".")
    for fid in asked:
        if fid not in by_id and fid not in refused:
            refused[fid] = ["no title returned"]
    return Titled(attempted=True, by_id=by_id, refused=refused, seconds=seconds,
                  dollars=_dollars(client), invented=invented, stripped=stripped)


def _dollars(client) -> "float | None":
    """What the call cost, from the client's own record; `None` when it cannot say."""
    try:
        value = client.dollars()
    except Exception:  # noqa: BLE001 - a price is not worth the fold
        return None
    return value if isinstance(value, (int, float)) else None
