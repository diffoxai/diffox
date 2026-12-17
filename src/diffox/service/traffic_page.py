"""Traffic: what the site counted, read in ONE statement.
`load` reads the two traffic tables and the installs and hands back a `Raw` of rows already folded by the database;
nothing here is HTML, and nothing here derives a figure the page prints — that is the derivation's, in this module's
next layer, and it is pure over a `Raw`.

WHAT EACH FIGURE MEANS, in the words of the footnote the page carries:

* an ARRIVAL is a public page opened that did not come from another page of ours — a link on another site, a tagged
  link (`?ref=`), or an address typed in (`direct`) — and a VIEW is any public page shown, so one visit is one
  arrival and as many views as pages it opened;
* a PRESS is the "Continue with GitHub" button pressed, credited to the page it was pressed on and to the channel
  the visit arrived by;
* a SHARE is a press of a post's share link, per network and per post, and is no part of any figure above;
* the CHANNELS are the sources, ranked by arrivals; past the first `SOURCES_SHOWN` they fold into one "other" row,
  which also holds the counts the counter itself folded because too many new names arrived in one day
  (`traffic.OVERFLOW`), so that a burst of invented referrers cannot push the real channels off the page.

A MISSING DAY IS NO ROW, NEVER A ZERO. A day the counter was down has no `site_traffic_days` row, and so does no
other day; a day nobody came has one and nothing under it. A sum over the first reads exactly like the second and
would say nobody came, which is why the second table exists. Every arm of the statement therefore reads
`site_traffic` through `site_traffic_days`: a row on a day nobody recorded as counted is no figure (it can only be
written by hand), a counted quiet day is a measured zero through the join, and a day with no row is absent from the
result and left for the derivation to name (`CLAUDE.md`, Records and observability).

THE COUNTER'S OWN FOLD IS NEVER A CHANNEL'S NAME. `traffic.OVERFLOW` is what a source is stored as once a day has
used its names; it names nobody, so no row of this page calls itself that, no top is it, and the "other" row carries
its counts without counting it among the names it folded.

PEOPLE AND MACHINES ARE TOLD APART WHERE THEY CAN BE (the bots are to be known, and none of them
blocked). A day's arrivals split into those a browser showed (`traffic.KINDS`' `shown_arrival`) and the rest, the
arrivals of clients that ran no script; a day that cannot be told apart is no split at all, never a zero (`_told_apart`).
A self-declared machine's pages are counted under its name (`bot`), are no part of any visitor figure, and Botlar lists
them (`BotRow`).

AN AI ASSISTANT'S FETCHES ARE A CHANNEL AND NO VISITOR'S. `traffic.ASSISTANT` is stored as an
`arrival` and never a view (`traffic._count_assistant`), so every figure here that counts PEOPLE leaves it out: the
days, the channels, the groups, the paths, the posts. Its fetches are one number of their own (`Raw.assistant`),
`None` when the window has none.

THE STATEMENT IS ONE, BECAUSE ONE STATEMENT IS ONE SNAPSHOT (`growth.load` is the argument at length): read one arm
at a time, a flush landing between two reads gives a day in one arm and its rows missing from another. The arms are a
`UNION ALL` of uniform columns told apart by the first, folded and ranked in SQL so that the number of rows handed
back is bounded by the page and not by what visitors choose to send: `chan` holds `SOURCES_SHOWN + 1` rows however
many names there are, `cday` at most `(SOURCES_SHOWN + 1) × days`, and the one arm that grows with the counter's age
is `pday`, a post's views on every counted day since it went out (a cap would break "since publishing"). Every name
tiebreak is `COLLATE "C"`, the code-point order the oracle and the prototype's `<` use; the database's collation
orders `.`, `-` and digits differently and would move the cut between `dev.to` and `d.example`.

TIME IS THE CALLER'S, as in `growth`: "today" is the UTC date of the `now` handed in, never the database's, and the
live posts come from the SAME `now` (the site's `posts(now)`, `site_plugin.posts`), so the window and the posts it lists
are one resolved value.

THE POSTS AND THE TOPICS ARE THE SITE'S, HANDED IN (`load`'s `posts` and `topics`): this module reads no site file. A
server with no site hands in `None` for both, and the page says there is no site rather than drawing a blog that
published nothing.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Iterable, Mapping, Optional, Sequence

from diffox.service import growth, kit, language, metrics, traffic

#: How many named channels the Kanallar table shows before the rest fold into "other".
SOURCES_SHOWN = 12
#: How many pages the Sayfalar table lists in one batch; the rest are counted, not listed.
PAGES_SHOWN = 8
#: How many days of the day table are listed in one batch.
DAYS_SHOWN = 7
#: How many blog posts the Blog yazıları table lists in one batch.
POSTS_SHOWN = 8

#: The proper names of the channels `traffic.CHANNELS` derives. A product name is no language's, so it is in no
#: language's table; `direct` and `traffic.ASSISTANT` are WORDS and belong to the page that prints them.
CHANNEL_NAMES: dict[str, str] = {
    "google": "Google", "github": "GitHub", "linkedin": "LinkedIn", "x": "X", "bing": "Bing", "duckduckgo": "DuckDuckGo",
    "chatgpt": "ChatGPT", "perplexity": "Perplexity", "claude": "Claude", "gemini": "Gemini", "copilot": "Copilot",
    "reddit": "Reddit", "hackernews": "Hacker News", "gmail": "Gmail",
}
#: Which kind of channel a stored source is, for the foot of the Kanallar card: the prototype's table, keyed by the
#: STORED name and matched EXACTLY (a join on equality), so `notgoogle.com` is in no group and a name a visitor chooses
#: cannot join one. It lives here and never in `traffic.py` (spec §4.7).
CHANNEL_GROUPS: dict[str, str] = {
    **dict.fromkeys(("google", "bing", "duckduckgo", "yandex.com.tr"), "search"),
    **dict.fromkeys(("chatgpt", "perplexity", "claude", "gemini", "copilot"), "ai"),
    **dict.fromkeys(("x", "linkedin", "reddit", "hackernews", "lobste.rs", "dev.to", "medium.com", "t.me",
                     "eksisozluk.com", "producthunt.com"), "social"),
}
GROUPS: tuple[str, ...] = ("search", "ai", "social")
#: The sources the people's arm (`ssrc`) keeps under their own name: the visit that names none, every channel the counter
#: derives and every name a group holds. Any other source is a visitor's to choose, so the statement folds it into one row a
#: day (`None`) and the arm's size is bounded by this list and the window, never by what strangers send.
NAMED_SOURCES: tuple[str, ...] = tuple(sorted({traffic.DIRECT, *traffic.CHANNELS, *CHANNEL_GROUPS}))
#: The proper names of the machines `traffic.BOTS` derives: a product's name is no language's. The three names that are
#: WORDS (`traffic.OUR_CHECKS`, `traffic.SCRIPTS`, `traffic.OTHER_BOT`) belong to the page that prints them.
BOT_NAMES: dict[str, str] = {
    "google": "Google", "bing": "Bing", "apple": "Apple", "duckduckgo": "DuckDuckGo", "yandex": "Yandex", "baidu": "Baidu",
    "gptbot": "GPTBot", "oai-searchbot": "OAI-SearchBot", "claude-searchbot": "Claude-SearchBot", "claudebot": "ClaudeBot",
    "perplexitybot": "PerplexityBot", "meta-ai": "Meta AI", "bytespider": "Bytespider", "amazonbot": "Amazonbot",
    "ccbot": "Common Crawl", "ahrefs": "Ahrefs", "semrush": "Semrush", "majestic": "Majestic", "facebook": "Facebook",
    "linkedin": "LinkedIn", "telegram": "Telegram", "x": "X", "slack": "Slack", "discord": "Discord",
    "whatsapp": "WhatsApp", "mastodon": "Mastodon", "bluesky": "Bluesky",
}
#: What kind of machine a name is, for the muted line under it in Botlar: a search engine's crawler, an AI company's, a
#: link previewer, an SEO tool. A name in no group has no such line.
BOT_GROUPS: dict[str, str] = {
    **dict.fromkeys(("google", "bing", "apple", "duckduckgo", "yandex", "baidu"), "search"),
    **dict.fromkeys(("gptbot", "oai-searchbot", "claude-searchbot", "claudebot", "perplexitybot", "meta-ai", "bytespider",
                     "amazonbot", "ccbot"), "ai"),
    **dict.fromkeys(("facebook", "linkedin", "telegram", "x", "slack", "discord", "whatsapp", "mastodon", "bluesky"),
                    "preview"),
    **dict.fromkeys(("ahrefs", "semrush", "majestic"), "seo"),
}
#: The four pages of the site that are neither the home page nor a post nor a topic, by their English address: the ones
#: the prototype names. Any other address nobody serves is "other", and its path is what the page prints.
STATIC_PAGES: tuple[str, ...] = ("/pricing", "/help", "/privacy", "/terms")

_SHARE = "share_"                                   # `traffic.KINDS`' prefix for a share; the network follows it


@dataclass(frozen=True)
class PostRef:
    """A post the page may name: its slug, its title (Turkish, else English, else any), the day it went out in
    Turkey's calendar and every address it lives at, each with the language it is written in."""
    slug: str
    title: str
    published: dt.date
    addresses: Mapping[str, str]
    #: The language `title` is written in: a page in another language writes it on the title (`lang=`). `""` says nothing.
    title_lang: str = ""


@dataclass(frozen=True)
class DayRow:
    """A COUNTED day: its people's arrivals, views and presses (a quiet counted day is a measured zero), the channel
    that brought most arrivals (`None` on a quiet day) and the increments the counter could not keep."""
    day: dt.date
    top: Optional[str]
    arrivals: int
    views: int
    presses: int
    lost: int


@dataclass(frozen=True)
class ChannelRow:
    """A channel of the window. `name is None` is the "other" row: `folded` counts the NAMES past the cut (the
    counter's own fold is carried in its figures and is never a name); a named row folded nothing."""
    name: Optional[str]
    folded: int
    arrivals: int
    views: int
    presses: int


@dataclass(frozen=True)
class PathRow:
    """A public path of the window with the channel that brought it most arrivals."""
    path: str
    arrivals: int
    views: int
    presses: int
    top: Optional[str]


@dataclass(frozen=True)
class Raw:
    """What the statement returned, decoded and nothing more.

    `day_rows` are the COUNTED days of the window `[today − days + 1, today]` and of the one before it, oldest first:
    a day without a `site_traffic_days` row has no row, and that absence is the gap. `first` is the earliest day ever
    counted, the WHOLE table's and not the window's (`None` when nothing was). `channels` are the ranked shown rows
    and then one `name=None` row when anything was folded; `assistant` is the window's fetches, `None` when there
    are none; `groups` holds all of `GROUPS`; `channel_days` is the arrivals of each shown channel, and of the rest
    under the name `None`, on each counted day of the window; `paths` are ranked by arrivals, views, path;
    `shares` are `(path, network, n)`; `post_tops` names, for every post, the channel that brought most arrivals to
    any of its addresses; `post_days` is `(slug, day, views)` on every counted day from `max(published, first)` to
    `today`, whatever the window; `installs` is `(day, customers)` on counted days of the window."""
    today: dt.date
    days: int
    first: Optional[dt.date]
    day_rows: tuple[DayRow, ...]
    channels: tuple[ChannelRow, ...]
    assistant: Optional[int]
    groups: Mapping[str, int]
    channel_days: tuple[tuple[Optional[str], dt.date, int], ...]
    paths: tuple[PathRow, ...]
    shares: tuple[tuple[str, str, int], ...]
    post_tops: Mapping[str, Optional[str]]
    post_days: tuple[tuple[str, dt.date, int], ...]
    installs: tuple[tuple[dt.date, int], ...]
    #: The site's live posts (`load`'s `posts`), or `None` when the server has no site to give any.
    posts: Optional[tuple[PostRef, ...]]
    #: The first COUNTED day the WHOLE table holds a page a browser showed (`traffic.KINDS`' `shown`), `None` when none.
    split_first: Optional[dt.date] = None
    #: `(day, shown arrivals, shown views)` of people, on each counted day of the current window a browser showed a page.
    shown_days: tuple[tuple[dt.date, int, int], ...] = ()
    #: `(name, pages)` of every machine that fetched a page in the current window, most pages first, then the name.
    bots: tuple[tuple[str, int], ...] = ()
    #: The first counted day the whole table holds a machine's page, `None` when none.
    bots_first: Optional[dt.date] = None
    #: `(name, installs)` for each shown channel the window holds an install under, and `(None, installs)` for the fold's.
    channel_installs: tuple[tuple[Optional[str], int], ...] = ()
    #: The first counted day the whole table holds an install that started here (`traffic.KINDS`' `install`), or `None`.
    installs_first: Optional[dt.date] = None
    #: `(day, source, shown arrivals)` of people on each counted day of the current window a browser showed an arriving page
    #: on, by where the visit came from: a source of `NAMED_SOURCES` under its stored name, every other under `None`.
    shown_sources: tuple[tuple[dt.date, Optional[str], int], ...] = ()
    #: The site's topic pages, `{slug: name}` in the reader's language (`load`'s `topics`), or `None` when it has none.
    topics: Optional[Mapping[str, str]] = None


#: THE WHOLE READ. Columns: `arm`, `day`, `a`, `b`, `n1`..`n4`, `k` (the order an arm is handed back in, where the order
#: is a rank); every arm's rows are told apart by `arm`. Each CTE and arm says what it is for.
#:
#: * `st` — both windows' rows of counted days, and nothing else: the join to `site_traffic_days` is the rule that a
#:   row on a day nobody counted is no figure. `cur` is the current window, `ppl` its PEOPLE (assistant out).
#: * `cs` — per-source sums of the current window; `rk` ranks them (the counter's fold is not a name) by arrivals,
#:   then views, then the name in code-point order; `shown` is the cut.
#: * `pa` — the live posts' addresses, one row each, with the post's slug and day.
#: * `cf` — `growth.CUSTOMER_FIRST_INSTALLS`: one derivation of "a customer installed" for every page.
#:
#: Every sum that is a sum of sums (`sum(bigint)` is `numeric`, which psycopg returns as a `Decimal`) is cast
#: `::bigint`; `sum(integer)` is already `bigint`. `n` is an integer column.
_READ = f"""
WITH st AS (
    SELECT s.day, s.kind, s.path, s.source, s.n
    FROM site_traffic s JOIN site_traffic_days d USING (day)
    WHERE s.day BETWEEN %(prev)s AND %(today)s),
cur AS (SELECT * FROM st WHERE day >= %(start)s),
ppl AS (SELECT * FROM cur WHERE source <> %(assistant)s),
cs AS (
    SELECT source,
           coalesce(sum(n) FILTER (WHERE kind = 'arrival'), 0)::bigint AS arr,
           coalesce(sum(n) FILTER (WHERE kind = 'view'), 0)::bigint AS vw,
           coalesce(sum(n) FILTER (WHERE kind = 'press'), 0)::bigint AS pr,
           coalesce(sum(n) FILTER (WHERE kind = 'install'), 0)::bigint AS ins
    FROM ppl WHERE kind IN ('arrival', 'view', 'press', 'install') GROUP BY source),
rk AS (
    SELECT source, arr, vw, pr, ins,
           row_number() OVER (ORDER BY arr DESC, vw DESC, source COLLATE "C") AS r
    FROM cs WHERE source <> %(overflow)s),
shown AS (SELECT * FROM rk WHERE r <= %(shown)s),
pa AS (SELECT path, slug, pub FROM unnest(%(paths)s::text[], %(slugs)s::text[], %(pubs)s::date[]) AS p(path, slug, pub)),
cf AS ({growth.CUSTOMER_FIRST_INSTALLS})

SELECT arm, day, a, b, n1, n2, n3, n4 FROM (

SELECT 'first'::text AS arm, min(day) AS day, NULL::text AS a, NULL::text AS b, NULL::bigint AS n1, NULL::bigint AS n2,
       NULL::bigint AS n3, NULL::bigint AS n4, NULL::bigint AS k
FROM site_traffic_days

UNION ALL
SELECT 'day', d.day, t.source, NULL, coalesce(x.arr, 0)::bigint, coalesce(x.vw, 0)::bigint, coalesce(x.pr, 0)::bigint,
       d.lost::bigint, NULL
FROM site_traffic_days d
LEFT JOIN (SELECT day,
                  sum(n) FILTER (WHERE kind = 'arrival') AS arr, sum(n) FILTER (WHERE kind = 'view') AS vw,
                  sum(n) FILTER (WHERE kind = 'press') AS pr
           FROM st WHERE source <> %(assistant)s AND kind IN ('arrival', 'view', 'press') GROUP BY day) x ON x.day = d.day
LEFT JOIN (SELECT DISTINCT ON (day) day, source
           FROM (SELECT day, source, sum(n) AS c FROM st
                 WHERE kind = 'arrival' AND source NOT IN (%(overflow)s, %(assistant)s) GROUP BY day, source) y
           ORDER BY day, c DESC, source COLLATE "C") t ON t.day = d.day
WHERE d.day BETWEEN %(prev)s AND %(today)s

UNION ALL
SELECT 'chan', NULL, source, NULL, arr, vw, pr, 0::bigint, r FROM shown

UNION ALL
SELECT 'chan', NULL, NULL, NULL, sum(cs.arr)::bigint, sum(cs.vw)::bigint, sum(cs.pr)::bigint,
       count(*) FILTER (WHERE cs.source <> %(overflow)s)::bigint, %(shown)s::bigint + 1
FROM cs LEFT JOIN rk USING (source)
WHERE rk.r IS NULL OR rk.r > %(shown)s
HAVING count(*) > 0

UNION ALL
SELECT 'assistant', NULL, NULL, NULL, sum(n)::bigint, NULL, NULL, NULL, NULL
FROM cur WHERE source = %(assistant)s AND kind = 'arrival'
HAVING count(*) > 0

UNION ALL
SELECT 'group', NULL, g.grp, NULL, coalesce(sum(cs.arr), 0)::bigint, NULL, NULL, NULL, NULL
FROM unnest(%(group_names)s::text[], %(group_keys)s::text[]) AS g(name, grp) LEFT JOIN cs ON cs.source = g.name
GROUP BY g.grp

UNION ALL
SELECT 'cday', d.day, n.name, NULL, coalesce(x.arr, 0)::bigint, NULL, NULL, NULL, NULL
FROM site_traffic_days d
CROSS JOIN (SELECT source AS name FROM shown UNION ALL SELECT NULL::text) n
LEFT JOIN (SELECT p.day, sh.source AS name, sum(p.n)::bigint AS arr
           FROM ppl p LEFT JOIN shown sh ON sh.source = p.source
           WHERE p.kind = 'arrival' GROUP BY p.day, sh.source) x ON x.day = d.day AND x.name IS NOT DISTINCT FROM n.name
WHERE d.day BETWEEN %(start)s AND %(today)s

UNION ALL
SELECT 'path', NULL, q.path, t.source, q.arr, q.vw, q.pr, NULL,
       row_number() OVER (ORDER BY q.arr DESC, q.vw DESC, q.path COLLATE "C")
FROM (SELECT path,
             coalesce(sum(n) FILTER (WHERE kind = 'arrival'), 0)::bigint AS arr,
             coalesce(sum(n) FILTER (WHERE kind = 'view'), 0)::bigint AS vw,
             coalesce(sum(n) FILTER (WHERE kind = 'press'), 0)::bigint AS pr
      FROM ppl WHERE kind IN ('arrival', 'view', 'press') GROUP BY path) q
LEFT JOIN (SELECT DISTINCT ON (path) path, source
           FROM (SELECT path, source, sum(n) AS c FROM ppl
                 WHERE kind = 'arrival' AND source <> %(overflow)s GROUP BY path, source) y
           ORDER BY path, c DESC, source COLLATE "C") t ON t.path = q.path

UNION ALL
SELECT 'share', NULL, path, substr(kind, {len(_SHARE) + 1}), sum(n)::bigint, NULL, NULL, NULL, NULL
FROM ppl WHERE kind = ANY(%(share_kinds)s::text[]) GROUP BY path, kind

UNION ALL
SELECT 'ptop', NULL, t.slug, t.source, NULL, NULL, NULL, NULL, NULL
FROM (SELECT DISTINCT ON (slug) slug, source
      FROM (SELECT pa.slug, ppl.source, sum(ppl.n) AS c FROM ppl JOIN pa ON pa.path = ppl.path
            WHERE ppl.kind = 'arrival' AND ppl.source <> %(overflow)s GROUP BY pa.slug, ppl.source) y
      ORDER BY slug, c DESC, source COLLATE "C") t

UNION ALL
SELECT 'pday', d.day, ps.slug, NULL, coalesce(v.views, 0)::bigint, NULL, NULL, NULL, NULL
FROM (SELECT DISTINCT slug, pub FROM pa) ps
JOIN site_traffic_days d ON d.day >= ps.pub AND d.day <= %(today)s
LEFT JOIN (SELECT pa.slug, s.day, sum(s.n)::bigint AS views
           FROM site_traffic s JOIN site_traffic_days dd USING (day) JOIN pa ON pa.path = s.path
           WHERE s.kind = 'view' AND s.source <> %(assistant)s AND s.day <= %(today)s
           GROUP BY pa.slug, s.day) v ON v.slug = ps.slug AND v.day = d.day

UNION ALL
SELECT 'inst', c.day, NULL, NULL, count(*)::bigint, NULL, NULL, NULL, NULL
FROM cf c JOIN site_traffic_days d ON d.day = c.day
WHERE c.day BETWEEN %(start)s AND %(today)s
GROUP BY c.day

UNION ALL
SELECT 'sfirst', min(s.day), NULL, NULL, NULL, NULL, NULL, NULL, NULL
FROM site_traffic s JOIN site_traffic_days d USING (day) WHERE s.kind = 'shown'

UNION ALL
SELECT 'sday', day, NULL, NULL, coalesce(sum(n) FILTER (WHERE kind = 'shown_arrival'), 0)::bigint,
       coalesce(sum(n) FILTER (WHERE kind = 'shown'), 0)::bigint, NULL, NULL, NULL
FROM ppl WHERE kind IN ('shown', 'shown_arrival') GROUP BY day

UNION ALL
SELECT 'ssrc', day, CASE WHEN source = ANY(%(named)s::text[]) THEN source END, NULL, sum(n)::bigint, NULL, NULL, NULL, NULL
FROM ppl WHERE kind = 'shown_arrival' GROUP BY 2, 3

UNION ALL
SELECT 'bfirst', min(s.day), NULL, NULL, NULL, NULL, NULL, NULL, NULL
FROM site_traffic s JOIN site_traffic_days d USING (day) WHERE s.kind = 'bot'

UNION ALL
SELECT 'bot', NULL, source, NULL, sum(n)::bigint, NULL, NULL, NULL,
       row_number() OVER (ORDER BY sum(n) DESC, source COLLATE "C")
FROM cur WHERE kind = 'bot' GROUP BY source

UNION ALL
SELECT 'cins', NULL, source, NULL, ins, NULL, NULL, NULL, r FROM shown WHERE ins > 0

UNION ALL
SELECT 'cins', NULL, NULL, NULL, sum(cs.ins)::bigint, NULL, NULL, NULL, %(shown)s::bigint + 1
FROM cs LEFT JOIN rk USING (source)
WHERE rk.r IS NULL OR rk.r > %(shown)s
HAVING sum(cs.ins) > 0

UNION ALL
SELECT 'ifirst', min(s.day), NULL, NULL, NULL, NULL, NULL, NULL, NULL
FROM site_traffic s JOIN site_traffic_days d USING (day) WHERE s.kind = 'install'

) u
ORDER BY arm, k, day, a COLLATE "C", b COLLATE "C"
"""


def load(conn: Any, *, now: dt.datetime, days: int, operator_ids: Iterable[int], posts: Optional[Sequence[PostRef]],
         topics: Optional[Mapping[str, str]] = None) -> Raw:
    """The window of `days` ending on the UTC date of `now`, and the one before it, in ONE statement (see the module's
    header). `days` must be one of `metrics.WINDOWS`. `posts` are the site's live posts at the SAME `now`
    (`site_plugin.posts`) and `topics` its topic pages (`site_plugin.topics`); `None` for either is a server with no
    site to give them, and reads no post."""
    if days not in metrics.WINDOWS:
        raise ValueError(f"{days} is not a window the page offers: {metrics.WINDOWS}")
    today = now.astimezone(dt.timezone.utc).date()
    paths, slugs, pubs = [], [], []
    for ref in posts or ():
        for address in ref.addresses:
            paths.append(address)
            slugs.append(ref.slug)
            pubs.append(ref.published)
    params = {
        "today": today, "start": today - dt.timedelta(days=days - 1), "prev": today - dt.timedelta(days=2 * days - 1),
        "shown": SOURCES_SHOWN, "overflow": traffic.OVERFLOW, "assistant": traffic.ASSISTANT,
        "group_names": list(CHANNEL_GROUPS), "group_keys": list(CHANNEL_GROUPS.values()),
        "share_kinds": [f"{_SHARE}{network}" for network in traffic.NETWORKS],
        "paths": paths, "slugs": slugs, "pubs": pubs, "ops": [int(i) for i in operator_ids],
        "named": list(NAMED_SOURCES),
    }
    first: Optional[dt.date] = None
    assistant: Optional[int] = None
    split_first: Optional[dt.date] = None
    bots_first: Optional[dt.date] = None
    shown_days: list[tuple[dt.date, int, int]] = []
    bots: list[tuple[str, int]] = []
    channel_installs: list[tuple[Optional[str], int]] = []
    installs_first: Optional[dt.date] = None
    shown_sources: list[tuple[dt.date, Optional[str], int]] = []
    day_rows, channels, channel_days, paths_out, shares, post_days, installs = [], [], [], [], [], [], []
    groups = dict.fromkeys(GROUPS, 0)
    tops: dict[str, Optional[str]] = {ref.slug: None for ref in posts or ()}
    for arm, day, a, b, n1, n2, n3, n4 in conn.execute(_READ, params).fetchall():
        if arm == "first":
            first = day
        elif arm == "day":
            day_rows.append(DayRow(day=day, top=a, arrivals=n1, views=n2, presses=n3, lost=n4))
        elif arm == "chan":
            channels.append(ChannelRow(name=a, folded=n4, arrivals=n1, views=n2, presses=n3))
        elif arm == "assistant":
            assistant = n1
        elif arm == "group":
            groups[a] = n1
        elif arm == "cday":
            channel_days.append((a, day, n1))
        elif arm == "path":
            paths_out.append(PathRow(path=a, arrivals=n1, views=n2, presses=n3, top=b))
        elif arm == "share":
            shares.append((a, b, n1))
        elif arm == "ptop":
            tops[a] = b
        elif arm == "pday":
            post_days.append((a, day, n1))
        elif arm == "inst":
            installs.append((day, n1))
        elif arm == "sfirst":
            split_first = day
        elif arm == "sday":
            shown_days.append((day, n1, n2))
        elif arm == "bfirst":
            bots_first = day
        elif arm == "bot":
            bots.append((a, n1))
        elif arm == "cins":
            channel_installs.append((a, n1))
        elif arm == "ifirst":
            installs_first = day
        elif arm == "ssrc":
            shown_sources.append((day, a, n1))
        else:
            raise ValueError(f"the statement answered an arm this decoder does not know: {arm!r}")
    return Raw(today=today, days=days, first=first, day_rows=tuple(day_rows), channels=tuple(channels),
               assistant=assistant, groups=groups, channel_days=tuple(channel_days), paths=tuple(paths_out),
               shares=tuple(shares), post_tops=tops, post_days=tuple(post_days), installs=tuple(installs),
               posts=tuple(posts) if posts is not None else None, split_first=split_first, shown_days=tuple(shown_days),
               bots=tuple(bots), bots_first=bots_first, channel_installs=tuple(channel_installs),
               installs_first=installs_first, shown_sources=tuple(shown_sources),
               topics=dict(topics) if topics is not None else None)


# ---- the derivation ------------------------------------------------------------------------------------------------
#
# `page` is PURE over a `Raw`: no clock, no connection, no `tx`. It reads no sequence in the order it came in (a day is
# found by its date, never by its place), so a `Raw` whose rows were shuffled gives the same `Traffic`.

#: The four states of a day of the window. **counted** has a `site_traffic_days` row (a day that lost increments is
#: counted, and says how many); **gap** is a day from the first counted day on with no row, today excepted; **before**
#: is a day earlier than the first counted day (or any day, when nothing was ever counted); **pending** is TODAY with
#: no row yet — right after UTC midnight a flush has not run — and is never a gap.
STATES = ("counted", "gap", "before", "pending")


def half_up(x: float | Fraction) -> int:
    """The one rounding of the page: halves go up, toward +infinity (`Math.round` of the prototype), where Python's
    `round` goes to even. EXACT: a count over a count is handed over as a `Fraction`, because a quotient in floating point
    lands one step under a true half (205 over 200 is 1.025 and comes back 2.4999...) and the page would print the
    wrong neighbour."""
    return math.floor(Fraction(x) + Fraction(1, 2))


def rate(presses: int, arrivals: int) -> Optional[float]:
    """Presses per 100 arrivals to one decimal; `None` under `growth.PERCENT_FROM` arrivals, because a rate over a
    handful of visits is a rumour. No press over enough arrivals is a measured `0.0`."""
    return half_up(Fraction(1000 * presses, arrivals)) / 10 if arrivals >= growth.PERCENT_FROM else None


def percent_change(current_average: float | Fraction, previous_average: float | Fraction) -> Optional[int]:
    """How much `current_average` is above (or below) `previous_average`, in whole percent; `None` without a base. Exact
    in `Fraction`s, so a true half rounds up whatever the two averages are."""
    if not previous_average > 0:
        return None
    return half_up((Fraction(current_average) / Fraction(previous_average) - 1) * 100)


@dataclass(frozen=True)
class Day:
    """A day of the window. Every figure is `None` unless the day is `counted`; `installs` is a counted day's customers
    who first installed on it, `0` when none did (a counted day is a measured zero), `None` on a day nobody counted.

    `humans` and `bots` SPLIT the day's arrivals: those a browser showed (`traffic.KINDS`' `shown_arrival`, never more
    than the arrivals) and the rest, the arrivals of clients that ran no script. Both are `None` on a day that cannot be
    told apart (`_told_apart`), which is never read as zero machines or zero people."""
    day: dt.date
    state: str
    today: bool
    arrivals: Optional[int]
    views: Optional[int]
    presses: Optional[int]
    lost: Optional[int]
    top: Optional[str]
    rate: Optional[float]
    installs: Optional[int]
    humans: Optional[int] = None
    bots: Optional[int] = None


@dataclass(frozen=True)
class Span:
    """A window reduced to what a comparison needs. Totals are sums over the COUNTED days and `None` when there is none;
    `whole` counts the counted days except today (the averages' days) and `whole_arrivals` / `whole_presses` sum
    them; `whole_window` is "no gap and nothing before counting" (a pending today does not break it)."""
    days: int
    counted: int
    missing: tuple[dt.date, ...]
    before: int
    lost: int
    arrivals: Optional[int]
    views: Optional[int]
    presses: Optional[int]
    whole: int
    whole_arrivals: int
    whole_presses: int
    whole_window: bool


@dataclass(frozen=True)
class Metric:
    """A headline figure. `change` is a percentage against the window before, printed only when that window is whole,
    both windows reach `growth.PERCENT_FROM` of the thing compared and each has a whole day; `previous` is carried by
    the rate alone, where the previous window's own rate is what the page prints."""
    value: Optional[float]
    change: Optional[int]
    previous: Optional[float]


@dataclass(frozen=True)
class Channel:
    """A row of Kanallar. `source` is the STORED name: `None` is the "other" row (its `folded` the names past the cut;
    the counter's own fold rides in its figures and is never a name) and `traffic.ASSISTANT` is the assistant, whose
    fetches are arrivals and nothing else (`views = presses = rate = share = None`, `daily = ()`). `share` is the
    fraction of the window's people arrivals. `daily` has one entry per day of `Traffic.window`: the channel's arrivals
    that day, `None` on a day nobody counted, so a line breaks where a gap is and a gap is never a zero. `peak` is the
    day it brought most arrivals (the newest of equals), `None` when no day brought any."""
    source: Optional[str]
    folded: int
    arrivals: int
    views: Optional[int]
    presses: Optional[int]
    rate: Optional[float]
    share: Optional[float]
    daily: tuple[Optional[int], ...]
    peak: Optional[tuple[dt.date, int]]
    #: The installs that started here under this channel in the window (`traffic.KINDS`' `install`): a measured `0` once the
    #: table holds any install at all, and `None` before it does — a column of zeros would say nobody installed.
    installs: Optional[int] = None


@dataclass(frozen=True)
class PageRow:
    """A page of Sayfalar, named by `page_kind`; `top` is the channel that brought most of its arrivals."""
    path: str
    kind: str
    key: str
    arrivals: int
    views: int
    presses: int
    rate: Optional[float]
    top: Optional[str]


@dataclass(frozen=True)
class Language:
    """A language of Dil: the code of the address prefix, its views and its share of them in whole percent."""
    code: str
    views: int
    share: int


@dataclass(frozen=True)
class Weekday:
    """A weekday over the window's whole counted days. `average` is `None` when the window holds no such day (a
    hatched gap in the chart, not a zero); `peak` is the day of that weekday with most arrivals (the newest of
    equals), `None` when none had any."""
    isodow: int
    average: Optional[int]
    days: int
    peak: Optional[dt.date]
    peak_arrivals: int


@dataclass(frozen=True)
class Week:
    """Haftanın günleri, Monday first. `median` is that of the whole days' arrivals; `busiest` the isodows whose ROUNDED
    average is the largest; `several` is true when any of them averages more than one day; `spikes` are the peak days
    of those busiest weekdays that owe their place to one day more than twice the median (exactly twice is no spike),
    newest first; `unmeasured` the isodows with no whole counted day."""
    days: tuple[Weekday, ...]
    median: Optional[float]
    busiest: tuple[int, ...]
    several: bool
    spikes: tuple[dt.date, ...]
    unmeasured: tuple[int, ...]


@dataclass(frozen=True)
class PostRow:
    """A live post over its addresses (`PostRef.addresses`): `arrivals`, `views`, `presses` and `shares` are the SUMS over
    them, and a `/xx/blog/<slug>` is no address of it. `presses` are those made on the post's OWN pages (a press made on
    Fiyatlar after reading the post is Fiyatlar's: the rows never join a visit's pages). `rate` is `None` under
    `growth.PERCENT_FROM` arrivals, `top` the channel that brought most (`None` for a post nobody opened), `languages` its
    views by language, largest first, `shares` the presses of its share links per `traffic.NETWORKS`, in that order,
    and `since` the views on each day from `max(published, first)` to today: `None` on a day nobody counted, `()` when
    the post goes out after today in UTC (or nothing was ever counted). `life` is the sum of `since`."""
    slug: str
    title: str
    published: dt.date
    arrivals: int
    views: int
    presses: int
    rate: Optional[float]
    top: Optional[str]
    languages: tuple["Language", ...]
    shares: tuple[tuple[str, int], ...]
    since: tuple[Optional[int], ...]
    life: int
    title_lang: str = ""


@dataclass(frozen=True)
class Conversion:
    """Basıştan kuruluma: the window's presses (counted days, today included) and the customers' first installs on those
    counted days. `per100` is installs per 100 presses, and may pass 100 (a press is not a person); `None` without a press."""
    presses: int
    installs: int
    per100: Optional[int]


@dataclass(frozen=True)
class Split:
    """The window's arrivals told apart, over the days that can be (`_told_apart`), and only those: `days` of them,
    their `arrivals`, the `humans` a browser showed and the `bots` that ran no script (the rest); `unseen` the PAGES
    served to such clients, each day's views less the pages a browser showed (never below zero); `share` the humans' whole
    percent of those arrivals, `None` when the days hold no arrival."""
    days: int
    arrivals: int
    humans: int
    bots: int
    unseen: int
    share: Optional[int]


@dataclass(frozen=True)
class BotRow:
    """A row of Botlar: a self-declared machine by its stored name (`traffic.BOTS`) and the pages it fetched in the window.
    `name is None` is the fold past `BOTS_SHOWN`, and `folded` counts the names in it; a named row folded nothing."""
    name: Optional[str]
    pages: int
    folded: int


@dataclass(frozen=True)
class Traffic:
    """What the page prints, derived from a `Raw`. `window` is the current window's days, oldest first, always exactly
    `days` of them. `nothing_counted` is true only when no day was ever counted. `split` is the window's arrivals told
    apart (`None` when no day of it can be), `bot_rows` the machines that fetched its pages and `bots_first` the first day
    any machine's page was counted at all."""
    days: int
    today: dt.date
    first: Optional[dt.date]
    nothing_counted: bool
    window: tuple[Day, ...]
    cur: Span
    prev: Span
    arrivals: Metric
    views: Metric
    presses: Metric
    rate: Metric
    per_visit: Optional[float]
    average: Optional[int]
    peak: Optional[tuple[dt.date, int]]
    channels: tuple["Channel", ...]
    assistant: Optional["Channel"]
    groups: tuple[tuple[str, Optional[int]], ...]
    pages: tuple["PageRow", ...]
    languages: tuple["Language", ...]
    week: "Week"
    titles: Mapping[str, str]
    title_langs: Mapping[str, str]
    #: The site's posts as the page lists them, or `None` when the server has no site to give any (`Raw.posts`).
    posts: Optional[tuple["PostRow", ...]]
    top_press: tuple[int, tuple["PostRow", ...]]
    conversion: Optional["Conversion"]
    split: Optional[Split] = None
    bot_rows: tuple[BotRow, ...] = ()
    bots_first: Optional[dt.date] = None
    installs_first: Optional[dt.date] = None
    #: Where the window's people came from (`_human_sources`): `(source, arrivals a browser showed)` over the days told
    #: apart, the most first, the folded names (`None`) last. Empty when no day of the window can be told apart.
    human_sources: tuple[tuple[Optional[str], int], ...] = ()
    #: The site's topic pages, `{slug: name}` (`Raw.topics`), or `None` when it has none.
    topics: Optional[Mapping[str, str]] = None


def page_kind(path: str, posts: Mapping[str, Any], topics: Optional[Mapping[str, str]] = None) -> tuple[str, str]:
    """What a stored path is, in any language: `("home", "")`, `("post", slug)` for a post the site lists,
    `("topic", slug)` for a topic the site lists (`topics`), `("blog", "")`, `("static", english_path)` for one of
    `STATIC_PAGES`, else `("other", english_path)`. An address nobody serves (`/xx/pricing`) comes back from
    `language.split` whole, as English, and is "other". The WORDS are the page's."""
    _, english = language.split(path)
    if english == "/":
        return "home", ""
    if english == "/blog":
        return "blog", ""
    if english.startswith("/blog/topic/"):
        slug = english[len("/blog/topic/"):]
        return ("topic", slug) if topics is not None and slug in topics else ("other", english)
    if english.startswith("/blog/") and english[len("/blog/"):] in posts:
        return "post", english[len("/blog/"):]
    if english in STATIC_PAGES:
        return "static", english
    return "other", english


def _walk(raw: Raw, first_day: dt.date, length: int) -> tuple[Day, ...]:
    """`length` days from `first_day`, each against the counted days of `raw`. The order of the states is: a row makes a
    day **counted**; else a day before the first counted day (or any day, when nothing was ever counted) is **before**;
    else TODAY is **pending**; else it is a **gap**. So with `raw.first is None` and no row today, today is `before`
    and not `pending` — `Traffic.nothing_counted` carries that case, and "still counting" is said only once counting
    has begun."""
    by_day = {row.day: row for row in raw.day_rows}
    installs = dict(raw.installs)
    shown = _told_apart(raw)
    out = []
    for i in range(length):
        day = first_day + dt.timedelta(days=i)
        today = day == raw.today
        if day in by_day:
            row = by_day[day]
            humans = min(shown[day][0], row.arrivals) if day in shown else None
            out.append(Day(day, "counted", today, row.arrivals, row.views, row.presses, row.lost, row.top,
                           rate(row.presses, row.arrivals), installs[day] if day in installs else 0,
                           humans=humans, bots=None if humans is None else row.arrivals - humans))
            continue
        if raw.first is None or day < raw.first:
            state = "before"
        elif today:
            state = "pending"
        else:
            state = "gap"
        out.append(Day(day, state, today, None, None, None, None, None, None, None))
    return tuple(out)


#: How many machines Botlar names before the rest fold into one row.
BOTS_SHOWN = 10


def _told_apart(raw: Raw) -> dict[dt.date, tuple[int, int]]:
    """`(shown arrivals, shown views)` of each day whose people and machines CAN be told apart, by day.

    TWO KINDS OF DAY CANNOT, AND NEITHER IS A ZERO. The FIRST day the table holds a page shown is never one: the script
    began to report part-way through it, so every person who came before the release would read as a machine. And a day
    on which no browser showed a single page cannot tell a script that stopped reporting from a day only machines came:
    it says neither. A day after the first that a browser reported on is told apart."""
    if raw.split_first is None:
        return {}
    return {day: (arrivals, views) for day, arrivals, views in raw.shown_days if day > raw.split_first and views > 0}


def _split(raw: Raw, window: tuple[Day, ...]) -> Optional[Split]:
    """The window's arrivals over its days that are told apart (`Day.humans`), and its unseen pages over the same days."""
    shown = _told_apart(raw)
    days = [d for d in window if d.humans is not None]
    if not days:
        return None
    arrivals = sum(d.arrivals for d in days)
    humans = sum(d.humans for d in days)
    return Split(days=len(days), arrivals=arrivals, humans=humans, bots=arrivals - humans,
                 unseen=sum(max(d.views - shown[d.day][1], 0) for d in days),
                 share=half_up(Fraction(100 * humans, arrivals)) if arrivals else None)


def _human_sources(raw: Raw, window: tuple[Day, ...]) -> tuple[tuple[Optional[str], int], ...]:
    """The arrivals a browser showed (`traffic.KINDS`' `shown_arrival`) by where the visit came from, summed over the
    window's days that are told apart — `Split`'s own days, so the sources and `Split.humans` describe one set of days.
    A source outside `NAMED_SOURCES` was folded by the statement and arrives as `None`: one row for every such name.

    THE SUM IS NOT CLAMPED AND `Split.humans` IS: a day's humans are never more than its arrivals (`_walk`), and a source
    has no arrivals of its own to be held to here. The two agree on every day the counter saw the page it was told about,
    which is every day the product's own writers wrote (a shown page is a served page told twice, `traffic._count_shown`)."""
    apart = {d.day for d in window if d.humans is not None}
    sums: dict[Optional[str], int] = {}
    for day, source, n in raw.shown_sources:
        if day in apart:
            sums[source] = sums.get(source, 0) + n
    return tuple(sorted(sums.items(), key=lambda s: (s[0] is None, -s[1], s[0] or "")))


def _bot_rows(raw: Raw) -> tuple[BotRow, ...]:
    """The machines by pages, then by name in code-point order (`COLLATE "C"`, as the statement ranks them); past
    `BOTS_SHOWN` one row holds the rest."""
    ranked = sorted(raw.bots, key=lambda b: (-b[1], b[0]))
    rows = [BotRow(name, pages, 0) for name, pages in ranked[:BOTS_SHOWN]]
    rest = ranked[BOTS_SHOWN:]
    if rest:
        rows.append(BotRow(None, sum(pages for _, pages in rest), len(rest)))
    return tuple(rows)


def _span(days: tuple[Day, ...]) -> Span:
    counted = [d for d in days if d.state == "counted"]
    whole = [d for d in counted if not d.today]

    def total(of: list[Day], field: str) -> int:
        return sum(getattr(d, field) for d in of)

    return Span(
        days=len(days), counted=len(counted), missing=tuple(d.day for d in days if d.state == "gap"),
        before=sum(1 for d in days if d.state == "before"), lost=total(counted, "lost"),
        arrivals=total(counted, "arrivals") if counted else None, views=total(counted, "views") if counted else None,
        presses=total(counted, "presses") if counted else None, whole=len(whole),
        whole_arrivals=total(whole, "arrivals"), whole_presses=total(whole, "presses"),
        whole_window=all(d.state in ("counted", "pending") for d in days))


def _change(cur: Span, prev: Span, cur_whole: int, prev_whole: int) -> Optional[int]:
    """The percentage between the two windows' daily averages over whole days (`cur_whole` and `prev_whole` are the
    whole days' totals of the thing compared). The floor, `growth.PERCENT_FROM`, rests on those same totals: what is
    averaged is what must be enough, so today's partial count never lifts a window over it."""
    if not prev.whole_window or cur.whole == 0 or prev.whole == 0:
        return None
    if cur_whole < growth.PERCENT_FROM or prev_whole < growth.PERCENT_FROM:
        return None
    return percent_change(Fraction(cur_whole, cur.whole), Fraction(prev_whole, prev.whole))


def _channels(raw: Raw, window: tuple[Day, ...], cur: Span) -> tuple[tuple[Channel, ...], Optional[Channel]]:
    """The shown channels ranked by arrivals, views, then the name in code-point order, and the "other" row last;
    the assistant stands apart, outside the ranking and every share."""
    daily = {(name, day): n for name, day, n in raw.channel_days}
    total = cur.arrivals
    installs = dict(raw.channel_installs)

    def build(row: ChannelRow) -> Channel:
        line = tuple(None if d.state != "counted" else daily[(row.name, d.day)] if (row.name, d.day) in daily else 0
                     for d in window)
        days = [(n, d.day) for n, d in zip(line, window) if n]
        best = max(days) if days else None
        return Channel(source=row.name, folded=row.folded, arrivals=row.arrivals, views=row.views,
                       presses=row.presses, rate=rate(row.presses, row.arrivals),
                       share=row.arrivals / total if total else None, daily=line,
                       peak=(best[1], best[0]) if best else None,
                       installs=None if raw.installs_first is None else installs[row.name] if row.name in installs else 0)

    named = sorted((c for c in raw.channels if c.name is not None), key=lambda c: (-c.arrivals, -c.views, c.name))
    rest = [c for c in raw.channels if c.name is None]
    assistant = None if raw.assistant is None else Channel(
        source=traffic.ASSISTANT, folded=0, arrivals=raw.assistant, views=None, presses=None, rate=None, share=None,
        daily=(), peak=None)
    return tuple(build(c) for c in (*named, *rest)), assistant


def _pages(raw: Raw) -> tuple[PageRow, ...]:
    refs = {ref.slug: ref for ref in raw.posts or ()}
    rows = sorted(raw.paths, key=lambda p: (-p.arrivals, -p.views, p.path))
    return tuple(PageRow(p.path, *page_kind(p.path, refs, raw.topics), p.arrivals, p.views, p.presses,
                         rate(p.presses, p.arrivals), p.top) for p in rows)


def _shared(views: Mapping[str, int]) -> tuple[Language, ...]:
    """A language's views as rows: only languages with views, largest first (ties in the site's order), the shares adding
    to 100 (`kit.shares`)."""
    order = {code: i for i, code in enumerate(language.AVAILABLE)}
    codes = sorted((c for c in views if views[c] > 0), key=lambda c: (-views[c], order[c] if c in order else len(order), c))
    return tuple(Language(c, views[c], share) for c, share in zip(codes, kit.shares([views[c] for c in codes])))


def _languages(raw: Raw) -> tuple[Language, ...]:
    """Views by the address prefix, one row per language with views."""
    views: dict[str, int] = {}
    for p in raw.paths:
        code = language.split(p.path)[0]
        views[code] = (views[code] if code in views else 0) + p.views
    return _shared(views)


def _week(window: tuple[Day, ...]) -> Week:
    """Over the window's WHOLE counted days: today is out, a gap and a day before counting are out, and a counted quiet
    day is a measured zero."""
    whole = [d for d in window if d.state == "counted" and not d.today]
    days = []
    for isodow in range(1, 8):
        mine = [d for d in whole if d.day.isoweekday() == isodow]
        best = max(mine, key=lambda d: (d.arrivals, d.day)) if mine else None
        days.append(Weekday(isodow=isodow, average=half_up(Fraction(sum(d.arrivals for d in mine), len(mine))) if mine else None,
                            days=len(mine), peak=best.day if best and best.arrivals > 0 else None,
                            peak_arrivals=best.arrivals if best and best.arrivals > 0 else 0))
    median = statistics.median(d.arrivals for d in whole) if whole else None
    measured = [w.average for w in days if w.average is not None]
    busiest = tuple(w.isodow for w in days if measured and w.average == max(measured))
    chosen = [w for w in days if w.isodow in busiest]
    spikes = sorted((w.peak for w in chosen if w.days > 1 and w.peak is not None and w.peak_arrivals > 2 * median),
                    reverse=True)
    return Week(days=tuple(days), median=median, busiest=busiest, several=any(w.days > 1 for w in chosen),
                spikes=tuple(spikes), unmeasured=tuple(w.isodow for w in days if w.days == 0))


#: The keys the Blog yazıları table sorts by (a column each): the day it went out, arrivals, views, presses, the rate,
#: and the shares made. The default is the arrivals a post brought, most first.
SORT_KEYS: tuple[str, ...] = ("date", "a", "v", "p", "r", "sh")
SORT_DIRECTIONS: tuple[str, ...] = ("asc", "desc")
DEFAULT_SORT: tuple[str, str] = ("a", "desc")


def sort_of(key: str, direction: str) -> tuple[str, str]:
    """A sort asked for in an address, so a hand-typed one never fails: an unknown KEY reads the page's default sort; a
    known key with an unknown direction keeps the key and takes the direction every key opens with (`?sort=v&dir=bogus`
    is views, descending)."""
    if key not in SORT_KEYS:
        return DEFAULT_SORT
    return (key, direction) if direction in SORT_DIRECTIONS else (key, DEFAULT_SORT[1])


def _sort_value(row: PostRow, key: str) -> Optional[int | float]:
    if key == "date":
        return row.published.toordinal()
    if key == "sh":
        return sum(n for _, n in row.shares)
    return {"a": row.arrivals, "v": row.views, "p": row.presses, "r": row.rate}[key]


def _tie(row: PostRow) -> tuple[int, int, int, str]:
    """What orders posts the sort key does not: more arrivals, then more views, then the NEWER post, then the slug."""
    return -row.arrivals, -row.views, -row.published.toordinal(), row.slug


def sort_posts(rows: Iterable[PostRow], key: str, direction: str) -> tuple[PostRow, ...]:
    """`rows` by `key`. A rate that is not printed (`None`) goes LAST either way, and ties go to `_tie` whichever way the
    key runs (`sample-traffic.md`'s order: arrivals, views, then the newer post)."""
    key, direction = sort_of(key, direction)
    sign = -1 if direction == "desc" else 1
    rows = list(rows)
    printed = sorted((r for r in rows if _sort_value(r, key) is not None), key=lambda r: (sign * _sort_value(r, key), *_tie(r)))
    return (*printed, *sorted((r for r in rows if _sort_value(r, key) is None), key=_tie))


def top_press_posts(rows: Iterable[PostRow]) -> tuple[int, tuple[PostRow, ...]]:
    """The most presses any post's own pages saw and the posts that share it, in the default order; `(0, ())` when no
    post saw one."""
    rows = list(rows)
    best = max((r.presses for r in rows), default=0)
    return (best, sort_posts([r for r in rows if r.presses == best], *DEFAULT_SORT)) if best > 0 else (0, ())


def _series(ref: PostRef, raw: Raw, views: Mapping[tuple[str, dt.date], int]) -> tuple[Optional[int], ...]:
    """The post's views on each day from `max(published, first)` to today; a day nobody counted has no figure. A post out
    after today (in UTC) starts after the last day, so its range is empty: a row with no series, never an error."""
    if raw.first is None:
        return ()
    start = max(ref.published, raw.first)
    days = (start + dt.timedelta(days=i) for i in range((raw.today - start).days + 1))
    return tuple(views[(ref.slug, d)] if (ref.slug, d) in views else None for d in days)


def _posts(raw: Raw) -> tuple[PostRow, ...]:
    by_path: dict[str, PathRow] = {p.path: p for p in raw.paths}
    shared: dict[tuple[str, str], int] = {}
    for path, network, n in raw.shares:
        shared[(path, network)] = (shared[(path, network)] if (path, network) in shared else 0) + n
    series = {(slug, day): n for slug, day, n in raw.post_days}
    rows = []
    for ref in raw.posts or ():
        mine = [by_path[a] for a in ref.addresses if a in by_path]
        arrivals, views, presses = (sum(getattr(p, f) for p in mine) for f in ("arrivals", "views", "presses"))
        by_lang = {lang: by_path[a].views for a, lang in ref.addresses.items() if a in by_path}
        since = _series(ref, raw, series)
        rows.append(PostRow(
            slug=ref.slug, title=ref.title, title_lang=ref.title_lang, published=ref.published, arrivals=arrivals, views=views, presses=presses,
            rate=rate(presses, arrivals), top=raw.post_tops[ref.slug] if ref.slug in raw.post_tops else None,
            languages=_shared(by_lang),
            shares=tuple((network, sum(shared[(a, network)] for a in ref.addresses if (a, network) in shared))
                         for network in traffic.NETWORKS),
            since=since, life=sum(n for n in since if n is not None)))
    return sort_posts(rows, *DEFAULT_SORT)


def _conversion(window: tuple[Day, ...], cur: Span) -> Optional[Conversion]:
    if cur.presses is None:
        return None
    installs = sum(d.installs for d in window if d.state == "counted")
    return Conversion(presses=cur.presses, installs=installs,
                      per100=half_up(Fraction(100 * installs, cur.presses)) if cur.presses else None)


def page(raw: Raw) -> Traffic:
    """Everything the page prints from the window, derived. See the section's header."""
    window = _walk(raw, raw.today - dt.timedelta(days=raw.days - 1), raw.days)
    before = _walk(raw, raw.today - dt.timedelta(days=2 * raw.days - 1), raw.days)
    cur, prev = _span(window), _span(before)
    live = [d for d in window if d.state == "counted"]
    peak = max(live, key=lambda d: (d.arrivals, d.day)) if live else None
    prev_rate = rate(prev.presses, prev.arrivals) if prev.whole_window and prev.arrivals is not None else None
    channels, assistant = _channels(raw, window, cur)
    posts = _posts(raw) if raw.posts is not None else None
    return Traffic(
        days=raw.days, today=raw.today, first=raw.first, nothing_counted=raw.first is None, window=window,
        cur=cur, prev=prev,
        arrivals=Metric(cur.arrivals, _change(cur, prev, cur.whole_arrivals, prev.whole_arrivals), None),
        views=Metric(cur.views, None, None),
        presses=Metric(cur.presses, _change(cur, prev, cur.whole_presses, prev.whole_presses), None),
        rate=Metric(rate(cur.presses, cur.arrivals) if cur.arrivals is not None else None, None, prev_rate),
        per_visit=half_up(Fraction(10 * cur.views, cur.arrivals)) / 10 if cur.arrivals else None,
        average=half_up(Fraction(cur.whole_arrivals, cur.whole)) if cur.whole else None,
        peak=(peak.day, peak.arrivals) if peak else None, channels=channels, assistant=assistant,
        groups=tuple((g, half_up(Fraction(100 * raw.groups[g], cur.arrivals)) if cur.arrivals else None) for g in GROUPS),
        pages=_pages(raw), languages=_languages(raw), week=_week(window),
        titles={r.slug: r.title for r in raw.posts or ()}, title_langs={r.slug: r.title_lang for r in raw.posts or ()},
        posts=posts, top_press=top_press_posts(posts or ()), conversion=_conversion(window, cur), topics=raw.topics,
        split=_split(raw, window), bot_rows=_bot_rows(raw), bots_first=raw.bots_first,
        installs_first=raw.installs_first, human_sources=_human_sources(raw, window))
