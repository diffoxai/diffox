"""Onayla: the waiting row's dialog, and an approve that admits only what still waits (premium panels S4, Task 11; D12;
defect 1; Review Focus 1 and 2).

THE DIALOG OPENS BY ITS ADDRESS (`#approve-{id}`, `kit.dialog`): who installed the account and what the gate said, and how
many pull requests wait behind the gate. NO AMOUNT since step 6 of the own-key program: an admission comes with no credit,
and one a stale form or a hand-made POST still carries moves nothing (`test_the_panels_speak_of_the_key.py`).

THE GUARD IS THE WRITER'S (`records.approve`): its `UPDATE` admits only a row that is `pending` and installed, under the
account lock, so a stale form, a hand-made POST, a second operator or the automatic gate racing an open dialog writes
nothing the second time — no status, no meter, no audit row — and the list says the account no longer waits.

THE TOAST IS THE RECORD'S: the page reads the `approve` row the write left (`records.latest_action_for`) and words what
landed, never the form or the address.

ON THE CAST: fernway, halcyon and mosaic wait for approval (`proto_sample`'s roster); acme is allowed. A blocked account
and one that left are planted through the product's writers.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import panel, records, webhook
from tests.service import proto_seed
from tests.service.proto_seed import ACME
from tests.service.shell_rows import page, said
from tests.service.screens import _TOKEN
from tests.service.operator_fixtures import _install_and_leave
from tests.service.test_webhook import _installation
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

LIST = "/admin/installations"
#: Installations of no account the cast knows (the block grepped unused across `tests/`): one paused, one that waits with a
#: person nobody has seen, one that waits with fernway's own installer — each with its own account.
_BLOCKED, _FRESH, _TWIN = 9_511_001, 9_511_002, 9_511_003
#: A person no installation of the cast was made by.
_FRESH_SENDER = 9_511_102


def _post(pages, path: str, **data):
    return pages.doors["admin"].post(path, data={"token": panel.admin_form_token(_TOKEN), **data},
                                     follow_redirects=False)


def _status_of(db, iid: int) -> tuple[str, bool]:
    return db.execute("SELECT status, uninstalled_at IS NOT NULL FROM installations WHERE installation_id = %s",
                      (iid,)).fetchone()


def _approve_rows(db, iid: int) -> int:
    return db.execute("SELECT count(*) FROM actions WHERE installation_id = %s AND action = 'approve'",
                      (iid,)).fetchone()[0]


def _snapshot(db, iid: int) -> tuple:
    """What an approval moves: the standing, the ledger's rows and the audit rows."""
    ledger = db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (iid,)).fetchone()[0]
    return _status_of(db, iid), ledger, _approve_rows(db, iid)


def _arrive(db, iid: int, login: str, *, sender: int) -> int:
    """An installation through the front door — an `installation` `created` delivery (`test_webhook`'s payload) made by
    `sender` — which the cast's settings record as waiting for a hand (`open_signup=False`)."""
    payload = _installation(iid, login=login, account_id=iid)
    payload["sender"]["id"] = sender
    decision = proto_seed._Seeder(db).deliver(f"onayla-{iid}", "installation", payload)
    assert decision.state == webhook.STATE_INSTALLATION_RECORDED, decision
    assert _status_of(db, iid) == ("pending", False), "fixture: a waiting account"
    return iid


def _a_blocked(db) -> int:
    """An account an operator paused while it waited: through the front door, then the status writer."""
    _arrive(db, _BLOCKED, "paused-while-waiting", sender=_FRESH_SENDER)
    assert records.set_status(db, _BLOCKED, "blocked") == "pending"
    return _BLOCKED


def _dialog(html: str, iid: int) -> str:
    """One account's approve dialog, cut out by its id."""
    return html.split(f'<dialog class="dlg" id="approve-{iid}"', 1)[1].split("</dialog>", 1)[0]


# --- defect 1: the writer admits what waits, and only that ---------------------------------------------------------------

def test_nothing_is_admitted_that_no_longer_waits(proto):                                    # defect 1
    pages = proto.pages()
    blocked, gone = _a_blocked(proto.db), _install_and_leave(proto.db)
    for iid in (ACME, blocked, gone):
        before = _snapshot(proto.db, iid)
        r = _post(pages, f"/admin/i/{iid}/approve", amount="", back="installations")
        assert r.status_code == 303 and "done=approve-stale" in r.headers["location"], (iid, r.status_code)
        assert f"i={iid}" in r.headers["location"] and _snapshot(proto.db, iid) == before, iid
    fern = proto.cast.ids["fernway"]
    assert "done=approved" in _post(pages, f"/admin/i/{fern}/approve", amount="", back="installations").headers["location"]
    assert _status_of(proto.db, fern) == ("allowed", False) and _approve_rows(proto.db, fern) == 1                     # control
    assert proto.db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s", (fern,)).fetchone()[0] == 0, \
        "an admission comes with no credit and starts no meter"


def test_a_second_press_writes_nothing_and_the_list_says_the_account_no_longer_waits(proto):    # Review Focus 1
    pages, fern = proto.pages(), proto.cast.ids["fernway"]
    first = _post(pages, f"/admin/i/{fern}/approve", amount="", back="installations", status="pending")
    assert "done=approved" in first.headers["location"]
    after_one = _snapshot(proto.db, fern)
    second = _post(pages, f"/admin/i/{fern}/approve", amount="", back="installations", status="pending")
    assert second.status_code == 303 and _snapshot(proto.db, fern) == after_one, "a second grant, meter or audit row"
    html = page(pages, "admin", second.headers["location"])
    notice = said(html).split('class="notice bad"', 1)[1].split("</div></div>", 1)[0]
    assert "fernway artık onay beklemiyor; hiçbir şey değişmedi." in notice
    assert 'class="toast"' not in html, "a refusal is the page's notice, never a toast"
    # WITHOUT `back`: the same refusal, said on the list — a hand-made POST lands nothing either.
    bare = _post(pages, f"/admin/i/{fern}/approve", amount="")
    assert bare.status_code == 303 and bare.headers["location"] == f"{LIST}?done=approve-stale&i={fern}"
    assert _snapshot(proto.db, fern) == after_one
    assert _post(pages, "/admin/i/999999999/approve", amount="").status_code == 404                  # no such row


# --- the toast says what landed ------------------------------------------------------------------------------------------

def test_the_toast_says_what_landed(proto):
    pages, fern, hal = proto.pages(), proto.cast.ids["fernway"], proto.cast.ids["halcyon"]
    loc = _post(pages, f"/admin/i/{fern}/approve", amount="", back="installations").headers["location"]
    toast = said(page(pages, "admin", loc)).split('class="toast"', 1)[1].split("</div>", 1)[0]
    assert "fernway onaylandı" in toast and "$" not in toast and "kredi" not in toast, toast
    loc = _post(pages, f"/admin/i/{hal}/approve", amount="10,00", back="installations").headers["location"]
    toast = said(page(pages, "admin", loc)).split('class="toast"', 1)[1].split("</div>", 1)[0]
    assert "halcyon onaylandı" in toast and "$" not in toast, ("an amount a stale form carries is not on the record", toast)
    never = loc.replace(f"i={hal}", f"i={proto.cast.ids['mosaic']}")                              # no approve row at all
    assert 'class="toast"' not in page(pages, "admin", never)                                        # control


# --- where an approval comes back to ----------------------------------------------------------------------------------

def test_an_approval_comes_back_to_the_page_it_was_pressed_on(proto):
    pages, fern = proto.pages(), proto.cast.ids["fernway"]
    keep = {"status": "pending", "q": "fern", "page": "2"}
    loc = _post(pages, f"/admin/i/{fern}/approve", back="installations", **keep).headers["location"]
    assert loc == f"{LIST}?status=pending&q=fern&page=2&done=approved&i={fern}", loc
    # THE MÜŞTERİ PAGE'S OWN DIALOG (`back=installation`, Task 12's header) comes back to that page.
    hal = proto.cast.ids["halcyon"]
    assert _post(pages, f"/admin/i/{hal}/approve", back="installation").headers["location"] == \
        f"/admin/i/{hal}?done=approved"
    assert _post(pages, f"/admin/i/{hal}/approve", back="installation").headers["location"] == \
        f"/admin/i/{hal}?done=approve-stale"


# --- the dialog ----------------------------------------------------------------------------------------------------------

def test_the_dialog_opens_by_its_address(proto):
    html = proto.seen("admin", f"{LIST}?status=pending")
    fern = proto.cast.ids["fernway"]
    assert f'<dialog class="dlg" id="approve-{fern}"' in html and f'href="#approve-{fern}" aria-haspopup="dialog"' in html
    assert "karşılama kredisi" not in said(html), "no credit is offered"
    assert f'action="/admin/i/{fern}/status"' not in html                    # a waiting row is admitted only by Onayla


def test_the_dialog_names_the_account_its_installer_and_what_waits_and_posts_back_to_its_list(proto):
    html = proto.seen("admin", f"{LIST}?status=pending&q=fern")
    fern = proto.cast.ids["fernway"]
    dialog = _dialog(html, fern)
    assert "fernway onaylansın mı?" in said(dialog) and "Kuran" in said(dialog)
    assert "1 pull request bekliyor" in said(dialog), "the cast's one refused pull request is fernway's"
    assert f'action="/admin/i/{fern}/approve"' in dialog and 'name="amount"' not in dialog
    for name, value in (("back", "installations"), ("status", "pending"), ("q", "fern")):
        assert f'<input type="hidden" name="{name}" value="{value}">' in dialog, name
    assert 'name="token"' in dialog and 'name="page"' not in dialog, "page 1 is the list's own address"
    assert "Vazgeç" in said(dialog) and ">Onayla</button>" in dialog
    # CONTROL: an admitted account's ROW opens no dialog. The page still holds the dialogs of "Onay bekleyenler"'s cards
    # (the design of 2026-11-14: a waiting account's Onayla stands above the list under any chip or search).
    acme = proto.seen("admin", f"{LIST}?q=acme")
    row = re.search(rf'<tr data-href="/admin/i/{ACME}".*?</tr>', acme, re.S).group(0)
    assert 'aria-haspopup="dialog"' not in row and f'id="approve-{ACME}"' not in acme, "an admitted account draws none"
    assert f'id="approve-{fern}"' in acme, "and the waiting accounts' cards keep theirs"


# --- fix round 1: every page Onayla comes back to says what happened -----------------------------------------------------

def _notice(html: str) -> str:
    """The page's one notice as a reader reads it, or `""` when it draws none."""
    text = said(html)
    return text.split('class="notice bad"', 1)[1].split("</div></div>", 1)[0] if 'class="notice bad"' in text else ""


def test_the_musteri_page_says_what_its_own_onayla_came_back_with(proto):
    """The Müşteri page's own approve form — the header's Onayla dialog (Task 12) — posts `back=installation`, and each
    answer lands there: a stale press as the page's one notice naming the account, and an admission as the toast worded
    from the `approve` row — each drawn only when the address names it."""
    pages, fern, mosaic = proto.pages(), proto.cast.ids["fernway"], proto.cast.ids["mosaic"]
    stale = _post(pages, f"/admin/i/{ACME}/approve", back="installation").headers["location"]
    assert stale == f"/admin/i/{ACME}?done=approve-stale"
    assert "acme artık onay beklemiyor; hiçbir şey değişmedi." in _notice(page(pages, "admin", stale))
    assert "artık onay beklemiyor" not in said(page(pages, "admin", f"/admin/i/{ACME}"))                     # control
    landed = _post(pages, f"/admin/i/{fern}/approve", back="installation").headers["location"]
    html = page(pages, "admin", landed)
    assert "fernway onaylandı" in said(html) and 'class="toast"' in html
    assert 'class="toast"' not in page(pages, "admin", f"/admin/i/{fern}")                                  # control
    assert 'class="toast"' not in page(pages, "admin", f"/admin/i/{mosaic}?done=approved"), "no approve row, no toast"


# --- Task 12's review: what rides the address back, and the header's one count ---------------------------------------------


def test_one_account_s_waiting_count_is_the_fleet_s_entry_for_it(proto):
    """The Müşteri page's Onayla reads its own account's count (`records.waiting_deliveries(installation_id=)`), the same
    number the fleet's read gives that account."""
    fleet, fern = records.waiting_deliveries(proto.db), proto.cast.ids["fernway"]
    assert fleet[fern] >= 1, "fixture: the cast's one refused pull request is fernway's"
    assert records.waiting_deliveries(proto.db, installation_id=fern) == {fern: fleet[fern]}
    assert records.waiting_deliveries(proto.db, installation_id=ACME) == {}                           # control
