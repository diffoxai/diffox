"""The application object, and the one route it carries.

WHY A FACTORY. A module-level application is constructed at import time, which means
a test importing this module gets whatever `os.environ` happened to hold, and two
tests cannot ask for two configurations. `create_app()` also keeps `load()` off the
import path entirely: an incomplete environment must fail where somebody is looking
at it, not as a `ModuleNotFoundError`-shaped mystery during collection.

IT NOW CALLS `load()`, AND THAT REVERSES THE SENTENCE THAT USED TO BE HERE. It read:
"Settings arrive when there is a handler that needs them; calling it here would make an
application object impossible to build without a database URL, and the next task's tests
would have to satisfy a dependency they are not testing." There is now a handler that
needs them, and BOTH halves of the objection are answered rather than ignored —
`settings` is a parameter, so a test hands in the configuration it is testing, which is
also how the tests of this task satisfy no dependency they are not testing, and only a
caller who hands in NOTHING pays for reading the environment. Resolving at construction
rather than per request is the point: an incomplete deployment must fail at startup,
where somebody is looking, and not on the first customer's pull request, where the
failure costs a review GitHub will never resend.

`our_bot_id` IS OPTIONAL AND FAILS CLOSED. It is a per-deployment fact about a GitHub
App that does not exist yet, and it does not belong in `Settings`, whose fields are what
the SERVICE cannot start without. Absent, `webhook` drops EVERY bot comment: it gives up
a feature rather than opening a loop. The alternative — a `None` id compared against a
sender id — is the "absent key read as a value" class arriving inside a security
guard.

`our_mention` IS THE SECOND OF THOSE, AND FAILS CLOSED THE SAME WAY. It is the App's
handle, the thing a customer types to ask for a review by hand (§5.4's one
`issue_comment` that MAY queue one). `create_app` now DERIVES it from `GET /app` when the
caller does not supply one — see `derived_identity` — and leaves it absent when GitHub
cannot be asked. Absent, nothing is a mention: the feature is given up rather than turned
into a door that spends money on every comment. The two live together on purpose: they are
the same class of fact and they fail in the same direction, so a reader who finds one
knows what the other is.

🔴 THIS PARAGRAPH SAID "which is every deployment today, because the App is not
registered" UNTIL 2026-08-26, WHICH IS THE COMMIT THAT MADE IT FALSE. The App has been
registered since the day before. Found by the hosted service reviewing its own change —
the first finding it ever published, on the pull request that made publishing work.

AND "ABSENT" IS NOW A CONDITION AND NOT A SENTENCE. Both halves are still optional and
still fail closed, but neither is fixed at mount time any more: `create_app` hands
`mount_webhook` a resolver — `_identity_that_can_be_learned_late` — that the front door
asks per delivery, so a GitHub blip during a deploy costs the mentions that arrive in the
next `IDENTITY_RETRY_S` rather than every mention until the next restart.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from typing import Any, Callable, ContextManager, Iterable, Optional

from fastapi import FastAPI
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Mount

from diffox.service.api import mount_api
from diffox.service.console_files import Build as ConsoleBuild, mount_console_files, packaged as packaged_console
from diffox.service.console_moved import mount_console_moved
from diffox.service.db import connect as default_connect
from diffox.service.settings import Settings, load
from diffox.service.ui import mount_ui
from diffox.service.ceiling import BodyCeiling
from diffox.service import security, site_plugin, traffic
from diffox.service.app_identity import install_url_for, product_name
from diffox.service.language import mount_language
from diffox.service.login import mount_login, sign_in_available
from diffox.service.panel import mount_panel
from diffox.service.webhook import mount_webhook

#: What GitHub can answer with for `slug`: it lowercases the App's name and replaces
#: spaces and special characters with hyphens, so the result starts with an alphanumeric
#: and carries nothing else. Deliberately NOT length-bounded here — the 34-character limit
#: is on the NAME and a bound retyped from documentation is a second authority that rots.
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")


class _Application(FastAPI):
    """FastAPI, with `security.Headers` OUTSIDE the whole stack it builds.

    NOT `add_middleware`, AND THAT IS THE POINT OF THE CLASS. Starlette puts
    `ServerErrorMiddleware` outside every user middleware (`build_middleware_stack`), so the 500
    it answers for an unhandled exception never passes back through one: added with
    `add_middleware`, the headers would be on every response but that one.
    `test_a_500_carries_them_too` is what holds this.
    """

    def build_middleware_stack(self):
        return security.Headers(super().build_middleware_stack())


def create_app(
    settings: Optional[Settings] = None,
    *,
    our_bot_id: Optional[int] = None,
    our_mention: Optional[str] = None,
    connect: Optional[Callable[[], ContextManager[Any]]] = None,
    find_sites: Callable[[], Iterable[Any]] = site_plugin.installed,
    console: Optional[ConsoleBuild] = None,
) -> FastAPI:
    """Build the ASGI application, with `/webhook` mounted.

    `settings is None` reads the environment ONCE, here, and raises
    `ConfigurationError` naming every variable that is missing. Written as an explicit
    `is None` and never as `settings or load()`: an object and an absence are different
    things, and `or` is how the second becomes the first somewhere nobody is looking.

    `find_sites` answers the installed sites' entry points (`site_plugin.installed`, the
    package metadata's `diffox.site` group); a test hands in its own list to build the
    server with no site, or with two.

    `console` is the console's build to serve at `/console` (`console_files.Build`); `None` reads the one this
    installation carries, which is none in a checkout (`console_files.packaged`). `/console` IS THAT BUILD, or with none
    an unknown address (the site's 404); the addresses of the console this server once drew answer with where each
    went (`console_moved`) either way.
    """
    # `_Application` AND NOT `FastAPI`: every response this process sends carries the site's
    # security headers, a 500 included (`security`, and the class's own docstring).
    app = _Application(
        title="diffox",
        # 🔴 STALE AS OF THE RENAME'S THIRD STEP: this comment used to read "`vipuna`
        # is the customer-facing name and appears only on the comment's author line" —
        # true while the executed name and the package name were split. They are not
        # any more: the console scripts answer to `diffox` and the App itself answers
        # to `@diffox-ai`, so there is no second name left to distinguish from this
        # title. What stays internal is narrower than "the package": module paths,
        # because renaming THOSE would rewrite every
        # sourced number in the measurement record for nothing a customer can see — a hosted
        # customer installs no package and calls no CLI.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # A CEILING ON EVERY BODY BUT THE WEBHOOK'S, ADDED HERE — right after the app object
    # exists and before any route is mounted. `/webhook` streams its own body against
    # `webhook.MAX_BODY_BYTES` (25 MB); every other route here (the console's and
    # panel's POSTs) reads the whole body into memory before it looks at
    # who sent it, and DEFAULT_LIMIT is the only thing standing between that and a memory
    # DoS from anybody with `curl` (dev @ adf67234).
    #
    # 🔴 `add_middleware` PREPENDS, so calling it here does NOT make this the outermost
    # user middleware: `mount_language` below calls it again for its own `_Middleware`,
    # which lands OUTSIDE this one (Starlette runs the LAST-added user middleware first).
    # Verified rather than assumed — a two-middleware probe against this exact FastAPI
    # build showed `user_middleware == [later, earlier]` and an execution order of
    # `later-in, earlier-in, handler, earlier-out, later-out`. Harmless for what this
    # depends on: every `add_middleware` call, in any order, lands between
    # `ServerErrorMiddleware` and `ExceptionMiddleware`, which is the one relationship
    # `TooLarge`'s propagation needs (`ceiling.py`'s own docstring).
    app.add_middleware(BodyCeiling)
    # EVERY RESPONSE A CLIENT ASKED TO HAVE COMPRESSED, IS. Measured 2026-09-23 on the live
    # front door: 907,337 bytes went out whatever `Accept-Encoding` said, and served by the
    # same build with and without this line a phone's first paint was 5.2 s and 3.7 s
    # (Lighthouse, mobile, three runs each). Starlette's own middleware, as measured: it adds
    # `Vary: Accept-Encoding`, leaves fonts and archives alone, and compresses a body over
    # 128 KiB in a thread — the front door is that size, and must not hold the event loop
    # `/webhook` shares. HERE AND NOT AT THE PROXY, because the box's Caddyfile is not in
    # this repository: a setting nobody can review is a setting nobody can hold.
    app.add_middleware(GZipMiddleware, minimum_size=500)
    if settings is None:
        settings = load()
    # THE SITE IS CHOSEN BEFORE ANYTHING IS MOUNTED, so two installed sites refuse the start before the process
    # has done any work (`site_plugin.choose`). It is mounted below, where the server's own routes end.
    site = site_plugin.choose(find_sites())
    # THE APP'S IDENTITY, AND IT IS BUILT HERE — ABOVE `mount_webhook` — ON PURPOSE.
    #
    # 🔴 IT USED TO BE TWO SCALARS RESOLVED ONCE, and this line is where a bad minute at
    # startup became a blind process. `derived_identity` answers `(None, None)` on any
    # `GitHubError`, `MissingPrivateKey` or `OSError`, the scalars were handed to
    # `mount_webhook`, and until somebody restarted the service every `@`-mention and
    # every publish command settled `no_trigger` while every OTHER bot's comment settled
    # `bot_loop`. Nothing recovered it: both are decided states, so the hourly `redecide`
    # — which walks `received` only — never looked at them again. The late-learning
    # resolver existed and was built BELOW this call, so it repaired the install button
    # and the fleet page within five minutes while the customer's door stayed shut.
    identity = _identity_that_can_be_learned_late(settings, our_mention, our_bot_id)
    # ASKED ONCE HERE, so an operator reading the journal after a deploy still sees
    # `derived_identity`'s line at the moment of the deploy rather than on whichever
    # request happens to arrive first. Both halves supplied by the caller means no call.
    identity()

    def mention():
        """The handle alone, for the pages that only need the slug — off the SAME
        resolver the front door reads, so the install button and the handle the bot
        answers to cannot describe different Apps. It is ready before `mount_panel`
        because the fleet page asks whether the App is public, and that question needs
        the slug the handle carries."""
        return identity()[0]

    # 🔴 THE OPENER IS RESOLVED HERE, AND PASSING `connect` STRAIGHT THROUGH SHIPPED A
    # DEAD FEATURE. `uvicorn` serves this module as a FACTORY — `create_app` is called
    # with no arguments — so `connect` is `None` in production, and every other surface
    # copes by falling back to `default_connect(settings)` in its own body
    # (`panel.mount_panel`). The old front door's mount read `None` as "no database" and
    # drew no readout at all: the live figures shipped earlier were inert on the box,
    # and silently, because `_live` returns before it reads and so logs nothing. The readout
    # left the site on 2026-11-30 with its last page's price (`/pricing`); the tally below is
    # what still reads this opener.
    #
    # Found by asking the SERVED page for its readout after the v0.4 deploy. The wiring
    # test that was supposed to catch this handed `create_app` an opener of its own, so
    # it exercised the one path production does not take.
    #
    # RESOLVED ONCE, HERE, rather than a fifth copy of the fallback: `CLAUDE.md` — two
    # halves of one operation are derived from one resolved value.
    #
    # IT SITS ABOVE `mount_language` BECAUSE THE SITE-TRAFFIC TALLY IS ITS NEWEST READER,
    # and a tally has this failure with no readout to show it: handed `None` it counts in
    # memory for the life of the process and writes nothing
    # (`test_the_service_counter_writes_through_the_connection_production_resolves`).
    opener = connect if connect is not None else (lambda: default_connect(settings))
    # THE VISITOR'S LANGUAGE, BOUND AROUND EVERY REQUEST before any page reads it: a
    # middleware, so no route threads a code through its helpers. `/lang/<code>` is the
    # footer menu's door; the cookie it sets beats the browser's own preference list.
    mount_language(app)
    # THE SITE-TRAFFIC COUNTER, RIGHT AFTER THE LANGUAGE MIDDLEWARE, FOR THE ORDER IT LANDS IN:
    # `add_middleware` prepends, so it runs OUTSIDE `mount_language`'s and sees what that one
    # let out. A visit is counted as a page answers it — a 200 of `text/html` at an address
    # `seo.indexable` accepts — so `/`'s 302 to `/tr/` is not a view and `/tr/` is, and what
    # `mount_language` answers on a public page is what is counted. PURE ASGI, NOT
    # `BaseHTTPMiddleware`, for `language._Middleware`'s reason: `/webhook` shares this
    # process and has ten seconds, and the counter adds a dictionary increment to a page and
    # a method comparison to everything else. The database is touched only by the tally's own
    # flush, never on a response.
    tally = traffic.Tally(opener)
    traffic.mount_traffic(app, tally, public_url=settings.public_url)
    # THE STYLESHEET FIRST: public, no data, one route every panel page links.
    mount_ui(app)
    mount_webhook(app, settings, identity=identity, connect=connect)
    # AFTER the webhook, and it mounts NOTHING without an operator and a sign-in. The panel is a
    # control surface on the same process the deliveries arrive on, so it is the half
    # that must not be able to take the other down: no route it adds may shadow
    # `/webhook`, and a deployment that never named an operator gets no routes at
    # all rather than an open page.
    mount_panel(app, settings, connect=connect,
                app_public=_visibility_that_can_be_learned_late(mention),
                # THE ACCOUNT MENU'S INSTALL ROW on the operator surface: the console's own link, per request.
                install_url=lambda: install_url_for(mention()))
    # THE CUSTOMER'S DOOR, after the operator's and before the landing: both mount
    # nothing unless the three sign-in secrets are present, and the landing shows a
    # Sign in link only when they did (customer-panel spec 2026-09-02 §3). THE SAME TALLY AS
    # THE COUNTER'S, handed to the door that counts a press of "Continue with GitHub", so that a
    # press lands where a view does and the Growth page reads one table. A share link's press
    # reaches the same tally through `/seen`, on the pages the blog declares below.
    # 🔴 ONE CONSOLE AT `/console`: THE BUILD THE RELEASE PINS (the console pin), OR NONE (2026-12-11). The pages
    # this server drew are mounted nowhere any more, and their addresses, which every reviewed pull request's comment
    # links to, are answered with the screen that took their place (`console_moved`) whether or not a build is here.
    # An installation that carries none (a checkout, CI's wheel, a release whose pin names nothing) has no console, and
    # `/console` is the site's 404 there; a rollback is a release tag, whose wheel carries its own console.
    build = console if console is not None else packaged_console()
    # THE SIGN-IN LANDS ON THE CONSOLE'S ADDRESS, and a return this server cannot answer goes to its door (`login`)
    mount_login(app, settings, connect=connect, tally=tally)
    mount_console_moved(app)
    # THE CONSOLE'S API (`api`), at `/api/v1`, before the site for the site's reason: nothing the site mounts can shadow
    # it. It mounts `/meta` always and its sign-in only on the three secrets `mount_login` asks for, and reads the same
    # resolved opener and the same handle as every surface above it.
    mount_api(app, settings, connect=opener, mention=mention)
    # THE CONSOLE'S FILES (`console_files`), at `/console`, WHERE THIS INSTALLATION CARRIES A BUILD OF IT: the deploy
    # fetches the one the console pin names into the wheel, and a wheel without one mounts nothing here. AFTER
    # `console_moved`, whose addresses lie under the same prefix and must be answered first; before the site for the
    # API's reason. It reads its data from the API above with a sign-in of its own.
    mount_console_files(app, build)
    # THE SITE LAST, after every route the server owns: whatever it mounts lands below `/webhook`, the console and
    # the operator's panel in the route table, so a public page is structurally unable to shadow any of them. It is
    # handed the mention `create_app` already resolved rather than resolving its own, so the install link and the
    # handle the bot answers to cannot describe different Apps. With no site installed this is the server's own
    # home page and 404 (`site_plugin.DEFAULT`).
    site_plugin.install(app, site, site_plugin.Context(
        settings=settings, mention=mention, sign_in=sign_in_available(settings), product=product_name(),
        public_url=settings.public_url, ultra_selectable=settings.ultra_selectable))
    # HEAD IS DERIVED, NOT DECLARED PER ROUTE. Measured 2026-09-22: `/favicon.ico`
    # answered HEAD and `/` answered 405, because the icon routes spell
    # `methods=["GET", "HEAD"]` and every other GET-only route did not — a third list to
    # keep in step, and one whose length moves with the table below.
    # Starlette empties the body for a HEAD itself; what was missing was permission.
    # THIS RUNS AFTER EVERY MOUNT ON PURPOSE: a route added below this loop would not be
    # covered, which `test_the_http_contract.py` is what catches. AND IT READS INSIDE A MOUNTED
    # APPLICATION (`every_route`): the API's routes live in one, and a loop over the top table alone left them 405.
    for _route in every_route(app.routes):
        _methods = getattr(_route, "methods", None)
        if _methods and "GET" in _methods and "HEAD" not in _methods:
            _route.methods = set(_methods) | {"HEAD"}
    return app


def every_route(routes: Iterable[Any]) -> Iterable[Any]:
    """Every route in `routes`, and every route of every application mounted among them: the table a request is
    actually matched against. The rule that every GET answers HEAD, and the test that holds it, both read this."""
    for route in routes:
        yield route
        if isinstance(route, Mount):
            yield from every_route(route.routes)


#: How long the front door waits before asking GitHub about this App again.
#:
#: A PUBLIC ROUTE MAY NOT BECOME A WAY TO MAKE US CALL GITHUB. Five minutes means at most
#: twelve `GET /app` an hour, and only while an answer is missing — once BOTH halves are
#: known nothing is asked again for the life of the process. Without a floor, an
#: unauthenticated visitor could drive one call per page view, and `/webhook` is now on the
#: same resolver, so an unsigned request could too.
#:
#: IT BOUNDS RECOVERY AS WELL AS COST, AND THAT IS THE TRADE. `create_app` primes the
#: resolver with one ask at startup — which is where the journal line an operator greps
#: after a deploy comes from — so a blip means the next five minutes of requests are served
#: from the failed answer rather than from a second ask on the first request. That second
#: ask is what the two-scalar version did, and it was two `GET /app` back to back for one
#: fact; one ask per interval is the rule this file states everywhere else.
IDENTITY_RETRY_S = 300.0


def _identity_that_can_be_learned_late(settings, mention, bot_id, *, _now=time.monotonic):
    """A callable answering `(handle, bot id)`, asking again while either is unknown.

    🔴 THE STARTUP ANSWER USED TO BE THE ONLY ANSWER. `create_app` runs on every release
    — `diffox-deploy-local` restarts this service — and `derived_identity` returns
    `(None, None)` on any `GitHubError`, `MissingPrivateKey` or `OSError`, a urllib
    timeout included. So one blip during a deploy served the marketing page with
    `installation link unavailable` to every visitor until somebody restarted it again.

    🔴 AND IT ANSWERED THE HANDLE ALONE, WHICH IS WHY THE SAME BLIP COST MORE THAN A
    BUTTON. Its docstring said so — "WHAT IT DOES NOT DO is refresh the webhook's
    `our_bot_id`, which is fixed at mount time and would need the same treatment to be
    honest" — and named the button as the one surface anything had recorded losing. The
    webhook was losing more: with no handle nothing is a mention, so every
    `@diffox-ai review` and every `@diffox publish …` settled `no_trigger`, and with no
    id `webhook._is_a_comment_we_wrote` falls back to "is the author a Bot at all" and
    settles every OTHER bot's comment `bot_loop` — 89 of them on 2026-08-26, measured on
    the box. Both are decided states, so nothing retried any of it. Prose that records a
    gap is still a record of a gap, and this is the change that closes it.

    BOTH HALVES OFF ONE `GET /app`, which is `derived_identity`'s own rule: two answers
    about one App are two chances to describe different Apps. Three rules keep the pair
    honest, and the first two were a review finding on the branch that wrote this:

      * A CALLER'S HALF IS NEVER REPLACED. `mention` and `bot_id` are what the caller
        already knew, and an ask must not override a deployment's own arrangement.
      * A FRESH NON-`None` HALF WINS OVER A LEARNED ONE, so the pair converges on the
        LAST answer rather than gluing an old half to a new one. Without it: a startup
        that answered `("@old", None)` — an App with no installations yet — followed by
        a rename and a first install would hold `("@old", 999)`, two halves of two
        answers, and `@new review` would match nothing. `derived_identity`'s only partial
        shape is `(handle, None)` (a failed `/app` gives `(None, None)`), so with this
        rule a complete answer always replaces both learned halves at once.
      * A LEARNED HALF IS NEVER UN-LEARNED BY A LATER `None`. An ask that fails must not
        throw away what an ask that worked found out.

    ONE ASK PER INTERVAL EVEN UNDER A BURST, which needs the lock and not just the floor.
    `webhook._run` is handed to `run_in_threadpool`, so N deliveries arriving together are
    N threads in here at once; a bare check-then-set lets all N read the same stale
    `asked`, pass the floor and each call GitHub — the floor's whole promise ("at most
    twelve `GET /app` an hour") turned into N per burst, drivable by anyone who can POST
    to `/webhook`. The SLOT IS CLAIMED UNDER THE LOCK AND THE CALL IS MADE OUTSIDE IT:
    holding it across up to three GitHub round trips at `github.TIMEOUT_S` each would park
    every other delivery in the threadpool behind one slow network call, and a loser has a
    perfectly good answer to give — the one it already knows.

    IT KEEPS ASKING WHILE THE ID IS ABSENT AND THAT IS DELIBERATE. An App with no
    installations has no id to learn (`derived_identity` says so on stderr), so this asks
    again every `IDENTITY_RETRY_S` until it gains its first one — which is the direction
    that heals, and is bounded by the floor at twelve calls an hour either way.
    """
    state = {"mention": mention, "bot_id": bot_id, "asked": None}
    lock = threading.Lock()

    def _resolve():
        with lock:
            known = (state["mention"], state["bot_id"])
            if None not in known:
                return known
            now = _now()
            if state["asked"] is not None and now - state["asked"] < IDENTITY_RETRY_S:
                return known
            # THE SLOT IS TAKEN BEFORE THE CALL, not after it: a thread that asked GitHub
            # and only then wrote `asked` would leave the floor open for the whole length
            # of its own network call, which is precisely the burst window.
            state["asked"] = now
        fresh_mention, fresh_bot = derived_identity(settings)
        with lock:
            if mention is None and fresh_mention is not None:
                state["mention"] = fresh_mention
            if bot_id is None and fresh_bot is not None:
                state["bot_id"] = fresh_bot
            return state["mention"], state["bot_id"]

    return _resolve


def _probe_public_app(slug: str) -> Optional[bool]:
    """Whether GitHub serves this App's public record WITHOUT a token: `True` on 200,
    `False` on 404 — the documented answer for a private App — and `None` for anything
    else, because unreachable is not private. Five seconds, no retries: a page must
    never wait on this."""
    import urllib.error  # noqa: PLC0415 - the one caller that reaches the network
    import urllib.parse
    import urllib.request
    req = urllib.request.Request(
        f"https://api.github.com/apps/{urllib.parse.quote(slug, safe='')}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "diffox"})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status == 200
    except urllib.error.HTTPError as exc:
        return False if exc.code == 404 else None
    except Exception:  # noqa: BLE001 - a probe; the reason is in the docstring
        return None


def _visibility_that_can_be_learned_late(mention, *, _now=time.monotonic, _probe=_probe_public_app):
    """A callable answering whether the App is PUBLIC — `True`, `False`, or `None` for
    "not known" — asking GitHub at most once per `IDENTITY_RETRY_S`.

    🔴 THE APP WAS PRIVATE FOR NINE DAYS AND NOTHING SAID SO. A private GitHub App
    installs only on its owner's account; every review this service had ever run was
    on that account, so the flag was invisible until the transfer to an organization made
    that account's own install impossible (2026-09-03). The fleet page reads this so the
    fact has a reader.

    RE-ASKED IN BOTH DIRECTIONS: the operator who flips the switch wants the warning gone
    within the interval, and a switch flipped back wants it back. `mention` is
    the handle half of `_identity_that_can_be_learned_late`; without a handle there is no
    slug to ask about, and the answer is `None`, not a guess.
    """
    state = {"public": None, "asked": None}

    def _resolve():
        now = _now()
        if state["asked"] is not None and now - state["asked"] < IDENTITY_RETRY_S:
            return state["public"]
        handle = mention()
        if not handle:
            return None
        state["asked"] = now
        state["public"] = _probe(str(handle).lstrip("@"))
        return state["public"]

    return _resolve


def derived_identity(
    settings: Settings, *, request=None, sign=None, mint=None
) -> tuple[Optional[str], Optional[int]]:
    """The App's handle and the numeric id it posts as, both off one `GET /app`.

    🔴 `our_bot_id` WAS THE OTHER UNWIRED `create_app` ARGUMENT. Without it
    `webhook._is_a_comment_we_wrote` falls back to "is the author a Bot at all", which
    fails CLOSED — our own comment is never accepted — and takes every OTHER bot's comment
    with it. Measured on the deployment box on 2026-08-26: dozens of deliveries settled
    `bot_loop`, most of them another reviewer's comments, including any `/fp` verdict a
    bot might write. With the real id the guard keeps the property it was built for and
    stops dropping everybody else.

    🔴 THE ID NEEDS AN INSTALLATION TOKEN AND THE HANDLE DOES NOT. `GET /users/{slug}[bot]`
    answers 401 to an App JWT (measured), so this lists installations and mints a
    token from the first one. With NO installations there is nobody to review for and no
    delivery to guard, so the id is left absent — the closed direction, and the one that
    lets a brand-new App start.

    Both halves fail closed independently and say which one went, because a feature that
    is off and a feature that is off SILENTLY are different things.
    """
    from diffox.service.appjwt import (  # noqa: PLC0415
        MissingPrivateKey,
        app_jwt,
        installation_token,
    )
    from diffox.service.github import GitHubError  # noqa: PLC0415

    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    if sign is None:
        sign = app_jwt
    if mint is None:
        mint = installation_token

    try:
        jwt = sign(settings)
        _status, app = request("GET", "/app", token=jwt)
    except (GitHubError, MissingPrivateKey, OSError) as exc:
        # THE THIRD CONSEQUENCE WAS MISSING AND IT IS THE PUBLIC ONE. This line named the
        # two webhook effects, so an operator grepping the journal after a deploy had no
        # reason to connect a front door with no install button to it. The button is
        # derived from the same handle.
        print(
            f"diffox: could not ask GitHub about this App ({type(exc).__name__}), so "
            "`@`-mentions and our own comments will not be recognised, and the front "
            "door at `/` has no install button, until this is asked again",
            file=sys.stderr,
        )
        return None, None

    slug = app.get("slug")
    slug = slug.strip() if isinstance(slug, str) else ""
    if not _SLUG.fullmatch(slug):
        # 🔴 NEITHER HALF, AND THE SECOND ONE IS A SECURITY PROPERTY. `our_bot_id`
        # interpolates the slug into `f"/users/{slug}[bot]"` and `github.request` refuses
        # only a path that does not begin with `/` — so a slug carrying `/` or `?` would
        # change WHICH RESOURCE is requested. Handing a value to a second function after
        # deciding it is unusable is the whole defect; there is no identity to derive from
        # a name we have just refused.
        print("diffox: GitHub named no usable slug for this App, so neither "
              "`@`-mentions nor our own comments will be recognised", file=sys.stderr)
        return None, None

    return f"@{slug}", _bot_id_for(slug, settings, jwt, request, mint)


def _bot_id_for(slug, settings, jwt, request, mint) -> Optional[int]:
    """The numeric id `{slug}[bot]` posts as, or `None` with a reason on stderr."""
    from diffox.service.appjwt import (  # noqa: PLC0415
        MissingPrivateKey,
        TokenExchangeFailed,
    )
    from diffox.service.comment import our_bot_id as read_bot_id  # noqa: PLC0415
    from diffox.service.github import GitHubError  # noqa: PLC0415

    try:
        _status, listed = request("GET", "/app/installations", token=jwt)
        rows = listed.get("items") if isinstance(listed, dict) else listed
        if not rows:
            print("diffox: this App has no installations yet, so there are no comments"
                  " of ours to recognise", file=sys.stderr)
            return None
        token = mint(settings, rows[0]["id"]).token
        return read_bot_id(app_jwt=jwt, token=token, request=request, slug=slug)
    # `TokenExchangeFailed` IS NAMED, and it is not covered by the others: it subclasses
    # `RuntimeError` directly, not `GitHubError`. `installation_token` raises it when the
    # exchange answers without a usable token — the ordinary "this App cannot mint for
    # that installation" case — and letting it out of here would stop the front door from
    # STARTING over a fact that only disables the bot-loop guard. The hierarchy was read
    # rather than assumed.
    except (GitHubError, MissingPrivateKey, TokenExchangeFailed, OSError, KeyError,
            TypeError) as exc:
        print(
            f"diffox: could not derive this App's own user id ({type(exc).__name__}), "
            "so every bot's comment will be dropped rather than only ours",
            file=sys.stderr,
        )
        return None
