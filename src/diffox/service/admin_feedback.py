"""Geri bildirim (`/admin/back`), the operator's page of what readers said about the findings, and the noisy-agent rule (premium panels S5, Tasks 13 and 14).

A LEAF MODULE: it imports none of `ui`, `console`, `panel`, so a page body is a pure renderer of what the route read and handed over.

THE FIGURES ARE REACTIONS AND THE ROWS ARE FINDINGS, and the page says which. One standing comment carries a count of each thumb
(`records.one_row_per_comment_sql`'s unit, one vote per comment), so the three figures and the class rows count thumbs, over the
three classes the customer sees, and the feed lists the comments somebody reacted to, one row each. A stored severity no class
reads is in neither the figures nor the rows, and the page says it nowhere. A window no scan reached is "—", never 0; a window
that was scanned and nobody reacted in is 0 (`metrics.reactions_fleet` keeps the two apart, and so does this page).

THE NOISY RULE (`agent_state`, `noisy`) IS ONE RULE WITH TWO READERS: the category section marks the rows it names, and Genel bakış'
priority row (Task 14) counts the same list.
"""
from __future__ import annotations

import datetime as dt
from typing import NamedTuple, Optional

from diffox.comment import badges
from diffox.service import admin_overview, admin_queue, fmt, kit, language, metrics
from diffox.service.language import tx
from diffox.service.sprite import use

ROUTE = "operasyon-geri-bildirim"
#: The one window the page reads, named in its lede; the previous window is the same span before it (`before=DAYS`).
DAYS = admin_overview.OVERVIEW_DAYS
#: How many rows the feed opens with and each "Daha fazla göster" adds: the prototype's.
BATCH = 8
#: HOW MANY BATCHES THE FEED WILL SHOW AT MOST, a call: `?n=` is read by `admin_queue.shown_of`, which also wants the view's total, and
#: the feed's total is not known before it is read. A reader who keeps asking for more gets this many batches and no more, so an
#: address like `?n=999999999` cannot make the page read the whole table.
MAX_BATCHES = 50
_ASK_CEILING = BATCH * MAX_BATCHES

#: Two JUDGEMENT thresholds, not measurements — CLAUDE.md's own distinction between a recorded fact and a call made
#: about it, so the sentence saying so sits with them (`health_note`). `RATED_FLOOR` is another review product's floor
#: for "not enough votes to trust a rate" and this repository's book page distrusts a sample under `pricing.MIN_SAMPLE`
#: (20 reviews) in the same direction — a different population, so a different number. `DOWN_FLOOR` is that product's
#: second number, unchanged: fewer 👎 than this has not said enough to call an agent noisy, however lopsided the ratio
#: against 👍 already looks.
RATED_FLOOR = 5
DOWN_FLOOR = 3

_CLASSES = (badges.BLOCKING, badges.MINOR, badges.SUGGESTION)


def agent_state(published: int, up: Optional[int], down: Optional[int]) -> str:
    """One agent's health as a single word — FIRST MATCH WINS:

        not scanned  -- up is None or down is None       (no reaction scan has reached it)
        quiet        -- published == 0                    (nothing to rate; no denominator)
        too few      -- up + down < RATED_FLOOR           (rated, but too thin to trust)
        noisy        -- down >= DOWN_FLOOR and down > up  (readers are pushing back)
        healthy      -- none of the above

    Before this word, a lens with 2 rated reactions at 50% down and one with 40 at 50% down drew identical cells, and an agent no
    scan had reached sat beside one that published nothing this window. `published`, `up`, `down` are one row of
    `metrics.votes_by_lens_fleet` (grouped by name, `by_category`), so the word and the row it stands on cannot name two agents.

    ORDER IS THE CONTRACT: a row can satisfy `not scanned` and `quiet` at once (`published == 0` with `up`/`down` both `None`), and
    `not scanned` must win — a lens no scan has reached is missing an earlier, more basic fact than one that scanned clean and
    simply had nothing published. `quiet` wins over what would otherwise be `healthy` or `too few`: a zero denominator is not a
    rate. THE TWO INEQUALITIES ARE STRICT ON PURPOSE: `up + down == RATED_FLOOR` is enough to judge (`<`, never `<=`), and
    `down == up` is never noisy however high either side is (`down > up`, never `down >= up`) — a tie is agreement split down the
    middle, not readers pushing back."""
    if up is None or down is None:
        return "not scanned"
    if published == 0:
        return "quiet"
    if up + down < RATED_FLOOR:
        return "too few"
    if down >= DOWN_FLOOR and down > up:
        return "noisy"
    return "healthy"


def health_note() -> str:
    """The two thresholds in one sentence, read live from `RATED_FLOOR` and `DOWN_FLOOR` and never typed a second time."""
    return tx("Health: fewer than {floor} rated reactions reads too few to trust; "
              "{down} or more 👎 outnumbering 👍 reads noisy.", floor=RATED_FLOOR, down=DOWN_FLOOR)


def by_category(rows: list) -> list[tuple[str, int, Optional[int], Optional[int]]]:
    """`(name, published, up, down)` per CATEGORY from `metrics.votes_by_lens_fleet`'s `(lens, published, up, down)` rows: a
    category lens (`badges.lite_category`, what today's engines write) that our tables name (`badges.LITE_CATEGORIES`), through
    `badges.agent_of`'s word, so two lenses that share a word are one row. `up`/`down` sum the rows a scan has reached and are `None` only where none was — an unscanned
    row adds nothing and is never read as a zero. THE ONE GROUPING the section draws its rows from and `noisy` judges by.

    ONLY CATEGORIES ARE COUNTED: an older engine's agent and a finding filed with no lens are not a
    category, and until they aged out of the window they stood beside today's categories under one heading that called every
    row an agent. A category no word of ours names is left out too: `agent_of` reads it as "—", and a row named "—" — noisy,
    in the overview's line — would tell the operator nothing. The feed and the figures above still read every reaction."""
    lang = language.current()
    grouped: dict[str, list] = {}
    for lens, published, up, down in rows:
        if badges.lite_category(lens) not in badges.LITE_CATEGORIES:
            continue
        name = badges.agent_of(str(lens), lang)[0]
        got = grouped.setdefault(name, [0, None, None])
        got[0] += int(published)
        if up is not None and down is not None:
            got[1] = int(up) + (got[1] or 0)
            got[2] = int(down) + (got[2] or 0)
    return [(name, g[0], g[1], g[2]) for name, g in grouped.items()]


def noisy(rows: list) -> list[tuple[str, int, int]]:
    """`(name, down, up)` of every category `agent_state` calls noisy, the most 👎 first and the name breaking a tie — the old signal's
    list, read by this page's Kategoriye göre and by Genel bakış' priority row, so the two cannot name two sets."""
    found = [(name, int(down), int(up)) for name, published, up, down in by_category(rows)
             if agent_state(published, up, down) == "noisy"]
    return sorted(found, key=lambda item: (-item[1], item[0]))


def unread(rows: list) -> bool:
    """True when published findings exist in the window and NO row of `metrics.votes_by_lens_fleet` has a scan reading (`up` is
    `None` for every row): the scan read nothing at all. An empty answer is a window with nothing published, which is no instrument
    failing. A row exists only for a lens with published findings or with votes, and a lens with votes has an `up`, so every row
    unread means every row published."""
    return bool(rows) and all(up is None for _lens, _published, up, _down in rows)


class Foot(NamedTuple):
    """What the class card's foot says, read by the route: `shown` is `metrics.totals`' `shown` — what reached the pull request,
    which is what this page's reactions were given to — and not its `published`, the engine's word, which includes findings kept
    off it. `agent_failures` is the AGENTS among the lens failures (a stage outage such as `semantic_dedup` is not one), `None`
    when the read failed."""
    shown: int
    addressed: int
    judged: int
    agent_failures: Optional[int]


def _sums(window: dict) -> Optional[tuple[int, int]]:
    """`(up, down)` over the three classes of a `metrics.reactions_fleet` answer, `None` for a window no scan reached."""
    if not window:
        return None
    return (sum(window[c][0] for c in _CLASSES if c in window), sum(window[c][1] for c in _CLASSES if c in window))


def _previous(value: Optional[str]) -> str:
    if value is None:
        return tx("previous {days} days: no data", days=fmt.number(DAYS))
    return tx("previous {days} days: {n}", days=fmt.number(DAYS), n=value)


def figures(this: dict, before: dict) -> str:
    """The three metric cards. Olumlu and Olumsuz are the thumbs of the three classes (the rows below add up to them); Olumlu oranı
    is up ÷ (up + down) over the same three, "—" where nothing was rated. Each sub-line is the previous window, "veri yok" where it
    was never scanned (and, for the rate, where nothing in it was rated) — never a 0 nobody counted."""
    now, then = _sums(this), _sums(before)
    up, down = (None, None) if now is None else now
    days = fmt.number(DAYS)
    rated_now = None if now is None or not sum(now) else fmt.share(up, up + down)
    rated_then = None if then is None or not sum(then) else fmt.share(then[0], sum(then))
    return kit.metrics([
        kit.metric(tx("Positive"), "—" if up is None else fmt.number(up),
                   _previous(None if then is None else fmt.number(then[0])),
                   info=(tx("Thumbs-up on the comments of the findings written to pull requests in the last {days} days, one "
                            "vote per comment, in the three classes below.", days=days),
                         tx("How are positive reactions counted?"))),
        kit.metric(tx("Negative"), "—" if down is None else fmt.number(down),
                   _previous(None if then is None else fmt.number(then[1])),
                   info=(tx("Thumbs-down on the comments of the findings written to pull requests in the last {days} days, "
                            "one vote per comment, in the three classes below.", days=days),
                         tx("How are negative reactions counted?"))),
        kit.metric(tx("Positive rate"), "—" if rated_now is None else rated_now, _previous(rated_then),
                   info=(tx("A reaction rate is not an accuracy score. It is the positive ones out of the positive and negative "
                            "reactions of the three classes only ({critical}, {warning}, {suggestion}), so it can differ from "
                            "“{useful}” on {activity}, which counts every thumb.",
                            critical=kit.class_word(badges.BLOCKING), warning=kit.class_word(badges.MINOR),
                            suggestion=kit.class_word(badges.SUGGESTION), useful=tx("Found useful"),
                            activity=language.t("view.activity")),
                         tx("What does the positive rate measure?")))])


def _sub(up: int, rated: int) -> str:
    """"80 tepkiden 75'i olumlu": the count of the reactions, then how many were positive, as the language says a part of a whole."""
    return tx("{up} of {rated} reactions are positive", up=fmt.possessive(up, fmt.number(up)), rated=fmt.number(rated))


def _row(title_html: str, got: Optional[tuple[int, int]], *, unread: str, thin: bool = False) -> tuple[str, str, float, str]:
    """One bar row `(title, sub, share, figure)`. `got` is `(up, down)`, `None` for a class no scan reached (`unread` says so);
    a class read with nothing rated says that, and neither has a rate, a bar or a zero. `thin` is a row whose population can be too
    small to trust (a category): under `RATED_FLOOR` rated reactions it keeps its counts and says "few reactions" in place of a
    rate and a bar, so two thumbs at 50% do not read like two hundred."""
    if got is None:
        return title_html, unread, 0.0, "—"
    up, down = got
    if not up + down:
        return title_html, tx("no reaction yet"), 0.0, "—"
    if thin and up + down < RATED_FLOOR:
        return title_html, _sub(up, up + down), 0.0, tx("few reactions")
    return title_html, _sub(up, up + down), up / (up + down), fmt.share(up, up + down)


def _foot(foot: Foot) -> str:
    changed = (f"<b>{kit.e(fmt.number(foot.addressed))} / {kit.e(fmt.number(foot.judged))}</b>" if foot.judged
               else "<b>—</b>")
    written = tx("1 finding written") if foot.shown == 1 else tx("{n} findings written", n=fmt.number(foot.shown))
    if foot.agent_failures is None:
        failed = kit.e(tx("agents that did not run: not read"))
    else:
        n = foot.agent_failures
        failed = kit.e(tx("1 agent did not run") if n == 1 else tx("{n} agents did not run", n=fmt.number(n)))
    caveat = kit.info(tx("A change seen does not confirm the defect was fixed. Open pull requests and findings that could not be "
                         "judged are not in this ratio's denominator."), name=tx("What does this ratio measure?"))
    return kit.card_foot([f"{kit.e(tx('Changed before merge'))} {changed} {caveat}", kit.e(written), failed])


def classes(this: dict, foot: Foot) -> str:
    """"Sınıfa göre": a row per class the customer sees — the pill of its name, the count of its reactions and how many were
    positive, the rate as the bar and the figure. The card's foot holds what the merge showed and what the page counted."""
    suggestion_tip = tx("Suggestions are not written to pull requests; this rate is from the reactions to suggestions written "
                        "earlier.")
    rows = []
    for word in _CLASSES:
        title = kit.pill(kit.class_word(word), tone=kit.SEVERITY_TONE[word])
        if word == badges.SUGGESTION:
            title += kit.info(suggestion_tip, name=tx("Where does the suggestion rate come from?"))
        got = None if word not in this else (this[word][0], this[word][1])
        rows.append(_row(title, got, unread=tx("no reaction has been read for this class yet")))
    tip = tx("Reactions to the comments of the findings written in the last {days} days, one vote per comment, by the class "
             "the customer sees. The three rows add up to the figures above.", days=fmt.number(DAYS))
    card = kit.card(kit.bar_list(rows, label=tx("By finding class"), titles_html=True), foot=_foot(foot), kind="list")
    return kit.section(tx("By finding class"), card, id="gb-h-class", info=(tip, tx("How are the classes counted?")))


def category_section(rows: list) -> str:
    """"Kategoriye göre": the same bar list per category (`by_category`: today's engines' categories alone) over
    `metrics.votes_by_lens_fleet`, the same unit — one vote per standing comment. A row marked "gürültülü" is one `noisy` names.
    A category no scan reached has no row: nobody was asked, and a row of dashes for every unread lens would say nothing."""
    flagged = {name for name, _down, _up in noisy(rows)}
    lines = []
    for name, _published, up, down in sorted(by_category(rows), key=lambda r: (-((r[2] or 0) + (r[3] or 0)), r[0])):
        if up is None or down is None:
            continue
        title = kit.e(name) + (" " + kit.pill(tx("noisy"), tone="attn") if name in flagged else "")
        lines.append(_row(title, (up, down), unread="", thin=True))
    tip = (tx("Reactions to the comments of the findings written in the last {days} days, by the category of the finding, "
              "one vote per comment. A finding of an unknown class is not in the rows above and is counted here.",
              days=fmt.number(DAYS)) + " " + health_note())
    # AN EMPTY SECTION SAYS WHICH EMPTY IT IS: reactions the scan read on lenses `by_category` leaves
    # out — an older engine's agents, in the window after the look went live — are on the feed and in the figures above, so
    # "nothing read" under them would contradict the page.
    read_elsewhere = any(up is not None and down is not None and (up or down) for _lens, _published, up, down in rows)
    empty = (tx("None of the reactions read in this window is on a finding category") if read_elsewhere
             else tx("No reaction has been read yet"))
    body = (kit.card(kit.bar_list(lines, label=tx("By finding category"), titles_html=True), kind="list") if lines
            else kit.card(kit.empty(empty, icon="thumbs-up")))
    return kit.section(tx("By finding category"), body, id="gb-h-category", info=(tip, tx("How are the categories counted?")))


def _thumbs(up: int, down: int) -> str:
    """Each thumb that is not zero with its count, and one sentence for a screen reader ("2 olumlu, 1 olumsuz")."""
    seen, said = [], []
    if up:
        seen.append(f'<span class="react">{use("thumbs-up", size=16)}<span aria-hidden="true">{kit.e(fmt.number(up))}</span></span>')
        said.append(tx("{n} thumbs up", n=fmt.number(up)))
    if down:
        seen.append(f'<span class="react">{use("thumbs-down", size=16)}<span aria-hidden="true">{kit.e(fmt.number(down))}</span></span>')
        said.append(tx("{n} thumbs down", n=fmt.number(down)))
    return f'{" ".join(seen)}<span class="sr">{kit.e(", ".join(said))}</span>'


def _feed_row(r: metrics.ReactionRow, *, now: dt.datetime, base: str) -> str:
    """One standing comment: its category and where it stands (linking to the finding on the operator's review page, never its text),
    the repository and pull request, each non-zero thumb with its count, and when the scan read it (`—` where no reading is stamped)."""
    href = f"{base}/admin/i/{int(r.iid)}/r/{r.review_id}#f-{int(r.seq)}"
    word = badges.agent_of(str(r.lens or ""), language.current())[0]
    seen = fmt.moment(r.seen, now=now) if r.seen is not None else "—"
    return (f'<tr><td class="td-pr"><a class="pr-link" href="{kit.e(href)}">{kit.e(word)}</a>'
            f'{kit.cell_sub(kit.where(r.file, r.line))}</td>'
            f'<td class="td-repo"><span class="pr-no">{kit.e(r.repo)} · </span>#{int(r.pr)}</td>'
            f'<td class="td-cost num">{_thumbs(r.up, r.down)}</td><td class="td-when num">{seen}</td></tr>')


def shown_of(asked: str) -> int:
    """How many feed rows an address asks for: `BATCH` unless `?n=` names a positive number (`admin_queue.shown_of`'s one reading)."""
    return admin_queue.shown_of(asked, _ASK_CEILING, batch=BATCH)


def feed(recent: list, *, shown: int, now: dt.datetime, base: str) -> str:
    """"Son tepkiler": one row per standing comment somebody reacted to, newest read first, `shown` of the `recent` the route read
    (it asked for one more, to know whether there is more). The time is when the scan READ the comment, not when somebody clicked."""
    rows = [_feed_row(r, now=now, base=base) for r in recent[:shown]]
    head = [(tx("Finding"), ""), (tx("Repo · PR"), ""), (tx("Reactions"), "num"), (tx("Time"), "num")]
    table = kit.table(head, rows, caption=tx("Latest reactions"), cols=["", "232px", "120px", "144px"],
                      empty=kit.empty(tx("No comment has a reaction in this window."), icon="thumbs-up"))
    left = len(recent) > shown
    more = kit.more(f"{base}/admin/back?n={shown + BATCH}" if left and shown < _ASK_CEILING else None, label=tx("Show more"))
    if left and shown >= _ASK_CEILING:
        # THE BOUND IS SAID, NOT HIDDEN: without the link and without this line the feed would end as if it held nothing more.
        more = kit.card_foot([kit.e(tx("Showing the newest {n} reactions.", n=fmt.number(shown)))])
    tip = tx("The comments of the findings written in the last {days} days that somebody reacted to, the one the scan read most "
             "recently first. Time is when the scan read the comment, not when somebody clicked. The figures above count "
             "reactions; the rows are findings, one row a comment.", days=fmt.number(DAYS))
    return kit.section(tx("Latest reactions"), kit.card(table + more, kind="tbl"), id="gb-h-recent",
                       info=(tip, tx("What is listed here?")))


def feedback_page(*, now: dt.datetime, base: str, this: dict, before: dict, recent: list, shown: int, foot: Foot,
                  categories: list) -> str:
    """Geri bildirim, top to bottom: the title and its lede (window named), the three figures, Sınıfa göre with its foot,
    Kategoriye göre, Son tepkiler. Pure: the route read `this` and `before` (`metrics.reactions_fleet` over the window and the one
    before it), `recent` (`metrics.recent_reactions`, one row more than `shown`) and `categories`
    (`metrics.votes_by_lens_fleet`), and handed them over."""
    lede = tx("Reactions to the findings written to pull requests in the last {days} days.", days=fmt.number(DAYS))
    heading = kit.title_row(kit.h1(tx("Feedback")), lede=lede)
    return kit.page(ROUTE, heading + figures(this, before) + classes(this, foot) + category_section(categories)
                    + feed(recent, shown=shown, now=now, base=base))
