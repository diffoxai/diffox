"""İncelemeler for one account, in the operator panel (premium panels S4, Task 13 onward; spec §4.5, §6.2; map-customer-a D6,
D7): the list Müşteri's Özet opens with "Tümünü gör" (`?tab=reviews`), and the row Özet's "Son incelemeler" draws.

THE LIST IS THE CONSOLE'S (`console_reviews.reviews_page`, S2's İncelemeler) — its chips, its repository select, "PR ara", a
page of `PAGE` rows under its numbered pager, "CSV indir" on the same filters — drawn under the operator's own route (`ROUTE`),
with the way back to the account ("← <login>") and the operator's row (`review_line`). Its reads are the console's too
(`records.review_list`), and the CSV reads the same predicate (`records.reviews_where`), so the table, its counts and the
sheet are one set.

THE OPERATOR'S ROW (`review_line`, `console_reviews.review_row`'s own signature) is the customer's with the cost the customer
never sees: the PR cell, the written / held pair (`kit.pair(shown, found − shown)`), Model maliyeti with its exact figure on a
focusable tooltip, and the moment. ITS HEAD IS "repo · #PR" (D1: the panel never calls GitHub, so no row has a title). Its
pills, beside the head on a wide row and on line 2 on a narrow one: Kısmi, and how it ended when it did not end as a review
(`ending`, its stored key on the tooltip). (Tahsil edilen and the "maliyet üzerinden" pill of a review the book charged at
its cost left with the charge: cleanup 8d of the own-key program.)

THE OPERATOR'S REVIEW PAGE (`review_page`, `REVIEW_ROUTE`) SAYS HOW A REVIEW RAN AND SHOWS NO FINDING: how many it proposed,
posted and held, why the held ones were held, one row a reason in the operator's words (`tally_by_reason`), the agents that
did not run, each by its name with the vendor's reason on its tooltip (`dead_agents`), what each stage of the bill cost, and
what came after the review (`sections`). WHAT A FINDING SAYS, AND ITS FILE AND LINE, ARE THE CUSTOMER'S TO READ, in the console
and on the pull request; the page is drawn from `records.finding_outcomes`, which carries none of it.

A LEAF MODULE: it imports `kit`, `fmt`, `language`, `metrics`, `price_words`, `products`, `records`, `sprite` and
`console_reviews`, and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Iterable, Mapping, Optional

from diffox.comment import badges
from diffox.service import console_reviews, fmt, kit, language, metrics, price_words, products, records
from diffox.service.console_reviews import ReviewRow
from diffox.service.language import tx
from diffox.service.sprite import use
from diffox.look.labels import is_unit_label

ROUTE = "operasyon-incelemeler"
#: The list's page, as the console's lists page (`kit.PAGE_ROWS`).
PAGE = kit.PAGE_ROWS
#: The table's columns as the prototype's colgroup writes them (`proto/pages/operasyon-musteri.html`'s `#mstRecent`): the PR
#: takes the rest; then Yazılan / bekletilen, Model maliyeti, Zaman (`kit.COL_WIDTHS`). (Tahsil edilen stood before Model
#: maliyeti until nothing was charged: cleanup 8d of the own-key program.)
COLUMNS = ("", "168px", "132px", "120px")


def filters(params: Mapping[str, str]) -> tuple[str, str, str]:
    """`(status, repo, q)`: the list's filters as an address writes them, read once for the page and its CSV — an ending
    `records.REVIEW_STATUS_WHERE` holds or none, the repository, and the search as every search box reads it
    (`records.search_text`), the console's readings of the same three. (Ödeme's ledger day was a fourth, until nothing was
    charged: cleanup 8d of the own-key program.)"""
    status = (params.get("status") or "").strip()
    return (status if status in records.REVIEW_STATUSES else "", (params.get("repo") or "").strip(),
            records.search_text(params.get("q")))


def table_head() -> list:
    """The operator's review table's header (`#mstRecent`'s `<thead>`): PR · Yazılan / bekletilen · Model maliyeti (left out
    of a narrow row) · Zaman, the figures right-aligned."""
    return [(tx("PR"), ""), (tx("Written / held"), "num"), (tx("Model cost"), "num narrow-hide"), (tx("Time"), "num")]


def ending(r: ReviewRow) -> str:
    """The pill a review wears for how it ended when it did not end as a review — the console's row's own
    (`console_reviews.ending`), with the key the record stored on its tooltip: the operator's vocabulary, never the pill's
    text."""
    return console_reviews.ending(r, key_tip=True)


def figure(value: Any) -> str:
    """A dollar figure with its exact amount on a focusable tooltip (§6.1); "—" for one nothing measured."""
    if value is None:
        return kit.e(fmt.usd(None))
    return f'<span tabindex="0" data-tip="{kit.e(fmt.usd(value, 4, grouped=False))}">{kit.e(fmt.usd(value))}</span>'


def review_line(r: ReviewRow, *, href: str, title: Optional[str], now: dt.datetime, ending: str = "") -> str:
    """One review as the operator's table row (`#mstRecent`'s row): the PR cell (`console_reviews.pr_cell`), line 2 for a
    narrow card and the pair, the model cost (`narrow-hide`) and the moment. `ending` is the pill `ending` computed."""
    pills = ending
    marks = (console_reviews.partial_pill() if r.partial else "") + pills
    # LINE 2 NAMES THE PULL REQUEST ONLY UNDER A TITLE, as the console's row: a row without one stands on its number.
    line2 = f'<span class="narrow-only l2-repo">{kit.e(r.repo)} · #{int(r.pr)}</span>' if title else ""
    line2 += f'<span class="narrow-only l2-res">{marks}</span>' if marks else ""
    # WRITTEN IS WHAT THE PULL REQUEST SHOWS (`ReviewRow.shown`, `records.SHOWN_ON_PR`), held the rest of what was found: a
    # finding declined or stood down was published by the engine and written nowhere.
    held = max(int(r.found or 0) - int(r.shown or 0), 0)
    cell = console_reviews.pr_cell(r.repo, r.pr, title, href=href, partial=bool(r.partial), pills=pills)
    return (f'<tr data-href="{kit.e(href)}"><td class="td-pr">{cell}</td>'
            f'<td class="td-sh num">{line2}{kit.pair(int(r.shown or 0), held)}</td>'
            f'<td class="num narrow-hide">{figure(r.dollars)}</td>'
            f'<td class="td-when num">{fmt.moment(r.created_at, now=now)}</td></tr>')


def page(*, login: str, here: str, days: int, listed: records.ReviewList, status: str, repo: str, q: str,
         now: dt.datetime) -> str:
    """The list (`console_reviews.reviews_page`) from what the route read (`listed`, `records.review_list` over `PAGE` rows),
    under the filters the address asked for. The way back is the account's Özet on the list's own period.

    NO ROW HAS A TITLE, AND NONE WAS ASKED FOR (D1): `titles` is `{}`, so every row heads with "repo · #PR" — never `None`,
    which is the console's "GitHub did not answer" and would draw the foot that says a read failed."""
    return console_reviews.reviews_page(
        here=here, days=days, rows=[ReviewRow.of(row) for row in listed.rows], titles={}, ending=ending,
        total=listed.total, page_no=listed.page_no, pages=listed.pages,
        counts=listed.chips, status=status, repo=repo, repos=listed.repos, q=q,
        csv_href=console_reviews.csv_href(here, days, repo, status, q), now=now, page_size=PAGE,
        route=ROUTE, back=(login, f"{here}?days={int(days)}"), row=review_line, head=table_head(), cols=list(COLUMNS))


# --- the operator's review page (Task 14) -------------------------------------------------------------------------------

#: The operator's review page's route (`review_page`'s `data-route`).
REVIEW_ROUTE = "operasyon-inceleme"
#: "Aşamaya göre maliyet"'s columns for one review: the stage takes the rest; then Çağrılar, Model maliyeti and the share,
#: whose head is the longest ("toplamın yüzdesi", Özet's card measured it: 96px cut it).
STAGE_COLUMNS = ("", "96px", "132px", "144px")


def stage_text(key: str) -> str:
    """A stage of a review that died, in words: every stage `review.py` records in `lens_failures` beside the agents, and the
    look's own label (`look/pipeline.LABEL`, the stage v0.109's reviews run). A key this table does not know is "another
    stage of the review" — NEVER THE KEY, which is the operator's tooltip and nobody's text (design-spec §6.7). ONE TABLE for
    Etkinlik's count (`admin_overview`) and a review's own page (`dead_agents`); it moved here from `admin_overview` in
    Task 14, because this leaf may not import that one (which imports `admin_account`, which imports this)."""
    words = {
        "semantic_dedup": tx("merging duplicate findings"), "judgment_dedup": tx("judging duplicate findings"),
        "union_j1": tx("judging the two finders' findings"), "union_refill": tx("adding the second finder's findings"),
        "judgment_lens_router": tx("choosing the agents"),
        "judgment_severity_ceiling": tx("checking the findings' severity"),
        "look": tx("reading the whole pull request"),
    }
    return words[key] if key in words else tx("another stage of the review")


def tally_by_reason(not_shown: Iterable[tuple[Any, Any]], *, why: Callable[[Any, Any], str]) -> list[tuple[str, int]]:
    """`(held_by, severity)` of every finding not shown → `[(words, how many)]`, ONE ROW A REASON in `why`'s words — the
    operator's (`panel._not_shown_why`, which the route hands in: this leaf may not import `panel`) — the most first, a tie in
    the order the findings came."""
    counts: dict[str, int] = {}
    for held_by, severity in not_shown:
        said = why(held_by, severity)
        counts[said] = counts[said] + 1 if said in counts else 1
    return sorted(counts.items(), key=lambda reason: -reason[1])


def dead_agents(failures: Any) -> str:
    """"Çalışmayan ajanlar" for one review (§6.2; `panel._dead_lenses` drew it on the old Reviews tab's rows): what the
    review's `usage.lens_failures` recorded (`records.review_for`'s `review[13]`: `[label, reason]` pairs, or a bare label)
    as a section with one list row an entry — AN AGENT BY ITS NAME (`badges.agent_of`), never the lens key, and a stage of
    the review in words (`stage_text`), never its key — the vendor's reason on the row's focusable tooltip, ESCAPED: it is
    a vendor's text, 179 characters of JSON with braces and quotes in the real case, and the reason it could not stay in a
    markdown comment. A stage's tooltip leads with its key, the operator's word for it. THE HEADING NAMES WHAT THE LIST
    HOLDS: agents, stages, or both (Task 14's review).

    A DEAD UNIT IS NO AGENT: a unit's label (`look/labels.is_unit_label`) is its files, which the page's notice names
    (`panel._review_notice`), so it draws no row here. `""` when no agent and no stage died — the section is then not drawn,
    and never says that every agent ran."""

    if failures and not isinstance(failures, (list, tuple)):
        failures = [failures]
    rows, agents, stages = [], 0, 0
    for entry in failures or ():
        label, why = (entry[0], entry[1] if len(entry) > 1 else "") if isinstance(entry, (list, tuple)) and entry \
            else (entry, "")
        label = label if isinstance(label, str) else ""
        if is_unit_label(label):
            continue
        name, title = badges.agent_of(label)
        agent = title in badges.AGENTS
        agents, stages = agents + agent, stages + (not agent)
        word = name if agent else stage_text(label)
        reason = "" if why is None else str(why)
        tip = reason if agent else ": ".join(part for part in (label, reason) if part)
        rows.append(kit.lrow(f'<span tabindex="0" data-tip="{kit.e(tip)}">{kit.e(word)}</span>' if tip else kit.e(word)))
    if not rows:
        return ""
    heading = (tx("Agents and stages that failed to run") if agents and stages else
               tx("Stages that failed to run") if stages else tx("Agents that failed to run"))
    return kit.section(heading, kit.card("".join(rows), kind="list"), id="opi-h-dead")


def _row(label: str, value_html: str, *, why: bool = False) -> str:
    """One `label · value` row of a card, its value markup; `why` is a reason's row, set in under the count it explains."""
    return f'<div class="sum-row{" why" if why else ""}"><span>{kit.e(label)}</span><b>{value_html}</b></div>'


def stage_card(stages: list[dict], *, total: Any, recorded: bool, closed_early: bool, resettled: bool) -> str:
    """"Aşamaya göre maliyet" for one review: a row a stage of the bill (`stages`, `{"stage", "dollars", "calls"}` in
    `Bill.STAGES` order, as `metrics.cost_by_stage` writes a row) — its word (`price_words.stage_word`) with its key on a
    focusable tooltip only, "fiyatlanmadı" beside one that ran and could not be priced — its calls (a wide row's), what it
    cost with its exact figure on a focusable tooltip, and its share of the priced total (`metrics.stage_shares`, the one
    share rule); "—" for a stage nobody priced, never $0,00. Under it the review's whole cost (`total`) and, when the bill
    closed early or was priced twice, the sentence that says what the figures are.

    A REVIEW FROM BEFORE THE STAGE RECORD (`recorded` False: its `usage` carries no `stages`) says "Döküm kaydedilmemiş." —
    a table built from nothing would show a split nobody measured."""
    head = [(tx("Stage"), ""), (tx("Calls"), "num narrow-hide"), (tx("Model cost"), "num"), (tx("% of total"), "num")]
    lines = []
    for r, share in metrics.stage_shares(stages):
        unpriced = " " + kit.pill(tx("unpriced")) if r["dollars"] is None else ""
        calls = "—" if r["calls"] is None else fmt.number(r["calls"])
        lines.append(f'<tr><td class="td-pr"><span tabindex="0" data-tip="{kit.e(r["stage"])}">'
                     f'{kit.e(price_words.stage_word(r["stage"]))}</span>{unpriced}</td>'
                     f'<td class="num narrow-hide">{kit.e(calls)}</td><td class="td-cost num">{figure(r["dollars"])}</td>'
                     f'<td class="td-when num">{kit.e(fmt.percent(None if share is None else 100 * share))}</td></tr>')
    facts = [f"{kit.e(tx('Total'))} {figure(total)}"] if total is not None else []
    if closed_early:
        facts.append(kit.e(tx("This bill closed early — the review did not settle normally, so the total above is a floor, "
                              "not the whole review.")))
    if resettled:
        facts.append(kit.e(tx("This review was priced twice — the charge is the FIRST settlement and the breakdown above is "
                              "the SECOND, more complete, reading.")))
    foot = kit.card_foot(facts) if facts else ""
    if not recorded:
        return kit.card(kit.empty(tx("No breakdown recorded."), icon="inbox"), foot=foot)
    return kit.card(kit.table(head, lines, caption=tx("Cost by stage"), cols=list(STAGE_COLUMNS)) + foot, kind="tbl")


def sections(*, dead: str, stages: list[dict], total: Any, recorded: bool, closed_early: bool, resettled: bool,
             after: list[tuple[str, str]]) -> str:
    """How a review ran and what came of it, under its figures (`review_page(extra=…)`): what did not run (`dead`,
    `dead_agents`' section, `""` when nothing died); "Aşamaya göre maliyet" (`stage_card`); and "İncelemeden sonra",
    `(label, value markup)` rows the route read off the review — the pull request's merge (an early one in the warning
    tone), what was addressed of what was shown, the summary comment's thumbs and its way to GitHub. WHY WHAT WAS NOT SHOWN
    WAS HELD is the details' tally (`_details`), one row a reason."""
    out = dead
    out += kit.section(tx("Cost by stage"), stage_card(stages, total=total, recorded=recorded, closed_early=closed_early,
                                                       resettled=resettled), id="opi-h-stages")
    out += kit.section(tx("After the review"), kit.card('<div class="sum">' + "".join(_row(k, v) for k, v in after)
                                                        + "</div>"), id="opi-h-after")
    return out


def review_page(*, review: Any, outcomes: list[records.FindingOutcome], here: str, now: dt.datetime, details: list,
                advice: str, notice: str, ending: str, status_tip: str, duration: str, nothing_found: str,
                why: Callable[[Any, Any], str], extra: str) -> str:
    """One review as the operator reads it, from a `records.review_for` row and what became of its findings (`outcomes`,
    `records.finding_outcomes`): the title row, whose heading is "repo · #PR" (the panel never asks GitHub for a title) and
    whose way back is the account's list; the page's one `notice`; three figures — proposed by class, posted, held; `extra`
    (`sections`); and the review's details (`_details`).

    NO FINDING IS DRAWN, and no line stands where the list was: the findings are read where the customer reads them.

    `ending` is Durum's words and `status_tip` its tooltip, the key a settled review stored; `duration` how long the review
    took (`""` unmeasured, and then left out, never dashed); `nothing_found` what a review that proposed nothing says; `why`
    a not-shown finding's reason in words; `details` and `advice` as `panel._review_details` answers them."""
    rid, repo, pr, sha, created, completed = (review[0], str(review[1]), int(review[2]), str(review[3] or ""), review[4],
                                              bool(review[7]))
    state = (f'<span tabindex="0" data-tip="{kit.e(status_tip)}">{kit.e(ending)}</span>' if status_tip
             else kit.e(ending))
    meta = kit.meta([(tx("Time"), fmt.moment(created, now=now)), *([(tx("Took"), kit.e(duration))] if duration else []),
                     (tx("Commit"), kit.e(sha[:7])),
                     (tx("Product"), kit.e(products.review_product(review[17] if len(review) > 17 else None))),
                     (tx("Status"), state), (tx("Review ID"), kit.e(rid))])
    opens = (f'<a class="btn btn-secondary" href="{kit.e(f"https://github.com/{repo}/pull/{pr}")}" target="_blank" '
             f'rel="noopener">{kit.e(tx("Open the pull request on GitHub"))}{use("arrow-up-right", size=16)}'
             f'<span class="sr">{kit.e(tx(" (opens in a new tab)"))}</span></a>')
    top = kit.title_row(kit.h1(f"{repo} · #{pr}"), back=(language.t("nav.reviews"), f"{here}?tab=reviews"), actions=opens,
                        meta=meta)
    posted = [f for f in outcomes if records.shown_on_pr(f.published, f.held_by)]
    held = [f for f in outcomes if not records.shown_on_pr(f.published, f.held_by)]
    if outcomes or completed:
        classes = [badges.severity_word(f.severity) for f in outcomes]
        ups = [int(f.reaction_up) for f in posted if f.reaction_up is not None]
        reacted = tx("{n} positive reactions", n=fmt.number(sum(ups))) if ups else tx("no reaction yet")
        figures = kit.metrics([
            kit.metric(tx("Proposed"), fmt.number(len(outcomes)),
                       kit.class_counts(*(classes.count(w) for w in (badges.BLOCKING, badges.MINOR, badges.SUGGESTION)))),
            kit.metric(tx("Posted on the pull request"), fmt.number(len(posted)), reacted if posted else ""),
            kit.metric(tx("Held"), fmt.number(len(held)), tx("all posted") if outcomes and not held else "")])
        body = figures + ("" if outcomes else kit.card(kit.empty(nothing_found, icon="inbox")))
    else:
        # A REVIEW THAT DID NOT COMPLETE COUNTED NOTHING: one card in its ending's words, no figure nobody took.
        body = kit.card(kit.empty(ending, icon="inbox"))
    return kit.page(REVIEW_ROUTE, top + notice + body + extra + _details(
        rid, details, advice, proposed=len(outcomes), posted=len(posted),
        held=tally_by_reason(((f.held_by, f.severity) for f in held), why=why)))


def _details(rid: Any, details: list, advice: str, *, proposed: int, posted: int, held: list[tuple[str, int]]) -> str:
    """İnceleme ayrıntıları: how the review ran, the measurements its record carries (`details`, `(label, value markup)`) and
    the one sentence of `advice`; then proposed, posted and held, with why under what was held (`held`, `tally_by_reason`'s
    rows, which add up to it); and the review's id."""
    lines = "".join(_row(label, value) for label, value in details)
    lines += _row(tx("Proposed"), kit.e(fmt.number(proposed)))
    lines += _row(tx("Posted on the pull request"), kit.e(fmt.number(posted)))
    lines += _row(tx("Held"), kit.e(fmt.number(sum(n for _said, n in held))))
    lines += "".join(_row(said, kit.e(fmt.number(n)), why=True) for said, n in held)
    hint = f'<p class="sum-hint">{kit.e(advice)}</p>' if advice else ""
    rid_line = f'<p class="sum-id">{kit.e(tx("Review ID"))} <span>{kit.e(rid)}</span></p>'
    return kit.section(tx("Review details"), kit.card(f'<div class="sum">{lines}</div>{hint}{rid_line}'),
                       id="ind-h-details")
