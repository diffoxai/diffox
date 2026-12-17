"""The capped notice's once-a-day id rolls at UTC midnight, whatever the session's zone (premium panels S5, Task 1).

`records.queue_capped_notice` built its id from `to_char(now(), …)`, the DATABASE SESSION'S day, while the cap it explains
counts the UTC day (`records.UTC_DAY_START`, S4's final review M5). On a UTC cluster the two agree; this file sets a zone the
UTC day is not, in `test_there_is_one_today.py`'s shape: one of the two zones is on a different calendar date from UTC at
every hour of the day, so the file is red on the old code whenever it runs."""
from __future__ import annotations

import pytest

from diffox.service import records, states

pytestmark = pytest.mark.usefixtures("_database_gate")

_IID = 9_312_077
ZONES = ("Pacific/Kiritimati", "Etc/GMT+12")


def _notice(db, zone: str, pr: int) -> str:
    db.execute("SELECT set_config('TimeZone', %s, true)", (zone,))
    assert db.execute("SHOW TimeZone").fetchone()[0] == zone, "fixture: the session is not in the zone asked for"
    assert records.queue_capped_notice(db, _IID, event="pull_request", body=b"{}", state=states.STATE_PENDING,
                                       action="synchronize", kind="review", repo="acme/api", pr=pr) is True
    return db.execute("SELECT delivery_id FROM webhook_deliveries WHERE delivery_id LIKE %s",
                      (f"capped:{_IID}:acme/api:{pr}:%",)).fetchone()[0]


def _install(db) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'cappedco', 'allowed')",
               (_IID,))


def test_the_zones_put_the_session_s_date_off_utc_s_at_every_hour(db):
    # FLOOR: the parametrization has both zones, and between them the session's date is not UTC's at any hour.
    assert len(ZONES) == 2
    utc = db.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0]
    dates = set()
    for zone in ZONES:
        db.execute("SELECT set_config('TimeZone', %s, true)", (zone,))
        dates.add(db.execute("SELECT now()::date").fetchone()[0])
    assert dates != {utc}, (dates, utc)


@pytest.mark.parametrize("zone", ZONES)
def test_the_id_carries_the_utc_date(db, zone):
    _install(db)
    utc = db.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0].isoformat()
    delivery_id = _notice(db, zone, 11)
    assert delivery_id.startswith(f"capped:{_IID}:acme/api:11:") and delivery_id.endswith(utc), (zone, delivery_id, utc)


def test_a_utc_session_writes_the_same_id(db):
    # CONTROL: in a UTC session the id is the UTC date, so the two zones above are asserted against what UTC gives.
    _install(db)
    utc = db.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0].isoformat()
    assert _notice(db, "UTC", 12).endswith(utc)
