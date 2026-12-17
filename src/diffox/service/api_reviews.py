"""An account's reviews, their findings and the figures its pages draw through the API (2026-12-07, the fourth slice), under
`/installations/{installation_id}`: `GET …/reviews`, `GET …/reviews.csv`, `GET …/reviews/{review_id}`,
`GET …/reviews/{review_id}/findings`, `GET …/findings` and `GET …/summary`. Every one reads, and nothing is written.

EVERY ROLE READS, AND A MEMBER READS ONLY THE REPOSITORIES GITHUB SHOWS THEM.
An owner reads every repository of the account, the ones GitHub no longer lists included, as
today's İncelemeler does. A member reads what their own token lists (`diary_access.visible_repositories`, kept for
`diary.VISIBLE_TTL_S` per token), and the rows, the counts, the figures, the repositories offered and the CSV are all read
through that one condition (`records.reader_scope`, the rule today's console reads too), so no count says more than the
list beneath it. A review of a repository outside it answers `404`, the answer a review that does not exist gets. How many repositories are kept from a member is said nowhere. The role is
the one kept with the sign-in (`api_accounts.account_of`), as every read takes it.

A LIST GITHUB COULD NOT GIVE IS SAID, NEVER READ AS EMPTY. The list answers `scope.state: "unreadable"` with no rows and
`null` counts, never `0`; the CSV and one review, which cannot say so in their own shape, answer `503 github_unavailable`.
The condition a failed read leaves is `records.NO_REPOSITORIES` (`records.reader_scope`), which reads nothing, so a path
that forgot to say it still shows nothing. A list GitHub went on past is read as far as it was read: `scope.state: "cut"`.

WHAT IS READ IS TODAY'S CONSOLE'S, BY ITS OWN QUERIES: the list is `records.review_list`, a row's findings
`posted.by_review`, the sheet `console_reviews.customer_csv`, a review `records.review_for` with `panel.review_details` and
`panel.review_notice`, its findings `posted.of_review`, Bulgular's list `posted.listed` under `posted.tally`'s counts, and
the figures `posted.tally` and `metrics.pull_requests_reviewed`. WHAT A CUSTOMER IS NEVER TOLD STAYS UNTOLD: a finding diffox
kept off the pull request, neither its text nor its count (`records.SHOWN_ON_PR`); the per-review cap; which agents a
review lost, which is a count alone; and what a review cost.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from diffox.comment import badges
from diffox.service import (api_store, console, console_findings, console_reviews, metrics, panel, posted, products,
                            records)
from diffox.service.api import SCOPE_HEADER, Problem
from diffox.service.api_accounts import account_of, reader_scope
from diffox.service.api_auth import GITHUB_RETRY_S, _instant, authenticated, presented
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}
#: The window a list reads when the request names none, today's console's.
DEFAULT_DAYS = 30
#: A page's rows when the request names no size (the contract's 1.6), and the most it may name.
PAGE_SIZE, PAGE_SIZE_MOST = 25, 100
#: The tabs a list counts, by the name its answer gives each and the key `records.ReviewList.chips` counts it under.
_TABS = {"all": "", "critical": "critical", "unchanged": "unchanged", "partial": "partial"}
#: Why a review ended without running, in the API's words, by the key `records.settle` stored: the keys
#: `console_reviews.settled_word` words for today's console. A key no writer knows reads `nothing_posted`, the console's
#: "nothing posted", which is true of every ending there is.
_STOPPED = {"paused": "paused", "capped": "limit_reached", "already_paid": "could_not_publish",
            "empty": "nothing_to_review", "moved": "newer_commit", "abandoned": "newer_commit",
            "not_allowed": "account_not_enabled", "timed_out": "did_not_finish", "already_reviewed": "already_reviewed",
            "key_refused": "key_refused", "key_no_credit": "key_no_credit", "no_key": "no_key"}
NOTHING_POSTED = "nothing_posted"


def state_of(settled: Any, completed: Any, partial: Any) -> tuple[str, Optional[str]]:
    """A review's `state` and, for one that ended without running, why (`stopped_because`). THE CASE IS
    `records.review_ending`'s, the one decision of a review's ending that today's rows read: `settled` is `stopped`, then
    `running` and `partial`, and the three cases a finished review splits into there are one state here, so what was
    published, and what was kept back, is not asked."""
    case = records.review_ending(settled=settled, completed=bool(completed), partial=bool(partial), held=0, published=0)
    if case == "settled":
        key = str(settled)
        return "stopped", _STOPPED[key] if key in _STOPPED else NOTHING_POSTED
    return {"running": "running", "partial": "partial"}.get(case, "finished"), None


def _repository(name: Any, repository_id: Optional[int]) -> dict:
    return {"repository_id": repository_id, "full_name": str(name)}


def row(r: console_reviews.ReviewRow, found: posted.ReviewFound, repository_id: Optional[int]) -> dict:
    """One review of the list. `findings` are what the review posted on the pull request, one per comment and by class
    (`posted.by_review`, the count its own findings list), and `null` for a review that did not complete, which today's
    row dashes: it has nothing to count yet."""
    state, because = state_of(r.settled, r.completed, r.partial)
    return {
        "review_id": r.review_id,
        "repository": _repository(r.repo, repository_id),
        "pr": int(r.pr),
        "created_at": _instant(r.created_at),
        "state": state,
        "stopped_because": because,
        "findings": ({**{word: int(found.classes[word]) for word in badges.SEVERITY_WORDS}, "total": int(found.shown)}
                     if r.completed else None),
        "merged_unchanged": int(found.unchanged),
    }


def finding(f: posted.Folded) -> dict:
    """One finding shown on the pull request (`posted.of_review`'s, one per comment). Never its text, which the database
    keeps for findings it may also have kept back; never the agent that wrote it, which is a category here."""
    severity = badges.severity_word(f.severity)
    return {
        "finding_ref": f"{f.review_id}:{int(f.seq)}",
        "severity": severity or None,
        "category": f.category,
        "file": f.file,
        "line": f.line,
        "end_line": f.end,
        "comment_url": (f"https://github.com/{f.repo}/pull/{int(f.pr)}#discussion_r{int(f.comment_id)}"
                        if f.comment_id else None),
        "outcome": f.outcome,
        "reactions": {"up": f.up, "down": f.down},
    }


def review(found: Any, shown: list, repository_id: Optional[int]) -> dict:
    """One review, from a `records.review_for` row `found` and the findings it showed (`shown`, `posted.of_review`'s): what
    today's review page says of it, as facts. EVERY MEASUREMENT IS `null` WHERE THE RECORD DOES NOT CARRY IT
    (`panel.review_details`), never a zero."""
    agents = badges.review_has_agents(panel.review_funnel(found))
    d = panel.review_details(found, agents=agents)
    repo, pr, seconds = found[1], int(found[2]), found[6]
    state, because = state_of(found[9], found[7], found[8])
    notice = panel.review_notice(found, agents=agents)
    ups = [int(f.up) for f in shown if f.up is not None]
    return {
        "review_id": found[0],
        "repository": _repository(repo, repository_id),
        "pr": pr,
        "pr_url": f"https://github.com/{repo}/pull/{pr}",
        "head_sha": found[3] or None,
        "created_at": _instant(found[4]),
        "took_s": None if seconds is None else int(round(float(seconds))),
        # THE PRODUCT BY ITS PRICE TAG (`products.review_product`), by the name a customer chooses between.
        "product": products.ULTRA if products.review_product(found[17]) == products.NAMES[products.ULTRA] else "diffox",
        "state": state,
        "stopped_because": because,
        "merged_at": None if found[14] is None else _instant(found[14]),
        "closed_at": None if found[15] is None else _instant(found[15]),
        "notice": None if notice is None else {"code": notice[0], **({"files": notice[1]} if notice[1] else {})},
        # `null`, NOT 0, WHEN NO REACTION SCAN HAS READ ANY OF ITS COMMENTS: nobody was asked.
        "posted": {"count": len(shown), "positive_reactions": sum(ups) if ups else None},
        "details": {
            # A COUNT, NEVER A NAME (the reader is not told which agents a review skipped), and only for a review that ran
            # agents; one that read its change in units counts the files it could not read instead.
            "agents": {"ran": d.agents_ran, "did_not_run": d.agents_dead} if agents else None,
            "files_not_read": None if agents else d.agents_dead,
            # NO RATIO OVER NOTHING: a diff with no file to read has no `files_read`, as today's card draws no row for it.
            "files_read": {"read": d.files_read, "of": d.files_total} if d.files_read is not None and d.files_total
            else None,
            "model_calls": None if d.calls is None else {"count": d.calls, "at_least": not d.calls_whole},
            "verification": None if d.verified is None else "completed" if d.verified else "not_completed",
            "rules_file": {"state": "not_recorded" if d.rules_file is None else "found" if d.rules_file else "not_found",
                           "path": d.rules_file or None, "rules_read": d.rules if d.rules_file else None},
        },
    }


def _whole_number(request: Request, name: str, default: int, least: int, most: Optional[int] = None) -> int:
    """A whole-number query parameter, `default` when it is absent, or a `400` naming it."""
    sent = request.query_params.get(name)
    if sent is None:
        return default
    try:
        value = int(sent.strip())
    except ValueError:
        value = None
    if value is None or value < least or (most is not None and value > most):
        raise Problem(400, "validation_failed", fields=[{"name": name, "code": "out_of_range"}])
    return value


def window(request: Request) -> int:
    """The `days` a request names, `DEFAULT_DAYS` when it names none, or `400 invalid_window` for one no list offers."""
    sent = request.query_params.get("days")
    days = DEFAULT_DAYS
    if sent is not None:
        try:
            days = int(sent.strip())
        except ValueError:
            days = -1
        if days not in metrics.WINDOWS:
            raise Problem(400, "invalid_window", detail="days is 7, 30 or 90", offered=list(metrics.WINDOWS))
    return days


def choice(request: Request, name: str, offered: tuple) -> str:
    """A query parameter that names one of `offered`, `""` when it is absent, or a `400` naming it."""
    sent = (request.query_params.get(name) or "").strip()
    if sent and sent not in offered:
        raise Problem(400, "validation_failed", fields=[{"name": name, "code": "not_offered"}])
    return sent


def search(request: Request) -> str:
    """The request's search (`q`), `""` when absent, read as every search box reads one (`records.search_text`) — but one
    longer than a search box takes (`records.SEARCH_MAX`) or with a NUL is `400`, never cut: a search cut short is a shorter
    text, which finds more than the one asked. THE ONE READING of a search for
    every request that takes one: İncelemeler, Bulgular, the timeline and the search across accounts."""
    sent = (request.query_params.get("q") or "").strip()
    if len(sent) > records.SEARCH_MAX or "\x00" in sent:
        raise Problem(400, "validation_failed", fields=[{"name": "q", "code": "invalid"}])
    return records.search_text(sent)


def filters(request: Request) -> tuple[int, str, str, str]:
    """`(days, repository, status, q)` as the request names them. ASKED, NEVER WIDENED: today's console reads a window or a
    tab it does not know as its default, and the API refuses one, so a console's mistake is not a list of something else.
    `repository` is a repository's `owner/name` as the list names it; `q` is `search`'s."""
    days = window(request)
    status = choice(request, "status", console.CUSTOMER_STATUSES)
    repository = (request.query_params.get("repository") or "").strip()
    return days, repository, status, search(request)


#: What Bulgular's three controls offer, by the query parameter that asks for each: the console's own tabs and chips
#: (`console_findings.CLASS_TABS`, `OUTCOME_TABS`, and every category the fold folds a lens to), so what a tab offers and
#: what the API takes are one set.
_FINDING_CHOICES = {"class": tuple(k for k in console_findings.CLASS_TABS if k),
                    "outcome": tuple(k for k in console_findings.OUTCOME_TABS if k),
                    "category": (*badges.LITE_CATEGORIES, posted.UNCATEGORISED)}


def listed_finding(f: posted.Folded, repository_id: Optional[int]) -> dict:
    """One finding of Bulgular's list: `finding`'s, with the review it came from."""
    return {**finding(f), "review_id": f.review_id, "repository": _repository(f.repo, repository_id), "pr": int(f.pr),
            "created_at": _instant(f.created_at)}


#: The figures `figures` answers, by name: what a request that could count nothing answers `null` for, each of them.
FIGURES = ("pull_requests_reviewed", "findings_on_prs", "by_class", "critical_merged_unchanged", "fixed_before_merge",
           "fixed_before_merge_previous", "positive_reaction")


def reviewed_pair(conn: Any, installation_id: int, *, days: int, repository: str, scope: Optional[records.RepoScope],
                  before: bool) -> dict:
    """The distinct pull requests the window's reviews were of (`metrics.pull_requests_reviewed`), beside the count over
    the window before when `before` and `null` otherwise. ONE READING for the summary's figure (`figures`) and the one
    İncelemeler's days add up to (`api_pulls`)."""
    def reviewed(shift: int) -> int:
        return metrics.pull_requests_reviewed(conn, installation_id=installation_id, days=days, before=shift,
                                              repo=repository, scope=scope)

    return {"current": reviewed(0), "previous": reviewed(days) if before else None}


def figures(conn: Any, installation_id: int, *, days: int, repository: str, scope: Optional[records.RepoScope],
            before: bool) -> dict:
    """THE FIGURES THE OPENING PAGE, İNCELEMELER AND BULGULAR DRAW, from one read: the distinct pull requests reviewed
    (`metrics.pull_requests_reviewed`) and the findings posted on them one per comment (`posted.tally`), each beside its
    count over the window before when `before` (the account was installed for all of it, `console._window_before_on_record`)
    and `null` otherwise; the posted findings by class; the critical ones merged unchanged; and two shares, each as its two
    counts and `null` where its denominator would be nothing: those fixed before the merge of the ones the merge check
    read (`posted.Tally.fixed`), and those that drew a 👍 of the ones a reaction scan read (`posted.Tally.reacted`). THE
    SHARE FIXED BEFORE THE MERGE IS SAID FOR THE WINDOW BEFORE TOO (`fixed_before_merge_previous`, 2026-12-09), so a page
    can say which way it moved: its two counts under the same rule, `null` where that window is not on record or the
    merge check read nothing in it — never a share over nothing, and never a 0 for a window nobody measured."""
    pop = posted.Population(installation_id, days, repository, scope=scope)
    tally = posted.tally(conn, pop)
    earlier = posted.tally(conn, pop._replace(before=days)) if before else None
    changed, judged = tally.fixed
    reacted = tally.reacted
    return {
        "pull_requests_reviewed": reviewed_pair(conn, installation_id, days=days, repository=repository, scope=scope,
                                                before=before),
        "findings_on_prs": {"current": int(tally.classes[""]),
                            "previous": int(earlier.classes[""]) if earlier is not None else None},
        "by_class": {word: int(tally.classes[word]) for word in badges.SEVERITY_WORDS},
        "critical_merged_unchanged": int(tally.critical_unchanged),
        "fixed_before_merge": {"numerator": int(changed), "denominator": int(judged)} if judged else None,
        "fixed_before_merge_previous": ({"numerator": int(earlier.fixed[0]), "denominator": int(earlier.fixed[1])}
                                        if earlier is not None and earlier.fixed[1] else None),
        "positive_reaction": None if reacted is None else {"numerator": int(reacted[0]), "denominator": int(reacted[1])},
    }


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the requests the module's docstring names to the API's application. `github_request` is what a member's
    repositories are asked of GitHub through, with their own token."""

    def _reader(raw: str, installation_id: int) -> tuple[api_store.Family, api_store.Account, Optional[tuple]]:
        """The sign-in behind `raw`, its account `installation_id` as kept with it and the account's row (`None` while it
        is arriving), or `account_of`'s refusals."""
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
        return family, account, row

    def _scope(family: api_store.Family, account: api_store.Account) -> tuple[Optional[records.RepoScope], dict]:
        """What the reader may read and how the answer says so (`api_accounts.reader_scope`), asked after the connection
        is given back."""
        return reader_scope(family, account, github_request)

    def _readable(said: dict) -> None:
        """Nothing for a scope that was read; `503 github_unavailable` for one that was not, from a request whose answer
        has no room to say so (the CSV, one review). A SCOPE GITHUB CUT SHORT IS READ AS FAR AS IT WENT, and the CSV says so
        beside its file (`SCOPE_HEADER`), where a list says it in its body."""
        if said["state"] == records.SCOPE_UNREADABLE:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)

    @api.get("/installations/{installation_id}/reviews")
    def _reviews(request: Request, installation_id: int):
        """The account's reviews, newest first, a page at a time, with each tab's count under the same window, repository
        and search, and the repositories the window's reviews name."""
        raw = presented(request)
        family, account, _row = _reader(raw, installation_id)
        days, repository, status, q = filters(request)
        page_no = _whole_number(request, "page", 1, 1)
        size = _whole_number(request, "page_size", PAGE_SIZE, 1, PAGE_SIZE_MOST)
        scope, said = _scope(family, account)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "days": days, "items": [], "page": 1, "page_size": size, "total": None,
                                 "pages": None, "tabs": None, "repositories": None}, headers=_NO_STORE)
        with connect() as conn:
            listed = records.review_list(conn, installation_id, days=days, repo=repository, status=status, q=q,
                                         page_no=page_no, size=size, scope=scope)
            rows = [console_reviews.ReviewRow.of(found) for found in listed.rows]
            found = posted.by_review(conn, [r.review_id for r in rows])
            ids = records.repository_ids(conn, installation_id, [r.review_id for r in rows])
            # THE REPOSITORIES OFFERED ARE THE WINDOW'S, UNDER THE SCOPE, and never the one the request named:
            # `review_list` adds that one for today's select, which shows what a bookmark asked.
            offered = records.review_repositories(conn, installation_id, days, scope=scope)
        chips = listed.chips
        return JSONResponse({
            "scope": said,
            "days": days,
            "items": [row(r, found[r.review_id], ids[r.review_id] if r.review_id in ids else None) for r in rows],
            "page": listed.page_no,
            "page_size": size,
            "total": listed.total,
            "pages": listed.pages,
            "tabs": {name: int(chips[key]) for name, key in _TABS.items()},
            "repositories": offered,
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/reviews.csv")
    def _reviews_csv(request: Request, installation_id: int):
        """The list under the same filters, every page of it, as today's console's sheet: its columns, its file name."""
        raw = presented(request)
        family, account, _row = _reader(raw, installation_id)
        days, repository, status, q = filters(request)
        scope, said = _scope(family, account)
        _readable(said)
        where, args = records.reviews_where(installation_id, days, repository, status, q, scope=scope)
        with connect() as conn:
            rows = conn.execute(records.REVIEW_COLUMNS + where + records.REVIEW_ORDER, args).fetchall()
        # HOW WELL THE READER'S REPOSITORIES WERE READ RIDES BESIDE THE FILE: a sheet has no body to say `scope.state` in, and
        # one made from a list GitHub cut short lacks the reviews of the repositories that were not read. Without this a
        # person saved a sheet that looked whole.
        return Response(console_reviews.customer_csv(rows, panel.reviews_csv), media_type="text/csv; charset=utf-8",
                        headers={**_NO_STORE, SCOPE_HEADER: said["state"], "Content-Disposition":
                                 f'attachment; filename="diffox-reviews-{installation_id}-{days}d.csv"'})

    def _one(request: Request, installation_id: int, review_id: str) -> tuple[Any, list, Optional[int]]:
        """The review `review_id` of the account, read under the reader's scope, its shown findings and its repository's
        id; `404` for a review that is not there for them."""
        raw = presented(request)
        family, account, _row = _reader(raw, installation_id)
        scope, said = _scope(family, account)
        _readable(said)
        with connect() as conn:
            found = records.review_for(conn, installation_id, review_id, scope=scope)
            if found is None:
                raise Problem(404, "not_found")
            shown = posted.of_review(conn, installation_id, review_id)
            ids = records.repository_ids(conn, installation_id, [review_id])
        return found, shown, ids[review_id] if review_id in ids else None

    @api.get("/installations/{installation_id}/reviews/{review_id}")
    def _review(request: Request, installation_id: int, review_id: str):
        """One review: what it reviewed, how it ended, what it posted and how it ran."""
        found, shown, repository_id = _one(request, installation_id, review_id)
        return JSONResponse(review(found, shown, repository_id), headers=_NO_STORE)

    @api.get("/installations/{installation_id}/reviews/{review_id}/findings")
    def _review_findings(request: Request, installation_id: int, review_id: str):
        """The findings one review showed on the pull request, by file and line."""
        _found, shown, _repository_id = _one(request, installation_id, review_id)
        return JSONResponse({"items": [finding(f) for f in shown]}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/findings")
    def _findings(request: Request, installation_id: int):
        """Bulgular: the findings shown on pull requests, newest review first, a page at a time, under the window, the
        repository, a class, an outcome, a category and a search, with what each of the three controls would list under the
        other two, and the repositories the window's reviews name."""
        raw = presented(request)
        family, account, _row = _reader(raw, installation_id)
        days = window(request)
        repository = (request.query_params.get("repository") or "").strip()
        cls, outcome, category = (choice(request, name, offered) for name, offered in _FINDING_CHOICES.items())
        q = search(request)
        page_no = _whole_number(request, "page", 1, 1)
        size = _whole_number(request, "page_size", PAGE_SIZE, 1, PAGE_SIZE_MOST)
        scope, said = _scope(family, account)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "days": days, "items": [], "page": 1, "page_size": size, "total": None,
                                 "pages": None, "counts": None, "repositories": None}, headers=_NO_STORE)
        with connect() as conn:
            pop = posted.Population(installation_id, days, repository, scope=scope)
            counted = posted.tally(conn, pop, cls=cls, outcome_=outcome, cat=category, q=q)
            pages = max(1, -(-counted.shown // size))
            page_no = min(page_no, pages)
            rows = posted.listed(conn, pop, cls=cls, outcome_=outcome, cat=category, q=q, limit=size,
                                 offset=(page_no - 1) * size)
            ids = records.repository_ids(conn, installation_id, [f.review_id for f in rows])
            offered = records.review_repositories(conn, installation_id, days, scope=scope)
        return JSONResponse({
            "scope": said,
            "days": days,
            "items": [listed_finding(f, ids[f.review_id] if f.review_id in ids else None) for f in rows],
            "page": page_no,
            "page_size": size,
            "total": int(counted.shown),
            "pages": pages,
            "counts": {
                "classes": {"all": int(counted.classes[""]),
                            **{word: int(counted.classes[word]) for word in badges.SEVERITY_WORDS}},
                "outcomes": {"all": int(counted.outcomes[""]),
                             **{key: int(counted.outcomes[key]) for key in posted.OUTCOMES}},
                "categories": [{"category": key, "count": int(n)} for key, n in counted.categories],
            },
            "repositories": offered,
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/summary")
    def _summary(request: Request, installation_id: int):
        """The figures the opening page, İncelemeler and Bulgular draw (`figures`), under the window and a repository. A
        list GitHub could not give counts nothing: every figure is `null`, and `scope.state` says why."""
        raw = presented(request)
        family, account, row = _reader(raw, installation_id)
        days = window(request)
        repository = (request.query_params.get("repository") or "").strip()
        scope, said = _scope(family, account)
        answer: dict = {"scope": said, "days": days}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, **dict.fromkeys(FIGURES)}, headers=_NO_STORE)
        # THE WINDOW BEFORE IS COUNTED ONLY WHERE THE ACCOUNT WAS HERE FOR ALL OF IT, by today's console's own rule.
        before = row is not None and console._window_before_on_record(row[1], now(), days)
        with connect() as conn:
            answer.update(figures(conn, installation_id, days=days, repository=repository, scope=scope, before=before))
        return JSONResponse(answer, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/findings/summary")
    def _findings_summary(request: Request, installation_id: int):
        """What Bulgular draws above its list (2026-12-10, the new console's), under the window and a repository: the
        figures (`figures`, the summary's own, so no page counts one thing twice), the findings BY CATEGORY with how each
        category's ended (`posted.by_category`), and the ones THAT MERGED UNCHANGED BY THE REACTION THEY DREW
        (`posted.unchanged_by_reaction`): wrong, right and let through, or not looked at. `unread` there is a comment no
        reaction scan has read yet, which is not a comment nobody reacted to. A list GitHub could not give counts nothing."""
        raw = presented(request)
        family, account, row = _reader(raw, installation_id)
        days = window(request)
        repository = (request.query_params.get("repository") or "").strip()
        scope, said = _scope(family, account)
        answer: dict = {"scope": said, "days": days}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, **dict.fromkeys(FIGURES), "by_category": None, "unchanged_by_reaction": None},
                                headers=_NO_STORE)
        before = row is not None and console._window_before_on_record(row[1], now(), days)
        pop = posted.Population(installation_id, days, repository, scope=scope)
        with connect() as conn:
            answer.update(figures(conn, installation_id, days=days, repository=repository, scope=scope, before=before))
            categories = posted.by_category(conn, pop)
            reactions = posted.unchanged_by_reaction(conn, pop)
        return JSONResponse({
            **answer,
            "by_category": [{"category": c.category, "caught": c.caught, "changed": c.changed, "unchanged": c.unchanged,
                             "unchanged_blocking": c.unchanged_blocking, "open": c.open} for c in categories],
            "unchanged_by_reaction": {key: {"count": found.count, "blocking": found.blocking}
                                      for key, found in reactions.items()},
        }, headers=_NO_STORE)
