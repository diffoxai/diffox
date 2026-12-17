"""Ödemeler: the Müşteri page's tab at the balance's address (premium panels S4, Task 15; spec §4.5 `operasyon-musteri`,
§5.2, §6.2; step 6 of the own-key program, PR 4): Paddle's transactions, who paid each, the raw state and the transaction id
on tooltips, and Paddle's own reported fee as the card's foot. The balance's three figures and its ledger left with the flag
(`tests/service/test_the_panels_speak_of_the_key.py` holds their absence).

THE OLD PAYMENTS TAB IS AN ADDRESS ONLY: `?tab=payments` is a 303 to its section, the period kept.

ON THE CAST: northstar is allowed, funded by one Paddle top-up 31 days back (`proto_seed._TOP_UP_BACK`) and busy; fernway
waits for approval and nothing meters it. NOTHING WRITES A PAYMENT SINCE CLEANUP 8c OF THE OWN-KEY PROGRAM, which took Paddle
away: the rows here are written as the webhook left them (`tests/service/paid_before.py`), and the tab lists them as history.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

import pytest

from diffox.service import admin_account, fmt, language, records
from tests.service import paid_before, proto_seed
from tests.service.shell_rows import get, page, said
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


def fmt_tr(f, *args, **kw):
    with language.speaking("tr"):
        return f(*args, **kw)


def _top_up(db, iid: int, amount: str, *, txn: str, opened_back: int = 0, fee: str = "") -> None:
    """One Paddle top-up as the webhook left it (`paid_before.paid`), `raw` the block it kept: the transaction id and
    Paddle's totals. The money landed now; `opened_back` moves only the checkout's start (`payments.created_at`) that many
    days back — a checkout opened then and confirmed today — and `fee` is Paddle's reported fee in cents."""
    totals = {"total": str(int(Decimal(amount) * 100))} | ({"fee": fee} if fee else {})
    paid_before.paid(db, transaction_id=txn, installation_id=iid, amount_usd=amount, github_user_id=proto_seed.PERSON_ID,
                     login=proto_seed.PERSON, raw={"transaction_id": txn, "totals": totals})
    if opened_back:
        db.execute("UPDATE payments SET created_at = now() - make_interval(days => %s) WHERE transaction_id = %s",
                   (opened_back, txn))


# --- Ödemeler -----------------------------------------------------------------------------------------------------------

def test_the_payments_keep_who_paid_and_the_ids_ride_the_tooltip(proto):
    north = proto.cast.ids["northstar"]
    html = proto.seen("admin", f"/admin/i/{north}?tab=balance").split('id="mst-h-pay"', 1)[1]
    paid = records.payments_for(proto.db, north)
    assert paid                                                              # floor: the cast's top-up (`top_ups`)
    for txn, status, *_rest, login in paid:
        assert f'data-tip="{txn}"' in html and f'data-tip="{status}"' in html
        assert f'<span class="lrow-sub">{login}</span>' in html, "line 2 is who paid"
        assert f">{txn}<" not in html and f">{status}<" not in html, "an id and a stored state are tooltips, never text"
    assert login == proto_seed.PERSON
    assert "kayıtlı ücret yok" in said(html)                                # control before a fee is planted


def test_a_payment_says_when_it_started_and_finished_or_that_it_never_did(proto):
    """The day's tooltip, to the minute (the old table's started / finished lines): the cast's credited top-up started and
    finished; a checkout opened and left reads "hiç tamamlanmadı"; and a checkout OPENED TWO DAYS BEFORE IT WAS CONFIRMED
    (Task 19b) reads each moment in its own place — the cast's top-up was started and finished at one moment
    (`created_at == completed_at`), a shape in which swapping the two reads identically — and its day is the day it landed."""
    north = proto.cast.ids["northstar"]
    paid_before.checkout(proto.db, transaction_id="txn_t15_left", installation_id=north, amount_usd="25.00")
    _top_up(proto.db, north, "40.00", txn="txn_t19_apart", opened_back=2)
    html = page(proto.pages(), "admin", f"/admin/i/{north}?tab=balance").split('id="mst-h-pay"', 1)[1]
    rows = {txn: (created, completed) for txn, _s, _a, _c, created, completed, _l in records.payments_for(proto.db, north)}
    assert rows["txn_t15_left"][1] is None and rows["txn_proto_northstar"][1] is not None, "fixture: both shapes"
    started, landed = rows["txn_t19_apart"]
    assert landed - started >= dt.timedelta(days=2), "fixture: the checkout was opened days before it was confirmed"
    with language.speaking("tr"):
        def at(moment):
            return fmt.moment_text(moment, now=proto.cast.now, clock=True)
        created, completed = rows["txn_proto_northstar"]
        expected = {"txn_proto_northstar": (f"{at(created)} başladı · {at(completed)} tamamlandı", completed),
                    "txn_t15_left": (f"{at(rows['txn_t15_left'][0])} başladı · hiç tamamlanmadı", rows["txn_t15_left"][0]),
                    "txn_t19_apart": (f"{at(started)} başladı · {at(landed)} tamamlandı", landed)}
        days = {txn: fmt.moment(moment, now=proto.cast.now, time=False) for txn, (_tip, moment) in expected.items()}
    drawn = {txn: (said(tip), day) for tip, day, txn in re.findall(
        r'<span class="lrow-title multiline"><span tabindex="0" data-tip="([^"]*)">(.*?)</span> · '
        r'<span tabindex="0" data-tip="([^"]*)">', html)}
    assert drawn == {txn: (tip, days[txn]) for txn, (tip, _moment) in expected.items()}, drawn
    assert days["txn_t19_apart"] != fmt.moment(started, now=proto.cast.now, time=False), \
        "control: the day a completed payment sits under is the day it landed, not the day it was opened"


def test_paddle_s_reported_fee_is_the_foot_s_figure(proto):
    north = proto.cast.ids["northstar"]
    _top_up(proto.db, north, "25.00", txn="txn_t15_fee", fee="175")
    foot = said(page(proto.pages(), "admin", f"/admin/i/{north}?tab=balance").split('id="mst-h-pay"', 1)[1])
    assert f"Paddle ücreti, son {admin_account.FEE_DAYS} gün: {fmt_tr(fmt.usd, Decimal('1.75'))}" in foot, foot
    assert "kayıtlı ücret yok" not in foot


def test_a_list_of_payments_that_stopped_says_so(proto):
    """Ödemeler lists the newest `admin_account.PAYMENTS_MOST`, and one more read is what lets the foot say the list
    stopped there — never a silent ceiling. CONTROL: at exactly that many, the list is whole and says nothing of it."""
    north = proto.cast.ids["northstar"]
    most = admin_account.PAYMENTS_MOST
    held = len(records.payments_for(proto.db, north, most + 1))
    for k in range(most - held):
        paid_before.checkout(proto.db, transaction_id=f"txn_t15_many_{k}", installation_id=north, amount_usd="5.00")
    whole = said(page(proto.pages(), "admin", f"/admin/i/{north}?tab=balance").split('id="mst-h-pay"', 1)[1])
    assert len(records.payments_for(proto.db, north, most + 1)) == most and f"Son {most} ödeme" not in whole
    paid_before.checkout(proto.db, transaction_id="txn_t15_many_last", installation_id=north, amount_usd="5.00")
    cut = page(proto.pages(), "admin", f"/admin/i/{north}?tab=balance").split('id="mst-h-pay"', 1)[1].split("</section>", 1)[0]
    assert cut.count('role="listitem"') == most and f"Son {most} ödeme gösteriliyor." in said(cut)


def test_a_balance_tab_with_nothing_read_fails_loudly():
    """Ödemeler draws its own reads: handed none, it is a `ValueError` — never a blank tab."""
    from diffox.service import panel
    row = dict.fromkeys(panel._ONE_COLUMNS) | {"installation_id": 1, "account_login": "acme", "status": "allowed"}
    with pytest.raises(ValueError, match="handed nothing"):
        panel._render_one(row, tab="balance")


def test_the_old_payments_tab_lands_on_its_section(proto):
    north = proto.cast.ids["northstar"]
    r = get(proto.pages(), "admin", f"/admin/i/{north}?tab=payments&days=7")
    assert r.status_code == 303 and r.headers["location"].endswith("?tab=balance&days=7#mst-h-pay")
    # AN ID NO WRITER HAS GIVEN, read here: another module may have committed installations under small ids.
    unknown = proto.db.execute("SELECT coalesce(max(installation_id), 0) + 1 FROM installations").fetchone()[0]
    assert get(proto.pages(), "admin", f"/admin/i/{unknown}?tab=payments").status_code == 404, "an unknown id is a 404 first"
