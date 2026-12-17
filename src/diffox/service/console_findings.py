"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. Bulgular's class and outcome tabs and its leader, which the API's reviews
and the operator's account page read. The paragraphs below were written for the pages, and describe what those decisions
were made for.

Bulgular: the findings that were POSTED on the pull request, as ONE TABLE (the design of 2026-11-14,
`Konsol-Bulgular.dc.html`; the panels' plan, slice 5).

THE PAGE: its title row — "Bulgular", the repository control and the period control — then four figures under that
repository and that period (PR'a yazılan bulgu with its change from the window before, Kritik with how many of them merged
unchanged, Birleşmeden düzeltilen bulgu, Olumlu tepki alan bulgu), then ONE CARD: its head three rows — the class tabs
(Tümü · Kritik · Uyarı · Öneri, a class with none kept at 0) beside "Dosya ya da PR ara", the outcome tabs (Her sonuç ·
Değişmeden birleşti · Birleşmeden düzeltildi · PR açık) and a chip per category — over the table of the findings those
three choose, one per comment, under a numbered pager.

EVERY COUNT AND EVERY ROW IS ONE FOLD'S (`posted.tally`, `posted.listed`): what was shown on the pull request, one row per
comment, so a tab's count is the rows choosing it lists. A finding diffox found and did not post is not a thing this page
speaks of: nothing on it names, counts or links to one. A finding's sentence is read from
its comment on GitHub as the person reading, for this render alone (`github.finding_sentences`); without one, its file and
line stand first. The search reads what is stored — the file and the pull request's reference — and never a sentence.

THE THREE OLD VIEWS' ADDRESSES (`view=classes|categories|repos`) ANSWER WITH THIS PAGE: `view` is not read. `leader`, the
rule of a category fold's leading row, stays for the operator's Depolar fact (`admin_account.repo_facts`).

A LEAF: it imports `kit`, `fmt`, `language`, `console_home` and `console_reviews` (the shared figure cells, the reference
and the outcome tag) and `posted` (the keys its tabs are), and nothing of `ui`, `console` or `panel`; the panel's words for a
category arrive as a callable.
"""
from __future__ import annotations

from typing import Optional

from diffox.service import posted

#: The class tabs, in their order (`""` is Tümü), and the outcome tabs (`""` is Her sonuç): `posted.CLASSES` and
#: `posted.OUTCOMES` THEMSELVES, the keys the fold's counts are read by and the route's filters are checked against — so a
#: tab cannot exist for a key the filter refuses, nor a key the filter takes go without its tab.
CLASS_TABS = posted.CLASSES
OUTCOME_TABS = ("",) + posted.OUTCOMES


def leader(rows: list) -> Optional[tuple]:
    """A category fold's first row when it LEADS — the category the most findings fall in — or `None`: a tie names none,
    and so does the row that stands for findings with no category (C91). The operator's Depolar fact
    (`admin_account.repo_facts`, over `metrics.proposed_categories`: everything found) reads it; it was Kategoriler's
    line too, until the design of 2026-11-14 folded the three views into one table."""
    top = rows[0] if rows else None
    leads = (top is not None and top[0] != "uncategorised"
             and (len(rows) == 1 or int(top[1]) > int(rows[1][1])))
    return top if leads else None
