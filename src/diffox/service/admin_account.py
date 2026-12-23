"""Müşteri: one account's page in the operator panel (premium panels S4, Task 12 onward; spec §4.5 `operasyon-musteri`, §5.2,
§6.2). THE HEAD, drawn over every tab: the way back to Müşteriler, the account's login and its standing's pill, its facts as
the meta row, the hand on the right, the period on the tabs it changes, the page's one notice and the tab row. Then the tab's
body: Özet (`summary`, Task 13), Ödemeler (`balance_tab`, Task 15), Depolar (`repos_tab`, Task 16), Teslimatlar
(`deliveries_tab`, Task 17) and Ayarlar (`settings_tab`, Task 18) are this module's.

ÖZET (`summary`) IS THE PROTOTYPE'S TAB OVER THE PERIOD: two figures — İncelemeler and Model maliyeti — "Son incelemeler" —
the newest `RECENT_ROWS` under the list's own predicate and order (`admin_reviews`), so "Tümünü gör" opens a list they head —
and "Aşamaya göre maliyet" (`stage_card`, a stage's word on the page and its key on a tooltip).

ÖDEMELER (`balance_tab`, at the address the balance's tab had): Paddle's transactions with who paid each, and Paddle's own
reported fee as the card's foot (`payments_card`), which stay as history.

DEPOLAR (`repos_tab`) IS THE CATALOGUE'S TABLE OVER THE PERIOD (customer-b D2; the prototype's share bars are a departure): a
row a repository, the most reviews first (`repo_lines`, `metrics.by_repo`'s own order), what its models cost and the findings
it showed of those found (R19), its reviews, newest review and thumbs on line 2 — and, for a repository the deployment maps,
its arm (§4.6 b). The quality figures the old "What the agents found" view kept are three facts in the card's foot
(`repo_facts`). (What each repository was billed stood beside its cost, and ordered the rows, until nothing was charged:
cleanup 8d of the own-key program.)

TESLİMATLAR (`deliveries_tab`) IS THE PROTOTYPE'S TABLE OVER ONE UTC DAY — the day `accepted` counts, today unless the
address names another (Kayıt arama's link): İş kuyruğu's own row a delivery (`admin_queue.delivery_row`), grown by
`DELIVERY_BATCH`, and an empty day that says when the last delivery came.

AYARLAR (`settings_tab`) IS THREE SECTIONS (customer-b D8), as the console's İnceleme tercihleri: "İnceleme" — Ürün, only where
the box serves diffox ultra or the account stores it, and İnceleme dili — each a form of its own that saves itself on a
change; "İnceleme sınırları" — the console's own three rows (`console_settings.limits_rows`, with the operator's "accepted
today") in one form with the foot that waits for a change (`limits_card`); and "Hesap" (`id="account"`, so an old `#account`
link lands) — Dahili hesap, Durum (the standing in `standing_word`'s one vocabulary, who set it and when, and "Onaya al") and
last İncelemeler: the stop behind a dialog that asks for the account's name (`stop_dialog`; the route checks the name, the script
only enables the button), and a paused account's "yeniden başlat" in the same row, where the prototype draws the stop.

THE HEAD IS THE APPROVED PROTOTYPE'S (`proto/pages/operasyon-musteri.html`), with three of the spec's own: no Tür (D10:
nothing stores an account's type), the period segment (D25) — on `PERIOD_TABS` alone, the tabs whose figures it moves
(map-customer-a D1), while every tab's link carries `days` so the choice survives a tab switch — and Onayla (R36a): on an
account that waits for approval the primary hand opens Müşteriler's own dialog (`admin_customers.approve_dialog`, posting
the same route with `back=installation`).

ONE NOTICE (`notice_of`, §4.1): the account's standing, or its missing key, never two — a write the page came back from that
did not happen stands in for it (the route's call).

THE ACCOUNT'S WORK RUNS ON ITS OWN KEY OR NOT AT ALL (step 6 of the own-key program, PR 4), and the page says so instead of the
money: no Kredi ekle, the balance's tab is "Ödemeler" — the payments alone, which stay as history — Özet draws no Tahsil
edilen and no Çarpan, and the one notice names a missing key rather than a balance. NOTHING IS CHARGED (cleanup 8d), so
Depolar and Ayarlar' product row say no billing and no price rule either.

A LEAF MODULE: it imports `kit`, `fmt`, `flash`, `language`, `metrics`, `products`, `price_words`, `admin_reviews`,
`admin_queue` (Teslimatlar' row), `console_findings` (Kategoriler' leading row) and `console_settings` (Ayarlar'
product, language and limits rows), and nothing of `ui`, `console` or `panel`. Who installed the account and what the
gate said are the panel's words (`panel._installer_facts`), handed in as markup.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Callable, NamedTuple, Optional

from diffox.service import (admin_queue, admin_reviews, console_findings, console_settings, delivery_words,
                            flash, fmt, kit, language, metrics, price_words, products, states)
from diffox.service.console_reviews import ReviewRow
from diffox.service.language import tx

ROUTE = "operasyon-musteri"
#: The account's tabs, in the prototype's order: `(key, the label's English source)`. The page speaks each through
#: `tab_label`, whose literal `tx` calls the strings walk reads (a label reaching `tx` through a
#: variable is one it cannot see); the two must give each tab one word in English.
TABS = (("overview", "Summary"), ("balance", "Payments"), ("repos", "Repositories"), ("deliveries", "Deliveries"),
        ("settings", "Settings"))
#: The tabs the period changes, and the only ones that draw it (map-customer-a D1: a control wired to nothing is none).
PERIOD_TABS = ("overview", "repos")
#: Özet's "Son incelemeler": the newest eight of the period, as the prototype lists them (spec §5.2) — the first eight of the
#: list "Tümünü gör" opens, read over its predicate and its order (`records.reviews_where`, `records.REVIEW_ORDER`).
RECENT_ROWS = 8
#: "Ödemeler"' foot sums Paddle's reported fee over the last thirty days (`records.paddle_fees`), whatever period the head was
#: opened on: the tab draws no period (`PERIOD_TABS`), so it names its own window.
FEE_DAYS = 30
#: "Ödemeler" lists this many of the account's Paddle transactions, the newest; one more is read, so the card says where it
#: stopped and is never a silent ceiling (the S3 review's rule).
PAYMENTS_MOST = 20


def tab_label(key: str) -> str:
    """A tab's label in the page's language — one literal `tx` a tab, so the strings walk reads every one. The balance's
    tab is "Ödemeler", the one card it still draws (`balance_tab`); its address is the same."""
    return {"overview": tx("Summary"), "balance": tx("Payments"),
            "repos": tx("Repositories"), "deliveries": tx("Deliveries"), "settings": tx("Settings")}[key]


def tab_of(asked: str) -> str:
    """The tab an address asks for, or Özet for one this page does not have — never a blank page."""
    return asked if asked in dict(TABS) else TABS[0][0]


def tabs(here: str, tab: str, days: int) -> str:
    """The tab row (`kit.tabs`, route tabs): every tab's link is `here` (the account's address) with its key and the period
    `days`, so a window picked on one tab is the window the next opens on; `tab` is the lit one."""
    return kit.tabs([(tab_label(key), f"{here}?tab={key}&days={int(days)}", key == tab, None)
                     for key, _ in TABS], label=tx("Customer views"))


def standing_word(status: str, gone: bool) -> tuple[str, str]:
    """The standing's pill as `(word, tone)`: Etkin in `ok`, Onay bekliyor, Durduruldu and Ayrıldı neutral — Ayrıldı for an
    installation GitHub uninstalled, whatever its standing was. A standing this table does not know is its own word.

    THE ONE HOME OF THE WORD (Task 12's ruling): every operator page that names a standing reads it here — this head,
    Müşteriler's rows (`admin_customers.row`), Etkinlik's table and Kayıt arama's account rows
    (`admin_overview.standing_pill`) — each page keeping its own tone."""
    if gone:
        return tx("Departed"), ""
    words = {"allowed": (tx("Enabled"), "ok"), "pending": (tx("Waiting for approval"), ""), "blocked": (tx("Paused"), "")}
    return words[status] if status in words else (str(status), "")


def meta(*, repos: int, iid: int, installed: Optional[dt.datetime], installer_html: str, counted: Optional[str],
         gone_at: Optional[dt.datetime]) -> list[tuple[str, str]]:
    """The head's facts, `kit.meta`'s `(term, markup)`: Depo — how many repositories a review of it ever finished in
    (`metrics.reviewed_repo_counts`) — Kurulum (the id), Kuruldu, Kuran (`installer_html`, markup: who installed it and what
    the gate said), Büyüme'de (müşteri or iç hesap; left out when `counted` is `None`, a caller that did not ask) and, for an
    installation GitHub uninstalled, Ayrıldı."""
    facts = [(tx("Repository"), kit.e(fmt.number(repos))), (tx("Installation"), kit.e(str(int(iid))))]
    if installed is not None:
        facts.append((tx("Joined"), kit.e(language.abs_date(installed))))
    facts.append((tx("Installed by"), installer_html))
    if counted is not None:
        internal = counted in ("operator", "marked")
        facts.append((tx("In Growth"), kit.e(tx("internal account") if internal else tx("customer"))))
    if gone_at is not None:
        facts.append((tx("Departed"), kit.e(language.abs_date(gone_at))))
    return facts


def hands(*, iid: int, login: str, waiting: bool) -> str:
    """The head's hand, a link to its dialog's address (`kit.dialog` opens it with no script): on an account that waits for
    approval Onayla (`#approve-{iid}`, `admin_customers.approve_dialog`), the one primary on the right (COMPONENTS §6 "Title
    row"). NO KREDİ EKLE (step 6 of the own-key program, PR 4): no balance gates any work, so a credit buys nothing, and its
    POST is refused too (`panel._credit`). Any other account has no hand."""
    if not waiting:
        return ""
    return (f'<a class="btn btn-primary" href="#approve-{int(iid)}" aria-haspopup="dialog" '
            f'aria-label="{kit.e(tx("Approve the {login} account", login=login))}">{kit.e(tx("Approve"))}</a>')


def notice_of(status: str, gone: bool, *, keyed: bool) -> str:
    """The page's one notice for the account itself, or `""`: at most one, in this order — it left (GitHub uninstalled it),
    it is paused, it waits for approval, or it is enabled and the key store holds no key for it (`keyed`,
    `records.holds_own_key`: the store the gates ask); one that holds a key needs no word. THE BALANCE IS NOT SAID (step 6
    of the own-key program, PR 4): no credit or top-up lets work run."""
    if gone:
        return kit.notice("info", tx("<b>Departed.</b> The App was removed from this account. Its history and standing "
                                     "stay, and a reinstall inherits the standing."))
    if status == "blocked":
        return kit.notice("bad", tx("<b>Paused.</b> No review runs for this account, and a reinstall inherits the pause."))
    if status == "pending":
        return kit.notice("warn", tx("<b>Waiting for approval.</b> Approving starts the meter and releases the pull "
                                     "requests that waited."))
    return "" if keyed else kit.notice("warn", tx("<b>Anthropic key not added.</b> This account's reviews, questions and "
                                                  "code scans do not run until it adds its key."))


def head(*, login: str, standing: tuple[str, str], meta: list[tuple[str, str]], back: str, period: str, actions: str,
         notice: str, tabs: str) -> str:
    """The head over every tab, top to bottom: the title row — "← Müşteriler" to `back`, the login and its standing's pill
    (`standing_word`'s pair), the facts (`meta`, `kit.meta`'s pairs) and on the right the period (`period`, markup: `""` on a
    tab it does not change) and the hands (`actions`, markup) — then the page's one notice (`notice`, markup or `""`) and the
    tab row (`tabs`, markup)."""
    word, tone = standing
    heading = f'<div class="h1-row">{kit.h1(login)}{kit.pill(word, tone=tone)}</div>'
    title = kit.title_row(heading, actions=period + actions, back=(tx("Customers"), back), meta=kit.meta(meta))
    return title + notice + tabs


def _n(value: int) -> str:
    return fmt.number(value)


def product_place(name: str) -> tuple[int, str]:
    """A product's place in `products.NAMES`' order — diffox, then diffox ultra — a name it does not hold last: the order
    Özet's Çarpan and the operator overview's multiplier name products in (moved here from `admin_overview`, which imports
    this module)."""
    order = list(products.NAMES.values())
    return (order.index(name) if name in order else len(order), name)


def nothing_yet(status: str, gone: bool) -> str:
    """Özet's one sentence for an account no review ever ran for, by its standing (`standing_word`'s vocabulary): it left,
    it waits for approval, it is paused, or it runs and its first pull request has yet to come."""
    if gone:
        return tx("The App was removed from this account; nothing runs until it is installed again.")
    if status == "pending":
        return tx("The account is on the waiting list. Approve it above to start the meter and release the pull requests "
                  "that waited; the first review appears here.")
    if status == "blocked":
        return tx("The account is paused; nothing runs until it is started again.")
    return tx("The account is allowed. The first pull request it opens is reviewed and appears here; the deliveries tab "
              "shows what GitHub has sent so far.")


#: "Aşamaya göre maliyet"'s columns: the stage takes the rest; then İncelemeler, Çağrı, Model maliyeti and the share, whose
#: head is the longest ("toplamın yüzdesi", measured in the browser at 1440: 96px cut it).
STAGE_COLUMNS = ("", "120px", "96px", "132px", "144px")


def stage_card(rows: list[dict], *, days: int) -> str:
    """"Aşamaya göre maliyet" over the period (`metrics.cost_by_stage`): a row a stage of `Bill.STAGES` — its word
    (`price_words.stage_word`) with the key the record files it under on a focusable tooltip only (§8: a tip a keyboard
    reaches, as `admin_reviews.figure`'s), "{n} fiyatlanmamış" beside it when
    a review's stage ran and could not be priced — then how many reviews and calls it holds (a wide row's), what it cost
    with its exact figure on a focusable tooltip, and its share of the priced total (`metrics.stage_shares`). A stage nobody
    could price reads "—", never $0,00: it is not a stage that measurably cost nothing."""
    head = [(tx("Stage"), ""), (tx("Reviews"), "num narrow-hide"), (tx("Calls"), "num narrow-hide"),
            (tx("Model cost"), "num"), (tx("% of total"), "num")]
    lines = []
    for r, share in metrics.stage_shares(rows):
        unpriced = " " + kit.pill(tx("{n} unpriced", n=_n(r["unpriced"]))) if r["unpriced"] else ""
        calls = "—" if r["calls"] is None else _n(r["calls"])
        lines.append(f'<tr><td class="td-pr"><span tabindex="0" data-tip="{kit.e(r["stage"])}">'
                     f'{kit.e(price_words.stage_word(r["stage"]))}'
                     f'</span>{unpriced}</td><td class="num narrow-hide">{kit.e(_n(r["reviews"]))}</td>'
                     f'<td class="num narrow-hide">{kit.e(calls)}</td>'
                     f'<td class="td-cost num">{admin_reviews.figure(r["dollars"])}</td>'
                     f'<td class="td-when num">{kit.e(fmt.percent(None if share is None else 100 * share))}</td></tr>')
    empty = kit.empty(tx("No review of the last {days} days recorded its cost by stage.", days=_n(days)), icon="inbox")
    return kit.card(kit.table(head, lines, caption=tx("Cost by stage, the costliest first"), cols=list(STAGE_COLUMNS),
                              empty=empty), kind="tbl")


def summary(*, login: str, status: str, gone: bool, ever: bool, totals: dict, today: int, recent: list[ReviewRow],
            stages: list[dict], here: str, days: int, now: dt.datetime, ending: Callable[[ReviewRow], str]) -> str:
    """Özet's body over the period `days` (map-customer-a §B rows 6–8, C7–C9): `totals` (`metrics.totals`), `today` how many
    reviews the period's last day holds, `recent` its newest `RECENT_ROWS` (`ReviewRow`s, the list's first), `stages`
    (`metrics.cost_by_stage`) and `ending` the pill a review that did not end as a review wears (`admin_reviews.ending`).

    TWO FIGURES OVER ONE POPULATION, every review of the period: İncelemeler (a "{n} kısmi" pill when some were partial,
    "bugün {n} inceleme" under it) and Model maliyeti with its average a review — `metrics.OUR_COST`, what the models cost
    US, a known zero on an own key. NO TAHSİL EDİLEN, NO ÇARPAN AND NO "TAHSİLAT VE MALİYET" (step 6 of the own-key program,
    PR 4): work on an own key is billed nothing, so they would be a charge and a ratio of a price nobody pays.

    A PERIOD WITH NO REVIEW draws its figures and ONE empty state in place of the lists: the period's own sentence for an
    account reviewed before it (`ever`), else the account's by its standing (`nothing_yet`)."""
    reviews, cost = int(totals["reviews"]), float(totals["dollars"])
    partial = kit.pill(tx("{n} partial", n=_n(totals["partial"])), tone="attn") if totals["partial"] else ""
    said_today = tx("1 review today") if today == 1 else tx("{n} reviews today", n=_n(today))

    def per(avg: Optional[float]) -> str:
        return tx("{usd} per review", usd=fmt.usd(avg)) if avg is not None else tx("no priced review")

    reviewed = kit.metric(tx("Reviews"), _n(reviews), said_today, pill=partial)
    spent = kit.metric(tx("Model cost"), fmt.usd(cost), per(totals["avg_dollars"]))
    cards = kit.metrics([reviewed, spent])
    if not reviews:
        sentence = tx("No review in the last {days} days.", days=_n(days)) if ever else nothing_yet(status, gone)
        return cards + kit.card(kit.empty(sentence, icon="inbox"))
    rows = [admin_reviews.review_line(r, href=f"{here}/r/{r.review_id}", title=None, now=now, ending=ending(r))
            for r in recent]
    table = kit.table(admin_reviews.table_head(), rows, caption=tx("Reviews, newest first"),
                      cols=list(admin_reviews.COLUMNS))
    newest = kit.section(tx("Recent reviews"), kit.card(table, kind="tbl"), id="mst-h-recent",
                         link=(tx("See all"), f"{here}?tab=reviews&days={int(days)}"))
    by_stage = kit.section(tx("Cost by stage"), stage_card(stages, days=days), id="mst-h-stages")
    return cards + newest + by_stage + kit.row_links()


# --- Ödemeler ------------------------------------------------------------------------------------------------------------

def payment_amount(amount: object, currency: str) -> str:
    """A payment's amount, as markup: dollars as the page prints dollars; another currency (a refused checkout can carry
    one) as its own code, never behind a `$`."""
    return fmt.usd(amount) if currency == "USD" else f"{fmt.number(float(amount), 2)} {kit.e(currency)}"


def payment_state(status: object) -> tuple[str, str]:
    """A Paddle transaction's state as `(word, tone)`, in the words a customer was told: Ödendi, a checkout started, a card
    refused, a payment nothing matched. A STATUS THIS TABLE HAS NO WORD FOR (`completed`, a payment Paddle confirmed before
    its credit landed) READS "not completed" and never its stored key, which the card keeps on a tooltip."""
    state = {"credited": (tx("Paid"), "ok"), "created": (tx("checkout started"), ""),
             "refused": (tx("the card was refused"), "attn"), "orphan": (tx("paid, and we cannot match it"), "attn")}
    return state[status] if status in state else (tx("not completed"), "")


def balance_tab(*, payments: str) -> str:
    """The balance's tab, "Ödemeler" (spec §5.2; step 6 of the own-key program, PR 4; the tab is named so, `tab_label`): the
    payments (`payments`, markup: `payments_card`) under `mst-h-pay`, which are history and stay. The balance, what it
    lasts and its movements described a meter no work is gated by, and left with the flag."""
    return kit.section(tx("Payments"), payments, id="mst-h-pay")


def payments_card(rows: list, *, fee: Optional[Decimal], fee_days: int, now: dt.datetime,
                  capped: Optional[int] = None) -> str:
    """"Ödemeler": a list card, one row per `records.payments_for` row `(transaction_id, status, amount_usd, currency,
    created_at, completed_at, login)` — its day (when it was completed, an unfinished one's when it was started; its
    focusable tooltip says when the checkout started and when it finished, or that it never did, to the minute)
    and "Paddle ile bakiye yükleme" with Paddle's transaction id on that line's focusable tooltip, then its state in
    the customer's words (`payment_state`) with the stored key on the pill's tooltip, never as text, and its
    amount with its currency (`payment_amount`); line 2 is who checked out (`login`), the answer a support
    or a fraud question needs (fix round 1, C1) — "—" where Paddle named nobody. No card digits (D3: none are stored).

    THE FOOT IS PADDLE'S OWN REPORTED FEE over the last `fee_days` (`fee`, `records.paddle_fees`), NEVER ESTIMATED, or "no
    fee recorded" for `None` — a statement about our record (no credited payment in the window, or none that carried a
    fee), never a claim about what Paddle charged. A LIST THAT STOPPED SAYS SO: `capped` is how many were kept when there
    were more (`PAYMENTS_MOST`)."""
    lines = []
    for txn, status, amount, currency, created, completed, login in rows:
        word, tone = payment_state(status)
        raw = "" if status is None else str(status)
        # WHEN IT STARTED AND WHEN IT FINISHED, OR THAT IT NEVER DID, on the day's tooltip with the hour (the old table's
        # two lines, §6.2): a checkout that never finished is the answer to "I paid and nothing happened".
        began = tx("started {when}", when=fmt.moment_text(created, now=now, clock=True))
        ended = (tx("finished {when}", when=fmt.moment_text(completed, now=now, clock=True)) if completed is not None
                 else tx("never finished"))
        day = (f'<span tabindex="0" data-tip="{kit.e(began + " · " + ended)}">'
               f'{fmt.moment(completed or created, now=now, time=False)}</span>')
        title = (f'{day} · <span tabindex="0" data-tip="{kit.e(txn)}">'
                 f'{kit.e(tx("Top-up through Paddle"))}</span>')
        # THE LINE WRAPS (`.multiline`) and is never cut: at a phone's width "1 Ekim · Paddle ile bakiye yükleme" beside the
        # pill and the amount ended in "…" (measured at 390).
        lines.append(f'<div class="lrow" role="listitem"><div class="lrow-main"><span class="lrow-title multiline">{title}</span>'
                     f'<span class="lrow-sub">{kit.e(login or "—")}</span></div><div class="lrow-meta">'
                     f'{kit.pill(word, tone=tone, tip=raw, focusable=True)}'
                     f'<span class="lrow-fig">{payment_amount(amount, currency)}</span></div></div>')
    body = (f'<div class="list" role="list">{"".join(lines)}</div>' if lines else
            kit.empty(tx("No Paddle transaction yet."), icon="inbox"))
    said = (tx("Paddle fee, last {days} days: none recorded", days=_n(fee_days)) if fee is None
            else tx("Paddle fee, last {days} days: {usd}", days=_n(fee_days), usd=fmt.usd(fee)))
    facts = [kit.e(said)] + ([kit.e(tx("The last {n} payments are shown.", n=_n(capped)))] if capped else [])
    return kit.card(body, foot=kit.card_foot(facts), kind="list")


# --- Depolar -------------------------------------------------------------------------------------------------------------

class RepoLine(NamedTuple):
    """One repository's row of Depolar, from one `metrics.by_repo` row: its reviews of the period and the newest's moment,
    what they cost (`cost`, the models), the findings shown on the pull request of those found, the findings' own
    thumbs (`up`, `down`: `None` where no scan reached a comment of it, a measured `0` otherwise), and — for a repository
    the deployment maps (`Settings.arm_repos`) — its `arm`. (And the threshold it ran at, `runs_at`, until 2026-11-24: the
    lens arms that ran one were deleted that day, and on the look's two it was `None` for every repository.)"""
    repo: str
    reviews: int
    last: dt.datetime
    cost: float
    shown: int
    found: int
    up: Optional[int]
    down: Optional[int]
    arm: Optional[str]


#: What binds a thumb to its count on Depolar's line 2, so a wrapping line never parts them.
NBSP = "\u00a0"
#: Depolar's columns: the repository takes the rest; then Gösterilen / bulunan and Model maliyeti (the head's longest,
#: "Gösterilen / bulunan", read whole at 1440 in 168px).
REPO_COLUMNS = ("", "168px", "136px")


def repo_lines(by_repo: list[tuple], *, mapped: Callable[[str], Optional[str]],
               shown: dict[str, int]) -> list[RepoLine]:
    """`metrics.by_repo`'s rows — `(repo, reviews, dollars, published, found, up, down, last)` — as Depolar's,
    the most reviews first, then by name. `mapped` is the arm the deployment maps a repository to, or `None`
    (`settings.mapped_arm`, handed in: a leaf reads no settings). `shown` is `metrics.shown_by_repo`'s count of what the
    pull request showed, per repository: the table's "Gösterilen" reads it and never the engine's `published` (every
    repository `by_repo` lists has a measured entry; a missing one is a defect and raises).

    SORTED HERE TOO, by the same key `by_repo`'s SQL orders by, so the order is this function's to state."""
    lines = []
    for repo, reviews, dollars, _published, found, up, down, last in by_repo:
        lines.append(RepoLine(repo=repo, reviews=int(reviews), last=last, cost=float(dollars),
                              shown=int(shown[repo]), found=int(found), up=None if up is None else int(up),
                              down=None if down is None else int(down), arm=mapped(repo)))
    return sorted(lines, key=lambda line: (-line.reviews, line.repo))


def _thumb(n: Optional[int]) -> str:
    """A thumb count in the reader's digits, "—" where no scan reached a comment (a measured `0` is a `0`)."""
    return "—" if n is None else _n(n)


def shown_found(shown: int, found: int) -> str:
    """"Gösterilen / bulunan 41 / 96": the words a narrow row and the card's foot say the pair in. `shown` is what the pull
    request showed (`records.SHOWN_ON_PR`), not what the engine published."""
    return tx("Shown / found {shown} / {found}", shown=_n(shown), found=_n(found))


def _repo_row(line: RepoLine, *, now: dt.datetime) -> str:
    """One repository as Depolar's row: its name over line 2 — for a mapped one its arm first ("{arm} kolu"; until
    2026-11-24 an arm a threshold acted on was followed by "· duyarlılık Yüksek", §4.6 b, and no such arm is left), then
    "{n} inceleme · son inceleme {moment} · 👍 {u} · 👎 {d}" — then the findings shown of those found (in words on a narrow
    row) and the model cost (wide rows only), with its exact amount on a focusable tooltip (`admin_reviews.figure`)."""
    arm = [tx("{arm} arm", arm=line.arm)] if line.arm is not None else []
    reviews = tx("1 review") if line.reviews == 1 else tx("{n} reviews", n=_n(line.reviews))
    last = tx("last review {moment}", moment=fmt.moment_text(line.last, now=now, time=False))
    # THE MIDDLE DOT JOINS THE LINE'S FACTS, and each thumb is its mark and its count: no sentence to translate. THE TWO
    # ARE BOUND BY A NO-BREAK SPACE: on a phone the line wraps, and "👎" ended one line with its count opening the next
    # (measured at 390).
    sub = " · ".join([*arm, reviews, last, f"👍{NBSP}{_thumb(line.up)}", f"👎{NBSP}{_thumb(line.down)}"])
    said = shown_found(line.shown, line.found)
    pair = (f'<span class="sh" aria-hidden="true">{kit.e(_n(line.shown))} / {kit.e(_n(line.found))}</span>'
            f'<span class="sh-words" aria-hidden="true">{kit.e(said)}</span><span class="sr">{kit.e(said)}</span>')
    return (f'<tr><td class="td-pr">{kit.e(line.repo)}{kit.cell_sub(sub)}</td><td class="td-sh num">{pair}</td>'
            f'<td class="num narrow-hide">{admin_reviews.figure(line.cost)}</td></tr>')


def repo_facts(totals: dict, categories: list, *, word: Callable[[str], str]) -> list[str]:
    """Depolar's card foot, as text (`repos_tab` escapes it), over the period's reviews — the population the table's rows
    split: "Faydalı bulunan %62 (👍 31 · 👎 19)" — the findings' own thumbs, one vote per comment (`metrics.totals`'
    `finding_up`/`finding_down`, the console's "Faydalı bulunan" and Etkinlik's), "—" for the share over no thumb and for a
    count no scan read — "Gösterilen / bulunan 41 / 96", and "En çok bulgu: Güvenlik (12)" over every proposed finding
    (`metrics.proposed_categories`), named only when its first row leads (`console_findings.leader`, the rule Kategoriler read),
    in the words of `word` (`panel._category_said`, handed in: a leaf may not import the panel)."""
    up = totals["finding_up"] if "finding_up" in totals else None
    down = totals["finding_down"] if "finding_down" in totals else None
    rated = up + down if up is not None and down is not None else 0
    useful = fmt.percent(100 * up / rated) if rated else "—"
    facts = [tx("Found useful {pct} (👍 {up} · 👎 {down})", pct=useful, up=_thumb(up), down=_thumb(down)),
             shown_found(int(totals["shown"]), int(totals["found"]))]
    top = console_findings.leader(categories)
    if top is not None:
        facts.append(tx("Most findings: {category} ({n})", category=word(top[0]), n=_n(int(top[1]))))
    return facts


def repos_tab(lines: list[RepoLine], *, days: int, now: dt.datetime, facts: list[str]) -> str:
    """Depolar's body (spec §5.2, R19; the prototype's `#mst-p-depolar`, drawn as the catalogue's table, customer-b D2):
    one card, its head the section's label (`mst-h-repos`), a row a repository (`repo_lines`, the most reviews first) —
    Depo · Gösterilen / bulunan · Model maliyeti — and `facts` (`repo_facts`) as its foot. A period with no review draws the
    table's empty state and no foot."""
    head = [(tx("Repository"), ""), (tx("Shown / found"), "num"), (tx("Model cost"), "num narrow-hide")]
    empty = kit.empty(tx("No review in the last {days} days.", days=_n(days)), icon="inbox")
    table = kit.table(head, [_repo_row(line, now=now) for line in lines],
                      caption=tx("Findings shown and model cost by repository, the most reviewed first"),
                      cols=list(REPO_COLUMNS), empty=empty)
    card = kit.card(table, head=kit.card_head(tx("By repository"), qualifier=tx("last {days} days", days=_n(days)),
                                              id="mst-h-repos"),
                    foot=kit.card_foot([kit.e(f) for f in facts]) if lines and facts else "", kind="tbl")
    return f'<section class="sec" aria-labelledby="mst-h-repos">{card}</section>'


# --- Teslimatlar ---------------------------------------------------------------------------------------------------------

#: How many of the day's deliveries Teslimatlar opens with and each "Daha fazla göster" adds: a call (§9.2), as İş kuyruğu's
#: `admin_queue.BATCH` is, that does not wait on §7.4's read of how many deliveries an account receives a day.
DELIVERY_BATCH = 20
#: Teslimatlar's columns, the prototype's (`#mstDeliv`): Olay · Depo · PR (the rest) · Durum · Deneme · Zaman — no İşlem: a
#: retry is İş kuyruğu's, one link away ("Kuyruğa git").
DELIVERY_COLUMNS = ("144px", "", "128px", "96px", "120px")
#: More than `admin_queue.shown_of`'s nine digits can ask for: `delivery_n` reads `?n=` before the day is counted, and the
#: read that lists the day stops at the day's own count.
_ANY_COUNT = 10**9


def delivery_batch_for(place: int, asked: int = DELIVERY_BATCH, *, total: int) -> int:
    """The `?n=` that draws row `place` (0 for the first): whole batches, so the address a row is opened at is one the tab's own
    "Daha fazla göster" would have reached, and never fewer than the `asked` the address already named.

    THE CEILING IS THE DAY'S OWN ROW COUNT: never more than the whole batches that hold the `total` rows the day has, so an
    `?n=` of nine nines on a search link is not carried into the address it is sent on to (the tab itself still reads any `?n=`
    it is handed, `delivery_n`, and stops at the day's count). `place` is a row of the day, so it never exceeds the ceiling."""
    needed = (int(place) // DELIVERY_BATCH + 1) * DELIVERY_BATCH
    most = -(-int(total) // DELIVERY_BATCH) * DELIVERY_BATCH
    return min(max(int(asked), needed), max(most, needed))


def delivery_n(asked: str) -> int:
    """How many of the day's deliveries an address asks for (`?n=`): İş kuyruğu's one reading (`admin_queue.shown_of`) at
    `DELIVERY_BATCH` — a positive number in ASCII digits, else a batch."""
    return admin_queue.shown_of(asked, _ANY_COUNT, batch=DELIVERY_BATCH)


#: SOME OF THE STATES THE FRONT DOOR SETTLES ITSELF FOR AN ACCOUNT THAT IS LET IN: the daily cap, a delivery with no trigger, a
#: fork from outside, our own comment and a duplicate head. `webhook._queue` writes `installation_id` with `pending` alone, so
#: none of them names an installation and none is on an account's page; İş kuyruğu's last day holds them. NOT ALL OF THEM: a
#: merge recorded, an installation recorded, an installation nobody knows and a forged signature are settled at the door with no
#: installation as well, so the card's (i) says "for example", in every language, over this list and not "these". Named once, for
#: the card, so the words it lists are the states' own (`delivery_words.state_text`) and not a copy that drifts.
DOOR_SETTLED = (states.STATE_CAPPED, states.STATE_NO_TRIGGER, states.STATE_OUTSIDER, states.STATE_BOT_LOOP,
                states.STATE_DUPLICATE)


def _day_words(day: dt.date, *, now: dt.datetime) -> tuple[str, str]:
    """`(the card's title, the empty day's sentence)` for the UTC `day`: "Bugün gelenler" / "Bugün bu kuruluma kuyruğa alınan
    teslimat yok.", yesterday's, or a dated day's in the words a day is said in everywhere (`fmt.moment_text`, the UTC day's
    own). THE EMPTY SENTENCE NAMES ITS POPULATION — the deliveries QUEUED for this installation — because the page does not
    list what the front door settled itself (`DOOR_SETTLED`), so "no delivery came" would say more than the page knows."""
    today = fmt.utc_day(now)
    if day == today:
        return tx("Arrived today"), tx("No delivery was queued for this installation today.")
    if day == today - dt.timedelta(days=1):
        return tx("Arrived yesterday"), tx("No delivery was queued for this installation yesterday.")
    named = fmt.moment_text(dt.datetime.combine(day, dt.time(), dt.timezone.utc), now=now, time=False)
    return tx("Arrived on {day}", day=named), tx("No delivery was queued for this installation on {day}.", day=named)


def _population_info() -> str:
    """The deliveries card's (i): which deliveries the list holds and where the rest are. The door's own decisions
    (`DOOR_SETTLED`, worded as the queue words them) name no installation, so they are İş kuyruğu's last day and not here."""
    return kit.info(tx("The deliveries queued for this installation and, while it waits for approval, the pull requests held "
                       "for it. A delivery settled the moment it arrived (for example {states}) names no installation and is "
                       "not listed here; the last day of them is in {queue}, under {tab}.",
                       states=fmt.and_list([delivery_words.state_text(s) for s in DOOR_SETTLED]),
                       queue=language.t("nav.queue"), tab=tx("Last {hours} hours", hours=metrics.SETTLED_HOURS)),
                    name=tx("Which deliveries are listed?"))


def deliveries_tab(rows: list[metrics.QueueRow], *, total: int, day: dt.date, last: Optional[dt.datetime],
                   now: dt.datetime, queue_href: str, more_href: Optional[str]) -> str:
    """Teslimatlar's body (spec §5.2, the prototype's `#mst-p-teslim`): one table card, the section labelled by its head
    (`mst-h-deliveries`) — "Bugün gelenler" (yesterday's, or a dated day's, for an address that names another UTC `day`)
    with how many the day holds (`total`) and "Kuyruğa git" (`queue_href`) at the right — a row a delivery
    (`metrics.deliveries_on`'s `rows`), and "Daha fazla göster" to `more_href` while the day holds more.

    A ROW IS İŞ KUYRUĞU'S (`admin_queue.delivery_row`, with no İşlem cell): the delivery's id on line 2, the reason under
    every row that carries an error — a failed one, or one waiting for another try (customer-b D14) — and the error's own
    first characters under that; a state is its word with the raw key on a tooltip; a repo-diary job is named by its kind;
    the hour kept on a day that is not today.

    AN EMPTY DAY SAYS WHEN THE LAST QUEUED DELIVERY CAME (`last`, the installation's newest of all time), or that none ever
    was, in the card's foot: a quiet account and an intake that stopped reaching it read alike as an empty table, and the
    foot is what tells them apart. EVERY SENTENCE NAMES ITS POPULATION, the deliveries QUEUED for this installation: what the
    front door settled itself (`DOOR_SETTLED`) names no installation and is not in the list, so the page never says that
    nothing "came" — the card's (i) says which deliveries it holds and where the others are."""
    title, nothing = _day_words(day, now=now)
    count = tx("1 delivery") if total == 1 else tx("{n} deliveries", n=_n(total))
    head = [(tx("Event"), ""), (tx("Repo · PR"), ""), (tx("State"), "num"), (tx("Tries"), "num"), (tx("Time"), "num")]
    lines = [admin_queue.delivery_row(r, now=now, index=i, action=None, clock=True) for i, r in enumerate(rows)]
    table = kit.table(head, lines, caption=tx("The day's deliveries, the latest first"), cols=list(DELIVERY_COLUMNS),
                      empty=kit.empty(nothing, icon="inbox"))
    foot = ("" if rows else kit.card_foot([kit.e(
        tx("Last queued delivery: {moment}", moment=fmt.moment_text(last, now=now, clock=True)) if last is not None
        else tx("No delivery was ever queued for this installation."))]))
    card = kit.card(table + kit.more(more_href, label=tx("Show more")),
                    head=kit.card_head(title, qualifier=count, id="mst-h-deliveries", right=(
                        f'<span class="ch-end">{kit.link(tx("Go to the queue"), queue_href, arrow=True)}'
                        f'{_population_info()}</span>')),
                    foot=foot, kind="tbl")
    return f'<section class="sec" aria-labelledby="mst-h-deliveries">{card}</section>'


# --- Ayarlar --------------------------------------------------------------------------------------------------------------

def _product_row(*, action: str, hidden: str, product: Optional[str], ultra_selectable: bool, ultra_off: bool) -> str:
    """"Ürün": diffox · diffox ultra as the console's radios in a form that saves itself (`console_settings.product_radios`),
    or `""` where there is no choice to draw — the box serves no diffox ultra and the account stores none. Its help, for an
    account that stores ultra on a box that stopped serving it (`ultra_off`), is what it runs as instead — the console's own
    sentence. (Otherwise it was the rule of the book that priced the product, until nothing was charged: cleanup 8d.)"""
    radios = console_settings.product_radios(product=product, ultra_selectable=ultra_selectable, manager=True,
                                             label_id="mst-product")
    if radios is None:
        return ""
    form = console_settings.instant_form(action, hidden, "product", radios)
    return kit.frow(tx("Product"), form, help=console_settings.ultra_off_sentence() if ultra_off else "",
                    label_id="mst-product")


def _language_row(*, action: str, hidden: str, lang: str) -> str:
    """"İnceleme dili": the language a review is written in, from the console's options (`review_languages`: the
    deployment's own first, then each language by its own name), in a form that saves itself."""
    box = kit.select("lang", console_settings.review_languages(), lang or "", id="mst-lang", describedby="mst-lang-help")
    return kit.frow(tx("Review language"), console_settings.instant_form(action, hidden, "lang", box),
                    help=tx("The language the findings are written in."), label_for="mst-lang")


def limits_card(rows: str, *, action: str, hidden: str) -> str:
    """The three ceilings in ONE form with the foot that waits for a change (`kit.form_foot`): `rows` is
    `console_settings.limits_rows` — the console's component, with the operator's "accepted today" in the daily row — and the
    form says it saves `limits`, so the page it comes back to does too. `hidden` is the token and the way back."""
    return kit.card(f'<form method="post" action="{kit.e(action)}">{hidden}<input type="hidden" name="what" value="limits">'
                    f'{rows}{kit.form_foot(tx("Save"), cancel=tx("Cancel"))}</form>')


def _internal_row(*, action: str, hidden: str, internal: bool, counted: Optional[str]) -> str:
    """"Dahili hesap": whether Growth counts this customer (`growth.counted_as`) — a switch in a form that saves itself. An
    account an operator owns or installed (`counted == "operator"`) is internal by a rule no mark can undo, so its switch is
    drawn on and disabled, with no form to post: a control that would write nothing is not offered."""
    label, ident = tx("Internal account"), "mst-internal"
    if counted == "operator":
        return kit.frow(label, kit.switch("internal", True, label=label, disabled=True, values=("1", "0")),
                        help=tx("This account counts as internal by rule."), label_id=ident)
    box = kit.switch("internal", internal, label=label, values=("1", "0"))
    return kit.frow(label, console_settings.instant_form(action, hidden, "internal", box),
                    help=tx("While on, this customer is not counted in Growth."), label_id=ident)


def durum_row(*, status: str, gone: bool, provenance_html: str, action: str, hidden: str) -> str:
    """"Durum": the standing in `standing_word`'s one vocabulary beside the hand that puts the account back to waiting for
    approval ("Onaya al", posting `status=pending`) — offered when the account is not waiting already and either still
    installed or departed and blocked (a departed row's one way back). Under the label, who set the standing and when
    (`provenance_html`, MARKUP: `panel._standing_provenance` escapes its own pieces, so it is drawn as it is and never
    escaped again) and the note on who it can name: the operator's login, or the shared token on a row older than its removal.
    `action` is the status route, `hidden` the token and the way back."""
    word, tone = standing_word(status, gone)
    again = ""
    if status != "pending" and (not gone or status == "blocked"):
        again = (f'<form method="post" action="{kit.e(action)}">{hidden}<input type="hidden" name="status" value="pending">'
                 f'<button type="submit" class="btn btn-secondary btn-sm">{kit.e(tx("Back to approval"))}</button></form>')
    note = tx("Named by GitHub login; ‘operator · shared token’ is a change made before the shared password was removed.")
    return kit.frow(tx("Status"), kit.pill(word, tone=tone) + again, lead=provenance_html, help=note, label_id="mst-status")


def _reviews_row(*, status: str, gone: bool, action: str, hidden: str) -> str:
    """"İncelemeler", the section's last row, where the prototype draws the stop: an account that is not blocked offers
    "İncelemeleri durdur" (a departed one "Hesabı engelle", with the sentence that says why blocking is how it stays out),
    opening the dialog by its address (`#stop`); a paused live account says so beside "İncelemeleri yeniden başlat", which
    posts `status=allowed`, naming the standing it was drawn for (`expect`, `records.set_status`'s compare-and-set), and asks
    for no name — a recovery is not gated; a departed account that is already blocked says a
    reinstall inherits it, and offers no restart (`records.InstallationGone`)."""
    label, ident = tx("Reviews"), "mst-reviews"
    if status != "blocked":
        if gone:
            return kit.frow(label, f'<a class="btn btn-ghost danger" href="#stop" aria-haspopup="dialog">{kit.e(tx("Block the account"))}</a>',
                            help=tx("The App is already gone from this account, so nothing is running. Blocking is what a "
                                    "reinstall inherits — it is how the account stays out."), label_id=ident)
        return kit.frow(label, f'<a class="btn btn-ghost danger" href="#stop" aria-haspopup="dialog">{kit.e(tx("Stop reviews"))}</a>',
                        help=tx("Once stopped, new pull requests are not reviewed; the settings and the history stay."),
                        label_id=ident)
    # THE PAGE'S ONE VOCABULARY (`standing_word`): a departed account is Ayrıldı here as in the head and Durum, whatever its
    # standing was — the sentence says what the pill cannot, that it is blocked.
    word, tone = standing_word(status, gone)
    if gone:
        return kit.frow(label, kit.pill(word, tone=tone), help=tx("Blocked; a reinstall inherits the block."), label_id=ident)
    restart = (f'<form method="post" action="{kit.e(action)}">{hidden}<input type="hidden" name="status" value="allowed">'
               f'<input type="hidden" name="expect" value="{kit.e(status)}">'
               f'<button type="submit" class="btn btn-secondary">{kit.e(tx("Restart reviews"))}</button></form>')
    return kit.frow(label, kit.pill(word, tone=tone) + restart,
                    help=tx("Paused: new pull requests are not being reviewed."), label_id=ident)


def stop_dialog(*, login: str, action: str, hidden: str, error: str = "", typed: str = "", gone: bool = False) -> str:
    """The stop's dialog (`#stop`, opened by its address with no script), asking for the account's own name: what stopping
    does and keeps, today's sentence about the deliveries already accepted and what a reinstall inherits, then the field
    "Onaylamak için {login} yazın" and the foot — Vazgeç and the one danger button, which carries the name it waits for
    (`data-confirm-name`). THE ROUTE CHECKS THE NAME (`panel._set_status`); `CONFIRM_NAME_SCRIPT` only enables the button once
    the field holds it, so with no script the button is enabled and a wrong name is refused on the server.

    A REFUSED NAME COMES BACK HERE (`error`, `flash`'s `stop-unnamed`): its sentence under the field, what was typed in it
    again (`typed`, escaped by `kit.input`) and the focus on it; closing the dialog takes `done` and `confirm` out of the
    address. `gone` is a departed account, whose block is what a reinstall inherits and has nothing in flight to drop."""
    label = f'<label class="field-label" for="stop-confirm">{kit.e(tx("To confirm, type {login}", login=login))}</label>'
    box = kit.input("confirm", typed if error else "", id="stop-confirm", autofocus=bool(error), spellcheck=False)
    field = kit.field(label + box, error=error)
    if gone:
        title, button = tx("Block {login}?", login=login), tx("Block the account")
        says = (f'<p>{kit.e(tx("The App is already gone from this account, so nothing is running. Blocking is what a "
                              "reinstall inherits — it is how the account stays out."))}</p>')
    else:
        title, button = tx("Stop reviews for {login}?", login=login), tx("Stop reviews")
        says = (f'<p>{kit.e(tx("New pull requests are not reviewed. The settings and the history stay as they are; you can "
                              "restart reviews."))}</p>'
                f'<p>{kit.e(tx("Reviews stop at once, and the deliveries already accepted are dropped rather than reviewed. "
                              "A reinstall inherits the block; allowing again hands the newest pull request back."))}</p>')
    body = (f'<form method="post" action="{kit.e(action)}" id="stop-form">{hidden}'
            f'<input type="hidden" name="status" value="blocked">{says}{field}</form>')
    foot = (f'<a class="btn btn-secondary" href="#" data-close>{kit.e(tx("Cancel"))}</a>'
            f'<button type="submit" class="btn btn-danger" form="stop-form" data-confirm-name="{kit.e(login)}">'
            f'{kit.e(button)}</button>')
    return kit.dialog("stop", title, body, foot=foot, forget=("done", "confirm")) + f"<script>{kit.CONFIRM_NAME_SCRIPT}</script>"


#: The standing each toast of a standing writer claims the account is in now (`flash`'s `stopped`, `restarted` and `set-pending`).
_STANDING_OF = {"stopped": "blocked", "restarted": "allowed", "set-pending": "pending"}


def standing_said(key: Optional[str], status: str, gone: bool, login: str) -> Optional[flash.Flash]:
    """The flash of a standing writer for the address's `key` about the account `login`, or `None`: handed to `flash.message`
    with a `value` only while the account's STORED `status` is what the key claims (stopped: blocked; restarted: allowed;
    set-pending: pending) — and `status-gone` only while GitHub has uninstalled it (`gone`). The address names a key and the
    page everything else, so a link carrying `done=stopped` for an account that runs says nothing; and `flash` draws these keys
    ONLY for the operator's page (`operator=True`, with a value the page hands), so the customer's pages say nothing for them either. A
    toast for the first three, the page's one notice for `status-gone` (`kit.bad_notice`). Ayarlar and Müşteriler read it."""
    if key == "status-gone":
        return flash.message(key, value=status, operator=True) if gone else None
    return (flash.message(key, account=login, value=status, operator=True)
            if key in _STANDING_OF and _STANDING_OF[key] == status else None)


def saved_said(key: Optional[str], *, product: Optional[str], lang: Optional[str], counted: Optional[str]) -> Optional[flash.Flash]:
    """The toast of a settings writer for the address's `key` — "Ayar kaydedildi: Deutsch" — naming the value the ROW holds
    (`product` and `lang` as stored, `counted` as `growth.counted_as` reads it), never the address's: a copied link says what
    the account is set to now, or nothing for a key that names no setting here. `saved-limits` says only that the ceilings
    were stored (the console's marker)."""
    if key == "saved-product":
        value = products.NAMES[product if product in products.NAMES else ""]
    elif key == "saved-lang":
        names = dict(console_settings.review_languages())
        value = names[lang] if lang in names else names[""]
    elif key == "saved-internal":
        value = tx("Internal account on") if counted in ("operator", "marked") else tx("Internal account off")
    elif key == "saved-limits":
        value = "limits"
    else:
        return None
    return flash.message(key, value=value, operator=True)


def settings_tab(*, action_base: str, hidden: str, login: str, status: str, gone: bool, product: Optional[str],
                 ultra_selectable: bool, ultra_off: bool, lang: str, internal: bool,
                 counted: Optional[str], provenance: str, limits: str, flashed: Optional[str], typed: str = "") -> str:
    """Ayarlar' body, three sections (customer-b D8) and the stop's dialog after them.

    `action_base` is the account's address (`…/admin/i/{id}`): the settings, the internal mark and the status routes hang off
    it. `hidden` is the page's token and the way back (`back=settings`, the period), markup. `product` is the stored default
    product (`None` or `""`: the box's own), `ultra_selectable` whether the box serves diffox ultra and `ultra_off` whether a
    stored ultra runs as diffox here. `internal` is whether Growth counts the account
    as internal and `counted` how (`growth.counted_as`: `"operator"` is the rule that locks the switch). `provenance` is who set
    the standing, MARKUP (`panel._standing_provenance`), and `limits` the ceilings' card (`limits_card`). `flashed` is the
    address's flash key and `typed` the name it came back with: `stop-unnamed` draws its sentence in the dialog."""
    rows = [_product_row(action=f"{action_base}/settings", hidden=hidden, product=product, ultra_selectable=ultra_selectable,
                         ultra_off=ultra_off),
            _language_row(action=f"{action_base}/settings", hidden=hidden, lang=lang)]
    review = kit.section(tx("Reviewing"), kit.card(kit.frows([r for r in rows if r])), id="mst-h-review")
    ceilings = kit.section(tx("Review limits"), limits, id="mst-h-limits")
    status_route = f"{action_base}/status"
    account = kit.section(tx("Account"), kit.card(kit.frows([
        _internal_row(action=f"{action_base}/internal", hidden=hidden, internal=internal, counted=counted),
        durum_row(status=status, gone=gone, provenance_html=provenance, action=status_route, hidden=hidden),
        _reviews_row(status=status, gone=gone, action=status_route, hidden=hidden)])), id="account")
    # THE SCRIPT STANDS AFTER THE LAST FORM THAT SAVES ITSELF (`kit.INSTANT_SCRIPT` wires the `form[data-instant]` the page
    # holds when it runs): the product and the language are above the limits, the Growth mark below them, so it is not the first
    # section's — a mark's form drawn after it kept its Kaydet.
    wired = f"<script>{kit.INSTANT_SCRIPT}</script>"
    refused = flash.message(flashed, operator=True) if flashed == "stop-unnamed" else None
    dialog = (stop_dialog(login=login, action=status_route, hidden=hidden, error=refused.text if refused else "", typed=typed,
                          gone=gone) if status != "blocked" else "")
    return review + ceilings + account + wired + dialog


def page(*, head: str, body: str, dialogs: str) -> str:
    """The page (`kit.page(ROUTE, …)`): the head, the tab's body, and the dialogs the head's hands open."""
    return kit.page(ROUTE, head + body + dialogs)
