"""A stale "Yeniden başlat" admits nothing (premium panels S4, final review M4).

`approve` is a compare-and-set on `pending`, so a stale Onayla cannot admit a row that is no longer waiting. The restart is
the mirror door: it posts `status=allowed`, and `records.set_status` accepted any transition, so a paused row that had gone
back to waiting in the meantime was admitted by a stale tab: a meter started with no signup grant and no gate verdict, and a
toast saying it was restarted. The form now carries the standing it was drawn from (`expect`), the writer updates
`WHERE status = <expected>` and raises `records.StandingChanged` when nothing moves, and the page says the standing changed.

THE FORM IS READ BACK FROM THE PAGE and posted as drawn, so a form that drops its `expect` fails here and not only the route.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import records
from tests.service.shell_rows import said
from tests.service.test_the_fleet_inbox_and_the_installation_page_act import _auth, _client, _install

pytestmark = pytest.mark.usefixtures("_database_gate")

_IID = 9_311_001
_LOGIN = "stalefern"
#: The two pages that draw a paused account's restart, and the address each answers to.
FORMS = {"musteriler": f"/admin/installations?q={_LOGIN}", "ayarlar": f"/admin/i/{_IID}?tab=settings"}


def _drawn_restart(page: str) -> dict[str, str]:
    """The restart form as the page draws it: every hidden field it posts (the token and the way back included)."""
    forms = [f for f in re.findall(r"<form\b[^>]*action=\"[^\"]*/admin/i/%d/status\"[^>]*>.*?</form>" % _IID, page, re.S)
             if 'name="status" value="allowed"' in f]
    assert len(forms) == 1, [len(forms)]
    return dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', forms[0]))


def _facts(db) -> tuple:
    """What a restart writes: the standing, the ledger rows (none since cleanup 8b of the own-key program, where it was
    the meter's zero row) and the `status` audit rows."""
    status = db.execute("SELECT status FROM installations WHERE installation_id = %s", (_IID,)).fetchone()[0]
    ledger = db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (_IID,)).fetchone()[0]
    audits = db.execute("SELECT count(*) FROM actions WHERE installation_id = %s AND action = 'status'",
                        (_IID,)).fetchone()[0]
    return status, ledger, audits


@pytest.mark.parametrize("door", sorted(FORMS))
def test_a_restart_drawn_for_a_paused_row_is_refused_once_the_row_waits_again(db, door):
    _install(db, _IID, _LOGIN, "blocked")
    client = _client(db)
    form = _drawn_restart(said(client.get(FORMS[door], headers=_auth()).text))
    assert form["status"] == "allowed" and form["expect"] == "blocked", form
    # ANOTHER HAND puts the row back to waiting for approval, through the writer the Ayarlar form posts to.
    assert records.set_status(db, _IID, "pending") == "blocked"
    before = _facts(db)
    assert before == ("pending", 0, 0), before
    answer = client.post(f"/admin/i/{_IID}/status", data=form, headers=_auth(), follow_redirects=False)
    assert answer.status_code == 303 and "done=status-changed" in answer.headers["location"], answer.headers
    assert _facts(db) == before, "a stale restart wrote: a status, a meter or an audit row"
    # THE PAGE IT CAME BACK TO SAYS SO, in the page's one notice.
    back = said(client.get(answer.headers["location"], headers=_auth()).text)
    assert "changed since this page was drawn" in back and _LOGIN in back
    assert "restarted" not in back.split("<main", 1)[1].lower(), "the toast of a restart that did not happen"


@pytest.mark.parametrize("door", sorted(FORMS))
def test_a_restart_of_a_row_still_paused_lands(db, door):
    """The control: the same form, posted while the row is still what it was drawn for, is the restart it always was."""
    _install(db, _IID, _LOGIN, "blocked")
    client = _client(db)
    form = _drawn_restart(said(client.get(FORMS[door], headers=_auth()).text))
    assert _facts(db) == ("blocked", 0, 0)
    answer = client.post(f"/admin/i/{_IID}/status", data=form, headers=_auth(), follow_redirects=False)
    assert answer.status_code == 303 and "done=restarted" in answer.headers["location"], answer.headers
    assert _facts(db) == ("allowed", 0, 1)


def test_a_post_with_no_standing_to_expect_keeps_today_s_answer(db):
    """`expect` is the form's; a bare POST (and `diffox-installations --set`, which calls the writer with none) moves
    whatever the row is, as it always did."""
    _install(db, _IID, _LOGIN, "blocked")
    client = _client(db)
    form = _drawn_restart(said(client.get(FORMS["musteriler"], headers=_auth()).text))
    form.pop("expect")
    assert records.set_status(db, _IID, "pending") == "blocked"
    answer = client.post(f"/admin/i/{_IID}/status", data=form, headers=_auth(), follow_redirects=False)
    assert "done=restarted" in answer.headers["location"] and _facts(db)[0] == "allowed"


def test_the_writer_refuses_a_standing_that_is_not_the_expected_one_and_writes_nothing(db):
    _install(db, _IID, _LOGIN, "pending")
    with pytest.raises(records.StandingChanged) as refused:
        records.set_status(db, _IID, "allowed", expect="blocked")
    assert refused.value.actual == "pending" and refused.value.expected == "blocked"
    assert _facts(db) == ("pending", 0, 0), "the refusal came after something moved"
    assert records.set_status(db, _IID, "allowed", expect="pending") == "pending"          # control: the expected one lands
    assert _facts(db)[:2] == ("allowed", 0)
    assert records.set_status(db, _IID, "blocked") == "allowed"                             # control: none expects nothing
