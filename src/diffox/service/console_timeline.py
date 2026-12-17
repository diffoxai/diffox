"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. The timeline's filters, its rows and its release groups, which the API's
diary answers. The paragraphs below were written for the pages, and describe what those decisions were made for.

Zaman çizelgesi, the repo diary's records page (repo diary P3, spec §6.3): a horizontal timeline that works without a script.

A BODY ONLY. `console_diary.page` draws the title row, the account's one notice and the states; this module returns what
sits below them. It imports `console_diary_parts`, the leaf the three pages share, and never `console_diary`.

ONE FILTERED LIST FEEDS EVERYTHING. `filtered` runs `diary_analysis.matches` once over the rows of the period the address
names (`days`) among the days the timeline draws, and that list is the count in the corner, the dots in every lane, the
release notes, and the rows below (the selected day's, or all of them under `all=1`: every record of the period). The period
is the address's with or without a filter, so Genel bakış's Zaman çizelgesi card, the lede and the list count one set. A
"See" link on Genel bakış carries a `rule`, and a rule limits the list to non-automatic rows, so it lists exactly the rows
its item counted.

WITHOUT A SCRIPT the timeline is server-rendered SVG inside a native horizontal scroll: the scroller is `dir="rtl"` around an
`dir="ltr"` drawing, which makes a browser open it scrolled to its end, today. Every dot is a link to its change, every day
label a link to that day, and `#tl-d<date>` brings a day into view. `TIMELINE_SCRIPT` only adds a drag, a week back and
forward, and a way back to today; `COPY_SCRIPT` only adds the button that copies the release notes.

PAINT IS A CLASS OF `console-layout.css`. The drawing sets geometry with attributes and nothing else.

THE CHANGE PAGE IS HERE TOO (`change_page`, Değişiklik): every dot and every row links to it, and it is the timeline's own
detail, as the review page is İncelemeler's. Unlike the three tabs' bodies it is a whole page (its own title row), and it is
handed only what the viewer may read: the route in `console.py` reads the review's findings, wraps them and keeps the ones
that reached the pull request, because this module may not import `panel` or `console_reviews`. A finding kept off the pull
request, and the text kept for it, is never an argument of `change_page`.
"""
from __future__ import annotations

import datetime as dt
import urllib.parse

from diffox.service import diary_analysis
from diffox.service.console_diary_parts import Ask, Read
from diffox.service.diary_analysis import Filters, Row


# --- the filtered list ------------------------------------------------------------------------------------------------


def last_day(got: Read) -> dt.date:
    """Today, in the working zone: the last day the timeline draws."""
    return diary_analysis.day_of(got.cur.end - dt.timedelta(microseconds=1), got.offset)


def filters_of(ask: Ask, facts) -> Filters:
    """The address's filters as `matches` takes them. `critical` are the changes the critical findings were made on, read
    over the period the address names (`console_diary.read`); no other rule reads them."""
    critical = frozenset(map(diary_analysis.change_key, facts.critical)) if facts is not None else frozenset()
    return Filters(kinds=ask.kinds, who=ask.who, area=ask.area, q=ask.q, rule=ask.rule, path=ask.path, critical=critical)


def drawn_rows(got: Read) -> list:
    """The rows of the days the timeline draws, newest first: from the first day the read reached to today."""
    if got.first_day is None or got.cur is None:
        return []
    last = last_day(got)
    return [r for r in got.rows if got.first_day <= diary_analysis.day_of(r.occurred_at, got.offset) <= last]


def narrowed(ask: Ask) -> bool:
    """Whether the address filters at all: any of the six. Only a filtered address reaches the days before the diary began,
    for the rows its link counted (`console_diary._timeline_read`); the period a list covers is the address's either way."""
    return bool(ask.kinds or ask.who or ask.area or ask.q or ask.rule or ask.path)


def filtered(got: Read, ask: Ask) -> list:
    """THE LIST: the drawn rows of the period the address names (`days`) that pass `matches`, newest first. THE PERIOD IS THE
    ADDRESS'S WITH OR WITHOUT A FILTER, because the link that sent the reader here (Genel bakış's "See" or its Zaman çizelgesi
    card, Kişiler, Alanlar) counted that period's rows and no others, and the lede says that period: a count, its link and the
    list under it are one set. The drawing still scrolls over the whole span, and a day outside the period is empty."""
    window = diary_analysis.periods(got.now, ask.days, got.offset)[0]
    rows = diary_analysis.within(drawn_rows(got), window)
    f = filters_of(ask, got.facts)
    return [r for r in rows if diary_analysis.matches(r, f)]


def selected_day(got: Read, ask: Ask, rows: list) -> dt.date:
    """The day whose rows are listed under the timeline: the one asked for, else the newest day with a filtered row, else today."""
    last = last_day(got)
    if ask.day is not None and got.first_day is not None and got.first_day <= ask.day <= last:
        return ask.day
    days = [diary_analysis.day_of(r.occurred_at, got.offset) for r in rows]
    return max(days) if days else last


# --- the drawing ------------------------------------------------------------------------------------------------------


# --- the release notes ------------------------------------------------------------------------------------------------


#: Release notes' three sections, in their order: the features, the fixes, and the rest (documentation, the other kinds and
#: what is not classified yet).
NOTE_SECTIONS = ("feat", "fix", "rest")


def release_groups(rows: list) -> dict:
    """`{section: rows}` of release notes (`NOTE_SECTIONS`), each newest first as `rows` are: the non-automatic rows by kind.
    THE ONE GROUPING both consoles word; the API answers it (`api_diary`)."""
    groups: dict = {key: [] for key in NOTE_SECTIONS}
    for r in rows:
        if diary_analysis.automatic(r):
            continue
        groups[r.change_kind if r.change_kind in ("feat", "fix") else "rest"].append(r)
    return groups


# --- the page ---------------------------------------------------------------------------------------------------------


# --- Değişiklik: one change -------------------------------------------------------------------------------------------


def github_href(row: Row) -> str:
    """Where the change is on GitHub: its pull request, or, for a commit, the commit itself."""
    repo = f"https://github.com/{urllib.parse.quote(row.repo, safe='/')}"
    return f"{repo}/pull/{row.pr_number}" if row.kind == "pr" and row.pr_number is not None else f"{repo}/commit/{row.sha}"
