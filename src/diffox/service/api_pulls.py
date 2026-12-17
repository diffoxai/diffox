"""An account's reviewed pull requests through the API (2026-12-09), under `/installations/{installation_id}`, for the new
console's İncelemeler, which lists pull requests where `…/reviews` lists reviews:

`GET …/pulls` is one row a pull request, the one reviewed last first, a page at a time (`reviewed_pulls.listed`): its
repository and number, how many reviews the window holds of it and which is the newest, when it was first reviewed and
last, when it merged or closed, its ENDING (`reviewed_pulls.ENDINGS`), and its findings shown on the pull request by class
with what the merge check said of them (`merge_check`, `null` where it said nothing). Each tab's count rides with the page, under the same window, repository and search.
`GET …/pulls/summary` is what the page draws above the list (`reviewed_pulls.by_day`, `reviewed_pulls.measured`): every day
of the period with the pull requests reviewed in it by ending, how long a merge took from the first review, how many are
still open and since when, and how long a fix took (the dashboard's figure, `api_dashboard.fix_time`).

A TITLE IS NOT HERE: the server keeps none, and the console reads them live as the person reading (`api_search`'s
`…/github/pull-titles`), as it does for the reviews.

THE DAYS ADD UP TO THE PULL REQUESTS REVIEWED, the summary's own figure (`api_reviews.reviewed_pair`), because both read
one population. A DAY BEFORE THE ACCOUNT WAS INSTALLED IS NOT ON RECORD: its `by_ending` is `null`, never zeros. A TIME IS
SAID OVER WHAT IT MEASURED, and under `api_dashboard.FIX_FLOOR` pull requests it says how many and no time.

AN OWNER READS THE WHOLE ACCOUNT, A MEMBER THE REPOSITORIES GITHUB SHOWS THEM (`api_accounts.reader_scope`); a list
GitHub could not give lists nothing and counts nothing, every figure `null`.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import api_dashboard, console, posted, records, reviewed_pulls
from diffox.service.api_accounts import account_of, reader_scope
from diffox.service.api_auth import _instant, authenticated, presented
from diffox.service.api_reviews import (PAGE_SIZE, PAGE_SIZE_MOST, _repository, _whole_number, choice, reviewed_pair,
                                        search, window)
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}


def _when(at: Any) -> Optional[str]:
    return None if at is None else _instant(at)


def merge_check(p: reviewed_pulls.Pull) -> Optional[dict]:
    """What the merge check said of a pull request's findings: how many it gave a word on (`judged`), and of them the ones
    whose lines were changed before the merge, the ones that merged as they were written, and the blocking ones among
    those. `null` WHERE IT GAVE NO WORD ON ANY: a pull request still open, closed without merging, never
    read, or merged and not checked yet has no count of unchanged findings, and a 0 there would say none merged unchanged.
    The findings it has no word on are what is left of `findings.total`."""
    judged = int(p.changed) + int(p.unchanged)
    if not judged:
        return None
    return {"judged": judged, "changed": int(p.changed), "unchanged": int(p.unchanged),
            "unchanged_blocking": int(p.unchanged_blocking)}


def pull(p: reviewed_pulls.Pull) -> dict:
    """One pull request of the list. `findings` are what its reviews showed on it, one per comment and by class, and
    `null` where no review of it ran and nothing is shown: nobody read it, so it has nothing to count. `at_merge` is
    `merge_check`'s."""
    return {
        "repository": _repository(p.repo, None if p.repository_id is None else int(p.repository_id)),
        "pr": int(p.pr),
        "review_id": str(p.review_id),
        "reviews": int(p.reviews),
        "first_review_at": _instant(p.first_at),
        "last_review_at": _instant(p.last_at),
        "merged_at": _when(p.merged_at),
        "closed_at": _when(p.closed_at),
        "ending": str(p.ending),
        "partial": bool(p.partial),
        "findings": {**p.classes, "total": int(p.shown)} if p.ran or p.shown else None,
        "at_merge": merge_check(p),
    }


def merge_time(found: reviewed_pulls.Measured) -> dict:
    """How long a merge took from the first review: how many pull requests it measured and the median in seconds, `null`
    under the floor a time to fix is said over (`api_dashboard.FIX_FLOOR`), never a time over two or three."""
    said = found.merged >= api_dashboard.FIX_FLOOR
    return {"measured": found.merged, "median_s": found.median_s if said else None}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the two requests the module's docstring names to the API's application."""

    def _account(request: Request, installation_id: int) -> tuple:
        """The sign-in's family, its account `installation_id` and the account's row (`None` while it is arriving), or
        `account_of`'s refusals."""
        raw = presented(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
        return family, account, row

    def _asked(request: Request) -> tuple[int, str]:
        """`(days, repository)` as the request names them: a period the lists offer, or `400`."""
        return window(request), (request.query_params.get("repository") or "").strip()

    @api.get("/installations/{installation_id}/pulls")
    def _pulls(request: Request, installation_id: int):
        """The account's reviewed pull requests under the tab asked (`tab`, one of `reviewed_pulls.TABS`; every one when
        absent), with each tab's count and the repositories the window's reviews name."""
        family, account, _row = _account(request, installation_id)
        days, repository = _asked(request)
        tab = choice(request, "tab", tuple(reviewed_pulls.TABS)) or "all"
        q = search(request)
        page_no = _whole_number(request, "page", 1, 1)
        size = _whole_number(request, "page_size", PAGE_SIZE, 1, PAGE_SIZE_MOST)
        scope, said = reader_scope(family, account, github_request)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "days": days, "items": [], "page": 1, "page_size": size, "total": None,
                                 "pages": None, "tabs": None, "repositories": None}, headers=_NO_STORE)
        with connect() as conn:
            found = reviewed_pulls.listed(conn, installation_id, days=days, repo=repository, tab=tab, q=q,
                                          page_no=page_no, size=size, scope=scope)
            offered = records.review_repositories(conn, installation_id, days, scope=scope)
        return JSONResponse({
            "scope": said,
            "days": days,
            "items": [pull(p) for p in found.rows],
            "page": found.page_no,
            "page_size": size,
            "total": found.total,
            "pages": found.pages,
            "tabs": found.tabs,
            "repositories": offered,
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/pulls/summary")
    def _summary(request: Request, installation_id: int):
        """What İncelemeler draws above its list, over the period and the repository asked."""
        family, account, row = _account(request, installation_id)
        days, repository = _asked(request)
        scope, said = reader_scope(family, account, github_request)
        answer: dict = {"scope": said, "days": days}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, "pull_requests_reviewed": None, "by_day": None, "first_review_to_merge": None,
                                 "open": None, "time_to_fix": None}, headers=_NO_STORE)
        installed_at = None if row is None else row[1]
        before = row is not None and console._window_before_on_record(installed_at, now(), days)
        with connect() as conn:
            reviewed = reviewed_pair(conn, installation_id, days=days, repository=repository, scope=scope, before=before)
            daily = reviewed_pulls.by_day(conn, installation_id, days=days, repo=repository, scope=scope,
                                          installed_at=installed_at)
            found = reviewed_pulls.measured(conn, installation_id, days=days, repo=repository, scope=scope)
            took = posted.time_to_fix(conn, posted.Population(installation_id, days, repository, scope=scope))
        return JSONResponse({
            **answer,
            "pull_requests_reviewed": reviewed,
            "by_day": [{"day": d.day.isoformat(), "by_ending": d.endings} for d in daily],
            "first_review_to_merge": merge_time(found),
            "open": {"count": found.open, "oldest_first_review_at": _when(found.oldest_open_at)},
            "time_to_fix": api_dashboard.fix_time(took),
        }, headers=_NO_STORE)
