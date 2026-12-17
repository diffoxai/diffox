"""Özet: the operator's opening page (the design of 2026-11-14, `Operasyon-Acilis`;
premium panels S4, Tasks 7 to 9 for what it keeps).

THE PAGE IS A VERY BRIEF SUMMARY (how many customers there are, whether there are new ones, their
usage, how the human traffic is): four figures, each the way to the page that explains it (`figures`); three cards in a row
— the newest customers, the reviews of a fortnight and who ran the most, where people came from (`new_card`, `usage_card`,
`traffic_card`; the balances' card left with step 6 of the own-key program); the two service rows no other page holds
(`service_card`); and what waits for a hand (`priorities_section`). THE FOUR FIGURES DO NOT SHARE ONE WINDOW, so each span is
said where it is drawn: the title row names `OVERVIEW_DAYS`, the reviews'; the customers are today's and their line says
"this week"; the people's line says `PEOPLE_DAYS` — and no `?days=` moves any.

WHAT LEFT THIS PAGE LIVES WHERE IT IS READ: the customers' table on Müşteriler, the queue's two service rows as İş kuyruğu's
own figures. (The money by day and the books' figures lived on Kârlılık, which left with the charge: cleanup 8d of the own-key
program.)

"EL BEKLEYENLER" IS EVERY DIAGNOSTIC THE PAGE PRINTS, each a card that says what is wrong in words, how many, and where
to deal with it. They are the "nothing wrong vs never ran" class (CLAUDE.md, spec §6.2): none may go, so a check that could
not run is a card of its own — the stalled scan, the queue's count, the model spend ledger — and the empty state, "nothing
needs a hand", can only stand where every check answered.

THE ROUTE READS, THIS MODULE SAYS. `OverviewFacts` is what the route read on one connection; `priorities` is PURE over it, and
the words are here. Each row is one builder of `ROWS`, in the cards' order: what stops reviews or hides a fault first (crit),
then what will stop them soon (attn), then the rest (neutral) — orange only where reviews stop soon (map-overview D6).

ETKİNLİK IS THE PAGE'S SECOND ADDRESS (Task 9, `activity_page`): where Servis durumu's "Tümünü gör" goes — the old activity
and accounts views' figures and columns in the catalogue's components, a design of its own (D22), over the same thirty days.

GERİ BİLDİRİM'S ROWS (S5, Task 14; §6.2, the Feedback row) ARE IN: the agents the readers push back on, a reaction scan that read
nothing, and merges nothing was judged at — each its own fact on `OverviewFacts`, handed over by the route, because this module
imports nothing of S5. The spec's "change seen" RATIO has no threshold anywhere and a row for it would invent one; it lives in
Sınıfa göre's foot, and its row lights only when the instrument did not run although pull requests merged.

A LEAF MODULE: it imports `kit`, `sprite`, `fmt`, `language`, `metrics`, `states`, `records` (who waits), `delivery_words`,
`admin_queue` (its reading of `?n=`), `admin_customers` (its window and its lists), `admin_account` (the standing's word),
and Trafik's three (`traffic`, `traffic_page`, `admin_traffic`: the people's groups and the words Trafik says them in) — and
nothing of `ui`, `console` or `panel` — nor `legal`, whose keys `operator_fields` words.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, NamedTuple, Optional

from diffox.service import (admin_account, admin_customers, admin_queue, admin_reviews, admin_traffic, delivery_words,
                            fmt, kit, language, metrics, records, states, traffic, traffic_page)
from diffox.service.language import tx
from diffox.service.sprite import use

#: How many names a row's line says before it counts the rest ("fernway, halcyon ve mosaic +1"): a call, so the line stays
#: one line however many accounts wait.
NAMED_AT_MOST = 3

#: How long the oldest pending delivery may wait before the overview says so, in seconds — a policy, under the stalled
#: grace (`stranded.grace`), past which the delivery is the stalled row's instead.
OVERDUE_S = 600

#: Özet's window for its reviews, in days — and the cards of "El bekleyenler" that name a window read it too. `?days=` does
#: not move it (spec §4.1: a period control only where it changes the page — Özet draws none, and each figure's label says
#: its window). Etkinlik's window is this one (`ACTIVITY_DAYS`).
OVERVIEW_DAYS = 30


class OverviewFacts(NamedTuple):
    """What the overview's rows are read from, every one on the route's own connection. A list is in the order its row names
    it; a count nobody could read is `None`, never `0`.

    `scan_error` is the stalled scan's could-not-ask (the error's type name) and `count_error` İş kuyruğu's count's, read
    apart because either can fail alone; `stranded` and `stranded_by` are the scan's answer (`None` and `{}` when it could
    not ask) and `stranded_since` the moment the oldest of them came into the queue, or out of its own wait
    (`reconcile.DUE_SINCE`). `failed` is the newest give-ups (`metrics.failed_deliveries`) and `failed_total` the week's
    count of them.
    `overdue_s` is the oldest pending delivery's age (the repo diary's jobs left out, `metrics.deliveries`) when it is past
    `OVERDUE_S` and that delivery is not itself stalled — not older than the grace the stalled scan applied
    (`stranded.grace`), in which case the stalled row names it — and `None` otherwise (`overdue`). `waiting` is the installations awaiting approval, the longest waiting first, and `waiting_prs` the pull
    requests the gate holds for them. `partial` is `metrics.partial_by_account`'s. `agent_failures` counts the times an
    agent did not run over the last `days`. `unpriced` is the calls with no price over `unpriced_days`, `None` with
    `ledger_error` when the ledger could not be read. (`book_at_cap`, the worst price book's at-cost share, left with the
    charge: cleanup 8d of the own-key program.)"""
    app_public: Optional[bool]
    legal_unfilled: Optional[list[str]]
    scan_error: Optional[str]
    count_error: Optional[str]
    stranded: Optional[int]
    stranded_by: dict[str, int]
    stranded_since: Optional[dt.datetime]
    failed: list[metrics.FailedDelivery]
    failed_total: int
    overdue_s: Optional[float]
    waiting: list[str]
    waiting_prs: int
    partial: list[tuple[int, str, int]]
    agent_failures: int
    unpriced: Optional[int]
    unpriced_days: int
    ledger_error: Optional[str]
    days: int
    #: The queue's figures' could-not-ask (`panel._service_counts`, what Özet's İnceleme line and Etkinlik's card read):
    #: its read is apart from the scan's and the count's, and a line that says the queue could not be read owes the
    #: reason, so it is a row of its own. Defaulted: a caller that read no queue figure has nothing to say of it.
    service_error: Optional[str] = None
    #: GERİ BİLDİRİM'S THREE FACTS (S5, Task 14), defaulted for the same reason: a caller that read none says nothing of them. This
    #: module imports nothing of S5, so the route hands them over. `reactions_noisy` is `(name, down, up)` of every category the
    #: readers push back on (`admin_feedback.noisy`, the rule the feedback page marks its rows by); `reactions_unread` is true when findings
    #: were published in the window and NO agent row has a scan reading (the scan's `up` is `None` for every row): a dead scan and a
    #: quiet fleet are not the same record; `merge_unjudged` is the number of pull requests merged over the window when not one shown
    #: finding was judged at the merge, and 0 when something was judged or nothing merged.
    reactions_noisy: tuple[tuple[str, int, int], ...] = ()
    reactions_unread: bool = False
    merge_unjudged: int = 0
    #: THE ACCOUNTS HELD FOR THEIR KEY (step 6 of the own-key program, PR 4): `(id, login)` of Müşteriler's Anahtarsız set
    #: (`admin_customers.keyless`, in its order), which "El bekleyenler" counts (`_keyless`). `None` is not read, and a page
    #: that draws the key's row from it refuses that rather than say nobody needs a key.
    keyless: Optional[tuple[tuple[int, str], ...]] = None
    #: THE NEW CONSOLE'S BREAKS OVER THE LAST DAY (`crash_reports.lately`): `(kinds, reports)`. `None` is not read.
    console_breaks: Optional[tuple[int, int]] = None


class Priority(NamedTuple):
    """One row of "El bekleyenler": its tone (`"crit"`, `"attn"` or `""`, the lead dot's colour), the figure its title
    leads with (`""` for a row that counts nothing), the title — the whole sentence, the figure in it, so the row says its
    state in words and the dot adds only colour — the line under it, and where to deal with it, `(label, href)`, or `None`
    for a fact nothing on this site can change (the App's visibility is GitHub's setting)."""
    tone: str
    figure: str
    title: str
    sub: str
    go: Optional[tuple[str, str]]


def overdue(oldest_s: Optional[float], *, stalled_pending: bool) -> Optional[float]:
    """`OverviewFacts.overdue_s` from the queue's oldest pending age (`metrics.deliveries`' `oldest_pending_s`, the
    repo diary's jobs left out): that age when it is past `OVERDUE_S` and that oldest delivery is not itself stalled
    (`stalled_pending`, the caller's reading of the same figure past the stalled grace) — a stalled one is already its
    own row."""
    return oldest_s if oldest_s is not None and oldest_s > OVERDUE_S and not stalled_pending else None


def _n(value: int) -> str:
    return fmt.number(value)


def _names(names: list[str]) -> str:
    """The first `NAMED_AT_MOST` names as the language joins them, then how many more: "fernway, halcyon ve mosaic +1"."""
    said = fmt.and_list(names[:NAMED_AT_MOST])
    more = len(names) - NAMED_AT_MOST
    return f"{said} +{_n(more)}" if more > 0 else said


def _minutes(seconds: float) -> str:
    return tx("{n} min", n=_n(round(seconds / 60)))


# --- the rows, one builder each, in the card's order --------------------------------------------------------------------
#
# A builder answers its row, or `None` when its state does not hold. Crit first — what stops reviews or hides a fault — then
# attn, then neutral (`ROWS`). Every title is the row's state in words, the figure in it; the dot is colour only.

def _app_private(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # FIRST, because it outranks everything under it: with a private App no stranger can install, so every other number on
    # the page describes the App's owner alone. `None` is unknown, never private.
    if f.app_public is not False:
        return None
    return Priority("crit", "", tx("diffox is private on GitHub: new accounts cannot install it"),
                    tx("GitHub answers 404 for the App's public record, so every install link is a dead end for a "
                       "stranger. Make it public under the App's Advanced settings."), None)


def _could_not_count(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # THE "COULD NOT ASK" ROW: whether a delivery is stalled, or how many need a hand, is unknown — not zero. The scan's
    # failure says both, since the count reads the scan's predicate; the count's alone says the sidebar's number is missing;
    # the queue figures' alone that the İnceleme line's "the queue could not be read" has this reason.
    if f.scan_error is not None:
        return Priority("crit", "", tx("The stalled deliveries could not be counted"),
                        tx("The scan could not ask the database ({error})", error=f.scan_error),
                        (tx("Go to the queue"), f"{base}/admin/queue"))
    if f.count_error is not None:
        return Priority("crit", "", tx("The deliveries that need a hand could not be counted"),
                        tx("The queue's count could not ask the database ({error})", error=f.count_error),
                        (tx("Go to the queue"), f"{base}/admin/queue"))
    if f.service_error is not None:
        return Priority("crit", "", tx("The service's queue figures could not be read"),
                        tx("The read could not ask the database ({error})", error=f.service_error),
                        (tx("Go to the queue"), f"{base}/admin/queue"))
    return None


def _stranded(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    if not f.stranded:
        return None
    n = _n(f.stranded)
    by = ", ".join(f"{delivery_words.state_text(state)} {_n(count)}" for state, count in sorted(f.stranded_by.items()))
    # SINCE WHEN THE OLDEST IS STUCK (`reconcile.DUE_SINCE`): when it came into the queue, or — a repo-diary job — when
    # its own wait ended, so the words claim neither for the other.
    when = (tx("the oldest has been stuck since {moment}", moment=fmt.moment_text(f.stranded_since, now=now))
            if f.stranded_since is not None else "")
    return Priority("crit", n, tx("1 delivery is stalled") if f.stranded == 1 else tx("{n} deliveries are stalled", n=n),
                    " · ".join(part for part in (by, when) if part),
                    (tx("Go to the queue"), f"{base}/admin/queue?view=attention"))


def _failed(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    if not f.failed_total:
        return None
    n = _n(f.failed_total)
    sub = ""
    if f.failed:
        newest = f.failed[0]
        target = delivery_words.target_text(newest.repo, newest.pr, None)
        sub = " · ".join(part for part in (target if target != "—" else "", fmt.moment_text(newest.at, now=now),
                                           delivery_words.reason(newest.last_error)) if part)
    return Priority("crit", n, tx("1 delivery failed") if f.failed_total == 1 else tx("{n} deliveries failed", n=n), sub,
                    (tx("Go to the queue"), f"{base}/admin/queue?view=attention"))


def _ledger(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    if f.ledger_error is None:
        return None
    # THE LINE IS THE ERROR'S NAME, AND NOTHING ABOUT THE REST OF THE PAGE: which figures a missing ledger takes out is
    # the cards' own to say, and a sentence here about them would be falsified by the next card that reads the ledger.
    return Priority("crit", "", tx("The model spend ledger could not be read"), f.ledger_error,
                    (tx("Model costs"), f"{base}/admin/models"))


def _overdue(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    if f.overdue_s is None:
        return None
    age = _minutes(f.overdue_s)
    return Priority("attn", age, tx("The oldest delivery has waited {age}", age=age),
                    tx("The workers may not be taking deliveries."),
                    (tx("Go to the queue"), f"{base}/admin/queue?view=pending"))


def operator_fields() -> dict[str, str]:
    """`legal.OPERATOR`'s keys in the reader's language, in the pages' order: the legal row names a missing detail by its
    word and never by its key (the operator's copy rule). A key this table does not know prints as itself, wrong in a way
    the operator can see. One `tx` a field and written out, for the extractor's sake."""
    return {"company": tx("company name"), "address": tx("postal address"), "email": tx("contact email")}


def _legal(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # DETAILS, NOT PAGES: the site's legal pages name the operator facts still in square brackets (`site_plugin.legal_unfilled`).
    # `None` is a server with no legal pages, which have nothing to fill; `[]` is every detail filled. Neither is a row.
    if not f.legal_unfilled:
        return None
    n, words = _n(len(f.legal_unfilled)), operator_fields()
    named = [words[k] for k in words if k in f.legal_unfilled] + sorted(k for k in f.legal_unfilled if k not in words)
    return Priority("", n, tx("1 detail missing from the legal pages") if len(f.legal_unfilled) == 1
                    else tx("{n} details missing from the legal pages", n=n),
                    tx("Missing: {names}", names=", ".join(named)), (tx("Read"), f"{base}/privacy"))


def _agents(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # FAILURES, NOT AGENTS: one agent dying on three reviews is three, and only the rows that ARE an agent count
    # (`panel._failures_by_kind`) — a stage of the review that died is not an agent.
    if not f.agent_failures:
        return None
    n = _n(f.agent_failures)
    return Priority("", n, tx("1 time an agent did not run") if f.agent_failures == 1
                    else tx("{n} times an agent did not run", n=n), tx("in the last {days} days", days=_n(f.days)),
                    # NO WINDOW IN THE ADDRESS: Etkinlik reads its own thirty days (`ACTIVITY_DAYS`, the overview's own).
                    (tx("Go to activity"), f"{base}/admin?view=activity#agents"))


def _noisy(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # CATEGORIES THE READERS PUSH BACK ON (`admin_feedback.noisy`): the first few named with their thumbs, the rest counted. Where the
    # operator looks is the page whose Kategoriye göre marks the same rows by the same rule.
    if not f.reactions_noisy:
        return None
    n = _n(len(f.reactions_noisy))
    said = "; ".join(tx("{name}: {down} negative, {up} positive", name=name, down=_n(down), up=_n(up))
                     for name, down, up in f.reactions_noisy[:NAMED_AT_MOST])
    more = len(f.reactions_noisy) - NAMED_AT_MOST
    return Priority("attn", n, tx("Negative reactions outnumber positive ones in 1 category") if len(f.reactions_noisy) == 1
                    else tx("Negative reactions outnumber positive ones in {n} categories", n=n),
                    f"{said} +{_n(more)}" if more > 0 else said, (tx("Go to feedback"), f"{base}/admin/back"))


def _unread(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # A SCAN THAT READ NOTHING IS NOT A FLEET NOBODY REACTED TO: the page's old "nothing was read" state, which a quiet fleet
    # must not hide (CLAUDE.md, the first rule of Records).
    if not f.reactions_unread:
        return None
    return Priority("", "", tx("The reaction scan read nothing"),
                    tx("None of the findings written in the last {days} days has had its reactions read.", days=_n(f.days)),
                    (tx("Go to feedback"), f"{base}/admin/back"))


def _unjudged(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # "CHANGE SEEN" IS A RATIO AND THE SPEC GIVES IT NO THRESHOLD, so no row invents one (it is in Sınıfa göre's foot): this one lights
    # only when the instrument did not run although pull requests merged.
    if not f.merge_unjudged:
        return None
    n = _n(f.merge_unjudged)
    return Priority("", n, tx("No post-merge decision could be read on any of the {n} merged pull requests", n=n),
                    tx("In the last {days} days; whether the change reached the code could not be measured.", days=_n(f.days)),
                    (tx("Go to feedback"), f"{base}/admin/back"))


def _unpriced(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # COUNTED OVER THE LEDGER'S WINDOW (`metrics.model_spend`), the one its line names: the spend's sum is short by them.
    if not f.unpriced:
        return None
    n = _n(f.unpriced)
    return Priority("", n, tx("1 model call has no price") if f.unpriced == 1 else tx("{n} model calls have no price", n=n),
                    tx("in the last {days} days", days=_n(f.unpriced_days)),
                    (tx("Calls"), f"{base}/admin/models?view=calls"))


def _console_breaks(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # WHAT A SCREEN OF THE NEW CONSOLE SAID AS IT BROKE (`crash_reports`), over the last day: a customer saw a crash card.
    if f.console_breaks is None or not f.console_breaks[0]:
        return None
    kinds, reports = f.console_breaks
    n = _n(kinds)
    return Priority("", n, tx("1 kind of break in the new console in the last 24 hours") if kinds == 1
                    else tx("{n} kinds of break in the new console in the last 24 hours", n=n),
                    tx("{times} reports of them since each first broke", times=_n(reports)),
                    (tx("See the breaks"), f"{base}/admin/console-errors"))


def _waiting(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # INSTALLATIONS, NOT DELIVERIES (§5.2): the figure is the sidebar's Müşteriler count, the same words.
    if not f.waiting:
        return None
    n, names = _n(len(f.waiting)), _names(f.waiting)
    if f.waiting_prs == 1:
        sub = tx("{names}: 1 pull request queued", names=names)
    elif f.waiting_prs:
        sub = tx("{names}: {n} pull requests queued", names=names, n=_n(f.waiting_prs))
    else:
        sub = tx("{names}; no pull request yet", names=names)
    return Priority("", n, tx("1 customer awaiting approval") if len(f.waiting) == 1
                    else tx("{n} customers awaiting approval", n=n), sub,
                    (tx("Go to approvals"), f"{base}/admin/installations?status=pending"))


def _keyless(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    # HELD FOR THE KEY, NEUTRAL AND NOT CRIT (step 6, PR 4): every account's work runs on its own key, and an account that has
    # not added one yet is a customer to remind, not a fault of the service. One opens its own page, several Müşteriler's
    # Anahtarsız — the list of exactly them (`admin_customers.keyless`).
    if f.keyless is None:
        raise ValueError("the key's row counts the accounts with no key (`OverviewFacts.keyless`), and was handed none")
    if not f.keyless:
        return None
    n = _n(len(f.keyless))
    if len(f.keyless) == 1:
        iid, login = f.keyless[0]
        return Priority("", n, tx("1 account has not added a key"), login,
                        (tx("Open {account}", account=login), f"{base}/admin/i/{int(iid)}"))
    return Priority("", n, tx("{n} accounts have not added a key", n=n), _names([login for _iid, login in f.keyless]),
                    (tx("Go to customers"), f"{base}/admin/installations?status=keyless"))


def _partial(f: OverviewFacts, base: str, now: dt.datetime) -> Optional[Priority]:
    if not f.partial:
        return None
    total = sum(k for _iid, _login, k in f.partial)
    iid, login, most = f.partial[0]
    n = _n(total)
    return Priority("", n, tx("1 review partly completed") if total == 1 else tx("{n} reviews partly completed", n=n),
                    tx("In the last {days} days; most on {login}: {k}", days=_n(metrics.ATTENTION_DAYS), login=login,
                       k=_n(most)),
                    (tx("Open {account}", account=login), f"{base}/admin/i/{int(iid)}"))


#: Every row, in the card's order. Geri bildirim's: the noisy one wants attention and stands with the attention rows; the other two
#: are neutral and stand after "agents that did not run". NO BALANCE ROW (step 6 of the own-key program, PR 4): no balance
#: gates any work, and the key's one neutral row (`_keyless`) stands where the never-funded one stood.
ROWS: tuple[Callable[[OverviewFacts, str, dt.datetime], Optional[Priority]], ...] = (
    _app_private, _could_not_count, _stranded, _failed, _ledger,
    _overdue, _console_breaks, _noisy,
    _legal, _agents, _unread, _unjudged, _unpriced, _waiting, _keyless, _partial,
)


def priorities(f: OverviewFacts, *, base: str, now: dt.datetime) -> list[Priority]:
    """The rows `f` lights, in `ROWS`' order. PURE: every fact was read by the route."""
    return [row for row in (build(f, base, now) for build in ROWS) if row is not None]


def checked() -> str:
    """What the overview checked, said under its empty state, so "nothing needs a hand" says what ran."""
    return tx("No deliveries awaiting admission, stranded, or overdue. Every enabled account has a key.")


def _title_html(p: Priority) -> str:
    """The title as markup: the sentence escaped, its figure — the first time it stands in it — in the count's weight."""
    title = kit.e(p.title)
    if not p.figure:
        return title
    figure = kit.e(p.figure)
    return title.replace(figure, f'<span class="ops-n">{figure}</span>', 1)


def _note(p: Priority) -> str:
    """One row of "El bekleyenler" as a note card (the design of 2026-11-14, `kit.css`'s `.note-c.w`): the status dot and the
    sentence, the line under it, and at the card's foot where to deal with it. A card that opens something is the link; one
    for a fact nothing on this site can change (`go` is `None`) is a plain card with no way on."""
    head = f'<div class="ops-note-h">{kit.dot("", tone=p.tone)}<span class="ops-note-x">{_title_html(p)}</span></div>'
    sub = f'<span class="ops-note-r">{kit.e(p.sub)}</span>' if p.sub else ""
    if p.go is None:
        return f'<div class="card ops-note">{head}{sub}</div>'
    label, href = p.go
    go = f'<span class="link ops-note-go">{kit.e(label)}{use("arrow-right", size=14)}</span>'
    return f'<a class="card ops-note" href="{kit.e(href)}">{head}{sub}{go}</a>'


def _count(n: int) -> str:
    return tx("1 item") if n == 1 else tx("{n} items", n=_n(n))


#: How many note cards "El bekleyenler" opens with (the design's one row of four); the rest are behind its own link.
HANDS_SHOWN = 4
#: The address key, and its one value, that draws every card: `/admin?hands=all`.
HANDS_KEY, HANDS_ALL = "hands", "all"


def priorities_section(rows: list[Priority], *, checked: str, base: str = "", every: bool = False) -> str:
    """"El bekleyenler": `rows` (`priorities`: the same items, in the same order, to the same addresses) as white note
    cards, the first `HANDS_SHOWN` of them unless the address asked for `every` one; its head counts them all, says the
    order they stand in, and — while some are not drawn — links to the address that draws every card (`HANDS_KEY`). With no
    row, the empty state and, in the card's foot, what was checked (`checked`)."""
    if not rows:
        body = kit.card(kit.empty(tx("Nothing needs a hand right now."), icon="check"),
                        foot=kit.card_foot([kit.e(checked)]), kind="list")
        return kit.section(tx("Waiting for a hand"), body, id="ops-h-first")
    drawn = rows if every else rows[:HANDS_SHOWN]
    said = f'<span class="ch-q">{kit.e(_count(len(rows)))} · {kit.e(tx("in order of importance"))}</span>'
    more = (kit.link(tx("All {n} items", n=_n(len(rows))), f"{base}/admin?{HANDS_KEY}={HANDS_ALL}#ops-h-first", arrow=True)
            if len(drawn) < len(rows) else "")
    body = f'<div class="ops-notes">{"".join(_note(p) for p in drawn)}</div>'
    return kit.section(tx("Waiting for a hand"), body, id="ops-h-first", aside=f'<span class="ops-aside">{said}{more}</span>')


# --- the figures, the four cards, the service, the page (the design of 2026-11-14) ---------------------------------------

#: The catalogue's one inline layout (COMPONENTS §6 "Two cards side by side"): two sections that stack to one column
#: on their own under 2 × 360px. The only `style=` a page of the kit carries besides a chart's (Global Constraints, Look).
TWO_UP = "display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:16px"

#: How many days of reviews the Kullanım card's bars draw: a fortnight. NOT A WINDOW `metrics` READS — `metrics._days` answers
#: thirty for it — so the bars are the last `USAGE_DAYS` points of `metrics.daily`'s thirty, and the customers under them say
#: the thirty days their figures are read over (`admin_customers.DAYS`).
USAGE_DAYS = 14
#: How many customers the Kullanım card names, and how many arrivals Yeni müşteriler lists: the design's.
BUSIEST, NEWEST = 3, 4
#: The Kullanım card's bars are this tall in pixels (`admin-layout.css` gives the plot's row the same): the design's `.mini`.
USAGE_BAR_H = 88
#: The window Özet's people are read over, in days: one of `metrics.WINDOWS`, so Trafik at this period draws the same figure.
PEOPLE_DAYS = 7
#: The Trafik card's rows, in order: where a person's visit came from. `search` and `ai` are `traffic_page.CHANNEL_GROUPS`'
#: groups, `direct` and `github` one stored source each, and `other` everything else — the social group and the folded names.
PEOPLE_GROUPS = ("search", "direct", "github", "ai", "other")


class ServiceRow(NamedTuple):
    """One row of "Servis durumu": its title, the muted line under it (text), the figure at its right — "—" for one that
    could not be read — and where it opens (`None` for a fact no page of this site deals with); `sr` is what a screen reader
    hears after the title that the line does not say. (A row that ran low — the OpenRouter tank under the signup brake's
    floor — wore a pill until the tank's row left with the brake, cleanup 8b of the own-key program.)"""
    title: str
    sub: str
    figure: str
    href: Optional[str]
    sr: str = ""


#: The oldest pending delivery's age, and the queue's word for it, are İş kuyruğu's own (`admin_queue.age`,
#: `admin_queue.oldest_words`): its Bekleyen figure, Özet's line and Etkinlik's card say one thing one way.
_age = admin_queue.age
_oldest_words = admin_queue.oldest_words


class People(NamedTuple):
    """What Özet reads of the site's people, from Trafik's own derivation over `window` days (`people_of`).

    `humans` is the arrivals a browser showed over the days that can be told apart (`traffic_page.Split.humans`, the figure
    Trafik's "İnsan" card prints at this period), `None` when no day of the window can be; `told` is how many days those are
    and `counted` how many days the counter ran at all. `today` is today's humans, `None` while today is not told apart.
    `sources` is where they came from (`traffic_page.Traffic.human_sources`). `error` is the error's type name when the
    read could not ask the database — AND THEN EVERY MEASUREMENT IS `None`, the days and the sources with the figures: a
    read that failed counted no day, which is not the same as a counter that ran over none."""
    window: int
    counted: Optional[int]
    told: Optional[int]
    humans: Optional[int]
    today: Optional[int]
    sources: Optional[tuple[tuple[Optional[str], int], ...]]
    error: Optional[str] = None


def people_of(t: "traffic_page.Traffic") -> People:
    """`People` from Trafik's page of the same window: one derivation, so Özet's figure and Trafik's cannot disagree."""
    today = next((d.humans for d in t.window if d.today), None)
    if t.split is None:
        return People(t.days, t.cur.counted, 0, None, today, ())
    return People(t.days, t.cur.counted, t.split.days, t.split.humans, today, t.human_sources)


def people_unread(error: str, *, window: int = PEOPLE_DAYS) -> People:
    """The `People` of a read that failed: nothing measured — every measurement `None`, never a zero — and why."""
    return People(window, None, None, None, None, None, error)


def people_groups(sources: tuple[tuple[Optional[str], int], ...]) -> list[tuple[str, int]]:
    """`sources` (`People.sources`) summed into the card's rows, `(group, people)` for every one of `PEOPLE_GROUPS` in that
    order, a group nobody came by at 0. A stored source is its group's by `traffic_page.CHANNEL_GROUPS` — matched exactly,
    as Trafik's own groups are — or by its own name (`direct`, `github`); every other, the folded names with it, is `other`.
    "ai" IS PEOPLE WHO FOLLOWED A LINK FROM AN ASSISTANT'S SITE, a `Referer` or a tag like any other source: an assistant's
    own fetch is stored as `traffic.ASSISTANT`, which is no person's and never reaches a `shown_arrival`."""
    sums = dict.fromkeys(PEOPLE_GROUPS, 0)
    for source, n in sources:
        if source in (traffic.DIRECT, "github"):
            group = source
        else:
            group = traffic_page.CHANNEL_GROUPS.get(source, "other") if source is not None else "other"
        sums[group if group in sums else "other"] += n
    return list(sums.items())


def _group_word(group: str) -> str:
    """A row of the Trafik card in the words Trafik itself uses for the same thing (`admin_traffic`): its groups' labels,
    its channels' names. So "Yapay zekâ araçları" here is the group Kanallar's foot names, and never Trafik's "Yapay zekâ
    asistanı" row, which counts an assistant's own requests."""
    if group in ("search", "ai"):
        return admin_traffic.group_label(group)
    return admin_traffic.channel_word(None if group == "other" else group)


def _queue_words(counts: Optional[dict]) -> str:
    """What waits in the queue, for the İnceleme figure's line: how many (`metrics.queue_counts`' `pending`, the Bekleyen
    tab's count) and how long the oldest has waited (`oldest_s`, the same set's). `counts` is `None` when the read failed,
    and then the line says so — never a zero nobody counted; with only the repo diary's jobs waiting, the age leaves those
    out, and the line says that instead of an age (`_oldest_words`' rule)."""
    if counts is None:
        return tx("the queue could not be read")
    pending = int(counts["pending"])
    if not pending:
        return tx("nothing in line")
    if counts["oldest_s"] is None:
        return tx("{n} in line", n=_n(pending)) + ", " + tx("only diary jobs waiting")
    return tx("{n} in line, the oldest {age}", n=_n(pending), age=_age(counts["oldest_s"]))


def _people_line(p: People) -> str:
    """The İnsan ziyareti figure's one line: why there is no figure — the read failed, no day was counted, no day can be told
    apart — or the days the figure is over (the window, or the days told apart when those are fewer) and today's own count."""
    if p.error is not None:
        return tx("the traffic count could not be read ({error})", error=p.error)
    if p.counted == 0:
        return tx("no day counted")
    if p.humans is None:
        return tx("not told apart yet")
    today = tx("today {n}", n=_n(p.today)) if p.today is not None else tx("today not told apart yet")
    return f"{_people_days(p)} · {today}"


def _people_days(p: People) -> str:
    """The days a `People` figure is over, in words: the window — or, when fewer of its days can be told apart, those days,
    in Trafik's own words for them. Never the window's name over a figure that is not the window's. WITH NO FIGURE AT ALL
    (the read failed, no day counted, none told apart) the answer is the window that was asked: "from 0 days told apart"
    would be a count of days beside a sentence that already says there is none."""
    if p.humans is not None and p.told < p.window:
        return tx("from {n} day told apart", n=p.told) if p.told == 1 else tx("from {n} days told apart", n=p.told)
    return tx("last {days} days", days=_n(p.window))


def _keys_figure(keys: tuple[int, int], *, base: str) -> str:
    """"Anahtarlı hesap" (step 6, PR 4), where Kalan stood: the enabled accounts that store a key
    over every enabled one (`keys`, `(with a key, enabled)` from Müşteriler's own counts), and under it the key row's own
    sentence for the rest — neutral, as that row is — or that every one has a key. It opens Müşteriler's Anahtarsız while
    any account is held for its key, else Etkin."""
    keyed, enabled = keys
    held = enabled - keyed
    if held:
        said = tx("1 account has not added a key") if held == 1 else tx("{n} accounts have not added a key", n=_n(held))
    else:
        said = tx("every enabled account has a key") if enabled else tx("no enabled account yet")
    return kit.metric(tx("Accounts with a key"), f"{_n(keyed)} / {_n(enabled)}", said,
                      href=f"{base}/admin/installations?status={'keyless' if held else 'allowed'}")


def figures(*, customers: int, arrived: int, reviews: int, partial: int, today: int, counts: Optional[dict],
            people: People, base: str, keys: tuple[int, int]) -> list[str]:
    """Özet's four figures, each the way to the page that explains it (`kit.metric(href=)`), each naming what it counts:

    Müşteri — the installed accounts (`customers`, Müşteriler's Tümü) and how many of them arrived this week (`arrived`,
    `admin_customers.arrived`); İnceleme — every review of `OVERVIEW_DAYS` (`reviews`, `metrics.totals`), a pill when some
    were partial, and under it today's count and what waits in the queue (`counts`, `_queue_words`); Anahtarlı hesap — the
    enabled accounts that store a key (`keys`, `_keys_figure`; step 6 of the own-key program, PR 4); İnsan ziyareti — the people of `people.window` days as Trafik counts them (`People`), a dash and its reason where no
    day can be told apart. A figure nobody could read is a dash with its reason, never a zero.

    THE PAGE'S TITLE ROW NAMES `OVERVIEW_DAYS`, the window of İnceleme (`overview_page`); the two figures that count
    another span say it in their own line — the customers "this week", the people their days."""
    new = tx("+{n} new this week", n=_n(arrived)) if arrived else tx("none new this week")
    pill = kit.pill(tx("{n} partial", n=_n(partial))) if partial else ""
    line = f'{tx("today {n}", n=_n(today))} · {_queue_words(counts)}'
    kept = _keys_figure(keys, base=base)
    said = _people_line(people)
    visits = kit.metric(tx("Human visits"), "—" if people.humans is None else _n(people.humans), said,
                        figure_sr=said if people.humans is None else "",
                        href=f"{base}/admin/traffic?days={people.window}")
    return [kit.metric(tx("Customers today"), _n(customers), new, href=f"{base}/admin/installations"),
            kit.metric(tx("Reviews run"), _n(reviews), line, pill=pill, href=f"{base}/admin/queue"),
            kept, visits]


def _card(ident: str, title: str, qualifier: str, body: str, foot: str) -> str:
    """One of Özet's four cards: a section named by its card's head (`ident`), the body in the slot that takes the height
    its row leaves (so four cards of unequal content end on one line and their feet stand level), and one foot fact."""
    card = kit.card(f'<div class="ops-body">{body}</div>', head=kit.card_head(title, qualifier=qualifier, id=ident),
                    foot=kit.card_foot([foot]) if foot else "")
    return f'<section class="ops-card" aria-labelledby="{kit.e(ident)}">{card}</section>'


def _none(text: str) -> str:
    """A card's sentence for the list it does not hold: muted, one line of the card's own size — the catalogue's empty
    state is a page's, forty pixels of air and an icon, and would make one card of four twice the height of the rest."""
    return f'<p class="ops-none">{kit.e(text)}</p>'


def _account(c: "admin_customers.Customer", base: str) -> str:
    return f'<a class="ops-name" href="{kit.e(base)}/admin/i/{int(c.iid)}">{kit.e(c.login)}</a>'


def new_card(arrived: "list[admin_customers.Customer]", *, installed: int, now: dt.datetime, base: str) -> str:
    """"Yeni müşteriler": the accounts that arrived this week (`admin_customers.arrived`, the newest first), the first
    `NEWEST` of them — its name, the day it came and its standing as a pill, a waiting one's with the attention dot (the one
    row of the card that wants a hand) — the week's whole count in the head, and in the foot the way to every customer
    (`installed`, Müşteriler's Tümü). A week nobody arrived says so."""
    rows = []
    for c in arrived[:NEWEST]:
        word, _tone = admin_account.standing_word(c.status, c.gone)
        waiting = records.is_waiting(c.status, c.gone)
        pill = kit.pill(word, tone="attn" if waiting else _STANDING_TONE[c.status] if c.status in _STANDING_TONE else "")
        when = fmt.moment_text(c.installed_at, now=now, time=False)
        rows.append(f'<div class="ops-kv"><div class="ops-kv-b">{_account(c, base)}<small>{kit.e(when)}</small></div>'
                    f'{pill}</div>')
    body = "".join(rows) or _none(tx("No customer arrived this week."))
    every = tx("1 customer") if installed == 1 else tx("All {n} customers", n=_n(installed))
    return _card("ops-h-new", tx("The newest customers"), tx("this week {n}", n=_n(len(arrived))), body,
                 kit.link(every, f"{base}/admin/installations", arrow=True))


def usage_card(series: list[dict], busiest: "list[admin_customers.Customer]", *, base: str) -> str:
    """"Kullanım": the reviews of each of the last `USAGE_DAYS` days as the catalogue's bar chart drawn small (`kit.bar_chart`:
    a readout a day for a pointer and a keyboard, and a table of every day for a screen reader), the first day and today named
    under it; then the customers with the most reviews — over `admin_customers.DAYS`, WHICH THE LIST'S OWN HEAD SAYS: their
    figures are thirty days', not the fortnight drawn above them. `series` is `metrics.daily`'s points, oldest first, the
    last today. The foot opens İş kuyruğu."""
    days = series[-USAGE_DAYS:]
    counts = [int(p["reviews"]) for p in days]
    today = counts[-1] if counts else 0
    if days:
        labels = [fmt.short_day(p["day"]) for p in days]
        label = tx("Reviews each day over the last {days} days: {total} in all, {today} today.", days=_n(len(days)),
                   total=_n(sum(counts)), today=_n(today))
        chart = kit.bar_chart([float(n) for n in counts], labels, figure=lambda v: _n(int(v)), label=label,
                              tips=[f"{labels[i]}: {kit.reviews_said(n)}" for i, n in enumerate(counts)], height=USAGE_BAR_H,
                              value_name=tx("Reviews"))
        axis = (f'<div class="ops-mini-x" aria-hidden="true"><span>{kit.e(labels[0])}</span>'
                f'<span>{kit.e(tx("today {n}", n=_n(today)))}</span></div>')
        drawn = f'<div class="ops-mini">{chart}{axis}</div>'
    else:
        drawn = ""
    window = _n(admin_customers.DAYS)
    if busiest:
        rows = "".join(f'<div class="ops-rk-h">{_account(c, base)}<span class="ops-v">{kit.e(kit.reviews_said(c.reviews))}'
                       f'</span></div>' for c in busiest)
        top = (f'<div class="ops-top"><div class="ops-sub">{kit.e(tx("Busiest, last {days} days", days=window))}</div>'
               f'{rows}</div>')
    else:
        top = _none(tx("No review in the last {days} days.", days=window))
    return _card("ops-h-usage", tx("Usage"), tx("reviews a day, last {days} days", days=_n(USAGE_DAYS)), drawn + top,
                 kit.link(language.t("nav.queue"), f"{base}/admin/queue", arrow=True))


def _bar_row(name_html: str, value_html: str, share: float, *, attn: bool = False) -> str:
    """A ranked row with its thin bar (`kit.css`'s `.rk-i`): the name and its value on one line, the bar under them — the
    catalogue's own `progress`, in the attention colour for the one row that wants a hand."""
    bar = f'<span class="ops-bar{" attn" if attn else ""}">{kit.progress(share)}</span>'
    return f'<div class="ops-rk-i"><div class="ops-rk-h">{name_html}<span class="ops-v">{value_html}</span></div>{bar}</div>'


def traffic_card(people: People, *, base: str) -> str:
    """"Trafik": where the people of `people.window` days came from (`people_groups`), each group its count, its share of
    them (whole percents that add up, `kit.shares`) and a thin bar; the head says the days the counts are over — the window,
    or the days that could be told apart when those are fewer. With no figure to draw the card says which nothing it is:
    the read failed, no day was counted, no day can be told apart, or nobody came. The foot opens Trafik at this period."""
    window = _people_days(people)
    if people.error is not None:
        body = _none(tx("The traffic count could not be read ({error}).", error=people.error))
    elif people.counted == 0:
        body = _none(tx("No day was counted in this window."))
    elif people.humans is None:
        body = _none(tx("People and bots are not told apart yet."))
    else:
        groups = people_groups(people.sources)
        total = sum(n for _g, n in groups)
        if total:
            shares = kit.shares([float(n) for _g, n in groups])
            body = '<div class="ops-rk">' + "".join(
                _bar_row(f"<span>{kit.e(_group_word(g))}</span>", f"<b>{kit.e(_n(n))}</b> · {kit.e(fmt.percent(share))}",
                         n / total) for (g, n), share in zip(groups, shares)) + "</div>"
        else:
            body = _none(tx("No visit a browser showed arrived on these days."))
    return _card("ops-h-traffic", language.t("view.traffic"), f'{tx("where people came from")}, {window}', body,
                 kit.link(language.t("view.traffic"), f"{base}/admin/traffic?days={people.window}", arrow=True))


def _service_row(r: ServiceRow) -> str:
    title = kit.e(r.title) + (f'<span class="sr">: {kit.e(r.sr)}</span>' if r.sr else "")
    return kit.lrow(title, sub=r.sub, href=r.href, fig=r.figure, wrap=True)


def service_card(rows: list[ServiceRow], *, base: str) -> str:
    """"Servis durumu", the rows of it no other page draws: what the models were paid over the last day, split by vendor
    (the row the runbook sends the operator to, the deploy runbook) — in one compact list card, "Tümünü gör" opening
    Etkinlik. The queue's rows it once led with are İş kuyruğu's figures now, and the İnceleme figure above says what waits;
    the vendor's own balance left with the signup credit's brake (cleanup 8b of the own-key program). With no row to draw — a
    ledger nobody could read — there is no card: "El bekleyenler" is where a ledger that could not be read is said."""
    if not rows:
        return ""
    body = kit.card('<div class="list">' + "".join(_service_row(r) for r in rows) + "</div>", kind="list")
    return kit.section(tx("Service status"), body, id="ops-h-pulse", link=(tx("See all"), f"{base}/admin?view=activity"))


def overview_page(*, figures: list[str], cards: list[str], service: str, hands: str) -> str:
    """Özet, top to bottom as the design of 2026-11-14 draws it (`Operasyon-Acilis`): the title row — the page's name, and at
    its right the window its reviews are read over, AS WORDS AND NOT A CONTROL: no address moves it — then the four
    figures (`figures`), the cards in a row (`cards`: new customers, usage, traffic), the service rows no other page holds
    (`service`, `service_card`; nothing when it has none) and what waits for a hand (`hands`, `priorities_section`). No
    lede."""
    window = f'<span class="ops-window">{kit.e(tx("Last {days} days", days=_n(OVERVIEW_DAYS)))}</span>'
    # THREE CARDS ARE A ROW OF THREE (`admin-layout.css`'s `.ops-cards.ops-cards-3`; not `c3`, which is `ui.css`'s chart
    # series colour and painted the row's gaps): the balances' card is not drawn since step 6 of the own-key program, and
    # a row of four would end on an empty column.
    row = "ops-cards ops-cards-3" if len(cards) == 3 else "ops-cards"
    return kit.page("operasyon", kit.title_row(kit.h1(tx("Summary")), actions=window) + kit.metrics(figures)
                    + f'<div class="{row}">{"".join(cards)}</div>' + service + hands)


# --- Etkinlik (Task 9): what Servis durumu's "Tümünü gör" opens, a design of its own ----------------------------------
#
# THE OLD ACTIVITY AND ACCOUNTS VIEWS' FIGURES AND COLUMNS, in the catalogue's components (D22, the pack's new-design
# section): four figures over `ACTIVITY_DAYS`, the deliveries of all time beside the agents that did not run, every installed
# account, and the year's calendar. The usage-by-account chart folds into the table's Tahsil edilen column (a departure).

#: Etkinlik's route, and its window in days. THE OVERVIEW'S OWN THIRTY DAYS: its Servis durumu opens this page, so the two
#: describe one month; the queue card counts all time and the calendar a year, each saying so in its own heading.
ACTIVITY_ROUTE = "operasyon-etkinlik"
ACTIVITY_DAYS = OVERVIEW_DAYS


#: A standing's tone in a list of accounts (Kayıt arama, Etkinlik): one that runs in the ok wash, a paused one stands out in
#: the critical one, and any other — waiting, departed, or a standing nobody knows — is neutral.
_STANDING_TONE = {"allowed": "ok", "blocked": "crit"}


def standing_pill(status: str, *, gone: bool) -> str:
    """An installation's standing as a pill in a list of accounts — Kayıt arama's account rows and Etkinlik's table. THE
    WORD IS THE ONE EVERY OPERATOR PAGE SAYS (`admin_account.standing_word`: Etkin, Onay bekliyor, Durduruldu, and Ayrıldı for
    one GitHub uninstalled, whatever its standing was; premium panels S4, Task 12's ruling — this list said Engelli and
    Kaldırıldı while Müşteri and Müşteriler said Durduruldu and Ayrıldı); the tone is this list's own (`_STANDING_TONE`)."""
    word, _tone = admin_account.standing_word(status, gone)
    return kit.pill(word, tone="" if gone or status not in _STANDING_TONE else _STANDING_TONE[status])


def activity_figures(t: dict, *, useful: tuple[Optional[int], Optional[int]],
                     duration: Callable[[Any], str]) -> list[str]:
    """Etkinlik's three figures over `t` (`metrics.totals` over `ACTIVITY_DAYS`): Faydalı bulunan — up over all the thumbs on
    the findings (`useful`, each `None` while no scan has read a comment of the window), both counts under it; Medyan süre,
    the slowest tenth under it; Gösterilen / bulunan. `duration` spells a span (`ui.duration`, which a leaf may not import).
    (Yüklenen, what Paddle's top-ups brought in, stood third until every revenue view went: cleanup 8d of the own-key
    program.)

    MEDYAN, NOT ORTALAMA: `totals` measures the median and its p90, and a figure names its population. EACH OF THE FIRST TWO
    KEEPS ITS DEFINITION (Task 9's review), the old tiles' words: what the thumbs measure, and where a review's time runs from
    and to."""
    up, down = useful
    useful_info = (tx("Thumbs up over all thumbs on the findings in this window, one vote per comment. It measures agreement "
                      "with the reader, not whether a finding was correct."), tx("What does found useful measure?"))
    if up is None or down is None:
        found_useful = kit.metric(tx("Found useful"), "—", tx("no reaction read yet"), info=useful_info)
    else:
        found_useful = kit.metric(tx("Found useful"), fmt.percent(100 * up / (up + down)) if up + down else "—",
                                  f"👍 {_n(up)} · 👎 {_n(down)}", info=useful_info)
    median = kit.metric(tx("Median time"), duration(t["median_s"]),
                        tx("p90 {t}", t=duration(t["p90_s"])) if t["p90_s"] is not None else tx("no completed review"),
                        info=(tx("How long a review takes end to end, from the webhook to the comment. The median, with "
                                 "the slowest tenth beside it."), tx("How is the median time measured?")))
    found, written = int(t["found"]), int(t["shown"])      # SHOWN ON THE PULL REQUEST (`records.SHOWN_ON_PR`), not the engine's `published`
    shown = kit.metric(tx("Shown / found"), f"{_n(written)} / {_n(found)}",
                       tx("{share} of them shown", share=fmt.possessive_percent(round(100 * written / found)))
                       if found else tx("nothing found"))
    return [found_useful, median, shown]


def queue_brief(by_state: dict[str, int], *, waiting: Optional[int], week: int, oldest_s: Optional[float],
                base: str) -> list[ServiceRow]:
    """"Teslimatlar, tüm zamanlar": the queue's own table counted by state (`metrics.deliveries`' `by_state`, all time) —
    what was delivered, what waits and for how long, what the queue gave up on and how many of those this week (`week`,
    its `failed_week`: El atılacak's span). A state the table holds no row of counts 0, because the whole table was
    counted. Bekleyen and Pes edilen open the queue's tabs that list them.

    BEKLEYEN IS THE TAB'S OWN COUNT (`waiting`, `metrics.queue_counts`'s `pending`; final review M2), not the table's
    `pending` rows: the figure opens the Bekleyen tab, which lists the unfinished deliveries that are not stranded (a received
    or claimed one in, a stranded `pending` one out), and a figure that counted another set sent the operator to a list of
    another length exactly when a delivery was stranded. `None` is a count that could not be read: "—", never a zero.

    THE AGE IS BEKLEYEN'S TOO (`oldest_s`, `metrics.queue_counts`' `oldest_s`; final re-review N1): it was
    `metrics.deliveries`' `oldest_pending_s`, the overdue alarm's, which counts a stranded delivery that the figure and the tab
    leave out — so with one stranded delivery and nothing else the card read "0" beside "oldest 2h". It leaves the repo diary's
    jobs out (v0.110) and the count beside it holds them: with only those pending, the line says so (`_oldest_words`), never
    that nothing waits."""
    def count(state: str) -> str:
        return _n(by_state[state] if state in by_state else 0)

    waits = _oldest_words(oldest_s, pending=waiting or 0,
                          empty=tx("nothing waiting") if waiting is not None else tx("oldest {age}", age="—"))
    return [ServiceRow(tx("Delivered"), "", count(states.STATE_DONE), None),
            ServiceRow(tx("Pending"), waits, "—" if waiting is None else _n(waiting), f"{base}/admin/queue?view=pending"),
            ServiceRow(tx("Given up on"), tx("this week {n}", n=_n(week)), count(states.STATE_FAILED),
                       f"{base}/admin/queue?view=attention")]


def _stages_said(stages: dict[str, int]) -> str:
    """How many times a stage of a review died, then each stage in words and its count — the most first — as markup: each
    word on a plain `<span data-tip>` holding the stored key, the one place the key is drawn."""
    n = sum(stages.values())
    lead = (tx("1 time, a stage of a review did not run:") if n == 1
            else tx("{n} times, a stage of a review did not run:", n=_n(n)))
    named = ", ".join(f'<span data-tip="{kit.e(key)}">{kit.e(admin_reviews.stage_text(key))}</span> {kit.e(_n(k))}'
                      for key, k in sorted(stages.items(), key=lambda stage: (-stage[1], stage[0])))
    return f"{kit.e(lead)} {named}."


def _units_said(units: dict[str, int]) -> str:
    """How many times a part of a change could not be read — a unit of a review that reads in units (lite, ultra-lean) died —
    as markup: the sentence on a plain `<span data-tip>` holding the units' stored labels and their counts, the one place
    those labels are drawn. A unit's number is its place in one review's reading, so the labels are the tooltip's and the
    count is the sentence's."""
    n = sum(units.values())
    said = (tx("1 time, a part of a change could not be read") if n == 1
            else tx("{n} times, a part of a change could not be read", n=_n(n)))
    keys = ", ".join(f"{key} ({_n(k)})" for key, k in sorted(units.items(), key=lambda unit: (-unit[1], unit[0])))
    return f'<span data-tip="{kit.e(keys)}">{kit.e(said)}</span>.'


def agents_section(agents: dict[str, int], stages: dict[str, int], *, units: dict[str, int], part_reviews: int,
                   days: int) -> str:
    """"Çalışmayan ajanlar" over the last `days`: each agent that did not run, by its roster name, and how many times
    (`agents`, `panel._failures_by_kind`'s first counter), the most first; and, in the card's foot, how many times a part of
    a change could not be read (`units`, the dead units of a review that reads in units) and how many times a stage of a
    review died (`stages`, the rest of the second counter), each said in words (`admin_reviews.stage_text`) with its stored key on a plain
    `data-tip` — never as text, and never inside a `kit.info`, whose screen-reader span would print it.

    ITS POPULATION IS THE REVIEWS THAT RAN AGENTS OR UNITS (`part_reviews`, `metrics.reviews_running_parts`; the failures read
    over the same reviews, `metrics.lens_failures(parts_only=True)`): the look runs neither, so it is no failure — and no review
    whose every part ran either. With no such review the section says so, and never that everything ran."""
    if not part_reviews:
        card = kit.card(kit.empty(tx("No review in the last {days} days ran agents or units.", days=_n(days)), icon="cpu"))
    else:
        total = sum(agents.values())
        # ONE INLINE RUN A FACT, as `accounts_foot`'s: a fact is a flex row, and its words, tooltips and period were each an
        # item of it, spaced apart (seen in the browser).
        lost = [f"<span>{said}</span>" for said in ([_units_said(units)] if units else [])
                + ([_stages_said(stages)] if stages else [])]
        foot = kit.card_foot(lost) if lost else ""
        if total:
            ran = (tx("in 1 review that ran agents or units") if part_reviews == 1
                   else tx("in {n} reviews that ran agents or units", n=_n(part_reviews)))
            rows = "".join(kit.lrow(kit.e(name), fig=_n(n))
                           for name, n in sorted(agents.items(), key=lambda agent: (-agent[1], agent[0])))
            head = kit.card_head(tx("1 time an agent did not run") if total == 1
                                 else tx("{n} times an agent did not run", n=_n(total)), qualifier=ran)
            card = kit.card(f'<div class="list">{rows}</div>', head=head, foot=foot, kind="list")
        else:
            none = (tx("No agent failed to run in the one review that ran agents or units.") if part_reviews == 1
                    else tx("No agent failed to run in the {n} reviews that ran agents or units.", n=_n(part_reviews)))
            # NO TICK OVER A LOSS (Task 9's review): with a unit or a stage lost in the foot, nothing here is all clear.
            card = kit.card(kit.empty(none, icon="cpu" if lost else "check"), foot=foot, kind="list")
    return kit.section(tx("Agents that failed to run"), card, id="agents",
                       info=(tx("A review that finishes with an agent dead still returns a well-formed document, so this "
                                "is the only place the loss shows."), tx("Why count the agents that did not run?")))


class ActivityAccount(NamedTuple):
    """One installed account of Etkinlik's table, as the route read it: its id, login and standing; the window's reviews
    (`metrics.fleet`); the thumbs on its findings, both `None` while no scan has read one of its comments; its newest review
    ever, `None` for none; and when it stored its key, `None` for none — Müşteriler's own `key_set_at`, the same read
    (step 6 of the own-key program, PR 4). (What the window was billed, and the balance with its days, left with the
    charge: cleanup 8d of the own-key program.)"""
    installation_id: int
    login: str
    status: str
    reviews: int
    up: Optional[int]
    down: Optional[int]
    last: Optional[dt.datetime]
    key_set_at: Optional[dt.datetime]


#: The accounts table's columns as `kit.table` takes them: the customer takes the rest; "İncelemeler" is the widest head (measured
#: at 1440 in the browser, Task 9), and the console's "ölçülmüyor" (Task 10) is narrower than the word it replaced.
#: Anahtar is as wide as "var · 31 Aralık 2025", the longest day `admin_customers.key_words` writes (step 6, PR 4). (A
#: Tahsil edilen column stood after İncelemeler until nothing was charged: cleanup 8d of the own-key program.)
ACCOUNT_COLUMNS = ["", "120px", "120px", "152px", "120px"]


def _account_row(a: ActivityAccount, *, index: int, now: dt.datetime, base: str) -> str:
    """One account as the table draws it; on a narrow card its customer and key on line 1, its reviews and its newest
    review on line 2. The key's words are Müşteriler's own cell (`admin_customers.key_words`)."""
    href = f"{base}/admin/i/{int(a.installation_id)}"
    standing = "" if a.status == "allowed" else " " + standing_pill(a.status, gone=False)
    name = f'<div class="pr-cell"><a class="pr-link" href="{kit.e(href)}">{kit.e(a.login)}</a>{standing}</div>'
    reviews = kit.reviews_said(a.reviews)
    useful = f"{_n(a.up)} / {_n(a.down)}" if a.up is not None and a.down is not None else "—"
    last = fmt.moment(a.last, now=now, time=False) if a.last is not None else "—"
    first = (f'<tr id="a-{int(index)}" data-href="{kit.e(href)}"><td class="td-pr">{name}</td>'
             f'<td class="td-sh num"><span class="sh" aria-hidden="true">{kit.e(_n(a.reviews))}</span>'
             f'<span class="sh-words" aria-hidden="true">{kit.e(reviews)}</span><span class="sr">{kit.e(reviews)}</span></td>'
             f'<td class="num narrow-hide">{kit.e(useful)}</td>')
    key = kit.e(admin_customers.key_words(a.key_set_at, now=now))
    return first + f'<td class="td-cost num ink">{key}</td><td class="td-when num">{last}</td></tr>'


#: How many accounts Etkinlik's table opens with, and each "Daha fazla göster" adds: the catalogue's page of rows.
ACCOUNTS_BATCH = kit.PAGE_ROWS


def accounts_shown(asked: Optional[str], total: int) -> int:
    """How many of `total` accounts an address asks the table for (`?n=`): `ACCOUNTS_BATCH` unless it names a positive number
    — İş kuyruğu's one reading of `n` (`admin_queue.shown_of`) — and never more than there are."""
    return admin_queue.shown_of(asked or "", total, batch=ACCOUNTS_BATCH)


def accounts_table(rows: list[ActivityAccount], *, shown: int, now: dt.datetime, base: str) -> str:
    """"Hesaplara göre": every installed account in `rows`' order — the busiest first, `metrics.fleet`'s — as the accounts
    view's columns: Müşteri, İncelemeler, Faydalı / değil, Anahtar, Son inceleme; each row opens the account.
    The table only: its card and foot are the page's (`activity_page`).

    IN BATCHES, NEVER CUT (the controller's ruling on Task 9): the first `shown` rows (`accounts_shown`), each `id="a-{i}"` by
    its place in the whole list, and while rows remain a "Daha fazla göster" to the next batch that lands on the first row it
    adds — İş kuyruğu's idiom. A table that stopped at a number would read as one that covered every account.

    ANAHTAR IS MÜŞTERİLER'S OWN COLUMN (step 6 of the own-key program, PR 4; `admin_customers.key_words`): no balance gates
    any work. Tahsil edilen left with the charge, as it did on Müşteriler (cleanup 8d)."""
    head = [(tx("Customer"), ""), (tx("Reviews"), "num"),
            (tx("Useful / not"), "num narrow-hide"), (tx("Key"), "num"), (tx("Last review"), "num")]
    more = (kit.more(f"{base}/admin?view=activity&n={shown + ACCOUNTS_BATCH}#a-{shown}", label=tx("Show more"))
            if shown < len(rows) else "")
    return (kit.table(head, [_account_row(a, index=i, now=now, base=base) for i, a in enumerate(rows[:shown])],
                      caption=tx("Every installed account, the busiest first"),
                      cols=ACCOUNT_COLUMNS,
                      empty=kit.empty(tx("No account is installed."), icon="users"))
            + more + kit.row_links())


def accounts_foot(t: dict, *, merged: "tuple[int, int]", held: "tuple[int, int]", duration: Callable[[Any], str]) -> list[str]:
    """The accounts card's foot over `t` (`metrics.totals`): how long a pull request took to merge — its median, how many
    merged, and how many reviews finished only after the merge — and how many of the shown findings judged at a merge had
    changed by it, with the same of the held-back ones. Each a fact as markup, its figure in bold, and each keeps the old tile's
    definition behind its (i) (Task 9's review): what the merge's clock counts, and that "changed" reads the code.

    `merged` IS `(addressed, judged)` OVER THE FINDINGS SHOWN ON THE PULL REQUEST (`posted.changed_before_merge`, the fleet's
    form), the pair the words "of {j} shown" name, and `held` the COMPLEMENT over the same judged set
    (`posted.held_changed_before_merge`: judged at a merge and not shown, declined and stood-down findings among them), so a
    judged finding is in exactly one half. `t`'s own pairs count what the engine published and are read by neither."""
    addressed, judged = merged
    held_addressed, held_judged = held
    days = _n(int(t["days"]))
    merge_info = kit.info(tx("From the review's comment to the pull request merging. Pull requests that never merged are "
                             "not counted."), name=tx("How is the time to merge measured?"))
    changed_info = kit.info(tx("Of the findings shown on pull requests that later merged, the share whose lines had changed "
                               "by the time they did. It reads what happened to the code, not whether anyone replied."),
                            name=tx("What does changed before the merge read?"))
    if t["merged"]:
        merged_said = (tx("1 pull request merged") if t["merged"] == 1
                       else tx("{n} pull requests merged", n=_n(t["merged"])))
        p90 = "" if t["p90_merge_s"] is None else " · " + kit.e(tx("p90 {t}", t=duration(t["p90_merge_s"])))
        late = ("" if not t["late"] else " · " + kit.e(tx("1 review finished after the merge") if t["late"] == 1 else
                                                         tx("{n} reviews finished after the merge", n=_n(t["late"]))))
        merge = (f'{kit.e(tx("Time to merge"))}{merge_info} <b>{kit.e(duration(t["median_merge_s"]))}</b>{p90} · '
                 f'{kit.e(merged_said)}' + late)
    else:
        merge = kit.e(tx("No pull request merged in the last {days} days", days=days)) + merge_info
    if judged:
        held_part = ("" if not held_judged else " · " + kit.e(
            tx("held back: {a} of {j}", a=_n(held_addressed), j=_n(held_judged))))
        changed = (f'{kit.e(tx("Changed before the merge"))}{changed_info} '
                   f'<b>{kit.e(fmt.percent(100 * addressed / judged))}</b> · '
                   f'{kit.e(tx("{a} of {j} shown", a=_n(addressed), j=_n(judged)))}' + held_part)
    else:
        changed = kit.e(tx("No shown finding was judged at a merge yet")) + changed_info
    # ONE INLINE RUN A FACT: a fact is a flex row (for an icon), and its words beside its bold figure were each a column
    # of it on a phone (seen at 390px).
    return [f"<span>{merge}</span>", f"<span>{changed}</span>"]


def activity_calendar(activity: dict) -> str:
    """İnceleme takvimi's card: the year `metrics.activity_days` read, its busiest day in the head, a day before the first
    review ever (`first`) drawn as never counted (`kit.heatmap(first=)`, "sayım öncesi") — not as a day of nothing. With
    no review ever there is no year to draw, and the card says so."""
    counts, end, first = activity["counts"], activity["end"], activity["first"]
    if first is None:
        return kit.card(kit.empty(tx("No review has run yet."), icon="chart-column"))
    busiest = max(((v, d) for d, v in counts.items() if v), default=None)
    qualifier = (tx("busiest day {date}, {value}", date=language.day_month(busiest[1]), value=kit.reviews_said(busiest[0]))
                 if busiest else "")
    label = tx("Daily reviews over the last 12 months")
    today = counts[end] if end in counts else 0
    summary = (label + ". " + (qualifier + "; " if qualifier else "")
               + tx("today {value}", value=kit.reviews_said(today)) + ".")
    grid = kit.heatmap(counts, end=end, label=label, legend=(tx("Few"), tx("Many")), summary=summary, first=first)
    return kit.card(grid, head=kit.card_head("", qualifier=qualifier) if qualifier else "")


def activity_page(*, back: str, figures: list[str], queue: list[ServiceRow], agents: str, accounts: str, calendar: str,
                  foot: list[str]) -> str:
    """Etkinlik (`kit.page(ACTIVITY_ROUTE, …)`), top to bottom: "← Özet" (`back`, the opening page's address), the title
    and the lede that names its window, the four figures, "Teslimatlar, tüm zamanlar" (`queue`) beside "Çalışmayan
    ajanlar" (`agents`, `agents_section`) in the catalogue's two-up row, "Hesaplara göre" — `accounts` (`accounts_table`)
    in a table card with `foot` (`accounts_foot`) — and "İnceleme takvimi, son 12 ay" (`calendar`, `activity_calendar`).
    The queue card's (i) says why its count is not the sidebar's."""
    title = kit.title_row(kit.h1(language.t("view.activity")), back=(tx("Summary"), back),
                          lede=tx("The last {days} days across every customer.", days=_n(ACTIVITY_DAYS)))
    rows = '<div class="list">' + "".join(_service_row(r) for r in queue) + "</div>"
    deliveries = kit.section(tx("Deliveries, all time"), kit.card(rows, kind="list"), id="ops-h-deliveries",
                             info=(tx("To handle counts the last {days} days; this card counts all time.",
                                      days=_n(metrics.ATTENTION_DAYS)), tx("What does this card count?")))
    table = kit.section(tx("Across accounts"), kit.card(accounts, foot=kit.card_foot(foot), kind="tbl"),
                        id="ops-h-accounts")
    year = kit.section(tx("Review calendar, last 12 months"), calendar, id="ops-h-calendar")
    return kit.page(ACTIVITY_ROUTE, title + kit.metrics(figures)
                    + f'<div class="ops-two" style="{TWO_UP}">{deliveries}{agents}</div>' + table + year)
