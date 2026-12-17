# tests/service/test_a_second_delivery_waits_for_the_first.py
"""Two deliveries on one head IN FLIGHT AT ONCE — the case no two-delivery test before this one could reach, because
each of them ran its deliveries one after the other on one connection, where the first one's work is already there
for the second to read.

🔴 MEASURED IN PRODUCTION (2026-10-06): a push, and two
seconds later a reply whose code span named `@diffoxai review`. The push's review was still running, and a claim is a
transaction that stays open for the whole review (`worker`'s docstring), so the published mark it wrote was invisible
to the second delivery: it read "not published", posted a "reviewing…" placeholder of its own, waited at its first
write to the row, ran the engine again once the first had committed, ended at the duplicate check — and left its
placeholder on the pull request for good, after its own `complete` had written its funnel and its dollars over the
review that was published. `handler._review_in`'s published-head gate was the fix for a second delivery arriving
AFTER the first committed (2026-09-21); this is the one arriving DURING it.

THE FIRST DELIVERY IS STOPPED WHERE PRODUCTION'S WAS: at its "reviewing" status, after it has read the row and before
it has written to it. Stopped any later, its first write already holds the row, and the second delivery's
`INSERT … ON CONFLICT DO NOTHING` queues behind that write by itself — the accidental serialisation that kept this
out of reach of every test that let the first delivery get that far. Both waits were measured on PostgreSQL rather than
read.

A REAL SECOND CONNECTION, because what is under test is what one transaction can see of another's. On one connection
the second delivery reads the first's uncommitted mark and passes for the wrong reason.
"""
from __future__ import annotations

import contextlib
import threading
import time

import pytest

from diffox.service import records
from diffox.service.handler import review
from tests.service.test_a_paid_review_refused_by_a_gate_is_refunded import _A, _B, _World, _credit, _rid
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    keyed, _Delivery,
    _mention_body,
    _quiet_addressed,
    _quiet_judge,
    _quiet_notice,
    _quiet_react,
    _quiet_react_comment,
    _quiet_supersede,
    _quiet_unreact,
    seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate", "operator_key")

#: How long one step may take before the test calls it stuck rather than slow. Every wait below ends the moment its
#: condition holds, so this is spent only on a failure — generous, because the shuffled suite on CI is slower than a
#: laptop.
_PATIENCE = 20.0

#: The comment ids each side would post, so the record can say whose is whose.
_FIRST_SUMMARY, _SECOND_SUMMARY = 4242, 7777
_PLACEHOLDER = {"first": 7788, "second": 7799}


class _Stops(_World):
    """The first delivery: it STOPS at its "reviewing" status — after reading the row, before writing to it — until
    the test lets it go."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.stopped = threading.Event()
        self.go = threading.Event()

    def _label(self, *a, **k):
        super()._label(*a, **k)
        if k.get("state") == "pending" and not self.stopped.is_set():
            self.stopped.set()
            if not self.go.wait(_PATIENCE):
                raise AssertionError("the first delivery was never let go")


def _drive(world: _World, delivery: _Delivery, *, post):
    """`_World.once` with the delivery handed in, so the second one can be a mention as production's was."""
    world.spawned.clear()
    return review(world.conn, delivery, settings=world.settings, own_key_for=keyed(world.conn),
                  google_api_key="k", token_for=lambda i: "t",
                  workspace=str(world.tmp_path), run=world.run, post=post,
                  status=world._label, existing=lambda *a, **k: None,
                  react=_quiet_react, unreact=_quiet_unreact,
                  react_comment=_quiet_react_comment, notice=_quiet_notice,
                  addressed=_quiet_addressed, supersede=_quiet_supersede,
                  living=lambda *a, **k: None, judge=_quiet_judge)


def _in_thread(name: str, fn):
    """Run `fn` on a thread of its own; its answer or its exception lands in the returned box."""
    box: dict = {}

    def body():
        try:
            box["out"] = fn()
        except BaseException as exc:  # noqa: BLE001 - carried to the test's own thread, which asserts on it
            box["exc"] = exc

    thread = threading.Thread(target=body, name=name, daemon=True)
    thread.start()
    return thread, box


def _waits_on_a_lock(admin, conn) -> bool:
    row = admin.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
                        (conn.info.backend_pid,)).fetchone()
    return row is not None and row[0] == "Lock"


def _blocked_or_finished(admin, conn, thread) -> str:
    """`"lock"` once the second delivery's connection waits on a lock, `"finished"` if its thread ends first."""
    deadline = time.monotonic() + _PATIENCE
    while time.monotonic() < deadline:
        if _waits_on_a_lock(admin, conn):
            return "lock"
        if not thread.is_alive():
            return "finished"
        time.sleep(0.02)
    return "neither"


_SECOND = {
    "a redelivery of the push": lambda: _Delivery(delivery_id=_B),
    "a mention typed while it runs": lambda: _Delivery("issue_comment", body=_mention_body(),
                                                       delivery_id=_B, kind="mention"),
}


class _Run:
    """What `_two_deliveries` hands a test: both deliveries, their threads and answers, and who posted what."""

    def __init__(self, first: _Stops, later: _World, other):
        self.first, self.later, self.other = first, later, other
        self.placeholders: list = []
        self.edits: list = []
        self.t1 = self.t2 = None
        self.out1: dict = {}
        self.out2: dict = {}


@contextlib.contextmanager
def _two_deliveries(first_conn, admin, another_connection, tmp_path, monkeypatch, second):
    """The first delivery started on `first_conn` and STOPPED at its "reviewing" status, then the second started on
    a connection of its own. Yields both, and ends both whatever the test asserted."""
    # COMMITTED MONEY: the second delivery reads the balance on a connection of its own, and without a credit it can
    # see it would end at the balance gate — a refusal that is not this test's subject and would pass it by accident.
    _credit(admin, 5)
    # AND ITS KEY, for the same reason: both deliveries read it (`hold_a_key`).
    keyed(admin)
    for side in ("first", "second"):
        (tmp_path / side).mkdir()
    # A WAIT THAT NEVER ENDS ENDS HERE INSTEAD: a statement queued behind the other connection fails after this long,
    # so a broken build reports a failure rather than hanging the suite.
    other = another_connection()
    for conn in (first_conn, other):
        conn.execute("SET lock_timeout = '30s'")
        conn.commit()

    first = _Stops(first_conn, tmp_path / "first", monkeypatch)
    run = _Run(first, _World(other, tmp_path / "second", monkeypatch), other)
    # WHO POSTED WHAT, by thread: both deliveries go through the same module functions.
    monkeypatch.setattr("diffox.service.handler.post_pending",
                        lambda *a, **k: run.placeholders.append(threading.current_thread().name)
                        or _PLACEHOLDER[threading.current_thread().name])
    monkeypatch.setattr("diffox.service.handler.edit_comment",
                        lambda target, cid, body, *, token:
                        run.edits.append((threading.current_thread().name, cid)))
    try:
        run.t1, run.out1 = _in_thread("first", lambda: first.once(1, post=lambda *a, **k: _FIRST_SUMMARY,
                                                                   delivery_id=_A))
        assert first.stopped.wait(_PATIENCE), f"the first delivery never reached its status: {run.out1}"
        run.t2, run.out2 = _in_thread("second", lambda: _drive(run.later, _SECOND[second](),
                                                                post=lambda *a, **k: _SECOND_SUMMARY))
        yield run
    finally:
        first.go.set()
        # WHATEVER STILL WAITS, WAITS ON THE OTHER CONNECTION: end each connection whose thread is done, so the other
        # can finish, and go round until both have. A fixed number of rounds was the defect: the round that freed one
        # thread let it write again, and the connection it then left open held the row the fixtures' cleanup deletes
        # — a red run hung instead of failing (found by a mutant that writes to the row before the status).
        deadline = time.monotonic() + 3 * _PATIENCE
        while True:
            for thread, conn in ((run.t1, first_conn), (run.t2, other)):
                if thread is not None and not thread.is_alive():
                    conn.rollback()
            alive = [thread for thread in (run.t1, run.t2) if thread is not None and thread.is_alive()]
            if not alive or time.monotonic() > deadline:
                break
            for thread in alive:
                thread.join(0.2)
        # What the committed review left that the fixtures do not take back: the money.
        admin.execute("DELETE FROM balance_events WHERE installation_id = 7")


@pytest.mark.parametrize("second", list(_SECOND))
def test_a_SECOND_DELIVERY_while_the_first_is_REVIEWING_waits_for_it_and_ends_on_its_published_review(
        seeded, admin, another_connection, tmp_path, monkeypatch, second):  # noqa: F811
    with _two_deliveries(seeded, admin, another_connection, tmp_path, monkeypatch, second) as run:
        state = _blocked_or_finished(admin, run.other, run.t2)
        assert state == "lock", (
            f"the second delivery did not wait for the first ({state}): placeholders={run.placeholders}, "
            f"engine={run.later.spawned}, status={run.later.labels}, answer={run.out2}")
        assert "second" not in run.placeholders, f"it posted a placeholder before waiting: {run.placeholders}"
        assert run.later.spawned == [] and run.later.labels == [], (run.later.spawned, run.later.labels)

        run.first.go.set()
        run.t1.join(_PATIENCE)
        assert not run.t1.is_alive() and run.out1.get("out") == _FIRST_SUMMARY, run.out1
        # THE WINDOW ITSELF, and the floor under every assertion below: the first delivery has published, inside a
        # transaction nobody else can read yet — so a second delivery that did not wait for it reads "not published".
        assert records.published_comment(seeded, _rid()) == _FIRST_SUMMARY
        assert records.published_comment(admin, _rid()) is None
        # STILL WAITING, read by the same poll as above and not by one sample: `pg_stat_activity` answers for an
        # instant.
        state = _blocked_or_finished(admin, run.other, run.t2)
        assert state == "lock", f"the second delivery stopped waiting too early: {state!r}"
        published = seeded.execute("SELECT dollars, funnel FROM reviews WHERE review_id = %s",
                                    (_rid(),)).fetchone()

        seeded.commit()  # `queue.release`: the first claim ends, and its review becomes everybody's
        run.t2.join(_PATIENCE)
        assert not run.t2.is_alive(), "the second delivery is still waiting after the first committed"
        assert "exc" not in run.out2, run.out2
        assert run.out2.get("out") == _FIRST_SUMMARY, "it answers with the review that is on the pull request"
        assert run.placeholders == ["first"], f"a second placeholder went up: {run.placeholders}"
        assert run.later.spawned == [], f"the second delivery bought work for a published head: {run.later.spawned}"
        assert run.later.labels == [], f"the second delivery wrote the commit's status: {run.later.labels}"
        assert [who for who, _cid in run.edits if who == "second"] == [], run.edits

        runs = admin.execute("SELECT delivery_id FROM engine_runs WHERE review_id = %s", (_rid(),)).fetchall()
        assert [r[0] for r in runs] == [_A], f"the engine ran for more than the first delivery: {runs}"
        ledger = admin.execute("SELECT kind FROM balance_events WHERE review_id = %s AND kind IN ('review', 'refund')",
                               (_rid(),)).fetchall()
        assert ledger == [], f"no review writes a ledger line, nor gives one back (cleanup 8d of the own-key program): {ledger}"
        after = admin.execute("SELECT dollars, funnel FROM reviews WHERE review_id = %s", (_rid(),)).fetchone()
        assert after == published, "the second delivery's record was written over the published review's"


@pytest.mark.parametrize("second", list(_SECOND))
def test_WITHOUT_the_hold_the_same_two_deliveries_race(
        seeded, admin, another_connection, tmp_path, monkeypatch, second):  # noqa: F811
    """THE CONTROL THE TEST ABOVE STANDS ON: the same two deliveries with the hold taken away, and the second goes
    through untouched — its own placeholder, its own engine run, its own summary — while the first stands stopped.

    The test above stops the first delivery at its "reviewing" status because that comes BEFORE its first write to
    the row. Stopped after one, the second delivery's upsert would queue behind that write by itself, and the test
    above would pass with no hold at all. A write added before that status turns THIS test red,
    which is the news that the test above has stopped proving anything."""
    monkeypatch.setattr("diffox.service.records.hold_review", lambda conn, review_id: None)
    with _two_deliveries(seeded, admin, another_connection, tmp_path, monkeypatch, second) as run:
        state = _blocked_or_finished(admin, run.other, run.t2)
        assert state == "finished", (
            f"without the hold the second delivery still waited ({state}): something writes to the row before the "
            "first delivery's status, so the test above no longer shows what the hold does")
        assert "exc" not in run.out2, run.out2
        assert run.out2.get("out") == _SECOND_SUMMARY, run.out2
        assert "second" in run.placeholders and "review" in run.later.spawned, (run.placeholders,
                                                                               run.later.spawned)


def test_a_HELD_row_makes_a_second_holder_wait_and_still_takes_the_late_writer_s_calls(
        seeded, another_connection):  # noqa: F811
    """`records.hold_review`'s two promises, each the other's control. A second hold WAITS — a hold that took no lock
    lets the race above back in. An insert that names the row in a foreign key does NOT: `handler._late_calls` writes
    `llm_calls` rows on a connection of its own while the claim holding the row may still be open, and `FOR UPDATE`
    would queue them behind it."""
    psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
    holder, other = another_connection(), another_connection()
    records.hold_review(holder, _rid())
    try:
        other.execute("SET lock_timeout = '1s'")
        try:
            records.hold_review(other, _rid())
            waited = False
        except psycopg.errors.LockNotAvailable:
            waited = True
        assert waited, "a second hold went through while the first was held: the hold takes no lock"
        other.rollback()

        other.execute("SET lock_timeout = '1s'")
        try:
            landed = records.record_calls(other, _rid(), [{"stage": "lens", "model": "m", "attempt": 0,
                                                           "outcome": "ok"}])
        except psycopg.errors.LockNotAvailable:
            landed = None
        assert landed == 1, "the late writer's call queued behind the hold: it locks harder than a second hold needs"
    finally:
        other.rollback()
        holder.rollback()


def test_a_hold_on_a_row_that_is_not_there_says_so(seeded):  # noqa: F811
    """The row is filed before it is held, so nothing to hold is a drifted identity — said, because a hold that held
    nothing would let the race back in without a sound."""
    try:
        records.hold_review(seeded, "no-such-review")
        said = False
    except records.ReviewRowMissing:
        said = True
    assert said, "a hold on a row that does not exist passed in silence"
