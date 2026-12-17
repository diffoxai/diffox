"""An account's repositories, its own settings and its own Anthropic key through the API (2026-12-07), under
`/installations/{installation_id}`: `GET` and `POST …/repositories`, `PATCH …/repositories/{repository_id}/settings`, `GET`
and `PATCH …/settings`, and `GET`, `PUT` and `DELETE …/key`.

EVERY ROLE READS, AND ONLY `owner` WRITES, AS GITHUB ANSWERS NOW. A read takes the role kept with the sign-in
(`api_accounts.account_of`). A write asks GitHub again before it writes anything (`api_roles.role_now`), so a person
whose ownership was taken away a minute ago cannot write for the rest of an access token's life. GitHub not answering
writes nothing (`503 github_unavailable`), and GitHub's 401 ends the sign-in, as it does at a refresh.

WHAT IS LISTED, CHECKED, STORED AND RECORDED IS TODAY'S CONSOLE'S, BY ITS OWN CODE: the repositories are
`console.repository_facts`', the saves are `settings_writes`', and a save that changes nothing leaves no row in the
settings history. Every save answers what is stored, read back in the same transaction, never what was sent.

A MEMBER LISTS ONLY THE REPOSITORIES GITHUB SHOWS THEM: what their own token lists, and nothing a review or a
stored choice alone names. An owner lists those too, as
today's Depolar does. When GitHub's list could not be read, a member is listed nothing and `list_state` says why.

A SAVE IS NOT MADE BLIND OVER SOMEBODY ELSE'S: the repository list, the account's settings and its key each answer an
owner an `ETag`, and a save that sends it back as `If-Match` is refused `412 precondition_failed` when what is stored has
moved since. A MEMBER'S READ CARRIES NO `ETag` (`_owners_tag`): a tag guards a write and only an owner writes, and a
member's would hash what their answer leaves out.

A BODY IS READ AS THE CONTRACT'S PATCH (1.10): a field it leaves out is left as stored, `null` puts one back to its
default, and a name the request does not know is refused (`unknown_field`) rather than ignored.

🔴 THE KEY IS A SECRET SOMEBODY ELSE PAYS FOR. `PUT …/key` reads it from the body alone and hands it to `key_writes.keep`,
today's console's own path: it is in no answer, no journal line, no error and no row but its seal, and the settings
history files its last four characters. A MEMBER IS TOLD WHAT TODAY'S CARD TELLS THEM (`console_settings.key_card`):
whether a key is stored and those four characters, and not when or by whom.
"""
from __future__ import annotations

import datetime as dt
import sys
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from diffox.service import (api_roles, api_store, appjwt, console, github, key_writes, metrics, own_key, preferences,
                            products, records, settings_writes, vault)
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, github_unavailable, key_state, role_now
from diffox.service.api_auth import _instant, authenticated, json_of, presented
from diffox.service.settings import Settings

_NO_STORE = {"Cache-Control": "no-store"}
#: A repository's own settings as a body names them. `mode` and `product` are the words `preferences.validate_repository`
#: takes, `null` being `inherit`; `code_scan` is a boolean and `skip_branches` a list of names.
_REPOSITORY_FIELDS = settings_writes.CHOICES
_MODES = ("automatic", "manual")
_PRODUCTS = ("diffox", products.ULTRA)
#: The account's limits as a body names them, and the column each one is.
_LIMITS = {"daily": "daily_review_cap", "weekly": "weekly_review_cap", "per_pull_request": "pr_review_cap"}
_SETTINGS_FIELDS = ("product", "lang", "change_notes", "limits", "person_pages")
#: How long a console waits before sending a key again when Anthropic could not be asked about it.
KEY_RETRY_S = 30
#: What each of `key_writes.keep`'s endings other than `SAVED` is answered as. `GONE` is an account that removed the App
#: between the sign-in's read and the save, which `account_of` answers `404` for at every other request.
_KEY_REFUSED = {
    key_writes.EMPTY: (400, "key_empty", "no key was sent", None),
    key_writes.SHAPE: (400, "key_shape", "this does not have the shape of an Anthropic key", None),
    key_writes.REFUSED: (422, "key_refused", "Anthropic did not accept this key", None),
    key_writes.UNREACHABLE: (503, "key_unreachable", "Anthropic could not be asked about this key", KEY_RETRY_S),
    # NO TIME TO COME BACK: a server that cannot seal will not be able to after a wait (`app_unavailable`'s reason).
    key_writes.VAULT: (503, "vault_unavailable", "this server cannot seal a key", None),
    key_writes.BUSY: (409, "key_busy", "another change to this account's key was under way; nothing changed", None),
    key_writes.GONE: (404, "not_found", None, None),
    # A CHECK THAT RAISED IS OURS (`key_writes.FAILED`): the API's own 500, as its handler answers any other exception, with
    # no time to come back, since waiting fixes no defect. `keep` wrote the journal line, naming the class alone.
    key_writes.FAILED: (500, "internal_error", None, None),
    # THE ACCOUNT'S CHECKS FOR THE HOUR ARE USED (`key_writes.Checks`): Anthropic was not asked, and the time to come back is
    # the whole window, as `ask_rate_limited`'s is, since the first of the checks it counted is not said.
    key_writes.THROTTLED: (429, "key_rate_limited",
                           "many keys were checked for this account, or by this person, in the last hour",
                           key_writes.CHECK_WINDOW_S),
}


def _key_refusal(outcome: str) -> "Problem":
    """`_KEY_REFUSED`'s answer for `outcome`, with a time to come back only where one is worth waiting for."""
    status, code, detail, retry = _KEY_REFUSED[outcome]
    return Problem(status, code, detail=detail, **({} if retry is None else {"retry_after_s": retry}))


#: What an answer's `changed` calls each of `settings_writes.KNOBS`.
_KNOB_NAMES = {"lang": "lang", "default_product": "product", "change_notes": "change_notes",
               "person_page_viewers": "person_pages.viewers",
               **{column: f"limits.{name}" for name, column in _LIMITS.items()}}


def _owners_tag(account: Any, tag: str) -> dict:
    """The `ETag` header for owners' reads, and none for a member's. A member's answer leaves things out: when the key
    was stored and by whom, and the repositories GitHub keeps from them. A tag over what is stored hashes those too,
    unsalted, so a member could test guesses against it or watch it move when a repository hidden from them is saved."""
    return {"ETag": tag} if account.role == api_roles.OWNER else {}


def _expected(request: Request) -> Optional[str]:
    """`If-Match` as sent, `None` when there is none or it is `*`, which any stored value matches."""
    sent = (request.headers.get("if-match") or "").strip()
    return None if sent in ("", "*") else sent


async def _sent(request: Request) -> tuple[bytes, str]:
    """The body's bytes and its `Content-Type`, read by the route itself for the server's ceiling
    (`api_auth._json_body`), and parsed only once the sign-in is settled (`json_of`)."""
    return await request.body(), request.headers.get("content-type", "")


def _arrived(row: Optional[tuple]) -> None:
    """An account whose `installations` row is not written yet has no settings to read or write: `409 account_arriving`,
    and `GET /installations/{installation_id}` says the same with its `state`."""
    if row is None:
        raise Problem(409, "account_arriving", detail="the App was installed a moment ago and is still arriving")


def _unknown(body: Any, allowed: tuple[str, ...], *, within: str = "") -> None:
    if not isinstance(body, dict):
        raise Problem(400, "validation_failed", detail=f"{within or 'the body'} is not a JSON object")
    unknown = sorted(f"{within}{name}" for name in body if name not in allowed)
    if unknown:
        raise Problem(400, "unknown_field", fields=[{"name": name, "code": "unknown"} for name in unknown])


def _branches(value: Any) -> Optional[list]:
    """The branches to skip a body sends, as `settings_writes.save_repository` takes them, or `None` when they cannot be
    stored. EACH NAME IS ONE THE CONSOLE'S FIELD WOULD READ AS ITSELF (`preferences.skip_branches_of`): a name that field
    would split, or refuse, is refused here, so whatever the API stores the console can show and save back unchanged."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        return None
    names = list(dict.fromkeys(value))
    if len(names) > preferences.MAX_SKIP_BRANCHES:
        return None
    try:
        if not all(preferences.skip_branches_of(name) == [name] for name in names):
            return None
        preferences.validate_repository({"mode": "inherit", "product": "inherit", preferences.SKIP_BRANCHES: names})
    except ValueError:
        return None
    return names


def repository_choices(body: dict) -> tuple[dict, Optional[list]]:
    """What a body asks of one repository: the words `settings_writes.save_repository` takes as `posted`, and the
    branches to skip (`None` when the body does not name them). A `400` naming every field that is wrong otherwise, and
    one for a body that names no setting at all, which would change nothing anybody asked for."""
    posted: dict = {}
    wrong: list[dict] = []
    for field, offered in (("mode", _MODES), ("product", _PRODUCTS)):
        if field in body:
            value = body[field]
            if value is None:
                posted[field] = "inherit"
            elif isinstance(value, str) and value in offered:
                posted[field] = value
            else:
                wrong.append({"name": field, "code": "not_offered"})
    if "code_scan" in body:
        value = body["code_scan"]
        if value is None or isinstance(value, bool):
            posted["code_scan"] = preferences.CODE_SCAN_ON if value else "inherit"
        else:
            wrong.append({"name": "code_scan", "code": "not_a_boolean"})
    skip = None
    if preferences.SKIP_BRANCHES in body:
        skip = _branches(body[preferences.SKIP_BRANCHES])
        if skip is None:
            wrong.append({"name": preferences.SKIP_BRANCHES, "code": "not_branches"})
    if wrong:
        raise Problem(400, "validation_failed", fields=wrong)
    if not posted and skip is None:
        raise Problem(400, "validation_failed", detail="the body names no setting")
    return posted, skip


def item(repo: console.Repository) -> dict:
    """One repository as the list answers it: what is stored for it, what a review there does, and whether GitHub still
    lists it (`accessible`: `None` when the list was not read whole and so cannot say).

    `stored` IS WHAT THE REVIEW ACTS ON (`preferences.resolve_row`'s), `null` where the repository keeps no choice of its
    own and follows the account's. `effective.product_source` is whose setting decides the product: the repository's, the
    account's, or the deployment's, which a choice here would not overrule."""
    resolved = repo.resolved
    return {
        "repository": {"id": repo.repository_id, "full_name": repo.name},
        "accessible": True if repo.listed else False if repo.complete else None,
        "last_review_at": None if repo.last is None else _instant(repo.last),
        "stored": {
            "mode": (None if resolved.sources["mode"] != "repository"
                     else "manual" if resolved.per_pr_cap == 0 else "automatic"),
            "product": None if repo.own_product == "inherit" else repo.own_product,
            "code_scan": resolved.code_scan,
            preferences.SKIP_BRANCHES: list(resolved.skip_branches),
        },
        "effective": {
            "reviews_automatically": resolved.per_pr_cap != 0,
            "product": products.ULTRA if repo.runs == products.ULTRA else "diffox",
            "product_source": "deployment" if repo.mapped else resolved.sources["product"],
            "code_scan": resolved.code_scan and repo.scan_offered,
        },
        "code_scan_offered": repo.scan_offered,
    }


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], mention: Callable[[], Optional[str]],
          github_request: Callable[..., tuple[int, dict]], app_token: Callable[[int], str],
          confirm_key: Callable[[str], own_key.Answer]) -> None:
    """Add the requests the module's docstring names to the API's application, beside the account requests they build on
    (`api_accounts`).
    `app_token` is an installation's App token by its id (`appjwt.tokens_for`), which the repository check behind a save
    asks GitHub with; `confirm_key` the one question asked of Anthropic before a key is stored (`own_key.confirm`)."""
    #: How many keys each account had Anthropic check lately: one count for this application's life (`key_writes.Checks`).
    key_checks = key_writes.Checks()

    def _reader(raw: str, installation_id: int) -> tuple[api_store.Family, api_store.Account]:
        """The sign-in behind `raw` and its account `installation_id`, as kept with it; the refusals `account_of` and
        `_arrived` give otherwise."""
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
            _arrived(row)
        return family, account

    def _owner_now(family: api_store.Family, installation_id: int, permission: str) -> None:
        """Nothing when GitHub says NOW that the person owns `installation_id` (`api_accounts.role_now`); otherwise the
        refusal: `role_now`'s, and `403 forbidden` naming `permission` for an account they read and do not own."""
        if role_now(connect, now, family, installation_id, github_request) != api_roles.OWNER:
            raise Problem(403, "forbidden", permission=permission)

    def _account_settings(conn: Any, installation_id: int, *, owner: bool) -> tuple[dict, dict]:
        """The account's settings as `GET …/settings` answers them, and the knobs they were read from (the `ETag`'s).
        WHO ELSE MAY OPEN A PERSON'S PAGE (`person_pages`) IS OWNERS' TO READ: a member is answered `null`, and learns
        whether they are among them from the pages that open for them, not from a list of their colleagues."""
        knobs = settings_writes.account_knobs(conn, installation_id, lock=False)
        if knobs is None:
            raise Problem(409, "account_arriving")
        today, week = records.runs_in_window(conn, installation_id)
        product = knobs["default_product"]
        return {
            "product": {"value": product or None,
                        "offered": [choice for choice in products.choosable(settings.ultra_selectable) if choice],
                        "runs": products.ULTRA if console.runs_as(preferences.account_choice(product, settings))
                        == products.ULTRA else "diffox"},
            "lang": {"value": knobs["lang"] or None, "offered": list(records.LANGS)},
            # NULL IS ON (`records.update_installation_settings`): only `false` is off.
            "change_notes": knobs["change_notes"] is not False,
            "limits": {
                "daily": {"value": knobs["daily_review_cap"], "default": int(settings.daily_review_cap),
                          "used_today": int(today)},
                "weekly": {"value": knobs["weekly_review_cap"], "default": None, "used_this_week": int(week)},
                "per_pull_request": {"value": knobs["pr_review_cap"],
                                     "default": records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS},
            },
            "mention": mention(),
            "person_pages": None if not owner else {"viewers": list(knobs["person_page_viewers"] or ()),
                                                    "most": records.PERSON_PAGE_VIEWERS_MOST},
        }, knobs

    def _knob_arguments(body: Any) -> dict:
        """`records.update_installation_settings`' arguments for what `body` asks, or a `400` naming every field that is
        wrong. A product is one this box serves now (`products.choosable`, the console's own check)."""
        _unknown(body, _SETTINGS_FIELDS)
        args: dict = {}
        wrong: list[dict] = []
        if "product" in body:
            value = body["product"]
            if value is None:
                args["default_product"] = ""
            elif isinstance(value, str) and value and value in products.choosable(settings.ultra_selectable):
                args["default_product"] = value
            else:
                wrong.append({"name": "product", "code": "not_offered"})
        if "lang" in body:
            value = body["lang"]
            if value is None:
                args["lang"] = ""
            elif isinstance(value, str) and value in records.LANGS:
                args["lang"] = value
            else:
                wrong.append({"name": "lang", "code": "not_offered"})
        if "change_notes" in body:
            value = body["change_notes"]
            if value is None or isinstance(value, bool):
                args["change_notes"] = value is not False
            else:
                wrong.append({"name": "change_notes", "code": "not_a_boolean"})
        if "limits" in body:
            limits = body["limits"]
            _unknown(limits, tuple(_LIMITS), within="limits.")
            for name, column in _LIMITS.items():
                if name in limits:
                    value = limits[name]
                    if value is None:
                        args[column] = ""
                    elif type(value) is int:
                        args[column] = value
                    else:
                        wrong.append({"name": f"limits.{name}", "code": "not_a_number"})
        if "person_pages" in body:
            pages = body["person_pages"]
            _unknown(pages, ("viewers",), within="person_pages.")
            if "viewers" in pages:
                try:
                    # `null` NAMES NOBODY, as an empty list does — and `null` ALONE: `"" or []` is an empty list too, so
                    # `or` read every falsy non-list (`""`, `0`, `false`, `{}`) as "nobody" and cleared the stored names
                    # where the save was to be refused
                    named = pages["viewers"]
                    args["person_page_viewers"] = records.person_page_viewers_of([] if named is None else named)
                except records.ViewersRefused as exc:
                    wrong.append({"name": "person_pages.viewers", "code": exc.code})
        if wrong:
            raise Problem(400, "validation_failed", fields=wrong)
        return args

    def _save_repository(raw: str, installation_id: int, sent: tuple[bytes, str], *, repository_id: Optional[int],
                         expect: Optional[str]) -> JSONResponse:
        """One repository's save, found by its GitHub id (`PATCH`, `repository_id`) or by the `owner/name` the body
        names (`POST`, `full_name`). WHO IS ASKING IS SETTLED BEFORE THE BODY IS READ (`sent`, its bytes and its
        `Content-Type`), so a request whose sign-in ran out is told so, and refreshes, whatever its body got wrong."""
        family, _account = _reader(raw, installation_id)
        body = json_of(*sent)
        name = None
        if repository_id is None:
            _unknown(body, ("full_name", *_REPOSITORY_FIELDS))
            typed = body.get("full_name")
            try:
                name = preferences.repository_name(typed.strip()) if isinstance(typed, str) else None
            except ValueError:
                name = None
            if name is None:
                raise Problem(400, "validation_failed", fields=[{"name": "full_name", "code": "not_a_repository"}])
            body = {field: value for field, value in body.items() if field != "full_name"}
        else:
            _unknown(body, _REPOSITORY_FIELDS)
        posted, skip = repository_choices(body)
        _owner_now(family, installation_id, "repository_settings.write")
        try:
            found_id, found_name = settings_writes.app_repository(
                github_request, app_token, installation_id, name=name, repository_id=repository_id)
        except settings_writes.Unreachable:
            raise Problem(404, "not_found", detail="the App's installation does not reach this repository") from None
        except settings_writes.PastList:
            raise Problem(409, "repository_past_list", most=settings_writes.repo_list_most()) from None
        except (settings_writes.Unverified, github.GitHubError, appjwt.TokenExchangeFailed) as exc:
            raise github_unavailable("as the App", installation_id, exc) from None
        except appjwt.MissingPrivateKey:
            # THIS SERVER RUNS WITHOUT THE APP'S KEY (`appjwt` lets it start so): it cannot ask GitHub as the App at all,
            # and waiting changes nothing, so the refusal carries no time to come back and the journal says why. The
            # key card's missing vault is answered the same way (`vault_unavailable`).
            print("diffox: a repository save cannot ask GitHub as the App: this server has no App key", file=sys.stderr)
            raise Problem(503, "app_unavailable", detail="this server cannot ask GitHub as the App") from None
        with connect() as conn:
            try:
                was, after = settings_writes.save_repository(
                    conn, settings, installation_id, name=found_name, repository_id=found_id, posted=posted,
                    skip=skip, actor=console._customer(family), expect=expect)
            except settings_writes.Refused as exc:
                raise Problem(400, "validation_failed", fields=[{"name": exc.field, "code": "not_offered"}]) from None
            except ValueError:
                raise Problem(400, "validation_failed") from None
            except settings_writes.Moved:
                raise Problem(412, "precondition_failed") from None
            reviewed = [entry for entry in metrics.reviewed_repositories(conn, installation_id=installation_id)
                        if entry[1] == found_id or (entry[1] is None and str(entry[0]).lower() == found_name)]
            stored_row = preferences.account_row(conn, installation_id)
        # READ BACK AS THE LIST READS IT, from what was just stored: the repository as the App reaches it now.
        (repo,) = [found for found in console.repository_facts(
            ([{"id": found_id, "full_name": found_name}], True), reviewed, stored_row, settings)
            if found.repository_id == found_id]
        return JSONResponse({**item(repo), "changed": [field for field in _REPOSITORY_FIELDS
                                                       if was.get(field) != after.get(field)]},
                            headers={**_NO_STORE, "ETag": settings_writes.repositories_tag(stored_row[2])})

    @api.get("/installations/{installation_id}/repositories")
    def _repositories(request: Request, installation_id: int):
        """The account's repositories, newest review first: what GitHub lists for the person, joined with what was
        reviewed and what the account stored, and for an owner also what only a review or a stored choice names."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
            _arrived(row)
            reviewed = metrics.reviewed_repositories(conn, installation_id=installation_id)
            stored_row = preferences.account_row(conn, installation_id)
        listed = github.installation_repositories(family.token, installation_id, request=github_request)
        repositories = console.repository_facts(listed, reviewed, stored_row, settings)
        if account.role != api_roles.OWNER:
            repositories = [repo for repo in repositories if repo.listed]
        return JSONResponse({
            "list_state": "unreadable" if listed is None else "cut" if listed[1] else "complete",
            "add_repository_url": github.installation_settings_url(account.type, account.login, installation_id),
            "items": [item(repo) for repo in repositories],
        }, headers={**_NO_STORE, **_owners_tag(account, settings_writes.repositories_tag(stored_row[2]))})

    @api.patch("/installations/{installation_id}/repositories/{repository_id}/settings")
    async def _repository(request: Request, installation_id: int, repository_id: int):
        """One listed repository's own settings, found by its GitHub id."""
        raw, sent, expect = presented(request), await _sent(request), _expected(request)
        return await run_in_threadpool(_save_repository, raw, installation_id, sent, repository_id=repository_id,
                                       expect=expect)

    @api.post("/installations/{installation_id}/repositories")
    async def _repository_by_name(request: Request, installation_id: int):
        """A repository's own settings by its owner/name, for one the list does not show (today's "Başka bir depo
        ayarla"): GitHub's list stopped before it, or no review has named it yet."""
        raw, sent, expect = presented(request), await _sent(request), _expected(request)
        return await run_in_threadpool(_save_repository, raw, installation_id, sent, repository_id=None,
                                       expect=expect)

    @api.get("/installations/{installation_id}/settings")
    def _settings(request: Request, installation_id: int):
        """The account's own settings: its product, review language, change notes and limits, with what each limit has
        counted so far; and, for its owner, who else may open a person's page."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
            _arrived(row)
            answer, knobs = _account_settings(conn, installation_id, owner=account.role == api_roles.OWNER)
        return JSONResponse(answer, headers={**_NO_STORE, **_owners_tag(account, settings_writes.tag(knobs))})

    @api.patch("/installations/{installation_id}/settings")
    async def _change_settings(request: Request, installation_id: int):
        raw, sent, expect = presented(request), await _sent(request), _expected(request)
        return await run_in_threadpool(_save_settings, raw, installation_id, sent, expect)

    def _save_settings(raw: str, installation_id: int, sent: tuple[bytes, str], expect: Optional[str]) -> JSONResponse:
        """The account's save; the sign-in is settled before the body is read, `_save_repository`'s rule."""
        family, _account = _reader(raw, installation_id)
        body = json_of(*sent)
        knobs = _knob_arguments(body)
        _owner_now(family, installation_id, "settings.write")
        with connect() as conn:
            try:
                moved = settings_writes.save_account(conn, installation_id, actor=console._customer(family),
                                                     expect=expect, **knobs)
            except records.CeilingRefused as exc:
                raise Problem(400, "validation_failed",
                              fields=[{"name": _KNOB_NAMES[column], "code": "out_of_range"}
                                      for column in exc.fields]) from None
            except ValueError:
                raise Problem(400, "validation_failed") from None
            except settings_writes.Moved:
                raise Problem(412, "precondition_failed") from None
            answer, stored = _account_settings(conn, installation_id, owner=True)
        changed = [] if not moved else [_KNOB_NAMES[knob] for knob in settings_writes.KNOBS if knob in moved[0]]
        return JSONResponse({**answer, "changed": changed},
                            headers={**_NO_STORE, "ETag": settings_writes.tag(stored)})

    # ---- the account's own Anthropic key (B8–B10) -----------------------------------------------------------------------

    @api.get("/installations/{installation_id}/key")
    def _key(request: Request, installation_id: int):
        """Whether the account stores a key of its own and its last four characters, and whether this server can seal
        one (`vault_ready`), so a console can say so before anybody pastes a key it would refuse."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
            _read_at, account, row = account_of(conn, family.family_id, installation_id)
            _arrived(row)
            stored = key_writes.shown(conn, installation_id)
        try:
            vault.public_key(settings)
            ready = True
        except vault.VaultError:
            ready = False
        return JSONResponse({**key_state(stored, owner=account.role == api_roles.OWNER), "vault_ready": ready},
                            headers={**_NO_STORE, **_owners_tag(account, key_writes.tag(stored))})

    @api.put("/installations/{installation_id}/key")
    async def _put_key(request: Request, installation_id: int):
        raw, sent, expect = presented(request), await _sent(request), _expected(request)
        return await run_in_threadpool(_keep_key, raw, installation_id, sent, expect)

    def _keep_key(raw: str, installation_id: int, sent: tuple[bytes, str], expect: Optional[str]) -> JSONResponse:
        """Store the key the body carries (`{"key": "…"}`) as today's card does; the sign-in is settled before the body
        is read, `_save_repository`'s rule, and ownership is asked of GitHub before anything is done with the key."""
        family, _account = _reader(raw, installation_id)
        body = json_of(*sent)
        _unknown(body, ("key",))
        # OUT OF THE BODY BEFORE ANYTHING ELSE IS DONE, and never into an answer: a value that is not text is refused by
        # its shape, without saying what it was.
        pasted = body.pop("key", "")
        if not isinstance(pasted, str):
            raise _key_refusal(key_writes.SHAPE)
        _owner_now(family, installation_id, "key.manage")
        try:
            # THE ENDS ARE TRIMMED, as the card trims them: a key copied off a page often brings a space with it.
            kept = key_writes.keep(connect, settings, installation_id, pasted.strip(), confirm_key=confirm_key,
                                   checks=key_checks, actor=console._customer(family), expect=expect)
        except settings_writes.Moved:
            raise Problem(412, "precondition_failed") from None
        if kept.outcome != key_writes.SAVED:
            raise _key_refusal(kept.outcome)
        # `null`, NOT 0, FOR AN ACCOUNT THAT IS NOT ALLOWED YET (`records.release_onto_own_key`): the release did not run,
        # because the account's admission releases what waits, and a 0 would say it ran and found nothing.
        return JSONResponse({**key_state(kept.stored, owner=True), "released_held_work": kept.freed},
                            headers={**_NO_STORE, "ETag": key_writes.tag(kept.stored)})

    @api.delete("/installations/{installation_id}/key")
    def _delete_key(request: Request, installation_id: int):
        """Delete the account's key. The same answer whether or not one was stored, as today's card's: a second press
        finds the state it asked for."""
        raw, expect = presented(request), _expected(request)
        family, _account = _reader(raw, installation_id)
        _owner_now(family, installation_id, "key.manage")
        try:
            ended = key_writes.forget(connect, installation_id, actor=console._customer(family), expect=expect)
        except settings_writes.Moved:
            raise Problem(412, "precondition_failed") from None
        if ended == key_writes.BUSY:
            raise _key_refusal(key_writes.BUSY)
        return JSONResponse(key_state(None, owner=True), headers={**_NO_STORE, "ETag": key_writes.tag(None)})
