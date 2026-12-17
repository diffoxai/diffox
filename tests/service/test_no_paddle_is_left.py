"""Paddle is gone (cleanup 8c of the own-key program, 2026-12-02). Every account's work runs on its own Anthropic key and nobody
pays diffox, so the payment surface was taken away whole rather than kept for its webhook's refunds: the webhook,
the checkout and its two pages, the top-up, the invoice and the page of money they hung off. Paddle, the merchant of record,
emails its own receipts for a past payment.

What this file holds is that nothing of it is left:

* a box whose env file still carries `DIFFOX_PADDLE_*`, an unknown `PADDLE_ENV` included (the old reader refused to start on
  one), starts as a box that carries none, and no setting holds any of it;
* no route of the application takes a payment, and each old address answers 404, for a signed-in manager too, with nothing
  written.

The payments already recorded stay as rows, and the operator's Ödemeler lists them (`admin_account.balance_tab`;
`test_the_customer_balance.py`).
"""
from __future__ import annotations

import dataclasses
import re

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from fastapi.testclient import TestClient  # noqa: E402 - after the importorskip, on purpose

from diffox import naming  # noqa: E402
from diffox.service.app import create_app  # noqa: E402
from diffox.service.settings import load  # noqa: E402
from tests.service.conftest import _CONSULTED  # noqa: E402

#: The four lines the box's env file carried for Paddle, by suffix: `naming.spellings` gives every name a reader once accepted.
PADDLE = ("PADDLE_API_KEY", "PADDLE_WEBHOOK_SECRET", "PADDLE_CLIENT_TOKEN", "PADDLE_ENV")
#: What each of them is set to here: a value nothing of ours would write, so finding it anywhere is finding it read.
LEFT = "left-on-the-box"


@pytest.fixture
def the_box(monkeypatch, _min_env):
    """The box's env file as the release finds it: Paddle's four lines still there, in every spelling, the system's a value
    the old reader refused — beside the panel's password and the sign-in, so the application mounts every door a payment
    route could stand behind."""
    for suffix in PADDLE:
        for spelling in naming.spellings(suffix):
            monkeypatch.setenv(spelling, "production" if suffix == "PADDLE_ENV" else LEFT)
    monkeypatch.setenv(naming.name("ADMIN_TOKEN"), "not-the-real-password")
    monkeypatch.setenv(naming.name("SESSION_SECRET"), "s" * 32)
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv1.client")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "cs")


def test_a_box_that_still_sets_paddle_starts_and_no_setting_holds_it(the_box):
    settings = load()
    assert settings.session_secret == "s" * 32, "POSITIVE CONTROL: the box's other lines are read"
    held = {f.name: getattr(settings, f.name) for f in dataclasses.fields(settings)
            if "paddle" in f.name.lower() or getattr(settings, f.name) in (LEFT, "production")}
    assert held == {}, held
    # WHAT `load()` READS, derived off its source (`conftest._consulted`): no spelling of Paddle's four is among it, beside a
    # name it does read.
    assert naming.name("SESSION_SECRET") in _CONSULTED, "POSITIVE CONTROL: the derivation sees what load() reads"
    assert not [name for name in _CONSULTED if "PADDLE" in name], _CONSULTED


def test_no_route_takes_a_payment_and_the_old_addresses_answer_404(the_box):
    app = create_app(our_bot_id=909_090, our_mention="@testbot")
    paths = [getattr(route, "path", "") for route in app.routes]
    assert {"/webhook", "/admin", "/console/i/{installation_id}"} <= set(paths), "POSITIVE CONTROL: every door is mounted"
    assert not [path for path in paths if re.search(r"paddle|top-up|/pay$|/pay/|invoice|billing", path)], paths
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    # A NOTIFICATION AS PADDLE SENT ONE, signature header and all: nothing reads it, so nothing can be fooled by it.
    event = b'{"event_type": "transaction.completed", "data": {"id": "txn_01", "custom_data": {"installation_id": "1"}}}'
    assert c.post("/paddle/webhook", content=event, headers={"Paddle-Signature": "ts=1;h1=00"}).status_code == 404
    for path in ("/console/pay?_ptxn=txn_01", "/console/top-up/done"):
        assert c.get(path, follow_redirects=False).status_code == 404, path
