"""One formatter for every figure the panels print, in the reader's language (premium panels S1, spec §4.2).

ENGLISH IS TODAY'S OUTPUT, BYTE FOR BYTE. Every English string here is the one `ui.number`, `ui.usd`, `panel._money`
and the two `_pct` helpers printed before this module existed (`$-3.50` included), so no English assertion anywhere
moves. Every other language builds that same English string and maps its three marks — `,` to the group separator,
`.` to the decimal separator, `-` to the minus — through its row of `CONVENTIONS`, then places the digits in its money
template. A sign goes outside the template (`−$3,50`, `−3,50 $`), because a minus inside `$` reads as a typo.

ONE DERIVATION, SO NO LANGUAGE CAN DISAGREE ABOUT THE FIGURE. The rounding is done once, in English, and only the
marks are respelled: a Turkish page and an English page of the same balance cannot round it two ways.

NOT FOR A MACHINE. SVG geometry, a `data-*` value a script parses, a form field's `value=`, a `datetime=` and the CSV
exports stay in plain digits; a comma decimal there breaks a chart or posts a wrong ceiling. Only a reader's text
goes through here.

A LEAF MODULE: it imports `language` and nothing of `ui`, `console` or `panel`, so both panels and `ui` can import it.
"""
from __future__ import annotations

import datetime as dt
import decimal
import html
import re
from typing import Any, Optional, Sequence

from diffox.service import language
from diffox.service.language import tx

#: language code → (group, decimal, minus, money). `money` holds `{n}`; the space before `$` is U+00A0, and French
#: groups with U+202F. The prototype shows only Turkish; the other rows are the session's call (S1 plan, Task 4).
CONVENTIONS: dict[str, tuple[str, str, str, str]] = {
    "en": (",", ".", "-", "${n}"),
    "tr": (".", ",", "−", "${n}"),
    "de": (".", ",", "−", "{n} $"),
    "fr": (" ", ",", "−", "{n} $"),
    "es": (".", ",", "−", "{n} $"),
    "it": (".", ",", "−", "{n} $"),
}


def _row() -> tuple[str, str, str, str]:
    code = language.current()
    return CONVENTIONS[code] if code in CONVENTIONS else CONVENTIONS["en"]


def _respell(english: str, row: tuple[str, str, str, str]) -> str:
    """`english`'s marks in `row`'s spelling, all three at once, so a `,` turned into `.` is never read again."""
    group, decimal, minus, _money = row
    return english.translate(str.maketrans({",": group, ".": decimal, "-": minus}))


def _english_number(value: float) -> str:
    """Today's `ui.number`, unchanged: a count as a count, a fraction with the precision its size deserves."""
    if float(value).is_integer():
        return f"{int(value):,}"
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}".rstrip("0").rstrip(".") if value else "0"


def number(value: float, places: Optional[int] = None, *, grouped: bool = True, sign: bool = False) -> str:
    """`12,345`, `123`, `12.5`, `1.25` in English; `12.345`, `12,5`, `−1.234` in Turkish.

    `places` FIXES THE PLACES where a page has always printed them fixed — a cost share's `0.1250`, a multiple's
    `8.00`, a ledger amount's `+106.22` — so routing such a figure here leaves its English as it was. `grouped`
    and `sign` are the `,` and the `+` of the format spec it replaces (`f"{v:+,.2f}"` is `places=2, sign=True`)."""
    if places is None:
        english = _english_number(value)
    else:
        english = format(float(value), ("+" if sign else "") + ("," if grouped else "") + f".{places}f")
    row = _row()
    return english if row == CONVENTIONS["en"] else _respell(english, row)


def respell(english: str) -> str:
    """A figure the code did not round itself — a `Decimal`'s own digits, `2.67` — in the reader's marks (`2,67`).
    For a value whose precision is the data's and not a page's, where `number` would round it."""
    row = _row()
    return english if row == CONVENTIONS["en"] else _respell(english, row)


def usd(value: Any, places: int = 2, *, grouped: bool = True) -> str:
    """Dollars: `$1,486.20` in English, `$1.486,20` in Turkish, `1.486,20 $` in German; `—` for nothing measured.

    `grouped=False` is the operator's per-review cost to the tenth of a cent (`$1234.5679`), where a group
    separator is noise."""
    if value is None:
        return "—"
    figure = f"{float(value):,.{places}f}" if grouped else f"{float(value):.{places}f}"
    row = _row()
    if row == CONVENTIONS["en"]:
        return f"${figure}"
    sign, digits = ("-", figure[1:]) if figure.startswith("-") else ("", figure)
    body = row[3].replace("{n}", _respell(digits, row))
    return (row[2] if sign else "") + body


def percent(value: Optional[float], places: int = 0) -> str:
    """A share in percent units through the approved template (`56%`, `%56`, `56 %`); `—` for nothing.

    The template is `tx("{n}%")`, today's translated string, so the approved strings stay the one source of where
    the sign goes. English keeps today's `-12%`; elsewhere the minus goes outside the template (`−%12`)."""
    if value is None:
        return "—"
    figure = f"{float(value):.{places}f}"
    row = _row()
    if row == CONVENTIONS["en"]:
        return tx("{n}%", n=figure)
    sign, digits = ("-", figure[1:]) if figure.startswith("-") else ("", figure)
    return (row[2] if sign else "") + tx("{n}%", n=_respell(digits, row))


#: A Turkish number's possessive suffix by its last spoken word (`proto/pages/konsol-kullanim.js`' `poss`): a last digit
#: names it (bir → biri, iki → ikisi, üç → üçü …); a round number by its tens (on → onu, kırk → kırkı …), a hundred by
#: "yüz" (yüzü) and nothing by "sıfır" (sıfırı).
_TR_BY_LAST = {1: "'i", 2: "'si", 3: "'ü", 4: "'ü", 5: "'i", 6: "'sı", 7: "'si", 8: "'i", 9: "'u"}
_TR_BY_TENS = {0: "'ı", 1: "'u", 2: "'si", 3: "'u", 4: "'ı", 5: "'si", 6: "'ı", 7: "'i", 8: "'i", 9: "'ı"}


def whole_share(got: int, of: int) -> int:
    """`got` out of a non-zero `of` as a whole percent, a true half rounded UP in exact arithmetic — `share`'s number, for a
    sentence that writes the percent its own way (Bulgular's "yazılan bulguların %76'sı", `possessive_percent`)."""
    return int((decimal.Decimal(100 * got) / of).quantize(decimal.Decimal(1), decimal.ROUND_HALF_UP))


def share(got: int, of: int) -> str:
    """`got` out of `of` as a whole percent, a true half rounded UP in exact arithmetic (a float's `round`, like `f"{:.0f}"`,
    takes 12.5 down to 12): Büyüme's funnel, Hesaplar's path and Geri bildirim's rates are one rounding, so one fraction prints
    one percentage on every page (`whole_share`). `—` for no whole to take a share of (S5, Task 13)."""
    if not of:
        return "—"
    return percent(whole_share(got, of))


def possessive(n: int, said: str) -> str:
    """A count as the object of a Turkish sentence — "80 tepkiden 75'i", "396'sı", "141'i", "%87'si" — `said` (the figure as
    the page writes it) followed by the suffix the number's last spoken word takes, and in every other language `said` alone,
    the sentence around it saying the rest (S5, Task 3)."""
    if language.current() != "tr":
        return said
    n = abs(int(n))
    last, tens = n % 10, (n // 10) % 10
    if last:
        return said + _TR_BY_LAST[last]
    if n and n % 1000 == 0:                       # "bin" (1000, 3000, 10000 …): the last spoken word takes 'i
        return said + "'i"
    return said + ("'ü" if n and n % 100 == 0 else _TR_BY_TENS[tens])


def possessive_percent(value: int) -> str:
    """A whole share as the object of a Turkish sentence — "harcamanın %47'si", "%25'i", "%9'u", "%100'ü" — and in every
    other language the share as `percent` writes it, the sentence around it saying the rest (S3, Task 2)."""
    return possessive(value, percent(value))


def ratio(value: Optional[float]) -> str:
    """A multiple to one decimal: `8.0×`, `2.5×` in English, `8,0×` in Turkish; `—` for nothing."""
    if value is None:
        return "—"
    row = _row()
    english = f"{float(value):.1f}"
    return (english if row == CONVENTIONS["en"] else _respell(english, row)) + "×"


#: A `?day=` is an ISO date and nothing else, ASCII digits only: `date.fromisoformat` also reads `20261029`, and `\d` other
#: scripts' digits, neither of which a link of ours writes.
_ASKED_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def read_day(text: str) -> Optional[dt.date]:
    """İncelemeler's `?day=` (premium panels S3, Task 5): the UTC day a ledger row names, or `None` for no day and for a
    value that is not a date — widened to the window and not narrowed to nothing, the rule every filter keeps. ONE READER
    FOR BOTH PANELS' LISTS AND CSVS (moved from `console._day_of` in S4, Task 13)."""
    asked = (text or "").strip()
    if not _ASKED_DAY.fullmatch(asked):
        return None
    try:
        return dt.date.fromisoformat(asked)
    except ValueError:
        return None


def _as_utc(value: dt.datetime) -> dt.datetime:
    """`value` as an aware UTC time. A naive `value` is UTC already, because the service stores and compares in
    UTC: `.astimezone()` alone would read it in the server's own zone. The one place that rule is written."""
    if value.utcoffset() is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def utc_day(value: dt.datetime) -> dt.date:
    """The UTC calendar day of `value` — never the process's own zone: the server's clock is not the reader's. PUBLIC
    since premium panels S4, Task 9: a link to the day a moment fell on (Kayıt arama's delivery row) reads it here."""
    return _as_utc(value).date()


def _day_text(day: dt.date, today: dt.date) -> str:
    """A UTC calendar day as words: `today`, `yesterday`, `22 October`, `31 December 2025` (the year only when it is not
    `today`'s). The one place the day words are chosen, for an instant (`moment`) and for a day (`day`) alike."""
    if day == today:
        return tx("today")
    if day == today - dt.timedelta(days=1):
        return tx("yesterday")
    stamp = dt.datetime.combine(day, dt.time(), dt.timezone.utc)
    return language.day_month(stamp) if day.year == today.year else language.abs_date(stamp)


def and_list(names: list[str]) -> str:
    """Names joined as the language joins them: "fernway, halcyon ve mosaic", "a and b", one name alone, nothing for none.
    Every name but the last is joined by ", " and the last by the language's word (`tx("{rest} and {last}")`), so no
    language is written into a call."""
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return tx("{rest} and {last}", rest=", ".join(names[:-1]), last=names[-1])


#: The locative a Turkish month takes after its last letter's vowel and consonant ("Ekim'de", "Kasım'da", "Mart'ta"): ONE
#: table, by month number, because the month's own word is `language.month_name`'s alone and a suffix worked out from a
#: spelling is how "Ekim'a" reached a page once (`language.until_day`, the dative, derives it from the vowel; the locative
#: also turns on the consonant, which is why this one is a table).
_TR_IN_MONTH = {1: "'ta", 2: "'ta", 3: "'ta", 4: "'da", 5: "'ta", 6: "'da", 7: "'da", 8: "'ta", 9: "'de", 10: "'de",
                11: "'da", 12: "'ta"}


def on_dates(days: Sequence[dt.date], *, relative: bool = False) -> str:
    """The date or dates a sentence happened ON, ready to stand in it: "22 Ekim'de", with `relative` "5 Ekim'deki" (the
    adjective a noun after it asks for), several as "5, 12 ve 19 Ekim'deki" — the day numbers alone while they share the
    last date's month. Turkish puts the month's locative on the LAST date; every other language says the plain
    `language.day_month` list and its own sentence carries the preposition, so no suffix is written into a sentence
    anywhere else. Nothing for no day."""
    if not days:
        return ""
    last = days[-1]
    if language.current() != "tr":
        return and_list([language.day_month(d) for d in days])
    said = and_list([str(d.day) if (d.year, d.month) == (last.year, last.month) else language.day_month(d)
                     for d in days[:-1]] + [language.day_month(last)])
    return said + _TR_IN_MONTH[last.month] + ("ki" if relative else "")


def moment(value: dt.datetime, *, now: dt.datetime, time: bool = True, clock: bool = False) -> str:
    """A moment as the prototype says one: `today 14:32 UTC`, `yesterday`, `22 October`, `31 December 2025`.

    `clock=True` KEEPS THE HOUR ON A DAY THAT IS NOT TODAY — `yesterday 17:15 UTC`, `22 October 17:15 UTC` — for a log,
    where the hour is the point of the row; the element is marked `data-moment="clock"`, which `MOMENT_SCRIPT` reads to
    keep the hour in the reader's clock too. Today already has its hour. `time=False` has no hour to keep.

    IN UTC, WHATEVER THE SERVER'S OWN ZONE, because the service keeps no reader's timezone: the day word is the
    UTC day's, the time is UTC's and says so. The element carries the ISO instant in `datetime`, and
    `MOMENT_SCRIPT` rewrites the text in the browser's own clock, where the " UTC" label is dropped. `time=False`
    says `today` alone, and marks the element `data-moment="day"` so the script keeps it to the word.

    FOR AN INSTANT ONLY. A label that stands for a UTC DAY the page also counts, links or sums (a ledger row folding that
    day's charges) is `day`, which the script never touches: rewritten into the reader's zone, a row of the UTC 28th whose
    last charge was at 22:30Z read "yesterday" in Istanbul while its link and the reviews page it opens said the 28th."""
    stamp = _as_utc(value)
    text = moment_text(stamp, now=now, time=time, clock=clock)
    mark = 'data-moment="day"' if not time else 'data-moment="clock"' if clock else "data-moment"
    return f'<time datetime="{stamp.strftime("%Y-%m-%dT%H:%MZ")}" {mark}>{html.escape(str(text), quote=True)}</time>'


def moment_text(value: dt.datetime, *, now: dt.datetime, time: bool = True, clock: bool = False) -> str:
    """`moment`'s words without its element — `today 14:32 UTC`, `yesterday`, `22 October` — as TEXT, for a line a
    component escapes (a list row's sub, `kit.lrow`). No script rewrites it, so it keeps the server's UTC and says so."""
    stamp = _as_utc(value)
    if time and utc_day(stamp) == utc_day(now):
        return tx("today {time}", time=stamp.strftime("%H:%M")) + " UTC"
    text = _day_text(utc_day(stamp), utc_day(now))
    if time and clock:
        text += f" {stamp.strftime('%H:%M')} UTC"
    return text


def day(value: dt.date, *, now: dt.datetime) -> str:
    """A UTC calendar DAY as the prototype says one — `today`, `yesterday`, `22 October`, `31 December 2025` — in a
    `<time datetime="2026-10-22">` that carries NO `data-moment`: `MOMENT_SCRIPT` rewrites `time[data-moment]` only, so
    this label is the UTC day the server counted in, in every browser's zone. For a day the page counts, links or sums; an
    instant is `moment`."""
    return f'<time datetime="{value.isoformat()}">{html.escape(_day_text(value, utc_day(now)), quote=True)}</time>'


def short_day(day: dt.date) -> str:
    """A day as a chart's axis names it: "25 Eyl" (`language.t`'s short month, in the order the language writes them) —
    the console's bar chart's and the operator overview's line chart's one spelling (premium panels S4, Task 8)."""
    return tx("{day} {month}", day=day.day, month=language.t(f"month.short.{day.month}"))


def day_words() -> dict[str, str]:
    """What `MOMENT_SCRIPT` reads off `<html>`, in the reader's language: `data-today` is the template with
    `{time}` in it (`bugün {time}`), `data-yesterday` the word. Drawn once per page by the frame (S1 Task 15)."""
    return {"today": tx("today {time}"), "yesterday": tx("yesterday")}


#: Rewrites every `time[data-moment]` in the browser's own clock, from its ISO `datetime`. The day word and the hour
#: come from ONE `Date`, so near midnight the two cannot disagree; a `data-moment="clock"` keeps its hour on a day that is not
#: today (`moment(…, clock=True)`: a log row's); the words are `<html data-today data-yesterday>`
#: (`day_words`), the month is `Intl.DateTimeFormat`'s in the page's language. Without script, or with an `Intl`
#: that throws, the server's UTC text stands. A module constant, so a later CSP can hash it.
MOMENT_SCRIPT = (
    "(function(){try{var h=document.documentElement,td=h.dataset.today,yd=h.dataset.yesterday,l=h.lang==='en'?'en-GB':(h.lang||undefined);"
    "if(!td||!yd)return;"
    "var dm=new Intl.DateTimeFormat(l,{day:'numeric',month:'long'}),"
    "dy=new Intl.DateTimeFormat(l,{day:'numeric',month:'long',year:'numeric'});"
    "var key=function(t){return t.getFullYear()*10000+t.getMonth()*100+t.getDate();},"
    "pad=function(n){return(n<10?'0':'')+n;},now=new Date(),"
    "today=key(now),yesterday=key(new Date(now.getFullYear(),now.getMonth(),now.getDate()-1));"
    "document.querySelectorAll('time[data-moment]').forEach(function(el){"
    "var t=new Date(el.getAttribute('datetime'));if(isNaN(t.getTime()))return;var k=key(t),text;"
    "var hm=pad(t.getHours())+':'+pad(t.getMinutes());"
    "if(k===today){text=el.getAttribute('data-moment')==='day'?td.replace('{time}','').trim()"
    ":td.replace('{time}',hm);}"
    "else{if(k===yesterday){text=yd;}"
    "else if(t.getFullYear()===now.getFullYear()){text=dm.format(t);}"
    "else{text=dy.format(t);}"
    "if(el.getAttribute('data-moment')==='clock')text+=' '+hm;}"
    "el.textContent=text;});}catch(e){}})();"
)
