"""The customer's reviews table, read the way its tests read it: a row a review, a cell a fact.

İncelemeler draws one `<tr data-href="…">` per review (the design of 2026-11-14, `console_reviews.list_row`): the pull
request's title — or, without one, its "repo · #PR" — over its reference in the code face ("api#1471") and its tags in the first
cell, then the findings posted on the pull request by class and the moment. THE ROW LEADS TO THE SAME PAGE WITH
ITS ID ASKED (`r=`), where the review's detail stands beside the list. Several test files need "this review's row"; one reader
here, so the next change to the markup is one edit and not several.
"""
from __future__ import annotations

import re

_ROW = re.compile(r'<tr data-href="([^"]*)">(.*?)</tr>', re.S)

#: The columns, in the order the table draws them — the index `cells()` is read by. `PAIR` is the posted findings' cell (its
#: name from the days it drew a written / held pair).
PULL_REQUEST, PAIR, WHEN = range(3)


def rows(page: str) -> list:
    """Every review's row on the page, in page order: each whole `<tr …>…</tr>`."""
    return [m.group(0) for m in _ROW.finditer(page)]


def _names(one: str, pr: int) -> bool:
    """Whether a row names pull request `pr`: its reference in the code face (`api#1471`), or its "repo · #PR" heading."""
    return re.search(rf"#{int(pr)}(?=[ <])", one) is not None


def has(page: str, pr: int) -> bool:
    """Whether the page draws a row for pull request `pr` — the question an absence is asked with."""
    return any(_names(r, pr) for r in rows(page))


def row(page: str, pr: int) -> str:
    """The one row of pull request `pr`, by the "repo · #PR" its first cell prints."""
    found = [r for r in rows(page) if _names(r, pr)]
    assert len(found) == 1, f"{len(found)} rows name #{pr}"
    return found[0]


def of(page: str, review_id: str) -> str:
    """The one row that asks for `review_id` (`r=`, its detail beside the list)."""
    found = [r for r in rows(page) if re.search(rf'[?&;]r={re.escape(review_id)}"', r)]
    assert len(found) == 1, f"{len(found)} rows lead to {review_id}"
    return found[0]


def cells(one: str) -> list:
    """A row's cells' inner HTML, in column order (`PULL_REQUEST` … `WHEN`)."""
    return re.findall(r"<td[^>]*>(.*?)</td>", one, re.S)


def posted(one: str) -> str:
    """How many findings a row says were posted on the pull request, as a figure: the sum of its classes' counts
    (`console_home.class_dots`, "Kritik 2 · Uyarı 1"), and "0" for a finished review whose cell says it posted none."""
    cell = cells(one)[PAIR]
    if '<span class="rv-none">' in cell and "hm-counts" not in cell:
        words = re.sub(r"<[^>]+>", "", cell)
        assert not re.search(r"\d", words) and words.strip() != "—", ("no posted figure in the row", cell)
        return "0"
    counts = re.findall(r'<span><i class="hm-dot[^"]*"[^>]*></i>[^<]*?(\d+)</span>', cell)
    assert counts, ("no posted figure in the row", cell)
    return str(sum(int(n) for n in counts))


def critical(one: str) -> int:
    """How many CRITICAL findings a row says were posted on the pull request: the red dot's count in its class cell
    (`console_home.class_dots`, "Kritik 2"), and 0 where the cell names no critical one."""
    found = re.findall(r'<span><i class="hm-dot crit"[^>]*></i>[^<]*?(\d+)</span>', cells(one)[PAIR])
    assert len(found) <= 1, found
    return int(found[0]) if found else 0
