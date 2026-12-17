"""An account's repository diary through the API (2026-12-08, the sixth slice), under `/installations/{installation_id}`:
`GET …/diary/summary`, Genel bakış; `GET …/diary/repositories`, that page's figures repository by repository (2026-12-10,
for the new console's Depolar); `GET …/diary/shipped`, one repository's changes by the release that carried them out
(2026-12-10, for its "Ne çıktı"); `GET …/diary/people/{login}`, one account's own page, for whoever manages the account and
for the person themself (2026-12-10); `GET …/diary/insights/{view}`, Analiz's five views; `GET …/diary/timeline`, Zaman
çizelgesi, and `GET …/diary/release-notes` over its filters; and `GET …/changes/{sha}`, one change. All read, and NONE STARTS
ANYTHING. The one write is `POST …/repositories/{repository_id}/diary-backfill`, which asks the diary to read a repository's
history.

A READ NEVER ASKS THE DIARY TO READ A REPOSITORY'S HISTORY. Today's console asks for it
as its page is read, once per repository, when the view is about one repository the diary was never asked to read
(`console_diary.suggested`); here that repository is named in `backfill.suggested`, and a console asks for it with the write
(`diary_writes.request_history`, the copy today's console's visit calls too, which files each read it opens in the settings
history). Every read hands `console_diary.read` no way to ask (`request_backfill=None`). Every role may ask, as every reader's
visit does today; the write asks GitHub now whether the person still reads the account (`api_accounts.role_now`).

EVERY READER, THE ACCOUNT'S OWNER TOO, READS THE REPOSITORIES GITHUB SHOWS THEM, as today's Depo günlüğü does
(`diary_access.visible_repositories`, the reader's own token). A list GitHub could not give is said (`state: "unreadable"`,
every figure `null`), never read as none. A repository the request names must be one that list offers; anything else is
`400`, the answer an unknown one gets, so a repository out of sight and one that does not exist look alike.

WHAT IS ANSWERED IS TODAY'S PAGE'S DECISIONS (`console_diary.overview`, `see`, `console_insights.health_weeks`, `pooled`,
`daily`, …), read once from today's own `Read`, so a figure means one thing in both consoles; the page words them, and this
module names them. Every figure says what it is over: a share is `{part, whole}` (a share over nothing has `whole: 0`), a
previous period the diary does not hold in full is `null` and never a share of a partial one, and a figure the read could not
make is `null`, not `0`.

A FILTER IS ASKED, NEVER WIDENED: today's timeline drops a filter value no row in its span holds and shows the whole view
(`console_diary._known`), and the API answers the filter as asked — none of its changes, said as a count of 0 — and refuses
a value it does not know (`400`), as every list here does. A day outside the days the timeline draws is refused too: the
diary does not hold it, and an empty day would say it held one with nothing in it.

A CHANGE IS LOOKED FOR AMONG THE READER'S OWN REPOSITORIES AND NOWHERE ELSE, as today's change page does: one in a repository
GitHub does not show them, one in another account and one that does not exist all answer the same `404`. Its review's
findings are the ones it showed on the pull request, one per comment (`posted.of_review`), as İncelemeler and the review's
page list them; one kept off the pull request is in no answer.

EVERY ANSWER CARRIES THE SAME FRAME (`frame`): the period in the working zone's days, how much of the past the diary holds
(`history`), how many changes the read looked at and whether it stopped at `diary_views.READ_MOST` (`rows`), and the one
repository a visit asks the diary to read (`backfill`). Hours and days are the WORKING ZONE's, as today's page counts them
(`diary_analysis.working_offset`), and the answer says which.
"""
from __future__ import annotations

import collections
import dataclasses
import datetime as dt
from typing import Any, Callable, ContextManager, NamedTuple, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import (api_roles, console, console_diary, console_diary_parts as parts, console_insights, console_timeline, diary,
                            diary_access, diary_analysis, diary_rules, diary_views, diary_writes, github, posted, records)
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, role_now
from diffox.service.api_auth import GITHUB_RETRY_S, _instant, authenticated, presented
from diffox.service.api_reviews import PAGE_SIZE, PAGE_SIZE_MOST, _whole_number, choice, finding, search, window
from diffox.service.settings import Settings
from diffox.service.webhook import ALLOWED_STATUS

_NO_STORE = {"Cache-Control": "no-store"}
#: Why a diary answer has nothing to draw: GitHub did not give the reader's list, or it holds no repository.
UNREADABLE, NO_REPOSITORY, OK = "unreadable", "no_repository", "ok"
#: Analiz's views, in its tabs' order (`console_insights.VIEWS`).
VIEWS = tuple(key for key, _word in console_insights.VIEWS)
#: How many of an item's changes it names; the rest are counted.
NEWEST = 3
#: How many accounts the concentration of the work is said over (the busiest), how many of an account's areas its own page
#: lists, and how many of its newest changes it names.
CONCENTRATION_OF = 3
PERSON_AREAS = 6
PERSON_NAMED = 5
#: The three kinds of work a person's changes are counted in: the fixes, what is new, and every other kind.
WORK = ("fix", "feat", "rest")
#: The longest login a person's page is asked by; GitHub's own are far shorter.
_LOGIN_MOST = 100
#: How many of the changes a release carried it names (the newest ones people made), and how many releases one answer
#: lists (the newest); the answer says how many there are.
SHIPPED_NAMED = 3
RELEASES_MOST = 20


class Reader(NamedTuple):
    """Who reads: their GitHub login; whether they manage the account (its owner, as the sign-in last read the role; every
    READ of the API takes the role from there, and a write asks GitHub again); and whether the account's owner named them
    among those who may open its people's pages (`records.who_may_open_person_pages`, read as the request is)."""
    login: str
    owner: bool
    viewer: bool = False


def may_open(reader: Reader, login: Optional[str]) -> bool:
    """WHETHER THIS READER MAY OPEN THAT ACCOUNT'S OWN PAGE: whoever manages the account,
    whoever its owner named beside themselves, and the person themself; nobody else. GitHub compares logins without case.
    No login, no page."""
    return bool(login) and (reader.owner or reader.viewer or reader.login.casefold() == str(login).casefold())


def _work(kind: Optional[str]) -> str:
    """The kind of work a change is counted in (`WORK`): a fix, something new, or the rest (documents, other work and what
    is not classified yet)."""
    return kind if kind in ("fix", "feat") else "rest"


def _day(moment: dt.datetime, offset: int) -> str:
    return diary_analysis.day_of(moment, offset).isoformat()


def _login(word: Optional[str]) -> Optional[str]:
    """An account as `diary_analysis.who` says it, `None` for nobody (its `—`)."""
    return None if word is None or word == "—" else word


def repository(repo: Any) -> Optional[dict]:
    return None if repo is None else {"repository_id": int(repo.id), "full_name": repo.full_name}


def share(of: Optional[diary_analysis.Share]) -> Optional[dict]:
    return None if of is None else {"part": of.part, "whole": of.whole}


def change(row: diary_analysis.Row) -> dict:
    """One change as a list names it: what it is called (`diary_analysis.headline`: its summary, else its title, else its
    number), when and by whom, and its kind (`null` while unclassified)."""
    return {"sha": row.sha, "repository": {"repository_id": int(row.repository_id), "full_name": row.repo},
            "pr": row.pr_number, "headline": diary_analysis.headline(row), "at": _instant(row.occurred_at),
            "author": _login(diary_analysis.who(row)), "kind": row.change_kind}


def week(of: diary_analysis.Week, offset: int) -> dict:
    """One weekly bar: the local day its week starts, its share (`null` where it has no bar: before the diary's record, or
    over nothing), and how many judged findings a share was withheld over (`thin`)."""
    return {"week_start": _day(of.start, offset),
            "share": None if of.share is None or of.share.pct is None else share(of.share), "thin": of.thin}


def frame(got: parts.Read) -> dict:
    """What every diary answer says first: the reader's scope, why there is nothing to draw (`state`), the repositories the
    list offers and the one asked, and, where there is something, the period, the history the diary holds, the read's bound
    and the repository a visit would ask the diary to read."""
    visible = got.visible
    state = UNREADABLE if visible is None else NO_REPOSITORY if not visible.repos else OK
    out: dict = {
        "scope": {"kind": "visible", "state": records.SCOPE_UNREADABLE if visible is None
                  else records.SCOPE_CUT if visible.cut else records.SCOPE_OK},
        "state": state,
        "repositories_offered": [r.full_name for r in visible.repos] if visible is not None else [],
        "repository": repository(got.scope.one) if got.scope is not None else None,
    }
    if state != OK:
        return {**out, "window": None, "history": None, "rows": None, "backfill": None}
    cover = got.coverage
    read = set(cover.read or ())
    covered = got.scope.covered
    return {
        **out,
        "window": {"days": got.ask.days, "from": _day(got.cur.start, got.offset),
                   "to": _day(got.cur.end - dt.timedelta(microseconds=1), got.offset),
                   "utc_offset_minutes": got.offset},
        "history": {
            # FROM WHEN THE DIARY HOLDS EVERY REPOSITORY IN SCOPE, and from when it holds the ones whose history is read:
            # `null` while any (or none) is read in full.
            "since": _instant(cover.since) if cover.since is not None else None,
            "read_since": _instant(cover.read_since) if cover.read_since is not None else None,
            "read": [repository(r) for r in covered if r.id in read],
            "never_read": [repository(r) for r in got.missing],
            "reading": cover.running,
            "recorded": cover.recorded if cover.running else None,
            "failed": [repository(r) for r in cover.failed],
            "cut": [repository(r) for r in got.cut_repos],
            "waits_for_account": got.status == "pending",
        },
        "rows": {"read": len(got.rows), "most": diary_views.READ_MOST, "cut": got.cut},
        "backfill": {"suggested": repository(got.suggested)},
    }


def _see(target: Optional[console_diary.See]) -> Optional[dict]:
    """Where an item's "See" leads (`console_diary.see`): the timeline over exactly its changes, or the one change; `null`
    where no list holds exactly what the item counted."""
    if target is None:
        return None
    if target.change is not None:
        return {"change": {"sha": target.change.sha, "repository_id": int(target.change.repository_id)}}
    return {"timeline": {"rule": target.rule, "path": target.path or None, "days": target.days}}


def item(it: diary_analysis.Item, got: parts.Read) -> dict:
    """One thing that asks for an eye: its rule and severity, when its newest change landed, the files a path rule fired on
    (the one file, for a hotspot), how many changes it counts and the newest `NEWEST`, the figures its sentence is made of,
    and where "See" leads."""
    figures = dict(it.figures)
    if it.rule == "critical":
        figures["findings"] = got.facts.critical_findings
    return {"rule": it.rule, "severity": it.severity, "at": _instant(it.at), "day": _day(it.at, got.offset),
            "files": list(it.files),
            "changes": {"count": len(it.evidence), "newest": [change(r) for r in it.evidence[:NEWEST]]},
            "figures": figures, "see": _see(console_diary.see(it, got))}


def summary(got: parts.Read) -> dict:
    """Genel bakış (`console_diary.overview`). `health` is `null` in the all-repositories scope while no repository's history
    is read (`parts.nothing_read`); ONE REPOSITORY'S SCOPE DRAWS WHAT THE DIARY HOLDS OF IT, as today's page does — the changes
    recorded live while its history waits, with `history.read` empty, no previous period and no weekly bar.
    Its `warnings_fixed` is `null` under `diary_analysis.JUDGED_FLOOR` judged findings; `over` says whether its figures count
    the repositories whose history is read (`read`, as `history.read` lists them) or every one in scope (`scope`)."""
    seen = console_diary.overview(got)
    health = seen.health
    deeper = seen.deeper
    return {
        "status": {"changes": len(seen.human), "releases": len(got.releases), "needs_attention": seen.needs},
        "attention": [item(it, got) for it in seen.items],
        "highlights": [change(r) for r in seen.highlights],
        "health": None if health is None else {
            "over": "read" if parts.unread_in_scope(got) else "scope",
            "fix_share": {"current": share(health.fix), "previous": share(health.fix_prev),
                          "weeks": [week(w, got.offset) for w in health.weeks]},
            "test_share": {"current": share(health.tests), "previous": share(health.tests_prev)},
            "warnings_fixed": None if health.warnings is None else {
                "current": share(health.warnings), "previous": share(health.warnings_prev)},
        },
        "risky_files": [{"path": h.path, "changes": h.changes, "fixes": h.fixes} for h in seen.hots],
        # THE BUSIEST ACCOUNT is `null` with `accounts` 0 (nobody made a change) and with more (the busiest one's changes
        # name nobody: `diary_analysis.who`'s `—`).
        "deeper": {"records": deeper.records, "accounts": deeper.accounts, "busiest_login": _login(deeper.busiest_login),
                   "top_areas": list(deeper.top_areas),
                   "busiest_day": None if deeper.busiest_day is None else {
                       "day": deeper.busiest_day[0].isoformat(), "changes": deeper.busiest_day[1]}},
    }


def by_repository(got: parts.Read) -> dict:
    """Depolar (`console_diary.by_repository`): the repositories that have something to say in the period, busiest first, each
    with the figures its own scope's summary makes, counted in THIS answer's working zone (`window.utc_offset_minutes`, one
    calendar for every row); and how many in scope have nothing (`quiet`, `null` where the read stopped at its bound
    (`rows.cut`) and cannot say which have nothing).

    `records` are every change of the period, automatic ones included, and `previous` the period before (`null` where the
    diary does not hold that period of the repository, never a count of part of one); `changes` are the ones people made,
    which `accounts`, `fix_share` and `test_share` are over, as `summary`'s are. `kinds` counts the stored kinds
    (`diary.CHANGE_KINDS`) and the changes not classified yet. `by_day` is aligned to `days`, the period's days oldest first:
    a day the diary does not hold of that repository is `null`, not 0. `total` is the whole scope's, and its `previous` is
    `null` unless the diary holds that period of every repository in it."""
    seen = console_diary.by_repository(got)
    days = diary_analysis.days_in(got.cur, got.offset)

    def one(of: console_diary.OfOne) -> dict:
        on = collections.Counter(diary_analysis.day_of(r.occurred_at, got.offset) for r in of.rows)
        kinds = collections.Counter(r.change_kind for r in of.rows)
        newest = of.releases[0] if of.releases else None
        return {
            "repository": repository(of.repo),
            "records": {"current": len(of.rows), "previous": of.previous},
            "automatic": len(of.rows) - len(of.human), "changes": len(of.human), "accounts": of.accounts,
            "fix_share": share(of.fix), "test_share": share(of.tests),
            "kinds": {**{kind: kinds[kind] for kind in diary.CHANGE_KINDS}, "unclassified": kinds[None]},
            "by_day": [None if of.first_day is None or day < of.first_day else on[day] for day in days],
            "releases": {"count": len(of.releases),
                         "newest": None if newest is None else {"tag": newest.tag, "at": _instant(newest.released_at)}},
            "history": {"read": of.read_since is not None,
                        "since": None if of.read_since is None else _instant(of.read_since)},
        }

    rows = parts.period_rows(got)
    human = [r for r in rows if not diary_analysis.automatic(r)]
    return {
        "days": [day.isoformat() for day in days],
        "repositories": [one(of) for of in seen.listed],
        "quiet": seen.quiet,
        "total": {"records": {"current": len(rows), "previous": seen.previous}, "automatic": len(rows) - len(human),
                  "changes": len(human), "accounts": len({diary_analysis.who(r) for r in human})},
    }


def _carried(rows: tuple) -> dict:
    """What a release carried, or what waits for one: every change (`records`, automatic ones included), the ones people
    made (`changes`), how many of those were fixes (`diary_analysis.fix_share`'s count, so a fix here is a fix there), and
    the newest `SHIPPED_NAMED` of the ones people made, each as a list names a change."""
    human = [r for r in rows if not diary_analysis.automatic(r)]
    return {"records": len(rows), "changes": len(human), "fixes": diary_analysis.fix_share(rows).part,
            "newest": [change(r) for r in human[:SHIPPED_NAMED]]}


def shipped(got: parts.Read) -> dict:
    """Ne çıktı (`console_diary.shipped`): the period's releases of ONE repository, newest first, each with the period's
    changes it carried out; and the period's changes no release has carried yet (`waiting`).

    A change is carried by the first release at or after its time, the rule `GET …/changes/{sha}` answers `shipped_in` by.
    `whole` says whether the counts are every change the release carried; where it is `false` they are the changes of this
    period it carried (the oldest release of the period always, and one whose stretch begins before the diary holds the
    repository's changes). THE NEWEST `RELEASES_MOST` RELEASES ARE LISTED, and `total` says how many the period holds."""
    seen = console_diary.shipped(got)
    return {
        "releases": {
            "items": [{"tag": one.release.tag, "sha": one.release.sha, "pr": one.release.pr_number,
                       "at": _instant(one.release.released_at), "day": _day(one.release.released_at, got.offset),
                       "whole": one.whole, **_carried(one.rows)} for one in seen.releases[:RELEASES_MOST]],
            "total": len(seen.releases),
        },
        "waiting": _carried(seen.waiting),
    }


def one_person(got: parts.Read, seen: console_diary.OfPerson) -> dict:
    """Kişi (`console_diary.person`): one account's changes of the period. How many, and the period before (`null` where the
    read does not compare); what kind of work they were (`WORK`); the repositories they are in, busiest first, each with a
    count a day aligned to `days` (`null` for a day the diary does not hold of that repository); the areas they touched most
    with how many of those changes were fixes; and the newest `PERSON_NAMED`, each as a list names a change.

    NOTHING HERE IS ABOUT A FINDING: what diffox wrote stays with the change it was written on, and no account gets a tally."""
    days = diary_analysis.days_in(got.cur, got.offset)
    work = collections.Counter(_work(r.change_kind) for r in seen.rows)

    def of(repo: Any, rows: tuple, first: Optional[dt.date]) -> dict:
        on = collections.Counter(diary_analysis.day_of(r.occurred_at, got.offset) for r in rows)
        return {"repository": repository(repo), "changes": len(rows),
                "by_day": [None if first is None or day < first else on[day] for day in days]}

    fixes = collections.Counter(a for r in seen.rows if r.change_kind == "fix" for a in set(r.areas or ()))
    return {
        "days": [day.isoformat() for day in days],
        "person": {
            "login": seen.login,
            "changes": {"current": len(seen.rows), "previous": seen.previous},
            "kinds": {kind: work[kind] for kind in WORK},
            "repositories": [of(*one) for one in seen.by_repository],
            "areas": [{"area": area, "changes": n, "fixes": fixes[area]}
                      for area, n in diary_analysis.areas(seen.rows, PERSON_AREAS)],
            "newest": [change(r) for r in seen.rows[:PERSON_NAMED]],
        },
    }


def insights(got: parts.Read, view: str, reader: Optional[Reader] = None) -> dict:
    """One view of Analiz. Every view but `health` counts the changes people made in the period and says how many (`over`);
    `health` is thirteen weeks over the repositories whose history is read, `null` in the all-repositories scope while none
    is, and over what the diary holds of it in one repository's scope, as `summary`'s.

    `people` says besides, for the new console's Ekip (2026-12-10): each account's changes by the kind of work (`WORK`); how
    many changes automatic accounts made (`automatic`, which no account's count holds); how much of the work the busiest
    `CONCENTRATION_OF` accounts made (`concentration`, `null` where no more accounts than that made any: a share of everything
    says nothing); and whether THIS reader may open the account's own page (`page`, `may_open`; `false` for a caller that
    names no reader, and for an account known only by a name)."""
    if view == "health":
        measures = console_insights.health_weeks(got)
        if measures is None:
            return {"health": None}

        def measure(weeks: list) -> dict:
            pooled, thin = console_insights.pooled(weeks)
            return {"pooled": share(pooled), "thin": thin, "weeks": [week(w, got.offset) for w in weeks]}

        return {"health": {"over": "read" if parts.unread_in_scope(got) else "scope", "fix_share": measure(measures.fix),
                           "test_share": measure(measures.tests), "warnings_fixed": measure(measures.warnings)}}
    over = len(console_insights.period_human(got))
    if view == "files":
        return {"files": {"over": over, "items": [{"path": h.path, "changes": h.changes, "fixes": h.fixes}
                                                  for h in console_insights.risky(got)]}}
    if view == "people":
        drawn = console_insights.daily(got)
        human = console_insights.period_human(got)
        work = collections.Counter((diary_analysis.who(r), _work(r.change_kind)) for r in human)
        logins = {r.author_login for r in human if r.author_login}
        listed = console_insights.accounts(got)
        busiest = sum(p.changes for p in listed[:CONCENTRATION_OF])
        return {"people": {
            "over": over,
            "automatic": len(parts.period_rows(got)) - over,
            "concentration": None if len(listed) <= CONCENTRATION_OF else {
                "accounts": CONCENTRATION_OF, "share": share(diary_analysis.Share(busiest, over))},
            "accounts": [{"login": _login(p.login), "changes": p.changes, "additions": p.additions,
                          "deletions": p.deletions, "areas": list(p.areas),
                          "kinds": {kind: work[(p.login, kind)] for kind in WORK},
                          "page": reader is not None and p.login in logins and may_open(reader, p.login)}
                         for p in listed],
            # THE DAILY CHART: one stack per account, aligned to `days`; `rest` is the accounts past the busiest few, folded.
            "daily": None if drawn is None else {
                "days": [d.isoformat() for d in drawn[0]],
                "accounts": [{"login": _login(s.who), "rest": s.who is None, "by_day": list(s.by_day)} for s in drawn[1]]},
        }}
    if view == "areas":
        areas, files = console_insights.where_changed(got)
        return {"areas": {"over": over, "areas": [{"area": a, "changes": n} for a, n in areas],
                          "files": [{"path": f, "changes": n} for f, n in files]}}
    return {"hours": {"over": over, "grid": console_insights.when(got)}}


# --- Zaman çizelgesi -------------------------------------------------------------------------------------------------


def _bad(name: str, code: str) -> Problem:
    return Problem(400, "validation_failed", fields=[{"name": name, "code": code}])


def _text(request: Request, name: str) -> str:
    """A text filter, `""` when absent: no longer than an address may carry (`console_diary_parts._TEXT_MOST`), and no NUL."""
    sent = (request.query_params.get(name) or "").strip()
    if len(sent) > parts._TEXT_MOST or "\x00" in sent:
        raise _bad(name, "invalid")
    return sent


def asked(request: Request) -> parts.Ask:
    """The timeline's question as the request asks it, every value checked against what the timeline offers (`400`
    otherwise) and nothing dropped: the period, the kinds (a comma list of `diary.CHANGE_KINDS`), an account, an area, the
    search (`api_reviews.search`), a rule (`console_diary_parts.RULES_ASKED`, a `hotspot` with the `path` it is about, and a `path` with
    nothing else), the day the list is about, and `all=true` for every change that matches."""
    days = window(request)
    kinds = [k.strip() for k in (request.query_params.get("kind") or "").split(",") if k.strip()]
    if any(k not in diary.CHANGE_KINDS for k in kinds):
        raise _bad("kind", "not_offered")
    rule = choice(request, "rule", parts.RULES_ASKED)
    path = _text(request, "path")
    if path and rule != "hotspot":
        raise _bad("path", "needs_hotspot")
    if rule == "hotspot" and not path:
        raise _bad("path", "missing")
    day = None
    if request.query_params.get("day"):
        try:
            day = dt.date.fromisoformat(request.query_params["day"].strip())
        except ValueError:
            raise _bad("day", "invalid") from None
    every = (request.query_params.get("all") or "false").strip()
    if every not in ("true", "false"):
        raise _bad("all", "invalid")
    return parts.Ask(days=days, kinds=frozenset(kinds), who=_text(request, "who"), area=_text(request, "area"),
                     q=search(request), rule=rule, path=path, day=day,
                     all=every == "true", page=_whole_number(request, "page", 1, 1))


def _filters(ask: parts.Ask) -> dict:
    return {"kinds": sorted(ask.kinds), "who": ask.who or None, "area": ask.area or None, "q": ask.q or None,
            "rule": ask.rule or None, "path": ask.path or None, "day": ask.day.isoformat() if ask.day else None}


def listed(row: diary_analysis.Row) -> dict:
    """One change as the timeline lists it: `change`'s, with its own summary and title, the offset its author's clock read
    (`null`: read in UTC), its size and areas, and how many findings its review showed on the pull request, one per comment
    (`review.finding_count`; `review` is `null` for a change no review read). ONE KEY, ONE TYPE: the count is never under
    `findings`, which `one_change` gives the list (v0.170's release review)."""
    return {**change(row), "summary": row.summary, "title": row.title, "utc_offset_minutes": row.utc_offset,
            "files_changed": row.files_changed, "additions": row.additions, "deletions": row.deletions,
            "areas": list(row.areas or ()),
            "review": None if row.review_id is None or row.posted is None else {
                "review_id": str(row.review_id), "finding_count": row.posted}}


#: THE RULES A DOT SAYS IT TRIPPED: the path rules (`diary_rules.RULES`) and a critical finding left unfixed, the ones that
#: are a mark on ONE change. `untested` and `hotspot` are asked of the timeline too, and are trends over files that no one
#: change carries.
DOT_RULES = (*diary_rules.RULES, "critical")


def attention(row: Any, critical: frozenset) -> list:
    """The rules of `DOT_RULES` a change is evidence for, in their order. DECIDED BY THE FILTER'S OWN TEST
    (`diary_analysis.matches` asked that one rule and nothing else), so a dot says a rule exactly when the timeline asked
    `rule=` that rule lists the change: an automatic change says none, as that list holds none. `critical` are the changes the
    critical findings were made on (`console_timeline.filters_of`), each named by its repository AND its sha."""
    return [rule for rule in DOT_RULES
            if diary_analysis.matches(row, diary_analysis.Filters(rule=rule, critical=critical))]


def timeline(got: parts.Read, ask: parts.Ask, rows: list, *, page_size: int) -> dict:
    """Zaman çizelgesi over `rows` (`console_timeline.filtered` under `ask`): the days it draws, the accounts and areas its
    filters offer (over every change of those days, as today's), how many changes match, each one as a dot in its account's
    lane (`diary_analysis.lanes`: the busiest few, the rest folded into one) with the attention rules it tripped
    (`attention`, added 2026-12-10 for the new console's chart, which paints those dots), the releases of those days, and a page of the
    list — the day asked, else the newest day with a match, else today; or with `all` every match."""
    last = console_timeline.last_day(got)
    drawn = console_timeline.drawn_rows(got)
    accounts = collections.Counter(diary_analysis.who(r) for r in drawn)
    areas = collections.Counter(a for r in drawn for a in (r.areas or ()))
    lanes = diary_analysis.lanes(rows)
    lane_of = {(r.repository_id, r.sha): i for i, lane in enumerate(lanes) for r in lane.rows}
    names = {r.id: r.full_name for r in got.scope.repos}
    first = got.first_day
    releases = [rel for rel in got.releases
                if first is not None and first <= diary_analysis.day_of(rel.released_at, got.offset) <= last]
    selected = console_timeline.selected_day(got, ask, rows)
    critical = console_timeline.filters_of(ask, got.facts).critical
    held = rows if ask.all else [r for r in rows if diary_analysis.day_of(r.occurred_at, got.offset) == selected]
    pages = max(1, -(-len(held) // page_size))
    page = min(ask.page, pages)
    return {
        "filters": _filters(ask),
        "days_drawn": {"from": first.isoformat() if first is not None else None, "to": last.isoformat()},
        "facets": {
            "accounts": [{"login": _login(a), "changes": n}
                         for a, n in sorted(accounts.items(), key=lambda kv: (-kv[1], kv[0].casefold()))],
            "areas": [{"area": a, "changes": n} for a, n in sorted(areas.items(), key=lambda kv: (-kv[1], kv[0]))],
        },
        "matches": len(rows),
        "lanes": [{"login": _login(lane.who), "rest": lane.who is None} for lane in lanes],
        "dots": [{"sha": r.sha, "repository_id": int(r.repository_id), "at": _instant(r.occurred_at),
                  "day": _day(r.occurred_at, got.offset), "lane": lane_of[(r.repository_id, r.sha)],
                  "kind": r.change_kind, "files_changed": r.files_changed, "attention": attention(r, critical)}
                 for r in rows],
        "releases": [{"repository": {"repository_id": int(rel.repository_id), "full_name": names[rel.repository_id]},
                      "tag": rel.tag, "sha": rel.sha, "pr": rel.pr_number, "at": _instant(rel.released_at),
                      "day": _day(rel.released_at, got.offset)} for rel in releases],
        "selected_day": selected.isoformat(),
        "list": {"of": "all" if ask.all else "day", "items": [listed(r) for r in held[(page - 1) * page_size:page * page_size]],
                 "page": page, "page_size": page_size, "total": len(held), "pages": pages},
    }


def release_notes(rows: list) -> dict:
    """The matches as release notes (`console_timeline.release_groups`): the features, the fixes and the rest, each newest
    first. The console words them."""
    return {key: [change(r) for r in group] for key, group in console_timeline.release_groups(rows).items()}


def one_change(row: diary_analysis.Row, release: Any, shown: list) -> dict:
    """One change whole: `listed`'s, with its paths (the ones the recorder kept, `diary.PATHS_KEPT`), the rules its paths fired
    (`diary_rules.fired`), the release that shipped it, its address on GitHub, and its review's findings on the pull request
    (`api_reviews.finding`'s, one per comment, never their text) beside their count, as the timeline gives it."""
    out = listed(row)
    out.update({
        "url": console_timeline.github_href(row), "paths": list(row.paths or ()),
        "rules": list(diary_rules.fired(row.paths)),
        "shipped_in": None if release is None else {"tag": release.tag, "sha": release.sha, "pr": release.pr_number,
                                                    "at": _instant(release.released_at)},
    })
    if out["review"] is not None:
        out["review"] = {**out["review"], "findings": [finding(f) for f in shown]}
    return out


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the requests the module's docstring names to the API's application."""

    def _reader(request: Request, installation_id: int, allowed: Optional[Callable[[Reader], bool]] = None) -> tuple:
        """`(visible, status, reader)`: the reader's own list of the account's repositories (`None` when GitHub did not give
        it), read after the sign-in and the account are; the account's status; and who reads (`Reader`). `allowed`, where
        given, is asked of the reader BEFORE GitHub or the diary is: a reader it refuses is answered `404`, the answer
        something that is not there gets, and nothing was read for them."""
        raw = presented(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
            named = {login.casefold() for login in records.who_may_open_person_pages(conn, installation_id)}
        reader = Reader(family.login, account.role == api_roles.OWNER, family.login.casefold() in named)
        if allowed is not None and not allowed(reader):
            raise Problem(404, "not_found")
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        return visible, None if row is None else row[0], reader

    def _read(request: Request, installation_id: int, *, tab: str, ask: Callable[[], parts.Ask]) -> tuple:
        """`(read, ask)` of `_read_as`, for a request that answers every reader alike."""
        got, question, _reader_ = _read_as(request, installation_id, tab=tab, ask=ask)
        return got, question

    def _read_as(request: Request, installation_id: int, *, tab: str, ask: Callable[[], parts.Ask],
                 allowed: Optional[Callable[[Reader], bool]] = None) -> tuple:
        """`(read, ask, reader)`: today's `Read` of `tab` for the reader of the request, asking the diary for nothing; the
        question it read, as asked; and who reads. The question is read after the sign-in; its repository after GitHub was
        asked, against the list it gave (a repository asked of a list GitHub did not give is not one that list does not
        offer). `allowed` is `_reader`'s."""
        presented(request)
        question = ask()
        visible, status, reader = _reader(request, installation_id, allowed)
        repo = choice(request, "repository", tuple(r.full_name for r in visible.repos)) if visible is not None else ""
        question = dataclasses.replace(question, repo=repo)
        with connect() as conn:
            got = console_diary.read(conn, installation_id=installation_id, tab=tab, ask=question, visible=visible,
                                     status=status, now=now(), request_backfill=None)
            # EVERY TIMELINE WITH A CHANGE TO MARK CARRIES THE CRITICAL ITEM'S EVIDENCE, asked or not: each dot says whether its
            # change is one (`attention`), and a dot that could say so only under `rule=critical` would disagree with that
            # rule's own list. A TIMELINE WITH NO CHANGE HAS NO DOT TO MARK AND READS NONE: a list GitHub did
            # not give and an account that holds no repository load no row, and neither does a diary that holds no change
            # in the days it draws. So the rows are the whole question.
            if tab == "timeline" and got.facts is None and got.rows:
                got = console_diary.critical_evidence(conn, installation_id, got)
            return got, question, reader

    @api.get("/installations/{installation_id}/diary/summary")
    def _summary(request: Request, installation_id: int):
        """Genel bakış over the period (`days`, one of `metrics.WINDOWS`) and every repository the reader sees, or the one
        `repository` names."""
        got, _ask = _read(request, installation_id, tab="overview", ask=lambda: parts.Ask(days=window(request)))
        answer = frame(got)
        if answer["state"] != OK:
            return JSONResponse({**answer, "status": None, "attention": None, "highlights": None, "health": None,
                                 "risky_files": None, "deeper": None}, headers=_NO_STORE)
        return JSONResponse({**answer, **summary(got)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/diary/repositories")
    def _repositories(request: Request, installation_id: int):
        """Depolar over the period (`days`): every repository the reader sees that has something to say, by itself; or the
        one `repository` names."""
        got, _ask = _read(request, installation_id, tab="overview", ask=lambda: parts.Ask(days=window(request)))
        answer = frame(got)
        if answer["state"] != OK:
            return JSONResponse({**answer, "days": None, "repositories": None, "quiet": None, "total": None},
                                headers=_NO_STORE)
        return JSONResponse({**answer, **by_repository(got)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/diary/shipped")
    def _shipped(request: Request, installation_id: int):
        """Ne çıktı over the period (`days`), of the one repository `repository` names. Asked of none is `400` before anything
        is read, as a question that lacks what it is about (`path` without its rule is refused the same way)."""
        def of_one() -> parts.Ask:
            if not (request.query_params.get("repository") or "").strip():
                raise _bad("repository", "missing")
            return parts.Ask(days=window(request))

        got, _ask = _read(request, installation_id, tab="overview", ask=of_one)
        answer = frame(got)
        if answer["state"] != OK:
            return JSONResponse({**answer, "releases": None, "waiting": None}, headers=_NO_STORE)
        return JSONResponse({**answer, **shipped(got)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/diary/insights/{view}")
    def _insights(request: Request, installation_id: int, view: str):
        """One view of Analiz (`VIEWS`): `health`, `files`, `people`, `areas` or `hours`. Any other is `404`."""
        if view not in VIEWS:
            raise Problem(404, "not_found")
        got, _ask, reader = _read_as(request, installation_id, tab="insights",
                                     ask=lambda: parts.Ask(days=window(request), view=view))
        answer = {**frame(got), "view": view}
        if answer["state"] != OK:
            return JSONResponse({**answer, view: None}, headers=_NO_STORE)
        return JSONResponse({**answer, **insights(got, view, reader)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/diary/people/{login}")
    def _person(request: Request, installation_id: int, login: str):
        """One account's own page over the period (`days`), in every repository the reader sees or the one `repository`
        names. WHO MAY READ IT IS DECIDED BEFORE ANYTHING IS READ (`may_open`: whoever manages the account, whoever its
        owner named, and the person themself). Everybody else is answered `404`, and so is an account the diary holds no change of: a page that is not
        theirs to open and one that does not exist look alike."""
        if not login or len(login) > _LOGIN_MOST or "\x00" in login:
            raise Problem(404, "not_found")
        got, _ask, _reader_ = _read_as(request, installation_id, tab="overview", ask=lambda: parts.Ask(days=window(request)),
                                       allowed=lambda reader: may_open(reader, login))
        answer = frame(got)
        if answer["state"] != OK:
            return JSONResponse({**answer, "days": None, "person": None}, headers=_NO_STORE)
        seen = console_diary.person(got, login)
        if seen is None:
            raise Problem(404, "not_found")
        return JSONResponse({**answer, **one_person(got, seen)}, headers=_NO_STORE)

    def _timeline_read(request: Request, installation_id: int) -> tuple:
        """`(read, ask, rows)` of the timeline: the changes of the period that match the question AS ASKED, or `400` for a day
        outside the days the timeline draws."""
        got, ask = _read(request, installation_id, tab="timeline", ask=lambda: asked(request))
        if frame(got)["state"] != OK:
            return got, ask, None
        if ask.day is not None and not (got.first_day is not None
                                        and got.first_day <= ask.day <= console_timeline.last_day(got)):
            raise _bad("day", "not_drawn")
        return got, ask, console_timeline.filtered(got, ask)

    @api.get("/installations/{installation_id}/diary/timeline")
    def _timeline(request: Request, installation_id: int):
        """Zaman çizelgesi under its filters (`asked`), a page of its list at a time (`page_size`, at most
        `PAGE_SIZE_MOST`)."""
        got, ask, rows = _timeline_read(request, installation_id)
        size = _whole_number(request, "page_size", PAGE_SIZE, 1, PAGE_SIZE_MOST)
        answer = frame(got)
        if rows is None:
            return JSONResponse({**answer, "filters": _filters(ask), "days_drawn": None, "facets": None, "matches": None,
                                 "lanes": None, "dots": None, "releases": None, "selected_day": None, "list": None},
                                headers=_NO_STORE)
        return JSONResponse({**answer, **timeline(got, ask, rows, page_size=size)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/diary/release-notes")
    def _release_notes(request: Request, installation_id: int):
        """The timeline's matches as release notes, under the same filters."""
        got, ask, rows = _timeline_read(request, installation_id)
        answer = {**frame(got), "filters": _filters(ask)}
        return JSONResponse({**answer, "notes": None if rows is None else release_notes(rows)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/changes/{sha}")
    def _change(request: Request, installation_id: int, sha: str):
        """One change (`one_change`), looked for among the reader's own repositories, or the one `repository` names; `404`
        otherwise, and for a sha that is none (`console._CHANGE_SHA`). A list GitHub did not give is `503`."""
        if not console._CHANGE_SHA.fullmatch(sha):
            raise Problem(404, "not_found")
        visible, _status, _reader_ = _reader(request, installation_id)
        if visible is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        repo = choice(request, "repository", tuple(r.full_name for r in visible.repos))
        with connect() as conn:
            row = diary_views.read_change(conn, installation_id, diary_views.scope_of(visible, repo), sha)
            if row is None:
                raise Problem(404, "not_found")
            release = diary_views.release_of(conn, installation_id, row)
            review = (records.review_for(conn, installation_id, row.review_id) if row.review_id is not None else None)
            shown = posted.of_review(conn, installation_id, review[0]) if review is not None else []
        scope = {"kind": "visible", "state": records.SCOPE_CUT if visible.cut else records.SCOPE_OK}
        return JSONResponse({"scope": scope, "change": one_change(row, release, shown)}, headers=_NO_STORE)

    @api.post("/installations/{installation_id}/repositories/{repository_id}/diary-backfill")
    def _backfill(request: Request, installation_id: int, repository_id: int):
        """Ask the diary to read one repository's last `diary.BACKFILL_DAYS` days. `202` with `created: true` when a read was
        opened, filed in the settings history; `200` with `created: false` and the read's state (`queued`, `running`, `done`,
        `stopped` or `failed`) when one was already asked for, which writes nothing.

        IN ORDER: an account that is not on is `409 account_not_allowed`, said before GitHub is asked; the person must still
        read the account as GitHub answers NOW (`role_now`); the repository must be one GitHub shows them (`404` otherwise, the
        answer one that does not exist gets; `503` when GitHub did not give the list); and one GitHub names no default branch
        of is `409 no_default_branch`, which the diary reads from."""
        raw = presented(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, _account, row = account_of(conn, family.family_id, installation_id)
        if row is None or row[0] != ALLOWED_STATUS:
            raise Problem(409, "account_not_allowed", detail="a repository's history is read once the account is on")
        role_now(connect, now, family, installation_id, github_request)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        if visible is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        repo = next((r for r in visible.repos if r.id == repository_id), None)
        if repo is None:
            raise Problem(404, "not_found")
        if not repo.default_branch:
            raise Problem(409, "no_default_branch", detail="GitHub names no default branch for this repository")
        with connect() as conn:
            opened = diary_writes.request_history(conn, installation_id=installation_id, repository_id=repo.id,
                                                  repo=repo.full_name, default_branch=repo.default_branch,
                                                  actor=console._customer(family))
            state = diary_writes.history_state(conn, installation_id, repo.id)
        if state is None:
            # NOTHING OPENED AND NOTHING THERE: the diary's own gate refused the account, which changed since it was read.
            raise Problem(409, "account_not_allowed", detail="a repository's history is read once the account is on")
        return JSONResponse({"created": opened, "state": state}, status_code=202 if opened else 200, headers=_NO_STORE)
