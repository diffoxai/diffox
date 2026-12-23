"""Approval before anything runs: an installation waits until the operator lets it in. Since step 6 of the own-key program
(PR 4) no amount is read and no credit comes with an admission, and since cleanup 8b no admission starts a meter either:
the account's own key is what then makes reviews run (`test_the_panels_speak_of_the_key.py`).

The operator's one hand (`/admin/i/{id}/approve`), a plain "Allow" landing in one transaction, and the waiting list the
fleet page shows.
"""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel as panel_mod
from diffox.service.settings import Settings
from tests.service import operator_door
from diffox.service.states import STATE_NOT_ALLOWED
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

FORM = operator_door.FORM


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1", **operator_door.SETTINGS)
    base.update(over)
    return Settings(**base)


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _client(conn):
    operator_door.opened(conn)
    app = FastAPI()
    panel_mod.mount_panel(app, _settings(), connect=_connect(conn))
    return TestClient(app, raise_server_exceptions=False)


def _auth():
    return operator_door.auth()


def _install(db, iid=42, login="acme", status="pending"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, %s)",
               (iid, login, status))


def _status(db, iid=42):
    return db.execute("SELECT status FROM installations WHERE installation_id = %s", (iid,)).fetchone()[0]


#: What the key's admission tests walk with (`test_one_gate_holds_keyless_work`, `test_an_own_key_is_not_held_by_its_balance`):
#: one pull request that waited.
_WAITING = "approve-before-money-waiting"


def _waiting(db, delivery_id=_WAITING, *, iid=42, repo="acme/api", pr=3,
             action="synchronize", draft=False):
    """A pull request the front door refused while the installation was pending.

    THE BODY IS `route_of`-SHAPED — an `action`, a `draft` and now `head.repo` — because
    `release_waiting` asks `route_of` about it, and `route_of` reads `head.repo.full_name`
    to tell a fork from this installation's own branch. A body without them is one GitHub
    never sends.
    """
    body = json.dumps({
        "action": action,
        "installation": {"id": iid},
        "repository": {"full_name": repo},
        "pull_request": {"number": pr, "draft": draft,
                          "head": {"sha": "sha-a", "repo": {"full_name": repo}}},
    }).encode()
    db.execute(
        "INSERT INTO webhook_deliveries "
        "  (delivery_id, event, action, body, state, signature_ok, received_at) "
        "VALUES (%s, 'pull_request', %s, %s, %s, true, now())",
        (delivery_id, action, body, STATE_NOT_ALLOWED))


def _delivery_state(db, delivery_id=_WAITING):
    return db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s",
                      (delivery_id,)).fetchone()[0]


def test_approve_needs_the_form_token_and_a_real_installation(db):
    _install(db)
    c = _client(db)
    assert c.post("/admin/i/42/approve", data={"amount": "1"}, headers=_auth(), follow_redirects=False).status_code == 403
    assert c.post("/admin/i/999/approve", data={"token": FORM, "amount": "1"}, headers=_auth(),
                  follow_redirects=False).status_code == 404
    assert _status(db) == "pending"


def test_the_waiting_account_is_approved_with_the_one_hand_where_the_overview_points(db):
    """THE OVERVIEW'S WAITING LIST WENT (premium panels S4, Task 8): its "Önce bunlara bak" row points at Müşteriler's
    pending list, whose waiting row carries the one hand — Onayla, which opens its dialog on the list itself (Task 11),
    the approve form with no amount — and says how many pull requests wait (Task 10)."""
    _install(db, 42, "acme", "pending")
    _install(db, 43, "northwind", "allowed")
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at) VALUES "
               "('d-w', 'pull_request', convert_to('{\"installation\":{\"id\":42}}', 'UTF8'), 'not_allowed', now())")
    overview = _client(db).get("/admin", headers=_auth()).text
    first = overview.split('id="ops-h-first"', 1)[1].split("</section>", 1)[0]
    assert 'href="/admin/installations?status=pending"' in first, "the priority row points at the approvals"
    assert "1 pull request queued" in first, "one pull request waiting"
    assert 'action="/admin/i/42/approve"' not in overview, "the overview draws no form of its own"
    page = _client(db).get("/admin/installations?status=pending", headers=_auth()).text
    row = page.split('<tr data-href="/admin/i/42"', 1)[1].split("</tr>", 1)[0]
    assert 'href="#approve-42" aria-haspopup="dialog"' in row and "1 pull request waiting" in row
    assert '<tr data-href="/admin/i/43"' not in page, "an admitted installation does not wait"
    dialog = page.split('<dialog class="dlg" id="approve-42"', 1)[1].split("</dialog>", 1)[0]
    assert 'action="/admin/i/42/approve"' in dialog and 'name="amount"' not in dialog, "the approve form Onayla opens"
    assert 'id="approve-43"' not in page, "and none for the admitted one"


# --- AND BOTH HALVES OF AN ADMISSION LAND TOGETHER OR NOT AT ALL --------------------

def _one_shot(conn):
    """An opener that answers the door and the FIRST caller behind it and refuses every one
    after, plus the tally of how many times it was asked. The door reads the operator's
    session on a connection it gives back before the route opens its own (`panel._guard`).

    🔴 THE ROUTE'S SECOND CONNECTION IS THE WHOLE DEFECT AND A COUNT IS NOT THE ASSERTION. The
    tally names WHY the state came out consistent; what these tests assert is the state
    itself, because a fix that opened two connections and happened to survive would still
    be reviewing for free the first time the database blinked between them.
    """
    calls = []

    @contextmanager
    def _open():
        calls.append(len(calls) + 1)
        if len(calls) > 2:
            raise RuntimeError("the route's second connection could not be opened")
        yield conn

    operator_door.opened(conn)
    return _open, calls


def _panel(opener):
    app = FastAPI()
    panel_mod.mount_panel(app, _settings(), connect=opener)
    return TestClient(app, raise_server_exceptions=False)


def test_ALLOW_lands_in_ONE_transaction_and_starts_no_meter(db):
    """`_set_status` committed the status UPDATE on one connection and the meter's start + `release_waiting` on a second,
    so a failure between them left the installation admitted with no ledger row while a balance still gated reviews.
    `_approve` next door already did both halves on one connection and is the shape this follows. No admission starts a
    meter since cleanup 8b of the own-key program, so the row it lands is the status alone: no ledger row at all.
    """
    _install(db)
    opener, calls = _one_shot(db)

    r = _panel(opener).post("/admin/i/42/status", data={"token": FORM, "status": "allowed"},
                            headers=_auth(), follow_redirects=False)

    assert calls == [1, 2], f"the door's read, then the whole admission on one: {calls}"
    assert r.status_code == 303 and _status(db) == "allowed", "control: the allow landed"
    assert ledger_before.balance(db, 42) is None, "allowing must not start a meter"
    assert db.execute("SELECT count(*) FROM balance_events WHERE installation_id = 42").fetchone()[0] == 0


def test_a_STATUS_WRITE_for_an_installation_that_does_not_exist_is_still_404(db):
    """The floor `records.set_status` changes the shape of: it RAISES `UnknownInstallation`
    where the hand-written UPDATE answered `rowcount = 0`, and the route still owes the
    operator a 404 rather than a 500."""
    opener, calls = _one_shot(db)

    r = _panel(opener).post("/admin/i/999/status", data={"token": FORM, "status": "allowed"},
                            headers=_auth(), follow_redirects=False)

    assert r.status_code == 404, r.text
    assert calls == [1, 2], calls
