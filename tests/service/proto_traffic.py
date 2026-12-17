# tests/service/proto_traffic.py
"""The prototype's Trafik rows, generated again, and written through the product's own counting path.

`generate()` is a line-for-line port of the prototype's traffic script (`operasyon-trafik.js`, which stays with the
frozen prototype) between `/* -- data -- */` and `/* -- end data -- */`, the constants transcribed as Python literals.
The prototype's `sample-traffic.md` (`proto_sample.SAMPLE`) was computed by running that JS, so the port answers to its
day table and its window totals: one random draw out of step drifts every figure after it.

THE TRAPS OF THE PORT:
- JavaScript's `|0`, `>>>` and `Math.imul` are 32-bit (`_i32`, `_u32`, `_imul`); `seed ^ seed >>> 15` is
  `seed ^ (_u32(seed) >> 15)`, and `t + imul(…) ^ t` is `(t + imul(…)) ^ t`, because `+` binds tighter than `^`.
- `Math.round(x)` rounds half up: `floor(x + 0.5)`, not Python's `round`, which rounds half to even.
- `DX.dayAt(b).getDay()` counts Sunday as 0: `((TODAY - b days).weekday() + 1) % 7`.
- A page is a string (`'home'`) or a post's index (`0` is a post): `isinstance(page, int)` is `typeof === 'number'`.
- The day's cell keeps its keys in insertion order (`Object.keys` on non-numeric keys), and so does a `dict`.
- The days the counter did not run still draw their visits: their rows are dropped after the draw, not skipped.

`seed_traffic` writes each counted day through one `traffic.Tally` whose clock stands at that day's noon (UTC), the
path production counts through (`Tally.add`, then one `flush`). One day also loses increments the way the product
loses them: past `max_keys` (see `seed_traffic`).
"""
from __future__ import annotations

import datetime as dt
import math
from contextlib import contextmanager
from typing import NamedTuple, Optional

from diffox.service import traffic

from tests.service import proto_sample

Row = tuple[str, str, str, int]                      # kind, path, source, n

SPAN = 180                                           # the page's window and the same span before it
_UNCOUNTED = (4, 64)                                 # days back the counter did not run (sample-traffic.md dates them)
_TODAY_PART = 0.6                                    # today's UTC day is still being counted
_SEED = 2049686423
_LANGS = ("en", "tr", "de", "fr", "es", "it")
_PAGE_PATH = {"home": "/", "pricing": "/pricing", "help": "/help", "blog": "/blog", "privacy": "/privacy",
              "terms": "/terms"}
#: (slug, published `back` days before today, how well search finds it, how far it is shared)
_POSTS = (
    ("code-review-checklist", 86, 1.0, 0.7),
    ("pull-request-description", 58, 0.55, 0.6),
    ("ai-code-review-cost", 19, 0.8, 1),
    ("large-pull-requests", 11, 0.5, 0.6),
    ("critical-warning-suggestion", 9, 0.45, 0.7),
    ("code-review-in-your-language", 2, 0.3, 0.8),
)
_LAUNCH = 2
#: [name, share `SPAN` days ago, share today, pages a visit opens, presses per visit, languages en/tr/de/fr/es/it,
#:  landing pages home/pricing/help/blog/post, how a post is found]
_SRC = (
    ("direct", .310, .250, 3.1, .030, (44, 46, 4, 2, 2, 2), (58, 12, 5, 5, 20), "mix"),
    ("google", .200, .270, 1.9, .011, (52, 30, 7, 5, 4, 2), (30, 7, 6, 2, 55), "search"),
    ("github", .090, .080, 3.0, .045, (80, 15, 2, 1, 1, 1), (72, 10, 15, 0, 3), "mix"),
    ("linkedin", .080, .070, 1.7, .010, (35, 60, 3, 1, 1, 0), (35, 3, 0, 2, 60), "social"),
    ("x", .070, .055, 1.5, .008, (62, 34, 2, 1, 1, 0), (35, 3, 0, 2, 60), "social"),
    ("bing", .035, .030, 2.0, .015, (70, 20, 6, 2, 1, 1), (40, 8, 7, 0, 45), "search"),
    ("duckduckgo", .020, .016, 2.1, .015, (80, 10, 6, 2, 1, 1), (45, 8, 7, 0, 40), "search"),
    ("yandex.com.tr", .006, .006, 2.0, .012, (5, 95, 0, 0, 0, 0), (40, 5, 5, 0, 50), "search"),
    ("chatgpt", .012, .045, 2.8, .040, (60, 30, 4, 2, 2, 2), (45, 25, 15, 0, 15), "search"),
    ("perplexity", .004, .021, 2.7, .040, (70, 22, 4, 2, 1, 1), (45, 25, 15, 0, 15), "search"),
    ("claude", .001, .009, 2.8, .040, (72, 20, 4, 2, 1, 1), (45, 25, 15, 0, 15), "search"),
    ("gemini", .000, .004, 2.6, .035, (60, 30, 4, 2, 2, 2), (45, 25, 15, 0, 15), "search"),
    ("copilot", .000, .002, 2.6, .035, (80, 15, 2, 1, 1, 1), (45, 25, 15, 0, 15), "search"),
    ("reddit", .020, .018, 1.3, .004, (92, 4, 2, 1, 1, 0), (20, 2, 0, 0, 78), "social"),
    ("hackernews", .008, .008, 1.35, .005, (97, 2, 1, 0, 0, 0), (20, 0, 0, 0, 80), "social"),
    ("webrazzi.com", .006, .006, 1.8, .015, (0, 100, 0, 0, 0, 0), (50, 5, 0, 0, 45), "social"),
    ("tldr.tech", .004, .004, 1.5, .008, (100, 0, 0, 0, 0, 0), (25, 0, 0, 0, 75), "social"),
    ("dev.to", .006, .005, 1.6, .008, (95, 5, 0, 0, 0, 0), (30, 0, 0, 0, 70), "social"),
    ("medium.com", .006, .004, 1.6, .008, (80, 20, 0, 0, 0, 0), (30, 0, 0, 0, 70), "social"),
    ("stackoverflow.com", .004, .004, 2.0, .010, (90, 10, 0, 0, 0, 0), (50, 0, 30, 0, 20), "search"),
    ("gmail", .005, .004, 2.4, .020, (50, 45, 5, 0, 0, 0), (50, 15, 0, 0, 35), "mix"),
    ("t.me", .004, .003, 1.8, .010, (30, 70, 0, 0, 0, 0), (40, 5, 0, 0, 55), "social"),
    ("eksisozluk.com", .003, .003, 1.9, .010, (0, 100, 0, 0, 0, 0), (50, 5, 0, 0, 45), "social"),
    ("producthunt.com", .004, .002, 2.2, .020, (100, 0, 0, 0, 0, 0), (80, 10, 0, 0, 10), "mix"),
    ("lobste.rs", .002, .002, 1.4, .005, (100, 0, 0, 0, 0, 0), (25, 0, 0, 0, 75), "social"),
    ("app.slack.com", .002, .002, 2.2, .020, (60, 40, 0, 0, 0, 0), (55, 15, 0, 0, 30), "mix"),
)
_SRC_AT = {s[0]: k for k, s in enumerate(_SRC)}
_LANDING = ("home", "pricing", "help", "blog", "post")
#: (days after publishing, channel, visits)
_LAUNCH_VISITS = (
    (0, "hackernews", 300), (0, "x", 80), (0, "linkedin", 58), (0, "reddit", 34), (0, "direct", 42),
    (0, "lobste.rs", 9), (0, "google", 12),
    (1, "hackernews", 128), (1, "x", 34), (1, "linkedin", 30), (1, "reddit", 14), (1, "webrazzi.com", 38),
    (1, "direct", 22), (1, "dev.to", 6),
    (2, "hackernews", 44), (2, "x", 12), (2, "linkedin", 11), (2, "reddit", 5), (2, "webrazzi.com", 12),
    (2, "direct", 10),
    (3, "tldr.tech", 66), (3, "hackernews", 14), (3, "x", 5), (3, "linkedin", 6), (3, "direct", 6),
    (4, "tldr.tech", 19), (4, "hackernews", 6), (4, "direct", 3),
)
_SHARE_VISITS = ((0, "linkedin", 34), (0, "x", 22), (0, "direct", 8), (1, "linkedin", 12), (1, "x", 8),
                 (1, "direct", 4))
_WEEKDAY = (0.72, 1.10, 1.19, 1.16, 1.10, 0.99, 0.66)          # Sunday first, as Date.getDay()
_NEXT_PAGES = ("home", "pricing", "help", "blog", "post", "privacy", "terms")
_NEXT_WEIGHTS = (22, 30, 14, 14, 20, 1, 1)
_PRESS_FACTOR = {"home": 1.15, "pricing": 1.5, "help": 1.3, "blog": 0.8}

LOST_BACK = 1          # the counted day that also loses increments (yesterday)
LOST_EXTRA = 7         # increments that day could not keep
#: Spec §4.7: the product began counting about 2026-10-22, so a short history holds only the days since.
SHORT_BACK = (proto_sample.TODAY - dt.date(2026, 10, 22)).days


def _i32(x: int) -> int:
    """ToInt32: the low 32 bits, signed."""
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def _u32(x: int) -> int:
    """ToUint32: the low 32 bits, unsigned (`x >>> 0`)."""
    return x & 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    """`Math.imul`: the low 32 bits of the product, signed."""
    return _i32(a * b)


def _js_round(x: float) -> int:
    """`Math.round`: half up."""
    return math.floor(x + 0.5)


class _Draw:
    """The page's `rnd` (mulberry32 from `_SEED`), `gauss` and `pick`."""

    def __init__(self, seed: int) -> None:
        self.seed = seed

    def rnd(self) -> float:
        self.seed = _i32(self.seed)
        self.seed = _i32(self.seed + 0x6D2B79F5)
        t = _imul(_i32(self.seed ^ (_u32(self.seed) >> 15)), _i32(1 | self.seed))
        t = _i32((t + _imul(_i32(t ^ (_u32(t) >> 7)), _i32(61 | t))) ^ t)
        return _u32(t ^ (_u32(t) >> 14)) / 4294967296

    def gauss(self) -> float:
        u = 1 - self.rnd()
        v = self.rnd()
        return math.sqrt(-2 * math.log(u)) * math.cos(2 * math.pi * v)

    def pick(self, weights) -> int:
        tot = 0
        for w in weights:
            tot += w
        x = self.rnd() * tot
        for k, w in enumerate(weights):
            x -= w
            if x < 0:
                return k
        return len(weights) - 1


def _addr(page, lang: str) -> str:
    pre = "" if lang == "en" else "/" + lang
    if page == "home":
        return "/" if lang == "en" else pre + "/"
    if isinstance(page, int):
        return pre + "/blog/" + _POSTS[page][0]
    return pre + _PAGE_PATH[page]


def _post_weights(mode: str, back: int) -> list[float]:
    """How strongly each post is found on day `back`, by the way its channel finds posts."""
    out = []
    for _slug, published, search_w, social_w in _POSTS:
        age = published - back
        if age < 0:
            out.append(0)
            continue
        search = search_w * (1 - math.exp(-age / 18))
        social = social_w * (math.exp(-age / 1.6) + 0.04)
        out.append(search if mode == "search" else social if mode == "social" else 0.5 * search + 0.5 * social)
    return out


def generate() -> tuple[Optional[tuple[Row, ...]], ...]:
    """Every day's rows, indexed by days back from `proto_sample.TODAY`; `None` for a day that was not counted."""
    draw = _Draw(_SEED)
    rows: list[Optional[tuple[Row, ...]]] = [None] * SPAN
    for b in range(SPAN - 1, -1, -1):
        date = proto_sample.TODAY - dt.timedelta(days=b)
        part = _TODAY_PART if b == 0 else 1
        cell: dict[tuple[str, str, str], int] = {}

        def add(kind: str, path: str, src: str, n: int = 1) -> None:
            key = (kind, path, src)
            cell[key] = (cell[key] if key in cell else 0) + n

        t = (SPAN - 1 - b) / (SPAN - 1)
        level = 95 + 110 * math.pow(t, 1.25)
        total = _js_round(level * _WEEKDAY[(date.weekday() + 1) % 7] * math.exp(draw.gauss() * 0.09) * part)
        shares = [s[1] + (s[2] - s[1]) * t for s in _SRC]
        visits = []
        for _v in range(total):
            visits.append([draw.pick(shares), -1])
        for k, post in enumerate(_POSTS):
            after = post[1] - b
            for e in _LAUNCH_VISITS if k == _LAUNCH else _SHARE_VISITS:
                if e[0] != after:
                    continue
                n = _js_round(e[2] * (1 if k == _LAUNCH else post[3]) * part)
                for _j in range(n):
                    visits.append([_SRC_AT[e[1]], k if draw.rnd() < 0.9 else "home"])
        for vis in visits:
            s = _SRC[vis[0]]
            src = s[0]
            lang = _LANGS[draw.pick(s[5])]
            land = vis[1]
            if land == -1:
                land = _LANDING[draw.pick(s[6])]
                if land == "post":
                    pw = _post_weights(s[7], b)
                    land = draw.pick(pw) if any(w > 0 for w in pw) else "home"
            seen = [land]
            more = (s[3] - 1) / s[3]
            while draw.rnd() < more and len(seen) < 12:
                nxt = _NEXT_PAGES[draw.pick(_NEXT_WEIGHTS)]
                if nxt == "post":
                    pw2 = _post_weights("mix", b)
                    nxt = draw.pick(pw2) if any(w > 0 for w in pw2) else "blog"
                seen.append(nxt)
            add("arrival", _addr(land, lang), src)
            for pg in seen:
                path = _addr(pg, lang)
                add("view", path, src)
                if isinstance(pg, int):
                    boost = 1.5 if pg == _LAUNCH and _POSTS[pg][1] - b <= 2 else 1
                    if draw.rnd() < (0.0068 if lang == "en" else 0.0045) * boost:
                        add("share_x", path, src)
                    if draw.rnd() < (0.011 if lang == "tr" else 0.0045 if lang == "en" else 0.006) * boost:
                        add("share_linkedin", path, src)
            factor = _PRESS_FACTOR[land] if isinstance(land, str) and land in _PRESS_FACTOR else 0.55
            if draw.rnd() < s[4] * factor * 0.85:
                at = "pricing" if "pricing" in seen else "home" if "home" in seen else land
                add("press", _addr(at, lang), src, 2 if draw.rnd() < 0.1 else 1)
        if b not in _UNCOUNTED:
            rows[b] = tuple((kind, path, src, n) for (kind, path, src), n in cell.items())
    return tuple(rows)


def _opener(conn):
    """`traffic.Tally`'s opener over the caller's connection. It never commits: the caller's transaction is the one
    that does, or a test rolls it back (the tally's own contract, `Tally`'s docstring)."""
    @contextmanager
    def opener():
        yield conn
    return opener


def _noon(day: dt.date):
    """A clock that always reads `day`'s noon at UTC, so every increment and the flush's day row land on `day`."""
    at = dt.datetime.combine(day, dt.time(12), tzinfo=dt.timezone.utc)

    def clock() -> dt.datetime:
        return at
    return clock


def seed_traffic(conn, today: dt.date, *, history: str = "full") -> None:
    """Write the generated rows, day `b` on `today − b`, through one `traffic.Tally` per counted day.

    `history="full"` writes every counted day of `SPAN`; `"short"` only the days since counting began
    (`b <= SHORT_BACK`). A day that was not counted gets no tally at all, so it has no `site_traffic_days` row — the
    product's record of a day the counter did not run.

    THE LOST DAY: the tally's `max_keys` is set to the day's own row count, so the day's rows fill it exactly; on
    `LOST_BACK`, before the flush, `LOST_EXTRA` more increments each need a new key past the ceiling, and `_credit`
    counts them as the day's `lost` (`traffic.py`, `Tally._credit`). Added after the flush they would be stored: the
    flush empties the pending map. The pending map is checked to be full first, because a source folded into
    `traffic.OVERFLOW` would leave room and the extra keys would be stored instead of lost.

    `flush` never raises — a failure puts the batch back — so an empty pending map afterwards is what says it wrote."""
    assert history in ("full", "short"), history
    for b, day_rows in enumerate(generate()):
        if day_rows is None:
            continue
        if history == "short" and b > SHORT_BACK:
            continue
        day = today - dt.timedelta(days=b)
        tally = traffic.Tally(_opener(conn), clock=_noon(day), max_keys=len(day_rows))
        for kind, path, source, n in day_rows:
            for _i in range(n):
                tally.add(kind, path, source)
        if b == LOST_BACK:
            assert len(tally.pending()) == len(day_rows), day
            for i in range(LOST_EXTRA):
                tally.add("view", f"/lost-{i}", "direct")
        tally.flush()
        assert not tally.pending(), f"the flush of {day} did not write"


#: The five rows every day of the edges world carries (kind, path, source, n).
EDGE_DAY: tuple[Row, ...] = (
    ("arrival", "/", "direct", 3),
    ("view", "/", "direct", 5),
    ("arrival", "/pricing", "google", 2),
    ("view", "/pricing", "google", 4),
    ("press", "/pricing", "google", 1),
)
#: Two hosts that tie on their counts and differ only in where `-` and `.` sort: by code point `-` comes first, in a
#: locale's order it does not, which is what `COLLATE "C"` is for.
_TIED_HOSTS = ("a-b.example", "a.b.example")
#: How many names the overflow day pushes past the day's `traffic.MAX_NEW_SOURCES_PER_DAY`.
_OVERFLOW_PAST_THE_CEILING = 5
_ASSISTANT_ADDRESSES = (("/", 4), ("/blog/large-pull-requests", 2))


class Edges(NamedTuple):
    """What `seed_edges` wrote, for a test to compare the read-back with."""
    first: dt.date
    gaps: tuple[dt.date, ...]
    lost: dict[dt.date, int]
    overflow_day: Optional[dt.date]
    overflow_names: int                  # the distinct names whose counts went under `traffic.OVERFLOW`
    assistant_day: Optional[dt.date]
    assistant_n: int


def _edges_day(tally: traffic.Tally, *, overflow: bool, assistant: bool) -> int:
    """Count one edges day into `tally`; returns how many distinct names went under `traffic.OVERFLOW`."""
    for kind, path, source, n in EDGE_DAY:
        for _i in range(n):
            tally.add(kind, path, source)
    folded = 0
    if overflow:
        # The tied hosts first, so they take their own place among the day's names; then enough unknown hosts that
        # `_OVERFLOW_PAST_THE_CEILING` of them find the day's names used up.
        names = list(_TIED_HOSTS) + [f"site{i:03d}.example" for i in range(
            traffic.MAX_NEW_SOURCES_PER_DAY + _OVERFLOW_PAST_THE_CEILING - len(_TIED_HOSTS))]
        for name in names:
            tally.add("arrival", "/", name)
        folded = len(names) - traffic.MAX_NEW_SOURCES_PER_DAY
    if assistant:
        for path, n in _ASSISTANT_ADDRESSES:
            for _i in range(n):
                tally.add("arrival", path, traffic.ASSISTANT)
    return folded


def seed_edges(conn, today: dt.date, *, first_back: int, gaps: tuple[int, ...] = (),
               lost: Optional[dict[int, int]] = None, overflow_back: Optional[int] = None,
               assistant_back: Optional[int] = None) -> Edges:
    """A SMALL world written only through `traffic.Tally`: days `today − first_back … today`, each with `EDGE_DAY`.

    A `gaps` day gets no tally at all, so it has no `site_traffic_days` row. A `lost[back] = n` day loses `n`
    increments the way `seed_traffic` loses its day's: the tally's `max_keys` is the day's own key count, found by
    counting the same day into a tally that has no opener, and the day's pending map is checked full before the extra
    keys are added. The overflow day adds `_TIED_HOSTS` and unknown hosts past `traffic.MAX_NEW_SOURCES_PER_DAY`; the
    assistant day adds arrivals under `traffic.ASSISTANT` through `Tally.add`, the call `traffic._count_assistant`
    ends in."""
    lost = {} if lost is None else lost
    special = [back for back in (*gaps, *lost, overflow_back, assistant_back) if back is not None]
    assert all(0 <= back <= first_back for back in special), "a state outside the world's days"
    assert not set(gaps) & {*lost, overflow_back, assistant_back}, "a gap day carries no other state"
    overflow_names = 0
    for back in range(first_back, -1, -1):
        if back in gaps:
            continue
        day = today - dt.timedelta(days=back)
        overflow, assistant = back == overflow_back, back == assistant_back
        max_keys = 10_000
        if back in lost:
            dry = traffic.Tally(None, clock=_noon(day))
            _edges_day(dry, overflow=overflow, assistant=assistant)
            max_keys = len(dry.pending())
        tally = traffic.Tally(_opener(conn), clock=_noon(day), max_keys=max_keys)
        folded = _edges_day(tally, overflow=overflow, assistant=assistant)
        overflow_names += folded
        if back in lost:
            assert len(tally.pending()) == max_keys, day
            for i in range(lost[back]):
                tally.add("view", f"/lost-{i}", "direct")
        tally.flush()
        assert not tally.pending(), f"the flush of {day} did not write"
    return Edges(first=today - dt.timedelta(days=first_back),
                 gaps=tuple(today - dt.timedelta(days=back) for back in sorted(gaps, reverse=True)),
                 lost={today - dt.timedelta(days=back): n for back, n in lost.items()},
                 overflow_day=None if overflow_back is None else today - dt.timedelta(days=overflow_back),
                 overflow_names=overflow_names,
                 assistant_day=None if assistant_back is None else today - dt.timedelta(days=assistant_back),
                 assistant_n=0 if assistant_back is None else sum(n for _path, n in _ASSISTANT_ADDRESSES))


def drop_older_than(conn, day: dt.date) -> None:
    """Delete every row of both tables dated before `day`. Other files COMMIT rows to these tables and `min(day)` is
    global, so a test that depends on the first counted day or on a gap calls this inside its own transaction; the
    rollback a `db` test ends with puts the rows back."""
    conn.execute("DELETE FROM site_traffic_days WHERE day < %s", (day,))
    conn.execute("DELETE FROM site_traffic WHERE day < %s", (day,))
