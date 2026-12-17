"""The redrawn comment's pictures: the fox in its three states, the severity and state pills, the details button
(spec 2026-11-02, R5). Served by the hosted service at `/img/<name>`, from this module's `IMAGES`.

WHY PICTURES. GitHub strips every `style` attribute from a comment (measured 2026-11-02 through `POST /markdown`), so
the only colour a comment can carry is inside an image. It keeps `<picture><source media="(prefers-color-scheme:
dark)">`, which it turns into its own `themed-picture`, so a pill is drawn twice, once per theme, and GitHub picks.

THE FOX IS THREE FILES (`comment/img/fox-<state>.svg`): searching looks around in turn
and wags its tail, found looks down at the list, done looks at the reader. Its eyes never close — the landing sprite's
closed and half frames carry a smeared lid. Each is a webp face embedded in an SVG with CSS
steps, which is all camo lets through (`img-src data:; style-src 'unsafe-inline'`, measured).

THE PILLS AND THE BUTTON ARE DRAWN FROM THE WORDS, not stored: a pill says an `i18n` word, so a word changes in one
place and every language has every pill, where committed files would be 72 copies of the table.

THE ADDRESS CARRIES ITS VERSION, AND THE VERSION IS THE ROUTE'S VALIDATOR (`url`). camo keeps an SVG for a year
(`max-age=31536000`, measured), so a changed picture must be a new address; and `ui._icon_route` serves the long
lifetime only to an address whose `v` is the file's own `ETag`.
"""
from __future__ import annotations

import hashlib
from html import escape
from pathlib import Path
from typing import Optional

from diffox.comment import i18n

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
THEMES = ("dark", "light")
FOX_STATES = ("searching", "found", "done")
_DIR = Path(__file__).resolve().parent / "img"
SVG = "image/svg+xml"

#: kind -> (the word's key, (fg, bg) on GitHub's dark ground, (fg, bg) on its light one, outlined).
#: Öneri is a soft blue; "new" is an outline only, so it reads as a tag beside the severity rather than a second
#: severity.
PILLS: dict[str, tuple[str, tuple[str, str], tuple[str, str], bool]] = {
    "blocking": ("x.sev_blocking", ("#ff9492", "#3d1d20"), ("#b3261e", "#ffebe9"), False),
    "minor": ("x.sev_minor", ("#ffa657", "#3b2614"), ("#9a4a07", "#fff1e5"), False),
    "suggestion": ("x.sev_suggestion", ("#79c0ff", "#142a45"), ("#0b5cad", "#ddf4ff"), False),
    "fixed": ("g.pill_fixed", ("#56d364", "#14301c"), ("#1a7f37", "#dafbe1"), False),
    "new": ("x.round_new", ("#9198a1", "#0d1117"), ("#59636e", "#ffffff"), True),
}
#: The details button: (fg, bg) per theme — diffox green rather than the page's reverse, so it reads as the one
#: button on it and as ours. The dark one is the lighter green: #035135 on GitHub's dark ground is a
#: dark patch on a dark page.
BUTTON = {"dark": ("#ffffff", "#0b6b52"), "light": ("#ffffff", "#035135")}
CHIPS = (*PILLS, "details")


def _width(text: str, size: float) -> float:
    """An estimate of the drawn width: no font is measured where the SVG is made, and a pill a few pixels wider than
    its word is invisible while one cut short is not, so narrow letters count narrow and the rest generously."""
    return sum(0.36 if c in "iılI.·:'" else 0.62 if c.isupper() else 0.55 for c in text) * size


def chip(kind: str, code: str, theme: str) -> str:
    """The SVG of pill or button `kind` in language `code` for `theme`. `code` is a table's own code."""
    if kind == "details":
        word = i18n.t("g.details", code)
        label = escape(word)
        fg, bg = BUTTON[theme]
        # THE WIDTH IS THE WORD'S, NOT ITS ESCAPE'S: "diffox'ta" escaped is six characters longer than it reads.
        w = round(_width(word, 13) + 28)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="30" viewBox="0 0 {w} 30" role="img" '
                f'aria-label="{label}"><rect width="{w}" height="30" rx="6" fill="{bg}"/>'
                f'<text x="{w / 2}" y="19.5" text-anchor="middle" font-family="{FONT}" font-size="13" '
                f'font-weight="600" fill="{fg}">{label}</text></svg>')
    key, dark, light, outlined = PILLS[kind]
    word = i18n.t(key, code)
    label = escape(word)
    fg, bg = dark if theme == "dark" else light
    w = round(_width(word, 12) + 18)
    stroke = f' stroke="{fg}" stroke-opacity=".45"' if outlined else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" viewBox="0 0 {w} 20" role="img" '
            f'aria-label="{label}"><rect x=".5" y=".5" width="{w - 1}" height="19" rx="9.5" fill="{bg}"{stroke}/>'
            f'<text x="{w / 2}" y="14" text-anchor="middle" font-family="{FONT}" font-size="12" font-weight="600" '
            f'fill="{fg}">{label}</text></svg>')


def _table() -> dict[str, tuple[bytes, str]]:
    """Every picture a redrawn comment can name, by the name it is served under. READ AT IMPORT: a wheel without the
    fox fails to start rather than posting comments with holes in them."""
    out: dict[str, tuple[bytes, str]] = {f"comment/fox-{state}.svg": ((_DIR / f"fox-{state}.svg").read_bytes(), SVG)
                                         for state in FOX_STATES}
    for code in i18n.TABLES:
        for kind in CHIPS:
            for theme in THEMES:
                out[f"chip/{code}/{kind}-{theme}.svg"] = (chip(kind, code, theme).encode(), SVG)
    return out


IMAGES: dict[str, tuple[bytes, str]] = _table()


def version(name: str) -> str:
    """The version an address of `name` carries: `ui._served`'s validator, without its quotes — sha256 of the bytes,
    sixteen hex digits. The test named above asserts the two agree."""
    return hashlib.sha256(IMAGES[name][0]).hexdigest()[:16]


def url(root: str, name: str) -> str:
    """`<root>/img/<name>?v=<version>`, absolute: a comment is read on github.com, so a relative address finds nothing."""
    return f"{root.rstrip('/')}/img/{name}?v={version(name)}"


def picture(root: str, kind: str, lang: Optional[str], *, alt: Optional[str] = None) -> str:
    """The `<picture>` a comment carries for chip `kind`: the dark drawing on a dark GitHub, the light one otherwise,
    and the word itself as the alt text — which is what `summary.reading_cost` counts an image as and what a reader
    without pictures (a mail notification) sees."""
    code = i18n.resolve(lang)
    if alt is None:
        alt = i18n.t("g.details", code) if kind == "details" else i18n.t(PILLS[kind][0], code)
    # A pill is a 54x20 inline image, and an inline image sits on the text BASELINE: it rode ~6 px above the words
    # beside it. `absmiddle` centres it (+0.62 px) — measured through GitHub's real `POST /markdown` with
    # github-markdown-css 5.5.1 in headless Chrome, dark and light alike. `middle` is the wrong spelling: Chromium
    # maps it to -webkit-baseline-middle and the pill lands ~4 px TOO LOW (+4.31 px). The details button is a
    # standalone button and keeps the default.
    align = ' align="absmiddle"' if kind in PILLS else ""
    return (f'<picture><source media="(prefers-color-scheme: dark)" '
            f'srcset="{url(root, f"chip/{code}/{kind}-dark.svg")}">'
            f'<img{align} alt="{escape(alt)}" src="{url(root, f"chip/{code}/{kind}-light.svg")}"></picture>')


def fox(root: str, state: str, *, width: int = 150) -> str:
    """The fox for `state`, floated left of the heading that follows it (`<img align="left">` survives GitHub's
    sanitizer; the heading's block is closed by `<br clear="left">`, which the caller writes after its line)."""
    return f'<img align="left" width="{width}" alt="diffox" src="{url(root, f"comment/fox-{state}.svg")}">'
