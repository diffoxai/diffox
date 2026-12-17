"""Which addresses of this server a search engine may keep, and the ONE predicate that decides it.

THREE QUESTIONS, ONE ANSWER. `robots.txt` says what a crawler may fetch, the sitemap says
what we ask it to fetch, and a page's own `<meta name="robots">` says whether to keep what
it fetched. Written in three places those three lists would search three different sets,
and the disagreement would be invisible — a page in the sitemap that also says `noindex`
is a contradiction nobody looks for. So all three read `indexable` and this module holds
the only copy. ONE DELIBERATE GAP: `robots.txt` leaves open the doors every page links
(`CRAWLED_NOT_INDEXED`), which stay out of the sitemap — fetching an address and keeping it
are two questions, and only the second is `indexable`'s.

A SERVER MODULE, NOT THE SITE'S. The site's `seo` writes `robots.txt`, the sitemap and the head
tags from this predicate, but the server reads it too: the language switch marks a refused door
`nofollow` (`language`), and the traffic counter counts only an address this accepts (`traffic`).
So it lives on the server's side and `seo` imports it, and a server without the site still knows
which of its own addresses are private.

WHAT IS AN ASSET IS THE ADDRESS'S OWN SHAPE, NOT A LIST. `/ui.css` and `/favicon.ico` are
files; `/`, `/pricing` and a future `/blog/some-post` are pages. The rule is a dot in the
last segment, so a sixth asset needs no edit here — the duplication CLAUDE.md names as the
defect itself.

WHAT IS PRIVATE IS A LIST, AND IT HAS TO BE. No shape distinguishes `/console` from
`/pricing`, so the table below is hand-kept — and therefore carries a reason per entry,
and a test that refuses an entry without one.
"""
from __future__ import annotations

from urllib.parse import urlsplit


#: The path prefixes that must never be indexed, each with the reason it is here. A
#: prefix covers the address itself and everything under it: `/console` and
#: `/console/i/42` are one decision.
NOT_INDEXED: dict[str, str] = {
    "/admin": "the operator's panel, behind a password",
    "/callback": "the OAuth return, which carries a code in its query",
    "/console": "the customer's console, behind a session",
    "/console-next": "the address the console was on trial at; every path under it answers with its place under /console",
    "/data": "a retired address, a redirect to the privacy policy",
    "/lang": "the language switch — it sets a cookie and goes back",
    "/login": "the OAuth door, a redirect to GitHub",
    "/logout": "a POST in everything but name",
    "/refunds": "a redirect into the terms' section on what the service costs, an address given out for Paddle's verification",
    "/seen": "the beacon a page sends when it is shown after a preload, or a share link is pressed",
    "/webhook": "GitHub's delivery endpoint",
    "/welcome": "the App's Setup URL, a redirect to the front door",
}


#: THE ADDRESSES A CRAWLER MAY FETCH, though nothing behind them is kept. Each is in
#: `NOT_INDEXED` — out of the sitemap, never `indexable` — and is left out of `robots.txt`
#: anyway, because an engine reports a refused address it learned of, for as long as it remembers
#: it; why each one was learned is below. The sign-in door is linked from every public page, and A
#: REFUSED ADDRESS THAT A PAGE LINKS IS WHAT A CRAWLER REPORTS: Bing's Site Scan counted 66, then 71 of 86, as "Blocked by robots.txt". The
#: `rel="nofollow"` tried first (v0.79) did not move that count, so the address is opened instead.
#: The two doors answer with a redirect, which no engine keeps as a page. SINCE 2026-10-22 NO PUBLIC PAGE
#: LINKS `/lang`: the menu links each language's address of the page itself (`language._rows`),
#: because an open door linked five times per page was five redirects per page to crawl. It stays
#: open all the same — the engines hold the door's addresses they learned while it was linked, and
#: an open door answers each with a redirect that retires it, where a refused one stays "Blocked by
#: robots.txt" in their reports for as long as they remember it.
#:
#: `/seen` IS NO DOOR AND NO PAGE LINKS IT, and it is open for the same last reason. Google learned it
#: from the pages' own script (the beacon `POST`s there) and listed it as "Blocked by robots.txt": on
#: 2026-10-23 it was the ONE address that failed the Search Console validation started 2026-10-22,
#: and a validation that fails on one address leaves the 114 retired `/lang` addresses beside it
#: pending. A crawler's `GET` gets the route's `405`, which no engine keeps as a page and which
#: retires the address; what the beacon counts is unchanged, since a crawler is a machine by its
#: own account (`traffic.excluded`).
CRAWLED_NOT_INDEXED: frozenset[str] = frozenset({"/lang", "/login", "/seen"})


def is_page(path: str) -> bool:
    """A served address a reader can be SENT to, as opposed to a file or a template."""
    if "{" in path:
        return False
    return "." not in path.rsplit("/", 1)[-1]


def _refused(path: str) -> bool:
    """Whether `path` is, or sits under, a prefix `NOT_INDEXED` names."""
    return any(path == prefix or path.startswith(prefix + "/") for prefix in NOT_INDEXED)


def _disallowed(path: str) -> bool:
    """Whether `robots.txt` refuses `path`: the MOST SPECIFIC `NOT_INDEXED` prefix covering it is
    not a door. That is how a crawler reads the file — the longest matching rule wins — and it
    keeps a private prefix nested under a door refused instead of opened with it."""
    covering = [prefix for prefix in NOT_INDEXED if path == prefix or path.startswith(prefix + "/")]
    return bool(covering) and max(covering, key=len) not in CRAWLED_NOT_INDEXED


def indexable(path: str) -> bool:
    """Whether a search engine should be asked to keep this address."""
    return is_page(path) and not _refused(path)


def nofollow(href: str) -> str:
    """` rel="nofollow"` for a link to an address `robots.txt` refuses, else `""`.

    TAKES A LINK, NOT A PATH: `/console?tab=x` and `/console#top` are refused addresses too, and a
    prefix test on the raw string misses both — silently, the failure `nofollow` exists to prevent.
    Only a link on this site is read: `https://host/data/…` names another site's `/data`.

    It reads what the file reads (`_disallowed`), so the doors in `CRAWLED_NOT_INDEXED` are not
    marked — a crawler is meant to follow them. Bing's Site Scan does not honour this hint at all
    (the rescan after v0.79), so it keeps no scanner quiet; what keeps a scanner quiet is not
    linking a refused address.
    """
    parts = urlsplit(href)
    return ' rel="nofollow"' if not (parts.scheme or parts.netloc) and _disallowed(parts.path) else ""
