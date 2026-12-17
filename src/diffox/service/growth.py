"""Growth: who installed and who stayed — the admin view's one reader
(who paid was read here too, until every revenue view
went: cleanup 8d of the own-key program).

THE UNIT IS THE ACCOUNT, NOT THE INSTALLATION, because the product's is. GitHub issues a new
installation id on every reinstall, and `records.remember_installation` carries the standing and the
settings across to it (the balance too, until cleanup 8d); counted by installation, an operator's own reinstall on
3 September read as one customer lost and one won. Every query groups by `_KEY`, and a row without
an `account_id` is an account of its own.

INTERNAL IS A RULE OR A MARK: an operator's own account or anything an operator installed
(`_OPERATOR`), or an account an operator marked from its admin page (`_MARKED`,
`records.mark_internal`). Each is written once and read by both `load` and `counted_as`, so the
page and the installation's own line cannot count one account two ways. `load` answers every
account; the page chooses its scope.

TIME IS THE CALLER'S. Every clock here is the `now` passed in, and SQL is handed the window's
first Monday rather than asked for `now()`: a fixture's clock and the database's are two clocks,
and a test written against one goes red the day the other passes it.
"""
from __future__ import annotations

import datetime as dt
import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

#: The page's horizon: this many calendar weeks, Monday 00:00 UTC, this one included.
WEEKS = 12
#: A cohort row's columns, w0 to w7.
COHORT_WEEKS = 8
#: An account with no completed review this long after installing is `stuck`; before it, `new`.
STUCK_AFTER = dt.timedelta(hours=48)
#: A completed review this long after the first is a return.
CAME_BACK_AFTER = dt.timedelta(hours=24)
#: A completed review inside this makes an account `active`; the tiles count this span too.
RECENT = dt.timedelta(days=7)
#: The weeks Büyüme's top-up bars show: the last this many of the window's Mondays, this week included.
#: A path step or a cohort cell prints a percentage only over a denominator this large.
PERCENT_FROM = 10

#: The path, in order, and nested: an account counts at a step only if it reached every one before. ("Topped up" was the
#: fifth, until every revenue view went: cleanup 8d of the own-key program.)
STEPS = ("Installed", "Admitted", "First review", "Came back")
#: The list's filter chips; `all` first because it is the default.
SHOWS = ("all", "hand", "active", "idle", "new", "gone")

#: How a refused review explains an account with none completed, by what `records.settle` wrote.
#: The first one the account has is the one it is told; a settlement not named here reads "none reviewed".
#: `already_reviewed` IS NOT NAMED, ON PURPOSE: it refuses nothing, and it is never why an account has
#: none completed — a release is skipped only when the pull request it brings had a review of its own
#: run to its end in the same repository (`release_round.decide`), so its account has one.
#: `no_key` FIRST (step 6 of the own-key program): it is the reason an account has none completed, whatever else its rows
#: say. The front door holds such pull requests without a `reviews` row
#: (`states.STATE_NO_KEY`), so what this counts is the worker's backstop — a key removed between the door and the run.
#: `out_of_money` IS NOT NAMED ANY MORE (cleanup 8b of the own-key program): nothing writes it since no work waits on a
#: balance, so an account whose old rows carry it reads as any settlement not named here.
_REFUSED = (("no_key", "refused, no Anthropic key"), ("capped", "over the cap"),
            ("not_allowed", "refused before admission"), ("paused", "paused"))
#: The list's order after the one that needs a hand (stuck 0). 1 was the accounts refused for balance, until no work
#: waited on a balance (cleanup 8b of the own-key program).
_ORDER = {"idle": 2, "new": 3, "active": 4, "blocked": 5, "gone": 6}

_KEY = "coalesce(i.account_id, -i.installation_id)"
_OPERATOR = ("(coalesce(i.account_id = ANY(%(ops)s::bigint[]), false) "
             " OR coalesce(i.sender_id = ANY(%(ops)s::bigint[]), false))")
_MARKED = "(i.internal_at IS NOT NULL)"

#: THE DAY EACH CUSTOMER ACCOUNT FIRST INSTALLED, one row per account (a reinstall is the same account, so it is the
#: oldest installation's day), in UTC, internal accounts out by the same two rules `load` applies (`_OPERATOR`,
#: `_MARKED`). ONE DERIVATION FOR EVERY PAGE THAT COUNTS INSTALLS: Trafik embeds it as a CTE beside the visits it
#: compares them with. Binds `%(ops)s` as `_READ` does.
CUSTOMER_FIRST_INSTALLS = (
    "SELECT (min(i.installed_at) AT TIME ZONE 'UTC')::date AS day FROM installations i "
    f"GROUP BY {_KEY} HAVING NOT bool_or({_OPERATOR}) AND NOT bool_or({_MARKED})")


@dataclass
class Account:
    """One GitHub account, its installations folded together. `None` is "never happened", never a zero standing in for
    it. (Its balance, its top-ups and its weekly charges were read here too, until every revenue view went: cleanup 8d of
    the own-key program.)"""
    key: int
    login: str
    newest: int
    installs: int
    installed: dt.datetime
    last_installed: dt.datetime
    gone: Optional[dt.datetime]
    status: str
    operator: bool
    marked: bool
    reviews: int = 0
    rows: int = 0
    first_review: Optional[dt.datetime] = None
    last_review: Optional[dt.datetime] = None
    refused: dict = field(default_factory=dict)
    weeks: dict = field(default_factory=dict)

    @property
    def internal(self) -> bool:
        return self.operator or self.marked


#: EVERY FIGURE `load` NEEDS, IN ONE STATEMENT — see `load` for why it is one. A row per
#: installation, oldest first, with its account's figures riding on it (the same on every row of
#: the account); the per-week and per-settlement figures come as JSON objects.
#:
#: EVERY FIGURE IS COUNTED ONCE, GROUPED — NEVER BY A SUBQUERY PER ROW. (The ledger's balance, top-ups and weekly
#: charges were four more groups, until every revenue view went: cleanup 8d of the own-key program.)
_READ = f"""
WITH i AS (
    SELECT {_KEY} AS akey, i.installation_id, i.account_login, i.status, i.installed_at,
           i.uninstalled_at, {_OPERATOR} AS operator, {_MARKED} AS marked
    FROM installations i),
r AS (
    SELECT i.akey, r.completed, r.created_at, r.funnel->>'settled' AS settled
    FROM reviews r JOIN i USING (installation_id)),
rv AS (
    SELECT akey, count(*) FILTER (WHERE completed) AS done, count(*) AS n,
           min(created_at) FILTER (WHERE completed) AS first,
           max(created_at) FILTER (WHERE completed) AS last
    FROM r GROUP BY akey),
refused AS (
    SELECT akey, jsonb_object_agg(settled, n) AS refused FROM (
        SELECT r.akey, r.settled, count(*) AS n FROM r JOIN rv USING (akey)
        WHERE NOT r.completed AND r.settled IS NOT NULL
          AND (rv.last IS NULL OR r.created_at > rv.last)
        GROUP BY 1, 2) s
    GROUP BY akey),
wk AS (
    SELECT akey, jsonb_object_agg(week, n) AS weeks FROM (
        SELECT akey, date_trunc('week', created_at AT TIME ZONE 'UTC')::date AS week, count(*) AS n
        FROM r WHERE completed AND created_at >= %(since)s GROUP BY 1, 2) w
    GROUP BY akey)
SELECT i.akey, i.installation_id, i.account_login, i.status, i.installed_at, i.uninstalled_at,
       i.operator, i.marked,
       coalesce(rv.done, 0), coalesce(rv.n, 0), rv.first, rv.last,
       coalesce(refused.refused, '{{}}'::jsonb), coalesce(wk.weeks, '{{}}'::jsonb)
FROM i
LEFT JOIN rv USING (akey) LEFT JOIN refused USING (akey) LEFT JOIN wk USING (akey)
ORDER BY i.installed_at, i.installation_id
"""


def load(conn: Any, *, operator_ids: Iterable[int], since: dt.datetime) -> list:
    """Every account on the box, oldest install first, internal ones included. `since` is the
    window's first Monday (`window_start`); only the weekly figures are cut there. `refused` is
    counted after the account's LAST completed review — a refusal before a review that then ran
    is history, not a reason.

    🔴 ONE STATEMENT, BECAUSE ONE STATEMENT IS ONE SNAPSHOT. The
    first cut read six statements, and under Postgres's default READ COMMITTED each saw the
    database as of its own start: an installation committed between two of them was a KeyError
    and a 500, and an `account_id` that `remember_installation` filled in between them moved a
    row's reviews to another account — one account read at zero, another inflated. Pinning the
    six to a REPEATABLE READ transaction fixed the route and left every other caller's connection
    read-only and stale, and skipping unknown keys turned the crash into a quiet wrong figure.
    A single statement has one snapshot under any isolation and inside any transaction the caller
    already holds, and it changes nothing about the connection it runs on.
    """
    params = {"ops": [int(i) for i in operator_ids], "since": since}
    folded: dict = {}
    for row in conn.execute(_READ, params):
        folded.setdefault(row[0], []).append(row)
    return sorted((_fold(key, rows) for key, rows in folded.items()),
                  key=lambda a: (a.installed, a.key))


def _fold(key: int, rows: list) -> Account:
    """One account from its installation rows, oldest first. The account's own figures ride on
    every row alike, so the newest row's are the account's."""
    first, newest = rows[0], rows[-1]
    done, count, first_review, last_review, refused, weeks = newest[8:]
    live = any(row[5] is None for row in rows)
    return Account(
        key=key, login=newest[2], newest=newest[1], installs=len(rows),
        installed=first[4], last_installed=newest[4],
        gone=None if live else max(row[5] for row in rows), status=newest[3],
        operator=any(row[6] for row in rows), marked=any(row[7] for row in rows),
        reviews=done, rows=count, first_review=first_review, last_review=last_review,
        refused=dict(refused),
        weeks={dt.date.fromisoformat(monday): n for monday, n in weeks.items()})


def counted_as(conn: Any, installation_id: int, *, operator_ids: Iterable[int]) -> Optional[str]:
    """How the page counts this installation's account: `operator` (internal by the rule, which no
    mark can undo), `marked`, or `customer`; None when there is no such installation."""
    row = conn.execute(
        f"SELECT count(*), bool_or({_OPERATOR}), bool_or({_MARKED}) FROM installations i "
        f"WHERE {_KEY} = (SELECT coalesce(account_id, -installation_id) FROM installations "
        "               WHERE installation_id = %(id)s)",
        {"ops": [int(i) for i in operator_ids], "id": installation_id}).fetchone()
    if not row[0]:
        return None
    return "operator" if row[1] else "marked" if row[2] else "customer"


def week_of(moment: dt.datetime) -> dt.date:
    """The Monday, in UTC, of the week `moment` falls in."""
    day = moment.astimezone(dt.timezone.utc).date()
    return day - dt.timedelta(days=day.weekday())


def mondays(now: dt.datetime) -> list:
    """The window's weeks, oldest first: `WEEKS` Mondays ending with this week's."""
    this = week_of(now)
    return [this - dt.timedelta(weeks=WEEKS - 1 - k) for k in range(WEEKS)]


def month_start(now: dt.datetime) -> dt.datetime:
    """The first instant, UTC, of the calendar month `now` falls in. A month is UTC's, like a week."""
    utc = now.astimezone(dt.timezone.utc)
    return dt.datetime(utc.year, utc.month, 1, tzinfo=dt.timezone.utc)


def previous_month_start(now: dt.datetime) -> dt.datetime:
    """The first instant, UTC, of the month before `now`'s."""
    this = month_start(now)
    last = this - dt.timedelta(days=1)
    return dt.datetime(last.year, last.month, 1, tzinfo=dt.timezone.utc)


def window_start(now: dt.datetime) -> dt.datetime:
    first = mondays(now)[0]
    return dt.datetime(first.year, first.month, first.day, tzinfo=dt.timezone.utc)


def state(a: Account, now: dt.datetime) -> str:
    """Exactly one of gone, blocked, new, stuck, active, idle — the spec's table, in its order."""
    if a.gone is not None:
        return "gone"
    if a.status == "blocked":
        return "blocked"
    if a.last_review is None:
        return "new" if now - a.installed < STUCK_AFTER else "stuck"
    return "active" if now - a.last_review <= RECENT else "idle"


def needs_hand(a: Account, now: dt.datetime) -> bool:
    """Stuck. An account live and unblocked with reviews refused for balance since its last one needed a hand too, until
    no work waited on a balance (cleanup 8b of the own-key program)."""
    return state(a, now) == "stuck"


def _prs(n: int) -> str:
    return f"{n} pull request{'' if n == 1 else 's'}"


#: EVERY REASON AN ACCOUNT CAN BE GIVEN, as its closed key and the English sentence `reason` builds from the key's parameters.
#: `reason_of` returns only these keys and `REASONS` is derived from this table, so there is no second list to keep: one
#: `refused:<settled>` per pair of `_REFUSED` is added from that tuple, and a new settlement named there is a new key here
#: with no line typed. A page words each key in the reader's language (`admin_growth.reason_words`); the English stays
#: here for `reason` and for the tests that pin it.
_ENGLISH = {
    "gone_after": lambda p: f"uninstalled after {p['reviews']} review{'' if p['reviews'] == 1 else 's'}",
    "gone_before": lambda p: "uninstalled before a review",
    "blocked": lambda p: "blocked by an operator",
    "waiting": lambda p: "waiting for admission",
    "no_pr_yet": lambda p: "no pull request yet",
    "no_pr_arrived": lambda p: "no pull request has arrived",
    "none_reviewed": lambda p: f"{_prs(p['rows'])}, none reviewed",
    "reinstalled": lambda p: f"reinstalled on {p['on'].day} {p['on']:%b}",
    **{f"refused:{settled}": (lambda p, words=words: f"{_prs(p['n'])} {words}") for settled, words in _REFUSED},
}
#: The keys `reason_of` can return, in the table's order.
REASONS: tuple[str, ...] = tuple(_ENGLISH)


def reason_of(a: Account, now: dt.datetime) -> Optional[tuple[str, dict]]:
    """The reason beside the state as a CLOSED KEY and its parameters, `None` when there is nothing to add — never a
    sentence: the page words the key in the reader's language and writes its money and dates in the reader's spelling, which
    an English sentence with `$12.50` and `%b` in it could not do (premium panels S5, map-growth D7). Each key is one of
    `REASONS`, and the parameters are the numbers, the money and the instant the sentence is made of.

    A paused review is how an ACTIVE account's budget works (`AUTO_PAUSE_AFTER_REVIEWED_COMMITS`), so a refusal is news only
    before an account's first review, where it is the reason there is none. (A refusal for balance was news after it too,
    until no work waited on a balance: cleanup 8b of the own-key program. And an idle account's balance — spent, never
    topped up, or what was left — was its reason, until every revenue view went: cleanup 8d.)"""
    now_state = state(a, now)
    if now_state == "gone":
        return ("gone_after", {"reviews": a.reviews}) if a.reviews else ("gone_before", {})
    if now_state == "blocked":
        return ("blocked", {})
    if now_state in ("new", "stuck"):
        if a.status == "pending":
            return ("waiting", {})
        for settled, _words in _REFUSED:
            if settled in a.refused:
                return (f"refused:{settled}", {"n": a.refused[settled]})
        if a.rows == 0:
            return ("no_pr_yet", {}) if now_state == "new" else ("no_pr_arrived", {})
        return ("none_reviewed", {"rows": a.rows})
    if now_state == "active":
        return ("reinstalled", {"on": a.last_installed}) if a.installs > 1 else None
    return None


def reason(a: Account, now: dt.datetime) -> str:
    """The words beside the state in English, each read from the record; "" when there is nothing to add. DERIVED FROM
    `reason_of`, so the key a page words and the sentence the tests pin cannot disagree."""
    got = reason_of(a, now)
    return "" if got is None else _ENGLISH[got[0]](got[1])


def reached(a: Account) -> int:
    """How far along `STEPS` the account got, 1 to 4 — nested, so a missed step ends the count."""
    got = (True, a.status == "allowed" or a.reviews > 0, a.reviews > 0,
           a.first_review is not None and a.last_review - a.first_review >= CAME_BACK_AFTER)
    n = 0
    for ok in got:
        if not ok:
            break
        n += 1
    return n


def path(accounts: list) -> list:
    """How many of `accounts` reached each of `STEPS`."""
    steps = [reached(a) for a in accounts]
    return [sum(1 for s in steps if s > k) for k in range(len(STEPS))]


def tiles(accounts: list, now: dt.datetime) -> dict:
    since, recent = window_start(now), now - RECENT
    states = [state(a, now) for a in accounts]
    return {"new": sum(1 for a in accounts if a.installed >= recent),
            "new_before": sum(1 for a in accounts if recent - RECENT <= a.installed < recent),
            "active": states.count("active"),
            "admitted": sum(1 for a in accounts if reached(a) > 1),
            "gone": sum(1 for a in accounts if a.gone is not None and a.gone >= since),
            "stuck": states.count("stuck")}


def weekly(accounts: list, now: dt.datetime) -> dict:
    """The window's weeks and, per week: new, gone and active accounts, and reviews. (The charged, cash and credit sums
    rode beside them until every revenue view went: cleanup 8d of the own-key program.)"""
    weeks = mondays(now)
    at = {monday: k for k, monday in enumerate(weeks)}
    counts = {name: [0] * WEEKS for name in ("new", "gone", "active", "reviews")}
    for a in accounts:
        if week_of(a.installed) in at:
            counts["new"][at[week_of(a.installed)]] += 1
        if a.gone is not None and week_of(a.gone) in at:
            counts["gone"][at[week_of(a.gone)]] += 1
        for monday, n in a.weeks.items():
            if monday in at:
                counts["active"][at[monday]] += 1
                counts["reviews"][at[monday]] += n
    return {"weeks": weeks, **counts}


def cohorts(accounts: list, now: dt.datetime) -> list:
    """`(monday, n, cells)` per install week that has any of `accounts`, oldest first — `cells[k]`
    counts that week's accounts with a completed review k weeks later, up to `COHORT_WEEKS`, and
    none for a week still to come."""
    this = week_of(now)
    out = []
    for monday in mondays(now):
        members = [a for a in accounts if week_of(a.installed) == monday]
        if not members:
            continue
        span = min(COHORT_WEEKS, (this - monday).days // 7 + 1)
        cells = [sum(1 for a in members if monday + dt.timedelta(weeks=k) in a.weeks)
                 for k in range(span)]
        out.append((monday, len(members), cells))
    return out


def speed(accounts: list) -> dict:
    """The median time to the first review, over the accounts that took the step and with how many did; `None` when
    nobody took it. (Two more medians — to the first top-up, and the reviews before it — stood beside it until every
    revenue view went: cleanup 8d of the own-key program.)"""
    first = [a.first_review - a.installed for a in accounts if a.first_review is not None]
    return {"first_review": (statistics.median(first), len(first)) if first else None}


def rank(a: Account, now: dt.datetime) -> tuple:
    """The list's order: stuck, idle, new, active, blocked, gone — the newest install first inside each."""
    now_state = state(a, now)
    first = 0 if now_state == "stuck" else _ORDER[now_state]
    return (first, -a.installed.timestamp(), a.key)


def shows(a: Account, show: str, now: dt.datetime) -> bool:
    if show == "all":
        return True
    if show == "hand":
        return needs_hand(a, now)
    return state(a, now) == show


def scoped(accounts: list, *, internal: bool) -> list:
    """The accounts a page counts: every account when `internal`, customers alone otherwise. THE ONE PREDICATE — `page`
    and every figure that names its population read it, so no page can count a customer two ways."""
    return [a for a in accounts if internal or not a.internal]


def business(accounts: list, now: dt.datetime) -> dict:
    """Büyüme's figures over ALREADY scoped accounts (`scoped`): the month's new customers against the month before.

    A NEW CUSTOMER IS AN ACCOUNT, BY ITS FIRST INSTALL (`installed`, never `last_installed`): a reinstall is the same
    account, and a customer who left and came back is not new twice. (The payers, the first week's rates — a review and a
    payment within it — and the weeks of top-ups were Büyüme's too, until every revenue view went: cleanup 8d of the own-key
    program.)"""
    this, before = month_start(now), previous_month_start(now)
    new = [a for a in accounts if a.installed >= this]
    return {"month": this.date(), "day": now.astimezone(dt.timezone.utc).day,
            "new": len(new),
            "new_before": sum(1 for a in accounts if before <= a.installed < this)}


def page(accounts: list, *, now: dt.datetime, internal: bool, show: str) -> dict:
    """Everything the page draws. `internal` widens the scope to every account; `show` is one of
    `SHOWS` — the route has already turned anything else into `all`.

    THREE POPULATIONS, and each figure names its own: the tiles, the strip and the weeks read
    every account in scope; the path, the cohorts and the speed read the accounts that
    FIRST installed in the window; the list reads every account not gone before it."""
    since = window_start(now)
    kept = scoped(accounts, internal=internal)
    fresh = [a for a in kept if a.installed >= since]
    listed = sorted((a for a in kept if a.gone is None or a.gone >= since),
                    key=lambda a: rank(a, now))
    return {"now": now, "internal": internal, "show": show,
            "total": len(kept), "left_out": len(accounts) - len(kept),
            "tiles": tiles(kept, now), "business": business(kept, now),
            "path": path(fresh), "weekly": weekly(kept, now),
            "cohorts": cohorts(fresh, now), "speed": speed(fresh),
            "counts": {s: sum(1 for a in listed if shows(a, s, now)) for s in SHOWS},
            "listed": [a for a in listed if shows(a, show, now)]}
