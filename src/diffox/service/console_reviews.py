"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. A review's row, its ending and its pills, which the operator's list of reviews
draws and the API's reviews read. The paragraphs below were written for the pages, and describe what those decisions were
made for.

The console's reviews and one review: İncelemeler, its list beside its detail (the design of 2026-11-14,
`Konsol-Incelemeler.dc.html`), and the operator's list of an account's reviews.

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

ONE REVIEW'S OWN PAGE IS THE OPERATOR'S ALONE (`admin_reviews.review_page`), and it shows no finding.

A LEAF: it imports `kit`, `fmt`, `language`, `console_home` (the shared figure cells),
`records`' constants and nothing of `ui`, `console` or `panel` (`test_the_review_row.py` holds it); what a page needs from the panel — an ending's
words, a lens's name, the sheet's writer — arrives as a value or a
callable (Global Constraints, Imports).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import urllib.parse
from typing import Any, Callable, NamedTuple, Optional

from diffox.comment import badges
from diffox.service import console_home, fmt, kit, language
from diffox.service.language import tx
from diffox.service.records import review_ending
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
    case = review_ending(settled=r.settled, completed=r.completed, partial=r.partial, published=r.published)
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
    `published` (`row[12]`) is swapped for `ReviewRow.shown`, the shown count, before the export draws it, and the `found` column is
    cut by its header name afterwards. The loop that writes the lines is the panel's, not a second one."""
    table = list(csv.reader(io.StringIO(sheet([(*row[:12], ReviewRow.of(row).shown, *row[13:]) for row in rows], for_customer=True))))
    found = table[0].index("found")
    out = io.StringIO()
    csv.writer(out).writerows([[cell for at, cell in enumerate(line) if at != found] for line in table])
    return out.getvalue()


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
    case = review_ending(settled=r.settled, completed=r.completed, partial=r.partial, published=r.published)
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
