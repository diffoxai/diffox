"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. A review's row, its ending, its pills and its detail, which the operator's
review pages draw and the API's reviews read. The paragraphs below were written for the pages, and describe what those
decisions were made for.

The console's reviews and one review: İncelemeler, its list beside its detail (the design of 2026-11-14,
`Konsol-Incelemeler.dc.html`), the operator's list of an account's reviews, and İnceleme, one review's own page.

İNCELEMELER IS `page`: the title row with the repository control, the period control and "CSV indir"; four figures
(`figures`, the cells the console's pages share with the opening page); and ONE CARD — its first row the tabs Tümü · Kritik
bulgulu · Değişmeden birleşen · Kısmi with their counts, and "PR ara" — over the table of `list_row`s, 25 a page, beside
the chosen review's detail (`detail_card`, `kit.list_detail`). A row is a link to the same page with its id asked (`r=`);
the detail is that row, or the page's first row with none asked. Every control is a link or a GET form, so the list moves
without a script.

A ROW IS THE PULL REQUEST'S OWN TITLE — read live from GitHub by the page and handed in (`github.pull_titles`); without one
the row stands on its number — over its reference in the code face and its tags, then the findings it POSTED on the pull
request by class, one per comment (`posted.by_review`), the CHARGE — never the cost: `dollars` rides on the row and is never
drawn (§3.4) — and the moment. A FINDING'S SENTENCE is read from its comment on GitHub (`github.finding_sentences`) and
stored nowhere; its outcome is one of three words (`outcome_tag`), the one function both console pages draw it with.

THE OPERATOR'S LIST IS `reviews_page` (premium panels S4, Task 13): its chips, its repository select, "PR ara" and its own row
(`admin_reviews.review_line`). It was the console's list too until the design of 2026-11-14 split the two.

İNCELEME (Task 12) IS `detail`: one review as the prototype's `konsol-inceleme` draws it — the way back, the pull
request's title, the meta row with the review's PRODUCT where the prototype names a level (D26), the metrics, the
findings posted on the pull request (no text: none is kept, D2) and the review's details. WHAT DIFFOX FOUND AND KEPT OFF
THE PULL REQUEST IS NOT THE CUSTOMER'S TO READ (2026-11-01), so the console draws two cards and one summary row; the held
cards, the held ones with their text and "PR'a yaz", what was not shown and the details' tally of why (in the console's
three sentences, `hold_words`, D6) are `show_held=True`'s, which the operator's review page asks for. The operator's
review page is this page too, through keywords whose defaults draw the console's (S4, Task 14).

A LEAF: it imports `kit`, `fmt`, `language`, `hold_words`, `products`, `console_home` (the shared figure cells),
`records`' constants and nothing of `ui`, `console` or `panel` (`test_the_review_row.py` holds it); what a page needs from the panel — an ending's
words, whether a finding stood down, a lens's name, the verdict sentence, the sheet's writer — arrives as a value or a
callable (Global Constraints, Imports).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import urllib.parse
from typing import Any, Callable, NamedTuple, Optional

from diffox.comment import badges
from diffox.service import console_home, fmt, hold_words, kit, language, products
from diffox.service.language import tx
from diffox.service.records import HELD_TEXT_DAYS, offered_for_publishing, review_ending, shown_on_pr
from diffox.service.sprite import use


def settled_word(settled: Any) -> str:
    """How a review that ended without being published through the engine reads to a CUSTOMER —
    never the key `records.settle` stored. `already_paid`, `not_allowed` and `timed_out` are the
    operator's vocabulary, and a pill that printed them raw did so in all six languages (task 4
    review, M2).

    The words are the ones the customer already met on GitHub for the same ending: the comment
    surface's "nothing to review", "A newer commit arrived", "This review did not
    finish" and "could not be published"; "paused" as the console already translates it; "account
    not enabled" from the state card's "We enable the account". `moved` and `abandoned` are one word
    for one event a reader sees — a newer commit replaced this one — whether the run had started.
    `already_reviewed` is the release whose one pull request was reviewed at its final head, in the
    words of the page that release carries on GitHub (`g.release_seen`, "Already reviewed").

    EVERY `records.SETTLEMENTS` KEY AND `abandoned`, which `records` writes beside them;
    `test_the_overview_draws_the_gate.py` holds the set. A key no writer knows reads "nothing
    posted" — true of every ending there is — rather than itself. The operator's rows keep the key on the pill's tooltip
    (`ending(…, key_tip=True)`, premium panels S4, Task 13). MOVED HERE FROM `panel` (premium panels S4, Task 9), where the
    console and the operator's records search read it — a leaf may not import `panel`, which binds it under the same name.

    `out_of_money` HAS NO WORD ANY MORE (cleanup 8b of the own-key program): nothing settles a review with it since no work
    waits on a balance, and an older row that carries it reads "nothing posted", as any key no writer knows."""
    words = {
        "paused": tx("paused"),
        "capped": tx("cap reached"),
        "already_paid": tx("could not be published"),
        "empty": tx("nothing to review"),
        "moved": tx("newer commit arrived"),
        "abandoned": tx("newer commit arrived"),
        "not_allowed": tx("account not enabled"),
        "timed_out": tx("did not finish"),
        "already_reviewed": tx("already reviewed"),
        # A REVIEW ON THE ACCOUNT'S OWN ANTHROPIC KEY THAT ANTHROPIC REFUSED (2026-11-25): the key, or its credit — the two
        # endings the pull request's note says in full (`handler._key_refused`).
        "key_refused": tx("Anthropic key not accepted"),
        "key_no_credit": tx("Anthropic credit ran out"),
        # A REVIEW HELD FOR THE ACCOUNT'S OWN KEY (step 6 of the own-key program): the approved ending word.
        "no_key": tx("Anthropic key not added"),
    }
    key = "" if settled is None else str(settled)
    return words[key] if key in words else tx("nothing posted")


#: The settled endings a reader has nothing to act on: the review did not run because it was not needed. Their pill is
#: neutral where every other settled ending wears the attention tone; they stay under the "Stopped" filter, because
#: they did end without running (`records.REVIEW_STATUS_WHERE`).
BENIGN_SETTLEMENTS = ("already_reviewed",)


def settled_tone(settled: Any) -> str:
    """The tone of the pill `settled_word` is drawn in (`kit.TONES`): neutral for a benign ending (`BENIGN_SETTLEMENTS`), the
    attention tone for every other — one answer for the reviews table's row (`ending`) and the console's search."""
    return "" if settled in BENIGN_SETTLEMENTS else "attn"


def ending(r: "ReviewRow", *, key_tip: bool = False) -> str:
    """The pill a review row wears for how it ended, when it did not end as a review (premium panels S2, Task 7; spec
    §6.1): "Sürüyor" while it runs, the settled word in attention ("bakiye bitti", a balance stop) when it ended without
    running — neutral for an ending nobody has to act on (`settled_tone`) — nothing otherwise. THE ONE DECISION OF A
    REVIEW'S ENDING, `records.review_ending`, so the row's pill and the chip that selects it are one reading.

    BOTH PANELS' ROWS WEAR IT (premium panels S4, Task 13; it was `console._row_ending`): the operator's (`admin_reviews`)
    with `key_tip`, the key `records.settle` stored on the pill's tooltip — the operator greps journals by it — and the
    customer's without, who never reads the key."""
    case = review_ending(settled=r.settled, completed=r.completed, partial=r.partial, held=r.held_text,
                         published=r.published)
    if case == "running":
        return kit.pill(tx("Running"))
    if case == "settled":
        return kit.pill(settled_word(r.settled), tone=settled_tone(r.settled), tip=str(r.settled) if key_tip else "")
    return ""


class ReviewRow(NamedTuple):
    """One row of `records.REVIEW_COLUMNS`, by name and in its order. `dollars` is what the review cost us: carried,
    because the select carries it, and never drawn on a customer's page."""
    repo: str
    pr: int
    created_at: dt.datetime
    dollars: Any
    seconds: Any
    completed: bool
    partial: Optional[bool]
    lens_failures: Any
    reaction_up: Optional[int]
    reaction_down: Optional[int]
    settled: Optional[str]
    found: int
    published: int
    usage_lens_failures: Any
    review_id: str
    merged_at: Optional[dt.datetime]
    charged: Any
    price_version: Optional[str]
    blocking_published: int
    held_text: int
    funnel: Optional[dict]
    shown: int
    shown_blocking: int

    @classmethod
    def of(cls, row: tuple) -> "ReviewRow":
        """The row as `records.REVIEW_COLUMNS` selects it. A row of another width is a `TypeError`: a column added to the
        select without its name here would otherwise shift every name after it."""
        return cls(*row)


def partial_pill(label: Optional[str] = None) -> str:
    """The Kısmi pill (COMPONENTS §7 "Table": a pill only where a row differs), its sentence on the tooltip and for a
    screen reader. `label` is the pill's word where a page says it otherwise — İncelemeler's "Kısmi inceleme" — and the
    sentence is the same one."""
    return kit.pill(tx("Partial") if label is None else label, tone="attn", sr=tx("part of the review could not be completed"),
                    tip=tx("Part of the review could not be completed"))


def pr_cell(repo: str, pr: int, title: Optional[str], *, href: Optional[str], partial: bool, pills: str = "") -> str:
    """The PR cell (`proto/index.html`'s `prCell`): "repo · #PR " muted before the pull request's own title, as one
    link to the review's page when it has one; a row GitHub gave no title for stands on its number. The title is
    TEXT — a customer writes it, and it reaches the page escaped. The pills (Kısmi, then `pills`, markup) sit beside
    it on a wide row and leave it on a narrow one, where line 2 carries them."""
    number = f"{kit.e(repo)} · #{int(pr)}"
    inner = (f'<span class="pr-no narrow-hide">{number} </span><span lang="en">{kit.e(title)}</span>' if title
             else number)
    link = f'<a class="pr-link" href="{kit.e(href)}">{inner}</a>' if href else f'<span class="pr-link">{inner}</span>'
    marks = (partial_pill() if partial else "") + pills
    return f'<div class="pr-cell">{link}' + (f'<span class="narrow-hide">{marks}</span>' if marks else "") + "</div>"


#: İncelemeler's chips, in their order: each a `records.REVIEW_STATUS_WHERE` key (`""` is Tümü), so the chips and the
#: predicates they select search one set. The last two are drawn only while they hold a review.
CHIPS = ("", "done", "partial", "running", "stopped")
#: The chips drawn whatever they count.
_ALWAYS = ("", "done", "partial")


def _chip_words() -> dict:
    """Each chip's word, as `tx` literals at the call (the translation tool reads literals only)."""
    return {"": tx("All"), "done": tx("Completed"), "partial": tx("Partial"), "running": tx("Running"),
            "stopped": tx("Stopped")}


def customer_csv(rows: list, sheet: Callable[..., str]) -> str:
    """İncelemeler's sheet for a customer: the operator's export with `found` taken out and `published` counting what
    reached the pull request. `rows` are `console._REVIEW_COLUMNS` rows and `sheet` is `panel.reviews_csv`, handed in because
    this module imports nothing of the panel; it is called with `for_customer=True`, which drops the cost. The engine's
    `published` (`row[12]`) is swapped for `row[21]`, the shown count, before the export draws it, and the `found` column is
    cut by its header name afterwards. The loop that writes the lines is the panel's, not a second one."""
    table = list(csv.reader(io.StringIO(sheet([(*row[:12], row[21], *row[13:]) for row in rows], for_customer=True))))
    found = table[0].index("found")
    out = io.StringIO()
    csv.writer(out).writerows([[cell for at, cell in enumerate(line) if at != found] for line in table])
    return out.getvalue()


def posted(rows: list) -> list:
    """The findings that reached the pull request (`records.shown_on_pr`): the one filter every customer page over a
    review's findings reads, so the route's verdict and `detail`'s cards count one set."""
    return [f for f in rows if shown_on_pr(f.published, f.held_by)]


def titles_foot(titles: Optional[dict]) -> str:
    """The table card's one line when the page's title read failed as a whole (`github.pull_titles` answered `None`):
    every row then stands on its number, and the page says why once. A read that answered for some rows says
    nothing — only those rows stand on their number (spec D1)."""
    if titles is not None:
        return ""
    return kit.card_foot([kit.e(tx("Pull request titles could not be read from GitHub right now."))])


def csv_href(here: str, days: int, repo: str, status: str, q: str = "") -> str:
    """The reviews CSV under the list's own filters and search — ONE href, so the button cannot export a set the table does
    not show (`records.reviews_where` reads the same four). Both panels' lists draw it (moved from the console's route in
    premium panels S4, Task 13)."""
    return (f"{here}/reviews.csv?days={days}"
            + (f"&repo={urllib.parse.quote(repo, safe='')}" if repo else "")
            + (f"&status={status}" if status else "")
            + (f"&q={urllib.parse.quote(q, safe='')}" if q else ""))


def reviews_page(*, here: str, days: int, rows: list, titles: Optional[dict], ending: Callable[[ReviewRow], str],
                 total: int, page_no: int, pages: int, counts: dict, status: str, repo: str, repos: list, q: str,
                 csv_href: str, now: dt.datetime, page_size: int, route: str, back: Optional[tuple[str, str]],
                 row: Callable[..., str], head: list, cols: list, notice: str = "") -> str:
    """THE OPERATOR'S LIST OF AN ACCOUNT'S REVIEWS (`admin_reviews.page`; premium panels S4, Task 13, map-customer-a D6), from
    what the route read: `rows` this page's `ReviewRow`s, `titles` the live read (`None` when it failed), `ending` the pill a
    running or stopped review wears (computed where the panel's words are), `total` the rows under every filter, `counts`
    each chip's count under the window, the repository and the search (`""` is Tümü), `repos` the select's options and
    `notice` the page's one notice, if any (`kit.notice`); `route` the page's `data-route`, `back` the title row's way back
    (`(label, href)`), `row` the row builder (`admin_reviews.review_line`) and `head`/`cols` the table's header and colgroup.
    (Ödeme's ledger day narrowed it to the reviews charged on one UTC day, until nothing was charged: cleanup 8d.)

    IT WAS THE CONSOLE'S İNCELEMELER TOO, through keywords whose defaults drew the console's, until the design of 2026-11-14
    gave the console a page of its own (`page`, below: four figures, a card of tabs over the table, the list beside its
    detail). The two panels' lists split there, each half plain: this one keeps every chip, select and row the operator
    reads, and asks for every keyword it used to default."""
    build = row

    def href(**change) -> str:
        now_ = {"status": status, "repo": repo, "q": q, "days": days, "page": None, **change}
        parts = [("tab", "reviews"), ("days", str(now_["days"]))]
        parts += [(k, str(now_[k])) for k in ("status", "repo", "q") if now_[k]]
        if now_["page"] and int(now_["page"]) > 1:
            parts.append(("page", str(int(now_["page"]))))
        return f"{here}?{urllib.parse.urlencode(parts, quote_via=urllib.parse.quote)}"

    words = _chip_words()
    chips = kit.chips([(words[key], href(status=key), status == key, counts[key]) for key in CHIPS
                       if key in _ALWAYS or counts[key] > 0 or status == key], label=tx("Result"))
    kept = {k: v for k, v in (("tab", "reviews"), ("days", str(days)), ("status", status), ("repo", repo), ("q", q)) if v}
    select = kit.select_get("repo", [("", tx("All repositories"))] + [(r, r) for r in repos], repo,
                            label=tx("Repository"), keep={k: v for k, v in kept.items() if k != "repo"})
    search = kit.search_get("q", q, placeholder=tx("Search pull requests"), label=tx("Search pull requests"),
                            keep={k: v for k, v in kept.items() if k != "q"})
    toolbar = f'<div class="toolbar">{chips}{select}{search}</div>'

    if q:
        empty = kit.empty(tx("No review matches this search."), icon="search",
                          action=f'<a class="btn btn-secondary" href="{kit.e(href(q=""))}">{kit.e(tx("Clear the search"))}</a>')
    elif status or repo:
        empty = kit.empty(tx("No review matches this selection."), icon="inbox",
                          action=f'<a class="btn btn-secondary" href="{kit.e(href(status="", repo=""))}">'
                                 f'{kit.e(tx("Clear the filters"))}</a>')
    else:
        empty = kit.empty(tx("Nothing in this window."), icon="inbox")
    lines = [build(r, href=f"{here}/r/{r.review_id}",
                   title=(titles or {}).get((r.repo, int(r.pr))), now=now, ending=ending(r)) for r in rows]
    table = kit.table(head, lines, caption=tx("Reviews, newest first"), cols=list(cols), empty=empty)
    pager = ""
    if total:
        first = (page_no - 1) * page_size + 1
        pager = kit.pager(first, first + len(rows) - 1, total,
                          prev=href(page=page_no - 1) if page_no > 1 else None,
                          next=href(page=page_no + 1) if page_no < pages else None)
    card = kit.card(table + (titles_foot(titles) if rows else "") + pager, kind="tbl")

    csv = (f'<a class="btn btn-secondary desk-only" href="{kit.e(csv_href)}">{use("download", size=16)}'
           f'{kit.e(tx("Download CSV"))}</a>')
    lede = tx("Reviews in the last {days} days, newest first.", days=days)
    title = kit.title_row(kit.h1(language.t("nav.reviews")), lede=lede, back=back,
                          actions=kit.period(lambda n: href(days=n), days) + csv)
    return kit.page(route, title + notice + f'<div class="inc-list">{toolbar}{card}</div>' + kit.row_links())


# --- İncelemeler, the console's list beside its detail (the design of 2026-11-14, `Konsol-Incelemeler.dc.html`) -----------

#: The page's tabs, in their order, each a `status` `records.reviews_where` answers (`""` is Tümü): a review with a critical
#: finding posted and one with a finding whose lines merged unchanged (`records.REVIEW_FINDING_WHERE`), and a partial one
#: (`records.REVIEW_STATUS_WHERE`). Every older `status` keeps answering by its address — `done`, `running`, `stopped` —
#: and lights no tab.
TABS = ("", "critical", "unchanged", "partial")
#: The table's columns (`kit.COL_WIDTHS`): the pull request takes the rest, then Bulgular and Zaman. (An Ücret column stood
#: before Zaman for an account without a key of its own, until nothing was charged: cleanup 8d of the own-key program.)
LIST_COLUMNS = ("", "152px", "120px")


def _tab_words() -> dict:
    return {"": tx("All"), "critical": tx("With a critical finding"), "unchanged": tx("With a finding merged unchanged"),
            "partial": tx("Partial")}


def _outcome_words() -> dict:
    """Each outcome of a posted finding (`posted.OUTCOMES`) in ONE word for one fact (design decision 9), and its tag's tone:
    the lines merged unchanged is the one that wants a look (attention), changed before the merge the calm green, and an
    open pull request neutral."""
    return {"unchanged": (tx("Merged unchanged"), "attn"), "changed": (tx("Fixed before the merge"), "ok"),
            "open": (tx("PR open"), "")}


def outcome_tag(key: Optional[str]) -> str:
    """A posted finding's outcome as its tag — the ONE FUNCTION both İncelemeler and Bulgular draw it with — or `""` for a
    finding that has none: an outcome this table has no word for draws no tag."""
    words = _outcome_words()
    if key not in words:
        return ""
    word, tone = words[key]
    return kit.pill(word, tone=tone)


def ending_tag(r: ReviewRow) -> str:
    """The tag a review that is NOT a finished review wears on the console (the design's decision 4): "İnceleniyor" while it
    runs, and for one that ended without running the product's own word for how (`settled_word`, in `settled_tone`) — "bakiye
    bitti" says more than one flat word, and `timed_out`, the one that is a failure, says "tamamlanamadı". `""` for a review
    that finished. The case is `records.review_ending`'s, the one decision of a review's ending."""
    case = review_ending(settled=r.settled, completed=r.completed, partial=r.partial, held=r.held_text,
                         published=r.published)
    if case == "running":
        return kit.pill(tx("Being reviewed"), tone="info")
    if case == "settled":
        return kit.pill(settled_word(r.settled), tone=settled_tone(r.settled))
    return ""


def ref(repo: str, pr: int) -> str:
    """A pull request as the console's lists name it in the code face: the repository's own name and the number
    (`api#2041`) — an installation is one account, so its owner is the page's."""
    return f"{str(repo).rsplit('/', 1)[-1]}#{int(pr)}"


def class_cell(r: ReviewRow, found: Any) -> str:
    """Bulgular's cell of a review's row: its posted findings by class, each a dot and a count (`console_home.class_dots`,
    as the figures draw them); a finished review that posted none says so in muted words, and one that did not finish has
    nothing to count yet."""
    if not r.completed:
        return '<span class="rv-none">—</span>'
    if not int(found.shown):
        return f'<span class="rv-none">{kit.e(tx("No findings"))}</span>'
    said = console_home.class_dots(found.classes)
    return said or f'<span class="rv-none">{kit.e(fmt.number(found.shown))}</span>'


def list_row(r: ReviewRow, found: Any, *, href: str, title: Optional[str], now: dt.datetime, chosen: bool) -> str:
    """One review of İncelemeler's table: the pull request's title (read live and handed in; without one the row stands on
    its number), under it its reference in the code face and the row's tags — Kısmi inceleme, Değişmeden birleşti in the
    attention tone when a finding of this review merged unchanged, and the tag of a review that did not finish
    (`ending_tag`) — then its posted findings by class (`class_cell`) and the moment. THE ROW IS A LINK to the
    same page with its id asked (`href`), and the row on the detail is `aria-current`. `found` is the review's
    `posted.ReviewFound`: one per comment, as its detail lists them."""
    tags = (partial_pill(tx("Partial review")) if r.partial else "")
    tags += outcome_tag("unchanged") if int(found.unchanged) else ""
    tags += ending_tag(r)
    head = (f'<span class="rv-t" lang="en">{kit.e(title)}</span>' if title
            else f'<span class="rv-t">{kit.e(r.repo)} · #{int(r.pr)}</span>')
    line2 = f'<span class="rv-m"><span class="code-ref">{kit.e(ref(r.repo, r.pr))}</span>{tags}</span>'
    current = ' aria-current="true"' if chosen else ""
    return (f'<tr data-href="{kit.e(href)}"><td class="rv-pr"><a class="rv-link" href="{kit.e(href)}"{current}>{head}'
            f'{line2}</a></td><td class="rv-f">{class_cell(r, found)}</td>'
            f'<td class="num rv-when">{fmt.moment(r.created_at, now=now)}</td></tr>')


def _list_head() -> list:
    return [(tx("Pull request"), ""), (tx("Findings"), ""), (tx("Time"), "num")]


class Chosen(NamedTuple):
    """The review the detail draws (`page`): its row, its head commit, its posted findings one per comment
    (`posted.of_review`), their sentences as GitHub said them on this request (`{comment_id: sentence}`, `None` when the
    read failed as a whole), and whether the address asked for it (`r=`) or it is the page's first row."""
    row: ReviewRow
    sha: str
    findings: list
    sentences: Optional[dict]
    asked: bool


def _finding_card(f: Any, *, pr_url: str, sentence: Optional[str], word: Callable[[Any], str]) -> str:
    """One posted finding of the detail: its sentence (read from GitHub, never stored) — or, where there is none to read,
    its file and line as its first line — then its file and line in the code face with "Yorum ↗" to its comment, then its
    class as a dot and a word, its category, its outcome's tag (`outcome_tag`) and its 👍 where a scan read one."""
    place = kit.where(f.file, f.line, f.end)
    loc = f'<span class="code-ref rv-loc">{kit.e(place)}</span>'
    first = (f'<p class="rv-fd-x" lang="en">{kit.prose(sentence)}</p>' if sentence
             else f'<p class="rv-fd-x">{loc}</p>')
    comment = ""
    if f.comment_id:
        comment = (f'<a class="link rv-go" href="{kit.e(pr_url)}#discussion_r{int(f.comment_id)}" target="_blank" '
                   f'rel="noopener">{kit.e(tx("Comment"))}{use("arrow-up-right", size=14)}'
                   f'<span class="sr">{kit.e(tx(" (opens in a new tab)"))}</span></a>')
    line2 = f'<div class="rv-fd-h">{loc if sentence else ""}{comment}</div>' if sentence or comment else ""
    cls = badges.severity_word(f.severity)
    sev = (f'<span class="rv-sev"><i class="hm-dot {kit.SEVERITY_TONE[cls]}" aria-hidden="true"></i>'
           f'{kit.e(kit.class_word(cls))}</span>' if cls else "")
    category = word(f.lens)
    cat = f'<span class="rv-cat">{kit.e(category)}</span>' if category and category != "—" else ""
    thumb = ""
    if f.up is not None:
        thumb = (f'<span class="rv-thumb">{use("thumbs-up", size=14)}<span aria-hidden="true">{kit.e(fmt.number(f.up))}'
                 f'</span><span class="sr">{kit.e(tx("{n} positive reactions", n=fmt.number(f.up)))}</span></span>')
    return (f'<div class="rv-fd">{first}{line2}<div class="rv-fd-h">{sev}{cat}{outcome_tag(f.outcome)}{thumb}</div>'
            f'</div>')


def detail_card(chosen: Chosen, *, here: str, title: Optional[str], now: dt.datetime,
                word: Callable[[Any], str]) -> str:
    """The chosen review's card, beside the list: its reference in the code face, its tag where it did not finish as a
    review (`ending_tag`), "PR'ı GitHub'da aç ↗"; the title; Zaman and Commit; two small figures — PR'a yazılan (one per
    comment) and Olumlu tepki (the 👍 on them, "—" where no reaction scan reached any, never 0) — then "PR'a yazılan
    bulgular", each finding a `_finding_card`. A review that posted nothing says so in the product's words, a partial one
    keeps its sentence as a quiet note, and the last line leads to the review's own page, where how it ran is told. (A
    third figure, Ücret, stood for an account without a key of its own until nothing was charged: cleanup 8d.)"""
    r, findings = chosen.row, chosen.findings
    pr_url = f"https://github.com/{r.repo}/pull/{int(r.pr)}"
    opens = (f'<a class="link rv-go" href="{kit.e(pr_url)}" target="_blank" rel="noopener">'
             f'{kit.e(tx("Open the pull request on GitHub"))}{use("arrow-up-right", size=14)}'
             f'<span class="sr">{kit.e(tx(" (opens in a new tab)"))}</span></a>')
    bar = (f'<div class="rv-d-bar"><span class="code-ref">{kit.e(ref(r.repo, r.pr))}</span>{ending_tag(r)}{opens}</div>')
    heading = (f'<h2 class="rv-d-t" lang="en">{kit.e(title)}</h2>' if title
               else f'<h2 class="rv-d-t">{kit.e(r.repo)} · #{int(r.pr)}</h2>')
    facts = (f'<dl class="rv-d-meta"><div><dt>{kit.e(tx("Time"))}</dt><dd>{fmt.moment(r.created_at, now=now)}</dd></div>'
             + (f'<div><dt>{kit.e(tx("Commit"))}</dt><dd class="code-ref">{kit.e(chosen.sha[:7])}</dd></div>'
                if chosen.sha else "") + "</dl>")
    ups = [int(f.up) for f in findings if f.up is not None]
    stats = (f'<div class="rv-d-stats rv-d-two"><div><small>{kit.e(tx("Posted on the pull request"))}</small>'
             f'<b>{kit.e(fmt.number(len(findings)))}</b></div>'
             f'<div><small>{kit.e(tx("Positive reactions"))}</small><b>{kit.e(fmt.number(sum(ups)) if ups else "—")}</b>'
             + ("" if ups else f'<span class="sr">{kit.e(tx("no reaction read yet"))}</span>') + "</div>"
             + "</div>")
    sentences = chosen.sentences or {}
    if findings:
        body = (f'<h3 class="rv-d-sub">{kit.e(tx("Findings posted on the pull request"))}</h3>'
                + "".join(_finding_card(f, pr_url=pr_url, word=word,
                                        sentence=sentences[f.comment_id] if f.comment_id in sentences else None)
                          for f in findings))
        if chosen.sentences is None:
            body += f'<p class="rv-d-quiet">{kit.e(tx("The findings' sentences could not be read from GitHub right now."))}</p>'
    elif not r.completed and not r.settled:
        body = f'<p class="rv-d-none">{kit.e(tx("The review is running. Its findings show here and on the pull request when it ends."))}</p>'
    else:
        body = f'<p class="rv-d-none">{kit.e(tx("No finding from this review was posted on the pull request."))}</p>'
    note = (f'<p class="rv-d-note">{use("triangle-alert", size=16)}<span>'
            f'{kit.e(tx("Part of the review could not be completed"))}</span></p>' if r.partial else "")
    more = (f'<div class="rv-d-foot">{kit.link(tx("The review in detail"), f"{here}/r/{r.review_id}", arrow=True)}</div>')
    return (f'<div class="card rv-d"><div class="rv-d-head">{bar}{heading}{facts}</div>{stats}{body}{note}{more}</div>')


def figures(*, days: int, reviewed: int, reviewed_before: Optional[int], tally: Any) -> str:
    """The three figures, each under the title row's repository and period: İncelenen pull request with its change from the
    window before, PR'a yazılan bulgu with its classes and Birleşmeden düzeltilen bulgu — the cells every console page that
    draws them shares (`console_home`), the last two one per comment (`tally`, a `posted.Tally`). (A fourth, İnceleme
    başına, the average charge of a review, stood for an account without a key of its own until nothing was charged:
    cleanup 8d of the own-key program.)"""
    return kit.metrics([console_home.reviewed_cell(reviewed, reviewed_before, days),
                        console_home.posted_cell(tally.classes[""], tally.classes),
                        console_home.fixed_cell(tally.fixed)])


def page(*, here: str, days: int, rows: list, found: dict, titles: Optional[dict], total: int, page_no: int, pages: int,
         counts: dict, status: str, repo: str, repos: list, q: str, csv_href: str, now: dt.datetime, page_size: int,
         figures: str, chosen: Optional[Chosen], word: Callable[[Any], str], notice: str = "") -> str:
    """İncelemeler (the design of 2026-11-14, `Konsol-Incelemeler.dc.html`), from what the route read: the title row with the
    repository control, the period control and "CSV indir" (`csv_href`, which exports exactly what the table shows); the
    four figures (`figures`, markup the route built from the shared cells); and ONE CARD — its first row the tabs with their
    counts (`counts`, each what choosing it would list) and "PR ara", then the table of `rows` (`list_row`) under the
    numbered pager — beside the chosen review's detail (`detail_card`), a list beside its detail (`kit.list_detail`).

    `found` is `{review_id: posted.ReviewFound}` for the page's rows, `titles` the live read of their titles (`None` when it
    failed, which the card's foot says once), `chosen` the review the detail draws (`None` with no row to draw) and `word` a
    finding's category in the page's words. Every control is a link or a GET
    form and keeps the page's other filters; a new filter drops the page number and the row asked for.

    NO COLUMN OR FIGURE SAYS A CHARGE (cleanup 8d of the own-key program): nothing is charged. (Ödeme's ledger day, which
    narrowed the list to the reviews charged on one UTC day, left with it.)"""
    def href(**change) -> str:
        now_ = {"status": status, "repo": repo, "q": q, "days": days, "page": page_no, "r": None, **change}
        parts = [("tab", "reviews"), ("days", str(now_["days"]))]
        parts += [(k, str(now_[k])) for k in ("status", "repo", "q") if now_[k]]
        if now_["page"] and int(now_["page"]) > 1:
            parts.append(("page", str(int(now_["page"]))))
        if now_["r"]:
            parts.append(("r", str(now_["r"])))
        return f"{here}?{urllib.parse.urlencode(parts, quote_via=urllib.parse.quote)}"

    words = _tab_words()
    tabs = kit.tabs([(words[key], href(status=key, page=None), status == key, counts[key] if key in counts else 0)
                     for key in TABS], label=tx("Filter the reviews"))
    kept = {k: v for k, v in (("tab", "reviews"), ("days", str(days)), ("status", status), ("repo", repo), ("q", q)) if v}
    search = kit.search_get("q", q, placeholder=tx("Search pull requests"), label=tx("Search pull requests"),
                            keep={k: v for k, v in kept.items() if k != "q"})
    if q:
        empty = kit.empty(tx("No review matches this search."), icon="search",
                          action=f'<a class="btn btn-secondary" href="{kit.e(href(q="", page=None))}">'
                                 f'{kit.e(tx("Clear the search"))}</a>')
    elif status or repo:
        empty = kit.empty(tx("No review matches this selection."), icon="inbox",
                          action=f'<a class="btn btn-secondary" href="{kit.e(href(status="", repo="", page=None))}">'
                                 f'{kit.e(tx("Clear the filters"))}</a>')
    else:
        empty = kit.empty(tx("Nothing in this window."), icon="inbox")
    picked = chosen.row.review_id if chosen is not None else None
    lines = [list_row(r, found[r.review_id], href=href(r=r.review_id), title=(titles or {}).get((r.repo, int(r.pr))),
                      now=now, chosen=r.review_id == picked) for r in rows]
    table = kit.table(_list_head(), lines, caption=tx("Reviews, newest first"),
                      cols=list(LIST_COLUMNS), empty=empty, table_class="rv-tbl")
    pager = ""
    if total:
        first = (page_no - 1) * page_size + 1
        pager = kit.pager(first, first + len(rows) - 1, total,
                          prev=href(page=page_no - 1) if page_no > 1 else None,
                          next=href(page=page_no + 1) if page_no < pages else None)
    card = kit.card(table + (titles_foot(titles) if rows else "") + pager, head=kit.card_tools(tabs, search), kind="tbl")
    if chosen is not None:
        title = (titles or {}).get((chosen.row.repo, int(chosen.row.pr)))
        main = kit.list_detail(card, detail_card(chosen, here=here, title=title, now=now, word=word),
                               asked=chosen.asked, back=href(), label=tx("The chosen review"))
    else:
        main = card

    select = kit.select_get("repo", [("", tx("All repositories"))] + [(name, name) for name in repos], repo,
                            label=tx("Repository"), keep={k: v for k, v in kept.items() if k != "repo"})
    period = kit.period(lambda n: href(days=n, page=None), days)
    csv = (f'<a class="btn btn-secondary desk-only" href="{kit.e(csv_href)}">{use("download", size=16)}'
           f'{kit.e(tx("Download CSV"))}</a>')
    title_row = kit.title_row(kit.h1(language.t("nav.reviews")), actions=select + period + csv)
    return kit.page("konsol-incelemeler", title_row + notice + figures + main + kit.row_links())


# --- İnceleme, one review (S2, Task 12) -----------------------------------------------------------------------------

def _merge_said() -> dict:
    """What the merge check found, in today's words, and the pill's tone: one table for the posted
    finding's pill and the operator's line under a held one (`merge_word`)."""
    return {"changed": (tx("changed"), "ok"), "unchanged": (tx("unchanged"), ""), "file_gone": (tx("file gone"), ""),
            "unreadable": (tx("unreadable"), "")}


def merge_word(verdict: Any) -> str:
    """What the merge check found for a finding, in words — `""` for no verdict, or one this table does not know."""
    said = _merge_said()
    return said[verdict][0] if verdict is not None and verdict in said else ""


#: What the merge check found for a posted finding, as its pill.
def _at_merge(verdict: Any) -> str:
    said = _merge_said()
    if verdict is None or verdict not in said:
        return ""
    word, tone = said[verdict]
    return kit.pill(word, tone=tone)


def _sum_row(label: str, value: str, *, why: bool = False) -> str:
    """One row of the review's summary; a reason's row (`why`) is drawn exactly so, which the tests read."""
    return f'<div class="sum-row{" why" if why else ""}"><span>{kit.e(label)}</span><b>{kit.e(value)}</b></div>'


def not_shown(rows: list) -> list[tuple[Any, Any]]:
    """`(held_by, severity)` of every finding of `rows` that did not reach the pull request (`records.shown_on_pr`
    says no: unpublished, or published and marked afterwards -- `declined`, `quiet:<agent>`, `stood_down`), in their
    order: THE POPULATION every tally of why counts, the details' summary here and the operator's "Gösterilmeyen"
    (premium panels S4, Task 14), so the two cannot count two sets. The mark IS the reason, so it is handed on as it
    is."""
    return [(f.held_by, f.severity) for f in rows if not shown_on_pr(f.published, f.held_by)]


def detail(*, review: Any, rows: list, title: Optional[str], here: str, now: dt.datetime, manager: bool = False,
           publish: Optional[Callable[[int], str]] = None, details: list, advice: str, notice: str,
           ending: str, duration: str, word: Callable[[Any], str], verdict: str,
           reader_note: str = "", nothing_found: str, show_held: bool = False, route: str = "konsol-inceleme",
           back: Optional[tuple[str, str]] = None, reason: Callable[[Any, Any], str] = hold_words.reason,
           tally: Callable[[list], list[tuple[str, int]]] = hold_words.tally,
           extra: str = "", empty_action: Optional[str] = None,
           status_tip: str = "", meta_more: tuple = (), facts: Optional[Callable[[Any], str]] = None,
           severity_tip: Optional[Callable[[Any], str]] = None, held_info: bool = True) -> str:
    """İnceleme (`proto/pages/konsol-inceleme.html`) from what the route read: `review` a `records.review_for` row,
    `rows` its findings by name (`panel._finding`), `title` the pull request's own title read live (`None` when GitHub
    gave none), `details` the measurements the
    record carries as `(label, value markup)` and `advice` the one sentence under them, `notice` the page's one
    notice, `ending` the review's state in words (Durum), `duration` how long it took in words (`""` unmeasured),
    `word` a lens's name, `verdict` the posted findings' sentence (markup), `publish(seq)`
    a held finding's form for a manager, `reader_note` what anyone else reads in its place, and `nothing_found` what a
    completed review that posted nothing says, in its own words.

    THE HELD HALF IS THE OPERATOR'S TO ASK FOR (`show_held`, off by default; 2026-11-01). A customer is told what was
    posted on the pull request and nothing of what diffox found and kept off it, so the console's route passes only
    the rows `records.shown_on_pr` selects, hands no `manager`, `publish` or `reader_note`, and leaves `show_held` off:
    the card is Posted, the sections the posted one, the summary's one row Posted. The operator's review
    page draws these same parts with `show_held=True`, and that output is what this function drew before. With it off
    the rows are filtered HERE (`posted`), and only here: the route hands every finding and builds its verdict from the
    same `posted(rows)`, so the filter has one owner and the gate and the value it selects search one set. A manager's
    form is `publish`'s, which `show_held` with `manager` therefore refuses to go without.

    THE OPERATOR'S REVIEW PAGE IS THIS PAGE (premium panels S4, Task 14; map-customer-a D8), through keywords whose
    defaults draw the console's exactly: `route` the page's `data-route`; `back` the title row's way back (`(label, href)`);
    `reason` a not-shown finding's words and `tally` the summary's count of them (`hold_words`' three sentences, or the
    operator's one row a reason) — both read only under `show_held`; `extra` markup drawn after the lists, before the details;
    `empty_action` the held card's way on when none is left (`None` is a link to Bulgular, `""` none); `status_tip` a
    tooltip on Durum (the key a settled review stored); `meta_more` more `(term, value markup)` pairs at the meta row's end;
    `facts` a finding's second muted line (markup, `kit.finding(sub=…)`) and `severity_tip` the tooltip on its class's pill,
    on every row — `None` draws neither; `held_info` the (i) beside "Bekletilen bulgular", whose sentence speaks to the
    customer. NO CARD SAYS A CHARGE (cleanup 8d of the own-key program): the console's Ücret and the operator's Tahsil
    edilen left with the charge."""
    if show_held and manager and publish is None:
        raise TypeError("detail(show_held=True, manager=True) needs publish: the manager's form for a held finding")
    if not show_held:
        rows = posted(rows)
    rid, repo, pr, sha, created = review[0], str(review[1]), int(review[2]), str(review[3] or ""), review[4]
    completed, comment_id, up, down = bool(review[7]), review[10], review[11], review[12]
    price_version = review[17] if len(review) > 17 else None
    pr_url = f"https://github.com/{repo}/pull/{pr}"
    number = f"{repo} · #{pr}"
    heading = kit.h1(title, lang="en") if title else kit.h1(number)
    # THE META ROW CARRIES THE REPOSITORY AND THE NUMBER under a title (the prototype's first pairs); a heading that
    # already IS the number does not say it again. A duration nothing measured is left out, never dashed.
    pairs = [(tx("Repository"), kit.e(repo)), (tx("PR"), kit.e(f"#{pr}"))] if title else []
    pairs += [(tx("Time"), fmt.moment(created, now=now))] + ([(tx("Took"), kit.e(duration))] if duration else [])
    state = (f'<span tabindex="0" data-tip="{kit.e(status_tip)}">{kit.e(ending)}</span>' if status_tip
             else kit.e(ending))
    pairs += [(tx("Commit"), kit.e(sha[:7])), (tx("Product"), kit.e(products.review_product(price_version))),
              (tx("Status"), state)] + list(meta_more)
    meta = kit.meta(pairs)
    opens = (f'<a class="btn btn-secondary" href="{kit.e(pr_url)}" target="_blank" rel="noopener">'
             f'{kit.e(tx("Open the pull request on GitHub"))}{use("arrow-up-right", size=16)}'
             f'<span class="sr">{kit.e(tx(" (opens in a new tab)"))}</span></a>')
    top = kit.title_row(heading, back=back if back is not None else (language.t("nav.reviews"), f"{here}?tab=reviews"),
                        actions=opens, meta=meta)

    def second_line(f: Any) -> str:
        return facts(f) if facts is not None else ""

    def pill_tip(f: Any) -> str:
        return severity_tip(f) if severity_tip is not None else ""

    shown = posted(rows)
    # THE HELD HALF IS COMPUTED ONLY WHEN IT IS ASKED FOR: the customer's page has no use for what it would not draw.
    held: list = []
    waiting: list = []
    bare: list = []
    offered: list = []
    if show_held:
        held = [f for f in rows if not shown_on_pr(f.published, f.held_by)]
        waiting = [f for f in held if not f.published and f.has_text]
        bare = [f for f in held if f not in waiting]
        offered = [f for f in waiting if offered_for_publishing(f.held_by)]
    if not completed and not rows:
        # A REVIEW THAT DID NOT COMPLETE COUNTED NOTHING: one card in its ending's words, no figure nobody took (§6.1).
        body = kit.card(kit.empty(ending, icon="inbox"))
        return kit.page(route, top + notice + body + extra + _details(rid, details, advice, rows, shown, offered,
                                                                      tally, show_held=show_held))

    ups = [int(f.up) for f in shown if f.up is not None]
    posted_card = kit.metric(tx("Posted on the pull request"), fmt.number(len(shown)),
                             (tx("{n} positive reactions", n=fmt.number(sum(ups))) if ups else tx("no reaction yet"))
                             if shown else "")
    if show_held:
        classes = [badges.severity_word(f.severity) for f in rows]
        until = language.until_day(created + dt.timedelta(days=HELD_TEXT_DAYS))
        held_sub = (tx("all posted") if not held else
                    tx("can be posted on the pull request until {date}", date=until) if offered else
                    hold_words.words()[2] if waiting else tx("text no longer kept"))
        cards = [kit.metric(tx("Proposed"), fmt.number(len(rows)),
                            kit.class_counts(*(classes.count(w) for w in
                                               (badges.BLOCKING, badges.MINOR, badges.SUGGESTION)))),
                 posted_card, kit.metric(tx("Held"), fmt.number(len(held)), held_sub)]
    else:
        cards = [posted_card]

    def posted_row(f: Any) -> str:
        acts = _at_merge(f.at_merge)
        if f.up is not None:
            acts += (f'<span class="react">{use("thumbs-up", size=16)}<span aria-hidden="true">{kit.e(fmt.number(f.up))}'
                     f'</span><span class="sr">{kit.e(tx("{n} positive reactions", n=fmt.number(f.up)))}</span></span>')
        if f.comment_id:
            see = tx("See the comment on GitHub")
            acts += (f'<a class="ib" href="{kit.e(pr_url)}#discussion_r{int(f.comment_id)}" target="_blank" '
                     f'rel="noopener" aria-label="{kit.e(see + tx(" (opens in a new tab)"))}" data-tip="{kit.e(see)}">'
                     f'{use("arrow-up-right", size=16)}</a>')
        return kit.finding(severity=f.severity, category=word(f.lens), path=kit.where(f.file, f.line, f.end), text=None, act=acts,
                           anchor=f"f-{int(f.seq)}" if f.seq is not None else "", sub=second_line(f),
                           severity_tip=pill_tip(f))

    sections = ""
    if shown:
        foot = [verdict]
        if up is not None and down is not None:
            foot.append(kit.e(tx("{up} 👍 {down} 👎 on the summary", up=int(up), down=int(down))))
        if comment_id:
            foot.append(kit.link(tx("Summary on GitHub"), f"{pr_url}#issuecomment-{int(comment_id)}", external=True))
        sections += kit.section(tx("Findings posted on the pull request"), kit.card(
            "".join(posted_row(f) for f in shown), foot=kit.card_foot(foot), kind="list"), id="ind-h-written")

    def held_row(f: Any) -> str:
        extra = ""
        if f.scenario:
            extra += f'<p><b>{kit.e(tx("What goes wrong"))}</b> {kit.prose(f.scenario)}</p>'
        if f.fix:
            extra += f'<p><b>{kit.e(tx("The fix it offered"))}</b> {kit.prose(f.fix)}</p>'
        act = ""
        if offered_for_publishing(f.held_by) and f.seq is not None:
            act = (publish(int(f.seq)) if manager else
                   f'<span class="act-note">{kit.e(reader_note)}</span>' if reader_note else "")
        return kit.finding(severity=f.severity, category=word(f.lens), path=kit.where(f.file, f.line, f.end), text=f.claim,
                           sr=reason(f.held_by, f.severity), extra=extra, act=act,
                           anchor=f"f-{int(f.seq)}" if f.seq is not None else "", sub=second_line(f),
                           severity_tip=pill_tip(f))

    if show_held:
        on = (empty_action if empty_action is not None else
              f'<a class="btn btn-secondary" href="{kit.e(here)}?tab=findings">{kit.e(tx("Go to findings"))}</a>')
        held_body = ("".join(held_row(f) for f in waiting) if waiting else
                     kit.empty(tx("No held finding is left in this review."), icon="inbox", action=on))
        sections += kit.section(tx("Held findings"), kit.card(held_body, kind="list"), id="ind-h-held", info=(
            tx("These findings were not posted; their text is kept {days} days and you can post any of them.",
               days=HELD_TEXT_DAYS), tx("What are held findings?")) if held_info else None)
        if bare:
            def bare_row(f: Any) -> str:
                why = reason(f.held_by, f.severity)
                return kit.finding(severity=f.severity, category=word(f.lens), path=kit.where(f.file, f.line, f.end), text=None,
                                   extra=f"<p>{kit.e(why)}</p>", anchor=f"f-{int(f.seq)}" if f.seq is not None else "",
                                   sub=second_line(f), severity_tip=pill_tip(f))
            sections += kit.section(tx("Proposals that were not shown"), kit.card(
                "".join(bare_row(f) for f in bare), kind="list"), id="ind-h-bare")
    if not rows:
        # A REVIEW THAT RAN AND PROPOSED NOTHING (for the customer: POSTED nothing, `nothing_found` in the route's words)
        # counts its zeros, and says so in its own words where the lists would be.
        sections = kit.card(kit.empty(nothing_found, icon="inbox"))
    body = kit.metrics(cards) + sections
    return kit.page(route, top + notice + body + extra + _details(rid, details, advice, rows, shown, offered,
                                                                  tally, show_held=show_held))


def _details(rid: Any, details: list, advice: str, rows: list, shown: list, offered: list,
             tally: Callable[[list], list[tuple[str, int]]], *, show_held: bool) -> str:
    """İnceleme ayrıntıları (§6.1): how the review ran, the measurements its record carries (`details`), then its
    summary — for the customer the one row Posted; for the operator (`show_held`) proposed, posted, held and, under it,
    why (`tally`: `hold_words.tally`'s three sentences, or the operator's one row a reason, which adds up to it), how many
    still keep their text to post — and the review's id, which a reader quotes."""
    lines = "".join(f'<div class="sum-row"><span>{kit.e(label)}</span><b>{value}</b></div>' for label, value in details)
    summary = _sum_row(tx("Posted on the pull request"), fmt.number(len(shown)))
    if show_held:
        held = not_shown(rows)
        # WHY SITS UNDER WHAT WAS HELD, and adds up to it: the reasons' rows follow the held count, never the posted one.
        summary = (_sum_row(tx("Proposed"), fmt.number(len(rows)))
                   + summary
                   + _sum_row(tx("Held"), fmt.number(len(held)))
                   + "".join(_sum_row(w, fmt.number(n), why=True) for w, n in tally(held))
                   + _sum_row(tx("Can be posted"), fmt.number(len(offered))))
    hint = f'<p class="sum-hint">{kit.e(advice)}</p>' if advice else ""
    rid_line = f'<p class="sum-id">{kit.e(tx("Review ID"))} <span>{kit.e(rid)}</span></p>'
    return kit.section(tx("Review details"), kit.card(f'<div class="sum">{lines}{summary}</div>{hint}{rid_line}'),
                       id="ind-h-details")
