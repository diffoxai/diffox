"""A screen of the new console that broke tells the server, and the operator sees it (`crash_reports`, `api_crash_reports`,
`admin_crashes`; 2026-12-11). The first crash of the new console reached us as a screenshot of its crash card.

What is kept is the console's route pattern, the error's name and its cleaned message, the account a report named (only
if its reader reads it) and the build — never the person: no login, no address, no identifier of the sign-in.
"""
from __future__ import annotations

import pytest

from diffox.service import crash_reports, language
from tests.service.api_console import refused
from tests.service.test_the_api_settings import _signed_in
from tests.service.test_what_came_back_page import _client as _operator

pytestmark = pytest.mark.usefixtures("_database_gate")

GOOD = {"place": "screen", "screen": "/a/:id/home", "name": "TypeError",
        "message": "Cannot destructure property 'blocking' of 'e.findings' as it is null.", "build": "15e406f5"}


def _say(the, token, body, **over):
    return the.post("/api/v1/console-errors", headers={"Authorization": f"Bearer {token}"}, json={**body, **over})


def _rows(db):
    return db.execute("SELECT installation_id, place, screen, name, message, build, times FROM console_errors "
                      "ORDER BY seq").fetchall()


def test_what_is_kept_is_the_break_and_never_the_person(db):
    columns = {row[0] for row in db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'console_errors'").fetchall()}
    assert columns == {"seq", "first_at", "last_at", "times", "installation_id", "place", "screen", "name", "message",
                       "build"}, "no login, no address, no sign-in"
    assert crash_reports.report_of(GOOD) == crash_reports.Report("screen", "/a/:id/home", "TypeError", GOOD["message"],
                                                                 "15e406f5")
    for screen in ("/", "/a/:id/home", "/a/:id/repos/:owner/:name", "/sign-in"):
        assert crash_reports.report_of({**GOOD, "screen": screen}).screen == screen
    for field, wrong in (("place", "window"), ("screen", "https://diffox.ai/console/a/21/home"), ("screen", "/a/" + "x" * 130),
                         ("screen", "/a/21/home"), ("screen", "/a/:id/reviews/9f8e7d"), ("screen", "/a//home"),
                         ("name", "Type Error"), ("name", 7), ("message", None), ("build", "not-a-sha")):
        with pytest.raises(ValueError, match=f"^{field}$"):
            crash_reports.report_of({**GOOD, field: wrong})
    assert crash_reports.report_of({**GOOD, "build": None}).build is None, "a console that did not say its build"
    token = "ghs_" + "A1b2C3d4" * 5
    kept = crash_reports.said(f"failed\x00 with\n{token} at x" + " y" * 400)
    assert token not in kept and "…" in kept and "\x00" not in kept and "\n" not in kept
    assert len(kept) == crash_reports.MESSAGE_MOST and kept.startswith("failed with … at x")
    assert crash_reports.report_of({**GOOD, "message": f"bad\n{token}"}).message == "bad …", "a report keeps it cleaned"
    assert crash_reports.said("key wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY= refused") == "key … refused", "base64's alphabet too"
    assert crash_reports.said("Cannot read 'x' at index 17 of 204") == crash_reports.said("Cannot read 'x' at index 18 of 3") \
        == "Cannot read 'x' at index # of #", "a number is no new kind of break"


def test_a_sign_in_says_a_break_once_a_kind_and_counts_it_again(db):
    the, token = _signed_in(db)
    answered = _say(the, token, GOOD, installation_id=21)
    assert (answered.status_code, answered.json()) == (202, {"kept": True}), answered.text
    assert _say(the, token, GOOD, installation_id=21).json() == {"kept": True}
    assert _say(the, token, GOOD, installation_id=22, place="page").json() == {"kept": True}
    assert _rows(db) == [(21, "screen", "/a/:id/home", "TypeError", GOOD["message"], "15e406f5", 2),
                         (22, "page", "/a/:id/home", "TypeError", GOOD["message"], "15e406f5", 1)]


def test_an_account_the_reader_does_not_read_is_not_filed_under_it(db):
    the, token = _signed_in(db)
    for named in (99_999, "21", True, -4, None):
        assert _say(the, token, {**GOOD, "message": f"named {named!r}"}, installation_id=named).status_code == 202
    assert {row[0] for row in _rows(db)} == {None}, "a report cannot file a break under somebody else's account"
    assert _say(the, token, GOOD, installation_id=11).status_code == 202
    assert _rows(db)[-1][0] == 11, "control: the reader's own account is filed"


def test_only_a_sign_in_says_one_and_a_wrong_field_is_named(db):
    the, token = _signed_in(db)
    refused(the.post("/api/v1/console-errors", json=GOOD), 401, "unauthenticated")
    refused(_say(the, token, GOOD, screen="/a/21/reviews/9f8e7d"), 400, "validation_failed")
    assert _say(the, token, GOOD, screen="https://x").json()["fields"] == [{"name": "screen", "code": "invalid"}]
    assert _rows(db) == []


def test_a_day_takes_a_bounded_number_of_new_kinds_and_always_counts_a_known_one(db, monkeypatch):
    monkeypatch.setattr(crash_reports, "KINDS_A_DAY", 2)
    report = crash_reports.report_of(GOOD)
    assert crash_reports.record(db, report, None) and crash_reports.record(db, report._replace(name="RangeError"), None)
    assert crash_reports.record(db, report._replace(name="SyntaxError"), None) is False, "a third new kind today"
    assert crash_reports.record(db, report, None) is True, "a kind already seen is always counted"
    assert [(row[3], row[6]) for row in _rows(db)] == [("TypeError", 2), ("RangeError", 1)]


def test_one_account_takes_a_bounded_share_of_the_day_s_new_kinds(db, monkeypatch):
    monkeypatch.setattr(crash_reports, "KINDS_A_DAY_AN_ACCOUNT", 2)
    report = crash_reports.report_of(GOOD)
    for name in ("AError", "BError"):
        assert crash_reports.record(db, report._replace(name=name), 21)
    assert crash_reports.record(db, report._replace(name="CError"), 21) is False, "a third new kind from one account"
    assert crash_reports.record(db, report._replace(name="CError"), 22) is True, "another account's own room"
    assert crash_reports.record(db, report._replace(name="AError"), 21) is True, "a kind already seen is always counted"


def test_a_kind_not_seen_for_its_kept_days_is_forgotten(db):
    report = crash_reports.report_of(GOOD)
    crash_reports.record(db, report, None)
    db.execute("UPDATE console_errors SET last_at = now() - make_interval(days => %s)", (crash_reports.KEPT_DAYS + 1,))
    assert crash_reports.recent(db) == [], "forgotten on the page before any report deletes it"
    assert len(_rows(db)) == 1, "control: the row is still in the table"
    crash_reports.record(db, report._replace(name="RangeError"), None)
    assert [row[3] for row in _rows(db)] == ["RangeError"]


def test_the_operator_sees_the_day_s_breaks_and_opens_them(db):
    c, auth = _operator(db)
    language.mount_language(c.app)
    quiet = c.get("/admin", headers={**auth, "Accept-Language": "en"})
    assert quiet.status_code == 200 and "/admin/console-errors" not in quiet.text, "nothing broke, nothing said"
    empty = c.get("/admin/console-errors", headers={**auth, "Accept-Language": "en"})
    assert empty.status_code == 200 and \
        f"No screen of the new console broke in the last {crash_reports.KEPT_DAYS} days." in empty.text
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (479901, 'crashco', 'allowed')")
    report = crash_reports.report_of(GOOD)
    for _ in range(3):
        crash_reports.record(db, report, 479901)
    crash_reports.record(db, report._replace(place="page", screen="/", name="RangeError", message="bad"), None)
    said = c.get("/admin", headers={**auth, "Accept-Language": "en"}).text
    assert "kinds of break in the new console in the last 24 hours" in said and "4 reports of them" in said
    assert 'href="/admin/console-errors"' in said
    page = c.get("/admin/console-errors", headers={**auth, "Accept-Language": "en"}).text
    assert page.index("RangeError") < page.index("TypeError"), "the last seen first"
    assert "crashco" in page and "/a/:id/home" in page and "15e406f5" in page and "is null." in page
    refused = c.get("/admin/console-errors", follow_redirects=False)
    assert refused.status_code == 302 and refused.headers["location"].startswith("/login?"), "the operator's door"
