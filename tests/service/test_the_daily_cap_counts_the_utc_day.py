"""The daily cap refuses by the UTC day (premium panels S4, final review M5; the page-side half is `test_there_is_one_today.py`).

The front door's gate counts the day's `reviews` rows (`webhook`, step 5) and Ayarlar prints that same count beside the
ceiling ("accepted today"), so both read `records.UTC_DAY_START`. WITH A CAP OF ONE a delivery is capped exactly when the UTC day
already holds a review, whatever zone the database session is in: a row a second either side of UTC midnight, in a zone ahead
of UTC and in one behind it, so that at every hour of the day one of the four cases tells a UTC day from the session's.

THE HANDLER COMMITS, so this lives in a file of its own on its own id block (9_313_xxx), with `test_webhook.py`'s fixture that
removes what a test of it committed, by key, and counts every table again.
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import states
from tests.service.test_webhook import _forget_what_the_test_committed  # noqa: F401 - an autouse fixture, used by name
from tests.service.test_webhook import _client, _delivery_row, _install, _post, _pr, _reviews, _settings

pytestmark = pytest.mark.usefixtures("_database_gate")

ZONES = ("Pacific/Kiritimati", "Etc/GMT+12")
SIDES = {"after": dt.timedelta(seconds=1), "before": dt.timedelta(seconds=-1)}
CASES = [(zone, side, 9_313_001 + n) for n, (zone, side) in enumerate((z, s) for z in ZONES for s in SIDES)]


@pytest.mark.parametrize("zone, side, iid", CASES)
def test_the_daily_cap_refuses_by_the_utc_day(db, zone, side, iid):
    _install(db, iid, "allowed")
    stamp = db.execute("SELECT now() AT TIME ZONE 'UTC'").fetchone()[0]
    at = dt.datetime.combine(stamp.date(), dt.time(), dt.timezone.utc) + SIDES[side]
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " charged_usd, price_version, created_at) VALUES (%s, %s, 'acme/api', 7, %s, '{}'::jsonb, 0.04, 90, true, "
               " 0.30, '2026-09c/normal', %s)", (f"r-cap-{iid}", iid, f"sha-cap-{iid}", at))
    # THE SESSION'S ZONE, NOT THE TRANSACTION'S: the handler's first step commits, and a `SET LOCAL` would end with it, leaving
    # the gate to count in UTC and the case to prove nothing. Put back in the `finally`, because a committed `SET` outlives
    # the rollback and would be the next test's zone.
    db.execute("SELECT set_config('TimeZone', %s, false)", (zone,))
    try:
        assert db.execute("SHOW TimeZone").fetchone()[0] == zone, "fixture: the session is not in the zone asked for"
        # THE DELIVERY'S ID IS OURS: `test_webhook`'s counter is a second copy of the module here, and would hand out the ids
        # its own tests already committed.
        delivery, response = _post(_client(db, settings=_settings(daily_review_cap=1)),
                                   _pr(iid, action="opened", sha=f"cafe{iid}"), delivery=f"cap-{iid}")
        assert db.execute("SHOW TimeZone").fetchone()[0] == zone, "control: the zone survived the handler's commit"
    finally:
        # COMMITTED, because a `RESET` inside a transaction that `db` then rolls back is rolled back with it, and the handler's
        # commit had made the `SET` itself last: the next file would read its timestamps in this one's zone.
        db.execute("RESET TimeZone")
        db.commit()
    assert response.status_code == 202
    in_the_utc_day = side == "after"
    row = _delivery_row(db, delivery)
    assert (row["state"] == states.STATE_CAPPED) == in_the_utc_day, (zone, side, row["state"])
    assert _reviews(db, iid) == 1 + (not in_the_utc_day), "positive control: a delivery under the cap queued its review"
