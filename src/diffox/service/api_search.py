"""The search across a person's accounts, and what the API reads live from GitHub for a page (2026-12-08, the fourth slice's
third part): `GET /search`, and under `/installations/{installation_id}` `GET …/github/pull-titles`,
`GET …/github/finding-sentences` and `GET …/github/finding-lines`. Every one reads, and nothing is written.

THE READER'S SCOPE EVERYWHERE (`api_accounts.reader_scope`, the rule every other read takes): an owner reads every
repository of an account, a member what GitHub shows them. The search reads each account through its own reader's
scope, and an account whose list GitHub could not give leaves the whole search unread, as today's console's search does:
`scope.state: "unreadable"` and no results, never fewer accounts searched in silence.

WHAT IS READ FROM GITHUB IS ASKED WITH THE PERSON'S OWN TOKEN, NEVER THE APP'S, AND KEPT NOWHERE: not in the database, a
file or a log line, as today's console reads the same two things (`github.pull_titles`, `github.finding_sentences`). Only
what the account has is asked about: a title of a pull request in a repository the account reviewed and the reader may
read (`records.reviewed_names`), and a sentence of a finding the account showed on a pull request
(`posted.shown_comments`). THE LINES A FINDING IS ABOUT ARE READ THE SAME WAY (`…/github/finding-lines`, for the new
console's finding block): the file at the commit the finding's round reviewed
(`posted.shown_places`, `github.finding_lines`), of which the answer carries a few lines around the finding's own and
never the file (`github.finding_excerpt`). The server keeps no customer's code, and this does not change that.
A finding diffox kept off the pull request is never looked up, so no sentence and no line is read for one;
anything else asked is left out of the answer, the answer a pull request or a finding that does not exist gets.
GitHub's read failing as a whole is `state: "unreadable"`, apart from one pull request or finding it gave nothing for,
which is that item's `null`.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import addressed, api_store, github, metrics, posted, records
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, live_accounts, reader_scope
from diffox.service.api_auth import _instant, authenticated, presented
from diffox.service.api_reviews import _repository, search, state_of
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}
#: The shortest search the API runs, after it is read as every search box reads one (`api_reviews.search`).
SEARCH_LEAST = 2
#: How many of each kind a search answers: `metrics.SEARCH_ROWS`, the one number every search's reads default to, today's
#: console's included.
REVIEWS_MOST = FILES_MOST = metrics.SEARCH_ROWS
#: A finding as a request names it, `{review_id}:{seq}`, the `finding_ref` every finding the API answers carries.
_REF_SEP = ":"


#: The most digits an id a request names may have: every id here is a `bigint`, and 18 digits always fit one. A longer run is
#: refused before `int()` reads it, which raises past Python's own limit on a string's digits.
_ID_DIGITS = 18


def _whole(text: str) -> Optional[int]:
    """`text` as a whole number when it is ASCII digits and no longer than `_ID_DIGITS`, else `None`."""
    text = text.strip()
    return int(text) if text and len(text) <= _ID_DIGITS and text.isascii() and text.isdigit() else None


def _states(said: list[dict]) -> str:
    """The state of a read over several accounts: unread when any account's list was, cut when any was cut."""
    states = {how["state"] for how in said}
    return (records.SCOPE_UNREADABLE if records.SCOPE_UNREADABLE in states
            else records.SCOPE_CUT if records.SCOPE_CUT in states else records.SCOPE_OK)


def _pulls(request: Request) -> list[tuple[str, int]]:
    """The pull requests a request names, `pr=owner/name#123` each, in order and once each, or a `400` for one that is no
    pull request of a repository, and for more than `github.TITLES_PER_CALL`."""
    asked = request.query_params.getlist("pr")
    if not asked or len(asked) > github.TITLES_PER_CALL:
        raise Problem(400, "validation_failed", fields=[{"name": "pr", "code": "out_of_range"}],
                      most=github.TITLES_PER_CALL)
    out: list[tuple[str, int]] = []
    for sent in asked:
        read = records.pull_request_query(sent)
        if read is None or read[0] is None:
            raise Problem(400, "validation_failed", fields=[{"name": "pr", "code": "not_a_pull_request"}])
        out.append((str(read[0]), int(read[1])))
    return list(dict.fromkeys(out))


def _refs(request: Request) -> list[tuple[str, int]]:
    """The findings a request names, `finding={review_id}:{seq}` each, once each, or a `400`."""
    asked = request.query_params.getlist("finding")
    if not asked:
        raise Problem(400, "validation_failed", fields=[{"name": "finding", "code": "out_of_range"}])
    out: list[tuple[str, int]] = []
    for sent in asked:
        review_id, _, seq = sent.rpartition(_REF_SEP)
        number = _whole(seq)
        if not review_id or number is None:
            raise Problem(400, "validation_failed", fields=[{"name": "finding", "code": "not_a_finding"}])
        out.append((review_id, number))
    return list(dict.fromkeys(out))


def lines_of(place: tuple, texts: dict) -> dict:
    """What an answer says of the place a finding points at (`posted.shown_places`): its path and its own lines' numbers
    always, and the lines read around them (`github.finding_excerpt`) — `excerpt: null` where GitHub gave no text for the
    file, or the file has no such line."""
    repo, sha, path, line, end_line = place
    text = texts[(repo, sha, path)] if (repo, sha, path) in texts else None
    return {"path": path, "line": line, "end_line": end_line,
            "excerpt": None if text is None else github.finding_excerpt(text, line, end_line)}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the requests the module's docstring names to the API's application. `github_request` is what GitHub is asked
    through, with the person's own token."""

    def _account(raw: str, installation_id: int) -> tuple[api_store.Family, Optional[records.RepoScope], dict]:
        """The sign-in behind `raw`, and what its reader may read of `installation_id` and how an answer says so; the
        account's refusals (`account_of`) otherwise."""
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, _row = account_of(conn, family.family_id, installation_id)
        scope, said = reader_scope(family, account, github_request)
        return family, scope, said

    @api.get("/search")
    def _search(request: Request):
        """A repository, a pull request or a file path, across every account the person may read, or one
        (`installation_id`): the reviews it names and the files the findings shown on pull requests name, newest first,
        `REVIEWS_MOST` and `FILES_MOST` of each, and whether there were more (`limited`)."""
        raw = presented(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, accounts, _rows = live_accounts(conn, family.family_id)
        q = search(request)
        if len(q) < SEARCH_LEAST:
            raise Problem(400, "query_too_short", least=SEARCH_LEAST)
        one = request.query_params.get("installation_id")
        if one is not None:
            wanted = _whole(one)
            accounts = [account for account in accounts if account.installation_id == wanted]
            if not accounts:
                raise Problem(404, "not_found")
        logins = {account.installation_id: account.login for account in accounts}
        scopes: dict = {}
        said: list = []
        for account in accounts:
            scopes[account.installation_id], how = reader_scope(family, account, github_request)
            said.append(how)
        answer: dict = {"query": q, "searched_accounts": len(accounts), "scope": {"state": _states(said)}}
        if answer["scope"]["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, "reviews": [], "files": [], "limited": None}, headers=_NO_STORE)
        ids = list(scopes)
        with connect() as conn:
            # ONE MORE THAN IS ANSWERED, so `limited` is what the read found and not a guess from a full page.
            found = metrics.search_reviews(conn, ids, q, REVIEWS_MOST + 1, scopes=scopes) if ids else []
            files = posted.search_files(conn, ids, q, FILES_MOST + 1, scopes=scopes) if ids else []
            reviews = found[:REVIEWS_MOST]
            shown = posted.shown_by_review(conn, [row[1] for row in reviews])
            repository_ids: dict = {}
            for iid in {int(row[0]) for row in reviews}:
                repository_ids.update(records.repository_ids(conn, iid, [row[1] for row in reviews if int(row[0]) == iid]))
        items = []
        for iid, rid, repo, pr, created, completed, partial, settled, _found, _published, _held in reviews:
            state, because = state_of(settled, completed, partial)
            items.append({"installation_id": int(iid), "account": logins[int(iid)], "review_id": rid,
                          "repository": _repository(repo, repository_ids[rid] if rid in repository_ids else None),
                          "pr": int(pr), "created_at": _instant(created), "state": state, "stopped_because": because,
                          "shown": int(shown[str(rid)])})
        return JSONResponse({
            **answer,
            "reviews": items,
            "files": [{"installation_id": int(iid), "account": logins[int(iid)], "path": path, "shown": int(n),
                       "last_at": _instant(last), "latest_review_id": rid}
                      for path, n, last, rid, iid in files[:FILES_MOST]],
            "limited": {"reviews": len(found) > REVIEWS_MOST, "files": len(files) > FILES_MOST},
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/github/pull-titles")
    def _pull_titles(request: Request, installation_id: int):
        """The titles of the pull requests a page names (`pr` repeated, `owner/name#123`), as GitHub states them now. A
        pull request of a repository the account did not review, or one GitHub keeps from the reader, is left out."""
        raw = presented(request)
        family, scope, said = _account(raw, installation_id)
        asked = _pulls(request)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        with connect() as conn:
            ours = records.reviewed_names(conn, installation_id, [repo for repo, _pr in asked], scope=scope)
        kept = [(repo, pr) for repo, pr in asked if repo.lower() in ours]
        titles = github.pull_titles(family.token, kept, request=github_request) if kept else {}
        if titles is None:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        return JSONResponse({"scope": said, "state": "ok", "items": [
            {"repository": repo, "pr": pr, "title": titles[(repo, pr)] if (repo, pr) in titles else None,
             "url": f"https://github.com/{repo}/pull/{pr}"} for repo, pr in kept]}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/github/finding-sentences")
    def _finding_sentences(request: Request, installation_id: int):
        """The sentences of the findings a page names (`finding` repeated, `{review_id}:{seq}`), as their comments on
        GitHub say them now. Only a finding the account showed on a pull request, in a repository the reader may read,
        is looked up; a finding with no comment, or one GitHub gave nothing for, is `null`."""
        raw = presented(request)
        family, scope, said = _account(raw, installation_id)
        refs = _refs(request)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        with connect() as conn:
            comments = posted.shown_comments(conn, installation_id, refs, scope=scope)
        found = [ref for ref in refs if ref in comments]
        pulls = list(dict.fromkeys(comments[ref][:2] for ref in found))
        if len(pulls) > github.SENTENCE_PULLS_PER_CALL:
            raise Problem(400, "validation_failed", fields=[{"name": "finding", "code": "out_of_range"}],
                          most_pull_requests=github.SENTENCE_PULLS_PER_CALL)
        wanted = [comments[ref] for ref in found if comments[ref][2] is not None]
        sentences = (github.finding_sentences(family.token, wanted, read=addressed.finding_text, request=github_request)
                     if wanted else {})
        if sentences is None:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        return JSONResponse({"scope": said, "state": "ok", "items": [
            {"finding_ref": f"{rid}{_REF_SEP}{seq}",
             "sentence": (sentences[comments[(rid, seq)][2]] if comments[(rid, seq)][2] in sentences else None)}
            for rid, seq in found]}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/github/finding-lines")
    def _finding_lines(request: Request, installation_id: int):
        """The lines the findings a page names are about (`finding` repeated, `{review_id}:{seq}`), as their files stood
        at the commit each finding's round reviewed. Only a finding the account showed on a pull request, in a
        repository the reader may read, is looked up; one GitHub gave no text for has `excerpt: null`."""
        raw = presented(request)
        family, scope, said = _account(raw, installation_id)
        refs = _refs(request)
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        with connect() as conn:
            places = posted.shown_places(conn, installation_id, refs, scope=scope)
        found = [ref for ref in refs if ref in places]
        files = list(dict.fromkeys(places[ref][:3] for ref in found))
        if len(files) > github.LINES_FILES_PER_CALL:
            raise Problem(400, "validation_failed", fields=[{"name": "finding", "code": "out_of_range"}],
                          most_files=github.LINES_FILES_PER_CALL)
        texts = github.finding_lines(family.token, files, request=github_request) if files else {}
        if texts is None:
            return JSONResponse({"scope": said, "state": "unreadable", "items": []}, headers=_NO_STORE)
        return JSONResponse({"scope": said, "state": "ok", "items": [
            {"finding_ref": f"{rid}{_REF_SEP}{seq}", **lines_of(places[(rid, seq)], texts)} for rid, seq in found]},
            headers=_NO_STORE)
