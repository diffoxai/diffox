""""Yeniden dene" never waits on a worker's claim, and two hands on one row move it once (premium panels S4, Task 6;
Review Focus 1).

A STALE TAB PRESSES "YENİDEN DENE" ON A ROW A WORKER HAS JUST CLAIMED. The claim is uncommitted, so the panel reads the
row `pending` — and `queue.requeue` locks only a row it reads `failed`, which no worker holds, so it answers "nothing
moved" at once instead of queueing behind a review for minutes (the panel's connections carry no statement ceiling).
TWO OPERATORS PRESS AT ONCE: the second waits only for the first's short transaction, then reads the row it left and
finds nothing to move.

COMMITTED ROWS, SO A FILE OF ITS OWN (the plan's Mechanics): two connections must see the same deliveries, which only a
commit gives them. The ids come from a block grepped unused across `tests/`, the SENDER too — never `test_webhook`'s
4242, the cast's. The installation is admitted (`records.approve`, no credit), each delivery is on a pull
request of its own (a second delivery of one head is a `duplicate`), and every table the front door, the admission and
the requeue write is cleared by installation id in the `finally`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading

import psycopg
import pytest

from diffox.service import queue, records, webhook
from diffox.service.settings import Settings
from tests.service.test_webhook import _installation, _pr

pytestmark = pytest.mark.usefixtures("_database_gate")

#: The block: the installation, the person who installed it, its GitHub account and the App's own bot.
_IID, _SENDER, _ACCOUNT, _BOT = 9_447_001, 9_447_002, 9_447_003, 9_447_004
_SECRET = "requeue"
#: The front door as the cast's seed runs it: signup closed, so an installation is recorded and waits for a hand.
_SETTINGS = Settings(database_url="postgresql://unused/unused", webhook_secret=_SECRET, app_id="1", open_signup=False)
_REPO = "requeue/web"
_GUIDS = ("rq-install", "rq-1", "rq-2")
#: How long a statement may wait before it is cancelled: a wait becomes a failure, never a hang.
_CEILING_MS = 2000


def _deliver(conn, delivery_id: str, event: str, payload: dict) -> webhook.Decision:
    """`payload` through the front door, signed, on `conn` — which the front door commits."""
    body = json.dumps(payload).encode("utf-8")
    signature = "sha256=" + hmac.new(_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return webhook.handle(conn, _SETTINGS, delivery_id=delivery_id, event=event, signature=signature, body=body,
                          our_bot_id=_BOT, our_mention="@requeue")


def _commit_failed(conn) -> tuple[str, str]:
    """An installation admitted without the signup credit, then one delivery on each of two pull requests, written by
    the front door and then given up on — `state = 'failed'`, `attempts = MAX_ATTEMPTS`, `processed_at` set, the row
    `queue._RELEASE_FAILED` leaves — all committed."""
    installed = _installation(_IID, login="requeue", account_id=_ACCOUNT)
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
    conn.execute("UPDATE webhook_deliveries SET state = %s, attempts = %s, processed_at = now(), "
                 "last_error = 'GitHub 401 at post()' WHERE delivery_id = ANY(%s)",
                 (queue.STATE_FAILED, queue.MAX_ATTEMPTS, list(_GUIDS[1:])))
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


def test_a_requeue_never_waits_on_a_claimed_row(another_connection):                       # Review Focus 1
    writer, worker = another_connection(), another_connection()
    try:
        held, other = _commit_failed(writer)
        assert queue.requeue(writer, held) == queue.Requeued(_IID, queue.MAX_ATTEMPTS)
        writer.commit()
        for conn in (writer, worker):
            conn.execute(f"SET statement_timeout = {_CEILING_MS}")
        assert queue.claim_next(worker, worker="t", installation=_IID).delivery_id == held
        assert queue.requeue(writer, held) is None and queue.requeue_outcome(writer, held) == "queued"
        # A WORKER'S CLAIM DOES NOT STOP ANOTHER ROW: the installation's other failed delivery moves while it is held.
        assert queue.requeue(writer, other) == queue.Requeued(_IID, queue.MAX_ATTEMPTS)
        # CONTROL: a lock over the claimed row whatever its state does wait, and the ceiling turns the wait into a
        # failure — so the answers above came back at once because nothing was waited for, not because nothing could.
        # In the same transaction: a rollback would take the session's `SET` with it, and the control would hang.
        with pytest.raises(psycopg.errors.QueryCanceled):
            writer.execute("SELECT 1 FROM webhook_deliveries WHERE delivery_id = %s FOR UPDATE", (held,))
    finally:
        worker.rollback()                         # a claim a failed assertion left open would hold the rows `_delete` takes
        _delete(writer)


def test_two_hands_on_one_failed_row_move_it_once(another_connection):                     # Review Focus 1
    first, second = another_connection(), another_connection()
    late = None
    try:
        guid, _other = _commit_failed(first)
        second.execute(f"SET statement_timeout = {_CEILING_MS}")
        assert queue.requeue(first, guid) == queue.Requeued(_IID, queue.MAX_ATTEMPTS)          # held, not yet committed
        answer: list = []
        late = threading.Thread(target=lambda: answer.append(queue.requeue(second, guid)))
        late.start()
        late.join(timeout=0.5)
        assert late.is_alive(), "the second hand did not wait for the first's lock"           # control: it is waiting
        first.commit()
        late.join(timeout=_CEILING_MS / 1000)
        assert answer == [None] and queue.requeue_outcome(second, guid) == "queued"
        second.commit()
        assert first.execute("SELECT state, attempts FROM webhook_deliveries WHERE delivery_id = %s",
                             (guid,)).fetchone() == (queue.STATE_PENDING, 0)
    finally:
        first.rollback()                  # let a waiting second hand through before it is asked to give its lock back
        if late is not None:
            late.join(timeout=_CEILING_MS / 1000)
        second.rollback()
        _delete(first)
