"""The server's API for the console: `/api/v1`, JSON in and out, behind a sign-in of its own (`api_auth`).

WHERE IT RUNS: inside this server, as a sub-application mounted at `PREFIX` by `app.create_app`. Same process, same
wheel, no unit of its own. The server-rendered console, `/login`, `/callback` and the cookie session are untouched,
and nothing calls this until a console that speaks it is served.

A SUB-APPLICATION AND NOT A ROUTER, because its rules are its own and must not reach the pages:
* EVERY ERROR IS `application/problem+json` (RFC 9457) carrying the request's id: a route's refusal, a 404 or 405
  under the prefix, a body that does not parse, and a 500. Registered on the site's application, the same handlers
  would answer the site's own 404 page with JSON. The one exception is a body over the server's ceiling, which gets
  the server's own 413 (`ceiling`), as every other route does (`_on_crash`).
* ONLY A CONSOLE ORIGIN GETS A CORS ANSWER (`Settings.console_origins`), and no credentials ever: the API reads no
  cookie, so a browser has nothing ambient to send for another site.
* EVERY RESPONSE CARRIES `X-Request-Id`, and every error body repeats it, so a person quoting an error quotes the line
  the journal holds for it.

`_Edge` does the last two as the OUTERMOST layer of this application (`_Api.build_middleware_stack`, the move
`app._Application` makes for the security headers), so a 500 carries them too.

WHAT IT SERVES TODAY: `GET /meta` always; and when the sign-in's three secrets are set (`login.sign_in_available`), the
sign-in and `GET /me` (`api_auth`), the accounts (`api_accounts`), and each account's repositories, settings and own
Anthropic key (`api_settings`). The rest of the contract arrives a slice at a time, each with its flag in `capabilities`.
"""
from __future__ import annotations

import datetime as dt
import secrets
import sys
from collections.abc import Collection
from http import HTTPStatus
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException

from diffox.service import language, products, release, site_plugin
from diffox.service.app_identity import install_url_for
from diffox.service.ceiling import TooLarge
from diffox.service.db import connect as default_connect
from diffox.service.login import sign_in_available
from diffox.service.settings import Settings

PREFIX = "/api/v1"
#: The contract's version within v1: its minor grows with each additive change, and a console compares it to the
#: lowest it can work with before it calls anything else.
API_VERSION = "1.1"
PROBLEM = "application/problem+json"
#: What a preflight may ask for: the methods and headers the whole v1 contract uses, so a later slice adds a route and
#: not a CORS rule.
ALLOW_METHODS = "GET, POST, PUT, PATCH, DELETE"
ALLOW_HEADERS = "Authorization, Content-Type, Idempotency-Key, If-Match"
#: The header a file's answer says the reader's scope in (`scope.state`: `ok`, or `cut` where GitHub's list of their
#: repositories went on past what was read), since a file has no body to say it in as a list does (`api_reviews`' sheet).
SCOPE_HEADER = "Diffox-Scope-State"
#: What a console on another origin may read of an answer besides its body. EVERY HEADER AN ANSWER SAYS SOMETHING IN IS
#: NAMED HERE, or a browser hands the page `null` for it: a sheet's name and its scope ride in headers, and a console
#: that could not read them would save a file cut short without knowing.
EXPOSE_HEADERS = f"Retry-After, ETag, Deprecation, Sunset, X-Request-Id, Content-Disposition, {SCOPE_HEADER}"
#: How long a browser may reuse a preflight's answer.
PREFLIGHT_MAX_AGE_S = 600


class Problem(Exception):
    """A refusal a route raises, answered as `application/problem+json` with `code` as its stable name.

    `code` is what the console keys its words on; `detail` is English for a log and is never shown. `extra` holds the
    contract's other members (`retry_after_s`), and `headers` what the answer carries besides (`WWW-Authenticate`)."""

    def __init__(self, status: int, code: str, *, detail: Optional[str] = None,
                 headers: Optional[dict[str, str]] = None, **extra: Any) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.extra = extra


def request_id(request: Request) -> str:
    """This request's id, which `_Edge` set before anything else ran."""
    return request.scope["state"]["request_id"]


def problem(request: Request, status: int, code: str, *, detail: Optional[str] = None,
            headers: Optional[dict[str, str]] = None, **extra: Any) -> JSONResponse:
    """The one shape of every error this API answers.

    `type` IS `about:blank`, RFC 9457's own default, and `title` is then the status's phrase: the specific error is
    `code`. A `type` URL would have to resolve to a page that explains it, and none does."""
    body: dict[str, Any] = {"type": "about:blank", "title": HTTPStatus(status).phrase, "status": status,
                            "code": code, "request_id": request_id(request)}
    if detail:
        body["detail"] = detail
    body.update(extra)
    answer_headers = dict(headers or {})
    if "retry_after_s" in extra and extra["retry_after_s"] is not None:
        answer_headers["Retry-After"] = str(extra["retry_after_s"])
    return JSONResponse(body, status_code=status, media_type=PROBLEM, headers=answer_headers)


class _Edge:
    """Pure ASGI, the outermost layer of the API: the request id, and the CORS answer.

    NOT `BaseHTTPMiddleware`, for `language._Middleware`'s reason: `/webhook` shares this process.

    A PREFLIGHT IS ANSWERED HERE AND REACHES NO ROUTE: a console origin gets what it may send, any other origin a 403
    problem and no CORS header, which a browser reads as no. A plain request from another origin is served as any
    request is, without the CORS header: its answer is still the server's to give, and it is the browser that keeps
    it from that page. `Vary: Origin` on every answer, because the CORS header depends on it.
    """

    def __init__(self, app, origins: tuple[str, ...]) -> None:
        self.app = app
        self.origins = frozenset(origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = secrets.token_hex(8)
        scope.setdefault("state", {})["request_id"] = rid
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        allowed = origin if origin in self.origins else None

        def _decorate(message) -> None:
            out = MutableHeaders(scope=message)
            out["X-Request-Id"] = rid
            out.add_vary_header("Origin")
            if allowed is not None:
                out["Access-Control-Allow-Origin"] = allowed
                out["Access-Control-Expose-Headers"] = EXPOSE_HEADERS

        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            if allowed is None:
                response = problem(Request(scope), 403, "origin_not_allowed",
                                   detail="this origin is not one of the server's console origins")
            else:
                response = Response(status_code=204, headers={
                    "Access-Control-Allow-Methods": ALLOW_METHODS,
                    "Access-Control-Allow-Headers": ALLOW_HEADERS,
                    "Access-Control-Max-Age": str(PREFLIGHT_MAX_AGE_S)})

            async def _preflight(message):
                if message["type"] == "http.response.start":
                    _decorate(message)
                await send(message)

            await response(scope, receive, _preflight)
            return

        async def _send(message):
            if message["type"] == "http.response.start":
                _decorate(message)
            await send(message)

        await self.app(scope, receive, _send)


class _Api(FastAPI):
    """The API's application, with `_Edge` outside the whole stack it builds, `ServerErrorMiddleware` included."""

    def __init__(self, origins: tuple[str, ...]) -> None:
        super().__init__(title="diffox api", docs_url=None, redoc_url=None, openapi_url=None)
        self._origins = origins

    def build_middleware_stack(self):
        return _Edge(super().build_middleware_stack(), self._origins)


def _on_problem(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Problem)
    return problem(request, exc.status, exc.code, detail=exc.detail, headers=exc.headers, **exc.extra)


def _on_http(request: Request, exc: Exception) -> JSONResponse:
    """Routing's own refusals, in the API's shape: no such path, or not with this method."""
    assert isinstance(exc, StarletteHTTPException)
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    return problem(request, exc.status_code, code, headers=dict(exc.headers or {}))


def _on_invalid(request: Request, exc: Exception) -> JSONResponse:
    """A parameter FastAPI could not read as its declared type, in the API's shape. No route declares a body for
    FastAPI to parse (`api_auth._json_body` says why), so this is a query or path parameter and never the body."""
    return problem(request, 400, "validation_failed", detail="a parameter is not of its declared type")


def _on_crash(request: Request, exc: Exception) -> JSONResponse:
    """A 500, in the API's shape. The journal line names the request's id and the exception's class, never its
    message: a message can carry what the request carried, and a token is what this API's requests carry.

    🔴 EXCEPT THE CEILING'S REFUSAL, which is re-raised, not answered. An oversized stream stops inside the route's own
    body read as `ceiling.TooLarge`, and the server's `BodyCeiling` turns it into the 413 every other route gives; this
    handler sits inside that middleware, so answering it here would send a 500 first and leave the ceiling nothing to
    say. A declared length over the ceiling never reaches the API at all, so the 413 has one shape either way."""
    if isinstance(exc, TooLarge):
        raise exc
    print(f"diffox: api request {request_id(request)} failed — {type(exc).__name__}", file=sys.stderr)
    return problem(request, 500, "internal_error")


def products_served(settings: Settings) -> list[str]:
    """The products this server can run, by the names a customer chooses between and never an engine's."""
    return [products.NAMES[""]] + ([products.ULTRA] if settings.ultra_selectable else [])


def meta(settings: Settings, mention: Callable[[], Optional[str]], served: Optional[str] = None,
         site_pages: Collection[str] = ()) -> dict:
    """`GET /meta`: what a console asks a server before anything else, signed in or not.

    `sign_in` IS `None` WHEN THIS SERVER CANNOT SIGN ANYONE IN (`sign_in_available`), and its `app_slug` and
    `install_url` are `None` while the App's handle is not known yet (`app._identity_that_can_be_learned_late`): an
    unknown handle and a server without a sign-in are two different answers.

    `release` IS THE NAME THE DEPLOY GAVE THIS INSTALLATION (`release.packaged`, read once when the API is mounted), and
    `None` where nobody named it: a checkout, a wheel built by hand, the public tree.

    `site_pages` ARE THE ADDRESSES OF THE SITE BESIDE THIS SERVER THAT A CONSOLE MAY LINK (`site_plugin.menu_pages`), each
    in English, and an empty list on a server with no site: its help, privacy and terms would be dead links there.

    `capabilities` NAMES WHAT THIS SERVER SERVES beyond what every server serves (this, the sign-in, the accounts and
    their repositories, settings and key), and is empty until a later slice serves something to flag: a console hides
    what is missing from it. A server that cannot seal a key still serves the key's requests, and says so in the key's
    own answer (`vault_ready`)."""
    sign_in = None
    if sign_in_available(settings):
        handle = mention()
        slug = handle.strip().lstrip("@") if handle else None
        install = install_url_for(handle)
        sign_in = {"provider": "github", "app_slug": slug if install else None, "install_url": install}
    return {
        "api_version": API_VERSION,
        "release": served,
        "site_pages": sorted(site_pages),
        "sign_in": sign_in,
        "languages": list(language.AVAILABLE),
        "products": products_served(settings),
        "capabilities": {},
    }


def mount_api(app: FastAPI, settings: Settings, *,
              connect: Optional[Callable[[], ContextManager[Any]]] = None,
              mention: Callable[[], Optional[str]] = lambda: None,
              exchange: Optional[Callable[..., dict]] = None,
              whoami: Optional[Callable[[str], tuple[int, str]]] = None,
              github_request: Optional[Callable[..., tuple[int, dict]]] = None,
              now: Optional[Callable[[], dt.datetime]] = None,
              installation_token: Optional[Callable[[int], str]] = None,
              confirm_key: Optional[Callable[[str], Any]] = None) -> FastAPI:
    """Mount the API at `PREFIX` on `app` and answer the API's own application.

    `exchange`, `whoami`, `github_request`, `installation_token` AND `confirm_key` ARE THE CALLS THAT LEAVE THIS BOX,
    injected for `login.mount_login`'s reason; `None` is the real one. `github_request` is what the accounts and the
    repositories are asked through (`api_roles`, `api_settings`), `installation_token` the App's token a repository save
    asks with, and `confirm_key` the one question asked of Anthropic before a key is stored (`own_key.confirm`). A member's
    reviews are read through `github_request` too, for the repositories GitHub shows them (`api_reviews`)."""
    # `api_auth`, `api_accounts`, `api_settings`, `api_reviews`, `api_search`, `api_security`, `api_diary`, `api_home`,
    # `api_ask`, `api_dashboard`, `api_pulls`, `api_costs` and `api_crash_reports` import this module for `Problem`.
    from diffox.service import (api_accounts, api_ask, api_auth, api_costs, api_crash_reports,  # noqa: PLC0415
                                api_dashboard, api_diary, api_home, api_pulls, api_reviews, api_search, api_security,
                                api_settings, appjwt, github, own_key)

    api = _Api(settings.console_origins)
    api.add_exception_handler(Problem, _on_problem)
    api.add_exception_handler(StarletteHTTPException, _on_http)
    api.add_exception_handler(RequestValidationError, _on_invalid)
    api.add_exception_handler(Exception, _on_crash)

    served = release.packaged()

    @api.get("/meta")
    def _meta():
        # ASKED PER CALL: the site is mounted after the API, where the server's own routes end (`site_plugin.install`)
        return meta(settings, mention, served, site_plugin.menu_pages(app))

    if sign_in_available(settings):
        opener = connect if connect is not None else (lambda: default_connect(settings))
        clock = now if now is not None else (lambda: dt.datetime.now(dt.timezone.utc))
        asked = github_request if github_request is not None else github.request
        api_auth.mount(api, settings, connect=opener, exchange=exchange, whoami=whoami, github_request=asked, now=clock)
        api_accounts.mount(api, settings, connect=opener, now=clock, mention=mention, github_request=asked)
        api_settings.mount(api, settings, connect=opener, now=clock, mention=mention, github_request=asked,
                           app_token=installation_token if installation_token is not None
                           else appjwt.tokens_for(settings),
                           confirm_key=confirm_key if confirm_key is not None else own_key.confirm)
        api_reviews.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_search.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_security.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_diary.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_home.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_ask.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_dashboard.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_pulls.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_costs.mount(api, settings, connect=opener, now=clock, github_request=asked)
        api_crash_reports.mount(api, settings, connect=opener, now=clock)
    app.mount(PREFIX, api)
    return api
