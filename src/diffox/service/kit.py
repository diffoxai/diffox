"""The component catalogue, drawn on the server (premium panels S2; `proto/COMPONENTS.md` §6–§7).

ONE FUNCTION PER COMPONENT, AND THE PROTOTYPE'S MARKUP. Each helper returns the HTML the frozen prototype writes for
that component, so a rebuilt page is assembled from the same approved pieces,
and its stylesheet is the prototype's rules under `.page` (`ui.css`, the block headed "premium
panels: the catalogue's components, scoped to .page (S2)").

EVERY REBUILT BODY SITS IN `page()`, `<section class="page" data-route="…">`. The catalogue's class names — `.card`,
`.pill`, `.btn`, `.notice`, `.meta`, `.sub`, `.fig`, `.empty` — are also today's, on the interim bodies that have not
been rebuilt yet, so every rule this module needs is written under `.page` and restyles nothing outside it.

TEXT AND MARKUP ARE NAMED APART. A parameter called `text`, `label`, `heading`, `lede`, `sub`, `figure`, `name`,
`title`, `qualifier` or `tip` is plain text and is escaped here, with `quote=True`, so a pull request's title or a
login written as markup is printed, never parsed. One called `body`, `actions`, `head`, `foot`, `html`,
`heading_html`, `right`, `pill`, `action`, a card foot's fact or a meta row's value is markup its caller built —
usually from these same helpers.

THE LIST COMPONENTS WORK WITHOUT A SCRIPT (S2, Task 6): tabs, chips, the period and the pager are links, and the
toolbar's select and search are GET forms — the select's "Göster" is a real submit button that `SUBMIT_ON_CHANGE`
takes away where a script runs — so a list is moved through by links and forms alone (Global Constraints, Scripts).

THE FORMS AND THE CHARTS (S3, Tasks 1–2) KEEP THAT RULE: every control is the native element — a switch a checkbox, a
choice card a radio, a dialog a `<dialog>` its address opens — and a chart is drawn here, whole, with its text: a bar
chart's hidden table, a calendar day's readout.

THE OPERATOR'S PAGES (S4, Task 1) ADD THE PIECES THEY DRAW THAT A CUSTOMER'S DO NOT: a status dot in running text, a list
row that is a link only with an address, a line chart whose last day is dashed while it is counted and whose gap is a gap, a
split bar drawn in SVG, and a calendar that knows the day counting began. The same rule holds for them: a native element, a
class for every width and colour, and no `style=` anywhere but the chart's own.

A LEAF MODULE: it imports `language`, `sprite`, `fmt`, `flash` (a refused write's notice), `metrics`' windows and `badges`'
class words, and nothing of `ui`, `console` or `panel`, so the page modules that draw with it cannot reach the shell either.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html as _html
import math
import re
from fractions import Fraction
from typing import Any, Callable, Mapping, Optional

from diffox.comment import badges
from diffox.service import flash, fmt, language
from diffox.service.language import tx
from diffox.service.metrics import WINDOWS
from diffox.service.sprite import use


def e(v: Any) -> str:
    """Anything, as text that is text and not markup (attribute-safe): the call `ui.e` makes."""
    return _html.escape(str(v), quote=True)


#: The tooltip of a rebuilt page (`proto/index.html`'s tip, ~1720–1770), ported: an element's `data-tip` is shown on hover,
#: on keyboard focus, and — for an (i), a control that is locked or disabled, a pill that explains itself, and a figure
#: made focusable for its explanation (a row's exact charge, `span[tabindex]`, which a phone has no hover for) — by a tap
#: that a second tap or a tap elsewhere closes; an (i)'s sentence is also said once in a live region. It wires the
#: `.page` it is drawn in, once, turns its `data-tips` on — which takes the stylesheet's no-script tip away — and never
#: touches an `aria-describedby` it did not set (an (i) carries its own, `info`) — and a second show of the element it already
#: describes (a hover, then keyboard focus) keeps knowing it set that one, so the hide that follows takes it off. A MODULE
#: CONSTANT, so a later CSP can
#: hash it; it reads no storage, and a missing element ends it quietly. THE TIP IS PLACED FROM ITS OWN ORIGIN, measured
#: before each move: the content column is a size container, which makes it the containing block of a fixed element,
#: so viewport coordinates alone put the tip a column's width to the left (seen in a browser, the review's fix 1).
TIP_SCRIPT = (
    "(function(){var s=document.currentScript,p=s&&s.closest('.page');if(!p||p.dataset.tips==='on')return;"
    "var tip=p.querySelector('.tip'),live=p.querySelector('.tip-live');if(!tip||!live)return;p.dataset.tips='on';"
    "var tipFor=null,timer=null,tapped=false,mine=false;"
    "var TAP='.info, [aria-disabled=\"true\"][data-tip], [data-ro-lock][data-tip], .pill[data-tip], span[tabindex][data-tip]';"
    "function show(el){var again=tipFor===el&&mine;clearTimeout(timer);var t=el.getAttribute('data-tip');"
    "if(!t){hide();return;}"
    "if(tipFor&&tipFor!==el&&mine)tipFor.removeAttribute('aria-describedby');"
    "tipFor=el;tip.textContent=t;tip.hidden=false;tip.classList.add('show');"
    "var r=el.getBoundingClientRect(),tw=tip.offsetWidth,th=tip.offsetHeight,vw=window.innerWidth,vh=window.innerHeight;"
    "var x=r.left+r.width/2-tw/2,y=r.top-th-8;if(y<8)y=r.bottom+8;"
    "x=Math.max(8,Math.min(x,vw-tw-8));y=Math.max(8,Math.min(y,vh-th-8));"
    "tip.style.transform='none';var o=tip.getBoundingClientRect();"
    "tip.style.transform='translate('+Math.round(x-o.left)+'px,'+Math.round(y-o.top)+'px)';"
    "if(!again){mine=!el.hasAttribute('aria-describedby')&&el.matches('a,button,input,select,textarea,[tabindex]');"
    "if(mine)el.setAttribute('aria-describedby',tip.id);}}"
    "function hide(){clearTimeout(timer);if(tipFor&&mine)tipFor.removeAttribute('aria-describedby');"
    "tipFor=null;mine=false;tapped=false;tip.classList.remove('show');tip.hidden=true;tip.textContent='';}"
    "function soon(){clearTimeout(timer);timer=setTimeout(hide,120);}"
    "p.addEventListener('pointerover',function(e){if(e.pointerType==='touch'||tapped)return;"
    "var el=e.target.closest&&e.target.closest('[data-tip]');"
    "if(el&&p.contains(el)){if(el!==tipFor)show(el);else clearTimeout(timer);}else if(tipFor)soon();});"
    "p.addEventListener('pointerleave',function(){if(!tapped)soon();});"
    "p.addEventListener('focusin',function(e){var el=e.target.closest&&e.target.closest('[data-tip]');"
    "if(el&&p.contains(el)&&el.matches(':focus-visible'))show(el);});"
    "p.addEventListener('focusout',function(e){if(tipFor&&tipFor===e.target&&!tapped)hide();});"
    "document.addEventListener('click',function(e){var el=e.target.closest&&e.target.closest(TAP);"
    "if(el&&p.contains(el)){if(tipFor===el&&tapped){hide();return;}show(el);if(tipFor!==el)return;tapped=true;"
    "if(el.matches('.info')){live.textContent='';setTimeout(function(){live.textContent=el.getAttribute('data-tip')||'';},60);}"
    "return;}if(tapped)hide();});"
    "window.addEventListener('scroll',hide,{passive:true});window.addEventListener('resize',hide);"
    "document.addEventListener('keydown',function(e){if(e.key==='Escape'&&tipFor)hide();});})();")


def page(route: str, body: str) -> str:
    """A rebuilt page's body: the element every rule of the catalogue is scoped to (COMPONENTS §6) — and, once, its
    tooltip, the live region an (i) speaks in, and `TIP_SCRIPT`, which shows every `data-tip` of the page."""
    tip = (f'<div class="tip" id="tip-{e(route)}" role="tooltip" hidden></div>'
           f'<div class="sr tip-live" role="status"></div><script>{TIP_SCRIPT}</script>')
    return f'<section class="page" data-route="{e(route)}" data-tips="off">{body}{tip}</section>'


# --- the title row ------------------------------------------------------------------------------------------------

def h1(text: str, *, greet: bool = False, lang: str = "", attrs: str = "") -> str:
    """The page's one `<h1>`: 24/32, or the overview's greeting at 28/34 (`greet`). `lang` marks a title written in
    another language than the page (a pull request's own title); `attrs` is markup — an `id`, a `data-` mark."""
    cls = ' class="greet"' if greet else ""
    spoken = f' lang="{e(lang)}"' if lang else ""
    extra = f" {attrs}" if attrs else ""
    return f"<h1{cls}{spoken}{extra}>{e(text)}</h1>"


def title_row(heading_html: str, *, lede: str = "", actions: str = "", back: Optional[tuple[str, str]] = None,
              meta: str = "") -> str:
    """COMPONENTS §6 "Title row": the heading, its one-line lede and a detail page's meta row on the left, at most one
    segmented control and one primary on the right. `back` is `(label, href)`, drawn as the one back link above the
    heading — there are no breadcrumbs anywhere."""
    backlink = ""
    if back is not None:
        label, href = back
        backlink = f'<a class="backlink" href="{e(href)}">{use("arrow-left", size=16)}{e(label)}</a>'
    said = f'<p class="lede">{e(lede)}</p>' if lede else ""
    right = f'<div class="actions">{actions}</div>' if actions else ""
    return f'<div class="title-row"><div>{backlink}{heading_html}{said}{meta}</div>{right}</div>'


# --- figures ------------------------------------------------------------------------------------------------------

#: How many cards a metric row holds → its class (COMPONENTS §7 "Metric card"): four is the plain row. One is Bakiye ve
#: kullanım's before the first review — the balance alone, across the card.
_METRIC_ROW = {1: "metrics m1", 2: "metrics m2", 3: "metrics m3", 5: "metrics m5"}


def metrics(cards: list[str]) -> str:
    """A row of metric cards, its columns named by its count and never set inline."""
    return f'<div class="{_METRIC_ROW.get(len(cards), "metrics")}">{"".join(cards)}</div>'


def metric(label: str, figure: str, sub: str, *, pill: str = "", info: Optional[tuple[str, str]] = None,
           action: str = "", attn: bool = False, figure_sr: str = "", href: Optional[str] = None, beside: str = "",
           sub_html: str = "", word: bool = False) -> str:
    """One metric card: its label (with an optional (i), `info` = `(tip, name)`), one figure, exactly one sub-line,
    and in the head's right slot one pill or one small button (`pill`, `action`: markup). `attn` draws the sub-line in
    the attention colour — a balance with under a week left, as the top bar's chip draws it. `figure_sr` is the reason
    for a figure that is a dash: given, the figure is drawn hidden from a screen reader and the reason is heard instead
    (a dash read aloud is "dash", or nothing); empty, the figure is drawn as it always was.

    `href` IS THE PAGE THAT EXPLAINS THE FIGURE (the design of 2026-11-14, `kit.css`'s `a.gauge`): the LABEL is the link,
    an arrow after it, and the link's box is stretched over the whole card (`ui.css`, `.m-link::after`) — so a click
    anywhere opens the page, the link's name is the label alone, and the figure and its line stay text a reader can
    select. The card is not itself an `<a>`: a link cannot hold the (i)'s button, and a link whose name is a label, a
    figure and a sentence run together is no name.

    THE CONSOLE'S OPENING PAGE ASKS FOR THREE MORE: `beside` is small text after the figure, on its baseline (the two
    numbers a share was taken from, "11 / 26", or a count's unit, "depo bağlı"); `sub_html` is the sub-line as MARKUP
    the caller built (class counts with their dots), in place of `sub` — a card has one sub-line, so both is a
    `ValueError`; and `word` draws a figure that is a word ("Bekliyor") at a word's size."""
    if sub and sub_html:
        raise ValueError("a metric card has one sub-line: pass sub or sub_html, not both")
    mark = _info(*info, size=14) if info is not None else ""
    cls = "sub sub-attn" if attn else "sub"
    fig = (f'<span aria-hidden="true">{e(figure)}</span><span class="sr">{e(figure_sr)}</span>' if figure_sr else e(figure))
    small = f'<span class="m-beside">{e(beside)}</span>' if beside else ""
    named = f'<span class="m-label">{e(label)}</span>'
    if href is not None:
        named = f'<a class="m-link" href="{e(href)}">{named}{use("arrow-right", size=14)}</a>'
    return (f'<div class="card metric"><div class="m-head">{named}{mark}{pill}{action}'
            f'</div><div class="m-fig{" m-pair" if beside else ""}"><span class="fig{" fig-word" if word else ""}">{fig}'
            f'</span>{small}</div><div class="{cls}">{sub_html or e(sub)}</div></div>')


# --- sections and cards -------------------------------------------------------------------------------------------

def section(heading: str, body: str, *, id: str, link: Optional[tuple[str, str]] = None,
            info: Optional[tuple[str, str]] = None, aside: str = "") -> str:
    """COMPONENTS §6 "Section": an `<h2>` (its explanation behind an (i), `info` = `(tip, name)`, never a grey
    paragraph), an optional right-aligned link (`link` = `(label, href)`) or `aside` — that link as markup, for one that
    opens another site and says so (`kit.link(external=True)`) — then the one card `body` holds. `id` is the heading's,
    which labels the section."""
    mark = _info(*info) if info is not None else ""
    go = aside or (f'<a class="link" href="{e(link[1])}">{e(link[0])}</a>' if link is not None else "")
    return (f'<section class="sec" aria-labelledby="{e(id)}"><div class="sec-head"><h2 id="{e(id)}">{e(heading)}{mark}'
            f'</h2>{go}</div>{body}</section>')


#: A card's kind → its class: a table card has no padding, a list card a thin one.
_CARD = {"": "card", "tbl": "card tbl-card", "list": "card list-card"}


def card(body: str, *, head: str = "", foot: str = "", kind: str = "") -> str:
    """One card: one head row at most, the body, an optional quiet foot. Never a card inside a card."""
    return f'<div class="{_CARD[kind]}">{head}{body}{foot}</div>'


def card_head(title: str, *, qualifier: str = "", right: str = "", id: str = "") -> str:
    """A card's one head row: its title, a muted qualifier ("son 30 gün"), and one thing at the right (markup). `id` is
    the title's own, so a section can be labelled by its card's head (`aria-labelledby`) where the card has no `<h2>`."""
    q = f' <span class="ch-q">{e(qualifier)}</span>' if qualifier else ""
    named = f' id="{e(id)}"' if id else ""
    return f'<div class="card-head"><div class="ch-title"{named}>{e(title)}{q}</div>{right}</div>'


def card_tools(*tools: str) -> str:
    """A table card's FIRST ROW when it holds the controls that filter the table under it (the design of 2026-11-14,
    `kit.css`'s `.card-tb`): the tabs or chips at the left, the search at the right — INSIDE the card, so what a control
    filters is the thing it stands on. Each of `tools` is markup (`tabs`, `chips`, `search_get`); the row is the card's
    `head`, and takes the hairline a table card's head has. On a narrow card the search goes under the tabs, full width.

    A ROW OF SEVERAL LINES is handed one `<div class="tb-row">` a line (Bulgular's class tabs and its search, its outcome
    tabs, its category chips: the design's `.card-tb.col`): each line is the row's whole width, laid out as a one-line row
    is."""
    return f'<div class="card-head card-tb">{"".join(tools)}</div>'


def list_detail(listing: str, detail: str, *, asked: bool, back: str, label: str) -> str:
    """A LIST BESIDE ITS DETAIL (the design of 2026-11-14, `kit.css`'s `.grid.c32` and `.sticky`): the list's card at the
    left and the chosen row's detail at the right, 3:2, the detail standing still while the list scrolls (`ui.css`,
    `.page .ld`). Drawn on the server and moved by links alone: a row is a link to its own page with the row's id in the
    address, and `detail` is the row the address asked for — or the page's first row when it asked for none.

    WHERE TWO COLUMNS NO LONGER FIT, WHAT THE ADDRESS ASKED DECIDES: `asked` says it named a row, and the server writes that
    as `data-asked` for the stylesheet to read — the detail then stands ABOVE the list with a way back to it (`back`, the
    same page with no row asked), and with no row asked it is not displayed, so a phone opens on the list and a tap on a
    row opens that row. `listing` and `detail` are markup; `label` names the detail's region."""
    way_back = (f'<a class="ld-back link" href="{e(back)}">{use("arrow-left", size=16)}'
                f'{e(tx("Back to the list"))}</a>')
    return (f'<div class="ld" data-asked="{"true" if asked else "false"}"><div class="ld-list">{listing}</div>'
            f'<section class="ld-detail" aria-label="{e(label)}">{way_back}{detail}</section></div>')


def card_foot(facts: list[str]) -> str:
    """A card's quiet row of facts under its body; each fact is markup (a `<b>` figure, an icon)."""
    return '<div class="card-foot">' + "".join(f'<span class="fact">{f}</span>' for f in facts) + "</div>"


# --- notices, pills, marks ----------------------------------------------------------------------------------------

#: A notice's kind → (its class, its role, its icon). `warn` wants a hand and `info` informs: both are a status a
#: screen reader reads when it can. `bad` says the product stopped: an alert. Written out so the sprite's test sees
#: every icon a notice draws.
_NOTICE = {"warn": (" warn", "status", use("triangle-alert")),
           "bad": (" bad", "alert", use("circle-x")),
           "info": ("", "status", use("info"))}


def notice(kind: str, html: str, *, action: str = "") -> str:
    """COMPONENTS §7 "Notice": at most one per page, above the first section. `html` is the sentence as markup (a
    `<b>` lead is allowed); `action` is one small button or link."""
    cls, role, icon = _NOTICE[kind]
    return f'<div class="notice{cls}" role="{role}">{icon}<div class="notice-body">{html}</div>{action}</div>'


def bad_notice(said: Optional[flash.Flash]) -> str:
    """A page's one notice for a `bad` flash (`flash.TABLE`): a write that did not happen, said where the reader is — `""`
    for anything else, a toast being the shell's and a `field` or `dialog` sentence the control's. It carries the flash's
    own address-bar tidy, so a reload does not say it again. ONE COPY for both panels: the console's pages
    (`console._page_notice`) and the operator's (İş kuyruğu, Müşteriler) each hand in the flash they read."""
    if said is None or said.kind != "bad":
        return ""
    return notice("bad", e(said.text)) + f"<script>{flash.SCRIPT}</script>"


#: The pill's tones (COMPONENTS §7 "Pill"): the neutral tone and the state tones of `TONES`, each a dot before the word
#: (`ui.css`, `.page .pill`).
TONES = ("", "ok", "attn", "crit", "warn", "info")


def pill(text: str, *, tone: str = "", sr: str = "", tip: str = "", focusable: bool = False) -> str:
    """A pill: its word, its explanation for a screen reader (`sr`, after a colon), and a tooltip only where the
    catalogue gives one (the Kısmi pill). `focusable` puts the pill in the tab order, so a keyboard reaches its tooltip."""
    if tone not in TONES:
        raise ValueError(tone)
    cls = f"pill pill-{tone}" if tone else "pill"
    tipped = (' tabindex="0"' if focusable else "") + (f' data-tip="{e(tip)}"' if tip else "")
    said = f'<span class="sr">: {e(sr)}</span>' if sr else ""
    return f'<span class="{cls}"{tipped}>{e(text)}{said}</span>'


#: A status dot's tones (COMPONENTS "Status dot"): neutral, and the four states a queue, a delivery or an account is in.
DOT_TONES = ("", "ok", "attn", "crit", "run")


def dot(text: str, *, tone: str = "") -> str:
    """COMPONENTS "Status dot": a state in running text (queue states, Etkin/Kapalı, a delivery) — an 8px dot before the
    word, which carries the meaning; a pill is for a state that must stand out in a table column. `tone` is one of
    `DOT_TONES` and any other is a `ValueError`, so a mistyped tone is not a quiet grey dot. `text` may be empty: the dot
    that leads a list row (`lrow(lead=…)`) has the row's title for its word."""
    if tone not in DOT_TONES:
        raise ValueError(tone)
    cls = f"status {tone}" if tone else "status"
    return f'<span class="{cls}">{e(text)}</span>'


def _info(tip: str, name: str, size: int = 16) -> str:
    """The (i) button; its icon is 16px beside a heading and 14px in a metric's head, as the prototype draws each.

    ITS SENTENCE IS ITS ACCESSIBLE DESCRIPTION (`aria-describedby` to a `.sr` span inside it), so a screen reader hears
    it with the button's name whether or not a script ever shows the tooltip; the id is the sentence's own digest, so
    one page's two different (i)s never share one."""
    ident = "tipd-" + hashlib.sha1(f"{name}\n{tip}".encode("utf-8")).hexdigest()[:10]
    return (f'<button type="button" class="info" data-tip="{e(tip)}" aria-label="{e(name)}" aria-describedby="{ident}">'
            f'{use("info", size=size)}<span class="sr" id="{ident}">{e(tip)}</span></button>')


def info(tip: str, *, name: str, size: int = 16) -> str:
    """The (i): one sentence behind a button, read by pointer, tap and keyboard; `name` is the button's own name
    ("Bulgu akışı nedir?"). `size` is the icon's: 16 beside a heading, 14 in a table's cell."""
    return _info(tip, name, size)


def empty(text: str, *, icon: str, action: str = "") -> str:
    """COMPONENTS §7 "Empty state": what an empty result means, in one sentence, and one way on (`action`)."""
    return f'<div class="empty">{use(icon)}<p>{e(text)}</p>{action}</div>'


def link(label: str, href: str, *, arrow: bool = False, external: bool = False) -> str:
    """A quiet link — a control that only navigates is never a button. `arrow` adds the →; `external` opens a new
    tab and says so to a screen reader, with the ↗."""
    opens = ' target="_blank" rel="noopener"' if external else ""
    tail = use("arrow-right", size=14) if arrow else ""
    if external:
        tail += f'{use("arrow-up-right", size=14)}<span class="sr">{e(tx(" (opens in a new tab)"))}</span>'
    return f'<a class="link" href="{e(href)}"{opens}>{e(label)}{tail}</a>'


def meta(items: list[tuple[str, str]]) -> str:
    """A detail page's meta row, under the lede: each item is `(term, value)`, the term text and the value markup."""
    return '<dl class="meta">' + "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in items) + "</dl>"


def ro_note() -> str:
    """The read-only line a member sees under a control they cannot change (spec §4.3, the prototype's `RO_TIP`)."""
    return f'<p class="ro-note">{use("lock", size=14)}{e(tx("Read-only: only account admins can change this."))}</p>'


# --- lists: the table, its pair, tabs, chips, the toolbar's GET controls, the pager (S2, Task 6) ---------------------

def pair(written: int, held: int) -> str:
    """A review's written / held pair (`proto/index.html`'s `pair`): the two figures for a wide row, the same two in
    words for a narrow one (`.sh-words`), and one sentence for a screen reader — the two drawn ones are hidden from it."""
    w, h = fmt.number(written), fmt.number(held)
    return (f'<span class="sh" aria-hidden="true"><b>{e(w)}</b><span class="sep">/</span><span class="held">{e(h)}'
            f'</span></span><span class="sh-words" aria-hidden="true">{e(tx("{w} written · {h} held", w=w, h=h))}'
            f'</span><span class="sr">{e(tx("{w} written, {h} held", w=w, h=h))}</span>')


#: A column's width as the prototype's colgroups write it → the class that sets it (`ui.css`, this block). A CLASS AND
#: NEVER `style=`: the only inline styles are the chart's and the two-up grid's (Global Constraints, Look). A width the
#: sheet has no rule for is a `KeyError`, so no table asks for a width nothing sets.
COL_WIDTHS: dict[str, str] = {"88px": "w-88", "96px": "w-96", "120px": "w-120", "124px": "w-124", "128px": "w-128",
                              "132px": "w-132", "136px": "w-136", "144px": "w-144", "152px": "w-152", "168px": "w-168",
                              "14%": "w-14p", "16%": "w-16p", "24%": "w-24p", "28%": "w-28p", "30%": "w-30p", "35%": "w-35p",
                              "72px": "w-72", "104px": "w-104", "112px": "w-112", "116px": "w-116", "18%": "w-18p",
                              # S5 (Task 3): Kârlılık's Ürüne göre table (12 / 34 / 9 / 11 / 11 / 9 / 14 %) and Geri bildirim's feed.
                              "9%": "w-9p", "11%": "w-11p", "12%": "w-12p", "34%": "w-34p", "80px": "w-80", "232px": "w-232",
                              # S5 (Task 16): the widest verdict pill and state pill of tr, de and fr, measured in the browser.
                              "176px": "w-176", "252px": "w-252", "13%": "w-13p",
                              # The design of 2026-11-14: Bulgular's outcome column, as wide as its widest tag
                              # ("Birleşmeden düzeltildi") and its cell's padding, measured in the frames.
                              "200px": "w-200"}


#: A sorted head's `aria-sort` word for the state a page passes (`""` is a column that can be sorted and is not).
_SORT_STATES = {"asc": "ascending", "desc": "descending", "": "none"}


def head_cell(label: str, cls: str = "", *, sort: Optional[tuple[str, str]] = None,
              info: Optional[tuple[str, str]] = None, sr: str = "") -> str:
    """One `<th>` of a table's head: its class as given, its label heard and not seen when the class says `sr-label`.

    `sort = (href, state)` draws the label as a link (`a.th-sort`, which the page's own rules may also address as
    `.trf-sort`) with a chevron after it, and the cell says `aria-sort` — `state` is `"asc"`, `"desc"` or `""` (sortable,
    not sorted), anything else a `ValueError`. The link IS the sort, so it works with no script; a page that sorts in the
    browser flips `aria-sort`, which the sheet reads. `info = (tip, name)` draws an (i) beside the label — beside the
    link and never inside it, a button cannot sit in a link. `sr` is words a screen reader hears after the label and nobody
    sees ("X · LinkedIn" + "shares"), inside the link when there is one. A cell asking for none of these is what the table's
    head always drew."""
    if sort is not None and sort[1] not in _SORT_STATES:
        raise ValueError(sort)
    text = f'<span class="sr">{e(label)}</span>' if "sr-label" in cls.split() else e(label)
    if sr:
        text += f'<span class="sr"> {e(sr)}</span>'
    if sort is not None:
        text = f'<a class="th-sort trf-sort" href="{e(sort[0])}">{text}{use("chevron-down", size=14)}</a>'
    if info is not None:
        text = f'<span class="th-i">{text} {_info(*info, size=14)}</span>'
    attrs = f' class="{e(cls)}"' if cls else ""
    if sort is not None:
        attrs += f' aria-sort="{_SORT_STATES[sort[1]]}"'
    return f'<th scope="col"{attrs}>{text}</th>'


def _col(width: str) -> str:
    """One `<col>`: a `COL_WIDTHS` key (a `KeyError` for one the sheet has no rule for), then any further classes after a
    space (`"128px trf-wide"`; `" trf-wide"` is no width and one class), or `""` for the column that takes the rest."""
    key, _sep, more = width.partition(" ")
    named = " ".join(c for c in ((COL_WIDTHS[key] if key else ""), more.strip()) if c)
    return f'<col class="{e(named)}">' if named else "<col>"


def empty_row(columns: int, content: str) -> str:
    """The one row of a table that holds no data: `content` (a `kit.empty`) across all `columns`. `table` draws it for no
    row; a page whose table keeps another row beside it (a row of a different kind) draws it itself, through here."""
    return f'<tr class="tbl-empty"><td colspan="{columns}">{content}</td></tr>'


def table(head: list[Any], rows: list[str], *, caption: str, cols: list[str], empty: str = "",
          table_class: str = "", attrs: Optional[Mapping[str, str]] = None) -> str:
    """COMPONENTS §7 "Table": a caption for a screen reader, the colgroup (`cols`: a `COL_WIDTHS` key, optionally followed
    by a class, or `""` for the column that takes the rest), a header of `(label, cls)` — `num` right-aligns a figure,
    `narrow-hide` leaves the narrow rows, `sr-label` draws its label as `<span class="sr">` (a column of controls whose
    head is heard and not seen) — or of a cell `head_cell` already drew (a sort link, an (i)), and `rows`, markup the caller
    built. With no row it draws `empty` (a `kit.empty`) as the one
    `tbl-empty` row. The card around it is the caller's (`card(…, kind="tbl")`), with the pager its last child.
    `table_class` is one more class on the table, for a page's own rules over it; `attrs` are attributes written on its tag
    after the class (a page's own `data-*`), name and value escaped."""
    colgroup = "".join(_col(w) for w in cols)
    th = "".join(cell if isinstance(cell, str) else head_cell(*cell) for cell in head)
    body = "".join(rows) or (empty_row(len(head), empty) if empty else "")
    named = f"tbl {e(table_class)}" if table_class else "tbl"
    extra = "".join(f' {e(name)}="{e(value)}"' for name, value in (attrs or {}).items())
    return (f'<table class="{named}"{extra}><caption class="sr">{e(caption)}</caption><colgroup>{colgroup}</colgroup>'
            f'<thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>')


def _counted(label: str, count: Optional[int]) -> str:
    """A label and, beside it, its muted count (`<span class="n">`): a count is text, never a pill (COMPONENTS §6)."""
    return e(label) + (f' <span class="n">{e(fmt.number(count))}</span>' if count is not None else "")


def tabs(items: list[tuple[str, str, bool, Optional[int]]], *, label: str) -> str:
    """COMPONENTS §6 "Tabs row", route tabs: each `(label, href, current, count)` is a link — every view its own
    address (spec §4.4) — and the current one is `aria-current="page"`."""
    links = "".join(f'<a href="{e(href)}"' + (' aria-current="page"' if on else "") + f">{_counted(text, count)}</a>"
                    for text, href, on, count in items)
    return f'<nav class="tabs" aria-label="{e(label)}">{links}</nav>'


def chips(items: list[tuple[str, str, bool, Optional[int]]], *, label: str) -> str:
    """COMPONENTS §7 "Filter chips": each `(label, href, lit, count)` is a link that selects its filter, the lit one
    `aria-current="true"`; the counts are the real counts under the page's other filters."""
    links = "".join(f'<a class="fchip" href="{e(href)}"' + (' aria-current="true"' if on else "")
                    + f">{_counted(text, count)}</a>" for text, href, on, count in items)
    return f'<div class="chips" role="group" aria-label="{e(label)}">{links}</div>'


def seg_links(items: list[tuple[str, str, bool]], *, label: str) -> str:
    """A segmented control of LINKS (COMPONENTS §7 "Segmented control"): each `(label, href, lit)` an address — a view
    of the page, not a setting — the lit one `aria-current="true"`; the group named by `label`."""
    links = "".join(f'<a href="{e(href)}"' + (' aria-current="true"' if on else "") + f">{e(text)}</a>"
                    for text, href, on in items)
    return f'<div class="seg" role="group" aria-label="{e(label)}">{links}</div>'


def period(href_of: Callable[[int], str], days: int) -> str:
    """The period control of a title row (COMPONENTS §7 "Segmented control"): `metrics.WINDOWS` as links, the window
    the page reads lit (`aria-current="true"`)."""
    return seg_links([(tx("{n} days", n=fmt.number(n)), href_of(n), n == days) for n in WINDOWS], label=tx("Period"))


#: Submits a toolbar's select the moment it changes, and takes away the "Göster" button the form shows without a
#: script. A MODULE CONSTANT, so a later CSP can hash it. It acts on the one form written right before it (`select_get`
#: writes them in that order), so two selects on a page are two forms, each wired once.
SUBMIT_ON_CHANGE = ("(function(){var s=document.currentScript,f=s&&s.previousElementSibling;"
                    "if(!f||f.tagName!=='FORM')return;var b=f.querySelector('[data-show]');if(b)b.remove();"
                    "f.querySelectorAll('select').forEach(function(c){c.addEventListener('change',"
                    "function(){f.submit();});});})();")


def _kept(keep: dict[str, str]) -> str:
    """The page's other filters as hidden fields, so a GET form changes its own and keeps the rest."""
    return "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in keep.items())


def select_get(name: str, options: list[tuple[str, str]], current: str, *, label: str, keep: dict[str, str]) -> str:
    """A toolbar select (COMPONENTS §7 "Filter chips and a toolbar") as its own GET form: `options` are
    `(value, label)`, `current` is selected, `keep` the page's other filters. Without a script it shows "Göster"."""
    opts = "".join(f'<option value="{e(v)}"' + (" selected" if v == current else "") + f">{e(text)}</option>"
                   for v, text in options)
    return (f'<form method="get" class="tb-form">{_kept(keep)}<span class="select-wrap"><select class="select" '
            f'name="{e(name)}" aria-label="{e(label)}">{opts}</select>{use("chevron-down", size=16)}</span>'
            f'<button type="submit" class="btn btn-secondary btn-sm" data-show>{e(tx("Show"))}</button></form>'
            f"<script>{SUBMIT_ON_CHANGE}</script>")


def search_get(name: str, value: str, *, placeholder: str, label: str, keep: dict[str, str]) -> str:
    """A toolbar search as its own GET form (`role="search"`): Enter submits it, with or without a script."""
    return (f'<form method="get" class="tb-search-form" role="search">{_kept(keep)}<input class="input tb-search" '
            f'type="search" name="{e(name)}" value="{e(value)}" placeholder="{e(placeholder)}" aria-label="{e(label)}" '
            f'autocomplete="off"></form>')


def _turn(href: Optional[str], icon: str, name: str) -> str:
    """One side of the pager: a link, or — on the first or the last page — the same control with no address. `icon` is
    the drawn icon (markup), named at the call so the sprite's test sees which."""
    where = f'href="{e(href)}"' if href is not None else 'aria-disabled="true"'
    return f'<a class="ib" {where} aria-label="{e(name)}" data-tip="{e(name)}">{icon}</a>'


#: A list's page: this many rows under a numbered pager, "1–{PAGE_ROWS} / {total}" (spec §4.4). ONE CONSTANT FOR BOTH PANELS'
#: PAGERS — İncelemeler's (`console.PAGE`) and every operator list's read it, so the two cannot page by different counts.
PAGE_ROWS = 25


def pager(first: int, last: int, total: int, *, prev: Optional[str], next: Optional[str]) -> str:
    """COMPONENTS §7 "Pagination", the numbered pager of a table with a known total: the range and the total in the
    reader's digits ("1–25 / 1.284", `aria-live`; a `div`, which today's `.pager > span` box does not reach), then
    Önceki and Sonraki — a side with nowhere to go is
    `aria-disabled` and has no address. The last child of its table card."""
    span = f"{fmt.number(first)}–{fmt.number(last)} / {fmt.number(total)}"
    return (f'<div class="pager"><div class="pager-range" aria-live="polite">{e(span)}</div><div class="pager-btns">'
            f'{_turn(prev, use("chevron-left", size=16), tx("Previous page"))}'
            f'{_turn(next, use("chevron-right", size=16), tx("Next page"))}'
            f"</div></div>")


#: A row that carries `data-href` opens it on a click anywhere in the row (`proto/index.html`'s `rowLinks`), except
#: on a control inside it, which keeps its own click — and on an element with a tooltip (`data-tip`: the row's exact
#: charge), where a tap shows the tip instead of leaving the page. A MODULE CONSTANT, so a later CSP can hash it. It wires the
#: `.page` it is drawn in; without a script the row's PR cell is the same link, so nothing is lost.
ROW_LINKS = ("(function(){var s=document.currentScript,p=s&&s.closest('.page');if(!p)return;"
             "p.addEventListener('click',function(ev){if(ev.target.closest('a,button,input,select,textarea,label,[data-tip]'))return;"
             "var tr=ev.target.closest('tr[data-href]');if(tr&&p.contains(tr))window.location.href=tr.getAttribute('data-href');"
             "});})();")


def row_links() -> str:
    """`ROW_LINKS` as the one script a page of linked rows draws, once, inside its `page()`."""
    return f"<script>{ROW_LINKS}</script>"


def seg_radios(name: str, options: list[tuple[str, str]], current: str, *, label_id: str, disabled: bool,
               locked: tuple = ()) -> str:
    """A wide segmented control (`proto/index.html`'s `.seg.wide`) as RADIOS, so it works without a script: each
    `(value, label)` a `<label>` around its `<input type="radio">`, `current` checked, every one `disabled` for a reader
    who cannot change it, and the values in `locked` disabled for everyone — a stored choice the page shows and cannot
    offer again, which a disabled radio keeps out of the form. The group is named by the element `label_id` names."""
    radios = "".join(f'<label><input type="radio" name="{e(name)}" value="{e(value)}"'
                     + (" checked" if value == current else "") + (" disabled" if disabled or value in locked else "")
                     + f'><span>{e(text)}</span></label>' for value, text in options)
    return f'<div class="seg wide" role="radiogroup" aria-labelledby="{e(label_id)}">{radios}</div>'


#: Saves a `form[data-instant]` of the `.page` it is drawn in on its own: the form's Save button (`[data-save]`) goes,
#: and the form is submitted 600 ms after the last `change` — the arrow keys move a radio and fire one each, and the
#: prototype's own debounce is 600 ms (spec §3.1, instant-save). Without a script the Save button stays and submits.
#: A MODULE CONSTANT, so a later CSP can hash it.
INSTANT_SCRIPT = ("(function(){var s=document.currentScript,p=s&&s.closest('.page');if(!p)return;"
                  "p.querySelectorAll('form[data-instant]').forEach(function(f){if(f.dataset.wired)return;"
                  "f.dataset.wired='1';var b=f.querySelector('[data-save]');if(b)b.remove();var t;"
                  "f.addEventListener('change',function(){clearTimeout(t);t=setTimeout(function(){f.submit();},600);});"
                  "});})();")


def more(href: Optional[str], *, label: str) -> str:
    """The one "Daha fazla göster" row of a long list (COMPONENTS §7 "Pagination"), a link to the next batch; nothing
    once everything is shown."""
    return f'<div class="more"><a class="btn btn-ghost" href="{e(href)}">{e(label)}</a></div>' if href else ""


# --- list rows, for the operator's pages (S4, Task 1) ------------------------------------------------------------------

def lrow(title_html: str, *, sub: str = "", sub_html: str = "", href: Optional[str] = None, lead: str = "",
         meta: str = "", fig: str = "", wrap: bool = False) -> str:
    """COMPONENTS §7 "List row": an `<a class="lrow">` when the row opens something (`href`) and a `<div>` when it does not
    — a link cannot hold a button, so a row with an action is the prototype's `lrow-act`, not this. `title_html` is the
    title as markup (a `<b>` figure may lead it); `sub` is the muted line under it, text; `lead` is markup before the
    title (a `dot`); `meta` is markup at the right (a pill, a `go`); `fig` is a right-aligned figure, text. `wrap` lets the
    title and its line take a second line (`.multiline` — NOT `.wrap`, a class today's sheet gives the page column).
    `sub_html` is the muted line as MARKUP the caller built (an account's link beside a count, İşlem geçmişi's meta line);
    a row has one muted line, so passing both it and `sub` is a `ValueError`."""
    if sub and sub_html:
        raise ValueError("a list row has one muted line: pass sub or sub_html, not both")
    multiline = " multiline" if wrap else ""
    said = f'<span class="lrow-sub{multiline}">{sub_html or e(sub)}</span>' if sub or sub_html else ""
    figure = f'<span class="lrow-fig">{e(fig)}</span>' if fig else ""
    right = f'<div class="lrow-meta">{meta}{figure}</div>' if meta or figure else ""
    inner = (f'{lead}<div class="lrow-main"><span class="lrow-title{multiline}">{title_html}</span>{said}</div>{right}')
    if href is None:
        return f'<div class="lrow">{inner}</div>'
    return f'<a class="lrow" href="{e(href)}">{inner}</a>'


def go(label: str) -> str:
    """A row's way on (`proto/index.html:646-647`): the words and an arrow, in a span (the row is the link). Under 560px of
    content the words hide and the arrow stays."""
    return f'<span class="link lrow-go"><span class="go-txt">{e(label)}</span>{use("arrow-right", size=14)}</span>'


def group_head(label: str, count: Optional[int] = None, *, limit: Optional[int] = None) -> str:
    """A list's date-group header (`.lgroup`): its label and, beside it, its muted count — a count is text, as a tab's is.
    `limit` is how many rows the list was asked for at most: a count that reached it may not be all there is, so it reads
    "the first {n}" (Kayıt arama's groups, S4 Task 9's review), never a total."""
    if count is not None and limit is not None and count >= limit:
        return f'<div class="lgroup">{e(label)} <span class="n">{e(tx("the first {n}", n=fmt.number(count)))}</span></div>'
    return f'<div class="lgroup">{_counted(label, count)}</div>'


def cell_sub(text: str) -> str:
    """A table cell's muted second line (13/18, `--ink-3`): a delivery's id under its pull request, a reason under a state.
    It breaks anywhere, so an identifier never widens its column."""
    return f'<span class="cell-sub">{e(text)}</span>'


def where(file: Optional[str], line: Any, end: Any = None) -> str:
    """A finding's place as text, the ONE HOME of the rule every page that names one reads: `path:line`, `path:line–end` for a
    span, the path alone for a finding on a file, `—` where no path is recorded. No `None:None` is ever printed."""
    spot = (f"{int(line)}" + (f"–{int(end)}" if end and int(end) != int(line) else "")) if line else ""
    return f"{file or '—'}" + (f":{spot}" if spot else "")


def retry_button(label: str, *, name: str = "") -> str:
    """A table row's retry (`proto/pages/operasyon-kuyruk.js`): a small secondary submit with the refresh mark, in the
    `.row-act` span the table lets overflow. A submit, because on the server it is a form's button. `name` is its
    accessible name when the label alone does not say what it acts on (Müşteriler's "Yeniden başlat", which names the
    account); `""` leaves the label as the name."""
    named = f' aria-label="{e(name)}"' if name else ""
    return (f'<span class="row-act"><button type="submit" class="btn btn-secondary btn-sm"{named}>'
            f'{use("refresh-cw", size=14)}{e(label)}</button></span>')


# --- forms: settings rows, fields, switches, choice cards, the dialog, the form's foot (S3, Task 1) ------------------
#
# EVERY CONTROL IS THE NATIVE ELEMENT, AND A FORM SUBMITS WITHOUT A SCRIPT (Global Constraints, Scripts): a switch is a
# checkbox, a choice card a radio, a dialog a `<dialog>` that its address opens (`#id:target`), a form's foot two real
# buttons. The three scripts below only add what a script can: a modal dialog, a foot that waits for a change, a
# select that navigates on its own.

def frows(rows: list[str]) -> str:
    """COMPONENTS §7 "Settings rows": the rows of one card, hairlines between them (`rows` is `frow` markup)."""
    return '<div class="frows">' + "".join(rows) + "</div>"


def frow(label: str, control: str, *, help: str = "", label_for: str = "", label_id: str = "", lead: str = "") -> str:
    """One settings row: its label and its muted help on the left, its control (markup) on the right.

    THE LABEL IS TIED TO WHAT IT NAMES: `label_for` makes it the `<label for>` of one control; `label_id` makes it the
    `<span id>` a group's `aria-labelledby` names (a segmented control, a switch's row). The help, when the label names
    a control, carries `{label_for}-help`, the id a control's `describedby` can point at.

    `lead` IS A FIRST LINE OF HELP THAT IS MARKUP, drawn above `help` in its own muted line: a fact with a time or a name in it,
    already escaped by whoever built it (the operator's Durum row: who set the standing and when, then the note on which door
    names whom). It is `help`'s row and not a second one, so the row has one definition."""
    if label_for:
        named = f'<label class="frow-label" for="{e(label_for)}">{e(label)}</label>'
    else:
        ident = f' id="{e(label_id)}"' if label_id else ""
        named = f'<span class="frow-label"{ident}>{e(label)}</span>'
    led = f'<span class="field-help">{lead}</span>' if lead else ""
    helped = ""
    if help:
        ident = f' id="{e(label_for)}-help"' if label_for else ""
        helped = f'<span class="field-help"{ident}>{e(help)}</span>'
    return (f'<div class="frow"><div class="frow-text">{named}{led}{helped}</div>'
            f'<div class="frow-ctl">{control}</div></div>')


#: The first control of a field's markup that a person fills in — not a hidden field before it.
_CONTROL = re.compile(r'<(input|select|textarea)\b(?![^>]*type="hidden")([^>]*)>')


def field(control: str, *, error: str = "") -> str:
    """A control and, when `error`, the line under it that says what is wrong (COMPONENTS §7 "Field"): the control is
    marked `aria-invalid="true"` and described by the line, whose id is the control's own id plus `-error`."""
    if not error:
        return f'<div class="field">{control}</div>'
    found = _CONTROL.search(control)
    ident = re.search(r'\bid="([^"]+)"', found.group(2)) if found else None
    err_id = f"{ident.group(1)}-error" if ident else ""
    if found is not None:
        attrs = found.group(2)
        said = re.search(r'\baria-describedby="([^"]*)"', attrs)
        if err_id and said:
            attrs = attrs.replace(said.group(0), f'aria-describedby="{said.group(1)} {err_id}"')
        elif err_id:
            attrs += f' aria-describedby="{err_id}"'
        marked = f'<{found.group(1)}{attrs} aria-invalid="true">'
        control = control[:found.start()] + marked + control[found.end():]
    named = f' id="{err_id}"' if err_id else ""
    return (f'<div class="field">{control}<span class="field-error"{named}>{use("circle-x", size=14)}{e(error)}'
            f"</span></div>")


def input(name: str, value: str, *, id: str, placeholder: str = "", inputmode: str = "",
          disabled: bool = False, describedby: str = "", affix: str = "", autofocus: bool = False,
          maxlength: int = 0, spellcheck: bool = True, secret: bool = False, label: str = "") -> str:
    """A text field (COMPONENTS §7 "Input"): its `name`, the `value` drawn, its `id` (a label's `for`). `inputmode`
    brings a phone's number pad; `affix` is the muted mark inside its left edge (the top-up's `$`), which a screen
    reader does not hear — the label says what the field holds. `autofocus` is for a field INSIDE A DIALOG that a modal
    opening should land on (`dialog`): on a page it would take the focus at load. `maxlength` is how much its writer keeps
    of what is typed (Kredi ekle's note), so the field stops where the writer would cut; 0 draws none. `spellcheck=False`
    is for a field that holds a name the browser has no business underlining (the stop dialog's account name).

    `secret` IS A FIELD WHOSE VALUE IS NEVER SHOWN (Ayarlar's Anthropic key, 2026-11-25): `type="password"`, so what is pasted
    is dots on the screen and in a screenshot, and no spellcheck, which on some browsers sends the text to a server to check.
    The same `.input` class and the same look; its caller draws it empty, always.

    `label` NAMES THE FIELD WHERE NO `<label for>` DOES (`aria-label`), as `select`'s does: a field in a table cell, whose
    column head a screen reader does not read as its name (Depolar's branches to skip)."""
    extra = (f' placeholder="{e(placeholder)}"' if placeholder else "") + (
        f' inputmode="{e(inputmode)}"' if inputmode else "") + (
        f' aria-describedby="{e(describedby)}"' if describedby else "") + (" disabled" if disabled else "") + (
        " autofocus" if autofocus else "") + (f' maxlength="{int(maxlength)}"' if maxlength else "") + (
        "" if spellcheck and not secret else ' spellcheck="false"') + (f' aria-label="{e(label)}"' if label else "")
    kind = "password" if secret else "text"
    box = (f'<input class="input" type="{kind}" name="{e(name)}" id="{e(id)}" value="{e(value)}"{extra} '
           f'autocomplete="off">')
    return f'<span class="affix"><span aria-hidden="true">{e(affix)}</span>{box}</span>' if affix else box


def select(name: str, options: list[tuple[str, str]], current: str, *, id: str, disabled: bool = False,
           label: str = "", navigate: Optional[dict[str, str]] = None, describedby: str = "", langs: bool = False) -> str:
    """A select in its wrap with the chevron (COMPONENTS §7 "Select"): `options` are `(value, label)`, `current`
    selected. `label` names it when no `<label for>` does. `navigate` maps a value to an address: the select is then
    `data-navigate` and each option carries its `data-href`, which `LANG_SCRIPT` follows on a change — the page that
    draws one also draws the same addresses as links, for a reader without a script. `describedby` is the id of the
    help that describes it (`frow`'s `{label_for}-help`); `langs` says each option IS a language whose value is its code,
    so each carries `lang` and a screen reader speaks "Deutsch" in German (the prototype's Panel dili)."""
    goes = navigate or {}
    opts = "".join(f'<option value="{e(v)}"' + (f' lang="{e(v)}"' if langs else "")
                   + (f' data-href="{e(goes[v])}"' if v in goes else "")
                   + (" selected" if v == current else "") + f">{e(text)}</option>" for v, text in options)
    named = f' aria-label="{e(label)}"' if label else ""
    described = f' aria-describedby="{e(describedby)}"' if describedby else ""
    nav = " data-navigate" if navigate else ""
    return (f'<span class="select-wrap"><select class="select" name="{e(name)}" id="{e(id)}"{named}{described}{nav}'
            + (" disabled" if disabled else "") + f">{opts}</select>{use('chevron-down', size=16)}</span>")


def switch(name: str, on: bool, *, label: str, disabled: bool = False, values: tuple[str, str] = ("true", "false")) -> str:
    """COMPONENTS §7 "Toggle switch" as a CHECKBOX (`role="switch"`), so it posts with its form and needs no script.

    AN UNCHECKED BOX POSTS NOTHING, so a hidden `{name}=<off>` goes before it: switched off posts the off value, switched
    on posts the off value then the on one, and THE WRITER READS THE LAST — `panel._fields` is `dict(parse_qsl(body))`, in
    which a repeated name keeps its last value. `values` is `(on, off)`: `("true", "false")` for a flag, and a choice's own words where the
    switch is one of two of them (a repository's `("automatic", "manual")`). A disabled switch disables both — a hidden
    field left enabled would post "off" for a switch a member sees on."""
    on_value, off_value = values
    off = " disabled" if disabled else ""
    return (f'<input type="hidden" name="{e(name)}" value="{e(off_value)}"{off}>'
            f'<input type="checkbox" role="switch" class="switch" name="{e(name)}" value="{e(on_value)}"'
            + (" checked" if on else "") + off + f' aria-label="{e(label)}">')


def choices(name: str, options: list[tuple[str, str, str]], current: str, *, legend: str, two: bool = False,
            focus: bool = False, opens: Optional[dict[str, str]] = None, disabled: bool = False,
            locked: tuple = ()) -> str:
    """COMPONENTS §7 "Choice cards": radios drawn as cards in one `<fieldset>`, each `(value, title, small)` — the
    small line left out when it is empty — `current` checked. `legend` names the group for a screen reader; `two` lays
    the cards in two columns (the top-up's four amounts, the prototype's `.choices.c2` — named `two` here, because today's sheet already has an unscoped `.c2`: the chart palette's second series, a blue ground).

    `focus` PUTS `autofocus` ON THE CHECKED CARD, for a group inside a dialog: `showModal()` focuses the first focusable
    control, which is the first card, and the prototype's dialog opens on the one that is chosen (`$50`). On a page it
    would take the focus at load, so it is asked for. `opens` maps a card's value to the `id` of a field that choosing the
    card by pointer focuses (`DIALOG_SCRIPT`; the top-up's "Başka tutar" opens its amount field).

    `disabled` AND `locked` ARE `seg_radios`' (Ayarlar's product, the design of 2026-11-14): every card disabled for a reader
    who cannot change it, and the values in `locked` disabled for everyone — a stored choice the page shows and cannot offer
    again, which a disabled radio keeps out of the form. Neither given, the cards are what they always were."""
    goes = opens or {}
    cards = "".join(f'<label class="choice"><input type="radio" name="{e(name)}" value="{e(v)}"'
                    + (" checked" if v == current else "") + (" disabled" if disabled or v in locked else "")
                    + (" autofocus" if focus and v == current else "")
                    + (f' data-opens="{e(goes[v])}"' if v in goes else "") + f"><b>{e(title)}</b>"
                    + (f"<small>{e(small)}</small>" if small else "") + "</label>" for v, title, small in options)
    return f'<fieldset class="choices{" two" if two else ""}"><legend class="sr">{e(legend)}</legend>{cards}</fieldset>'


#: Makes the `<dialog>` written right before it modal: a link to its address (`a[href="#id"]`) opens it with
#: `showModal()` instead of going there, a `[data-close]` inside it (Vazgeç) or a click on its backdrop closes it, and
#: Escape is the browser's. Closed, focus goes back to the link that opened it. A page opened AT the dialog's address
#: (a refused amount comes back to `…#topup`) opens it modal and takes the address off; and it marks the dialog
#: `data-js`, which stands down the `:target` rule that shows it without a script, so a dialog closed while the address
#: still names it is not drawn on.
#:
#: CHOOSING A CARD BY POINTER FOCUSES ITS FIELD: a radio with `data-opens="<id>"` (`choices(opens=)`) focuses that field when
#: it is picked by a pointer — as the prototype's dialog does for "Başka tutar" — and never when it is reached by an arrow
#: key, so the keyboard stays in the group (a keydown clears the pointer's mark).
#:
#: A CLOSED DIALOG FORGETS ITS REFUSAL: its `.field-error` lines go, with the `aria-invalid` and the `aria-describedby`
#: token that named them, and the query keys in `data-forget` (a refusal comes back as `?done=…&custom=…`) leave the
#: address by `history.replaceState`, without a reload — so a dialog closed with Escape and opened again does not say
#: what it said before, and neither does a reload. A MODULE CONSTANT, so a later CSP can hash it.
DIALOG_SCRIPT = (
    "(function(){var s=document.currentScript,d=s&&s.previousElementSibling;"
    "if(!d||d.tagName!=='DIALOG'||typeof d.showModal!=='function')return;d.setAttribute('data-js','');"
    "var id=d.id,from=null,down=null,pointer=false;"
    "function open(a){from=a||null;if(location.hash==='#'+id)history.replaceState(null,'',location.pathname+location.search);"
    "if(!d.open)d.showModal();}"
    "function forget(){d.querySelectorAll('.field-error').forEach(function(m){var n=m.id;m.remove();"
    "if(!n)return;d.querySelectorAll('[aria-describedby]').forEach(function(c){var t=c.getAttribute('aria-describedby')"
    ".split(' ').filter(function(x){return x&&x!==n;});"
    "if(t.length)c.setAttribute('aria-describedby',t.join(' '));else c.removeAttribute('aria-describedby');});});"
    "d.querySelectorAll('[aria-invalid]').forEach(function(c){c.removeAttribute('aria-invalid');});"
    "var keys=(d.getAttribute('data-forget')||'').split(' ').filter(Boolean);if(!keys.length)return;"
    "var q=new URLSearchParams(location.search),had=false;"
    "keys.forEach(function(k){if(q.has(k)){q.delete(k);had=true;}});"
    "if(had){var r=q.toString();history.replaceState(null,'',location.pathname+(r?'?'+r:'')+location.hash);}}"
    "document.addEventListener('click',function(ev){var a=ev.target.closest&&ev.target.closest('a[href=\"#'+id+'\"]');"
    "if(a){ev.preventDefault();open(a);return;}"
    "var c=ev.target.closest&&ev.target.closest('[data-close]');if(c&&d.contains(c)){ev.preventDefault();d.close();}});"
    "d.addEventListener('pointerdown',function(ev){down=ev.target;"
    "pointer=!!(ev.target.closest&&ev.target.closest('.choice'));});"
    "d.addEventListener('keydown',function(){pointer=false;});"
    "d.addEventListener('change',function(ev){var r=ev.target,f=r.getAttribute&&r.getAttribute('data-opens'),"
    "t=f&&document.getElementById(f);if(t&&r.checked&&pointer)t.focus();pointer=false;});"
    "d.addEventListener('click',function(ev){if(ev.target===d&&down===d)d.close();});"
    "d.addEventListener('close',function(){forget();if(from&&from.focus)from.focus();from=null;});"
    "if(location.hash==='#'+id)open(null);})();")


def dialog(id: str, title: str, body: str, *, foot: str, forget: tuple[str, ...] = ()) -> str:
    """COMPONENTS §7 "Dialog": a native `<dialog>` inside the page, named by its own `<h2>`. `body` is markup — a form
    goes there, and `foot`'s buttons reach it by their `form` attribute; `foot` is Vazgeç (a `data-close` link to
    `#`, which without a script clears the address and so the `:target` that shows the dialog) and the one primary.

    IT OPENS BY ITS ADDRESS: `#{id}:target` draws it over the page with no script (`ui.css`), and `DIALOG_SCRIPT`
    makes the same link open it modal, with its backdrop and focus kept inside. `forget` names the query keys a refusal
    comes back with, which closing the dialog takes out of the address."""
    footer = f'<div class="dlg-foot">{foot}</div>' if foot else ""
    gone = f' data-forget="{e(" ".join(forget))}"' if forget else ""
    return (f'<dialog class="dlg" id="{e(id)}"{gone} aria-labelledby="{e(id)}-title"><div class="dlg-in">'
            f'<h2 id="{e(id)}-title">{e(title)}</h2>{body}{footer}</div></dialog><script>{DIALOG_SCRIPT}</script>')


#: A button that names what it will do waits for that name: in the `.page` this is drawn in, every `button[data-confirm-name]`
#: is disabled until its form's `input[name="confirm"]` holds the button's name (both trimmed) — the stop dialog's "type the
#: account's name". The button reaches its form by the `form` attribute, as a dialog's foot does. WITHOUT A SCRIPT THE BUTTON
#: IS ENABLED AND THE ROUTE CHECKS (Global Constraints, Scripts): the script only saves a round trip. A button whose form
#: has no such field is left as it is. A MODULE CONSTANT, so a later CSP can hash it.
CONFIRM_NAME_SCRIPT = (
    "(function(){var s=document.currentScript,p=s&&s.closest('.page');if(!p)return;"
    "p.querySelectorAll('button[data-confirm-name]').forEach(function(b){if(b.dataset.wired)return;"
    "var f=b.form,i=f&&f.querySelector('input[name=\"confirm\"]');if(!i)return;b.dataset.wired='1';"
    "var want=(b.getAttribute('data-confirm-name')||'').trim();"
    "function sync(){b.disabled=i.value.trim()!==want;}"
    "i.addEventListener('input',sync);i.addEventListener('change',sync);"
    "f.addEventListener('reset',function(){setTimeout(sync,0);});sync();});})();")


#: Hides the form foot written right before it until a field of its form differs from what the page drew, and shows it
#: again when one does — a change typed, picked or reset back. Without a script the foot stays: every form saves with
#: no script. A MODULE CONSTANT, so a later CSP can hash it.
DIRTY_SCRIPT = (
    "(function(){var s=document.currentScript,ft=s&&s.previousElementSibling,f=ft&&ft.closest('form');"
    "if(!f||!ft.classList.contains('form-foot'))return;"
    "function now(){var o=[];new FormData(f).forEach(function(v,k){o.push(k+'='+v);});return o.join('&');}"
    "var was=now();function check(){ft.hidden=now()===was;}"
    "f.addEventListener('input',check);f.addEventListener('change',check);"
    "f.addEventListener('reset',function(){setTimeout(check,0);});check();})();")


def form_foot(save: str, *, cancel: str = "") -> str:
    """A form's foot (COMPONENTS §7 "Settings rows"): Vazgeç — a reset, which puts back what the page drew — and the
    primary that saves, its label `save`. Inside the form it saves; `DIRTY_SCRIPT` hides it while nothing changed."""
    back = f'<button type="reset" class="btn btn-secondary">{e(cancel)}</button>' if cancel else ""
    return (f'<div class="form-foot">{back}<button type="submit" class="btn btn-primary">{e(save)}</button></div>'
            f"<script>{DIRTY_SCRIPT}</script>")


#: Goes to the address a `select[data-navigate]`'s chosen option carries (`data-href`), the moment it changes: the
#: panel language is a choice that is made by going somewhere. Every select of that kind on the page, wired once. A
#: MODULE CONSTANT, so a later CSP can hash it.
LANG_SCRIPT = (
    "(function(){document.querySelectorAll('select[data-navigate]').forEach(function(c){if(c.dataset.wired)return;"
    "c.dataset.wired='1';c.addEventListener('change',function(){var o=c.options[c.selectedIndex],"
    "h=o&&o.getAttribute('data-href');if(h)window.location.href=h;});});})();")


#: A finding's class → its pill's tone (COMPONENTS §7 "Pill"): critical red, warning amber, suggestion blue.
SEVERITY_TONE: dict[str, str] = {badges.BLOCKING: "crit", badges.MINOR: "warn", badges.SUGGESTION: "info"}


def class_word(word: str) -> str:
    """A class key's name, as its pill says it: Kritik · Uyarı · Öneri."""
    return {badges.BLOCKING: tx("Critical"), badges.MINOR: tx("Warning"), badges.SUGGESTION: tx("Suggestion")}[word]


def class_counts(blocking: Any, minor: Any, suggestion: Any) -> str:
    """"Kritik 2 · Uyarı 11 · Öneri 18" — a class left out when it has none (the prototype's category rows and its
    review's "Önerilen" line)."""
    return " · ".join(f"{class_word(w)} {fmt.number(n)}" for w, n in ((badges.BLOCKING, blocking),
                                                                        (badges.MINOR, minor),
                                                                        (badges.SUGGESTION, suggestion)) if int(n))


def severity_pill(severity: Any, *, sr: str = "", tip: str = "") -> str:
    """A finding's class as its pill, read from the STORED severity through `badges.severity_word` and worded as the
    class's name (`class_word`); a value nothing maps draws nothing. `sr` is the reason a screen reader hears after it
    — a held finding's (`hold_words.reason`). `tip` is a focusable tooltip on the pill — the operator's stored severity
    (premium panels S4, Task 14's review); the console passes none."""
    word = badges.severity_word(severity)
    if not word:
        return ""
    return pill(class_word(word), tone=SEVERITY_TONE[word], sr=sr, tip=tip, focusable=bool(tip))


#: A span of code in a finding's text, as the engine writes it: between two backticks, on one line.
_CODE = re.compile(r"`([^`\n]+)`")


def prose(text: Any) -> str:
    """A finding's text as markup: escaped, its `code` spans drawn as `<code>` (the prototype's finding text) — the
    text inside a span escaped like the rest, so a span can carry nothing but text. A lone backtick stays one."""
    return _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", e(text))


def finding(*, severity: Any, category: str, path: str, text: Optional[str], sr: str = "", act: str = "",
            extra: str = "", anchor: str = "", sub: str = "", severity_tip: str = "") -> str:
    """COMPONENTS §7 "Finding row": one muted line of its class, its category and its `file:line`; the finding's text
    in the language it was written in (`lang="en"`, when there is text, `prose`); `extra`, muted paragraphs the
    caller built; and its one action at the right (`act`, markup). `anchor` is the element's `id`, so a link can land
    on it. `sub` is a second muted line under the first (markup), drawn only when given — the operator's facts about the
    finding — and `severity_tip` a tooltip on its class's pill, the stored severity (premium panels S4, Task 14's review);
    the console draws neither."""
    ident = f' id="{e(anchor)}"' if anchor else ""
    line2 = f'<p class="finding-sub">{sub}</p>' if sub else ""
    said = f'<p class="finding-text" lang="en">{prose(text)}</p>' if text else ""
    more_ = f'<div class="finding-extra">{extra}</div>' if extra else ""
    acts = f'<div class="finding-act">{act}</div>' if act else ""
    return (f'<div class="finding"{ident}><div class="finding-meta">{severity_pill(severity, sr=sr, tip=severity_tip)}'
            f'<span>{e(category)}</span><span class="path">{e(path)}</span></div>{line2}{said}{more_}{acts}</div>')


# --- charts: bars by day, a bar list, a year of days (S3, Task 2; COMPONENTS §7 "List row", "Calendar heatmap", §8) ---
#
# DRAWN ON THE SERVER, MEASURED BY NOTHING: the prototype sizes each chart to its box with a script (`barChart`,
# `heatmap`); here the bars are an SVG in real pixels (no `viewBox`: a day's column is a nested `<svg>` in percent of the
# plot, so a bar's width can be CAPPED in pixels by the stylesheet, as the prototype caps it), the axis words HTML around
# it, and the calendar a grid that is SCALED to its card between a floor and a ceiling, its names HTML so they are not
# scaled with it. Geometry is plain numbers (`_geo`), never `fmt`: a comma decimal in a coordinate breaks the drawing.

def _geo(v: float) -> str:
    """A coordinate as SVG reads it: two places at most, plain digits. Geometry never goes through `fmt`."""
    return f"{max(float(v), 0.0):.2f}".rstrip("0").rstrip(".") or "0"


def shares(values: list[float]) -> list[int]:
    """Whole percentages that add up to 100, by largest remainder (`konsol-kullanim.js`' `shares`): each share's floor,
    then the points left go to the largest remainders, the earlier row first on a tie. Nothing at all is all zeros.

    EXACT ARITHMETIC (`Fraction`; a float is converted exactly): in floats two remainders that are equal on paper differ
    by noise, and the noise, not "earlier row first", then decided who got the point (`[18, 47, 52, 15, 38]`)."""
    exact = [Fraction(v) for v in values]
    total = sum(exact, Fraction(0))
    if total <= 0:
        return [0 for _ in values]
    raw = [v * 100 / total for v in exact]
    floors = [math.floor(r) for r in raw]
    for i in sorted(range(len(raw)), key=lambda i: (-(raw[i] - floors[i]), i))[:100 - sum(floors)]:
        floors[i] += 1
    return floors


def _top(peak: float, whole: bool) -> float:
    """The scale's top: the round number at or above `peak` (`proto/index.html`'s `niceMax` — 1, 2, 4, 6, 8, 10 times a
    power of ten), so its middle tick is round too. A count's top is at least 2, so its middle tick is a whole one."""
    if peak <= 0:
        return 2.0 if whole else 1.0
    power = 10 ** math.floor(math.log10(peak))
    step = next(m for m in (1, 2, 4, 6, 8, 10) if peak / power <= m)
    top = step * power
    return max(top, 2.0) if whole else top


def _places(step: float) -> int:
    """How many decimals a tick step needs to be read exactly (`proto/index.html`'s `scale`), at most three."""
    places = 0
    while places < 3 and abs(round(step * 10 ** places) - step * 10 ** places) > 1e-6:
        places += 1
    return places


#: A bar chart's plot is this tall in pixels (`ui.css`'s `.chart` row), and the drawing is in those pixels.
CHART_H = 166
#: A line chart's end labels have this much room beside the plot, in pixels, AT THE LEAST (a call; the prototype measures its
#: labels and the server cannot): a longer label widens its own chart's column (`_end_width`), so a language that says more
#: is not cut. In a narrow box the labels give way to a key row (`ui.css`, `@container lchart`).
END_W = 160
#: Where an end label starts in its column, in pixels: the dot that ends the line is at the column's left edge, the label
#: this far to its right.
_END_X = 12
#: How wide one character of an end label is, in pixels at its 12.5px size — an estimate that errs wide, because the server
#: cannot measure text: Turkish's "Model maliyeti bugün $0,60" draws a little under six pixels a character, the widest
#: letters a little over seven.
_END_CHAR_W = 6.6


def _end_width(labels: list[str]) -> int:
    """The end labels' column, in pixels: `END_W`, or — for a chart whose longest label would run past it, as the French
    and German ones do — the room that label needs by `_END_CHAR_W`, from where it starts (`_END_X`)."""
    longest = max((len(text) for text in labels), default=0)
    return max(END_W, math.ceil(_END_X + _END_CHAR_W * longest))


#: Shows the readout of a bar chart's day to a KEYBOARD (`kit.bar_chart`): the plot is one tab stop, the arrows move
#: from day to day, Home and End go to the first and the last, Escape and leaving it close the readout. The readout is
#: the page's own tooltip, placed over the day as `TIP_SCRIPT` places it, and said once in its live region. A pointer
#: needs none of this — every day's column carries its `data-tip`, which `TIP_SCRIPT` shows. A MODULE CONSTANT, so a
#: later CSP can hash it; it reads no storage and writes text, never markup.
CHART_SCRIPT = (
    "(function(){var s=document.currentScript,c=s&&s.previousElementSibling,p=c&&c.closest('.page');"
    "if(!c||!p||!c.classList.contains('chart'))return;var svg=c.querySelector('.ch-plot > svg'),hits=c.querySelectorAll('.ch-hit'),"
    "at=-1;if(!svg||!hits.length)return;"
    # THE TIP AND ITS LIVE REGION ARE ASKED OF THE PAGE WHEN A KEY IS PRESSED, NEVER WHILE THE PAGE IS BEING PARSED: this
    # script runs where it is written, which is before `kit.page` appends them, so a lookup here finds neither.
    "function tipOf(){return p.querySelector('.tip');}"
    "function place(el,tip){var r=el.getBoundingClientRect(),tw=tip.offsetWidth,th=tip.offsetHeight,vw=window.innerWidth,"
    "vh=window.innerHeight,x=r.left+r.width/2-tw/2,y=r.top-th-8;if(y<8)y=r.bottom+8;"
    "x=Math.max(8,Math.min(x,vw-tw-8));y=Math.max(8,Math.min(y,vh-th-8));tip.style.transform='none';"
    "var o=tip.getBoundingClientRect();tip.style.transform='translate('+Math.round(x-o.left)+'px,'+Math.round(y-o.top)+'px)';}"
    "function show(i){var tip=tipOf(),live=p.querySelector('.tip-live');if(!tip)return;"
    "if(at>=0)hits[at].classList.remove('on');at=Math.max(0,Math.min(i,hits.length-1));"
    "var h=hits[at],t=h.getAttribute('data-tip')||'';h.classList.add('on');tip.textContent=t;tip.hidden=false;"
    "tip.classList.add('show');place(h,tip);if(live)live.textContent=t;}"
    "function hide(){var tip=tipOf();if(at>=0)hits[at].classList.remove('on');at=-1;if(!tip)return;"
    "tip.classList.remove('show');tip.hidden=true;tip.textContent='';}"
    "svg.addEventListener('focus',function(){show(hits.length-1);});svg.addEventListener('blur',hide);"
    "svg.addEventListener('keydown',function(ev){var k=ev.key,i=at<0?hits.length-1:at;"
    "if(k==='ArrowLeft')i--;else if(k==='ArrowRight')i++;else if(k==='Home')i=0;else if(k==='End')i=hits.length-1;"
    "else if(k==='Escape'){hide();return;}else return;ev.preventDefault();show(i);});})();")


def _x_labels(n: int) -> dict[int, str]:
    """Which days the x axis names (`proto/index.html`'s `xLabelIdx`), and how: about eight, counted back from the newest
    so the last day is always named; every other one is named only on a wide column (`xw`); the last is set flush right
    and a named first day flush left, so neither runs past the plot."""
    every = max(1, math.ceil(n / 8))
    named: dict[int, str] = {}
    for k, i in enumerate(range(n - 1, -1, -every)):
        cls = ["xw"] if k % 2 else []
        if i == n - 1:
            cls.append("end")
        elif i == 0:
            cls.append("start")
        named[i] = " ".join(cls)
    return named


def _axis(labels: list[str]) -> str:
    """The x axis's spans, one a day: the ones `_x_labels` names carry their text (and `start`, `end`, `xw`), the rest are
    empty, so a name sits in its own day's column."""
    named = _x_labels(len(labels))
    return "".join(f'<span class="{named[i]}">{e(labels[i])}</span>' if named.get(i) else
                   (f"<span>{e(labels[i])}</span>" if i in named else "<span></span>") for i in range(len(labels)))


def bar_chart(values: list[float], labels: list[str], *, figure: Callable[[float], str], tips: list[str], label: str,
              height: int = CHART_H, tick: Optional[Callable[[float, int], str]] = None, value_name: str = "") -> str:
    """COMPONENTS §7 "Bar chart", the prototype's `barChart` drawn on the server: one bar a day, oldest first.

    THE PLOT IS ONE SVG IN REAL PIXELS (`height` of them, `CHART_H`, which `ui.css` gives its row), and EACH DAY IS A NESTED
    `<svg>` — its column, a share of the plot's width — holding its `.ch-hit` and its bar against a round top (`_top`).
    A bar's width is a share of its column (half for a short window, `few`: twelve days or fewer; 62% for a longer one), which
    the stylesheet CAPS in pixels as the prototype does (56 and 28): a stretched drawing could not, a week's bars would
    be 76px wide on a wide screen. A ZERO DAY DRAWS A ONE-PIXEL STUB, `ch-bar zero`, as the prototype does — a measured
    zero and not a gap — and keeps its column, its readout and its row in the table. Each day's `.ch-hit` carries the
    day's sentence (`tips`) as its `data-tip`, which `TIP_SCRIPT` shows to a pointer and `CHART_SCRIPT` to a keyboard.
    The ticks (`tick(value, places)`, or `figure`) and the day names (`labels`, about eight of them, `_x_labels`) are HTML
    around the drawing, so its text is never scaled. A visually hidden `<table>` of every day and its `figure` is the
    chart's text (§8 item 7), captioned by `label`; `value_name` heads its figures' column."""
    n = len(values)
    peak = max([float(v) for v in values] + [0.0])
    top = _top(peak, all(float(v).is_integer() for v in values))
    places = _places(top / 2)
    said = tick or (lambda v, _places: figure(v))
    ticks = "".join(f'<span class="ch-tick">{e(said(v, places))}</span>' for v in (top, top / 2, 0.0))
    few = n <= 12
    share = 50 if few else 62
    lines = "".join(f'<line class="{"ch-base" if y == height else "ch-grid"}" x1="0" x2="100%" y1="{_geo(y)}" '
                    f'y2="{_geo(y)}"/>' for y in (0, height / 2, height))
    days = []
    for i, v in enumerate(values):
        hit = (f'<rect class="ch-hit" data-tip="{e(tips[i])}" width="100%" height="100%"/>'
               if i < len(tips) and tips[i] else "")
        left = f'x="{_geo((100 - share) / 2)}%" width="{share}%"'
        if float(v) > 0:
            h = max(height * float(v) / top, 2.0)
            bar = f'<rect data-i="{i}" class="ch-bar" {left} y="{_geo(height - h)}" height="{_geo(h)}" rx="3" ry="3"/>'
        else:
            bar = f'<rect data-i="{i}" class="ch-bar zero" {left} y="{_geo(height - 1)}" height="1"/>'
        days.append(f'<svg class="ch-day" x="{_geo(i * 100 / n)}%" width="{_geo(100 / n)}%" height="100%">{hit}{bar}</svg>')
    plot = (f'<svg tabindex="0" role="img" aria-label="{e(label)}">{lines}{"".join(days)}</svg>')
    axis = _axis(labels)
    rows = "".join(f'<tr><th scope="row">{e(labels[i])}</th><td>{e(figure(v))}</td></tr>' for i, v in enumerate(values))
    table = (f'<div class="sr"><table><caption>{e(label)}</caption><thead><tr><th scope="col">{e(tx("Day"))}</th>'
             f'<th scope="col">{e(value_name or tx("Value"))}</th></tr></thead><tbody>{rows}</tbody></table></div>')
    return (f'<div class="chart{" few" if few else ""}"><div class="ch-y" aria-hidden="true">{ticks}</div>'
            f'<div class="ch-plot">{plot}</div><div class="ch-x" aria-hidden="true">{axis}</div>{table}</div>'
            f"<script>{CHART_SCRIPT}</script>")


#: A bar list's bar: its viewBox width (a share of 1 is all of it) and its height, as S2's category bars draw them.
_BAR_W = 1000
_BAR_H = 6


def progress(share: float) -> str:
    """A bar whose fill is `share` (0..1, clamped) of its track, in viewBox units and never `style=` — the bar `bar_list`
    draws on each row, and the one a page draws beside a figure of its own."""
    fill = _BAR_W * max(0.0, min(1.0, float(share)))
    return (f'<svg class="progress lrow-bar" viewBox="0 0 {_BAR_W} {_BAR_H}" preserveAspectRatio="none" aria-hidden="true" '
            f'focusable="false"><rect class="track" width="{_BAR_W}" height="{_BAR_H}"/>'
            f'<rect class="fill" width="{_geo(fill)}" height="{_BAR_H}"/></svg>')


def bar_list(rows: list[tuple[str, str, Optional[float], str]], *, label: str, titles_html: bool = False) -> str:
    """COMPONENTS §7 "List row" with a bar (the prototype's `.lrow-bar` rows, as Kategoriler's are drawn): each row
    `(title, sub, share, figure)` — its title, its muted line, a bar whose fill is `share` (0..1) of its track in viewBox
    units, never `style=`, and its figure. One list, named by `label`; every track ends at one x (`.bar-list`).
    `titles_html` takes each title as MARKUP the caller built (a pill, an (i)); by default a title is text and is escaped.
    A `share` of `None` is a row whose measurement is absent (Fiyat ayrıntısı's unmeasured quantile): it draws NO bar — an empty
    cell keeps the figure in its column — and never a bar of nothing, which would be a measurement."""
    lines = []
    for title, sub, share, figure in rows:
        bar = '<span aria-hidden="true"></span>' if share is None else progress(share)
        lines.append(f'<div class="lrow" role="listitem"><div class="lrow-main"><span class="lrow-title">{title if titles_html else e(title)}</span>'
                     f'<span class="lrow-sub">{e(sub)}</span></div><div class="lrow-meta">{bar}'
                     f'<span class="lrow-fig">{e(figure)}</span></div></div>')
    return f'<div class="list bar-list" role="list" aria-label="{e(label)}">{"".join(lines)}</div>'


# --- the split bar, its key, the line chart (S4, Task 1) ---------------------------------------------------------------

#: A split bar's parts: the one that is the point (`s-shown`, `--series-1`), the quiet ones (`s-mute`, `s-held`), and a
#: failure (`s-crit`, which is for a failure and nothing else). `r2`..`r6` are the RAMP OF ONE SERIES, six steps with the plain
#: series colour as the first: one thing divided into many parts (a language's share) with no part a failure.
SPLIT_CLASSES = ("s-shown", "s-mute", "s-crit", "s-held", "r2", "r3", "r4", "r5", "r6")
#: Its drawing in viewBox units, `preserveAspectRatio="none"`: the width every part shares, the bar's height, the gap
#: between two parts and the least a part may be — a part of one in a hundred thousand is still a sliver a person can see
#: (the prototype's `min-width: 4px`). `ui.css` gives the bar its 8px, its width and its rounded ends.
_SPLIT_W, _SPLIT_H, _SPLIT_GAP, _SPLIT_MIN = 1000, 8, 4, 6


def split(parts: list[tuple[str, int]], *, label: str) -> str:
    """COMPONENTS §7 "Split bar", in SVG (a share is never a `style="flex:…"`): one `<rect>` for each part that is more than
    nothing, in the order given, its width its share of the bar less the gaps, in viewBox units. `parts` are
    `(class, count)`, the class one of `SPLIT_CLASSES` (any other, and a negative count, a `ValueError`). `label` is the
    whole bar in words — the parts' real numbers — and the drawing's only text, `role="img"`. Every part nothing: `""`."""
    for cls, count in parts:
        if cls not in SPLIT_CLASSES or count < 0:
            raise ValueError((cls, count))
    drawn = [(cls, int(count)) for cls, count in parts if count > 0]
    if not drawn:
        return ""
    total = sum(count for _cls, count in drawn)
    room = _SPLIT_W - _SPLIT_GAP * (len(drawn) - 1)
    widths = [room * count / total for _cls, count in drawn]
    slivers = {i for i, w in enumerate(widths) if w < _SPLIT_MIN}
    others = sum(count for i, (_cls, count) in enumerate(drawn) if i not in slivers)
    if slivers and others:
        left = room - _SPLIT_MIN * len(slivers)
        widths = [_SPLIT_MIN if i in slivers else left * count / others for i, (_cls, count) in enumerate(drawn)]
    rects, x = [], 0.0
    for (cls, _count), width in zip(drawn, widths):
        rects.append(f'<rect class="{cls}" x="{_geo(x)}" y="0" width="{_geo(width)}" height="{_SPLIT_H}"/>')
        x += width + _SPLIT_GAP
    return (f'<svg class="split" viewBox="0 0 {_SPLIT_W} {_SPLIT_H}" preserveAspectRatio="none" role="img" '
            f'aria-label="{e(label)}">{"".join(rects)}</svg>')


def legend(items: list[tuple[str, str, str]]) -> str:
    """A key under a split bar (`.ch-legend`): each `(class, label, figure)` a dot in the part's colour and its words —
    `class` is the dot's (`""` the first series, `s3`, `crit`, `attn`). Hidden from a screen reader: the bar's `aria-label`
    says all of it."""
    keys = "".join((f'<span><i class="{e(cls)}"></i>' if cls else "<span><i></i>") + f"{e(label)} {e(figure)}</span>"
                   for cls, label, figure in items)
    return f'<div class="ch-legend" aria-hidden="true">{keys}</div>'


#: A line chart's drawing width in viewBox units; its height is the bar chart's (`CHART_H`), so a y is a pixel.
_LINE_W = 1000
#: A line chart's series, in order: `--series-1`, `--info`, `--ink-2` (`ui.css`).
_SERIES = ("s1", "s2", "s3")
#: End labels are kept this far apart, in pixels, as the prototype keeps them.
_END_GAP = 18


def _measured(v: Any) -> Optional[float]:
    """A day's value as a number, or `None` for a day nothing was measured: `None` itself, and a NaN or an infinity, which
    a drawing would turn into `NaN` in a coordinate."""
    if v is None:
        return None
    number = float(v)
    return number if math.isfinite(number) else None


def _apart(ys: list[float]) -> list[float]:
    """End labels' y positions pushed apart (`proto/index.html`'s `lineChart`): in order from the top, each at least
    `_END_GAP` under the one above; then, if the last has run past the base, back up from the bottom."""
    order = sorted(range(len(ys)), key=lambda i: (ys[i], i))
    placed = [ys[i] for i in order]
    for j in range(1, len(placed)):
        if placed[j] - placed[j - 1] < _END_GAP:
            placed[j] = placed[j - 1] + _END_GAP
    if placed and placed[-1] > CHART_H:
        placed[-1] = float(CHART_H)
    for j in range(len(placed) - 2, -1, -1):
        if placed[j + 1] - placed[j] < _END_GAP:
            placed[j] = placed[j + 1] - _END_GAP
    out = [0.0] * len(ys)
    for pos, i in enumerate(order):
        out[i] = placed[pos]
    return out


def line_chart(series: list[tuple[str, list[Optional[float]]]], labels: list[str], *, figure: Callable[[float], str],
               label: str, partial_last: bool = False, tick: Optional[Callable[[float, int], str]] = None) -> str:
    """COMPONENTS §8 "Line chart" (labels at the line ends, no legend box), the prototype's `lineChart` on the server: at
    most three series `(name, values)`, a value a day in `labels`' order, oldest first. A `None` day — nothing measured, as
    the days before a cost was recorded — BREAKS THE LINE: no point and never a zero (a run of one day is a dot).

    THE LINES ARE A NESTED `<svg viewBox="0 0 1000 {CHART_H}" preserveAspectRatio="none">`, stretched to the plot, each
    stroke `non-scaling-stroke` so a stretch does not thicken it; the first series alone has an area. The y ticks and the
    x labels are HTML around the drawing (so they keep their size), the x labels set at their day's point. The END LABELS
    are text in a second `<svg>` beside the plot, unstretched, as wide as its longest label needs (`_end_width`, never under
    `END_W`; one value for its `viewBox` and its `width`), each at its line's last y and pushed `_END_GAP` apart from the
    next, with the dot that ends the line at the plot's edge: nothing is placed by `style=`. A series whose last day is
    `None` has none. In a narrow box (`ui.css`, `@container lchart`) the labels give way to the key row — "Bugün ● {name}
    {figure}" — which names the day its figures belong to, so it never reads as a period total, and the dots stay. A `.sr`
    table of every day and figure is the chart's text, a `None` day "—".

    `partial_last` says the last day is today, still being counted: each line's last segment is dashed (`ch-part`) and its
    label reads "{name} today {figure}", so a short day does not read as a fall. A value under zero is drawn at the base;
    the table says what it is. `figure` formats a value for the ticks, the labels and the table; `tick`, when given, the
    ticks alone, handed the places their step needs (`bar_chart`'s rule: "$80", not "$80,00", on a scale of whole dollars)."""
    if len(series) > len(_SERIES):
        raise ValueError(f"{len(series)} series: a line chart draws at most {len(_SERIES)}")
    n = len(labels)
    days = [[_measured(v) for v in values] for _name, values in series]
    if any(len(d) != n for d in days):
        raise ValueError("every series needs a value, or None, for every label")
    if not n or not series:
        return ""
    drawn = [v for d in days for v in d if v is not None]
    top = _top(max(drawn + [0.0]), all(v.is_integer() for v in drawn))
    height = CHART_H

    def x_of(i: int) -> float:
        return _LINE_W / 2 if n == 1 else _LINE_W * i / (n - 1)

    def y_of(v: float) -> float:
        return height - height * max(v, 0.0) / top

    def pts(run: list[tuple[int, float]]) -> str:
        return " ".join(f"{_geo(x_of(i))},{_geo(y_of(v))}" for i, v in run)

    def stroke(cls: str, points: str, part: bool = False) -> str:
        return (f'<polyline class="ch-line{" ch-part" if part else ""} {cls}" points="{points}" '
                'vector-effect="non-scaling-stroke"/>')

    today = partial_last and n > 1
    area, lines, ends = "", [], []
    for k, (values, (name, _raw)) in enumerate(zip(days, series)):
        cls, runs, run = _SERIES[k], [], []
        for i, v in enumerate(values):
            if v is None:
                if run:
                    runs.append(run)
                run = []
            else:
                run.append((i, v))
        if run:
            runs.append(run)
        for run in runs:
            if len(run) == 1:                       # a day alone between two unmeasured: a dot of the line's own colour
                lines.append(stroke(cls, pts(run * 2)))
            elif today and run[-1][0] == n - 1:     # the run that ends today: solid, then the last segment dashed
                if len(run) > 2:
                    lines.append(stroke(cls, pts(run[:-1])))
                lines.append(stroke(cls, pts(run[-2:]), part=True))
            else:
                lines.append(stroke(cls, pts(run)))
        if k == 0:
            shapes = [f"M{_geo(x_of(r[0][0]))},{height} " + " ".join(f"L{_geo(x_of(i))},{_geo(y_of(v))}" for i, v in r)
                      + f" L{_geo(x_of(r[-1][0]))},{height} Z" for r in runs if len(r) > 1]
            if shapes:
                area = f'<path class="ch-area {cls}" d="{" ".join(shapes)}"/>'
        if values[-1] is not None:
            ends.append((y_of(values[-1]), cls, name, values[-1]))
    pushed = _apart([y for y, _c, _n, _v in ends])
    marks, keys, said_all = [], [], []
    for (y, cls, name, v), at in zip(ends, pushed):
        said = tx("{name} today {value}", name=name, value=figure(v)) if today else f"{name} {figure(v)}"
        said_all.append(said)
        marks.append(f'<circle class="ch-dot {cls}" cx="0" cy="{_geo(y)}" r="4"/>')
        marks.append(f'<text class="ch-end {cls}" x="{_END_X}" y="{_geo(at + 4)}">{e(said)}</text>')
        keys.append(f'<span><i class="{cls}"></i>{e(name)} <b>{e(figure(v))}</b></span>')
    grid = "".join(f'<line class="{"ch-base" if y == height else "ch-grid"}" x1="0" x2="100%" y1="{_geo(y)}" '
                   f'y2="{_geo(y)}"/>' for y in (0, height / 2, height))
    plot = (f'<svg role="img" aria-label="{e(label)}">{grid}<svg class="ch-lines" viewBox="0 0 {_LINE_W} {height}" '
            f'preserveAspectRatio="none" width="100%" height="100%">{area}{"".join(lines)}</svg></svg>')
    places = _places(top / 2)
    ticks = "".join(f'<span class="ch-tick">{e(tick(v, places) if tick is not None else figure(v))}</span>'
                    for v in (top, top / 2, 0.0))
    room = _end_width(said_all)
    # `slice` AT THE TOP LEFT, so the drawing is never scaled by the width the box gives it: in a narrow box the column
    # closes to a pixel, and the dots that end the lines still draw at its left edge, unscaled, hanging over it.
    right = (f'<svg class="ch-ends" viewBox="0 0 {room} {height}" preserveAspectRatio="xMinYMin slice" width="{room}" '
             f'height="{height}" aria-hidden="true" focusable="false">{"".join(marks)}</svg>')
    lead = tx("Today") if today else labels[-1]
    key = (f'<div class="ch-legend ch-key" aria-hidden="true"><span class="ch-lead">{e(lead)}</span>{"".join(keys)}</div>'
           if keys else "")
    head = "".join(f'<th scope="col">{e(name)}</th>' for name, _values in series)
    rows = "".join(f'<tr><th scope="row">{e(labels[i])}</th>'
                   + "".join(f"<td>{e(figure(d[i]) if d[i] is not None else '—')}</td>" for d in days) + "</tr>"
                   for i in range(n))
    # THE TEXT TABLE SITS IN A `div.sr`, AS `bar_chart`'S DOES: a `<table class="sr">` keeps its rows' height whatever `.sr`
    # sets (a table is never shorter than its content), and the overview's thirty rows ran the document ~800px past the
    # app's foot, a blank scroll (seen in the browser, premium panels S4, Task 10).
    text = (f'<div class="sr"><table><caption>{e(label)}</caption><thead><tr><th scope="col">{e(tx("Day"))}</th>{head}'
            f'</tr></thead><tbody>{rows}</tbody></table></div>')
    return (f'<div class="lchart"><div class="chart line"><div class="ch-y" aria-hidden="true">{ticks}</div>'
            f'<div class="ch-plot">{plot}</div>{right}<div class="ch-x pt" aria-hidden="true">{_axis(labels)}</div>{text}'
            f'</div>{key}</div>')


#: The calendar's drawing, in its own units (`proto/index.html`'s `heatmap` at a 20px pitch, the card it is drawn for at
#: 1440): a day's pitch and square. The grid is 53 weeks of them, 1056 by 136, and `ui.css` SCALES it to its card — never
#: under 686px wide (a pitch of 13, the prototype's floor) nor over 1163 (22, its ceiling) — so a card of any width has a
#: grid that ends where the card does. The month and weekday names are HTML around it, so they are not scaled with it.
_HEAT_STEP, _HEAT_CELL = 20, 16
_HEAT_W = 52 * _HEAT_STEP + _HEAT_CELL
_HEAT_H = 6 * _HEAT_STEP + _HEAT_CELL


def heat_start(end: dt.date) -> dt.date:
    """The first day a calendar ending at `end` draws: the Monday 52 weeks before `end`'s own (53 columns)."""
    return end - dt.timedelta(days=end.weekday()) - dt.timedelta(weeks=52)


def heat_level(value: float, peak: Optional[float] = None) -> int:
    """A day's step of the five (`--heat-0…4`). A COUNT keeps the prototype's thresholds — nothing, 1, 2, up to 4, more — and
    MONEY IS READ AGAINST ITS OWN PEAK (`peak`, the most any drawn day holds): thresholds written for review counts, applied
    to dollars, put every day of an account that is charged tens of dollars in the darkest step and every day of one charged
    cents in the lightest, so the grid said nothing either way. A charge is `1 + min(3, int(4 * value / peak))`, the rule
    `ui.heatmap` drew, so the busiest day is the darkest and a small one is still drawn."""
    v = float(value)
    if v <= 0:
        return 0
    if peak is not None:
        return 1 + min(3, int(4 * v / float(peak))) if float(peak) > 0 else 1
    return 1 if v <= 1 else 2 if v <= 2 else 3 if v <= 4 else 4


def _weekday(day: dt.date) -> str:
    """A day's weekday, said in full in the page's language (a calendar day's readout: "24 Ekim Cumartesi")."""
    return (tx("Monday"), tx("Tuesday"), tx("Wednesday"), tx("Thursday"), tx("Friday"), tx("Saturday"),
            tx("Sunday"))[day.weekday()]


#: `_weekday` under a public name, for a page that prints a day's weekday on its own (Trafik's day table, S6 Task 10).
weekday = _weekday


def reviews_said(n: float) -> str:
    """A day's reviews in words — "inceleme yok", "1 inceleme", "3 inceleme" — a calendar day's and a bar's readout."""
    if not n:
        return tx("no reviews")
    return tx("1 review") if n == 1 else tx("{n} reviews", n=fmt.number(n))


def day_named(day: dt.date, *, today: dt.date) -> str:
    """A day as `day_said` names it, without the word for today: its weekday and its date, with its year only when it is not
    `today`'s. A page that starts a clause with it (Trafik's readout) puts its own word for today before this."""
    date = (language.day_month(day) if day.year == today.year
            else language.abs_date(dt.datetime.combine(day, dt.time(), dt.timezone.utc)))
    # THE ORDER IS THE LANGUAGE'S: "24 Ekim Cumartesi", "Saturday, 24 October", "samedi 24 octobre".
    return tx("{weekday}, {date}", weekday=_weekday(day), date=date)


def day_said(day: dt.date, *, today: dt.date) -> str:
    """A day as a chart's readout names it (`proto/index.html`'s calendar label): its weekday and its date — with its
    year only when it is not `today`'s — and "Bugün, …" for `today` itself."""
    named = day_named(day, today=today)
    return tx("Today, {date}", date=named) if day == today else named


def heatmap(counts: dict, *, end: dt.date, label: str, legend: tuple[str, str], summary: str = "",
            say: Optional[Callable[[float], str]] = None, peak: Optional[float] = None,
            first: Optional[dt.date] = None) -> str:
    """COMPONENTS §7 "Calendar heatmap", the prototype's `heatmap`: 53 weeks, Monday first, the last column stopping at
    `end`; each day a `<rect>` in its step (`heat_level`, the classes `heat-0…4`), `end` outlined, its readout
    (`day_said` · `say(value)`, the reviews by default) its `data-tip`, its step a count's by the prototype's thresholds or,
    given `peak`, a measure's against that peak. The weekday names stand beside it, the month names above it, and its key —
    `legend` = (fewest, most) — above its right end.

    THE GRID IS SIZED TO ITS CARD (`ui.css`): the cells are one `viewBox` scaled between a floor and a ceiling, the names
    HTML — a grid of one column a week, each month named in the column its first Monday is in — so a name keeps its size,
    and a card narrower than the floor scrolls, in a region that says so (`role="region"`, focusable, named `label`, with
    the edge's fade), opening on its newest week without a script. `summary` is the drawing's text — the busiest day and
    today, in the caller's words — or `label` alone.

    `first` IS THE DAY COUNTING BEGAN: a day before it was never counted, which is not a day of nothing, so it is drawn
    outlined (`heat-pre`) and its readout carries no count — "before counting began" — where `heat-0` would say "no reviews"
    (the overview map's D15). Without `first` every day is counted, as it always was."""
    said = say or reviews_said
    start = heat_start(end)
    cells, months = [], ["" for _ in range(53)]
    last_named = -9
    for x in range((end - start).days + 1):
        day = start + dt.timedelta(days=x)
        col, row = divmod(x, 7)
        value = counts[day] if day in counts else 0
        today = " h-today" if day == end else ""
        if first is not None and day < first:
            level, readout = "heat-pre", tx("before counting began")
        else:
            level, readout = f"heat-{heat_level(value, peak)}", said(value)
        cells.append(f'<rect x="{col * _HEAT_STEP}" y="{row * _HEAT_STEP}" width="{_HEAT_CELL}" '
                     f'height="{_HEAT_CELL}" rx="2.5" class="{level}{today}" '
                     f'data-tip="{e(day_said(day, today=end) + " · " + readout)}"/>')
        if row == 0 and day.day <= 7 and col - last_named >= 3:
            months[col] = language.t(f"month.short.{day.month}")
            last_named = col
    month_names = "".join(f"<span>{e(name)}</span>" for name in months)
    weekdays = {0: tx("Mon"), 2: tx("Wed"), 4: tx("Fri")}
    names = "".join(f"<span>{e(weekdays[row])}</span>" if row in weekdays else "<span></span>" for row in range(7))
    fewest, most = legend
    key = (f'<div class="heat-key" aria-hidden="true">{e(fewest)}<span></span>'
           + "".join(f'<i class="l{n}"></i>' for n in range(5)) + f"<span></span>{e(most)}</div>")
    return (f'<div class="heat-box">{key}<div class="heat-row"><div class="heat-dow" aria-hidden="true">{names}</div>'
            f'<div class="heat-scroll" role="region" tabindex="0" aria-label="{e(label)}"><div class="heat-inner">'
            f'<div class="heat-month" aria-hidden="true">{month_names}</div>'
            f'<svg class="heat-svg" viewBox="0 0 {_HEAT_W} {_HEAT_H}" role="img" aria-label="{e(summary or label)}">'
            f'{"".join(cells)}</svg></div></div></div></div>')


# --- S6, Task 7: public names for what `bar_chart` already draws with ----------------------------------------------------
# Trafik's charts draw through ONE scale and ONE axis rule, not a copy of them: these are the same functions under names a
# page may import. No behaviour changes (a test pins `nice_top` against `bar_chart`'s own top tick).
axis = _axis
nice_top = _top
places = _places
geo = _geo


# --- the cohort grid (S5, Task 3) --------------------------------------------------------------------------------------

def cohorts(rows: list[tuple[str, int, list[int]]], *, head: tuple[str, str], columns: list[str], percent_from: int,
            caption: str) -> str:
    """COMPONENTS §7 "Cohort grid", `ui.cohorts`' grid drawn on the server for a `kit` page: `(label, n, cells)` per row,
    oldest first — `cells[k]` is how many of the row's `n` did the thing in `columns[k]`. A row shorter than `columns` is a
    cohort whose later weeks have not come yet: those cells stay EMPTY, and a measured zero is drawn and shaded as one
    (`s0`), so the two cannot be mistaken for each other. A cohort of nobody (`n` of 0) has no share to measure, so its cells
    stay empty too, never a zero and never a `NaN`.

    FIVE STEPS BY SHARE, CLASSES AND NEVER INLINE COLOUR (the heatmap's rule): `s1`–`s4` are the quarters, a share ON a
    quarter line taking the lower step. A cell reads `a/n` under `percent_from` and a half-up percentage (`fmt.share`, the
    one rounding) from it on — a small denominator prints no percentage — with the count in its `title`, through `tx("{got} of {n}")` where `ui.cohorts`
    writes English. `head` is the two leading headers, `caption` the screen reader's name for the grid; every word on it
    is the caller's."""
    first, size = head
    out = [f'<div class="tbl"><table class="cohort"><caption class="sr">{e(caption)}</caption><thead><tr>'
           f'<th scope="col">{e(first)}</th><th scope="col" class="n">{e(size)}</th>'
           + "".join(f'<th scope="col">{e(column)}</th>' for column in columns) + "</tr></thead><tbody>"]
    for label, n, cells in rows:
        tds = []
        for k in range(len(columns)):
            if k >= len(cells) or not n:
                tds.append("<td></td>")
                continue
            got = int(cells[k])
            share = got / n
            step = 0 if not got else 1 + min(3, int(share * 4 - 1e-9))
            text = (f"{fmt.number(got)}/{fmt.number(n)}" if n < percent_from else fmt.share(got, n))
            title = tx("{got} of {n}", got=fmt.number(got), n=fmt.number(n))
            tds.append(f'<td class="c s{step}" title="{e(title)}">{e(text)}</td>')
        out.append(f'<tr><td>{e(label)}</td><td class="n">{e(fmt.number(n))}</td>{"".join(tds)}</tr>')
    return "".join(out) + "</tbody></table></div>"
