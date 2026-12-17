"""The loop claims, settles and stops — and never abandons a claim.

The database half runs against a real PostgreSQL, because what is under test is the
transaction: that a crash leaves the row claimable, that a failure increments `attempts`
and that a success is terminal are all statements about what the SERVER does. The
policy half — which exception text may be stored, what refuses to start — is string
handling and runs everywhere.
"""
from __future__ import annotations

import sys
from datetime import timedelta

import pytest

from diffox.service.worker import (
    MAX_ERROR_CHARS,
    WorkerError,
    _describe,
    _resolve_handler,
    default_worker_name,
    main,
    run_forever,
    run_once,
)

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service.queue import (  # noqa: E402
    MAX_ATTEMPTS,
    RETRY_SPACING_S,
    STATE_DONE,
    STATE_FAILED,
    Delivery,
    Later,
)
from diffox.service.states import STATE_PENDING  # noqa: E402

_PASSWORD = "hunter2"  # invented, kept apart from its URL so no line of the file holds a credential's shape


# --- what may be written to `last_error`: no database, no extra ----------------

def test_an_arbitrary_exception_contributes_its_CLASS_AND_NOTHING_ELSE():
    """🔴 The message of an exception nobody vetted may name a host, a user or a
    password. `conftest._admin_connection` refuses a driver's own message for that
    reason; this is the same refusal one layer out, and `last_error` is stored."""
    leaked = ValueError(f"could not connect: postgresql://u:{_PASSWORD}@db.internal/x")
    assert _describe(leaked) == "ValueError"
    assert "hunter2" not in _describe(leaked)


def test_a_vetted_failure_keeps_its_message():
    assert _describe(WorkerError("clone failed: exit 128")) == "clone failed: exit 128"


def test_a_vetted_message_is_truncated_because_a_page_of_text_is_a_row_nobody_reads():
    assert len(_describe(WorkerError("x" * 5000))) == MAX_ERROR_CHARS


def test_a_blank_vetted_message_falls_back_instead_of_losing_the_account():
    """`Outcome.failed` refuses a blank reason. If that refusal escaped here the
    delivery would be rolled back and retried with nothing recorded — the row would
    stop explaining itself, which is the exact thing `failed` exists to prevent."""
    assert _describe(WorkerError("   ")) == "WorkerError"


@pytest.mark.parametrize("spec", ["", "nocolon", ":func", "module:", "os:no_such_attr"])
def test_a_handler_that_cannot_be_resolved_is_refused_rather_than_guessed(spec):
    with pytest.raises(WorkerError):
        _resolve_handler(spec)


def test_a_resolved_handler_must_be_callable():
    with pytest.raises(WorkerError):
        _resolve_handler("os:sep")


def test_the_worker_name_says_who_and_where():
    """`claimed_by` is read while somebody stares at a stuck row."""
    name = default_worker_name()
    host, _, pid = name.partition(":")
    assert host and pid.isdigit()


# --- what the loop does: needs the database ------------------------------------
#
# 🔴 THESE CANNOT USE THE `db` FIXTURE. `queue.release` ENDS THE CLAIM BY COMMITTING, and
# a commit on the session connection ends the transaction every other test in this
# package is rolled back inside — so the first worker test to settle a delivery would
# publish its rows to all the ones after it. Measured before this comment existed: three
# tests failed on rows a fourth had committed. `admin` (autocommit, empties the table
# either side) and a connection of the loop's own are the shape `test_queue.py` already
# uses for the same reason.

#: `run_once` takes a `Settings` and hands it STRAIGHT to `connect` without reading a
#: field. These tests inject their own `connect`, so the value is never touched — and a
#: sentinel says that out loud instead of building a Settings the loop would ignore. If
#: the loop ever starts reading one, every test below fails on this object.
_SETTINGS_ARE_NEVER_READ = object()


#: The installation `_queue_one` files a row under when a test does not name one.
#:
#: 🔴 THESE ROWS USED TO CARRY NO `installation_id` AND EVERY TEST BELOW WENT RED THE
#: MOMENT THE LOOP CLAIMED FAIRLY — correctly, because `claim_next_fairly` cannot lock a
#: NULL and does not offer one. The fix is the fixture and not the code: since
#: `installation_id` became a column, every row `webhook.handle` promotes to `pending`
#: carries one, so a seed without it was a shape the front door does not write.
QUEUED_INSTALLATION = 7_000


def _queue_one(admin, delivery_id: str, *, installation=QUEUED_INSTALLATION) -> None:
    admin.execute(
        "INSERT INTO webhook_deliveries "
        "(delivery_id, event, action, kind, body, signature_ok, state, installation_id) "
        "VALUES (%s, 'pull_request', 'opened', 'review', %s, true, %s, %s)",
        (delivery_id, b'{"action": "opened"}', STATE_PENDING, installation),
    )


def _let_the_wait_pass(admin, delivery_id: str) -> None:
    """Age the row's last handout until its retry is due (`queue.RETRY_SPACING_S`); the
    clock is moved rather than the constant, for `test_queue.py`'s reason."""
    admin.execute(
        "UPDATE webhook_deliveries "
        "SET claimed_at = now() - make_interval(secs => %s * attempts + 1) "
        "WHERE delivery_id = %s",
        (RETRY_SPACING_S, delivery_id),
    )


def _row(admin, delivery_id: str):
    return admin.execute(
        "SELECT state, attempts, last_error, claimed_by FROM webhook_deliveries "
        "WHERE delivery_id = %s",
        (delivery_id,),
    ).fetchone()


@pytest.fixture
def loop_connect(another_connection):
    """A `connect` for `run_once`: a fresh real connection per claim, as production has.

    `another_connection` rolls back and closes everything it opened, so a claim this
    loop somehow failed to settle cannot outlive the test holding a row lock.
    """
    import contextlib

    @contextlib.contextmanager
    def _connect(_settings):
        conn = another_connection()
        # A BOUND SO A BLOCKING REGRESSION REPORTS INSTEAD OF HANGING, which is
        # `test_queue.py`'s `LOCK_TIMEOUT_MS` argument arriving here with the fairness
        # lock: swap `pg_try_advisory_xact_lock` for the blocking `pg_advisory_xact_lock`
        # and the nested poll below waits for a review that never ends — a test that hangs
        # reports nothing and blocks every test after it. `lock_timeout` covers advisory
        # waits as well as row locks. Committed, because `SET` without `LOCAL` is still
        # transactional and the loop's own settle would otherwise put it back to 0.
        conn.execute("SET lock_timeout = 2000")
        conn.commit()
        yield conn

    return _connect


def test_an_empty_queue_answers_None_and_never_calls_the_handler(admin, loop_connect):
    called = []
    assert run_once(
        _SETTINGS_ARE_NEVER_READ, worker="w", handler=lambda _c, d: called.append(d), connect=loop_connect
    ) is None
    assert called == []


def test_a_claimed_delivery_reaches_the_handler_and_ends_done(admin, loop_connect):
    _queue_one(admin, "wk-done")
    seen = []
    state = run_once(
        _SETTINGS_ARE_NEVER_READ, worker="w", handler=lambda _c, d: seen.append(d), connect=loop_connect
    )
    assert state == STATE_DONE
    assert [d.delivery_id for d in seen] == ["wk-done"]
    row = _row(admin, "wk-done")
    assert row[0] == STATE_DONE
    assert row[2] is None, "a done row must not still explain a failure"


def test_a_handler_that_raises_hands_the_delivery_BACK_and_says_why(admin, loop_connect):
    _queue_one(admin, "wk-retry")

    def _boom(_conn, delivery):
        raise WorkerError("the installation token could not be minted")

    run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_boom, connect=loop_connect)
    state, attempts, last_error, claimed_by = _row(admin, "wk-retry")
    assert state == STATE_PENDING
    assert attempts == 1
    assert last_error == "the installation token could not be minted"
    assert claimed_by == "w"


def test_a_handler_that_ABORTS_the_transaction_still_hands_the_delivery_back_with_its_attempt_counted(
        admin, loop_connect):
    """🔴 THE CRASH LOOP THAT PAYS THE ENGINE PER ITERATION. A statement that fails on
    the claim's connection outside a savepoint leaves the transaction aborted, so
    `release` fails too (`InFailedSqlTransaction`), the exception escapes `run_once`,
    the process dies, and the rolled-back claim puts the row back to `pending` with
    `attempts` UNCHANGED. The `attempts > 2` fence that stops a paid engine from running
    again never engages, `Restart=always` brings the worker back, and the same delivery
    runs the same engine until the daily cap. The trigger is any SQL error after the
    engine — a NUL byte in provider prose reaching a `jsonb` column is the measured one.

    The delivery must come back exactly as a clean raise hands it back: `pending`,
    attempt counted, reason recorded. `test_A_WRITE_THE_HANDLER_MADE_SURVIVES_THE_HANDLER_RAISING`
    is the other half — a raise that did NOT abort the transaction keeps its writes.
    """
    _queue_one(admin, "wk-aborted")

    def _aborts(conn, delivery):
        try:
            conn.execute("SELECT 1/0")
        except Exception:  # noqa: BLE001 - the statement failed; the transaction is aborted
            pass
        raise WorkerError("the review died after its statement did")

    state = run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_aborts, connect=loop_connect)
    assert state == "failed-or-pending"
    row_state, attempts, last_error, claimed_by = _row(admin, "wk-aborted")
    assert row_state == STATE_PENDING
    assert attempts == 1, "the claim was rolled back with the failure: an immortal delivery"
    assert last_error == "the review died after its statement did"
    assert claimed_by == "w"


def test_a_delivery_that_keeps_failing_becomes_TERMINAL_rather_than_immortal(admin, loop_connect):
    _queue_one(admin, "wk-terminal")

    def _boom(_conn, delivery):
        raise WorkerError("still broken")

    for _ in range(MAX_ATTEMPTS):
        run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_boom, connect=loop_connect)
        _let_the_wait_pass(admin, "wk-terminal")
    assert _row(admin, "wk-terminal")[0] == STATE_FAILED


def test_a_SHORT_outage_does_not_spend_every_attempt(admin, loop_connect):
    """🔴 THE LOOP TOOK A FAILED DELIVERY STRAIGHT BACK, AS MANY TIMES AS IT HAD ATTEMPTS.
    It sleeps only when the queue is empty, and a failed release left the row claimable,
    so a handler failing on GitHub's 502 was called `MAX_ATTEMPTS` times in the time it
    takes to make that many round trips and the delivery was terminal before the outage
    was a second old. Driven through `run_forever` because that is where it happened:
    `queue`'s own tests cannot show that the loop comes back to the row.

    THE LOOP IS GIVEN MORE POLLS THAN THERE ARE ATTEMPTS, so a queue that still handed
    the row back would spend them all here and the two assertions below would say so."""
    _queue_one(admin, "wk-outage")
    calls: list[int] = []
    polls: list[float] = []

    def _github_is_down(_conn, delivery):
        calls.append(delivery.attempts)
        raise WorkerError("GitHub answered 502")

    run_forever(
        _SETTINGS_ARE_NEVER_READ, worker="w", handler=_github_is_down,
        should_stop=lambda: len(polls) >= MAX_ATTEMPTS + 2,
        poll_seconds=0, sleep=polls.append, connect=loop_connect,
    )

    assert calls == [1], f"the handler was called again inside the wait: {calls}"
    state, attempts, _error, _by = _row(admin, "wk-outage")
    assert (state, attempts) == (STATE_PENDING, 1)

    # AND IT IS STILL WORK: once the wait is over the same loop takes it again.
    _let_the_wait_pass(admin, "wk-outage")
    run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_github_is_down, connect=loop_connect)
    assert calls == [1, 2]


def test_an_unvetted_exception_settles_the_row_WITHOUT_its_message(admin, loop_connect):
    """The end-to-end of the policy the first tests pin on the function alone."""
    _queue_one(admin, "wk-secret")

    def _leak(_conn, delivery):
        raise RuntimeError(f"connect failed: postgresql://u:{_PASSWORD}@db.internal/x")

    run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_leak, connect=loop_connect)
    last_error = _row(admin, "wk-secret")[2]
    assert last_error == "RuntimeError"
    assert "hunter2" not in last_error


def test_the_loop_stops_between_deliveries_and_not_during_one(admin, loop_connect):
    """A claim in flight is a locked row inside a transaction. Stopping mid-review
    would abandon it — the one thing this loop must not do."""
    _queue_one(admin, "wk-a")
    _queue_one(admin, "wk-b")
    finished = []

    def _handler(_conn, delivery):
        finished.append(delivery.delivery_id)

    settled = run_forever(
        _SETTINGS_ARE_NEVER_READ,
        worker="w",
        handler=_handler,
        should_stop=lambda: bool(finished),
        sleep=lambda _s: None,
        connect=loop_connect,
    )
    assert settled == 1 and len(finished) == 1
    # The one it did take is FINISHED, not left claimed.
    assert _row(admin, finished[0])[0] == STATE_DONE
    # And the other is untouched and still claimable.
    other = "wk-b" if finished[0] == "wk-a" else "wk-a"
    assert _row(admin, other)[0] == STATE_PENDING


def test_an_idle_loop_sleeps_instead_of_spinning(admin, loop_connect):
    slept = []
    run_forever(
        _SETTINGS_ARE_NEVER_READ,
        worker="w",
        handler=lambda _c, _d: None,
        should_stop=lambda: bool(slept),
        sleep=slept.append,
        poll_seconds=7.5,
        connect=loop_connect,
    )
    assert slept == [7.5]


# --- a handler that cannot work is refused at STARTUP --------------------------


def test_a_handler_written_for_the_OLD_contract_is_refused_at_resolve_time():
    """🔴 The contract widened to `handler(conn, delivery)`. A handler still written for
    `handler(delivery)` is CALLABLE, so it resolves — and then fails on the first claim,
    burning one of that delivery's MAX_ATTEMPTS to discover a configuration error.
    """
    import types

    module = types.ModuleType("legacy_handler_probe")
    module.one_arg = lambda delivery: None
    module.two_args = lambda conn, delivery: None
    sys.modules["legacy_handler_probe"] = module
    try:
        with pytest.raises(WorkerError) as caught:
            _resolve_handler("legacy_handler_probe:one_arg")
        assert "connection" in str(caught.value)
        assert _resolve_handler("legacy_handler_probe:two_args") is module.two_args
    finally:
        del sys.modules["legacy_handler_probe"]


# ---------------------------------------------------------------------------
# THE READINESS CALL. `main` asks a handler that offers `check_ready` to prove it can
# work BEFORE the loop claims anything — which is the fix made after
# `MissingProviderKey`'s docstring claimed a startup refusal the code did not perform.
# Nothing pinned either half until now.
# ---------------------------------------------------------------------------


def _handler_module(monkeypatch, ready):
    """A module `--handler` can resolve, whose `check_ready` is `ready`."""
    import types

    module = types.ModuleType("_fake_handler_module")

    def _review(conn, delivery):
        return None

    # `main` looks for `check_ready` on the handler, then on the module the handler was
    # DEFINED in — `handler.__module__`, not the dotted path `--handler` named. A lambda
    # written here would carry this test file's name and the check would be looked for in
    # the wrong place, which is how this fixture first failed.
    _review.__module__ = "_fake_handler_module"
    module.review = _review
    module.check_ready = ready
    monkeypatch.setitem(sys.modules, "_fake_handler_module", module)
    return "_fake_handler_module:review"


def test_a_handler_that_is_NOT_ready_stops_main_BEFORE_the_loop(monkeypatch, _min_env):
    """The loop is never entered, so nothing is claimed. A worker that starts, claims a
    delivery and then discovers it has no provider key has burned an attempt on a
    delivery it was never able to review."""
    entered = []
    monkeypatch.setattr("diffox.service.worker.run_forever",
                        lambda *a, **k: entered.append(True))

    def _refuse():
        raise WorkerError("GOOGLE_API_KEY is not set, so this worker can review nothing")

    spec = _handler_module(monkeypatch, _refuse)
    with pytest.raises(SystemExit) as caught:
        main(["--handler", spec])
    assert caught.value.code == 2
    assert entered == [], "it entered the loop after readiness had already failed"


def test_the_readiness_failure_is_VETTED_exactly_like_last_error_is(monkeypatch, capsys,
                                                                     _min_env):
    """🔴 systemd keeps this line in the journal, where it is read back and quoted just
    like the column is. `_describe` is the rule that a `WorkerError`'s text has been
    looked at and nothing else's has — and a readiness check builds settings and opens a
    connection, so what escapes it can carry a DSN with a password in it.

    This was the one place the rule was not applied.
    """
    def _leak():
        raise RuntimeError(f"connection to postgresql://vipuna:{_PASSWORD}@localhost failed")

    spec = _handler_module(monkeypatch, _leak)
    monkeypatch.setattr("diffox.service.worker.run_forever", lambda *a, **k: None)
    with pytest.raises(SystemExit):
        main(["--handler", spec])

    printed = capsys.readouterr().err
    assert "hunter2" not in printed, "the journal got a password"
    assert "postgresql://" not in printed
    assert "RuntimeError" in printed, "and it said nothing at all about what broke"


def test_a_VETTED_readiness_failure_keeps_the_message_that_names_the_setting(
        monkeypatch, capsys, _min_env):
    """The whole point of refusing at startup is telling the operator WHICH setting is
    missing. A rule that vets everything into a class name would leave them with
    `MissingProviderKey` and no name to go and set."""
    def _refuse():
        raise WorkerError("GOOGLE_API_KEY is not set, so this worker can review nothing")

    spec = _handler_module(monkeypatch, _refuse)
    monkeypatch.setattr("diffox.service.worker.run_forever", lambda *a, **k: None)
    with pytest.raises(SystemExit):
        main(["--handler", spec])
    assert "GOOGLE_API_KEY" in capsys.readouterr().err


def test_the_HANDLER_ANNOTATION_says_what_the_check_below_it_enforces():
    """🔴 The declared type was `Callable[[Delivery], None]` while the code three lines
    below refused anything that did not accept `(conn, delivery)` — the contract widened
    and the annotation did not move with it. A caller reading the signature was
    told the opposite of what the function does.

    Derived from the runtime check rather than retyped, so the two cannot drift again:
    what `bind` accepts is what the annotation must describe.
    """
    import inspect
    import typing

    from diffox.service import worker

    hint = typing.get_type_hints(worker._resolve_handler)["return"]
    args = typing.get_args(hint)[0]
    assert len(args) == 2, f"the annotation promises {len(args)} argument(s)"

    # And the promise is the one the code enforces: two positional arguments bind, one
    # does not.
    source = inspect.getsource(worker._resolve_handler)
    assert ".bind(None, None)" in source


def test_A_WRITE_THE_HANDLER_MADE_SURVIVES_THE_HANDLER_RAISING(admin, loop_connect):
    """🔴 THE PAID CHECKPOINT IS DURABLE ON THE EXCEPTION PATH, AND THIS IS THE PROOF.

    `handler.already_paid_for` only stops a second paid review if the `dollars` this
    worker wrote is still there on the retry. A review of that change said it would not
    be: *"`records.complete()` writes `dollars` in the worker transaction. If the worker
    terminates after this write and before `post()`, the transaction rolls back."*

    Half right, and the half that matters is refuted here. `run_once` does NOT roll back
    when the handler raises — it calls `release(...)` on the SAME connection, and
    `release` ends in `conn.commit()`, so the handler's writes are committed alongside the
    settlement. Read from `run_once` and `queue.release`, then measured here rather than
    argued: this asserts the row through a DIFFERENT connection after the failure.

    ⚠️ WHAT IS STILL TRUE: a process that is KILLED writes nothing, because nothing
    commits. That is the designed behaviour — the claim rolls back with it and the
    delivery returns to `pending` untouched — and a review re-run after a hard kill is
    unavoidable, not a leak.
    """
    _queue_one(admin, "wk-durable")

    def _write_then_raise(conn, delivery):
        conn.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel,"
            " dollars) VALUES ('rid-durable', 7, 'acme/widgets', 12, 'abc123', %s, 0.42)",
            ('{"queued": true}',),
        )
        raise WorkerError("the comment could not be posted")

    run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_write_then_raise,
             connect=loop_connect)

    # A DIFFERENT connection, or this would be reading the transaction's own uncommitted
    # view and proving nothing.
    dollars = admin.execute(
        "SELECT dollars FROM reviews WHERE review_id = 'rid-durable'"
    ).fetchone()
    assert dollars is not None, "the row the handler wrote is gone after it raised"
    assert dollars[0] is not None, "the paid checkpoint did not survive"

    state, attempts, _last_error, _by = _row(admin, "wk-durable")
    assert state == STATE_PENDING and attempts == 1, "and the delivery still comes back"

    admin.execute("DELETE FROM reviews WHERE review_id = 'rid-durable'")
    admin.commit()


# --- what a failure says where an OPERATOR can read it -----------------------------

def test_a_handler_failure_reaches_the_JOURNAL_with_its_message_and_traceback(capsys):
    """🔴 THE HALF-HOUR OF 2026-08-29, AS AN ASSERTION.

    Every hosted review after a deploy died at the moment of publishing with
    `TypeError: post_review() got an unexpected keyword argument 'inline_placed'`. The
    delivery went back to `pending`, ran again, died again, and the third attempt hit the
    already-paid guard — so nothing was posted and the commit status sat at "reviewing…".

    Finding it took half an hour, and the reason is that the failure was written NOWHERE
    A PERSON LOOKS. `_describe` stores the class name only — deliberately, because an
    unvetted message may carry a DSN with a password, and the test above pins that. But
    the class name was then overwritten by the third attempt's `done`, and the journal
    said nothing at all. The exact same sentence is already in
    `test_a_MISSING_ENGINE_says_so_instead_of_leaving_a_bare_exception_class`: "took half
    an hour to find from a record that named nothing."

    THE JOURNAL IS NOT THE `last_error` COLUMN, and that is the whole point of fixing it
    here. The column may be read by anything the row is exported to; the journal is the
    box's own, at the same trust boundary as the process that writes it — which is why
    `handler` already prints to stderr in a dozen places.
    """
    from diffox.service import worker as worker_module

    class _Cursor:
        rowcount = 1

        def fetchone(self):
            return None

    import types
    from psycopg.pq import TransactionStatus

    class _Conn:
        #: What a real connection carries mid-claim: `run_once` asks whether the
        #: transaction is aborted before it settles, and a fake without the answer would
        #: report this contract's change in the wrong place.
        info = types.SimpleNamespace(transaction_status=TransactionStatus.INTRANS)

        def execute(self, *a, **k):
            return _Cursor()

        def commit(self):
            pass

    import contextlib

    @contextlib.contextmanager
    def _connect(_settings):
        yield _Conn()

    import datetime as _dt
    delivery = Delivery(delivery_id="d-1", event="pull_request", action="opened",
                        kind="review", body=b"{}", attempts=1, signature_ok=True,
                        received_at=_dt.datetime.now(_dt.timezone.utc))
    monkey = pytest.MonkeyPatch()
    try:
        # 🔴 THIS PATCHED `claim_next` AND THE LINE IS THE WIRING PROOF, NOT HOUSEKEEPING.
        # When `run_once` swapped to `claim_next_fairly` this test went RED — the patch
        # stopped intercepting and the real function met a `_Conn` with no `fetchall`. Had
        # it stayed green, the loop would still have been calling the unfair claim while
        # every test in `test_queue.py` proved fairness. A narrow fake reported the change
        # in the place a reader looks.
        # 🔴 THE FAKE TAKES `slots` BY NAME AND RECORDS IT, and this line has now caught
        # TWO contract changes: `claim_next` -> `claim_next_fairly` (the wiring proof), and
        # then the `slots` keyword. A `lambda *a, **k` would have swallowed both — which
        # this repository lost production time to once. What is asserted below is that the
        # loop passes the default, so a loop that dropped the argument fails here.
        # A THIRD: `waited`, the loop's memory of the waits it has said (2026-10-14). `None`
        # here, because this calls `run_once` directly and `run_forever` is what keeps one.
        seen: dict = {}

        def _fair(conn, *, worker, slots, waited):
            seen["slots"] = slots
            seen["waited"] = waited
            return delivery

        monkey.setattr(worker_module, "claim_next_fairly", _fair)
        monkey.setattr(worker_module, "release", lambda conn, did, outcome: "pending")

        def _boom(conn, d):
            raise TypeError("post_review() got an unexpected keyword argument 'x'")

        worker_module.run_once(object(), worker="w", handler=_boom, connect=_connect)
    finally:
        monkey.undo()

    assert seen == {"slots": 1, "waited": None}, (
        f"the loop did not pass `slots` through: {seen}. `run_once` defaults it to 1 and "
        "`main` is what reads the deployment's value")
    err = capsys.readouterr().err
    assert "TypeError" in err
    assert "unexpected keyword argument" in err, "the message is what names the defect"
    assert "test_worker.py" in err, "no traceback: the line that raised is not in the log"
    assert "d-1" in err, "the delivery it died on is not named"


# ---------------------------------------------------------------------------
# THE WIRING, AND IT IS ASSERTED THROUGH `run_once` ITSELF RATHER THAN THROUGH A PATCH.
# Every test proving `claim_next_fairly` is fair stays green while `run_once` still calls
# `claim_next` — the mistake made three times in the session that wrote this — so what
# these two ask is which function the REAL loop reaches.
#
# NESTED, because the fairness distinction only exists WHILE a claim is open: the claim's
# `state = 'claimed'` write is invisible to other connections until it commits, and it
# commits when the review ends. So the second worker has to poll from inside the first
# one's handler, on a connection of its own.
# ---------------------------------------------------------------------------


def test_two_deliveries_of_ONE_installation_do_not_run_at_the_same_time(
    admin, loop_connect
):
    """The promise: one customer's burst cannot take the whole fleet."""
    _queue_one(admin, "wk-fair-a", installation=7_101)
    _queue_one(admin, "wk-fair-b", installation=7_101)
    inner = []

    def _outer(_conn, _delivery):
        inner.append(
            run_once(
                _SETTINGS_ARE_NEVER_READ,
                worker="w2",
                handler=lambda _c, d: inner.append(d.delivery_id),
                connect=loop_connect,
            )
        )

    run_once(
        _SETTINGS_ARE_NEVER_READ, worker="w1", handler=_outer, connect=loop_connect
    )

    assert inner == [None], f"a second worker claimed the same installation: {inner}"


def test_two_deliveries_of_DIFFERENT_installations_DO_run_at_the_same_time(
    admin, loop_connect
):
    """THE POSITIVE CONTROL, and the test above is worthless without it: a loop that
    claimed nothing at all would satisfy that one perfectly while reviewing no pull
    requests whatsoever. The rows differ from it in exactly one field."""
    _queue_one(admin, "wk-fair-a", installation=7_101)
    _queue_one(admin, "wk-fair-b", installation=7_102)
    inner = []

    def _outer(_conn, _delivery):
        inner.append(
            run_once(
                _SETTINGS_ARE_NEVER_READ,
                worker="w2",
                handler=lambda _c, d: inner.append(d.delivery_id),
                connect=loop_connect,
            )
        )

    run_once(
        _SETTINGS_ARE_NEVER_READ, worker="w1", handler=_outer, connect=loop_connect
    )

    assert inner == ["wk-fair-b", "done"], inner


def test_a_failing_delivery_NAMES_THE_WORKER_in_the_journal(admin, loop_connect, capsys):
    """N workers write into one journal, interleaved.

    THE NAME IS WHAT JOINS THE JOURNAL TO THE ROW, and that is a sharper reason than
    "which instance": systemd already tags every line with the unit, but `claimed_by`
    holds `hostname:pid` and nothing in the journal used to carry it. So a traceback and
    the delivery row it belongs to could not be put together.
    """
    _queue_one(admin, "wk-named")

    def _boom(_conn, _delivery):
        raise RuntimeError("kaboom")

    run_once(
        _SETTINGS_ARE_NEVER_READ, worker="w-9x", handler=_boom, connect=loop_connect
    )

    err = capsys.readouterr().err
    assert "w-9x" in err, err
    assert "wk-named" in err, err


def test_MAIN_reads_the_deployment_ALLOWANCE_and_threads_it_to_the_loop(
    monkeypatch, capsys
):
    """🔴 THE WIRING, AND IT IS THE MISTAKE THIS SESSION MADE THREE TIMES. Every test
    proving `claim_next_fairly` honours `slots` stays green while `main` never reads the
    setting — the loop would then run at the default forever and the environment variable
    would be decoration. What is asserted here is the value ARRIVING at `run_forever`.

    AND THE PRINTED LINE IS ASSERTED WITH IT, because it is not decoration either: the
    other half of this decision — how many worker instances exist — lives on the box as
    `systemctl enable diffox-worker@…` and no code can read it. An operator comparing the
    fleet with this line has both halves; a K that appears nowhere is a K nobody checks.
    """
    from diffox.service import worker as worker_module
    from diffox.service.settings import Settings

    settings = Settings(
        database_url="postgresql://unused/unused",
        webhook_secret="not-a-real-secret",
        app_id="1",
        reviews_in_flight_per_installation=3,
    )
    seen: dict = {}

    def _forever(cfg, *, worker, handler, should_stop, poll_seconds, slots, **rest):
        seen["slots"] = slots
        return 0

    # 🔴 PATCHED WHERE IT IS DEFINED, NOT WHERE IT IS USED. `main` does
    # `from diffox.service.settings import load` INSIDE the function — for the import-cost
    # reason the `PLC0415` suppression marks — so `load` is never an attribute of this
    # module and
    # patching it here answers `AttributeError`. Measured by running it. The seam is the
    # module the name is looked up in AT CALL TIME.
    from diffox.service import settings as settings_module

    monkeypatch.setattr(settings_module, "load", lambda: settings)
    monkeypatch.setattr(worker_module, "run_forever", _forever)
    monkeypatch.setattr(worker_module, "_resolve_handler", lambda spec: (lambda c, d: None))

    assert worker_module.main(["--handler", "mod:fn"]) == 0

    assert seen == {"slots": 3}, f"`main` did not pass the setting through: {seen}"
    assert "slots=3 per installation" in capsys.readouterr().err


def test_RUN_FOREVER_hands_the_allowance_down_to_run_once(monkeypatch):
    """🔴 THE MIDDLE LINK, AND NOTHING MEASURED IT. The adversarial audit deleted
    `slots=slots` from `worker.run_forever`'s call and all 86 tests in
    `tests/service/{test_worker,test_settings,test_queue}.py` stayed green.

    The two neighbours each prove one END of the chain and neither proves the join:
    `test_MAIN_reads_the_deployment_ALLOWANCE_and_threads_it_to_the_loop` patches
    `run_forever` whole, so it shows main → run_forever; `test_a_handler_failure_...`
    calls `run_once` directly, so it shows run_once → claim_next_fairly. With the middle
    link cut, a box configured for `K=0` would silently run at the DEFAULT — reservations
    nobody asked for, and no surface saying so.

    `should_stop` RETURNS TRUE AFTER ONE PASS so the loop is a loop and not a single call:
    a test that stopped immediately would prove nothing about the argument surviving the
    iteration it is used in.
    """
    from diffox.service import worker as worker_module

    seen = []
    kept = []
    passes = {"n": 0}

    def _once(settings, *, worker, handler, connect, slots, waited):
        seen.append(slots)
        kept.append(waited)
        return None

    def _stop():
        passes["n"] += 1
        return passes["n"] > 1

    monkeypatch.setattr(worker_module, "run_once", _once)

    worker_module.run_forever(
        _SETTINGS_ARE_NEVER_READ, worker="w", handler=lambda c, d: None,
        should_stop=_stop, poll_seconds=0, sleep=lambda _s: None, slots=4,
    )

    assert seen == [4], (
        f"`run_forever` did not hand `slots` to `run_once`: {seen}. The deployment's "
        "allowance stops at the loop and every claim runs at the default")
    # AND THE LOOP'S MEMORY OF THE WAITS IT SAID, or every poll journals them again — a line
    # per poll, which counts polls and not waits (`queue._say_it_waits`). That it is the SAME
    # set from pass to pass is `test_a_pull_request_is_reviewed_one_round_at_a_time.py`'s.
    assert len(kept) == 1 and isinstance(kept[0], set), kept


def test_RUN_FOREVER_defaults_the_allowance_when_nobody_passes_one(monkeypatch):
    """THE FLOOR. Without it the test above passes against a `run_forever` that hard-codes
    `slots=4`, which is the same defect wearing the answer the test expects."""
    from diffox.service import worker as worker_module

    seen = []
    passes = {"n": 0}
    monkeypatch.setattr(
        worker_module, "run_once",
        lambda settings, *, worker, handler, connect, slots, waited: seen.append(slots))

    def _stop():
        passes["n"] += 1
        return passes["n"] > 1

    worker_module.run_forever(
        _SETTINGS_ARE_NEVER_READ, worker="w", handler=lambda c, d: None,
        should_stop=_stop, poll_seconds=0, sleep=lambda _s: None,
    )

    assert seen == [1], f"the default allowance is not 1: {seen}"


def test_a_handler_that_says_later_is_put_back_unspent(admin, loop_connect):
    """A rate limit is not a failure of the delivery: the attempt is handed back and the row
    waits for the time the handler named, so a diary job cannot burn its budget on a limit
    that lasts an hour."""
    _queue_one(admin, "wk-later")

    def _limited(_conn, delivery):
        raise Later(45, "GitHub rate limit")

    state = run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_limited, connect=loop_connect)
    assert state == STATE_PENDING
    row_state, attempts, last_error, _claimed_by = _row(admin, "wk-later")
    assert (row_state, attempts, last_error) == (STATE_PENDING, 0, "GitHub rate limit")
    ahead = admin.execute(
        "SELECT not_before - now() FROM webhook_deliveries WHERE delivery_id = 'wk-later'"
    ).fetchone()[0]
    assert timedelta(seconds=35) < ahead <= timedelta(seconds=45)


def test_a_later_after_an_aborted_statement_still_puts_the_row_back(admin, loop_connect):
    """The transaction is INERROR when the handler asks for later (a statement failed and was
    swallowed); `release` would fail on it, the process would die, and the claim would roll back
    with the attempt counted. The `Later` branch rolls back to the savepoint first, as the
    catch-all does."""
    _queue_one(admin, "wk-later-aborted")

    def _aborts_then_limited(conn, delivery):
        try:
            conn.execute("SELECT 1/0")
        except Exception:  # noqa: BLE001 - the statement failed; the transaction is aborted
            pass
        raise Later(45, "GitHub rate limit")

    state = run_once(_SETTINGS_ARE_NEVER_READ, worker="w", handler=_aborts_then_limited, connect=loop_connect)
    assert state == STATE_PENDING
    row_state, attempts, last_error, _ = _row(admin, "wk-later-aborted")
    assert (row_state, attempts, last_error) == (STATE_PENDING, 0, "GitHub rate limit")
