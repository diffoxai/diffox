"""The shell the panels live in, and the components every page is built from.

ONE STYLESHEET, SERVED BY THE SERVICE, FETCHED FROM NOWHERE ELSE. `ui.css` is package
data, and so are the `@font-face` blocks it opens with (`faces.css`): the two faces the design uses
(Geist, Geist Mono) and their metric-matched stand-ins, so the panels never reach a font host — the
front door's own rule, kept. The server owns its copy of the faces and the name of the avatar it
draws, rather than lifting them from the site's template at import, so a server without the site
still has both; while the site's template carries the same faces, `test_the_server_owns_its_faces` holds the
two equal.
`/ui.css` is public, carries no data, and is cached for a day with a hash ETag.

THE PANELS ARE THE LANDING'S FAMILY, ON THEIR OWN GROUND. The faces, the brand, the fox and
the deep-green stage are the front door's; since design E (2026-09-13) the page, the cards
and the hairlines are the panels' own tokens (`ui.css`'s header says why), the frame is a
sidebar and the page, with no bar across the top (`page`), and the stage is kept for the product itself — the review as it stood on GitHub, and
the state card a new account reads. The panels once wore a different costume (a dark
sidebar, white cards, pastel pills) and read as a generic dashboard next to the front door;
`page()` and the helpers below are where the design lives.

THE CHARTS ARE DRAWN HERE, ON THE SERVER, as inline SVG: no library, no script, sized by
viewBox, `role="img"` with the claim in `aria-label`, every label a value the chart
reaches. Colour is left to the stylesheet through classes, so the same chart reads
ink-on-paper in a section and cream-on-green on the stage.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import json
import math
import re
import statistics
from importlib import resources
from urllib.parse import urlencode
from typing import Any, Callable, NamedTuple, Optional, SupportsBytes

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response

from diffox.service import fmt, language, sprite, theme
from diffox.service.language import tx
from diffox.service.metrics import WINDOWS

_SOURCE = resources.files("diffox.service")
_STYLE: str = (_SOURCE / "ui.css").read_text(encoding="utf-8")
#: THE PALETTE, ONCE. `tokens.css` is the only place the shared values are written;
#: the landing inlines the same file through its own `%%TOKENS%%` marker. Concatenated
#: in FRONT of `ui.css`, so the panels' own tokens below it can override — which is
#: how `--fg-2` carries a third ink tier here and two on the front door.
_TOKENS: str = (_SOURCE / "tokens.css").read_text(encoding="utf-8")
#: THE FACES, THE SERVER'S OWN COPY: every `@font-face` rule the panels' sheet opens with, in the order
#: `unicode-range` overlaps are settled in. The file ends with one newline, which the sheet never carried.
_FONTS: str = (_SOURCE / "faces.css").read_text(encoding="utf-8").removesuffix("\n")
_FACE_RULES: list[str] = re.findall(r"@font-face\s*\{[^}]*\}", _FONTS, re.S)

#: THE FRONT DOOR'S PICTURES, ONE FILE EACH — the fox's parts, its eye sprite, the avatar.
#: They rode inside the page as base64 until 2026-09-23, when they were 651 KB of an 886 KB
#: page: measured with Lighthouse on the same build, a phone's first paint went from 3.7 s
#: to 1.2 s once they were served as files (network throttled for real, gzip on both arms).
#: The fox also stood in the sheet three times, as a background and as two masks, and a file
#: is fetched once. READ AT IMPORT, like the icons below, so a wheel without them fails to
#: start rather than serving a page with holes in it.
_IMG_DIR = _SOURCE / "img"
_IMG_KINDS = {".webp": "image/webp", ".svg": "image/svg+xml"}


def _served(body: bytes, kind: str) -> tuple[bytes, str, str]:
    """A file's bytes, type and validator — the ONE derivation of the `ETag` every file this
    module serves answers with, the mark's, the pictures' and the faces'. `_icon_bytes` says
    why it is `sha256` and never `hash`."""
    return body, kind, '"' + hashlib.sha256(body).hexdigest()[:16] + '"'


def _image(name: str) -> tuple[bytes, str, str]:
    """A picture's bytes, type and validator — the same shape `_icon_bytes` gives the mark."""
    return _served((_IMG_DIR / name).read_bytes(), _IMG_KINDS["." + name.rsplit(".", 1)[-1]])


#: THE DIRECTORY IS THE TABLE: a file dropped here is served, and the template names it by `%%IMG:<name>%%`.
IMAGES: dict[str, tuple[bytes, str, str]] = {
    entry.name: _image(entry.name) for entry in sorted(_IMG_DIR.iterdir(), key=lambda e: e.name)
    if "." + entry.name.rsplit(".", 1)[-1] in _IMG_KINDS}


def image_path(name: str) -> str:
    """`img/<name>?v=<version>` — RELATIVE, AND THE CALLER DECIDES ITS ROOT.

    A stylesheet resolves a relative address against its OWN address, so `ui.css` served at
    `<prefix>/ui.css` behind the proxy finds `<prefix>/img/…` — the reason `head_icons`
    takes `base`. An inline `<style>` resolves against the PAGE, and a page at `/tr/pricing`
    would find `/tr/img/…`; so the front door puts a `/` in front. The version is the
    validator the route answers with, as `_version` is for the mark.
    """
    return f"img/{name}?v={IMAGES[name][2].strip(chr(34))}"


#: THE FACES, ONE FILE EACH, FOR THE ONE PAGE THAT FETCHES THEM (the SEO plan's
#: "fonts in files of their own", the front door first). LIFTED FROM THE BLOCKS `_FONTS`
#: carries — each file is its face's data URI decoded — so the font a browser fetches and the font
#: every other sheet inlines are the same bytes, from the one file. A stand-in (`local()`, no
#: data) has no file. Named by family and by the subset its `unicode-range` opens on; a range this
#: table cannot name refuses at import rather than serving two faces under one name.
_FACE_DATA = re.compile(r"url\(data:font/woff2;base64,([A-Za-z0-9+/=]+)\)")
_SUBSETS = {"U+0000-00FF": "latin", "U+0100-02BA": "latin-ext"}


class Face(NamedTuple):
    """One served face as the template writes it: its family, its whole `@font-face` rule, and the
    base64 inside that rule's data URI."""
    family: str
    rule: str
    data: str


def _faces() -> dict[str, Face]:
    """`name -> Face`, in the template's order — the order `unicode-range` overlaps are settled in."""
    faces: dict[str, Face] = {}
    for rule in _FACE_RULES:
        data = _FACE_DATA.search(rule)
        if data is None:
            continue
        family = re.search(r"font-family:\s*'([^']+)'", rule)[1]
        opens = re.search(r"unicode-range:\s*([^,;]+)", rule)[1].strip()
        name = f"{family.lower().replace(' ', '-')}-{_SUBSETS[opens]}.woff2"
        if name in faces:
            raise RuntimeError(f"two faces in faces.css would be served as {name}")
        faces[name] = Face(family, rule, data[1])
    return faces


FACES: dict[str, Face] = _faces()
#: The same shape as `IMAGES`, so the same handler serves them: a year at the versioned address.
FONTS: dict[str, tuple[bytes, str, str]] = {
    name: _served(base64.b64decode(face.data, validate=True), "font/woff2") for name, face in FACES.items()}


def font_path(name: str) -> str:
    """`fonts/<name>?v=<version>` — relative, the caller roots it, for `image_path`'s reason."""
    return f"fonts/{name}?v={FONTS[name][2].strip(chr(34))}"


#: The fox, as the front door draws it: the one image the design has, a file of `IMAGES` both sheets
#: name, so the mark on the panels is the mark on the front door, byte for byte. The sheet links it
#: relative to itself, so the panels under a proxy prefix keep it.
AVATAR = "avatar.webp"
_AVATAR: str = ':root { --avatar: url("' + image_path(AVATAR) + '"); }'
_LAYOUTS = "\n".join((_SOURCE / name).read_text(encoding="utf-8")
                     for name in ("console-layout.css", "admin-layout.css"))
STYLESHEET: str = _FONTS + "\n" + _AVATAR + "\n" + _TOKENS + "\n" + _STYLE + "\n" + _LAYOUTS
_ETAG = '"' + hashlib.sha256(STYLESHEET.encode("utf-8")).hexdigest()[:16] + '"'
#: A day: the sheet's ETag changes with its bytes, so a release that restyles the
#: panels is picked up on the first revalidation and the day is only how long a
#: browser may skip asking.
_CACHE = "public, max-age=86400"
#: EVERY PANEL PAGE, AND NONE OF IT KEPT (premium panels S1, spec §4.3): a panel page names the reader, their
#: accounts and balance, and for an operator every customer. `private` keeps a shared proxy from holding a copy
#: for the next person behind it; `no-store` keeps the browser from writing one to disk that the back button shows
#: after a sign-out. Set by `page` on every status, so an error page is held to it as well.
PRIVATE = "private, no-store"
#: 🔴 THE URL CARRIES THE HASH, BECAUSE A DAY'S CACHE OUTLIVED A RELEASE. The sidebar shell
#: shipped on 2026-09-05 and a browser drew the new markup with the OLD
#: stylesheet — `max-age=86400` means a browser does not even ask for a day, and the
#: ETag only helps a browser that asks. So every page links `/ui.css?v=<hash>`: a new
#: stylesheet is a new URL, fetched at once; an unchanged one stays cached for its day.
STYLE_VERSION = _ETAG.strip('"')
#: 🔴 WHAT THIS USED TO BE, AND WHY IT WENT. `_FAVICON` was an orange gradient rounded
#: rectangle inline as a data URI, and its own comment said what it was: "the fox's
#: colours in the tab" — the COLOURS, not the mark. So the one surface whose reader is
#: already signed in showed a brand colour where the logo belongs, while the landing and
#: the legal pages showed nothing at all: the logo did not show in a browser's tabs.
#: `ICONS` above is the mark itself now.
# (The square itself is gone; a dead constant is worse than the note above.)

def e(value: Any) -> str:
    """Anything, as text that is text and not markup (attribute-safe)."""
    return html.escape("" if value is None else str(value), quote=True)


#: The mark, at the paths a browser asks for WITHOUT BEING TOLD TO. Every browser
#: requests `/favicon.ico` on its own and iOS requests `/apple-touch-icon.png`; a service
#: with nothing there answers its own JSON 404, which is what a reader sees as a blank
#: tab. `icon-32.png` is the one a modern browser prefers when the head names it.
#:
#: 🔴 32 IS THE SIZE THAT READS, AND THAT IS MEASURED. A note recorded "the favicon does
#: not carry the logo"; enlarged, 16 px really is a
#: blob — the ears survive and the face does not — while at 32 the ears, the eyes and the
#: muzzle all read, and a HiDPI tab fetches 32. `favicon.ico` carries 16/32/48 together so
#: the browser picks; the head names 32 explicitly so it is not left to that pick.
#:
#: READ AT IMPORT, like `tokens.css` one file up, so a wheel that shipped without them
#: fails to START rather than serving a blank tab nobody notices. A CI test of the wheel's
#: files is what keeps them in the wheel.
#:
#: 🔴 THE THREE FILES DO NOT CARRY THE SAME GROUND, AND THAT IS THE POINT. The tab files
#: stand on whatever colour the tab is; `apple-touch-icon.png` brings its own, because iOS
#: paints transparency black and applies its own mask. Produced by
#: the brand's icon build script, which carries the decision.
_ICON_DIR = _SOURCE / "icons"
#: A YEAR, AND ONLY WHEN THE REQUEST'S ADDRESS CARRIES THE CURRENT VERSION. `ui.css`
#: carries a query hash for this reason and so does every `<head>` declaration below,
#: because we write those addresses — and a `<head>` only ever declares today's version,
#: so an address holding it cannot go stale while it is still being declared.
_ICON_CACHE = "public, max-age=31536000"
#: 🔴 AND A DAY WHEN IT DOES NOT, BECAUSE `/favicon.ico` IS ASKED FOR BY NAME. A browser
#: requests that path with no link telling it to, so its address cannot carry a version —
#: and a fresh entry inside `max-age` is NOT revalidated, so the `ETag` beside it never
#: gets the chance to answer. The comment here used to claim the opposite ("the release
#: changes the ETag"), which described the case the mechanism does not cover.
#:
#: MEASURED 2026-09-12: a tab still drew the old hard square two days after a release
#: shipped the rounded one. The served bytes were correct — `diffox.ai/favicon.ico` hashed
#: to the file on disk — and the same address with a query string returned the new mark at
#: once, which is the whole defect in one comparison.
_ICON_CACHE_UNVERSIONED = "public, max-age=86400"


def _icon_bytes(name: str) -> tuple[bytes, str, str]:
    """The file, its type, and a validator that is the same on every process.

    🔴 `hash(body)` WAS THE FIRST DRAFT AND IT IS RANDOMISED PER PROCESS. Python seeds
    `hash` per interpreter, so the same bytes got a different `ETag` on every restart and
    a DIFFERENT one on each worker in the fleet — a validator that can never match is a
    cache that can never be revalidated, and two workers disagreeing about one file is
    worse than no `ETag` at all. `_ETAG` above has always used `sha256`; this is the same
    derivation rather than a second one.
    """
    return _served((_ICON_DIR / name).read_bytes(),
                   "image/x-icon" if name.endswith(".ico") else "image/png")


#: THE MARK'S FILES AND HOW EACH IS DECLARED, IN ONE PLACE. `ICONS` and `head_icons`
#: used to be two hand-written lists of the same set: a fourth file added to the table
#: would have been SERVED and never DECLARED, and the test could not see it because it
#: compared the helper against itself. `CLAUDE.md`: where the same derivation is written
#: by hand in several places, the duplication IS the defect.
_ICON_LINKS: dict[str, str] = {
    # `sizes="any"` marks the `.ico` as the scalable fallback: it carries 16/32/48 and the
    # browser picks. It is also the path every browser asks for unprompted.
    "favicon.ico": 'rel="icon" sizes="any"',
    # 32 IS THE SIZE THAT READS — declared by name so the pick is not left to the `.ico`.
    "icon-32.png": 'rel="icon" type="image/png" sizes="32x32"',
    # iOS asks for this path unprompted too, which is why it keeps that exact name.
    "apple-touch-icon.png": 'rel="apple-touch-icon"',
}
ICONS: dict[str, tuple[bytes, str, str]] = {name: _icon_bytes(name) for name in _ICON_LINKS}


def _version(name: str) -> str:
    """The version a declared address carries — THE VALIDATOR, without its quotes.

    ONE DERIVATION AND NOT TWO. A second hash computed here would be a value that can
    drift from the `ETag` the route answers with, and a declaration pointing at a version
    the route does not recognise is a cache that is never long-lived and never busted.
    """
    return ICONS[name][2].strip('"')

def head_icons(base: str = "") -> str:
    """What a served `<head>` declares, under whatever prefix the page is served at.

    ONE FUNCTION AND ONE TABLE. Three surfaces used to answer this question three
    different ways — the landing and the legal pages with nothing at all, the panel with a
    coloured square that was not the mark — and then the fragment itself was written out
    twice more, once here and once in the front door's template. Both copies are gone: the template
    carries `%%FAVICONS%%` and `open_home.draw` fills it from this function, and this
    function is built from `_ICON_LINKS`, which is also what `mount_ui` serves. A file
    added to that table is served AND declared, or neither.

    🔴 IT TAKES `base` FOR THE STYLESHEET'S REASON, WHICH THE FIRST DRAFT MISSED. The
    shell links `{base}/ui.css`, so a deployment behind a prefix has the browser asking
    under that prefix — absolute `/favicon.ico` would have 404'd there while passing every
    test that renders at the root.

    🔴 AND IT ESCAPES ITS OWN INPUT. `page()` passed `e(base)` and that made the shipped
    path safe by coincidence of one call site; a helper whose safety lives in every caller
    is one caller away from not being safe.
    """
    prefix = e(base)
    return "".join(f'<link {attrs} href="{prefix}/{name}?v={_version(name)}">'
                   for name, attrs in _ICON_LINKS.items())


def mount_ui(app: FastAPI) -> None:
    """Serve `/ui.css` and the mark. Public: a stylesheet and an icon, about nobody."""

    @app.get("/ui.css", include_in_schema=False)
    def _stylesheet(request: Request) -> Response:
        if request.headers.get("if-none-match") == _ETAG:
            return Response(status_code=304, headers={"ETag": _ETAG, "Cache-Control": _CACHE})
        return Response(STYLESHEET, media_type="text/css; charset=utf-8",
                        headers={"ETag": _ETAG, "Cache-Control": _CACHE})

    for _name, (_body, _type, _tag) in ICONS.items():
        app.add_api_route(f"/{_name}", _icon_route(_body, _type, _tag), methods=["GET", "HEAD"],
                          include_in_schema=False)
    # THE PICTURES THROUGH THE SAME HANDLER AS THE MARK: a year when the address carries the
    # current version, a day when it does not, and the validator answered with a 304.
    for _name, (_body, _type, _tag) in IMAGES.items():
        app.add_api_route(f"/img/{_name}", _icon_route(_body, _type, _tag), methods=["GET", "HEAD"],
                          include_in_schema=False)
    # AND THE PULL-REQUEST COMMENT'S PICTURES (spec 2026-11-02, R5): the fox and the pills a comment on github.com
    # names by absolute address, through the same handler, so camo is told a year only for the version a comment
    # names (`diffox.comment.images.url`). Imported here and not at the top: the comment package is a client of
    # nothing in this module, and the table is the only thing the routes need from it.
    from diffox.comment import images as _comment_images
    for _name, (_raw, _type) in _comment_images.IMAGES.items():
        _body, _kind, _tag = _served(_raw, _type)
        app.add_api_route(f"/img/{_name}", _icon_route(_body, _kind, _tag), methods=["GET", "HEAD"],
                          include_in_schema=False)
    # AND THE FACES, the same way: only the front door links them (`landing._faces_as_files`).
    for _name, (_body, _type, _tag) in FONTS.items():
        app.add_api_route(f"/fonts/{_name}", _icon_route(_body, _type, _tag), methods=["GET", "HEAD"],
                          include_in_schema=False)


def _icon_route(body: "bytes | SupportsBytes", kind: str, tag: str) -> "Callable[[Request], Response]":
    """One icon's handler, its bytes, type and tag CLOSED OVER. The bytes are read per request through
    `bytes(...)`: an icon's are already in memory, and a blog picture's are still in its file (`blog._OnDisk`).

    🔴 THEY WERE KEYWORD DEFAULTS, AND FASTAPI READS A DEFAULT AS A QUERY PARAMETER. The
    loop bound each icon with `def _icon(request, body=_body, kind=_type, tag=_tag)`, the
    usual late-binding idiom — and FastAPI turned all three into optional query parameters,
    so `/favicon.ico?kind=text/html&body=<script>…` answered the caller's own HTML from this
    origin: a reflected XSS on the live site, found 2026-09-14 by this repository's own
    reviewer on the legal pages' identical `name=name`. The handler's signature is now the
    request and nothing else; `test_no_route_takes_a_parameter_it_did_not_ask_for.py`
    walks every route of the app for the same shape.
    """
    def _icon(request: Request) -> Response:
        # 🔴 AND THE VALIDATOR IS ANSWERED, NOT ONLY SENT. This ignored
        # `If-None-Match` and always answered 200, so the `ETag` beside it was a
        # header nothing could ever act on — and the `request` parameter suggested a
        # capability the body did not implement. `_stylesheet` above does both; so
        # does this now.
        # THE LIFETIME IS A FUNCTION OF THE ADDRESS ASKED FOR, not of the file.
        #
        # 🔴 AND `v` SELECTS NOTHING BUT THIS HEADER. Every request is answered with
        # today's bytes — a stale `v` included, which gets the current mark under the
        # SHORT lifetime rather than the version it named. The first draft of this
        # comment said a versioned address "names these bytes for ever", which reads
        # as though the handler pinned bytes to a version; it does not.
        #
        # The long lifetime is safe for the other reason: a `<head>` only ever
        # declares the current version, so an address carrying it is current for as
        # long as anything points at it.
        cache = (_ICON_CACHE if request.query_params.get("v") == tag.strip('"')
                 else _ICON_CACHE_UNVERSIONED)
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304,
                            headers={"ETag": tag, "Cache-Control": cache})
        try:
            content = bytes(body)
        except OSError:
            # A BLOG PICTURE IS READ WHEN IT IS ASKED FOR, and a deploy reinstalls the package IN PLACE while this
            # process still serves (`pip install --force-reinstall`, the box's deploy script): until it is
            # replaced, the file can be gone, or be another file than the one `tag` names (`blog._OnDisk`). Either is
            # a wait, not a fault, and nothing may keep the answer.
            return Response(status_code=503, headers={"Retry-After": "5", "Cache-Control": "no-store"})
        return Response(content, media_type=kind,
                        headers={"ETag": tag, "Cache-Control": cache})
    return _icon


def pill(kind: str, text: Any) -> str:
    """A status badge, the landing's: `kind` is one of ok/warn/bad/dim/fox/info."""
    return f'<span class="pill {e(kind)}">{e(text)}</span>'


#: The frame's behaviour. The native element comes first and this only enhances it: WITHOUT A SCRIPT the phone opener
#: is a link to `#side` and the account menu's triggers links to `#account-menu`, each opened by its address
#: (`ui.css`'s `:target` rules), the Search row is a link to the search page, and the rail follows the tablet's
#: default. With it:
#:
#: - THE RAIL. Both toggles say one state — whether the rail is collapsed, by the reader's choice (`data-rail`) or by
#:   the tablet's default — and a click turns it over and remembers it in `diffox-rail` (the head's reader paints it
#:   before the sheet). Storage is inside `try`: a private window or blocked site data throws there. A toggle worked
#:   from the keyboard is taken away by the state it asked for, so focus moves to the one the new state draws — the
#:   foot's when the rail folded, the head's when it opened; left alone it fell to `<body>`.
#: - WHAT IS DRAWN IS ASKED OF THE ELEMENT (`drawn`: a box, and `visibility: visible`), never of `offsetParent`, which
#:   an element hidden by `visibility` keeps: a focus sent to one is lost.
#: - THE KEYCAPS say ⌘ K as the page is drawn, and Ctrl K off a Mac.
#: - THE DRAWER. The sidebar moves into a `<dialog>` shown modally and goes back where it stood when the dialog
#:   closes: by its close link, a click on the backdrop, Escape, or the page growing past a phone's width.
#: - THE RAIL'S HOVER LABELS stand level with their row: on hover, on focus and on every scroll of the sections'
#:   list, the row's box gives its middle, written to the row as `--tip-y` (with `data-tip-placed`, which the
#:   stylesheet's rule waits for). The label is `position: fixed` so the scrolling list cannot clip it, and its
#:   static place alone is computed without the list's scroll offset (`ui.css`, the rail's block).
#: - THE ACCOUNT MENU is opened, and its triggers' `aria-expanded` set, by `account_menu.SCRIPT`, which the frame
#:   places after this one: two click handlers toggling one menu would close it as they opened it.
#: - THE PALETTE (⌘K, Ctrl-K, and the Search row — there is no box in the frame to focus instead, so each of the
#:   three opens it): a modal `<dialog>` whose field is a combobox over a listbox of `#panel-destinations`, filtered
#:   by `fold` (Turkish lower case, then ç→c ğ→g ı→i ö→o ş→s ü→u â→a î→i û→u, so "odeme" finds Ödeme on a keyboard
#:   without Turkish letters), with a last row that searches the records with what was typed, in the Search row's own
#:   scope. ↑/↓ move the active option, Enter follows it, Escape closes; focus stays in the field and a polite line
#:   counts what was found, one hit in its own singular sentence. Its words are the dialog's attributes, so this stays
#:   one constant. Where a browser has no modal dialog there is no palette, and the row stays the link it is.
#:
#: A module constant, so a later CSP can hash it.
_SHELL_SCRIPT = (
    "<script>(function(){var root=document.documentElement,"
    "tablet=window.matchMedia('(min-width: 760px) and (max-width: 1023.98px)'),"
    "phone=window.matchMedia('(max-width: 759.98px)');"
    "function on(mq,f){if(mq.addEventListener)mq.addEventListener('change',f);else if(mq.addListener)mq.addListener(f);}"
    "function folded(){var r=root.getAttribute('data-rail');return r==='collapsed'||(r!=='expanded'&&tablet.matches);}"
    "function drawn(x){return !!x&&x.getClientRects().length>0&&getComputedStyle(x).visibility==='visible';}"
    "function say(){var open=String(!folded());document.querySelectorAll('[data-rail-toggle]').forEach(function(b){"
    "b.setAttribute('aria-expanded',open);});}"
    "say();on(tablet,say);"
    "document.querySelectorAll('[data-rail-toggle]').forEach(function(b){b.addEventListener('click',function(e){"
    "var v=folded()?'expanded':'collapsed';root.setAttribute('data-rail',v);"
    "try{localStorage.setItem('diffox-rail',v)}catch(x){}say();"
    "if(e.detail===0){"
    "var t=document.querySelector(folded()?'.side .foot [data-rail-toggle]':'.side-head [data-rail-toggle]');"
    "if(drawn(t))t.focus();}});});"
    "var mac=/Mac|iPhone|iPad/.test(navigator.platform||navigator.userAgent||'');"
    "if(!mac)document.querySelectorAll('.side .keys [data-mod]').forEach(function(k){k.textContent='Ctrl';});"
    "var side=document.getElementById('side');"
    "if(side){var tipAt=function(t){var r=t.getBoundingClientRect();"
    "t.style.setProperty('--tip-y',Math.round(r.top+r.height/2)+'px');t.setAttribute('data-tip-placed','');},"
    "tipFrom=function(e){var t=e.target.closest&&e.target.closest('[data-tip]');if(t)tipAt(t);},"
    "sections=side.querySelector('.nav');"
    "side.addEventListener('pointerover',tipFrom);side.addEventListener('focusin',tipFrom);"
    "if(sections)sections.addEventListener('scroll',function(){side.querySelectorAll('[data-tip-placed]').forEach(tipAt);},"
    "{passive:true});}"
    "if(side){var home=document.createComment('side'),dialog=document.createElement('dialog');"
    "if(dialog.showModal){"
    "dialog.id='panel-drawer';dialog.className='drawer';dialog.setAttribute('aria-label',side.getAttribute('aria-label')||'');"
    "side.parentNode.insertBefore(home,side);document.body.appendChild(dialog);"
    "var shut=function(){if(dialog.open)dialog.close();};"
    "dialog.addEventListener('close',function(){home.parentNode.insertBefore(side,home.nextSibling);});"
    "dialog.addEventListener('click',function(e){if(e.target!==dialog)return;var r=dialog.getBoundingClientRect();"
    "if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)shut();});"
    "document.querySelectorAll('[data-drawer-open]').forEach(function(a){a.addEventListener('click',function(e){"
    "e.preventDefault();dialog.appendChild(side);dialog.showModal();});});"
    "document.querySelectorAll('[data-drawer-close]').forEach(function(a){a.addEventListener('click',function(e){"
    "if(dialog.open){e.preventDefault();shut();}});});"
    "on(phone,function(){if(!phone.matches)shut();});}}"
    "var pal=document.getElementById('palette'),data=document.getElementById('panel-destinations'),openPal=null;"
    "if(pal&&pal.showModal){var dests=[];try{dests=JSON.parse(data?data.textContent:'[]')}catch(x){dests=[]}"
    "var input=pal.querySelector('input'),list=pal.querySelector('[role=listbox]'),live=pal.querySelector('[aria-live]'),"
    "opts=[],active=-1,MAP={'\\u00e7':'c','\\u011f':'g','\\u0131':'i','\\u00f6':'o','\\u015f':'s','\\u00fc':'u',"
    "'\\u00e2':'a','\\u00ee':'i','\\u00fb':'u'};"
    "var fold=function(t){return String(t).toLocaleLowerCase('tr').replace(/[\\u00e7\\u011f\\u0131\\u00f6\\u015f\\u00fc"
    "\\u00e2\\u00ee\\u00fb]/g,function(c){return MAP[c];}).replace(/\\s+/g,' ').trim();};"
    "var mark=function(i){opts.forEach(function(o,k){o.setAttribute('aria-selected',String(k===i));});"
    "active=opts.length?i:-1;if(active>=0){input.setAttribute('aria-activedescendant',opts[i].id);"
    "opts[i].scrollIntoView({block:'nearest'});}else input.removeAttribute('aria-activedescendant');};"
    "var render=function(){var q=input.value.trim(),f=fold(q),w=pal.dataset,"
    "hits=dests.filter(function(d){return !f||fold(d.label).indexOf(f)>=0;}),rows=hits.slice();"
    "if(q&&w.search)rows.push({label:w.records.split('{q}').join(q),href:w.search+encodeURIComponent(q)});"
    "list.textContent='';opts=rows.map(function(r,k){var a=document.createElement('a');a.className='mi';"
    "a.id='palette-o'+k;a.href=r.href;a.tabIndex=-1;a.setAttribute('role','option');a.textContent=r.label;"
    "list.appendChild(a);return a;});"
    "live.textContent=q?(hits.length===1?w.one:hits.length?w.count.split('{n}').join(String(hits.length)):w.none):'';mark(opts.length?0:-1);};"
    "openPal=function(){if(!pal.open){input.value='';render();pal.showModal();}input.focus();};"
    "var shutPal=function(){if(pal.open)pal.close();};"
    "input.addEventListener('input',render);"
    "input.addEventListener('keydown',function(e){"
    "if(e.key==='ArrowDown'||e.key==='ArrowUp'){if(!opts.length)return;e.preventDefault();var d=e.key==='ArrowDown'?1:-1;"
    "mark(active<0?(d>0?0:opts.length-1):(active+d+opts.length)%opts.length);}"
    "else if(e.key==='Enter'){var o=opts[active<0?0:active];if(o){e.preventDefault();window.location.href=o.href;}}"
    "else if(e.key==='Escape'){e.preventDefault();shutPal();}"
    "else if(e.key==='Tab'){e.preventDefault();}});"
    "list.addEventListener('mousedown',function(e){e.preventDefault();});"
    "pal.addEventListener('click',function(e){if(e.target!==pal)return;var r=pal.getBoundingClientRect();"
    "if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)shutPal();});}"
    "document.querySelectorAll('[data-rail-search]').forEach(function(a){a.addEventListener('click',function(e){"
    "if(openPal){e.preventDefault();openPal();}});});"
    "document.addEventListener('keydown',function(e){var k=(e.key||'').toLowerCase();"
    "if(!(e.metaKey||e.ctrlKey)||k!=='k'||e.altKey||e.shiftKey)return;"
    "if(openPal){e.preventDefault();openPal();}});})();</script>")

#: The rail's state, read before the sheet paints so a collapsed rail never flashes open: the theme reader's twin.
_RAIL_READER = ("<script>try{var r=localStorage.getItem('diffox-rail');if(r==='collapsed'||r==='expanded')"
                "document.documentElement.setAttribute('data-rail',r)}catch(e){}</script>")


def _external_mark(*, label: str = "") -> str:
    """The ↗ a link that opens a new tab carries, and the words a screen reader hears instead of it. With `label` (text)
    the arrow is written inside the row's label after it, so it follows the word ("Yardım ↗") rather than standing at
    the far edge of a label that fills its row."""
    arrow = f'<span class="ext" aria-hidden="true">{sprite.use("arrow-up-right", size=14)}</span>'
    words = f'<span class="sr">{e(tx(" (opens in a new tab)"))}</span>'
    return f'<span class="lbl">{e(label)}{arrow}</span>{words}' if label else arrow + words


def _nav_row(item: dict) -> str:
    """One sidebar row: its icon, its label, and a count when it has one — the label again as the collapsed
    rail's tooltip. The current row carries `aria-current="page"`. A row flagged `sub` opens a second level
    (Ayarlar), and says so with the prototype's chevron after its label.

    A COUNT IS SAID IN WORDS (`count_label`, REQUIRED beside a count, built by the caller from the count itself):
    folded to a rail the count is a dot or nothing, so the rail's label says it — "Müşteriler · 4 müşteri onay
    bekliyor" — and a screen reader hears those words in place of the digits, which are hidden from it
    (`proto/index.html`'s `countLabel` and its `.sr`).

    A COUNT NOBODY COULD READ IS NOT AN EMPTY ONE (final review M1): an item whose `unread` is a sentence draws a "—" in the
    attention ink — a dot in the folded rail — and says that sentence where a count's words go, while `count` of `None` or 0
    alone draws no badge. The two were one row, and the overview was the only page that could tell them apart."""
    on = item.get("on")
    count = item.get("count")
    shown = count not in (None, 0)
    unread = "" if shown else item.get("unread") or ""
    words = item["count_label"] if shown else unread
    if shown:
        badge = (f'<span class="count{" attention" if item.get("attention") else ""}" aria-hidden="true">'
                 f'{e(fmt.number(count))}</span><span class="sr">, {e(words)}</span>')
    elif unread:
        badge = f'<span class="count attention" aria-hidden="true">—</span><span class="sr">, {e(unread)}</span>'
    else:
        badge = ""
    tip = f'{item["label"]} · {words}' if words else item["label"]
    icon_html = sprite.use(item["icon"]) if item.get("icon") else ""
    chev = f'<span class="chev" aria-hidden="true">{sprite.use("chevron-right", size=16)}</span>' if item.get("sub") else ""
    return (f'<a class="row{" on" if on else ""}"{" aria-current=\"page\"" if on else ""} href="{e(item["href"])}" '
            f'data-tip="{e(tip)}">{icon_html}<span class="lbl">{e(item["label"])}</span>{badge}{chev}</a>')


def _search_form(search: dict) -> str:
    """The phone drawer's search box, a plain GET form: what it keeps of the page's scope rides as hidden fields."""
    keep = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in (search.get("keep") or {}).items())
    words = e(tx("Search…"))
    return (f'<form class="drawer-search-form" method="get" action="{e(search["action"])}" role="search">'
            f'<label class="search">{sprite.use("search", size=16)}'
            f'<input type="search" name="q" value="{e(search.get("q") or "")}" placeholder="{words}" '
            f'aria-label="{e(language.t("shell.search"))}" autocomplete="off">'
            f'</label>{keep}</form>')


def _recent(recent: dict) -> str:
    """The second list under the sections (`page`'s `recent`): its heading, its links — each one line, the one the page
    stands on current — and its last link to the whole list. "" with no item: a heading over nothing is not drawn.

    ITS LINKS ARE `class="q"`, NEVER `class="row"`: a row is a section, with an icon the rail keeps, and every reader of
    the sections (`shell_rows.nav_rows`, the palette's destinations) counts rows."""
    items = recent.get("items") or []
    if not items:
        return ""

    def link(item: dict, cls: str) -> str:
        return (f'<a class="{cls}"{" aria-current=\"page\"" if item.get("on") else ""} href="{e(item["href"])}">'
                f'<span>{e(item["label"])}</span></a>')

    more = recent.get("more")
    return (f'<div class="nav-recent" role="group" aria-labelledby="nav-recent-h">'
            f'<div class="nav-h" id="nav-recent-h">{e(recent["heading"])}</div>'
            + "".join(link(item, "q") for item in items) + (link(more, "q q-more") if more else "") + "</div>")


def _theme_rows() -> str:
    """The two themes as sidebar rows, for a page that draws no account menu to hold them (one read without a
    session, such as the payment hand-off): one row each, the sun and the moon, and `_THEME_SCRIPT` says which is in
    force (`aria-pressed`). Named as a group, so "Açık" is heard as a theme and not as "open"."""
    rows = "".join(
        f'<button type="button" class="row" {theme.sets(value)} data-tip="{e(language.t(key))}">'
        f'{sprite.use(icon)}<span class="lbl">{e(language.t(key))}</span></button>'
        for value, icon, key in theme.THEMES)
    return f'<div class="theme-rows" role="group" aria-label="{e(language.t("theme.label"))}">{rows}</div>'


def page(title: str, body: str, *, base: str = "", section: str = "", home: str = "/", status_code: int = 200,
         nav: Optional[list[dict]] = None, sub_nav: Optional[dict] = None, menu: Optional[tuple] = None,
         search: Optional[dict] = None, flash: str = "", recent: Optional[dict] = None) -> HTMLResponse:
    """The one frame both panels render through (the design of 2026-11-14): a skip
    link, the sidebar, the account menu as its own layer, and the page.

    NO BAR ACROSS THE TOP, AT A DESK OR A TABLET. `<header class="top">` is the phone's bar and nothing else — the
    drawer's opener, the mark and the account menu's phone trigger — and `ui.css` draws it under 760 px alone. What
    the bar used to carry has one place each: the mark and the collapse toggle head the sidebar, search is a sidebar
    row, and Yardım and the theme are in the account menu. THE BALANCE IS NOT IN THE FRAME: it is a figure of the console's
    opening page and of its own page (the design's decision 3), and what the frame keeps of it is the low-balance dot on the
    account menu's triggers and the menu's own line, both the menu's (`account_menu`).

    THE SIDEBAR CARRIES WHERE THE READER CAN GO, TOP TO FOOT. Its head: the mark as a link home — the surface's word
    beside it on the operator's surface alone, while the link's name says the surface on both — and the collapse
    toggle. The Search row, whenever the page has `search` (`{action, keep, q}`): a link to the search page with
    nothing typed, which a script turns into the palette. The sections: `nav` is a list of `{label, href, icon, on?,
    count?, attention?}` drawn in one run, with no group headings; a `count` is spelled by `fmt.number`, `attention`
    draws it in the attention ink, `unread` (a sentence) draws "—" for a count that could not be read, and an item
    flagged `search` is skipped (the row above the sections is the search). An item flagged `palette_only` is a
    DESTINATION AND NOT A ROW: a page the sidebar no longer names but ⌘K still finds (the diary's two pages behind
    its tabs). `sub_nav` (`{back: {label, href, name},
    items: [{label, href, on}]}`) is a second level that hides the first while it is shown; its back row is named by
    `name`, what it does ("Ayarlar, ana menüye dön"), where its label is the section's. The foot: the rail's expand
    toggle and the account menu's two sidebar triggers — the one a rail draws and the one an open
    sidebar draws, in one place, so the menu opens from the same corner in either state.

    A SECOND LIST UNDER THE SECTIONS (`recent`, `{heading, items: [{label, href, on?}], more: {label, href, on?}}`): the
    console's "Son konuşmalar". It is the sidebar's one heading, so it is a group of its own, NAMED BY THAT HEADING
    (`role="group"`, `aria-labelledby`), inside the sections' scroll — never the group headings the sections gave up,
    and never rows of the sections (`class="row"`), which is what a reader of the sections counts. Each link is one line,
    cut with an ellipsis by the sheet; the one the page stands on carries `aria-current="page"`; `more` is the last link,
    to the whole list. DRAWN WITH THE SIDEBAR OPEN AND IN THE PHONE'S DRAWER, NOT IN THE RAIL (`ui.css` takes it out of
    the rail by `display`): a line of text has no icon to fold to. Not drawn beside a second level, which stands in the
    sections' place, nor with no item to list.

    A PAGE WITH NO MENU KEEPS YARDIM AND THE THEME AS FOOT ROWS (`_theme_rows`): they live in the account menu, and
    a page read without a session (the payment hand-off) draws none, so there they would otherwise be nowhere.

    THE PHONE'S DRAWER IS THIS SIDEBAR, with a head and a search form of its own (`.drawer-head`,
    `.drawer-search`) in place of the desk's head and Search row; `ui.css` says which a width draws.

    THE MENU IS A STRING THE CALLER BUILT (`account_menu.build` or `password_door`, a `NamedTuple`), and this
    module never imports that one: the frame places the menu, it does not decide what is in it. The menu element
    stands after the sidebar and before the page, never inside either, so it opens by address on a phone where
    the sidebar is hidden.

    THE FLASH IS A STRING THE CALLER BUILT TOO (`flash.render`, or `""`), drawn as the page's first child: which key
    may draw what is `flash`'s table, not this frame's.

    NO TRAIL, NO PICTURE FROM GITHUB, NO TAB BAR: the approved design has none of them, and the reader's GitHub
    avatar was the one request a panel page sent to another site (`test_the_shell_on_every_screen.py`).
    """
    code = language.current()
    admin = section == "admin"
    surface = tx("Operations") if admin else tx("Console")
    help_href = f"{base}{language.address('/help', code)}"
    listed = [item for item in nav or [] if not item.get("search")]
    rows = [item for item in listed if not item.get("palette_only")]
    level1 = "".join(_nav_row(item) for item in rows)
    level2 = ""
    if sub_nav:
        back = sub_nav["back"]
        level2 = (f'<div class="nav-l2"><a class="row back" href="{e(back["href"])}" aria-label="{e(back["name"])}" '
                  f'data-tip="{e(back["label"])}">'
                  f'{sprite.use("arrow-left")}<span class="lbl">{e(back["label"])}</span></a>'
                  + "".join(_nav_row(item) for item in sub_nav["items"]) + "</div>")
    nav_html = (f'<nav class="nav" aria-label="{e(tx("Sections"))}">'
                f'<div class="nav-l1"{" hidden" if level2 else ""}>{level1}</div>{level2}'
                f'{_recent(recent) if recent and not level2 else ""}</nav>') if rows or level2 else ""
    # THE PALETTE'S DESTINATIONS ARE THE SIDEBAR'S, and the pages it stopped naming (`palette_only`), in the order given.
    destinations = [{"label": item["label"], "href": item["href"]}
                    for item in listed + (list(sub_nav["items"]) if sub_nav else [])]
    collapse, expand = e(tx("Collapse sidebar")), e(tx("Expand sidebar"))
    # ONE STATE FOR BOTH TOGGLES: they control one sidebar, so they say the same thing about it. The page is drawn
    # expanded; `_SHELL_SCRIPT` re-reads the rail's state and rewrites both.
    expanded = "true"
    phone_open = (f'<a class="ib phone-only" href="#side" data-drawer-open aria-controls="side" '
                  f'aria-label="{e(tx("Open menu"))}">{sprite.use("menu")}</a>') if nav is not None else ""
    # THE MARK IS A LINK HOME, NAMED FOR THE SURFACE IT LEADS TO ("diffox Konsol", "diffox Operasyon"). Only the
    # operator's draws the word: a customer has one surface and needs no label for it, an operator has two.
    brand = (f'<a class="brand" href="{e(base)}{e(home)}" aria-label="diffox {e(surface)}">'
             '<span class="fox" aria-hidden="true"></span><span class="brand-name" aria-hidden="true">diffox</span>'
             + (f'<span class="brand-surface" aria-hidden="true">{e(surface)}</span>' if admin else "") + "</a>")
    top = f'<header class="top">{phone_open}{brand}{menu.phone if menu else ""}</header>'
    # THE SEARCH ROW IS A LINK FIRST: the search page with nothing typed, in the page's own scope, which is where a
    # reader without a script lands. Its two keycaps are what the script answers to (⌘K; `_SHELL_SCRIPT` writes Ctrl
    # off a Mac), hidden from a screen reader, which hears the row's word.
    search_row = ""
    found = f'{search["action"]}?{urlencode({**(search.get("keep") or {}), "q": ""})}' if search else ""
    if search:
        search_row = (f'<div class="side-search"><a class="row" href="{e(found)}" data-rail-search '
                      f'data-tip="{e(tx("Search"))}">{sprite.use("search")}<span class="lbl">{e(tx("Search"))}</span>'
                      '<span class="keys" aria-hidden="true"><kbd data-mod>⌘</kbd><kbd>K</kbd></span></a></div>')
    # THE PALETTE (⌘K): a closed `<dialog>`, so a page without a script never shows it. Its words ride as attributes —
    # `{q}` and `{n}` are filled by `_SHELL_SCRIPT` — and `data-search` is the Search row's own address with `q` last, empty.
    palette = ""
    if destinations or search:
        palette = (f'<dialog class="palette" id="palette" aria-label="{e(tx("Search"))}" '
                   f'data-records="{e(tx("Search the records: “{q}”"))}" data-count="{e(tx("{n} results"))}" '
                   f'data-one="{e(tx("1 result"))}" data-none="{e(tx("No results"))}"' + (f' data-search="{e(found)}"' if search else "") + ">"
                   f'<label class="search">{sprite.use("search", size=16)}'
                   f'<input type="search" role="combobox" aria-expanded="true" aria-controls="palette-list" '
                   f'aria-autocomplete="list" autocomplete="off" placeholder="{e(tx("Search…"))}" '
                   f'aria-label="{e(tx("Search"))}"></label>'
                   '<span class="sr" aria-live="polite"></span>'
                   f'<div class="pal-list" id="palette-list" role="listbox" aria-label="{e(tx("Search"))}"></div></dialog>')
    if menu:
        account = menu.rail + menu.foot
    else:
        account = (f'<a class="row" href="{e(help_href)}" target="_blank" rel="noopener" '
                   f'data-tip="{e(language.t("foot.help"))}">{sprite.use("circle-help")}'
                   f'{_external_mark(label=language.t("foot.help"))}</a>{_theme_rows()}')
    side = (f'<aside class="side" id="side" aria-label="{e(tx("Sidebar"))}">'
            f'<div class="side-head">{brand}<button type="button" class="ib" data-rail-toggle aria-controls="side" '
            f'aria-expanded="{expanded}" aria-label="{collapse}" title="{collapse}">{sprite.use("panel-left")}</button></div>'
            '<div class="drawer-head"><span class="brand"><span class="fox" aria-hidden="true"></span>'
            '<span class="brand-name">diffox</span></span>'
            f'<a class="ib" href="#" data-drawer-close aria-label="{e(tx("Close menu"))}">{sprite.use("x")}</a></div>'
            + (f'<div class="drawer-search">{_search_form(search)}</div>' if search else "")
            + search_row + nav_html
            # THE RAIL'S EXPAND TOGGLE IS THE FOOT'S FIRST ROW, where the design of 2026-11-14 draws it (`kit.css`'s last
            # block sends it under the sections), and it is written where it is drawn, so Tab reaches it in that order.
            + '<div class="foot"><button type="button" class="row rail-only" data-rail-toggle aria-controls="side" '
            f'aria-expanded="{expanded}" aria-label="{expand}" data-tip="{expand}">{sprite.use("panel-left")}</button>'
            f'{account}</div></aside>')
    words = fmt.day_words()
    # THE DESTINATIONS ARE DATA INSIDE A `<script>` ELEMENT, so no `<` of a label reaches the parser as one: `</script>`
    # would end the element early, and `<!--<script>` would leave the real `</script>` unable to end it.
    # `\u003c` is the same character to `JSON.parse` (Review Focus 3).
    data = json.dumps(destinations, ensure_ascii=False).replace("<", "\\u003c")
    doc = (
        f'<!doctype html><html lang="{code}" data-today="{e(words["today"])}" data-yesterday="{e(words["yesterday"])}">'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex,nofollow">'
        # THE SAME KEY THE FRONT DOOR WRITES (`THEME_KEY`). A visitor who pinned dark on the
        # landing gets dark here; without this the panels followed the OS while the page that
        # sent them over did not, and the two disagreed on the way in.
        f'<script>try{{var t=localStorage.getItem(\'{THEME_KEY}\');if(t===\'light\'||t===\'dark\')'
        'document.documentElement.setAttribute(\'data-theme\',t)}catch(e){}</script>'
        f'{_RAIL_READER}'
        f"<title>{e(title)}</title>"
        f'{head_icons(base)}'
        f'<link rel="stylesheet" href="{e(base)}/ui.css?v={STYLE_VERSION}">'
        f'</head><body><a class="skip" href="#main">{e(tx("Skip to content"))}</a>'
        f'<div class="app" data-section="{e(section)}">{top}{side}'
        + (menu.panel if menu else "")
        + f'<main class="main" id="main" tabindex="-1"><div class="content">{flash}{body}</div></main></div>{palette}'
        # THE DESTINATIONS BEFORE THE SCRIPTS, which read them as they run.
        f'<script type="application/json" id="panel-destinations">{data}</script>'
        f'{sprite.SPRITE}{_SHELL_SCRIPT}{_THEME_SCRIPT}<script>{fmt.MOMENT_SCRIPT}</script>'
        + (f"<script>{menu.script}</script>" if menu else "")
        + "</body></html>"
    )
    return HTMLResponse(doc, status_code=status_code, headers={"Cache-Control": PRIVATE})


# --- the page's pieces -------------------------------------------------------------

def title(heading: str, *, eyebrow: str = "", dim: str = "", sub: str = "",
          aside: str = "", fox: bool = False) -> str:
    """The title block: an eyebrow, the heading set large with an optional dimmed
    clause and a sub line. `heading`, `dim`, `sub` and `eyebrow` are text; `aside` is HTML
    the caller built. (The meta row left with its last caller, premium panels S4, Task 19b:
    `kit.title_row(meta=)` is the rebuilt pages' facts.)

    THE EYEBROW IS NOT MONO (Derli Toplu, task 3, 2026-09-24): it used to carry `var(--mono)`,
    and rule 6 reserves that face for code — an id, a path, a hash, a stored value — never a
    label or a fact about the page. `ui.css` sets it in `var(--sans)` now.
    """
    out = ['<div class="title"><div>']
    if eyebrow:
        out.append(f'<p class="eyebrow{" fox" if fox else ""}">{e(eyebrow)}</p>')
    out.append(f"<h1>{e(heading)}" + (f' <span class="dim">{e(dim)}</span>' if dim else "") + "</h1>")
    if sub:
        out.append(f'<p class="sub">{e(sub)}</p>')
    out.append("</div>")
    if aside:
        out.append(f'<div class="aside">{aside}</div>')
    return "".join(out) + "</div>"


def info_mark(info: str) -> str:
    """THE DEFINITION MARK, ONE MARKUP (final review, M10): the ⓘ `kpi(info=)` and `box(info=)` draw beside
    a figure's label or a card's heading — the sentence of reasons behind it (spec rule 5), read on hover
    or focus. It was written out by hand in both builders; a third copy is how the two come to differ.
    `role="note"` is what its rule in `ui.css` is qualified by (R6). No sentence, no mark: an empty string,
    so a builder left without `info` draws what it drew before the keyword existed."""
    return (f'<span class="info" tabindex="0" role="note" aria-label="{e(info)}" '
            f'title="{e(info)}">i</span>') if info else ""


def figures(items: list, *, small: bool = False) -> str:
    """The ruled strip of figures a page opens with; `items` come from `kpi()`.

    `small` is the second tier: the figures a reader wants on the page and not in the
    first glance, set at two-thirds the size under the four that open it. Eight equal
    tiles in one row was the operator's "çok karışık"; the numbers are the same, the
    hierarchy is what changed.
    """
    return f'<div class="figures{" small" if small else ""}">' + "".join(items) + "</div>"


def kpi(label: str, value: str, note: str = "", *, tone: str = "", delta_html: str = "",
        spark: str = "", info: str = "", aside: str = "", foot: str = "", change: str = "") -> str:
    """One figure: the number, its label above, the denominator or window under it, an
    optional change against the previous window and a sparkline of the series.

    `info` IS THE DEFINITION, NOT A REPEAT OF THE NOTE. `margin`, `addressed` and `time to
    merge` are derived numbers whose meaning lived only in the note beneath them — which
    the `small` tier shrinks and a narrow column truncates. It draws a marker the reader
    can hover; without it NO marker is drawn, because an ⓘ on every tile is furniture and
    a marker that explains nothing teaches a reader to stop looking at it.

    DESIGN E'S KPI CARD, in two more keywords, both the caller's HTML: `aside` stands at the
    right of the value's row (the design's sparkline, or the Balance card's Add credit), and
    `foot` is a line under the note whose change clause carries its own colour — which the
    escaped `note` cannot. Left unset, the figure is the one drawn before either existed.

    `change` IS `ui.change`'S LINE (Derli Toplu, 2026-09-24), HTML the caller built, drawn
    under the value row and above the note — the card's own change clause, in one place
    rather than folded into `foot`'s escaped text. Left unset, the figure is the one drawn
    before it existed.
    """
    return (f'<div class="fig"><div class="k">{e(label)}{info_mark(info)}</div>'
            f'<div class="row"><div class="v {e(tone)}">{value}</div>{delta_html}'
            + (f'<div class="aside">{aside}</div>' if aside else "") + "</div>"
            + (f'<div class="d">{change}</div>' if change else "")
            + (f'<div class="n">{e(note)}</div>' if note else "")
            + (f'<div class="n">{foot}</div>' if foot else "")
            + spark + "</div>")


def cols(*cards: str, kind: str = "") -> str:
    """Design E's two-up row ("By calendar month" beside Payments on Billing, the queue beside the
    agents that did not run on the fleet's Activity view, a findings box beside its aside stack, …) —
    ONE DEFINITION,
    where nine call sites used to write `<div class="cols {kind}">{a}{b}</div>` by hand
    (`console.py:1752, 1985, 2200, 2416`; `panel.py:1166, 1656, 2279, 2281, 4283`). CLAUDE.md:
    where the same derivation is written by hand in several places, the duplication is the
    defect.

    A FALSY CARD IS DROPPED BEFORE ANYTHING ELSE — AND FALSY IS `.strip()`, NOT PLAIN
    TRUTHINESS. HISTORICAL EXAMPLE, the defect this guarded against: the Balance box's old
    top-up form (`_top_up_form`, since renamed `_top_up_popover` and moved off the balance's
    own row entirely — task 14, 2026-09-24) answered `""` with no payment provider configured
    or a closed checkout, and the hand-written billing row of that era handed `.cols.even`'s
    two-column grid a single child — 580 × 416px of bare page ground on
    `/console/i/{id}?tab=billing`, design E's own mock drawing Balance full width there
    instead (D1, gap brief 2026-09-14). Plain `if card` would still count a card of `" "` or
    `"\n"` as a survivor and rebuild the exact one-real-card row this helper exists to
    prevent — no site returns whitespace today, but the contract should not depend on that
    staying true. So:
    zero surviving cards is `""`; one surviving card is that card ALONE, UNWRAPPED — a grid
    built for two is never asked to hold one; two or more open `<div class="cols {kind}">`.
    `kind` is `.cols`'s own modifier, unchanged by this helper: `""`, `"even"` or `"wide"`.

    EACH CARD ARRIVES EXACTLY AS ITS SITE WANTS IT ON THE GRID. Some sites wrap a card in
    their own `<div>` because it is more than one element (a box plus an aside list); some
    pass a single `ui.box` straight through. This helper does not add or remove
    that wrapping — only the row around the survivors.
    """
    if kind not in ("", "even", "wide"):
        raise ValueError(f"a cols row's kind is '', 'even' or 'wide', not {kind!r}")
    survivors = [card for card in cards if card.strip()]
    if not survivors:
        return ""
    if len(survivors) == 1:
        return survivors[0]
    cls = "cols" + (f" {kind}" if kind else "")
    return f'<div class="{cls}">' + "".join(survivors) + "</div>"


def section(heading: str, inner: str, *, sub: str = "", tools: str = "", id: str = "",
            eyebrow: str = "") -> str:
    """A ruled section: eyebrow and heading (text) on the left, `tools` (HTML) on the
    right, `sub` (HTML) under the heading, then `inner`."""
    ident = f' id="{e(id)}"' if id else ""
    return (f'<section class="section"{ident}><div class="sh"><div>'
            + (f'<p class="eyebrow">{e(eyebrow)}</p>' if eyebrow else "")
            + f"<h2>{e(heading)}</h2>" + (f'<p class="sub">{sub}</p>' if sub else "") + "</div>"
            + (f'<div class="tools">{tools}</div>' if tools else "")
            + f"</div>{inner}</section>")


def notes(items: list, *, two: bool = False) -> str:
    """The attention list, the landing's notes: `(number, heading, text, tone, action)`
    per item — `number` and `action` are HTML, the rest text; a tone lights the rule."""
    out = [f'<div class="notes{" two" if two else ""}">']
    for number, heading, text, tone, action in items:
        out.append(f'<div class="note{" on" if tone else ""}"><span class="n {e(tone)}">{number}</span>'
                   f'<div class="grow"><b>{e(heading)}</b>' + (f"<p>{e(text)}</p>" if text else "")
                   + "</div>" + action + "</div>")
    return "".join(out) + "</div>"


def tiles(items: list) -> str:
    """Design E's attention strip: N tiles in one ruled grid, each a figure, what it counts and
    a note — `{"label", "value", "note", "tone", "href"}` per tile, `label` and `value` required.

    All text; a `value` of `None` prints `—`. `tone` is `""`, `"hot"` (it wants a hand) or
    `"ok"`, on the tile itself. A tile given an `href` IS the link to where its figure is dealt
    with, the whole tile and not a word inside it.

    N, NOT FOUR: the fleet's strip drew four, the queue's head three, and the fuel gauge
    (fuel-gauge brief) was a fifth tile in the SAME strip rather than a second strip (plan 2,
    R11) until it left with the signup credit's brake. No tiles draw nothing, not an empty frame.
    """
    out = []
    for item in items:
        tone = item.get("tone", "")
        if tone not in ("", "hot", "ok"):
            raise ValueError(f"a tile's tone is '', 'hot' or 'ok', not {tone!r}")
        cls = "tile" + (f" {tone}" if tone else "")
        inner = (f'<div class="v">{"—" if item["value"] is None else e(item["value"])}</div>'
                 f'<div class="k">{e(item["label"])}</div>'
                 + (f'<div class="n">{e(item["note"])}</div>' if item.get("note") else ""))
        href = item.get("href")
        out.append(f'<a class="{cls}" href="{e(href)}">{inner}</a>' if href
                   else f'<div class="{cls}">{inner}</div>')
    return '<div class="att">' + "".join(out) + "</div>" if out else ""


# --- numbers and times -----------------------------------------------------------------

def number(value: float) -> str:
    """A count as a count, a fraction with the precision its size deserves: `12,345`, `123`, `12.5`,
    `1.25`.

    PUBLIC, AND THE ONE SPELLING OF A FIGURE ON A PAGE. The gate drew its counts through this as
    `_fmt` while the Reviews figure beside it printed `str()`, so one page wrote "12,345" and
    "1234" (task 4 review, M7) — and a page had to reach into a private name to agree with it.

    THE READER'S MARKS SINCE PREMIUM PANELS S1: `fmt.number` spells the same figure in the active language
    (`12.345`, `12,5` in Turkish), English unchanged."""
    return fmt.number(value)


def duration(value: Any) -> str:
    """A span as a person says it: `48s`, `6m 32s`, `3h 05m`, `2d 4h`; `—` for nothing.

    THE UNIT IS THE READER'S (`48 sn`, `6 dk 32 sn`): the figures are computed once and only the template
    around them is asked for, so no language can come to disagree with another about the span itself."""
    if value is None:
        return "—"
    s = abs(float(value))
    if s < 60:
        return tx("{s}s", s=f"{s:.0f}")
    if s < 3600:
        return tx("{m}m {s}s", m=int(s // 60), s=f"{int(s % 60):02d}")
    if s < 86400:
        return tx("{h}h {m}m", h=int(s // 3600), m=f"{int((s % 3600) // 60):02d}")
    return tx("{d}d {h}h", d=int(s // 86400), h=int((s % 86400) // 3600))


def usd(value: Any, places: int = 2) -> str:
    """Dollars for a total or a balance: two places, thousands separated; `—` for
    nothing measured. Per-review costs keep four places elsewhere, because a review
    costs cents and the fourth place is where two seats differ. In the reader's language through `fmt.usd`."""
    return fmt.usd(value, places)


def moved(current: Optional[float], previous: Optional[float], *,
          points: bool = False) -> "Optional[tuple[int, str]]":
    """How `current` moved from the previous period's figure: `(direction, percent)` — direction
    -1, 0 or +1, the percent as a page prints one, `"<1%"` for a move that rounds to nothing but
    is still a move.

    `None` WHEN THERE IS NOTHING TO COMPARE: a previous figure of `None` or 0 (a percentage of
    nothing is not a change — not 100%, and not "same"), or a current figure of `None` (nothing
    measured now is not a move either; a window with no completed review has no median, and a
    zero read in its place was a 100% improvement nobody made).

    `points` IS THE SAME RULE FOR A RATIO: `current` and `previous` are fractions and the move is
    their difference in percentage points — `"3.0 pt"`, `"<0.1 pt"` — never a percent of a
    percent. A previous ratio of 0 is a measured ratio there, so only `None` compares nothing.

    ONE COMPUTATION FOR BOTH PANELS (plan 2, task 11). The operator's `delta` and the customer's
    `console._period_clause` each carried a copy, and the copies disagreed: 1001 against 1000 was
    "0%" on one and "<1%" on the other. Its readers keep their own presentation and read this — the
    operator's chip (`delta`), the change line both panels draw (`change`, which retired
    `_period_clause` in Derli Toplu task 15) and the gate card's sub sentence.
    """
    if current is None or previous is None:
        return None
    # ROUNDED ONCE, IN ENGLISH, THEN SPELLED (`fmt`): whether a move rounds to nothing is a question about the
    # figure, and asking it of the reader's spelling would make "%0" a move in Turkish.
    if points:
        if current == previous:
            return 0, fmt.number(0.0, 1) + " pt"
        gap = 100.0 * abs(current - previous)
        return (1 if current > previous else -1), ("<" + fmt.number(0.1, 1) + " pt" if f"{gap:.1f}" == "0.0"
                                                   else fmt.number(gap, 1, grouped=False) + " pt")
    if previous == 0:
        return None
    if current == previous:
        return 0, fmt.percent(0)
    share = 100.0 * abs(current - previous) / previous
    return (1 if current > previous else -1), ("<" + fmt.percent(1) if f"{share:.0f}" == "0" else fmt.percent(share))


def change(current: Optional[float], previous: Optional[float], *, days: int, good: str = "up",
           points: bool = False) -> str:
    """The change line under a figure (Derli Toplu rule 3): the arrow and the amount in the colour
    of the direction that is good, and the window it is against — `↑ 12% vs the previous 30 days`.

    `moved` IS THE ARITHMETIC, as it is for the operator's `delta` chip; this is its third
    presentation and the one both panels' figures read since 2026-09-24. `""` WHEN `moved` FINDS
    NOTHING TO COMPARE — a previous window of `None` or 0 is not a change, and "no previous period"
    printed beside a figure is a claim where there is none. A move that rounds to nothing is still
    `moved`'s "<1%"; only an exact tie says "no change"."""
    move = moved(current, previous, points=points)
    if move is None:
        return ""
    direction, amount = move
    against = f'<span class="vs">{e(tx("vs the previous {d} days", d=days))}</span>'
    if not direction:
        return f'<span class="chg flat">{e(tx("no change"))}</span> {against}'
    tone = "good" if (direction > 0) == (good == "up") else "bad"
    return f'<span class="chg {tone}">{"↑" if direction > 0 else "↓"} {e(amount)}</span> {against}'


def rel_time(value: Any, *, now: Optional[dt.datetime] = None) -> str:
    """`3h ago` with the full timestamp in the title; `never` for nothing."""
    if value is None or not hasattr(value, "strftime"):
        return "" if value is None else e(value)
    moment = now or dt.datetime.now(dt.timezone.utc)
    try:
        stamp = value.astimezone(dt.timezone.utc)
    except (ValueError, TypeError):
        stamp = value.replace(tzinfo=dt.timezone.utc)
    secs = max(0.0, (moment - stamp).total_seconds())
    if secs < 60:
        text = tx("just now")
    elif secs < 3600:
        text = tx("{n}m ago", n=f"{secs / 60:.0f}")
    elif secs < 86400:
        text = tx("{n}h ago", n=f"{secs / 3600:.0f}")
    elif secs < 86400 * 14:
        text = tx("{n}d ago", n=f"{secs / 86400:.0f}")
    else:
        text = stamp.strftime("%Y-%m-%d")
    return f'<time title="{stamp.strftime("%Y-%m-%d %H:%M UTC")}">{text}</time>'


def rel_words(value, *, now=None) -> str:
    """The same words, WITHOUT the `<time>` element.

    🔴 `rel_time` RETURNS HTML AND `notes` ESCAPES ITS TEXT, so a note built with it read
    `the oldest since <time title="2026-09-03 13:03 UTC">1d ago</time>` on the operator's
    own page — the tag printed as prose, in the strip that exists to be glanced at. Seen
    in a screenshot; nothing failed.

    ONE DERIVATION, TWO RENDERINGS. The words are `rel_time`'s and this reads them back
    out of it rather than repeating the thresholds: a second copy of "60 seconds is just
    now" would drift, and drift here is two answers to what time it is.
    """
    marked = rel_time(value, now=now)
    if not marked:
        return ""
    return marked.split(">", 1)[1].rsplit("<", 1)[0] if marked.startswith("<time") else marked


# --- charts, drawn on the server ----------------------------------------------------

def _last_nonzero(points: list) -> Optional[int]:
    last = None
    for i, (_name, value) in enumerate(points):
        if float(value):
            last = i
    return last


def _ticks(peak: float, *, whole: bool) -> list:
    """Where a scale is ruled: 0, then equal steps of 1, 2 or 5 times a power of ten, up to the
    first step at or above `peak` — five steps at most, which gives design E's 0/2/4/6/8 for a
    busiest day of 7.

    `whole` KEEPS A COUNT'S SCALE IN WHOLE STEPS: a window whose busiest day saw one review,
    ruled every 0.2, labels fractions of a review nobody can have. AND NOTHING ABOVE ZERO IS
    RULED AT 0 ALONE — no top invented for bars that reach nothing.
    """
    if peak <= 0:
        return [0.0]
    step = 10.0 ** math.floor(math.log10(peak / 5))
    for mult in (1, 2, 5, 10):
        if peak / (step * mult) <= 5 + 1e-9:
            step *= mult
            break
    if whole:
        step = max(step, 1.0)
    return [round(i * step, 10) for i in range(math.ceil(peak / step - 1e-9) + 1)]


def _n(value: float) -> str:
    """A drawn coordinate: three places, the trailing zeros dropped (`141.173`, `168`)."""
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def area(points: list, *, label: str, prefix: str = "", height: int = 150,
         width: int = 720) -> str:
    """A line with a soft area under it, gridlines at three values, week ticks on the
    axis, a title per point, the last non-zero point in the fox's colour. `points` is
    `(name, value)` in order. Colour comes from the stylesheet's classes. `width` is the
    viewBox: a chart drawn in half a stage is drawn at half the width, so its labels
    render at the size they were set in rather than shrinking with the box."""
    if not points:
        return f'<p class="empty">{tx("{label}: nothing in this window.", label=e(label))}</p>'
    n = len(points)
    top, bottom, left, right = 16, 26, 44, 12
    inner_w, inner_h = width - left - right, height - top - bottom
    peak = max((float(v) for _, v in points), default=0.0)
    scale = peak or 1.0
    step = inner_w / max(1, n - 1)
    xs = [left + i * step for i in range(n)]
    ys = [top + inner_h - inner_h * (float(v) / scale) for _, v in points]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    fill = f"{xs[0]:.1f},{top + inner_h} " + line + f" {xs[-1]:.1f},{top + inner_h}"
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="{tx("{label}: {n} points, peak {peak}", label=e(label), n=n, peak=e(prefix) + number(peak))}">']
    for frac in (1.0, 0.5, 0.0):
        y = top + inner_h - inner_h * frac
        parts.append(f'<line class="gl{" base" if frac == 0 else ""}" x1="{left}" y1="{y:.1f}" '
                     f'x2="{width - right}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">'
                     f'{e(prefix)}{number(peak * frac)}</text>')
    parts.append(f'<polygon class="area" points="{fill}"/>')
    parts.append(f'<polyline class="line" points="{line}"/>')
    last = _last_nonzero(points)
    if last is not None and float(points[last][1]):
        # THE LAST VALUE, WRITTEN: a chart's rightmost point is where the eye lands and
        # the one number a reader carries away; the axis alone made them estimate it.
        lx, ly = xs[last], ys[last]
        anchor = "end" if lx > width - right - 40 else "middle"
        parts.append(f'<text class="tick last" x="{lx:.1f}" y="{max(ly - 8, 10):.1f}" text-anchor="{anchor}">'
                     f'{e(prefix)}{number(float(points[last][1]))}</text>')
    for i, ((name, value), x, y) in enumerate(zip(points, xs, ys)):
        # Every point carries its title, so a reader can hover any day; a zero draws
        # with no radius and stays a title.
        radius = 3.6 if i == last else 2.2 if float(value) else 0
        parts.append(f'<circle class="pt{" last" if i == last else ""}" cx="{x:.1f}" cy="{y:.1f}" '
                     f'r="{radius}"><title>{e(name)}: {e(prefix)}{number(float(value))}</title></circle>')
        # Ticks at the ends and every seventh point — unless a seventh lands within
        # three slots of the last, where two labels would print on top of each other.
        every = 7 if width >= 600 else 14
        tick = n <= 10 or i == 0 or i == n - 1 or (i % every == 0 and i <= n - 4)
        if tick:
            anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
            parts.append(f'<text class="tick" x="{x:.1f}" y="{height - 8}" text-anchor="{anchor}">{e(name)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def median_of(points: list) -> float:
    """The middle value of `(name, value)` points — the one `bars(median=True)` draws its line at,
    and the one a legend prints beside that line, so the two cannot name different medians.

    EVERY DAY OF THE WINDOW, the empty ones included: a median of the days that had reviews is a
    different number, and the chart draws all of them."""
    return statistics.median(float(value) for _, value in points)


def _named_days(n: int, names: int) -> list:
    """Which of `n` points a dated axis names when asked for `names`: the first, then every
    `step`-th, then the last — `step` the smallest that keeps the count at `names` or under.
    A stepped day closer to the last than half a step is dropped, so two names never crowd.

    THE STEP IS OVER THE GAPS, `n - 1` of them between the first day and the last: over the days it
    was one too wide wherever `n - 1` divides evenly, and a week asked for seven names got four."""
    step = max(1, math.ceil((n - 1) / (names - 1)))
    picked = [i for i in range(0, n - 1, step) if (n - 1 - i) * 2 >= step]
    return picked + [n - 1]


def bars(points: list, *, label: str, prefix: str = "", height: int = 120,
         width: Optional[int] = None, grid: bool = False, median: bool = False,
         names: int = 0) -> str:
    """A bar per point `(name, value)`, the maximum labelled, first and last names on
    the axis, the last non-zero bar in the fox's colour. `prefix` goes before the value
    labels (`$`). `width` is the viewBox, for `area`'s reason; unset, it follows the
    number of bars.

    `grid` RULES THE SCALE, as design E's "Reviews a day" draws it: a hairline and a label at
    every step `_ticks` picks, the bars measured against the top step rather than the peak, and
    no "peak" label — a bar is read against the scale now, and its title still carries its own
    value. `median` draws the middle day's value as one dashed line over the bars. Both are off
    by default, and off, the chart is byte for byte the one every caller drew before either
    existed.

    `names` DATES THE AXIS, as the design's full-width chart does: about that many point names
    instead of the first and last alone — the first under its bar's left edge, the last under
    its right edge, the rest centred under their own bars, stepped evenly (`_named_days`). At 0,
    the default, the axis is the one drawn before the keyword existed."""
    if names and names < 2:
        raise ValueError(f"a dated axis names at least the first and last day; names={names}")
    if not points:
        return f'<p class="empty">{tx("{label}: nothing in this window.", label=e(label))}</p>'
    n = len(points)
    width = width or max(320, min(720, n * 22))
    top, bottom, left = 18, 22, 8
    right = left
    if grid:
        left = 44  # the scale's labels stand in the margin; the right edge keeps its 8
    inner_h = height - top - bottom
    peak = max((v for _, v in points), default=0) or 0
    ticks = _ticks(float(peak), whole=all(float(v).is_integer() for _, v in points)) if grid else []
    # THE BARS ARE MEASURED AGAINST WHAT THE CHART SAYS ITS TOP IS: the ruled step when there
    # is a scale, the peak when there is not.
    scale = ticks[-1] if grid else peak
    slot = (width - left - right) / n
    bar_w = max(2, slot * 0.66)
    last = _last_nonzero(points)
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="{tx("{label}: {n} points, peak {peak}", label=e(label), n=n, peak=e(prefix) + number(peak))}">']
    parts.append(f'<line class="gl base" x1="{left}" y1="{top + inner_h}" x2="{width - right}" '
                 f'y2="{top + inner_h}"/>')
    for step in ticks:
        y = top + inner_h - ((inner_h * (step / scale)) if scale else 0)
        if step:
            parts.append(f'<line class="gl" x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">'
                     f'{e(prefix)}{number(step)}</text>')
    for i, (_name, value) in enumerate(points):
        h = (inner_h * (value / scale)) if scale else 0
        x = left + i * slot + (slot - bar_w) / 2
        y = top + inner_h - h
        cls = "bar" + (" zero" if not value else "") + (" last" if i == last else "")
        parts.append(f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" '
                     f'height="{max(h, 1.5):.1f}" rx="2">'
                     f"<title>{e(_name)}: {e(prefix)}{number(value)}</title></rect>")
    if median:
        middle = median_of(points)
        y = top + inner_h - ((inner_h * (middle / scale)) if scale else 0)
        parts.append(f'<line class="med" x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}"/>')
    if not grid:
        parts.append(f'<text class="tick" x="{width - right}" y="{top - 6}" text-anchor="end">'
                     f'{tx("peak {peak}", peak=e(prefix) + number(peak))}</text>')
    if names:
        for i in _named_days(n, names):
            x = left + i * slot + (slot - bar_w) / 2
            anchor, at = (("start", x) if i == 0 else ("end", x + bar_w) if i == n - 1
                          else ("middle", x + bar_w / 2))
            parts.append(f'<text class="tick" x="{at:.1f}" y="{height - 6}" text-anchor="{anchor}">'
                         f'{e(points[i][0])}</text>')
    else:
        parts.append(f'<text class="tick" x="{left}" y="{height - 6}">{e(points[0][0])}</text>')
        parts.append(f'<text class="tick" x="{width - right}" y="{height - 6}" text-anchor="end">'
                     f'{e(points[-1][0])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def rank(rows: list, *, plain: bool = False, compact: bool = False) -> str:
    """A ranked list — Top repositories, Top accounts, Top models (Derli Toplu) — as OpenRouter's
    "Top models" draws one: the place, the series' dot, the name and a line under it, the value at
    the right, and under the row a bar of its share.

    `(name, sub, value, share, cls[, value_sub[, other]])` per row: `name`, `sub` and `value_sub`
    are text; `value` is HTML the caller built (a price, a count); `share` is the row's part of the
    whole in [0, 1], or `None` for a row that draws no bar; `cls` is its series class,
    the same one the chart beside it paints the row in. `other=True` is the
    folded rest — no place number and quieter — and is the caller's last row.

    `plain` draws no dot (a list with no chart beside it); `compact` sets the sub line beside the
    name, one line a row. No rows is the sentence every breakdown here prints."""
    if not rows:
        return f'<p class="empty">{tx("Nothing in this window.")}</p>'
    out = [f'<div class="ranked{" plain" if plain else ""}{" compact" if compact else ""}">']
    place = 0
    for row in rows:
        name, sub, value, share, cls = row[:5]
        value_sub = row[5] if len(row) > 5 else ""
        other = bool(row[6]) if len(row) > 6 else False
        if not other:
            place += 1
        dot = "" if plain else f'<span class="dot {e(cls)}"></span>'
        label = (f'<div class="t">{e(name)}' + (f'<span class="si">{e(sub)}</span>' if sub else "") + "</div>"
                 if compact else f'<div class="t">{e(name)}</div>' + (f'<div class="s">{e(sub)}</div>' if sub else ""))
        bar = ("" if share is None else
               f'<div class="bar"><i class="{e(cls)}" style="width:{100.0 * max(0.0, min(1.0, float(share))):.1f}%"></i></div>')
        out.append(f'<div class="r{" other" if other else ""}"><span class="i">{"" if other else place}</span>{dot}'
                   f'<div class="nm">{label}</div><div class="val">{value}'
                   + (f"<small>{e(value_sub)}</small>" if value_sub else "") + "</div>" + bar + "</div>")
    return "".join(out) + "</div>"


def meter(parts: list, *, label: str) -> str:
    """A thin split bar: this month's spend against the balance on Usage; a window's cost against
    what it kept on the fleet. `(cls, share)` per part, in order, as shares of ONE whole — a sum over
    1 is scaled down to 1 rather than overflowing the bar, and a part of 0 or `None` draws nothing
    (nothing measured is not a sliver). `label` is the claim, for a screen reader."""
    shown = [(cls, float(share)) for cls, share in parts if share is not None and float(share) > 0]
    whole = sum(share for _cls, share in shown)
    if whole > 1:
        shown = [(cls, share / whole) for cls, share in shown]
    return (f'<div class="meter" role="img" aria-label="{e(label)}">'
            + "".join(f'<i class="{e(cls)}" style="width:{100.0 * share:.2f}%"></i>' for cls, share in shown)
            + "</div>")


def legend(items: list) -> str:
    """The key under a meter or a chart: `(cls, label, value)` — the series' dot, the label (text) and
    the value (HTML the caller built, or `""`). The dot is the class the mark it names is painted in,
    so a key cannot come apart from its drawing — and AN ENTRY WITH NO CLASS NAMES NO MARK, SO IT DRAWS
    NO DOT (final review, M8): the fleet's "Lost" wore the kept share's green while a loss draws no kept
    share at all."""
    return '<div class="legend">' + "".join(
        "<span>" + (f'<span class="dot {e(cls)}"></span>' if cls else "") + e(label)
        + (f" <b>{value}</b>" if value else "") + "</span>"
        for cls, label, value in items) + "</div>"


#: THE FUNNEL'S GEOMETRY, read off the panel study's own drawing:
#: a viewBox the card's inner width, and a bed 168 units deep for everything evaluated. What was not shown
#: curves out of the bed from x 90 to `_FLOW_STEP`; what was shown is the block at the rail's right end, from
#: `_FLOW_SHOWN_X`.
_FLOW_W, _FLOW_H = 1068, 184
_FLOW_TOP, _FLOW_BOTTOM, _FLOW_STEP, _FLOW_SHOWN_X = 10, 178, 470, 850


def funnel(stages: list, foot: list, *, label: str, caption: str = "", empty: str = "", note: str = "") -> str:
    """The review funnel as the approved panel study draws it (panels-2026-10-08): what was EVALUATED, what
    was NOT SHOWN and what was SHOWN — three figures over one drawing of the flow, a caption under it, and a
    ruled foot of figures.

    `stages` is exactly three `(label, count, detail)`, in that order: everything proposed, the part held
    back, the part shown. THE BUILDER HAS NO WORDS OF ITS OWN — the three labels, the `detail` line under each
    figure, the drawing's `caption`, the sentence `empty` for a flow that cannot be drawn, and the `label` the
    figure is announced by are all the caller's, in the page's language.

    THE FIGURES ARE TEXT, NOT PART OF THE DRAWING. Design E set them inside the SVG, where a phone scaled
    them down with it until they could not be read; the study's are HTML above a drawing that only stretches,
    so the drawing is `aria-hidden` and everything it shows is said by the figures and the equation.

    THE FLOW IS DRAWN ONLY WHEN IT ADDS UP: all three counts taken, none of them negative, `not shown + shown`
    equal to what was evaluated, and something evaluated. Anything else draws `empty` in the drawing's place
    and no equation — a drawing of parts that do not make their whole would agree with none of the figures
    over it.

    `None` IS A COUNT THAT WAS NEVER TAKEN AND `0` IS ONE THAT WAS (CLAUDE.md). A `None` prints "—"; a zero
    prints `0`. Design E's gate printed four dashes over a window in which nothing was proposed, which read
    exactly like a window nobody had measured.

    EACH PART IS DRAWN AT ITS OWN SHARE OF WHAT WAS EVALUATED: the bed is all of it, what was not shown
    curves out of the bed under a hatch, and the block at the right end of the rail is what was shown, as
    deep as its share. Nothing held back draws no hatch, and nothing shown draws no block and no rail.

    THE EQUATION — `624 = 481 + 143` — is printed beside the caption whenever the flow is drawn: the three
    figures are one sum, and a reader can check it.

    `foot` is `(label, value)` or `(label, value, note)`: the label is text; `value` and `note` are HTML the
    caller built (the study bolds the figure and sets its note under it). An empty foot draws no rule.
    `note` is the caller's HTML between the drawing and its foot — the sensitivity preview's decision bar,
    which belongs to the drawing it previews and above the facts under it."""
    if len(stages) != 3:
        raise ValueError(f"the funnel is three figures (evaluated, not shown, shown), not {len(stages)}")
    total, withheld, shown = (stage[1] for stage in stages)
    counted = all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (total, withheld, shown))
    drawn = counted and withheld + shown == total and total > 0

    def figure(count: Any) -> str:
        return "—" if count is None else number(count)

    figures = "".join(
        f'<div class="review-funnel-stage"><dt>{e(name)}</dt><dd><span class="review-funnel-number">{figure(count)}'
        "</span>" + (f'<span class="review-funnel-detail">{e(detail[0])}</span>' if detail and detail[0] else "")
        + "</dd></div>" for name, count, *detail in stages)
    if drawn:
        full = _FLOW_BOTTOM - _FLOW_TOP
        depth = full * shown / total
        level = _n(_FLOW_TOP + depth)
        curve = f"M90 {_FLOW_BOTTOM} C268 {_FLOW_BOTTOM},292 {level},{_FLOW_STEP} {level}"
        parts = [f'<svg class="review-funnel-drawing" viewBox="0 0 {_FLOW_W} {_FLOW_H}" preserveAspectRatio="none" '
                 'aria-hidden="true" focusable="false"><defs><pattern id="gate-hatch" width="7" height="7" '
                 'patternUnits="userSpaceOnUse" patternTransform="rotate(-45)">'
                 '<rect class="review-funnel-hatch-bg" width="7" height="7"/>'
                 '<line class="review-funnel-hatch-line" x1="0" y1="0" x2="0" y2="7"/></pattern></defs>',
                 f'<path class="review-funnel-base" d="M0 {_FLOW_TOP}H{_FLOW_W}V{level}H{_FLOW_STEP}V{_FLOW_BOTTOM}H0Z"/>']
        if withheld > 0:
            parts.append(f'<path class="review-funnel-hatch" fill="url(#gate-hatch)" d="{curve}L{_FLOW_STEP} {_FLOW_BOTTOM}Z"/>'
                         f'<path class="review-funnel-edge" d="{curve}"/>'
                         f'<rect class="review-funnel-refused" x="{_FLOW_STEP - 6}" y="{level}" width="6" '
                         f'height="{_n(full - depth)}"/>')
        parts.append(f'<rect class="review-funnel-source" x="0" y="{_FLOW_TOP}" width="6" height="{full}"/>')
        if shown > 0:
            parts.append(f'<rect class="review-funnel-shown" x="{_FLOW_SHOWN_X}" y="{_FLOW_TOP}" '
                         f'width="{_FLOW_W - _FLOW_SHOWN_X}" height="{_n(depth)}"/>'
                         f'<path class="review-funnel-rail" d="M0 {_n(_FLOW_TOP + 0.75)}H{_FLOW_W}"/>')
        drawing = "".join(parts) + "</svg>"
        equation = (f'<span class="review-funnel-equation">{number(total)} = {number(withheld)} + {number(shown)}'
                    "</span>")
    else:
        drawing = f'<div class="review-funnel-empty"><p>{e(empty)}</p></div>' if empty else ""
        equation = ""
    said = (f'<figcaption class="review-funnel-caption"><p>{e(caption)}</p>{equation}</figcaption>'
            if caption or equation else "")
    foot_html = ('<div class="f-foot">' + "".join(
        f'<div><div class="f-lab">{e(name)}</div><div class="f-val">{value}</div>'
        + (f'<div class="f-note">{more[0]}</div>' if more and more[0] else "") + "</div>"
        for name, value, *more in foot) + "</div>") if foot else ""
    return (f'<div class="gate"><figure class="review-funnel" aria-label="{e(label)}">'
            f'<dl class="review-funnel-figures">{figures}</dl>{drawing}{said}</figure>{note}{foot_html}</div>')


def short_month(month: int) -> str:
    """A month's short name for the calendar's head — a KEYED label (`language.t`,
    R10, Task 8 fix round 1, 2026-09-25), not a `tx` literal.

    A `tx` LITERAL CANNOT TELL THIS "May" FROM `language.month_name`'s: English's own short
    May and full May are the same three letters, so `tx("May")` and `month_name`'s `tx("May")`
    are one gettext key with one translation — and every non-English language renders its FULL
    month name here (Turkish "Mayıs", Spanish "mayo", …) beside eleven true abbreviations. A
    keyed label has an identity `tx` cannot give it: `month.short.5` and the "May" `month_name`
    reads are two different keys in `language.py`'s six tables, free to hold two different
    words. `month.short.1`..`.12` are added to all six; `SAME_AS_ENGLISH` records the ones
    that are genuinely the same three letters as English (TDK's own "Mar"/"May" in Turkish,
    eight of German's twelve) rather than a missed translation.
    """
    return language.t(f"month.short.{month}")


#: THE ACTIVITY CARD'S GEOMETRY (final review, I4), at the 1440px desk the page budget is set at (spec,
#: "The page budget") and in the numbers `ui.css` gives it. A full-width card's `.pad` is 1440 less the sidebar
#: (`--side-w`, premium panels S1), `.content`'s two side paddings, the card's two borders and its two insets
#: (`--inset`); `.content`'s 1200px cap is wider than what that leaves at 1440. The calendar's grid gives up the weekday names' column and its gap (`.heatwrap`);
#: beside the four figures it also gives up their column and the gap before it (`.act`).
#: The arithmetic and the rules must not part — they did once: `heatmap` sized a year for 1022px while the
#: calendar was given 770, and 53 weeks ran into a sideways scroll that opened on the oldest weeks, today's
#: ring off-screen.
_ACT_CARD = 1440 - 248 - 2 * 32 - 2 * 1 - 2 * 23
_ACT_NAMES = 34 + 8
_ACT_BESIDE = 320 + 28
#: A day's square: no smaller than a pointer can find, no larger than a young account's thirteen weeks
#: need — and the gap between two.
_CELL = (12, 22)
_CELL_GAP = 4


def _weeks(first: dt.date, end: dt.date, weeks: int) -> int:
    """How many columns a calendar from `first` to `end` draws: a week each from the first review's week
    to `end`'s, never under 13 (a young account is not a sliver) and never over `weeks`. ONE COUNT for
    `heatmap`, which draws the columns, and `calendar`, which chooses where the figures go by it."""
    last_sun = end - dt.timedelta(days=(end.weekday() + 1) % 7)
    first_sun = first - dt.timedelta(days=(first.weekday() + 1) % 7)
    return max(13, min(weeks, (last_sun - first_sun).days // 7 + 1))


def heatmap(counts: dict, *, first: "Optional[dt.date]", end: dt.date, label: str,
            weeks: "Optional[int]" = None, width: int = _ACT_CARD - _ACT_NAMES, prefix: str = "",
            note: str = "") -> str:
    """A calendar of activity (v2, Derli Toplu 2026-09-24): a column a week, Sunday first, a cell a day.

    IT STARTS AT THE FIRST REVIEW AND NEVER BEFORE IT, and spans 13 to 53 columns: a young account
    is not drawn as a dead year, and no month is named over nothing. `first` is the first review EVER
    (`metrics.activity_days`): a day before it is an OUTLINE — nothing was there to count — and every
    day after it is measured, a zero included, however long before the span it was. Days after `end`
    in the last week are outlines too.

    `weeks` LEFT AT `None` IS THAT SHRINKING SPAN — `_weeks(first, end, 53)`, capped at a year and
    never under 13. AN EXPLICIT `weeks` IS A FIXED SPAN INSTEAD (the Overview's own request,
    2026-09-28, "yarım olmasın, tam kaplasın o kendi alanını" — GitHub's own graph always fills its
    year): exactly that many columns, whatever `first` says, so a young account outlines the weeks it
    has no history for rather than drawing fewer, larger columns. `calendar`'s default call passes
    `None`, so its own byte-identity pin does not move.

    THE CELLS ARE SIZED TO THE WIDTH THE GRID IS GIVEN (`width`, 12–22px; `calendar` passes the one it
    chose, the card's own by default) OVER HOWEVER MANY COLUMNS ARE DRAWN — a fixed 53-column span
    divides the same width by more columns, so its cells sit smaller within the same legibility
    bounds rather than growing to fill it. Today wears a ring in the fox.

    A MONTH IS NAMED OVER THE COLUMN IT BEGINS IN, AND THE FIRST MEASURED COLUMN OVER ITS FIRST MEASURED
    DAY'S (final review, I3): a month used to be named only where it began, and only if that column
    reached the first review, so a first review in mid-September named no month at all — and a first
    review on a Friday, in a week that began in the month before, would have been named by that month.
    A label under three weeks from the next one gives way to it — the later label names more columns —
    and one in the last two columns is kept, anchored at the grid's right edge (`class="end"`), where it
    used to be dropped for want of room to its right.

    FIVE STEPS, CUT ON THE MAXIMUM AND NOT ON FIXED COUNTS — the rule this function has carried since
    it was written, because a team at three reviews a day and one at three hundred both need their quiet
    and their busy told apart. A COUNT'S MAXIMUM HAS A FLOOR OF FOUR, so a window whose busiest day saw
    one review is not painted darkest everywhere; money (`prefix="$"`) is cut on its own maximum.

    THE SQUARES ARE A TABLE, NOT A PICTURE: each carries its date and value in a title, and the whole
    carries `label`.

    A FIXED SPAN NAMES EVERY MONTH OF ITS YEAR (the panel study, 2026-10-08). "No month is named over
    nothing" is the SHRINKING span's rule, where the weeks before the first review are mostly not drawn at
    all; a fixed span draws them, as outlines, and they are the year's own axis — the Overview's card had
    nine months of squares under no name, and read as a drawing that stopped loading halfway. The first
    measured column still takes the first review's month.

    `note` IS ONE LINE SAID BESIDE THE KEY, AND IT MOVES THE KEY OUT OF THE SCROLLER (the same study): the
    two stand under the grid as one row, the note at the left and the key at the right, so the key neither
    scrolls away with the weeks nor fades at the scroller's edge. Left unset, the key is where it was and
    the markup is byte for byte the one drawn before the keyword."""
    if first is None:
        return f'<p class="empty">{tx("Nothing yet.")}</p>'
    cols = _weeks(first, end, 53) if weeks is None else weeks
    gap = _CELL_GAP
    cell = max(_CELL[0], min(_CELL[1], int(width / cols) - gap))
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=cols - 1)
    money = prefix == "$"
    peak = max([0.0] + [float(v) for v in counts.values()])
    if not money:
        peak = max(peak, 4.0)
    cells, months = [], []
    for w in range(cols):
        col0 = start + dt.timedelta(weeks=w)
        # THE COLUMN'S MONTH IS ITS FIRST MEASURED DAY'S: its Sunday's, or the first review's where that
        # falls inside the week. A column wholly before the first review names nothing in a span that
        # shrinks to the history, and its own Sunday's month in a fixed one (the docstring's last rule but one).
        measured = col0 + dt.timedelta(days=6) >= first
        if measured or weeks is not None:
            month = (max(col0, first) if measured else col0).month
            if not months or months[-1][1] != month:
                months.append((w, month))
        for d in range(7):
            day = col0 + dt.timedelta(days=d)
            if day > end:
                cells.append('<i class="fut"></i>')
            elif day < first:
                # A `pre` CELL CARRIES A TITLE TOO: "each carries its
                # date and value in a title" (this function's own docstring) used to stop at the
                # first measured day, so a reader hovering an outline cell learned nothing — and
                # saying nothing here must never read as a measured zero, which is why the words
                # are "before the first review" and not a count. Through `tx(...)` because this
                # builder draws the CUSTOMER's Usage page too, not only the fleet's.
                cells.append(f'<i class="pre" title="{day.isoformat()}: {e(tx("before the first review"))}"></i>')
            else:
                value = float(counts[day]) if day in counts else 0.0
                step = 0 if not value else 1 + min(3, int(4 * value / peak)) if peak else 0
                shown = usd(value) if money else number(value)
                cells.append(f'<i class="h{step}{" today" if day == end else ""}" title="{day.isoformat()}: {e(shown)}"></i>')
    months = [m for i, m in enumerate(months) if i == len(months) - 1 or months[i + 1][0] - m[0] >= 3]
    pitch = cell + gap
    grid_w = cols * pitch - gap
    head = "".join(f'<span style="left:{w * pitch}px">{e(short_month(m))}</span>' if w < cols - 2 else
                   f'<span class="end" style="left:{grid_w}px">{e(short_month(m))}</span>'
                   for w, m in months)
    names = "".join(f"<span>{e(n)}</span>" for n in ("", tx("Mon"), "", tx("Wed"), "", tx("Fri"), ""))
    # `.heat`'s OWN WIDTH IS EXPLICIT, THROUGH `--grid-w` (D1, frame-fix round 2, 2026-09-28):
    # `width: auto` on a block-level grid resolves to its CONTAINING block's width, never to
    # its tracks' true extent, so `.heat-scroll`'s `scrollWidth` — computed from its children's
    # LAID-OUT boxes, not from ink that merely paints past them — read equal to its
    # `clientWidth` even with a year of history, `.heat`'s cells visibly running past it
    # (measured live, both in Playwright's Chromium and the exact `chrome-headless-shell`
    # the panel preview tool runs: `today` at `x≈1089` while the scroller's own right edge sat
    # at `331`). `ui.css`'s `.heat { min-width: var(--grid-w) }` gives the scroller a genuinely
    # wider child to detect — the same shape `.chart.wide`'s `<svg min-width>` uses. The
    # variable rides on `.heatwrap`'s existing inline style, beside `--cell`/`--gap`, rather
    # than as `.heat`'s own `style=`, so `<div class="heat">` stays the exact tag.
    key = (f'<div class="heatkey"><span>{e(tx("Less"))}</span><i class="h0"></i><i class="h1"></i>'
           f'<i class="h2"></i><i class="h3"></i><i class="h4"></i><span>{e(tx("More"))}</span></div>')
    under = f'<div class="heatfoot"><p class="heatnote">{e(note)}</p>{key}</div>' if note else ""
    return (f'<div class="heatwrap" role="img" aria-label="{e(label)}" '
            f'style="--cell:{cell}px;--gap:{gap}px;--grid-w:{grid_w}px">'
            f'<div class="heat-days">{names}</div><div><div class="heat-scroll">'
            f'<div class="heat-months">{head}</div>'
            f'<div class="heat">{"".join(cells)}</div>'
            f'{"" if note else key}'
            f'</div>{under}</div></div>')


def activity_stats(counts: dict, *, since: "Optional[dt.date]", end: dt.date) -> dict:
    """The calendar's four figures over the days it measured (v2, Derli Toplu 2026-09-24) —
    `since` (the first review, or the span's first day for a longer history) to `end`: the
    longest run of consecutive days with something, the average a day and a week, and the
    total. With no review at all the counts are 0, which they are, and the averages `None`:
    an average over no days is not a figure.

    `since` AFTER `end` IS THE SAME "NOTHING WAS MEASURED" (fix round 1, R10 finding 2,
    2026-09-25): a span of zero or fewer days has no days to divide by, and
    `span = (end - since).days + 1` reached exactly 0 one day past `end` — a
    `ZeroDivisionError` — and a negative span (and a negative-zero average, no error at
    all but no less wrong) any further past it. Nothing was measured in a span that never
    opens, the same as `since is None`.
    """
    if since is None or since > end:
        return {"streak": 0, "per_day": None, "per_week": None, "total": 0}
    days = sorted(d for d, v in counts.items() if v and since <= d <= end)
    total = sum(float(v) for d, v in counts.items() if since <= d <= end)
    best = run = 0
    before = None
    for d in days:
        run = run + 1 if before is not None and (d - before).days == 1 else 1
        best, before = max(best, run), d
    span = (end - since).days + 1
    total = int(total) if float(total).is_integer() else total
    return {"streak": best, "per_day": total / span, "per_week": 7 * total / span, "total": total}


#: `calendar`'S OWN NAME FOR THE BUILDER ABOVE. Its `figures` keyword (the Overview's grid-alone
#: block, Derli Toplu, 2026-09-28) shadows the module-level `figures` function for `calendar`'s
#: whole body — a `bool` parameter and the four-KPI-row builder cannot share one bare name in one
#: scope — so the row is built through this alias instead of falling over `TypeError: 'bool'
#: object is not callable` on every call, including the ones that never touch the new keyword.
_kpi_row = figures


def calendar(activity: dict, *, label: str, prefix: str = "", figures: bool = True,
             weeks: "Optional[int]" = None, note: str = "") -> str:
    """The Activity card's body (v2, Derli Toplu 2026-09-24): the calendar and its four figures — one
    builder for the console's Usage page and the fleet's Activity view, so the two cannot count a
    streak two ways. `activity` is `metrics.activity_days`'s answer; the calendar ends on its `end`, the
    day the query counted up to, so the page and the query cannot name two different todays.

    THE FIGURES GO BESIDE THE CALENDAR WHILE ITS WEEKS FIT THERE, AND UNDER IT WHEN THEY DO NOT (final
    review, I4): the week count decides, at the first one whose columns would not fit beside the figures
    even at the smallest cell (`_CELL`), and the grid is sized to the width that choice leaves it
    (`_ACT_CARD` less `_ACT_NAMES`, and `_ACT_BESIDE` too when the figures stand beside it). Beside it
    they stand two by two, so the card is as tall as the calendar and not as four figures stacked (I6,
    the page budget); under it they are the small tier's own strip (`.act.under`). THIS HALF NEVER
    READS `weeks` (below) — Usage and the fleet keep the shrinking span whatever a caller passes,
    because a history-sized grid is what leaves the figures room to stand beside it at all.

    `figures=False` DRAWS THE GRID ALONE, FOR THE CUSTOMER'S OVERVIEW (2026-09-28): the Overview wants
    "just this part" of Usage's own Activity card, the grid with its month and day labels and the
    Less/More key, and none of the four figures — those, and the Reviews/Spend switch, stay on Usage.
    The grid then gets the WHOLE card width, the same `_ACT_CARD` less `_ACT_NAMES` the long-history
    `under` tier already draws at, `_ACT_BESIDE` never subtracted because there is no figures column
    to leave room for.

    `weeks` IS THE GRID'S OWN SPAN, PASSED STRAIGHT TO `heatmap` (2026-09-28: not half a grid but
    one that fills its whole area, the way GitHub's own graph always fills its
    year): left at `None`, a young account still shrinks the grid to its own history (`heatmap`'s
    own default); the Overview passes `weeks=53` so its block is always a full year, outlined before
    the first review, at whatever cell size 53 columns divide the width into — never scaled up into
    giant squares the way a shrinking span would leave room for. `_CELL` still bounds that cell size.
    THE DEFAULT CALL (`weeks` left out, exactly as `figures` left out) IS BYTE-FOR-BYTE UNCHANGED from
    `262b44bf`, `dev`'s tip before this task.

    `note` IS `heatmap`'S, AND THE GRID-ALONE HALF'S ONLY (the panel study, 2026-10-08): the customer's
    two cards say what an outlined day is beside the key. The half with the four figures never reads
    it, so the fleet's card is the one it was."""
    end = activity["end"]
    first = activity["first"]
    if not figures:
        return heatmap(activity["counts"], first=first, end=end, label=label, prefix=prefix, weeks=weeks,
                       width=_ACT_CARD - _ACT_NAMES, note=note)
    cap = 53  # a year, as `metrics.activity_days` fetches one; the grid below is drawn over the same
    beside = _ACT_CARD - _ACT_NAMES - _ACT_BESIDE
    under = first is not None and _weeks(first, end, cap) * (_CELL[0] + _CELL_GAP) - _CELL_GAP > beside
    stats = activity_stats(activity["counts"], since=activity["since"], end=end)

    def amount(value) -> str:
        if value is None:
            return "—"
        return usd(value) if prefix == "$" else number(round(value, 1) if not float(value).is_integer() else value)

    since = activity["since"]
    figures_ = _kpi_row([
        kpi(tx("Longest streak"), tx("1 day") if stats["streak"] == 1 else tx("{n} days", n=number(stats["streak"]))),
        kpi(tx("Average a day"), amount(stats["per_day"])),
        kpi(tx("Average a week"), amount(stats["per_week"])),
        kpi(tx("Total"), amount(stats["total"]),
            tx("since {day}", day=language.day_month(since)) if since is not None else ""),
    ], small=True)
    # `weeks=None`, DELIBERATELY, NEVER `cap`: passing the fixed `53` through here would make
    # `heatmap` draw exactly 53 columns even for a young account — the Overview's own new
    # behaviour, never Usage's or the fleet's, which keep the shrinking span `None` already means.
    grid = heatmap(activity["counts"], first=first, end=end, label=label, prefix=prefix, weeks=None,
                   width=_ACT_CARD - _ACT_NAMES if under else beside)
    return f'<div class="act{" under" if under else ""}">{grid}{figures_}</div>'


def cohorts(rows: list, *, head: tuple, columns: list, percent_from: int) -> str:
    """A cohort grid: `(label, n, cells)` per row, oldest first — `cells[k]` is how many of the
    row's `n` did the thing in `columns[k]`. A row shorter than `columns` is a cohort whose later
    weeks have not come yet: those cells stay EMPTY, and a measured zero is drawn and shaded as
    one, so the two cannot be mistaken for each other. A cohort of nobody (`n` of 0) has no share
    to measure, so its cells stay empty too.

    FIVE STEPS BY SHARE, CLASSES AND NOT INLINE COLOUR, the heatmap's rule: `s0` is a measured
    zero, `s1`-`s4` the quarters, a share ON a quarter line taking the lower step. A cell reads
    `a/n` under `percent_from` and a rounded percentage from it on — a small denominator prints
    no percentage — with both in its title. `head` is the two leading headers; every word on the
    grid is the caller's."""
    first, size = head
    out = [f'<div class="tbl"><table class="cohort"><tr><th>{e(first)}</th><th class="n">{e(size)}</th>'
           + "".join(f"<th>{e(column)}</th>" for column in columns) + "</tr>"]
    for label, n, cells in rows:
        tds = []
        for k in range(len(columns)):
            # A COHORT OF NOBODY HAS NO SHARE: "0 of 0" is not a measured
            # zero, so its cells stay empty rather than shaded as one.
            if k >= len(cells) or not n:
                tds.append("<td></td>")
                continue
            got = int(cells[k])
            share = got / n
            step = 0 if not got else 1 + min(3, int(share * 4 - 1e-9))
            text = f"{got}/{int(n)}" if n < percent_from else f"{round(100 * share)}%"
            tds.append(f'<td class="c s{step}" title="{got} of {int(n)}">{text}</td>')
        out.append(f'<tr><td>{e(label)}</td><td class="n">{int(n)}</td>{"".join(tds)}</tr>')
    return "".join(out) + "</table></div>"


def tabs(base_href: str, current: str, items: list) -> str:
    """A tab row `(key, label)`; the current one marked. Links carry `?tab=`."""
    out = ['<nav class="tabs" aria-label="sections">']
    for key, label in items:
        cls = ' class="on"' if key == current else ""
        out.append(f'<a{cls} href="{e(base_href)}?tab={e(key)}">{e(label)}</a>')
    return "".join(out) + "</nav>"


def views(items: list) -> str:
    """The SECOND row of navigation: `(label, href, on)` per item, and the row is what
    makes a tab show one subject instead of five stacked on each other.

    IT TAKES THE WHOLE `href` AND DOES NOT BUILD ONE, which is where it differs from
    `tabs()` above. A sub-view link has to carry the tab it sits under, the view it names,
    the window, and whatever filters are live; a primitive that appended its own `?view=`
    would force every caller to patch a URL it did not own — the shape that lost the
    Reviews table's filter on a window change.

    An empty list draws NOTHING rather than an empty bar: a tab with one subject has no
    choice to offer, and a row of navigation with nothing in it says otherwise.

    IT SITS ABOVE THE SUBJECT AND NOT BESIDE IT. A vertical arrangement was built and
    thrown away: down the side it lands level with the filter bar and immediately left of
    its chips, so the eye reads the views as a FOURTH chip group — navigation wearing the
    position and the company of a filter. It also cost the content 194px. The gain a column
    offers starts when the list is long enough to be hard to scan across; four is not that.
    """
    if not items:
        return ""
    out = ['<nav class="views" aria-label="views">']
    for label, href, on in items:
        out.append(f'<a{" class=\"on\"" if on else ""} href="{e(href)}">{e(label)}</a>')
    return "".join(out) + "</nav>"


def window(href: str, days: int, extra: str = "") -> str:
    """The page's window — 7 · 30 · 90 days — as one segmented control of links, drawn at the
    right of the page's header on every page that reads one (Derli Toplu, 2026-09-24, reversal
    2: an earlier `filterbar` took it out of the header, and it then stood in three places).

    ONE BUILDER FOR BOTH PANELS. `console._range` and `panel._range` were two copies of it, and
    the operator's did not escape the query text it was handed. `extra` is what the page must
    keep — its tab, its view, its filters — and is escaped like `href`."""
    return ('<span class="range">' + "".join(
        f'<a{" class=\"on\"" if d == days else ""} href="{e(href)}?days={d}{e(extra)}">'
        f'{e(tx("{n} days", n=d))}</a>' for d in WINDOWS) + "</span>")


def switch(items: list, *, label: str) -> str:
    """A card's own switch — Spend · Reviews · Findings shown — drawn like the window, smaller:
    `(label, href, on)` per item. Links and not a form, for the chips' reason: a form needs a script
    to submit. `class="seg"` and not `range`, so a page still draws exactly ONE window control.
    `label` names the choice for a screen reader."""
    return (f'<span class="seg" role="group" aria-label="{e(label)}">' + "".join(
        f'<a{" class=\"on\"" if on else ""} href="{e(href)}">{e(text)}</a>' for text, href, on in items)
        + "</span>")


def notice(kind: str, text: str, action: str = "") -> str:
    """A callout with the fox's rule on its left and an optional action on the right;
    `text` is HTML the caller already escaped."""
    return (f'<div class="notice {e(kind)}"><div class="grow">{text}</div>{action}</div>')


# --- the ledger's pieces (2026-09-06) ------------------------------------------------------

def box(heading: str, inner: str, *, note: str = "", info: str = "", tools: str = "", id: str = "",
        cls: str = "", sub: str = "") -> str:
    """A bordered block with a one-line head: `heading` (text) at the left, a mono `note`
    beside it, `tools` (HTML: links, chips) at the right, `inner` (HTML) under a hairline.
    The page's unit of composition on paper — a table, a list of rows, a chart.

    `sub` is design E's card sub: one line of text under the heading that says what the card
    counts and over which window. It sits after the heading and its note in the markup and
    wraps onto its own row under them (`.box > .bh > .sub`), with the tools still on the
    heading's row. Left unset, the head is the one drawn before the keyword existed.

    `info` IS THE SAME DEFINITION MARK `kpi` DRAWS (Derli Toplu, 2026-09-24, ruling R6): the
    sentence of reasons behind the card, never a repeat of `sub`. It sits between the heading
    and `note` in the markup, drawn `role="note"` so its rule in `ui.css` can be qualified to
    the mark alone — `info` is also the neutral tone of a row, a stripe and a pill, and a rule
    for bare `.info` would size those too. Left unset, no marker is drawn and the head is byte
    for byte the one drawn before the keyword existed."""
    ident = f' id="{e(id)}"' if id else ""
    head = (f'<div class="bh"><b>{e(heading)}</b>{info_mark(info)}'
            + (f'<span class="k">{e(note)}</span>' if note else "")
            + (f'<p class="sub">{e(sub)}</p>' if sub else "")
            + (f'<div class="tools">{tools}</div>' if tools else "") + "</div>")
    return f'<div class="box{(" " + e(cls)) if cls else ""}"{ident}>{head}{inner}</div>'


#: THE PIN'S NAME, AND ITS ONLY COPY: the console's two scripts read it here, and the front door's two take it
#: through `%%THEME_KEY%%` (the public site's front-door renderer), so a visitor who pins dark on `/` arrives dark.
#: The public site's tests read it back off both pages as served. The template takes it
#: from here and never the other way round:
#:
#: 🔴 IT WAS DERIVED FROM THE TEMPLATE FOR ONE ROUND AND THAT WAS WORSE, twice over.
#: `re.search` over `_LANDING` took the FIRST `getItem` in the file,
#: whatever it named — an unrelated one added above it would have swapped this key
#: silently, which is the drift the derivation was introduced to prevent. And the pattern
#: was single-quote-only under a `raise`, so changing `'` to `"` in a template — a change
#: with no behaviour in it — would have failed `import diffox.service.ui` and served 500
#: from every console page. A gate belongs where it fails LOUDLY AND EARLY, in CI, not
#: where it fails late and everywhere.
THEME_KEY = "diffox-theme"

#: THE THEME CONTROL IS TWO BUTTONS, ONE PER THEME (the design of 2026-11-14): "Açık" and "Koyu", each marked
#: `data-theme-set` (`theme.SET`, the one name both drawers and this script read) with the theme it sets, in the account menu (`account_menu._theme`) or, on a page that draws no
#: menu, in the sidebar's foot (`_theme_rows`). This one script binds whichever the page carries.
#:
#: STORAGE IS THE AUTHORITY, AS BEFORE, AND THE SYSTEM HAS NO SAY: `dark` is STORED and light is
#: the ABSENCE of the key — what the landing's own button does — so every visitor starts light, and a `light` an
#: older page stored reads as light, which is what it meant. The script reads the key, makes the root agree with it
#: (a `data-theme` nothing stored is taken off: the frame tool stamps one on a frame and stores the key beside
#: it), and never asks `prefers-color-scheme`: no sheet paints by it, so a control that read it would name a theme
#: the page is not drawn in.
#:
#: WHICH IS IN FORCE IS SAID ON EACH BUTTON, in the attribute its role reads: `aria-checked` on a menu's radio
#: (`data-radio`; `account_menu.SCRIPT` claims the role), `aria-pressed` on a plain button. What a reader SEES is
#: `ui.css`'s, read from the root's `data-theme` — the attribute that paints the page — so the mark cannot disagree
#: with the page, and is right before this script has run.
_THEME_SCRIPT = (
    "<script>(function(){var K='" + THEME_KEY + "',r=document.documentElement,"
    "bs=[].slice.call(document.querySelectorAll('[" + theme.SET + "]'));"
    "var d=false;try{d=localStorage.getItem(K)==='dark'}catch(e){d=false}"
    "function paint(){if(d)r.setAttribute('data-theme','dark');else r.removeAttribute('data-theme');"
    "bs.forEach(function(b){b.setAttribute(b.hasAttribute('data-radio')?'aria-checked':'aria-pressed',"
    "String((b.getAttribute('" + theme.SET + "')==='dark')===d))})}"
    "paint();bs.forEach(function(b){b.addEventListener('click',function(){"
    "d=b.getAttribute('" + theme.SET + "')==='dark';paint();"
    "try{if(d)localStorage.setItem(K,'dark');else localStorage.removeItem(K)}catch(e){return}})})})();</script>")


def rows(items: list) -> str:
    """A list of rows for a `box`: `(lead, title, meta, right, stripe[, href])` per item —
    `lead` and `right` are HTML (a pill, a figure, a button), `title` and `meta` are text,
    `stripe` is one of ok/warn/bad/info/"" and lights the row's left edge, and an `href`
    makes the title a link."""
    out = []
    for item in items:
        lead, title, meta, right, stripe = item[:5]
        href = item[5] if len(item) > 5 else None
        shown = f'<a href="{e(href)}">{e(title)}</a>' if href else e(title)
        out.append(f'<div class="row stripe {e(stripe)}">'
                   + (f'<span class="lead">{lead}</span>' if lead else '<span class="lead"></span>')
                   + f'<div class="grow"><div class="t">{shown}</div>'
                   + (f'<div class="m">{e(meta)}</div>' if meta else "") + "</div>"
                   + (f'<div class="r">{right}</div>' if right else "") + "</div>")
    return "".join(out)


def chips(items: list) -> str:
    """Filter chips `(label, href, on)`: links, the current one filled.

    `(label, href, on, count)` also says how many the chip would narrow to, inside the link. A
    count of `None` was not counted and draws nothing — never `0`, which is a count, and which
    draws. A three-part chip is exactly the chip it was before counts existed.

    A COUNTED ZERO DRAWS MUTED (`.chip.zero`, design E): a chip that would narrow to nothing is
    still a real answer — Reviews is the first page whose counts can land on it (an installation
    with no `running` review right now) — and a loud chip beside three loud ones read as a
    fourth option worth clicking. Only a COUNTED zero, never an uncounted chip: `count is None`
    already drew nothing above it, and gets no `.zero` either."""
    out = []
    for item in items:
        label, href, on = item[:3]
        count = item[3] if len(item) > 3 else None
        counted = f'<span class="n">{e(number(count))}</span>' if count is not None else ""
        cls = "chip" + (" on" if on else "") + (" zero" if count == 0 else "")
        out.append(f'<a class="{cls}" href="{e(href)}">{e(label)}{counted}</a>')
    return '<div class="chips">' + "".join(out) + "</div>"


def pager(href: str, page: int, pages: int, *, extra: str = "", total: Optional[int] = None,
          per: Optional[int] = None, sizes: tuple = ()) -> str:
    """`← 1 / 3 →` for a table that pages with `?page=`, and — when the caller has counted
    the rows — the RANGE those pages are cutting: `51–100 / 346`.

    `1 / 7` says which PAGE and not which ROWS, so the total had to live on a separate line
    under the table that every caller was free to forget. Given `total` and `per` the pager
    says both, in the one place the reader is already looking.

    `sizes` OFFERS THE PAGE SIZE. Fifty is right for a ledger of one-line rows and wrong
    for a worklist of two-line ones, and which is right is the reader's judgement rather
    than ours — `HELD_PAGE` exists because that judgement was made for them once already.

    🔴 `total is None` IS NOT `total == 0`. A caller that pages something it never counted
    gets exactly the old shape back rather than a fabricated "of 0" — a missing measurement
    is `None` and never a zero. And WITH a total, one page still draws the count: a
    twelve-row table has nothing to page and its reader still wants to know it is twelve.
    """
    counted = total is not None
    if pages <= 1 and not counted:
        return ""

    # ONE AUTHORITY FOR THE SIZE. A tab whose own link builder already appends `per` hands
    # it in through `extra`; adding it again produced `…&per=50&per=50` — harmless to a
    # browser, a lie to a reader, and the shape that survives until the two disagree.
    keep_per = f"&amp;per={per}" if per and sizes and "per=" not in extra else ""

    def link(n: int, text: str) -> str:
        # THE SIZE RIDES WITH THE PAGE. They are the two halves of one slice, so a step
        # that names only the page cuts a different one. Only when the size is a CHOICE
        # (`sizes` offered) — a caller with a fixed page has nothing to carry.
        return f'<a href="{e(href)}?page={n}{e(extra)}{keep_per}">{text}</a>'

    steps = ""
    if pages > 1:
        steps = ((link(page - 1, "←") if page > 1 else "<span>←</span>")
                 + f"<b>{page} / {pages}</b>"
                 + (link(page + 1, "→") if page < pages else "<span>→</span>"))
    picker = ""
    if sizes and counted:
        marks = []
        for n in sizes:
            on = ' class="on"' if n == per else ""
            marks.append(f'<a{on} href="{e(href)}?page=1{e(extra)}&amp;per={n}">{n}</a>')
        picker = '<span class="sizes">' + "".join(marks) + "</span>"
    span = ""
    if counted and per:
        first = 0 if not total else (page - 1) * per + 1
        # THE LAST ROW IS THE TOTAL AND NOT THE PAGE'S END: page 7 of 346 rows at fifty a
        # page stops at 346, never at 350.
        last = min(page * per, int(total))
        span = f'<span class="span">{first}–{last} / {int(total)}</span>'
    elif counted:
        span = f'<span class="span">{int(total)}</span>'
    return f'<div class="pager">{steps}{picker}{span}</div>'
