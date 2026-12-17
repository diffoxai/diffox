"""An account's dashboard through the API (2026-12-08, the ninth slice), under `/installations/{installation_id}`:
`GET …/dashboard`, what diffox caught in the period and how much of it the team fixed before the merge, by week and by
repository, and `GET …/dashboard/folders`, the same by the folders of the files the findings name. They read. Today's console
has no such page; this is the new console's.

`by_day` IS THE PERIOD DAY BY DAY (`posted.by_day`, added 2026-12-09 for the new console's opening page, whose one chart
draws a square a finding): every day of the window, each with what was posted in it and how those ended — lines changed
before the merge, merged unchanged and of those the blocking ones, still open. The days add up to the four figures. A day
before the account was installed is not on record: its counts are `null`, never the zero of a day somebody looked at.

THE FOUR FIGURES ARE THE OPENING PAGE'S, İNCELEMELER'S AND BULGULAR'S (`api_reviews.figures`, the summary's own read), so no
page counts one thing twice: the pull requests reviewed, the findings posted on them one per comment by class, the critical
ones merged unchanged, and the share fixed before the merge. Everything else counts over the same fold (`posted`): how long a
fix took where a later round saw it (`posted.time_to_fix`), the repositories with the most (`posted.by_repository`), and
thirteen weeks (`posted.trend`). The folders (`posted.by_folder`) are a repository's, each named with it, so `src` in two
repositories is two rows: the first `depth` directories of each finding's file, `FOLDERS_MOST` of them and the rest on one
row. They are read from the findings' files, where Depo günlüğü's risky files are read from the changes, and are named apart.

NO FIGURE HERE SAYS HOW OFTEN A FINDING WAS WRONG OR WHAT A REVIEW COST (the dashboard has
no noise figure). WHAT A FIGURE IS OVER IS ALWAYS SAID: a share is its two counts, and one over nothing is `null`; the time to
fix names how many findings it measured, and below `FIX_FLOOR` of them says no time at all; a week whose share stands on
fewer than `diary_analysis.JUDGED_FLOOR` merged findings has none, as Depo günlüğü's weekly bars.

AN OWNER COUNTS THE WHOLE ACCOUNT, A MEMBER THE REPOSITORIES GITHUB SHOWS THEM (`api_accounts.reader_scope`), as the
summary does; a list GitHub could not give counts nothing, every figure `null`. Weeks begin on Monday, in UTC.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import console, diary_analysis, posted, records
from diffox.service.api_accounts import account_of, reader_scope
from diffox.service.api_auth import authenticated, presented
from diffox.service.api_reviews import _whole_number, figures, window
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}
#: The fewest findings a time to fix is said over: fewer, and it says how many it measured and no time.
FIX_FLOOR = 10
#: How many repositories the dashboard names.
REPOSITORIES_MOST = 10
#: How many folders `…/dashboard/folders` names; the rest are counted on one row.
FOLDERS_MOST = 20


def _share(changed: int, judged: int, *, floor: int = 1) -> Optional[dict]:
    return {"numerator": changed, "denominator": judged} if judged >= floor else None


def fix_time(found: posted.FixTime) -> dict:
    """How long a fix took (`posted.FixTime`): how many it measured, and the median and the 90th percentile in seconds —
    `null` under `FIX_FLOOR` measured, never a time over two or three."""
    said = found.measured >= FIX_FLOOR
    return {"measured": found.measured, "median_s": found.median_s if said else None, "p90_s": found.p90_s if said else None}


def _folder_counts(found: Any) -> dict:
    """A folder's counts, or the rest's (`posted.FolderFound`, `posted.FolderRest`), in the API's words: the blocking class
    as `by_class` names it, those merged unchanged, and the share fixed before the merge of those the merge check read."""
    return {"caught": found.caught, "blocking": found.blocking, "merged_unchanged": found.unchanged,
            "fixed_before_merge": _share(found.changed, found.judged)}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the request the module's docstring names to the API's application."""

    @api.get("/installations/{installation_id}/dashboard")
    def _dashboard(request: Request, installation_id: int):
        """The dashboard over the period `days` names (`api_reviews.window`)."""
        raw = presented(request)
        days = window(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
        scope, said = reader_scope(family, account, github_request)
        answer: dict = {"scope": said, "days": days}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, "pull_requests_reviewed": None, "findings_on_prs": None, "by_class": None,
                                 "critical_merged_unchanged": None, "fixed_before_merge": None,
                                 "fixed_before_merge_previous": None, "time_to_fix": None, "by_repository": None,
                                 "by_day": None, "trend": None}, headers=_NO_STORE)
        before = row is not None and console._window_before_on_record(row[1], now(), days)
        pop = posted.Population(installation_id, days, scope=scope)
        with connect() as conn:
            shown = figures(conn, installation_id, days=days, repository="", scope=scope, before=before)
            took = posted.time_to_fix(conn, pop)
            repositories = posted.by_repository(conn, pop, most=REPOSITORIES_MOST)
            daily = posted.by_day(conn, pop, None if row is None else row[1])
            weeks = posted.trend(conn, installation_id, scope=scope)
        # THE 👍 SHARE IS THE SUMMARY'S AND NOT THE DASHBOARD'S: the four figures are the pages' own, and nothing else.
        del shown["positive_reaction"]
        return JSONResponse({
            **answer, **shown,
            "time_to_fix": fix_time(took),
            "by_repository": [{"repository": {"repository_id": r.repository_id, "full_name": r.repo}, "caught": r.caught,
                               "fixed_before_merge": _share(r.changed, r.judged)} for r in repositories],
            "by_day": [{"day": d.day.isoformat(), "caught": d.caught, "changed": d.changed, "unchanged": d.unchanged,
                        "unchanged_blocking": d.unchanged_blocking, "open": d.open} for d in daily],
            "trend": [{"week_start": w.week_start.isoformat(), "caught": w.caught,
                       "fixed_before_merge": _share(w.changed, w.judged, floor=diary_analysis.JUDGED_FLOOR)}
                      for w in weeks],
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/dashboard/folders")
    def _folders(request: Request, installation_id: int):
        """The folders over the period `days` names, at the `depth` asked (`posted.FOLDER_DEPTHS`, `posted.FOLDER_DEPTH`
        when none is): a depth it does not offer is `400`, never the nearest one."""
        raw = presented(request)
        days = window(request)
        depth = _whole_number(request, "depth", posted.FOLDER_DEPTH, min(posted.FOLDER_DEPTHS), max(posted.FOLDER_DEPTHS))
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, _row = account_of(conn, family.family_id, installation_id)
        scope, said = reader_scope(family, account, github_request)
        answer: dict = {"scope": said, "days": days, "depth": depth}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, "folders": None, "rest": None}, headers=_NO_STORE)
        with connect() as conn:
            named, rest = posted.by_folder(conn, posted.Population(installation_id, days, scope=scope), depth=depth,
                                           most=FOLDERS_MOST)
        return JSONResponse({
            **answer,
            "folders": [{"repository": {"repository_id": f.repository_id, "full_name": f.repo}, "folder": f.folder,
                         **_folder_counts(f)} for f in named],
            "rest": None if rest is None else {"folders": rest.folders, **_folder_counts(rest)},
        }, headers=_NO_STORE)
