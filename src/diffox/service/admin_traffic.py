"""Trafik: the operator's traffic page (premium panels S6; spec §4.7 `operasyon-trafik`).

THE PAGE HAS ITS OWN ADDRESS, `/admin/traffic`, and was the fourth view of Büyüme until S6. It is drawn over a
`traffic_page.Traffic`, the value `traffic_page.page` derives from one read; this module only prints it. What is here
so far is the page's head: the title row and its period control, ONE notice that says what the counter did not count,
the five metrics, Gün gün (two panels, a readout, a day table in batches, the arrivals told apart into people and bots),
Botlar (the machines that read the site, by name, and an estimate of those that look like a browser), Kanallar (the first `SOURCES_SHOWN` channels, the
rest folded into one row, a daily line each, and the AI assistant as a row of its own), Sayfalar (by the operator's name, its
path under it), the pair Haftanın günleri and Dil, Blog yazıları (a post over its six addresses, sorted through real header
links) and Basıştan kuruluma (the presses and the customers' first installs). The two enhancement scripts arrive one task at a
time, each with its tests on the real route.

THE NOTICE IS ONE, WHATEVER THE FLAWS (spec §4.1: at most one notice a page). Each flaw a window has is a line of it, in
the order a reader needs them — a day nobody counted, the days of the window before the previous one's trust, the
days before counting began, the increments the counter could not keep — and a flaw the window does not have is no line.
A clean window has no notice at all. The lost-increments line was an amber notice on Büyüme and is `info` here: a fact
about the measurement that nobody has to act on (the pack departure `lost-line-is-info`; the kind is `notice_kind`, one
word, if amber is wanted back).

A DASH IS NEVER A ZERO. A figure over a window with no counted day is "—", and the sub-line under it says why in the
words of the window ("sayılan gün yok"); a quiet counted day is a measured zero and prints as one. The page prints a
percentage change only when `traffic_page` hands one over, and the sub-line that stands in its place says WHY there is
none — "son 30 gün" for a whole window, "sayılan 15 günden" for one with days missing — never "not printed".

THE AI ASSISTANT IS A ROW OF KANALLAR AND NOT A VISITOR. Its fetches stand under the fold, in the arrivals
column WITH THEIR OWN UNIT ("500 istek"): the channels above add up to the headline "Gelen ziyaret" and a count of requests
is another population, so a reader who sums the column is never handed the headline and 500 under one name. It has no
share bar, no daily line, and a dash with its reason in the three columns it has no figure for.

A WEEKDAY WITH NO WHOLE COUNTED DAY IS A GAP AND A QUIET ONE IS A ZERO. Haftanın günleri averages the window's whole counted
days (today is out); a weekday that has none is a hatched column with its reason, and one whose days were all quiet is a
measured zero. The foot never names a busiest weekday when its average is nothing, and the spike a busiest weekday owes
its place to is named oldest first.

THE WORDS OF A SENTENCE THAT CARRY A WEEKDAY ARE THEIR OWN KEYS (`monday` … `sunday`), as the short names under the chart
are (`Mon` … `Sun`): German writes its nouns capitalised, so a lower-cased "Montag" would be a misspelling.

A SORT IS AN ADDRESS BEFORE IT IS A SCRIPT. Blog yazıları' six sortable heads are links (`?days=…&sort={key}&dir={desc|asc}`), the
sorted one flipping its direction and every other opening descending, so the order is the server's and the page sorts with no
script at all. The table says whether it holds every post (`data-all`): a script may reorder what is drawn only when nothing
is pending behind a "Show more" row, because an in-place sort of a part would disagree with the server's order.

A POST'S FIGURES ARE THE SUM OVER ITS SIX ADDRESSES, A RATE UNDER THE FLOOR IS A DASH WITH ITS REASON (the floor of every other
rate on the page), AND A POST NOBODY SHARED PRINTS A MEASURED "0 · 0": the share rows are absent for a post that was never
shared, and the table still counted the days.

A LEAF MODULE: it imports `kit`, `fmt`, `language`, `growth`, `traffic`, `traffic_charts` and `traffic_page`, and
nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

import datetime as dt
import re
from fractions import Fraction
from html import escape as e
from typing import Mapping, Optional

from diffox.comment.i18n import LANGUAGE_NAMES
from diffox.service import fmt, growth, kit, language, traffic, traffic_charts, traffic_page
from diffox.service.language import tx
from diffox.service.traffic_charts import Panel
from diffox.service.traffic_page import (BOT_GROUPS, BOT_NAMES, CHANNEL_NAMES, DAYS_SHOWN, POSTS_SHOWN, BotRow, Channel, Day,
                                         PageRow, PostRow, Traffic)

ROUTE = "operasyon-trafik"

#: The notice's kind. One word: `warn` draws the lost-increments line in amber again, as Büyüme drew it.
NOTICE_KIND = "info"


def _gap_line(t: Traffic) -> str:
    dates = fmt.and_list([language.day_month(d) for d in sorted(t.cur.missing, reverse=True)])
    first = (tx("{dates} was not counted.", dates=dates) if len(t.cur.missing) == 1
             else tx("{dates} were not counted.", dates=dates))
    if t.cur.counted == 0:                       # no total to qualify: the metrics say "no day counted" themselves
        return f"<b>{e(first)}</b>"
    rest = (tx("Totals are from the {n} counted day; comparisons use the daily average.", n=t.cur.counted)
            if t.cur.counted == 1
            else tx("Totals are from the {n} counted days; comparisons use the daily average.", n=t.cur.counted))
    return f"<b>{e(first)}</b> {e(rest)}"


def _previous_line(t: Traffic) -> str:
    k = t.prev.days - t.prev.counted
    return e(tx("{k} of the previous {days} days was not counted; no change is printed.", k=k, days=t.prev.days)
             if k == 1 else
             tx("{k} of the previous {days} days were not counted; no change is printed.", k=k, days=t.prev.days))


def _before_line(t: Traffic) -> str:
    when = fmt.on_dates([t.first])
    return e(tx("Counting began {date}; {n} day of this window is before it.", date=when, n=t.cur.before)
             if t.cur.before == 1 else
             tx("Counting began {date}; {n} days of this window are before it.", date=when, n=t.cur.before))


def _lost_line(t: Traffic) -> str:
    said = (tx("{n} count could not be saved", n=fmt.number(t.cur.lost)) if t.cur.lost == 1
            else tx("{n} counts could not be saved", n=fmt.number(t.cur.lost)))
    why = kit.info(tx("The counter knows the increments it could not keep, because of a page or channel that did not fit "
                      "in its memory or a value it could not accept, and counts them here. What is lost when the counter "
                      "restarts is not in this number; the real loss can be larger."),
                   name=tx("Why can a count fail to be saved?"))
    return f"{e(said)} {why}"


def lines(t: Traffic) -> list[str]:
    """The notice's lines as markup, in order; a flaw the window does not have is no line, so `[]` is a clean window."""
    out = []
    if t.cur.missing:
        out.append(_gap_line(t))
    if t.prev.counted > 0 and not t.prev.whole_window:
        out.append(_previous_line(t))
    if t.cur.before:
        out.append(_before_line(t))
    if t.cur.counted > 0 and t.cur.lost:
        out.append(_lost_line(t))
    return out


def notice(t: Traffic) -> str:
    """ONE notice holding every line, or nothing for no line."""
    said = lines(t)
    return kit.notice(NOTICE_KIND, "".join(f"<p>{line}</p>" for line in said)) if said else ""


# --- the four metrics --------------------------------------------------------------------------------------------

def _basis(t: Traffic) -> str:
    """What a figure was counted over, when there is no comparison to print."""
    if t.cur.counted == 0:
        return tx("no day counted")
    if t.cur.whole_window:
        return tx("last {days} days", days=t.days)
    return (tx("from {n} counted day", n=t.cur.counted) if t.cur.counted == 1
            else tx("from {n} counted days", n=t.cur.counted))


def _versus(t: Traffic, change: Optional[int]) -> str:
    """The sub-line of a count: its change against the window before when that prints, else the basis."""
    if change is None:
        return _basis(t)
    return tx("{change} vs the previous {days} days", change=("+" if change > 0 else "") + fmt.percent(change),
              days=t.days)


def _figure(value: Optional[int]) -> str:
    return "—" if value is None else fmt.number(value)


def _views_sub(t: Traffic) -> str:
    if t.cur.counted == 0:
        return tx("no day counted")
    if t.per_visit is None:
        return tx("no visits arrived")
    return tx("{x} pages per visit", x=fmt.number(t.per_visit, 1))


def _rate_sub(t: Traffic) -> str:
    """Under the floor the sub-line says when the rate will be written, before it offers the previous window's: a dash
    over a comparison to a number would read as a rate that fell to nothing. A window with no counted day says so first,
    in the words the other three cards use."""
    if t.cur.counted == 0:
        return _basis(t)
    if t.rate.value is None:
        return (tx("written after {n} visit", n=growth.PERCENT_FROM) if growth.PERCENT_FROM == 1
                else tx("written after {n} visits", n=growth.PERCENT_FROM))
    if t.rate.previous is not None:
        return tx("{x} in the previous {days} days", x=fmt.number(t.rate.previous, 1), days=t.days)
    return _basis(t)


def _told_apart_days(n: int) -> str:
    return tx("from {n} day told apart", n=n) if n == 1 else tx("from {n} days told apart", n=n)


def _people_sub(t: Traffic) -> str:
    """The people card's one sub-line: their share of the arrivals over the days told apart, and how many days those are.
    A window with no counted day says so in the words the other cards use; one with no day told apart says that."""
    if t.cur.counted == 0:
        return tx("no day counted")
    s = t.split
    if s is None:
        return tx("not told apart yet")
    if s.share is None:
        return _told_apart_days(s.days)
    return tx("{share} of visits arriving", share=fmt.percent(s.share)) + " · " + _told_apart_days(s.days)


def metric_cards(t: Traffic) -> list[str]:
    """The five metrics, each with exactly one sub-line."""
    rate = t.rate.value
    rate_sr = ""
    if rate is None:
        rate_sr = (tx("no day counted") if t.cur.counted == 0
                   else tx("not written, fewer than {n} visits", n=growth.PERCENT_FROM))
    return [
        kit.metric(tx("Visits arriving"), _figure(t.arrivals.value), _versus(t, t.arrivals.change),
                   info=(tx("The total includes today's count, which is not finished yet; the change is worked out from "
                            "the daily averages of the days counted in full."), tx("How is this number worked out?"))),
        kit.metric(tx("Humans"), _figure(t.split.humans if t.split is not None else None), _people_sub(t),
                   figure_sr="" if t.split is not None else _people_sub(t),
                   info=(tx("Humans are the visits arriving whose page a browser showed: the page's own script said so. A "
                            "program that fetches pages and runs no script is not one, and neither is a person with scripts "
                            "turned off, so the figure is an estimate. Days are told apart from the day after this count "
                            "began."), tx("Who is counted as a person?"))),
        kit.metric(tx("Page views"), _figure(t.views.value), _views_sub(t)),
        kit.metric(tx("Went on with GitHub"), _figure(t.presses.value), _versus(t, t.presses.change),
                   info=(tx("How many times “{button}” was pressed. Customers who come back after their "
                            "session lapsed are included.", button=language.t("cta.continue")), tx("What counts as going on with GitHub?"))),
        kit.metric(tx("Went on per 100 visits"), "—" if rate is None else fmt.number(rate, 1), _rate_sub(t),
                   figure_sr=rate_sr,
                   info=(tx("How many times “{button}” was pressed per 100 arriving visits. Not written "
                            "under {n} arriving visits: over so few visits the rate says nothing.",
                            button=language.t("cta.continue"), n=growth.PERCENT_FROM), tx("What is going on per 100 visits?"))),
    ]


# --- Gün gün: two panels, a readout, a day table -----------------------------------------------------------------

def channel_word(source: Optional[str], folded: int = 0) -> str:
    """A stored channel as the page says it, THE ONE PLACE A CHANNEL IS SAID: a proper name from
    `traffic_page.CHANNEL_NAMES`, the word for `direct`, the word for the AI assistant, "Diğer · {n} site" for the folded row
    (`None`; "Diğer" alone when no name was folded into it, because "0 site" would say one was), and for any other source a
    stranger's name, returned AS IT IS for the caller to escape (a host, as long as it was stored). `traffic.OVERFLOW` is
    never passed: the counter's own fold is carried in the folded row's figures and is not a name."""
    if source is None:
        if folded == 0:
            return tx("Other")
        return tx("Other · {n} site", n=folded) if folded == 1 else tx("Other · {n} sites", n=folded)
    if source == traffic.DIRECT:
        return tx("Direct")
    if source == traffic.ASSISTANT:
        return tx("AI assistant")
    return CHANNEL_NAMES[source] if source in CHANNEL_NAMES else source


def listed(t: Traffic) -> list[Day]:
    """The days the day table may list, newest first: every day of the window from the first counted one on. A day before
    counting began is empty space in the chart and is listed nowhere (Page map D11)."""
    return [d for d in reversed(t.window) if d.state != "before"]


# A day's state is its row's kind (the table's class and the chart's mark); "today" is a counted day that is still being counted.
_KIND = {"counted": "counted", "gap": "gap", "before": "before", "pending": "pending"}


def _kind(d: Day) -> str:
    return "today" if d.state == "counted" and d.today else _KIND[d.state]


def _cell(d: Day, value: Optional[int]) -> str:
    """A day's figure in the chart's text table: the number, or the reason there is none."""
    if value is not None:
        return fmt.number(value)
    return {"gap": tx("not counted"), "before": tx("before counting began"),
            "pending": tx("counting in progress")}[d.state]


def _chart_row(t: Traffic, d: Day) -> list:
    """One day of the chart's text table: its name and the seven readings the readout script (`READOUT_SCRIPT`) writes for a
    picked day, as the day table below prints them. A day with no figure says why in every cell. A rate under the floor,
    a day nobody arrived on and a day whose arrivals are not told apart print a dash, and a screen reader hears the reason
    the day table gives beside it: the cell is `(the reason, "—")`, the text and the dash the readout shows."""
    if d.state != "counted":
        return [kit.day_said(d.day, today=t.today), *[_cell(d, None)] * 7]
    rate = fmt.number(d.rate, 1) if d.rate is not None else (tx("not written, fewer than {n} visits", n=growth.PERCENT_FROM), "—")
    top = channel_word(d.top) if d.top is not None else (tx("no visits arrived"), "—")
    apart = tx("not told apart")
    humans = fmt.number(d.humans) if d.humans is not None else (apart, "—")
    bots = fmt.number(d.bots) if d.bots is not None else (apart, "—")
    return [kit.day_said(d.day, today=t.today), _cell(d, d.arrivals), humans, bots, _cell(d, d.views), _cell(d, d.presses),
            rate, top]


def _lead(t: Traffic, d: Day) -> str:
    """A day as the readout's qualifier starts with it. THE CASE IS THE LANGUAGE'S, so it is written here and not by the
    script: only the word for today starts a clause in lower case ("bugün, …", "heute, …"); a weekday keeps whatever case the
    language gives it, where lower-casing a script's first letter made "dienstag" of a German noun."""
    named = kit.day_named(d.day, today=t.today)
    return tx("today, {date}", date=named) if d.day == t.today else named


def _chart_label(t: Traffic) -> str:
    said = [tx("Arrivals and went on with GitHub, day by day, last {days} days.", days=t.days)]
    if t.peak is not None and t.peak[1] > 0:
        said.append(tx("Busiest day {date}, visits arriving: {n}.", date=language.day_month(t.peak[0]),
                       n=fmt.number(t.peak[1])))
    if t.cur.missing:
        said.append(tx("Not counted: {dates}.",
                       dates=fmt.and_list([language.day_month(d) for d in sorted(t.cur.missing, reverse=True)])))
    return " ".join(said)


def _chart(t: Traffic) -> str:
    kinds = [_kind(d) for d in t.window]
    arrivals, presses = [d.arrivals for d in t.window], [d.presses for d in t.window]
    rows = [_chart_row(t, d) for d in t.window]
    labels = [tx("today") if d.today else fmt.short_day(d.day) for d in t.window]
    head = [tx("Day"), tx("Visits arriving"), tx("Humans"), tx("Bots"), tx("Views"), tx("Went on with GitHub"), tx("In 100"),
            tx("Brought most")]
    short = [tx("Arriving"), tx("Humans"), tx("Bots"), tx("Views"), tx("Went on"), tx("In 100"),    # the readout's, on a
             tx("Most from")]                                                                       # narrow card
    return traffic_charts.columns(
        [Panel(tx("Visits arriving"), arrivals, 166, 2), Panel(tx("Went on with GitHub"), presses, 44, 1)],
        kinds, labels, label=_chart_label(t), table=(head, rows), leads=[_lead(t, d) for d in t.window],
        short=short) + f"<script>{traffic_charts.READOUT_SCRIPT}</script>"


def _readout(t: Traffic) -> str:
    """The card's head: what the window says, and nothing a reader could not use without the script. The words the script
    writes over a picked day (`READOUT_SCRIPT`) are left here as attributes and never shown: the two hints (`data-hover`,
    `data-touch`, one of which the script appends to the window's words), the sentences for a day the counter missed
    (`data-unknown`) and a today not yet counted (`data-pending`), the two notes a day's qualifier takes (`data-gap`,
    `data-live`) and the slider's name (`data-label`)."""
    window = tx("last {days} days", days=t.days)
    facts = []
    if t.average is not None:
        facts.append((tx("Daily average"), fmt.number(t.average)))
    if t.peak is not None:
        facts.append((tx("Highest"), tx("no visits arrived") if t.peak[1] == 0
                      else f"{language.day_month(t.peak[0])}, {fmt.number(t.peak[1])}"))
    dl = ('<dl class="meta trf-facts">' + "".join(f"<div><dt>{e(k)}</dt><dd>{e(v)}</dd></div>" for k, v in facts)
          + "</dl>")
    words = {"unknown": tx("Counter — it did not run that day; not zero, unknown"),
             "pending": tx("Counter — today's first visit is not written yet"), "gap": tx("not counted"),
             "live": tx("counting in progress"), "label": tx("Pick a day: the day by day chart")}
    attrs = "".join(f' data-{k}="{e(v)}"' for k, v in words.items())
    return (f'<div class="card-head trf-read"{attrs}><span class="ch-q" data-hover="{e(tx("hover over a day"))}" '
            f'data-touch="{e(tx("tap a day"))}">{e(window)}</span>{dl}</div>')


def _key() -> str:
    """The chart's key, hidden from a screen reader (the chart's text says all of it)."""
    return ('<div class="ch-legend trf-key" aria-hidden="true">'
            f'<span><i class="attn"></i>{e(tx("today, counting in progress"))}</span>'
            f'<span><i class="trf-k-gap"></i>{e(tx("not counted"))}</span></div>')


def _date_cell(d: Day, now: dt.datetime) -> str:
    sub = tx("counting in progress") if d.today else kit.weekday(d.day)
    return f'<td class="td-pr">{fmt.day(d.day, now=now)}{kit.cell_sub(sub)}</td>'


def _words(views: int, presses: int, rate: Optional[float], *, lead: tuple[str, ...] = ()) -> str:
    """A phone row's second line, the figures in words: views, presses and the rate when it prints, after `lead`."""
    said = tx("{n} view", n=fmt.number(views)) if views == 1 else tx("{n} views", n=fmt.number(views))
    parts = [*lead, said, tx("{n} went on", n=fmt.number(presses))]
    if rate is not None:
        parts.append(tx("{r} per 100", r=fmt.number(rate, 1)))
    return " · ".join(parts)


def _second_line(d: Day) -> str:
    """A phone row's second line. A day told apart leads with its humans and bots: a phone hides their columns, and the
    split is what a reader of a spike looks for first."""
    lead: tuple[str, ...] = ()
    if d.humans is not None and d.bots is not None:
        lead = (tx("{n} human", n=fmt.number(d.humans)) if d.humans == 1 else tx("{n} humans", n=fmt.number(d.humans)),
                tx("{n} bot", n=fmt.number(d.bots)) if d.bots == 1 else tx("{n} bots", n=fmt.number(d.bots)))
    return _words(d.views, d.presses, d.rate, lead=lead)


def _rate_cell(rate: Optional[float]) -> str:
    """A rate, or the dash a screen reader hears as its reason."""
    if rate is None:
        return ('<span aria-hidden="true">—</span><span class="sr">'
                + e(tx("not written, fewer than {n} visits", n=growth.PERCENT_FROM)) + "</span>")
    return e(fmt.number(rate, 1))


def _unknown_row(d: Day, now: dt.datetime, i: int) -> str:
    """A day with no figure, muted: dashes where the numbers would be, never a zero. A day the counter missed says so in
    the cells a phone shows; today before its first count says only what its date cell says."""
    missed = d.state == "gap"
    narrow = f'<span class="narrow-only">{e(tx("not counted, the counter did not run that day"))}</span>' if missed else ""
    last = f'<span class="narrow-hide">{e(tx("not counted"))}</span>' if missed else '<span class="narrow-hide">—</span>'
    dash = '<td class="num narrow-hide" aria-hidden="true">—</td>'
    return (f'<tr class="trf-miss" id="d-{i}">{_date_cell(d, now)}'
            f'<td class="td-cost num"><span aria-hidden="true">—</span><span class="sr">{e(tx("unknown"))}</span></td>'
            f'{dash}{dash}'
            f'<td class="td-sh num"><span class="narrow-hide" aria-hidden="true">—</span>{narrow}</td>'
            f'{dash}{dash}'
            f'<td class="td-when num">{last}</td></tr>')


def _apart_cell(value: Optional[int]) -> str:
    """A day's people or bots, or the dash a screen reader hears as the reason there is none: a counted day whose arrivals
    were not told apart (`traffic_page._told_apart`) has no split, and that is never a zero."""
    if value is None:
        return ('<td class="num narrow-hide"><span aria-hidden="true">—</span><span class="sr">'
                + e(tx("not told apart")) + "</span></td>")
    return f'<td class="num narrow-hide">{e(fmt.number(value))}</td>'


def _day_row(d: Day, now: dt.datetime, i: int) -> str:
    if d.state != "counted":
        return _unknown_row(d, now, i)
    rate = _rate_cell(d.rate)
    top = (e(channel_word(d.top)) if d.top is not None
           else f'<span aria-hidden="true">—</span><span class="sr">{e(tx("no visits arrived"))}</span>')
    return (f'<tr id="d-{i}">{_date_cell(d, now)}'
            f'<td class="td-cost num">{e(fmt.number(d.arrivals))}<span class="narrow-only"> '
            f'{e(tx("visit") if d.arrivals == 1 else tx("visits"))}</span></td>'
            f'{_apart_cell(d.humans)}{_apart_cell(d.bots)}'
            f'<td class="td-sh num"><span class="narrow-hide">{e(fmt.number(d.views))}</span>'
            f'<span class="narrow-only">{e(_second_line(d))}</span></td>'
            f'<td class="num narrow-hide">{e(fmt.number(d.presses))}</td><td class="num narrow-hide">{rate}</td>'
            f'<td class="td-when num">{top}</td></tr>')


def _more(shown: int, total: int, *, base: str, days: int, keep: Mapping[str, str], key: str = "n_days",
          batch: Optional[int] = None, anchor: str = "d") -> str:
    """The "Show more" row of a list: the next batch of it, landing on the first new row (`#{anchor}-{shown}`). `key` is the
    list's own batch key in the address; the OTHER lists' keys in `keep` ride along, the list's own is replaced."""
    if shown >= total:
        return ""
    step = DAYS_SHOWN if batch is None else batch
    others = {k: v for k, v in keep.items() if k != key}
    query = "&".join([f"days={days}", *(f"{k}={v}" for k, v in sorted(others.items())), f"{key}={shown + step}"])
    return kit.more(f"{base}/admin/traffic?{query}#{anchor}-{shown}", label=tx("Show more"))


def day_table(t: Traffic, *, shown: int, base: str, days: int, now: dt.datetime,
              keep: Optional[Mapping[str, str]] = None) -> str:
    """The day table: `shown` days, newest first, from today back to the first counted day."""
    every = listed(t)
    rows = [_day_row(d, now, i) for i, d in enumerate(every[:shown])]
    head = [(tx("Calendar date"), ""), (tx("Visits arriving"), "num"), (tx("Humans"), "num narrow-hide"),
            (tx("Bots"), "num narrow-hide"), (tx("Views"), "num"),
            (tx("Went on with GitHub"), "num narrow-hide"), (tx("In 100"), "num narrow-hide"),
            (tx("Brought most"), "num")]
    table = kit.table(head, rows, caption=tx("Day by day, last {days} days, newest first", days=t.days),
                      cols=["", "112px", "88px", "88px", "116px", "136px", "72px", "128px"])
    return kit.card(table + _more(shown, len(every), base=base, days=days, keep=keep or {}), kind="tbl")


def days_section(t: Traffic, *, shown: int, base: str, days: int, now: dt.datetime,
                 keep: Optional[Mapping[str, str]] = None) -> str:
    """Gün gün: one card holding the readout, the two-panel chart and its key, then the day table's card. `keep` is the
    request's other batch keys (`n_pages=16`), which the "Show more" link carries along."""
    tip = (tx("Visits arriving: a page opened from another site, from a tagged link or by typing the address. Page views: "
              "every page shown. Presses: the “{button}” button being pressed. A day the counter did not run stays empty; "
              "nothing is written as zero.", button=language.t("cta.continue"))
           + " "
           + tx("Humans and Bots split the visits arriving: those whose page a browser showed, and the rest, programs that "
                "look like a browser. Bots and link previews that say what they are, signed-in visitors and the browser you "
                "sign in to the admin panel with GitHub are not counted here; the bots are listed by name under Crawlers "
                "and bots. Days are UTC's; today is still being counted and is left out of the averages."))
    body = kit.card(_chart(t) + _key(), head=_readout(t))
    return kit.section(tx("Day by day"), body + day_table(t, shown=shown, base=base, days=days, now=now, keep=keep),
                       id="trf-h-days", info=(tip, tx("What do these numbers count?")))


# --- Botlar: the machines that read the site, by name, and those that look like a browser ---------------------------

def bot_word(row: BotRow) -> str:
    """A machine as the page says it, THE ONE PLACE A MACHINE IS SAID: a proper name from `traffic_page.BOT_NAMES`, a word
    for the three names that are words (our own checks, the scripts, a machine in no row of the table), "Diğer · {n} bot"
    for the fold, and any other stored name AS IT IS for the caller to escape (a name the table no longer gives)."""
    if row.name is None:
        return tx("Other · {n} bot", n=row.folded) if row.folded == 1 else tx("Other · {n} bots", n=row.folded)
    if row.name == traffic.OUR_CHECKS:
        return tx("Our own checks")
    if row.name == traffic.SCRIPTS:
        return tx("Scripts and monitors")
    if row.name == traffic.OTHER_BOT:
        return tx("Unnamed bots")
    return BOT_NAMES[row.name] if row.name in BOT_NAMES else row.name


def _bot_line(name: Optional[str]) -> str:
    """The muted line under a machine: what kind of machine it is, or nothing for a name in no group."""
    if name == traffic.OUR_CHECKS:
        return tx("release and site checks")
    group = BOT_GROUPS[name] if name is not None and name in BOT_GROUPS else None
    if group is None:
        return ""
    return {"search": tx("search engine"), "ai": tx("AI"), "preview": tx("link preview"), "seo": tx("SEO tool")}[group]


def bots_section(t: Traffic) -> str:
    """Botlar: the pages the machines read in the window. First, when the window has a day told apart, the clients that look
    like a browser — an ESTIMATE, the pages served that no browser showed, over those days only — then each self-declared
    machine by its name, most pages first, the rest folded. Nothing counted yet says so; a window with nothing says that."""
    qualifier = tx("last {days} days · pages read", days=t.days)
    start = t.today - dt.timedelta(days=t.days - 1)
    if t.bots_first is not None and t.bots_first > start:
        qualifier += " · " + tx("counting began {date}", date=language.day_month(t.bots_first))
    head = f'<div class="card-head"><span class="ch-q">{e(qualifier)}</span></div>'
    rows: list[tuple[str, str, int]] = []
    if t.split is not None:
        # ONE SHORT LINE, because the list cuts a long one: what the figure is, or — when the window counted days that were
        # not told apart — over how many days it is; the (i) says what an estimate of this kind is made of.
        line = (tx("estimate: pages whose script never ran") if t.split.days >= t.cur.counted
                else tx("estimate") + " · " + _told_apart_days(t.split.days))
        rows.append((tx("Looking like a browser"), line, t.split.unseen))
    rows += [(bot_word(b), _bot_line(b.name), b.pages) for b in t.bot_rows]
    if t.bots_first is None and t.split is None:
        body = kit.empty(tx("No bot has been counted yet; counting began with this release."), icon="activity")
    elif not rows:
        body = kit.empty(tx("No bot was counted in this window."), icon="activity")
    else:
        most = max(n for _, _, n in rows)
        body = kit.bar_list([(title, line, n / most if most else 0.0, fmt.number(n)) for title, line, n in rows],
                            label=tx("Pages read by bots, last {days} days", days=t.days))
    foot = kit.card_foot([f'<span class="trf-q">{e(tx("No bot is blocked: the site answers each one as it answers a person. A bot that gives a false name is counted under the name it gives."))}</span>'])
    tip = tx("Bots that say what they are are not part of Visits arriving; they are counted here by the name they give. "
             "Those that look like a browser are part of it: their pages are the ones whose script never ran, estimated "
             "here, and the Bots column of Day by day shows their visits.")
    return kit.section(tx("Crawlers and bots"), kit.card(body, head=head, foot=foot, kind="list"), id="trf-h-bots",
                       info=(tip, tx("What is counted here?")))


# --- Kanallar: the first channels, the fold, a daily line each, the assistant under them --------------------------

def _group_label(group: str) -> str:
    return {"search": tx("Search engines"), "ai": tx("AI tools"), "social": tx("Social networks and communities")}[group]


#: A group's word under a public name, for the one other page that says where people came from (Özet's Trafik card,
#: `admin_overview.traffic_card`): two pages, one word for a group.
group_label = _group_label


def _name_cell(c: Channel) -> str:
    """The channel's name. The folded row is muted; a stranger's name is cut by the stylesheet and never in the stored text,
    so the whole of it is the cell's `title`."""
    word = channel_word(c.source, c.folded)
    if c.source is None:
        return f'<td class="td-pr"><span class="pr-no">{e(word)}</span></td>'
    return f'<td class="td-pr"><span class="trf-name" title="{e(word)}">{e(word)}</span></td>'


def _share(t: Traffic, c: Channel) -> Optional[int]:
    """A channel's whole percent of the window's arrivals, from the two counts and exactly: a quotient in floating point
    lands a step under a true half."""
    return traffic_page.half_up(Fraction(100 * c.arrivals, t.cur.arrivals)) if t.cur.arrivals else None


def _arrivals_cell(t: Traffic, c: Channel) -> str:
    unit = tx("visit") if c.arrivals == 1 else tx("visits")
    count = f'<span>{e(fmt.number(c.arrivals))}<span class="narrow-only"> {e(unit)}</span></span>'
    share = _share(t, c)
    if share is None or c.share is None:
        return f'<td class="td-cost num"><span class="trf-bar">{count}</span></td>'
    return (f'<td class="td-cost num"><span class="trf-bar"><span class="narrow-hide">{kit.progress(c.share)}</span>{count}'
            f'</span><span class="sr">, {e(tx("share {share}", share=fmt.percent(share)))}</span></td>')


def _line_cell(c: Channel) -> str:
    said = ""
    if c.peak is not None:
        said = ('<span class="sr">' + e(tx("{channel}, highest day {date}, {n}", channel=channel_word(c.source, c.folded),
                                           date=language.day_month(c.peak[0]), n=fmt.number(c.peak[1]))) + "</span>")
    return f'<td class="td-when num">{traffic_charts.spark(list(c.daily))}{said}</td>'


def _installs_cell(installs: Optional[int]) -> str:
    """A channel's installs, or the dash a screen reader hears as the reason there is none: before the table holds a
    single install, a column of zeros would say nobody installed (`traffic_page.Channel.installs`)."""
    if installs is None:
        return ('<td class="num narrow-hide"><span aria-hidden="true">—</span><span class="sr">'
                + e(tx("no install counted yet")) + "</span></td>")
    return f'<td class="num narrow-hide">{e(fmt.number(installs))}</td>'


def _channel_row(t: Traffic, c: Channel, i: int) -> str:
    share = _share(t, c)
    lead = (fmt.percent(share),) if share is not None else ()
    assert c.views is not None and c.presses is not None, "a visitor channel has every figure; the assistant's row is its own"
    return (f'<tr id="c-{i}">{_name_cell(c)}{_arrivals_cell(t, c)}'
            f'<td class="td-sh num"><span class="narrow-hide">{e(fmt.number(c.views))}</span>'
            f'<span class="narrow-only">{e(_words(c.views, c.presses, c.rate, lead=lead))}</span></td>'
            f'<td class="num narrow-hide">{e(fmt.number(c.presses))}</td><td class="num narrow-hide">{_rate_cell(c.rate)}</td>'
            f'{_installs_cell(c.installs)}{_line_cell(c)}</tr>')


def _assistant_row(c: Channel) -> str:
    """The assistant: its fetches with their own unit, and a dash with the reason in each column it has no figure for. No
    share, no line: it was not a visitor."""
    why = e(tx("not written: an assistant request is not a visit"))
    dash = f'<span aria-hidden="true">—</span><span class="sr">{why}</span>'
    count = tx("{n} request", n=fmt.number(c.arrivals)) if c.arrivals == 1 else tx("{n} requests", n=fmt.number(c.arrivals))
    return (f'<tr id="c-assistant"><td class="td-pr">{e(channel_word(c.source))}</td>'
            f'<td class="td-cost num">{e(count)}</td>'
            f'<td class="td-sh num"><span class="narrow-hide">{dash}</span><span class="narrow-only">{why}</span></td>'
            f'<td class="num narrow-hide">{dash}</td><td class="num narrow-hide">{dash}</td>'
            f'<td class="num narrow-hide">{dash}</td><td class="td-when num"></td></tr>')


def _groups_foot(t: Traffic) -> str:
    """The card's foot: the groups that have a figure, as facts, and the day installs began to be counted when that falls
    inside the window (an install column over days before it would read as nobody installing). A window with neither has
    no foot."""
    facts = [f"{e(_group_label(g))} <b>{e(fmt.percent(v))}</b>" for g, v in t.groups if v is not None]
    if t.installs_first is not None and t.installs_first > t.today - dt.timedelta(days=t.days - 1):
        facts.append(e(tx("installs counted since {date}", date=language.day_month(t.installs_first))))
    return kit.card_foot(facts) if facts else ""


def channels_section(t: Traffic) -> str:
    """Kanallar: one table card over the shown channels, the folded row, the assistant's row under it, and the groups as the
    card's foot. What the (i) says about the cut is `traffic_page.SOURCES_SHOWN`, read when the page is drawn."""
    rows = [_channel_row(t, c, i) for i, c in enumerate(t.channels)]
    head = [(tx("Channel"), ""), (tx("Visits arriving"), "num"), (tx("Views"), "num"),
            (tx("Went on with GitHub"), "num narrow-hide"), (tx("In 100"), "num narrow-hide"),
            (tx("Installs"), "num narrow-hide"), (tx("Daily trend"), "num")]
    nothing = tx("No day was counted in this window.") if t.cur.counted == 0 else tx("No visit arrived in this window.")
    if not rows:            # the table draws its empty row only for NO row: the assistant's would hide it, so it is said here
        rows = [kit.empty_row(len(head), kit.empty(nothing, icon="activity"))]
    if t.assistant is not None:
        rows.append(_assistant_row(t.assistant))
    table = kit.table(head, rows, caption=tx("Channels by visits arriving, last {days} days", days=t.days),
                      cols=["", "18%", "116px", "136px", "72px", "88px", "136px"])
    tip = " ".join((tx("A channel is where a visit came from: the name of a tagged link, the address of the site it came from, "
                       "or Direct (typed address, bookmark). The first {n} channels get a row of their own; the rest are "
                       "gathered in Other.", n=traffic_page.SOURCES_SHOWN),
                    tx("Add ?ref=<channel> to a link you share and the channel shows here under its own name."),
                    tx("An AI assistant's page requests are not part of Visits arriving; a row of its own shows only the "
                       "number of requests."),
                    tx("Installs are the App's installs that started on this site, under the channel the visit arrived by. "
                       "An install started on GitHub itself, or one an organisation's owner still has to approve, carries "
                       "no channel and is not in this column; every new install is under From press to install.")))
    return kit.section(tx("Channels"), kit.card(table, foot=_groups_foot(t), kind="tbl"), id="trf-h-src",
                       info=(tip, tx("What is a channel?")))


# --- Sayfalar: a page by the operator's name, its path under it -----------------------------------------------------------

def _static_names() -> dict[str, str]:
    """The four pages of the site that are neither the home page, a post nor a topic, by their English address
    (`traffic_page.STATIC_PAGES`): the one table of their names."""
    return {"/pricing": tx("Prices"), "/help": tx("Help"), "/privacy": tx("Privacy"), "/terms": tx("Terms of use")}


def page_name(row: PageRow, titles: Mapping[str, str], topics: Optional[Mapping[str, str]] = None) -> str:
    """A page as the operator names it, TEXT for the caller to escape: the home page, a post by its title (a post that went
    out of the blog falls to its path), a topic by the name the site gives it (`topics`), the blog, one of the site's four
    static pages, and any other address by the address itself. The path stays under the name in every language of the
    address."""
    if row.kind == "home":
        return tx("Home page")
    if row.kind == "post":
        return titles[row.key] if row.key in titles else row.path
    if row.kind == "topic":
        return topics[row.key] if topics is not None and row.key in topics else row.path
    if row.kind == "blog":
        return tx("Blog")
    if row.kind == "static":
        names = _static_names()
        return names[row.key] if row.key in names else row.path
    return row.path


def _lang_attr(code: str) -> str:
    """` lang="…"` for a text written in another language than the page's (a post's title), or nothing: a title in the page's own
    language says nothing, so the Turkish console's markup stays what it was."""
    return f' lang="{e(code)}"' if code and code != language.current() else ""


def _page_row(row: PageRow, titles: Mapping[str, str], i: int, langs: Optional[Mapping[str, str]] = None,
              topics: Optional[Mapping[str, str]] = None) -> str:
    """A page: its name (up to two lines, all of it in `title=`) over its path, which a phone moves to the figures' line. A post's
    name is its title, written in the language `langs` says."""
    name = page_name(row, titles, topics)
    lang = _lang_attr(langs[row.key]) if langs and row.kind == "post" and row.key in titles and row.key in langs else ""
    unit = tx("visit") if row.arrivals == 1 else tx("visits")
    top = e(channel_word(row.top)) if row.top is not None else "—"
    return (f'<tr id="p-{i}"><td class="td-pr"><span class="trf-t"{lang} title="{e(name)}">{e(name)}</span>'
            f'<span class="trf-d narrow-hide">{e(row.path)}</span></td>'
            f'<td class="td-cost num">{e(fmt.number(row.arrivals))}<span class="narrow-only"> {e(unit)}</span></td>'
            f'<td class="td-sh num"><span class="narrow-hide">{e(fmt.number(row.views))}</span>'
            f'<span class="narrow-only">{e(_words(row.views, row.presses, row.rate, lead=(row.path,)))}</span></td>'
            f'<td class="num narrow-hide">{e(fmt.number(row.presses))}</td><td class="num narrow-hide">{_rate_cell(row.rate)}</td>'
            f'<td class="td-when num">{top}</td></tr>')


def pages_section(t: Traffic, *, shown: int, base: str, days: int, keep: Optional[Mapping[str, str]] = None) -> str:
    """Sayfalar: `shown` pages, most arrivals first, then the next batch behind "Show more" (`n_pages`). The count of the
    pages past the batch is no longer printed: the link replaces it."""
    rows = [_page_row(row, t.titles, i, t.title_langs, t.topics) for i, row in enumerate(t.pages[:shown])]
    head = [(tx("Page"), ""), (tx("Visits arriving"), "num"), (tx("Views"), "num"),
            (tx("Went on with GitHub"), "num narrow-hide"), (tx("In 100"), "num narrow-hide"),
            (tx("Brought most"), "num")]
    nothing = tx("No day was counted in this window.") if t.cur.counted == 0 else tx("No visit arrived in this window.")
    table = kit.table(head, rows, caption=tx("Pages by visits arriving, last {days} days", days=t.days),
                      cols=["", "112px", "116px", "136px", "72px", "128px"],
                      empty=kit.empty(nothing, icon="activity") if not t.pages else "")
    more = _more(shown, len(t.pages), base=base, days=days, keep=keep or {}, key="n_pages",
                 batch=traffic_page.PAGES_SHOWN, anchor="p")
    return kit.section(tx("Pages"), kit.card(table + more, kind="tbl"), id="trf-h-pages")


# --- Haftanın günleri and Dil: two cards that share their rows --------------------------------------------------------

#: A sentence's one bold figure: the translated sentence holds this where the figure stands, it is escaped as a whole,
#: and only then does the figure replace it, so no language's word order is written into the call.
_STRONG = "\x01"


def _strong(sentence: str, figure: str) -> str:
    return e(sentence).replace(_STRONG, f"<b>{e(figure)}</b>")


def _long_days() -> tuple[str, ...]:
    """The seven weekdays standing alone, Monday first (a tooltip's and the text table's)."""
    return (tx("Monday"), tx("Tuesday"), tx("Wednesday"), tx("Thursday"), tx("Friday"), tx("Saturday"), tx("Sunday"))


def _short_days() -> tuple[str, ...]:
    """The names under the chart's columns."""
    return (tx("Mon"), tx("Tue"), tx("Wed"), tx("Thu"), tx("Fri"), tx("Sat"), tx("Sun"))


def _days_in_a_sentence() -> tuple[str, ...]:
    """The weekdays as a sentence says them: the language's own spelling (a lower-case word in Turkish, a capitalised noun in
    German), so each is a key of its own and none is the standing-alone word lower-cased.

    THE DEFAULT LANGUAGE (English) IS THE ONE WITH NO TABLE (`tx` returns a key as written), and its weekdays are capitalised everywhere:
    its sentence reads the standing-alone names, because a sentence key spelled "Monday" would be the standing-alone key and
    Turkish's lower-case "pazartesi" could not be told from its capitalised "Pazartesi"."""
    if language.current() == language.DEFAULT:
        return _long_days()
    return (tx("monday"), tx("tuesday"), tx("wednesday"), tx("thursday"), tx("friday"), tx("saturday"), tx("sunday"))


def _week_tip(name: str, average: Optional[int], days: int) -> str:
    """A weekday column's sentence: its average and the number of days it comes from, or why there is none. An average over
    one day is no average, and a count that is one reads in the singular."""
    if average is None:
        return tx("{weekday}: no whole counted day in this period", weekday=name)
    n = fmt.number(average)
    if days > 1:
        return (tx("{weekday}: average {n} visit arriving · from {k} days", weekday=name, n=n, k=days) if average == 1
                else tx("{weekday}: average {n} visits arriving · from {k} days", weekday=name, n=n, k=days))
    return (tx("{weekday}: {n} visit arriving · from 1 day", weekday=name, n=n) if average == 1
            else tx("{weekday}: {n} visits arriving · from 1 day", weekday=name, n=n))


def _busiest_facts(t: Traffic) -> list[str]:
    """The foot's first two facts: the busiest weekday (or weekdays, when several print the same figure) and its figure, with
    the spike it owes its place to. NOTHING when the figure is nothing: a window nobody arrived in has no busiest weekday."""
    week = t.week
    best = [d for d in week.days if d.isodow in week.busiest]
    if not best or not best[0].average:
        return []
    words = _days_in_a_sentence()
    names = fmt.and_list([words[i - 1] for i in week.busiest])
    lead = (_strong(tx("Busiest days {weekdays}", weekdays=_STRONG), names) if len(week.busiest) > 1
            else _strong(tx("Busiest day {weekday}", weekday=_STRONG), names))
    average, one = best[0].average, best[0].average == 1
    if week.several:
        said = (tx("average {figure} visit arriving", figure=_STRONG) if one
                else tx("average {figure} visits arriving", figure=_STRONG))
    else:
        said = tx("{figure} visit arriving", figure=_STRONG) if one else tx("{figure} visits arriving", figure=_STRONG)
    figure = _strong(said, fmt.number(average))
    if week.spikes:
        dates = fmt.on_dates(list(reversed(week.spikes)), relative=True)           # the value is newest first
        figure += e(", " + (tx("including the spike on {dates}", dates=dates) if len(week.spikes) == 1
                            else tx("including the spikes on {dates}", dates=dates)))
    return [lead, f'<span class="trf-wrap">{figure}</span>']


def _week_foot(t: Traffic) -> str:
    facts = _busiest_facts(t)
    if t.week.unmeasured:
        words = _days_in_a_sentence()
        facts.append(e(tx("No whole counted day for {weekdays}",
                          weekdays=fmt.and_list([words[i - 1] for i in t.week.unmeasured]))))
    return kit.card_foot(facts) if facts else ""


def week_section(t: Traffic) -> str:
    """Haftanın günleri: ONE panel of the seven weekdays' average arrivals over the window's whole counted days. A weekday
    with no whole counted day is a hatched gap with its reason in its tooltip; one whose days were all quiet is a measured
    zero. The chart carries its own tooltips (the page's script shows them) and its text table."""
    week = t.week
    long, short = _long_days(), _short_days()
    values = [d.average for d in week.days]
    kinds = ["gap" if v is None else "counted" for v in values]
    tips = [_week_tip(long[d.isodow - 1], d.average, d.days) for d in week.days]
    rows = [[long[d.isodow - 1], tx("no counted day") if d.average is None else fmt.number(d.average), fmt.number(d.days)]
            for d in week.days]
    label = tx("Average visits arriving by day of the week, last {days} days", days=t.days)
    chart = traffic_charts.columns([Panel(label, values, 166, 2)], kinds, list(short), label=label, tips=tips,
                                   table=([tx("Day"), tx("Average visits arriving"), tx("Days counted")], rows))
    head = f'<div class="card-head"><span class="ch-q">{e(tx("last {days} days · average visits arriving", days=t.days))}</span></div>'
    return kit.section(tx("Days of the week"), kit.card(f'<div class="trf-body">{chart}</div>', head=head,
                                                        foot=_week_foot(t)), id="trf-h-week")


#: The ramp a split of many parts of one thing takes: the plain series colour, then the kit's `r2`…`r6`. DERIVED from the kit's
#: classes, so a step the kit learns is a step the language list has.
_RAMP = ("s-shown", *(c for c in kit.SPLIT_CLASSES if re.fullmatch(r"r\d", c)))


def _lang_row(code: str, views: int, share: int, i: int) -> str:
    step = _RAMP[min(i, len(_RAMP) - 1)]
    dot = "" if step == "s-shown" else f" {step}"
    return (f'<div class="trf-lang"><span class="lrow-key{dot}" aria-hidden="true"></span>'
            f'<span class="trf-lname" lang="{e(code)}">{e(LANGUAGE_NAMES[code] if code in LANGUAGE_NAMES else code)}</span>'
            f'<b>{e(fmt.percent(share))}</b><span class="trf-lnum">{e(fmt.number(views))}</span></div>')


def language_section(t: Traffic) -> str:
    """Dil: the window's views by the language of the address they were read at, one split and a row for each language with
    a view (its name in its own language), the shares adding to 100. No view at all: one sentence and no bar."""
    head = f'<div class="card-head"><span class="ch-q">{e(tx("last {days} days · views", days=t.days))}</span></div>'
    if t.languages:
        named = [LANGUAGE_NAMES[x.code] if x.code in LANGUAGE_NAMES else x.code for x in t.languages]
        said = ", ".join(f"{name} {fmt.percent(x.share)}" for name, x in zip(named, t.languages))
        bar = kit.split([(_RAMP[min(i, len(_RAMP) - 1)], x.views) for i, x in enumerate(t.languages)],
                        label=tx("Language of the views: {parts}", parts=said))
        rows = "".join(_lang_row(x.code, x.views, x.share, i) for i, x in enumerate(t.languages))
        body = f'<div class="trf-body">{bar}<div class="trf-langs">{rows}</div></div>'
    else:
        nothing = tx("No day was counted in this window.") if t.cur.counted == 0 else tx("No page was viewed in this window.")
        body = f'<div class="trf-body">{kit.empty(nothing, icon="activity")}</div>'
    foot = kit.card_foot([f'<span class="trf-q">{e(tx("The language is read from the page's address; the browser's language is not counted."))}</span>'])
    return kit.section(tx("Language"), kit.card(body, head=head, foot=foot), id="trf-h-lang")


def pair(t: Traffic) -> str:
    """The two cards side by side, which share their rows through subgrid on a desk and stack on a phone."""
    return f'<div class="trf-pair">{week_section(t)}{language_section(t)}</div>'


# --- Blog yazıları: a post over its six addresses, the head links a sort ------------------------------------------------------

BLOG_ID = "trf-h-blog"


def _short_title(title: str) -> str:
    """A post's title as the press line names it: what stands before the first colon ("Kod inceleme kontrol listesi: pull
    request'te neye bakılır" is “Kod inceleme kontrol listesi”). A title that opens with the colon stays whole: an empty cut
    would be a post with no name."""
    cut = title.split(":", 1)[0].strip()
    return cut if cut else title


def _press_line(t: Traffic) -> str:
    """The card's head: the window, then the post or posts the “Continue with GitHub” button was pressed on most (on their own
    pages: a press made on Fiyatlar after a post is Fiyatlar's), or that it was pressed on none. The figure is the one bold word.
    A window with no counted day, or a blog with no post, says only the window."""
    window = tx("last {days} days", days=t.days)
    if t.cur.counted == 0 or not t.posts:
        return e(window)
    best, tops = t.top_press
    if not best:
        return e(window + " · " + tx("the “Continue with GitHub” button was not pressed on any post's page"))
    names = fmt.and_list([f"“{_short_title(p.title)}”" for p in tops])
    if len(tops) == 1:
        said = (tx("the “Continue with GitHub” button was pressed most on the post {titles}: {n} time", titles=names, n=_STRONG)
                if best == 1 else
                tx("the “Continue with GitHub” button was pressed most on the post {titles}: {n} times", titles=names, n=_STRONG))
    else:
        said = (tx("the “Continue with GitHub” button was pressed most on the posts {titles}, {n} time on each",
                   titles=names, n=_STRONG) if best == 1 else
                tx("the “Continue with GitHub” button was pressed most on the posts {titles}, {n} times on each",
                   titles=names, n=_STRONG))
    return _strong(window + " · " + said, fmt.number(best))


def _key_words(key: str) -> str:
    """What a sort key is named by in the caption ("sorted by …")."""
    return {"a": tx("visits brought"), "v": tx("number of views"), "p": tx("GitHub presses"),
            "r": tx("visits per 100 that went on"), "sh": tx("X and LinkedIn share presses")}[key]


def _blog_caption(t: Traffic, key: str, direction: str) -> str:
    """The table's caption for a screen reader: the window, the key and which end is on top. The date has no key word."""
    descending = direction == "desc"
    if key == "date":
        return tx("Blog posts, last {days} days, {order}", days=t.days,
                  order=tx("newest first") if descending else tx("oldest first"))
    return tx("Blog posts, last {days} days, by {key}, {order}", days=t.days, key=_key_words(key),
              order=tx("most first") if descending else tx("fewest first"))


#: The blog table's sort, in place (premium panels S6, Task 14), an ENHANCEMENT: each header link is an address that gives
#: the same order, so without it the page sorts by navigating. With it, a click on a header link of a table that holds EVERY
#: post (`data-all="1"`) reorders the rows where they are: by the row's `data-sort-<key>` (a row with none goes last either
#: way; ties go to more arrivals, more views, the newer post, then the slug, as `traffic_page.sort_posts` breaks them),
#: moves `aria-sort`, `trf-on` and `trf-up` to the column, turns each link's address to the order it now opens, writes the
#: caption and says it once in the page's status region, and makes the address bar the link's. A table that holds only a
#: batch (`data-all="0"`) is left alone and the link navigates: a reorder of some of the posts would be the wrong order. The
#: "Show more" links of the other lists carry the order along, as the server writes them. While the card is under 761px the
#: head is clipped (the rows become two-line cards), so its links leave the tab order. EVERY WORD IT WRITES is one the server
#: left in the link (`data-caption-desc`, `data-caption-asc`). A MODULE CONSTANT, so a later CSP can hash it; no storage, and
#: text, never markup. The page's status region comes after the table, so it is asked for when a link is clicked.
SORT_SCRIPT = (
    "(function(){var s=document.currentScript,table=s&&s.previousElementSibling;"
    "if(!table||table.tagName!=='TABLE'||!table.querySelector('.trf-sort'))return;"
    "var body=table.querySelector('tbody'),cap=table.querySelector('caption'),card=table.closest('.card'),"
    "links=Array.prototype.slice.call(table.querySelectorAll('.trf-sort'));"
    "function fit(){var small=!!card&&card.clientWidth>0&&card.clientWidth<761;links.forEach(function(a){"
    "if(small)a.setAttribute('tabindex','-1');else a.removeAttribute('tabindex');});}"
    "if(card&&window.ResizeObserver)new window.ResizeObserver(fit).observe(card);fit();"
    # AN ADDRESS'S PARTS: the query is read and rewritten whole, the path and the hash are left as they are.
    "function param(h,k){var i=h.indexOf('#'),r=i<0?h:h.slice(0,i),j=r.indexOf('?');"
    "return j<0?null:new URLSearchParams(r.slice(j+1)).get(k);}"
    "function setp(h,o){var i=h.indexOf('#'),t=i<0?'':h.slice(i),r=i<0?h:h.slice(0,i),j=r.indexOf('?');if(j<0)return h;"
    "var p=new URLSearchParams(r.slice(j+1));Object.keys(o).forEach(function(k){p.set(k,o[k]);});"
    "return r.slice(0,j)+'?'+p.toString()+t;}"
    "function num(r,k){var v=r.getAttribute('data-sort-'+k);return v===null?null:Number(v);}"
    "function flag(e,c,on){if(on)e.classList.add(c);else e.classList.remove(c);}"
    "links.forEach(function(a){a.addEventListener('click',function(e){"
    "if(table.getAttribute('data-all')!=='1'||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button>0)return;"
    "e.preventDefault();var href=a.getAttribute('href'),key=param(href,'sort'),dir=param(href,'dir')==='asc'?'asc':'desc',"
    "sign=dir==='asc'?1:-1,said=a.getAttribute('data-caption-'+dir),"
    "rows=Array.prototype.filter.call(body.children,function(r){return r.hasAttribute('data-sort-a');})"
    ".map(function(r,i){return {r:r,i:i};});"
    "rows.sort(function(x,y){var u=num(x.r,key),v=num(y.r,key);"
    "if(u===null||v===null){if(u!==v)return u===null?1:-1;}else if(u!==v)return sign*(u-v);"
    "var g=x.r.getAttribute('data-sort-slug'),h=y.r.getAttribute('data-sort-slug');"
    "return (num(y.r,'a')-num(x.r,'a'))||(num(y.r,'v')-num(x.r,'v'))||(num(y.r,'date')-num(x.r,'date'))"
    "||(g<h?-1:g>h?1:0)||x.i-y.i;});"
    "rows.forEach(function(o){body.appendChild(o.r);});"
    "links.forEach(function(l){var th=l.closest('th'),on=l===a;th.setAttribute('aria-sort',on?(dir==='asc'?'ascending':'descending'):'none');"
    "flag(th,'trf-on',on);flag(th,'trf-up',on&&dir==='asc');l.setAttribute('href',setp(l.getAttribute('href'),"
    "{dir:on&&dir==='desc'?'asc':'desc'}));});"
    "if(said)cap.textContent=said;"
    "var page=s.closest('.page'),live=page&&page.querySelector('.tip-live');if(live&&said)live.textContent=said;"
    "if(page)Array.prototype.forEach.call(page.querySelectorAll('.more a'),function(m){var h=m.getAttribute('href')||'';"
    "if(h.indexOf('?')>=0)m.setAttribute('href',setp(h,{sort:key,dir:dir}));});"
    "if(window.history&&history.replaceState)history.replaceState(null,'',href);});});})();")


def _sort_href(base: str, days: int, keep: Mapping[str, str], key: str, direction: str) -> str:
    """A head link's address: the period, the other keys the request carried (a `sort` of its own is replaced and never
    doubled), the key and the direction it opens with, landing on the table."""
    others = {k: v for k, v in keep.items() if k not in ("sort", "dir")}
    query = "&".join([f"days={days}", *(f"{k}={v}" for k, v in sorted(others.items())), f"sort={key}", f"dir={direction}"])
    return f"{base}/admin/traffic?{query}#{BLOG_ID}"


def _blog_head(t: Traffic, base: str, days: int, keep: Mapping[str, str], sort: tuple[str, str]) -> list[str]:
    """The eight heads: six links (the sorted one flips its direction, every other opens descending) and two plain cells, the
    line's with its (i). The sorted cell says so twice, `aria-sort` for a screen reader and `trf-on` (`trf-up` ascending) for
    the script that reorders in place. Each link also carries the table's caption for both orders it can give
    (`data-caption-desc`, `data-caption-asc`), the sentences the server writes for the same sort, so the script types none."""
    key_now, direction_now = sort

    def link(label: str, key: str, cls: str, **more: str) -> str:
        on = key == key_now
        opens = ("asc" if direction_now == "desc" else "desc") if on else "desc"
        marks = " ".join(c for c in (cls, "trf-on" if on else "", "trf-up" if on and direction_now == "asc" else "") if c)
        cell = kit.head_cell(label, marks, sort=(_sort_href(base, days, keep, key, opens), direction_now if on else ""), **more)
        said = "".join(f' data-caption-{d}="{e(_blog_caption(t, key, d))}"' for d in ("desc", "asc"))
        marked = cell.replace('<a class="th-sort trf-sort"', f'<a class="th-sort trf-sort"{said}', 1)
        assert marked != cell, "the sort script reads its captions off the head's own link"
        return marked

    return [link(tx("Post · published"), "date", ""), link(tx("Visits brought"), "a", "num"),
            link(tx("Views"), "v", "num narrow-hide"), link(tx("Went on with GitHub"), "p", "num narrow-hide"),
            link(tx("In 100"), "r", "num narrow-hide"),
            kit.head_cell(tx("Since publishing"), "num trf-wide",
                          info=(tx("Views on each day from the day it went out to today, whatever period is chosen. A day "
                                   "nobody counted stays empty."), tx("What does the since-publishing line show?"))),
            kit.head_cell(tx("Language"), "narrow-hide trf-wide trf-dil"),
            link(tx("X · LinkedIn"), "sh", "num narrow-hide", sr=tx("shares of the post"))]


def _post_day(day: dt.date, today: dt.date) -> str:
    """A day a post went out (or peaked) as words: "5 Ekim", with the year when it is not this one's."""
    return language.day_month(day) if day.year == today.year else language.abs_date(
        dt.datetime.combine(day, dt.time(), dt.timezone.utc))


def _since_words(p: PostRow, today: dt.date) -> str:
    """What the line says to a screen reader: the views since it went out and, when there were any, the busiest day (the newest
    one when several tie)."""
    n = fmt.number(p.life)
    said = tx("since publishing {n} view", n=n) if p.life == 1 else tx("since publishing {n} views", n=n)
    peak = max(((v, i) for i, v in enumerate(p.since) if v is not None), default=None)
    if peak is None or peak[0] == 0:
        return said
    day = today - dt.timedelta(days=len(p.since) - 1 - peak[1])
    return said + ", " + tx("busiest day {date}, {n}", date=_post_day(day, today), n=fmt.number(peak[0]))


def _since_cell(p: PostRow, today: dt.date) -> str:
    """The line of the post's views since it went out. A post out after today in UTC has no series: an empty cell. A post
    nobody opened has zeros to say and nothing to draw."""
    if not p.since:
        return '<td class="td-when num trf-wide"></td>'
    line = traffic_charts.spark(list(p.since), width=80) if p.life > 0 else ""
    return f'<td class="td-when num trf-wide">{line}<span class="sr">{e(_since_words(p, today))}</span></td>'


def _language_name(code: str) -> str:
    return LANGUAGE_NAMES[code] if code in LANGUAGE_NAMES else code


def _languages_cell(p: PostRow) -> str:
    """The top two languages of a post's views, the second muted; a screen reader hears all of them by name."""
    if not p.languages:
        return (f'<td class="narrow-hide trf-wide trf-dil"><span aria-hidden="true">—</span>'
                f'<span class="sr">{e(tx("no view"))}</span></td>')
    first, *rest = p.languages
    seen = e(f"{first.code.upper()} {fmt.percent(first.share)}")
    if rest:
        seen += f' <span class="trf-q">· {e(rest[0].code.upper())} {e(fmt.percent(rest[0].share))}</span>'
    heard = ", ".join(f"{_language_name(x.code)} {fmt.percent(x.share)}" for x in p.languages)
    return f'<td class="narrow-hide trf-wide trf-dil"><span aria-hidden="true">{seen}</span><span class="sr">{e(heard)}</span></td>'


def _blog_rate(rate: Optional[float]) -> str:
    """A rate, or a dash with the sentence that says why it is not written, in an (i) beside it."""
    if rate is not None:
        return e(fmt.number(rate, 1))
    return ('<span class="trf-none"><span aria-hidden="true">—</span>'
            + kit.info(tx("Under {n} arriving visits in this period; over so few the rate says nothing, so it is not written.",
                          n=growth.PERCENT_FROM), name=tx("Why is the rate not written?"), size=14) + "</span>")


def _network_name(network: str) -> str:
    return CHANNEL_NAMES[network] if network in CHANNEL_NAMES else network


def _shares_cell(p: PostRow) -> str:
    """X then LinkedIn, the presses of the post's share buttons: two figures with a dot between, and the words for a screen
    reader. A post nobody shared is a measured "0 · 0"."""
    seen = '<span class="trf-q">·</span>'.join(f"<span>{e(fmt.number(n))}</span>" for _network, n in p.shares)
    heard = ", ".join(f"{_network_name(network)} {fmt.number(n)}" for network, n in p.shares)
    return (f'<td class="num narrow-hide"><span class="trf-shares" aria-hidden="true">{seen}</span>'
            f'<span class="sr">{e(heard)}</span></td>')


def _blog_row(p: PostRow, i: int, today: dt.date) -> str:
    """A post: its title over the day it went out and the channel that brought most, the figures, the line of its views since
    it went out, its languages and its shares. `data-sort-*` carry the numbers the script sorts by; a rate that is not
    printed carries none."""
    day = _post_day(p.published, today)
    top = tx("mostly {channel}", channel=channel_word(p.top)) if p.top is not None else ""
    sort = {"date": p.published.toordinal(), "a": p.arrivals, "v": p.views, "p": p.presses,
            **({"r": p.rate} if p.rate is not None else {}), "sh": sum(n for _network, n in p.shares)}
    attrs = "".join(f' data-sort-{k}="{v}"' for k, v in sort.items()) + f' data-sort-slug="{e(p.slug)}"'
    words = [_words(p.views, p.presses, p.rate, lead=(day,)), top,
             f"{p.languages[0].code.upper()} {fmt.percent(p.languages[0].share)}" if p.languages else "",
             tx("shares: {parts}", parts=", ".join(f"{_network_name(network)} {fmt.number(n)}" for network, n in p.shares))]
    unit = tx("visit") if p.arrivals == 1 else tx("visits")
    return (f'<tr id="b-{i}"{attrs}><td class="td-pr"><span class="trf-t"{_lang_attr(p.title_lang)} title="{e(p.title)}">{e(p.title)}</span>'
            f'<span class="trf-d narrow-hide">{e(" · ".join(x for x in (day, top) if x))}</span></td>'
            f'<td class="td-cost num">{e(fmt.number(p.arrivals))}<span class="narrow-only"> {e(unit)}</span></td>'
            f'<td class="td-sh num"><span class="narrow-hide">{e(fmt.number(p.views))}</span>'
            f'<span class="narrow-only">{e(" · ".join(x for x in words if x))}</span></td>'
            f'<td class="num narrow-hide">{e(fmt.number(p.presses))}</td><td class="num narrow-hide">{_blog_rate(p.rate)}</td>'
            f'{_since_cell(p, today)}{_languages_cell(p)}{_shares_cell(p)}</tr>')


def blog_section(t: Traffic, *, shown: int, base: str, days: int, sort: tuple[str, str] = traffic_page.DEFAULT_SORT,
                 keep: Optional[Mapping[str, str]] = None) -> str:
    """Blog yazıları: one table card, `shown` posts in the server's order for `sort`, then the next batch behind "Show more"
    (`n_posts`). The table says whether it holds every post (`data-all`): only then may a script reorder the rows in place.
    A window with no counted day draws no post (a figure over it would be a zero nobody counted); a blog with no post out
    says so. A server with no site (`t.posts` is `None`) says THAT, in place of the table: a blog with no post and no blog
    at all are two facts."""
    if t.posts is None:
        return kit.section(tx("Blog posts"), kit.card(kit.empty(
            tx("No site is installed on this server, so there are no posts to list."), icon="activity"), kind="list"),
            id=BLOG_ID)
    key, direction = traffic_page.sort_of(*sort)
    keep = keep or {}
    counted = t.cur.counted > 0
    ordered = traffic_page.sort_posts(t.posts, key, direction) if counted else ()
    rows = [_blog_row(p, i, t.today) for i, p in enumerate(ordered[:shown])]
    nothing = tx("No day was counted in this window.") if not counted else tx("No post is out yet.")
    table = kit.table(_blog_head(t, base, days, keep, (key, direction)), rows, caption=_blog_caption(t, key, direction),
                      cols=["", "120px", "104px", "124px", "72px", "128px trf-wide", "128px trf-wide", "112px"],
                      empty=kit.empty(nothing, icon="activity") if not rows else "",
                      attrs={"data-all": "1" if shown >= len(ordered) else "0"})          # the sort script reads it
    marked = table + f"<script>{SORT_SCRIPT}</script>"
    ride = {k: v for k, v in keep.items() if k not in ("sort", "dir")}          # the "Show more" link keeps the order drawn
    if (key, direction) != traffic_page.DEFAULT_SORT:
        ride["sort"], ride["dir"] = key, direction
    more = _more(shown, len(ordered), base=base, days=days, keep=ride, key="n_posts", batch=POSTS_SHOWN, anchor="b")
    head = f'<div class="card-head"><span class="ch-q">{_press_line(t)}</span></div>'
    tip = tx("Every figure is the sum over the post's addresses in six languages. Visits brought are those that came in by "
             "opening the post. Went on with GitHub is the button being pressed on the post's own page; if it is pressed on "
             "Prices after the post, it is written to Prices, because the numbers do not join a visit's pages. X and "
             "LinkedIn are the number of times the post's share buttons were pressed.")
    return kit.section(tx("Blog posts"), kit.card(marked + more, head=head, kind="tbl"), id=BLOG_ID,
                       info=(tip, tx("What do the blog numbers count?")))


# --- Basıştan kuruluma: the presses and the customers' first installs --------------------------------------------------------

def conversion_section(t: Traffic) -> str:
    """Basıştan kuruluma: the window's presses and the new installs of customers (Growth's rule, on the days counted), the
    installs as a bar of the presses. A press is not a person: the installs may pass the presses, the bar stops at its end
    (`kit.progress` clamps a share to the track) and the figure is printed whole. No press says so and divides nothing."""
    qualifier = tx("last {days} days", days=t.days)
    counted = t.cur.counted
    if 0 < counted < t.days:
        qualifier = (tx("last {days} days · counted {n} day", days=t.days, n=counted) if counted == 1
                     else tx("last {days} days · counted {n} days", days=t.days, n=counted))
    head = f'<div class="card-head"><span class="ch-q">{e(qualifier)}</span></div>'
    c = t.conversion
    if c is None:
        body = kit.empty(tx("No day was counted in this window."), icon="activity")
    else:
        said = tx("{k} per 100 presses", k=fmt.number(c.per100)) if c.per100 is not None else tx("no presses")
        body = kit.bar_list([(tx("Went on with GitHub"), tx("button presses"), 1.0, fmt.number(c.presses)),
                             (tx("New installs"), said, c.installs / c.presses if c.presses else 0.0, fmt.number(c.installs))],
                            label=tx("Presses and new installs, last {days} days", days=t.days))
    return kit.section(tx("From press to install"), kit.card(body, head=head, kind="list"), id="trf-h-conv",
                       info=(tx("A press is not a person; the rate does not say how many people installed."),
                             tx("What does the rate say?")))


def page(t: Traffic, *, days: int, base: str, now: Optional[dt.datetime] = None, shown_days: int = DAYS_SHOWN,
         shown_pages: Optional[int] = None, shown_posts: Optional[int] = None, keep: Optional[Mapping[str, str]] = None,
         sort: tuple[str, str] = traffic_page.DEFAULT_SORT) -> str:
    """The page body: the title, its lede and the period control, whose links keep the page on `/admin/traffic`, then
    the notice, the metrics and the sections, in the order they are read: Gün gün (`days_section`), Botlar
    (`bots_section`), Kanallar (`channels_section`), Sayfalar (`pages_section`), the pair Haftanın günleri and Dil (`pair`), Blog yazıları
    (`blog_section`) and Basıştan kuruluma (`conversion_section`). A site that has never counted anything draws the title and
    one sentence: a table of dashes would read as a quiet site. `now` is the day words' (the route's clock); without it, the
    window's own today. `shown_days`, `shown_pages` and `shown_posts` are how many rows the day table, Sayfalar and Blog
    yazıları list (a batch, when the address asks for none), `keep` the request's batch keys that each list's "Show more" link
    carries along, and `sort` the blog table's order, which every one of those links keeps too unless it is the default."""
    head = kit.title_row(
        kit.h1(language.t("view.traffic")),
        lede=tx("The site's daily visits; nothing that identifies a visitor is kept, only counts."),
        actions=kit.period(lambda n: f"{base}/admin/traffic?days={n}", days))
    if t.nothing_counted:
        return kit.page(ROUTE, head + kit.empty(
            tx("Nothing has been counted yet. Counting starts with the first visit after this release."),
            icon="activity"))
    moment = now if now is not None else dt.datetime.combine(t.today, dt.time(12), tzinfo=dt.timezone.utc)
    pages = traffic_page.PAGES_SHOWN if shown_pages is None else shown_pages
    posts = POSTS_SHOWN if shown_posts is None else shown_posts
    sort = traffic_page.sort_of(*sort)
    carried = {k: v for k, v in (keep or {}).items() if k not in ("sort", "dir")}
    if sort != traffic_page.DEFAULT_SORT:
        carried["sort"], carried["dir"] = sort
    return kit.page(ROUTE, head + notice(t) + kit.metrics(metric_cards(t))
                    + days_section(t, shown=shown_days, base=base, days=days, now=moment, keep=carried)
                    + bots_section(t) + channels_section(t) + pages_section(t, shown=pages, base=base, days=days, keep=carried) + pair(t)
                    + blog_section(t, shown=posts, base=base, days=days, sort=sort, keep=carried) + conversion_section(t))
