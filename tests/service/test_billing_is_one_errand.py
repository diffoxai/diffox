"""The words of the payments, on the operator's Ödemeler, which stays as history. (Billing was one page here — Bakiye ve
kullanım: its figures, its ledger, its invoices and the top-up its title row offered — until cleanup 8a of the own-key program
led its address home, and cleanup 8c took the page, its ledger card and Paddle away.) `_client` is the console this file's
neighbours open an account in.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel
from diffox.service.settings import Settings

_ADMIN_TOKEN = "s3cret-fix1-token"

pytestmark = pytest.mark.usefixtures("_database_gate")
#: 5111: grepped `tests/` for every hard-coded installation id in the 5105-5140 range
#: first (CLAUDE.md's own fixture rule) — none of it is claimed.
IID = 5111


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _admin_client(conn):
    """The operator's own door (fix round 1, C1): `panel.mount_panel` under Basic auth,
    same construction `test_the_panel.py::_client`/`_auth` use — a separate app from
    `_client`'s console. The payment's words are the operator's Ödemeler's alone since the
    console's Faturalar left with Paddle (cleanup 8c; `admin_account.payment_state`)."""
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w",
                                    app_id="1", admin_token=_ADMIN_TOKEN),
                      connect=_connect(conn))
    return TestClient(app, raise_server_exceptions=False)


def _auth():
    raw = base64.b64encode(f"admin:{_ADMIN_TOKEN}".encode()).decode()
    return {"Authorization": f"Basic {raw}"}


def _install(db, *, status="allowed", iid=IID):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', %s)",
              (iid, status))


# ---------------------------------------------------------------------------------------
# Payments: friendly words, and the stored status on the operator's tooltip
# ---------------------------------------------------------------------------------------


def _operator_payment(html: str, txn: str) -> str:
    """The operator's Ödemeler row whose line carries `txn` on its tooltip, up to the next row (premium panels S4, Task 15)."""
    paid = html.split('id="mst-h-pay"', 1)[1].split("</section>", 1)[0]
    start = paid.rindex('<div class="lrow"', 0, paid.index(f'data-tip="{txn}"'))
    end = paid.find('<div class="lrow"', start + 1)
    return paid[start:end if end != -1 else len(paid)]


def test_the_operator_payments_still_say_the_stored_status(db):
    """The operator's old table said each transaction's stored status under a "status" header; Ödemeler (premium panels S4,
    Task 15) says it in the customer's word with the stored key on the pill's focusable tooltip, and the line under it is
    who checked out."""
    _install(db)
    # A CARD PADDLE REFUSED BEFORE CLEANUP 8c, written as its webhook wrote one: nothing writes a payment now.
    db.execute("INSERT INTO payments (transaction_id, installation_id, github_user_id, login, amount_usd, currency, status, "
               "raw) VALUES ('txn_op_hdr', %s, 7, 'mert', 20.00, 'USD', 'refused', '{}'::jsonb)", (IID,))
    html = _admin_client(db).get(f"/admin/i/{IID}?tab=balance", headers=_auth()).text
    row = _operator_payment(html, "txn_op_hdr")
    assert '<span class="pill pill-attn" tabindex="0" data-tip="refused">the card was refused</span>' in row, row
    assert '<span class="lrow-sub">mert</span>' in row, "the operator lost the line a support/fraud question needs"
