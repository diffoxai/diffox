"""The one place a public site attaches to this server: its pages, its 404, and what the operator pages read from it.

THE SERVER IS WHOLE WITHOUT A SITE. A site — a home page, documentation, a blog, legal pages — is installed beside
the server as a Python package that registers ONE object in the entry point group `diffox.site` (`GROUP`).
`create_app` finds it (`installed`, `choose`), hands it what its pages need (`Context`) and lets it mount its routes
where the server's own routes end, so a site route can never shadow `/webhook`, `/console` or `/admin`. With no site
installed the server mounts `DEFAULT`: a short home page that names the product and leads to the console, and a plain
404. Two sites installed is a refusal at startup (`TwoSites`): which of two front doors a server should serve is a
question nobody asked it, and answering it by import order would be answering it by accident.

THE DEPENDENCY RUNS ONE WAY. A site imports what it needs from the server (the language layer, the shell's helpers,
the App's identity); no server module imports a site module, and
`test_the_server_imports_no_site_module.py` reads every server module to hold that.

WHAT A SITE PROVIDES, read by name, every member but `mount` optional:

  * `mount(app, context)` — its routes. Called once, after every route of the server.
  * `not_found(request, context)` — the page a browser gets for an address nothing serves, `/console/…` and
    `/admin/…` included. The server keeps the decision of WHEN (`install`): a 404 asked for by a `GET` or `HEAD` that
    accepts `text/html`; every other error, and every other client, gets FastAPI's own answer. Absent, `DEFAULT`'s.
  * `menu_pages` — the English addresses among `account_menu.SITE_PAGES` that the console's account menu may link.
    Absent, none: a link to a page nothing serves is a dead button.
  * `posts(now)` — the posts live at `now`, as `traffic_page.PostRef`s, for the operator's traffic page.
  * `topics()` — `{slug: name}` of the site's topic pages, the name in the reader's language, for the same page.
  * `legal_unfilled()` — the operator details the site's legal pages still lack, for the operator's overview.

THE THREE READ HOOKS (`posts`, `topics`, `legal_unfilled`) ANSWER `None` WHEN THE SITE LACKS THEM, AND `None` MEANS "THIS
SERVER HAS NO SUCH THING". It is never `0` or an empty list: an empty list of posts reads as "the blog published
nothing", which is a different fact, and the operator page says which of the two it is. `menu_pages` is not a reading
but a permission, the pages a link may lead to, so its absence is the empty set: link nothing.
"""
from __future__ import annotations

import datetime as dt
import sys
from dataclasses import dataclass
from importlib import metadata
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response

from diffox.service import ui
from diffox.service.settings import Settings

if TYPE_CHECKING:
    from diffox.service.traffic_page import PostRef

#: The entry point group a site registers its one object under.
GROUP = "diffox.site"

#: Where the site `create_app` chose for an app is kept: `app.state.<this>`.
_STATE = "site"


@dataclass(frozen=True)
class Context:
    """What the server hands a site's `mount` and `not_found`: the values its own pages are built from.

    `mention` is the App's handle, ASKED PER CALL (`app._identity_that_can_be_learned_late`): a handle unknown at
    startup is learned later, and a page drawn after that must say it. `sign_in` is whether the sign-in door is
    mounted (`login.sign_in_available`), `product` the name every page says (`app_identity.product_name`),
    `public_url` and `ultra_selectable` the settings' own."""
    settings: Settings
    mention: Callable[[], Optional[str]]
    sign_in: bool
    product: str
    public_url: str
    ultra_selectable: bool


class TwoSites(RuntimeError):
    """More than one site is installed in `GROUP`. The server does not choose between them."""


class _Default:
    """The server's own front door, for a server no site is installed beside: a home page and a 404, both in English
    and both short. It reads no language table and links nothing but what this server serves."""

    #: The account menu links no site page: there is none.
    menu_pages: frozenset[str] = frozenset()

    def mount(self, app: FastAPI, context: Context) -> None:
        def _home(request: Request) -> HTMLResponse:
            product = ui.e(context.product)
            # THE CONSOLE ONLY WHERE IT IS MOUNTED: without the sign-in secrets there is no `/console`, and a link to
            # an address that answers 404 is worse than no link.
            door = '<p><a href="/console">Open the console</a></p>' if context.sign_in else ""
            return _plain(context.product, f"<h1>{product}</h1><p>{product} reviews pull requests on GitHub.</p>{door}")

        app.add_api_route("/", _home, methods=["GET"], include_in_schema=False)

    def not_found(self, request: Request, context: Context) -> Response:
        return _plain("Not found", f'<h1>Not found</h1><p>Nothing is served at this address.</p>'
                                   f'<p><a href="/">{ui.e(context.product)}</a></p>',
                      status_code=404, headers={"Cache-Control": ui.PRIVATE})


def _plain(title: str, body: str, *, status_code: int = 200, headers: Optional[dict[str, str]] = None) -> HTMLResponse:
    """`DEFAULT`'s page: a document with the server's own icons, and nothing fetched from anywhere."""
    return HTMLResponse('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                        '<meta name="viewport" content="width=device-width, initial-scale=1">'
                        f'<title>{ui.e(title)}</title>{ui.head_icons()}</head>'
                        f'<body><main>{body}</main></body></html>', status_code=status_code, headers=headers)


#: The site a server serves when none is installed.
DEFAULT = _Default()


def installed() -> tuple[metadata.EntryPoint, ...]:
    """Every entry point the installed distributions register in `GROUP`."""
    return tuple(metadata.entry_points(group=GROUP))


def choose(found: Iterable[Any]) -> Any:
    """The one site among the entry points `found`: `DEFAULT` when there is none, the loaded object when there is one,
    and `TwoSites` when there are more. ONE OBJECT REGISTERED TWICE (`value`, the `module:attribute` it loads) is one
    site, not two: the same distribution seen on two paths is not a choice to make. A site that fails to load raises
    its own error here, at startup, where somebody is looking."""
    distinct = {entry.value: entry for entry in found}
    if len(distinct) > 1:
        named = ", ".join(sorted(f"{entry.name} = {entry.value}" for entry in distinct.values()))
        raise TwoSites(f"diffox: more than one site is installed in the entry point group {GROUP!r} ({named}); "
                       "uninstall all but one")
    if not distinct:
        print(f"diffox: no site is installed in the entry point group {GROUP!r}, so `/` is the server's own "
              "short home page and every unknown address its plain 404", file=sys.stderr)
        return DEFAULT
    (entry,) = distinct.values()
    return entry.load()


def record(app: FastAPI, site: Any) -> None:
    """Say which site `app` serves, for the operator pages and the account menu to read (`of`)."""
    setattr(app.state, _STATE, site)


def of(app: FastAPI) -> Any:
    """The site `app` serves: the one `create_app` recorded, or `DEFAULT` for an app nobody recorded one on (a test
    that mounts the console or the panel alone has no site beside it)."""
    return getattr(app.state, _STATE, DEFAULT)


def install(app: FastAPI, site: Any, context: Context) -> None:
    """Mount `site` on `app` and answer every 404 a browser asks for with its page.

    THE WHEN IS THE SERVER'S AND THE WHAT IS THE SITE'S. Only a browser following a link asks for `text/html`; `curl`,
    a monitor and an API caller do not, and they get FastAPI's own JSON — as does every status that is not a 404, and
    every method but `GET` and `HEAD`. The page is drawn IN A THREAD: a site's page may ask for the App's handle,
    which can wait on GitHub, and this runs for any address a crawler cares to invent."""
    from fastapi.exception_handlers import http_exception_handler  # noqa: PLC0415
    from starlette.concurrency import run_in_threadpool  # noqa: PLC0415
    from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: PLC0415

    record(app, site)
    site.mount(app, context)
    render = site.not_found if hasattr(site, "not_found") else DEFAULT.not_found

    async def _not_found(request: Request, exc: StarletteHTTPException) -> Response:
        if (exc.status_code != 404 or request.method not in ("GET", "HEAD")
                or "text/html" not in request.headers.get("accept", "")):
            return await http_exception_handler(request, exc)
        return await run_in_threadpool(render, request, context)

    app.add_exception_handler(StarletteHTTPException, _not_found)


def menu_pages(app: FastAPI) -> frozenset[str]:
    """The site's addresses the account menu may link on `app`; none when the site names none."""
    site = of(app)
    return frozenset(site.menu_pages) if hasattr(site, "menu_pages") else frozenset()


def posts(app: FastAPI, now: dt.datetime) -> "Optional[tuple[PostRef, ...]]":
    """The posts live at `now` on `app`'s site, or `None` when the site has no posts to give (no blog, or no site)."""
    site = of(app)
    return tuple(site.posts(now)) if hasattr(site, "posts") else None


def topics(app: FastAPI) -> Optional[Mapping[str, str]]:
    """`{slug: name}` of the site's topic pages in the reader's language, or `None` when the site has none."""
    site = of(app)
    return dict(site.topics()) if hasattr(site, "topics") else None


def legal_unfilled(app: FastAPI) -> Optional[list[str]]:
    """The operator details the site's legal pages still lack, or `None` when the site has no legal pages."""
    site = of(app)
    return list(site.legal_unfilled()) if hasattr(site, "legal_unfilled") else None
