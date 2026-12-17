"""A live claim is in flight and a waiting row is not (premium panels S4, Task 4; queue map D1).

A claim is an uncommitted transaction: every other connection reads a row in review as `pending`, so İş kuyruğu's
"İşleniyor" cannot be read from `state`. `queue.in_flight` reads it from the claim's row lock instead, and must never
wait on it — the panel's connections carry no statement ceiling.

COMMITTED ROWS, SO A FILE OF ITS OWN (the plan's Mechanics): two connections must see the same deliveries, which only a
commit gives them, and a committed row beside `proto`'s open module transaction could wait on a key the cast holds.
The ids come from a block grepped unused across `tests/`, the SENDER too — never `test_webhook`'s 4242, the cast's: a
committed signup row under it would read every cast account as already granted. Every table the front door and the
admission write is cleared by installation id in the `finally`.
"""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from diffox.service import queue, records, webhook
from diffox.service.settings import Settings
from tests.service.test_webhook import _installation, _pr

pytestmark = pytest.mark.usefixtures("_database_gate")

#: The block: the installation, the person who installed it, its GitHub account and the App's own bot.
_IID, _SENDER, _ACCOUNT, _BOT = 9_446_001, 9_446_002, 9_446_003, 9_446_004
_SECRET = "in-flight"
#: The front door as the cast's seed runs it: signup closed, so an installation is recorded and waits for a hand.
_SETTINGS = Settings(database_url="postgresql://unused/unused", webhook_secret=_SECRET, app_id="1", open_signup=False)
_REPO = "in-flight/web"
_GUIDS = ("if-install", "if-a", "if-b")


def _deliver(conn, delivery_id: str, event: str, payload: dict) -> webhook.Decision:
    """`payload` through the front door, signed, on `conn` — which the front door commits."""
    body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + hmac.new(_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return webhook.handle(conn, _SETTINGS, delivery_id=delivery_id, event=event, signature=signature, body=body,
                          our_bot_id=_BOT, our_mention="@in-flight")


def _commit_two_pending(conn) -> tuple[str, str]:
    """An installation admitted without the signup credit (`records.approve`, the gate's ordinary ending), then one delivery
    on each of TWO pull requests — one head each, since a second delivery of one head is a `duplicate` — both `pending`,
    all committed."""
    installed = _installation(_IID, login="in-flight", account_id=_ACCOUNT)
    installed["sender"]["id"] = _SENDER
    assert _deliver(conn, _GUIDS[0], "installation", installed).state == webhook.STATE_INSTALLATION_RECORDED
    assert records.approve(conn, _IID) == 1
    assert records.keep_provider_key(conn, _IID, provider=records.OWN_KEY_PROVIDER, sealed="v1.sealed.for-this-test",
                                     tail="Q7xa"), "fixture: the account stores its key, so its work is not held"
    conn.commit()
    for guid, number in zip(_GUIDS[1:], (1, 2)):
        decision = _deliver(conn, guid, "pull_request",
                            _pr(_IID, repo=_REPO, number=number, sha=str(number) * 16, sender_id=_SENDER))
        assert decision.state == webhook.STATE_PENDING, (guid, decision)
    conn.commit()
    return _GUIDS[1], _GUIDS[2]


def _delete(conn) -> None:
    """Everything this file committed, whatever step it stopped at: the deliveries (the installation's own included), the
    front door's `reviews` rows, the meter's ledger, any audit row, and the installation."""
    conn.rollback()
    conn.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s OR delivery_id = ANY(%s)",
                 (_IID, list(_GUIDS)))
    for table in ("reviews", "balance_events", "actions", "provider_keys", "installations"):
        conn.execute(f"DELETE FROM {table} WHERE installation_id = %s", (_IID,))
    conn.commit()


def test_a_live_claim_is_in_flight_and_a_waiting_row_is_not(another_connection):
    reader, worker = another_connection(), another_connection()
    try:
        a, b = _commit_two_pending(reader)
        for conn in (reader, worker):
            conn.execute("SET statement_timeout = 2000")                  # a wait becomes a failure, never a hang
        assert queue.claim_next(worker, worker="t", installation=_IID).delivery_id in (a, b)
        held = queue.in_flight(reader, [a, b])
        assert len(held) == 1 and held <= {a, b}
        worker.rollback()
        assert queue.in_flight(reader, [a, b]) == set()                                            # control
    finally:
        worker.rollback()                         # a claim a failed assertion left open would hold the rows `_delete` takes
        _delete(reader)


def test_a_committed_claim_is_in_flight_and_a_settled_row_is_not(another_connection):
    """The other two halves of `in_flight`'s answer: a claim that COMMITTED holds no lock, and reads `claimed` from every
    connection — still in a worker's hands; and a row in nobody's hands — the installation's own delivery, settled
    `installation_recorded` — is not called in flight because no `pending` row answered for it."""
    reader, worker = another_connection(), another_connection()
    try:
        a, b = _commit_two_pending(reader)
        reader.execute("SET statement_timeout = 2000")
        settled = _GUIDS[0]
        assert queue.in_flight(reader, [a, b, settled]) == set()                                   # control: nothing held
        committed = queue.claim_next(worker, worker="t", installation=_IID).delivery_id
        worker.commit()
        assert queue.in_flight(reader, [a, b, settled]) == {committed} and committed in (a, b)
    finally:
        worker.rollback()
        _delete(reader)
