"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. Analiz's views and the figures each one reads (`health_weeks`, `risky`,
`accounts`, `daily`, `where_changed`), which the API's diary answers. The paragraphs below were written for the pages,
and describe what those decisions were made for.

Analiz, the repo diary's analyses page (repo diary P3, spec §6.5): Sağlık, Riskli dosyalar, Kişiler, Alanlar, Saatler.

A BODY ONLY. `console_diary.page` draws the title row, the account's one notice and the states; this module returns the row of
views and the one view the address asks for. It imports `console_diary_parts`, the leaf the three pages share, and never
`console_diary`.

ONE VIEW, ONE SUBJECT. Each view is wrapped in a class of its own (`in-view in-<key>`) that no other view draws, and the row of
views is a `kit.tabs` of links, each view its own address (`parts.href` keeps the repository and the period and nothing else,
because Analiz answers no filter).

EVERY FIGURE COUNTS NON-AUTOMATIC CHANGES AND NAMES ITS DENOMINATOR ("{n} değişiklik üzerinden"). A share over nothing is "—". A
week the diary does not hold (before `parts.recorded_from`, which for a read cut at its bound is one tick past the oldest row
loaded), or that has nothing to divide, has NO BAR, and a slot whose `<title>` says "kayıt yok": it is never a zero-height bar.
A day of the daily chart the read did not reach is not drawn either. The hours are the WORKING ZONE's (`got.offset`), not UTC.

PAINT IS A CLASS OF `console-layout.css`. The drawings set geometry with attributes and nothing else.
"""
from __future__ import annotations

import datetime as dt
from typing import NamedTuple, Optional, Sequence

from diffox.service import console_diary_parts as parts, diary_analysis
from diffox.service.console_diary_parts import Ask, Read
from diffox.service.diary_analysis import Hot, Person, Share, Stack, Week

#: The five views, the first the default (`console._VIEWS["insights"]`): each with the English word of its tab, which `tabs` says
#: through literal `tx()` calls (the string extractor reads literals).
VIEWS = (("health", "Repository health"), ("files", "Risky files"), ("people", "People"), ("areas", "Areas"),
         ("hours", "Hours"))


def current(ask: Ask) -> str:
    """The view the address asks for; one the page does not have is the first."""
    return ask.view if ask.view in dict(VIEWS) else VIEWS[0][0]


# --- what the figures are over ------------------------------------------------------------------------------------------


def _human(rows: Sequence) -> list:
    return [r for r in rows if not diary_analysis.automatic(r)]


def period_human(got: Read) -> list:
    """The changes people made in the period: what every figure but Sağlık's counts, and the number each one is over."""
    return _human(diary_analysis.within(got.rows, got.cur))


# --- what each view decides ---------------------------------------------------------------------------------------------
#
# ONE DECISION, TWO WORDINGS: the page draws these and the API answers them (`api_diary`), so a figure means one thing in
# both consoles.


class HealthWeeks(NamedTuple):
    """Sağlık's three measures, each over `diary_analysis.HEALTH_WEEKS` weeks, oldest first: the fix share and the share of
    code changes that came with tests over `parts.health_rows` (bounded by `parts.health_from`), and the warnings fixed before
    the merge, `Read.weeks` (`diary_views.d7_weekly`, over the same set) or, where that was not read whole, every week
    without a bar."""
    fix: list
    tests: list
    warnings: list


def health_weeks(got: Read) -> Optional[HealthWeeks]:
    """`None` where no repository's history is read in the all-repositories scope: a chart of no bars is not drawn."""
    if parts.nothing_read(got):
        return None
    bound, basis = parts.health_from(got), parts.health_rows(got)
    fix = diary_analysis.weekly(basis, got.now, got.offset, covered=bound, share=diary_analysis.fix_share)
    tests = diary_analysis.weekly(basis, got.now, got.offset, covered=bound, share=diary_analysis.test_share)
    warnings = list(got.weeks) if len(got.weeks) == diary_analysis.HEALTH_WEEKS else [
        Week(w.start, None) for w in diary_analysis.weekly([], got.now, got.offset, covered=None)]
    return HealthWeeks(fix, tests, warnings)


def pooled(weeks: Sequence[Week]) -> tuple[Share, bool]:
    """`(share, thin)` of one measure: its share over every week that has a bar, and whether a week's share was withheld
    over too few judged findings (so "no bar" means "not enough records" there, not "no records")."""
    drawn = [w.share for w in weeks if w.share is not None and w.share.pct is not None]
    return Share(sum(s.part for s in drawn), sum(s.whole for s in drawn)), any(w.thin for w in weeks)


def risky(got: Read) -> list[Hot]:
    return diary_analysis.hotspots(period_human(got), diary_analysis.RISKY_MOST)


def accounts(got: Read) -> list[Person]:
    return diary_analysis.people(period_human(got))


def daily(got: Read) -> Optional[tuple[list[dt.date], list[Stack]]]:
    """`(days, stacks)` of who merged what each day: the days from `got.first_day` (a day the read did not reach is not
    drawn) and each account's stack over exactly those days, busiest first, the accounts past the busiest few folded into one
    whose `who` is `None`. `None` where no day is drawn or none of them holds a change."""
    if got.first_day is None:
        return None
    days = diary_analysis.days_in(got.cur, got.offset)
    first = days.index(got.first_day) if got.first_day in days else 0
    stacks = [Stack(s.who, s.by_day[first:]) for s in diary_analysis.daily_by_account(got.rows, got.cur, got.offset)]
    if not any(any(s.by_day) for s in stacks):
        return None
    return days[first:], stacks


def where_changed(got: Read) -> tuple[list, list]:
    """`(areas, files)` the changes people made touched most, each `(name, changes)`."""
    human = period_human(got)
    return diary_analysis.areas(human), diary_analysis.files(human)


def when(got: Read) -> list[list[int]]:
    """The changes people made by weekday (Monday first) and hour of the working zone."""
    return diary_analysis.hours(period_human(got), got.offset)


# --- Sağlık -------------------------------------------------------------------------------------------------------------


# --- Riskli dosyalar ----------------------------------------------------------------------------------------------------


# --- Kişiler ------------------------------------------------------------------------------------------------------------


# --- Alanlar ------------------------------------------------------------------------------------------------------------


# --- Saatler ------------------------------------------------------------------------------------------------------------


# --- the page -----------------------------------------------------------------------------------------------------------
