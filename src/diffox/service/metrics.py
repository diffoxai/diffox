"""What the panels analyse: the aggregates behind every number on a dashboard page.

EVERY NUMBER HERE NAMES ITS WINDOW AND ITS DENOMINATOR (CLAUDE.md, "a number must be
published with the denominator it was computed over"): `days` is part of every call,
and a rate comes back as the pair it was computed from, never as a percentage alone.

A MISSING MEASUREMENT IS `None`, NEVER `0`: a median over no reviews is `None`, a runway
with no spend is `None`, and the page says "—" for both rather than a figure nobody
measured. Sums over nothing are `0`, which is what they are.

Read-only, one query per question, no commit. `today` is injectable so a test can put
the calendar where it needs it; the SQL side uses `now()` for the window and the Python
side fills the missing days of a series, because a day with no reviews is a day the
chart must still draw.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Iterable, NamedTuple, Optional

import psycopg.errors

from diffox.service import identity, reconcile, states
from diffox.service.states import CLAIM_TIER, CONSOLE_KINDS, DIARY_KINDS, IS_DIARY, NOT_WAITING

#: The windows a page offers. Ninety days is where a monthly customer sees a quarter.
WINDOWS = (7, 30, 90)


#: 🔴 ONE DENOMINATOR, AND THIS IS THE LINE THAT KEEPS IT ONE. `dollars` means two
#: different things across this table: on a review priced before the whole-cost change it
#: is the ENGINE'S own cost, and on one after it the engine plus translation, titles and
#: suggestions — measured at about a quarter more. A percentile or a ratio taken over both
#: describes a pipeline nobody ran, which is the shape CLAUDE.md refuses: a number must be
#: published with the denominator it was computed over. `usage->'stages' IS NOT NULL` is
#: exactly the rows whose `dollars` is the whole review, because `settle_price` writes that
#: key and nothing else does. The excluded rows are not lost; they are simply not a
#: measurement of this pipeline.
#:
#: WRITTEN ONCE AND JOINED ON (`cost_by_stage`'s `WHERE`). The margin and the cost percentiles the price books were held to
#: read it too, until nothing was charged (cleanup 8d of the own-key program).
WHOLE_COST = "r.usage->'stages' IS NOT NULL"
WHOLE_COST_ONLY = "AND " + WHOLE_COST + " "

#: A REVIEW THAT RAN ON THE OPERATOR'S KEYS (2026-11-25, step 4 of the own-key program). One on its account's own key
#: (`reviews.key_owner = 'customer'`) cost the operator nothing: its `dollars`, which stays on the row as what the review
#: cost whoever paid, went on the account's own Anthropic bill. Written once, because every figure below that says what
#: the models cost US asks it: the sums of our cost (`OUR_COST`), the stage and model splits of that cost (`cost_by_stage`,
#: `models_mix`), and the call ledger (`_CALLS`), which feeds the Models page and the fleet's spend — an own-key review's
#: calls went on the account's bill, never on our credit.
ON_OUR_KEYS = "r.key_owner IS NULL"
#: WHAT A REVIEW'S MODELS COST THE OPERATOR: its `dollars` on our keys, NULL where that is unmeasured as before, and a
#: KNOWN ZERO on its account's own key — never its `dollars`, which went on the account's own bill. The sums that read this
#: (`totals`, `daily`, `totals_by_installation`, `by_repo`, `fleet`) keep every review in their population, so an
#: own-key review counts as a review, costing us 0.
OUR_COST = f"(CASE WHEN {ON_OUR_KEYS} THEN r.dollars ELSE 0 END)"

def _days(days: int) -> int:
    return days if days in WINDOWS else 30


def _accounts(ids: list, scopes: Any) -> tuple[str, list]:
    """`ids` as one condition over `reviews r`: every repository of each, or — with `scopes` (`{installation_id: scope}`,
    `records.accounts_where`) — what each account's reader may read, an account `scopes` does not name being read as none."""
    if scopes is None:
        return "r.installation_id = ANY(%s)", [list(ids)]
    from diffox.service.records import NO_REPOSITORIES, accounts_where  # noqa: PLC0415 - imported where used

    return accounts_where({iid: scopes[iid] if iid in scopes else NO_REPOSITORIES for iid in ids})


def _scope(installation_id: Optional[int], repo: str = "") -> tuple[str, list]:
    """The `AND …` over `reviews r` a figure's statement is narrowed by, with its arguments: the installation, and one
    repository of it when `repo` names one (`""` is every repository)."""
    scope, args = ("", []) if installation_id is None else (" AND r.installation_id = %s", [installation_id])
    if repo:
        scope, args = scope + " AND r.repo = %s", [*args, repo]
    return scope, args


def totals(conn: Any, *, installation_id: Optional[int] = None, days: int = 30,
           before: int = 0, repo: str = "") -> dict:
    """The window's headline figures, each with what it was computed over.

    `before` shifts the window back by that many days — `totals(days=30, before=30)`
    is the previous 30 days, the comparison a change chip is computed against.

    `repo` narrows every figure to one repository of the scope (İncelemeler's repository control, the design of
    2026-11-14), the same clause in every statement below, so a figure never follows it alone; `""` is every one.
    """
    days = _days(days)
    scope, args = _scope(installation_id, repo)
    # THE UPPER BOUND ONLY FOR A SHIFTED WINDOW: `created_at < now()` would exclude a row
    # written in this very transaction (`now()` is transaction-stable), which is what a
    # test seeds and what a review finishing this second is.
    window = " AND r.created_at >= now() - make_interval(days => %s)"
    span: list = [days + before]
    if before:
        window += " AND r.created_at < now() - make_interval(days => %s)"
        span.append(before)
    row = conn.execute(
        f"SELECT count(*), coalesce(sum({OUR_COST}), 0), "
        "       count(*) FILTER (WHERE r.partial), "
        "       count(*) FILTER (WHERE NOT r.completed AND r.funnel->>'settled' IS NULL), "
        "       count(DISTINCT r.repo), "
        "       coalesce(sum(r.reaction_up), 0), coalesce(sum(r.reaction_down), 0), "
        "       percentile_cont(0.5) WITHIN GROUP (ORDER BY r.seconds), "
        "       percentile_cont(0.9) WITHIN GROUP (ORDER BY r.seconds), "
        # (WHAT THE WINDOW WAS CHARGED rode after this, until nothing was charged: cleanup 8d of the own-key program.)
        "       count(r.dollars) "
        "FROM reviews r WHERE TRUE" + window + scope, span + args).fetchone()
    # 🔴 ONE VOTE PER SUMMARY COMMENT, as the findings' tallies have always counted
    # (`records.one_vote_per_comment_sql`). Since 2026-10-12 every round of a pull request names the
    # SAME summary comment, and the thumbs loop reads it once per row — a sum over rows would count
    # one 👍 once per round. The newest row that was read speaks for the comment; a row naming no
    # comment speaks for itself.
    summary_up, summary_down = conn.execute(
        "SELECT coalesce(sum(d.reaction_up), 0), coalesce(sum(d.reaction_down), 0) FROM ("
        "  SELECT DISTINCT ON (coalesce(r.comment_id::text, r.review_id)) r.reaction_up, r.reaction_down "
        "  FROM reviews r WHERE r.reaction_up IS NOT NULL" + window + scope +
        "  ORDER BY coalesce(r.comment_id::text, r.review_id), r.created_at DESC) d",
        span + args).fetchone()
    # `published` IS THE ENGINE'S COUNT and stays so (the customer's Usage tab reads it, and `posted.py` says the operator's
    # `metrics` figures are the engine's byte for byte); `shown` is its sibling, what the pull request SHOWS
    # (`records.SHOWN_ON_PR`: published and no mark on it), which is what the operator's "gösterilen" counts.
    from diffox.service.records import SHOWN_ON_PR  # noqa: PLC0415
    found, published, shown = conn.execute(
        f"SELECT count(*), count(*) FILTER (WHERE f.published), count(*) FILTER (WHERE {SHOWN_ON_PR}) "  # noqa: S608
        "FROM findings f "
        "JOIN reviews r ON r.review_id = f.review_id WHERE TRUE" + window + scope,
        span + args).fetchone()
    # THE THUMBS ON FINDINGS, which is what "Found useful" counts since 2026-10-08 (the comment from scratch, K4).
    # The summary stopped asking, so `up`/`down` above — the summaries' own reactions, still recorded and still
    # shown on the review page — would read an ever smaller sample of old reviews. The question that is still
    # asked sits under each finding, and ONE derivation counts its answer everywhere else (the fleet's "What came
    # back" among them): ONE VOTE PER STANDING COMMENT, however many re-review rows hang on it. Same window and
    # scope as every figure here, so the tiles agree with each other.
    #
    # `None` WHEN NO COMMENT OF THE WINDOW WAS SCANNED: `one_vote_per_comment_sql` reads only rows a scan reached
    # (`reaction_up IS NOT NULL`), so an empty answer is "nobody was asked", and a figure that called it 0 would
    # say "0% found useful" about a review whose thumbs were never read (`CLAUDE.md`: a missing measurement is
    # `None`). A scanned comment nobody reacted to is a real `0`, and comes back as one.
    from diffox.service.records import one_vote_per_comment_sql  # noqa: PLC0415
    voted = conn.execute(one_vote_per_comment_sql(window + scope), span + args).fetchall()
    # ADDRESSED: the shown findings whose lines changed before the merge, over the shown
    # findings judged at all (`merged.py`). The held-back pair is the same question of the
    # findings the gate did NOT let through — the one number that says whether the gate
    # holds back real defects. Windowed on the review, like `found` and `published`.
    judged = conn.execute(
        "SELECT count(*) FILTER (WHERE f.published AND f.at_merge = 'changed'), "
        "       count(*) FILTER (WHERE f.published AND f.at_merge IN ('changed', 'unchanged')), "
        "       count(*) FILTER (WHERE NOT f.published AND f.at_merge = 'changed'), "
        "       count(*) FILTER (WHERE NOT f.published AND f.at_merge IN ('changed', 'unchanged')) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id WHERE TRUE" + window + scope,
        span + args).fetchone()
    settled = dict(conn.execute(
        "SELECT r.funnel->>'settled', count(*) FROM reviews r WHERE TRUE" + window + scope +
        " AND r.funnel->>'settled' IS NOT NULL GROUP BY 1", span + args).fetchall())
    # TIME TO MERGE, per PULL REQUEST and not per review: a pull request with three
    # pushes has three rows, and the clock runs from the FIRST review's creation to the
    # merge. Windowed on the MERGE, which is the event a reader asks about. `late` is
    # counted per review: one whose end (`created_at + seconds`) fell after the merge
    # was a review the author never waited for — the number that says whether the
    # review was fast enough to matter, and the one the market's "time to merge" hides.
    merged = conn.execute(
        "SELECT count(*), "
        "       percentile_cont(0.5) WITHIN GROUP (ORDER BY m.secs), "
        "       percentile_cont(0.9) WITHIN GROUP (ORDER BY m.secs), "
        "       coalesce(sum(m.late), 0) "
        "FROM (SELECT extract(epoch FROM max(r.merged_at) - min(r.created_at)) AS secs, "
        "             count(*) FILTER (WHERE r.completed AND r.seconds IS NOT NULL AND "
        "                    r.created_at + make_interval(secs => r.seconds::float) "
        "                      > r.merged_at) AS late "
        "      FROM reviews r WHERE r.merged_at IS NOT NULL"
        + window.replace("r.created_at", "r.merged_at") + scope +
        "      GROUP BY r.installation_id, r.repo, r.pr) m", span + args).fetchone()
    reviews = int(row[0])
    priced = int(row[9])
    return {
        "days": days, "reviews": reviews, "dollars": float(row[1]),
        "avg_dollars": (float(row[1]) / priced) if priced else None,
        "partial": int(row[2]), "running": int(row[3]), "repos": int(row[4]),
        "up": int(summary_up), "down": int(summary_down),
        "finding_up": sum(int(up) for _lens, up, _down in voted) if voted else None,
        "finding_down": sum(int(down) for _lens, _up, down in voted) if voted else None,
        "median_s": float(row[7]) if row[7] is not None else None,
        "p90_s": float(row[8]) if row[8] is not None else None,
        "found": int(found), "published": int(published), "shown": int(shown),
        "settled": {k: int(v) for k, v in settled.items()},
        "addressed": int(judged[0]), "judged": int(judged[1]),
        "held_addressed": int(judged[2]), "held_judged": int(judged[3]),
        "merged": int(merged[0]),
        "median_merge_s": float(merged[1]) if merged[1] is not None else None,
        "p90_merge_s": float(merged[2]) if merged[2] is not None else None,
        "late": int(merged[3]),
    }


def pull_requests_reviewed(conn: Any, *, installation_id: Optional[int] = None, days: int = 30, before: int = 0,
                           repo: str = "", scope: Any = None) -> int:
    """How many DISTINCT pull requests the window's reviews were of — the console's opening page's first figure (the design
    of 2026-11-14). `totals`' `reviews` counts a row per pushed commit, so a pull request pushed to five times is five
    there and one here.

    `totals`' OWN WINDOW AND SCOPE, written the way it writes them: `created_at` within the last `days`, `before` shifting
    the window back by that many days (and only then bounding it above, for `totals`' reason: a row written in this
    transaction is not before `now()`), every row of the installation whatever its ending. A pull request is its
    repository and its number, in its installation; one reviewed in this window and in the one before is counted in both.
    `repo` narrows it to one repository, as it narrows `totals` (`_scope`), and `scope` to the repositories the reader may
    read (`records.scope_where`; `None` is all of them)."""
    from diffox.service.records import scope_where  # noqa: PLC0415 - imported where used, as `search_reviews` does

    days = _days(days)
    where, args = _scope(installation_id, repo)
    narrowed, among = scope_where(scope)
    where += narrowed
    args = [*args, *among]
    window = " AND r.created_at >= now() - make_interval(days => %s)"
    span: list = [days + before]
    if before:
        window += " AND r.created_at < now() - make_interval(days => %s)"
        span.append(before)
    return int(conn.execute(
        "SELECT count(*) FROM (SELECT DISTINCT r.installation_id, r.repo, r.pr FROM reviews r WHERE TRUE"
        + window + where + ") p", span + args).fetchone()[0])


def daily(conn: Any, *, installation_id: Optional[int] = None, days: int = 30,
          today: Optional[dt.date] = None) -> list[dict]:
    """`{"day", "reviews", "dollars", "published"}` for every day of the window, oldest first — including the days with
    nothing, which a chart must still draw. `dollars` is what a review COST US (`OUR_COST`). A DICT AND NOT A TUPLE, so a
    reader names the figure it reads. (What each day was CHARGED rode beside it, for Kârlılık's band, until nothing was
    charged: cleanup 8d of the own-key program.)
    """
    days = _days(days)
    scope, args = _scope(installation_id)
    rows = conn.execute(
        "SELECT (r.created_at AT TIME ZONE 'UTC')::date AS day, count(*), "
        f"       coalesce(sum({OUR_COST}), 0), "
        "       coalesce(sum((SELECT count(*) FROM findings f "
        "                     WHERE f.review_id = r.review_id AND f.published)), 0) "
        "FROM reviews r WHERE r.created_at >= now() - make_interval(days => %s)" + scope +
        " GROUP BY 1", [days] + args).fetchall()
    by_day = {r[0]: {"reviews": int(r[1]), "dollars": float(r[2]), "published": int(r[3])} for r in rows}
    out = []
    for day in _calendar_days(days, today):
        point = by_day.get(day, {"reviews": 0, "dollars": 0.0, "published": 0})
        out.append({"day": day, **point})
    return out


def _calendar_days(days: int, today: Optional[dt.date]) -> list:
    """The UTC calendar days a window of `days` DRAWS, oldest first, ending with `today` — the real UTC
    date unless a caller places the labels.

    ONE SPAN FOR EVERY CHART (final review, I5): `daily` and `models_usage` fetch
    `now() − days` and keep the days in this list, so the window's partial first day — its hours
    before the first midnight drawn — is fetched and not drawn, the same way for both. A figure
    printed on a chart's card counts these days (the fleet card's split off
    `daily`), never the rolling `now() − days` that `totals` and `by_repo` read: a card that printed
    both was two windows, two denominators, in one card."""
    end = today if today is not None else dt.datetime.now(dt.timezone.utc).date()
    return [end - dt.timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def _fold(per: dict, top: int) -> dict:
    """A breakdown's keys ranked and folded: `{"keys", "values", "others", "others_count", "totals"}` from
    `per`, a key's value a day (Derli Toplu's stacked charts and the ranked lists beside them).

    BUSIEST FIRST, A TIE BROKEN BY THE KEY, so two reads of one window rank it one way; the first `top`
    are drawn and the rest fold into `others`, summed a day at a time — `None`, not a row of zeros,
    when nothing was folded, so no "others" row is drawn for nothing. `totals` keeps every key's sum,
    the folded ones too, so a list can say how many it hid. ONE DERIVATION, `models_usage`'s (final
    review, deferred minor 251: it was written out by hand twice, and the second copy left with its last page in premium
    panels S4, Task 19b)."""
    ranked = sorted(per, key=lambda k: (-sum(per[k]), str(k)))
    keys, rest = ranked[:top], ranked[top:]
    return {"keys": keys, "values": {k: per[k] for k in keys},
            "others": [sum(day) for day in zip(*(per[k] for k in rest))] if rest else None,
            "others_count": len(rest), "totals": {k: sum(per[k]) for k in ranked}}


#: WHAT `activity_days` COUNTS — one dict for the gate and the column both: a hand-written gate
#: and a hand-written value over the same domain is the defect CLAUDE.md names, "a gate and
#: the value it selects must search the same set". `dollars` is not offered: a metric a caller cannot ask for is a cost it
#: cannot be shown. (What the days were charged was offered beside the reviews until nothing was charged: cleanup 8d.)
_ACTIVITY_METRICS = {
    "reviews": "count(*)",
}


def activity_days(conn: Any, *, installation_id: Optional[int] = None, weeks: int = 53,
                  metric: str = "reviews", today: Optional[dt.date] = None) -> dict:
    """What the activity calendar draws: `{"first", "since", "counts"}` (spec, "Data").

    `first` IS THE FIRST REVIEW EVER, not the span's first: it is what tells the calendar where
    "nothing to count" ends, and read from the span alone a long history that opened the span quietly
    would draw its measured zeros as outlines. `since` is where the four figures are counted from —
    the first review, or the span's first day for a longer history. `counts` holds the span's days
    that had anything; a day of the span missing from it is a measured zero after `first`.

    The span is `weeks` whole weeks ending with the one holding `today`, Sunday first, as the calendar
    lays them out. `metric` is `"reviews"`, the one `_ACTIVITY_METRICS` offers."""
    if metric not in _ACTIVITY_METRICS:
        raise ValueError(f"the calendar counts {sorted(_ACTIVITY_METRICS)}, not {metric!r}")
    scope, args = _scope(installation_id)
    first = conn.execute("SELECT min((r.created_at AT TIME ZONE 'UTC')::date) FROM reviews r WHERE TRUE" + scope,
                         args).fetchone()[0]
    end = today if today is not None else dt.datetime.now(dt.timezone.utc).date()
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=weeks - 1)
    rows = conn.execute(
        f"SELECT (r.created_at AT TIME ZONE 'UTC')::date, {_ACTIVITY_METRICS[metric]} FROM reviews r "  # noqa: S608 - from _ACTIVITY_METRICS above
        "WHERE r.created_at >= %s" + scope + " GROUP BY 1",
        [dt.datetime.combine(start, dt.time(), dt.timezone.utc)] + args).fetchall()
    counts = {day: int(v) for day, v in rows if day <= end}
    return {"first": first, "since": None if first is None else max(first, start), "end": end,
            "counts": counts}


#: What `_finding_votes_by` may group the findings' thumbs by — a closed list, because the column name is spelled into
#: the query: the Findings tab's repository table and the fleet's accounts table.
_VOTE_KEYS = {"repo": "r.repo", "installation_id": "r.installation_id"}


def _finding_votes_by(conn: Any, key: str, scope: str, args: tuple) -> dict:
    """`{key: (up, down, comments)}` — the findings' own thumbs, ONE VOTE PER STANDING COMMENT, grouped by `repo` or
    `installation_id` over the review rows `scope` selects (`" AND …"` clauses on `r`).

    THE SAME DERIVATION `totals` READS (`records.one_vote_per_comment_sql`'s inner query), so a table and the figure
    beside it cannot disagree about one thumb on a standing comment (the final review of the console's review details,
    2026-10-08). A `key` no scanned comment reached is ABSENT from the answer: nobody was asked, which the caller
    draws as `None` and never as `0`. `comments` is how many standing comments a scan has read — what makes `up` and
    `down` a measurement."""
    from diffox.service.records import one_row_per_comment_sql  # noqa: PLC0415

    # THE CLASS IS A COLUMN BUILT FROM THE STORED WORDS (`_class_sql`), not a column of a table: Sınıflar's 👍 per class.
    column = _class_sql() if key == "class" else _VOTE_KEYS[key]
    inner = one_row_per_comment_sql(" AND f.reaction_up IS NOT NULL" + scope, extra=f", {column} AS vote_key")
    rows = conn.execute(  # noqa: S608 - `column` comes from `_VOTE_KEYS`
        "SELECT d.vote_key, coalesce(sum(d.reaction_up), 0), coalesce(sum(d.reaction_down), 0), count(*) "
        f"FROM ({inner}) d GROUP BY d.vote_key", args).fetchall()
    return {k: (int(up), int(down), int(n)) for k, up, down, n in rows}


def reviewed_repositories(conn: Any, *, installation_id: int) -> list:
    """`(repo, repository_id, reviews, last)` for every (name, GitHub id) this installation was EVER reviewed under — the name as its
    newest review spelled it, one row per lower-cased name and id
    (premium panels S3, Task 9) — Depolar's "Son inceleme", matched the way a repository's settings are: by GitHub's id, which
    survives a rename, and by name for the reviews recorded before an id was (`repository_id` NULL). One row per pair, so a
    repository renamed since has one row under each name and the page takes the id's. NOT A WINDOW."""
    return conn.execute(
        "SELECT (array_agg(r.repo ORDER BY r.created_at DESC))[1], r.repository_id, count(*), max(r.created_at) "
        "FROM reviews r WHERE r.installation_id = %s "
        "GROUP BY lower(r.repo), r.repository_id ORDER BY max(r.created_at) DESC, lower(r.repo)",
        (installation_id,)).fetchall()


def reactions_fleet(conn: Any, *, days: int, before: int = 0) -> dict[str, tuple[int, int, int]]:
    """`{class: (up, down, comments)}` — the thumbs on the findings' comments across EVERY installation, by the customer's
    class (`badges.BLOCKING` / `MINOR` / `SUGGESTION`), ONE VOTE PER STANDING COMMENT (`_finding_votes_by`, the derivation
    `totals` reads) — Geri bildirim's three figures and its class rows from this one query (premium panels S5, Task 6).

    THE WINDOW IS THE REVIEW'S DATE (`r.created_at`); `before=days` reads the `days` before it, `totals`' shape: the two windows partition (`<` on the later edge), and a negative `before` is none. A class no
    scan reached is ABSENT (nobody was asked: the caller draws "—"), a class whose comments were scanned and nobody reacted
    to is `(0, 0, n)`, and `{}` is a window in which no comment was scanned. The stored severity no word reads (a NULL class)
    is dropped: it is no class of ours."""
    window, before = _days(days), max(0, int(before))
    scope, args = " AND r.created_at >= now() - make_interval(days => %s)", [window + before]
    if before:
        # `<`, as `totals(before=)`: the two windows PARTITION, a review exactly `days` old is in the later one only.
        scope += " AND r.created_at < now() - make_interval(days => %s)"
        args.append(before)
    votes = _finding_votes_by(conn, "class", scope, tuple(args))
    return {cls: v for cls, v in votes.items() if cls is not None}


class ReactionRow(NamedTuple):
    """One standing comment somebody reacted to, as Geri bildirim's feed draws it (`recent_reactions`): where it stands
    (`iid`, `review_id`, `repo`, `pr`, `file`, `line`), what it is (`lens`, `severity` as stored), its thumbs, and `seen`,
    the moment the scan READ them (not the click: NULL before 2026-10-11, no backfill)."""
    iid: int
    review_id: str
    seq: int
    repo: str
    pr: int
    file: Optional[str]
    line: Optional[int]
    lens: Optional[str]
    severity: Optional[str]
    up: int
    down: int
    seen: Optional[dt.datetime]


def recent_reactions(conn: Any, *, days: int, limit: int) -> list[ReactionRow]:
    """One row per STANDING COMMENT with `up + down > 0` over the reviews of the last `days`, the newest read first
    (`seen DESC NULLS LAST`, then `seq DESC`), at most `limit` — the caller reads `limit + 1` to know whether there is more.

    THE ROW IS THE COMMENT'S FIRST ROW (`records.one_row_per_comment_sql`, the unit every thumb count here stands on), the
    one that names its lens, so a comment a later push found again is one row, with the first review's link. `seen` is
    `coalesce(reaction_observed_at, reaction_reread_at)`: the reading time, which is why the order is not the review's date.

    A COMMENT WHOSE STORED SEVERITY NO CLASS READS (`_class_sql` NULL) IS NOT LISTED, the class `reactions_fleet` drops, so the
    feed adds up to the figures. A `limit` under one reads as one (`LIMIT` refuses a negative)."""
    from diffox.service.records import one_row_per_comment_sql  # noqa: PLC0415

    inner = one_row_per_comment_sql(
        " AND f.reaction_up IS NOT NULL AND r.created_at >= now() - make_interval(days => %s)",
        extra=", r.installation_id AS iid, r.review_id, f.seq, r.repo, r.pr, f.file, f.line, f.severity, "
              f"coalesce(f.reaction_observed_at, f.reaction_reread_at) AS seen, {_class_sql()} AS cls")
    rows = conn.execute(
        "SELECT d.iid, d.review_id, d.seq, d.repo, d.pr, d.file, d.line, d.lens, d.severity, d.reaction_up, d.reaction_down, "
        f"d.seen FROM ({inner}) d WHERE d.reaction_up + d.reaction_down > 0 AND d.cls IS NOT NULL "
        "ORDER BY d.seen DESC NULLS LAST, d.seq DESC LIMIT %s", (_days(days), max(1, int(limit)))).fetchall()
    return [ReactionRow(int(iid), rid, int(seq), repo, int(pr), file, line, lens, severity, int(up), int(down), seen)
            for iid, rid, seq, repo, pr, file, line, lens, severity, up, down, seen in rows]


def totals_by_installation(conn: Any, ids: Iterable[int], *, days: int, scopes: Any = None) -> dict[int, dict]:
    """`{installation_id: {"reviews", "cost"}}` over the last `days` days for every one of `ids` that had a review in them,
    IN ONE STATEMENT, however many accounts are listed (premium panels S3, Task 11: Hesaplarım). The figures are `totals`'
    own — every review row of the window, and what the models COST US (`OUR_COST`, premium panels S4, Task 3) — over the
    same rows, so an account's line here and its own pages cannot disagree. AN ID WITHOUT A REVIEW IN THE WINDOW IS ABSENT,
    never a row of zeros: read it with `in`. (What the window was CHARGED rode beside them until nothing was charged:
    cleanup 8d of the own-key program.)

    `scopes` NARROWS EACH ACCOUNT TO WHAT ITS READER MAY READ (`_accounts`), as Hesaplarım counts a member's."""
    wanted = sorted({int(i) for i in ids})
    if not wanted:
        return {}
    where, args = _accounts(wanted, scopes)
    rows = conn.execute(
        f"SELECT r.installation_id, count(*), coalesce(sum(coalesce({OUR_COST}, 0)), 0) FROM reviews r "
        f"WHERE {where} AND r.created_at >= now() - make_interval(days => %s) "  # noqa: S608 - built from code
        "GROUP BY r.installation_id", (*args, _days(days))).fetchall()
    return {int(iid): {"reviews": int(n), "cost": float(cost)} for iid, n, cost in rows}


def reviewed_repo_counts(conn: Any, ids: Iterable[int], *, scopes: Any = None) -> dict[int, int]:
    """`{installation_id: how many repositories it was ever reviewed in}` for every one of `ids` with a FINISHED review, in ONE
    STATEMENT (premium panels S3, Task 11: Hesaplarım's "4 depo"). Not a window. A repository is its name lower-cased, as
    Depolar matches one.

    `completed` IS THE POPULATION OF `console._ever_reviewed` — a review that crashed or is still running is not history — so
    an id absent here is an account that has never finished a review ("henüz depo yok", "Kurulum tamam"), and the page reads
    that from this one answer rather than asking each account again: read it with `in`. `scopes` narrows each account to
    what its reader may read (`_accounts`)."""
    wanted = sorted({int(i) for i in ids})
    if not wanted:
        return {}
    where, args = _accounts(wanted, scopes)
    rows = conn.execute(
        "SELECT r.installation_id, count(DISTINCT lower(r.repo)) FROM reviews r "
        f"WHERE {where} AND r.completed GROUP BY r.installation_id", args).fetchall()  # noqa: S608 - built from code
    return {int(iid): int(n) for iid, n in rows}


def by_repo(conn: Any, *, installation_id: int, days: int = 30) -> list:
    """`(repo, reviews, dollars, published, found, up, down, last)` per repository, the most reviews first: the operator's
    repo table reads it (`admin_account.repo_lines`). (What each repository was CHARGED rode after `last` until nothing was
    charged: cleanup 8d of the own-key program.)

    `up`/`down` ARE THE FINDINGS' OWN THUMBS since 2026-10-08, one vote per standing comment (`totals`'s
    derivation, `_finding_votes_by`), and `None` for a repository no scan has reached — they were the summaries'
    sums, and the summary stopped asking. The row keeps its place in the tuple."""
    days = _days(days)
    rows = conn.execute(
        f"SELECT r.repo, count(*), coalesce(sum({OUR_COST}), 0), "
        "       coalesce(sum((SELECT count(*) FROM findings f WHERE f.review_id = r.review_id "
        "                     AND f.published)), 0), "
        "       coalesce(sum((SELECT count(*) FROM findings f WHERE f.review_id = r.review_id)), 0), "
        "       max(r.created_at) "
        "FROM reviews r WHERE r.installation_id = %s "
        "AND r.created_at >= now() - make_interval(days => %s) "
        "GROUP BY r.repo ORDER BY count(*) DESC, r.repo", (installation_id, days)).fetchall()
    votes = _finding_votes_by(conn, "repo", " AND r.installation_id = %s"
                              " AND r.created_at >= now() - make_interval(days => %s)", (installation_id, days))
    return [(*row[:5], *(votes[row[0]][:2] if row[0] in votes else (None, None)), *row[5:]) for row in rows]


def shown_by_repo(conn: Any, *, installation_id: int, days: int = 30) -> dict[str, int]:
    """`{repo: findings shown on the pull request}` over `by_repo`'s window and population (the same `_days`, every review
    of the installation in the period): `records.SHOWN_ON_PR`, the customer's rule (its test counts the same set by hand
    over the cast's rows and holds the two equal). A repository whose reviews showed none is a measured `0`, never absent.

    A SIBLING OF `by_repo` AND NOT A COLUMN OF IT: its nine-field tuples are unpacked by the customer's Usage tab and four
    test files, and `published` there is the engine's measurement."""
    from diffox.service.records import SHOWN_ON_PR  # noqa: PLC0415

    days = _days(days)
    rows = conn.execute(
        "SELECT r.repo, coalesce(sum((SELECT count(*) FROM findings f WHERE f.review_id = r.review_id "  # noqa: S608
        f"                     AND {SHOWN_ON_PR})), 0) "
        "FROM reviews r WHERE r.installation_id = %s "
        "AND r.created_at >= now() - make_interval(days => %s) GROUP BY r.repo", (installation_id, days)).fetchall()
    return {repo: int(n) for repo, n in rows}


def published_by_class(conn: Any, *, installation_id: int, days: int = 30) -> dict:
    """`{BLOCKING, MINOR, SUGGESTION: n}` — how many findings of each class were POSTED in the window: the gate's
    "Kritik 6 · Uyarı 35" (premium panels S2, Task 8; spec §5.1). Three FILTERs over the
    stored words (`records.SEVERITY_WHERE`), so the overview and Kategoriler count one set."""
    from diffox.comment.badges import BLOCKING, MINOR, SUGGESTION  # noqa: PLC0415
    from diffox.service.records import SEVERITY_WHERE  # noqa: PLC0415

    days = _days(days)
    row = conn.execute(
        f"SELECT count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]}), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[MINOR]}), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[SUGGESTION]}) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND f.published "
        "AND r.created_at >= now() - make_interval(days => %s)", (installation_id, days)).fetchone()
    return {BLOCKING: int(row[0]), MINOR: int(row[1]), SUGGESTION: int(row[2])}


def _class_sql() -> str:
    """The customer's class of a finding as SQL over `findings f` — `blocking`, `minor`, `suggestion`, or NULL for a
    stored severity no word reads — from `records.SEVERITY_WHERE`, the one translation of the stored words."""
    from diffox.comment.badges import SEVERITY_WORDS  # noqa: PLC0415
    from diffox.service.records import SEVERITY_WHERE  # noqa: PLC0415

    return "CASE " + " ".join(f"WHEN {SEVERITY_WHERE[w]} THEN '{w}'" for w in SEVERITY_WORDS) + " END"


def findings_by_class(conn: Any, *, installation_id: int, days: int = 30) -> dict:
    """`{BLOCKING, MINOR, SUGGESTION: (written, held, up)}` over EVERY finding the window's reviews proposed — Bulgular ›
    Sınıflar (premium panels S2, Task 11; spec §5.1). `written` is what was posted, `held` the rest (`found −
    published`, the gate's own count), and `up` the 👍 on the posted findings' comments, one vote per standing comment
    (`_finding_votes_by`, the derivation `totals` reads) — `None` for a class no scan reached, never 0.

    Every class is in the answer, a class that proposed nothing as `(0, 0, None)`: the card draws three rows whatever
    the window held."""
    from diffox.comment.badges import SEVERITY_WORDS  # noqa: PLC0415

    days = _days(days)
    rows = conn.execute(
        f"SELECT {_class_sql()} AS cls, count(*) FILTER (WHERE f.published), count(*) "  # noqa: S608 - built from the words
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.created_at >= now() - make_interval(days => %s) GROUP BY 1",
        (installation_id, days)).fetchall()
    counts = {cls: (int(written), int(found) - int(written)) for cls, written, found in rows if cls is not None}
    votes = _finding_votes_by(conn, "class", " AND r.installation_id = %s"
                              " AND r.created_at >= now() - make_interval(days => %s)", (installation_id, days))
    return {cls: (*(counts[cls] if cls in counts else (0, 0)), votes[cls][0] if cls in votes else None)
            for cls in SEVERITY_WORDS}


def proposed_categories(conn: Any, *, installation_id: int, days: int = 30) -> list:
    """`(category, total, blocking, minor, suggestion)` over EVERY finding the window's reviews proposed — Bulgular ›
    Kategoriler (premium panels S2, Task 11; spec §5.1, call): the category is the one a lite finding's lens carries
    (`badges.lite_category`), and a finding with none — an agent's lens, or a category no word of ours names — counts
    under `uncategorised`. Most findings first, then by name. NOT THE PUBLISHED FINDINGS' stored category column
    (the read this replaced counted only those, and left with its last page in Task 19b): the table and the one line under it read this one set (C91)."""
    from diffox.comment.badges import BLOCKING, LITE_CATEGORIES, MINOR, SUGGESTION, lite_category  # noqa: PLC0415
    from diffox.service.records import SEVERITY_WHERE  # noqa: PLC0415

    days = _days(days)
    rows = conn.execute(
        "SELECT f.lens, count(*), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]}), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[MINOR]}), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[SUGGESTION]}) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.created_at >= now() - make_interval(days => %s) GROUP BY 1",
        (installation_id, days)).fetchall()
    folded: dict = {}
    for lens, total, blocking, minor, suggestion in rows:
        category = lite_category(lens)
        key = category if category in LITE_CATEGORIES else "uncategorised"
        before = folded[key] if key in folded else (0, 0, 0, 0)
        folded[key] = tuple(a + int(b) for a, b in zip(before, (total, blocking, minor, suggestion)))
    return sorted(((key, *counts) for key, counts in folded.items()), key=lambda row: (-row[1], row[0]))


def votes_by_lens_fleet(conn: Any, days: int) -> list[tuple]:
    """`(lens, published, up, down)` per agent across EVERY installation over the window — for
    a per-agent table of the fleet.

    ONE POPULATION ON BOTH SIDES: COMMENTS. `records.one_row_per_comment_sql` is the unit, and
    both columns count it, windowed on the review:
      * `published` — the comments the window's published findings sit on, one however many
        re-review rows hang on it; a finding posted without a line comment is one unit. It
        counts what reached a pull request, whoever put it there: `findings.published` does
        not say whether the gate let a finding through or a person published it later.
      * `up`/`down` — `records.one_vote_per_comment_sql` over every installation, the query
        `totals`' figure reads, so a thumb on a standing comment is one vote here as it is
        there. An agent whose comments no scan has read
        yet has `None` for both — not measured — and never `0`, which is a scanned comment
        nobody reacted to. A rate is over the RATED, never over `published`.

    THESE ARE THE FINDINGS' OWN COMMENTS (`findings.reaction_up`/`reaction_down`), not a
    review's summary comment (`reviews.reaction_up`/`reaction_down`): two populations, and a
    figure that adds one to the other has two denominators.

    Ordered by `published`, then measured before unmeasured, then the most rated; `lens` as
    stored (`None` for a finding filed without one). Clamped through `_days`, the clamp
    `totals` goes through, so a page that draws both reads one resolved window."""
    from diffox.service.records import (  # noqa: PLC0415
        one_row_per_comment_sql, one_vote_per_comment_sql)

    days = _days(days)
    window = " AND r.created_at >= now() - make_interval(days => %s)"
    published = dict(conn.execute(
        "SELECT d.lens, count(*) FROM (" + one_row_per_comment_sql(" AND f.published" + window)
        + ") d GROUP BY d.lens", (days,)).fetchall())
    scanned = conn.execute(one_vote_per_comment_sql(window), (days,)).fetchall()
    votes = {lens: (int(up), int(down)) for lens, up, down in scanned}
    rows = [(lens, int(published[lens]) if lens in published else 0,
             *(votes[lens] if lens in votes else (None, None)))
            for lens in set(published) | set(votes)]

    def _order(row):
        lens, shown, up, down = row
        return (-shown, up is None, 0 if up is None else -(up + down), lens is None,
                "" if lens is None else lens)

    return sorted(rows, key=_order)


#: HOW MANY DAYS THE FLEET'S MODEL SPEND IS PACED OVER BY DEFAULT (`model_spend`). The name is the runway's, which an
#: account's balance was paced over at the same span until nothing was charged (cleanup 8d of the own-key program), and
#: it is kept so no reader of the span moved.
RUNWAY_WINDOW_DAYS = 14


#: A ROW THE OPENROUTER TANK PAID FOR, as SQL over `llm_calls` with one parameter — the gateway client's
#: own `cost_source` words (`openrouter.GATEWAY_COST_SOURCES`): it NAMES A PROVIDER, and its price is the
#: gateway's. An absent `cost_source` counts: a provider-named row from before that client wrote the
#: column.
#:
#: 🔴 `llm_calls.provider`'S VALUE IS NOT THE GATEWAY: `llm/openrouter.py` writes there the UPSTREAM vendor it routed
#: a call to, and since 2026-10-01 the direct Anthropic client names itself there too (`llm/client.py`), so neither
#: its value nor its presence alone says the gateway was paid. WHAT TELLS THE TWO APART IS WHOSE PRICE THE ROW CARRIES,
#: the column written for that question. AN ALLOWLIST: a row counts when it names a provider AND its `cost_source` is
#: absent or one of the gateway client's own words — an exclusion of the direct clients' words would count the next
#: direct client that names a provider. `tests/llm/test_openrouter_attempts.py` and `test_openrouter_byok_cost.py` hold
#: every row that client writes to the tuple.
#:
#: `model_spend` calls exactly these rows the gateway's share. The provider test was once typed beside it, which is a
#: hand-kept pair one level down — a `CASE` that dropped it called the oldest direct rows (no provider, no `cost_source`)
#: the gateway's, and no test noticed (the review of the total's rework, mutant `n3`). The fuel gauge's burn summed the
#: same rows until it left with the signup credit's brake (cleanup 8b of the own-key program).
_TANK_ROW = "(provider IS NOT NULL AND (cost_source IS NULL OR cost_source = ANY(%s)))"

#: WHERE A CALL IS READ FROM, AND WHEN IT HAPPENED (final review, I1): every call joined to the review
#: that made it, and dated by its own start instant or, where it recorded none, by that review's. 🔴
#: `started_at` IS NULL ON EVERY GEMINI ROW — `GeminiClient` records `seconds` and no start instant —
#: so a window on it alone answered a question about OpenRouter in the shape of one about everything:
#: a direct call sat in no window, no day and no first appearance, and the providers card's "Direct to
#: the vendor" could not appear. `schema.sql`'s "TWO THINGS THE PANEL WILL GET WRONG" prescribed this
#: join before the page existed. `llm_calls.review_id` is NOT NULL and cascades from `reviews`, so the
#: join drops no call. ONE FRAGMENT FOR THE WINDOW, THE DAY AND THE FIRST APPEARANCE, so no read of the
#: ledger can date a call a second way — `model_spend` did for one commit, with the same expression typed
#: again thirty lines above this (the review of the total's rework).
#: ONLY THE CALLS OF A REVIEW ON OUR KEYS (`ON_OUR_KEYS`, 2026-11-25): the ledger's every reader — the fleet's spend
#: (`model_spend`), the last day (`models_last_day`), the Models page (`models_usage`) — says what the models cost us, and
#: a call on the account's own key cost us nothing. In the JOIN, so no reader can leave the filter out.
_CALLS = "llm_calls c JOIN reviews r ON r.review_id = c.review_id AND " + ON_OUR_KEYS
_CALL_AT = "coalesce(c.started_at, r.created_at)"


def _per_day(spent: Any, over_days: float) -> Optional[float]:
    """A window's sum as a daily pace, for the spend's figure (`model_spend`): `None` when nothing in the
    window carried a price — and when the window is NOT AT LEAST A DAY WIDE, because a pace over no
    days, or over fewer than none, is not a number. `over_days=0` is a window that opens now, a row
    stamped a moment ahead is inside it, and the spend and the fuel gauge's burn (gone since cleanup 8b)
    divided that sum by zero. The first
    guard named zero alone, and a window of minus one day then answered a NEGATIVE pace; the
    second read `<= 0` under these very words, so half a day came back
    as twice its sum "a day". No caller passes any of them today."""
    return None if spent is None or over_days < 1 else float(spent) / over_days


#: WHERE A MODEL CALL'S MONEY GOES, AS FAR AS ITS ROW SAYS, in the order the fleet's page names it: straight to
#: Anthropic, through the OpenRouter gateway (`_TANK_ROW`), and anywhere else (the
#: judgment seat's own client, a direct Gemini call, whatever client comes next). `model_spend` puts EVERY row
#: in exactly one of them.
#:
#: "AS FAR AS ITS ROW SAYS": the judgment seat's client can be served THROUGH the gateway (its fallback
#: transport), and its row names no provider either way — `records.call_row` keeps no transport — so those
#: calls are "other" here though the tank paid for them. Cents
#: a day when this was written; a column for the transport is what would move them.
SPEND_VENDORS = ("anthropic", "openrouter", "other")

#: THE ERRORS A LEDGER OLDER THAN THIS CODE ANSWERS WITH: a table that is not there (a fresh wheel ahead of `diffox-migrate`, a
#: restore that lost it) and a column it lacks are one state, "the ledger cannot be read". ONE SET FOR EVERY LEDGER READ
#: (CLAUDE.md: a gate and the value it selects must search the same set): `models_usage` fails on the table first and
#: `model_spend` on a column too, so a page that reads both and guards one of them 500s on the other's state.
LEDGER_ERRORS = (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn)


#: THE LAST DAY, ONE NUMBER AND ONE PREDICATE. `model_spend`'s "last_day" and `models_last_day`'s split both read this
#: fragment over a sub-select that names the call's instant `at` (`_CALL_AT`), so the split adds up to the figure by
#: construction, and Model maliyetleri's card label ("Son {hours} saat"), its test and the SQL are all built from the
#: one hour count (three copies of 24 would drift).
LAST_DAY_HOURS = 24
LAST_DAY_SQL = f"at >= now() - interval '{LAST_DAY_HOURS} hours'"


def model_spend(conn: Any, *, over_days: int = RUNWAY_WINDOW_DAYS) -> dict:
    """EVERYTHING the fleet paid for model calls over the last `over_days` days, wherever it was paid: the
    window's sum and daily pace, the last `LAST_DAY_HOURS` hours on their own, that day split by where the money went
    (`SPEND_VENDORS`), and how many of the window's calls carry no price.

    THE TOTAL FIRST, because wherever the money was spent, its total is what has to be seen — not one
    gateway's share. The first version of this figure was
    Anthropic's share alone; a product that spends several times as much a review moves the TOTAL, and the
    share is the second question.

    OUR ARITHMETIC AND NOT AN INVOICE. A direct client prices each call from our own table and the gateway's
    states its own, so this is what we expect to be billed and each vendor's console is what we were. Nothing
    here asks a vendor.

    A FLOOR, AND ONLY THIS SERVICE'S. The ledger holds the calls of a review whose calls were kept: one whose
    engine timed out, or published nothing, ends before `handler._keep_calls` and its calls — paid for all the
    same — are in no row. And a run made outside the service on the same keys (an experiment from a laptop)
    was never in this table. So the vendors' own totals are this or more. It is also NOT the page's "Cost to
    run", which sums the reviews' own bills over the page's window: two sums over two tables, each named.

    EVERY ROW IS IN EXACTLY ONE SHARE, by one `CASE` and not by three predicates somebody kept complementary by
    hand: the gateway's when it names a provider and its price is the gateway's (`_TANK_ROW`); else
    Anthropic's when it carries that client's own word (`client.ANTHROPIC_PROVIDER`) — a GATEWAY call whose
    upstream happens to be named the same was taken by the first branch; else "other". So the shares add up to
    the day, whatever shape the next client writes.

    🔴 THE WINDOW IS THE CALL'S OWN INSTANT, OR ITS REVIEW'S WHEN IT HAS NONE. The judgment seat's client stamps
    no `started_at` (read on the box, 2026-10-05),
    and `NULL >= …` is not true: windowed on that column alone those rows were
    in no window, and a "total" was a total of every vendor but one. Every row names its review (`review_id`
    is NOT NULL), so `reviews.created_at` places it (`_CALL_AT`) — USUALLY to within the minutes a review
    takes, and not always: that instant is when the head was first FILED, and a head keeps its row across
    retries and later deliveries, so an unstamped call made in a run long after the filing is dated by the
    filing. Stamped rows are not affected. The cure is at the writer — a start instant on the seat's rows —
    and is not in this change.

    `spent`, `per_day`, `last_day` AND EACH SHARE ARE `None`, NEVER `0`, WHEN NO ROW THEY SUM CARRIES A PRICE
    (CLAUDE.md), and `unpriced` is why `spent` alone is not the whole answer: a call lost after its stream
    opened, or made on a model the table has no row for, has no cost — it is missing from the sum, and it is
    counted here, over the whole window, so the page can say the sum is short.
    """
    from diffox.llm.client import ANTHROPIC_PROVIDER  # noqa: PLC0415 - the writer's own word
    from diffox.llm.openrouter import GATEWAY_COST_SOURCES  # noqa: PLC0415 - and the gateway's

    today = LAST_DAY_SQL
    spent, last_day, anthropic, gateway, other, calls, unpriced = conn.execute(
        "SELECT sum(cost), sum(cost) FILTER (WHERE " + today + "), "
        "       sum(cost) FILTER (WHERE " + today + " AND vendor = 'anthropic'), "
        "       sum(cost) FILTER (WHERE " + today + " AND vendor = 'openrouter'), "
        "       sum(cost) FILTER (WHERE " + today + " AND vendor = 'other'), "
        "       count(*), count(*) FILTER (WHERE cost IS NULL) "
        # FROM THE MODULE'S OWN JOIN AND BY ITS OWN INSTANT (`_CALLS`, `_CALL_AT`) — the two are written for
        # each other's aliases, and a join typed here beside one of them was that pairing kept by hand.
        # `_TANK_ROW` and the provider test name columns only `llm_calls` has.
        "FROM (SELECT c.cost, " + _CALL_AT + " AS at, "
        "             CASE WHEN " + _TANK_ROW + " THEN 'openrouter' "
        "                  WHEN c.provider = %s THEN 'anthropic' ELSE 'other' END AS vendor "
        "      FROM " + _CALLS + ") paid "
        "WHERE at >= now() - make_interval(days => %s)",
        (list(GATEWAY_COST_SOURCES), ANTHROPIC_PROVIDER, over_days)).fetchone()
    shares = dict(zip(SPEND_VENDORS, (anthropic, gateway, other)))
    return {"spent": None if spent is None else float(spent), "over_days": over_days,
            "per_day": _per_day(spent, over_days),
            "last_day": None if last_day is None else float(last_day),
            "by": {vendor: None if paid is None else float(paid) for vendor, paid in shares.items()},
            "calls": int(calls), "unpriced": int(unpriced)}


def models_last_day(conn: Any) -> list[tuple[str, Optional[float], int]]:
    """`(model, spend, calls)` over the last `LAST_DAY_HOURS` hours of the call ledger, the costliest model first and a
    model none of whose calls carries a price after them (`spend` `None`, never 0 — its calls are counted and its cost
    is not a figure). THE PREDICATE IS `model_spend`'s OWN (`LAST_DAY_SQL`, over the same `_CALLS` join and `_CALL_AT`
    instant), so the spends add up to `model_spend(conn)["last_day"]`: one set of rows, split two ways."""
    return [(model, None if spend is None else float(spend), int(calls)) for model, spend, calls in conn.execute(
        "SELECT model, sum(cost), count(*) FROM (SELECT c.model, c.cost, " + _CALL_AT + " AS at FROM " + _CALLS + ") l "
        "WHERE " + LAST_DAY_SQL + " GROUP BY 1 ORDER BY 2 DESC NULLS LAST, 3 DESC, 1").fetchall()]


def _cache_hit(input_tokens: Any, cached: Any) -> Optional[float]:
    """The share of input read from the cache — `None` when no input was recorded or none was cached-
    counted, never 0 (a 0% cache rate is a measurement, and nobody measured it)."""
    if input_tokens is None or cached is None or not int(input_tokens):
        return None
    return int(cached) / int(input_tokens)


#: How many models the daily chart names and how many accounts "by account" lists before the rest are folded or left out:
#: the page that draws them says this number (Çağrılar), so it is read from here and never typed beside the drawing.
MODELS_TOP = 5


def models_usage(conn: Any, *, days: int = 30, top: int = MODELS_TOP, today: Optional[dt.date] = None) -> dict:
    """What the models cost and did, from the call ledger (`llm_calls`) — the operator's Models page
    (Derli Toplu, 2026-09-24; OpenRouter's "Top models" and activity, on our own record). OPERATOR ONLY:
    it prints cost, model, vendor and stage, none of which a customer page may.

    ONE WINDOW AND THE ONE BEFORE IT (`totals`' `before` shape), on WHEN THE CALL HAPPENED — its own
    `started_at`, or its review's `created_at` where it recorded none, as every direct Gemini call does
    (`_CALL_AT`, final review I1): spend is `sum(cost)` — `None`, not 0, when every call was unpriced;
    calls a count; `unpriced` the count of calls in the window whose `cost` was never recorded (fix
    round 2, R2-1), so a caller can say a sum is PARTIAL rather than implying every call was priced —
    CLAUDE.md's most expensive defect class is a record that cannot tell "nothing was wrong" from "the
    stage never ran", and `spend` alone cannot: a window with one $5 call and one unpriced one reads
    identically to a window with one $5 call and nothing else. `unpriced` is always an int, never
    `None` — `count(*)` answers 0 over zero matching rows, which is a real count and not a missing
    measurement. tokens `sum(input_tokens + output_tokens)` over the calls that recorded both. THE
    CACHE RATE AND PER-MILLION EACH DIVIDE TWO SUMS TAKEN OVER THE SAME ROWS (fix round 1, F2 — CLAUDE.md:
    "two halves of one operation must be derived from one resolved value"): `_cache_hit`'s `cached` and
    `input_tokens` both come from calls that recorded BOTH, one `FILTER (WHERE …)` naming that set for
    both sums, never `sum(cached)` beside a `sum(input_tokens)` that counted a call the first could not;
    `per_million` likewise from `cost` and `input + output` over the calls that recorded all three.
    `None`, never 0, where that matched set is empty. `reviews` AND `per_review` (premium panels S5, Task 5) ARE ONE
    PAIR OVER ONE SET: the distinct reviews that own a PRICED call and `spend` over exactly that count, so the unpriced
    count and the figure agree and the ratio is the ledger's own and never the bill's (`totals`' `avg_dollars`).
    SPEND IS THE CALLS' OWN SUM AND NOT A REVIEW'S BILL
    (`reviews.dollars`): Gemini's cache storage attaches to no call (`schema.sql`), so the page says
    which of the two it prints.

    THE BREAKDOWNS NAME WHAT THE LEDGER RECORDS, and nothing else: `stage` as the engine writes it
    (`llm/call_stage.py`'s list, with `translation`, `titles`, `suggestions` from the service, and
    `unknown` named rather than hidden); `provider`, `None` for a call made straight to the vendor;
    `outcome`. The drawing's "finder · verify · mechanical" were seat names from `config`, which the
    ledger does not hold (spec, "Data").

    `first_seen` COVERS THE MODELS `per` DOES, not every model the window saw:
    F1's own fix below only gives a model a `per` slot on a day it was actually
    priced, so a model whose every call in the window was unpriced takes no slot there and none
    here either — it is missing, not dated `None`, because a model absent from `per` is a model
    the chart never draws at all, and `first_seen` exists only to feed that chart's own "X from
    here" mark. It is not a census of every model the ledger recorded a call for; `by_stage`,
    `by_provider`, `by_outcome` and `by_account` still count that model's calls; this dict just
    carries no date for it. For a model `first_seen` does cover, its date is ever, not the
    window's, so the page can mark the day that model first appeared, however long before the
    window that was."""
    days = _days(days)

    def window(before: int) -> "tuple[str, list]":
        clause, span = f"{_CALL_AT} >= now() - make_interval(days => %s)", [days + before]
        if before:
            clause += f" AND {_CALL_AT} < now() - make_interval(days => %s)"
            span.append(before)
        return clause, span

    def figures(before: int) -> dict:
        clause, span = window(before)
        # F2 (fix round 1): `per_million` and the cache rate each used to divide two sums taken
        # over DIFFERENT sets of calls — `sum(c.cost)` counts every priced call while
        # `sum(c.input_tokens + c.output_tokens)` counts only calls that recorded both, so a call
        # with a cost and no token counts inflated the numerator alone (reviewer's example: $1 with
        # 100 tokens beside $1 with NULL tokens read $20,000 per 1M instead of $10,000); the cache
        # rate had the same shape, since `sum(c.input_tokens)` counts a call whose `cached` is NULL,
        # which `sum(c.cached)` cannot. Each pair below shares ONE `FILTER (WHERE …)` naming its set,
        # so the two halves of each division are one resolved value and never two independent ones.
        (spend, calls, tokens, pm_cost, pm_tokens, cache_cached, cache_input, unpriced,
         reviews) = conn.execute(
            "SELECT sum(c.cost), count(*), sum(c.input_tokens + c.output_tokens), "
            "       sum(c.cost) FILTER (WHERE c.cost IS NOT NULL AND c.input_tokens IS NOT NULL "
            "                              AND c.output_tokens IS NOT NULL), "
            "       sum(c.input_tokens + c.output_tokens) FILTER (WHERE c.cost IS NOT NULL AND "
            "                              c.input_tokens IS NOT NULL AND c.output_tokens IS NOT NULL), "
            "       sum(c.cached) FILTER (WHERE c.cached IS NOT NULL AND c.input_tokens IS NOT NULL), "
            "       sum(c.input_tokens) FILTER (WHERE c.cached IS NOT NULL AND c.input_tokens IS NOT NULL), "
            # R2-1 (fix round 2): the same query's own count of calls that ran with no cost ever
            # recorded — `count(*)` over zero matching rows is 0, never NULL, so this is a real
            # count and not a fourth thing this function must say "None" about.
            "       count(*) FILTER (WHERE c.cost IS NULL), "
            # THE REVIEWS A PRICED CALL BELONGS TO: the denominator of "per review", over the same rows as `sum(c.cost)`
            # (every priced call), never `count(DISTINCT review_id)` of all calls and never the bill's review count — a
            # review whose every call is unpriced adds to `unpriced` and to neither half of the ratio.
            "       count(DISTINCT c.review_id) FILTER (WHERE c.cost IS NOT NULL) "
            f"FROM {_CALLS} WHERE " + clause, span).fetchone()
        spend = None if spend is None else float(spend)
        tokens = None if tokens is None else int(tokens)
        per_million = (float(pm_cost) / (int(pm_tokens) / 1e6)) if pm_cost is not None and pm_tokens else None
        return {"spend": spend, "calls": int(calls), "tokens": tokens,
                "cache_hit": _cache_hit(cache_input, cache_cached), "per_million": per_million,
                "unpriced": int(unpriced), "reviews": int(reviews),
                # EVERY ATTEMPT OF A RE-RUN IS SUMMED (`delivery_attempt`), so a re-run raises the ratio, which the page's
                # (i) says; `None` where no call is priced.
                "per_review": spend / int(reviews) if spend is not None and reviews else None}

    clause, span = window(0)
    dates = _calendar_days(days, today)
    at = {day: i for i, day in enumerate(dates)}
    per: dict = {}
    for day, model, cost in conn.execute(
            f"SELECT ({_CALL_AT} AT TIME ZONE 'UTC')::date, c.model, sum(c.cost) FROM {_CALLS} "
            "WHERE " + clause + " GROUP BY 1, 2", span).fetchall():
        # F1 (fix round 1): a `(day, model)` ROW WHOSE SUMMED COST IS NULL — every call that
        # model made that day was unpriced — ADDS NOTHING AND CREATES NO ENTRY. This used to read
        # `0.0 if cost is None else float(cost)` unconditionally, so a model whose every call in
        # the whole window was unpriced still took a `per.setdefault` slot and could fill a "Top
        # models" place printing $0.00 — a missing measurement drawn as a zero (CLAUDE.md: "a
        # missing measurement must be recorded as `None`, never as `0`"), against this very
        # function's own docstring ("spend is `None`, not 0, when every call was unpriced"). A
        # model enters `per` only through a day it was actually priced on; `first_seen` below
        # follows `per`'s keys as it always has, and the calls stay counted wherever the ledger
        # counts them regardless of price (`now["calls"]`, `by_stage`, `by_outcome`,
        # `by_provider`, `by_account` are separate queries that do not filter on `cost`).
        if day in at and cost is not None:
            per.setdefault(model, [0.0] * days)[at[day]] += float(cost)

    def grouped(column: str) -> list:
        return [(key, None if spend is None else float(spend), int(calls)) for key, spend, calls in conn.execute(
            f"SELECT {column}, sum(c.cost), count(*) FROM {_CALLS} WHERE " + clause +  # noqa: S608 - fixed columns
            " GROUP BY 1 ORDER BY 2 DESC NULLS LAST, 3 DESC", span).fetchall()]

    first_seen = dict(conn.execute(
        f"SELECT c.model, min(({_CALL_AT} AT TIME ZONE 'UTC')::date) FROM {_CALLS} "
        "WHERE c.model = ANY(%s) GROUP BY 1", (list(per),)).fetchall()) if per else {}
    by_account = [(login, None if spend is None else float(spend), int(calls)) for login, spend, calls in conn.execute(
        f"SELECT i.account_login, sum(c.cost), count(*) FROM {_CALLS} "
        "JOIN installations i ON i.installation_id = r.installation_id "
        "WHERE " + clause + " GROUP BY 1 ORDER BY 2 DESC NULLS LAST, 3 DESC LIMIT %s", span + [top]).fetchall()]
    # ONE ROW A MODEL, FOR THE PAGE'S TABLE (the panel study, 2026-10-11): what it cost, how many calls, how
    # many tokens — every model the window's ledger names, the costliest first, an unpriced one after them
    # (`None`, never `0`: its calls are counted and its cost is not a figure). `tokens` is summed over the
    # calls that recorded both halves, as the page's own total is.
    by_model = [(model, None if spend is None else float(spend), int(calls), None if tokens is None else int(tokens))
                for model, spend, calls, tokens in conn.execute(
                    f"SELECT c.model, sum(c.cost), count(*), sum(c.input_tokens + c.output_tokens) FROM {_CALLS} "
                    "WHERE " + clause + " GROUP BY 1 ORDER BY 2 DESC NULLS LAST, 3 DESC, 1", span).fetchall()]
    return {"now": figures(0), "prev": figures(days), "daily": {"days": dates, **_fold(per, top)},
            "first_seen": first_seen, "by_stage": grouped("c.stage"), "by_provider": grouped("c.provider"),
            "by_outcome": grouped("c.outcome"), "by_account": by_account, "by_model": by_model}


def models_mix(conn: Any, *, installation_id: Optional[int] = None, days: int = 30) -> list:
    """`(finder_model, reviews, dollars)` — which seat did the reading, from each review's
    own usage record."""
    days = _days(days)
    scope, args = _scope(installation_id)
    return conn.execute(
        "SELECT coalesce(r.usage->'models'->>'finder', 'unknown'), count(*), "
        f"       coalesce(sum({OUR_COST}), 0) "
        "FROM reviews r WHERE r.created_at >= now() - make_interval(days => %s)" + scope +
        " GROUP BY 1 ORDER BY 2 DESC", [days] + args).fetchall()


def by_stage(conn: Any, *, installation_id: Optional[int] = None, days: int = 30) -> list:
    """`(stage, calls, dollars, seconds)` — where a review's money and time actually go.

    FROM `usage.by_stage`, WHICH THE ENGINE ALREADY WRITES per review. The customer's
    question behind an analysis page is "what am I paying for", and the honest answer is
    not a model name: one review runs several seats and the dollars are recorded per
    STAGE. `models_mix` answers the other question — which seat did the reading — and the
    two are different columns of the same record.
    """
    days = _days(days)
    scope, args = _scope(installation_id)
    return conn.execute(
        "SELECT stage.key, "
        "       coalesce(sum((stage.value->>'calls')::numeric), 0)::bigint, "
        "       coalesce(sum((stage.value->>'dollars')::numeric), 0), "
        "       coalesce(sum((stage.value->>'seconds')::numeric), 0) "
        "FROM reviews r, jsonb_each(r.usage->'by_stage') AS stage "
        "WHERE r.usage->'by_stage' IS NOT NULL "
        "  AND r.created_at >= now() - make_interval(days => %s)" + scope +
        " GROUP BY 1 ORDER BY 3 DESC", [days] + args).fetchall()


def cost_by_stage(conn: Any, *, installation_id: Optional[int] = None, days: int = 30) -> list[dict]:
    """`{"stage", "reviews", "calls", "dollars", "unpriced"}` per stage of `Bill.STAGES` —
    the admin panel's answer to "what does a review actually buy", from `usage->'stages'`,
    the record `bill.py`'s `as_usage()` writes and `records.settle_price` merges in.

    NOT `by_stage`, WHICH READS A DIFFERENT KEY (`usage->'by_stage'`, the engine's OWN
    internal breakdown by reasoning seat) FOR A DIFFERENT QUESTION. This one reads
    `usage->'stages'`, the whole-review ledger `Bill` keeps: engine, translation, titles,
    suggestions, summary — the stages a REVIEW buys, not the calls one of them makes
    inside itself. Two keys, two questions, and conflating them would silently merge a
    seat's internal cost into a stage's external one.

    `unpriced` COUNTS REVIEWS, NOT DOLLARS: a stage entry with `dollars: null` ran and
    could not be priced (`Bill.add`'s docstring), and summing it as zero would understate
    the stage's true cost while saying nothing happened. `count(*) FILTER (WHERE
    stage.value->>'dollars' IS NULL)` — read with `IS NULL`, not `.get(...) or 0` — is
    the one place that fact survives the aggregate; `dollars` itself sums only what WAS
    priced, same as `Bill.total()` sums only its known stages.

    `dollars` AND `calls` ARE `None`, NOT `0`, WHEN EVERY OCCURRENCE OF THE STAGE IN THE
    WINDOW WAS UNPRICED (or, for `calls`, uncounted): a plain SQL `sum()` over an all-NULL
    group is already `NULL` — the bug this docstring used to describe was `coalesce(...,
    0)` turning that `NULL` into a literal `0.0` before it reached Python, so a stage
    nobody could price rendered as "$0.00 · 0%" on the panel, indistinguishable from a
    stage that measurably cost nothing. Neither column is coalesced any more; both stay
    `None` exactly when this function's own docstring already said `Bill.total()` would.
    A stage row with SOME priced occurrences and some unpriced ones still sums the priced
    ones — `dollars`/`calls` go `None` only when there is nothing at all to sum.

    A REVIEW WITHOUT `usage.stages` AT ALL (every row from before this change) contributes
    no row to any stage here — it is not zero cost, it is a review whose stage breakdown
    was never recorded, and `WHERE r.usage->'stages' IS NOT NULL` is what keeps it out of
    an aggregate it would otherwise silently understate.
    """
    days = _days(days)
    scope, args = _scope(installation_id)
    rows = conn.execute(
        "SELECT stage.key, count(*), "
        "       sum((stage.value->>'calls')::numeric)::bigint, "
        # WHAT THE STAGE COST US (`OUR_COST`'s rule, 2026-11-25): a known zero on the account's own key, so it is neither
        # a cost nor an unpriced stage.
        "       sum(CASE WHEN " + ON_OUR_KEYS + " THEN (stage.value->>'dollars')::numeric ELSE 0 END), "
        "       count(*) FILTER (WHERE " + ON_OUR_KEYS + " AND stage.value->>'dollars' IS NULL) "
        "FROM reviews r, jsonb_each(r.usage->'stages') AS stage "
        "WHERE " + WHOLE_COST + " "
        "  AND r.created_at >= now() - make_interval(days => %s)" + scope +
        " GROUP BY 1 ORDER BY 4 DESC NULLS LAST, 1", [days] + args).fetchall()
    return [{"stage": stage, "reviews": int(n),
             "calls": None if calls is None else int(calls),
             "dollars": None if dollars is None else float(dollars),
             "unpriced": int(unpriced)}
            for stage, n, calls, dollars, unpriced in rows]


def stage_shares(rows: list[dict]) -> list[tuple[dict, Optional[float]]]:
    """`(row, share)` for `cost_by_stage` rows: a priced stage's share of the PRICED total, `None` for a stage nobody could
    price or a window whose priced total is nothing. ONE DERIVATION for the account's "Aşamaya göre maliyet" (`admin_account`)
    and the operator's models page, so the two cannot price a stage's share over two different totals (moved from
    `panel._stage_shares` in premium panels S4, Task 13, so a page module reads it too)."""
    total = sum(r["dollars"] for r in rows if r["dollars"] is not None)
    return [(r, r["dollars"] / total if r["dollars"] is not None and total else None) for r in rows]


def by_provider(conn: Any, *, installation_id: Optional[int] = None, days: int = 30) -> list:
    """`(provider, calls, dollars, seconds, failed)` — the vendors a window's reviews used.

    RECORDED ONLY BY THE GATEWAY CLIENT, so a window served entirely by a direct vendor
    answers empty — which is a fact about the seat and not a gap in the record. The caller
    draws nothing rather than a zero, because a zero here would read as "no vendor was
    paid".
    """
    days = _days(days)
    scope, args = _scope(installation_id)
    return conn.execute(
        "SELECT prov.key, "
        "       coalesce(sum((prov.value->>'calls')::numeric), 0)::bigint, "
        "       coalesce(sum((prov.value->>'dollars')::numeric), 0), "
        "       coalesce(sum((prov.value->>'seconds')::numeric), 0), "
        "       coalesce(sum((prov.value->>'failed')::numeric), 0)::bigint "
        "FROM reviews r, jsonb_each(r.usage->'by_provider') AS prov "
        "WHERE r.usage->'by_provider' IS NOT NULL "
        "  AND r.created_at >= now() - make_interval(days => %s)" + scope +
        " GROUP BY 1 ORDER BY 3 DESC", [days] + args).fetchall()


#: A REVIEW THAT RECORDED WHICH OF ITS LENSES DIED — `usage->'lens_failures'` a list, the engine's own record (`records.
#: completion`): the population `lens_failures` counts the entries of, so a count of reviews and a count of their failures
#: are one set.
_LENSES_RECORDED = "coalesce(jsonb_typeof(r.usage->'lens_failures'), '') = 'array'"

#: The label the look records its one run under (`look/pipeline.LABEL`, in the funnel's `lens_yields`), written here because
#: importing the look reaches the engine.
LOOK_LABEL = "look"

#: A REVIEW THAT RAN PARTS THAT CAN DIE ALONE, over the alias `r`: its lenses (the agents) or its units (lite and ultra-lean,
#: each a `lite unit <i>` in `lens_failures` when it died) — every review that recorded its lens list, BUT THE LOOK'S: one
#: run over the whole pull request, which answers or fails the review, so it records no part that died and no part that ran
#: (`run_look`: `lens_failures=[]`, `lens_yields={LABEL: n}`). Counted, an empty list would read as "every part ran"; it is
#: neither that nor a failure (premium panels S4, Task 9's ruling: the nothing-wrong-vs-never-ran rule, both ways).
#:
#: AND NOT ONE THAT RAN NO PART AT ALL (Task 9's review): an empty list of the dead beside an empty `lens_yields` is a review
#: whose roster ran nothing — the gate let no lens through — which is no review where everything ran either. A record with
#: no `lens_yields` (one older than the key) is read by its list alone.
RUNS_PARTS = (f"{_LENSES_RECORDED} AND NOT coalesce((r.funnel->'lens_yields') ? '{LOOK_LABEL}', false) "
              "AND NOT (r.usage->'lens_failures' = '[]'::jsonb AND coalesce(r.funnel->'lens_yields' = '{}'::jsonb, false))")


def reviews_running_parts(conn: Any, *, installation_id: Optional[int] = None, days: int = 30) -> int:
    """How many reviews of the window ran agents or units (`RUNS_PARTS`): the population `lens_failures(parts_only=True)`
    counts the failures of — Etkinlik's "Çalışmayan ajanlar" and the overview's row that leads there."""
    days = _days(days)
    scope, args = _scope(installation_id)
    return int(conn.execute(
        f"SELECT count(*) FROM reviews r WHERE {RUNS_PARTS} "  # noqa: S608 - constants above
        "AND r.created_at >= now() - make_interval(days => %s)" + scope, [days] + args).fetchone()[0])


def lens_failures(conn: Any, *, installation_id: Optional[int] = None, days: int = 30,
                  parts_only: bool = False) -> list:
    """`(label, failures)` — every label a review recorded in `usage->'lens_failures'`, counted
    across reviews. `parts_only` reads the reviews that ran agents or units alone (`RUNS_PARTS`), the population
    `reviews_running_parts` counts: Etkinlik's agents and the overview's row that leads there.

    NOT ONLY AGENTS (task 16, judgement 8; found by task 11's review). The lens engine recorded a lens
    that raised there under `hunt.lenses.failure_label`, and `review._dedup_or_degrade` recorded a STAGE
    of the review that died in the same list (`semantic_dedup`) — until that engine went on 2026-11-24;
    the stored rows carry both — so a row here is an agent or a stage and nothing on the row says which.
    `panel._failures_by_kind` is the one reader that splits them, by whether the roster answers for the
    label; a caller that counts these rows as "agents that did not run" counts a dedup outage as one."""
    days = _days(days)
    scope, args = _scope(installation_id)
    parts = f" AND {RUNS_PARTS}" if parts_only else ""
    return conn.execute(
        "SELECT coalesce(e->>0, 'unknown') AS lens, count(*) FROM reviews r, "
        f"     jsonb_array_elements(CASE WHEN {_LENSES_RECORDED} "
        "                               THEN r.usage->'lens_failures' ELSE '[]'::jsonb END) e "
        "WHERE r.created_at >= now() - make_interval(days => %s)" + scope + parts +
        " GROUP BY 1 ORDER BY 2 DESC, 1", [days] + args).fetchall()


#: 🔴 A WEEK, FIXED, FOR WHAT NEEDS A HAND. The strip and the badge read the window's count, and on 2026-09-05 that was
#: twenty failures in red — every one of them from a defect fixed on 2026-09-02 or earlier — for the rest of a thirty-day
#: window. A failure a week old is history, not a hand needed. İş kuyruğu's count, its first tab (El atılacak), the
#: overview's failed row (`failed_deliveries`) and `deliveries`' `failed_week` all read this one span (`attention_sql`), and
#: the overview's partial-review row reads the same week (`partial_by_account`).
ATTENTION_DAYS = 7

#: THE MOMENT A DELIVERY CAME TO REST, over the alias `d`: `processed_at`, which every settling writer stamps — and the
#: only writer of `failed`, `queue._RELEASE_FAILED`, stamps it with the moment it gave up — or, where a row carries none,
#: the moment it arrived. A week of failures is counted from HERE and not from `received_at`: a delivery held for ten days
#: and given up on yesterday is yesterday's, so the queue's foot and El atılacak's failed half are one set (queue map D2).
GAVE_UP_AT = "coalesce(d.processed_at, d.received_at)"

#: How far back İş kuyruğu's settled tab (Son 24 saat) and its card list what came to rest.
SETTLED_HOURS = 24

#: The deliveries the queue gave up on within `%(days)s` days of the moment it gave up — `attention_sql`'s failed half
#: and `deliveries`' two failure spans, one text.
_GAVE_UP_WITHIN = (f"(d.state = '{states.STATE_FAILED}' "
                   f"AND {GAVE_UP_AT} >= now() - make_interval(days => %(days)s))")


def attention_sql() -> str:
    """WHAT NEEDS A HAND, over the alias `d`: a delivery stranded past `reconcile.STRANDED_AFTER`, or one the queue gave up
    on within `ATTENTION_DAYS` (`_GAVE_UP_WITHIN`). Its placeholders are `_queue_params`'.

    BUILT AT CALL TIME, NEVER COPIED AT IMPORT, so one seam (`reconcile.STRANDED_PREDICATE`) reaches the scan, the
    sidebar's count and every queue read alike: an import-time copy would let a test break one reader while the others
    still printed a number."""
    return f"(({reconcile.STRANDED_PREDICATE}) OR {_GAVE_UP_WITHIN})"


def _queue_params(**more: Any) -> dict:
    """The one mapping every queue statement passes: the stranded predicate's values, `ATTENTION_DAYS`, `SETTLED_HOURS`."""
    return {**reconcile.stranded_params(), "days": ATTENTION_DAYS, "hours": SETTLED_HOURS, **more}


def _count(conn: Any, where: str, params: dict) -> int:
    return int(conn.execute(f"SELECT count(*) FROM webhook_deliveries d WHERE {where}", params).fetchone()[0])


def attention_count(conn: Any) -> int:
    """How many deliveries need a hand (`attention_sql`): İş kuyruğu's count in the sidebar, and El atılacak's."""
    return _count(conn, attention_sql(), _queue_params())


def deliveries(conn: Any, *, days: int = 30) -> dict:
    """The queue as the operator needs it: rows per state, the oldest pending REVIEW
    delivery's lateness in seconds (or `None`), the oldest pending DIARY job's beside it,
    the deliveries that failed their last attempt, and how many of those gave up inside
    the window (`failed_recent`) and inside the week (`failed_week`, `ATTENTION_DAYS`).

    🔴 TWO LATENESSES, BECAUSE THE QUEUE SERVES REVIEWS FIRST ON PURPOSE. A diary job waits
    behind every review (`queue._CLAIM`), and a deploy-day backfill keeps many waiting, so
    counted together a backfill burst read as reviews being late and tripped the operator's
    alarm (`admin_overview.overdue` reads `oldest_pending_s`: the overview's overdue row and
    its service card). `oldest_pending_s` is review work alone (`states.CLAIM_TIER` 0; a NULL
    kind is a review), so a console question waiting behind a review on purpose is not read
    as a late review either; `oldest_diary_pending_s` is the diary's (`states.IS_DIARY`), and
    nothing alarms on it.

    🔴 THE BADGE COUNTS THE WINDOW, NOT ALL TIME. Twenty `failed` rows from an installation
    uninstalled a week earlier kept the rail's Queue badge red for good; a number that
    never goes down is a number nobody reads. `by_state` stays all-time — it is the
    queue's own table — and the badge and the attention strip read `failed_recent`.

    BOTH SPANS ARE COUNTED FROM THE MOMENT THE QUEUE GAVE UP (`GAVE_UP_AT`), the moment
    El atılacak counts its failed half from — one "this week" for the foot and the tab.
    """
    by_state = {k: int(v) for k, v in conn.execute(
        "SELECT state, count(*) FROM webhook_deliveries GROUP BY state").fetchall()}
    failed_recent = _count(conn, _GAVE_UP_WITHIN, {"days": _days(days)})
    failed_week = _count(conn, _GAVE_UP_WITHIN, {"days": ATTENTION_DAYS})
    # 🔴 LATE IS MEASURED OVER THE ROWS A CLAIM COULD TAKE NOW (`states.NOT_WAITING`, the clause the claim and the
    # stranded predicate read), FROM WHEN A WORKER COULD FIRST HAVE TAKEN THEM (`reconcile.DUE_SINCE`): the moment the
    # row became work (`reconcile.IN_QUEUE_SINCE` — a delivery an operator put back a minute ago is not a stale queue),
    # or the end of its own wait when that is later. A diary settle waits on purpose and a rate-limited diary job
    # longer, so counting from `received_at` over every pending row made the overdue row fire on work doing exactly what
    # it was told. The clause is not implied here as it is in the stranded predicate: without it a row still waiting
    # would put a moment to come under `min` and read as a negative age.
    late = (f"SELECT extract(epoch FROM now() - min({reconcile.DUE_SINCE})) FROM webhook_deliveries d "
            f"WHERE d.state = 'pending' AND {NOT_WAITING} AND ")
    oldest = conn.execute(late + f"{CLAIM_TIER} = 0",
                          {"diary": list(DIARY_KINDS), "console": list(CONSOLE_KINDS)}).fetchone()[0]
    oldest_diary = conn.execute(late + IS_DIARY, {"diary": list(DIARY_KINDS)}).fetchone()[0]
    failed = conn.execute(
        "SELECT delivery_id, event, attempts, left(coalesce(last_error, ''), 120), received_at "
        "FROM webhook_deliveries WHERE state = 'failed' ORDER BY received_at DESC LIMIT 10"
    ).fetchall()
    return {"by_state": by_state,
            "oldest_pending_s": float(oldest) if oldest is not None else None,
            "oldest_diary_pending_s": float(oldest_diary) if oldest_diary is not None else None,
            "failed": failed, "failed_recent": failed_recent, "failed_week": failed_week}


class FailedDelivery(NamedTuple):
    """One delivery the queue gave up on within `ATTENTION_DAYS`, as the overview names it (`failed_deliveries`).

    `at` IS THE MOMENT IT GAVE UP (`GAVE_UP_AT`), the moment El atılacak counts its failed half from. `repo` and `pr` are
    read off the stored body by `identity.target_from_body`, in Python, as `queue_list` reads them, and are `None` for a
    body that names no pull request, one over `records.PARSEABLE_BODY_BYTES`, or one that is not JSON."""
    delivery_id: str
    repo: Optional[str]
    pr: Optional[int]
    at: dt.datetime
    attempts: int
    last_error: Optional[str]


def failed_deliveries(conn: Any, *, limit: int) -> "list[FailedDelivery]":
    """El atılacak's failed half (`attention_sql`'s `_GAVE_UP_WITHIN`, over `ATTENTION_DAYS`), the newest give-up first, at
    most `limit` — the overview's failed row names the first. Its count is `deliveries`' `failed_week`, the same clause."""
    # IMPORTED HERE, `queue_list`'s reason: `records` reaches the engine's whole import graph.
    from diffox.service.records import PARSEABLE_BODY_BYTES  # noqa: PLC0415
    found = conn.execute(
        "SELECT d.delivery_id, d.event, CASE WHEN octet_length(d.body) <= %(cap)s THEN d.body END, "
        f"       {GAVE_UP_AT} AS moment, d.attempts, d.last_error "
        f"FROM webhook_deliveries d WHERE {_GAVE_UP_WITHIN} ORDER BY moment DESC, d.delivery_id LIMIT %(limit)s",
        {"days": ATTENTION_DAYS, "cap": PARSEABLE_BODY_BYTES, "limit": int(limit)}).fetchall()
    rows = []
    for delivery_id, event, body, at, attempts, error in found:
        target = identity.target_from_body(event, bytes(body)) if body is not None and event else None
        rows.append(FailedDelivery(delivery_id, target.repo if target else None, target.pr if target else None, at,
                                   int(attempts), error))
    return rows


def partial_by_account(conn: Any, *, days: int = ATTENTION_DAYS) -> "list[tuple[int, str, int]]":
    """`(installation_id, login, partial reviews)` over the reviews filed in the last `days`, the account with the most
    first (then by login, then by id, so two loads list a tie one way). A partial review is one an agent or a stage of it
    did not finish (`reviews.partial`, `records.completion`'s reading of the engine's artifact).

    `days` IS USED AS GIVEN, never through `_days`: that clamp answers 30 for a span outside `WINDOWS`, and the overview's
    week is `ATTENTION_DAYS`, a different decision from the windows a page offers."""
    return [(int(iid), login, int(n)) for iid, login, n in conn.execute(
        "SELECT r.installation_id, i.account_login, count(*) FROM reviews r "
        "JOIN installations i ON i.installation_id = r.installation_id "
        "WHERE r.partial AND r.created_at >= now() - make_interval(days => %s) "
        "GROUP BY r.installation_id, i.account_login "
        "ORDER BY count(*) DESC, i.account_login, r.installation_id", (int(days),)).fetchall()]


class QueueRow(NamedTuple):
    """One delivery as İş kuyruğu draws it (`queue_list`).

    `at` IS THE MOMENT OF THE STATE THE ROW IS IN: since when a worker could have taken an unfinished one — its arrival,
    the moment it came back to the queue, or the end of its own wait (`reconcile.DUE_SINCE`) — and when it came to rest
    (`GAVE_UP_AT`) for a settled one. `repo` and `pr` are read off the stored body by `identity.target_from_body` — in
    Python, never cast in SQL, because a `forged` body need not be UTF-8 — and are `None` for a body that names no pull
    request, one over `records.PARSEABLE_BODY_BYTES`, or one that is not JSON. `stalled` is the stranded predicate's
    answer for the row; `forgotten` says its body was replaced by a skeleton (`records.forget_old_bodies`).
    `waiting` says an unfinished row is still waiting out its own `not_before` (`states.NOT_WAITING` false, v0.110's
    repo diary): no worker may take it yet, it is never `stalled`, and its `at` is the moment its wait ends."""
    delivery_id: str
    event: Optional[str]
    action: Optional[str]
    kind: Optional[str]
    state: str
    attempts: int
    last_error: Optional[str]
    at: dt.datetime
    login: Optional[str]
    installation_id: Optional[int]
    repo: Optional[str]
    pr: Optional[int]
    stalled: bool
    forgotten: bool
    waiting: bool = False


#: Each of İş kuyruğu's views as its `WHERE` over the alias `d` and the order its list is read in, BUILT AT CALL TIME
#: (`attention_sql`'s reason). El atılacak: what needs a hand, the newest need first. Bekleyen: every unfinished delivery
#: that is NOT stranded, the one that has waited longest first — a stranded row is El atılacak's, so each row is in one
#: tab, and a row waiting out its own `not_before` is Bekleyen's, after every row a worker could already take (its
#: `reconcile.DUE_SINCE` is still to come). Son 24 saat: what came to rest in the last `SETTLED_HOURS`, the newest
#: first.
QUEUE_VIEWS = ("attention", "pending", "latest")


def _view_where(view: str) -> str:
    if view == "attention":
        return attention_sql()
    if view == "pending":
        return f"(d.state = ANY(%(unfinished)s) AND NOT ({reconcile.STRANDED_PREDICATE}))"
    if view == "latest":
        return f"(d.state <> ALL(%(unfinished)s) AND {GAVE_UP_AT} >= now() - make_interval(hours => %(hours)s))"
    raise ValueError(f"no queue view {view!r}; the views are {QUEUE_VIEWS}")


_VIEW_ORDER = {"attention": "DESC", "pending": "ASC", "latest": "DESC"}


def _moment_sql() -> str:
    """A delivery's `moment` as SQL over `webhook_deliveries d`: when it came into the queue or out of its own wait while it is
    unfinished (`reconcile.DUE_SINCE`), when the queue gave up on it otherwise — the column İş kuyruğu's tabs and Teslimatlar'
    day order by, and the one `delivery_place` ranks by, so a row's place is where the list puts it. BUILT AT CALL TIME
    (`attention_sql`'s reason)."""
    return f"CASE WHEN d.state = ANY(%(unfinished)s) THEN {reconcile.DUE_SINCE} ELSE {GAVE_UP_AT} END"


def _queue_rows(conn: Any, where: str, *, order: str, params: dict) -> "tuple[list[QueueRow], int]":
    """`QueueRow`s of the deliveries `where` names (over the alias `d`), in `order` — `ORDER BY` text over the column
    `moment` and `d.` — at most `params["limit"]`, and how many `where` holds in all: İş kuyruğu's tabs (`queue_list`) and
    Teslimatlar's day (`deliveries_on`) read ONE ROW, so a delivery cannot read one way on the queue and another on its
    account's page. `params` carries `where`'s own placeholders over `_queue_params`' and `cap`.

    ROWS AND COUNT ARE ONE STATEMENT (`count(*) OVER ()`, evaluated before the `LIMIT`), so a list's number is its length
    on one snapshot: two statements in a transaction that does not hold one snapshot can disagree by a delivery that
    arrived between them. BUILT AT CALL TIME (`attention_sql`'s reason)."""
    found = conn.execute(
        "SELECT d.delivery_id, d.event, d.action, d.kind, d.state, d.attempts, d.last_error, "
        f"       {_moment_sql()} AS moment, "
        "       i.account_login, d.installation_id, "
        "       CASE WHEN octet_length(d.body) <= %(cap)s THEN d.body END, "
        f"       ({reconcile.STRANDED_PREDICATE}), d.body_forgotten_at IS NOT NULL, "
        f"       (d.state = ANY(%(unfinished)s) AND NOT {NOT_WAITING}), count(*) OVER () "
        "FROM webhook_deliveries d LEFT JOIN installations i ON i.installation_id = d.installation_id "
        f"WHERE {where} ORDER BY {order} LIMIT %(limit)s",
        params).fetchall()
    rows = []
    for (delivery_id, event, action, kind, state, attempts, error, at, login, iid, body, stalled, forgotten, waiting,
         _all) in found:
        target = identity.target_from_body(event, bytes(body)) if body is not None and event else None
        rows.append(QueueRow(delivery_id, event, action, kind, state, int(attempts), error, at, login,
                             None if iid is None else int(iid), target.repo if target else None,
                             target.pr if target else None, bool(stalled), bool(forgotten), bool(waiting)))
    # NO ROW AT A POSITIVE LIMIT IS A LIST OF NOTHING: the `LIMIT` cuts after the count, it never empties a list.
    return rows, int(found[0][-1]) if found else 0


def queue_list(conn: Any, view: str, *, limit: int) -> "tuple[list[QueueRow], int]":
    """The first `limit` deliveries of İş kuyruğu's `view` (`QUEUE_VIEWS`), and how many the view holds in all, from one
    statement (`_queue_rows`), so a tab's number is the length of the list under it. A `limit` under 1 draws no row to
    carry the count, so it is asked for alone — still of the same `WHERE`, which `queue_counts` also reads."""
    # IMPORTED HERE: `records` reaches the engine's whole import graph, and `kit` — a leaf — imports this module.
    from diffox.service.records import PARSEABLE_BODY_BYTES  # noqa: PLC0415
    where = _view_where(view)
    params = _queue_params(cap=PARSEABLE_BODY_BYTES, limit=int(limit))
    if limit < 1:
        return [], _count(conn, where, params)
    return _queue_rows(conn, where, order=f"moment {_VIEW_ORDER[view]}, d.delivery_id", params=params)


def _day_scope(day: dt.date, waiting: bool) -> "tuple[str, str, dt.datetime]":
    """`(where, held, start)` for one installation's UTC `day` of deliveries (`deliveries_on`'s population, over `d` and the
    placeholders `iid`, `start` and `refused`): THE ONE DEFINITION of which rows a day holds, read by the list, its count and
    `delivery_place`, so a row's place is its place in THAT list. `held` is the waiting account's refused rows alone, which
    the newest-of-all-time statement reads as well."""
    # IMPORTED HERE, `queue_list`'s reason.
    from diffox.service.records import REFUSED_INSTALLATION  # noqa: PLC0415
    start = dt.datetime.combine(day, dt.time(), dt.timezone.utc)
    held = f"(d.installation_id IS NULL AND {REFUSED_INSTALLATION} = %(iid)s)"
    named = f"(d.installation_id = %(iid)s OR {held})" if waiting else "d.installation_id = %(iid)s"
    # THE DAY'S END IS THE DATABASE'S ARITHMETIC, NOT PYTHON'S: `start + timedelta(days=1)` raises `OverflowError` for the
    # calendar's last day (`?day=9999-12-31`, a date `fmt.read_day` reads), a 500 for an address anyone can type. A UTC day is
    # 24 hours whatever the session's TimeZone, so `make_interval(hours => 24)` and not `interval '1 day'`, which a zone
    # with daylight saving would stretch or shrink.
    where = (f"({named} AND d.received_at >= %(start)s "
             "AND d.received_at < %(start)s + make_interval(hours => 24))")
    return where, held, start


def delivery_place(conn: Any, *, installation_id: int, day: dt.date, delivery_id: str, waiting: bool = False) -> Optional[int]:
    """Where `delivery_id` stands in `deliveries_on`'s list of the same installation, day and `waiting` — 0 for the first row —
    or `None` when that list does not hold it (another account's, another day's, no delivery at all). Ranked by the list's own
    order and over its own rows (`_day_scope`, `_moment_sql`), in one statement: Teslimatlar grows its batch to this row and
    anchors on it (`#d-{place}`) for a delivery Kayıt arama opened (Task 19b)."""
    where, _held, start = _day_scope(day, waiting)
    params = _queue_params(iid=int(installation_id), start=start, refused=states.STATE_NOT_ALLOWED, guid=delivery_id)
    row = conn.execute(
        "SELECT place FROM (SELECT d.delivery_id, "  # noqa: S608 - built from the module's own fragments
        f"row_number() OVER (ORDER BY {_moment_sql()} DESC, d.delivery_id) - 1 AS place "
        f"FROM webhook_deliveries d WHERE {where}) ranked WHERE ranked.delivery_id = %(guid)s", params).fetchone()
    return None if row is None else int(row[0])


def deliveries_on(conn: Any, *, installation_id: int, day: dt.date, limit: int,
                  waiting: bool = False) -> "tuple[list[QueueRow], int, Optional[dt.datetime]]":
    """Teslimatlar (premium panels S4, Task 17): the first `limit` of one installation's deliveries that ARRIVED on the
    UTC `day` — `received_at` from that day's UTC midnight to the next, the day `accepted` counts (`fmt.utc_day`), never
    the moment a row's state carries, so a delivery received at 23:59 and settled at 00:01 is the day before's — newest
    first; how many that day holds; and the installation's newest `received_at` of all time (`None` for one nothing was
    ever delivered for), so an empty day can say when the last one came.

    THE ROW AND ITS ORDER ARE İŞ KUYRUĞU'S (`_queue_rows`): a row's moment is the moment of the state it is in
    (`QueueRow.at`) and the newest such moment is first, as the queue's settled tab orders its own, so the Zaman column
    reads in the order it is drawn. A repo-diary job the installation queued is one of its deliveries and is listed
    (v0.110: a job row carries the installation it records for). A `limit` under 1 is the day's count alone, as
    `queue_list`'s is.

    AN INSTALLATION'S DELIVERIES ARE THE ROWS THAT NAME IT (`installation_id`), which the front door writes with `pending`
    alone (`webhook._queue`): a delivery settled at the door — an installation event, a `duplicate` — names none, and is
    on no account's page, as it was on none before this tab.

    🔴 EXCEPT AN ACCOUNT STILL WAITING FOR APPROVAL (`waiting`: pending and installed, the head's own `waiting`, the gate
    that draws Onayla): the gate's `not_allowed` rows ARE its pull requests, held, and name it only inside their body —
    so they are matched the one way `records.waiting_deliveries` matches them for Onayla (`records.REFUSED_INSTALLATION`,
    a cast only a refused row ever reaches), listed and counted in the day and in the newest of all time. Without them the
    tab said "no delivery ever came" to an account whose pull requests were waiting on the operator (the controller's
    ruling on Task 17's first concern). AN ACCOUNT THAT IS LET IN KEEPS THE OLD POPULATION, and no cast is asked of any
    row for it: a refused row that outlived its gate is not a hand to lend (`waiting_deliveries`' own reason)."""
    # IMPORTED HERE, `queue_list`'s reason.
    from diffox.service.records import PARSEABLE_BODY_BYTES  # noqa: PLC0415
    where, held, start = _day_scope(day, waiting)
    params = _queue_params(cap=PARSEABLE_BODY_BYTES, limit=int(limit), iid=int(installation_id), start=start,
                           refused=states.STATE_NOT_ALLOWED)
    rows, total = (([], _count(conn, where, params)) if limit < 1
                   else _queue_rows(conn, where, order="moment DESC, d.delivery_id", params=params))
    # THE NEWEST OF ALL TIME IN ONE STATEMENT, each half on its own index: the account's rows, and — for a waiting account —
    # the refused rows (`state` leads `webhook_deliveries_claimable`), never a cast over the whole table.
    newest = "(SELECT max(d.received_at) FROM webhook_deliveries d WHERE d.installation_id = %(iid)s)"
    if waiting:
        newest = (f"GREATEST({newest}, (SELECT max(d.received_at) FROM webhook_deliveries d "
                  f"WHERE d.state = %(refused)s AND {held}))")
    last = conn.execute(f"SELECT {newest}", params).fetchone()[0]
    return rows, total, last


def work_ids(conn: Any, *, limit: int) -> "list[str]":
    """The ids of the deliveries a worker could hold — `pending` or `claimed`, whatever tab of İş kuyruğu they stand
    in — in the order a worker takes them, at most `limit`. What the queue page asks `queue.in_flight` about, so "in
    progress now" is one population however the page is cut.

    IN THE CLAIM'S ORDER AND OVER THE CLAIM'S "NOT YET" (v0.110's repo diary): review work before diary work, then
    the oldest (`queue._CLAIM`'s `ORDER BY`, `states.CLAIM_TIER`), and no row still waiting out its own `not_before`
    (`states.NOT_WAITING`) — no claim takes one, so no worker can hold it. Ordered by arrival alone, a deploy-day
    burst of diary jobs, or of settles waiting out their fold, could fill the probe (`admin_queue.IN_FLIGHT_PROBE`)
    ahead of the review a worker really holds, and the card would say "in progress now: at least 0"."""
    return [row[0] for row in conn.execute(
        f"SELECT d.delivery_id FROM webhook_deliveries d WHERE d.state = ANY(%(held)s) AND {NOT_WAITING} "
        f"ORDER BY {CLAIM_TIER}, d.received_at, d.delivery_id LIMIT %(limit)s",
        {"held": [states.STATE_PENDING, states.STATE_CLAIMED], "diary": list(DIARY_KINDS), "console": list(CONSOLE_KINDS),
         "limit": int(limit)}).fetchall()]


def queue_counts(conn: Any) -> dict:
    """İş kuyruğu's figures: `attention` (El atılacak's count), `pending` (Bekleyen's), `oldest_s` (how long Bekleyen's oldest
    has waited), `stranded` (the stranded predicate's, the part of `attention` nothing gave up on), `settled` — what came
    to rest in the last `SETTLED_HOURS`, by state, a state with no rows absent — and `first_try`, how many of the settled
    day's DONE deliveries a worker finished the first time it took them. Each over the `WHERE` its view lists by.

    `first_try` IS READ IN THE STATEMENT THAT COUNTS `settled`, so the two are one snapshot and one population: a `done` row
    whose `attempts` is at most 1. `attempts` is the claims that counted against the delivery's budget (`queue._CLAIM` adds
    one a handout, and a release that waits on purpose gives it back, `queue._RELEASE_LATER`), so one is "the first try"
    whatever number of times a rate limit put the row back — and a delivery that needed a second counted try is not in it.
    NOR IS ONE AN OPERATOR PUT BACK: `queue._REQUEUE` sets `attempts` to 0 so the engine may run again,
    which wipes the failed tries from the row; the route's `requeue` audit row (`actions`, `target` = the delivery) is
    what still says them, so a delivery with one is not a first try however its next handout went.

    `oldest_s` IS READ OVER BEKLEYEN'S OWN SET (`_view_where("pending")`, the predicate its count and its list read), so the
    figure, its link and its age are one population: a stranded delivery is El atılacak's, and neither counts toward Bekleyen
    nor ages it. Of that set it leaves out the repo diary's jobs and the console's (`states.CLAIM_TIER` above 0: they wait behind every review on purpose,
    the reason `deliveries` keeps two lateness figures) and a row still waiting out its own `not_before` (`states.NOT_WAITING`:
    no worker could take it yet, so it has waited for nothing), and counts each from when a worker could first have taken it
    (`reconcile.DUE_SINCE`). `None` when no such delivery waits; a count over a set that holds only the diary's jobs is not a
    count of nothing, which `admin_overview` says in its own words."""
    params = _queue_params()
    settled, first_try = {}, 0
    for state, n, first in conn.execute(
            f"SELECT d.state, count(*), count(*) FILTER (WHERE d.attempts <= 1 AND NOT EXISTS ("
            f"SELECT 1 FROM actions a WHERE a.action = 'requeue' AND a.target = d.delivery_id)) "
            f"FROM webhook_deliveries d WHERE {_view_where('latest')} GROUP BY d.state", params).fetchall():
        settled[state] = int(n)
        if state == states.STATE_DONE:
            first_try = int(first)
    oldest = conn.execute(
        f"SELECT extract(epoch FROM now() - min({reconcile.DUE_SINCE})) FROM webhook_deliveries d "
        f"WHERE {_view_where('pending')} AND {NOT_WAITING} AND {CLAIM_TIER} = 0",
        {**params, "diary": list(DIARY_KINDS), "console": list(CONSOLE_KINDS)}).fetchone()[0]
    return {"attention": _count(conn, _view_where("attention"), params),
            "pending": _count(conn, _view_where("pending"), params),
            "oldest_s": float(oldest) if oldest is not None else None,
            "stranded": _count(conn, f"({reconcile.STRANDED_PREDICATE})", params),
            "settled": settled, "first_try": first_try}


def fleet(conn: Any, *, days: int = 30) -> list:
    """`(installation_id, login, status, reviews, dollars, partial, up, down, last, rated)` per installation, the busiest
    first — the operator's table. NO BALANCE AND NO CHARGE: what the window was charged rode after `last` until nothing was
    charged (cleanup 8d of the own-key program).

    `up`/`down` ARE THE FINDINGS' OWN THUMBS since 2026-10-08, one vote per standing comment
    (`_finding_votes_by`, `totals`'s derivation — the summary stopped asking), and `rated` is how many standing
    COMMENTS of the window a scan has read (it was how many summaries), which is what makes `up`/`down` a
    measurement: an account no scan has reached has `None` in both and `0` here, and summed to 0 it would be
    indistinguishable from an account nobody reacted for."""
    days = _days(days)
    rows = conn.execute(
        "SELECT i.installation_id, i.account_login, i.status, "
        f"       count(r.review_id), coalesce(sum({OUR_COST}), 0), "
        "       count(r.review_id) FILTER (WHERE r.partial), "
        "       max(r.created_at) "
        "FROM installations i LEFT JOIN reviews r ON r.installation_id = i.installation_id "
        "  AND r.created_at >= now() - make_interval(days => %s) "
        "GROUP BY i.installation_id, i.account_login, i.status, i.installed_at "
        "ORDER BY count(r.review_id) DESC, i.installed_at DESC", (days,)).fetchall()
    votes = _finding_votes_by(conn, "installation_id", " AND r.created_at >= now() - make_interval(days => %s)",
                              (days,))
    # `up`/`down` AT 6 AND 7, `rated` last. Columns of the SQL: id, login, status, reviews, dollars, partial, last.
    return [(*row[:6], *(votes[row[0]][:2] if row[0] in votes else (None, None)), row[6],
             votes[row[0]][2] if row[0] in votes else 0) for row in rows]


# --- search (2026-09-06) ------------------------------------------------------------------

# A PULL REQUEST IS READ BY `records.pull_request_query`, the one reading every search box shares (premium panels S2):
# the `#` separates a repository from a number (2026-09-07) — `acme/api2` is a repository's name — and bare `7` and
# `#7` stay pull-request numbers. This module held its own copy until two disagreed.


def _like(q: str) -> str:
    """`q` as an ILIKE pattern: the wildcards a person could type are literal. `records._like`, the one copy."""
    from diffox.service.records import _like as like  # noqa: PLC0415

    return like(q)


def _search_text(q: Any) -> str:
    """`records.search_text`, the one reading of a search (a NUL out, trimmed, cut), imported where it is used: `records`
    imports this module's neighbours, and the readers below are its only callers here."""
    from diffox.service.records import search_text  # noqa: PLC0415

    return search_text(q)


#: HOW MANY ROWS A SEARCH ANSWERS, a kind at a time — the default of `search_reviews`, `search_accounts`,
#: `search_deliveries` and both `search_files` (this module's and `posted`'s), which Kayıt arama asks for by name and reads back: a group that came back this long may hold more, and
#: says "the first {n}" rather than reading as a total (Task 9's review).
SEARCH_ROWS = 20


def search_reviews(conn: Any, installation_ids: list, q: str, limit: int = SEARCH_ROWS, *, scopes: Any = None) -> list:
    """Reviews matching `q` within `installation_ids`, newest first: a repository name
    (`ILIKE`), a pull request number (`#7`, `7`) or both (`acme/api#7`).
    `(installation_id, review_id, repo, pr, created_at, completed, partial, settled,
    found, published, held)`. (What the review was charged stood before `held` until nothing was charged: cleanup 8d.)

    THE `published` SLOT CARRIES THE ENGINE'S COUNT here, and the operator's route replaces it by what was SHOWN
    (`posted.shown_by_review`) before it hands the rows over, as the customer's does; the customer's search shares this read.

    `held` IS APPENDED, and it is the Reviews tab's own `held` predicate — the review still
    holds a finding a manager could publish — read from `records.REVIEW_STATUS_WHERE` rather
    than retyped, so a search hit's `held` and the Reviews tab's `held` filter select one set.

    `scopes` NARROWS EACH ACCOUNT TO WHAT ITS READER MAY READ (`_accounts`), and an account `installation_ids` names and
    `scopes` does not is read as none: the customer's search hands both."""
    from diffox.service.records import REVIEW_STATUS_WHERE, pull_request_where  # noqa: PLC0415

    q = _search_text(q)
    if installation_ids is not None and not installation_ids:
        return []
    if not q:
        return []
    # `installation_ids=None` IS THE OPERATOR'S SCOPE — every installation; a list is a
    # customer's, and an empty list is a customer with nothing to search.
    where, args = (_accounts([int(iid) for iid in installation_ids], scopes) if installation_ids is not None
                   else ("TRUE", []))
    pr = pull_request_where(q)
    if pr is not None:
        where += pr[0]
        args += pr[1]
    else:
        where += " AND r.repo ILIKE %s"
        args.append(_like(q))
    args.append(limit)
    return conn.execute(
        "SELECT r.installation_id, r.review_id, r.repo, r.pr, r.created_at, r.completed, r.partial, "
        "       r.funnel->>'settled', "
        "       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id), "
        "       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id AND f.published), "
        "       TRUE" + REVIEW_STATUS_WHERE["held"] + " "
        "FROM reviews r WHERE " + where + " ORDER BY r.created_at DESC LIMIT %s", args).fetchall()


def search_files(conn: Any, installation_ids: list, q: str, limit: int = SEARCH_ROWS) -> list:
    """Files a finding named, matching `q`, within `installation_ids`: `(file, findings,
    shown, last_review_at, latest_review_id, installation_id)`, most recent first. ONE ROW PER ACCOUNT AND FILE: a path
    two accounts both name (`package.json`) is two rows, each counting its own account's findings and naming its own
    latest review, never one count under the newer account's name."""
    q = _search_text(q)
    if not installation_ids or not q:
        return []
    return conn.execute(
        "SELECT f.file, count(*), count(*) FILTER (WHERE f.published), max(r.created_at), "
        "       (array_agg(r.review_id ORDER BY r.created_at DESC))[1], "
        "       r.installation_id "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = ANY(%s) AND f.file ILIKE %s "
        "GROUP BY r.installation_id, f.file ORDER BY 4 DESC LIMIT %s", (list(installation_ids), _like(q), limit)).fetchall()


#: AN ACCOUNT A SEARCH FINDS, ONE PREDICATE (premium panels S4, Task 3; decisions.md, "Search"), read by `search_accounts`
#: and `matching_account_ids`: its login holds what was typed (`%(like)s`, the wildcards a person could type made literal),
#: or its id is exactly what was typed (`%(q)s`), so an id's prefix finds nothing. Over `installations i`.
ACCOUNT_MATCH = "(i.account_login ILIKE %(like)s OR i.installation_id::text = %(q)s)"
_ACCOUNTS_SQL = ("SELECT i.installation_id, i.account_login, i.status, i.uninstalled_at FROM installations i "
                 "WHERE " + ACCOUNT_MATCH + " ORDER BY i.uninstalled_at IS NOT NULL, i.installed_at DESC LIMIT %(limit)s")
_ACCOUNT_IDS_SQL = "SELECT i.installation_id FROM installations i WHERE " + ACCOUNT_MATCH


def search_accounts(conn: Any, q: str, limit: int = SEARCH_ROWS) -> list:
    """Installations whose account login matches `q`, or whose id is `q`: `(installation_id, login, status,
    uninstalled_at)`, live first, newest first. The operator's search, over `ACCOUNT_MATCH`."""
    q = _search_text(q)
    if not q:
        return []
    return conn.execute(_ACCOUNTS_SQL, {"like": _like(q), "q": q, "limit": limit}).fetchall()


def matching_account_ids(conn: Any, q: str) -> set[int]:
    """Every installation id `ACCOUNT_MATCH` finds for `q`, as a set and with no limit, so a list can narrow its own rows
    by it and keep its own order. The same reading of `q` as `search_accounts` (`records.search_text`), so an empty query
    finds nothing here too."""
    q = _search_text(q)
    if not q:
        return set()
    return {int(i) for (i,) in conn.execute(_ACCOUNT_IDS_SQL, {"like": _like(q), "q": q}).fetchall()}


#: The shortest query this table will answer. `delivery_id` is the primary key, but the
#: match is `ILIKE '%q%'` and a leading wildcard cannot use that index — so a very short query
#: is a sequential scan matching most of the table, and the floor is a scan guard.
#:
#: 🔴 `/admin/search` OPENS AT A SHORTER QUERY THAN THIS, so a query in between never asks
#: this table anything — and the page rendered "No delivery matches." over it, a claim about
#: the data rather than about the query. `search_deliveries` now answers `None` for that case
#: and `[]` only for "asked, nothing matched", so a caller tells them apart with `is None` and
#: never needs this number to do it. It is exported only so the page can SAY how many
#: characters an id needs. Re-deriving the threshold at a call site to decide which case
#: happened would be a gate and a value searching different sets. The case is pinned by
#: `test_a_two_letter_query_says_the_deliveries_were_not_searched`.
#:
#: NEITHER THRESHOLD IS SPELLED IN THIS COMMENT, the first paragraph included: an earlier
#: version said so while spelling the page's floor just above that very sentence. The page's
#: floor is a literal in `panel._search` and this one is the constant below; either moving
#: would leave a spelled value stale, and nothing reads a comment. (The test named above
#: describes its scenario, not either threshold.)
DELIVERY_SEARCH_MIN = 3


def search_deliveries(conn: Any, q: str, limit: int = SEARCH_ROWS) -> "list | None":
    """Deliveries whose id CONTAINS `q` (a GitHub delivery guid, or part of one, pasted from
    the journal or from GitHub's own page): `(delivery_id, event, action, state,
    received_at, installation_id, kind)`, newest first — `kind` APPENDED (premium panels S4, Task 9), the job a delivery
    is (`states.KIND_*`, `None` for a webhook's), which `delivery_words.event_text` words before the event. The docstring
    said "starts with" while the query was `ILIKE '%q%'`; the query is what callers get, so the words follow it.

    🔴 `None` FOR A QUERY SHORTER THAN `DELIVERY_SEARCH_MIN`, AND `[]` ONLY FOR "ASKED, AND
    NOTHING MATCHED". Both used to be `[]`, so the page had to re-derive the threshold to tell
    them apart and every other caller would have had to know to do the same. `None` is this
    repository's word for "not measured"; a caller branches on `is None`."""
    q = _search_text(q)
    if len(q) < DELIVERY_SEARCH_MIN:
        return None
    return conn.execute(
        "SELECT delivery_id, event, action, state, received_at, installation_id, kind FROM webhook_deliveries "
        "WHERE delivery_id ILIKE %s ORDER BY received_at DESC LIMIT %s",
        ("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit)).fetchall()
