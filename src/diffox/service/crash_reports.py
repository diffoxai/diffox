"""WHAT BROKE IN THE NEW CONSOLE, AS THE CONSOLE SAID IT: a screen that breaks tells us.

The new console's first crash reached us as a screenshot of its crash card, from the one person who opened it with a real
account. A screen that breaks now sends what its card shows (`POST /api/v1/console-errors`, `api_crash_reports`) and the
operator's overview lists it (`admin_overview`, `/admin/console-errors`).

WHAT IS KEPT, AND WHAT IS NOT (the line for what the console sends: no person in it): the place it broke in (a
whole page or a screen inside the frame), the console's ROUTE PATTERN and never the address (`/a/:id/reviews/:review`, not
which review), the error's name and its message — cut at `MESSAGE_MOST`, a run of `SECRET_RUN` or more word characters
written as `…` in case a token rode in it, and each number as `#` — the account the reader named, only if they read it,
and the console's build.
No login, no address, no identifier of the sign-in.

ONE ROW A KIND OF BREAK, counted (`times`, `first_at`, `last_at`): a screen that breaks on every visit is one row. At most
`KINDS_A_DAY` new kinds a day are taken, and `KINDS_A_DAY_AN_ACCOUNT` of them from one account, so nobody signed in can
fill the table; a kind already there is always counted.
Kept `KEPT_DAYS` from its last report.
"""
from __future__ import annotations

import re
from typing import Any, NamedTuple, Optional

PLACES = ("page", "screen")
SCREEN_MOST, NAME_MOST, MESSAGE_MOST, BUILD_MOST = 120, 60, 300, 40
#: A run of word characters this long is written as `…`: what a token looks like, and no word of an error message.
SECRET_RUN = 24
KINDS_A_DAY = 500
#: And at most this many of them from one account (or from reports that named none), so one screen breaking in a loop
#: with a changing message cannot spend the day's room for everybody else's.
KINDS_A_DAY_AN_ACCOUNT = 50
KEPT_DAYS = 90
#: A ROUTE PATTERN AND NOT AN ADDRESS: each part a lower-case word or a `:name`, so no id — a number, a commit, a review's
#: — can be kept. The console writes the pattern (`screenOf`); this refuses one that carries a value it should have named.
_SCREEN = re.compile(r"^/(?:(?::[a-z]+|[a-z][a-z-]*)(?:/(?::[a-z]+|[a-z][a-z-]*))*)?$")
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_$]*$")
_BUILD = re.compile(r"^[0-9a-f]{7,40}$")
#: Base64's `/`, `+` and `=` too: a key of that alphabet is cut by none of them.
_SECRET = re.compile(r"[A-Za-z0-9_\-/+=]{%d,}" % SECRET_RUN)
_SPACE = re.compile(r"[\s\x00-\x1f\x7f]+")
_DIGITS = re.compile(r"\d+")


class Report(NamedTuple):
    """One break, as the console said it and as it is kept."""
    place: str
    screen: str
    name: str
    message: str
    build: Optional[str]


def report_of(body: Any) -> Report:
    """`body` (the request's JSON) as a `Report`, or `ValueError` naming the first field that is not one: `place`,
    `screen` (a route pattern, at most `SCREEN_MOST`), `name` (an error class's name), `message` (a string, kept cut and
    cleaned: `said`), `build` (a commit id, or absent)."""
    if not isinstance(body, dict):
        raise ValueError("body")
    place, screen, name, message, build = (body.get(key) for key in ("place", "screen", "name", "message", "build"))
    if place not in PLACES:
        raise ValueError("place")
    if not isinstance(screen, str) or len(screen) > SCREEN_MOST or not _SCREEN.fullmatch(screen):
        raise ValueError("screen")
    if not isinstance(name, str) or len(name) > NAME_MOST or not _NAME.fullmatch(name):
        raise ValueError("name")
    if not isinstance(message, str):
        raise ValueError("message")
    if build is not None and (not isinstance(build, str) or not _BUILD.fullmatch(build)):
        raise ValueError("build")
    return Report(place, screen, name, said(message), build)


def said(message: str) -> str:
    """A message as it is kept: each run of spaces and control characters as one space, a token-long run as `…`, each run of
    digits as `#` — so "at index 17" and "at index 18" are one kind of break, counted, and not two — at most
    `MESSAGE_MOST`."""
    text = _DIGITS.sub("#", _SECRET.sub("…", _SPACE.sub(" ", message))).strip()
    return text if len(text) <= MESSAGE_MOST else text[:MESSAGE_MOST - 1] + "…"


def record(conn: Any, report: Report, installation_id: Optional[int]) -> bool:
    """Count one break: a new row for a kind not seen, `times` and `last_at` for one that is. Answers whether it was
    kept: `False` for a new kind past the day's `KINDS_A_DAY`. Forgets what was last seen `KEPT_DAYS` ago first."""
    conn.execute("DELETE FROM console_errors WHERE last_at < now() - make_interval(days => %s)", (KEPT_DAYS,))
    args = {"iid": installation_id, "place": report.place, "screen": report.screen, "name": report.name,
            "message": report.message, "build": report.build}
    counted = conn.execute(
        "UPDATE console_errors SET times = times + 1, last_at = now() "
        "WHERE coalesce(installation_id, 0) = coalesce(%(iid)s::bigint, 0) AND place = %(place)s AND screen = %(screen)s "
        "AND name = %(name)s AND message = %(message)s AND coalesce(build, '') = coalesce(%(build)s, '')", args).rowcount
    if counted:
        return True
    new_today, new_here = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE coalesce(installation_id, 0) = coalesce(%(iid)s::bigint, 0)) "
        "FROM console_errors WHERE first_at >= now() - interval '1 day'", args).fetchone()
    if new_today >= KINDS_A_DAY or new_here >= KINDS_A_DAY_AN_ACCOUNT:
        return False
    conn.execute(
        "INSERT INTO console_errors (installation_id, place, screen, name, message, build) "
        "VALUES (%(iid)s, %(place)s, %(screen)s, %(name)s, %(message)s, %(build)s) "
        "ON CONFLICT ((coalesce(installation_id, 0)), place, screen, name, message, (coalesce(build, ''))) "
        "DO UPDATE SET times = console_errors.times + 1, last_at = now()", args)
    return True


class Row(NamedTuple):
    """One kind of break as the operator's page lists it, with the account's login where it named one."""
    first_at: Any
    last_at: Any
    times: int
    installation_id: Optional[int]
    login: Optional[str]
    place: str
    screen: str
    name: str
    message: str
    build: Optional[str]


def recent(conn: Any, *, most: int = 100) -> list:
    """The kinds of break last seen most recently, at most `most`, and none last seen more than `KEPT_DAYS` ago: what is
    forgotten is forgotten on the page too, whether or not a report has come since to delete it (`record`)."""
    return [Row(*row) for row in conn.execute(
        "SELECT e.first_at, e.last_at, e.times, e.installation_id, i.account_login, e.place, e.screen, e.name, e.message, "
        "e.build FROM console_errors e LEFT JOIN installations i ON i.installation_id = e.installation_id "
        "WHERE e.last_at >= now() - make_interval(days => %s) "
        "ORDER BY e.last_at DESC, e.seq DESC LIMIT %s", (KEPT_DAYS, most)).fetchall()]


def lately(conn: Any, *, hours: int = 24) -> tuple:
    """`(kinds, reports)` seen over the last `hours`: how many kinds of break were seen, and how many reports of them
    (a kind seen in the window counts all its reports, which is what the overview's card says: "since it first broke")."""
    kinds, reports = conn.execute(
        "SELECT count(*), coalesce(sum(times), 0) FROM console_errors WHERE last_at >= now() - make_interval(hours => %s)",
        (hours,)).fetchone()
    return int(kinds), int(reports)
