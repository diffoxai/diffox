"""An account's opening page through the API (2026-12-08, the seventh slice), under `/installations/{installation_id}`:
`GET …/home`, everything the page draws but its four figures and the account's notice. It reads, and STARTS NOTHING.
The period is `days`, one of `metrics.WINDOWS` (`api_reviews.window`; anything else is `400`).

THE PAGE IS DRAWN FROM THREE REQUESTS, two of them older than this one: the account's state and key
(`GET /installations/{installation_id}`, `api_accounts`) — the notice is drawn from those — and the figures (`GET …/summary`,
`api_reviews.figures`), which İncelemeler and Bulgular read too, so no two pages count one thing twice. This one answers the
rest: the first day's states and steps while no review has finished (`console.first_day`, `console_home.step_list`), the
notes once one has (`notes`), the question box (`console.ask_context`), and the repository a visit would ask the diary to
read.

THE NOTES ARE TODAY'S, IN TODAY'S ORDER: what Özet lists under "Dikkatini isteyenler" (`console_diary.noted_items`, each as
`api_diary.item` names it) and each repository's open security problems (`console.problem_facts`), ranked by their dot as
the page ranks them (`console_home.ranked`) and cut to the `console_home.NOTES_MOST` it draws. A security problem is said
while it is open; a trend item over the period; a file rule over its own last days (`diary_analysis.LAST_DAYS`).

EVERY READER, AN OWNER TOO, IS ANSWERED OVER THE REPOSITORIES GITHUB SHOWS THEM, as today's page reads its first day,
its box and its notes: the figures are the one thing an owner counts over the whole account, and they are `…/summary`'s.
A list GitHub could not give is said (`state: "unreadable"`), and what it would have counted is `null`, never `0`.

WHAT IS ANSWERED IS TODAY'S PAGE'S DECISIONS, which the page words and this module names: a step is a code and a state, a
suggestion a code. The App's handle, which a step's card names, is the console's to know (`GET /meta`'s `app_slug`).

TODAY'S PAGE ASKS THE DIARY TO READ the one repository a reader sees when it was never read, as Depo günlüğü does; this
request names it (`backfill.suggested`, `console_diary.suggested`) and asks for nothing — the write is
`POST …/repositories/{repository_id}/diary-backfill` (`api_diary`).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import (api_roles, ask_store, console, console_diary, console_diary_parts as parts, console_home,
                            console_scan, diary_access, github, preferences, records)
from diffox.service.api_accounts import account_of
from diffox.service.api_auth import _instant, authenticated, presented
from diffox.service.api_diary import NO_REPOSITORY, OK, UNREADABLE, item, repository
from diffox.service.api_reviews import window
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}


def first_day(day: console.FirstDay, installed_at: Any) -> dict:
    """The first day (`console.FirstDay`) as the API names it: the repositories GitHub shows the reader here, when the
    account was installed, whether its first review is running or waiting — and for what, a pull request or the account
    being turned on —, the security checks done of the repositories they read, how many of the reader's repositories are
    reviewed on their own, and the steps (`console_home.step_list`). A count GitHub's list would have given is `null`
    without it."""
    return {
        "repositories": day.repositories,
        "installed_at": _instant(installed_at) if installed_at is not None else None,
        "first_review": "running" if day.reviewing else "waiting",
        "waits_for": None if day.reviewing else "pull_request" if day.allowed else "account",
        "security": None if day.checked is None else {"done": int(day.checked[0]), "of": int(day.checked[1]),
                                                      "running": day.checking},
        "automatic": None if day.automatic is None else {"own": int(day.automatic[0]), "of": int(day.automatic[1])},
        "steps": [{"code": step.code, "state": step.state} for step in console_home.step_list(
            add_key=day.add_key, waits_for_key=day.waits_for_key, checked=day.checked, checking=day.checking,
            scan=day.scan, automatic=day.automatic)],
    }


def ask(box: console.AskContext) -> dict:
    """The question box (`console.AskContext`): the repositories it may ask about, the first the one it opens on, whether
    it starts a code scan, and its suggestions as codes (`console.SUGGESTIONS`)."""
    return {"repositories": [repository(r) for r in box.repositories], "scan_hint": box.scan_hint,
            "suggestions": list(box.suggestions)}


def problem(fact: console_scan.ProblemFact) -> dict:
    """One repository's open security problems (`console_scan.ProblemFact`): the repository, the heaviest problem's severity
    and which section of its report holds it (`code`, the code scan's, or `rules`), how many are open, whether the one open
    problem is a live key and whose, where the heaviest is, and when it was found."""
    return {"repository": {"repository_id": fact.repository_id, "full_name": fact.full_name}, "severity": fact.severity,
            "section": "code" if fact.code else "rules", "open": fact.open, "live_key": fact.live_key,
            "issuer": fact.issuer, "place": fact.where, "at": _instant(fact.at) if fact.at is not None else None}


def notes(got: parts.Read, facts: list) -> dict:
    """The opening page's notes, as many as it draws and in its order (`console_home.ranked` by each note's dot): the diary's
    items (`source: "diary"`, `api_diary.item`'s) and the security problems (`source: "security"`, `problem`'s), each with
    its `tone`. `reading` says the history is still being read, so an empty list is not yet "nothing needs your attention"
    (`console_diary.nothing_noted`'s reason) — AND SO IS ONE A VISIT WOULD ASK FOR (`backfill.suggested`): today's page asks for
    it on the same visit and says the notes fill in, and this request, which asks for nothing, says the same of it."""
    diary = [(console_diary.TONE[it.severity], {"source": "diary", **item(it, got)}) for it in console_diary.noted_items(got)]
    security = [(console_scan.NOTE_TONE[f.severity], {"source": "security", **problem(f)}) for f in facts]
    return {"items": [{"tone": tone, **payload} for tone, payload in console_home.ranked(diary, security,
                                                                                         tone=lambda pair: pair[0])],
            "reading": parts.reading(got) or got.suggested is not None}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the request the module's docstring names to the API's application."""

    @api.get("/installations/{installation_id}/home")
    def _home(request: Request, installation_id: int):
        """The opening page but its figures, over the period `days` names (`api_reviews.window`)."""
        raw = presented(request)
        days = window(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
        status, installed_at = (None, None) if row is None else (row[0], row[1])
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        with connect() as conn:
            ever = console._ever_reviewed(conn, installation_id) > 0
            rows, code = console._security_read(conn, settings, installation_id, visible, status)
            box = console.ask_context(settings, visible, status=status, ever=ever, last_asked=lambda: ask_store.last_asked(
                conn, installation_id=installation_id, asked_by_id=int(family.github_user_id)))
            day = None if ever else console.first_day(
                settings, visible, status=status, rows=rows, code=code,
                reviewing=console._reviewing_now(conn, installation_id),
                stored=preferences.account_row(conn, installation_id), manager=account.role == api_roles.OWNER,
                keyed=records.holds_own_key(conn, installation_id))
            # ÖZET'S OWN READ, as the page's, asking the diary for nothing: the notes' first source, and the repository a
            # visit would ask it to read (`Read.suggested`). Every repository in scope: the page has no repository control.
            got = None if visible is None else console_diary.read(
                conn, installation_id=installation_id, tab="overview", ask=parts.Ask(days=days), visible=visible,
                status=status, now=now(), request_backfill=None)
            facts = console.problem_facts(conn, installation_id, rows, code) if ever else []
        state = UNREADABLE if visible is None else NO_REPOSITORY if not visible.repos else OK
        return JSONResponse({
            "scope": {"kind": "visible", "state": records.SCOPE_UNREADABLE if visible is None
                      else records.SCOPE_CUT if visible.cut else records.SCOPE_OK},
            "state": state,
            "window": {"days": days},
            "ever_reviewed": ever,
            "first_day": None if day is None else first_day(day, installed_at),
            # NO NOTES WITHOUT THE LIST: nothing was looked at, and none is claimed (the page draws no notes then either).
            "notes": notes(got, facts) if ever and got is not None else None,
            "ask": None if box is None else ask(box),
            "backfill": None if got is None else {"suggested": repository(got.suggested)},
        }, headers=_NO_STORE)
