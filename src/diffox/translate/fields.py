"""Translating a finding's three fields — and never letting that cost a review.

🔴 THIS FUNCTION MAY NOT RAISE, AND THE REASON IS PRICED. On the hosted path
`handler._review_in` calls `post` with no `try` around it. An exception there reaches
`worker.run_once`'s `except BaseException`, the delivery returns to `pending`, and the
SECOND attempt does not yet hit the already-reviewed guard — so the repository is cloned,
prepared and reviewed again, paid for a second time. The third attempt hits the guard and
no comment is ever posted. A deterministic translation error therefore costs two reviews
and publishes nothing. On the Actions path `continue-on-error` would have absorbed it;
the hosted worker has no such shield.

So every failure becomes an envelope. `Translated.error` carries what went wrong,
`attempted` stays True, and the caller publishes the English with `x.untranslated`
beside it — which is the difference between "we did not translate this" and silence.

WHAT IS SENT IS THREE FIELDS AND NEVER A MESSAGE. `contradicted_by` is a verbatim span
of the reader's own file and is not in the payload at all; the fences, the labels and the
join marker belong to `comment/assemble`. What comes back is checked by
`translate/gate`, which refuses the WHOLE finding if any literal went missing — a comment
half in each language argues with itself.
"""
from __future__ import annotations

import inspect
import time
from dataclasses import dataclass, field as _field, replace as _replace

from diffox import fanout
from diffox.translate import gate, restore, sentences
from diffox.comment import i18n

#: The fields translation rewrites, in the order a reader meets them.
TRANSLATABLE = ("claim", "failure_scenario", "fix")

#: The fields that are PROSE, which a translation has to put into other words — so one that
#: comes back unchanged (`gate.unchanged`) was not translated. `fix` is not among them
#: because a fix is often code, and code comes back as it went.
#:
#: MEASURED at $0 over every stored paid run that kept its text: 1060 translation rows over
#: 315 distinct findings — four of those runs are ONE set of 100 findings asked in four
#: languages, so rows repeat findings and only the distinct count is a population. 178
#: rows over 51 distinct findings came back with the fix unchanged, and the fixes read by
#: hand were all code (a statement, a block, a properties line); not one row came back
#: with its claim or failure scenario unchanged.
#:
#: 🔴 WHAT THAT DOES AND DOES NOT SAY. The seats were Muse (`meta/muse-spark-1.3-contributor`)
#: and Gemini flash (`gemini-3.7-flash`), and the findings were the full engine's. No lite
#: finding and no Haiku answer is in it, so "no claim came back unchanged" shows this rule
#: does not misfire on a good translation of prose — it says NOTHING about how often the
#: seat that once echoed a review's findings echoes.
PROSE = ("claim", "failure_scenario")

#: A prose field needs this many alphabetic words before an unchanged answer counts as an echo.
#: Below it — "N/A", a bare identifier, a backticked name — the source can be its own faithful
#: translation, and refusing it would send a correct finding to the reader in English.
ECHO_MIN_WORDS = 2


def _alphabetic_words(text: str) -> int:
    """How many words of `text` are words of a sentence (`gate.words`) of two letters or more."""
    return sum(1 for word in gate.words(text) if len(word) >= 2)


#: Findings per call. ONE CALL FOR THE WHOLE REVIEW missed its own deadline on the seat
#: that shipped: measured live on `Settings.reader_model`'s seat under the
#: vendor's default reasoning (2026-09-06, the fallback production takes because the seat
#: refuses reasoning off), one call took 27 s for 1 finding, 61 s for 3 and 74 s for 6 —
#: against `translate/publish.DEADLINE_S`. Production showed it the same afternoon: a
#: 6-finding and an 8-finding review both "abandoned at the deadline", `translated=0`,
#: every finding in English, and the abandoned answer paid for. The clock is mostly the
#: call's own thinking and not the findings in it, so the lever is calls IN PARALLEL
#: (`fanout.WORKERS` of them) each small enough to land well inside the deadline, and not
#: a longer wait. Two per call: 12 findings are one wave, and the twelve calls per review
#: this replaced were twelve per FINDING'S FIELDS, at the same price per call.
CHUNK_ROWS = 2

#: `claim`'s FLOOR for the ceiling, not the ceiling. Published claims have a p90 of 394
#: characters, so 400 is where a SHORT claim's translation stops being a translation.
#:
#: 🔴 THIS SAID "past 400 did something other than translate", WHICH IS NOT WHAT THE
#: CODE DOES — `gate.check` compares against `max(max_length, len(source) * 1.3)`,
#: because about one published claim in ten is already past 400 in English and refusing
#: those said "something other than translation happened" about text nobody had touched.
#: The comment described the rule before that fix and stayed after it.
CLAIM_LIMIT = 400


@dataclass(frozen=True)
class Restoration:
    """What the repair path did for ONE finding, as names and counts — NEVER text, because this reaches the funnel and
    the funnel is a durable record (`records.record_reader_language`), which keeps no model prose.

    `relocated`, `repaired` and `last_resort` are the FIELD NAMES of this finding that went through each stage.
    `repair_calls`, `last_resort_calls` and `errors` are the CHUNK's, written once, on the first finding the chunk
    carried: a call is the chunk's and not a finding's, and a number written on both findings would be summed twice.
    `errors` are the exception types of a repair or last-resort call that raised (the first-pass answers were kept) and
    `DeadlineBeforeRepair` / `DeadlineBeforeLastResort` for a stage the chunk's clock had no time left for — an
    absorbed failure that the caller can read.
    """

    relocated: tuple = ()
    repaired: tuple = ()
    last_resort: tuple = ()
    repair_calls: int = 0
    last_resort_calls: int = 0
    errors: tuple = ()


@dataclass(frozen=True)
class Translated:
    """What came back for ONE finding. Never an exception.

    `attempted` is TRUE whenever a translation was tried, whatever the outcome — step 5
    binds `x.untranslated` to it rather than to `fields` being empty, because an empty
    dict is also what a finding nobody tried looks like.
    """

    attempted: bool
    fields: dict = _field(default_factory=dict)
    refused: dict = _field(default_factory=dict)
    #: 🔴 A MACHINE-READABLE ENDING, BECAUSE THE CALLER HAS TO PRICE THE RUN. `Patch` has
    #: carried one since the funnel needed to name its failures; this side had only free
    #: text in `error`, so `translations_for` could not tell an ABANDONED call — one still
    #: running, whose usage row lands after the price has been read — from any other
    #: failure. The sibling stage guards exactly that (`fix/publish.py`:
    #: `abandoned = any(patch.error_type == "Deadline" ...)`) and this side could not even
    #: express the question.
    error_type: "str | None" = None
    #: WHAT THE TRANSLATOR SAID, before the gate judged it. Kept even when the finding
    #: is refused, because a refusal is a JUDGEMENT about this text and a gate change
    #: has to be replayable over it — CLAUDE.md's "enumerate the disagreement set at $0,
    #: never buy a second sample". The first paid run stored reasons and threw the text
    #: away, and the next gate fix could not be evaluated without paying again.
    raw: dict = _field(default_factory=dict)
    #: `{field: label}` for every field whose answer opened with a label naming a
    #: translation ("Türkçe çeviri:"), taken off before the gate judged it
    #: (`gate.without_label`). `raw` keeps the answer WITH the label, so a replay sees what
    #: was said; this says what was removed from it.
    stripped: dict = _field(default_factory=dict)
    error: "str | None" = None
    seconds: "float | None" = None
    #: `{field: [literal, ...]}` — EVERY literal of that field's source the gate found missing from its
    #: translation, for a field `gate.check` refused. The journal named `refused[field][0]` and nothing else, so a
    #: finding that lost three numbers and a SQL span read as having lost one. Literals and nothing else: the
    #: schema stores no model prose, and these are the SOURCE's own text.
    lost: dict = _field(default_factory=dict)
    #: `{field: text}` for a field this finding did NOT carry and the first answer filled anyway (a row with no `fix` and
    #: an answer whose `fix` holds the claim's trailing "Fix: ..." sentence). IN MEMORY ONLY and out of `repr`: it is
    #: model prose, and `raw` is what the gate judged, which for a relocated claim already holds it.
    stray: dict = _field(default_factory=dict, repr=False)
    #: What the repair path did (`Restoration`).
    restoration: Restoration = _field(default_factory=Restoration)


def judge(row: dict, answer, *, lang: "str | None") -> Translated:
    """The gate over ONE finding's answer — unchanged by the batching, on purpose: what a
    translation must keep is a property of that finding and not of the call that carried
    it, and `all or nothing` stays per finding.

    A MODULE FUNCTION, so a replay of stored answers can judge them with it: a replay that
    re-spelled these rules by hand would evaluate a gate the product does not run.

    🔴 AN ANSWER THAT IS THE SOURCE IS NOT A TRANSLATION. Only an empty answer and a gate
    fault were refused here, so the English handed back unchanged was counted translated and
    published under the reader's title with no `x.untranslated` — one review's second round,
    two findings of three. A PROSE field (`PROSE`) of at least `ECHO_MIN_WORDS` words whose
    answer is the source unchanged is refused now — unless the source was already written in
    the reader's language (`gate.already_in_language`) — and so is any field whose answer is
    nothing but a label once the label is off.
    """
    refused: dict = {}
    translated: dict = {}
    raw: dict = {}
    stripped: dict = {}
    lost: dict = {}
    for name in [n for n in TRANSLATABLE if (row.get(n) or "").strip()]:
        candidate = (answer or {}).get(name)
        if isinstance(candidate, str):
            raw[name] = candidate
        if not isinstance(candidate, str) or not candidate.strip():
            refused[name] = ["the translator returned no text for this field"]
            continue
        candidate, label = gate.without_label(row[name], candidate)
        if label is not None:
            stripped[name] = label
            if not candidate.strip():
                refused[name] = [f"the translator returned the label {label!r} and no "
                                 f"text for this field"]
                continue
        # WHAT PARSING THE ANSWER TOOK APART, PUT BACK: a backslash literal the JSON reply turned into the characters it
        # names (a `${…}\n\n` on a customer's pull request, `gate.with_backslash_literals`). `raw` keeps what the
        # translator said.
        candidate = gate.with_backslash_literals(row[name], candidate)
        # THE CHANGE LINE'S PREDICATE (`gate.echoed`), with the evidence read off the source:
        # a source already written in the reader's language is translated by itself.
        if (name in PROSE and _alphabetic_words(row[name]) >= ECHO_MIN_WORDS
                and gate.echoed(row[name], candidate,
                                already_in_language=gate.already_in_language(row[name], lang))):
            refused[name] = ["the translator returned the source unchanged"]
            continue
        reasons = gate.check(row[name], candidate,
                             max_length=CLAIM_LIMIT if name == "claim" else None, lang=lang)
        if reasons:
            refused[name] = reasons
            missing = gate.lost_literals(row[name], candidate)
            if missing:
                lost[name] = missing
        else:
            translated[name] = candidate
    # ALL OR NOTHING. A finding whose claim survived and whose fix did not would be
    # published half in each language, arguing with itself.
    return Translated(attempted=True, fields={} if refused else translated,
                      refused=refused, raw=raw, stripped=stripped, lost=lost)


def _system_head(lang: str) -> str:
    """The first two sentences of the system turn — what a translator is, and what it keeps. ONE COPY for the first pass
    (`_prompt`) and for the repair calls (`restore`), which open with the sentences the first pass was measured under:
    a repair that re-worded them would be asking a different translator."""
    return (f"You translate code-review findings into {i18n.LANGUAGE_IN_ENGLISH.get(lang, lang)}. Translate the prose "
            f"and keep every identifier, path, number and backticked span EXACTLY as written — a renamed symbol makes "
            f"the finding describe code that does not exist.")


def _language_line(lang: str) -> str:
    """THE LANGUAGE AGAIN, LAST — the line `_prompt` adds under `language_last` and a repair adds under the same flag."""
    return (f"\n\nWrite every field in {i18n.LANGUAGE_IN_ENGLISH.get(lang, lang)}, even when the finding above "
            f"is written in another language.")


def _prompt(rows: list, lang: str, *, language_last: bool) -> "tuple[str, str, dict]":
    """System, user and schema for EVERY finding of one review at once.

    `language_last` IS WHETHER THE REVIEW'S ARM BRINGS ITS OWN READER SEAT (`arms.reader_seat_of`, Haiku 5.5 for
    both editions of the look), and REQUIRED, as the titler's is (`comment/titles.prompt`): it adds the language again after
    the findings. Named once at the top of the system turn, the language lost to the English it was handed. Measured
    on Haiku over the 39 English claims lite wrote on 8 of this repository's pull requests (with thinking off, as
    `handler._model_translations` asks). Without the line, 34 came back in Turkish, 2 in Russian, 1 in a mix of French
    and Spanish, and 2 unchanged. With it, all 39 came back in Turkish. A draw with thinking on read 32 without the line
    and 39 with it. A lite review had put an Italian claim in front of a Turkish reader the same morning. Every other
    arm is asked byte for byte what it was asked before. Its finder writes the reader's language itself, so this stage
    sees only a detector's findings.

    🔴 ONE CALL PER REVIEW, NOT ONE PER FINDING, and the price is what settled it. Read
    from production on 2026-09-06, three days of it:

        stage         calls/review   $/call
        translation           12.2  0.00618
        titles                 1.0  0.00633

    The two stages read the same findings of the same reviews and cost the SAME per call,
    so the money was never in the words — it was in asking twelve times. Translation was
    49% of what a review cost, more than the engine that produced the findings. The title
    stage had batched since it was written; this one had not.

    AND THE BATCH IS ALSO WHY A REVIEW STOPS ARRIVING HALF-TRANSLATED. Per finding, the
    deadline cut the tail off, and on a real pull request the reader met a Turkish heading
    over an English claim. One call is one answer: the review is in the reader's language
    or it is in English, and the note says which.

    Each finding travels with its INDEX, and only its non-empty translatable fields.
    """
    system = (
        _system_head(lang) + " You are given several findings, each with an `i`; answer with one object per `i` you "
        "were given. Fill every field of the object: a field that finding did not have "
        "is an empty string.")
    parts = []
    for i, row in enumerate(rows):
        present = [name for name in TRANSLATABLE if (row.get(name) or "").strip()]
        body = "\n".join(f"<{name}>\n{row[name]}\n</{name}>" for name in present)
        parts.append(f'<finding i="{i}">\n{body}\n</finding>')
    user = "\n\n".join(parts)
    # THE LANGUAGE AGAIN, LAST, AFTER THE FINDINGS — the titler's measured line, with "field" for "title".
    if language_last:
        user += _language_line(lang)
    # 🔴 STRICT, OR IT IS A 400 ON EVERY REVIEW. The gateway's structured output wants
    # every object closed (`additionalProperties: false`) and EVERY property required;
    # the first batched shape listed the three fields as optional — a finding may have
    # no `fix` — and the provider answered "'additionalProperties' is required to be
    # supplied and to be false" to every call. Production showed it as one translation
    # call per review at $0.0000 for three hours after it shipped, every Turkish review
    # arriving in English with the note under each finding. A field the finding does not
    # have is an empty string in the answer and is never read: `judge` looks only at the
    # fields the row carries. `tests/translate/test_translate_fields.py` holds this shape.
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {"findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": dict({"i": {"type": "integer"}},
                               **{name: {"type": "string"} for name in TRANSLATABLE}),
            "required": ["i", *TRANSLATABLE]}}},
        "required": ["findings"],
    }
    return system, user, schema


def _takes_max_tokens(complete) -> bool:
    """Whether a client's `complete_structured` accepts `max_tokens`. Only the Anthropic client does; every other one is
    strict-keyword (`llm/gemini.py` says why), and a repair call that TypeErrored there would never run."""
    try:
        parameters = inspect.signature(complete).parameters
    except (TypeError, ValueError):
        return False
    return "max_tokens" in parameters or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())


def _restored(batch: list, by_index: dict, *, lang: str, client, model: "str | None", effort: "str | None",
              language_last: bool, spent, call_s: float = 0.0) -> "list[Translated]":
    """The envelopes of ONE chunk, from the first pass's answer items (`by_index`, by the index each was given): the
    stray text put back, the carried fields checked, the failing ones asked about once more, and the ones still failing
    asked about a sentence at a time — and then `judge`, the authority, over the final text of each finding. See
    `translate/restore` for why each stage is what it is. `spent(needs)` is whether fewer than `needs` seconds of the
    chunk's clock remain (`needs` 0 is whether it has run out).

    A REPAIR IS STARTED ONLY WHEN THE CLOCK STILL COVERS ONE CALL (`call_s`, this chunk's own first-pass call). A clock
    that merely had not run out let a repair begin at 85 s of a 90 s batch and end past it; `fan_out` then abandoned the
    whole chunk, its already complete answer with it, and `translations_for` reported dollars and calls as `None`
    (final review of `fix/pr-comment-no-sha-in-headlines`, #1). The chunk's own first call is the yardstick because
    each later call carries a subset of the text that call translated, under the same `max_tokens_for` ceiling, so it is
    expected to be no longer than it; a fixed constant would be wrong for a slow endpoint and for a fast one alike.

    A COMPLETE FIRST PASS COSTS NOTHING MORE: no failing field, no further call (`tests/translate/
    test_a_translation_that_fell_short_is_asked_again.py` holds the call count at exactly one).

    NOTHING HERE RAISES. A repair call that raises keeps the first pass's text for its fields and is named in
    `Restoration.errors`; `judge` then refuses what is still wrong, as it always did.
    """
    names = [[n for n in TRANSLATABLE if (row.get(n) or "").strip()] for row in batch]
    source = {f"{i}.{n}": batch[i][n] for i in range(len(batch)) for n in names[i]}

    def limit(key: str) -> "int | None":
        return CLAIM_LIMIT if key.endswith(".claim") else None

    texts: dict = {}
    strays: dict = {}
    for i, row in enumerate(batch):
        item = by_index.get(i) or {}
        for n in names[i]:
            if isinstance(item.get(n), str):
                texts[f"{i}.{n}"] = item[n]
        # A FIELD THE ROW DID NOT CARRY AND THE ANSWER FILLED. `judge` reads only carried fields, so this text used to be
        # lost with whatever the model had moved into it.
        found_stray = {n: item[n] for n in TRANSLATABLE
                       if n not in names[i] and isinstance(item.get(n), str) and item[n].strip()}
        if found_stray:
            strays[i] = found_stray

    def failing() -> dict:
        found = {k: restore.gaps(source[k], texts.get(k), claim_limit=limit(k)) for k in source}
        return {k: g for k, g in found.items() if g}

    gaps = failing()
    # RELOCATION. The claim alone fails the literal check and the stray text is where the literals went: judge the claim
    # with it appended, and keep that only if the literals are then all there. Else the stray text is dropped.
    relocated: list = []
    for i, found_stray in strays.items():
        key = f"{i}.claim"
        if key in gaps and "literal" in gaps[key] and isinstance(texts.get(key), str):
            candidate = texts[key] + "".join(" " + found_stray[n] for n in TRANSLATABLE if n in found_stray)
            if "literal" not in restore.gaps(source[key], candidate, claim_limit=CLAIM_LIMIT):
                texts[key] = candidate
                relocated.append(key)
    if relocated:
        gaps = failing()

    def ask(system: str, items: list, notes: "list | None") -> "dict | None":
        request = dict(system=system, user=restore.user_turn(
            items, notes=notes, language_line=_language_line(lang) if language_last else ""),
            schema=restore.ITEMS_SCHEMA, model=model, effort=effort)
        if _takes_max_tokens(client.complete_structured):
            request["max_tokens"] = restore.max_tokens_for(items)
        return client.complete_structured(**request)

    errors: list = []
    repaired: list = []
    repair_calls = 0
    if gaps and spent(call_s):
        errors.append("DeadlineBeforeRepair")
    elif gaps:
        asked = [(k, source[k]) for k in gaps]
        repaired = list(gaps)
        repair_calls = 1
        try:
            answer = ask(restore.repair_system(_system_head(lang), lang), asked,
                         [restore.note(k, source[k], texts.get(k), g) for k, g in gaps.items()])
            texts.update(restore.by_key(answer, {k for k, _text in asked}))
        except Exception as exc:  # noqa: BLE001 - the first pass's answers are kept
            errors.append(type(exc).__name__)

    # THE LAST RESORT: a field that still fails is asked about one SENTENCE at a time, and replaces the text only when
    # every sentence of it came back.
    gaps = failing()
    last_resort: list = []
    last_resort_calls = 0
    if gaps and spent(call_s):
        errors.append("DeadlineBeforeLastResort")
    elif gaps:
        cut = {k: [(f"{k}~{n}", text, sep) for n, (text, sep) in enumerate(sentences.split(source[k]))] for k in gaps}
        asked = [(key, text) for pieces in cut.values() for key, text, _sep in pieces]
        last_resort = list(gaps)
        last_resort_calls = 1
        try:
            got = restore.by_key(ask(restore.last_resort_system(_system_head(lang), lang), asked, None),
                                 {key for key, _text in asked})
            for k, pieces in cut.items():
                if all(key in got for key, _text, _sep in pieces):
                    texts[k] = "".join(got[key] + sep for key, _text, sep in pieces).rstrip()
        except Exception as exc:  # noqa: BLE001 - the text the field had is kept
            errors.append(type(exc).__name__)

    out: list = []
    for i, row in enumerate(batch):
        final = {n: texts[f"{i}.{n}"] for n in names[i] if f"{i}.{n}" in texts}
        first = i == 0
        out.append(_replace(judge(row, final, lang=lang), stray=strays.get(i, {}), restoration=Restoration(
            relocated=tuple(n for n in names[i] if f"{i}.{n}" in relocated),
            repaired=tuple(n for n in names[i] if f"{i}.{n}" in repaired),
            last_resort=tuple(n for n in names[i] if f"{i}.{n}" in last_resort),
            repair_calls=repair_calls if first else 0, last_resort_calls=last_resort_calls if first else 0,
            errors=tuple(errors) if first else ())))
    return out


def translate_fields(rows: list, lang: str, *, client, model: "str | None" = None,
                     effort: "str | None" = None, deadline_s: "float | None" = None,
                     language_last: bool, _now=time.monotonic) -> "list[Translated]":
    """One `Translated` per row, in order. Raises nothing. `language_last` is `_prompt`'s.

    NO RETRY OF A FAILED CALL, and that is the deadline talking: this runs between a review finishing and
    its comment being posted, so a retry is a reader waiting. The client is constructed
    by the caller — with `retries=0` — because minting one is the caller's business and
    this module must be testable without a key.

    WHAT A CHUNK MAY STILL ASK FOR IS NOT A RETRY: a first answer that came back and fell short — a literal gone, content
    condensed, past the ceiling — is asked about once more for the failing fields, and then a sentence at a time
    (`_restored`), each only while the batch's clock has time left. A call that RAISED is not asked again.

    🔴 CONCURRENT, AND THE SEQUENTIAL VERSION LEFT TURKISH REVIEWS HALF IN ENGLISH.
    `deadline_s` bounded the whole batch and stopped calls being STARTED, so one slow
    answer blocked the queue behind it and every finding after it went untranslated.
    Measured on the box over four days: **30%** of Turkish reviews had at least one
    untranslated finding, and two thirds of those were `calls < attempted` — the deadline
    never asking. The docstring's own "5.13 seconds per finding" was measured on gemini; the
    shipped seat moved to a model whose calls are longer, and the sentence stopped being
    true without anything noticing.

    THE THREADING, THE CLOCK AND THE CATCHING LIVE IN `diffox.fanout`, shared with
    `fix/synth.patches_for`, which had the same loop and the same failure. See there for
    why a spent deadline buys the right to stop waiting rather than the ability to cut a
    call off, and for the price that accepts.

    A finding the deadline skipped comes back `attempted` with an error and not as an
    untried one: the reader is owed `x.untranslated` either way, and the record has to
    say which of the two happened.

    `_now` is injected so the test can put the clock where it needs it rather than sleep.
    """
    began = _now()

    def _spent(needs: float = 0.0) -> bool:
        """Whether fewer than `needs` seconds of the batch's clock remain — what stops a repair being STARTED, for
        `fan_out`'s reason: a spent deadline never cuts a call off, and a chunk that has been given up on must not go on
        spending. `needs` is one call's length (see `_restored`); exactly enough time is enough, none at all is not."""
        if deadline_s is None:
            return False
        left = deadline_s - (_now() - began)
        return left <= 0 or left < needs

    def _answer(batch: list) -> list:
        """The paid half for one chunk of the review — one call. `seconds` is stamped by
        the caller from `Ran`, and is the chunk's rather than a finding's."""
        system, user, schema = _prompt(batch, lang, language_last=language_last)
        asked_at = _now()
        answer = client.complete_structured(system=system, user=user, schema=schema,
                                            model=model, effort=effort)
        call_s = _now() - asked_at
        # 🔴 RAISED, BECAUSE A NON-MAPPING BROKE THIS FUNCTION'S OWN PROMISE.
        # `(answer or {}).get(name)` assumes a dict; a client that hands back a string —
        # an error body, unparsed text, a shape change — raised `AttributeError: 'str'
        # object has no attribute 'get'` one line OUTSIDE the guard, which is the
        # uncaught exception this module exists to prevent, in the module that documents
        # why. `collect_outcomes` guarded the same anomaly twice for the same reason: what
        # a caller hands back is whatever an endpoint decoded, not what the type hint
        # says. It is now `fan_out` that turns the raise into a record.
        if not isinstance(answer, dict):
            raise TypeError(
                f"the translator answered {type(answer).__name__} and not a dict")
        items = answer.get("findings")
        if not isinstance(items, list):
            raise TypeError("the translator answered without a `findings` list")
        # BY THE INDEX IT WAS GIVEN, never by position: a model that drops one finding
        # would otherwise shift every finding after it onto its neighbour's text — the
        # worst thing this stage could do, because every gate would pass.
        by_index: dict = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            i = item.get("i")
            if isinstance(i, int) and 0 <= i < len(batch) and i not in by_index:
                by_index[i] = item
        return _restored(batch, by_index, lang=lang, client=client, model=model, effort=effort,
                         language_last=language_last, spent=_spent, call_s=call_s)

    out: list[Translated] = []
    # ONE WORK ITEM, THE WHOLE REVIEW — and `fan_out` is kept rather than replaced by a
    # bare call, because everything around the call is what it owns: the deadline that
    # decides whether to START, the clock, and the turning of a raise into a record.
    # EVERY ENDING ATTACHES TO ITS OWN CHUNK. `fan_out` answers in the order it was asked,
    # so the chunk and its outcome walk together; a chunk that raised or was never started
    # marks ITS findings and nobody else's — the version with one batch wrote `for _ in
    # rows`, which was right only while the batch was the review.
    chunks = [list(rows[i:i + CHUNK_ROWS]) for i in range(0, len(rows), CHUNK_ROWS)]
    for chunk, outcome in zip(chunks, fanout.fan_out(chunks, _answer, deadline_s=deadline_s,
                                                     _now=_now)):
        if outcome.state == fanout.DONE:
            out.extend(_replace(t, seconds=outcome.seconds) for t in outcome.value)
        # 🔴 A FAILURE IS STILL ONE OUTCOME PER FINDING. The call is the review's now, so
        # every branch below has to say the same thing about EVERY finding it carried —
        # the caller reads one `Translated` per row and joins them by position, and a list
        # one item long would translate the first finding and silently drop the rest.
        elif outcome.state == fanout.RAISED:
            out.extend(Translated(attempted=True, error=outcome.error,
                                  error_type=outcome.error_type,
                                  seconds=outcome.seconds) for _ in chunk)
        # ASKED-AND-ABANDONED IS NOT NEVER-ASKED — see `fix/synth.patches_for` for why
        # the bill makes that two words rather than one.
        # NOTHING WAS SPENT ON A SKIP, so it carries a different type from an abandoned
        # call: the caller prices the two differently and one word for both would publish
        # a figure it did not pay.
        elif outcome.state == fanout.SKIPPED:
            out.extend(Translated(attempted=True, error_type="DeadlineBeforeStart",
                                  error=f"deadline: {deadline_s}s for the batch was "
                                        f"spent before this finding was asked about")
                       for _ in chunk)
        # THE WORD DEPENDS ON WHETHER THERE WAS A CLOCK — see `patches_for` for the
        # "deadline: Nones" sentence this branch exists to avoid.
        elif deadline_s is not None:
            out.extend(Translated(attempted=True, error_type="Deadline",
                                  error=f"deadline: {deadline_s}s for the batch was "
                                        f"spent while this finding was still being "
                                        f"asked about") for _ in chunk)
        else:
            out.extend(Translated(attempted=True, error_type="ThreadDied",
                                  error="the thread asking about this finding ended "
                                        "without an answer and no deadline was set")
                       for _ in chunk)
    return out
