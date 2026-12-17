"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. The diary's read and the decisions Genel bakış made (`read`, `overview`,
`by_repository`, `shipped`, `person`, `see`), which the API's diary and home answer. The paragraphs below were written
for the pages, and describe what those decisions were made for.

The repo diary's pages: Genel bakış (the repository's general-to-specific page, E4), and the frame the other two draw in.

`read` is every database read a diary page makes, scoped to the repositories the viewer's own token reaches
(`diary_views.Scope`); `page` draws the title row, the account's one notice, the states, and the body of the tab.
Genel bakış's body is here; the timeline's and Analiz's are the bodies `console_timeline` and `console_insights` return,
and they return a body only.

EVERY FIGURE IS COMPUTED BY `diary_analysis` OVER ROWS THE VIEWER MAY SEE, AND NAMES ITS DENOMINATOR. A share over nothing
is "—", and a comparison against a period the diary does not hold in full (a running or cut backfill, or the first days of
a 90-day view) is not made: its card says the previous period is not on record, and no trend pill, no "tests fell" item
and no previous bar is drawn. Paint is a class of `console-layout.css`; the drawings set geometry with attributes only.
"""
from __future__ import annotations

import collections
import datetime as dt
from dataclasses import dataclass, replace
from typing import Any, Callable, NamedTuple, Optional

from diffox.service import (console_diary_parts as parts, console_insights, console_timeline, diary, diary_analysis,
                            diary_rules, diary_views)
from diffox.service.console_diary_parts import Ask, Read
from diffox.service.diary_access import Repo
from diffox.service.diary_analysis import Hot, Item, Row, Share, Week

TABS = ("overview", "timeline", "insights")



# --- the read ---------------------------------------------------------------------------------------------------------


def _own(tab: str, ask: Ask) -> Ask:
    """The part of the address `tab` answers. Genel bakış has no filter, search, day, view or page: it reads the period and
    the repository, so every address it draws (a "See" link, a period button, the repository chooser's hidden fields) is built
    from these two alone, and a link lists exactly the rows its item counted. The other tabs answer the whole address."""
    if tab == "overview":
        return Ask(days=ask.days, repo=ask.repo, dropped=ask.dropped)
    if tab == "insights":
        # ANALIZ ANSWERS THE REPOSITORY, THE PERIOD AND THE VIEW: a stray filter in the address is carried by none of its links.
        return Ask(days=ask.days, repo=ask.repo, view=console_insights.current(ask), dropped=ask.dropped)
    return ask


def _rows_of(conn, installation_id: int, scope, ask: Ask, now: dt.datetime) -> tuple:
    """`(rows, cut, offset, cur, prev)` of a page that reads the period: the rows of the longer of two periods and the
    health view's weeks, newest first, and the periods the working zone bounds. Genel bakış and Zaman çizelgesi read it the
    one way, so a "See" link and the timeline it opens count one set of rows."""
    span = max(2 * ask.days, 7 * diary_analysis.HEALTH_WEEKS)
    # A margin of two days each way: the working zone's offset is learned from these rows, and the periods it bounds
    # reach up to a day past `now` and a day before the span.
    rows, cut = diary_views.read_rows(conn, installation_id, scope, since=now - dt.timedelta(days=span + 2),
                                      until=now + dt.timedelta(days=2), most=diary_views.READ_MOST)
    offset = diary_analysis.working_offset(rows)
    cur, prev = diary_analysis.periods(now, ask.days, offset)
    return rows, cut, offset, cur, prev


def suggested(scope, status: str, missing: tuple) -> Optional[Repo]:
    """THE ONE REPOSITORY A VISIT ASKS THE DIARY TO READ, or `None`: the one the view is about — the one chosen, or the only
    one the viewer reaches (for whom "all" and "this one" are one set, and who could otherwise never ask for it) — when the
    diary was never asked to read it (`missing`), its account is `allowed` and GitHub named its default branch. With several,
    "all repositories" asks for none. Today's console asks for it as the page is read; the API's reads only name it."""
    one = scope.one or (scope.repos[0] if len(scope.repos) == 1 else None)
    if one is not None and status == "allowed" and one.default_branch and any(r.id == one.id for r in missing):
        return one
    return None


def _backfill_state(conn, installation_id: int, scope, status: str, request_backfill: Optional[Callable]) -> tuple:
    """`(missing, requested, suggested, coverage)`: the repositories the diary was never asked to read, the repository this
    request asked for (`None` when it asked for none), the one a visit asks for that this request did not (`suggested`'s),
    and how much of the past the diary holds. `request_backfill` `None` asks for nothing: the API's reads.

    The sentence that says a read is queued names `requested` and not `scope.one`, which is none for a viewer whose only
    repository it is."""
    missing = diary_views.missing_backfills(conn, installation_id, scope)
    one = suggested(scope, status, missing)
    requested = None
    if one is not None and request_backfill is not None and request_backfill(
            conn, installation_id=installation_id, repository_id=one.id, repo=one.full_name,
            default_branch=one.default_branch):
        requested, one = one, None
        missing = diary_views.missing_backfills(conn, installation_id, scope)
    return missing, requested, one, diary_views.coverage(conn, installation_id, scope)


def read(conn, *, installation_id: int, tab: str, ask: Ask, visible, status: str, now: dt.datetime,
         request_backfill: Optional[Callable]) -> Read:
    """What `tab` draws, read once on `conn`. `visible` is `diary_access.visible_repositories`' answer: `None` (the list
    could not be read) reads nothing at all.

    A repository the diary was never asked to read is asked for here, once, through `request_backfill` (`suggested` says
    which); "all repositories" never asks. `None` asks for nothing and leaves the repository in `Read.suggested`: the API's
    reads, which never write. Reads exactly what the tab draws."""
    ask = _own(tab, ask)
    if visible is None:
        return Read(tab=tab, ask=ask, now=now, status=status, visible=None)
    scope = diary_views.scope_of(visible, ask.repo)
    # THE ASK NAMES WHAT THE SCOPE FOUND AND NOTHING MORE: a repository that is not among the viewer's is dropped here, so
    # no address, form field or sentence downstream can echo it (an unknown name and an invisible one look alike).
    ask = replace(ask, repo=scope.one.full_name if scope.one is not None else "")
    if tab not in TABS:
        return Read(tab=tab, ask=ask, now=now, status=status, visible=visible, scope=scope)
    rows, cut, offset, cur, prev = _rows_of(conn, installation_id, scope, ask, now)
    missing, requested, offered, coverage = _backfill_state(conn, installation_id, scope, status, request_backfill)
    cut_repos = diary_views.cut_backfills(conn, installation_id, scope)
    if tab == "insights":
        return _insights_read(conn, installation_id, ask, scope=scope, visible=visible, status=status, now=now, rows=rows,
                              cut=cut, offset=offset, cur=cur, missing=missing, requested=requested, suggested=offered,
                              coverage=coverage, cut_repos=cut_repos)
    if tab == "timeline":
        return _timeline_read(conn, installation_id, ask, scope=scope, visible=visible, status=status, now=now, rows=rows,
                              cut=cut, offset=offset, missing=missing, requested=requested, suggested=offered,
                              coverage=coverage, cut_repos=cut_repos)
    # A cut read lost its OLDEST rows, which are the previous period's: it compares only if what was loaded still reaches back
    # PAST where the previous period starts. Strictly: periods are `[start, end)`, so a row exactly at `prev.start` belongs to
    # the previous period, and a lost row could tie with it.
    reaches = not cut or (bool(rows) and rows[-1].occurred_at < prev.start)
    # THE COMPARISON IS OVER THE REPOSITORIES WHOSE HISTORY IS READ (`Coverage.read_since`, which is `since` in a single
    # repository's scope): the shares, their previous period and the bars of Sağlık all come from that one set.
    compared = coverage.read_since is not None and prev.start >= coverage.read_since and reaches
    facts = diary_views.review_facts(conn, installation_id, scope, cur=cur, prev=prev if compared else None,
                                     counted=diary_views.read_basis(scope, coverage))
    releases = diary_views.read_releases(conn, installation_id, scope, since=cur.start, until=cur.end)
    return Read(tab=tab, ask=ask, now=now, status=status, visible=visible, scope=scope, rows=tuple(rows), cut=cut,
                offset=offset, cur=cur, prev=prev, compared=compared, releases=tuple(releases), facts=facts,
                coverage=coverage, missing=tuple(missing), requested=requested, suggested=offered, cut_repos=cut_repos)


# --- Analiz: the read ---------------------------------------------------------------------------------------------------


def _insights_read(conn, installation_id: int, ask: Ask, *, scope, visible, status: str, now: dt.datetime, rows: list,
                   cut: bool, offset: int, cur, missing: tuple, requested: Optional[Repo], suggested: Optional[Repo], coverage,
                   cut_repos: tuple) -> Read:
    """Analiz's read: the rows of the period and of the thirteen weeks (`_rows_of`), and, for Sağlık alone, the weekly shares of
    the third measure. NO COMPARISON WITH THE PREVIOUS PERIOD is drawn on this page, so none is made (`compared` stays False).

    `first_day` is the first day of the period the read reached, as the timeline's (`_first_day`): the daily chart draws no
    day before it. The weekly bars are bounded by `parts.health_from`, which for a cut read is the oldest row loaded, and are
    over the repositories whose history is read (`diary_views.read_basis`)."""
    got = Read(tab="insights", ask=ask, now=now, status=status, visible=visible, scope=scope, rows=tuple(rows), cut=cut,
               offset=offset, cur=cur, coverage=coverage, missing=tuple(missing), requested=requested, suggested=suggested,
               cut_repos=cut_repos)
    got = replace(got, first_day=_first_day(got))
    if ask.view != "health":
        return got
    weeks = diary_views.d7_weekly(conn, installation_id, diary_views.read_basis(scope, coverage) or scope, now=now,
                                  offset=offset, covered=parts.health_from(got))
    return replace(got, weeks=tuple(weeks))


# --- Zaman çizelgesi: the read ----------------------------------------------------------------------------------------


def _first_day(got: Read) -> Optional[dt.date]:
    """The first local day the timeline draws, or `None` when it draws none. A DAY THE READ DID NOT REACH IS NOT DRAWN, as
    a week it did not reach has no bar: the diary holds nothing before `parts.recorded_from` (the backfill's start, and for
    a cut read the oldest row it loaded), so a day that starts before that is left out, not drawn empty. Where the diary has
    no such bound (a repository still unread) the first row says where it begins."""
    last = diary_analysis.day_of(got.cur.end - dt.timedelta(microseconds=1), got.offset)
    first = last - dt.timedelta(days=got.cur.days - 1)
    bound = parts.recorded_from(got)
    if bound is None:
        held = [diary_analysis.day_of(r.occurred_at, got.offset) for r in got.rows if got.cur.start <= r.occurred_at < got.cur.end]
        if not held:
            return None
        return max(first, min(held))
    day = diary_analysis.day_of(bound, got.offset)
    starts = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc) - dt.timedelta(minutes=got.offset)
    day = day if starts >= bound else day + dt.timedelta(days=1)
    first = max(first, day)
    return first if first <= last else None


def _known(got: Read) -> Ask:
    """The ask with every value the rows do not hold dropped, `dropped` set: an account, area or day nothing in the viewer's
    rows has, a hotspot without a file, a file no row touched. They look alike whether the thing exists out of the viewer's
    sight or nowhere, and the page then shows the whole view and says so in one muted line."""
    ask, rows = got.ask, [r for r in got.rows if got.cur.start <= r.occurred_at < got.cur.end]
    dropped = ask.dropped
    if ask.who and not any(diary_analysis.fold(diary_analysis.who(r)) == diary_analysis.fold(ask.who) for r in rows):
        ask, dropped = replace(ask, who=""), True
    if ask.area and not any(ask.area in (r.areas or ()) for r in rows):
        ask, dropped = replace(ask, area=""), True
    if ask.rule == "hotspot" and not any(diary_analysis.touches(r, ask.path) for r in rows):
        ask, dropped = replace(ask, rule="", path=""), True
    if ask.day is not None:
        last = diary_analysis.day_of(got.cur.end - dt.timedelta(microseconds=1), got.offset)
        if got.first_day is None or not got.first_day <= ask.day <= last:
            ask, dropped = replace(ask, day=None), True
    return replace(ask, dropped=dropped)


def _timeline_read(conn, installation_id: int, ask: Ask, *, scope, visible, status: str, now: dt.datetime, rows: list,
                   cut: bool, offset: int, missing: tuple, requested: Optional[Repo], suggested: Optional[Repo], coverage,
                   cut_repos: tuple) -> Read:
    """Zaman çizelgesi's read: the rows of the span (`diary.BACKFILL_DAYS` days, whole days of the working zone), the
    releases in it, and, when the address asks for the critical findings, the changes they were made on."""
    span = diary_analysis.periods(now, diary.BACKFILL_DAYS, offset)[0]
    got = Read(tab="timeline", ask=ask, now=now, status=status, visible=visible, scope=scope, rows=tuple(rows), cut=cut,
               offset=offset, cur=span, releases=tuple(diary_views.read_releases(conn, installation_id, scope,
                                                                                 since=span.start, until=span.end)),
               coverage=coverage, missing=tuple(missing), requested=requested, suggested=suggested, cut_repos=cut_repos)
    got = replace(got, first_day=_first_day(got))
    got = replace(got, ask=_known(got))
    if not console_timeline.narrowed(got.ask):
        return got
    # A FILTER LISTS WHAT ITS LINK COUNTED, and Genel bakış and Analiz count every row they loaded in the period: so the days the
    # timeline draws reach back to the oldest such row, even past where the diary says it began (a day a filtered row is on is
    # not empty).
    window = diary_analysis.periods(now, got.ask.days, offset)[0]
    held = [diary_analysis.day_of(r.occurred_at, offset) for r in rows if window.start <= r.occurred_at < window.end]
    if held and (got.first_day is None or min(held) < got.first_day):
        got = replace(got, first_day=min(held))
    if got.ask.rule != "critical":
        return got
    return critical_evidence(conn, installation_id, got)


def critical_evidence(conn, installation_id: int, got: Read) -> Read:
    """A timeline read with THE CRITICAL ITEM'S EVIDENCE: the changes the critical findings were made on, read over the period
    the item looked at (the address's `days`), exactly as Genel bakış reads it. Today's page reads it when its address asks
    `rule=critical`; the API reads it for every timeline, because each dot of its answer says whether it is one
    (`api_diary.attention`). ONE READING for both."""
    window = diary_analysis.periods(got.now, got.ask.days, got.offset)[0]
    return replace(got, facts=diary_views.review_facts(conn, installation_id, got.scope, cur=window, prev=None))


# --- the page ---------------------------------------------------------------------------------------------------------


# --- Genel bakış: pieces ----------------------------------------------------------------------------------------------


def _human(rows) -> list:
    return [r for r in rows if not diary_analysis.automatic(r)]


#: An attention item's dot on the opening page by its severity: the page draws it, and the API answers it to rank notes alike.
TONE = {"security": "crit", "attention": "warn", "quality": "warn", "advice": "info", "info": ""}


class See(NamedTuple):
    """Where an item's "See" leads: the timeline filtered to exactly the item's evidence (`rule`, with `path` for a hotspot and
    `days` for a path rule, which looks at the last `diary_analysis.LAST_DAYS` days whatever the period), or the one change
    `change` names (`diary_analysis.Row`)."""
    rule: str = ""
    path: str = ""
    days: Optional[int] = None
    change: Any = None


def see(item: Item, got: Read) -> Optional[See]:
    """THE ONE DECISION OF WHERE "SEE" LEADS, which Özet's row, the opening page's note and the API word alike, or `None`
    where no list holds exactly what the item counted: "tests fell" counts the READ repositories and the timeline lists
    every row in scope, so with one unread the list would hold more rows than the item counted."""
    if item.rule in diary_rules.RULES:
        return See(rule=item.rule, days=diary_analysis.LAST_DAYS)
    if item.rule == "untested":
        return See(rule="untested") if parts.read_is_scope(got) else None
    if item.rule == "hotspot":
        return See(rule="hotspot", path=item.files[0])
    if len(item.evidence) == 1:
        return See(change=item.evidence[0])
    return See(rule="critical")


def attention_items(got: Read) -> list:
    cur, prev = diary_analysis.within(got.rows, got.cur), diary_analysis.within(got.rows, got.prev)
    last7 = diary_analysis.last_days(got.rows, got.now, diary_analysis.LAST_DAYS, got.offset)
    # The one comparison between two periods ("tests fell") reads the repositories whose history is read; every other item
    # reads every row in scope.
    basis = parts.health_rows(got)
    tested = (diary_analysis.within(basis, got.cur), diary_analysis.within(basis, got.prev))
    return diary_analysis.attention(cur, prev, last7, got.facts, compared=got.compared, tested=tested)


# --- Genel bakış: what it decides ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Health:
    """Sağlık's figures on Genel bakış, over `parts.health_rows` (the repositories whose history is read, in the
    all-repositories scope). A `*_prev` is `None` where the previous period is not on record (`Read.compared`), never a
    share over nothing; `warnings` is `None` under `diary_analysis.JUDGED_FLOOR` judged findings, where no figure is drawn."""
    fix: Share
    fix_prev: Optional[Share]
    weeks: tuple[Week, ...]   # the fix share's weekly bars, oldest first
    tests: Share
    tests_prev: Optional[Share]
    warnings: Optional[Share]
    warnings_prev: Optional[Share]


@dataclass(frozen=True)
class Deeper:
    """"Daha derine in"'s four cards: the period's records (automatic changes included), and over the changes people made the
    accounts, the busiest one (`diary_analysis.who`'s word, `—` for nobody), the two busiest areas and the busiest day."""
    records: int
    accounts: int
    busiest_login: Optional[str]
    top_areas: tuple[str, ...]
    busiest_day: Optional[tuple[dt.date, int]]


@dataclass(frozen=True)
class Overview:
    """WHAT GENEL BAKIŞ DECIDES, read once from a `Read`, which the page words and the API answers (`api_diary`): the
    period's rows and the ones people made, the items that ask for an eye and how many ask for a hand, the highlighted
    changes, Sağlık (`None` where no repository's history is read), the risky files and the four cards below them."""
    rows: tuple[Row, ...]
    human: tuple[Row, ...]
    items: tuple[Item, ...]
    needs: int
    highlights: tuple[Row, ...]
    health: Optional[Health]
    hots: tuple[Hot, ...]
    deeper: Deeper


def _health_of(got: Read) -> Optional[Health]:
    if parts.nothing_read(got):
        return None
    basis = parts.health_rows(got)
    cur, prev = diary_analysis.within(basis, got.cur), diary_analysis.within(basis, got.prev)
    facts = got.facts
    warned = facts.judged >= diary_analysis.JUDGED_FLOOR
    return Health(
        fix=diary_analysis.fix_share(cur), fix_prev=diary_analysis.fix_share(prev) if got.compared else None,
        weeks=tuple(diary_analysis.weekly(basis, got.now, got.offset, covered=parts.health_from(got))),
        tests=diary_analysis.test_share(cur), tests_prev=diary_analysis.test_share(prev) if got.compared else None,
        warnings=Share(facts.addressed, facts.judged) if warned else None,
        warnings_prev=(Share(facts.addressed_prev, facts.judged_prev)
                       if warned and facts.judged_prev is not None else None))


def _deeper_of(human: list, rows: list, offset: int) -> Deeper:
    people = collections.Counter(diary_analysis.who(r) for r in human)
    areas = collections.Counter(a for r in human for a in (r.areas or ()))
    return Deeper(records=len(rows), accounts=len(people),
                  busiest_login=people.most_common(1)[0][0] if people else None,
                  top_areas=tuple(a for a, _n in areas.most_common(2)),
                  busiest_day=diary_analysis.busiest_day(human, offset))


def overview(got: Read) -> Overview:
    """Genel bakış's decisions over a `Read` of the overview tab."""
    rows = diary_analysis.within(got.rows, got.cur)
    items = attention_items(got)
    human = _human(rows)
    return Overview(rows=tuple(rows), human=tuple(human), items=tuple(items),
                    needs=len(diary_analysis.needs_hand(items)), highlights=tuple(diary_analysis.highlights(rows)),
                    health=_health_of(got), hots=tuple(diary_analysis.hotspots(rows, diary_analysis.RISKY_SHOWN)),
                    deeper=_deeper_of(human, rows, got.offset))


# --- Depolar: each repository of a read of several, by itself --------------------------------------------------------


@dataclass(frozen=True)
class OfOne:
    """ONE REPOSITORY OF A READ OF SEVERAL, SAID AS ITS OWN SCOPE'S GENEL BAKIŞ SAYS IT: the period's rows (automatic ones
    included) and the ones people made, the shares `_health_of` computes over them, the accounts `_deeper_of` counts and the
    period's releases, newest first. `previous` is how many changes the period before held, `None` where the diary does not
    hold that period OF THIS REPOSITORY (its history is unread, begins later, or the read lost rows that old): never a count
    of a partial period. `read_since` is where its history is read from, `None` while it is not. `first_day` is the first day
    of the period the diary holds of it (`_first_day`'s rule, asked of this repository alone), `None` where it holds none."""
    repo: Repo
    rows: tuple[Row, ...]
    human: tuple[Row, ...]
    previous: Optional[int]
    fix: Share
    tests: Share
    accounts: int
    releases: tuple
    read_since: Optional[dt.datetime]
    first_day: Optional[dt.date]


class Repositories(NamedTuple):
    """`by_repository`'s answer: the repositories that have something to say, busiest first; how many in scope have nothing
    (`quiet`), `None` where the read stopped at its bound and so cannot say which have nothing; and the changes of the
    previous period over the whole scope, `None` unless the diary holds that period of EVERY repository in it."""
    listed: tuple
    quiet: Optional[int]
    previous: Optional[int]


def _starts(got: Read) -> dict:
    """Where each read repository of the read begins, by its id. IT MUST HAVE BEEN MEASURED: a `Coverage` built without it
    (`starts` is `None`) is not one in which no repository is read, and read as that every repository would be answered as
    unread with no sign that nobody looked. `diary_views.coverage` always measures it; anything else is
    refused here, loudly."""
    if got.coverage.starts is None:
        raise ValueError("this read needs a Coverage that measured where each read repository begins (`starts`)")
    return dict(got.coverage.starts)


def _held_from(got: Read, rows: list, start: Optional[dt.datetime], lost: Optional[dt.datetime]) -> Optional[dt.date]:
    """The first day of the period the diary holds of ONE repository of a read of several, `None` where it holds none:
    `_first_day` asked of that repository alone, under EACH bound that applies to it, and the latest of the answers.

    Its own bound is its start where its history is read, and nothing where it is not: an unread repository begins at the
    first change the diary holds of it (`_first_day`'s rule for a diary with no bound), and a day before that is not a day
    with none. The read's bound is where a cut read stopped (`lost`), which bounds every repository alike. BOTH APPLY TO AN
    UNREAD REPOSITORY OF A CUT READ: taking the cut alone drew every day between the cut and its first change as a day with
    no change, where its own answer says the diary holds nothing. A bound that leaves no day is `None`."""
    alone = replace(got, rows=tuple(rows), cut=False)
    firsts = [_first_day(replace(alone, coverage=got.coverage._replace(since=bound)))
              for bound in (start, *(() if lost is None else (lost,)))]
    return None if any(first is None for first in firsts) else max(firsts)


def by_repository(got: Read) -> Repositories:
    """EVERY REPOSITORY IN SCOPE BY ITSELF, FROM THE ONE READ OF THEM ALL (an overview `Read`). A repository is listed when the
    diary holds a change of it in the period or the one before, or a release in the period; the rest are counted (`quiet`),
    so a reader of a thousand repositories is not handed a thousand empty rows.

    EACH FIGURE IS MADE AS THAT REPOSITORY'S OWN SCOPE MAKES IT, by the same functions over that repository's rows: a
    comparison is made where `read` would make it for that repository alone (its own start, `Coverage.starts`, and never the
    scope's latest), and a day is drawn from where `_first_day` would begin for it.

    ONE ZONE FOR EVERY ROW: the periods and the days are the READ's (`got.cur`, `got.offset`, the working zone learned over
    every row in scope), so the rows stand on one calendar and add up to the scope's own count. A repository asked alone
    learns its zone from its own rows; where that is another zone its own answer draws other midnights, and says so
    (`window.utc_offset_minutes`), as this one says its own.

    A READ THAT STOPPED AT ITS BOUND KNOWS LESS, and says less. It loses its oldest rows whichever repository they were of:
    that moment (`parts.lost_before`) bounds every repository's days, none compares unless the read still reaches past the
    previous period's start, and `quiet` is `None` — a repository with no row loaded may be one whose rows were the ones
    lost, so nobody counted the ones with nothing. It is then listed by nothing either, and the answer's
    frame says the read was cut."""
    starts = _starts(got)
    lost = parts.lost_before(got)
    reaches = not got.cut or (bool(got.rows) and got.rows[-1].occurred_at < got.prev.start)
    held: dict = collections.defaultdict(list)
    for row in got.rows:
        held[row.repository_id].append(row)
    released: dict = collections.defaultdict(list)
    for release in got.releases:
        released[release.repository_id].append(release)
    listed, quiet = [], 0
    for repo in got.scope.covered:
        rows = held.get(repo.id, [])
        cur, prev = diary_analysis.within(rows, got.cur), diary_analysis.within(rows, got.prev)
        if not (cur or prev or released.get(repo.id)):
            quiet += 1
            continue
        start = starts.get(repo.id)
        human = _human(cur)
        listed.append(OfOne(
            repo=repo, rows=tuple(cur), human=tuple(human),
            previous=len(prev) if start is not None and got.prev.start >= start and reaches else None,
            fix=diary_analysis.fix_share(cur), tests=diary_analysis.test_share(cur),
            accounts=len({diary_analysis.who(r) for r in human}), releases=tuple(released.get(repo.id, ())),
            read_since=start, first_day=_held_from(got, rows, start, lost)))
    listed.sort(key=lambda of: (-len(of.rows), of.repo.full_name.casefold(), of.repo.id))
    whole = got.coverage.since is not None and got.prev.start >= got.coverage.since and reaches
    return Repositories(tuple(listed), None if got.cut else quiet,
                        len(diary_analysis.within(got.rows, got.prev)) if whole else None)


# --- Ne çıktı: one repository's changes by the release that carried them out -------------------------------------------


@dataclass(frozen=True)
class Shipped:
    """ONE RELEASE OF THE REPOSITORY AND THE PERIOD'S CHANGES IT CARRIED OUT, newest first, automatic ones included.

    `whole` says whether those are EVERY change the release carried: the diary holds the whole stretch back to the release
    before it. It is `False` for the oldest release of the period (the one before it is outside the period, so the changes
    it carried from before the period are not among `rows`), and for one whose stretch begins before the diary holds the
    repository's changes. A count that is not whole is "of this period", and never the release's size."""
    release: Any
    rows: tuple[Row, ...]
    whole: bool


class Shipping(NamedTuple):
    """`shipped`'s answer: the period's releases of the repository, newest first, each with what it carried; and the period's
    changes no release has carried yet (`waiting`), newest first."""
    releases: tuple
    waiting: tuple


def shipped(got: Read) -> Shipping:
    """THE PERIOD'S CHANGES OF ONE REPOSITORY BY THE RELEASE THAT CARRIED EACH OUT (an overview `Read` of that repository).

    ONE RULE, `diary_views.release_of`'s: a change is carried by THE FIRST RELEASE AT OR AFTER ITS TIME, releases taken in
    the order of their time and then of their id. `got.releases` are the period's, newest first in exactly that order
    (`diary_views.read_releases`), so walking them oldest first and taking the first at or after the change is that rule;
    and every release at or after a change of the period is itself in the period (it is not after now), so no release this
    read did not load could have carried one of these rows. A change no release is at or after is `waiting`."""
    if got.scope.one is None:
        raise ValueError("shipped is asked of one repository")
    oldest_first = tuple(reversed(got.releases))
    rows = diary_analysis.within(got.rows, got.cur)
    carried: list = [[] for _release in oldest_first]
    waiting = []
    for row in rows:
        at = next((i for i, release in enumerate(oldest_first) if release.released_at >= row.occurred_at), None)
        (waiting if at is None else carried[at]).append(row)
    # FROM WHEN THE DIARY HOLDS EVERY CHANGE OF THE REPOSITORY, as far as this read knows: its history's start where that is
    # read, else the oldest change it holds of it; and never before where a cut read stopped. `None`: it holds none.
    start = _starts(got).get(got.scope.one.id)
    held = start if start is not None else (got.rows[-1].occurred_at if got.rows else None)
    lost = parts.lost_before(got)
    if held is not None and lost is not None:
        held = max(held, lost)
    out = [Shipped(release, tuple(carried[i]),
                   whole=i > 0 and held is not None and oldest_first[i - 1].released_at >= held)
           for i, release in enumerate(oldest_first)]
    return Shipping(tuple(reversed(out)), tuple(waiting))


# --- Kişi: one account's changes of the period ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OfPerson:
    """ONE ACCOUNT'S CHANGES OF THE PERIOD, newest first, as the read holds them: the login as its newest change spells it,
    the changes, how many the period before held (`None` where the read does not compare, `Read.compared`: never a count of
    a partial period), and the repositories they are in, busiest first, each with its rows and the first day of the period
    the diary holds OF THAT REPOSITORY (`_held_from`: a day before it is not a day the account made no change on)."""
    login: str
    rows: tuple[Row, ...]
    previous: Optional[int]
    by_repository: tuple


def person(got: Read, login: str) -> Optional[OfPerson]:
    """The changes the account `login` made, of an overview `Read`; `None` where the read holds no change of that account at
    all (in the period, the one before, or the weeks it loaded for Sağlık), which is the answer an account nobody ever was
    gets. AN ACCOUNT IS ITS GITHUB LOGIN, compared as GitHub compares logins, without case: a change that names its author
    only by a name is nobody's page. Automatic changes are not a person's (`diary_analysis.automatic`)."""
    asked = login.casefold()
    mine = [r for r in got.rows if (r.author_login or "").casefold() == asked and not diary_analysis.automatic(r)]
    if not mine:
        return None
    cur = diary_analysis.within(mine, got.cur)
    starts, lost = _starts(got), parts.lost_before(got)
    held: dict = collections.defaultdict(list)
    for row in got.rows:
        held[row.repository_id].append(row)
    by_repository = []
    for repo in got.scope.covered:
        rows = tuple(r for r in cur if r.repository_id == repo.id)
        if rows:
            by_repository.append((repo, rows, _held_from(got, held[repo.id], starts.get(repo.id), lost)))
    by_repository.sort(key=lambda one: (-len(one[1]), one[0].full_name.casefold(), one[0].id))
    return OfPerson(login=mine[0].author_login, rows=tuple(cur),
                    previous=len(diary_analysis.within(mine, got.prev)) if got.compared else None,
                    by_repository=tuple(by_repository))


def noted_items(got: Read) -> list:
    """The items the opening page's notes list (`attention_items`), or none for a read that holds no period — a list GitHub
    did not give, or one that holds no repository: the page says which in a card of its own, and nothing is asked of rows
    that were never read. The page words them (`notes`) and the API answers them (`api_home`)."""
    if got.visible is None or not got.visible.repos or got.cur is None:
        return []
    return attention_items(got)
