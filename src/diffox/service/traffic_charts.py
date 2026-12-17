"""Trafik's two drawings, which draw NO mark for a day nobody counted (premium panels S6, Task 8).

A LEAF MODULE: it imports `kit` (its escaping, its axis, its scale and its coordinates) and `fmt` (a tick's digits), and
none of `ui`, `console`, `panel`. It calls no `tx`: every word it prints arrives as a parameter.

WHY THESE ARE NOT `kit.bar_chart`. It has no way to draw a missing day (it raises on `None`), and on this page a
missing day is a different fact from a quiet one. The counter
writes a day's row at its first increment and a day with no row was not counted: its column is a HATCHED GAP and its
line BREAKS. A day counted with nothing in it is a measured zero, a one-pixel stub. The days before counting began are
empty space, and today before its first increment has no figure yet. Four facts, four drawings, and none of them a bar.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, NamedTuple, Optional

from diffox.service import fmt, kit
from diffox.service.kit import e

#: What a column of the day chart is. `counted` and `today` have a figure; the other three have none, and each draws
#: differently: `gap` is hatched (a day the counter missed), `before` and `pending` are left empty (nothing was counted
#: yet, or today's first increment has not been written).
KINDS = ("counted", "today", "gap", "before", "pending")
_FIGURED = ("counted", "today")

#: A column's bar and gap are a share of the column, which the stylesheet caps in pixels (`admin-layout.css`).
_SHARE, _SHARE_FEW = 62, 50
#: Twelve columns or fewer is a `few` chart, as `kit.bar_chart` calls it: wider bars.
_FEW = 12


class Panel(NamedTuple):
    """One panel of the day chart: its `name` (drawn over the plot when the chart has more than one), one value a column
    (`None` for a column that has no figure), its plot's `height` in pixels and its `ticks`, the number of INTERVALS the
    axis is cut into (so a panel labels `ticks + 1` values: 2 is top, middle and 0; 1 is top and 0)."""
    name: str
    values: list[Optional[int]]
    height: int
    ticks: int


def _hatch_id(label: str) -> str:
    """The hatch's id: two charts on a page never share one, and one chart's id does not move between renders."""
    return "trf-hatch-" + hashlib.sha1(label.encode("utf-8")).hexdigest()[:8]


def _check(panels: list[Panel], kinds: list[str], labels: list[str]) -> None:
    """Refuse a drawing that would hide a missing day as a zero, or a number as a gap."""
    if not panels:
        raise ValueError("no panel")
    if len(kinds) != len(labels):
        raise ValueError((len(kinds), len(labels)))
    for kind in kinds:
        if kind not in KINDS:
            raise ValueError(kind)
    for panel in panels:
        if len(panel.values) != len(kinds):
            raise ValueError((panel.name, len(panel.values), len(kinds)))
        for i, (value, kind) in enumerate(zip(panel.values, kinds)):
            if (value is None) == (kind in _FIGURED):
                raise ValueError((panel.name, i, kind, value))


def _panel(panel: Panel, kinds: list[str], *, titled: bool, defs: str, hatch: str, tips: Optional[list[str]]) -> str:
    """One panel's ticks and its plot, the two grid cells `admin-layout.css` lays out in a row."""
    figured = [float(v) for v in panel.values if v is not None]
    top = kit.nice_top(max(figured + [0.0]), True)
    step = top / panel.ticks
    places = kit.places(step)
    ticks = "".join(f'<span class="ch-tick">{e(fmt.number(top - step * j, places))}</span>' for j in range(panel.ticks + 1))
    height, n = panel.height, len(kinds)
    share = _SHARE_FEW if n <= _FEW else _SHARE
    left = f'x="{kit.geo((100 - share) / 2)}%" width="{share}%"'
    lines = "".join(f'<line class="{"ch-base" if j == panel.ticks else "ch-grid"}" x1="0" x2="100%" '
                    f'y1="{kit.geo(height * j / panel.ticks)}" y2="{kit.geo(height * j / panel.ticks)}"/>'
                    for j in range(panel.ticks + 1))
    days = []
    for i, (value, kind) in enumerate(zip(panel.values, kinds)):
        tip = f' data-tip="{e(tips[i])}"' if tips is not None and i < len(tips) and tips[i] else ""
        mark = ""
        if kind == "gap":
            mark = f'<rect class="trf-gap" {left} y="0" height="{height}" rx="3" ry="3" fill="url(#{hatch})"/>'
        elif value is not None and value > 0:
            h = max(height * float(value) / top, 2.0)
            cls = "ch-bar trf-today" if kind == "today" else "ch-bar"
            mark = (f'<rect data-i="{i}" class="{cls}" {left} y="{kit.geo(height - h)}" height="{kit.geo(h)}" '
                    f'rx="3" ry="3"/>')
        elif value is not None:
            cls = "ch-bar trf-today zero" if kind == "today" else "ch-bar zero"
            mark = f'<rect data-i="{i}" class="{cls}" {left} y="{kit.geo(height - 1)}" height="1"/>'
        days.append(f'<svg class="ch-day" data-kind="{kind}" x="{kit.geo(i * 100 / n)}%" width="{kit.geo(100 / n)}%" '
                    f'height="100%">'
                    f'<rect class="ch-hit"{tip} width="100%" height="100%"/>{mark}</svg>')
    title = f'<text class="trf-panel" x="0" y="-10">{e(panel.name)}</text>' if titled else ""
    return (f'<div class="ch-y" aria-hidden="true">{ticks}</div>'
            f'<div class="ch-plot"><svg tabindex="0" role="img" aria-label="{e(panel.name)}" height="{height}">'
            f'{defs}{title}{lines}{"".join(days)}</svg></div>')


def columns(panels: list[Panel], kinds: list[str], labels: list[str], *, label: str, tips: Optional[list[str]] = None,
            table: tuple[list[str], list[list[Any]]], leads: Optional[list[str]] = None,
            short: Optional[list[str]] = None) -> str:
    """The day chart, one or two panels over the same days, drawn on the server with no mark for a day nobody counted.

    `kinds` says what each column is (`KINDS`): a `counted` or `today` column has a figure in every panel and draws a bar
    (a ZERO draws `ch-bar zero`, one pixel: a measured zero is a day, never a gap); a `gap` column has none and draws a
    hatched rect and NO bar; a `before` or `pending` column draws nothing at all. A figure on a column that has none, and a
    `None` on one that should, is a `ValueError`: no missing day can draw a mark, and no number can hide as a gap. Every
    column keeps its `.ch-hit` whatever it is, so a pointer can ask about a day the counter missed; `tips` become its
    `data-tip` and only when given. Each panel has its own scale (`kit.nice_top`) and its own ticks; the days' names are
    drawn once, under the last panel, by `kit.axis`. `table` is the chart's text for a reader who cannot see it:
    `(head cells, rows)`, a row's first cell its day; a later cell is its text, or `(heard, shown)` when what a screen reader
    hears is more than what is drawn (a dash and its reason: the text is the reason, `data-show` the dash). THE WORDS THE
    READOUT SCRIPT WRITES come from here and the script carries none: `leads` are the day names as a clause starts with them
    (`data-q` of each row, in the language's own case), `short` the heads' short words for a narrow card (`data-short` of each
    head after the first; the script uses them under the prototype's width and a screen reader always hears the heads in
    full). `label` names the chart; two charts on a page never share a hatch."""
    _check(panels, kinds, labels)
    head, rows = table
    if leads is not None and len(leads) != len(rows):
        raise ValueError(("leads", len(leads), len(rows)))
    if short is not None and len(short) != len(head) - 1:
        raise ValueError(("short", len(short), len(head) - 1))
    hatch = _hatch_id(label)
    defs = (f'<defs><pattern id="{hatch}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            f'<line class="trf-hatch" x1="0" y1="0" x2="0" y2="6"/></pattern></defs>')
    titled = len(panels) > 1
    body = []
    for k, panel in enumerate(panels):
        body.append(_panel(panel, kinds, titled=titled, defs=defs if k == 0 else "", hatch=hatch, tips=tips))
    sr_head = "".join("<th scope=\"col\"" + (f' data-short="{e(short[i - 1])}"' if i and short is not None else "") + f">{e(h)}</th>"
                      for i, h in enumerate(head))

    def cell(c: Any) -> str:
        heard, shown = c if isinstance(c, tuple) else (c, None)
        return "<td" + (f' data-show="{e(shown)}"' if shown is not None else "") + f">{e(heard)}</td>"

    sr_rows = "".join("<tr" + (f' data-q="{e(leads[k])}"' if leads is not None else "") + f'><th scope="row">{e(r[0])}</th>'
                      + "".join(cell(c) for c in r[1:]) + "</tr>" for k, r in enumerate(rows))
    sr = (f'<div class="sr"><table><caption>{e(label)}</caption><thead><tr>{sr_head}</tr></thead>'
          f'<tbody>{sr_rows}</tbody></table></div>')
    few = " few" if len(kinds) <= _FEW else ""
    return (f'<div class="chart trf-days{few}">{"".join(body)}'
            f'<div class="ch-x" aria-hidden="true">{kit.axis(labels)}</div>{sr}</div>')


#: The day readout over Gün gün's chart (premium panels S6, Task 14), an ENHANCEMENT: without it the chart is two images with
#: their labels, the window's readout and the table of the days, and the page says all it knows. It ADDS one layer over the
#: chart, a slider (`role="slider"`) over the days, and reads the chart through it: a mouse by moving over it, a finger by
#: pressing and dragging (`held`), the keys by the arrows (left and down earlier, right and up later), Home, End and PageUp /
#: PageDown (seven days); Escape, leaving it and blurring put the window's readout back. A picked day replaces the qualifier
#: and the facts with the figures of that day's row in the chart's text table, so the script carries no figure and no
#: language; a day the counter missed, or whose first count has not been written, writes the sentence the server left in
#: `data-unknown` / `data-pending`, never a zero. The case of the day's name (`data-q` of its row), the short labels a narrow
#: card sees (`data-short` of each head) and the dash a reading shows while a screen reader hears its reason (`data-show`) are
#: the server's too: the script lowers no letter and carries no word. A day BEFORE counting is not a day: the keys skip it and a pointer over it
#: reads nothing. The hint ("hover over a day" or "tap a day") is the script's, written from the two the server left in
#: `data-hover` and `data-touch`, so a reader without the script is never told to do what does nothing. The readout keeps
#: the height of its fullest state (`reserve`), so the chart under it never moves. A MODULE CONSTANT, so a later CSP can hash
#: it; it reads and writes no storage, writes text and never markup, and looks nothing up on the page but the card and the
#: chart it follows, which are already parsed where it runs (it runs before the rest of the page, so the page's tooltip is not
#: asked for).
READOUT_SCRIPT = (
    "(function(){var s=document.currentScript,chart=s&&s.previousElementSibling,card=chart&&chart.closest('.card'),"
    "head=card&&card.querySelector('.trf-read');if(!head||!chart.classList.contains('trf-days'))return;"
    "var q=head.querySelector('.ch-q'),facts=head.querySelector('dl.trf-facts'),plots=chart.querySelectorAll('.ch-plot'),"
    "cols=plots.length?plots[0].querySelectorAll('.ch-day'):[],rows=chart.querySelectorAll('.sr tbody tr'),"
    "names=chart.querySelectorAll('.sr thead th');"
    "if(!q||!facts||!cols.length||rows.length!==cols.length||chart.querySelector('.trf-scrub'))return;"
    # WHICH COLUMNS CAN BE READ: a counted day, today, a day the counter missed and a today not yet counted. Anything else,
    # the days before counting began among it, is not a stop.
    "var kinds=[],pick=[],i;for(i=0;i<cols.length;i++){var k=cols[i].getAttribute('data-kind');kinds.push(k);"
    "if(k==='counted'||k==='today'||k==='gap'||k==='pending')pick.push(i);}if(!pick.length)return;"
    "var hint=q.getAttribute(window.matchMedia&&window.matchMedia('(hover: hover)').matches?'data-hover':'data-touch'),"
    "base=q.textContent,home=hint?base+' \\u00b7 '+hint:base,homeFacts=Array.prototype.slice.call(facts.children),at=-1,held=false;"
    "q.textContent=home;"
    # THE SLIDER is the chart's one tab stop (its plots stop being focusable images). Its value is the picked day's place
    # among the days that can be read; the window's own readout is the last.
    "var scrub=document.createElement('div');scrub.className='trf-scrub';scrub.setAttribute('role','slider');"
    "scrub.setAttribute('tabindex','0');scrub.setAttribute('aria-label',head.getAttribute('data-label')||'');"
    "scrub.setAttribute('aria-valuemin','1');scrub.setAttribute('aria-valuemax',String(pick.length));"
    "scrub.setAttribute('aria-valuenow',String(pick.length));scrub.setAttribute('aria-valuetext',base);chart.appendChild(scrub);"
    # THE PICKED DAY'S HIGHLIGHT: one rect behind the bars of each panel, as wide as the day's own column.
    "var sels=[],byPlot=[];Array.prototype.forEach.call(plots,function(p){var v=p.querySelector('svg'),"
    "r=document.createElementNS('http://www.w3.org/2000/svg','rect');v.removeAttribute('tabindex');"
    "r.setAttribute('class','trf-sel');r.setAttribute('y','-6');r.setAttribute('rx','4');r.setAttribute('visibility','hidden');"
    "r.setAttribute('height',String((parseFloat(v.getAttribute('height'))||0)+12));v.insertBefore(r,v.firstChild);"
    "sels.push(r);byPlot.push(p.querySelectorAll('.ch-day'));});"
    # WHAT A DAY SAYS, from its row of the chart's text table: [label, text] pairs, or the server's one sentence.
    "function note(j){var d=kinds[j];return d==='gap'?head.getAttribute('data-gap'):"
    "d==='today'||d==='pending'?head.getAttribute('data-live'):'';}"
    # A FACT is [seen label, seen figure, heard label, heard figure]: a narrow card sees the head's short word (`data-short`)
    # and a reading that is a dash sees the dash (`data-show`); a screen reader always hears the long label and the reason.
    "function figures(j){var d=kinds[j],w=head.clientWidth,s,t;if(d==='gap')return [[null,head.getAttribute('data-unknown')]];"
    "if(d==='pending')return [[null,head.getAttribute('data-pending')]];var c=rows[j].children,o=[],m;"
    "for(m=1;m<c.length;m++){s=names[m].getAttribute('data-short');t=c[m].getAttribute('data-show');"
    "o.push([w&&w<480&&s?s:names[m].textContent,t===null?c[m].textContent:t,names[m].textContent,c[m].textContent]);}return o;}"
    "function line(a,b){var d=document.createElement('div'),t=document.createElement('dd');"
    "if(a!==null){var l=document.createElement('dt');l.textContent=a;d.appendChild(l);}t.textContent=b;d.appendChild(t);return d;}"
    "function write(j){var f=figures(j),n=note(j),day=rows[j].children[0].textContent,lead=rows[j].getAttribute('data-q');"
    "q.textContent=(lead===null?day:lead)+(n?' \\u00b7 '+n:'');"
    "facts.replaceChildren.apply(facts,f.map(function(x){return line(x[0],x[1]);}));"
    "return day+(n?', '+n:'')+': '+f.map(function(x){return x[0]===null?x[1]:(x.length>2?x[2]:x[0])+' '+(x.length>2?x[3]:x[1]);}).join(', ');}"
    # k is the stop's place among the readable days, or -1 for the window.
    "function show(k){var j=k<0?-1:pick[k],said=base;at=k;if(j<0){q.textContent=home;"
    "facts.replaceChildren.apply(facts,homeFacts);}else said=write(j);"
    "scrub.setAttribute('aria-valuenow',String(k<0?pick.length:k+1));scrub.setAttribute('aria-valuetext',said);"
    "sels.forEach(function(r,n){if(j<0){r.setAttribute('visibility','hidden');return;}var c=byPlot[n][j];"
    "r.setAttribute('x',c.getAttribute('x'));r.setAttribute('width',c.getAttribute('width'));"
    "r.setAttribute('visibility','visible');});}"
    # THE READOUT KEEPS THE HEIGHT OF ITS FULLEST STATE: the window's, the sentences' and the three counted days with the most
    # text are written and measured, then what was shown is shown again.
    "function reserve(){var was=at,most,c=pick.filter(function(j){return kinds[j]==='counted'||kinds[j]==='today';})"
    ".sort(function(a,b){return rows[b].textContent.length-rows[a].textContent.length;}).slice(0,3),seen={};"
    "head.style.minHeight='';q.textContent=home;facts.replaceChildren.apply(facts,homeFacts);most=head.offsetHeight;"
    "if(!most)return;pick.forEach(function(j){if(kinds[j]==='gap'||kinds[j]==='pending'){if(seen[kinds[j]])return;"
    "seen[kinds[j]]=1;c.push(j);}});c.forEach(function(j){write(j);most=Math.max(most,head.offsetHeight);});"
    "if(was<0){q.textContent=home;facts.replaceChildren.apply(facts,homeFacts);}else write(pick[was]);"
    "head.style.minHeight=most+'px';}"
    # THE POINTER: a mouse follows the pointer over the layer; a finger or a pen reads where it is pressed and, held down,
    # where it is dragged to. A column that cannot be read (before counting, or off the plot) reads nothing.
    "function posAt(x){var r=cols[0].getBoundingClientRect(),w=r.width,j;if(!(w>0))return -1;"
    "j=Math.floor((x-r.left)/w);return j>=0&&j<cols.length?pick.indexOf(j):-1;}"
    "scrub.addEventListener('pointermove',function(e){if(e.pointerType==='mouse'||held){var k=posAt(e.clientX);"
    "if(k>=0)show(k);}});"
    "scrub.addEventListener('pointerdown',function(e){var k=posAt(e.clientX);if(k<0)return;held=e.pointerType!=='mouse';show(k);});"
    "function release(){held=false;}scrub.addEventListener('pointerup',release);scrub.addEventListener('pointercancel',release);"
    "scrub.addEventListener('pointerleave',function(e){if(e.pointerType==='mouse'&&document.activeElement!==scrub)show(-1);});"
    "scrub.addEventListener('focus',function(){if(at<0)show(pick.length-1);});"
    "scrub.addEventListener('blur',function(){show(-1);});"
    # THE KEYS, as a slider's: up and right are later, down and left earlier.
    "scrub.addEventListener('keydown',function(e){var k=e.key,from=at<0?pick.length-1:at,to;"
    "if(e.altKey||e.ctrlKey||e.metaKey)return;if(k==='Escape'){show(-1);return;}"
    "if(k==='ArrowLeft'||k==='ArrowDown')to=from-1;else if(k==='ArrowRight'||k==='ArrowUp')to=from+1;"
    "else if(k==='Home')to=0;else if(k==='End')to=pick.length-1;else if(k==='PageUp')to=from+7;"
    "else if(k==='PageDown')to=from-7;else return;e.preventDefault();show(Math.max(0,Math.min(to,pick.length-1)));});"
    "reserve();if(window.ResizeObserver)new window.ResizeObserver(reserve).observe(chart);"
    "if(document.fonts&&document.fonts.ready)document.fonts.ready.then(reserve);})();")


def _runs(values: list[Optional[float]]) -> list[list[tuple[int, float]]]:
    """The measured days as runs of neighbours: a run ends at every day that has no figure, a NaN and an infinity
    included, which a coordinate would print as `NaN`."""
    runs: list[list[tuple[int, float]]] = []
    run: list[tuple[int, float]] = []
    for i, v in enumerate(values):
        if v is None or not math.isfinite(float(v)):
            if run:
                runs.append(run)
            run = []
        else:
            run.append((i, float(v)))
    if run:
        runs.append(run)
    return runs


def spark(values: list[Optional[float]], *, width: int = 96, height: int = 24, partial_last: bool = True) -> str:
    """A channel's days as a line, oldest first, from 0 to the largest figure measured. A day with no figure BREAKS the
    line (a zero would be drawn as a fall to the floor); a single measured day between two gaps is a dot, a zero-length
    line with round caps, so it is neither invisible nor a zero. With `partial_last` the last day is still being counted,
    so the segment that reaches it is drawn faint (`trf-part`) and the rest of its run solid, and a short day does not read
    as a fall. Nothing measured: `""`."""
    runs = _runs(values)
    if not runs:
        return ""
    n = len(values)
    peak = max(v for run in runs for _i, v in run) or 1.0

    def point(i: int, v: float) -> str:
        return f"{kit.geo(1 + i * (width - 2) / max(1, n - 1))},{kit.geo(height - 2 - v / peak * (height - 4))}"

    parts = []
    for run in runs:
        pts = [point(i, v) for i, v in run]
        if len(run) == 1:
            x, y = pts[0].split(",")
            parts.append(f'<line class="trf-sl trf-dot" x1="{x}" y1="{y}" x2="{x}" y2="{y}"/>')
        elif partial_last and run[-1][0] == n - 1:
            if len(pts) > 2:
                parts.append(f'<polyline class="trf-sl" points="{" ".join(pts[:-1])}"/>')
            parts.append(f'<polyline class="trf-sl trf-part" points="{" ".join(pts[-2:])}"/>')
        else:
            parts.append(f'<polyline class="trf-sl" points="{" ".join(pts)}"/>')
    return (f'<svg class="trf-spark" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'preserveAspectRatio="none" aria-hidden="true">{"".join(parts)}</svg>')
