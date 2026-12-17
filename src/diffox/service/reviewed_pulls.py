"""The pull requests an account's reviews were of, ONE ROW A PULL REQUEST (2026-12-09, for the new console's İncelemeler).

`reviews` holds a row a review, and a pull request pushed to five times is five of them. A person reading İncelemeler asks
about pull requests: which are still open, which merged with a critical finding as it was written. This module folds the
window's reviews to the pull requests they were of and decides each one's ENDING once, in SQL (`_ENDING`), so the list, its
tabs, the days of its chart and the figures above it are one set under one decision (CLAUDE.md: a gate and the value it
selects search the same set).

THE POPULATION IS THE REVIEWS LIST'S (`records.reviews_where`: the window, the repository, the search, the reader's scope),
grouped by repository and number, every review whatever its ending. So the pull requests here are the ones
`metrics.pull_requests_reviewed` counts, and the days add up to that figure. THE FINDINGS ARE THE FOLD EVERY PAGE COUNTS
(`posted._folded`): shown on the pull request, one per comment, so a comment three rounds re-found is one finding of its pull
request, as it is one of the account's.

WHAT A PULL REQUEST'S ROW SAYS OF ITS REVIEWS: the newest one (`review_id`, the one its page opens), how many the window
holds, when the newest was made, and when the FIRST EVER was, whatever the window, so a pull request three weeks open does
not read as one first seen in the seven days asked for. `partial` is the newest review that ran: an earlier one that could
not read every file says nothing about the pull request once a later one read them all.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, NamedTuple, Optional

from diffox.comment.badges import BLOCKING, SEVERITY_WORDS
from diffox.service import posted, records
from diffox.service.records import SEVERITY_WHERE, RepoScope

#: A PULL REQUEST'S ENDING, one word for one fact, in the order `_ENDING` decides it: still `open` as the records know it
#: (not merged, not closed); `closed` without merging; and for a merged one, `critical` where a blocking finding merged as
#: it was written, `unchanged` where any finding did, `fixed` where none did and at least one had its lines changed before
#: the merge, `clean` where a review ran and posted nothing, `not_run` where none ran (the account was paused, a limit was
#: reached: NOTHING FOUND IS NOT SAID OF A PULL REQUEST NOBODY READ), and `unread` where findings were posted and the merge
#: check has no word on any of them. `test_the_api_pulls.py` reaches every one.
ENDINGS = ("open", "closed", "critical", "unchanged", "fixed", "clean", "not_run", "unread")
#: The decision, over one reviewed pull request `p` and its findings `f` (absent for one with none shown).
_ENDING = ("CASE WHEN p.merged_at IS NULL AND p.closed_at IS NULL THEN 'open' "
           "WHEN p.merged_at IS NULL THEN 'closed' "
           "WHEN coalesce(f.unchanged_blocking, 0) > 0 THEN 'critical' "
           "WHEN coalesce(f.unchanged, 0) > 0 THEN 'unchanged' "
           "WHEN coalesce(f.changed, 0) > 0 THEN 'fixed' "
           "WHEN coalesce(f.shown, 0) = 0 AND p.ran THEN 'clean' "
           "WHEN coalesce(f.shown, 0) = 0 THEN 'not_run' "
           "ELSE 'unread' END")
#: THE TABS A LIST OFFERS, each as what it holds of one folded pull request `p`: every one; the ones still open; the ones a
#: critical finding was shown on, however they ended; the ones with a finding merged unchanged; and the ones whose newest
#: review that ran was partial. NOT A PARTITION. The list filters by the same text its tab is counted by.
TABS = {
    "all": "TRUE",
    "open": "p.ending = 'open'",
    "critical": f"p.{BLOCKING} > 0",
    "unchanged": "p.unchanged > 0",
    "partial": "p.partial",
}
#: A list's order: by its newest review, newest first, and the pull request itself breaking a tie, so a page and the next
#: never share or skip a row.
_ORDER = " ORDER BY p.last_at DESC, p.repo, p.pr"
_NEWEST = "ORDER BY r.created_at DESC, r.review_id"


class Pull(NamedTuple):
    """One reviewed pull request (the module's docstring). `classes` are its shown findings by class
    (`badges.SEVERITY_WORDS`), `shown` all of them; `changed` and `unchanged` what the merge check said of them, and
    `unchanged_blocking` the blocking ones among the unchanged. `ran` is whether any review of it completed: where none
    did and nothing is shown, its counts are nobody's reading."""
    repo: str
    pr: int
    repository_id: Optional[int]
    review_id: str
    reviews: int
    first_at: dt.datetime
    last_at: dt.datetime
    merged_at: Any
    closed_at: Any
    ran: bool
    partial: bool
    ending: str
    shown: int
    changed: int
    unchanged: int
    unchanged_blocking: int
    classes: dict


class PullList(NamedTuple):
    """One page of the list (`listed`): `rows` newest first; `tabs` each tab's count under the window, the repository, the
    search and the scope; `total` the asked tab's count, `pages` what that makes of `size` and `page_no` the page read,
    clamped to them."""
    rows: list
    total: int
    pages: int
    page_no: int
    tabs: dict


class DayPulls(NamedTuple):
    """One day of the window (UTC): the pull requests whose newest review was made in it, by ending (every one of
    `ENDINGS`). `endings` IS `None` ON A DAY THAT IS NOT ON RECORD (`posted.window_days`): nobody was looking, which is
    not a zero."""
    day: dt.date
    endings: Optional[dict]


class Measured(NamedTuple):
    """What the window's pull requests measure beside their count: how many merged and how long that took from the first
    review ever made of each (`merged`, `median_s`: the median in seconds, `None` over none); how many are still open and
    when the one reviewed first was first reviewed (`open`, `oldest_open_at`, `None` with none open)."""
    merged: int
    median_s: Optional[float]
    open: int
    oldest_open_at: Any


def _source(installation_id: int, days: int, repo: str, q: str, scope: Optional[RepoScope]) -> tuple[str, list]:
    """`WITH … pulls AS (…) ` and its arguments: the population folded to one row a pull request, `p` to whoever selects
    from it. Three steps, each written once: the reviews grouped (`reviewed`), the fold's findings grouped the same way
    (`found`), and the two joined with the ending decided (`pulls`)."""
    where, args = records.reviews_where(installation_id, days, repo, "", q, scope=scope)
    fold, more = posted._folded(posted.Population(installation_id, days, repo, scope=scope))
    by_class = ", ".join(f"count(*) FILTER (WHERE {SEVERITY_WHERE[word]}) AS {word}" for word in SEVERITY_WORDS)
    classes = ", ".join(f"coalesce(f.{word}, 0) AS {word}" for word in SEVERITY_WORDS)
    changed, unchanged = posted.OUTCOME_WHERE["changed"], posted.OUTCOME_WHERE["unchanged"]
    return (
        "WITH reviewed AS ("
        "SELECT r.repo, r.pr, count(*) AS reviews, max(r.created_at) AS last_at, max(r.merged_at) AS merged_at, "
        "max(r.closed_at) AS closed_at, coalesce(bool_or(r.completed), false) AS ran, "
        f"(array_agg(r.review_id {_NEWEST}))[1] AS review_id, (array_agg(r.repository_id {_NEWEST}))[1] AS repository_id, "
        f"coalesce((array_agg(r.partial {_NEWEST}) FILTER (WHERE r.completed))[1], false) AS partial "
        "FROM reviews r " + where + " GROUP BY r.repo, r.pr), "
        f"found AS (SELECT f.repo, f.pr, count(*) AS shown, {by_class}, "
        f"count(*) FILTER (WHERE {changed}) AS changed, count(*) FILTER (WHERE {unchanged}) AS unchanged, "
        f"count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]} AND {unchanged}) AS unchanged_blocking "
        f"FROM {fold} GROUP BY f.repo, f.pr), "
        "pulls AS (SELECT p.repo, p.pr, p.repository_id, p.review_id, p.reviews, "
        # THE FIRST REVIEW EVER, whatever the window: the pull request's own rows, by the key `record_merge` stamps them by.
        "(SELECT min(e.created_at) FROM reviews e WHERE e.installation_id = %s AND e.repo = p.repo AND e.pr = p.pr) "
        "AS first_at, p.last_at, p.merged_at, p.closed_at, p.ran, p.partial, "
        f"{_ENDING} AS ending, coalesce(f.shown, 0) AS shown, coalesce(f.changed, 0) AS changed, "
        f"coalesce(f.unchanged, 0) AS unchanged, coalesce(f.unchanged_blocking, 0) AS unchanged_blocking, {classes} "
        "FROM reviewed p LEFT JOIN found f ON f.repo = p.repo AND f.pr = p.pr) ",
        [*args, *more, installation_id])


def listed(conn: Any, installation_id: int, *, days: int, repo: str = "", tab: str = "all", q: str = "", page_no: int = 1,
           size: int, scope: Optional[RepoScope] = None) -> PullList:
    """A page of the pull requests under `tab` (a key of `TABS`), with every tab's count from one statement. THE TOTAL IS
    THE ASKED TAB'S COUNT and the rows are filtered by that tab's own text, so a tab never says a number its list does not
    hold."""
    source, args = _source(installation_id, days, repo, q, scope)
    counts = conn.execute(
        source + "SELECT " + ", ".join(f"count(*) FILTER (WHERE {where})" for where in TABS.values()) + " FROM pulls p",
        args).fetchone()  # noqa: S608 - built from code
    tabs = dict(zip(TABS, map(int, counts)))
    total = tabs[tab]
    pages = max(1, -(-total // size))
    page_no = min(page_no, pages)
    rows = conn.execute(
        source + "SELECT p.* FROM pulls p WHERE " + TABS[tab] + _ORDER + " LIMIT %s OFFSET %s",  # noqa: S608
        args + [size, (page_no - 1) * size]).fetchall()
    return PullList([Pull(*row[:16], dict(zip(SEVERITY_WORDS, map(int, row[16:])))) for row in rows], total, pages,
                    page_no, tabs)


def by_day(conn: Any, installation_id: int, *, days: int, repo: str = "", scope: Optional[RepoScope] = None,
           installed_at: Optional[dt.datetime]) -> list:
    """The window's pull requests day by day (UTC), oldest first, every day drawn: each one in the day of its newest
    review, once, by its ending, so the days add up to `metrics.pull_requests_reviewed`. Which days are on record is
    `posted.window_days`'s, the rule the findings' days follow."""
    source, args = _source(installation_id, days, repo, "", scope)
    found: dict = {}
    for day, ending, count in conn.execute(
            source + "SELECT (p.last_at AT TIME ZONE 'UTC')::date, p.ending, count(*) FROM pulls p GROUP BY 1, 2",
            args).fetchall():  # noqa: S608 - built from code
        found.setdefault(day, dict.fromkeys(ENDINGS, 0))[str(ending)] = int(count)
    pop = posted.Population(installation_id, days, repo, scope=scope)
    return [DayPulls(day, found[day] if day in found else dict.fromkeys(ENDINGS, 0) if on_record else None)
            for day, on_record in posted.window_days(conn, pop, installed_at)]


def measured(conn: Any, installation_id: int, *, days: int, repo: str = "",
             scope: Optional[RepoScope] = None) -> Measured:
    """`Measured` over the window's pull requests. A merge is timed from the first review ever made of the pull request;
    one stamped before that review (reviewed only after it merged) has no time and is in neither count."""
    source, args = _source(installation_id, days, repo, "", scope)
    timed = "p.merged_at >= p.first_at"
    merged, median, still, oldest = conn.execute(
        source + f"SELECT count(*) FILTER (WHERE {timed}), "  # noqa: S608 - built from code
        f"percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM p.merged_at - p.first_at)) FILTER (WHERE {timed}), "
        "count(*) FILTER (WHERE p.ending = 'open'), min(p.first_at) FILTER (WHERE p.ending = 'open') FROM pulls p",
        args).fetchone()
    return Measured(int(merged), None if median is None else float(median), int(still), oldest)
