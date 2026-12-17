"""Test helpers for the premium panels' page tests (S1): open the prototype world once, render a page in a language.

ONE CAST PER MODULE, ONE SET OF DOORS PER TEST. The prototype's cast is written through the product's own writers
(`proto_seed.seed`) once for a module, by the `proto` fixture (`tests/service/conftest.py`), which hands each test the
cast inside a savepoint its end rolls back. `open_pages` turns that cast into the Turkish prototype world
the preview tool draws and builds every door of that world for the test — fresh clients, fresh sessions — so every
screen a test reads is the same world the preview pack shows. A test may hand in its own GitHub stub (a hostile login,
a long account list); everything else about the world stays the prototype's. Called without a cast, `open_pages`
seeds one on `db` first, for a module that opens the world once.
"""
from __future__ import annotations

import dataclasses
import html as _html
import re
from typing import Callable, NamedTuple, Optional

from fastapi.testclient import TestClient
from httpx import Response

from diffox.service import language
from tests.service import proto_seed
from tests.service.screens import SCREENS, World, doors_for, path_of, prototype_world


class Pages(NamedTuple):
    cast: proto_seed.Cast
    world: World
    doors: dict[str, TestClient]


def open_pages(db, *, github: Optional[Callable] = None, cast: Optional[proto_seed.Cast] = None,
               ultra_selectable: Optional[bool] = None, daily_review_cap: Optional[int] = None,
               mention: Optional[str] = None, app_public: Optional[bool] = None,
               request_backfill: Optional[Callable] = None) -> Pages:
    """Build every door of the prototype's world on `db`: on `cast`, the cast already seeded there (the `proto`
    fixture's), or on one this call seeds. `ultra_selectable` replaces the world's when given (a box that serves no
    diffox ultra, premium panels S2); `daily_review_cap` is the deployment's own daily ceiling when a test moves it off the
    default (S3, Task 7); `mention` replaces the App's handle the world knows (a box that has not learned it yet draws
    none: pass `""`); `app_public` is what the App's visibility resolver answers (S4, Task 7), `None` leaving it unknown."""
    cast = proto_seed.seed(db) if cast is None else cast
    world = prototype_world(cast)
    if github is not None:
        world = dataclasses.replace(world, github=github)
    if ultra_selectable is not None:
        world = dataclasses.replace(world, ultra_selectable=ultra_selectable)
    if daily_review_cap is not None:
        world = dataclasses.replace(world, daily_review_cap=daily_review_cap)
    if mention is not None:
        world = dataclasses.replace(world, mention=mention or None)
    if app_public is not None:
        world = dataclasses.replace(world, app_public=app_public)
    if request_backfill is not None:
        world = dataclasses.replace(world, request_backfill=request_backfill)
    return Pages(cast=cast, world=world, doors={name: make(db) for name, make in doors_for(world).items()})


def get(pages: Pages, door: str, path: str, lang: str = "tr") -> Response:
    """GET `path` through `door` in `lang`, without following a redirect."""
    client = pages.doors[door]
    client.cookies.set(language.COOKIE, lang)
    return client.get(path, follow_redirects=False)


def page(pages: Pages, door: str, path: str, lang: str = "tr") -> str:
    return get(pages, door, path, lang).text


def screen(pages: Pages, name: str, lang: str = "tr") -> str:
    """Screen `name` of `SCREENS`, at its address in this world."""
    return page(pages, SCREENS[name][0], path_of(pages.world, name, SCREENS), lang)


def said(html: str) -> str:
    """A page as a reader reads its words: every entity unescaped (`PR&#x27;a` → `PR'a`). A test looking for a
    sentence or a title reads this; one looking for markup — a class, an address, a tag — reads the raw page."""
    return _html.unescape(html)


def menu_of(html: str) -> str:
    """The account menu of a page, cut out by its fixed id and end marker (`account_menu._panel`)."""
    return html.split('id="account-menu"', 1)[1].split("</div><!--/account-menu-->", 1)[0]


#: A level-1 element of the sidebar: a group heading, or a row (its address, then what it holds).
_NAV_PIECE = re.compile(r'<div class="group">([^<]*)</div>|<a class="row[^"]*"[^>]*? href="([^"]*)"[^>]*>(.*?)</a>', re.S)


#: What the sidebar draws for a count that could not be read (`ui._nav_row`): never a digit, and never nothing.
UNREAD = "—"


def nav_rows(html: str) -> list[tuple[Optional[str], str, str, "Optional[int | str]", str]]:
    """One tuple per level-1 row of the sidebar's `<nav class="nav">`, in order: (the group heading when the row is
    the first of its group, else None; label; icon id; count or None; href). Text and addresses come back unescaped,
    as a reader sees them; a count is read back from the reader's digits (`fmt.number`), whatever separator they use.
    `None` is a row with no badge, `UNREAD` ("—") a row whose count could not be read: the two are not one answer.

    LEVEL 1 ONLY: the settings tab's second level (`<div class="nav-l2">`) is a different list."""
    nav = html.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
    level1 = nav.split('<div class="nav-l1"', 1)[1].split('<div class="nav-l2"', 1)[0]
    rows: list[tuple[Optional[str], str, str, "Optional[int | str]", str]] = []
    heading: Optional[str] = None
    for m in _NAV_PIECE.finditer(level1):
        if m.group(1) is not None:
            heading = _html.unescape(m.group(1))
            continue
        inner = m.group(3)
        label = re.search(r'<span class="lbl">([^<]*)', inner).group(1)
        icon = re.search(r'<use href="#i-([a-z0-9-]+)"', inner)
        count = re.search(r'<span class="count[^"]*"[^>]*>([^<]*)</span>', inner)
        shown = None if count is None else count.group(1)
        rows.append((heading, _html.unescape(label), icon.group(1) if icon else "",
                     UNREAD if shown == UNREAD else None if shown is None else int(re.sub(r"\D", "", shown)),
                     _html.unescape(m.group(2))))
        heading = None
    return rows
