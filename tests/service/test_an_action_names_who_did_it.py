"""Every state change a person makes leaves one row saying who, when, and to what.

The eight routes a person uses to change an installation each computed the caller to
AUTHORISE the request and then threw it away, so "nobody touched it" and "somebody
changed it and changed it back" were the same record. These tests assert what Postgres
and the writer do with that row, against a real database — there is nothing to fake in
a CHECK.
"""
from __future__ import annotations

import psycopg
import pytest

from diffox.service import records


def _rows(db, installation_id):
    return db.execute(
        "SELECT actor_kind, actor_login, actor_github_id, action, target, before, after "
        "FROM actions WHERE installation_id = %s ORDER BY seq", (installation_id,)).fetchall()


def test_an_action_is_written_on_the_callers_connection_and_answers_its_seq(db):
    seq = records.record_action(db, actor_kind="customer", actor_login="mina",
                                actor_github_id=4411, installation_id=7001,
                                action="settings", before={"lang": "en"}, after={"lang": "tr"})
    assert isinstance(seq, int) and seq > 0
    assert _rows(db, 7001) == [("customer", "mina", 4411, "settings", None,
                                {"lang": "en"}, {"lang": "tr"})]


def test_a_rolled_back_change_takes_its_action_row_with_it(db):
    """The whole reason the writer takes the caller's connection: an audit row that
    outlives the change it records is a record of the wrong thing."""
    db.execute("SAVEPOINT before_action")
    records.record_action(db, actor_kind="operator", installation_id=7002, action="credit",
                          after={"amount_usd": "20.00"})
    assert len(_rows(db, 7002)) == 1          # positive control: it WAS written
    db.execute("ROLLBACK TO SAVEPOINT before_action")
    assert _rows(db, 7002) == []


def test_the_password_door_is_recorded_as_no_person_and_that_is_allowed(db):
    """An operator through the break-glass password carries no identity — the password is
    shared — and the row must be able to say exactly that."""
    records.record_action(db, actor_kind="operator", installation_id=7003, action="status",
                          before={"status": "pending"}, after={"status": "allowed"})
    kind, login, gid, *_ = _rows(db, 7003)[0]
    assert (kind, login, gid) == ("operator", None, None)


def test_a_customer_without_a_name_is_refused_by_postgres(db):
    """A customer is always a person. Written straight to the table, past the writer, so the
    test is of the CONSTRAINT and not of a Python check that could be deleted separately."""
    with pytest.raises(psycopg.errors.CheckViolation, match="actions_customer_is_named"):
        db.execute("INSERT INTO actions (actor_kind, installation_id, action) "
                   "VALUES ('customer', 7004, 'settings')")


def test_half_an_identity_is_refused_by_postgres(db):
    """A login without its stable id, or the reverse, is not representable: a renamed login
    would otherwise hand one person's history to whoever takes the name next."""
    with pytest.raises(psycopg.errors.CheckViolation, match="actions_identity_is_whole"):
        db.execute("INSERT INTO actions (actor_kind, actor_login, installation_id, action) "
                   "VALUES ('operator', 'mert', 7005, 'status')")


def test_an_actor_kind_outside_the_two_is_refused_by_postgres(db):
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("INSERT INTO actions (actor_kind, installation_id, action) "
                   "VALUES ('robot', 7006, 'status')")


def test_the_writer_refuses_a_verb_it_does_not_know_by_name(db):
    """The table has no CHECK on `action` and cannot grow one, so this is the only gate."""
    with pytest.raises(ValueError, match="not an action: 'approved'"):
        records.record_action(db, actor_kind="operator", installation_id=7007,
                              action="approved")
    assert _rows(db, 7007) == []


@pytest.mark.parametrize("field", ["before", "after"])
def test_the_writer_refuses_an_empty_object_as_an_absence(db, field):
    """`None` is "not captured"; `{}` is a value that behaves like one."""
    with pytest.raises(ValueError, match="reads as an absence"):
        records.record_action(db, actor_kind="operator", installation_id=7008,
                              action="status", **{field: {}})
    assert _rows(db, 7008) == []


# ---- the routes ------------------------------------------------------------------------
#
# The writer and the constraints are above. What follows is the claim the table exists
# for: that each route a person uses writes ONE row naming that person, and that a request
# which changed nothing — or was refused — writes none.

import base64  # noqa: E402
from contextlib import contextmanager  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from diffox.service import panel  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

_ADMIN = "operator-token"
_FORM = panel.admin_form_token(_ADMIN)


@contextmanager
def _open(conn):
    yield conn


def _install(db, iid, status="allowed"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, 'acme', %s)", (iid, status))


def _operator_client(db, **settings_over):
    """The break-glass door: the shared admin token, which names nobody. `settings_over` are fields of
    the box's `Settings` (`ultra_selectable=True` for a box that serves ultra)."""
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                    admin_token=_ADMIN, **settings_over), connect=(lambda: _open(db)))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    auth = {"Authorization": "Basic " + base64.b64encode(f"admin:{_ADMIN}".encode()).decode()}
    return c, auth


def test_an_operator_status_change_records_the_old_value_and_no_person(db):
    _install(db, 7106, status="pending")
    c, auth = _operator_client(db)
    form = {"status": "allowed", "token": _FORM}
    assert c.post("/admin/i/7106/status", data=form, headers=auth,
                  follow_redirects=False).status_code in (302, 303)
    assert _rows(db, 7106) == [("operator", None, None, "status", None,
                                {"status": "pending"}, {"status": "allowed"})]


def test_an_operator_settings_change_keeps_the_value_it_overwrote(db):
    """A cap raised and lowered back leaves `installations` looking untouched; the row is
    where that sequence survives."""
    _install(db, 7108)
    c, auth = _operator_client(db)
    for cap in ("50", "40"):
        c.post("/admin/i/7108/settings", data={"daily_review_cap": cap, "token": _FORM},
               headers=auth, follow_redirects=False)
    rows = _rows(db, 7108)
    assert [(r[5], r[6]) for r in rows] == [
        ({"daily_review_cap": None}, {"daily_review_cap": 50}),
        ({"daily_review_cap": 50}, {"daily_review_cap": 40}),
    ]


def test_the_door_is_told_by_the_id_and_not_by_the_name():
    """🔴 The password door is built as `_Identity("admin", ...)`. A check on the NAME would
    file a GitHub user whose login really is `admin` as the unnamed password — erasing the
    very person the table exists to name. Only the GitHub door carries an id."""
    password = panel._Identity("admin", "basic auth", "tok")
    github_admin = panel._Identity("admin", "via GitHub", "tok", github_user_id=991)
    assert password.actor() == {"actor_kind": "operator", "actor_login": None,
                                "actor_github_id": None}
    assert github_admin.actor() == {"actor_kind": "operator", "actor_login": "admin",
                                    "actor_github_id": 991}


def test_an_operator_approval_records_the_admission_and_no_amount(db):
    """`before` is NOT captured: the old status is almost always `pending`, and "almost
    always" written into an audit row is a claim the row cannot back. NO AMOUNT, whatever a
    crafted form carries: an admission puts nothing on the meter (step 6 of the own-key program)."""
    _install(db, 7109, status="pending")
    c, auth = _operator_client(db)
    r = c.post("/admin/i/7109/approve", data={"amount": "15", "token": _FORM}, headers=auth,
               follow_redirects=False)
    assert r.status_code in (302, 303)
    ((kind, login, gid, action, target, before, after),) = _rows(db, 7109)
    assert (kind, login, gid, action, target, before) == ("operator", None, None, "approve", None, None)
    assert after["status"] == "allowed" and "amount_usd" not in after, after


def test_an_operator_saving_the_same_value_writes_no_row(db):
    """A save that moved nothing is not a change, on the panel as on the console.

    🔴 THE PANEL COUNTED `rowcount`, AND POSTGRES ANSWERS 1 FOR AN UPDATE THAT SETS A COLUMN
    TO THE VALUE IT ALREADY HAD. So every repeat of the same cap wrote a row whose `before`
    equalled its `after`, while the console, which compares, wrote none. The positive control
    is the first save, None → 50, which did move and wrote.
    """
    _install(db, 7110)
    c, auth = _operator_client(db)
    for _ in range(2):
        c.post("/admin/i/7110/settings", data={"daily_review_cap": "50", "token": _FORM},
               headers=auth, follow_redirects=False)
    rows = _rows(db, 7110)
    assert len(rows) == 1, [(r[5], r[6]) for r in rows]
    assert (rows[0][5], rows[0][6]) == ({"daily_review_cap": None}, {"daily_review_cap": 50})


def test_an_operator_setting_the_status_it_already_has_writes_no_row(db):
    """"Allow" pressed twice is one change. The status route recorded every press, so the
    second wrote `allowed → allowed` while settings and agents compared and wrote nothing.
    The positive control is the first press, which moved `pending → allowed` and wrote."""
    _install(db, 7111, status="pending")
    c, auth = _operator_client(db)
    for _ in range(2):
        assert c.post("/admin/i/7111/status", data={"status": "allowed", "token": _FORM},
                      headers=auth, follow_redirects=False).status_code in (302, 303)
    rows = _rows(db, 7111)
    assert [(r[5], r[6]) for r in rows] == [({"status": "pending"}, {"status": "allowed"})]

def test_changed_refuses_two_different_field_sets_by_name():
    """A key on one side alone is a caller's bug, refused with the keys named.

    The first version read `after.get(k)` and turned a missing key into `None`; the second
    answered `({"lang": None}, {})`, whose `{}` half `record_action` refuses. Refusing the
    mismatch is what lets the other two halves below hold at once."""
    with pytest.raises(ValueError, match=r"only before: \['lang'\], only after: \[\]"):
        records.changed({"lang": None}, {})
    with pytest.raises(ValueError, match=r"only before: \[\], only after: \['lang'\]"):
        records.changed({}, {"lang": "tr"})
    assert records.changed({"lang": "en"}, {"lang": "en"}) is None
    assert records.changed({"lang": "en", "cap": 5}, {"lang": "tr", "cap": 5}) == (
        {"lang": "en"}, {"lang": "tr"})


@pytest.mark.parametrize("before, after", [
    ({"lang": None}, {"lang": "tr"}),
    ({"lang": "tr"}, {"lang": None}),
    ({"daily_review_cap": 50, "lang": "en"}, {"daily_review_cap": 40, "lang": "en"}),
    ({"quiet": []}, {"quiet": [{"agent": "Convention", "by": "customer"}]}),
])
def test_what_changed_answers_is_what_record_action_accepts(db, before, after):
    """For two snapshots of the same fields, `changed()`'s answer goes straight into
    `record_action()` and comes back out of the table unchanged — including a value moving to
    and from `None` and an empty list, which are values and not absences.

    WHAT THIS DOES NOT COVER: every case here shares one key set, so it never reaches the
    mismatch of field sets (`({"lang": None}, {})`). That half is
    `test_changed_refuses_two_different_field_sets_by_name`. An earlier docstring here implied
    this test guarded it, and it stayed green on the version that did not.
    READS THE ROW BACK: it asserted only `seq > 0`, which a writer storing the wrong half would
    also satisfy."""
    moved = records.changed(before, after)
    assert moved is not None
    records.record_action(db, actor_kind="operator", installation_id=7120,
                          action="settings", before=moved[0], after=moved[1])
    ((stored_before, stored_after),) = [
        (r[5], r[6]) for r in _rows(db, 7120)]
    assert (stored_before, stored_after) == moved
