"""There is one "today", and it is the UTC day (premium panels S4, final review M5).

Müşteriler's head line (`panel._reviews_today`) and Ayarlar' "accepted today" counted `date_trunc('day', now())`, the day of
the database SESSION'S TimeZone, while the first said "the calendar day (UTC)" and Teslimatlar bounds the UTC day explicitly.
Nothing in `db.py` sets a zone, so the two agreed only while the cluster ran on UTC. The day (and the week) is now
`records.UTC_DAY_START` / `UTC_WEEK_START`, and the daily cap's own counters read the same fragments, so the figure the page
prints beside the ceiling is the count the ceiling refuses by.

EVERY CASE SETS A SESSION ZONE THE UTC DAY IS NOT, AND PLANTS A ROW ON EACH SIDE OF UTC MIDNIGHT. A row one second after UTC
midnight is in today's UTC day and, in a zone a few hours ahead of UTC, in yesterday's local day; a row one second before is
the reverse. At any hour of the day one of the four (zone, side) cases tells a UTC day from the session's, whichever it is, so
the file is red on the old code whenever it runs and green on the new one.
"""
from __future__ import annotations

import datetime as dt
import re

import pytest

from diffox.service import panel, records
from tests.service.test_the_fleet_inbox_and_the_installation_page_act import _auth
from tests.service.test_the_fleet_inbox_and_the_installation_page_act import _client as _panel_client

pytestmark = pytest.mark.usefixtures("_database_gate")

_IID = 9_312_001
#: A zone 14 hours ahead of UTC and one 12 behind it: between them the session's day starts at a different instant from UTC's
#: at every hour of the day.
ZONES = ("Pacific/Kiritimati", "Etc/GMT+12")
#: Where a planted row sits against UTC midnight, a second either side of it.
SIDES = {"after": dt.timedelta(seconds=1), "before": dt.timedelta(seconds=-1)}
CASES = [(zone, side) for zone in ZONES for side in SIDES]


def _utc_midnight(db) -> dt.datetime:
    """Today's UTC midnight on the database's own clock (`now()`, fixed for the transaction), derived in Python from the UTC
    date the clock reads: not through the SQL the code under test builds."""
    stamp = db.execute("SELECT now() AT TIME ZONE 'UTC'").fetchone()[0]
    return dt.datetime.combine(stamp.date(), dt.time(), dt.timezone.utc)


def _session_in(db, zone: str) -> None:
    db.execute("SELECT set_config('TimeZone', %s, true)", (zone,))
    assert db.execute("SHOW TimeZone").fetchone()[0] == zone, "fixture: the session is not in the zone asked for"


def _plant_review(db, iid: int, tag: str, at: dt.datetime) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " charged_usd, price_version, created_at) VALUES (%s, %s, 'acme/api', 7, %s, '{}'::jsonb, 0.04, 90, true, "
               " 0.30, '2026-09c/normal', %s)", (f"r-{tag}", iid, f"sha-{tag}", at))


def _counts(side: str) -> int:
    """How many of a row planted `side` of UTC midnight the UTC day holds."""
    return 1 if side == "after" else 0


def test_the_zones_are_not_utc_and_the_two_sides_are_not_one_day(db):
    """The fixture's own control: a UTC session and the two foreign ones draw three different starts of 'a day'."""
    starts = {}
    for zone in ("UTC", *ZONES):
        _session_in(db, zone)
        starts[zone] = db.execute("SELECT date_trunc('day', now())").fetchone()[0]
    assert len(set(starts.values())) == 3, starts
    assert (_utc_midnight(db) + SIDES["after"]) - (_utc_midnight(db) + SIDES["before"]) == dt.timedelta(seconds=2)


@pytest.mark.parametrize("zone, side", CASES)
def test_the_overview_head_line_counts_the_utc_day(db, zone, side):
    """Müşteriler's "Bugün" line is a count over every account, so the test reads a DELTA: what its rows add to it."""
    _install_row(db)
    before = panel._reviews_today(db)[0]
    _session_in(db, zone)
    _plant_review(db, _IID, side, _utc_midnight(db) + SIDES[side])
    assert panel._reviews_today(db)[0] - before == _counts(side), (zone, side)


@pytest.mark.parametrize("zone, side", CASES)
def test_ayarlar_accepted_today_counts_the_utc_day(db, zone, side):
    _install_row(db)
    _session_in(db, zone)
    _plant_review(db, _IID, side, _utc_midnight(db) + SIDES[side])
    html = _panel_client(db).get(f"/admin/i/{_IID}?tab=settings", headers=_auth()).text
    said = re.search(r"(\d+|No) deliver(?:y|ies) w(?:as|ere) accepted today", html)
    assert said is not None, "positive control: the tab says how many it accepted"
    assert int(said.group(1)) == _counts(side), (zone, side, said.group(0))


@pytest.mark.parametrize("zone, side", CASES)
def test_the_worker_s_window_counts_the_utc_day_and_week(db, zone, side):
    """`records.runs_in_window`, the figure Ayarlar prints as "spent" beside "accepted", is the worker gate's own counter."""
    _install_row(db)
    _session_in(db, zone)
    midnight = _utc_midnight(db)
    week = midnight - dt.timedelta(days=midnight.weekday())                    # Monday 00:00 UTC, by Python's calendar
    for tag, at in (("day", midnight + SIDES[side]), ("week", week + SIDES[side])):
        db.execute("INSERT INTO engine_runs (review_id, installation_id, at) VALUES (%s, %s, %s)", (f"e-{tag}", _IID, at))
    today, this_week = records.runs_in_window(db, _IID)
    in_day = [at for at in (midnight + SIDES[side], week + SIDES[side]) if at >= midnight]
    in_week = [at for at in (midnight + SIDES[side], week + SIDES[side]) if at >= week]
    assert (today, this_week) == (len(in_day), len(in_week)), (zone, side, today, this_week)


def _install_row(db) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'todayco', 'allowed')",
               (_IID,))
