"""The two saves of an account's settings that both consoles make: one repository's own choices, and the account's own
knobs (2026-12-07).

ONE COPY, CALLED FROM BOTH DOORS. Today's console (`console._save_repository`, `console._save_settings`) and the API
(`api_settings`) answer in different shapes, a 303 with a flash key against a problem+json, but what is checked against
GitHub, what is stored and what the settings history records is this module's alone. Written in each door, it would be two
rules that drift.

WHAT A DOOR HAS DONE BEFORE IT CALLS HERE: it knows who is acting (`actor`, an `actions` row's actor columns), it has
checked that this person may manage the account, and it has read what the request names. What it answers for each refusal
raised here is its own.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Optional

from diffox.service import github, preferences, records
from diffox.service.settings import Settings, code_scans

#: The account's knobs `records.update_installation_settings` writes, read before and after a save (`account_knobs`).
#: THE WEEKLY CEILING IS ONE OF THEM SINCE S3 (Task 8, Q6): the customer writes it as the operator does, so a change to it
#: is filed under the `settings` action with the customer's name, beside the others.
PAGE_KNOBS = ("lang", "daily_review_cap", "weekly_review_cap", "pr_review_cap", "default_product", "change_notes")
#: `PAGE_KNOBS` ARE THE ONES TODAY'S CONSOLE'S SETTINGS PAGE POSTS, each by a form of its own (`console._KNOBS`). `KNOBS` are every
#: knob of the account: those, and the one only the API writes — who else may open a person's page (2026-12-10), which the new
#: console sets and today's page has no form for. A save through either door reads `KNOBS` before and after, so a change is
#: filed whichever door made it.
KNOBS = (*PAGE_KNOBS, "person_page_viewers")

#: A repository's own choices, the fields of its stored entry a save can move. What a save files in the settings history and
#: what the API's answer lists as `changed` are both read over these and nothing else: the entry's `repository_id` and
#: `repository` are where it is filed, not what was chosen, and a save that only files an old name-keyed entry under its id
#: (`preferences.set_repository`) or under a new name changed nothing anybody chose.
CHOICES = ("mode", "product", "code_scan", preferences.SKIP_BRANCHES)


class Refused(ValueError):
    """A choice this box will not store now, named by its `field`: a scheduled code scan switched on for a repository the
    code switch does not name (`code_scan`), or diffox ultra where the box does not serve it (`product`)."""

    def __init__(self, field: str) -> None:
        super().__init__(f"{field} cannot be chosen here right now")
        self.field = field


class Moved(Exception):
    """What the request was made against (`If-Match`, a `tag`) is not what is stored now: somebody saved in between."""


class Unreachable(Exception):
    """The App's list of the installation's repositories was read to its end and does not hold the repository."""


class PastList(Exception):
    """The App's list went on past what one save reads (`repo_list_most`), and the repository was not in what was read."""


class Unverified(Exception):
    """GitHub answered about the installation's repositories, and the answer could not be read as a list of them."""


def repo_list_most() -> int:
    """How many repositories one read of an account's list reaches at most: `github.REPO_PAGES` pages of
    `github.REPO_PER_PAGE`. Read at each call, so the figure a sentence quotes and the bound the writer stops at are one."""
    return github.REPO_PAGES * github.REPO_PER_PAGE


def tag(stored: Any) -> str:
    """What an `ETag` and an `If-Match` carry for a stored value: a hash of it, quoted as an entity tag is (RFC 9110)."""
    return '"' + hashlib.sha256(json.dumps(stored, sort_keys=True).encode("utf-8")).hexdigest()[:24] + '"'


def app_repository(github_request: Callable[..., tuple[int, dict]], app_token: Callable[[int], str],
                   installation_id: int, *, name: Optional[str], repository_id: Optional[int]) -> tuple[int, str]:
    """`(repository_id, name)` of the repository installation `installation_id` reaches, asked with the App's token for it
    (`app_token`, `appjwt.AppTokens` outside a test) and found by `repository_id` when one is given and by `name`
    (lower-cased owner/name) otherwise, with GitHub's own id and its CURRENT name, which is the asked one unless the
    repository was renamed.

    A TOKEN GITHUB REFUSES WITH 401 IS FORGOTTEN (`app_token.forget`, where the source has one) before the refusal is
    raised: a revoked or rotated token changes nothing a cache could notice, so without this every save would fail until
    the held token expired, up to an hour. Any other failure keeps the token.

    `GET /installation/repositories` WITH THE APP'S TOKEN: public metadata is not proof of installation access, and this
    endpoint lists only the repositories granted to the installation, private ones included.

    READ TO `github.REPO_PAGES` PAGES AND NO FURTHER, Depolar's own budget (Release 1's review: this loop once paged GitHub
    until a short page, however long the list). A repository past it is `PastList`, not unreachable, because the list went
    on, unless GitHub's own count says the list ended there (`github.installation_repositories`' rule). An answer that is
    not a list is `Unverified`; `github.GitHubError` and `github.RateLimited` reach the caller as they were raised."""
    token = app_token(installation_id)
    try:
        return _app_list(github_request, token, name=name, repository_id=repository_id)
    except github.GitHubError as exc:
        forget = getattr(app_token, "forget", None)
        if exc.status == 401 and not isinstance(exc, github.RateLimited) and forget is not None:
            forget(installation_id)
        raise


def _app_list(github_request: Callable[..., tuple[int, dict]], token: str, *, name: Optional[str],
              repository_id: Optional[int]) -> tuple[int, str]:
    total = None
    for page in range(1, github.REPO_PAGES + 1):
        code, result = github_request("GET", f"/installation/repositories?per_page={github.REPO_PER_PAGE}&page={page}",
                                      token=token)
        if code != 200 or not isinstance(result.get("repositories"), list):
            raise Unverified()
        repos = result["repositories"]
        matched = next((item for item in repos
                        if (item.get("id") == repository_id if repository_id is not None
                            else str(item.get("full_name", "")).lower() == name)), None)
        if matched is not None:
            found = matched.get("id")
            try:
                current = preferences.repository_name(str(matched.get("full_name", "")))
            except ValueError:
                current = None
            if type(found) is not int or found <= 0 or current is None:
                raise Unverified()
            return found, current
        if len(repos) < github.REPO_PER_PAGE:
            raise Unreachable()
        count = result.get("total_count")
        total = count if type(count) is int else total
    if total is not None and total <= repo_list_most():
        raise Unreachable()
    raise PastList()


def repositories_tag(stored: Optional[dict]) -> str:
    """The `tag` of an account's stored repository settings, ALL OF THEM (`preferences.account_row`'s third value): what a
    repository list answers as its `ETag`, and what a repository save checks `If-Match` against. One tag for the whole
    list, so a list somebody holds is out of date as soon as any repository in it was saved, and a list read again is never
    refused for a repository it did not change."""
    return tag(stored or {})


def save_repository(conn: Any, settings: Settings, installation_id: int, *, name: str, repository_id: int,
                    posted: dict, skip: Optional[list], actor: dict, expect: Optional[str] = None) -> tuple[dict, dict]:
    """Store one repository's own choices, ONLY THE ONES `posted` NAMES (`mode`, `product`, `code_scan`, each a word
    `preferences.validate_repository` takes; `skip` the branches to skip, `None` when they were not named), and file the
    change in the settings history when one of its `CHOICES` moved (`actions`, `settings`, target the repository's name). Answers
    the repository's stored entry before and after, `(was, after)`.

    UNDER THE INSTALLATION'S ROW LOCK, so two saves of one account happen one after the other. A field `posted` does not
    name stays as stored (`inherit` where nothing was): the switch never moves the product and the select never moves the
    mode, and the code scan and the branches to skip move only when named.

    RAISES `Refused` for a code scan switched ON for a repository the code switch does not name (no page draws that
    switch, so the post is a stale page's or a hand-made one; switching it off is always allowed, so a customer can undo a
    choice after the box's switch has been emptied), and for diffox ultra where the box does not serve it and the
    repository does not already store it. RAISES `Moved` when `expect` is given and is not the account's
    `repositories_tag`. Nothing is written for any of them."""
    conn.execute("SELECT 1 FROM installations WHERE installation_id = %s FOR UPDATE", (installation_id,))
    if expect is not None and repositories_tag(preferences.account_row(conn, installation_id)[2]) != expect:
        raise Moved()
    stored = preferences.repository_settings(conn, installation_id)
    legacy = stored.get(name, {})
    if legacy.get("repository_id") not in (None, repository_id):
        legacy = {}
    was = next((value for value in stored.values() if value.get("repository_id") == repository_id), legacy)
    choices = {key: posted.get(key, was.get(key, "inherit")) for key in ("mode", "product")}
    if "code_scan" in posted:
        if posted["code_scan"] == preferences.CODE_SCAN_ON and not code_scans(settings, name):
            raise Refused("code_scan")
        choices["code_scan"] = posted["code_scan"]
    if skip is not None:
        choices[preferences.SKIP_BRANCHES] = skip
    if choices["product"] == "ultra" and not settings.ultra_selectable and was.get("product") != "ultra":
        raise Refused("product")
    preferences.set_repository(conn, installation_id, name, choices, repository_id=repository_id)
    # BY ID, AS `was` IS FOUND: the names `repository_settings` answers with are the ones reviews last saw, so after a
    # rename the new name finds nothing and a save that changed nothing would be filed as a change.
    after = next((value for value in preferences.repository_settings(conn, installation_id).values()
                  if value.get("repository_id") == repository_id), {})
    # OVER `CHOICES` ONLY: an entry stored before ids gains `repository_id` and `repository` at its first save, which is
    # filing and not a choice.
    if any(was.get(field) != after.get(field) for field in CHOICES):
        records.record_action(conn, **actor, installation_id=installation_id, action="settings", target=name,
                              before={"repository": was}, after={"repository": after})
    return was, after


def account_knobs(conn: Any, installation_id: int, *, lock: bool = True) -> Optional[dict]:
    """The account's `KNOBS` as stored, `None` for an installation with no row; `lock` takes the row for a save that
    follows, and a read that writes nothing leaves it off."""
    row = conn.execute(f"SELECT {', '.join(KNOBS)} FROM installations "  # noqa: S608
                       "WHERE installation_id = %s" + (" FOR UPDATE" if lock else ""), (installation_id,)).fetchone()
    return None if row is None else dict(zip(KNOBS, row))


def save_account(conn: Any, installation_id: int, *, actor: dict, expect: Optional[str] = None,
                 **knobs: Any) -> Optional[tuple[dict, dict]]:
    """Write the account's own knobs (`knobs` are `records.update_installation_settings`' arguments, `None` leaving one
    as it is) and file what moved in the settings history. Answers the `(before, after)` of what moved
    (`records.changed`), `None` when nothing did or the account has no row.

    MEASURED, NOT INFERRED: `update_installation_settings` reads `None` as "leave it" and has its own rules for an empty
    value, so rather than restate them here the knobs are read before and after on this connection and only what actually
    moved is recorded. RAISES what the writer raises (`records.CeilingRefused` naming every ceiling it refused, a
    `ValueError` for any other value), and `Moved` when `expect` is given and is not the stored knobs' `tag`; nothing is
    written then."""
    was = account_knobs(conn, installation_id)
    if expect is not None and (was is None or tag(was) != expect):
        raise Moved()
    records.update_installation_settings(conn, installation_id, **knobs)
    if was is None:
        return None
    moved = records.changed(was, account_knobs(conn, installation_id))
    if moved:
        records.record_action(conn, **actor, installation_id=installation_id, action="settings",
                              before=moved[0], after=moved[1])
    return moved
