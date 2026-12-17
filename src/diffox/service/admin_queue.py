"""İş kuyruğu: the operator's queue page (premium panels S4, Task 5; spec §4.5 `operasyon-kuyruk`, §5.2, §6.2; drawn as the
design of 2026-11-14, `Operasyon-Kuyruk`).

THE PAGE: its name; four figures (`figures`: what needs a hand, what waits, the last day, what the queue gave up on); the
last day as one split bar with its key (`_day_card`); then ONE card — the three tabs (El atılacak, Bekleyen, Son 24 saat)
and the record search in its first row, and under them one table of Olay · Depo · PR · Durum · Deneme · İşlem · Zaman;
and, under any tab but Bekleyen, "Sıradakiler", the next few in the order they arrived. What each tab lists is
`metrics.queue_list`'s, what each number counts is `metrics.queue_counts`'s, and the words are `delivery_words`': this
module only draws what the route read, and reads nothing itself.

THE PAGE DRAWS NO ACTION THE PRODUCT LACKS (the plan's "What the maps found"): the one hand is `requeue_form`, on a failed
delivery less its three refusals. A stalled delivery shows its state and has no button — a worker holds a job inside its
transaction, and stopping one needs a cancellation the worker does not have.

A TAB'S NUMBER IS ITS LIST'S LENGTH. The tab being drawn prints the count its own list came back with
(`QueueData.total`, read in the statement that read the rows); the other tab prints `queue_counts`'. The figures and the
24-hour card above the tabs do not change with them: the settled states of `queue_counts`, and "in progress" the deliveries
a worker holds among the oldest `IN_FLIGHT_PROBE` that could be held (`QueueData.in_flight`) — ONE population under every tab and
every `?n=`, said "at least" when the queue holds more than the probe reaches.

A STATE A WORKER HOLDS IS DRAWN AS ONE. A live claim is uncommitted, so its row reads `pending` to every other connection
(`queue.in_flight`); the page shows it under "İşleniyor" in the word for `claimed`, never as "Bekliyor" beside the head
that says a worker has it.

A ROW WAITING ITS TIME IS DRAWN AS ONE. A diary job that met a rate limit, or a push waiting out its fold, carries its
own `not_before` (`states.NOT_WAITING`): it is Bekleyen's and never "takılı", and its Zaman says when its wait ends.

A DELIVERY THE PAGE CANNOT READ STILL DRAWS: a body that names no pull request prints the account's login or "—", a
forgotten body has no retry, and an error is cut and escaped (`delivery_words.reason`).

A LEAF MODULE: it imports `kit`, `fmt`, `delivery_words`, `metrics` and `states`, and nothing of `ui`, `console` or `panel`.
`delivery_row` is also Teslimatlar's row.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import NamedTuple, Optional
from urllib.parse import quote

from diffox.service import delivery_words, fmt, kit, language, metrics, states
from diffox.service.language import tx

ROUTE = "operasyon-kuyruk"
#: The tabs, in order: what needs a hand, what waits, what came to rest in the last day. The queue's own list.
VIEWS = metrics.QUEUE_VIEWS
#: How many rows a tab opens with and each "Daha fazla göster" adds: the prototype's, a call (§9.2) that does not wait on
#: the production reads §7.4 asks for.
BATCH = 10
#: How many of Bekleyen's first rows "Sıradakiler" lists under another tab: the design's five.
NEXT_SHOWN = 5
#: How many of the oldest deliveries a worker could hold (`pending` or `claimed`) the card asks `queue.in_flight` about, whichever
#: tab is drawn and however many rows it lists: a worker takes the oldest claimable one, so a live claim is among the first few,
#: and the probe takes a row lock (given back) for each. A call. When the queue holds more than this the card says "at least".
IN_FLIGHT_PROBE = 200

#: ASCII digits and no more than nine of them: `\d` also matches the digits of other scripts, which `int()` reads and the
#: address would carry back as typed, and a longer run is no number a list of deliveries has.
_DIGITS = re.compile(r"[0-9]{1,9}")


def view_of(asked: str) -> str:
    """The tab an address asks for; anything else is the first."""
    return asked if asked in VIEWS else VIEWS[0]


def shown_of(asked: str, total: int, *, batch: int = BATCH) -> int:
    """How many rows an address asks for: `batch` — `BATCH` here — unless it names a positive number in ASCII digits, and
    never more than the `total` the view holds. Etkinlik's accounts table reads its `?n=` here too, at its own batch."""
    n = int(asked) if _DIGITS.fullmatch(asked or "") and int(asked) > 0 else batch
    return min(n, total)


def state_cell(raw: str, *, stalled: bool = False) -> str:
    """A delivery's state as the table draws it. `done` is the usual outcome and plain text, with no tooltip; a stalled
    delivery is orange, because nothing will finish deciding it; any other state is a pill whose tone and sentence come
    from `delivery_words`. The raw key rides in the tooltip of every pill and is never the visible word."""
    if stalled:
        return kit.pill(delivery_words.stalled_text(), tone="attn", tip=raw)
    if raw == states.STATE_DONE:
        return kit.e(delivery_words.state_text(raw))
    return kit.pill(delivery_words.state_text(raw), tone=delivery_words.state_tone(raw),
                    sr=delivery_words.state_sr(raw), tip=raw)


def _tries(n: int) -> str:
    return tx("1 try") if n == 1 else tx("{n} tries", n=fmt.number(n))


def _target(r: metrics.QueueRow) -> str:
    """Depo · PR: the repository muted and the pull request after it, as `delivery_words.target_text` says it, and the
    login or a dash where a delivery names no pull request."""
    if r.repo and r.pr is not None:
        return f'<span class="pr-no">{kit.e(r.repo)} · </span>#{int(r.pr)}'
    return kit.e(delivery_words.target_text(r.repo, r.pr, r.login))


def _reason_lines(last_error: Optional[str]) -> str:
    """The muted lines under a delivery that carries an error — a failed one, or one waiting for another try: the reason in
    words, and, where a sentence stood for the error, the error's own first characters under it. That is the record a
    person searches the journal for (§5.2); an error nobody has worded is those characters alone, once."""
    text = (last_error or "").strip()
    if not text:
        return ""
    sentence, record = delivery_words.reason(text), text[:delivery_words.REASON_CHARS]
    return kit.cell_sub(sentence) + (kit.cell_sub(record) if sentence != record else "")


def _when(r: metrics.QueueRow, *, now: dt.datetime, clock: bool) -> str:
    """Zaman: the row's moment (`metrics.QueueRow.at`), and for a row still waiting out its own `not_before` the moment
    its wait ends, said as one — "not before today 15:00 UTC" — with its hour whatever the day: a time to come is read
    for the hour. Text in the server's UTC (`fmt.moment_text`), as every sentence that carries a moment is."""
    if r.waiting:
        return kit.e(tx("not before {moment}", moment=fmt.moment_text(r.at, now=now, clock=True)))
    return fmt.moment(r.at, now=now, clock=clock)


def delivery_row(r: metrics.QueueRow, *, now: dt.datetime, index: int, action: Optional[str] = "",
                 clock: bool = False) -> str:
    """One delivery as a row of the table, `<tr id="d-{index}">` (a long log lands a batch's "more" on the first row it
    adds). Olay with its tries, only in a narrow row; Depo · PR with the delivery's id under it, never cut because it is
    matched against the journal, and the reason under that; Durum; Deneme; İşlem (`action`, markup the caller built);
    Zaman (`clock` keeps the hour on a day that is not today, for a log; `_when`).

    REUSED BY TESLİMATLAR (`admin_account.deliveries_tab`), whose table has no İşlem column — the prototype's five,
    a retry being İş kuyruğu's — so `action=None` draws no cell for it, where `""` draws the column's empty cell."""
    event = kit.e(delivery_words.event_text(r.event, r.action, r.kind))
    tries = kit.e(_tries(r.attempts))
    act = "" if action is None else f'<td class="td-res num">{action}</td>'
    return (f'<tr id="d-{int(index)}">'
            f'<td class="td-repo">{event}<span class="narrow-only"> · {tries}</span></td>'
            f'<td class="td-pr">{_target(r)}{kit.cell_sub(r.delivery_id)}{_reason_lines(r.last_error)}</td>'
            f'<td class="td-cost">{state_cell(r.state, stalled=r.stalled)}</td>'
            f'<td class="num narrow-hide"><span aria-hidden="true">{kit.e(fmt.number(r.attempts))}</span>'
            f'<span class="sr">{tries}</span></td>'
            f'{act}<td class="td-when num">{_when(r, now=now, clock=clock)}</td></tr>')


def requeue_form(r: metrics.QueueRow, *, base: str, token_html: str, view: str) -> str:
    """"Yeniden dene" for a delivery the queue gave up on, and for no other: a POST of the page's own token and the tab it
    was pressed on, to the delivery's id quoted whole (a job's id carries `/` and `:`). A row whose body was forgotten has
    nothing to run again, one that names no installation has nobody to write the attempt to, and a kind the queue does
    not put back (`states.NOT_REQUEUED_KINDS`, a repo-diary backfill chunk) is run again its own way — the three
    refusals of `queue._REQUEUE`, so the button and the write agree."""
    if (r.state != states.STATE_FAILED or r.forgotten or r.installation_id is None
            or r.kind in states.NOT_REQUEUED_KINDS):
        return ""
    address = f"{base}/admin/deliveries/{quote(r.delivery_id, safe='')}/requeue"
    return (f'<form class="inline" method="post" action="{kit.e(address)}">{token_html}'
            f'<input type="hidden" name="view" value="{kit.e(view)}">{kit.retry_button(tx("Try again"))}</form>')


class QueueData(NamedTuple):
    """What the route read for one render: `queue_counts`' answer, the view's first `shown` rows and the view's whole count
    (`queue_list`, one statement), the ids among the pending ones a worker holds (`queue.in_flight`), how many accounts
    waiting for approval have a pull request queued behind the gate, the three spans of what the queue gave up on (this
    week, the last `days`, all time) and `days`, the window a link may ask for. `in_flight_partial` says the probe stopped at
    `IN_FLIGHT_PROBE` with more deliveries behind it, so `in_flight` is a floor."""
    counts: dict
    rows: "list[metrics.QueueRow]"
    total: int
    in_flight: "set[str]"
    waiting_accounts: int
    spans: "tuple[int, int, int]"
    days: int
    in_flight_partial: bool = False
    #: Bekleyen's first `NEXT_SHOWN` rows, read only when another tab is drawn ("Sıradakiler"): under Bekleyen the table
    #: itself is that list, and a second copy of its head would be the same rows twice.
    next_rows: "tuple[metrics.QueueRow, ...]" = ()


def _href(base: str, view: str, *, n: Optional[int] = None, anchor: str = "") -> str:
    return f"{base}/admin/queue?view={view}" + (f"&n={n}" if n is not None else "") + anchor


def _settled_words(n: int) -> str:
    return tx("1 delivery settled") if n == 1 else tx("{n} deliveries settled", n=fmt.number(n))


def age(seconds: Optional[float]) -> str:
    """How long the oldest pending delivery has waited, from `metrics.queue_counts`' `oldest_s` (Bekleyen's own set, the
    repo diary's jobs left out): "—" when no such delivery waits, seconds under a minute, minutes past. One spelling for
    this page's figure, Özet's line and Etkinlik's card (`admin_overview` reads it here: it imports this module)."""
    if seconds is None:
        return "—"
    n = fmt.number(round(seconds)) if seconds < 60 else fmt.number(round(seconds / 60))
    return tx("{s}s", s=n) if seconds < 60 else tx("{n} min", n=n)


def oldest_words(oldest_s: Optional[float], *, pending: int, empty: str) -> str:
    """The queue's word for its oldest pending delivery: its age (`age`); with no age and deliveries `pending`, that only
    the repo diary's jobs wait — the age leaves those out, so a pending row it does not read is one of theirs (a
    `not_before` is the diary's alone) — never the queue's word for no delivery at all; and `empty` when none pends. One
    sentence for this page's Bekleyen figure and Etkinlik's card, which say an empty queue apart."""
    if oldest_s is not None:
        return tx("oldest {age}", age=age(oldest_s))
    return tx("only diary jobs waiting") if pending else empty


def figures(data: QueueData) -> list[str]:
    """The page's four figures, the same under every tab (`metrics.queue_counts`, and the three spans the route read):

    El bekleyen — El atılacak's count, and under it its two halves, what the queue gave up on this week and what is stalled,
    in the attention ink while either is more than nothing; Bekleyen — the tab's count, the age of its oldest
    (`oldest_words`) and how many of the oldest a worker holds now ("at least" when the probe stopped short); the last
    `metrics.SETTLED_HOURS` hours — what came to rest, and how many of the done ones a worker finished on its first try
    (`first_try`, read with the count it stands under); Vazgeçilen — what the queue stopped retrying this week
    (`metrics.ATTENTION_DAYS`, El atılacak's own span), the window's count beside it and all time behind its (i).

    THE TWO HALVES ADD UP TO THE FIGURE THEY STAND UNDER: "failed" is `attention` less `stranded`, the two counts of one read
    (`queue_counts`), never the week's give-ups read apart (`spans`), which a delivery arriving between two statements
    could set one off."""
    counts = data.counts
    hand, stalled = int(counts["attention"]), int(counts["stranded"])
    halves = " · ".join((tx("{n} failed", n=fmt.number(max(hand - stalled, 0))), tx("{n} stalled", n=fmt.number(stalled))))
    pending = int(counts["pending"])
    held = (tx("in progress now: at least {n}", n=fmt.number(len(data.in_flight))) if data.in_flight_partial
            else tx("in progress now {n}", n=fmt.number(len(data.in_flight))))
    waits = oldest_words(counts["oldest_s"], pending=pending, empty=tx("nothing waiting"))
    settled = sum(counts["settled"].values())
    first = (tx("{n} done on the first try", n=fmt.number(int(counts["first_try"]))) if settled
             else tx("no delivery came to rest"))
    week, window, ever = data.spans
    gave_up = f'{tx("this week")} · {tx("in the last {days} days", days=data.days)} {fmt.number(window)}'
    return [kit.metric(tx("Waiting for a hand now"), fmt.number(hand), halves, attn=hand > 0),
            kit.metric(tx("Pending"), fmt.number(pending), f"{waits} · {held}"),
            kit.metric(tx("Last {hours} hours", hours=metrics.SETTLED_HOURS), fmt.number(settled), first),
            kit.metric(tx("Given up on"), fmt.number(week), gave_up,
                       info=(tx("Deliveries the queue stopped retrying. All time: {n}.", n=fmt.number(ever)),
                             tx("What does given up on count?")))]


def _day_card(data: QueueData) -> str:
    """The last day's deliveries in one card, above the tabs and the same under each: how many came to rest, as a split
    bar of Tamamlandı · Yinelenen · Başarısız · Diğer (every other state a delivery can rest in, named in the card's (i))
    and its key. What is in progress, what is stalled and what the queue gave up on are the figures' above it."""
    settled = data.counts["settled"]
    total = sum(settled.values())
    done, dup, failed = (settled.get(k, 0) for k in (states.STATE_DONE, states.STATE_DUPLICATE, states.STATE_FAILED))
    other = total - done - dup - failed
    word = delivery_words.state_text
    rest = sorted((state for state in settled if state not in (states.STATE_DONE, states.STATE_DUPLICATE,
                                                               states.STATE_FAILED)),
                  key=lambda state: (-settled[state], state))
    right = kit.info(tx("Other: deliveries that came to rest in another way — {states}.",
                        states=fmt.and_list([word(state) for state in rest])), name=tx("What is Other?")) if rest else ""
    label = tx("Deliveries that came to rest, last {hours} hours: {total} in all — {done} done, {dup} duplicate, "
               "{failed} failed, {other} other.", hours=metrics.SETTLED_HOURS, total=fmt.number(total),
               done=fmt.number(done), dup=fmt.number(dup), failed=fmt.number(failed), other=fmt.number(other))
    bar = kit.split([("s-shown", done), ("s-mute", dup), ("s-crit", failed), ("s-held", other)], label=label)
    key = kit.legend([("", word(states.STATE_DONE), fmt.number(done)), ("s3", word(states.STATE_DUPLICATE), fmt.number(dup)),
                      ("crit", word(states.STATE_FAILED), fmt.number(failed))]
                     + ([("held", tx("Other"), fmt.number(other))] if other else [])) if bar else ""
    head = kit.card_head(tx("Last {hours} hours", hours=metrics.SETTLED_HOURS), qualifier=_settled_words(total), right=right)
    return kit.card(bar + key, head=head)


def _tabs(data: QueueData, view: str, base: str) -> str:
    """The three tabs, each its own address. The tab being drawn prints the count its list came back with; El atılacak and
    Bekleyen print the queue's, and Son 24 saat none — its number is the card's."""
    counts = {"attention": data.counts["attention"], "pending": data.counts["pending"], "latest": None}
    counts[view] = data.total if view != "latest" else None
    labels = {"attention": tx("To handle"), "pending": tx("Pending"),
              "latest": tx("Last {hours} hours", hours=metrics.SETTLED_HOURS)}
    return kit.tabs([(labels[v], _href(base, v), v == view, counts[v]) for v in VIEWS], label=tx("Delivery views"))


def _caption(view: str) -> str:
    return {"attention": tx("Deliveries that need a hand, the newest first"),
            "pending": tx("Deliveries waiting, the longest wait first"),
            "latest": tx("Deliveries that came to rest in the last day, the newest first")}[view]


def _empty(view: str, base: str) -> str:
    """An empty tab: one sentence, and — where the last day is where the answer is — one way there."""
    sentence = {"attention": tx("No delivery needs a hand."), "pending": tx("No delivery is waiting."),
                "latest": tx("No delivery came to rest in the last {hours} hours.", hours=metrics.SETTLED_HOURS)}[view]
    go = ("" if view == "latest" else
          f'<a class="btn btn-secondary" href="{kit.e(_href(base, "latest"))}">'
          f'{kit.e(tx("See the last {hours} hours", hours=metrics.SETTLED_HOURS))}</a>')
    return kit.empty(sentence, icon="inbox", action=go)


#: The table's columns as `kit.table` takes them: a width, or `""` for the one that takes the rest.
COLUMNS = ["120px", "", "128px", "88px", "152px", "120px"]


def _head() -> list[tuple[str, str]]:
    return [(tx("Event"), ""), (tx("Repo · PR"), ""), (tx("State"), ""), (tx("Tries"), "num"),
            (tx("Actions"), "num sr-label"), (tx("Time"), "num")]


def _group_row(label: str) -> str:
    """A group's head inside the table: a row of one cell across all its columns, holding the list's own `kit.group_head`."""
    return f'<tr class="tbl-group"><td colspan="{len(COLUMNS)}">{kit.group_head(label)}</td></tr>'


def _lines(data: QueueData, view: str, base: str, token_html: str, now: dt.datetime) -> list[str]:
    """The table's rows. In Bekleyen the deliveries a worker holds come first, under "İşleniyor", drawn in the state of
    `claimed` (their row still reads `pending`); the rest follow under "Sırada" in the order they waited. Every row's id is
    its place in the list the query returned, whichever group it stands in, so a batch's "more" lands on the first row it
    added."""

    def line(i: int, r: metrics.QueueRow, live: bool) -> str:
        row = r._replace(state=states.STATE_CLAIMED) if live else r
        return delivery_row(row, now=now, index=i, clock=view == "latest",
                            action=requeue_form(row, base=base, token_html=token_html, view=view))

    listed = list(enumerate(data.rows))
    live = {i for i, r in listed if view == "pending" and r.delivery_id in data.in_flight}
    if not live:
        return [line(i, r, False) for i, r in listed]
    rest = [line(i, r, False) for i, r in listed if i not in live]
    return ([_group_row(delivery_words.state_text(states.STATE_CLAIMED))]
            + [line(i, r, True) for i, r in listed if i in live] + ([_group_row(tx("In line"))] + rest if rest else []))


def _foot(data: QueueData, view: str, base: str) -> str:
    """Bekleyen's foot, when accounts waiting for approval have a pull request behind the gate: whose they are, and the way to
    them. Those pull requests are not rows of this list — the gate refused them, and they run once the account is let in."""
    n = data.waiting_accounts
    if view != "pending" or n < 1:
        return ""
    said = (tx("Pull requests from 1 customer awaiting approval are queued too") if n == 1
            else tx("Pull requests from {n} customers awaiting approval are queued too", n=fmt.number(n)))
    return kit.card_foot([kit.e(said), kit.link(tx("Go to those awaiting approval"),
                                                f"{base}/admin/installations?status=pending", arrow=True)])


def _search(base: str) -> str:
    """The card's search: a GET form to Kayıt arama (`/admin/search`), and its words say what that page finds — a
    DELIVERY BY ITS ID (`metrics.search_deliveries`, an id or part of one from the journal) and a REVIEW by its repository
    or pull request (`metrics.search_reviews`). Not a delivery by its repository: a delivery's repository and pull request
    are read off its stored body in Python (`metrics.QueueRow`), so no statement finds one by them, and a delivery that
    never became a review is found by its id alone. For the same reason the box does not narrow the
    table under it, and its words do not say it does."""
    said = tx("Search a delivery id or a review")
    return (f'<form method="get" action="{kit.e(base)}/admin/search" class="tb-search-form" role="search">'
            f'<input class="input tb-search" type="search" name="q" placeholder="{kit.e(said)}" '
            f'aria-label="{kit.e(tx("Search records"))}" autocomplete="off"></form>')


def _next_row(r: metrics.QueueRow, *, live: bool, now: dt.datetime) -> str:
    """One row of "Sıradakiler": what the delivery is, with the state of a worker's hold after it when one holds it now
    (its row still reads `pending`, `queue.in_flight`); its pull request, its account or a dash; and since when it waits
    (`_when`, the main table's own Zaman)."""
    event = kit.e(delivery_words.event_text(r.event, r.action, r.kind))
    held = " " + state_cell(states.STATE_CLAIMED) if live else ""
    return (f'<tr><td class="td-pr">{event}{held}</td><td class="td-repo">{_target(r)}</td>'
            f'<td class="td-when num">{_when(r, now=now, clock=False)}</td></tr>')


def next_card(data: QueueData, *, base: str, now: dt.datetime) -> str:
    """"Sıradakiler": Bekleyen's first rows in the order they arrived (`data.next_rows`, `metrics.queue_list`'s own first
    `NEXT_SHOWN`), drawn whenever the route read any — which it does under the two tabs that are not Bekleyen, where the
    table is that list already, and only while something waits (ONE GUARD, the route's: a second copy of it here would be
    two answers to which tab draws the card). Its head says how many of how many, from the tab's own count, and its link
    opens the tab."""
    rows = list(data.next_rows)
    if not rows:
        return ""
    pending = int(data.counts["pending"])
    said = (tx("the first {n} of {total}, in the order they arrived", n=fmt.number(len(rows)), total=fmt.number(pending))
            if len(rows) < pending else tx("in the order they arrived"))
    table = kit.table([(tx("Event"), ""), (tx("Repo · PR"), ""), (tx("Time"), "num")],
                      [_next_row(r, live=r.delivery_id in data.in_flight, now=now) for r in rows],
                      caption=tx("The next deliveries in line, the longest wait first"), cols=["", "", "120px"])
    return kit.section(tx("Next in line"), kit.card(table, head=kit.card_head("", qualifier=said), kind="tbl"),
                       id="kyr-h-next", link=(tx("Pending"), _href(base, "pending")))


def page(data: QueueData, *, view: str, shown: int, base: str, token_html: str, now: dt.datetime, notice: str = "") -> str:
    """İş kuyruğu, top to bottom: the page's name; its one notice if any (`kit.bad_notice`); the four figures (`figures`); the
    last day's card (`_day_card`); ONE card whose first row is the tabs and the search (`kit.card_tools`) and whose body is
    the table; and "Sıradakiler" (`next_card`). `view` is `view_of`'s answer and `shown` how many rows were asked for
    (`shown_of`); the rows are `data.rows`, and a "more" link to the next batch is drawn when the list is shorter than the
    view. No lede: the page's name says what it is, and each figure says what it counts."""
    head = kit.title_row(kit.h1(language.t("nav.queue")))
    table = kit.table(_head(), _lines(data, view, base, token_html, now), caption=_caption(view), cols=COLUMNS,
                      empty=_empty(view, base))
    more = (kit.more(_href(base, view, n=shown + BATCH, anchor=f"#d-{shown}"), label=tx("Show more"))
            if len(data.rows) < data.total else "")
    card = kit.card(table + more, head=kit.card_tools(_tabs(data, view, base), _search(base)),
                    foot=_foot(data, view, base), kind="tbl")
    return kit.page(ROUTE, head + notice + kit.metrics(figures(data)) + _day_card(data) + card
                    + next_card(data, base=base, now=now))
