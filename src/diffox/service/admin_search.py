"""Kayıt arama: the operator's records search, `/admin/search` (premium panels S4, Task 9; spec §6.2's Records search row).

A DESIGN OF ITS OWN (D22, the pack's new-design section), from the catalogue's components in the overview's style: the
title row, the box as one GET form, and under it — while nothing is typed — what the box takes, generic tokens only; or one
list card of three groups, Hesaplar, İncelemeler and Teslimatlar, each row a pill, a title, a line and its way on (Aç,
Bulgular, Kurulum). The card's head says how what was typed was read (`reading`), from the one reading every search box
shares (`records.pull_request_query`), so the page cannot show one reading and search another.

NOT SEARCHED IS NOT NOTHING FOUND (CLAUDE.md). `metrics.search_deliveries` answers `None` for a query shorter than
`metrics.DELIVERY_SEARCH_MIN` — the table was never asked — and that is the page's one notice, never "Eşleşen teslimat yok",
which is what an empty list it did ask says.

THE ROUTE READS, THIS MODULE SAYS: the rows are `metrics.search_accounts`', `search_reviews`' and `search_deliveries`' as they
come, and the words are here. A LEAF MODULE: it imports `kit`, `fmt`, `metrics`, `records`, `delivery_words`, the console's
review words (`console_reviews.settled_word`) and the overview's standing pill, and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional
from urllib.parse import quote

from diffox.service import admin_overview, console_reviews, delivery_words, fmt, kit, metrics, records
from diffox.service.language import tx

ROUTE = "operasyon-ara"


def takes() -> list[tuple[str, str]]:
    """What the box takes, `(what, how it is typed · what it finds)`: an account, a repository, a pull request, a delivery.
    GENERIC TOKENS ONLY (spec §5): the design's own `acme`/`acme/api#1471` sample is invented and never reaches a page."""
    return [(tx("An account"), "owner · " + tx("login, or the installation id")),
            (tx("A repository"), "owner/name · " + tx("every review of it")),
            (tx("A pull request"), "#42 · owner/name#42 · "
             + tx("the # is what separates a name ending in a digit from a number")),
            (tx("A delivery"), tx("a delivery guid") + " · " + tx("the guid from GitHub’s own page"))]


def reading(q: str) -> str:
    """How `q` was read, said before the results: as a repository's pull request, as a pull request alone, or as free text
    — `records.pull_request_query`'s answer, the reading the search itself runs. Text: the page escapes it."""
    got = records.pull_request_query(q)
    if got is None:
        return tx("Read as free text.")
    repo, pr = got
    if repo:
        return tx("Read as the repository {repo}, pull request #{pr}.", repo=repo, pr=pr)
    return tx("Read as pull request #{pr}.", pr=pr)


def review_flag(ending: str, *, settled=None, published=None, found=None) -> str:
    """A review's ending as its row's pill, for every ending `records.review_ending` can return: settled (the customer's
    word for how it settled, `console_reviews.settled_word`, its stored key in the tooltip and never as text), running,
    partial, held, nothing posted, and posted N of M.

    AN ENDING THIS LADDER DOES NOT KNOW RAISES, rather than borrowing another ending's word — the defect this ladder was
    written against twice (a held review that read "done"; "nothing posted" and "posted 3 of 8" sharing one word). So does
    the untagged ending ("") over counts it cannot hold: reaching it means something was published (`review_ending`
    refused "clean") and `found` counts a superset of it, so a `published` under 1 or a `found` under `published` is an
    impossible row, never a calm "posted 0 of 8"."""
    if ending == "settled":
        return kit.pill(console_reviews.settled_word(settled), tip="" if settled is None else str(settled))
    if ending == "running":
        return kit.pill(tx("running"), tone="info")
    if ending == "partial":
        return kit.pill(tx("partial"), tone="warn")
    if ending == "held":
        return kit.pill(tx("held"))
    if ending == "clean":
        return kit.pill(tx("nothing posted"))
    if ending == "":
        try:
            published_n, found_n = int(published), int(found)
        except TypeError:
            raise ValueError(f"ending '' means published and found are both counts, not published={published!r}, "
                             f"found={found!r}") from None
        if published_n < 1:
            raise ValueError(f"ending '' means something was published, so published={published_n} is an impossible row")
        if found_n < published_n:
            raise ValueError(f"ending '' means found counts a superset of published={published_n}, so found={found_n} "
                             "is an impossible row")
        return kit.pill(tx("posted {shown} of {found}", shown=fmt.number(published_n), found=fmt.number(found_n)))
    raise ValueError(f"review_ending() returned an ending this ladder does not know: {ending!r}")


def _none(sentence: str) -> str:
    """A group's one line when nothing matched: muted, the group's own sentence."""
    return f'<div class="lrow"><div class="lrow-main"><span class="lrow-sub">{kit.e(sentence)}</span></div></div>'


def _group(label: str, rows: list[str], none: str) -> str:
    # A GROUP THAT CAME BACK AS LONG AS IT WAS ASKED FOR MAY HOLD MORE (`metrics.SEARCH_ROWS`, which the route asks with):
    # its head says "the first {n}", never a total.
    return kit.group_head(label, len(rows), limit=metrics.SEARCH_ROWS) + ("".join(rows) or _none(none))


def _account_rows(accounts: list[tuple], *, base: str) -> list[str]:
    """`metrics.search_accounts`' rows: the standing, the login, the installation's id, and Aç to the account's page."""
    return [kit.lrow(admin_overview.standing_pill(status, gone=gone is not None) + kit.e(login),
                     sub=tx("installation {id}", id=int(iid)), href=f"{base}/admin/i/{int(iid)}", meta=kit.go(tx("Open")),
                     wrap=True)
            for iid, login, status, gone in accounts]


def _review_rows(reviews: list[tuple], *, base: str, now: dt.datetime) -> list[str]:
    """`metrics.search_reviews`' rows: the ending (`review_flag`, read by `records.review_ending` — the one resolver both
    panels' review rows call), the repository and pull request, the installation, what was shown of what was found and
    when, and Bulgular to its findings. (What it was billed stood after when until nothing was charged: cleanup 8d.) THE `published` SLOT OF EACH ROW IS WHAT THE PULL REQUEST SHOWED:
    the route replaces the engine's count by `posted.shown_by_review` before it hands the rows over (as the customer's
    search does), so the ending, the pill and the sentence read one number and a review whose published findings were all
    kept off the pull request draws "0 of N shown" instead of raising in `review_flag`."""
    rows = []
    for iid, rid, repo, pr, when, completed, partial, settled, found, published, held in reviews:
        ending = records.review_ending(settled=settled, completed=completed, partial=partial, held=held,
                                       published=published)
        sub = " · ".join([tx("installation {id}", id=int(iid)),
                          tx("{pub} of {found} shown", pub=int(published or 0), found=int(found or 0)),
                          fmt.moment_text(when, now=now)])
        rows.append(kit.lrow(review_flag(ending, settled=settled, published=published, found=found)
                             + kit.e(delivery_words.target_text(repo, pr, None)), sub=sub,
                             href=f"{base}/admin/i/{int(iid)}/r/{rid}", meta=kit.go(tx("Findings")), wrap=True))
    return rows


def _delivery_rows(deliveries: list[tuple], *, base: str, now: dt.datetime) -> list[str]:
    """`metrics.search_deliveries`' rows: the state (its word, its stored key in the tooltip), the delivery's id whole —
    it is matched against the journal — what queued it and when, and Kurulum to its account's Teslimatlar ON THE
    DELIVERY'S OWN UTC DAY, at the delivery (`?tab=deliveries&day=YYYY-MM-DD&delivery=<id>`: the tab grows its batch to the row
    and anchors on it); a delivery that names no installation opens nothing."""
    rows = []
    for guid, event, action, state, at, iid, kind in deliveries:
        pill = kit.pill(delivery_words.state_text(state), tone=delivery_words.state_tone(state),
                        sr=delivery_words.state_sr(state), tip=state)
        href = (f"{base}/admin/i/{int(iid)}?tab=deliveries&day={fmt.utc_day(at).isoformat()}&delivery={quote(guid, safe='')}"
                if iid is not None else None)
        rows.append(kit.lrow(pill + kit.e(guid), sub=" · ".join([delivery_words.event_text(event, action, kind),
                                                                  fmt.moment_text(at, now=now)]),
                             href=href, meta=kit.go(tx("Installation")) if href else "", wrap=True))
    return rows


def search_page(*, q: str, reading: str, accounts: list[tuple], reviews: list[tuple], deliveries: Optional[list[tuple]],
                takes: list[tuple[str, str]], base: str, now: dt.datetime) -> str:
    """Kayıt arama (`kit.page(ROUTE, …)`): the title and its lede, the box — one GET form with no `action`, which asks the
    address it stands on behind any proxy prefix — and under it `takes` while nothing is typed (`q` empty); else one list
    card whose head is `reading` and whose groups are Hesaplar, İncelemeler and Teslimatlar, each counted.

    `deliveries` IS `None` WHEN THE TABLE WAS NOT ASKED (`metrics.search_deliveries`): then the page's one notice says why,
    and Teslimatlar is no group at all — an empty one would read as "nothing matched"."""
    title = kit.title_row(kit.h1(tx("Search records")), lede=tx("Search accounts, reviews and deliveries."))
    box = kit.card(kit.search_get("q", q, placeholder=tx("An account, a repository, a pull request or a delivery id"),
                                  label=tx("Search records"), keep={}))
    if not q:
        rows = "".join(kit.lrow(kit.e(label), sub=sub, wrap=True) for label, sub in takes)
        found = kit.card(f'<div class="list">{rows}</div>', head=kit.card_head(tx("What the box takes")), kind="list")
        return kit.page(ROUTE, title + box + found)
    notice = (kit.notice("warn", kit.e(tx("Deliveries were not searched: a delivery id needs at least {n} characters.",
                                          n=fmt.number(metrics.DELIVERY_SEARCH_MIN))))
              if deliveries is None else "")
    groups = (_group(tx("Accounts"), _account_rows(accounts, base=base), tx("No account matches."))
              + _group(tx("Reviews"), _review_rows(reviews, base=base, now=now), tx("No review matches."))
              + ("" if deliveries is None else
                 _group(tx("Deliveries"), _delivery_rows(deliveries, base=base, now=now), tx("No delivery matches."))))
    found = kit.card(f'<div class="list">{groups}</div>', head=kit.card_head(reading), kind="list")
    return kit.page(ROUTE, title + notice + box + found)
