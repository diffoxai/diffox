"""The operator panel's two doors, the worlds they are built for, and the screens a person can land on through them.

THE DOORS. The operator panel with Basic auth (`admin`), and the same panel through the operator's GitHub door
(`admin-github`), each built for a `World` (`doors_for`). The example world (`preview_seed`, English, a fixed clock)
is the one `test_every_screen_renders` walks; the prototype's world (`proto_seed`'s cast, Turkish, the run's own clock)
is the one most of this package's page tests open (`shell_rows`). The legal pages are the site's, so their door and
their two screens stay with `test_every_screen_renders`.

THE SITE THE PANELS ARE DRAWN BESIDE IS A STAND-IN (`SITE`). A panel reads four things from the site installed beside
it (`site_plugin`): which site pages its account menu may link, and, for the operator's pages, the blog's posts, its
topic pages and the legal details still missing. Nothing else: a panel door records a site and never mounts one. The
stand-in answers those four with no site package behind it, so these doors build where no site is installed, the
public tree among them. It permits every page the real site serves (`account_menu.SITE_PAGES`;
`test_the_site_is_a_plugin` holds the stand-in to the real site there) and answers as a site whose blog has published
nothing, with no topic pages and no legal detail missing: `()`, `{}` and `[]` — a site that has these things and
none of them yet, never `None`, which means a server with no such thing. A world names the site its doors record
(`World.site`), so the preview's frames can be drawn beside the real one, as the live box draws them.
"""
from __future__ import annotations

import base64
import datetime as dt
import functools
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import account_menu, language, products, records, site_plugin, ui
from diffox.service import login as login_mod
from diffox.service import panel as panel_mod
from diffox.service.app_identity import install_url_for
from diffox.service.settings import Settings
from tests.service import diary_seed, palette, proto_seed
from tests.service.preview_seed import BETA_IID, BETA_LOGIN, IID, LOGIN, PULL_TITLES
from tests.service.preview_seed import seed as _seed_reviews

_NOW = dt.datetime(2026, 9, 13, 12, 0, tzinfo=dt.timezone.utc)
_TOKEN = "op-token"
_WHO = "mina"

#: name -> (door, path, marker). Every served route of the operator panel a person can land on, through both
#: its doors (the legal pages' two are `test_every_screen_renders`' own). `marker` is a string only that
#: screen's page body draws, chosen by reading the page, and it is looked for inside `<main>`
#: — the shell alone cannot satisfy it. `test_every_screen_renders_on_the_example_data`
#: is what keeps each one unique.
#:
#: WHAT IS DELIBERATELY OUT, so "every route" is a claim and not a hope (checked against
#: `@app.get` in both modules, task 16): the two `reviews.csv` downloads, which are files and
#: not screens. Everything else either has a row here or is a POST.
SCREENS = {
    # GENEL BAKIŞ AND ETKİNLİK ARE REBUILT PAGES (premium panels S4, Tasks 8 and 9), each keyed by the element every
    # rebuilt page draws; `?view=accounts` is a 303 to Etkinlik now, so it is no screen of its own. Etkinlik is a design of
    # its own (D22): it stands in the pack's new-design section and in no `PROTOTYPE_ROUTES` row.
    "admin-fleet": ("admin", "/admin", 'data-route="operasyon"'),
    "admin-fleet-activity": ("admin", "/admin?view=activity", 'data-route="operasyon-etkinlik"'),
    "admin-installations": ("admin", "/admin/installations", 'data-route="operasyon-musteriler"'),
    # THE QUEUE IS A REBUILT PAGE (premium panels S4, Task 5): keyed by the element every rebuilt page draws.
    "admin-queue": ("admin", "/admin/queue", 'data-route="operasyon-kuyruk"'),
    # KAYIT ARAMA IS A DESIGN OF ITS OWN TOO (Task 9), out of `PROTOTYPE_ROUTES` for Etkinlik's reason.
    "admin-search": ("admin", "/admin/search?q=acme", 'data-route="operasyon-ara"'),
    # KÂRLILIK (premium panels S5, Task 7) and FIYAT AYRINTISI (Task 8) were screens here until they left with the charge
    # (cleanup 8d of the own-key program): the prototype's `operasyon-karlilik` is a route the product no longer draws since.
    # İŞLEM GEÇMİŞİ (premium panels S5, Task 15): the marker is the page's own route, the one element this page always draws,
    # whatever the window holds (its title and strip changed with the rebuild; the route is what `kit.page` stamps).
    # The cast's approvals and acme's settings rows fill the list, so the page is not drawn over its empty state.
    "admin-actions": ("admin", "/admin/actions", 'data-route="operasyon-gecmis"'),
    # GERI BİLDİRİM (premium panels S5, Task 13): the catalogue's page, its route marker drawn on any seed.
    "admin-back": ("admin", "/admin/back", 'data-route="operasyon-geri-bildirim"'),
    # MODEL MALİYETLERİ (premium panels S5, Task 9): what the models cost, from the call ledger, by model and by stage.
    "admin-models": ("admin", "/admin/models", 'data-route="operasyon-modeller"'),
    # ÇAĞRILAR (Task 10): the call ledger by model, provider, outcome and account, and the reviews' bill by stage beside it; a
    # design of its own (D22), in the pack's new-design section and in no `PROTOTYPE_ROUTES` row; the marker is its route.
    "admin-models-calls": ("admin", "/admin/models?view=calls", 'data-route="operasyon-cagrilar"'),
    # BÜYÜME (premium panels S5, Task 11) is the bare address; its route marker is the page's own, drawn on any seed.
    # The cash and accounts rows are each old view's own heading until Task 12 replaces them.
    "admin-growth": ("admin", "/admin/growth", 'data-route="operasyon-buyume"'),
    "admin-growth-accounts": ("admin", "/admin/growth?view=accounts", 'data-route="operasyon-hesaplar"'),
    # TRAFIK (premium panels S6, Task 2): its own address, `/admin/traffic`; it was the fourth view of Büyüme until then.
    "admin-traffic": ("admin", "/admin/traffic", 'data-route="operasyon-trafik"'),
    # ÖZET'S OWN SECTION, NOT THE HEAD (premium panels S4, Task 13): "Son incelemeler" is drawn by Özet alone — the head,
    # its tabs and Kredi ekle's dialog are every tab's. Until Task 13 it was the old summary's strip, "spent on models".
    "admin-installation": ("admin", f"/admin/i/{IID}", 'id="mst-h-recent"'),
    # THE ACCOUNT'S REVIEWS LIST (Task 13), Özet's "Tümünü gör": a design of its own (D22, the console's list with the
    # operator's row), in the pack's new-design section and in no `PROTOTYPE_ROUTES` row.
    "admin-installation-reviews": ("admin", f"/admin/i/{IID}?tab=reviews", 'data-route="operasyon-incelemeler"'),
    # THE ONE HTML ROUTE OF EITHER PANEL THAT WAS IN NO FRAME (task 16's sweep, found by
    # listing `@app.get` against this table): the operator's own view of a single review. A DESIGN OF ITS OWN since premium
    # panels S4, Task 14 (D22, the console's İnceleme with what only the operator reads), in the pack's new-design section
    # and in no `PROTOTYPE_ROUTES` row; the marker is its route, which no other page draws.
    "admin-review": ("admin", f"/admin/i/{IID}/r/pv-1", 'data-route="operasyon-inceleme"'),
    # DEPOLAR (premium panels S4, Task 16): the table card's own head id, which no other page draws. The old `view=repos` and
    # `view=breakdown` addresses are 303s to it, no screen of their own.
    "admin-installation-repos": ("admin", f"/admin/i/{IID}?tab=repos", 'id="mst-h-repos"'),
    # ÖDEMELER (premium panels S4, Task 15; the payments alone since step 6 of the own-key program): the section's own id,
    # which no other page draws. `?tab=payments` is a 303 to it, no screen of its own.
    "admin-installation-balance": ("admin", f"/admin/i/{IID}?tab=balance", 'id="mst-h-pay"'),
    # TESLİMATLAR (premium panels S4, Task 17): the table card's own head id, which no other page draws — İş kuyruğu draws
    # the same row under no such head.
    "admin-installation-deliveries": ("admin", f"/admin/i/{IID}?tab=deliveries", 'id="mst-h-deliveries"'),
    "admin-installation-settings": ("admin", f"/admin/i/{IID}?tab=settings", 'id="account"'),
}
#: A SCREEN WHOSE PAGE IS A REFUSAL BY DESIGN answers its own status; none does since the console this server drew left.
STATUS: dict[str, int] = {}

#: THE FLEET THROUGH THE OPERATOR'S GITHUB DOOR (premium panels S1): the same page as `admin-fleet`, framed with the
#: account menu a GitHub identity gets — its accounts row, the permission section and the sign-out — where the
#: password door's menu has none of them.
SCREENS["admin-fleet-github"] = ("admin-github", "/admin", SCREENS["admin-fleet"][2])

#: What a door exists to put in the FRAME, outside `<main>` (premium panels S1): the operator's GitHub door draws the
#: account menu with its permission section. The password door's menu carries no group, so it has no entry.
RAIL = {"admin-github": ('id="account-menu"', 'data-menu-group="permission"')}


def _connect(conn):
    """The production opener's semantics on the test's one connection (`db.connect`): what a request wrote stays on a
    clean exit and is ROLLED BACK ON A RAISE — as a savepoint, because the test's own transaction is what isolates it.

    A PLAIN `yield conn` COULD NOT TELL A ROUTE THAT ROLLED BACK FROM ONE THAT DID NOT (premium panels S2, Task 4): a route
    that writes before it asks GitHub must give the row back on a refusal — on the box the raise through `opener()` does
    that, and here only a savepoint can."""
    @contextmanager
    def _open():
        with conn.transaction():
            yield conn
    return _open


def _example_repositories() -> list[tuple[int, str]]:
    """`(id, full_name)` of every repository the example world's reviews are on, sorted by name: what its GitHub lists
    (`_github`) and what its diary is written over (`seed`). ONE LIST, so a diary row's repository is one the viewer reaches."""
    return [(6_000_000 + i, name) for i, name in enumerate(sorted({repo for repo, _pr in PULL_TITLES}))]


def seed(db) -> None:
    """The example world's rows: `preview_seed`'s reviews, and the repo diary of its first two repositories, on the
    world's own clock (`_NOW`), so Genel bakış draws the page an account with a history sees."""
    _seed_reviews(db)
    diary_seed.seed(db, installation_id=IID, repos=_example_repositories()[:2], now=_NOW)


def _github(method, path, *, token, body=None, accept=None, timeout=None):
    """GitHub as this seed's own account: two installations, an admin membership, and the TITLE
    of every pull request the seed reviewed.

    🔴 `timeout=` IS PART OF THE SEAM (task 16, required item 3). `github.pull_title` passes
    `timeout=PULL_TITLE_TIMEOUT_S`, and a stub without the keyword raised `TypeError` inside the
    `except Exception` a heading must never break a page on — so the call was absorbed, every
    review frame showed the `{repo} #{pr}` fallback, and the contact sheet showed a state a
    customer sees only when GitHub is unreachable. The absorbing branch is right; a stub that
    cannot be asked the question is not.
    """
    if (method, path.split("?")[0]) == ("GET", "/user/installations"):
        return 200, {"total_count": 2,
                     "installations": [{"id": IID, "account": {"login": LOGIN, "type": "Organization"}},
                                       {"id": BETA_IID, "account": {"login": BETA_LOGIN, "type": "Organization"}}]}
    if method == "GET" and path.startswith("/user/memberships/orgs/"):
        return 200, {"role": "admin", "state": "active"}
    if method == "GET" and re.fullmatch(r"/user/installations/\d+/repositories", path.split("?")[0]):
        # DEPOLAR'S LIST (premium panels S3, Task 9): every repository this seed reviewed a pull request in, one page of it.
        listed = _example_repositories()
        return 200, {"total_count": len(listed), "repositories": [
            {"id": rid, "full_name": name, "private": False, "default_branch": "main"} for rid, name in listed]}
    if method == "GET" and "/pulls/" in path:
        repo, _, number = path.removeprefix("/repos/").partition("/pulls/")
        # AN UNSEEDED PULL IS A TRIPWIRE, NOT A 404: `pull_title` re-raises `AssertionError`
        # precisely so a test's guard can speak, and a silent fallback here would hide a page
        # asking GitHub about a review this seed never wrote.
        title = PULL_TITLES.get((repo, int(number)))
        assert title, (method, path, "no seeded pull request")
        return 200, {"title": title}
    if (method, path) == ("POST", "/graphql") and proto_seed.is_sentence_query(body):
        # A PAGE'S FINDING SENTENCES IN ONE CALL (`github.finding_sentences`, the design of 2026-11-14): every pull request
        # asked is one this seed reviewed (the same tripwire), and each lists no thread: the one comment this seed names
        # (f-1's) is one GitHub no longer lists, so every finding keeps its file and line, as a deleted comment's does.
        for _r, _p, repo, number in proto_seed.graphql_threads(body):
            assert PULL_TITLES.get((repo, number)), (method, path, repo, number, "no seeded pull request")
        return 200, proto_seed.threads_answer(body, {})
    if (method, path) == ("POST", "/graphql"):
        # A LIST'S TITLES IN ONE CALL (`github.pull_titles`, premium panels S2): read the way the prototype world's
        # GitHub reads them (`proto_seed.graphql_pulls`), answered from this seed's titles, and the same tripwire.
        data: dict = {}
        for r, pull, repo, number in proto_seed.graphql_pulls(body):
            title = PULL_TITLES.get((repo, number))
            assert title, (method, path, repo, number, "no seeded pull request")
            data.setdefault(r, {})[pull] = {"title": title}
        return 200, {"data": data}
    raise AssertionError((method, path))


class StandInSite:
    """The site the panels read, with no site package behind it (see the module docstring)."""

    #: Every site page the account menu can link: the pages the real site serves.
    menu_pages: frozenset[str] = account_menu.SITE_PAGES

    def posts(self, now: dt.datetime) -> tuple:
        return ()

    def topics(self) -> dict[str, str]:
        return {}

    def legal_unfilled(self) -> list[str]:
        return []


#: The one stand-in every panel door records.
SITE = StandInSite()



@dataclass(frozen=True)
class World:
    """What the doors are built for: the GitHub that answers them, the clock every door reads, the language a
    reader has chosen (`None`: no language layer on the panels, the example world's English), the repositories
    mapped to an arm (into `Settings.arm_repos`), the screens whose address this world's ids move, the App's
    install page the account menu's "install on another account" row links to (`None`: no such row), and the box's
    default arm (into `Settings.default_arm`; `None`, a hand-made `Settings`' own default, is the lens product the
    example world's screens were written for)."""
    github: Callable
    now: dt.datetime
    lang: Optional[str] = None
    arm_repos: tuple[tuple[str, str], ...] = ()
    paths: dict[str, str] = field(default_factory=dict)
    install_url: Optional[str] = None
    default_arm: Optional[str] = None
    #: Whether the box serves diffox ultra (into `Settings.ultra_selectable`): the product choice is drawn only where it
    #: does (premium panels S2, spec §0). The example world's screens were written before it; the prototype's world
    #: serves it, as the live box has since 2026-10-22.
    ultra_selectable: bool = False
    #: The deployment's own daily ceiling (into `Settings.daily_review_cap`) when a test moves it off the class default: the
    #: settings page's blank daily box and its help name THIS one (premium panels S3, Task 7). `None` is `Settings`' own.
    daily_review_cap: Optional[int] = None
    #: The App's handle as `create_app` resolves it (into `mount_console`'s `mention`): the settings pages name the comment
    #: that reviews a pull request by it. `None` is a handle not learned yet, and the pages say the act in words.
    mention: Optional[str] = None
    #: Whether GitHub lists the App publicly, as `create_app`'s visibility resolver answers it (into `mount_panel`'s
    #: `app_public`): the overview draws a row only for `False`. `None` is not asked yet — unknown, never private.
    app_public: Optional[bool] = None
    #: The console's `request_backfill` (`diary_jobs.request_backfill` when `None`): a test that watches what a Depo page
    #: asks the diary to read hands in its own.
    request_backfill: Optional[Callable] = None
    #: The repositories the console takes questions about, checks and scans (into `Settings.ask_repos`, `scan_repos` and
    #: `code_scan_repos`): none in either world as the tests read it, where every page was written before those switches
    #: existed; the frames a person looks at are drawn with all three on, as the live box has them (`_as_the_box_runs`).
    ask_repos: tuple[str, ...] = ()
    scan_repos: tuple[str, ...] = ()
    code_scan_repos: tuple[str, ...] = ()
    #: The site the panel doors record beside the panels (`site_plugin.record`): the stand-in (`SITE`) unless a door
    #: must draw what the live box draws, as the preview's frames do, which hand in the real site where it is installed.
    site: Any = SITE


EXAMPLE = World(github=_github, now=_NOW)


def _speak(client: TestClient, world: World) -> None:
    """The reader's language cookie, when the world has chosen one (its door mounts `language.mount_language`)."""
    if world.lang is not None:
        client.cookies.set(language.COOKIE, world.lang)


def _admin(db, world: World = EXAMPLE) -> TestClient:
    app = FastAPI()
    # THE SITE BESIDE THE PANELS (`site_plugin`), as the panels read one: the account menu's Yardım and Yasal, Trafik's posts.
    site_plugin.record(app, world.site)
    if world.lang is not None:
        language.mount_language(app)
    panel_mod.mount_panel(
        app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                     admin_token=_TOKEN, arm_repos=world.arm_repos, default_arm=world.default_arm,
                     ultra_selectable=world.ultra_selectable,
                     **({} if world.daily_review_cap is None else {"daily_review_cap": world.daily_review_cap})),
        connect=_connect(db),
        # THE SAME FIXED INSTANT EVERY OTHER FIGURE ON THIS PAGE IS DATED AGAINST, so nothing on the page drifts with the
        # real clock between one run of this suite and the next (fix round 1, item 1).
        now=lambda: world.now, app_public=lambda: world.app_public)
    client = TestClient(app, raise_server_exceptions=False)
    client.headers["Authorization"] = "Basic " + base64.b64encode(f"op:{_TOKEN}".encode()).decode()
    _speak(client, world)
    return client


#: The operator's GitHub door's own session, whose GitHub id is named an operator on this app alone.
_ADMIN_SESSION = "preview-session-admin"


def _admin_github(db, world: World = EXAMPLE, *, install_url: Optional[str] = None,
                  session: str = _ADMIN_SESSION) -> TestClient:
    """The operator panel through the GitHub door: the panel and the sign-in on one app, as `create_app`
    mounts them, with a session whose GitHub id is named an operator, that session's cookie, the world's GitHub and
    clock, and `install_url` handed to `mount_panel` (`None`: no install row in the menu). `session` names the
    session's cookie, so a test can open a second door beside the world's own (a session's id is its key)."""
    who_id = 7
    # THE DOOR REPLACES ITS OWN SESSION, so one test may open the doors twice: a second insert of one key is a
    # `UniqueViolation`.
    db.execute("DELETE FROM user_sessions WHERE token_id_hash = %s", (login_mod._hash(session),))
    records.open_session(db, token_id_hash=login_mod._hash(session), github_user_id=who_id, login=_WHO,
                         token="ghu_tok", expires_at=world.now + dt.timedelta(hours=8))
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", admin_token=_TOKEN,
                        github_client_id="Iv1.client", github_client_secret="cs", session_secret="s" * 32,
                        operator_ids=(who_id,), arm_repos=world.arm_repos, default_arm=world.default_arm,
                        ultra_selectable=world.ultra_selectable,
                        **({} if world.daily_review_cap is None else {"daily_review_cap": world.daily_review_cap}))
    app = FastAPI()
    # THE SITE BESIDE THE PANELS (`site_plugin`), as the panels read one: the account menu's Yardım and Yasal, Trafik's posts.
    site_plugin.record(app, world.site)
    if world.lang is not None:
        language.mount_language(app)
    panel_mod.mount_panel(app, settings, connect=_connect(db), now=lambda: world.now, app_public=lambda: world.app_public,
                          install_url=install_url)
    login_mod.mount_login(app, settings, connect=_connect(db))
    client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    client.cookies.set(login_mod.SESSION_COOKIE, session)
    _speak(client, world)
    return client


def doors_for(world: World) -> dict[str, Callable[[Any], TestClient]]:
    """Both doors, built for `world`: the operator panel with its password (`admin`) and the same panel through the
    GitHub door (`admin-github`, `_admin_github`)."""
    return {"admin": functools.partial(_admin, world=world),
            "admin-github": functools.partial(_admin_github, world=world, install_url=world.install_url)}


def path_of(world: World, name: str, screens: Mapping[str, tuple]) -> str:
    """The address of screen `name` in `world`: the world's own when its ids move it, else `screens`'. THE TABLE IS
    NAMED BY THE CALLER, the one it walks: a default table let a walk over the legal screens look them up in this
    module's, which has none."""
    if name in world.paths:
        return world.paths[name]
    return screens[name][1]


#: THE PACK'S OTHER LANGUAGES: `DIFFOX_PREVIEW_LANG` names the language the prototype world's reader has chosen when
#: its frames are written — `DIFFOX_PREVIEW_LANG=de` on the preview tool's run — so a German or French string can be
#: drawn beside the Turkish one (the frame pack's `--language`). Unset, the world speaks its own Turkish.
PREVIEW_LANG = "DIFFOX_PREVIEW_LANG"


def preview_lang() -> str:
    """The language the prototype world's frames are written in: `PREVIEW_LANG`'s, else Turkish; one the panels speak."""
    lang = os.environ[PREVIEW_LANG] if PREVIEW_LANG in os.environ else "tr"
    if lang not in language.AVAILABLE:
        raise ValueError(f"{PREVIEW_LANG}={lang!r} is not one of {language.AVAILABLE}")
    return lang


def prototype_world(cast: proto_seed.Cast) -> World:
    """The prototype's cast as a world: its GitHub, the run's own clock, in Turkish, and the App's install page as
    `create_app` derives it from the App's handle (`proto/index.html`'s `INSTALL_URL`), so the account menu carries
    the prototype's "Başka hesaba kur" row.

    ON THE LIVE BOX'S DEFAULT ARM (`products.DIFFOX_ARM`, lite): `Settings.load` never yields `None` since 2026-10-23,
    so an account that chose no product reviews in units there, and acme is the spec's units-arm account (§4.6). A
    hand-made `Settings` defaults to `None`, the lens product, which put every account of this world on a threshold
    arm and drew acme's console in "Duyarlılık" and Yüksek/Orta/Düşük (S1 Task 20)."""
    return World(github=proto_seed.github, now=cast.now, lang="tr", arm_repos=cast.arm_repos,
                 paths=dict(cast.paths), install_url=install_url_for("@diffox-ai"),
                 default_arm=products.DIFFOX_ARM, ultra_selectable=True, mention=proto_seed.MENTION)


#: The approved prototype's route (`data-route` in `proto/published.html`) -> the screen of ours a pack shows beside
#: it, written into the preview's `manifest.json`.
PROTOTYPE_ROUTES: dict[str, str] = {
    "operasyon": "admin-fleet",
    "operasyon-kuyruk": "admin-queue",
    "operasyon-musteriler": "admin-installations",
    "operasyon-musteri": "admin-installation",
    "operasyon-modeller": "admin-models",
    "operasyon-buyume": "admin-growth",
    "operasyon-trafik": "admin-traffic",
    "operasyon-geri-bildirim": "admin-back",
    "operasyon-gecmis": "admin-actions",
}


def page_background(*, dark: bool) -> tuple[int, int, int]:
    """What `body`'s background resolves to in the panels' sheet, in one theme — the colour a frame's own page must
    read for the tools to believe the theme it was shot in."""
    css = ui.STYLESHEET
    value = palette.resolve(palette.declared(css, "body", "background"), palette.theme(css, dark=dark))
    r, g, b, _alpha = palette.rgb(value)
    return (round(r), round(g), round(b))
