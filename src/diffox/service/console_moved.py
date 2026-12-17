"""Where the addresses of the console that was went, once the new console is the console (2026-12-10).

The console is a browser application served at `/console` (`console_files`). The one before it was pages this server
drew, at `/console/i/{installation_id}` and under it, and those addresses are written where this server cannot reach
them any more: in the comment of every pull request it reviewed ("Details on diffox", "settings"), in bookmarks, in
the address GitHub sends a person to when an install ends (`login`'s `/welcome`). This module answers each of them
with the address of the screen that took its place. It draws nothing and reads nothing.

EVERY ANSWER IS A `302`, NEVER A `301`. A browser keeps a permanent redirect for good, and the way back from a release
is a deploy of the tag before it (`deploy.yml`): a browser that had kept the redirect would go on leaving the old
pages after they were being served again.

NOBODY IS ASKED WHO THEY ARE. The new console signs its reader in itself and asks the API what they may read, so an
address that names an account the reader has no part in lands on the console's own "no such account", exactly as if
they had typed it. What is carried over is only what an address may say to anybody: which screen, the period, and the
mark of an install's landing.

THE TABLE IS THE WHOLE RULE (`TABS`, and the routes below): a screen that has no counterpart lands on the one that
holds what it showed, and an address under an account that names nothing lands on the account's opening page.
"""
from __future__ import annotations

import urllib.parse

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import RedirectResponse

from diffox.service.console_files import PREFIX
from diffox.service.login import _ACCOUNT_DIGITS, WELCOME_MARK

#: The address the new console was on trial at, beside the old one, until it took the old one's place.
TRIAL = "/console-next"
#: Which screen of the new console each tab of the old account page became. The diary's three pages (its overview, its
#: timeline and its analysis) are one screen now, the repository diary; the opening page is the home.
TABS = {"home": "home", "overview": "log", "timeline": "log", "insights": "log", "findings": "findings",
        "analysis": "findings", "reviews": "reviews", "security": "security", "settings": "settings"}
#: The screen an account opens on, and where a tab nobody knows lands: the old page's own rule for one.
OPENING = "home"
#: Which card of the new settings screen each of the old one's views is (`?tab=settings&view=`), by its anchor. THESE
#: ARE WRITTEN INTO PULL REQUESTS' COMMENTS: a refused own key links its card (`handler.key_url_for`, `view=key`) and a
#: repository in manual mode its repositories (`handler.repositories_url_for`, `view=repos`). The old personal view has
#: no card: a reader's own choices are in the account menu now, so it lands on the screen's top.
SETTINGS_CARDS = {"key": "key", "repos": "repositories", "review": "review"}


def _an_id(raw: str) -> bool:
    """Whether a path segment is an id: ASCII digits, as many as a GitHub id has at most (`login._ACCOUNT_DIGITS`).
    A superscript two is a digit `int` refuses, an Arabic-Indic three one it reads as 3, and four thousand digits one
    it refuses with an error, which on these anonymous routes was a 500."""
    return raw.isascii() and raw.isdecimal() and len(raw) <= _ACCOUNT_DIGITS


def _base(request: Request) -> str:
    """The proxy's prefix, as every page of this server reads it."""
    return request.scope.get("root_path", "").rstrip("/")


def _kept(request: Request) -> str:
    """What of an old address's query the new screen reads too: the period, when it is a number, and the mark of an
    install's landing. Nothing else: the two consoles do not name their filters alike, and a filter read wrongly is
    worse than one not read."""
    kept = []
    days = request.query_params.get("days", "")
    if days.isascii() and days.isdecimal():
        kept.append(("days", days))
    if request.query_params.get(WELCOME_MARK) == "1":
        kept.append((WELCOME_MARK, "1"))
    return f"?{urllib.parse.urlencode(kept)}" if kept else ""


def _to(request: Request, path: str, query: str = "") -> RedirectResponse:
    return RedirectResponse(f"{_base(request)}{PREFIX}{path}{query}", status_code=302)


def _account(request: Request, installation_id: str, screen: str, *, query: bool = True, card: str = "") -> RedirectResponse:
    """`screen` of the account an old address named, at `card` when it names one. `isdecimal` and ASCII, as `/welcome`
    reads the same id: a superscript two is a digit `int` refuses. An id that is no number names no account, and lands
    on the list of them."""
    if not _an_id(installation_id):
        return _to(request, "/")
    return _to(request, f"/a/{int(installation_id)}/{screen}", (_kept(request) if query else "") + (f"#{card}" if card else ""))


def mount_console_moved(app: FastAPI) -> None:
    """Answer the old console's addresses with the new console's. MOUNTED BEFORE THE NEW CONSOLE'S FILES
    (`console_files.mount_console_files`), which answer every other path under `/console` with the page."""

    @app.get("/console/i/{installation_id}", include_in_schema=False)
    def _one(request: Request, installation_id: str):
        tab = request.query_params.get("tab", OPENING)
        screen = TABS[tab] if tab in TABS else OPENING
        view = request.query_params.get("view", "")
        card = SETTINGS_CARDS[view] if screen == "settings" and view in SETTINGS_CARDS else ""
        return _account(request, installation_id, screen, card=card)

    @app.get("/console/i/{installation_id}/r/{review_id}", include_in_schema=False)
    def _review(request: Request, installation_id: str, review_id: str):
        # QUOTED WHOLE: the id is a path segment of the new address, whatever it holds
        return _account(request, installation_id, f"reviews/{urllib.parse.quote(review_id, safe='')}", query=False)

    @app.get("/console/i/{installation_id}/ask", include_in_schema=False)
    def _ask(request: Request, installation_id: str):
        return _account(request, installation_id, "ask", query=False)

    @app.get("/console/i/{installation_id}/ask/{conversation_id}", include_in_schema=False)
    def _conversation(request: Request, installation_id: str, conversation_id: str):
        return _account(request, installation_id, f"ask/{int(conversation_id)}" if _an_id(conversation_id) else "ask",
                        query=False)

    @app.get("/console/i/{installation_id}/scan/{repository_id}", include_in_schema=False)
    def _scan(request: Request, installation_id: str, repository_id: str):
        # ONE REPOSITORY'S SCAN IS A ROW OF THE SECURITY SCREEN NOW
        return _account(request, installation_id, "security", query=False)

    @app.get("/console/i/{installation_id}/c/{sha}", include_in_schema=False)
    def _change(request: Request, installation_id: str, sha: str):
        # A CHANGE'S OWN PAGE IS A ROW OF THE REPOSITORY DIARY NOW
        return _account(request, installation_id, "log", query=False)

    @app.get("/console/i/{installation_id}/reviews.csv", include_in_schema=False)
    def _export(request: Request, installation_id: str):
        # THE FILE IS ASKED FOR FROM THE REVIEWS SCREEN, with the reader's sign-in: an address alone cannot fetch it
        return _account(request, installation_id, "reviews")

    @app.get("/console/i/{installation_id}/{rest:path}", include_in_schema=False)
    def _anything_else(request: Request, installation_id: str, rest: str):
        return _account(request, installation_id, OPENING, query=False)

    @app.get("/console/search", include_in_schema=False)
    @app.get("/console/preferences", include_in_schema=False)
    def _outside_an_account(request: Request):
        # THE SEARCH IS IN EVERY SCREEN'S HEAD NOW, AND A READER'S OWN CHOICES IN THE ACCOUNT MENU. The operator's own
        # preferences are the panel's page (`panel`'s `/admin/preferences`), which its menu links.
        return _to(request, "/")

    def _trial(request: Request, rest: str) -> RedirectResponse:
        # THE TRIAL ADDRESS, PATH AND QUERY AS THEY CAME: every screen is where it was, one name over
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"{_base(request)}{PREFIX}{rest}{query}", status_code=302)

    # TWO ROUTES, AND THE BARE ONE TAKES NO PARAMETER: a default on one handler for both made FastAPI read `rest` from
    # the QUERY of the bare address, so `/console-next?rest=x` led to `/console/x`.
    @app.get(TRIAL, include_in_schema=False)
    def _trial_bare(request: Request):
        return _trial(request, "")

    @app.get(TRIAL + "/{rest:path}", include_in_schema=False)
    def _trial_under(request: Request, rest: str):
        return _trial(request, f"/{rest}")
