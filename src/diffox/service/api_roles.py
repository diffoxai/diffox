"""Who may read which account through the API, and what each role may do there (2026-12-07).

THE RULE IS THE CONSOLE'S, CALLED AND NOT COPIED. Which installations a person may read is
`console.accessible_installations` and `console.readable`; which of those they own is `console.can_manage`. The API asks
those three, so the two consoles cannot come to disagree about one person: a copy would be a second rule that drifts.

TWO ROLES, GITHUB'S, AND NOTHING STORED BY HAND:
- `owner`: the person a personal account belongs to, or an organization's admin. Today's console calls them the one who
  may manage (`can_manage`).
- `member`: an active member of an organization. Today's console calls them a reader.
Anybody else GitHub lists the installation to (a billing manager, an outside collaborator on one repository, anybody
in an organization that has not accepted the App's "Members" permission) is not given the account at all, as today.

ASKED AT THE SIGN-IN AND AT EVERY REFRESH (`api_auth`), and kept for the sign-in (`api_store.keep_accounts`), so a role
the API answers is at most one access token's life old. A write that needs `owner` asks GitHub again live (`role_now`).
"""
from __future__ import annotations

from typing import Callable, NamedTuple, Optional

from diffox.service import api_store, console, github

OWNER = "owner"
MEMBER = "member"
ROLES = (OWNER, MEMBER)

#: What every role may do: read the account, its reviews, its code pages and its settings, and start the work a reader
#: starts today (a diary backfill, a question, a rule check, a code scan, closing or reopening a code finding).
_READ = ("account.read", "reviews.read", "code.read", "diary.backfill", "ask.use", "rule_check.request",
         "code_scan.request", "code_finding.triage", "settings.read")
#: What only `owner` may do: today's `can_manage`.
_MANAGE = ("settings.write", "repository_settings.write", "key.manage")
#: THE PERMISSIONS EACH ROLE CARRIES, which `GET /installations/{id}` hands the console: it shows or disables a control
#: by this list alone, and never derives a rule of its own.
PERMISSIONS: dict[str, tuple[str, ...]] = {OWNER: _READ + _MANAGE, MEMBER: _READ}


class _Who(NamedTuple):
    """The two things the console's rule reads of a session: the login it compares a personal account's with, and the
    token it asks GitHub with."""
    login: str
    token: str


def standing(token: str, login: str,
             github_request: Callable[..., tuple[int, dict]] = github.request) -> list[api_store.Account]:
    """The accounts the person behind `token` may read, each with their role, as GitHub answers now.

    RAISES `github.GitHubError` WHEN GITHUB DID NOT ANSWER, never an empty list: the console's own rule raises there
    (`console.readable`), and an empty list would read as "this person has no accounts"."""
    who = _Who(login=login, token=token)
    mine = console.readable(who, console.accessible_installations(token, github_request), github_request)
    return [api_store.Account(int(iid), str(meta["login"]), str(meta["type"]),
                              OWNER if console.can_manage(who, iid, mine) else MEMBER)
            for iid, meta in mine.items()]


def role_now(token: str, login: str, installation_id: int,
             github_request: Callable[..., tuple[int, dict]] = github.request) -> Optional[str]:
    """The person's role in one account as GitHub answers NOW, `None` when they may not read it at all: what a write asks
    before it writes, so a role taken away a minute ago is not honoured for the rest of an access token's life.

    THE CONSOLE'S RULE, ON THIS ONE ACCOUNT: the person's installations (`console.accessible_installations`), then
    `console.readable` handed only this one, so a write asks GitHub two questions however many organizations the person
    is in. RAISES as `standing` does when GitHub did not answer."""
    who = _Who(login=login, token=token)
    listed = console.accessible_installations(token, github_request)
    if installation_id not in listed:
        return None
    mine = console.readable(who, {installation_id: listed[installation_id]}, github_request)
    if installation_id not in mine:
        return None
    return OWNER if console.can_manage(who, installation_id, mine) else MEMBER
