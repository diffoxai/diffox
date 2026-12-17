"""Büyüme (`/admin/growth`) and Hesaplar (`/admin/growth?view=accounts`), the operator's growth pages (premium panels S5, Tasks 11 and 12).

A LEAF MODULE: it imports none of `ui`, `console`, `panel`, so a page body is a pure renderer of what the route read and handed over.

BÜYÜME (Task 11) is `growth.business`'s figure in the catalogue's components: the month's new customers. ITS POPULATION IS
ONE: the accounts `growth.scoped` keeps — customers, or every account under the switch — and the lede and the figure's (i) say
which. (Two more figures — the paying customers and the top-ups — the first week's funnel and eight weeks of top-ups stood
here until every revenue view went, with the own-key program's cleanup.)
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, Optional

from diffox.service import admin_overview, fmt, growth, kit, language
from diffox.service.language import tx

ROUTE = "operasyon-buyume"
ACCOUNTS_ROUTE = "operasyon-hesaplar"
#: How many of the last weeks a chart's foot adds up ("uninstalled in the last four weeks").
FOOT_WEEKS = 4


def week_names(weeks: list[dt.date]) -> list[str]:
    """A chart's week labels: each Monday as the axis spells a day, the last "this week" — the week still being counted."""
    return [fmt.short_day(monday) for monday in weeks[:-1]] + [tx("this week")]


def scope_switch(*, internal: bool, customers_href: str, internal_href: str) -> str:
    """The title row's one segmented control: customers alone, or every account. Two addresses of one page, so it is
    links (`kit.seg_links`). The word is "Dahili" (S4's), the same one the pill, the chip and the account's switch say."""
    return kit.seg_links([(tx("Customers"), customers_href, not internal),
                          (tx("Including internal accounts"), internal_href, internal)], label=tx("Which accounts"))


def _population(tip: str, internal: bool) -> str:
    """A figure's (i) names its population: under the switch's wider scope it says so, in the lede's own sentence."""
    return f"{tip} {tx('Internal accounts included.')}" if internal else tip


def figures(b: dict, *, internal: bool) -> list[str]:
    """The metric card, from `growth.business`: this month's new customers against last month's. Its (i) names what it
    counts and its window. (The payers and the top-ups were two more, until every revenue view went: cleanup 8d.)"""
    today = b["month"].replace(day=b["day"])
    return [
        kit.metric(tx("New customers"), fmt.number(b["new"]), tx("last month {n}", n=fmt.number(b["new_before"])),
                   info=(_population(tx("A customer is new in the month of its first install; installing again does not "
                                        "make it new twice. This month: 1–{day}; last month: the whole month. Months "
                                        "are UTC.", day=fmt.short_day(today)), internal),
                         tx("How are new customers counted?")))]


def _percent(got: int, of: int) -> str:
    """A whole percent, a true half rounded up in exact arithmetic (a float's `round` would take 12.5 down)."""
    return fmt.share(got, of)


def empty_scope(*, left_out: int, internal: bool, include_href: str) -> str:
    """An empty scope says what it left out: no account at all, or customers none yet with the internal ones named and the
    way to see them. The title row and the switch are still drawn around it (`growth_page`)."""
    if internal or not left_out:
        return kit.card(kit.empty(tx("No account has installed yet."), icon="users"))
    said = (tx("No customer has installed yet. 1 account on the box is internal and left out.") if left_out == 1
            else tx("No customer has installed yet. {n} accounts on the box are internal and left out.",
                    n=fmt.number(left_out)))
    return kit.card(kit.empty(said, icon="users", action=kit.link(tx("Include the internal accounts"), include_href)))


def growth_page(*, switch: str, internal: bool, figures: list[str], accounts: str, empty: str = "") -> str:
    """Büyüme (`kit.page(ROUTE, …)`): the title and its lede, whose population is named, the one switch and the way to
    Hesaplar (`accounts`, `accounts_href`'s address in the page's scope), then the figures — or `empty` alone when the scope
    holds no account (markup, `empty_scope`). THE WAY TO HESAPLAR stood on the first week's funnel, whose section left with
    the payments it counted (cleanup 8d of the own-key program); it is the title row's now, so the page keeps it."""
    lede = tx("New customers this month.")
    if internal:
        lede += " " + tx("Internal accounts included.")
    heading = kit.title_row(kit.h1(language.t("nav.growth")), lede=lede,
                            actions=switch + kit.link(tx("Accounts"), accounts))
    return kit.page(ROUTE, heading + (empty or kit.metrics(figures)))


# --- Hesaplar (Task 12): where each account stands, its path, its weeks, its cohorts, in words --------------------------------

def accounts_href(base: str, *, internal: bool, show: str = "all", anchor: str = "") -> str:
    """Hesaplar's address: the view, the scope a reader came with and the list's filter — each only when it is not the default
    — and the list's anchor. THE ONE BUILDER of every link to this page (Büyüme's, the tiles', the chips', the redirects'), so
    none of them can forget `internal`."""
    query = "&".join(part for part in ("view=accounts", "internal=1" if internal else "",
                                       "" if show == "all" else f"show={show}") if part)
    return f"{base}/admin/growth?{query}{anchor}"


def scope_words(internal: bool) -> str:
    """Who a figure of this page counts, said at the head of its (i): customers, or every account when the switch is wide."""
    return tx("Customers and internal accounts") if internal else tx("Customers")


def _pull_requests(n: int) -> str:
    return tx("1 pull request") if n == 1 else tx("{n} pull requests", n=fmt.number(n))


def state_pill(state: str) -> str:
    """An account's growth state as a pill: Aktif in `ok`, Takılı `attn`, Yeni kurulan `info`, Durduruldu `crit`, Boşta and
    Ayrıldı neutral. "Yeni kurulan" is the state `new` — installed under `growth.STUCK_AFTER` ago with no review yet — and not
    Büyüme's calendar-month "Yeni müşteri": two populations, two roots. A state this table does not know is worded, never
    printed."""
    words = {"active": (tx("Active"), "ok"), "stuck": (tx("Stalled"), "attn"), "new": (tx("Newly installed"), "info"),
             "idle": (tx("Idle"), ""), "blocked": (tx("Halted"), "crit"), "gone": (tx("Uninstalled"), "")}
    word, tone = words.get(state, (tx("Unknown"), ""))
    return kit.pill(word, tone=tone)


def reason_words(reason: Optional[tuple[str, dict]]) -> str:
    """`growth.reason_of`'s key in the reader's language, its date through `fmt.short_day`; "" when there is no reason.
    EVERY KEY OF `growth.REASONS` HAS A WORD HERE, and one this table lacks is worded as a reason this version has no
    words for, never printed."""
    if reason is None:
        return ""
    key, p = reason
    n = p["n"] if "n" in p else 0
    prs = _pull_requests(p["rows"] if "rows" in p else n)
    reviews = p["reviews"] if "reviews" in p else 0
    refused = {
        "refused:no_key": lambda: tx("{prs} refused, no Anthropic key", prs=prs),
        "refused:capped": lambda: tx("{prs} over the cap", prs=prs),
        "refused:not_allowed": lambda: tx("{prs} refused before admission", prs=prs),
        "refused:paused": lambda: tx("{prs} paused", prs=prs)}
    words = {
        "gone_after": lambda: (tx("uninstalled after 1 review") if reviews == 1
                               else tx("uninstalled after {n} reviews", n=fmt.number(reviews))),
        "gone_before": lambda: tx("uninstalled before a review"),
        "blocked": lambda: tx("blocked by an operator"),
        "waiting": lambda: tx("waiting for admission"),
        "no_pr_yet": lambda: tx("no pull request yet"),
        "no_pr_arrived": lambda: tx("no pull request has arrived"),
        "none_reviewed": lambda: tx("{prs}, none reviewed", prs=prs),
        "reinstalled": lambda: tx("reinstalled on {day}", day=fmt.short_day(fmt.utc_day(p["on"]))) if "on" in p else "",
        **refused}
    return words[key]() if key in words else tx("A reason this version has no words for")


def _show_button(href: str, name: str) -> str:
    """A tile's way to the list it counts: a small quiet button in the card's head, named for what it opens."""
    return (f'<a class="btn btn-ghost btn-sm" href="{kit.e(href)}" aria-label="{kit.e(name)}">'
            f'{kit.e(tx("Show"))}</a>')


def strip(t: dict, *, internal: bool, base: str) -> list[str]:
    """Aktif, Ayrılan and Takılan: the old tiles' counts and notes, each leading to the list it counts (`?show=`, the list's
    anchor, `internal` kept). New is Büyüme's. EACH (i) NAMES ITS POPULATION, and the first says that "Aktif" is
    the growth state — a review within `growth.RECENT` — and not the standing "Etkin" of Müşteriler, which is the gate's word
    for an allowed account (the word is read from `admin_account`'s own, through the same `tx` key)."""
    scope = scope_words(internal)
    recent = fmt.number(growth.RECENT.days)
    hours = fmt.number(int(growth.STUCK_AFTER.total_seconds() // 3600))

    def to(show: str) -> str:
        return accounts_href(base, internal=internal, show=show, anchor="#accounts")
    return [
        kit.metric(tx("Active"), fmt.number(t["active"]), tx("a review in the last {n} days", n=recent),
                   action=_show_button(to("active"), tx("Show the active accounts")),
                   info=(tx("{scope}: accounts with a completed review in the last {n} days. This is the growth state "
                            "“{active}”, not the standing “{enabled}” on the Customers page, which is the gate's "
                            "word for an allowed account.", scope=scope, n=recent, active=tx("Active"), enabled=tx("Enabled")),
                         tx("How are active accounts counted?"))),
        kit.metric(tx("Gone"), fmt.number(t["gone"]), tx("uninstalled in the last {n} weeks", n=fmt.number(growth.WEEKS)),
                   action=_show_button(to("gone"), tx("Show the accounts that left")),
                   info=(tx("{scope}: accounts that have no installation left, the last one uninstalled in the last {n} "
                            "weeks. A reinstall brings an account back.", scope=scope, n=fmt.number(growth.WEEKS)),
                         tx("How are the accounts that left counted?"))),
        kit.metric(tx("Stalled accounts"), fmt.number(t["stuck"]),
                   tx("no review {hours} hours after installing", hours=hours),
                   action=_show_button(to("hand"), tx("Show the accounts that need a hand")),
                   info=(tx("{scope}: accounts with no completed review {hours} hours after installing, whatever their age "
                            "now.", scope=scope, hours=hours),
                         tx("How are stalled accounts counted?")))]


def path(counts: list, *, scope: str) -> str:
    """"The path of the accounts that installed in the last 12 weeks": four steps, nested, `kit.bar_list` — the accounts whose
    first install fell in these weeks, at the furthest step each reached. (A fifth, "Topped up", left with every revenue
    view: cleanup 8d of the own-key program.) The bar is a share of the first step, the note under a step
    is how many of the step before reached it and a percentage of them only from `growth.PERCENT_FROM`."""
    weeks = fmt.number(growth.WEEKS)
    tip = tx("{scope}: accounts whose first install was in the last {n} weeks, each at the furthest step it reached. A step "
             "counts only the accounts that reached every step before it. Came back is a review {hours} hours or more after the "
             "first. A percentage shows from {floor} accounts.",
             scope=scope, n=weeks, floor=fmt.number(growth.PERCENT_FROM),
             hours=fmt.number(int(growth.CAME_BACK_AFTER.total_seconds() // 3600)))
    heading = tx("The path of the accounts that installed in the last {n} weeks", n=weeks)
    if not counts[0]:
        body = kit.card(kit.empty(tx("No account first installed in the last {n} weeks.", n=weeks), icon="users"))
    else:
        steps = {"Installed": tx("Installed"), "Admitted": tx("Admitted"), "First review": tx("First review"),
                 "Came back": tx("Came back")}
        rows, before = [], None
        for name, n in zip(growth.STEPS, counts):
            if before is None:
                sub = tx("{n} accounts", n=fmt.number(n)) if n != 1 else tx("1 account")
            else:
                sub = tx("{n} of {m}", n=fmt.number(n), m=fmt.number(before))
                if before >= growth.PERCENT_FROM:
                    sub += " · " + _percent(n, before)
            rows.append((steps[name] if name in steps else tx("A step"), sub, n / counts[0], fmt.number(n)))
            before = n
        body = kit.card(kit.bar_list(rows, label=heading), kind="list")
    return kit.section(heading, body, id="hes-h-path", info=(tip, tx("How is the path counted?")))


def _count_tips(names: list[str], values: list[int]) -> list[str]:
    return ([tx("Week of {day}: {n}", day=names[i], n=fmt.number(values[i])) for i in range(len(values) - 1)]
            + [tx("This week: {n}", n=fmt.number(values[-1]))])


def _foot(series: list) -> str:
    return fmt.number(sum(series[-FOOT_WEEKS:]))


def weekly(w: dict, *, names: list[str], scope: str) -> str:
    """"New accounts a week" and "Active accounts a week", two cards side by side over the last `growth.WEEKS` weeks, each with
    one fact in its foot: the accounts that left in the last `FOOT_WEEKS`, and the reviews of them."""
    weeks = fmt.number(growth.WEEKS)

    def card(heading: str, key: str, ident: str, tip: str, name: str, foot: str) -> str:
        chart = kit.bar_chart([float(v) for v in w[key]], names, figure=fmt.number, tips=_count_tips(names, w[key]),
                              label=tx("{what}, the last {n} weeks", what=heading, n=weeks), value_name=heading)
        head = kit.card_head("", qualifier=tx("last {n} weeks", n=weeks))
        return kit.section(heading, kit.card(chart, head=head, foot=kit.card_foot([kit.e(foot)])), id=ident, info=(tip, name))
    new = card(tx("New accounts a week"), "new", "hes-h-new",
               tx("{scope}: counted by the week an account first installed, Monday to Sunday UTC, the last {n} weeks; the "
                  "last bar is this week so far.", scope=scope, n=weeks),
               tx("How are new accounts counted?"),
               tx("Uninstalled in the last {n} weeks: {gone}", n=fmt.number(FOOT_WEEKS), gone=_foot(w["gone"])))
    active = card(tx("Active accounts a week"), "active", "hes-h-active",
                  tx("{scope}: accounts with at least one completed review that week, the last {n} weeks; the last bar is "
                     "this week so far.", scope=scope, n=weeks),
                  tx("How are active accounts a week counted?"),
                  tx("Reviews in the last {n} weeks: {reviews}", n=fmt.number(FOOT_WEEKS), reviews=_foot(w["reviews"])))
    return f'<div class="hes-two" style="{admin_overview.TWO_UP}">{new}{active}</div>'


def cohort_table(rows: list, *, scope: str) -> str:
    """"Cohorts": the accounts that first installed in each week of the last `growth.WEEKS`, and how many reviewed in each of
    the `growth.COHORT_WEEKS` weeks after (`kit.cohorts`). A measured zero is shaded and a week still to come is empty."""
    weeks, columns = fmt.number(growth.WEEKS), fmt.number(growth.COHORT_WEEKS)
    tip = tx("{scope}: accounts that first installed in the last {n} weeks, grouped by the week they installed. w0 is that "
             "week, and each cell counts the accounts with a completed review in the week it names, up to {cols} weeks. A "
             "shaded 0 was measured, an empty cell is a week still to come, and a share shows from {floor} accounts.",
             scope=scope, n=weeks, cols=columns, floor=fmt.number(growth.PERCENT_FROM))
    if not rows:
        body = kit.card(kit.empty(tx("No account first installed in the last {n} weeks.", n=weeks), icon="users"))
    else:
        grid = kit.cohorts([(fmt.short_day(monday), n, cells) for monday, n, cells in rows],
                           head=(tx("Install week"), tx("Accounts")),
                           columns=[tx("w{n}", n=k) for k in range(growth.COHORT_WEEKS)], percent_from=growth.PERCENT_FROM,
                           caption=tx("Accounts with a review in each week after the week they installed"))
        body = kit.card(grid, head=kit.card_head("", qualifier=tx("installed in the last {n} weeks", n=weeks)))
    return kit.section(tx("Cohorts"), body, id="hes-h-cohorts", info=(tip, tx("How are the cohorts counted?")))


def speed(sp: dict, *, duration: Callable[[float], str], scope: str) -> str:
    """"Speed": the median time to the first review as a metric card, over the accounts that took the step and with how
    many did; a step nobody took is "—". The formatter of a span is passed in (`ui.duration` is the shell's). (Two more
    medians, to the first top-up and the reviews before it, left with every revenue view: cleanup 8d.)"""
    weeks = fmt.number(growth.WEEKS)

    def card(label: str, key: str, shown: Callable) -> str:
        got = sp[key]
        if got is None:
            return kit.metric(label, "—", tx("nobody yet"))
        value, n = got
        return kit.metric(label, shown(value), tx("1 account") if n == 1 else tx("median of {n}", n=fmt.number(n)))

    def span(delta: dt.timedelta) -> str:
        return duration(delta.total_seconds())
    tip = tx("{scope}: accounts whose first install was in the last {n} weeks. Each median is over the accounts that took the "
             "step, and says how many did.", scope=scope, n=weeks)
    body = kit.metrics([card(tx("To the first review"), "first_review", span)])
    return kit.section(tx("Speed"), body, id="hes-h-speed", info=(tip, tx("How is the speed counted?")))


def chip_items(counts: dict, show: str, *, base: str, internal: bool) -> list:
    """The list's six chips as `kit.chips` takes them: the filter's word, its address (the list's anchor, `internal` kept), lit
    when it is the one shown, and how many accounts it holds."""
    words = {"all": tx("All"), "hand": tx("Needs a hand"), "active": tx("Active"), "idle": tx("Idle"),
             "new": tx("New"), "gone": tx("Gone")}
    return [(words[key], accounts_href(base, internal=internal, show=key, anchor="#accounts"), key == show, counts[key])
            for key in growth.SHOWS]


def _account_row(a: growth.Account, now: dt.datetime, *, base: str, internal: bool) -> str:
    href = f"{base}/admin/i/{int(a.newest)}"
    pill = " " + kit.pill(tx("Internal")) if internal and a.internal else ""
    name = f'<div class="pr-cell"><a class="pr-link" href="{kit.e(href)}">{kit.e(a.login)}</a>{pill}</div>'
    said = kit.reviews_said(a.reviews)
    last = fmt.moment_text(a.last_review, now=now, time=False) if a.last_review else "—"
    why = reason_words(growth.reason_of(a, now)) or "—"
    return (f'<tr data-href="{kit.e(href)}"><td class="td-pr">{name}</td>'
            f'<td class="td-cost">{state_pill(growth.state(a, now))}</td><td class="td-repo">{kit.e(why)}</td>'
            f'<td class="td-sh num"><span class="sh" aria-hidden="true">{kit.e(fmt.number(a.reviews))}</span>'
            f'<span class="sh-words" aria-hidden="true">{kit.e(said)}</span><span class="sr">{kit.e(said)}</span></td>'
            f'<td class="td-when">{kit.e(last)}</td></tr>')


#: Hesaplar's list columns: the account, its state, the reason, its reviews, its last review. STARTING WIDTHS, measured in
#: German and French in Task 16 and corrected there if a header is cut.
COLUMNS = ["", "176px", "168px", "120px", "124px"]


def accounts_table(listed: list, *, now: dt.datetime, base: str, chips: list, scope: str, internal: bool) -> str:
    """"Where each account stands": the six chips, then one row an account — its name (opening its newest installation) with the
    Dahili pill in the wide scope only, its state, why, its reviews and its last one. `id="accounts"` is the anchor every tile,
    chip and link of the page leads to."""
    tip = tx("{scope}: accounts that were not uninstalled before the last {n} weeks, with what each is doing now. The "
             "chips count the accounts of each kind.", scope=scope, n=fmt.number(growth.WEEKS))
    head = [(tx("Account"), ""), (tx("State"), ""), (tx("Reason"), ""), (tx("Reviews"), "num"), (tx("Last review"), "")]
    table = kit.table(head, [_account_row(a, now, base=base, internal=internal) for a in listed],
                      caption=tx("Where each account stands"), cols=COLUMNS,
                      empty=kit.empty(tx("No account here."), icon="users")) + kit.row_links()
    return kit.section(tx("Where each account stands"), kit.chips(chips, label=tx("Which accounts")) + kit.card(table, kind="tbl"),
                       id="accounts", info=(tip, tx("Which accounts are listed?")))


def accounts_page(*, switch: str, back_href: str, internal: bool, parts: list[str], empty: str = "") -> str:
    """Hesaplar (`kit.page(ACCOUNTS_ROUTE, …)`): a detail page — one back link to Büyüme, no crumbs — the title "Hesaplar" and
    its lede, Büyüme's own switch, then `parts` in the order the page draws them (the strip, the path, the weeks, the
    cohorts, the speed, the list) — or `empty` alone when the scope holds no account."""
    lede = tx("Where each account stands, how far new ones get and how the last {n} weeks went.", n=fmt.number(growth.WEEKS))
    if internal:
        lede += " " + tx("Internal accounts included.")
    heading = kit.title_row(kit.h1(language.t("view.accounts")), lede=lede, actions=switch,
                            back=(language.t("nav.growth"), back_href))
    return kit.page(ACCOUNTS_ROUTE, heading + (empty or "".join(parts)))
