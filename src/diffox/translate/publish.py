"""The translation payload a comment surface consumes, built from capture rows.

WHY THIS IS IN THE WHEEL. A CI tool outside the package produced translations from the
day the feature shipped until it retired on 2026-09-13, and the hosted worker could not
call it — it was not in the wheel, the same boundary that sent the thumb reader into
`diffox.learn`. So the hosted half has had no translation at all, while the carrier for
one existed the whole time: the hosted service takes a `diagram` and hands it to
`render`.

AND IT BUILDS THE MESSAGE FROM FIELDS. The CI producer translates the whole RENDERED
message, which this package rejects structurally: `fix` is fenced unconditionally and a
translation prompt cannot be allowed to rewrite fence contents, so that route publishes
findings half in each language by construction. Here three fields travel,
`contradicted_by` never does — it is a verbatim span of the reader's own file — and
`comment/assemble` puts the message back together with the fences and labels we own.

THE PAYLOAD CARRIES WHAT WAS ASKED FOR, not only what came back. `summary._finding_rows`
decides `x.untranslated` from `translation_attempted`, because an empty `translations`
mapping cannot tell "nobody asked" from "everybody failed".

AND IT CARRIES WHY, which it did not until the question was put to production and could
not be answered. `translate_fields` builds the gate's sentence for every refused field
and an error type for every call that died; this module read `.fields` and dropped the
rest, so the journal's `attempted=/translated=` was the whole record of five different
endings. `_endings` is where they stop being discarded — see it for the measurement that
bought it.
"""
from __future__ import annotations

import sys

from diffox.comment import assemble
from diffox.comment.i18n import t
from diffox.comment.fingerprint import SHORT, capture_keys
from diffox.translate import gate
from diffox.translate.fields import TRANSLATABLE, translate_fields

#: The whole batch's budget. A review's comment waits behind this, and 5.13 seconds per
#: finding was measured sequentially. A call already in flight is not cut off. 60 s was
#: sized for a seat whose call took five seconds. The seat that shipped thinks for
#: 27–74 s per call (`translate/fields.CHUNK_ROWS` records the measurement), so at 60 s
#: a review's whole translation was being abandoned in production, paid for and thrown
#: away. 90 s holds one wave of two-finding calls with the slowest draw seen inside it;
#: the reader waits behind this only when the calls are slow, because a deadline is a
#: bound and not a sleep.
DEADLINE_S = 90.0
#: ⚠️ AND THIS BOUNDS THE BATCH, NOT A CALL. It stops a call being STARTED and
#: never cuts one in flight, so what it buys is the right to stop waiting —
#: which is the bound that matters, because a reader is waiting behind the post.
#:
#: 🔴 IT IS ALSO THE ONLY WALL CLOCK HERE. This comment used to say the ceiling
#: was "this plus one call" and that `handler.MECHANICAL_TIMEOUT_MS` was what
#: made the composition bounded. It is not: that constant is httpx's per-read
#: GAP, measured BETWEEN received bytes, and `ok` calls of 2994, 2774 and 2201 s
#: were recorded under a 600 s client. See `fix/publish.DEADLINE_S`, whose twin
#: of this sentence was wrong the same way, and `handler.READER_STAGE_DEADLINE_S`,
#: which is the backstop behind this one.


def translations_for(capture_rows: list, lang: "str | None", *, client,
                     model: "str | None" = None, only: "set | None" = None,
                     deadline_s: "float | None" = DEADLINE_S) -> "dict | None":
    """The review's translation payload, or None.

    THE LANGUAGE IS ASKED AGAIN, LAST, ON EVERY REVIEW (`fields._prompt`'s `language_last`, always True from here since
    2026-11-25): only an arm with its own reader seat was asked it, and both arms left bring one. `fields` keeps the flag
    for the offline probe that reads stored findings, whose run without it is the measured baseline.

    `{lang, translations, translation_attempted, dollars, calls, funnel}` — the comment
    surface reads `translations`, `translation_attempted` and `dollars`;
    `_journal_translation` reads `lang`, `calls`, `dollars`, `translations` and `funnel`,
    the last two BY NAME and strictly, which is why every branch here answers every key
    rather than the ones its own path happens to fill. `funnel` is one `_endings` dict over
    the published population, summing to its own `asked`. No held row travels: the fold
    that showed a held finding's claim left the pull request on 2026-09-23.

    `None` means nothing was asked, which is the third state `summary` reads as "nobody
    put the question" — every English installation, and every run before this existed.

    `only` NAMES THE IDS THIS COMMENT RENDERS, and bounds the spend. The Actions path's
    `capture.jsonl` ACCUMULATED — `review-pr.yml` restored the previous one and let the
    run append, because `collect_outcomes` needed every finding the pull request ever
    produced — so translating the file would have paid again for every earlier push and produced
    text for findings nobody is being shown. A row outside the filter is not attempted
    either: the reader is told nothing about a finding that is not in front of them.

    `None` (the default) means everything published, which is what the hosted path wants:
    its capture was written by THIS review and holds nothing else. The hosted path's one
    narrowed call is the rows a finder's review left without reader text — a detector's
    finding — whose short keys `handler._translate_what_the_finder_left` passes here.
    """
    if not lang or lang == "en":
        return None
    published = [row for row in capture_rows if row.get("published") and (row.get("fingerprint") or "")]
    # THE KEY EACH TRANSLATION IS WRITTEN UNDER (`fingerprint.capture_keys`): the short id, or, for an id two findings
    # of this review share, the id and its own text, so each twin gets its own words and neither its neighbour's.
    # COUNTED OVER EVERY PUBLISHED ROW, before `only` narrows them, because the comment counts over every diagnostic.
    keyed = dict(zip(map(id, published), capture_keys(published)))
    # `only` NAMES KEYS, and a key is the short id wherever one finding carries it, so a caller naming short ids reads
    # as it always did. A shared id's twin is named by its own key (`handler._translate_what_the_finder_left`), so a
    # detector row beside a finder's twin is asked about alone, and the finder's written row is not asked again.
    wanted = [row for row in published
              if only is None or keyed[id(row)] in only or row["fingerprint"][:SHORT] in only]
    if not wanted:
        return None

    ids = [row["fingerprint"][:SHORT] for row in wanted]
    keys = [keyed[id(row)] for row in wanted]
    sources = [{name: (row.get("finding") or {}).get(name) or ""
                for name in TRANSLATABLE} for row in wanted]
    # NEVER RAISES — `translate_fields` returns envelopes — but the assembly below is
    # ours, and this function sits directly in front of `post`. See that module for what
    # an exception on this path costs: the delivery returns to `pending` and the review
    # is cloned, prepared and paid for a second time.
    out: dict[str, str] = {}
    # 🔴 `None` MEANS "WE COULD NOT ASK", WHICH IS NOT "WE DID NOT NEED TO". The caller
    # builds the client and that can fail — a missing key, a config naming no Gemini
    # model — and the answer to that must still carry the ids, or the comment reads as an
    # English installation and the reader is told nothing. Stated here rather than left
    # to `translate_fields` raising once per row into its own guard: the same payload
    # came out either way, but only by accident, and an accident is not a contract.
    if client is None:
        # 🔴 `0.0` HERE IS A MEASUREMENT AND NOT A GUESS: no client was built, so no call
        # was made, so nothing was spent. That is a different fact from a client that
        # could not price its own calls, which answers `None` below and must stay `None`.
        # 🔴 AND EVERY FINDING IS AN ENDING HERE TOO, or this branch prints
        # `attempted=1 translated=0 refused=0 errored=0` — a line whose counts do not sum
        # to its own denominator, which is the defect the two funnels below exist to
        # close, left open on the branch that skips them. `NoClient` is what happened to
        # each of these findings, and it is a measurement: we could not ask.
        # `dollars=0.0 calls=0` is what still separates it from a batch that ran, and
        # `attempted=False` at the call site is what keeps it off the bill.
        _no_client = ("NoClient",
                      "no translation client could be built, so this finding was never "
                      "asked about")
        return {"lang": lang, "translations": out,
                "translation_attempted": keys, "dollars": 0.0, "calls": 0,
                # EVERY KEY, ON EVERY BRANCH. `_journal_translation` reads them BY NAME —
                # a default there turns a rename into a silently halved record — so a
                # branch that answers one key short is the thing that breaks, in front of
                # `post`, where an exception buys the review a second time. Both funnels
                # are built by the same function as every other branch's, so every
                # finding here is `errored` under `NoClient` and the counts sum; what
                # keeps this off the BILL is `attempted=False` at the call site, and what
                # says the batch never ran is `calls=0 dollars=0.0` on the same line.
                "funnel": _endings(ids, [], missing=_no_client)}
    done: list = []
    #: `(type, message)` of the exception that ended the batch, or None. See the funnel
    #: below for why an empty `done` may not be reported as a clean run.
    died: "tuple | None" = None
    try:
        done = translate_fields(sources, lang, client=client, model=model,
                                deadline_s=deadline_s, language_last=True)
        for key, row, envelope in zip(keys, wanted, done[:len(wanted)]):
            if not envelope.fields:
                continue
            finding = row.get("finding") or {}
            out[key] = assemble.message(
                claim=envelope.fields.get("claim") or finding.get("claim") or "",
                failure_scenario=envelope.fields.get("failure_scenario"),
                fix=envelope.fields.get("fix"),
                # THE SOURCE ONE, ALWAYS. It never went to the translator and it is the
                # one part of the comment that is not model output.
                contradicted_by=finding.get("contradicted_by"),
                # AND THE LABELS IN THE READER'S LANGUAGE. They are not the model's words
                # and not the reader's file — they are ours, which is what makes them our
                # job to translate.
                quote_label=t("x.quote_label", lang),
                fix_label=t("x.fix_label", lang),
            )
    except Exception as exc:  # noqa: BLE001 - a translation may not cost a review
        print(f"diffox: translation failed ({type(exc).__name__}: {exc})")
        died = (type(exc).__name__,
                f"the translation batch ended before this finding got an answer ({exc})")

    # 🔴 TWO POPULATIONS, TWO FUNNELS, AND NEVER ONE LINE OVER BOTH. `attempted` is the
    # PUBLISHED set — `summary` reads the same field to decide `x.untranslated` — and a
    # funnel that also counted held rows printed `attempted=1 translated=1 refused=1`,
    # which no operator can reconcile and which CLAUDE.md refuses by name: a number is
    # published with the denominator it was computed over. The funnel below counts the
    # published set alone — the held population it was once mixed with left with the
    # fold on 2026-09-23.
    #
    # A BATCH THAT DIED IS NOT A BATCH THAT REFUSED NOTHING. `done` is empty or partial
    # after the `except` above, and a funnel of measured zeros over it reads as "calls
    # were made, none failed" — the record-of-the-wrong-thing defect, reintroduced by the
    # very change that exists to end it. `died` carries the exception into every finding
    # that never got an envelope.
    funnel = _endings(ids, done[:len(ids)], missing=died)

    # 🔴 WHAT THIS STAGE COST, AND ITS ABSENCE WAS UNDER-BILLING EVERY HOSTED REVIEW.
    # `summary._money` reads `dollars` off this payload — under a comment saying "`None`
    # where it is unknown, never `0`" — and then adds `extra or 0.0`. The Actions producer
    # always supplied the key; this one never did, so the published figure silently
    # omitted this stage. Measured: `_money({'dollars': 0.48}, None)` renders `$0.480`
    # where the true figure was `$0.516`.
    #
    # `client.dollars()` BY NAME, not `getattr(..., None)`: a default there turns a rename
    # into silence, which this repository has already paid for.
    # 🔴 `len(client.usage)` AND NOT `len(wanted)`. The second is a claim about intent:
    # `translate_fields` can raise before the first call or after the third, and a count
    # taken from the row list would report calls that were never made — the "nothing was
    # wrong" / "the stage never ran" confusion this repository names as its most expensive
    # defect class, priced in dollars. `usage` gets a row per call the client ACTUALLY
    # made, which is the same derivation the Actions producer published from.
    #
    # BOTH ASKED BY NAME. `getattr(client, "usage", None)` here would turn a rename into a
    # silently-halved bill; the CI producer can afford the default because its client is a
    # caller's duck, and this one is built four frames up by `_mechanical_client`.
    # 🔴 AND PRICING MAY NOT COST A REVIEW. This function's comment above says it NEVER
    # RAISES and the handler does not wrap it — an exception here reaches `post`, returns
    # the delivery to `pending`, and the second attempt does not hit the already-reviewed
    # guard: clone, prepare and review again, PAID FOR TWICE, and the third attempt posts
    # nothing. `dollars()` can raise for real: `gemini._row_cost` reads `row["input"]` by
    # name, so a usage row that never got one is a `KeyError` inside the pricing loop.
    #
    # `None` IS THE HONEST ANSWER, not `0.0` — the same one `dollars()` itself returns
    # for an unpriceable cache entry, and `calls` goes with it because a run whose bill
    # could not be read has not established its call count either.
    # 🔴 AND `None` WHEN A CALL WAS ABANDONED, WHICH THIS SIDE PUBLISHES TO THE CUSTOMER.
    # `translate_fields` no longer waits for the calls it starts: a call still running at
    # the deadline comes back `Deadline`, and its usage row is appended to this same client
    # seconds-to-minutes AFTER the read below. Summing the rows that happened to arrive
    # prints a figure short by exactly the abandoned — typically the largest — call, and
    # this number does not stop at the journal: `summary.render` puts it on the pull
    # request. The sibling stage guards the identical hazard and this side had nothing.
    abandoned = any(envelope.error_type == "Deadline" for envelope in done)
    try:
        priced, made = client.dollars(), len(client.usage)
    except Exception as exc:  # noqa: BLE001 - a price may not cost a review
        print(f"diffox: translation cost unreadable ({type(exc).__name__}: {exc})")
        priced, made = None, None
    if abandoned:
        print("diffox: translation cost unknown — a call was abandoned at the deadline "
              "and its usage row lands after this read", file=sys.stderr)
        priced, made = None, None
    return {"lang": lang, "translations": out, "translation_attempted": keys,
            "dollars": priced, "calls": made,
            # 🔴 THE WHOLE FUNNEL, `asked` AND `translated` INCLUDED — and the first
            # version dropped those two as "`translation_attempted` and `translations`
            # counted a second way". They are not the same count: `translations` is a
            # dict keyed on the SHORT fingerprint, so two capture rows whose fingerprints
            # share their first six characters collapse into one entry while `ids` keeps
            # both. `len()` of the two then printed `attempted=2 translated=1 refused=0
            # errored=0`, which is exactly the unreconcilable line this change exists to
            # end, arriving through the shortcut taken to avoid a duplicate derivation.
            # The funnel counts findings, so it is the one that answers.
            "funnel": funnel}


#: How much of one refusal reaches the journal. A gate refusal names the field and the
#: literal in a sentence the gate wrote; three refused fields is three sentences, and a
#: claim can be 400 characters. The cap is on the JOINED sentence and not on each one,
#: because what a journal line has to stay is readable.
#:
#: 🔴 IT HOLDS EVERY MISSING LITERAL OF A FIELD, which is why it is not 300 any more: a finding that lost three numbers
#: and a SQL span used to be journalled as the first of them (finding a82b74: "the number 419 ..."), and the cap that cut
#: the rest was never what a reader of the line needed. Still a cap, because a field can name dozens.
REASON_CHARS = 1200

def _field_why(name: str, found: list, lost: list) -> str:
    """One refused field's sentence: every literal it lost, then each reason that is not a lost literal."""
    others = [reason for reason in found if not gate.is_lost_literal_reason(reason)]
    parts = (["lost " + ", ".join(f"`{literal}`" for literal in lost)] if lost else []) + others
    # A field whose reasons are all of the "went missing" kind but whose `lost` is empty (an envelope built without
    # it) still says what the gate said.
    return f"{name}: " + ("; ".join(parts) if parts else found[0])


def _endings(fids: list, done: list, *, missing: "tuple | None" = None) -> dict:
    """One population's funnel: `{asked, translated, refused, errored, errors, examples,
    reasons, stripped, repair}`, where `translated + refused + errored == asked`. `repair` is beside the counts and
    not one of them (see where it is built).

    🔴 THE ANSWER EXISTED AND WAS DROPPED ONE FRAME FROM THE JOURNAL. `translate_fields`
    has always built `Translated.refused` — the gate's own sentence, per field — and
    `.error`/`.error_type` for a call that died; this function's caller read `.fields`
    and let the rest fall on the floor, so `attempted=6 translated=5` was the whole
    record of why a Turkish installation met an English finding. Five endings, one
    number. Measured on the box over Sep 06 09:33 – Sep 08 06:41: 22.3% of published
    findings reached the reader in English, in 34.6% of reviews, and not one of them
    says why.

    THE NAMES ARE `fix/publish.Suggestions`' NAMES. That stage answered the identical
    question first — `refused` is a gate saying no, `errored` is a call that failed, and
    the two are different repairs — and a second vocabulary for one funnel is a second
    thing to learn before reading a journal line.

    A REFUSAL AND AN ERROR ARE COUNTED APART AND NEVER BOTH. An envelope that errored
    never reached the gate, so counting it as a refusal would attribute an endpoint's
    failure to a rule about literals — and a rule is what an operator would then loosen.

    🔴 ONE FUNNEL PER POPULATION, BECAUSE `asked` IS THE DENOMINATOR. Published rows and
    held rows are two sets with two counts, and one funnel over both printed
    `attempted=1 translated=1 refused=1` beside a published `attempted` that excluded the
    held row — a line no operator can reconcile, and the rule CLAUDE.md states as "a
    number is published with the denominator it was computed over". Since 2026-09-23 the
    published set is the only population: the held one left with the fold.

    🔴 `zip` WOULD HAVE DROPPED THE TAIL SILENTLY. `translate_fields` promises one
    envelope per row and the `except` above it can leave `done` empty or short; zipping
    then walks the shorter list, so a finding with no envelope is in `asked` and in no
    count — the funnel under-reporting by exactly the findings it exists to explain.
    `missing` is what those findings are attributed to: the exception that ended the
    batch when there was one, and an absent envelope when there was not.
    """
    # A BATCH THAT DIED IS NOT A BATCH THAT REFUSED NOTHING. `missing` carries the
    # exception's type and message so a stage that never ran cannot report measured
    # zeros — the most expensive defect class here, and the one this whole change is
    # about, so reintroducing it one layer in would be the joke telling itself.
    absent_type, absent_why = missing or (
        "MissingEnvelope",
        "the translator returned no envelope for this finding, so nothing is known "
        "about what happened to it")
    translated = refused = errored = 0
    errors: dict = {}
    examples: dict = {}
    reasons: dict = {}
    #: `{fid: "claim: Türkçe çeviri:"}` — a finding whose answer opened with a label naming a
    #: translation, taken off before the gate judged it (`gate.without_label`). Beside the
    #: counts and never one of them: a stripped answer can still be translated or refused,
    #: so the four counts keep summing to `asked`. In the funnel because the funnel is what
    #: reaches the review's row (`handler._record_reader_language`); on the envelope alone
    #: it would die with the process.
    stripped: dict = {}
    #: The `fid`s already given a key — ONE set for both records (the loop says why).
    seen: set = set()
    #: What the repair path did over the findings whose first answer arrived (`fields.Restoration`), or `None` when no
    #: finding's did — an errored call never reached the stage, and "0 fields repaired" over a batch that never got an
    #: answer would be the measured zero of a stage that did not run. COUNTS ONLY: this is stored on the review's row.
    repair = {"relocated": 0, "repaired": 0, "repair_calls": 0, "last_resort": 0, "last_resort_calls": 0,
              "still_refused": 0, "errors": {}}
    restored_any = False

    def _note(kind: str, message: str) -> None:
        errors[kind] = errors.get(kind, 0) + 1
        # ONE EXAMPLE PER TYPE, AND THE FIRST NON-EMPTY ONE. `setdefault` alone let an
        # envelope whose `error` was blank claim the slot and lock every later message
        # of that type out — a type is not a cause (`RuntimeError` is raised at three
        # places in the gateway client alone) and an empty example says even less.
        if message and kind not in examples:
            examples[kind] = message

    for index, fid in enumerate(fids):
        envelope = done[index] if index < len(done) else None
        # KEYED BY POSITION WHEN AN ID REPEATS. Two published capture rows whose
        # fingerprints share their first six characters give the same `fid`, so a second
        # refusal overwrote the first's sentence — counted twice and readable once, the
        # same throwing-away one collision narrower.
        # 🔴 ONE KEY PER ROW, FOR BOTH RECORDS. `reasons` and `stripped` each derived their
        # own ("is it in MY dict yet"), so when an earlier row of the same `fid` had a
        # reason and no label, the later row's label went under the bare `fid` while its
        # reason went under `fid#index`: one finding's two lines named two findings. The
        # row's key is now whether the `fid` was SEEN, not where.
        key = fid if fid not in seen else f"{fid}#{index}"
        seen.add(fid)
        if envelope is not None and envelope.error_type is None and envelope.error is None:
            restored_any = True
            done_by = envelope.restoration
            repair["relocated"] += len(done_by.relocated)
            repair["repaired"] += len(done_by.repaired)
            repair["repair_calls"] += done_by.repair_calls
            repair["last_resort"] += len(done_by.last_resort)
            repair["last_resort_calls"] += done_by.last_resort_calls
            for kind in done_by.errors:
                repair["errors"][kind] = repair["errors"].get(kind, 0) + 1
            # A FINDING ASKED ABOUT AGAIN AND REFUSED ANYWAY: the repair did not save it.
            if not envelope.fields and (done_by.repaired or done_by.last_resort):
                repair["still_refused"] += 1
        if envelope is not None and envelope.stripped:
            stripped[key] = "; ".join(
                f"{name}: {label}" for name, label in sorted(envelope.stripped.items()))
        if envelope is None:
            errored += 1
            _note(absent_type, absent_why)
            kind, why = "errored", absent_why
        elif envelope.fields:
            translated += 1
            continue
        elif envelope.error_type:
            errored += 1
            _note(envelope.error_type, envelope.error or "")
            kind, why = "errored", envelope.error or envelope.error_type
        else:
            refused += 1
            kind = "refused"
            # THE FIELD AND THE GATE'S OWN SENTENCE. `Translated.refused` is
            # `{field: [reason, …]}`; the first reason of each refused field is what
            # names the literal, and the rest are the same shape about the same text.
            # 🔴 EVERY MISSING LITERAL, NOT `found[0]`. The gate says one sentence per lost literal, and the first
            # of them stood for the field: a finding that lost 419, 420 and a SQL span was journalled as having
            # lost 419. `Translated.lost` carries them as literals; the gate's own "went missing" sentences are
            # left out so nothing is said twice, and every OTHER reason (a ceiling, another language, a mangled
            # word) is kept whole.
            why = "; ".join(_field_why(name, found, envelope.lost.get(name) or [])
                            for name, found in sorted(envelope.refused.items()) if found)
            # 🔴 AND THE ONE ENDING THAT LOOKS LIKE A REFUSAL AND IS NOT. `fields.judge` hands
            # back empty `fields` AND an empty `refused` for a row with no translatable
            # text at all — a published finding whose three fields are blank. Left
            # unnamed it counted as a refusal with an empty sentence, which is a record
            # sending an operator to look at a gate that never ran. It stays in the
            # count, because the reader still gets `x.untranslated` for it and the counts
            # have to sum to `asked`; what it may not do is lie about why.
            why = why or "the finding carried no text to translate"
        # 🔴 THE SENTENCE CARRIES ITS OWN KIND. The journal printed every entry here
        # under the word `refused`, so a finding whose call hit the deadline was reported
        # as a gate saying no — the two repairs this funnel exists to keep apart, put
        # back together by the line that prints it. Named at the branch that knows, so
        # the journal reads a sentence rather than re-deriving a fact it does not have.
        reasons[key] = f"{kind} — {why}"[:REASON_CHARS]
    return {"asked": len(fids), "translated": translated, "refused": refused,
            "errored": errored, "errors": errors, "examples": examples,
            "reasons": reasons, "stripped": stripped, "repair": repair if restored_any else None}
