"""What an account's work cost on its own Anthropic key, through the API (2026-12-11, for the new console's Maliyet), under
`/installations/{installation_id}`: `GET …/costs`, the period's costs day by day, repository by repository and person by
person, the period's dearest reviews and the two products (`costs.read`, whose docstring says what every figure is and what
it is read from). It reads, and starts nothing.

WHO MAY READ IT IS DECIDED BEFORE ANYTHING IS READ: whoever manages the account and
whoever its owner named beside themselves (`records.oversees`), and nobody else. With `login` it is one person's work, and
the person themself may read that too, as their own page (`api_diary.may_open`). A reader it is not for is answered `404`,
the answer something that is not there gets, before GitHub or the record is asked anything.

AN OWNER READS THE WHOLE ACCOUNT, ANYBODY ELSE THE REPOSITORIES GITHUB SHOWS THEM (`api_accounts.reader_scope`); a list
GitHub could not give reads nothing, and every figure is `null`.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import api_roles, costs, records
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, reader_scope
from diffox.service.api_auth import authenticated, presented
from diffox.service.api_reviews import window
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}
#: The longest login a request may name: GitHub's own are at most 39 characters, and the diary's person page takes 100.
LOGIN_MOST = 100
#: What `costs.read` answers, by name: what a reader whose repositories GitHub did not give is answered `null` for.
FIGURES = ("since", "until", "on_key_since", "total", "kinds", "by_day", "repositories", "people", *costs.OTHERS,
           "products", "dearest", "before")


def _login(request: Request) -> Optional[str]:
    """The one person a request names (`login`), `None` when it names nobody, or `404` for one that is no login: the answer
    a person this account does not know gets too."""
    sent = request.query_params.get("login")
    if sent is None:
        return None
    sent = sent.strip()
    if not sent or len(sent) > LOGIN_MOST or "\x00" in sent:
        raise Problem(404, "not_found")
    return sent


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add `GET …/costs` to the API's application. `github_request` is what a member's repositories are asked of GitHub
    through, with their own token."""

    @api.get("/installations/{installation_id}/costs")
    def _costs(request: Request, installation_id: int):
        """The period's costs (`days`: 7, 30 or 90), in every repository the reader reads or the one `repository` names,
        of everybody's work or of the one person `login` names."""
        raw = presented(request)
        days = window(request)
        repository = (request.query_params.get("repository") or "").strip()
        login = _login(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, _row = account_of(conn, family.family_id, installation_id)
            whole_team = records.oversees(conn, installation_id, family.login, owner=account.role == api_roles.OWNER)
        if not (whole_team or (login is not None and login.casefold() == family.login.casefold())):
            raise Problem(404, "not_found")
        scope, said = reader_scope(family, account, github_request)
        answer = {"scope": said, "days": days, "repository": repository or None, "login": login}
        if said["state"] == records.SCOPE_UNREADABLE:
            return JSONResponse({**answer, **dict.fromkeys(FIGURES)}, headers=_NO_STORE)
        with connect() as conn:
            read = costs.read(conn, installation_id, days=days, repo=repository, scope=scope, login=login)
        return JSONResponse({**answer, **read}, headers=_NO_STORE)
