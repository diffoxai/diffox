"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. The opening page's figures' cells and the order its notes are ranked in
(`ranked`, `step_list`), which the API's home and the operator's pages read. The paragraphs below were written for the
pages, and describe what those decisions were made for.

Konsol's opening page (the design of 2026-11-14, and its variant for an account whose first review has not
finished): the period control, one card of four figures,
the question box, and diffox's notes.

EVERY FIGURE IS THE WHOLE ACCOUNT'S, so the page draws no repository control: a control that changes nothing is not drawn.
The notes are narrower on purpose — what wants attention is read over the repositories the reader's own token reaches
(`console_diary`), and a security problem is one of a repository they may open — and each card leads to the page that
lists exactly what it counted.

A MISSING MEASUREMENT IS `None` AND IS DRAWN AS "—" WITH THE REASON UNDER IT, never as 0 or 0%: no finding of a merged pull
request to take a share of, a list GitHub did not give. A screen reader hears the reason in
place of the dash (`kit.metric`'s `figure_sr`).

WHAT A CUSTOMER IS NEVER SHOWN stays out by construction: the page is handed counts of what was POSTED (`posted`) and the
account's key, and no cost, no held finding, no agent's name and no ceiling.

A LEAF: it imports `kit`, `fmt`, `language`, `sprite` and `badges`' class words; every figure, sentence and address arrives
as a value, and the notes arrive as `Note`s their own modules built (`console_diary.notes`, `console_scan.problem_note`).
"""
from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional, Sequence

from diffox.comment import badges
from diffox.service import fmt, kit
from diffox.service.language import tx

#: How many cards the notes draw at most (the design's row of four).
NOTES_MOST = 4
#: How many suggestions stand under the question box at most.
CHIPS_MOST = 3


def _dot(tone: str) -> str:
    return f'<i class="hm-dot{" " + tone if tone else ""}" aria-hidden="true"></i>'


# --- the four figures ---------------------------------------------------------------------------------------------------
#
# THE CELLS THE CONSOLE'S PAGES SHARE: İncelemeler and Bulgular draw "İncelenen pull request", "PR'a yazılan bulgu" and
# "Birleşmeden düzeltilen bulgu" too, so each is ONE FUNCTION here that every page calls (`console_reviews`, `console_findings`)
# — a cell drawn twice by hand is the cell that comes to say two things. `href` is the page that explains the figure, on the
# opening page; the pages that ARE that explanation draw the cell with none.


def change(now: int, before: Optional[int], days: int) -> str:
    """The line under a count of the window: how it moved from the equal window before it, as a neutral figure
    ("+5 önceki 30 güne göre") — an amount, in no colour, because more pull requests or more findings is neither good nor
    bad. NOTHING when the window before has no reading (`before` is `None`): a comparison with a time the account was not
    here is no change."""
    if before is None:
        return ""
    against = kit.e(tx("vs the previous {d} days", d=fmt.number(days)))
    if now == before:
        return f"{kit.e(tx('no change'))} {against}"
    return f'<b class="hm-delta">{kit.e(fmt.number(now - before, 0, sign=True))}</b> {against}'


def class_dots(classes: dict) -> str:
    """The classes that have a count, each with its dot and the product's own word for it ("Kritik 6 · Uyarı 35"), in the
    classes' own order (`badges.SEVERITY_WORDS`); `classes` is `{word: count}`. A class nothing was posted in is left out,
    and with none the answer is `""`."""
    parts = [f'<span>{_dot(kit.SEVERITY_TONE[word])}{kit.e(kit.class_word(word))} {kit.e(fmt.number(classes[word]))}</span>'
             for word in badges.SEVERITY_WORDS if word in classes and int(classes[word])]
    return f'<span class="hm-counts">{"".join(parts)}</span>' if parts else ""


def _fixed(fixed: tuple) -> tuple:
    """`(figure, beside, line, reason)` of "fixed before the merge": the share as a whole percent with its two numbers
    beside it and in words under it, or — with no finding of a merged pull request to take a share of — the dash and why."""
    addressed, judged = int(fixed[0]), int(fixed[1])
    if not judged:
        why = tx("No pull request with a finding merged in this period")
        return "—", "", why, why
    if judged == 1:
        line = (tx("the 1 finding on a merged pull request was fixed") if addressed
                else tx("the 1 finding on a merged pull request was not fixed"))
    else:
        line = tx("{a} of the {j} findings on merged pull requests",
                  a=fmt.possessive(addressed, fmt.number(addressed)), j=fmt.number(judged))
    return fmt.share(addressed, judged), f"{fmt.number(addressed)} / {fmt.number(judged)}", line, ""


def reviewed_cell(reviewed: int, before: Optional[int], days: int, *, href: Optional[str] = None) -> str:
    """"İncelenen pull request": the distinct pull requests the window's reviews were of (`metrics.pull_requests_reviewed`)
    and, under it, the change from the window before (`change`)."""
    return kit.metric(tx("Pull requests reviewed"), fmt.number(reviewed), "", sub_html=change(reviewed, before, days),
                      href=href)


def posted_cell(posted: int, classes: dict, *, href: Optional[str] = None, sub_html: Optional[str] = None) -> str:
    """"PR'a yazılan bulgu": the findings posted on pull requests, one per comment (`posted.tally`), and under it the classes
    that have a count (`class_dots`) — or `sub_html`, a page's own line in their place (Bulgular's change from the window
    before)."""
    return kit.metric(tx("Findings written on pull requests"), fmt.number(posted), "",
                      sub_html=class_dots(classes) if sub_html is None else sub_html, href=href)


def fixed_cell(fixed: tuple, *, href: Optional[str] = None) -> str:
    """"Birleşmeden düzeltilen bulgu": `fixed` is `(changed, judged)` over the findings of merged pull requests the merge
    check read (`posted.Tally.fixed`), drawn as the share with its two numbers ("%42 · 11 / 26") and the line that names
    them; with no such finding, the dash and why (`_fixed`)."""
    share, beside, line, why = _fixed(fixed)
    return kit.metric(tx("Findings fixed before the merge"), share, line, beside=beside, figure_sr=why, href=href)


# --- the question box ---------------------------------------------------------------------------------------------------


# --- the notes ----------------------------------------------------------------------------------------------------------


#: A dot's weight when notes of several sources are put in one order: red first, then what wants a hand or a look, then
#: what is only worth knowing, then the neutral ones.
_WEIGHT = {"crit": 0, "attn": 1, "warn": 1, "info": 2, "ok": 3, "": 3}


def ranked(*sources: Sequence, tone: Callable[[Any], str] = lambda note: note.tone) -> list:
    """The notes of every source in one order, the most important first: by the dot's weight (`_WEIGHT`), and at one weight
    in the order the sources were handed in and each source's own order (a stable sort) — so what Özet lists keeps its
    order, and stands before a security problem of the same weight. Cut to the `NOTES_MOST` the page draws.

    ONE ORDER FOR BOTH CONSOLES: the page ranks its `Note`s, and the API its notes by the dot `tone` reads of each
    (`api_home`), so the two list the same notes in the same order."""
    return sorted((note for source in sources for note in source), key=lambda note: _WEIGHT[tone(note)])[:NOTES_MOST]


class Step(NamedTuple):
    """One of the first day's steps as both consoles decide it (`step_list`): its `code` — `add_key`, `open_pull_request`,
    `first_security_check`, `scan_code` or `which_repositories` — and its `state`: `next` (what to do now), `waiting`,
    `running`, `finished`, or `optional` (worth doing, never asked for)."""
    code: str
    state: str


def step_list(*, add_key: bool, waits_for_key: bool, checked: Optional[tuple], checking: bool, scan: bool,
              automatic: Optional[tuple]) -> list:
    """THE FIRST DAY'S STEPS, in order, as `first_steps` words them and the API answers them (`api_home`): the key, where the
    reader must store one before anything runs and may (`add_key`); the pull request, waiting while the account is held for
    its key (`waits_for_key`); the first security check, where the checks read a repository (`checked`, `(done, of)`); the
    code scan, where one can be started (`scan`); and which repositories are reviewed on their own, over the reader's list
    (`automatic`, `(own, of)`)."""
    steps = [Step("add_key", "next")] if add_key else []
    steps.append(Step("open_pull_request", "waiting" if waits_for_key else "next"))
    if checked is not None:
        done, of = int(checked[0]), int(checked[1])
        steps.append(Step("first_security_check", "running" if checking else "finished" if done == of else "waiting"))
    if scan:
        steps.append(Step("scan_code", "optional"))
    if automatic is not None and automatic[1]:
        steps.append(Step("which_repositories", "optional"))
    return steps


# --- the page -----------------------------------------------------------------------------------------------------------
