"""Ayarlar: the Müşteri page's settings tab (premium panels S4, Task 18; spec §4.5 `operasyon-musteri`, §5.2, §6.2, D8, D11) —
its refusals and its guards.

A ceiling a post got wrong is refused whole and its box marked; the stop asks for the account's name, and what was typed
returns escaped. `allowed` for an installation GitHub uninstalled is refused by the WRITER (`records.InstallationGone`, defect 2)
so no door starts a meter for an account no token can be minted for. The operator's standing sentences never reach a customer's
page from a crafted address.

ON THE CAST: northstar is allowed and funded; fernway waits for approval; acme (`ACME`) is the example world's account whose
status the seed set through an operator.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import flash, growth, kit, language, panel, records
from tests.service import proto_seed
from tests.service.proto_seed import ACME
from tests.service.shell_rows import page, said
from tests.service.screens import _TOKEN
from tests.service.operator_fixtures import _install_and_leave
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


def _post(pages, path: str, **data):
    return pages.doors["admin"].post(path, data={"token": panel.admin_form_token(_TOKEN), **data}, follow_redirects=False)


def _status_of(db, iid: int) -> tuple[str, bool]:
    return db.execute("SELECT status, uninstalled_at IS NOT NULL FROM installations WHERE installation_id = %s",
                      (iid,)).fetchone()


def _snapshot(db, iid: int) -> tuple:
    """Everything a restart of `iid` would move: its standing, its meter (a started meter is a `balance_events` row) and the
    status acts recorded for it."""
    return (_status_of(db, iid),
            db.execute("SELECT count(*), coalesce(sum(amount_usd), 0) FROM balance_events WHERE installation_id = %s",
                       (iid,)).fetchone(),
            db.execute("SELECT count(*) FROM actions WHERE installation_id = %s AND action = 'status'", (iid,)).fetchone())


def _install_and_leave_blocked(db) -> int:
    """An installation that left (`_install_and_leave`, through the front door) and was blocked after: the departed row an
    operator keeps out."""
    iid = _install_and_leave(db)
    assert records.set_status(db, iid, "blocked") == "pending", "fixture: it left waiting for approval"
    assert _status_of(db, iid) == ("blocked", True)
    return iid


def _an_operator_s_installation(db) -> int:
    """A copy of a cast row an operator installed: fernway, its installing sender moved to the operator's GitHub id — the one
    column `growth.counted_as` reads for the rule that no mark can undo."""
    iid = db.execute("SELECT installation_id FROM installations WHERE account_login = 'fernway'").fetchone()[0]
    db.execute("UPDATE installations SET sender_id = %s WHERE installation_id = %s", (proto_seed.PERSON_ID, iid))
    return iid


def _row(html: str, label_id: str) -> str:
    """One `.frow`, cut out by the id of its label: from its opening `<div class="frow">` to the next row or the card's end."""
    at = html.rfind('<div class="frow">', 0, html.index(f'id="{label_id}"'))
    assert at >= 0, label_id
    end = [i for i in (html.find('<div class="frow">', at + 10), html.find("</section>", at)) if i >= 0]
    return html[at:min(end)]


def _main(html: str) -> str:
    return html.split("<main", 1)[1].split("</main>", 1)[0]


# --- the limits ------------------------------------------------------------------------------------------------------------

def test_a_refused_ceiling_marks_its_box_on_the_operator_door(proto):
    r = _post(proto.pages(), f"/admin/i/{ACME}/settings", daily_review_cap="0", back="settings")
    assert "done=limits-invalid" in r.headers["location"] and "bad=day" in r.headers["location"]
    html = page(proto.pages(), "admin", r.headers["location"])
    assert re.search(r'id="cap-day"[^>]*aria-invalid="true"', html) and not re.search(r'id="cap-week"[^>]*aria-invalid', html)
    assert _post(proto.pages(), f"/admin/i/{ACME}/settings", daily_review_cap="0").status_code == 400   # control: no back


def test_every_ceiling_a_post_got_wrong_is_named_and_nothing_is_written(proto):
    before = proto.db.execute("SELECT daily_review_cap, weekly_review_cap, pr_review_cap, lang FROM installations "
                              "WHERE installation_id = %s", (ACME,)).fetchone()
    r = _post(proto.pages(), f"/admin/i/{ACME}/settings", lang="de", daily_review_cap="0", weekly_review_cap="abc",
              pr_review_cap="3", what="limits", back="settings")
    assert "done=limits-invalid" in r.headers["location"] and "bad=day,week" in r.headers["location"]
    assert proto.db.execute("SELECT daily_review_cap, weekly_review_cap, pr_review_cap, lang FROM installations "
                            "WHERE installation_id = %s", (ACME,)).fetchone() == before, "the form is refused whole"
    html = page(proto.pages(), "admin", r.headers["location"])
    assert re.search(r'id="cap-week"[^>]*aria-invalid="true"', html) and not re.search(r'id="cap-pr"[^>]*aria-invalid', html)


# --- the internal mark --------------------------------------------------------------------------------------------------

def test_an_account_internal_by_rule_has_its_switch_locked(proto):
    # THROUGH THE GITHUB DOOR: the page asks `counted_as(…, operator_ids=settings.operator_ids)` and only `_admin_github`'s
    # settings name an operator (`PERSON_ID`); the password door's carry none, so "operator" could never be seen there.
    iid = _an_operator_s_installation(proto.db)                              # sender_id = PERSON_ID
    assert growth.counted_as(proto.db, iid, operator_ids=(proto_seed.PERSON_ID,)) == "operator"    # positive control first
    pages = proto.pages()
    html = page(pages, "admin-github", f"/admin/i/{iid}?tab=settings")
    assert re.search(r'name="internal"[^>]*disabled', html) and f"/admin/i/{iid}/internal" not in html
    with language.speaking("tr"):
        assert "Bu hesap kural gereği dahili hesap sayılır." in said(html)
    assert f"/admin/i/{ACME}/internal" in page(pages, "admin-github", f"/admin/i/{ACME}?tab=settings")     # control


# --- the stop and the standing ---------------------------------------------------------------------------------------------

def test_the_stop_asks_for_the_account_s_name_and_a_blocked_account_restarts(proto):
    north = proto.cast.ids["northstar"]
    html = proto.seen("admin", f"/admin/i/{north}?tab=settings")             # the cast's own page, before this test writes
    pages = proto.pages()
    assert '<dialog class="dlg" id="stop"' in html and 'name="confirm"' in html and 'data-confirm-name="northstar"' in html
    assert "innerHTML" not in kit.CONFIRM_NAME_SCRIPT and "localStorage" not in kit.CONFIRM_NAME_SCRIPT   # the script only enables
    r = _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="nope", back="settings")
    assert "done=stop-unnamed" in r.headers["location"] and _status_of(proto.db, north) == ("allowed", False)
    assert "done=stopped" in _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="northstar",
                                   back="settings").headers["location"]
    after = page(pages, "admin", f"/admin/i/{north}?tab=settings")
    assert 'id="stop"' not in after and "İncelemeleri yeniden başlat" in said(after)


def test_a_wrong_name_comes_back_in_the_dialog_it_was_typed_in(proto):
    north, pages = proto.cast.ids["northstar"], proto.pages()
    r = _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="<b>nope</b>", back="settings")
    loc = r.headers["location"]
    assert loc.endswith("#stop") and "done=stop-unnamed" in loc
    html = page(pages, "admin", loc)
    dialog = html.split('<dialog class="dlg" id="stop"', 1)[1].split("</dialog>", 1)[0]
    with language.speaking("tr"):
        sentence = flash.message("stop-unnamed", operator=True).text
    assert sentence in said(dialog) and re.search(r'name="confirm"[^>]*aria-invalid="true"', dialog)
    assert 'value="&lt;b&gt;nope&lt;/b&gt;"' in dialog and "<b>nope</b>" not in html, "what was typed returns escaped"
    assert 'class="toast"' not in html and 'class="notice' not in _main(html), "a field refusal is the dialog's, not a notice"
    clean = page(pages, "admin", f"/admin/i/{north}?tab=settings")                                       # control
    assert sentence not in said(clean) and 'aria-invalid="true"' not in clean.split('id="stop"', 1)[1]
    assert _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="nope").status_code == 400  # control: no back


def test_a_departed_account_is_blocked_by_name_and_never_restarted(proto):
    gone = _install_and_leave(proto.db)
    pages = proto.pages()
    html = page(pages, "admin", f"/admin/i/{gone}?tab=settings")
    with language.speaking("tr"):
        assert 'id="stop"' in html and 'data-confirm-name="came-and-went"' in html
        assert "Hesabı engelle" in said(html) and "İncelemeleri durdur" not in said(_row(html, "mst-reviews"))
    assert "done=stopped" in _post(pages, f"/admin/i/{gone}/status", status="blocked", confirm="came-and-went",
                                   back="settings").headers["location"]
    assert _status_of(proto.db, gone) == ("blocked", True)


def test_an_uninstalled_installation_is_never_restarted(proto):                            # defect 2
    gone = _install_and_leave_blocked(proto.db)
    before = _snapshot(proto.db, gone)                                      # status, balance_events, status actions
    r = _post(proto.pages(), f"/admin/i/{gone}/status", status="allowed", back="settings")
    assert "done=status-gone" in r.headers["location"] and _snapshot(proto.db, gone) == before
    assert _post(proto.pages(), f"/admin/i/{gone}/status", status="allowed").status_code == 409
    with pytest.raises(records.InstallationGone) as refused:                 # the writer itself, so the CLI refuses too
        records.set_status(proto.db, gone, "allowed")
    assert isinstance(refused.value, ValueError) and _snapshot(proto.db, gone) == before
    assert records.set_status(proto.db, gone, "pending") == "blocked"        # control: re-pending a departed row stays
    assert "İncelemeleri yeniden başlat" not in said(page(proto.pages(), "admin", f"/admin/i/{gone}?tab=settings"))


def test_blocking_or_re_pending_a_departed_row_still_lands(proto):
    """The forgiveness rule: only `allowed` is refused for an installation that left — blocked is how it stays out, and
    waiting is where it can be put back (`set_status`'s guard reads `uninstalled_at` for `allowed` alone)."""
    gone = _install_and_leave(proto.db)
    assert records.set_status(proto.db, gone, "blocked") == "pending"
    assert records.set_status(proto.db, gone, "pending") == "blocked"
    with pytest.raises(records.InstallationGone):
        records.set_status(proto.db, gone, "allowed")
    live = proto.cast.ids["northstar"]
    assert records.set_status(proto.db, live, "allowed") == "allowed"                                   # control: a live row


# --- the writers keep today's answer without `back` ------------------------------------------------------------------------

def test_a_post_without_back_keeps_todays_answer(proto):
    north, pages = proto.cast.ids["northstar"], proto.pages()
    assert _post(pages, f"/admin/i/{north}/settings", lang="de").headers["location"] == f"/admin/i/{north}"
    assert _post(pages, f"/admin/i/{north}/internal", internal="1").headers["location"] == f"/admin/i/{north}"
    assert _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="northstar").headers["location"] == "/admin"
    assert _post(pages, f"/admin/i/{north}/status", status="allowed").headers["location"] == "/admin"
    assert _post(pages, f"/admin/i/{north}/status", status="blocked", confirm="x").status_code == 400
    assert _post(pages, "/admin/i/999999999/status", status="allowed").status_code == 404
    assert _post(pages, "/admin/i/999999999/status", status="allowed", back="settings").status_code == 404


def test_every_new_flash_key_is_a_sentence_of_its_own_kind():
    kinds = {"saved-internal": "toast", "stopped": "toast", "restarted": "toast", "set-pending": "toast",
             "stop-unnamed": "field", "status-gone": "bad"}
    assert kinds.items() <= flash.TABLE.items() and "saved-internal" in flash.SAVED_VALUE
    with language.speaking("tr"):
        assert flash.message("stopped", account="acme", value="blocked", operator=True).text == "acme için incelemeler durduruldu"
        assert flash.message("stopped", value="blocked", operator=True) is None, "the account is the page's"
        assert flash.message("saved-internal", operator=True) is None, "the value is the page's"
        # A STANDING KEY NEEDS A VALUE THE OPERATOR'S PAGE HANDS (`credited`'s pattern; Task 18 fix round 1): the account alone
        # is what the console passes on every page, and it must not be enough.
        for key in ("stopped", "restarted", "set-pending"):
            assert flash.message(key, account="acme", operator=True) is None, key
            assert flash.message(key, account="acme", value="x", operator=True) is not None, key
        assert flash.message("status-gone", operator=True) is None
        assert flash.message("status-gone", account="acme", operator=True) is None
        assert flash.message("status-gone", value="x", operator=True).kind == "bad"
