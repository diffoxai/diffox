"""The change line: what a review says about the change itself, and which reviews say it.

THE SENTENCE IS WRITTEN FROM THE CODE, WITH THE ENGINE'S OWN AS ITS FALLBACK. A first round's line is the one sentence
the repo diary's summary method writes from the pull request's title, file list and diff excerpt, never its description
(the method was measured before it was used), in the installation's language and with a type word of ours. Until
2026-11-03 the line was `understand/intent.infer_intent`'s sentence, which reads the author's words and never the diff
and was therefore printed as "as the author describes it". That sentence is still what a round draws when the code's
could not be written (`decide`), and it keeps its old label (`Decision.basis`). The refusal of a brief written for this
line still holds for the engine's path, whose only call in this module puts a sentence into the reader's language and
asks no model what the change does, while the line is now written from the diff by the diary's measured method, which
is the hosted service's call and not this module's.

THREE STEPS, AND THE RENDERER IS NONE OF THEM. `decide` says whether this review shows the line; `reader_sentence`
puts the engine's sentence into the reader's language when the code's was not written; `settle` turns the two into
the payload `summary.render` draws and the record of why a review drew none. Before all three, `this_round` says
what the review knows of its round: it is asked once, before the engine, because the touch picture and the sentence
from the code are started there.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from diffox import fanout
from diffox.comment import i18n
from diffox.comment.summary import CHANGE_SENTENCE_MAX, prints_nothing
from diffox.comment.titles import _dollars
from diffox.comment.untrusted import md_text
from diffox.translate import gate

#: Under this many changed lines the sentence is the pull request's title again, so there is no line (C6).
#: A JUDGEMENT, NOT A MEASUREMENT: one pull request was five lines of a docstring and its three-line review was the
#: right answer; nothing was counted to put the line at twenty.
SMALL_CHANGE_LINES = 20


@dataclass(frozen=True)
class Decision:
    """Whether a review shows the line, the reason when it does not, and what it would show.

    `carried` is a sentence this round did not write: an earlier round of the same pull request recorded it, and
    this round draws it (`follow`). `sentence` is then that round's SOURCE, the engine's own words.

    A SENTENCE HELD BACK FOR SIZE is `show=False`, `why_not="small_change"` WITH its `sentence` and `kind`, and
    `lines`: the changed lines the pull request has had so far. The sentence is kept because the pull request
    may grow: a later round adds its push to `lines`, and the round where the total reaches
    `SMALL_CHANGE_LINES` shows this sentence.

    `basis` IS WHERE THE SENTENCE CAME FROM, and so which label it wears: `"code"` for a sentence written from the
    pull request's code (`FromCode`), in the installation's own language already; `None` for the engine's own, the
    author's account, which an installation that does not read English still has put into its language. A sentence
    keeps its basis for as long as it is carried (`follow`), whatever label a later round would have given it.
    """

    show: bool
    why_not: Optional[str] = None
    sentence: Optional[str] = None
    kind: Optional[str] = None
    carried: bool = False
    lines: Optional[int] = None
    basis: Optional[str] = None


#: The one value of `Decision.basis` that is not the engine's: a sentence written from the code.
BASIS_CODE = "code"

#: The diary's kinds in the line's own type words (`summary._CHANGE_TYPE_KEYS`). `other` is no type word, as `chore` is
#: none: a type nobody chose is never printed as one.
CODE_KIND_TYPES: "dict[str, Optional[str]]" = {"feat": "feature", "fix": "bugfix", "docs": "docs", "other": None}


def type_of_code_kind(kind) -> Optional[str]:
    """The line's type word key for a diary kind, `None` for `other` and for anything that is not one of its kinds."""
    return CODE_KIND_TYPES[kind] if isinstance(kind, str) and kind in CODE_KIND_TYPES else None


@dataclass(frozen=True)
class FromCode:
    """What the call that writes the sentence from the code ended with.

    `text` and `kind` are the sentence and its type word's key, or `None` for both when none was written, and
    `why_not` then says why, in the stage's own vocabulary. `attempted` is whether a model call was made at all —
    `None`, not `False`, for a stage that never came back or died where nobody can say (`late`, `died`): `calls` (how
    many), `dollars` (their price, `None` when any of them could not be priced) and `seconds` are `None` when none was
    taken — a missing measurement is not a zero.
    """

    text: Optional[str] = None
    kind: Optional[str] = None
    why_not: Optional[str] = None
    attempted: Optional[bool] = False
    calls: Optional[int] = None
    dollars: Optional[float] = None
    seconds: Optional[float] = None
    reasons: "tuple[str, ...]" = ()


@dataclass(frozen=True)
class Round:
    """What a review knows of its round before the engine runs, for the line and for the picture alike.

    `why_not` is why NEITHER is drawn — `board`, `off` or `turned_off`, the switches and the style the hosted
    service resolves (`undrawn`) — and `None` when both are. `first` is whether this is the pull request's first
    published review: `True`, `False`, or `None` when the earlier rounds could not be counted or were not asked
    about (on a switch, nobody asks).
    """

    why_not: Optional[str]
    first: Optional[bool]


def this_round(undrawn: Optional[str], first_round: "Callable[[], Optional[bool]]") -> Round:
    """The review's `Round`, asking `first_round` at most once and only when something will be drawn.

    🔴 THE ROUND DECIDES THE FORM, NOT THE DRAWING: the line and the picture stay on every round, current. Before
    that this function was `round_reason`, which answered `later_round` and `round_unknown`
    as reasons to draw nothing: a pull request lost its line and its picture from the one living summary the
    moment a second round rewrote it. Now only the switches and the board keep them off, and the round is handed
    on to say WHERE they go: both open under the verdict on a clean first review; on everything else the picture
    open after the findings and the line in the closed fold (`summary.render`'s `first_round`; the picture stays
    open). An unknown round is not a first one, so its line folds.

    ONE ANSWER FOR THE LINE AND FOR THE PICTURE, asked once: `decide` reads it for the line, the handler's gate
    for the picture it starts before the engine, and both records and the renderer read `first`. `first_round`
    is a callable so that a switch asks the database nothing; whatever it answers that is not a boolean is `None`.
    """
    if undrawn is not None:
        return Round(undrawn, None)
    first = first_round()
    return Round(None, first if isinstance(first, bool) else None)


def writes_its_own(this: Round, changed: Optional[int]) -> bool:
    """Whether a round is one that writes its own sentence from the code, and so one that is worth a call.

    ONE QUESTION FOR THE WHOLE LINE, asked before the engine so that the call runs beside it: only a round that is KNOWN
    to be the pull request's first writes a sentence (`decide`: a later round follows an earlier one, `follow`), and
    only when the change is over the size rule (`_is_small`) — a small change is held back, and a held sentence is not
    worth a call. A round nobody could count is not known to be a first one: it may carry a line an earlier round
    drew, so a call made for it could be bought for nothing, and it writes the engine's sentence as it always did.
    `changed` is `None` when the diff could not be read, which is not a small change (`_is_small`).
    """
    return this.why_not is None and this.first is True and not _is_small(changed)


def changed_lines(diff: str) -> int:
    """Added plus removed lines of a unified diff, counted by where a line stands and not by how it begins.

    A LINE COUNTS INSIDE A HUNK — after an `@@` header, until the next `diff --git` — and there every line that
    starts with `+` or `-` counts, whatever follows. The file headers (`diff --git`, `index`, mode and rename
    lines, `--- a/x`, `+++ b/x`) stand between `diff --git` and the first `@@` and are never counted, so a binary
    or rename-only section, which has no hunk, counts nothing. A bare patch with no `diff --git` line still
    counts its hunk and not its two header lines. `\\ No newline at end of file` starts with neither sign.

    The first form skipped every line that began `+++` or `---`, which is the headers' spelling and also the
    spelling of a removed SQL or Lua comment (`-- x` is `--- x` in the diff) and of an added line beginning `++`:
    22 removed comment lines counted as 0, and a change over `SMALL_CHANGE_LINES` was treated as a small one.
    An empty or absent diff is 0.
    """
    count = 0
    in_hunk = False
    for line in (diff or "").splitlines():
        if line.startswith("diff --git"):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line[:1] in ("+", "-"):
            count += 1
    return count


def decide(intent, *, this: Round, changed: Optional[int], code: "Optional[FromCode]" = None) -> Decision:
    """`intent` is `report["intent"]` as the engine recorded it, or whatever stood in its place.

    `this` is the review's `Round` (`this_round`): its `why_not` comes first, so a switch or the board is recorded
    under its own name whatever the intent says. `changed` is `None` when the diff could not be read, and that is
    not a small change: an absent count is not zero.

    `code` IS WHAT THE CALL THAT WRITES THE SENTENCE FROM THE CODE ENDED WITH, and `None` for a round that made none
    (`writes_its_own`). A sentence of it that the line could print is the line's sentence, with its own type word and
    `basis` `"code"`, whatever the engine's intent says — so a review whose intent was not recorded or was too long
    still has a line. A `code` with no sentence is nothing: the engine's own is read exactly as it was before the
    call existed, and the call's own record says why it failed.

    THIS IS THE SENTENCE A ROUND WRITES ITSELF, AND A LATER ROUND WRITES NONE (`follow` comes first, in the
    handler). A later round reviews one push: its intent is the push's, and a sentence written from a fix-up and
    then carried for the rest of the pull request is what carrying exists to end. So a round that is known to be
    a later one, with nothing to carry, draws no line and says `no_earlier_line` — before the intent is looked
    at, because no intent of a later round would be drawn. That happens when the first round drew none (a small
    change, a refused translation), and once for a pull request that was open when carrying shipped.

    A ROUND NOBODY COULD COUNT (`this.first is None`) IS TREATED AS A FIRST ONE HERE: it may be one, so it may
    write its own sentence, and it is asked the size rule as a first round is — `changed` is then the whole pull
    request when it is a first round, and the last push when it is not, which nobody can tell.

    A SMALL CHANGE KEEPS ITS SENTENCE. The size rule is the pull request's, counted across rounds (`follow`):
    a pull request opened with a small first commit and then built up would otherwise never get a line. So the
    decision that holds the sentence back still carries it, its type word, its basis and the count.
    """
    if this.why_not is not None:
        return Decision(False, this.why_not)
    if this.first is False:
        return Decision(False, "no_earlier_line")
    written = _written(code)
    if written is not None:
        sentence, kind, basis = written[0], written[1], BASIS_CODE
    else:
        sentence = sentence_of(intent["summary"] if isinstance(intent, dict) and "summary" in intent else None)
        if sentence is None:
            return Decision(False, "not_recorded")
        if len(sentence) > CHANGE_SENTENCE_MAX:
            return Decision(False, "too_long")
        kind = intent["change_type"] if "change_type" in intent and isinstance(intent["change_type"], str) else None
        basis = None
    if _is_small(changed):
        return Decision(False, "small_change", sentence, kind, lines=changed, basis=basis)
    return Decision(True, None, sentence, kind, basis=basis)


def _written(code) -> "Optional[tuple[str, Optional[str]]]":
    """`(sentence, type key)` of a `FromCode` the line could print, else `None`: text with something to print in it, its
    whitespace closed (`sentence_of`), inside `CHANGE_SENTENCE_MAX`. The two tests the engine's sentence passes in `decide`,
    because a record that says `shown` is a line the renderer draws. The type key is as the stage gave it (`FromCode.kind`)
    and a key that is no word of ours draws none (`summary._change_line`)."""
    if not isinstance(code, FromCode):
        return None
    sentence = sentence_of(code.text)
    if sentence is None or len(sentence) > CHANGE_SENTENCE_MAX:
        return None
    return sentence, code.kind if isinstance(code.kind, str) else None


def sentence_of(summary) -> Optional[str]:
    """An intent's summary as the line would print it — its whitespace runs closed — or `None` when it prints nothing.

    ONE TEST, AND EVERYONE WHO ASKS USES IT: `decide` above, and the union's merge (`review._union_intent`), which
    keeps the first finder's intent unless this says it has no sentence and the second finder's does. Written twice,
    the merge could keep an intent the line then refuses, and the review would draw no line beside one it had.
    """
    if not isinstance(summary, str) or not summary.strip():
        return None
    sentence = " ".join(summary.split())
    # THE RENDERER'S OWN TEST OF EMPTINESS, ON WHAT THE RENDERER WOULD PRINT. `md_text` strips a bare
    # `<!-- diffox:summary -->` to nothing and a zero-width space has no glyph: both are a sentence to the test
    # above, were recorded `shown: True`, and drew nothing. A sentence nobody can read is a sentence nobody wrote.
    return None if prints_nothing(md_text(sentence)) else sentence


def _is_small(lines) -> bool:
    """Whether a count of changed lines is under the threshold. ONE RULE FOR EVERY COUNT, a first round's and a
    pull request's running total alike: a count nobody has (`None`, or anything that is not a number of lines)
    is NOT a small one — an absent count is not zero, so the line is shown."""
    return type(lines) is int and lines < SMALL_CHANGE_LINES


#: The stage's budget, and the stage is ONE short call: `comment/titles.DEADLINE_S`'s number, for its reason.
#: A policy, not a measurement — 37 calls on 2026-10-12 had a median of 2.6 s.
DEADLINE_S = 45.0

#: THE PRODUCT'S OWN WORDS FOR WHAT A CHANGE DESCRIPTION REUSES, per language, so "sensitivity" in a sentence about
#: this product's code reads as the word the console prints. Not a second vocabulary. The measured draw without it
#: wrote "hassasiyet" where the product says "Duyarlılık".
#: THE PLAIN WORD, NOT THE UNITS ARMS' NOUN (2026-10-24): this table goes to the translator with EVERY customer's change
#: sentence, where "sensitivity" can mean anything — a sensor's sensitivity, case sensitivity — so its value is the plain
#: word in that language — the console's own word for the setting (`tx("sensitivity")`, which the operator's history feed
#: still prints after the level left the product on 2026-10-27).
GLOSSARY: "dict[str, dict[str, str]]" = {
    "tr": {"review": "inceleme", "finding": "bulgu", "sensitivity": "Duyarlılık", "pull request": "pull request"},
    "de": {"review": "Review", "finding": "Feststellung", "sensitivity": "Empfindlichkeit",
           "pull request": "Pull Request"},
    "fr": {"review": "review", "finding": "constat", "sensitivity": "sensibilité", "pull request": "pull request"},
    "es": {"review": "revisión", "finding": "hallazgo", "sensitivity": "sensibilidad",
           "pull request": "pull request"},
    "it": {"review": "review", "finding": "rilievo", "sensitivity": "sensibilità", "pull request": "pull request"},
}


@dataclass
class Sentence:
    """One reader-language attempt: the text, or why there is none."""

    attempted: bool
    text: Optional[str] = None
    why_not: Optional[str] = None
    reasons: "list[str]" = field(default_factory=list)
    seconds: Optional[float] = None
    dollars: Optional[float] = None


def _a_sentence(text) -> bool:
    """Whether `text` is a sentence the renderer would draw: text, something to print, inside its limit."""
    return isinstance(text, str) and not prints_nothing(md_text(text)) and len(text) <= CHANGE_SENTENCE_MAX


def _kept_as(record: dict) -> Optional[str]:
    """How a record keeps its sentence for the rounds after it: `"shown"` (the line is to be drawn), `"held"`
    (back, for size), or `None` when the record does not say whether it was shown.

    Shown is shown. A record with a count (`lines`) that was not shown holds the sentence back for size — a
    `small_change`, or the ending that could not know and would have held it back (`unsettled`). Every other
    record with a sentence is one whose round WOULD HAVE DRAWN IT and is drawn from: the ending that could not
    know, without a count (`shown: null`), and a round whose reader failed (`shown: false` with `refused`,
    `late`, `died`, `no_client` or `not_asked`, which keep their `source` for exactly this — `settle`). A line
    that was due is carried; with no drawn sentence on record in the round's language it is translated again.
    """
    if "shown" not in record or not (record["shown"] is None or isinstance(record["shown"], bool)):
        return None
    if record["shown"] is True:
        return "shown"
    return "held" if "lines" in record else "shown"


def _basis_of(record: dict) -> Optional[str]:
    """A stored record's basis: `"code"` when it says so, and `None` for everything else, which is every record
    written before the sentence was written from the code."""
    return BASIS_CODE if "basis" in record and record["basis"] == BASIS_CODE else None


def _drawable_in(record: dict, lang: str) -> bool:
    """Whether a stored record's sentence may be drawn in `lang`: the engine's always (an English installation reads it as
    written and any other has it put into its language), a sentence written from the code only in its own."""
    return _basis_of(record) is None or ("lang" in record and record["lang"] == lang)


def follow(earlier, *, lang: str, changed: Optional[int]) -> "Optional[tuple[Decision, Optional[Sentence]]]":
    """What a round that is not a first one does with the sentence the earlier rounds recorded — or `None` when
    they recorded none (`decide` then says what the round does without one).

    🔴 THE LINE IS THE PULL REQUEST'S SENTENCE, AND A LATER ROUND IS A REVIEW OF ONE PUSH. The engine writes its
    sentence from the round's own commit messages and diff, and a later round's are the last push's: "what this
    change is" became "addresses review comments" the moment somebody pushed a fix-up, in a summary that lives
    for the whole pull request. So a later round takes the sentence an earlier round recorded, and when none
    exists it draws no line at all (`decide`, `no_earlier_line`).

    `earlier` is the change-line records of the pull request's other published reviews that hold a `source`,
    NEWEST FIRST, as stored. ONE READ, AND EVERYTHING IS DECIDED HERE FROM ITS FIELDS:

    WHICH SENTENCE. The first round's when a record says `first_round: true`, else the newest record's — so a
    sentence a round nobody could count wrote from a push cannot outrank the first round's. Its type word comes
    with it. WHEN TWO RECORDS SAY THEY ARE THE FIRST ROUND — two heads of one pull request reviewed at once can
    both be counted first, the round being asked before the engine — it is the OLDER one's: that is the pull
    request as it was opened, and the newer "first" is a push.

    WAS IT SHOWN, OR DUE. If any record of that sentence was shown — or comes from the ending that cannot know
    what it drew (`unsettled`, with no count), or from a round whose reader failed (`refused`, `late`, `died`:
    the sentence was due and no translation of it stood) — the line is CARRIED: drawn as it stands when a shown
    record holds it in this round's language, with no reader call; otherwise put into this language (an English
    installation reads the source as written). So a refused translation is tried again by the next round, from
    the stored source, and does not cost the pull request its line. A carried sentence costs nothing.

    OR HELD BACK FOR SIZE. If every record of it holds it back (`small_change`, with `lines`), the size rule is
    asked of the PULL REQUEST: the count so far plus this round's push (`changed`). The count so far is the
    LARGEST the records hold, not the newest record's: a running total only grows, so the largest is the latest
    whatever order the rows came in (`created_at` is not strictly the order of the rounds). Under
    `SMALL_CHANGE_LINES` the sentence is held back again with the new total, so the count chains; at it or over,
    this is the round that shows the first round's sentence. `_is_small` is the one rule about a count nobody
    has — this push's, or any record's: it is not a small one.

    HELD, BECAUSE IT IS READ FROM ROWS: a record that is not a mapping, whose source is not a sentence the
    renderer would draw or which does not say whether it was shown is passed over; a type word or a count that
    is not what it says is `None`.

    A SENTENCE WRITTEN FROM THE CODE IS CARRIED IN THE LANGUAGE IT WAS WRITTEN IN AND NO OTHER (`basis` `"code"`).
    It was not translated from anything, so its source IS its sentence, and the reader that puts the engine's
    sentence into another language is not asked about it: a round in a different language passes the record over, as
    it does any record it cannot draw, and a pull request whose installation changed language between two rounds
    has no line on the second (`no_earlier_line`) rather than one under a heading it was not written for. The basis
    is repeated by every carried record, so the chain does not end.
    """
    rows = [record for record in (earlier if isinstance(earlier, list) else [])
            if isinstance(record, dict) and "source" in record and _a_sentence(record["source"])
            and _kept_as(record) is not None and _drawable_in(record, lang)]
    if not rows:
        return None
    firsts = [record for record in rows if "first_round" in record and record["first_round"] is True]
    origin = firsts[-1] if firsts else rows[0]          # newest first: the last first-round record is the oldest
    source = origin["source"]
    kind = origin["kind"] if "kind" in origin and isinstance(origin["kind"], str) else None
    basis = _basis_of(origin)
    same = [record for record in rows if record["source"] == source]
    if any(_kept_as(record) == "shown" for record in same):
        decision = Decision(True, None, source, kind, carried=True, basis=basis)
        for record in same:
            if ("shown" in record and record["shown"] is True and "lang" in record and record["lang"] == lang
                    and "sentence" in record and _a_sentence(record["sentence"])):
                return decision, Sentence(attempted=False, text=record["sentence"])
        return decision, None
    counts = [record["lines"] for record in same]
    counted = all(type(count) is int for count in counts) and type(changed) is int
    total = max(counts) + changed if counted else None
    if _is_small(total):
        return Decision(False, "small_change", source, kind, carried=True, lines=total, basis=basis), None
    return Decision(True, None, source, kind, carried=True, basis=basis), None


def unsettled(decision: Decision) -> dict:
    """What an ending that cannot know what was drawn still records of the sentence, beside `shown: null`.

    THE RETRY OF A REVIEW WHOSE WORKER DIED AFTER ITS POST finds the comment already there. Its own `complete`
    has replaced the `usage` the posting attempt stored, so the record of the line the page shows is gone — and
    without a `source` every later round said `no_earlier_line` about a pull request whose first review HAD a
    line. So that ending keeps, from this attempt's own decision, what a later round needs: the sentence and
    its type word when the round would have shown one, and the count as well when it would have held it back
    for size. Nothing when the decision has no sentence (a switch, no intent, too long, a later round).
    """
    if not decision.sentence or not (decision.show or decision.why_not == "small_change"):
        return {}
    kept = {"source": decision.sentence, "kind": decision.kind, **_basis_key(decision)}
    return {**kept, "lines": decision.lines} if decision.why_not == "small_change" else kept


def _basis_key(decision: Decision) -> dict:
    """`{"basis": "code"}` for a sentence written from the code and no key at all for the engine's: an absent `basis` is
    how every record written before this one says it, so a record that gains no key for the engine's sentence is the
    record it always was."""
    return {"basis": decision.basis} if decision.basis is not None else {}


def prompt(sentence: str, lang: str) -> "tuple[str, str, dict]":
    """System, user and schema. The sentence is the whole user turn: nothing else about the change travels."""
    language = i18n.LANGUAGE_IN_ENGLISH.get(lang, lang)
    words = "; ".join(f'"{term}" is "{word}"' for term, word in GLOSSARY.get(lang, {}).items())
    system = (
        f"You translate one sentence that describes a code change into {language}, for a developer reading a "
        f"pull request. Plain {language}, as a developer writes it. Keep identifiers, file names, flags, numbers "
        f"and anything in quotes or backticks exactly as written. One line. Add nothing and drop nothing."
        # THE ENGINE WRITES ITS SENTENCE IN THE LANGUAGE THE AUTHOR WROTE IN (measured 2026-10-12, one draw: a
        # description entirely in Turkish came back as a Turkish sentence). Handing it back unchanged is then the
        # right answer, and `check` cannot tell it from a reader that did nothing — so the reader is asked to say
        # which it was, and `check` reads that word.
        f" If the sentence is already written in {language}, return it unchanged. Set `already_in_language` to "
        f"true only when the sentence you were given is already written in {language}."
        + (f" Use this product's own words: {words}." if words else ""))
    # CLOSED, for the reason `comment/titles.prompt` records: the gateway's strict structured output refuses
    # an object without `additionalProperties: false`, and every reader-seat schema keeps to that one rule
    # whichever seat answers it. BOTH FIELDS REQUIRED for `llm/schemas.open_objects`' other half: strict
    # mode refuses an optional one. The flag is a bare boolean like every field a reader-seat schema
    # carries; what it means is said in the instruction.
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"text": {"type": "string"}, "already_in_language": {"type": "boolean"}},
              "required": ["text", "already_in_language"]}
    return system, sentence, schema


def check(source: str, text, *, lang: str, already_in_language=None) -> "list[str]":
    """Why `text` may not stand in the reader's language for `source`. Empty means it may.

    `already_in_language` IS THE READER'S OWN WORD ABOUT THE SENTENCE IT WAS GIVEN, as its answer carried it. It
    decides ONE thing: whether a sentence handed back unchanged is a sentence that needed nothing or a reader that
    did nothing. Only `True` itself is the first — absent, `False`, or anything that is not a boolean is the
    second, and the line is not drawn. A sentence that differs from the source is never asked the question.
    """
    # `prints_nothing` FOR `decide`'S REASON, on the reader's half: a text of zero-width characters is truthy,
    # differs from the source and loses no literal when the source has none, so the gate below accepts it and
    # `settle` would record a line the renderer does not draw.
    if not isinstance(text, str) or not text.strip() or prints_nothing(md_text(text)):
        return ["the model returned no sentence"]
    reasons: "list[str]" = []
    if "\n" in text.strip():
        reasons.append("the sentence is one line")
    if "```" in text:
        reasons.append("the sentence carries no code fence")
    # ONE BOOLEAN FROM THE MODEL IS TRUSTED HERE, AND THAT IS THE PRICE: a reader that hands English back to a
    # Turkish installation and says it was Turkish puts an English sentence under a Turkish heading. Without it
    # the installations this call exists for — authors who write their own language — paid for the call and lost
    # the line on every review, because their sentence was already right.
    # `gate.echoed` IS THE ONE PREDICATE, and the field translator asks it too — with evidence read off the
    # source, because its seat is not asked the question this one is.
    if gate.echoed(source, text, already_in_language=already_in_language):
        reasons.append("the sentence came back untranslated")
    # THE LINE AS IT WOULD BE PRINTED, against ONE limit in every language. The gate's own lid is not enough:
    # its ceiling is `max(max_length, 1.3 x len(source))`, so it grows with the source, while the renderer's
    # (`summary._change_line` drops any text over `CHANGE_SENTENCE_MAX`) does not. A 413-character source let a
    # 486-character translation through the gate, `settle` recorded `shown: True`, and nothing was drawn.
    if len(" ".join(text.split())) > CHANGE_SENTENCE_MAX:
        reasons.append(f"longer than {CHANGE_SENTENCE_MAX} characters in the reader's language")
    reasons.extend(gate.check(source, text.strip(), max_length=CHANGE_SENTENCE_MAX, lang=lang))
    return reasons


def reader_sentence(sentence: str, lang: str, *, client, model: Optional[str] = None,
                    effort: Optional[str] = None, deadline_s: Optional[float] = DEADLINE_S,
                    _now=time.monotonic) -> Sentence:
    """`sentence` in `lang`, behind the gate. Raises nothing.

    `fan_out` AND NOT A BARE CALL, for `comment/titles.titles_for`'s reason: a synchronous client cannot be cut
    off, so what the deadline buys is the right to stop waiting; the abandoned call is paid for and thrown away
    on a daemon thread.
    """
    if client is None:
        return Sentence(attempted=False, why_not="no_client")
    system, user, schema = prompt(sentence, lang)

    def _ask(_item):
        return client.complete_structured(system=system, user=user, schema=schema, model=model, effort=effort)

    outcome = fanout.fan_out([sentence], _ask, deadline_s=deadline_s, _now=_now)[0]
    if outcome.state == fanout.RAISED:
        return Sentence(attempted=True, why_not="died", reasons=[f"{outcome.error_type}"],
                        seconds=outcome.seconds, dollars=_dollars(client))
    if outcome.state != fanout.DONE:
        return Sentence(attempted=outcome.state != fanout.SKIPPED, why_not="late",
                        reasons=[f"deadline: {deadline_s}s"], seconds=outcome.seconds)
    answer = outcome.value
    text = answer["text"] if isinstance(answer, dict) and "text" in answer else None
    # READ WITH `in`, AND HANDED ON AS IT ARRIVED: an absent flag is `None`, which `check` reads as "the reader
    # did not say so" — the same as `False`, and never as a yes.
    already = (answer["already_in_language"]
               if isinstance(answer, dict) and "already_in_language" in answer else None)
    reasons = check(sentence, text, lang=lang, already_in_language=already)
    if reasons:
        return Sentence(attempted=True, why_not="refused", reasons=reasons, seconds=outcome.seconds,
                        dollars=_dollars(client))
    return Sentence(attempted=True, text=" ".join(text.split()), seconds=outcome.seconds,
                    dollars=_dollars(client))


def settle(decision: Decision, *, lang: str, sentence: Optional[Sentence]) -> "tuple[Optional[dict], dict]":
    """The payload `summary.render(change=…)` draws, and the record of what this review did about the line.

    `shown` IN THE RECORD IS `True` OR `False` HERE. A third value, `None`, is written by the handler for the one
    ending that finds its comment already posted by an earlier attempt, and is never built by this function.

    AN ENGLISH INSTALLATION READS THE ENGINE'S SENTENCE AS WRITTEN and no call is made. Any other language reads
    the reader's text or nothing — never the English under its own heading (C3). `not_asked` is another language
    whose stage was never started: a wiring gap, named so that it cannot read as a refusal. A SENTENCE WRITTEN FROM THE
    CODE (`decision.basis`) IS NEITHER: it was written in the installation's language, is drawn as it stands in every
    language, and its payload and record carry `"basis": "code"` — the only thing that tells a record of it from the
    engine's, whose records have no such key.

    A READER CALL THAT WAS MADE SAYS WHY AND HOW LONG, and no other record does. `reasons` (the first two the
    stage gave, possibly none) and `seconds` (possibly `None`: a call abandoned at the deadline has no duration)
    are added only when `sentence.attempted` — the two keys' PRESENCE is the record that a call was made, so a
    decision not to show, an English installation, a line carried as it stands, `not_asked` and `no_client` have
    neither.
    `refused` without its reason was a count nobody could act on, and these records are read from the row.

    EVERY LINE THAT IS SHOWN KEEPS WHAT A LATER ROUND NEEDS TO DRAW IT AGAIN: `source` (the engine's sentence),
    `sentence` (what was drawn — the same text for an English installation), `kind` (the type word's key, or
    `None`) and `carried` (whether this round wrote the source or took it from an earlier one). A later round
    carries from this record (`follow`), so a carried record repeats all of them and the chain does not end. They
    are the pull request author's words as the engine restated them, and their translation, both already printed
    on the pull request; nothing else of the customer's is added.

    AND A SENTENCE HELD BACK FOR SIZE IS KEPT TOO, unshown: `source`, `kind` and `lines` (the pull request's
    changed lines so far) beside `why_not: "small_change"`, so that the round where the pull request has grown
    past the threshold can show it. That sentence is the engine's restatement of the author's words and has NOT
    been printed on the pull request when it is stored; it is printed if the pull request grows.

    AND SO IS A SENTENCE WHOSE READER FAILED (`refused`, `late`, `died`, `no_client`, `not_asked`): `source` and
    `kind` beside the reason. On a non-English installation such a round stored nothing of the sentence, so
    every later round said `no_earlier_line` and the pull request never got its line for one failed call; with
    the source kept, the next round translates it again (`follow`). No count is kept: the sentence was DUE —
    the size rule had been passed, by a first round or by the round that reached the threshold — and stays due.
    """
    basis = _basis_key(decision)
    if not decision.show:
        held = ({"source": decision.sentence, "kind": decision.kind, "lines": decision.lines, **basis}
                if decision.why_not == "small_change" and decision.sentence else {})
        return None, {"shown": False, "why_not": decision.why_not, "lang": lang, **held}
    kept = {"source": decision.sentence, "kind": decision.kind, "carried": decision.carried is True, **basis}
    # A SENTENCE WRITTEN FROM THE CODE IS DRAWN AS IT STANDS, IN ANY LANGUAGE: it was written in `lang` (the stage is
    # asked in the installation's), and a carried one is only ever carried in the language it was written in
    # (`follow`). No reader is asked, and so none is recorded. The payload names the basis so the renderer wears the
    # sentence's own label (`summary._change_line`).
    if lang == "en" or decision.basis == BASIS_CODE:
        return {"type": decision.kind, "text": decision.sentence, **basis}, {
            "shown": True, "why_not": None, "lang": lang, **kept, "sentence": decision.sentence}
    due = {"source": decision.sentence, "kind": decision.kind}
    if sentence is None:
        return None, {"shown": False, "why_not": "not_asked", "lang": lang, **due}
    asked = _asked(sentence)
    if not sentence.text:
        return None, {"shown": False, "why_not": sentence.why_not or "refused", "lang": lang, **asked, **due}
    return {"type": decision.kind, "text": sentence.text}, {
        "shown": True, "why_not": None, "lang": lang, **asked, **kept, "sentence": sentence.text}


def _asked(sentence: Sentence) -> dict:
    """`reasons` and `seconds` for a call that was made, and no key at all for one that was not.

    SHAPED HERE AND NOT TRUSTED: this dict is stored as JSON and `settle` runs in front of the post, so a field
    that is not what the dataclass says is recorded as nothing rather than raised over — an empty list, or `None`
    for a duration that is not a number (a missing measurement is `None`, never `0`).
    """
    if not sentence.attempted:
        return {}
    reasons = sentence.reasons if isinstance(sentence.reasons, list) else []
    seconds = sentence.seconds
    timed = isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
    return {"reasons": [str(reason) for reason in reasons[:2]], "seconds": seconds if timed else None}
