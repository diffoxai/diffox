"""A hand-built `traffic_page.Raw` for the pure tests of `traffic_page.page`: a clean, fully counted window to which a
test moves ONE thing.

THE WINDOW. `raw(days)` ends on `TODAY`; each day of the current window has `CURRENT` (arrivals, views, presses) and
each day of the window before it `PREVIOUS`, every one of them a counted day with a `DayRow`. A `gaps` day (days back)
has no row, `before=k` makes counting begin `k` days into the current window (so the previous window is wholly before
counting), `lost` gives a counted day lost increments, `pending_today` leaves today's row out as it is just after UTC
midnight, before a flush has run.

THE FIXTURE HOLDS ITSELF to the one rule that links its fields: the channels' arrivals, views and presses add up to the
current window's day rows (`_rebalance` asserts it on every build).

The channels, their daily lines and the paths are DERIVED from the day rows by `_rebalance`, so a helper that moves a
day's figures moves them all; they are a ranked split of the totals, not a story.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Optional

from diffox.service import language, traffic, traffic_page

TODAY = dt.date(2026, 11, 2)
CURRENT = (100, 200, 2)                  # a day of the current window: arrivals, views, presses
PREVIOUS = (80, 160, 1)                  # a day of the window before it
POSTS = 6
POST_ADDRESS = (2, 3, 0)                 # arrivals, views, presses on EACH of a post's six addresses
THIN_ADDRESS = (1, 1, 0)                 # the same for a post under `growth.PERCENT_FROM` arrivals in all
POST_DAY_VIEWS = 5                       # a post's views on each counted day since it went out


def _spread(total: int, n: int) -> list[int]:
    """`total` split over `n` channels, largest first, summing to `total` exactly (never ranked the wrong way round:
    the split is monotone, so a tie between two channels is a tie in every figure and the name settles it)."""
    weights = [n - i for i in range(n)]
    parts = [total * w // sum(weights) for w in weights]
    for i in range(total - sum(parts)):
        parts[i] += 1
    return parts


def _name(i: int) -> str:
    return f"site{i:02d}.example"


def _rebalance(r: traffic_page.Raw, *, extra: int = 3) -> traffic_page.Raw:
    """The channels, the channel lines, the paths and each day's top, re-derived from `r.day_rows`.

    `SOURCES_SHOWN + extra` channels exist wherever the totals reach them (a channel with nothing to show is no
    channel); the first `SOURCES_SHOWN` are shown and the rest are one "other" row."""
    n = traffic_page.SOURCES_SHOWN + extra
    start = r.today - dt.timedelta(days=r.days - 1)
    current = [d for d in r.day_rows if d.day >= start]
    per_day = {d.day: _spread(d.arrivals, n) for d in current}
    views, presses = (_spread(sum(getattr(d, k) for d in current), n) for k in ("views", "presses"))
    arrivals = [sum(per_day[d][i] for d in per_day) for i in range(n)]
    exists = [i for i in range(n) if arrivals[i] + views[i] + presses[i] > 0]
    shown, tail = exists[:traffic_page.SOURCES_SHOWN], exists[traffic_page.SOURCES_SHOWN:]
    channels = [traffic_page.ChannelRow(name=_name(i), folded=0, arrivals=arrivals[i], views=views[i],
                                        presses=presses[i]) for i in shown]
    if tail:
        channels.append(traffic_page.ChannelRow(name=None, folded=len(tail), arrivals=sum(arrivals[i] for i in tail),
                                                views=sum(views[i] for i in tail),
                                                presses=sum(presses[i] for i in tail)))
    channel_days = [(_name(i) if i is not None else None, day,
                     per_day[day][i] if i is not None else sum(per_day[day][j] for j in tail))
                    for day in sorted(per_day) for i in (*shown, None)]
    lead = _name(exists[0]) if exists else None
    day_rows = tuple(dataclasses.replace(d, top=lead if d.arrivals > 0 else None) for d in r.day_rows)
    totals = [sum(getattr(d, k) for d in current) for k in ("arrivals", "views", "presses")]
    paths = (traffic_page.PathRow(path="/", arrivals=totals[0], views=totals[1], presses=totals[2], top=lead),) \
        if any(totals) else ()
    others = tuple(p for p in r.paths if p.path != "/")                 # a post's addresses are not the totals'
    out = dataclasses.replace(r, day_rows=day_rows, channels=tuple(channels), channel_days=tuple(channel_days),
                              paths=paths + others)
    assert sum(c.arrivals for c in out.channels) == totals[0], "the channels add up to the days' arrivals"
    assert sum(c.views for c in out.channels) == totals[1] and sum(c.presses for c in out.channels) == totals[2]
    return out


def _posts() -> tuple[traffic_page.PostRef, ...]:
    return tuple(
        traffic_page.PostRef(slug=f"post-{i}", title=f"Post {i}", published=TODAY - dt.timedelta(days=10 * (i + 1)),
                             addresses={language.address(f"/blog/post-{i}", code): code
                                        for code in language.AVAILABLE})
        for i in range(POSTS))


def _with_overflow(r: traffic_page.Raw, n: int) -> traffic_page.Raw:
    """`n` more arrivals on the oldest day of the current window, all under the counter's own fold: they are in the
    day's figures, in the "other" row (made if there was none, with no name folded into it) and in its daily line."""
    start = r.today - dt.timedelta(days=r.days - 1)
    day = min(d.day for d in r.day_rows if d.day >= start)
    rest = [c for c in r.channels if c.name is None]
    row = traffic_page.ChannelRow(name=None, folded=rest[0].folded if rest else 0,
                                  arrivals=(rest[0].arrivals if rest else 0) + n,
                                  views=rest[0].views if rest else 0, presses=rest[0].presses if rest else 0)
    return dataclasses.replace(
        r,
        day_rows=tuple(dataclasses.replace(d, arrivals=d.arrivals + n) if d.day == day else d for d in r.day_rows),
        channels=(*(c for c in r.channels if c.name is not None), row),
        channel_days=tuple((name, d, v + n if name is None and d == day else v) for name, d, v in r.channel_days),
        paths=tuple(dataclasses.replace(p, arrivals=p.arrivals + n) if p.path == "/" else p for p in r.paths))


def _with_posts(r: traffic_page.Raw, *, thin_post: Optional[str], post_figures: dict, post_presses: dict,
                post_shares: dict, post_published: dict, no_traffic: tuple[str, ...],
                extra_paths: tuple, post_titles: Optional[dict] = None) -> traffic_page.Raw:
    """The posts' share of the window: one `PathRow` per address (`POST_ADDRESS`, or `THIN_ADDRESS` for `thin_post`),
    the channel that brought most as each post's top, and a series of `POST_DAY_VIEWS` on every counted day from
    `max(published, first)` to today. The post rows are IN ADDITION to the home page's totals (a hand-built stand-in:
    the statement's own rows add up to them). A post in `no_traffic` has no address row and no top, and its series is
    zeros (the statement reads a counted day nobody opened it on as a measured zero); a window with no counted day gives
    no post an address row, and neither does a post dated after today.

    `post_figures={slug: (arrivals, views)}` and `post_presses={slug: n}` are ADDED to the post's English address;
    `post_shares={slug: {lang: (x, linkedin)}}` are the shares made on that language's address; `post_published`
    moves a post's day; `post_titles={slug: title}` renames a post (any text a title could be); `extra_paths=((path, arrivals, views, presses), ...)` are further rows, whatever they name."""
    titles = post_titles or {}
    posts = tuple(dataclasses.replace(p, published=post_published[p.slug] if p.slug in post_published else p.published,
                                      title=titles[p.slug] if p.slug in titles else p.title) for p in r.posts)
    start = r.today - dt.timedelta(days=r.days - 1)
    counted = sorted(d.day for d in r.day_rows)
    live = any(day >= start for day in counted)
    lead = r.channels[0].name if r.channels else None
    paths, shares, days, tops = list(r.paths), [], [], dict(r.post_tops)
    for ref in posts:
        since = max(ref.published, r.first) if r.first is not None else None
        quiet = ref.slug in no_traffic
        days += [(ref.slug, day, 0 if quiet else POST_DAY_VIEWS) for day in counted if day >= since]
        if not live or quiet or ref.published > r.today:      # a post not out yet has no address anyone opened
            continue
        for address, lang in ref.addresses.items():
            a, v, p = THIN_ADDRESS if ref.slug == thin_post else POST_ADDRESS
            if lang == "en":
                more = post_figures[ref.slug] if ref.slug in post_figures else (0, 0)
                a, v = a + more[0], v + more[1]
                p += post_presses[ref.slug] if ref.slug in post_presses else 0
            paths.append(traffic_page.PathRow(path=address, arrivals=a, views=v, presses=p, top=lead))
            made = post_shares[ref.slug][lang] if ref.slug in post_shares and lang in post_shares[ref.slug] else ()
            shares += [(address, network, n) for network, n in zip(traffic.NETWORKS, made) if n]
        tops[ref.slug] = lead
    paths += [traffic_page.PathRow(path=path, arrivals=a, views=v, presses=p, top=None)
              for path, a, v, p in extra_paths]
    return dataclasses.replace(r, posts=posts, paths=tuple(paths), shares=tuple(shares), post_tops=tops,
                               post_days=tuple(days))


def _language_paths(views: tuple[int, ...]) -> tuple[traffic_page.PathRow, ...]:
    """One page per language, in the site's order, the `i`th with `views[i]` views."""
    assert len(views) <= len(language.AVAILABLE)
    return tuple(traffic_page.PathRow(path=language.address("/", code), arrivals=0, views=v, presses=0, top=None)
                 for code, v in zip(language.AVAILABLE, views))


def raw(days: int = 30, *, gaps: tuple[int, ...] = (), before: int = 0, lost: Optional[dict[int, int]] = None,
        pending_today: bool = False, extra_channels: int = 3, assistant: Optional[int] = None,
        installs: tuple[tuple[int, int], ...] = (), overflow: int = 0, quiet_back: tuple[int, ...] = (),
        spike_back: Optional[tuple[int, int]] = None, language_views: Optional[tuple[int, ...]] = None,
        first_back: Optional[int] = None, presses: Optional[int] = None, thin_post: Optional[str] = None,
        post_figures: Optional[dict] = None, post_presses: Optional[dict] = None, post_shares: Optional[dict] = None,
        post_published: Optional[dict] = None, no_traffic: tuple[str, ...] = (), extra_paths: tuple = (),
        channel_name: Optional[str] = None, post_titles: Optional[dict] = None, **moved) -> traffic_page.Raw:
    """A clean, fully counted window of `days` ending `TODAY`, with `SOURCES_SHOWN + extra_channels` channels and six
    posts; any other keyword replaces that `Raw` field wholesale.

    `overflow=n` adds `n` arrivals under the counter's own fold; `quiet_back` makes those days counted with nothing on
    them (a measured zero, where a `gaps` day has no row); `spike_back=(back, n)` sets that day's arrivals;
    `language_views=(a, b, ...)` replaces the paths with one page per language holding that many views;
    `first_back=k` makes counting begin `k` days ago; `presses=n` sets every counted day's presses; `channel_name=x`
    calls the leading channel `x` wherever a name is stored (it may be anything a visitor could send); the post options
    are `_with_posts`'s."""
    lost = lost or {}
    assert not (set(quiet_back) & set(gaps)), "a day is quiet or missing, not both"
    start_back = 2 * days - 1                                    # the earliest day generated: the previous window's
    assert not (before and first_back is not None), "counting began once"
    first = TODAY - dt.timedelta(days=days - 1 - before) if before else TODAY - dt.timedelta(days=start_back)
    if first_back is not None:
        first = TODAY - dt.timedelta(days=first_back)
    assert (TODAY - first).days not in gaps, "the first counted day is not a gap: it is where counting began"
    rows = []
    for back in range(start_back, -1, -1):
        day = TODAY - dt.timedelta(days=back)
        if back in gaps or day < first or (pending_today and back == 0):
            continue
        a, v, p = CURRENT if back < days else PREVIOUS
        if back in quiet_back:
            a, v, p = 0, 0, 0
        if spike_back is not None and back == spike_back[0]:
            a = spike_back[1]
        if presses is not None:
            p = presses
        rows.append(traffic_page.DayRow(day=day, top=None, arrivals=a, views=v, presses=p,
                                        lost=lost[back] if back in lost else 0))
    posts = _posts()
    base = traffic_page.Raw(
        today=TODAY, days=days, first=first, day_rows=tuple(rows), channels=(), assistant=assistant,
        groups=dict.fromkeys(traffic_page.GROUPS, 0), channel_days=(), paths=(), shares=(),
        post_tops={ref.slug: None for ref in posts}, post_days=(), installs=(), posts=posts)
    counted = {d.day for d in rows}
    base = dataclasses.replace(base, installs=tuple(
        (TODAY - dt.timedelta(days=back), n) for back, n in installs if TODAY - dt.timedelta(days=back) in counted))
    assert len(base.installs) == len(installs), "an install belongs on a counted day"
    out = _rebalance(base, extra=extra_channels)
    out = _with_posts(out, thin_post=thin_post, post_figures=post_figures or {}, post_presses=post_presses or {},
                      post_shares=post_shares or {}, post_published=post_published or {}, no_traffic=no_traffic,
                      extra_paths=extra_paths, post_titles=post_titles)
    if overflow:
        out = _with_overflow(out, overflow)
    if language_views is not None:
        out = dataclasses.replace(out, paths=_language_paths(language_views))
    if channel_name is not None:
        out = _renamed(out, _name(0), channel_name)
    return dataclasses.replace(out, **moved)


def _renamed(r: traffic_page.Raw, old: str, new: str) -> traffic_page.Raw:
    """`r` with the channel `old` called `new` everywhere a name is stored: its row, its daily figures, the days it led, the
    pages it led and the posts it led."""
    def name(x):
        return new if x == old else x
    return dataclasses.replace(
        r,
        channels=tuple(dataclasses.replace(c, name=name(c.name)) for c in r.channels),
        channel_days=tuple((name(n), d, v) for n, d, v in r.channel_days),
        day_rows=tuple(dataclasses.replace(d, top=name(d.top)) for d in r.day_rows),
        paths=tuple(dataclasses.replace(p, top=name(p.top)) for p in r.paths),
        post_tops={slug: name(top) for slug, top in r.post_tops.items()})


def moved_day(r: traffic_page.Raw, back: int, **fields) -> traffic_page.Raw:
    """`r` with the figures of the day `back` days ago replaced (its channels follow)."""
    day = r.today - dt.timedelta(days=back)
    assert any(d.day == day for d in r.day_rows), "the day moved is a counted day"
    return _rebalance(dataclasses.replace(r, day_rows=tuple(
        dataclasses.replace(d, **fields) if d.day == day else d for d in r.day_rows)))


def _window(r: traffic_page.Raw, which: str):
    assert which in ("current", "previous"), which
    start = r.today - dt.timedelta(days=r.days - 1)
    return lambda d: (d.day >= start) == (which == "current")


def _every_day(r: traffic_page.Raw, which: str, **fields) -> traffic_page.Raw:
    inside = _window(r, which)
    return _rebalance(dataclasses.replace(r, day_rows=tuple(
        dataclasses.replace(d, **fields) if inside(d) else d for d in r.day_rows)))


def arrivals_in(r: traffic_page.Raw, which: str, n: int) -> traffic_page.Raw:
    """Every counted day of the `"current"` or `"previous"` window set to `n` arrivals."""
    return _every_day(r, which, arrivals=n)


def presses_in(r: traffic_page.Raw, which: str, n: int) -> traffic_page.Raw:
    """Every counted day of the `"current"` or `"previous"` window set to `n` presses."""
    return _every_day(r, which, presses=n)
