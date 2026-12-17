"""Readers for the customer's search page, Ara, as the approved components draw it (premium panels S3, Task 12; new design
§7.1.4): the box in a card, then ONE card of results — a list, a row a match, each row saying first which account it is in.

EVERY READER RAISES WHEN ITS ANCHOR IS MISSING, so an absence asserted inside a slice is about a card that was
really drawn: before the study the tests cut the page at `<b>Files</b>`, and a page that stopped drawing that box
handed them the whole page or nothing.

Written against the page the preview seed renders (`/console/search?q=acme`), not against the route's source.
"""
from __future__ import annotations


def results(page: str) -> str:
    """The results card, from its head to the end of the page's own content."""
    return page.split('<div class="ch-title">Search results', 1)[1].split("</main>", 1)[0]


def rows(page: str, kind: str) -> list:
    """The rows of one kind — `review` or `file` — each from its first line (the account's pill) to its own way in: the row's
    link, then the meta slot and the row closing (`</a></div></div>`)."""
    assert kind in ("review", "file"), kind
    return [part.split("</a></div></div>", 1)[0] for part in results(page).split(f'<div class="lrow sr-row" data-kind="{kind}">')[1:]]


def reviews(page: str) -> str:
    """Every review row, joined: what the old tests read as "the page before the Files box"."""
    return "".join(rows(page, "review"))


def files(page: str) -> str:
    """Every file row, joined."""
    return "".join(rows(page, "file"))


def row_of(page: str, review_id: str) -> str:
    """The one review row that leads to `review_id`."""
    found = [row for row in rows(page, "review") if f'/r/{review_id}"' in row]
    assert len(found) == 1, f"{len(found)} rows lead to {review_id}"
    return found[0]
