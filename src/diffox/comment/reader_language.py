"""The reader's language, taken off the capture the finder already wrote.

WHAT THIS REPLACES. `translate/publish.translations_for` asked a model to rewrite every
published and held finding in the reader's language: a wave of calls between the review
finishing and its comment being posted, bounded by a deadline a reader waits behind. The
lens engine's finder wrote those fields itself, in the call it was already paying for
(`hunt/ensemble._reader_language_instruction`), so the same payload was assembled here for
ZERO calls and zero seconds — for every finding a finder wrote. A finding no model wrote
has no such fields, and the replaced stage still translates exactly those rows (see the
last paragraph).

SINCE THE LENS ENGINE WENT (2026-11-24) the look writes English and its rows carry none of
those fields, so a look review's published findings take the model path again (the
hosted service, which asks `carries_reader_language` first), and this path answers a
review that published nothing.

🔴 IT COUNTS `refused` AND THE FIRST VERSION ARGUED THAT IT COULD NOT. "No gate runs
over text nobody re-wrote" stood here and in the hosted service, and a release round
falsified it: three findings reached a reader as `kontrol\x000fcnden`, `i\x015flevi`
and `adlar\x1fn\x1f`. The argument confused WHO WROTE the text with WHAT ARRIVED —
`gate.mangled` refuses a class of bytes, and those bytes arrive from a provider whose
escape went wrong however the text was produced. Two things made it cheap to prove ours
could not be the cause: the same comment carried `Modül` and `düzeltme` intact beside
the mangled words, and no deterministic function of a character returns two answers
for it in one string.

`errored` STILL CANNOT HAPPEN, because no call is made — so it is not reported. That
distinction is the reason this funnel has its own vocabulary at all: printing an ending
that cannot occur beside findings that came back without text is a line whose numbers do
not sum, which is the unreconcilable record this project refuses by name.

THE ENDINGS, AND EACH SUMS TO ITS OWN `asked`. Published rows end as `written`,
`missing` (the finder wrote nothing), `refused` (it wrote something the gate will not
publish), `collided` or `unanchored` (no fingerprint, so nothing can be keyed to it).
`refused` IS NOT `missing`: the finder answered, so the repair is upstream of the
prompt and not in it, and one number for both would name the wrong one. They are EXCLUSIVE and ORDERED: a row that cannot be keyed or looked up will not
travel whatever its text says, so that is the repair its ending names, and a row failing
both is counted once under the one that blocks first. This paragraph used to promise two
endings and the code produced four — a downstream reader taking `written + missing ==
asked` from it would have been wrong.

`translation_attempted` IS THE ANCHORED SUBSET, not the population: the comment looks a
finding up by its key, so a row with no fingerprint cannot be in it. `asked - unanchored`
is that subset's size, which is why both numbers can stand in one record.

A `missing` ROW IS A BUG ON A FINDER'S FINDING AND THE NORMAL STATE OF A DETECTOR'S.
`llm/schemas.finding_list_schema` declares `claim_reader` and `failure_scenario_reader`
REQUIRED and NON-NULLABLE, so a conformant finder answer always carries them, and a
finder's row without one means the provider broke that contract —
`harness/cli.usage_report`'s `reader_language` block is where that becomes countable on
the engine side. 🔴 This paragraph said EVERY `missing` row was that bug, and a Turkish
installation falsified it: seven `x-frame-options-invalid` findings from
`hunt/line_rules` — written by a parser, never by a model — ended `missing=7 calls=0`
and reached the reader in English. So this funnel counts `missing` and does not repair
it: `missing_ids` names those rows, and the hosted service hands exactly them to the
model path, whose own funnel the record keeps beside this one.
"""
from __future__ import annotations

from diffox.comment import assemble
from diffox.comment.fingerprint import SHORT, capture_keys
from diffox.comment.i18n import t
# THE ONE IMPORT FROM THE PACKAGE THIS MODULE REPLACES, and it is the mangling gate
# rather than the stage. `gate` is not part of what moved into the finder: it refuses a
# CLASS OF BYTES, which arrive however the text was produced. When `translate/` goes, the
# gate moves rather than dies — named here so that change knows it carries this caller.
from diffox.translate import gate

#: The finder's reader-language fields, in the order a reader meets them. Named here
#: rather than imported from `translate/`: that package is the one this module replaces.
READER_FIELDS = ("claim_reader", "failure_scenario_reader", "fix_reader")


def carries_reader_language(capture_rows: list) -> bool:
    """Is there a row `from_capture` would count, carrying BOTH prose fields?

    NOT "any field", which is what this line said while the code below required two —
    the prose rotted in the change that narrowed the code. What makes a row usable is
    what the payload gate needs (`claim_reader` AND `failure_scenario_reader`) on a row
    that is published — the one population `from_capture` counts since the held one left
    with the fold (2026-09-23).

    THE SWITCH BETWEEN TWO PATHS, and it reads the artifact rather than the settings.
    A review whose finder was asked writes these fields; one older than the flag, or one
    whose installation reads English, does not.

    🔴 IT DOES NOT DISTINGUISH "ASKED AND GOT NOTHING", and a sentence here used to claim
    it did. A capture whose every reader field came back empty answers False and falls to
    the model path — which is the RIGHT behaviour, because that path can still produce the
    text, but it is not the distinction the claim made. Where that distinction IS recorded
    is `harness/cli.usage_report`'s `reader_language` block, on the engine side, and this
    module's own funnel on the comment side.

    `only` HOLDS SHORT KEYS. `from_capture` matches `fingerprint[:SHORT]`, the same
    convention the stage this replaces uses, so a caller passing full twelve-character
    fingerprints matches nothing — quietly, because an empty intersection is
    indistinguishable from an empty capture. Named here because there is no gate that can
    tell one from the other.
    """
    # 🔴 THE SAME SET `from_capture` SEARCHES, AND IT WAS WIDER TWICE. First it read all
    # three fields, so a capture carrying only `fix_reader` answered True and took the
    # free path — where the payload gate requires claim AND scenario, so nothing could be
    # written and the model fallback was blocked for no gain. Then it still ignored
    # `published`, so a row in NEITHER population (its flag missing or empty) answered for
    # a path that would count it nowhere. Both rounds of the same rule: a gate and the
    # value it selects must search one set.
    return any(
        _was_published(row) is True
        and (row.get("finding") or {}).get("claim_reader")
        and (row.get("finding") or {}).get("failure_scenario_reader")
        for row in capture_rows or ()
    )


def has_published(capture_rows: list) -> bool:
    """Is there a population at all — any row this reader was shown?

    `from_capture` counts exactly these rows, through the same `_was_published`, so the
    handler asking this before either path and the payload the free path builds search one
    set. A capture with nothing published is the free path's to answer: there is no text to
    ask a model for, and the free path says so (`population=empty`) where the model path
    built a client for nothing and journalled nothing (`handler._translations`).
    """
    return any(_was_published(row) is True for row in capture_rows or ())


def _was_published(row: dict) -> "bool | None":
    """Was this capture row published — `True`, `False`, or `None` for "the row does not
    say"?

    ONE DERIVATION FOR EVERY READER OF THE FLAG. There were two populations until the held
    one left with the fold (2026-09-23), and written twice they disagreed: a truthiness
    read and an `is False` read left `published=0` in neither list, so the row vanished
    from a capture the two were supposed to partition. `None` is its own answer and
    belongs to no population — a row that does not say cannot be counted as either, and
    inventing one would be worse than leaving it out loudly.
    """
    value = row.get("published") if "published" in row else None
    # 🔴 AN EXPLICIT `None` OR `""` SAYS NOTHING EITHER, and `bool()` called them False —
    # so a row this docstring promised belonged to NEITHER population joined `held`. The
    # code contradicted the sentence above it from both sides (the strict `is False` was
    # too narrow, `bool()` too wide). A missing key and a key holding nothing are the same
    # absence; `0` and `False` are an answer.
    if value is None or value == "":
        return None
    return bool(value)


def from_capture(capture_rows: list, lang: "str | None", *,
                 only: "set | None" = None) -> "dict | None":
    """`{lang, from, translations, reader_claims, translation_attempted, dollars, calls, funnel,
    missing_ids}` built from the capture, or `None` when there is nothing to answer.

    THE PAYLOAD SHAPE IS THE COMMENT LAYER'S, not this module's invention:
    `summary.render` reads `translations` and `translation_attempted`, and
    `summary._money` reads `dollars`. Keeping the shape is what lets the switch between
    the two paths be invisible to the renderer.

    `dollars` IS `0.0` AND THAT IS A MEASUREMENT. No call was made, so nothing was spent
    — a different fact from a client that could not price itself, which must stay `None`.
    The stage this replaces records the same distinction for the no-client case.

    `only` FILTERS THE PUBLISHED SET the way the stage it replaces does: an Actions run
    appends to one capture across pushes, so every earlier push's findings are in the
    file and none of them is in front of this reader.

    `missing_ids` NAMES THE ROWS THAT ENDED `missing`, from the pass that counted them, so
    the caller that translates them (`handler._translate_what_the_finder_left`) does not
    write this function's predicate a second time. Keys (`fingerprint.capture_keys`), one per row: its length is
    `funnel["missing"]`.
    """
    if not lang or lang.strip().lower() == "en":
        return None

    # 🔴 THE POPULATION IS EVERY PUBLISHED ROW THIS READER IS SHOWN, ANCHORED OR NOT.
    # The first version filtered on a non-empty fingerprint, so a published row without
    # one left the population in silence — and when it was the only one, this function
    # answered `None`, which the comment layer reads as "an English installation". A
    # review then got no reader language and nothing said why.
    #
    # AND `only` NARROWS THE POPULATION ITSELF, not just what travels. A row outside the
    # filter is not in front of this reader at all, so counting it in `asked` would put
    # an earlier push's findings into this comment's funnel. An unanchored row can never
    # BE in `only` — membership is tested on the fingerprint — so under a filter the
    # population is anchored by construction and `unanchored` is zero.
    # 🔴 ONE PREDICATE FOR ONE FLAG. `published` read `row.get("published")` (truthy)
    # while `held` read `"published" in row and row["published"] is False` — so a row
    # carrying `published=0` is falsy for the first and `0 is False` is False for the
    # second, and the row left BOTH populations. A gate and its sibling searching
    # different sets, in the two lists that were supposed to partition the capture (the
    # held one left with the fold, 2026-09-23).
    published = [row for row in capture_rows or () if _was_published(row) is True]
    # THE KEY EACH MESSAGE IS WRITTEN UNDER (`fingerprint.capture_keys`), counted over every published row as the
    # comment counts over every diagnostic: a shared id's twins each get their own, so both are written. `only`
    # names keys, which are short ids wherever one finding carries the id.
    anchored = [row for row in published if (row.get("fingerprint") or "")]
    keyed = dict(zip(map(id, anchored), capture_keys(anchored)))
    if only is not None:
        population = [row for row in anchored
                      if keyed[id(row)] in only or row["fingerprint"][:SHORT] in only]
        unanchored = 0
    else:
        population = published
        unanchored = sum(1 for row in published if not (row.get("fingerprint") or ""))
    wanted = [row for row in population if (row.get("fingerprint") or "")]
    # `None` KEEPS ITS MEANING UNDER A FILTER. With `only` set and nothing matching,
    # there is no finding in front of this reader, which is the same answer as an English
    # installation — and the stage this replaces answered `None` there. A payload of
    # zeros would be a third state nothing reads.
    if not population:
        return None

    ids = [row["fingerprint"][:SHORT] for row in wanted]
    keys = [keyed[id(row)] for row in wanted]
    quote_label, fix_label = t("x.quote_label", lang), t("x.fix_label", lang)

    out: dict[str, str] = {}
    reader_claims: dict[str, str] = {}
    missing_ids: list[str] = []
    written = collided = refused = 0
    for fid, key, row in zip(ids, keys, wanted):
        finding = row.get("finding") or {}
        claim = finding.get("claim_reader")
        scenario = finding.get("failure_scenario_reader")
        # 🔴 BOTH, AND THE FIRST VERSION READ ONLY THE CLAIM. `claim_reader` present with
        # `failure_scenario_reader` absent published the bare Turkish claim — the English
        # scenario and fix gone from the comment entirely, which is content LOSS and not
        # a half-translated comment. `llm/schemas.finding_list_schema` declares both
        # REQUIRED and non-nullable, so a row missing one is a broken provider answer, and
        # the honest answer to a broken answer is the English with its `†`.
        #
        # NOT ASSEMBLED FROM THE ENGLISH HALVES either: a comment whose claim is Turkish
        # and whose scenario is English argues with itself, which is the reason the stage
        # this replaces gated all-or-nothing per comment. `fix` is the exception, nullable
        # in the domain and nullable here.
        if not claim or not scenario:
            missing_ids.append(key)
            continue
        # 🔴 THE GATE, AND ITS ABSENCE REACHED A CUSTOMER. Every reader field is checked
        # against the English the finder wrote beside it, and ONE refusal drops the whole
        # finding to English — the same all-or-nothing the field check above is written
        # for, and for the same reason: a comment arguing with itself in two languages is
        # worse than one honest English comment with its `†`.
        #
        # PER FINDING AND NOT PER COMMENT, which is what the measurement says to do. The
        # mangling is a DRAW: six of eight held rows came back clean when it was measured
        # (`translate/gate.digits_where_letters_should_be`), and one answer once carried
        # three mangled words beside intact ones. Refusing the payload would
        # spend every other finding's Turkish on one broken row.
        #
        # `fix` IS NULLABLE and an absent one travels — the assembler takes `None`. A
        # PRESENT one that is mangled is the same defect on the same surface, so it is
        # gated like the other two rather than dropped on its own.
        if any(gate.mangled(finding.get(source) or "", value, lang=lang)
               for source, value in (("claim", claim),
                                     ("failure_scenario", scenario),
                                     ("fix", finding.get("fix_reader") or ""))):
            refused += 1
            continue
        # 🔴 A SHORT KEY CAN COLLIDE, AND THE FUNNEL CLAIMED BOTH WERE WRITTEN. `fid` is
        # `fingerprint[:SHORT]` — six hex characters — so two findings sharing that prefix
        # collapse into ONE dict entry while a counter incremented per ROW kept both.
        # Reproduced: two rows at `abcdef111111` and `abcdef222222` gave `written=2`
        # beside a payload carrying one message, and the second translation was gone with
        # nothing saying so. The stage this replaces prints a collision line for exactly
        # this; here the ending is counted instead, so the funnel still sums and an
        # operator sees it without reading two numbers against each other.
        # BY `key` NOW, which tells a shared id's twins apart by their text: what still collides
        # is the same text twice, and the one message is right for both.
        if key in out:
            collided += 1
            continue
        written += 1
        out[key] = assemble.message(
            claim=claim,
            failure_scenario=scenario,
            fix=finding.get("fix_reader"),
            # THE SOURCE ONE, ALWAYS: it is a verbatim span of the reader's own file and
            # was never rewritten by anything.
            contradicted_by=finding.get("contradicted_by"),
            quote_label=quote_label,
            fix_label=fix_label,
        )
        reader_claims[key] = claim

    return {
        "lang": lang,
        # WHICH STAGE FILLED THIS, IN THE PAYLOAD RATHER THAN IN A FORMAT STRING. The
        # package this module replaces fills the same keys with a DIFFERENT vocabulary of
        # endings (`translated`/`errored` against this one's `written`/`missing`/
        # `collided`/`unanchored`), so a funnel recorded without its origin is a set of
        # numbers a later reader has to guess the meaning of. `handler._translations`
        # already printed `from=finder` on its journal line; now the durable record
        # carries the same fact instead of the line deriving it a second time.
        "from": "finder",
        "translations": out,
        # THE CLAIM EACH BODY SHOWS, for the titler (`handler._titles`): a title written from any other
        # text can describe a different defect than the body under it — 4 of 50 did. Filled beside `out`
        # and nowhere else, so it names exactly the findings the body carries in the reader's words.
        #
        # NOT `claims`: that was the HELD population's key until the fold left, and a test
        # pins it absent — the same name with a new meaning would read as the fold coming back.
        "reader_claims": reader_claims,
        "translation_attempted": keys,
        "dollars": 0.0,
        "calls": 0,
        # EVERY FUNNEL SUMS TO ITS OWN `asked`, and each ending is a different repair.
        "funnel": {"asked": len(ids) + unanchored, "written": written,
                   "missing": len(ids) - written - collided - refused,
                   "collided": collided, "refused": refused,
                   "unanchored": unanchored},
        "missing_ids": missing_ids,
    }
