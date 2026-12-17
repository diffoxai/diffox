"""What POSTGRES does when two workers reach for the same delivery.

A SKIP IS HONEST AND A MOCK IS NOT, which is `tests/service/conftest.py`'s argument for
the database fixture and is sharper here than anywhere else in this package: every claim
these tests make is a claim about `FOR UPDATE SKIP LOCKED`, about what a row lock does
when the backend holding it is killed, and about when a transaction's writes become
visible to another connection. A fake would assert what the author believes Postgres
does, and that belief is the thing under test.

THESE TESTS OPEN THEIR OWN CONNECTIONS AND DO NOT USE THE `db` FIXTURE. That fixture is
one connection whose every write is rolled back, which is right for a constraint test and
cannot express this subject at all: a claim is only interesting while a SECOND connection
is trying to take the same row, and a claim that is never committed cannot be released.
So the rows are seeded and read back on an autocommit connection, the workers get real
separate connections, and the table is emptied at both ends of every test.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
# `diffox.service.webhook` imports FastAPI at module scope, and two of the tests below
# drive the real handler rather than a row they imagined — so the extra that carries it
# is asked for by name, beside the driver, instead of failing at collection.
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import queue as queue_module  # noqa: E402
from diffox.service import webhook  # noqa: E402 - after the importorskip, on purpose
from diffox.service.queue import (  # noqa: E402 - after the importorskip, on purpose
    MAX_ATTEMPTS,
    RETRY_SPACING_S,
    STATE_CLAIMED,
    STATE_DONE,
    STATE_FAILED,
    Later,
    Outcome,
    UnknownDelivery,
    MAX_SLOTS,
    claim_next,
    claim_next_fairly,
    installations_with_pending,
    release,
)
from diffox.service.settings import Settings  # noqa: E402 - same reason
from diffox.service.states import STATE_NO_KEY, TIER_REVIEW  # noqa: E402 - same reason
from diffox.service.webhook import (  # noqa: E402 - same reason
    STATE_FORGED,
    STATE_NO_TRIGGER,
    STATE_PENDING,
    STATE_RECEIVED,
)

#: The bound that turns the `SKIP LOCKED` mutation from a HANG into a reported failure.
#:
#: Remove `SKIP LOCKED` from `claim_next` and the second worker no longer skips the row
#: the first one holds — it QUEUES BEHIND IT, and since the first worker's transaction
#: stays open for the length of a review, "waits for the lock" and "waits forever" are
#: the same thing from the suite's point of view. A test that hangs reports nothing and
#: blocks every test after it, so the timeout is what makes the mutation visible. It is
#: deliberately NOT in `claim_next`: a lock timeout there would swallow the same defect
#: in production, where the answer is that `SKIP LOCKED` means we never wait at all.
LOCK_TIMEOUT_MS = 2_000

#: How long to wait for a killed backend to actually be gone. `pg_terminate_backend`
#: RETURNS AS SOON AS THE SIGNAL IS SENT, not when the backend has finished dying, so
#: claiming immediately after it returns is a race that would pass or fail on machine
#: speed. The test waits for the pid to leave `pg_stat_activity` instead of sleeping a
#: number somebody guessed.
TERMINATE_DEADLINE_S = 5.0

#: The key the two tests that drive the real front door share with it. NOT A SECRET AND
#: IT SAYS SO: an HMAC is keyed on whatever the two sides agree on, so a test key proves
#: exactly what a real one would, and a real one in a test file is the leak `CLAUDE.md`
#: refuses arriving through the door nobody watches.
SECRET = "not-a-real-secret"

#: The installation `_seed` files a row under when a test does not name one.
#:
#: A REAL ID AND NOT `None`, because after `installation_id` became a column every row
#: the front door queues carries one — `webhook.handle` resolves it before it promotes
#: anything to `pending`. A seed defaulting to NULL would be the same defect the `_seed`
#: docstring below already carries a 🔴 about: a fixture shaped like something the front
#: door does not write. A test that wants the pre-column shape passes
#: `installation=None` and says so.
SEEDED_INSTALLATION = 1_000


def _ago(seconds: float) -> datetime:
    """A `received_at` in the past, timezone-aware because the column is timestamptz."""
    return datetime.now(timezone.utc) - timedelta(seconds=seconds)


def _seed(
    admin: Any,
    delivery_id: str,
    *,
    received_at: datetime,
    state: str = STATE_PENDING,
    attempts: int = 0,
    installation: "int | None" = SEEDED_INSTALLATION,
    kind: "str | None" = None,
    not_before: "datetime | None" = None,
) -> None:
    """One delivery row in a state this test names outright.

    The body is real bytes and not a placeholder string because the column is `bytea` and
    a worker reads it back to recompute the route from the same bytes that were signed.

    🔴 THE DOCSTRING SAID "written the way `/webhook` writes one: body first, decided
    later" AND THAT WAS THE FIXTURE ASSERTING THE DEFECT. `/webhook` writes a row with
    `state = 'received'` and `signature_ok` NULL and promotes it only once every check
    has passed; a seed defaulting to `pending` is what a PROMOTED row looks like, which
    is the right shape for the claim tests and is not the front door's INSERT. What the
    front door actually writes is now driven through `webhook.handle` itself in the two
    tests below, so no test here has to imagine it.
    """
    admin.execute(
        "INSERT INTO webhook_deliveries "
        "(delivery_id, event, body, state, attempts, received_at, installation_id, "
        "kind, not_before) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            delivery_id,
            "pull_request",
            b'{"action": "opened"}',
            state,
            attempts,
            received_at,
            installation,
            kind,
            not_before,
        ),
    )


def _row(admin: Any, delivery_id: str) -> dict:
    got = admin.execute(
        "SELECT state, attempts, claimed_by, last_error, processed_at "
        "FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery_id,),
    ).fetchone()
    assert got is not None, f"no row for {delivery_id}"
    return {
        "state": got[0],
        "attempts": got[1],
        "claimed_by": got[2],
        "last_error": got[3],
        "processed_at": got[4],
    }


def _let_the_wait_pass(admin: Any, delivery_id: str, *, short_by_s: int = 0) -> None:
    """Age the row's last handout until its retry is due — or `short_by_s` short of it.

    THE CLOCK IS MOVED AND NOT THE CONSTANT. Patching `RETRY_SPACING_S` to zero would
    make every retry test pass against a queue with no wait in it at all, which is the
    defect; backdating `claimed_at` is what a wait that has really elapsed looks like on
    the row, and it is derived from the constant so the two cannot drift.
    """
    admin.execute(
        "UPDATE webhook_deliveries "
        "SET claimed_at = now() - make_interval(secs => %s * attempts + 1 - %s) "
        "WHERE delivery_id = %s",
        (RETRY_SPACING_S, short_by_s, delivery_id),
    )


@pytest.fixture
def worker(admin: Any, _scratch_database: str) -> Iterator[Callable[[], Any]]:
    """Hands out worker connections, and closes them after the table is emptied.

    IT DEPENDS ON `admin` SO THAT IT TEARS DOWN FIRST. A worker connection that is still
    holding a claim holds a row lock, and `admin`'s closing `DELETE` would block on it
    for as long as the fixture stayed open — pytest tears fixtures down in reverse setup
    order, so naming `admin` here is what orders the two.
    """
    opened: list[Any] = []

    def _open() -> Any:
        conn = psycopg.connect(_scratch_database)
        conn.execute(f"SET lock_timeout = {LOCK_TIMEOUT_MS}")
        # COMMITTED, because `SET` without `LOCAL` is still transactional: a later
        # rollback on this connection would put the timeout back to 0 and the mutation
        # would hang again, in a test that looked like it had a timeout.
        conn.commit()
        opened.append(conn)
        return conn

    try:
        yield _open
    finally:
        for conn in opened:
            conn.close()


@pytest.fixture
def front_door(admin: Any, _scratch_database: str) -> Iterator[Any]:
    """The connection `webhook.handle` runs on, opened by the test that owns it.

    A CONNECTION OF ITS OWN AND NOT `admin`'s: the handler commits once per step that
    decides something and `admin` is autocommit, so sharing one would erase the commit
    boundary these two tests are entirely about.

    `lock_timeout` FOR `LOCK_TIMEOUT_MS`'S OWN REASON, ONE SIDE OVER. If a worker ever
    claims a row the front door has not finished with, the front door's next UPDATE
    queues behind that claim's row lock — and the claim is held for the length of a
    review, so the regression would arrive as a suite that hangs rather than a test that
    reports. It is a bound on the TEST connection and deliberately not in `handle`: the
    production answer is the 5-second `STATEMENT_TIMEOUT_MS` and the 503 it produces,
    which is the very cost being pinned here.

    It DEPENDS ON `admin` so that it is torn down first, exactly as `worker` does: a
    connection still holding a transaction would block `admin`'s closing `DELETE`.
    """
    conn = psycopg.connect(_scratch_database)
    conn.execute(f"SET lock_timeout = {LOCK_TIMEOUT_MS}")
    # Committed, because `SET` without `LOCAL` is still transactional and the handler's
    # own rollback path would otherwise put the bound back to 0.
    conn.commit()
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _settings() -> Settings:
    """Exactly what `handle` reads. `database_url` is never opened — it takes a
    connection — and the cap is the default, because neither test is about the cap."""
    return Settings(
        database_url="postgresql://unused/unused",
        webhook_secret=SECRET,
        app_id="1",
    )


def test_a_delivery_the_front_door_has_not_checked_yet_is_NEVER_claimed(
    admin: Any, worker: Any, front_door: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window between §5.1's first commit and its first decision, claimed from INSIDE.

    🔴 THIS IS THE HOLE THE FIRST VERSION OF THIS FILE DEMONSTRATED RATHER THAN PINNED.
    `handle` INSERTs the raw body and COMMITS before it verifies anything, and every test
    here seeded rows with `signature_ok` NULL and claimed them happily — so nothing said
    that a delivery nobody had checked must not be handed out. It was claimable, and two
    things followed: a worker could run a review, on our bill, for a delivery about to be
    marked `forged`, `not_allowed`, `capped` or `duplicate`; and the front door's own
    settling UPDATE then queued behind the claim's row lock until its statement timeout
    fired, so the handler answered 503 — teaching GitHub the delivery FAILED — and logged
    the delivery as left UNRECORDED while a worker was holding it. (That log line no
    longer says UNRECORDED: `webhook._run` carries the correction and the measurement
    behind it. The window described here is what this test pins, and it is unchanged.)

    THE WINDOW IS ENTERED THROUGH THE REAL HANDLER AND NOT THROUGH A ROW THIS TEST WROTE.
    `verify_signature` is the first thing `handle` calls after that commit, so replacing
    it puts the test exactly there — with the committed row on disk and not one check
    run. A hand-seeded row would prove what the author believes step 1 writes, which is
    the belief under test.
    """
    seen_in_window: list = []
    claimed_in_window: list = []

    def _look_while_the_front_door_is_mid_check(secret, body, signature):
        seen_in_window.append(
            admin.execute(
                "SELECT state, signature_ok FROM webhook_deliveries "
                "WHERE delivery_id = %s",
                ("d-race",),
            ).fetchone()
        )
        claimed_in_window.append(claim_next(worker(), worker="w-in-window"))
        return False

    monkeypatch.setattr(
        webhook, "verify_signature", _look_while_the_front_door_is_mid_check
    )

    decision = webhook.handle(
        front_door,
        _settings(),
        delivery_id="d-race",
        event="pull_request",
        signature="sha256=" + "0" * 64,
        body=b'{"action": "opened"}',
        our_bot_id=None,
    )

    # The row IS there and IS unchecked, which is what makes the refusal below a refusal
    # and not an absence: a test that claimed nothing because there was nothing to claim
    # would pass against any predicate at all.
    assert seen_in_window == [(STATE_RECEIVED, None)]
    assert claimed_in_window == [None], "a worker was handed a delivery nothing had checked"

    # And the front door was never blocked, so the refusal is written and the answer is
    # the 401 the delivery earned rather than a 503 about a database that was fine.
    assert decision.http_status == 401
    assert decision.state == STATE_FORGED
    row = _row(admin, "d-race")
    assert row["state"] == STATE_FORGED
    assert row["processed_at"] is not None
    assert claim_next(worker(), worker="w-after") is None


def test_the_delivery_the_front_door_QUEUED_is_the_one_that_is_claimed(
    admin: Any, worker: Any, front_door: Any
) -> None:
    """The other half: `received` must not be a state deliveries get STUCK in.

    A born state that nothing promotes would close the window by closing the queue, and
    every test in this file would still pass — they seed `pending` by hand. So this one
    runs the whole of §5.1 against a real database, with a real HMAC and an allowlisted
    installation, and claims what came out of it. The body is compared byte for byte
    because that is what the worker recomputes the route from.
    """
    inst = 51_001
    body = json.dumps(
        {
            "action": "opened",
            "installation": {"id": inst},
            "repository": {"full_name": "acme/widgets"},
            "pull_request": {"number": 7, "draft": False,
                             "head": {"sha": "0f0f0f0f", "repo": {"full_name": "acme/widgets"}}},
        }
    ).encode("utf-8")
    signature = (
        "sha256=" + hmac.new(SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    )
    admin.execute(
        "INSERT INTO installations (installation_id, account_login, status) "
        "VALUES (%s, %s, %s)",
        (inst, f"acct-{inst}", "allowed"),
    )
    # ITS OWN KEY, without which the front door holds the pull request for it (`records.held_back`).
    admin.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) "
                  "VALUES (%s, 'anthropic', 'v1.sealed.for-this-test', 'Q7xa')", (inst,))
    try:
        decision = webhook.handle(
            front_door,
            _settings(),
            delivery_id="d-queued",
            event="pull_request",
            signature=signature,
            body=body,
            our_bot_id=None,
        )

        assert decision.http_status == 202
        assert decision.state == STATE_PENDING
        assert _row(admin, "d-queued")["state"] == STATE_PENDING

        claimed = claim_next(worker(), worker="w1")
        assert claimed is not None, "the front door queued work no worker can claim"
        assert claimed.delivery_id == "d-queued"
        assert claimed.body == body
        # WHAT THE WORK IS, READ AND NEVER RECOMPUTED. `route_of` takes the App's handle
        # as a third input and no column holds it, so a worker re-deriving the kind can
        # disagree with the front door about the same bytes — a queued mention read back
        # as a verdict is a customer's review request thrown away behind a `done` row.
        # The front door decided and wrote it down; this is the worker reading it.
        assert claimed.kind == webhook.KIND_REVIEW
        # TRUE and never NULL: the promotion happens after the signature was checked, so
        # a claimed row carries the front door's answer rather than the absence it was
        # born with.
        assert claimed.signature_ok is True
    finally:
        # The delivery rows are `admin`'s to clean; these two are this test's, and they
        # are committed rather than rolled back because `handle` commits.
        admin.execute("DELETE FROM reviews WHERE installation_id = %s", (inst,))
        admin.execute("DELETE FROM installations WHERE installation_id = %s", (inst,))


def test_a_row_written_without_naming_a_state_is_NOT_born_claimable(
    admin: Any, worker: Any
) -> None:
    """The column DEFAULT, asked as a behaviour rather than read out of the catalogue.

    `webhook.handle` names `received` in its own INSERT and does not lean on this — a
    changed DEFAULT reaches no table that already exists, so the default cannot be the
    thing that enforces anything. What it can still do is decide what the NEXT writer's
    insert produces, and a default of `pending` would hand that writer a row a worker
    claims before anybody has checked it. This is the assertion that fails if the default
    goes back, and it is written as an insert-then-claim because "the catalogue says
    'received'" is prose about a configuration and this is the behaviour it configures.
    """
    admin.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body) VALUES (%s, %s, %s)",
        ("d-defaulted", "pull_request", b'{"action": "opened"}'),
    )

    assert claim_next(worker(), worker="w1") is None
    assert _row(admin, "d-defaulted")["state"] == STATE_RECEIVED


def test_two_workers_never_claim_the_same_row(admin: Any, worker: Any) -> None:
    """Two claims, two rows, and the third worker finds nothing left.

    THE FIRST WORKER'S TRANSACTION IS STILL OPEN when the second one claims — that is the
    whole point, because the claim's `state = 'claimed'` write is invisible to anyone else
    until it commits, so the ONLY thing keeping the second worker off the first row is
    `SKIP LOCKED`.
    """
    _seed(admin, "d-old", received_at=_ago(20))
    _seed(admin, "d-new", received_at=_ago(10))

    first = claim_next(worker(), worker="w1")
    second = claim_next(worker(), worker="w2")

    assert first is not None
    assert second is not None
    assert first.delivery_id != second.delivery_id
    assert {first.delivery_id, second.delivery_id} == {"d-old", "d-new"}
    # Both rows are held, so there is nothing left for a third worker to take.
    assert claim_next(worker(), worker="w3") is None


def test_a_claimed_row_is_invisible_to_the_next_claim_until_released(
    admin: Any, worker: Any
) -> None:
    _seed(admin, "d1", received_at=_ago(5))

    w1 = worker()
    claimed = claim_next(w1, worker="w1")
    assert claimed is not None
    assert claimed.delivery_id == "d1"
    assert claimed.attempts == 1
    assert claimed.body == b'{"action": "opened"}'
    assert claimed.event == "pull_request"

    # Held: nobody else sees it.
    w2 = worker()
    assert claim_next(w2, worker="w2") is None

    # A reported failure hands it back, and the row says who had it and what went wrong.
    handed_back = release(
        w1, "d1", Outcome.failed("the installation token could not be minted")
    )
    assert handed_back == STATE_PENDING
    after_failure = _row(admin, "d1")
    assert after_failure["state"] == STATE_PENDING
    # `claimed_by` survives a hand-back deliberately: it says who held it LAST, which is
    # the only trace of the attempt that failed. `state` is the answer to "is it held".
    assert after_failure["claimed_by"] == "w1"
    assert after_failure["last_error"] == "the installation token could not be minted"
    assert after_failure["processed_at"] is None

    # ONCE ITS WAIT IS OVER — `test_a_FAILED_attempt_is_not_handed_out_again_AT_ONCE`
    # is the test of the wait itself.
    _let_the_wait_pass(admin, "d1")
    again = claim_next(w2, worker="w2")
    assert again is not None
    assert again.delivery_id == "d1"
    assert again.attempts == 2
    # The claim IS written to the row — it is just invisible to everybody else until the
    # transaction ends. Read on the claiming connection itself, which is the only place
    # the state can be seen, and is what a `claimed` row means: somebody is holding it
    # right now.
    held = w2.execute(
        "SELECT state, claimed_by FROM webhook_deliveries WHERE delivery_id = %s",
        ("d1",),
    ).fetchone()
    assert held == (STATE_CLAIMED, "w2")

    assert release(w2, "d1", Outcome.done()) == STATE_DONE
    finished = _row(admin, "d1")
    assert finished["state"] == STATE_DONE
    assert finished["processed_at"] is not None
    # 🔴 THE ROW MUST STOP EXPLAINING A FAILURE THAT THE ATTEMPT ABOVE SUPERSEDED. This
    # test already drove the whole sequence — fail, retry, succeed — and asserted only
    # the RETURNED state, so `_RELEASE_DONE` leaving `last_error` in place was invisible
    # here through four rounds of review. The assertion
    # goes in this test rather than a new one precisely because the setup that exposes
    # it was already paid for; a fresh test would have been a second copy of it.
    assert finished["last_error"] is None
    # Done is done: a released-successful row is not work any more.
    assert claim_next(worker(), worker="w3") is None


def test_a_row_its_handler_held_for_the_key_stays_held_and_gets_its_attempt_back(
    admin: Any, worker: Any
) -> None:
    """A delivery the worker refused for the account's own key is held (`records.hold_for_key`), and the
    done-release used to write `done` over the hold — where no key's save reads. The control is a claimed row the handler did
    not hold, on the same statement: it ends `done` and keeps its attempt."""
    from diffox.service import records  # noqa: PLC0415 - imports this module's subject

    _seed(admin, "d-held", received_at=_ago(5), installation=7)
    _seed(admin, "d-plain", received_at=_ago(4), installation=8)
    w = worker()
    held = claim_next(w, worker="w1")
    assert held is not None and held.delivery_id == "d-held" and held.attempts == 1
    assert records.hold_for_key(w, "d-held", 7) is True
    assert release(w, "d-held", Outcome.done()) == STATE_NO_KEY
    after = _row(admin, "d-held")
    assert after["state"] == STATE_NO_KEY and after["attempts"] == 0, after
    assert after["processed_at"] is not None and after["last_error"] is None
    plain = claim_next(w, worker="w1")
    assert plain is not None and plain.delivery_id == "d-plain"
    assert release(w, "d-plain", Outcome.done()) == STATE_DONE
    assert _row(admin, "d-plain")["state"] == STATE_DONE and _row(admin, "d-plain")["attempts"] == 1
    # A ROW NOT CLAIMED BY THIS TRANSACTION IS NOT HELD: the hold is the claim's own ending, never a reach into the queue.
    _seed(admin, "d-waiting", received_at=_ago(3), installation=9)
    assert records.hold_for_key(w, "d-waiting", 9) is False
    w.rollback()
    assert _row(admin, "d-waiting")["state"] == STATE_PENDING


def test_a_worker_that_dies_mid_review_leaves_the_row_claimable_again(
    admin: Any, worker: Any
) -> None:
    """A KILLED backend, never a polite close.

    `conn.close()` would roll the claim back from the CLIENT side and the row would come
    free — and the test would pass without ever having asked the question, because a
    process that crashes closes nothing. `pg_terminate_backend` on the worker's own pid
    is the crash: the server tears the backend down, aborts its transaction and releases
    its locks, and the row becomes claimable because POSTGRES let go of it.
    """
    _seed(admin, "d1", received_at=_ago(5))

    dying = worker()
    claimed = claim_next(dying, worker="w-doomed")
    assert claimed is not None
    assert claimed.attempts == 1

    pid = dying.info.backend_pid
    admin.execute("SELECT pg_terminate_backend(%s)", (pid,))

    deadline = time.monotonic() + TERMINATE_DEADLINE_S
    while time.monotonic() < deadline:
        alive = admin.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (pid,)
        ).fetchone()[0]
        if not alive:
            break
        time.sleep(0.05)
    else:  # pragma: no cover - only on a server that will not kill its own backend
        pytest.fail(f"backend {pid} was still alive {TERMINATE_DEADLINE_S}s after kill")

    # Nothing was released and nothing was reaped, and the work is available again.
    survivor = claim_next(worker(), worker="w-next")
    assert survivor is not None
    assert survivor.delivery_id == "d1"

    # 🔴 AND THE ATTEMPT WENT WITH IT, which is the cost of making the lock the claim and
    # is asserted rather than left to be discovered: the increment was part of the
    # aborted transaction, so a worker that DIES is not counted as having tried. The
    # second claim reads `attempts == 1` and not 2. `queue.MAX_ATTEMPTS` carries the
    # consequence — a delivery that kills its worker every time is bounded by nothing in
    # this module.
    assert survivor.attempts == 1


def test_a_row_that_failed_N_times_stops_being_claimed_and_says_why(
    admin: Any, worker: Any
) -> None:
    _seed(admin, "d1", received_at=_ago(5))
    w = worker()

    state = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        claimed = claim_next(w, worker=f"w{attempt}")
        assert claimed is not None, f"the row stopped being claimable on attempt {attempt}"
        assert claimed.attempts == attempt
        state = release(w, "d1", Outcome.failed(f"clone failed on attempt {attempt}"))
        _let_the_wait_pass(admin, "d1")

    assert state == STATE_FAILED
    assert claim_next(worker(), worker="w-late") is None

    row = _row(admin, "d1")
    assert row["state"] == STATE_FAILED
    assert row["attempts"] == MAX_ATTEMPTS
    # "and says why": the terminal row's only explanation is `last_error`, and a row that
    # stopped being claimed without one is a delivery nobody can account for.
    assert row["last_error"] == f"clone failed on attempt {MAX_ATTEMPTS}"
    assert row["processed_at"] is not None


def test_a_FAILED_attempt_is_not_handed_out_again_AT_ONCE(admin: Any, worker: Any) -> None:
    """🔴 FIVE ATTEMPTS WERE SPENT IN UNDER A SECOND. A failed release wrote `pending`
    and the next poll took the row straight back, so a GitHub answer of 502 that lasted a
    few seconds used the whole of `MAX_ATTEMPTS` before it was over and the delivery
    ended `failed` with nothing on the pull request. `MAX_ATTEMPTS`' own comment says five
    "leaves room for the transient kind"; with no time between them it left none.

    ASKED OF ALL THREE READERS OF "IS THERE WORK", because they must give one answer: a
    list that still named this installation would send a fair claim after a row the
    claim then refuses.
    """
    _seed(admin, "d1", received_at=_ago(5))
    w1 = worker()
    assert claim_next(w1, worker="w1") is not None
    assert release(w1, "d1", Outcome.failed("GitHub answered 502")) == STATE_PENDING

    assert claim_next(worker(), worker="w2") is None
    assert installations_with_pending(admin) == []
    assert claim_next_fairly(worker(), worker="w3") is None
    assert claim_next_fairly(worker(), worker="w4", slots=0) is None
    # NOTHING WAS SPENT BY ASKING: the row is still work, and still on its first attempt.
    waiting = _row(admin, "d1")
    assert (waiting["state"], waiting["attempts"]) == (STATE_PENDING, 1)

    # THE POSITIVE CONTROL FOR THE FOUR `is None` ABOVE: the same row, once its wait has
    # passed, is handed out by the same call and listed by the same query.
    _let_the_wait_pass(admin, "d1")
    assert installations_with_pending(admin) == [SEEDED_INSTALLATION]
    again = claim_next(worker(), worker="w5")
    assert again is not None and (again.delivery_id, again.attempts) == ("d1", 2)


def test_the_wait_GROWS_with_every_failed_attempt(admin: Any, worker: Any) -> None:
    """`RETRY_SPACING_S` for every attempt already made, so the second retry waits twice
    as long as the first: an outage that outlasted one wait is likelier to outlast the
    same wait again than a longer one.

    THE ASSERTION THAT TELLS A GROWING WAIT FROM A FLAT ONE is the `w-flat` line: a row
    with two attempts behind it, one whole spacing after the second, is due under a flat
    wait and is not due here."""
    _seed(admin, "d1", received_at=_ago(5))
    w = worker()

    first = claim_next(w, worker="w")
    assert first is not None and first.attempts == 1
    release(w, "d1", Outcome.failed("GitHub answered 502"))
    _let_the_wait_pass(admin, "d1")

    second = claim_next(w, worker="w")
    assert second is not None and second.attempts == 2
    release(w, "d1", Outcome.failed("GitHub answered 502 again"))

    _let_the_wait_pass(admin, "d1", short_by_s=RETRY_SPACING_S)
    assert claim_next(worker(), worker="w-flat") is None
    _let_the_wait_pass(admin, "d1")
    third = claim_next(worker(), worker="w-due")
    assert third is not None and third.attempts == 3


def test_every_wait_is_over_before_the_scan_calls_the_row_STRANDED() -> None:
    """A delivery pacing its retries is not a stranded one, and `scan_stranded` cannot
    tell them apart: both are `pending` rows of a certain age. So the waits a row can
    serve — one before each attempt after the first — must sum to less than the scan's
    grace. Derived from the three constants, because each lives in a different place and
    a comment beside one of them would be wrong the day another moved."""
    from diffox.service.reconcile import STRANDED_AFTER

    waits = [RETRY_SPACING_S * made for made in range(1, MAX_ATTEMPTS)]
    assert len(waits) == MAX_ATTEMPTS - 1 and min(waits) > 0
    assert sum(waits) < STRANDED_AFTER.total_seconds(), (waits, STRANDED_AFTER)


def test_a_delivery_NOBODY_has_attempted_waits_for_nothing(admin: Any, worker: Any) -> None:
    """THE FLOOR UNDER THE TWO TESTS ABOVE. A wait that applied to every row would pass
    both of them and make a fresh pull request sit for `RETRY_SPACING_S` before anyone
    looked at it. `test_a_worker_that_dies_mid_review_leaves_the_row_claimable_again` is
    the other row that must not wait: a crash rolls its handout back, attempt and all."""
    _seed(admin, "d1", received_at=_ago(0))
    got = claim_next(worker(), worker="w1")
    assert got is not None and got.attempts == 1


def test_claiming_is_oldest_first(admin: Any, worker: Any) -> None:
    """Insertion order is not arrival order, so the test seeds them out of order."""
    _seed(admin, "d-middle", received_at=_ago(20))
    _seed(admin, "d-oldest", received_at=_ago(30))
    _seed(admin, "d-newest", received_at=_ago(10))

    w = worker()
    seen = []
    for _ in range(3):
        claimed = claim_next(w, worker="w1")
        assert claimed is not None
        seen.append(claimed.delivery_id)
        release(w, claimed.delivery_id, Outcome.done())

    assert seen == ["d-oldest", "d-middle", "d-newest"]


def test_a_delivery_that_was_already_decided_is_never_claimed(
    admin: Any, worker: Any
) -> None:
    """`pending` and nothing else.

    `/webhook` writes a state for every decision it makes, and two of them are deliveries
    it REFUSED — a forged signature and an event that triggers nothing. A claim that
    walked any state but `pending` would run a review on a payload the front door already
    rejected, which is the one thing the flat state vocabulary exists to prevent.
    """
    _seed(admin, "d-forged", received_at=_ago(30), state=STATE_FORGED)
    _seed(admin, "d-no-trigger", received_at=_ago(20), state=STATE_NO_TRIGGER)
    _seed(admin, "d-done", received_at=_ago(10), state=STATE_DONE)

    assert claim_next(worker(), worker="w1") is None


def test_a_failure_that_says_nothing_is_refused_at_the_constructor() -> None:
    """A blank reason is the same as no reason, and it is caught where it is written.

    The terminal row explains itself with `last_error` alone; a `failed` outcome carrying
    an empty string writes a row that stopped being claimed for reasons nobody recorded.
    """
    with pytest.raises(ValueError):
        Outcome.failed("")
    with pytest.raises(ValueError):
        Outcome.failed("   ")


def test_releasing_a_delivery_that_is_not_there_raises_rather_than_doing_nothing(
    admin: Any, worker: Any
) -> None:
    """An `UPDATE` matching no row is a silent no-op, and this repository pays for those.

    A worker that finishes a review and files the outcome under an id nothing holds has
    lost the outcome; without this the loss is a statement that returned successfully.
    """
    with pytest.raises(UnknownDelivery):
        release(worker(), "no-such-delivery", Outcome.done())


# ---------------------------------------------------------------------------
# The fairness candidate list. WHY IT IS A SEPARATE READ AND NOT PART OF THE CLAIM:
# putting `pg_try_advisory_xact_lock` inside `_CLAIM`'s `LIMIT 1` subquery holds a lock
# for every row the predicate touched, including the ones it discarded — measured on
# Postgres 16, three candidate rows produced THREE held locks for ONE returned row. So
# the lock has to be taken first, for one named installation, and that needs a list of
# installations to try.
# ---------------------------------------------------------------------------


def test_the_candidate_list_is_OLDEST_WAITING_FIRST(admin: Any, worker: Any) -> None:
    """Fairness has to preserve the order the queue already promises.

    ORDERED BY EACH INSTALLATION'S OLDEST WAITING ROW, and deliberately not by
    installation id: numeric order would let a low id starve a high one for as long as it
    keeps sending work.

    🔴 THE THREE ROWS BELOW ARE THE ONLY REASON THIS TEST CAN SEE THAT. The first draft
    seeded 1001 oldest and asserted `[1001, 1002]` — which `ORDER BY installation_id`
    returns too, so the assertion agreed with the mutation it was written to catch. The
    HIGHER id now waits longest, so id-order gives `[1001, 1002]` and this fails; and
    1002's second, newer row makes `max(received_at)` give `[1001, 1002]` as well, so the
    aggregate is pinned along with the direction. Both mutations were run.
    """
    _seed(admin, "d-old", received_at=_ago(300), installation=1002)
    _seed(admin, "d-mid", received_at=_ago(200), installation=1001)
    _seed(admin, "d-new", received_at=_ago(100), installation=1002)

    assert installations_with_pending(worker()) == [1002, 1001]


def test_a_delivery_the_front_door_has_not_QUEUED_is_not_a_candidate(
    admin: Any, worker: Any
) -> None:
    """The list reads the SAME predicate `claim_next` does, because two predicates for
    "is there work here" are two records of one fact and they can disagree.

    THE SECOND ROW IS THE FLOOR, not decoration: without it this test passes against a
    list that returns nothing at all, which is a fairness lock that stops every review.
    """
    _seed(admin, "d-unchecked", received_at=_ago(300), installation=1003,
          state=STATE_RECEIVED)
    _seed(admin, "d-queued", received_at=_ago(200), installation=1004)

    assert installations_with_pending(worker()) == [1004]


def test_a_row_whose_INSTALLATION_IS_UNKNOWN_is_not_a_candidate(
    admin: Any, worker: Any
) -> None:
    """A NULL `installation_id` cannot be locked, so it is not offered.

    THIS IS A COST AND IT IS SAID OUT LOUD: such a row is never claimed by the fair path
    and sits `pending` until somebody looks. `reconcile.scan_stranded` is what looks —
    a visible ending, and strictly better than claiming it under a lock that names the
    wrong customer or under no lock at all. Nothing the front door writes is shaped like
    this after `installation_id` became a column; `db.backfill_delivery_installation`
    fills in the rows that predate it.
    """
    _seed(admin, "d-unknown", received_at=_ago(300), installation=None)
    _seed(admin, "d-known", received_at=_ago(200), installation=1005)

    assert installations_with_pending(worker()) == [1005]


def test_a_FILTERED_claim_takes_only_that_installations_work(
    admin: Any, worker: Any
) -> None:
    """Lock-first ordering requires this: if the lock was taken for 1002, the claim must
    not take 1001's row — a lock that does not describe the work it guards guards nothing.

    THE OLDEST ROW BELONGS TO THE OTHER INSTALLATION, which is the whole point: an
    unfiltered claim returns `d-1001` here, so a filter that is accepted and ignored
    fails rather than passing by coincidence of ordering.
    """
    _seed(admin, "d-1001", received_at=_ago(300), installation=1001)
    _seed(admin, "d-1002", received_at=_ago(200), installation=1002)

    got = claim_next(worker(), worker="w1", installation=1002)

    assert got is not None and got.delivery_id == "d-1002"


def test_an_UNFILTERED_claim_is_unchanged(admin: Any, worker: Any) -> None:
    """THE CONTROL. Adding a filter must not quietly make it mandatory: if
    `%(installation)s` stopped meaning "any", every existing caller would claim nothing
    and the only symptom would be a queue that never drains. The rows are the same two as
    above, so the two tests differ in exactly one thing — the argument.
    """
    _seed(admin, "d-1001", received_at=_ago(300), installation=1001)
    _seed(admin, "d-1002", received_at=_ago(200), installation=1002)

    got = claim_next(worker(), worker="w1")

    assert got is not None and got.delivery_id == "d-1001"


def test_a_filtered_claim_finds_NOTHING_when_that_installation_is_idle(
    admin: Any, worker: Any
) -> None:
    """`None` MEANS "NOTHING FOR THIS CUSTOMER" and must not fall back to somebody else's
    row. Without this, a filter that leaked on an empty match would hand a worker holding
    1002's fairness lock a delivery belonging to 1001 — a path straight around the rule
    the lock exists to enforce. The `d-1001` row is the bait.
    """
    _seed(admin, "d-1001", received_at=_ago(300), installation=1001)

    assert claim_next(worker(), worker="w1", installation=1002) is None


# ---------------------------------------------------------------------------
# The fairness lock itself. TWO REAL CONNECTIONS EVERY TIME, and not for symmetry: the
# claim's `state = 'claimed'` write is invisible to other connections until it commits
# and it does not commit until the review ends, so a single connection cannot tell "one
# installation is already reviewing" from "nothing is" at all. The distinction under test
# only exists between backends.
# ---------------------------------------------------------------------------


def test_one_installation_gets_ONE_review_in_flight(admin: Any, worker: Any) -> None:
    """🔴 N WORKERS, ONE CUSTOMER, TWO PULL REQUESTS — and if both workers go to it, every
    other customer starves behind a single burst. That is the entire promise of this
    function.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    _seed(admin, "d-b", received_at=_ago(200), installation=1001)

    first = claim_next_fairly(worker(), worker="w1")
    blocked = claim_next_fairly(worker(), worker="w2")

    assert first is not None and first.delivery_id == "d-a"
    assert blocked is None, "two workers took two pull requests of the same installation"


def test_two_DIFFERENT_installations_run_at_the_SAME_TIME(
    admin: Any, worker: Any
) -> None:
    """THE POSITIVE CONTROL, and without it the test above passes against a lock that
    refuses everything — which is a fleet that reviews nothing, and the suite would not
    see it.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    _seed(admin, "d-b", received_at=_ago(200), installation=1002)

    first = claim_next_fairly(worker(), worker="w1")
    also = claim_next_fairly(worker(), worker="w2")

    assert first is not None and first.delivery_id == "d-a"
    assert also is not None and also.delivery_id == "d-b"


def test_a_worker_that_finds_everything_in_flight_holds_NOTHING(
    admin: Any, worker: Any
) -> None:
    """A FAILED `pg_try_advisory_xact_lock` HOLDS NOTHING — measured, and the loop's
    licence to walk the candidates one at a time rests on it. If a failed try held
    something, an idle worker polling an in-flight fleet would accumulate locks and stall
    the installations it merely LOOKED at.

    Counted on the idle worker's OWN backend (`pid = pg_backend_pid()`), because a count
    over the whole of `pg_locks` would include the holder's lock and the session's other
    connections — a whole-table query standing in for a claim about one connection.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    holder = worker()
    idle = worker()
    assert claim_next_fairly(holder, worker="w1") is not None

    assert claim_next_fairly(idle, worker="w2") is None

    held = idle.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
        "AND pid = pg_backend_pid()"
    ).fetchone()[0]
    assert held == 0, f"an idle worker is holding {held} advisory lock(s)"


def test_the_holder_of_a_fairness_lock_IS_HOLDING_ONE(admin: Any, worker: Any) -> None:
    """THE FLOOR UNDER THE TEST ABOVE. `held == 0` is also what a `pg_try_advisory_xact_lock`
    that was never called reports, so without this pair the lock could be deleted outright
    and only ONE of the two tests would notice. The key is derived from `installation_id`
    rather than hashed, so it can be read back — which is what lets this assert WHICH
    installation is locked instead of merely that something is.

    🔴 AND THE KEY GAINED A SLOT NUMBER, WHICH IS WHERE THIS TEST SHOWED IT. It asserted
    `objid == 1001`, and 1001 is no longer the key: `_fairness_key(1001, 1)` is
    `(1001 << 8) | 1`. The installation is now RECOVERED rather than read, using the one
    expression `_fairness_key`'s docstring gives an operator — and
    `test_the_fairness_key_can_be_READ_BACK_from_pg_locks` pins that expression against a
    key large enough to split across `classid`, which 1001 is not.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    holder = worker()

    assert claim_next_fairly(holder, worker="w1") is not None

    locks = holder.execute(
        "SELECT ((classid::bigint << 32) | objid::bigint) >> 8 FROM pg_locks "
        "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    ).fetchall()
    assert [row[0] for row in locks] == [1001], locks


def test_a_worker_that_DIES_releases_its_fairness_lock_TOO(
    admin: Any, worker: Any
) -> None:
    """A crashed worker's installation is claimable again, with nothing to reap.

    Existing coverage proves the CLAIM comes back; this is the LOCK. THE CONNECTION IS
    CLOSED RATHER THAN ROLLED BACK: a rollback is a worker choosing to let go, and a crash
    is not.

    🔴 AND THIS TEST DOES NOT PIN THE LOCK'S SCOPE, WHICH IS WHAT IT ORIGINALLY CLAIMED TO
    DO. Its docstring said the design needs no reaper *because* the lock is
    transaction-scoped — but closing a connection releases a SESSION-scoped advisory lock
    too, so `pg_try_advisory_lock` passes this test unchanged. Measured: that mutation left
    all 23 tests in this file green. The scope is pinned by
    `test_the_fairness_lock_ENDS_WITH_THE_TRANSACTION_and_not_the_connection` below, and
    the two together are what the "no reaper" claim rests on.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    dying = worker()
    assert claim_next_fairly(dying, worker="w-doomed") is not None

    dying.close()

    survivor = worker()
    assert claim_next_fairly(survivor, worker="w2") is not None, (
        "a dead worker's fairness lock outlived it: the installation is locked out"
    )


def test_a_row_whose_installation_is_UNKNOWN_is_not_claimed_by_the_fair_path(
    admin: Any, worker: Any
) -> None:
    """🔴 THE FIRST DRAFT OF `claim_next_fairly` ENDED WITH `claim_next(installation=None)`
    FOR THIS CASE, AND `None` MEANS ANY ROW — so that fallback could take a readable
    installation's delivery while holding no fairness lock at all: a path around the very
    rule the function exists to enforce. Found while reviewing the plan against itself.

    What happens instead is nothing: the row stays `pending` and
    `reconcile.scan_stranded` reports it. The second row is what makes this test say
    "unknown is skipped" rather than "the fair path claims nothing".
    """
    _seed(admin, "d-unknown", received_at=_ago(300), installation=None)
    _seed(admin, "d-known", received_at=_ago(200), installation=1001)

    got = claim_next_fairly(worker(), worker="w1")

    assert got is not None and got.delivery_id == "d-known"


def test_the_fairness_lock_ENDS_WITH_THE_TRANSACTION_and_not_the_connection(
    admin: Any, worker: Any
) -> None:
    """🔴 THE MUTATION THAT ESCAPED, AND THE PROPERTY THE WHOLE DESIGN RESTS ON.

    `pg_try_advisory_lock` — session-scoped, one word shorter — passed every other test in
    this file, because the only release any of them exercised was a connection CLOSING and
    that releases both scopes. What no test asked was whether the lock ends when the
    TRANSACTION does.

    It has to. The docstring's promise is that the lock's lifetime is exactly the review's,
    and `release` ends a review by COMMITTING. Under session scope the lifetime becomes the
    connection's instead — a longer thing that nothing in this design bounds — so an
    installation would stay locked out after its review finished, for as long as that
    backend lived, with no reaper to notice. Every poll after the first would also
    accumulate the locks of installations it merely LOOKED at and lost the race for.

    ROLLED BACK RATHER THAN COMMITTED so the row goes back to `pending` and the
    consequence is visible in one test: the mechanism is the `pg_locks` count, and the
    second worker claiming is what that count MEANS.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    holder = worker()
    assert claim_next_fairly(holder, worker="w1") is not None

    holder.rollback()

    held = holder.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
        "AND pid = pg_backend_pid()"
    ).fetchone()[0]
    assert held == 0, (
        f"the lock outlived the transaction ({held} still held): it is session-scoped, "
        "so an installation stays locked out after its review ends"
    )
    survivor = worker()
    assert claim_next_fairly(survivor, worker="w2") is not None, (
        "the installation is locked out by a transaction that already ended"
    )


# ---------------------------------------------------------------------------
# MORE THAN ONE REVIEW FOR ONE CUSTOMER. The K=1 tests above are unchanged and still
# true, because `slots` defaults to 1 — what follows is the behaviour a deployment opts
# into, and the reason it was NOT the default: with N workers and K slots one installation
# holds K of N, so K >= N voids fairness entirely.
# ---------------------------------------------------------------------------


def test_TWO_workers_share_ONE_installation_when_it_has_two_slots(
    admin: Any, worker: Any
) -> None:
    """🔴 THE HALF THE K=1 RELEASE DID NOT DELIVER. Measured in production on 2026-09-01:
    two workers, four queued deliveries, all of them one installation — and exactly ONE
    review in flight, because one installation had one slot. A single-tenant deployment
    (which this repository's own is) therefore got no parallelism at all from N=2.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    _seed(admin, "d-b", received_at=_ago(200), installation=1001)

    first = claim_next_fairly(worker(), worker="w1", slots=2)
    second = claim_next_fairly(worker(), worker="w2", slots=2)

    assert first is not None and first.delivery_id == "d-a"
    assert second is not None and second.delivery_id == "d-b", (
        "the second slot was not taken: one customer still gets one review")


def test_a_THIRD_worker_is_refused_when_there_are_only_two_slots(
    admin: Any, worker: Any
) -> None:
    """K IS A CEILING AND NOT A HINT, and this is the floor under the test above: without
    it, `slots` could be ignored entirely and both tests would still pass with every
    worker claiming freely — which is no fairness lock at all."""
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    _seed(admin, "d-b", received_at=_ago(200), installation=1001)
    _seed(admin, "d-c", received_at=_ago(100), installation=1001)

    first = claim_next_fairly(worker(), worker="w1", slots=2)
    second = claim_next_fairly(worker(), worker="w2", slots=2)
    third = claim_next_fairly(worker(), worker="w3", slots=2)

    assert first is not None and second is not None
    assert third is None, "a third worker took a third slot from a two-slot installation"


def test_a_SECOND_customer_is_still_served_when_the_first_holds_every_slot(
    admin: Any, worker: Any
) -> None:
    """The whole point of the lock survives K > 1: slots bound ONE installation, so the
    next installation in the list is reached with its own slots untouched."""
    _seed(admin, "d-1001a", received_at=_ago(400), installation=1001)
    _seed(admin, "d-1001b", received_at=_ago(300), installation=1001)
    _seed(admin, "d-1002", received_at=_ago(200), installation=1002)

    a = claim_next_fairly(worker(), worker="w1", slots=2)
    b = claim_next_fairly(worker(), worker="w2", slots=2)
    c = claim_next_fairly(worker(), worker="w3", slots=2)

    assert {a.delivery_id, b.delivery_id} == {"d-1001a", "d-1001b"}
    assert c is not None and c.delivery_id == "d-1002", (
        "installation 1001 filled its slots and starved 1002 anyway")


def test_the_fairness_key_can_be_READ_BACK_from_pg_locks(admin: Any, worker: Any) -> None:
    """🔴 THE OPERATOR'S ABILITY TO SEE WHO HOLDS WHAT IS WHY THIS KEY IS NOT A HASH — and
    K > 1 made it indirect, so it is asserted rather than described.

    A bigint advisory key lands in `objid` alone only while it is under 2^32. The real
    installation id shifted by 8 bits is 4.0e10, so it arrives split across `classid` and
    `objid` and has to be reassembled. This is the exact expression
    `queue._fairness_key`'s docstring gives an operator, run against a real lock — because
    a recovery formula that is only written down is a formula that rots.

    THE `::bigint` CASTS ARE LOAD-BEARING: both columns are `oid`, and `bigint | oid` is
    not an operator Postgres has. Measured — the first version of this query failed with
    exactly that.
    """
    installation = 156_694_141          # the real one, so the split is the real split
    _seed(admin, "d-a", received_at=_ago(300), installation=installation)
    holder = worker()

    assert claim_next_fairly(holder, worker="w1", slots=2) is not None

    row = holder.execute(
        "SELECT classid, objid, "
        "       ((classid::bigint << 32) | objid::bigint) >> 8  AS installation, "
        "       ((classid::bigint << 32) | objid::bigint) & 255 AS slot "
        "  FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    ).fetchone()
    assert row is not None, "no advisory lock is held; the slot was never taken"
    classid, objid, recovered, slot = row
    assert recovered == installation, (classid, objid, recovered)
    assert slot == 1, (classid, objid, slot)
    # THE SPLIT IS REAL AND NOT HYPOTHETICAL: without this line the test would pass on a
    # key small enough to sit in `objid`, and the reassembly it exists to pin would be
    # untested.
    assert classid != 0, (
        f"this key fit in objid alone ({objid}), so the reassembly above proved nothing")


def test_slots_OUT_OF_RANGE_is_refused_and_not_clamped(admin: Any, worker: Any) -> None:
    """A clamp would let a deployment ask for 300 and silently get 255 — a fleet behaving
    differently from the way it is configured. And 256 is not an arbitrary ceiling: a
    slot number that wide carries into the installation's own bits and locks a DIFFERENT
    customer out, which is worse than refusing to start.

    🔴 ZERO LEFT THIS LIST ON 2026-09-01 and is now a legal value meaning NO ceiling —
    see `test_slots_ZERO_means_no_ceiling_and_takes_no_lock`. It was refused here on the
    argument that an operator wanting no fairness could set K to the fleet size instead,
    and that argument was wrong for a reason the fleet itself demonstrated: N went 3 -> 6
    and a K left at the old fleet size RESERVES the difference, silently.
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    conn = worker()

    for bad in (-1, MAX_SLOTS + 1):
        with pytest.raises(ValueError, match="slots must be between"):
            claim_next_fairly(conn, worker="w1", slots=bad)

    # THE FLOOR: the boundary values themselves are accepted, or the guard above would be
    # satisfied by a function that refuses everything.
    assert claim_next_fairly(conn, worker="w1", slots=MAX_SLOTS) is not None


def test_a_worker_that_wins_a_slot_and_finds_NO_ROW_releases_the_slot(
    admin: Any, worker: Any, monkeypatch: Any
) -> None:
    """A candidate that disappeared must leave no advisory lock behind.

    The candidate list is the race seam; the next test reaches the same empty claim
    with real concurrent workers and no patched query.
    """
    _seed(admin, "d-other", received_at=_ago(300), installation=1002)
    monkeypatch.setattr(queue_module, "pending_by_tier", lambda conn: [(1001, TIER_REVIEW)])
    conn = worker()

    assert claim_next_fairly(conn, worker="w1", slots=4) is None

    held = conn.execute(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
        "AND pid = pg_backend_pid()"
    ).fetchone()[0]
    assert held == 0, (
        f"a worker that claimed nothing is holding {held} of installation 1001's slots")


def test_slots_ZERO_means_no_ceiling_and_takes_no_lock(admin: Any, worker: Any) -> None:
    """🔴 NO CEILING IS A VALUE, NOT AN ABSENCE — and it exists to survive a change in N.

    Chosen by the operator on 2026-09-01 against a measurement: ONE installation and 351
    reviews, so every reserved slot protected a customer who does not exist. And a numeric
    K cannot express that durably — the fleet went from 3 to 6 the same day, and a K left
    at 3 would have reserved three workers again with nobody deciding it.

    THREE WORKERS, ONE INSTALLATION, THREE DELIVERIES — all three claimed. With any K
    below three, the third is refused; that is what
    `test_a_THIRD_worker_is_refused_when_there_are_only_two_slots` pins one screen up, and
    the two together are what make this a CHOICE rather than a coincidence.

    AND NO LOCK IS HELD, which is the sharper half: a ceiling of zero enforced by a lock
    with a huge slot count would behave the same and cost a round trip per claim. The
    absence of the `pg_locks` row is how a reader tells "no ceiling" from "a ceiling
    nothing reaches".
    """
    _seed(admin, "d-a", received_at=_ago(300), installation=1001)
    _seed(admin, "d-b", received_at=_ago(200), installation=1001)
    _seed(admin, "d-c", received_at=_ago(100), installation=1001)
    first, second, third = worker(), worker(), worker()

    got = [claim_next_fairly(c, worker=f"w{i}", slots=0)
           for i, c in enumerate((first, second, third), 1)]

    assert [d.delivery_id for d in got if d] == ["d-a", "d-b", "d-c"], got

    for name, conn in (("w1", first), ("w2", second), ("w3", third)):
        held = conn.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND pid = pg_backend_pid()"
        ).fetchone()[0]
        assert held == 0, f"{name} holds {held} advisory lock(s) with no ceiling to enforce"


def test_an_unused_slot_does_not_starve_the_next_customer(admin: Any, worker: Any) -> None:
    """An in-flight row remains visibly pending for the entire review, not one poll.

    With two slots, the second worker can win the first customer's unused slot but
    cannot claim its locked row. It must release that slot and serve the next customer.
    """
    _seed(admin, "d-1001", received_at=_ago(300), installation=1001)
    _seed(admin, "d-1002", received_at=_ago(200), installation=1002)
    holder, second = worker(), worker()

    first = claim_next_fairly(holder, worker="w1", slots=2)
    assert first is not None and first.delivery_id == "d-1001"
    got = claim_next_fairly(second, worker="w2", slots=2)
    assert got is not None and got.delivery_id == "d-1002", (
        "an idle worker skipped a waiting customer while the earlier customer's only row was locked")

    held = second.execute(
        "SELECT (((classid::bigint << 32) | objid::bigint) >> 8) "
        "FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    ).fetchall()
    assert held == [(1002,)], "the second worker retained a slot belonging to the first customer"

    # Giving back the unused slot must not release either successful claim's row lock.
    _seed(admin, "d-1001b", received_at=_ago(100), installation=1001)
    third = claim_next_fairly(worker(), worker="w3", slots=2)
    assert third is not None and third.delivery_id == "d-1001b"


def test_the_poll_that_took_NOTHING_gives_its_slot_back(admin: Any, worker: Any) -> None:
    """THE CONSEQUENCE, AND THE FLOOR UNDER THE TEST ABOVE — without it that one passes
    against a `claim_next_fairly` that returns None for everything and reviews nothing.

    A worker whose poll took nothing ends its transaction: `worker.run_once` holds the
    connection in a `with` block and leaves it the moment the claim is None. THE ROLLBACK
    BELOW IS THAT `with` BLOCK, modelled — not a convenience. Once the slot is back,
    1001's second pull request is claimable by an idle worker, which is what K=2 promises.
    """
    _seed(admin, "d-1001a", received_at=_ago(400), installation=1001)
    _seed(admin, "d-1002", received_at=_ago(300), installation=1002)
    w1, w2, w3 = worker(), worker(), worker()

    assert claim_next_fairly(w1, worker="w1", slots=2) is not None
    took = claim_next_fairly(w2, worker="w2", slots=2)
    if took is None:
        w2.rollback()          # `run_once`'s `with connect(...)` block, ending
    _seed(admin, "d-1001b", received_at=_ago(100), installation=1001)

    third = claim_next_fairly(w3, worker="w3", slots=2)

    assert third is not None, (
        "1001's second pull request was claimable by nobody: its slot is still held by a "
        "worker that took no work for it")
    assert third.delivery_id in ("d-1001b", "d-1002"), third.delivery_id


# --- "later": a job that asks to be tried at a time, and review work first -----------

def test_a_row_waiting_for_its_not_before_is_not_claimed(admin, worker):
    _seed(admin, "d-later", received_at=_ago(60), installation=1_001,
          not_before=datetime.now(timezone.utc) + timedelta(minutes=5))
    _seed(admin, "d-due", received_at=_ago(30), installation=1_000, not_before=_ago(1))
    assert queue_module.installations_with_pending(worker()) == [1_000]      # asked before any claim
    w = worker()
    assert claim_next(w, worker="w1").delivery_id == "d-due"
    assert claim_next(w, worker="w1") is None


def test_review_work_is_claimed_before_older_diary_work(admin, worker):
    _seed(admin, "d-diary", received_at=_ago(90), kind="diary_backfill")
    _seed(admin, "d-review", received_at=_ago(10), kind="review")
    _seed(admin, "d-unkinded", received_at=_ago(20), kind=None)       # `release_waiting` promotes without a kind
    w, seen = worker(), []
    for _ in range(3):
        c = claim_next(w, worker="w1")
        seen.append(c.delivery_id)
        release(w, c.delivery_id, Outcome.done())
    assert seen == ["d-unkinded", "d-review", "d-diary"]


def test_a_console_question_waits_behind_reviews_and_ahead_of_the_diary(admin, worker):
    """THE BUILD PLAN'S PROMISE (2026-11-05): a question rides the queue behind every review — "bir PR incelemesini asla
    bekletmez" — and ahead of the diary's background jobs, because a person is watching the page. Oldest first otherwise:
    the diary job is the oldest row, the question the next, the reviews the newest, and the order is reversed."""
    _seed(admin, "d-diary", received_at=_ago(90), kind="diary_summary")
    _seed(admin, "d-ask-old", received_at=_ago(60), kind="console_ask")
    _seed(admin, "d-ask-new", received_at=_ago(40), kind="console_ask")
    _seed(admin, "d-review", received_at=_ago(10), kind="review")
    _seed(admin, "d-unkinded", received_at=_ago(5), kind=None)
    w, seen = worker(), []
    for _ in range(5):
        c = claim_next(w, worker="w1")
        seen.append(c.delivery_id)
        release(w, c.delivery_id, Outcome.done())
    assert seen == ["d-review", "d-unkinded", "d-ask-old", "d-ask-new", "d-diary"]


def test_an_installation_whose_best_work_is_a_question_is_offered_between_review_and_diary_only_ones(admin, worker):
    _seed(admin, "d-summary-a", received_at=_ago(90), installation=1_001, kind="diary_summary")
    _seed(admin, "d-ask-b", received_at=_ago(60), installation=1_002, kind="console_ask")
    _seed(admin, "d-summary-b", received_at=_ago(95), installation=1_002, kind="diary_summary")
    _seed(admin, "d-review-c", received_at=_ago(10), installation=1_003, kind="review")
    assert queue_module.installations_with_pending(worker()) == [1_003, 1_002, 1_001]
    w = worker()
    assert claim_next_fairly(w, worker="w1", slots=1).delivery_id == "d-review-c"


def test_a_RUNNING_question_keeps_no_review_of_its_installation_waiting(admin, worker):
    """A question was claimed under its installation's one review seat and held it for its whole run, so
    the installation's next review waited until the question ended. It holds the console's own seat now
    (`queue.CONSOLE_SLOT`): while one worker runs the question, another takes the same installation's review."""
    _seed(admin, "d-ask", received_at=_ago(30), installation=1_001, kind="console_ask")
    asking = worker()
    held = claim_next_fairly(asking, worker="w-ask", slots=1)
    assert held is not None and held.delivery_id == "d-ask"            # the question runs, its transaction open
    _seed(admin, "d-review", received_at=_ago(5), installation=1_001, kind="review")
    reviewing = worker()
    got = claim_next_fairly(reviewing, worker="w-review", slots=1)
    assert got is not None and got.delivery_id == "d-review", "the review waited for the running question"
    release(reviewing, "d-review", Outcome.done())
    release(asking, "d-ask", Outcome.done())


def test_a_question_runs_beside_its_installations_review_and_one_question_at_a_time(admin, worker):
    _seed(admin, "d-review", received_at=_ago(60), installation=1_001, kind="review")
    _seed(admin, "d-ask-1", received_at=_ago(30), installation=1_001, kind="console_ask")
    _seed(admin, "d-ask-2", received_at=_ago(20), installation=1_001, kind="console_ask")
    first, second, third = worker(), worker(), worker()
    assert claim_next_fairly(first, worker="w1", slots=1).delivery_id == "d-review"
    assert claim_next_fairly(second, worker="w2", slots=1).delivery_id == "d-ask-1", \
        "the question waited for the running review"
    assert claim_next_fairly(third, worker="w3", slots=1) is None, "two questions of one installation ran at once"
    release(second, "d-ask-1", Outcome.done())
    assert claim_next_fairly(third, worker="w3", slots=1).delivery_id == "d-ask-2", "control: the next question is taken"
    release(third, "d-ask-2", Outcome.done())
    release(first, "d-review", Outcome.done())


def test_the_consoles_seat_takes_no_other_work_so_one_installation_still_runs_one_review_job(admin, worker):
    """The console's seat is for questions alone: with the installation's review seat held, its waiting diary job (or a
    second review) still waits for that seat — the console's seat must not become a second review seat."""
    _seed(admin, "d-review", received_at=_ago(60), installation=1_001, kind="review")
    _seed(admin, "d-diary", received_at=_ago(30), installation=1_001, kind="diary_summary")
    first, second = worker(), worker()
    assert claim_next_fairly(first, worker="w1", slots=1).delivery_id == "d-review"
    assert claim_next_fairly(second, worker="w2", slots=1) is None, "the console's seat took a job that is not a question"
    release(first, "d-review", Outcome.done())
    assert claim_next_fairly(second, worker="w2", slots=1).delivery_id == "d-diary", "control: the job waited for its seat"
    release(second, "d-diary", Outcome.done())


@pytest.mark.parametrize("slots", [0, 1])
def test_the_fleet_runs_at_most_its_question_seats_and_a_review_never_waits_for_them(admin, worker, slots):
    """With a seat of their own per installation, questions of several installations could hold every
    worker — and under the box's `slots=0` nothing bounded them at all. The fleet runs at most `CONSOLE_FLEET_SEATS`
    questions at once: the next question waits, the diary behind it is not held up, and a review is always taken."""
    seats = queue_module.CONSOLE_FLEET_SEATS
    for n in range(seats + 1):
        _seed(admin, f"d-ask-{n}", received_at=_ago(60 - n), installation=2_001 + n, kind="console_ask")
    _seed(admin, "d-diary", received_at=_ago(90), installation=2_101, kind="diary_summary")
    held = []
    for n in range(seats):
        w = worker()
        got = claim_next_fairly(w, worker=f"w-ask-{n}", slots=slots)
        assert got is not None and got.delivery_id.startswith("d-ask-"), got
        held.append((w, got.delivery_id))
    w = worker()
    got = claim_next_fairly(w, worker="w-next", slots=slots)
    assert got is not None and got.delivery_id == "d-diary", "a question ran past the fleet's seats, or held up the diary"
    release(w, "d-diary", Outcome.done())
    _seed(admin, "d-review", received_at=_ago(1), installation=2_201, kind="review")
    w = worker()
    got = claim_next_fairly(w, worker="w-review", slots=slots)
    assert got is not None and got.delivery_id == "d-review", "a review waited while questions held the fleet's seats"
    release(w, "d-review", Outcome.done())
    assert claim_next_fairly(worker(), worker="w-more", slots=slots) is None, "a question ran past the fleet's seats"
    first_w, first_id = held[0]
    release(first_w, first_id, Outcome.done())
    w = worker()
    got = claim_next_fairly(w, worker="w-after", slots=slots)
    assert got is not None and got.delivery_id == f"d-ask-{seats}", "control: a freed seat takes the waiting question"
    release(w, got.delivery_id, Outcome.done())
    for w2, did in held[1:]:
        release(w2, did, Outcome.done())


def test_another_installations_waiting_review_goes_before_a_question_whose_review_seat_is_busy(admin, worker):
    """Walked one installation at a time, an installation whose review seat was busy had its
    question claimed ahead of ANOTHER installation's waiting review, which then waited for the question. The walk takes
    every installation's review work before any question now (`_PENDING_TIERS`)."""
    _seed(admin, "d-a-review", received_at=_ago(100), installation=3_001, kind="review")
    _seed(admin, "d-a-review-2", received_at=_ago(95), installation=3_001, kind="review")
    _seed(admin, "d-a-ask", received_at=_ago(90), installation=3_001, kind="console_ask")
    _seed(admin, "d-b-review", received_at=_ago(10), installation=3_002, kind="review")
    first = worker()
    assert claim_next_fairly(first, worker="w1", slots=1).delivery_id == "d-a-review"
    second = worker()
    got = claim_next_fairly(second, worker="w2", slots=1)
    assert got is not None and got.delivery_id == "d-b-review", "a question went ahead of another installation's review"
    third = worker()
    got = claim_next_fairly(third, worker="w3", slots=1)
    assert got is not None and got.delivery_id == "d-a-ask", "control: with no review claimable, the question is taken"
    for conn, did in ((third, "d-a-ask"), (second, "d-b-review"), (first, "d-a-review")):
        release(conn, did, Outcome.done())


def test_a_full_fleet_passes_over_every_question_without_asking_for_a_seat_again(admin, worker, monkeypatch):
    """`_PENDING_TIERS`' bound: once a question found every fleet seat held, the walk passes over the questions left
    instead of asking for a seat per question, and still reaches the diary behind them."""
    seats = queue_module.CONSOLE_FLEET_SEATS
    for n in range(seats + 3):
        _seed(admin, f"d-ask-{n}", received_at=_ago(60 - n), installation=4_001 + n, kind="console_ask")
    _seed(admin, "d-diary", received_at=_ago(90), installation=4_101, kind="diary_summary")
    held = []
    for n in range(seats):
        conn = worker()
        got = claim_next_fairly(conn, worker=f"w-ask-{n}", slots=1)
        assert got is not None and got.delivery_id.startswith("d-ask-"), got
        held.append((conn, got.delivery_id))
    asked = []
    real_take = queue_module._take_one
    monkeypatch.setattr(queue_module, "_take_one", lambda conn, keys: asked.append(list(keys)) or real_take(conn, keys))
    conn = worker()
    got = claim_next_fairly(conn, worker="w-next", slots=1)
    assert got is not None and got.delivery_id == "d-diary", "the walk did not reach the diary behind a full fleet"
    fleet_asks = [keys for keys in asked if keys == list(queue_module.CONSOLE_FLEET_KEYS)]
    assert len(fleet_asks) == 1, f"the walk asked for a fleet seat {len(fleet_asks)} times with {seats + 1} questions left"
    release(conn, "d-diary", Outcome.done())
    for c, did in held:
        release(c, did, Outcome.done())


def test_without_a_ceiling_the_order_is_still_reviews_then_questions_then_the_diary(admin, worker):
    """Under the box's `slots=0` the fair claim walks the tiers itself now: the same order `_CLAIM` sorts by."""
    _seed(admin, "d-diary", received_at=_ago(90), kind="diary_summary")
    _seed(admin, "d-ask", received_at=_ago(60), kind="console_ask")
    _seed(admin, "d-review", received_at=_ago(10), kind="review")
    seen = []
    for _ in range(3):
        w = worker()
        c = claim_next_fairly(w, worker="w1", slots=0)
        seen.append(c.delivery_id)
        release(w, c.delivery_id, Outcome.done())
    assert seen == ["d-review", "d-ask", "d-diary"]


def test_a_pending_summary_is_claimed_after_an_older_pending_review_of_the_same_installation(admin, worker):
    """THE SUMMARY JOB IS A DIARY KIND, so a diary summary queued by a hook or the hourly catch-up never holds a worker ahead of a
    review that has waited less: an older summary and a newer review of ONE installation, and the review is claimed first."""
    _seed(admin, "d-summary", received_at=_ago(90), installation=1_001, kind="diary_summary")
    _seed(admin, "d-review", received_at=_ago(10), installation=1_001, kind="review")
    w, seen = worker(), []
    for _ in range(2):
        c = claim_next(w, worker="w1")
        seen.append(c.delivery_id)
        release(w, c.delivery_id, Outcome.done())
    assert seen == ["d-review", "d-summary"]


def test_an_installation_with_review_work_is_offered_before_one_with_only_older_summary_jobs(admin, worker):
    _seed(admin, "d-summary-a", received_at=_ago(90), installation=1_001, kind="diary_summary")
    _seed(admin, "d-review-b", received_at=_ago(10), installation=1_002, kind="review")
    assert queue_module.installations_with_pending(worker()) == [1_002, 1_001]
    w = worker()
    assert claim_next_fairly(w, worker="w1", slots=1).delivery_id == "d-review-b"


def test_a_later_puts_the_row_back_with_its_attempt_unspent(admin, worker):
    _seed(admin, "d-rl", received_at=_ago(5), attempts=2, kind="diary_backfill")
    w = worker()
    c = claim_next(w, worker="w1")
    assert c.attempts == 3
    assert release(w, "d-rl", Outcome.later(37, "GitHub rate limit; again in 37s")) == STATE_PENDING
    state, attempts, not_before, err = admin.execute("SELECT state, attempts, not_before - now(), last_error "
                                                     "FROM webhook_deliveries WHERE delivery_id = 'd-rl'").fetchone()
    assert (state, attempts, err) == ("pending", 2, "GitHub rate limit; again in 37s")
    assert timedelta(seconds=30) < not_before <= timedelta(seconds=37)


def test_six_rate_limits_in_a_row_spend_no_attempt(admin, worker):          # Review Focus 4
    _seed(admin, "d-hour", received_at=_ago(5), kind="diary_backfill")
    for _ in range(6):
        admin.execute("UPDATE webhook_deliveries SET not_before = NULL WHERE delivery_id = 'd-hour'")
        w = worker()
        c = claim_next(w, worker="w1")
        assert c is not None and c.delivery_id == "d-hour"      # else the attempts below were never at risk
        release(w, "d-hour", Outcome.later(60, "rate"))
        w.close()
    assert _row(admin, "d-hour")["state"] == "pending" and _row(admin, "d-hour")["attempts"] == 0


def test_a_later_must_say_why_and_wait_forward():
    with pytest.raises(ValueError):
        Outcome.later(10, " ")
    with pytest.raises(ValueError):
        Outcome.later(-1, "rate")
    with pytest.raises(ValueError):
        Later(-1, "rate")                       # through Outcome.later, not a second check
    assert Later(45, "rate").outcome.wait_s == 45


def test_no_diary_kind_is_a_reviewed_kind():
    """A worker that does not know a kind refuses it only if it is outside `REVIEWED_KINDS`; a
    diary kind inside it would be cloned, reviewed and charged by a rolled-back worker."""
    from diffox.service import states

    assert states.DIARY_KINDS == (
        "diary_push", "diary_pr", "diary_settle", "diary_start", "diary_backfill", "diary_summary",
    )
    assert not set(states.DIARY_KINDS) & set(states.REVIEWED_KINDS)


def test_an_installation_with_review_work_is_offered_before_an_older_diary_only_one(admin, worker):
    _seed(admin, "d-diary-a", received_at=_ago(90), installation=1_001, kind="diary_backfill")
    _seed(admin, "d-review-b", received_at=_ago(10), installation=1_002, kind="review")
    assert queue_module.installations_with_pending(worker()) == [1_002, 1_001]
    w = worker()
    assert claim_next_fairly(w, worker="w1", slots=1).delivery_id == "d-review-b"


def test_a_later_of_zero_still_waits_the_floor(admin, worker):
    _seed(admin, "d-zero", received_at=_ago(5), kind="diary_backfill")
    w = worker()
    claim_next(w, worker="w1")
    asked_at = admin.execute("SELECT clock_timestamp()").fetchone()[0]
    release(w, "d-zero", Later(0, "reset already past").outcome)
    not_before = admin.execute("SELECT not_before FROM webhook_deliveries WHERE delivery_id = 'd-zero'").fetchone()[0]
    assert Outcome.later(0, "r").wait_s == queue_module.LATER_MIN_WAIT_S == 30
    assert not_before >= asked_at + timedelta(seconds=30)
