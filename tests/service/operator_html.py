"""The page readers every test of the operator's pages shares (premium panels S5, Task 3).

They stood in S4's test of the operator overview under underscored names and S5's five pages need the same eyes, so they
live here. A reader answers what a person reads — tags a space, entities unescaped, a screen reader's `.sr` text left out
of a title or a cell — and never what the markup happens to be, so a test built on them fails when a page's words change
and not when a class does.

Every reader that takes a card or a fragment takes MARKUP the caller cut out of a page (`section`, `metric`); the ones that
take a whole page (`metrics_of`, `tip_of`) cut it themselves.

ÖZET'S OWN PARTS (the design of 2026-11-14) HAVE THEIR READERS HERE TOO: a figure that opens the page explaining it
(`metric_href`), and the note cards "El bekleyenler" draws where it drew list rows (`notes`, `note`).
"""
from __future__ import annotations

import html as _html
import re
from typing import NamedTuple, Optional

from diffox.service import fmt, language

_SR = re.compile(r'<span class="sr"[^>]*>.*?</span>', re.S)


def words(fragment: str) -> str:
    """A fragment as a reader reads it: each tag a space (so a figure never runs into the words before it), a tag the cut
    left open dropped, the spaces collapsed, the entities unescaped."""
    text = re.sub(r"<[^>]*$", "", re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"\s+", " ", _html.unescape(text)).strip()


def section(html: str, id: str) -> str:
    """The section a heading's id labels, from that id to the section's close."""
    return html.split(f'id="{id}"', 1)[1].split("</section>", 1)[0]


def metric(html: str, label: str) -> str:
    """The one metric card whose label is `label`, as markup."""
    cards = [c for c in html.split('<div class="card metric">')[1:] if f'<span class="m-label">{label}</span>' in c]
    assert len(cards) == 1, (label, len(cards))
    return cards[0]


def figure(card: str) -> str:
    return _html.unescape(card.split('<span class="fig">', 1)[1].split("</span>", 1)[0])


def metrics_of(html: str) -> dict[str, tuple[str, str]]:
    """Every metric card of a page as `{label: (figure, sub-line)}`, read as words. A label drawn twice is an assertion
    failure, not a silent overwrite: two cards of one name are two populations sharing a name."""
    out: dict[str, tuple[str, str]] = {}
    for card in html.split('<div class="card metric">')[1:]:
        label = words(re.search(r'<span class="m-label">(.*?)</span>', card, re.S).group(1))
        sub = re.search(r'<div class="sub[^"]*">(.*?)</div>', card, re.S)
        assert label not in out, f"two metric cards are both called {label!r}"
        out[label] = (words(figure(card)), words(sub.group(1)) if sub else "")
    return out


def tip_of(html: str, label: str) -> str:
    """The sentence behind a metric's (i), as the page ships it (unescaped); `""` for a card with none."""
    found = re.search(r'data-tip="([^"]*)"', metric(html, label))
    return _html.unescape(found.group(1)) if found else ""


def metric_href(card: str) -> Optional[str]:
    """The page a metric card opens (`kit.metric(href=)`: its label is the link), unescaped; `None` for a card that opens
    nothing. `card` is `metric`'s cut."""
    found = re.search(r'<a class="m-link" href="([^"]*)">', card)
    return _html.unescape(found.group(1)) if found else None


class Note(NamedTuple):
    """One note card of "El bekleyenler" as a reader reads it: its sentence, the muted line under it (`""` for none), where
    the card opens (`None` for the one that is no link) and the words of that way on (`""` with it), the status dot's tone
    (`"crit"`, `"attn"` or `""`), and the count the sentence carries in its own weight (`""` for a sentence that counts
    nothing). `markup` is the card's own cut, for a claim about how it is drawn."""
    title: str
    line: str
    href: Optional[str]
    go: str
    tone: str
    figure: str
    markup: str


def notes(fragment: str) -> list[Note]:
    """The note cards of a fragment (Özet's "El bekleyenler", `admin_overview.priorities_section`) in the order drawn. A
    card runs from its own opening tag to the next card's, the last one to the fragment's end — so hand in the section
    (`section(html, "ops-h-first")`), not the page."""
    out = []
    for chunk in re.split(r'<(?:a|div) class="card ops-note"', fragment)[1:]:
        href = re.match(r' href="([^"]*)"', chunk)
        title = re.search(r'class="ops-note-x">(.*?)</span></div>', chunk, re.S)
        line = re.search(r'class="ops-note-r">(.*?)</span>', chunk, re.S)
        go = re.search(r'class="link ops-note-go">(.*?)</span>', chunk, re.S)
        tone = re.search(r'<span class="status(?: ([a-z]+))?">', chunk)
        count = re.search(r'<span class="ops-n">(.*?)</span>', title.group(1), re.S) if title else None
        out.append(Note(words(title.group(1)) if title else "", words(line.group(1)) if line else "",
                        _html.unescape(href.group(1)) if href else None, words(go.group(1)) if go else "",
                        (tone.group(1) or "") if tone else "", words(count.group(1)) if count else "", chunk))
    return out


def note(fragment: str, said: str) -> Note:
    """The one note card of a fragment whose sentence holds `said`; none, or two, is an assertion failure."""
    found = [n for n in notes(fragment) if said in n.title]
    assert len(found) == 1, (said, [n.title for n in notes(fragment)])
    return found[0]


def lrows(fragment: str) -> list[tuple[str, str, str]]:
    """The list rows of a fragment as `(title, muted line, figure)` in the order drawn, read as words — the title without
    what only a screen reader hears after it. `""` for a line or a figure the row does not carry."""
    out = []
    for chunk in fragment.split('class="lrow"')[1:]:
        title = re.search(r'class="lrow-title[^"]*">(.*?)</span>(?=<span class="lrow-sub|</div>)', chunk, re.S)
        sub = re.search(r'class="lrow-sub[^"]*">(.*?)</span>', chunk, re.S)
        fig = re.search(r'class="lrow-fig">(.*?)</span>', chunk, re.S)
        out.append((words(_SR.sub("", title.group(1))) if title else "", words(sub.group(1)) if sub else "",
                    words(fig.group(1)) if fig else ""))
    return out


def table_rows(fragment: str) -> list[list[str]]:
    """The body rows of the tables in a fragment, one list of cell words per row (a screen reader's `.sr` text left out).
    A header row has no `<td>` and an empty-state row is one cell wide, so neither passes for a data row of the right size."""
    rows = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", fragment, re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)
        if cells:
            rows.append([words(_SR.sub("", c)) for c in cells])
    return rows


def usd_tr(value) -> str:
    """`fmt.usd` as the Turkish page prints it."""
    with language.speaking("tr"):
        return fmt.usd(value)


def service_rows(html: str) -> dict[str, tuple[str, str]]:
    """Servis durumu's rows as `{title: (line, figure)}`, read as words. Other files' tests of the card read it through this."""
    return {title: (sub, fig) for title, sub, fig in lrows(section(html, "ops-h-pulse"))}

