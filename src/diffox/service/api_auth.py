"""The API's sign-in: OAuth 2.1's authorization code with PKCE, this server its own authorization server.

THE FLOW, for a console on another origin that cannot carry this server's cookie:
1. The console sends the person to `GET /auth/authorize` with its `redirect_uri`, its `state` and its PKCE
   `code_challenge`. This server sends them on to GitHub's authorize page for its own App, with a state and a PKCE
   pair of its own, and keeps the console's three in a sealed cookie only this path reads (`login.seal`).
2. GitHub sends them back to `GET /auth/callback`. This server trades GitHub's code for the person's GitHub token,
   keeps that token here (`api_sessions`), and sends them back to the console with a one-time code good for
   `CODE_SECONDS`.
3. The console posts that code and its PKCE verifier to `POST /auth/token`, and gets an access token that lives
   `ACCESS_SECONDS` and a refresh token. A refresh token is spent on its first use, and each use asks GitHub again
   whether the person's authorisation still stands.

THE ACCOUNTS THE PERSON MAY READ ARE ASKED AT STEP 2 AND AT EVERY REFRESH (`api_roles.standing`), and kept with the
sign-in (`api_store.keep_accounts`): the API's other requests read that answer and ask GitHub nothing.

🔴 THE GITHUB TOKEN NEVER REACHES THE BROWSER, as in `login`. The console holds two opaque tokens of this server's,
and the tables hold their sha256 and never themselves (`digest`).

A TOKEN OR CODE PRESENTED TWICE ENDS THE SIGN-IN. The second presenter of a one-time code, or of a spent refresh
token, is somebody holding a copy, and there is no telling which of the two is the person: the whole family is
revoked (`api_store.CODE_REUSED`, `REFRESH_REUSED`) and the console signs in again, which GitHub completes without a
screen for an App the person has already authorised.

THE ONE GET THAT WRITES is the callback, as OAuth requires; it is bound to the sealed state the authorize step set
in this browser, so a stray navigation cannot reach the write.

`def` ROUTES, for `login`'s reason: a blocking call on the event loop stalls every webhook delivery sharing the
process. THE TWO THAT TAKE A BODY are `async def` and read it themselves (`_json_body`), then hand the work to a
thread: the console's pattern, and `ceiling`'s invariant, because a body FastAPI reads on a route's behalf turns the
server's 413 for an oversized stream into a 400.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import sys
import urllib.parse
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from diffox.service import api_roles, api_store, console_files, github, login
from diffox.service.api import PREFIX, Problem, request_id
from diffox.service.panel import _base
from diffox.service.settings import Settings, console_origins_required

#: How long an access token lives. It is also how stale the person's standing at GitHub can get (`api_roles`), because
#: each refresh asks again.
ACCESS_SECONDS = 15 * 60
#: How long the one-time code lives between the callback and the console's exchange: one redirect and one request.
CODE_SECONDS = 60
#: The cookie that carries a sign-in from `/auth/authorize` to `/auth/callback`, and goes to those two paths alone.
STATE_COOKIE = "diffox_api_login"
CALLBACK = "/auth/callback"
#: How long a console waits before refreshing again when GitHub could not be asked and said nothing about when.
GITHUB_RETRY_S = 30
#: What a refusal for a missing or dead token says, as RFC 6750 asks of a bearer API.
_CHALLENGE = {"WWW-Authenticate": "Bearer"}
_INVALID_TOKEN = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
#: The console's `state`, and a token of ours as a console sends it back: RFC 3986's unreserved characters.
_STATE = re.compile(r"[A-Za-z0-9._~-]{16,512}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
#: An S256 challenge is a sha256 in unpadded base64url: always 43 characters. A verifier is 43 to 128 unreserved
#: characters (RFC 7636 §4.1).
_CHALLENGE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
#: The reasons a console may give when it ends a sign-in.
REVOKE_REASONS = (api_store.SIGNED_OUT, api_store.GITHUB_REVOKED)


def digest(value: str) -> str:
    """What the tables keep of a token or a code: its sha256, so a copy of them signs nobody in."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def allowed_redirect(origins: frozenset[str], value: Any) -> Optional[str]:
    """The console origin `value` returns to, when it is an address a sign-in may send a code to; `None` otherwise.

    AN ADDRESS ON ONE OF `Settings.console_origins`, and only a plain one: printable ASCII, no space, no backslash,
    and no fragment, which a code must not ride in. The origin is the scheme and the whole network location compared
    as a string, so a user part (`https://diffox.ai@elsewhere` is elsewhere), a port or a capital letter that is not in
    the list is not on it. The path is the console's own, and must be there."""
    if (not isinstance(value, str) or not value or len(value) > 2048 or not value.isascii()
            or not value.isprintable() or any(c in value for c in " \\#")):
        return None
    parts = urllib.parse.urlsplit(value)
    origin = f"{parts.scheme}://{parts.netloc}"
    return origin if origin in origins and parts.path.startswith("/") else None


def _with_query(uri: str, params: dict[str, str]) -> str:
    parts = urllib.parse.urlsplit(uri)
    added = urllib.parse.urlencode(params)
    return urllib.parse.urlunsplit(parts._replace(query=f"{parts.query}&{added}" if parts.query else added))


def _instant(moment: dt.datetime) -> str:
    """An instant as the contract writes every one: RFC 3339, UTC, `Z`."""
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _json_body(request: Request) -> Any:
    """The request's body as JSON, read by the route itself; `None` for an empty one (`json_of`).

    READ HERE AND NEVER BY FASTAPI (`ceiling`'s module docstring): `request.body()` is where the server's ceiling
    stops an oversized stream, and that refusal reaches `BodyCeiling` only from a read the route makes. A route that
    must settle who is asking before it says anything about the body reads the bytes itself and calls `json_of` after
    (`api_settings`)."""
    return json_of(await request.body(), request.headers.get("content-type", ""))


def json_of(raw: bytes, content_type: str) -> Any:
    """A body's bytes as JSON, `None` for an empty one. A body that is there is JSON or it is refused:
    `Content-Type: application/json`, 415 otherwise, so a browser can only send one after a preflight; and parseable,
    400 otherwise."""
    if not raw:
        return None
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise Problem(415, "unsupported_media_type", detail="the body must be application/json")
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise Problem(400, "validation_failed", detail="the body is not JSON") from None


def _fields(body: Any, allowed: tuple[str, ...], required: tuple[str, ...]) -> dict:
    """`body` when it is a JSON object of strings with every `required` name and no name outside `allowed`; a 400
    naming each name that is wrong otherwise. Unknown names are refused, the contract's rule for every write."""
    if not isinstance(body, dict):
        raise Problem(400, "validation_failed", detail="the body is not a JSON object")
    unknown = sorted(name for name in body if name not in allowed)
    if unknown:
        raise Problem(400, "unknown_field", fields=[{"name": name, "code": "unknown"} for name in unknown])
    wrong = [{"name": name, "code": "missing"} for name in required if name not in body or body[name] == ""]
    wrong += [{"name": name, "code": "not_a_string"} for name in allowed
              if name in body and not isinstance(body[name], str)]
    if wrong:
        raise Problem(400, "validation_failed", fields=wrong)
    return body


def _bearer(request: Request) -> Optional[str]:
    scheme, _, value = (request.headers.get("authorization") or "").partition(" ")
    value = value.strip()
    return value if scheme.lower() == "bearer" and _TOKEN.fullmatch(value) else None


def presented(request: Request) -> str:
    """The request's bearer token, or a 401 before any connection is opened: a request with none costs nothing."""
    raw = _bearer(request)
    if raw is None:
        raise Problem(401, "unauthenticated", headers=_CHALLENGE)
    return raw


def authenticated(raw: str, conn: Any, at: dt.datetime) -> api_store.Pair:
    """The pair behind the bearer token `raw` (`presented`), or a 401.

    `token_expired` FOR A TOKEN THAT WAS GOOD AND RAN OUT, `unauthenticated` for everything else (never issued, its
    sign-in revoked or past its end): the console refreshes after the first and signs in again after the second."""
    pair = api_store.pair_by_access(conn, digest(raw))
    if pair is None or pair.family.revoked_at is not None or pair.family.expires_at <= at:
        raise Problem(401, "unauthenticated", headers=_INVALID_TOKEN)
    if pair.access_expires_at <= at:
        raise Problem(401, "token_expired", headers=_INVALID_TOKEN)
    return pair


def _issue(conn: Any, family: api_store.Family, at: dt.datetime) -> JSONResponse:
    """A new pair for `family`, recorded by its hashes, and the answer that hands it over. The access token's life
    is `ACCESS_SECONDS` or what is left of the family's, whichever is shorter."""
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    access_expires = min(at + dt.timedelta(seconds=ACCESS_SECONDS), family.expires_at)
    api_store.issue_pair(conn, family_id=family.family_id, access_hash=digest(access), refresh_hash=digest(refresh),
                         at=at, access_expires_at=access_expires)
    return JSONResponse({
        "access_token": access, "token_type": "Bearer",
        "expires_in": int((access_expires - at).total_seconds()),
        "refresh_token": refresh, "refresh_expires_at": _instant(family.expires_at),
    }, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _end(conn: Any, family: api_store.Family, reason: str, at: dt.datetime) -> None:
    """Revoke `family` for `reason` and record it, once: a family already ended keeps its first reason and gains no
    second event."""
    if api_store.revoke(conn, family.family_id, reason, at=at):
        api_store.record(conn, family, reason, at=at)


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          exchange: Optional[Callable[..., dict]], whoami: Optional[Callable[[str], tuple[int, str]]],
          github_request: Callable[..., tuple[int, dict]], now: Callable[[], dt.datetime]) -> None:
    """Add the sign-in and `GET /me` to the API's application. `api.mount_api` calls it only when the sign-in's three
    secrets are set (`login.sign_in_available`). `github_request` is what the accounts are asked through
    (`api_roles.standing`). A return this server cannot answer is sent to the console's door."""
    client_id: str = settings.github_client_id  # type: ignore[assignment]
    client_secret: str = settings.github_client_secret  # type: ignore[assignment]
    secret: str = settings.session_secret  # type: ignore[assignment]
    origins = frozenset(console_origins_required(settings))
    trade = exchange if exchange is not None else login.exchange
    ask = whoami if whoami is not None else login.whoami

    def _cookie_path(request: Request) -> str:
        return f"{_base(request)}{PREFIX}/auth"

    @api.get("/auth/authorize")
    def _authorize(request: Request, redirect_uri: str = "", state: str = "", code_challenge: str = "",
                   code_challenge_method: str = ""):
        """Step 1. REFUSED WITHOUT A REDIRECT for anything wrong in the request: a `redirect_uri` off the list must not
        be sent anywhere, and the rest are the console's own mistakes, which a 400 names."""
        if allowed_redirect(origins, redirect_uri) is None:
            raise Problem(400, "redirect_uri_not_allowed",
                          detail="redirect_uri is not an address on one of the server's console origins")
        wrong = []
        if not _STATE.fullmatch(state):
            wrong.append({"name": "state", "code": "invalid"})
        if code_challenge_method != "S256":
            wrong.append({"name": "code_challenge_method", "code": "not_s256"})
        if not _CHALLENGE_SHAPE.fullmatch(code_challenge):
            wrong.append({"name": "code_challenge", "code": "invalid"})
        if wrong:
            raise Problem(400, "validation_failed", fields=wrong)
        ours, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        # GITHUB'S `redirect_uri`, RESOLVED ONCE: the authorize request names it and the code exchange must name the
        # same one, so it travels in the sealed cookie rather than being derived again from the callback's own headers.
        github_back = login.callback_uri(request, PREFIX + CALLBACK)
        response = RedirectResponse(
            login.authorize_url(client_id, github_back, ours, login.pkce_challenge(verifier)), status_code=302)
        sealed = login.seal(secret, {"s": ours, "v": verifier, "t": int(now().timestamp()), "g": github_back,
                                     "r": redirect_uri, "cs": state, "cc": code_challenge})
        response.set_cookie(STATE_COOKIE, sealed, max_age=login.STATE_MINUTES * 60, httponly=True, secure=True,
                            samesite="lax", path=_cookie_path(request))
        return response

    @api.get(CALLBACK)
    def _callback(request: Request, code: str = "", state: str = "", error: str = ""):
        """Step 2. A RETURN NO SIGN-IN IN THIS BROWSER STARTED IS A 400, and is sent nowhere: what it would be sent
        back to is in the cookie it does not have. Once the cookie holds, every outcome goes back to the console with
        its `state`: a code, or OAuth's `error` (`access_denied` when the person declined at GitHub,
        `temporarily_unavailable` when GitHub did not complete, `server_error` for any other refusal of GitHub's)."""
        packed = login.unseal(secret, request.cookies.get(STATE_COOKIE), now=int(now().timestamp()))
        started = (packed is not None and bool(state)
                   and hmac.compare_digest(packed["s"].encode("utf-8"), state.encode("utf-8")))
        redirect_uri = packed.get("r") if started else None
        console_state, challenge = (packed.get("cs"), packed.get("cc")) if started else (None, None)
        github_back = packed.get("g") if started else None
        origin = allowed_redirect(origins, redirect_uri)
        if (not started or origin is None or not isinstance(console_state, str) or not isinstance(challenge, str)
                or not isinstance(github_back, str)):
            # A PERSON IS AT THIS ADDRESS, in a browser, with nothing this server can answer them with: the cookie a
            # sign-in keeps ran out while they were at GitHub, the sign-in began in another browser, or the console it
            # began for is no longer one this server sends a code to. A problem document here was a page of JSON, which
            # a browser in the dark theme drew as a black screen with a line of text on it. So
            # it is the console's door, saying the link is no longer good: an address of THIS server's, fixed, carrying
            # nothing of the request. The code is never traded.
            return RedirectResponse(f"{_base(request)}{console_files.SIGN_IN_NOT_STARTED}", status_code=302,
                                    headers={"Cache-Control": "no-store"})

        def back(**params: str) -> RedirectResponse:
            response = RedirectResponse(_with_query(redirect_uri, {**params, "state": console_state}),
                                        status_code=302, headers={"Cache-Control": "no-store"})
            response.delete_cookie(STATE_COOKIE, path=_cookie_path(request))
            return response

        if error or not code:
            return back(error="access_denied" if error == "access_denied" else "server_error")
        try:
            granted = trade(client_id=client_id, client_secret=client_secret, code=code,
                            code_verifier=packed["v"], redirect_uri=github_back)
            user_id, who = ask(granted["access_token"])
            accounts = api_roles.standing(granted["access_token"], who, github_request)
        except (login.ExchangeFailed, github.GitHubError, KeyError, ValueError, OSError) as exc:
            # The class and the exchange's own words, as `login` logs them; never the code.
            print(f"diffox: api sign-in {request_id(request)} failed at GitHub — {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return back(error="temporarily_unavailable")
        at = now()
        one_time = secrets.token_urlsafe(32)
        with connect() as conn:
            family = api_store.open_family(
                conn, github_user_id=user_id, login=who, token=granted["access_token"], origin=origin, at=at,
                expires_at=at + dt.timedelta(hours=login.session_hours(granted)))
            api_store.keep_accounts(conn, family.family_id, accounts, at=at)
            api_store.issue_code(conn, code_hash=digest(one_time), family_id=family.family_id,
                                 redirect_uri=redirect_uri, code_challenge=challenge,
                                 expires_at=at + dt.timedelta(seconds=CODE_SECONDS))
            api_store.record(conn, family, api_store.SIGNED_IN, at=at)
        return back(code=one_time)

    def _by_code(fields: dict) -> JSONResponse:
        """Step 3's first exchange. Every refusal is the same `invalid_grant`, so a refusal says nothing about which
        part was wrong. A code that came back, ran out, or arrives with another address or a verifier that does not
        match ends its family: the code is spent either way, and nobody else can ever finish that sign-in."""
        at = now()
        with connect() as conn:
            found = api_store.spend_code(conn, digest(fields["code"]), at=at)
            if found is not None:
                family = found.family
                if found.used_at is not None:
                    _end(conn, family, api_store.CODE_REUSED, at)
                elif (found.expires_at <= at or found.redirect_uri != fields["redirect_uri"]
                      or not _VERIFIER.fullmatch(fields["code_verifier"])
                      or not hmac.compare_digest(login.pkce_challenge(fields["code_verifier"]),
                                                 found.code_challenge)):
                    _end(conn, family, api_store.CODE_REFUSED, at)
                elif family.revoked_at is None and family.expires_at > at:
                    return _issue(conn, family, at)
        raise Problem(400, "invalid_grant")

    def _by_refresh(fields: dict) -> JSONResponse:
        """Step 3's every later exchange: a spent refresh token for a new pair.

        GITHUB IS ASKED BETWEEN TWO TRANSACTIONS, so no row is locked while it answers. The pair is read, GitHub is
        asked with the family's token, and the pair is then locked and spent; a request that spent it in between is
        the second presenter and ends the family, as one before the ask would have.

        GITHUB'S 401 ENDS THE FAMILY (`github_session_revoked`): the person took the App's authorisation back, or
        GitHub ended the token. ANY OTHER FAILURE TO ASK WRITES NOTHING: the refresh token stays unspent and the
        console tries again after `retry_after_s`. The accounts are asked in the same breath (`api_roles.standing`)
        and kept with the new pair, so a refresh that cannot read them is a refresh that did not happen."""
        refresh_hash = digest(fields["refresh_token"])
        at = now()
        with connect() as conn:
            pair = api_store.pair_by_refresh(conn, refresh_hash)
            live = pair is not None and pair.family.revoked_at is None and pair.family.expires_at > at
            if live and pair.rotated_at is not None:
                _end(conn, pair.family, api_store.REFRESH_REUSED, at)
                live = False
            read_before = api_store.accounts_read_at(conn, pair.family.family_id) if live else None
        if not live:
            raise Problem(400, "invalid_grant")
        family = pair.family
        accounts: list[api_store.Account] = []
        try:
            user_id, who = ask(family.token)
            if user_id == family.github_user_id:
                accounts = api_roles.standing(family.token, who, github_request)
                # AN ACCOUNT GAINED WHILE GITHUB WAS BEING ASKED (`api_store.ask_accounts_again`): the install's delivery
                # cleared the read time after this read began, so the list may predate the account, and writing it would
                # put the read time back over the mark. Asked once more, after the mark, the list holds it. The window
                # left is the moment between this look and the write below, not a GitHub round trip.
                if read_before is not None:
                    with connect() as conn:
                        asked_again = api_store.accounts_read_at(conn, family.family_id) is None
                    if asked_again:
                        accounts = api_roles.standing(family.token, who, github_request)
        except github.GitHubError as exc:
            if exc.status != 401:
                raise Problem(503, "github_unavailable",
                              retry_after_s=getattr(exc, "retry_after_s", None) or GITHUB_RETRY_S) from None
            user_id, who = None, family.login
        except (KeyError, ValueError, OSError):
            raise Problem(503, "github_unavailable", retry_after_s=GITHUB_RETRY_S) from None
        with connect() as conn:
            if user_id != family.github_user_id:
                _end(conn, family, api_store.GITHUB_REVOKED, at)
                answer = None
            else:
                locked = api_store.pair_by_refresh(conn, refresh_hash, lock=True)
                if locked is None or locked.family.revoked_at is not None:
                    answer = Problem(400, "invalid_grant")
                elif not api_store.rotate(conn, refresh_hash, at=at):
                    _end(conn, family, api_store.REFRESH_REUSED, at)
                    answer = Problem(400, "invalid_grant")
                else:
                    if who != family.login:
                        api_store.rename(conn, family.family_id, who)
                        family = family._replace(login=who)
                    api_store.keep_accounts(conn, family.family_id, accounts, at=at)
                    api_store.record(conn, family, api_store.REFRESHED, at=at)
                    return _issue(conn, family, at)
        if answer is None:
            raise Problem(401, "github_session_revoked", headers=_INVALID_TOKEN)
        raise answer

    @api.post("/auth/token")
    async def _token(request: Request):
        """Step 3: `{grant_type: "authorization_code", code, code_verifier, redirect_uri}` or
        `{grant_type: "refresh_token", refresh_token}`, as JSON."""
        return await run_in_threadpool(_grant, await _json_body(request))

    def _grant(body: Any) -> JSONResponse:
        grant = body.get("grant_type") if isinstance(body, dict) else None
        if grant == "authorization_code":
            return _by_code(_fields(body, ("grant_type", "code", "code_verifier", "redirect_uri"),
                                    ("code", "code_verifier", "redirect_uri")))
        if grant == "refresh_token":
            return _by_refresh(_fields(body, ("grant_type", "refresh_token"), ("refresh_token",)))
        _fields(body, ("grant_type",), ("grant_type",))
        raise Problem(400, "unsupported_grant_type")

    @api.post("/auth/revoke")
    async def _revoke(request: Request):
        """Sign out: the whole family behind the bearer token ends, and its GitHub token is wiped. ANY ACCESS TOKEN
        THIS SERVER ISSUED ENDS ITS SIGN-IN, one that ran out included, and one whose sign-in already ended answers
        the same 204: signing out never needs a refresh first and never fails for having happened. Only a token
        nobody issued is a 401."""
        return await run_in_threadpool(_sign_out, request, await _json_body(request))

    def _sign_out(request: Request, body: Any) -> Response:
        reason = api_store.SIGNED_OUT
        if body is not None:
            fields = _fields(body, ("reason",), ())
            if "reason" in fields:
                if fields["reason"] not in REVOKE_REASONS:
                    raise Problem(400, "validation_failed", fields=[{"name": "reason", "code": "invalid"}])
                reason = fields["reason"]
        raw, at = presented(request), now()
        with connect() as conn:
            pair = api_store.pair_by_access(conn, digest(raw))
            if pair is not None:
                _end(conn, pair.family, reason, at)
        if pair is None:
            raise Problem(401, "unauthenticated", headers=_INVALID_TOKEN)
        return Response(status_code=204)

    @api.get("/me")
    def _me(request: Request):
        """Who the bearer token belongs to, as of the sign-in or its last refresh: at most `ACCESS_SECONDS` old."""
        raw, at = presented(request), now()
        with connect() as conn:
            family = authenticated(raw, conn, at).family
        return JSONResponse({
            "github_user_id": family.github_user_id,
            "login": family.login,
            "avatar_url": f"https://avatars.githubusercontent.com/u/{family.github_user_id}?v=4",
            "is_operator": login.is_operator(settings, family.github_user_id),
            "session": {"expires_at": _instant(family.expires_at)},
        }, headers={"Cache-Control": "no-store"})
