"""Müşteriler: the operator's customer list (premium panels S4, Task 10; spec §4.5 `operasyon-musteriler`, §5.2, §6.2).

THE PAGE (the design of 2026-11-14, `Operasyon-Musteriler`; `customers_page`): its name and
the window its figures are read over; four figures (`figures`); "Onay bekleyenler", a white note card for each account that
waits, with its own Onayla (`pending_notes`); then ONE card — the status chips and the search in its first row, the table
Müşteri · İnceleme · Model maliyeti · Anahtar under them, today's line in its foot and the pager last. Özet's
cards name their accounts from this module's own lists (`arrived`, `busiest`, `keyless`), over the same `Customer` rows, so
the two pages cannot count one account two ways.

THE ROUTE READS, THIS MODULE SAYS. A `Customer` is what the loader read of one installation (`panel._customers`: a fixed
four statements whatever the fleet's size); `chips_of`, `counts` and `listed` are PURE over them, so a chip's count and the
list it opens are one predicate, and the overview's rows that open this list count with it too.

A CHIP COUNTS OVER EVERY ROW, NEVER UNDER THE SEARCH (map-customers D1): a chip does not vanish as one types, and the search
narrows the lit chip's rows. Tümü and Etkin are always drawn (`ALWAYS`, R82); any other chip only when it holds a row, and a
chip the address lights at zero falls back to Tümü. Every chip but Ayrılan holds installed accounts.

ONE ORDER (`ORDER`, map-customers D11): the accounts waiting for approval first, the longest waiting first; then how many
reviews each ran over `DAYS`, the most first; the id breaks every tie. (It was what each was billed, and the table drew a
"Tahsil edilen" column, until nothing was charged: cleanup 8d of the own-key program.)

A FIGURE IS DRAWN WHERE IT WAS READ. `—` stands only where `metrics.totals_by_installation` has no entry — no review in the
window. THIS PAGE COUNTS EVERY REVIEW.

ONAYLA OPENS A DIALOG (D12, Task 11): a waiting row's one hand links to `#approve-{id}`, the dialog `approve_dialog` draws
after the list — the installer's facts and what waits — and the Müşteri page's header opens the same dialog (Task 12). The
writer admits only what still waits (`records.approve`); the toast the list draws afterwards is drawn only for an account the
`approve` row it wrote names (`panel._approved_said`), never from the address.

THE PAGE IS A KEY-ONLY FLEET'S (step 6 of the own-key program, PR 4): Anahtarsız is a chip (`CHIPS`), whose set is the
allowed, installed accounts the key store holds no key for (`Customer.key_set_at`, `records.own_keys_stored`: the store the
gates ask, never the meter) — and `keyless` is that set for Özet too; one Anahtar column says the key (`key_words`); the third
figure counts Anahtarsız; Onayla's dialog has no amount.

A LEAF MODULE: it imports `kit`, `fmt`, `metrics`, `language` and `admin_account` (the standing's one word), and nothing of
`ui`, `console` or `panel`. The installer's facts are the panel's words (`panel._installer_facts`), handed in as markup.
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, NamedTuple, Optional

from diffox.service import admin_account, fmt, kit, metrics, records
from diffox.service.language import tx

ROUTE = "operasyon-musteriler"
#: The page's one window, in days: the figure columns read it, the lede and its (i) say it. No period control (spec §4.1: the
#: prototype draws none here).
DAYS = 30
#: The chips, in the toolbar's order: Tümü, Onay bekleyen, Anahtarsız (`?status=keyless`, the allowed, installed accounts
#: that store no key; step 6, PR 4), Etkin, Durdurulan, Ayrılan. No balance gates any work, so no chip lists by it.
CHIPS = ("all", "pending", "keyless", "allowed", "blocked", "gone")
#: The chips drawn at zero too (R82): the whole list and the accounts let in.
ALWAYS = ("all", "allowed")
#: Every filter a row can be listed by: `counts` counts each, so a chip and its list are one predicate.
_FILTERS = CHIPS
#: The columns' widths (`kit.COL_WIDTHS`): the name takes the rest, then the window's reviews, the model cost, and Anahtar —
#: its words ("var · dün", "yok"), or the row's hand with them under it. (A fifth, what each account was billed, left with
#: the charge: cleanup 8d of the own-key program.)
COLUMNS = ["", "14%", "16%", "24%"]
#: How many of the waiting accounts "Onay bekleyenler" draws as note cards (the design's one row of four); the rest are behind
#: its link to the Onay bekleyen chip, and every waiting row of the table keeps its own Onayla.
NOTES_SHOWN = 4

#: An installation's standing → the chip that lists it. WAITING IS NOT HERE: `records.is_waiting` is the one derivation of
#: Onay bekleyen's set (`chips_of`).
_STANDING = {"allowed": "allowed", "blocked": "blocked"}


class Customer(NamedTuple):
    """One installation as the loader read it. `gone` is GitHub's uninstall; `last_review` its newest review of ALL time
    (`None` for none). `reviews` and `cost` are the window's (`metrics.totals_by_installation`), both `None` when the window
    holds no review of it — absent, never zeros. `waiting_prs` is how many pull requests the gate holds for it
    (`records.waiting_deliveries`, 0 for none), `installer_html` who installed it and what the gate said — MARKUP, `panel._installer_facts`' words — and
    `installed_at` when it came. `key_set_at` is when it stored the key its work runs on (`records.own_keys_stored`, the key
    store every gate asks), `None` where it stores none or removed the App."""
    iid: int
    login: str
    status: str
    lang: Optional[str]
    gone: bool
    last_review: Optional[dt.datetime]
    reviews: Optional[int]
    cost: Optional[float]
    waiting_prs: int
    installer_html: str
    installed_at: dt.datetime
    key_set_at: Optional[dt.datetime]


def paused(c: Customer) -> bool:
    """Paused by an operator and still installed: the one row the list lets restart."""
    return c.status == "blocked" and not c.gone


def chips_of(c: Customer) -> frozenset[str]:
    """Every filter that lists `c` (`CHIPS`). A departed account is Ayrılan's alone; an installed one is Tümü's and its
    standing's — and an allowed one Anahtarsız's where the key store holds no key for it (`key_set_at`), whatever its
    balance."""
    if c.gone:
        return frozenset({"gone"})
    held = {"all"}
    if records.is_waiting(c.status, c.gone):
        held.add("pending")
    if c.status in _STANDING:
        held.add(_STANDING[c.status])
    if c.status == "allowed" and c.key_set_at is None:
        held.add("keyless")
    return frozenset(held)


def counts(rows: list[Customer]) -> dict[str, int]:
    """How many of `rows` each filter lists — over every row, never under a search."""
    return {key: sum(1 for c in rows if key in chips_of(c)) for key in _FILTERS}


def chip_of(asked: str, counted: dict[str, int]) -> str:
    """The filter an address asks for, read against `counted` (`counts`): one the page offers that lists a row, else Tümü —
    an unknown value, an old bookmark's (the balance's chips, gone with step 6), or a chip that emptied since the link was
    drawn (the last approval from `?status=pending`)."""
    return asked if asked in CHIPS and counted[asked] else "all"


def keyless(rows: list[Customer]) -> list[Customer]:
    """The accounts Anahtarsız lists, in `ORDER`: allowed, installed, and storing no key. THE ONE DERIVATION of that set:
    Özet's "anahtar eklemedi" row and its "Anahtarlı hesap" figure count it, so the row, the figure and the chip they open
    cannot name two sets."""
    return listed(rows, "keyless", None)


def _place(c: Customer) -> tuple:
    if records.is_waiting(c.status, c.gone):
        return (0, c.installed_at.timestamp(), c.iid)
    return (1, -(c.reviews if c.reviews is not None else 0), c.iid)


#: THE LIST'S ONE ORDER, as a sort key: the waiting first by when they came (the longest waiting first), then how many
#: reviews each ran over `DAYS`, the most first — an account with no review in the window ran none — and the id for every
#: tie.
ORDER: Callable[[Customer], tuple] = _place


def listed(rows: list[Customer], chip: str, ids: Optional[set[int]]) -> list[Customer]:
    """The rows filter `chip` lists, in `ORDER`, narrowed to `ids` — `metrics.matching_account_ids`' answer to a search, the
    one predicate `/admin/search` reads — or not at all when `ids` is `None` (no search)."""
    return [c for c in sorted(rows, key=ORDER) if chip in chips_of(c) and (ids is None or c.iid in ids)]


#: How far back "new this week" reaches, in days: a rolling seven, the week every "this week" of the operator's pages
#: counts (`metrics.ATTENTION_DAYS`, İş kuyruğu's "bu hafta") — never a calendar week, which would call Monday's page empty.
NEW_DAYS = metrics.ATTENTION_DAYS
def arrived(rows: list[Customer], *, now: dt.datetime, days: int = NEW_DAYS, before: int = 0) -> list[Customer]:
    """The installed accounts that ARRIVED in a span of `days` — `installed_at` later than `now − before − days` and no later
    than `now − before` — the newest first (the id breaks a tie). `before` shifts the span back: `before=days` is the span
    before this one, and the two share no account. A departed account is nobody's new customer, whenever it came; one still
    waiting for approval arrived all the same. Özet's "bu hafta yeni" and Müşteriler's "Yeni" read this one set."""
    late = now - dt.timedelta(days=before)
    early = late - dt.timedelta(days=days)
    found = [c for c in rows if "all" in chips_of(c) and early < c.installed_at <= late]
    return sorted(found, key=lambda c: (-c.installed_at.timestamp(), c.iid))


def busiest(rows: list[Customer], n: int) -> list[Customer]:
    """The `n` installed accounts with the most reviews over `DAYS` — the window `Customer.reviews` is read over, so a page
    that lists these says `DAYS` and no other span — the most first, the login then the id breaking a tie. An account the
    window holds no review of is not listed: it is not the busiest of anything."""
    held = [c for c in rows if "all" in chips_of(c) and c.reviews]
    return sorted(held, key=lambda c: (-c.reviews, c.login, c.iid))[:n]


# --- one row -------------------------------------------------------------------------------------------------------------

#: A figure the account does not have: right-aligned, muted, and silent — the İncelemeler cell says why in words.
_DASH = '<span class="msr-none" aria-hidden="true">—</span>'


def _prs_waiting(n: int) -> str:
    return tx("1 pull request waiting") if n == 1 else tx("{n} pull requests waiting", n=fmt.number(n))


def _line_two(c: Customer, *, now: dt.datetime) -> str:
    """The muted line under the name. A waiting account's: who installed it and what the gate said, and how many pull
    requests wait behind the gate — markup, drawn as given (`kit.cell_sub` would escape it twice). Any other's: its id, its
    review language when one is set, and its newest review ever."""
    if records.is_waiting(c.status, c.gone):
        tail = " · " + kit.e(_prs_waiting(c.waiting_prs)) if c.waiting_prs else ""
        return f'<span class="cell-sub">{c.installer_html}{tail}</span>'
    last = (tx("last review {moment}", moment=fmt.moment_text(c.last_review, now=now, time=False))
            if c.last_review is not None else tx("no review yet"))
    return kit.cell_sub(" · ".join([str(c.iid), *([c.lang] if c.lang else []), last]))


def _reviews_cell(c: Customer) -> str:
    """İncelemeler: the window's count, and on a narrow row "412 inceleme" — or why there is none."""
    if c.reviews is None:
        none = (tx("no review yet") if c.last_review is None
                else tx("no review in the last {days} days", days=fmt.number(DAYS)))
        return (f'<td class="td-sh num">{_DASH}<span class="sh-words" aria-hidden="true">{kit.e(none)}</span>'
                f'<span class="sr">{kit.e(none)}</span></td>')
    said = kit.reviews_said(c.reviews)
    return (f'<td class="td-sh num"><span class="sh" aria-hidden="true">{kit.e(fmt.number(c.reviews))}</span>'
            f'<span class="sh-words" aria-hidden="true">{kit.e(said)}</span><span class="sr">{kit.e(said)}</span></td>')


def key_words(key_set_at: Optional[dt.datetime], *, now: dt.datetime) -> str:
    """Anahtar's words (text): "var · dün" — the day the account stored its key (`Customer.key_set_at`), dated as a row's
    last review is (`fmt.moment_text`) — or "yok" where the key store holds none. THE ONE RENDERER of the Anahtar cell:
    Müşteriler's rows and Etkinlik's (`admin_overview.accounts_table`) both draw it, from the one read (`panel._customers`)."""
    if key_set_at is None:
        return tx("none")
    return tx("stored · {when}", when=fmt.moment_text(key_set_at, now=now, time=False))


def row(c: Customer, *, base: str, opener: str, now: dt.datetime) -> str:
    """One account as the table draws it, the whole row opening its page. On a narrow card its name and its key — or its
    one action — on line 1, the window's reviews on line 2.

    `opener` is the row's one action, markup (`action`): a waiting account's Onayla, a paused one's Yeniden başlat. THE
    LAST CELL IS ANAHTAR (`key_words`, step 6 of the own-key program, PR 4): a row with a hand holds the hand and the key's
    words under it, so a waiting account still says whether it has one."""
    href = f"{base}/admin/i/{int(c.iid)}"
    # THE STANDING'S WORD IS EVERY OPERATOR PAGE'S (`admin_account.standing_word`), drawn on the two rows that have a hand.
    pill = kit.pill(admin_account.standing_word(c.status, c.gone)[0]) if records.is_waiting(c.status, c.gone) or paused(c) else ""
    name = (f'<div class="pr-cell"><a class="pr-link" href="{kit.e(href)}">{kit.e(c.login)}</a>'
            + (f" {pill}" if pill else "") + "</div>")
    cost = _DASH if c.cost is None else kit.e(fmt.usd(c.cost))
    first = (f'<tr data-href="{kit.e(href)}"><td class="td-pr{" msr-wait-name" if records.is_waiting(c.status, c.gone) else ""}">'
             f'{name}{_line_two(c, now=now)}</td>{_reviews_cell(c)}<td class="num narrow-hide">{cost}</td>')
    said = key_words(c.key_set_at, now=now)
    return first + f'<td class="td-cost num ink">{opener + kit.cell_sub(said) if opener else kit.e(said)}</td></tr>'


def approve_opener(c: Customer) -> str:
    """A waiting account's Onayla: a link to its dialog's address (`#approve-{id}`, `approve_dialog`), which opens the dialog
    with no script and modal with one (`kit.DIALOG_SCRIPT`); the prototype's button, its label naming the account (no case
    suffix on a login). `data-approve` is the prototype's mark, which the narrow row's cell rule reads."""
    return (f'<a class="btn btn-secondary btn-sm" href="#approve-{int(c.iid)}" aria-haspopup="dialog" '
            f'aria-label="{kit.e(tx("Approve the {login} account", login=c.login))}" data-approve>{kit.e(tx("Approve"))}</a>')


def approve_dialog(*, iid: int, login: str, installer_html: str, waiting_prs: int, action: str, hidden: str) -> str:
    """Onayla's dialog (D12) for the waiting account `iid` (its `login`), at the address its opener names (`#approve-{id}`):
    who installed it and what the gate said (`installer_html`, markup — a `Customer`'s own, or the Müşteri page's from the
    row it read) and how many pull requests wait behind the gate (`waiting_prs`); then when what waits is reviewed. It
    posts to `action` with `hidden` (markup: the token and where to come back to — Müşteriler's `back=installations` with
    the list's own address, `list_fields`, or the Müşteri page's `back=installation`).

    THERE IS NO AMOUNT (step 6 of the own-key program, PR 4): every account's work runs on its own key, so an admission
    grants no credit (`panel._approve` reads none from the form either)."""
    ident = f"approve-{int(iid)}"
    waits = _prs_waiting(waiting_prs) if waiting_prs else tx("no pull request yet")
    facts = kit.meta([(tx("Installed by"), installer_html), (tx("In line"), kit.e(waits))])
    field = f'<p>{kit.e(tx("The pull requests that wait are reviewed once the account is approved and has its Anthropic key."))}</p>'
    body = f'<form method="post" action="{kit.e(action)}" id="{ident}-form">{hidden}{facts}{field}</form>'
    foot = (f'<a class="btn btn-secondary" href="#" data-close>{kit.e(tx("Cancel"))}</a>'
            f'<button type="submit" class="btn btn-primary" form="{ident}-form">{kit.e(tx("Approve"))}</button>')
    return kit.dialog(ident, tx("Approve {login}?", login=login), body, foot=foot, forget=("done",))


def list_fields(*, status: str, q: str, page: int) -> str:
    """The hidden fields that bring a write pressed on this list back to it (`back=installations`): the lit chip, what was
    searched and the page — each only when it is not the list's own default, as the list's own addresses leave them out."""
    keep = [("back", "installations")] + ([("status", status)] if status != "all" else []) + (
        [("q", q)] if q else []) + ([("page", str(page))] if page > 1 else [])
    return "".join(f'<input type="hidden" name="{kit.e(k)}" value="{kit.e(v)}">' for k, v in keep)


def restart_form(c: Customer, *, base: str, hidden: str) -> str:
    """A paused account's Yeniden başlat: the status writer's `allowed`, with the page's token (`hidden`, markup) and
    `back=installations`, the list it was pressed on (spec §6.2: Durdur is the account's own page's). It carries the standing
    it was drawn for (`expect`, the account's own: paused), so a row that has since gone back to waiting is not admitted by it
    (`records.set_status`, final review M4)."""
    return (f'<form class="inline" method="post" action="{kit.e(base)}/admin/i/{int(c.iid)}/status">{hidden}'
            f'<input type="hidden" name="status" value="allowed"><input type="hidden" name="expect" value="{kit.e(c.status)}">'
            '<input type="hidden" name="back" value="installations">'
            + kit.retry_button(tx("Restart"), name=tx("Restart reviews for {login}", login=c.login)) + "</form>")


def action(c: Customer, *, base: str, hidden: str) -> str:
    """The row's one action, or `""`: Onayla on a waiting account, Yeniden başlat on a paused one. A departed account has
    none — its standing is changed on its own page."""
    if records.is_waiting(c.status, c.gone):
        return approve_opener(c)
    if paused(c):
        return restart_form(c, base=base, hidden=hidden)
    return ""


def list_caption() -> str:
    """What Müşteriler's table lists, for a screen reader: its rows in `ORDER`."""
    return tx("Customers, those waiting for approval first, then by the reviews they ran")


def table(rows: list[str], *, empty: str, caption: str) -> str:
    """The table of `rows` (`row`'s markup), in the prototype's columns, or `empty` (a `kit.empty`) as its one row; the
    rows open their pages on a click anywhere (`kit.row_links`). `caption` says which rows these are (`list_caption`).
    The card around it is the caller's."""
    head = [(tx("Customer"), ""), (tx("Reviews run"), "num"), (tx("Model cost"), "num"), (tx("Key"), "num")]
    return kit.table(head, rows, caption=caption, cols=COLUMNS, empty=empty) + kit.row_links()


# --- the page ------------------------------------------------------------------------------------------------------------

def _chip_words() -> dict[str, str]:
    return {"all": tx("All"), "pending": tx("Awaiting approval"), "blocked": tx("On pause"), "gone": tx("Gone"),
            # THE PILL'S WORD, read from its function: the chip and the pill cannot drift (Task 4)
            "allowed": admin_account.standing_word("allowed", False)[0], "keyless": tx("No key")}


def chip_row(counted: dict[str, int], chip: str, *, href: Callable[[str], str]) -> str:
    """The chips in `CHIPS`' order, each its count (`counts`) and its address (`href(key)`), the lit one `chip`: `ALWAYS`
    drawn at zero, any other only when it lists a row."""
    words = _chip_words()
    keys = [k for k in CHIPS if k in ALWAYS or counted[k] > 0]
    return kit.chips([(words[k], href(k), k == chip, counted[k]) for k in keys], label=tx("Status"))


def today_line(today: tuple, *, cap: int) -> str:
    """Today's facts, the table's qualifier (§6.2): today's reviews across every account, what their models cost, how many
    were partial and how many are still running — a review that settled is not running — and the deployment's daily cap.
    `today` is `(reviews, model cost, partial, running)` for the calendar day, the route's read."""
    reviews, cost, partial, running = today
    return " · ".join([kit.reviews_said(reviews), tx("{usd} model cost", usd=fmt.usd(cost)),
                       tx("{n} partial", n=fmt.number(partial)), tx("{n} running", n=fmt.number(running)),
                       tx("{n} reviews a day by default", n=fmt.number(cap))])


def gone_notice() -> str:
    """Ayrılan's one notice: why a departed account's row stays."""
    return kit.notice("info", kit.e(tx("The App is gone from these accounts. Their rows stay for their history and their "
                                       "standing, and a reinstall inherits the standing.")))


def empty(counted: dict[str, int], *, q: str, clear: str) -> str:
    """The table's one row when it lists nothing, saying which nothing (`counted`, `counts`' answer): under a search, that
    nothing matched it, and the way back to the lit chip's whole list (`clear`); else no installed account — a chip at zero
    is Tümü (`chip_of`) — which is "none right now" while Ayrılan holds a departed one, and "never one" only when it does not."""
    if q:
        return kit.empty(tx("No customer matches this search."), icon="search",
                         action=f'<a class="btn btn-secondary" href="{kit.e(clear)}">{kit.e(tx("Clear the search"))}</a>')
    if counted["gone"]:
        return kit.empty(tx("No account has the App installed right now."), icon="users")
    return kit.empty(tx("No installation has ever been recorded."), icon="users")


def figures(rows: list[Customer], counted: dict[str, int], *, now: dt.datetime) -> list[str]:
    """The page's four figures, each over every account and never under the search or the lit chip (`counted`, `counts`):

    Etkin — the accounts let in (the chip's count and its word), and how many of them the window holds a review of;
    Onay bekleyen — the accounts that wait, and when the one that has waited longest came (in the attention ink while any
    waits); Anahtarsız — the chip's count and word, in the attention ink while any account is held for its key (step 6,
    PR 4); Yeni — the accounts that arrived this week (`arrived`) and, for scale, the week before."""
    allowed = [c for c in rows if "allowed" in chips_of(c)]
    busy = sum(1 for c in allowed if c.reviews)
    waiting = [c for c in rows if "pending" in chips_of(c)]
    if waiting:
        oldest = min(c.installed_at for c in waiting)
        waits = tx("the oldest came {moment}", moment=fmt.moment_text(oldest, now=now, time=False))
    else:
        waits = tx("nobody is waiting")
    held = counted["keyless"]
    third = kit.metric(_chip_words()["keyless"], fmt.number(held),
                       tx("reviews start with the key") if held else tx("every enabled account has a key"),
                       attn=bool(held))
    new, before = len(arrived(rows, now=now)), len(arrived(rows, now=now, before=NEW_DAYS))
    return [kit.metric(admin_account.standing_word("allowed", False)[0], fmt.number(counted["allowed"]),
                       tx("{n} with a review in the last {days} days", n=fmt.number(busy), days=fmt.number(DAYS))),
            kit.metric(tx("Awaiting approval"), fmt.number(counted["pending"]), waits, attn=bool(waiting)),
            third,
            kit.metric(tx("New"), fmt.number(new), f'{tx("this week")} · {tx("the week before {n}", n=fmt.number(before))}')]


def pending_notes(rows: list[Customer], *, now: dt.datetime, base: str) -> str:
    """"Onay bekleyenler": the accounts that wait for approval (`listed(…, "pending")`, the longest waiting first), the
    first `NOTES_SHOWN` each as a white note card — who installed it and what the gate said (`Customer.installer_html`,
    markup), the account's name as the way to its page, when it came and what waits behind the gate for it, and its
    Onayla (`approve_opener`: the link that opens the account's own dialog, whose form carries the page's token). With more
    waiting than cards its head links to the chip that lists them all; with none waiting there is no section."""
    waiting = listed(rows, "pending", None)
    if not waiting:
        return ""
    cards = []
    for c in waiting[:NOTES_SHOWN]:
        href = f"{base}/admin/i/{int(c.iid)}"
        waits = _prs_waiting(c.waiting_prs) if c.waiting_prs else tx("no pull request yet")
        when = fmt.moment_text(c.installed_at, now=now, time=False)
        cards.append(f'<div class="card ops-note"><div class="ops-note-k">{kit.dot("", tone="attn")}<span>{c.installer_html}'
                     f'</span></div><a class="ops-note-x ops-name" href="{kit.e(href)}">{kit.e(c.login)}</a>'
                     f'<span class="ops-note-r">{kit.e(when)} · {kit.e(waits)}</span>'
                     f'<span class="ops-note-go">{approve_opener(c)}</span></div>')
    said = f'<span class="ch-q">{kit.e(tx("their reviews wait in line until they are approved"))}</span>'
    more = (kit.link(tx("All {n} awaiting approval", n=fmt.number(len(waiting))), f"{base}/admin/installations?status=pending",
                     arrow=True) if len(waiting) > NOTES_SHOWN else "")
    return kit.section(tx("Those awaiting approval"), f'<div class="ops-notes">{"".join(cards)}</div>', id="msr-h-waiting",
                       aside=f'<span class="ops-aside">{said}{more}</span>')


def customers_page(*, figures: list[str], waiting: str, chips: str, q: str, status: str, table: str, pager: str, today: str,
                   dialogs: str, notice: str) -> str:
    """Müşteriler (`kit.page(ROUTE, …)`), top to bottom: the title row — the page's name, and at its right the window its
    figures are read over, as words, with the (i) that says what they count; the page's one notice (`notice`, markup: a
    refused write's, or Ayrılan's); the four figures (`figures`); "Onay bekleyenler" (`waiting`, `pending_notes`; nothing
    when nobody waits); then ONE card — `chips` and the search (`q`, what was typed, kept with the lit chip `status`) in its
    first row (`kit.card_tools`), the table, today's line in its foot (`today`, text) and `pager` its last child.
    `dialogs` are the dialogs the cards and the rows open (markup). No lede: the name says the page."""
    tip = tx("Every review of the last {days} days.", days=fmt.number(DAYS))
    # ONE SPAN FOR THE WORDS AND THEIR (i): the title row's right slot stacks its children on a phone, and the (i) alone on
    # a line under "Son 30 gün" read as a control of its own (seen at 390).
    window = (f'<span class="ops-window">{kit.e(tx("Last {days} days", days=fmt.number(DAYS)))}'
              + kit.info(tip, name=tx("What do these figures count?")) + "</span>")
    search = kit.search_get("q", q, placeholder=tx("Search customers"), label=tx("Search customers"),
                            keep={"status": status} if status != "all" else {})
    foot = kit.card_foot([f'{kit.e(tx("Today"))}: {kit.e(today)}'])
    card = kit.card(table + foot + pager, head=kit.card_tools(chips, search), kind="tbl")
    body = f'<section class="sec" aria-label="{kit.e(tx("Customer list"))}">{card}</section>'
    return kit.page(ROUTE, kit.title_row(kit.h1(tx("Customers")), actions=window) + notice + kit.metrics(figures)
                    + waiting + body + dialogs)
