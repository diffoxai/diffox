"""The repo diary's analyses, pure, over stored changes: attention items, highlights, hotspots, health numbers.

Standard library, `diary` and `diary_rules` only; no database and no network. A page reads its rows once, makes `Row`s
of them and calls these functions; every number a card prints is computed here, from rows the viewer may see.

Three rules run through all of it.

* A figure counts NON-AUTOMATIC changes (spec section 7) and says so by what it returns: a share over nothing is
  `Share(0, 0)` whose `pct` is `None`, never 0. `automatic` is the one test for it.
* `change_kind` is nullable. `None` means "not classified yet" and counts toward no kind; it is not `"other"`.
* A period is whole days of the WORKING ZONE (`working_offset`), today included, half-open at the end. The same
  instants bound the current period, the one before it, and the weekly health bars.

The thresholds below are calls of the spec (section 7.1) or of the P0 measurement ("E1 decision, per rule"); the path
rules themselves live in `diary_rules`.
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional, Sequence

from diffox.service import diary, diary_rules

HIGHLIGHTS = 4          # Öne çıkan değişiklikler: rows shown
ATTENTION_SHOWN = 5     # Dikkatini isteyenler: rows shown before "N madde daha"
LAST_DAYS = 7           # path-rule items look at the last seven days whatever the period selector says
HEALTH_WEEKS = 13       # weekly bars of the health view
TESTS_DROP_POINTS = 15  # percentage points the share of code changes that touched a test must fall
TESTS_MIN_CODE = 10     # code changes needed on EACH side before that share is compared
HOTSPOT_MIN = 10        # changes the top file needs
HOTSPOT_LEAD = 2        # times the runner-up's score the top file needs
JUDGED_FLOOR = 10       # judged findings a weekly D7 bar needs
RISKY_SHOWN = 6         # Riskli dosyalar: bars shown
RISKY_MOST = 20         # Riskli dosyalar: the longest list any view asks for
TOP_SHOWN = 10          # Alanlar: areas and files shown
PERSON_AREAS = 3        # Kişiler: the areas named beside an account
DAILY_ACCOUNTS = 6      # Kişiler: accounts the daily chart stacks before it folds the rest

SEVERITIES = ("security", "attention", "quality", "advice", "info")
_NEEDS_HAND = SEVERITIES[:3]  # security, attention, quality; `advice` and `info` are not asks for a hand

#: The item rule -> its severity (spec section 7.1). A path rule is the member of `diary_rules.RULES`.
SEVERITY_OF = {
    "critical": "security",
    "agent": "attention",
    "schema": "attention",
    "money": "attention",
    "deploy": "attention",
    "untested": "quality",
    "hotspot": "advice",
    "deps": "info",
}

_AUTO = "auto"
_FIX = "fix"
_NOBODY = "—"


# --- rows ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """One stored change, as the diary reads it. Nullable columns stay `Optional`: a missing value is not a zero."""

    repository_id: int
    repo: str
    sha: str
    kind: str                       # 'pr' or 'commit': what the row IS, not what it was about (`change_kind`)
    pr_number: Optional[int]
    title: Optional[str]
    summary: Optional[str]
    author_login: Optional[str]
    author_name: Optional[str]
    author_is_bot: bool
    occurred_at: datetime
    utc_offset: Optional[int]
    files_changed: Optional[int]
    additions: Optional[int]
    deletions: Optional[int]
    paths: Optional[tuple[str, ...]]
    areas: Optional[tuple[str, ...]]
    change_kind: Optional[str]      # one of `diary.CHANGE_KINDS`, or None: unclassified, counted toward no kind
    review_id: Optional[str]
    posted: Optional[int]

    def __post_init__(self):
        if self.change_kind is not None and self.change_kind not in diary.CHANGE_KINDS:
            raise ValueError(f"change_kind {self.change_kind!r} is not one of {diary.CHANGE_KINDS}")


def automatic(row: Row) -> bool:
    """A bot's change or an empty one. The stored classification decides; an unclassified row falls back to the
    rule that classification is written from, so a row that has not been classified yet is not counted as human."""
    if row.change_kind is not None:
        return row.change_kind == _AUTO
    return diary.is_automatic(
        author_login=row.author_login, author_name=row.author_name, files_changed=row.files_changed
    ) or row.author_is_bot


def lines(row: Row) -> Optional[int]:
    """Additions plus deletions; None when neither is known."""
    if row.additions is None and row.deletions is None:
        return None
    return (row.additions or 0) + (row.deletions or 0)


def who(row: Row) -> str:
    return row.author_login or row.author_name or _NOBODY


def ref(row: Row, *, named: bool = False) -> str:
    """`#7`, or the short sha of a change that is no pull request. `named` puts the repository's short name first
    (`diffox#7`, `diffox@abcdef1`): under "all repositories" a bare number says nothing."""
    if row.pr_number is not None:
        bare, glue = f"#{row.pr_number}", ""
    else:
        bare, glue = row.sha[:7], "@"
    return f"{row.repo.rsplit('/', 1)[-1]}{glue}{bare}" if named else bare


def headline(row: Row) -> str:
    """The one-sentence summary, else the title, else the ref: a change always has something to be called."""
    for text in (row.summary, row.title):
        if text and text.strip():
            return text.strip()
    return ref(row)


def _human(rows: Sequence[Row]) -> list[Row]:
    return [r for r in rows if not automatic(r)]


def _newest_first(rows: Sequence[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: r.occurred_at, reverse=True)


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


# --- periods and the working zone ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    """Half-open: `start <= t < end`. Both are UTC instants that fall on local midnights of the working zone."""

    start: datetime
    end: datetime
    days: int


def _local_tomorrow(now: datetime, offset: int) -> datetime:
    """The UTC instant of the next local midnight: the end of a period that includes today."""
    today = (now.astimezone(timezone.utc) + timedelta(minutes=offset)).date()
    midnight = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) - timedelta(minutes=offset)
    return midnight + timedelta(days=1)


def periods(now: datetime, days: int, offset: int) -> tuple[Period, Period]:
    """`(current, previous)`: `days` whole days of the working zone ending with today, and the same span before it."""
    end = _local_tomorrow(now, offset)
    cur = Period(end - timedelta(days=days), end, days)
    return cur, Period(cur.start - timedelta(days=days), cur.start, days)


def day_of(moment: datetime, offset: int) -> date:
    return (moment.astimezone(timezone.utc) + timedelta(minutes=offset)).date()


def within(rows: Sequence[Row], period: Period) -> list[Row]:
    return [r for r in rows if period.start <= r.occurred_at < period.end]


def last_days(rows: Sequence[Row], now: datetime, days: int, offset: int) -> list[Row]:
    return within(rows, periods(now, days, offset)[0])


def working_offset(rows: Sequence[Row]) -> int:
    """The most common UTC offset (minutes) among the non-automatic rows (a bot stamps its own, usually UTC); a tie takes the offset of the newest row; 0 without history."""
    seen: dict[int, tuple[int, datetime]] = {}
    for r in _human(rows):
        if r.utc_offset is None:
            continue
        count, newest = seen.get(r.utc_offset, (0, r.occurred_at))
        seen[r.utc_offset] = (count + 1, max(newest, r.occurred_at))
    return max(seen, key=lambda o: seen[o]) if seen else 0


def busiest_day(rows: Sequence[Row], offset: int) -> Optional[tuple[date, int]]:
    """The local day with the most non-automatic changes and its count; a tie takes the newer day; None without rows."""
    per_day = collections.Counter(day_of(r.occurred_at, offset) for r in _human(rows))
    if not per_day:
        return None
    day = max(per_day, key=lambda d: (per_day[d], d))
    return day, per_day[day]


# --- shares -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Share:
    part: int
    whole: int

    @property
    def pct(self) -> Optional[float]:
        """Percent units (0 to 100). A share over nothing is None, not 0."""
        return None if self.whole == 0 else 100.0 * self.part / self.whole


def fix_share(rows: Sequence[Row]) -> Share:
    """Fixes over the classified, non-automatic changes. An unclassified change is in neither number."""
    kinds = [r.change_kind for r in _human(rows) if r.change_kind is not None]
    return Share(sum(1 for k in kinds if k == _FIX), len(kinds))


def untested(row: Row) -> bool:
    """A change that touched code and no test: the rows the "tests fell" item lists and the timeline's `untested` filter."""
    return any(diary_rules.is_code(p) for p in row.paths or ()) and not any(diary_rules.is_test(p) for p in row.paths or ())


def touches(row: Row, path: str) -> bool:
    """Whether the change's stored paths contain `path` as a WHOLE path: `src/a.py` is not in `src/a.py.bak` or `lib/src/a.py`."""
    return path in (row.paths or ())


def _code_changes(rows: Sequence[Row]) -> tuple[int, int]:
    """`(code changes that touched a test, all code changes)` among the non-automatic rows."""
    code = [r for r in _human(rows) if any(diary_rules.is_code(p) for p in r.paths or ())]
    return sum(1 for r in code if any(diary_rules.is_test(p) for p in r.paths or ())), len(code)


def test_share(rows: Sequence[Row]) -> Share:
    """Code changes that touched a test, over all code changes."""
    return Share(*_code_changes(rows))


test_share.__test__ = False  # pytest collects any imported `test_*` callable unless it says otherwise


# --- review facts and items ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewFacts:
    """What the review records say about a period. `*_prev` is None when the previous period is not on record."""

    critical: tuple[Row, ...]
    judged: int
    addressed: int
    judged_prev: Optional[int]
    addressed_prev: Optional[int]
    critical_findings: int  # the findings behind `critical`: one change can carry more than one


@dataclass(frozen=True)
class Item:
    """One thing that asks for a person's eye. `evidence` is exactly what "Gör" lists, newest first.

    `files` are basenames in first-seen order for a path rule; for `hotspot` it is the one exact path, which the link
    carries whole. `figures` are `(name, value)` pairs the copy fills in (a tuple, so an Item stays hashable)."""

    rule: str
    severity: str
    evidence: tuple[Row, ...]
    files: tuple[str, ...]
    at: datetime
    figures: tuple[tuple[str, Optional[float]], ...] = ()  # counts are int; only a real ratio (a percent) is float


def needs_hand(items: Sequence[Item]) -> list[Item]:
    """The items that ask for a hand: security, attention and quality. Advice and info do not."""
    return [i for i in items if i.severity in _NEEDS_HAND]


def _path_rule_items(last7: Sequence[Row]) -> list[Item]:
    items = []
    for rule in diary_rules.RULES:
        hits = [(r, diary_rules.rule_paths(rule, r.paths)) for r in _newest_first(_human(last7))]
        hits = [(r, paths) for r, paths in hits if paths]
        if not hits:
            continue
        files = tuple(dict.fromkeys(_basename(p) for _r, paths in hits for p in paths))
        items.append(
            Item(
                rule, SEVERITY_OF[rule], tuple(r for r, _p in hits), files, hits[0][0].occurred_at,
                (("changes", len(hits)),),
            )
        )
    return items


def _untested_item(cur: Sequence[Row], prev: Sequence[Row]) -> Optional[Item]:
    """Fires at a drop of `TESTS_DROP_POINTS`, compared in integers: as a float, 15 points of 17/20 against 10/10 is
    15.000000000000002 and a threshold at exactly 15 would hang on rounding."""
    cur_t, cur_n = _code_changes(cur)
    prev_t, prev_n = _code_changes(prev)
    if cur_n < TESTS_MIN_CODE or prev_n < TESTS_MIN_CODE:
        return None
    if 100 * (prev_t * cur_n - cur_t * prev_n) < TESTS_DROP_POINTS * prev_n * cur_n:
        return None
    unproven = _newest_first([r for r in _human(cur) if untested(r)])
    figures = (
        ("prev_pct", Share(prev_t, prev_n).pct), ("cur_pct", Share(cur_t, cur_n).pct),
        ("prev_code", prev_n), ("cur_code", cur_n),
    )
    return Item("untested", SEVERITY_OF["untested"], tuple(unproven), (), unproven[0].occurred_at, figures)


def _hotspot_item(cur: Sequence[Row]) -> Optional[Item]:
    hot = hotspot_item(cur)
    if hot is None:
        return None
    touching = _newest_first([r for r in _human(cur) if touches(r, hot.path)])
    figures = (("changes", hot.changes), ("fixes", hot.fixes), ("score", hot.score))
    return Item("hotspot", SEVERITY_OF["hotspot"], tuple(touching), (hot.path,), touching[0].occurred_at, figures)


def attention(
    cur: Sequence[Row], prev: Sequence[Row], last7: Sequence[Row], facts: ReviewFacts, *, compared: bool,
    tested: Optional[tuple[Sequence[Row], Sequence[Row]]] = None,
) -> list[Item]:
    """Everything that asks for an eye, most urgent first: severity, then the newest change.

    Reads non-automatic rows only. Path-rule items look at `last7`; the trend items (`untested`, `hotspot`) look at
    `cur`, and `untested` is silent unless `compared`: a previous period the diary does not fully hold is not a
    period with no tests. `tested` is the `(cur, prev)` pair the `untested` comparison reads when it is not `cur` and `prev`
    (the rows of the repositories whose history is read: the one item that compares two periods); every other item reads
    every row it is given. The caller shows `ATTENTION_SHOWN` of the result."""
    items = _path_rule_items(last7)
    evidence = _newest_first(_human(facts.critical))
    if evidence:
        items.append(Item("critical", SEVERITY_OF["critical"], tuple(evidence), (), evidence[0].occurred_at))
    if compared:
        fell = _untested_item(*(tested if tested is not None else (cur, prev)))
        if fell:
            items.append(fell)
    hot = _hotspot_item(cur)
    if hot:
        items.append(hot)
    rank = {rule: i for i, rule in enumerate(SEVERITY_OF)}
    items.sort(key=lambda i: (SEVERITIES.index(i.severity), -i.at.timestamp(), rank[i.rule]))
    return items


# --- highlights, hotspots ------------------------------------------------------------------------------------------


def highlights(rows: Sequence[Row]) -> list[Row]:
    """The `HIGHLIGHTS` most important non-automatic changes: most rules fired, then most lines, then the newest."""
    ranked = sorted(
        _human(rows),
        key=lambda r: (len(diary_rules.fired(r.paths)), -1 if lines(r) is None else lines(r), r.occurred_at),
        reverse=True,
    )
    return ranked[:HIGHLIGHTS]


@dataclass(frozen=True)
class Hot:
    path: str
    changes: int
    fixes: int
    score: int


def hotspots(rows: Sequence[Row], n: int) -> list[Hot]:
    """The `n` files with the highest `changes + 2 * fixes` among the hotspot candidates; a tie goes to the path (E1)."""
    changes: collections.Counter = collections.Counter()
    fixes: collections.Counter = collections.Counter()
    for r in _human(rows):
        for path in set(r.paths or ()):
            if not diary_rules.hotspot_candidate(path):
                continue
            changes[path] += 1
            if r.change_kind == _FIX:
                fixes[path] += 1
    hots = [Hot(p, changes[p], fixes[p], changes[p] + 2 * fixes[p]) for p in changes]
    hots.sort(key=lambda h: (-h.score, h.path))
    return hots[:n]


def hotspot_item(rows: Sequence[Row]) -> Optional[Hot]:
    """The top file when it has `HOTSPOT_MIN` changes and `HOTSPOT_LEAD` times the runner-up's score (E1: it showed up
    in 6% of weekly snapshots where the version without the lead showed in 83%)."""
    ranked = hotspots(rows, 2)
    if not ranked:
        return None
    top = ranked[0]
    second = ranked[1].score if len(ranked) > 1 else 0
    if top.changes >= HOTSPOT_MIN and top.score >= HOTSPOT_LEAD * max(second, 1):
        return top
    return None


# --- weekly health ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Week:
    """One week of a weekly bar. `thin` is the number of judged findings a share was WITHHELD over because there were too few
    (`JUDGED_FLOOR`): a week with 4 of them has records and no bar, a week with none (or before the diary began) has neither."""

    start: datetime
    share: Optional[Share]
    thin: int = 0


def health_span(now: datetime, offset: int) -> Period:
    """The `HEALTH_WEEKS` whole weeks Sağlık draws, as one period: its first week's start to the end of today."""
    grid = weekly([], now, offset, covered=None)
    return Period(grid[0].start, grid[-1].start + timedelta(days=7), 7 * len(grid))


def weekly(
    rows: Sequence[Row], now: datetime, offset: int, *, covered: Optional[datetime],
    share: Callable[[Sequence[Row]], Share] = fix_share,
) -> list[Week]:
    """`HEALTH_WEEKS` weeks of seven whole days, oldest first, the last one ending with today. A week that starts
    before `covered` (what the diary holds from) has no bar: its share is None, not a share of a partial week."""
    end = _local_tomorrow(now, offset)
    weeks = []
    for k in range(HEALTH_WEEKS - 1, -1, -1):
        stop = end - timedelta(days=7 * k)
        start = stop - timedelta(days=7)
        weeks.append(
            Week(start, None if covered is None or start < covered else share(within(rows, Period(start, stop, 7))))
        )
    return weeks


# --- the timeline: filters and lanes ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Filters:
    """What the timeline asks of a row. An empty field asks nothing. `rule` is a member of `diary_rules.RULES`,
    `"untested"`, `"hotspot"` (with `path`) or `"critical"` (with `critical`, the changes `ReviewFacts.critical` named, each
    as `change_key` names it: a commit is one change PER REPOSITORY, and a fork beside its source holds the same shas)."""

    kinds: frozenset = frozenset()
    who: str = ""
    area: str = ""
    q: str = ""
    rule: str = ""
    path: str = ""
    critical: frozenset = frozenset()


def change_key(row: Row) -> tuple:
    """What names one stored change: its repository and its sha. THE SHA ALONE NAMES A COMMIT, NOT A CHANGE: two repositories
    of one account that share history (a fork, a mirror) hold the same sha as two changes, and a finding left unfixed in one
    of them says nothing about the other."""
    return row.repository_id, row.sha


def fold(text: str) -> str:
    """Text as a search compares it: case-folded, with the Turkish dotted İ and dotless ı folded to the i a keyboard without
    them types. (`"İ".casefold()` is an i and a combining dot, which no typed i matches.)"""
    return text.replace("İ", "i").replace("ı", "i").casefold()


_HEX = re.compile(r"[0-9a-f]{4,64}")
_NUMBER = re.compile(r"#?(\d+)")


def _found(row: Row, q: str) -> bool:
    """Whether the typed `q` finds the row: its PR number (`#7` or `7`), a sha it begins (four or more hex digits), or a
    substring of its headline, title, summary, paths, account or areas. A substring is literal: `%` and `_` are characters."""
    needle = fold(q.strip())
    if not needle:
        return True
    number = _NUMBER.fullmatch(needle)
    if number and row.pr_number == int(number.group(1)):
        return True
    if _HEX.fullmatch(needle) and row.sha.startswith(needle):
        return True
    haystack = (headline(row), row.title, row.summary, row.author_login, row.author_name, *(row.paths or ()), *(row.areas or ()))
    return any(needle in fold(text) for text in haystack if text)


def _fires(row: Row, f: Filters) -> bool:
    """Whether the row is evidence for `f.rule`: the very test the attention items are built from."""
    if f.rule in diary_rules.RULES:
        return bool(diary_rules.rule_paths(f.rule, row.paths))
    if f.rule == "untested":
        return untested(row)
    if f.rule == "hotspot":
        return bool(f.path) and touches(row, f.path)
    return f.rule == "critical" and change_key(row) in f.critical


def matches(row: Row, f: Filters) -> bool:
    """Whether the row passes every filter. WHEN A RULE OR AN AREA IS ASKED FOR, AN AUTOMATIC ROW NEVER PASSES: the items and the
    area ranking they come from never counted one, and a link lists exactly what its count counted (an area is 25 changes on
    Alanlar and was 26 rows with the dependency bot's). An ACCOUNT keeps the automatic rows of a bot, so that a filter naming a
    bot still shows it, and leaves out the automatic rows of a person (an empty change): Kişiler counts non-automatic rows only."""
    if (f.rule or f.area) and automatic(row):
        return False
    if f.who and automatic(row) and not row.author_is_bot:
        return False
    if f.rule and not _fires(row, f):
        return False
    if f.kinds and row.change_kind not in f.kinds:
        return False
    if f.who and fold(who(row)) != fold(f.who):
        return False
    if f.area and f.area not in (row.areas or ()):
        return False
    return _found(row, f.q)


@dataclass(frozen=True)
class Lane:
    """One account's row of the timeline; `who` is `None` for the lane the accounts past the busiest few fold into."""

    who: Optional[str]
    rows: tuple


def lanes(rows: Sequence[Row], most: int = 6) -> list[Lane]:
    """One lane per account, busiest first (a tie goes to the login); the accounts past the busiest `most` fold into one
    lane whose `who` is `None`, its rows newest first."""
    by_account: dict[str, list[Row]] = collections.defaultdict(list)
    for r in rows:
        by_account[who(r)].append(r)
    ranked = sorted(by_account.items(), key=lambda kv: (-len(kv[1]), kv[0].casefold(), kv[0]))
    out = [Lane(account, tuple(held)) for account, held in ranked[:most]]
    rest = [r for _account, held in ranked[most:] for r in held]
    if rest:
        out.append(Lane(None, tuple(_newest_first(rest))))
    return out


# --- Analiz: people, areas, files, hours --------------------------------------------------------------------------


@dataclass(frozen=True)
class Person:
    """One account's share of a period. `additions` and `deletions` are None when no change of the account knows them:
    an unknown count is not a zero. `areas` are the account's busiest, at most `PERSON_AREAS`."""

    login: str
    changes: int
    additions: Optional[int]
    deletions: Optional[int]
    areas: tuple[str, ...]


def _known_sum(values: Sequence[Optional[int]]) -> Optional[int]:
    seen = [v for v in values if v is not None]
    return sum(seen) if seen else None


def _ranked(counter: collections.Counter, n: int) -> list[tuple[str, int]]:
    """The `n` names with the most changes; a tie goes to the name."""
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def people(rows: Sequence[Row]) -> list[Person]:
    """One `Person` per account that made a non-automatic change, busiest first (a tie goes to the login)."""
    by_account: dict[str, list[Row]] = collections.defaultdict(list)
    for r in _human(rows):
        by_account[who(r)].append(r)
    out = []
    for login, held in by_account.items():
        counted = collections.Counter(a for r in held for a in set(r.areas or ()))
        out.append(Person(login, len(held), _known_sum([r.additions for r in held]),
                          _known_sum([r.deletions for r in held]),
                          tuple(a for a, _n in _ranked(counted, PERSON_AREAS))))
    out.sort(key=lambda p: (-p.changes, p.login.casefold(), p.login))
    return out


def areas(rows: Sequence[Row], n: int = TOP_SHOWN) -> list[tuple[str, int]]:
    """`(area, changes)` of the `n` areas the non-automatic changes touched most; a change counts once per area."""
    return _ranked(collections.Counter(a for r in _human(rows) for a in set(r.areas or ())), n)


def files(rows: Sequence[Row], n: int = TOP_SHOWN) -> list[tuple[str, int]]:
    """`(path, changes)` of the `n` files the non-automatic changes touched most; a change counts once per path. Only the
    paths the recorder kept (`diary.PATHS_KEPT` a change) are counted, and a lock file is not (`diary_rules.LOCKFILES`: every
    dependency change rewrites one, so it topped the list and said nothing)."""
    return _ranked(collections.Counter(p for r in _human(rows) for p in set(r.paths or ())
                                       if not diary_rules.LOCKFILES.search(p)), n)


def hours(rows: Sequence[Row], offset: int) -> list[list[int]]:
    """Non-automatic changes by weekday (Monday first) and hour of the WORKING ZONE (`offset`, minutes east of UTC), as 7 lists
    of 24. A change made at 23:30 UTC in a zone three hours east is the next day's, at 02."""
    grid = [[0] * 24 for _ in range(7)]
    for r in _human(rows):
        local = r.occurred_at.astimezone(timezone.utc) + timedelta(minutes=offset)
        grid[local.weekday()][local.hour] += 1
    return grid


@dataclass(frozen=True)
class Stack:
    """One account's changes per day of a period (`who` is None for the lane the accounts past the busiest few fold into)."""

    who: Optional[str]
    by_day: tuple[int, ...]


def days_in(period: Period, offset: int) -> list[date]:
    """The local days of a period, oldest first."""
    first = day_of(period.start, offset)
    return [first + timedelta(days=i) for i in range((day_of(period.end - timedelta(microseconds=1), offset) - first).days + 1)]


def daily_by_account(rows: Sequence[Row], period: Period, offset: int, most: int = DAILY_ACCOUNTS) -> list[Stack]:
    """The non-automatic changes of `period` per local day, one `Stack` per account (busiest first) and, last, the accounts
    past the busiest `most` folded into one whose `who` is None. Each `by_day` is aligned to `days_in(period, offset)`."""
    held = within(_human(rows), period)
    days = days_in(period, offset)
    position = {d: i for i, d in enumerate(days)}
    out = []
    for lane in lanes(held, most):
        counts = [0] * len(days)
        for r in lane.rows:
            counts[position[day_of(r.occurred_at, offset)]] += 1
        out.append(Stack(lane.who, tuple(counts)))
    return out
