"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. The address a diary read asks (`Ask`), what the read held (`Read`) and the
periods and health rows it is over, which the API's diary and home read. The paragraphs below were written for the
pages, and describe what those decisions were made for.

What the repo diary's three pages share (Genel bakış, Zaman çizelgesi, Analiz): the question a request asks, what one page
read to answer it, the addresses between the pages, the kind marks, and the states a page may be in.

THE BASE LEAF. `console_timeline` and `console_insights` import this module and never `console_diary`, which imports them.
It takes `kit`, `fmt`, `language`, `sprite`, `records.search_text` and `diary*`; never `console`, `panel`, `console_reviews`
or `ui`.

`Ask` is the address read once, with every value it could not make sense of dropped and `dropped` set: the page then shows
the whole view and says so in one muted line, never a second notice. `href` is the only place an address between the
diary's pages is built, and writes only what differs from the default, so two asks that mean the same thing share one
address. `Read` holds what one page read; `states` is the one place that says what the diary could not (or has not yet)
read, so the three pages cannot say it three ways.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Optional

from diffox.service import diary, diary_analysis, diary_rules, fmt, kit, records
from diffox.service.diary_access import Repo, Visible
from diffox.service.diary_analysis import Period, ReviewFacts
from diffox.service.diary_views import Coverage, Scope
from diffox.service.language import tx

#: The rules a timeline filter may ask for: the path rules and the three trend items (`diary_analysis.SEVERITY_OF`).
RULES_ASKED = (*diary_rules.RULES, "untested", "hotspot", "critical")

_TEXT_MOST = 500   # the longest `who`, `area`, `path` or `repo` an address may carry; a longer one is not a name


@dataclass(frozen=True)
class Ask:
    """One request's question. Every field has the value that means "not asked"; `dropped` says a value in the address
    was not understood and was left out."""

    days: int
    repo: str = ""
    view: str = ""
    day: Optional[dt.date] = None
    kinds: frozenset = frozenset()
    who: str = ""
    area: str = ""
    q: str = ""
    rule: str = ""
    path: str = ""
    all: bool = False
    page: int = 1
    dropped: bool = False

    @classmethod
    def of(cls, params: Any, *, days: int, view: str) -> "Ask":
        """The question the address asks. `days` and `view` are the console's own resolved values; the rest is read here,
        and what is not a member of its set (an unknown kind or rule, a day that is no date) is dropped, not guessed at."""
        dropped = False

        def text(name: str) -> str:
            return str(params.get(name) or "").replace("\x00", "").strip()[:_TEXT_MOST]

        kinds = set()
        for word in (w.strip() for w in text("kind").split(",")):
            if word in diary.CHANGE_KINDS:
                kinds.add(word)
            elif word:
                dropped = True
        rule = text("rule")
        if rule and rule not in RULES_ASKED:
            rule, dropped = "", True
        day = None
        if text("day"):
            try:
                day = dt.date.fromisoformat(text("day"))
            except ValueError:
                dropped = True
        try:
            page = max(1, int(text("page") or 1))
        except ValueError:
            page = 1
        return cls(days=days, repo=text("repo"), view=view, day=day, kinds=frozenset(kinds), who=text("who"),
                   area=text("area"), q=records.search_text(params.get("q")), rule=rule, path=text("path"),
                   all=text("all") == "1", page=page, dropped=dropped)


# --- what one request read --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Read:
    """What one page read, once. `visible` is `None` when GitHub could not be asked which repositories the viewer
    reaches, and then nothing else was read. A page that reads no period (`cur` is `None`) has said nothing about one."""

    tab: str
    ask: Ask
    now: dt.datetime
    status: str
    visible: Optional[Visible]
    scope: Optional[Scope] = None
    rows: tuple = ()
    cut: bool = False
    offset: int = 0
    cur: Optional[Period] = None
    prev: Optional[Period] = None
    compared: bool = False
    releases: tuple = ()
    facts: Optional[ReviewFacts] = None
    coverage: Optional[Coverage] = None
    missing: tuple = ()
    requested: Optional[Repo] = None  # the repository this request asked the diary to read, when it asked
    # The repository a visit asks the diary to read (`console_diary.suggested`) when this request did not ask for it: the
    # API's reads ask for nothing and name it, so a console asks with a write of its own.
    suggested: Optional[Repo] = None
    cut_repos: tuple = ()
    first_day: Optional[dt.date] = None
    weeks: tuple = ()  # Analiz's Sağlık: the weekly D7 shares (`diary_views.d7_weekly`), read for that view alone


def period_rows(got: Read) -> list:
    """Every row of the current period, automatic ones included; none for a page that read no period."""
    return diary_analysis.within(got.rows, got.cur) if got.cur is not None else []


def _bounded(got: Read, since: Optional[dt.datetime]) -> Optional[dt.datetime]:
    if not got.cut:
        return since
    if not got.rows:
        return None
    oldest = got.rows[-1].occurred_at + dt.timedelta(microseconds=1)
    return oldest if since is None else max(since, oldest)


def lost_before(got: Read) -> Optional[dt.datetime]:
    """Where a CUT read's rows begin, whichever repository they are of: one tick past the oldest row it loaded (`_bounded`'s
    bound, with no start of the diary's to add). `None` for a read that lost nothing. A read of several repositories loses
    its oldest rows wherever they were, so this one moment bounds each of them (`console_diary.by_repository`)."""
    return _bounded(got, None)


def recorded_from(got: Read) -> Optional[dt.datetime]:
    """Where the rows the page has begin: what the diary has recorded from, and, for a cut read (which lost its OLDEST rows), no
    earlier than the oldest row loaded. A week or a day that starts at or before that row could have lost rows that tie with
    it, so the bound is one tick past it (`weekly` leaves a week out, and the timeline a day, when it starts before the bound).
    A backfill still running has no `since` yet, and a cut read then has only that oldest row to bound it by: without it the
    first row's own day would be drawn whole though rows of that day were lost.

    THE TIMELINE'S BOUND, over every repository in scope. The figures that compare or draw weeks take `health_from`."""
    return _bounded(got, got.coverage.since)


def health_from(got: Read) -> Optional[dt.datetime]:
    """`recorded_from` for the figures that compare with a previous period or draw weekly bars: from the latest start among the
    repositories whose history is READ (`Coverage.read_since`), the one bound `health_rows` is held from. In a single
    repository's scope it is `recorded_from` exactly."""
    return _bounded(got, got.coverage.read_since)


def health_rows(got: Read) -> list:
    """THE ROWS EVERY FIGURE THAT COMPARES WITH A PREVIOUS PERIOD OR DRAWS WEEKLY BARS IS COMPUTED OVER: in the all-repositories
    scope, the rows of the repositories whose history is read (`Coverage.read`, the one owner of that set); in a single
    repository's scope, every row it has. A card's current share, its previous share and its bars all come from this one list."""
    if got.scope is None or got.scope.one is not None or got.coverage is None or got.coverage.read is None:
        return list(got.rows)
    read = set(got.coverage.read)
    return [r for r in got.rows if r.repository_id in read]


def read_is_scope(got: Read) -> bool:
    """Whether the rows `health_rows` returns are every row in scope: a single repository's scope, or an all-repositories scope
    whose repositories are all read. A figure computed over fewer rows than the scope holds must not link to a list of the scope."""
    if got.scope is None or got.scope.one is not None or got.coverage is None or got.coverage.read is None:
        return True
    return set(got.scope.ids) <= set(got.coverage.read)


def nothing_read(got: Read) -> bool:
    """Whether no repository in the all-repositories scope has its history read, so there is nothing for Sağlık to be computed
    over. A single repository's scope never is: it draws what it has (with "previous period not on record")."""
    return (got.scope is not None and got.scope.one is None and got.coverage is not None and bool(got.scope.repos)
            and got.coverage.read is not None and not got.coverage.read)


def unread_in_scope(got: Read) -> bool:
    """Whether the all-repositories scope holds repositories whose history is not read yet (and at least one that is)."""
    return (got.scope is not None and got.scope.one is None and got.coverage is not None and got.coverage.read is not None
            and 0 < len(got.coverage.read) < len(got.scope.covered))


# --- bars -------------------------------------------------------------------------------------------------------------


# --- kinds ------------------------------------------------------------------------------------------------------------


# --- states -----------------------------------------------------------------------------------------------------------


def _line(text: str) -> str:
    return f'<p class="dy-note">{kit.e(text)}</p>'


def reading(got: Read) -> bool:
    """Whether the history of the scope is still being read: this request queued a backfill, or one is queued or running. An
    empty section is then a section of history not read yet, and it says nothing rather than "nothing"."""
    return got.requested is not None or (got.coverage is not None and got.coverage.running)


def cut_words(n: int) -> str:
    """What a page says under a visible list GitHub went on past: how many repositories were read and are shown."""
    return tx("GitHub listed more repositories than we read; the first {n} are shown.", n=fmt.number(n))


def cut(n: int) -> str:
    """`cut_words` as the muted line a page draws above what it shows."""
    return _line(cut_words(n))
