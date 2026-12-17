"""`GET /installations` and `GET /installations/{installation_id}`: the accounts a signed-in person may read, and one of
them with what the person may do there (2026-12-07).

THEY ASK GITHUB NOTHING. The accounts and the person's role in each were asked at the sign-in or its last refresh
(`api_roles`) and kept with it, so a console screen's several requests cost GitHub nothing between refreshes. A sign-in
whose accounts were never asked is sent to refresh (`token_expired`), never answered an empty list.

AN ACCOUNT OUTSIDE THE PERSON'S LIST IS `404 not_found`, the same answer as one that does not exist: whether somebody
else's account exists is not this person's to learn. So is one that removed the App since the list was read.

WHAT THEY ANSWER IS TODAY'S CONSOLE'S, READ BY ITS OWN CODE: the list is Hesaplarım's rows (`console._console`) in its
order (`console._sorted_accessible`), and one account's state is the state card's (`console.setting_up`,
`console._ever_reviewed`, `console._reviewing_now`, `records.provider_key_shown`).
"""
from __future__ import annotations

import datetime as dt
import sys
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from diffox.service import api_roles, api_store, console, diary_access, github, metrics, records, traffic
from diffox.service.api import Problem
from diffox.service.api_auth import _INVALID_TOKEN, GITHUB_RETRY_S, _end, _instant, authenticated, presented
from diffox.service.app_identity import install_url_for
from diffox.service.login import console_channel
from diffox.service.settings import Settings

#: An account GitHub lists whose `installations` row has not been written yet: the App was installed a moment ago and
#: its delivery is still on the way (`console._arriving`).
ARRIVING = "arriving"
#: A pending account the open door is admitting right now (`console.setting_up`).
SETTING_UP = "setting_up"
_NO_STORE = {"Cache-Control": "no-store"}


def _accounts(conn: Any, family_id: int) -> tuple[dt.datetime, list[api_store.Account]]:
    """The sign-in's accounts in the console's order, and when GitHub was asked for them; a sign-in whose accounts
    were never asked, or are to be asked again since the person gained one (`api_store.ask_accounts_again`), is sent to
    refresh, which asks."""
    kept = api_store.accounts_of(conn, family_id)
    if kept is None:
        raise Problem(401, "token_expired", headers=_INVALID_TOKEN,
                      detail="this sign-in's accounts are not read, never yet or not since an account it gained; "
                             "refresh, and the refresh reads them")
    read_at, accounts = kept
    by_id = {account.installation_id: account for account in accounts}
    ordered = console._sorted_accessible({iid: {"login": account.login} for iid, account in by_id.items()})
    return read_at, [by_id[iid] for iid, _ in ordered]


def live_accounts(conn: Any, family_id: int) -> tuple[dt.datetime, list[api_store.Account], dict[int, tuple]]:
    """`(read_at, accounts, rows)`: the sign-in's accounts as `_accounts` keeps them, less the ones that removed the App
    since, and each one's `_rows` row. The account list's set, and the search's (`api_search`)."""
    read_at, accounts = _accounts(conn, family_id)
    rows = _rows(conn, [account.installation_id for account in accounts])
    return read_at, [account for account in accounts
                     if account.installation_id not in rows or rows[account.installation_id][2] is None], rows


def _rows(conn: Any, ids: list[int]) -> dict[int, tuple]:
    """`{installation_id: (status, installed_at, uninstalled_at, lang)}` for the ids that have an `installations` row."""
    if not ids:
        return {}
    return {int(row[0]): tuple(row[1:]) for row in conn.execute(
        "SELECT installation_id, status, installed_at, uninstalled_at, lang FROM installations "
        "WHERE installation_id = ANY(%s)", (ids,)).fetchall()}


def account_of(conn: Any, family_id: int, installation_id: int) -> tuple[dt.datetime, api_store.Account, Optional[tuple]]:
    """One account of the sign-in's list, `(read_at, account, row)` with its `_rows` row (`None` while it is arriving), or
    `404 not_found`: for an account outside the list, which is the answer one that does not exist gets, and for one that
    removed the App since the list was read."""
    read_at, accounts = _accounts(conn, family_id)
    found = [account for account in accounts if account.installation_id == installation_id]
    if not found:
        raise Problem(404, "not_found")
    (account,) = found
    row = _rows(conn, [installation_id]).get(installation_id)
    if row is not None and row[2] is not None:
        raise Problem(404, "not_found")
    return read_at, account, row


def state_of(settings: Settings, row: Optional[tuple], at: dt.datetime) -> str:
    """An account's state as the console's state card reads it: `arriving` without a row, `setting_up` for a pending
    one the open door is admitting, and otherwise the row's own `pending`, `allowed` or `blocked`."""
    if row is None:
        return ARRIVING
    status, installed_at = row[0], row[1]
    return SETTING_UP if console.setting_up(settings, status, installed_at, at) else str(status)


def key_state(stored: Optional[tuple], *, owner: bool) -> dict:
    """The account's key as EVERY request that names it answers it (`GET /installations/{id}` and the key's own
    requests in `api_settings`), from `records.provider_key_shown`'s `(tail, set_at, set_by_login)` or `None`. When it
    was stored and by whom are an owner's alone; a member reads them as `null`, as today's card draws them for a reader
    who may not write. ONE COPY, because two once answered one key two ways."""
    return {"provider": records.OWN_KEY_PROVIDER, "present": stored is not None,
            "tail": None if stored is None else stored[0],
            "set_at": _instant(stored[1]) if stored is not None and owner else None,
            "set_by": {"login": stored[2]} if stored is not None and owner and stored[2] else None}


def github_unavailable(asked: str, installation_id: int, exc: BaseException) -> Problem:
    """`503 github_unavailable` for a write GitHub did not answer, AFTER A JOURNAL LINE naming what was asked and the
    failure's class (with GitHub's status where it has one, never its words): a fault in this server's own reading of
    an answer raises `KeyError` or `ValueError` just as a malformed answer does, and without the line every such
    fault would read as a GitHub outage with nothing to say otherwise."""
    status = getattr(exc, "status", None)
    print(f"diffox: api write on installation {installation_id} could not ask GitHub {asked} — "
          f"{type(exc).__name__}{'' if status is None else f' {status}'}", file=sys.stderr)
    return Problem(503, "github_unavailable", retry_after_s=getattr(exc, "retry_after_s", None) or GITHUB_RETRY_S)


def role_now(connect: Callable[[], ContextManager[Any]], now: Callable[[], dt.datetime], family: api_store.Family,
             installation_id: int, github_request: Callable[..., tuple[int, dict]]) -> str:
    """The person's role in `installation_id` AS GITHUB ANSWERS NOW (`api_roles.role_now`), which every write asks before it
    writes, so a role taken away a minute ago is not honoured for the rest of an access token's life; or the refusal: `404`
    for an account they may no longer read, `401 github_session_revoked` ending the sign-in when GitHub refused its token,
    and `503 github_unavailable` when GitHub did not answer. THE API'S ONE COPY: the settings' writes ask it for an owner
    (`api_settings`), the security's for any reader (`api_security`)."""
    try:
        role = api_roles.role_now(family.token, family.login, installation_id, github_request)
    except github.GitHubError as exc:
        if exc.status == 401:
            with connect() as conn:
                _end(conn, family, api_store.GITHUB_REVOKED, now())
            raise Problem(401, "github_session_revoked", headers=_INVALID_TOKEN) from None
        raise github_unavailable("for the role", installation_id, exc) from None
    except (KeyError, ValueError, OSError) as exc:
        raise github_unavailable("for the role", installation_id, exc) from None
    if role is None:
        raise Problem(404, "not_found")
    return role


def reader_scope(family: api_store.Family, account: api_store.Account,
                 github_request: Callable[..., tuple[int, dict]]) -> tuple[Optional[records.RepoScope], dict]:
    """WHAT THE READER MAY READ OF ONE ACCOUNT, `(scope, said)`, by `records.reader_scope`: THE API'S ONE COPY, read by every
    request that counts or lists what an account reviewed (`api_reviews`, and the account list here). An owner reads the
    account, and GitHub is not asked; a member reads what their own token lists (`diary_access.visible_repositories`).
    `said` is how an answer says so, `{"kind", "state"}`. Call it with no connection open: a request must not hold one
    across a network wait."""
    owner = account.role == api_roles.OWNER
    seen = None if owner else diary_access.visible_repositories(
        family.token, account.installation_id,
        read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
    scope, state = records.reader_scope(seen, owner=owner)
    return scope, {"kind": "account" if owner else "visible", "state": state}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], mention: Callable[[], Optional[str]],
          github_request: Callable[..., tuple[int, dict]] = github.request) -> None:
    """Add the two account requests to the API's application, beside the sign-in they need (`api_auth.mount`).
    `github_request` is what a member's repositories are asked of GitHub through, with their own token."""

    @api.get("/installations")
    def _list(request: Request, ref: str = "", rs: str = ""):
        """Every account the person may read, Hesaplarım's columns, and where a new one is installed. EACH ACCOUNT'S TWO
        COUNTS ARE ITS READER'S (`reader_scope`), as Hesaplarım counts them: a member's count no repository GitHub keeps
        from them, and one whose list GitHub did not give counts nothing, `null`, with its `scope` saying why.

        THE INSTALL ADDRESS CARRIES THE CHANNEL THE VISIT ARRIVED BY, when the console hands back the two things the
        sign-in wrote into its landing address (`ref` and its seal `rs`; `login._callback`). It is the same rule the
        console this server drew applied to its own install link, by the same two functions: the channel is carried
        only sealed for the person asking (`login.console_channel`), as the install's `state` (`traffic.install_link`),
        and where the install ends it is counted under that channel (`login`'s `/welcome`). A `ref` without its seal,
        or sealed for somebody else, is an address somebody typed and carries nothing; the answer is the plain address."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
            read_at, live, rows = live_accounts(conn, family.family_id)
            keyed = records.holding_own_keys(conn, [account.installation_id for account in live])
            overseen = {account.installation_id for account in live
                        if records.oversees(conn, account.installation_id, family.login,
                                            owner=account.role == api_roles.OWNER)}
        carried = console_channel(settings.session_secret, ref, rs, family.github_user_id)
        scopes: dict = {}
        said: dict = {}
        for account in live:
            scopes[account.installation_id], said[account.installation_id] = reader_scope(family, account, github_request)
        unread = {iid for iid, how in said.items() if how["state"] == records.SCOPE_UNREADABLE}
        with connect() as conn:
            window = metrics.totals_by_installation(conn, list(scopes), days=console.OVERVIEW_DAYS, scopes=scopes)
            repos = metrics.reviewed_repo_counts(conn, list(scopes), scopes=scopes)
        return JSONResponse({
            "items": [{
                "installation_id": account.installation_id,
                "login": account.login,
                "type": account.type,
                "role": account.role,
                "state": state_of(settings, rows.get(account.installation_id), at),
                "key_present": account.installation_id in keyed,
                # WHETHER THE PERSON READS THE WHOLE TEAM (`records.oversees`): every person's page and the costs, the
                # screens a console names only to whoever may open them.
                "oversees": account.installation_id in overseen,
                "scope": said[account.installation_id],
                # ABSENT FROM THESE TWO IS A COUNT OF NONE, NOT A COUNT NOT TAKEN: each statement ran over every id
                # and leaves out the ones it counted nothing for (`metrics`' own words) — except an account whose list
                # GitHub did not give, which was counted over nothing and is `null`.
                "repositories_reviewed": (None if account.installation_id in unread
                                          else repos[account.installation_id] if account.installation_id in repos else 0),
                "recent_reviews": {"days": console.OVERVIEW_DAYS,
                                   "count": (None if account.installation_id in unread
                                             else window[account.installation_id]["reviews"]
                                             if account.installation_id in window else 0)},
            } for account in live],
            "install_url": traffic.install_link(install_url_for(mention()), carried, rs if carried is not None else None),
            "as_of": _instant(read_at),
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}")
    def _one(request: Request, installation_id: int):
        """One account: the person's role and its permissions, the account's state and language, its Anthropic key
        (`key_state`: the last four characters, and when and by whom for an owner, never the key), and whether a review
        ever finished or is running now."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
            read_at, account, row = account_of(conn, family.family_id, installation_id)
            key = records.provider_key_shown(conn, installation_id, provider=records.OWN_KEY_PROVIDER)
            ever = console._ever_reviewed(conn, installation_id) > 0
            reviewing = console._reviewing_now(conn, installation_id)
            whole_team = records.oversees(conn, installation_id, family.login, owner=account.role == api_roles.OWNER)
        return JSONResponse({
            "installation_id": installation_id,
            "account": {"login": account.login, "type": account.type},
            "role": account.role,
            "permissions": list(api_roles.PERMISSIONS[account.role]),
            "oversees": whole_team,
            "state": state_of(settings, row, at),
            "lang": None if row is None else row[3],
            "installed_at": None if row is None or row[1] is None else _instant(row[1]),
            "key": key_state(key, owner=account.role == api_roles.OWNER),
            "ever_reviewed": ever,
            "reviewing_now": reviewing,
            "as_of": _instant(read_at),
        }, headers=_NO_STORE)
