# tests/service/test_blocking_stops_what_is_in_flight.py
"""Blocking an installation stops the work that was already accepted for it.

🔴 `blocked` WAS A DECISION WITH NO REACH PAST THE FRONT DOOR. Setting the status ran one
`UPDATE installations` and nothing else, and `installations.status` is read at exactly four
places — the allowlist (`webhook.py`), the merge stamp, Paddle's credit and the console's
top-up. Never in the handler, the worker, the queue or the engine.

So everything already through the door kept going. `queue._CLAIM`'s only predicate is
`state = 'pending'` with no join to `installations`, `_refuse_if_capped` asked
`out_of_money` and `caps_for` alone, and `reserve_engine_run` counted `engine_runs` — so an
operator blocking an account with a queue behind it (an abusive burst, a customer who asked
to stop, a payment dispute) watched every one of those deliveries clone the repository, pay
the model and post a comment. Blocking is OUR concept: GitHub still mints the token, so
nothing downstream refuses on its own.

TWO HALVES, AND NEITHER IS ENOUGH ALONE:

  - THE TRANSITION, in `records.set_status`, so the panel and `diffox-installations` both
    get it: what is still `pending` becomes `not_allowed`, which is the state the front door
    would have written and the one `queue.claim_next` cannot see. Releasable again by
    `release_waiting` when the account is un-blocked, which is what makes it the right state
    rather than a deletion.
  - THE IN-FLIGHT WINDOW, in `handler._refuse_if_capped`: a delivery CLAIMED before the
    block lands is already out of the queue's reach, so the worker re-reads the status on
    the claim's own connection before it clones and before it spends.
"""
from __future__ import annotations

import base64
import json
import os
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import handler, panel as panel_mod, records
from diffox.service.identity import ReviewTarget
from diffox.service.settings import Settings
from diffox.service.states import STATE_NOT_ALLOWED, STATE_PENDING
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

TOKEN = "op-token"
FORM = panel_mod.admin_form_token(TOKEN)

#: 🔴 FILE-UNIQUE IDS, BECAUSE A TEST DATABASE ACCUMULATES COMMITTED ROWS.
#: `webhook_deliveries` is one of the two tables no rollback takes back (see
#: `conftest._COMMITTED_TABLES`), so an id shared with another file is a coupling nobody
#: declared — and the randomised-order job finds it as a `UniqueViolation` on whichever
#: order runs first.
_INST = 730001
_D = "blocking-stops-"


def _settings(**over):
    # THE SCRATCH DATABASE WHEN THERE IS ONE. `_refuse_if_capped(reserve=True)` opens a
    # SECOND connection from this URL — deliberately, so the reservation is not counted
    # inside the claim's own long transaction — and a placeholder URL there fails the
    # connect rather than the assertion. `conftest._migrated_connection` sets the
    # variable and says why it has to travel out of band.
    base = dict(database_url=os.environ.get("DIFFOX_TEST_SCRATCH_URL", "postgresql:///x"),
                webhook_secret="w", app_id="1", admin_token=TOKEN)
    base.update(over)
    return Settings(**base)


def _connect(conn):
    @contextmanager
    def _open():
        yield conn
    return _open


def _client(conn):
    app = FastAPI()
    panel_mod.mount_panel(app, _settings(), connect=_connect(conn))
    return TestClient(app, raise_server_exceptions=False)


def _auth():
    return {"Authorization": "Basic " + base64.b64encode(f"op:{TOKEN}".encode()).decode()}


def _install(conn, installation_id=_INST, *, status="allowed", balance=None):
    conn.execute("INSERT INTO installations (installation_id, account_login, status) "
                 "VALUES (%s, %s, %s)", (installation_id, "acme", status))
    if balance is not None:
        ledger_before.credit(conn, installation_id, balance)


def _accepted(conn, delivery_id, *, pr=7, installation=_INST, state=STATE_PENDING,
              action="synchronize", draft=False):
    """A delivery as the front door PROMOTED it: `pending`, with `installation_id` in the
    column — `webhook._queue` writes the state and the id in one statement, and the fair
    claim reads the column and never the body.

    🔴 `action` AND `draft` ARE WRITTEN BECAUSE `release_waiting` READS THEM, and a body
    without them is a shape GitHub never sends: every `pull_request` payload carries both,
    and `_decide` step 2 writes the `action` COLUMN on every delivery before anything
    decides anything. Omitting them made this file's un-block test pass for the wrong
    reason — the release it asserts would have found nothing routable to hand back. The
    same is true of `head.repo` now that `route_of` reads it to tell a fork from this
    installation's own branch.
    """
    body = json.dumps({
        "action": action,
        "installation": {"id": installation},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": pr, "draft": draft,
                          "head": {"sha": f"sha-{pr}", "repo": {"full_name": "acme/api"}}},
    }).encode()
    conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, state, "
        "  installation_id, signature_ok, received_at) "
        "VALUES (%s, 'pull_request', %s, 'review', %s, %s, %s, true, now())",
        (delivery_id, action, body, state, installation))


def _states(conn):
    """Only THIS file's deliveries. A whole-table query would answer about rows other test
    files committed — the shape `CLAUDE.md` names: scope the query to the rows the test
    wrote."""
    with conn.cursor() as cur:
        cur.execute("SELECT delivery_id, state FROM webhook_deliveries "
                    "WHERE delivery_id LIKE %s ORDER BY delivery_id", (_D + "%",))
        return dict(cur.fetchall())


# --- half one: the transition ------------------------------------------------------

def test_BLOCKING_stops_the_deliveries_already_waiting_to_be_claimed(db):
    """🔴 THE ONE AN OPERATOR THINKS THEY ARE BUYING. `queue._CLAIM` selects on the state
    alone, so a queue accepted while the account was `allowed` outlives the block: every row
    is cloned, paid for and commented on after the operator shut the account off."""
    _install(db)
    _accepted(db, _D + "1", pr=7)
    _accepted(db, _D + "2", pr=9)

    records.set_status(db, _INST, "blocked")

    assert _states(db) == {_D + "1": STATE_NOT_ALLOWED, _D + "2": STATE_NOT_ALLOWED}


def test_the_block_is_invisible_to_the_claim_and_RELEASABLE_when_it_is_lifted(db):
    """WHY `not_allowed` AND NOT A DELETION. It is the state the front door itself would
    have written, `queue.installations_with_pending` stops offering the installation a slot,
    and `release_waiting` can hand the newest one back if the operator changes their mind —
    which a deleted row could not do."""
    from diffox.service.queue import installations_with_pending

    _install(db)
    _accepted(db, _D + "1", pr=7)

    records.set_status(db, _INST, "blocked")
    assert _INST not in installations_with_pending(db)

    records.set_status(db, _INST, "allowed")
    assert records.release_waiting(db, _INST) == 1
    assert _INST in installations_with_pending(db)


def test_ANOTHER_TENANTS_queue_is_left_alone(db):
    """The floor, and it is not decoration: an UPDATE without the `installation_id`
    predicate would stop the whole fleet's work on one operator's click."""
    _install(db)
    _install(db, 730002)
    _accepted(db, _D + "ours", pr=7, installation=_INST)
    _accepted(db, _D + "theirs", pr=8, installation=730002)

    records.set_status(db, _INST, "blocked")

    assert _states(db)[_D + "theirs"] == STATE_PENDING


def test_a_delivery_a_WORKER_IS_HOLDING_is_not_taken_out_from_under_it(db):
    """`claimed` is a worker's row RIGHT NOW, and rewriting its state would make the
    settlement it is about to write land on a row that says something else. That window is
    closed on the worker's own side, by `_refuse_if_capped` below."""
    _install(db)
    _accepted(db, _D + "held", pr=7, state="claimed")

    records.set_status(db, _INST, "blocked")

    assert _states(db)[_D + "held"] == "claimed"


def test_moving_to_PENDING_or_ALLOWED_stops_NOTHING(db):
    """Only the refusal reaches the queue. `pending` is where a row starts and `allowed` is
    the admission — stopping work on either would undo `release_waiting` in the same
    transaction that ran it."""
    _install(db)
    _accepted(db, _D + "1", pr=7)

    records.set_status(db, _INST, "pending")
    assert _states(db)[_D + "1"] == STATE_PENDING
    records.set_status(db, _INST, "allowed")
    assert _states(db)[_D + "1"] == STATE_PENDING


def test_the_stopped_deliveries_are_STAMPED_as_processed(db):
    """`processed_at` is what tells "decided" from "still in the pipe" for every reader of
    the journal — `reconcile.scan_stranded` reports a row by state WITH an age beside it,
    and a decided row with no timestamp reads as one that has been sitting there."""
    _install(db)
    _accepted(db, _D + "1", pr=7)

    records.set_status(db, _INST, "blocked")

    stamped = db.execute("SELECT processed_at IS NOT NULL FROM webhook_deliveries "
                         "WHERE delivery_id = %s", (_D + "1",)).fetchone()[0]
    assert stamped is True


def test_the_PANEL_route_stops_them_too(db):
    """THE DOOR AN OPERATOR ACTUALLY USES. The transition lives in `records.set_status`
    precisely so the panel and `diffox-installations` cannot disagree about what blocking
    means.

    `confirm` SINCE 2026-09-18: the route refuses a block that does not name the account
    (`test_a_block_asks_before_it_lands.py`), so what this test drives is the door an
    operator now goes through rather than the one it used to. What it asserts — that the
    accepted delivery stops — is unchanged.
    """
    _install(db)
    _accepted(db, _D + "1", pr=7)

    r = _client(db).post(f"/admin/i/{_INST}/status",
                         data={"token": FORM, "status": "blocked", "confirm": "acme"},
                         headers=_auth(), follow_redirects=False)

    assert r.status_code == 303
    assert _states(db)[_D + "1"] == STATE_NOT_ALLOWED


# --- half two: the in-flight window -------------------------------------------------

def _target(installation_id=_INST):
    return ReviewTarget(installation_id=installation_id, repo="acme/api", pr=7,
                        head_sha="sha-7", base_ref="main")


def _review_row(conn, installation_id=_INST):
    return records.remember_review(
        conn, records._ReviewKey(installation_id=installation_id, repo="acme/api", pr=7,
                                 head_sha="sha-7"))


def _refuse(conn, *, reserve=False, delivery_id="d-blocking", own_key=True):
    """`_refuse_if_capped` with every surface handed in as a fake that RECORDS. `status`
    and `notice` raise nothing and remember nothing but the call, so a refusal that decided
    to write to GitHub would show up here as a call rather than as silence.

    `delivery_id` IS REQUIRED BY THE GATE AND SO IT IS PASSED. It names a delivery that has
    spawned no engine run, so the paid ending in the key arm is not reachable from here
    — which is what these tests want: they are about the STANDING and the CEILINGS, and a
    refund arriving in the middle of one would be a different subject.

    `own_key` IS TRUE UNLESS A TEST SAYS OTHERWISE: every review runs on its account's own key (step 6 of the own-key
    program), so the key arm, which answers before the ceilings, is satisfied for the tests that are not about it.
    """
    said: list = []
    review_id = _review_row(conn)
    refused = handler._refuse_if_capped(
        conn, _target(), review_id=review_id,
        token="ghs_x",
        status=lambda target, **kw: said.append(("status", kw.get("description"))),
        settings=_settings(daily_review_cap=50), lang="en", reserve=reserve,
        notice=lambda target, **kw: said.append(("notice", kw.get("kind"))),
        delivery_id=delivery_id, own_key=own_key)
    return refused, review_id, said


def _settled(conn, review_id):
    return conn.execute("SELECT funnel->>'settled' FROM reviews WHERE review_id = %s",
                        (review_id,)).fetchone()[0]


def test_a_BLOCKED_installation_with_money_and_headroom_is_STILL_REFUSED(db):
    """🔴 THE WINDOW A CLAIM HOLDS OPEN. The delivery left the queue while the account was
    `allowed`; the block landed a second later. Nothing on this path asked, so the review
    ran — funded, under the cap, and against an account the operator had just shut off."""
    _install(db, balance="10.00")
    records.set_status(db, _INST, "blocked")

    refused, review_id, _said = _refuse(db)

    assert refused is True, "a blocked installation was cloned and reviewed"
    assert _settled(db, review_id) == "not_allowed"


def test_the_refusal_lands_BEFORE_the_ENGINE_RUN_IS_RESERVED(db):
    """The second call site is the one where the model spend leaves and it is the one that
    takes the slot. A refusal after `reserve_engine_run` would have spent a day's headroom
    on a review that never ran."""
    _install(db, balance="10.00")
    records.set_status(db, _INST, "blocked")

    refused, _review_id, _said = _refuse(db, reserve=True)

    assert refused is True
    reserved = db.execute("SELECT count(*) FROM engine_runs WHERE installation_id = %s",
                          (_INST,)).fetchone()[0]
    assert reserved == 0, "a blocked installation burned a run out of its own ceiling"


def test_a_PENDING_installation_is_refused_by_the_same_read(db):
    """The gate asks `= 'allowed'` and not `<> 'blocked'`, for the reason `webhook`'s
    allowlist does: a value outside the three it knows is not a new policy, it is a gate
    that can no longer fire."""
    _install(db, status="pending", balance="10.00")

    refused, review_id, _said = _refuse(db)

    assert refused is True
    assert _settled(db, review_id) == "not_allowed"


def test_an_ALLOWED_installation_with_money_and_headroom_still_passes(db):
    """The positive control, and without it this whole gate could be a `return True`."""
    _install(db, balance="10.00")

    refused, review_id, said = _refuse(db)

    assert refused is False, said
    assert _settled(db, review_id) is None


def test_an_installation_with_NO_ROW_AT_ALL_is_not_this_gates_business(db):
    """🔴 THE OTHER GATE ALREADY OWNS THIS ONE, and the balance gate's docstring (`out_of_money`, gone since cleanup 8b)
    said so about the same question: the allowlist refuses a delivery whose
    installation has no row, and two gates answering one question differently is how a
    delivery gets refused for the wrong reason. A `None` read as "not allowed" here would
    also be a second authority on a fact `webhook` already settled — and it is the reading
    that turns a fixture without an `installations` row into a refusal.
    """
    refused, review_id, _said = _refuse(db)

    assert refused is False
    assert _settled(db, review_id) is None


def test_the_KEY_is_the_first_answer_for_an_ALLOWED_account(db):
    """The order is not arbitrary: an account that stores no key of its own must be told THAT and not something about its
    standing or a ceiling, so the status read goes in front of nothing it would mislabel. An empty meter too, which the
    balance arm answered until the balance left (step 6 of the own-key program)."""
    _install(db, balance="0")

    refused, review_id, said = _refuse(db, own_key=False)

    assert refused is True
    assert _settled(db, review_id) == "no_key"
    assert ("notice", "no_key") in said, said
