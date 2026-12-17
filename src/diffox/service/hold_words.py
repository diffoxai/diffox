"""Why a finding was not posted, in the console's three sentences (premium panels S2; spec §0, D6).

THREE THINGS, AND NONE OF THEM A SETTING. The console's Bulgular, its review page and the summary's tally say why a
finding is waiting in one of three ways: the product's own cut by class — a suggestion "is not posted on the pull
request", any other class the product held "kept the review short" (the one-setting PR's words, `panel.held_sentence`,
which the operator's pages still say in full) — and, for every other reason a finding was not posted, "not posted on the
pull request in this review". A customer is never told a level, a ceiling, a number of findings, or which agent
stood down (§3.4 as amended by §0).

THE FIRST TWO ARE THE ONE-SETTING PR'S OWN SENTENCES, cut at their one " · ", so the console and `panel._why` cannot
word the product's cut two ways.

A LEAF MODULE: it imports `language` and `diffox.comment.badges` and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

from typing import Any, Iterable

from diffox.comment.badges import SUGGESTION, severity_word
from diffox.service.language import tx

#: What `held_by` says of a finding of a round that stood down: not posted, and said no otherwise.
#: THE SAME STRING AS `records.STOOD_DOWN`, the mark the row carries, which the operator's page hands
#: on as it is (`console_reviews.not_shown`).
STOOD_DOWN = "stood_down"


def _after_lead(sentence: str) -> str:
    return sentence.split(" · ", 1)[1] if " · " in sentence else sentence


def words() -> tuple[str, str, str]:
    """`(suggestions, short, not_posted)` in the reader's language: the product's cut of a suggestion, its cut of any
    other class, and every other reason a finding was not posted."""
    return (_after_lead(tx("held back · suggestions are not posted on the pull request")),
            _after_lead(tx("held back · kept the review short")),
            tx("not posted on the pull request in this review"))


def reason(held_by: Any, severity: Any) -> str:
    """The one sentence a held finding says: `sensitivity` by its class (a suggestion is not posted; any other class
    kept the review short), `budget` kept the review short, and anything else — every other reason the engine
    records, the customer's own 👎 (and a quiet agent, on a row written while that switch existed), a stood-down round,
    nothing recorded, a reason added after this was written — was not posted in this review."""
    said = words()
    text = "" if held_by is None else str(held_by)
    if text == "sensitivity":
        return said[0] if severity_word(severity) == SUGGESTION else said[1]
    if text == "budget":
        return said[1]
    return said[2]


def tally(not_shown: Iterable[tuple[Any, Any]]) -> list[tuple[str, int]]:
    """`(held_by, severity)` of every finding not shown → `[(sentence, how many)]`, in `words()` order and only the
    sentences that count something."""
    said = words()
    counts = dict.fromkeys(said, 0)
    for held_by, severity in not_shown:
        counts[reason(held_by, severity)] += 1
    return [(w, counts[w]) for w in said if counts[w] > 0]
