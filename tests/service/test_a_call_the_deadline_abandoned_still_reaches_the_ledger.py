"""A suggestion call the batch deadline abandoned still reaches `llm_calls` when it ends.

🔴 THE LEDGER DROPPED EVERY ONE OF THEM. `fix.publish.DEADLINE_S` stops waiting for a
batch at 45 s and never cuts a call in flight — the gateway still bills it — but
`_take_stage_calls` copied the client's ledger the moment the batch returned, so a call
that ended later appended its row to a client nobody read again. Measured in production
over 2026-09-12 … 09-21: 0 `suggestions` rows past 45 s in `llm_calls`, against
findings in dozens of reviews lost to that deadline. The one number that decides whether the
deadline should move — how long those calls actually took — was the number never kept.

THE TAKE AND THE ARMING ARE ONE ACT. A row that lands between "copy the ledger" and "start
writing late rows" would be neither taken nor written. `LateLedger.take` does both under
the lock `append` takes, so every row is taken or written — exactly once.

A LATE `ok` IS `discarded`, the outcome this ledger already has for "billed and produced
nothing a reader got" (`llm/openrouter._call_and_read`), rather than a new word.
"""
from __future__ import annotations

import json
import pathlib
import threading
import time

import pytest

from diffox.service import handler
from diffox.service.bill import Bill, CallLog, LateLedger
from tests.service.test_handler import seeded  # noqa: F401 - a fixture, found by name

_ROWS = json.loads((pathlib.Path(__file__).parent / "llm_call_rows.json")
                   .read_text(encoding="utf-8"))
#: REAL ROWS, off disk (`test_call_ledger.py` says where they came from).
_OK = next(r for r in _ROWS if r["outcome"] == "ok")
_FAILED = next(r for r in _ROWS if r["outcome"] == "failed")


# ── the ledger ───────────────────────────────────────────────────────────────────────

def test_a_row_that_lands_BEFORE_the_take_is_taken_and_not_written():
    written: list = []
    ledger = LateLedger([dict(_OK)])

    assert ledger.take(written.append) == [_OK]
    assert written == []


def test_a_row_that_lands_AFTER_the_take_is_written_and_not_taken():
    written: list = []
    ledger = LateLedger()
    taken = ledger.take(written.append)
    ledger.append(dict(_OK))

    assert taken == [] and written == [_OK]


def test_the_rows_a_client_already_had_are_KEPT_when_the_ledger_is_installed():
    """Installed after the client is built: a fake that pre-filled its ledger — and any
    client that ever records at construction — keeps what it had."""
    assert LateLedger([dict(_OK)]) == [_OK]


def _until(condition, what: str, seconds: float = 10.0) -> None:
    """Wait for `condition`, yielding the GIL — and FAIL, never hang, when it does not come.
    A broken `take` that never armed its writer used to spin this test forever."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"never happened: {what}"
        time.sleep(0)


def test_under_a_race_every_row_is_taken_or_written_EXACTLY_ONCE():
    """Producers append without stopping — yielding the GIL after each row — until told to;
    the take fires once appends are provably flowing, and they keep flowing after it. So
    the take races live appends by construction, not by the scheduler's leave.

    🔴 THE FIRST VERSION'S CONTROL WAS A COUNT OF LUCKY ROUNDS: "at least 20 of 30 rounds
    raced" was true on a laptop and 17 on CI's two-CPU runner (`e6c85ccd`). The waits
    now reach their targets or fail by name — `_until` — so a take that drops rows or never
    arms its writer fails here instead of hanging, and the producers are daemons, stopped in
    a `finally`, so a failure cannot leave eight spinning threads behind.
    """
    for _ in range(20):
        ledger, written, stop = LateLedger(), [], threading.Event()
        counts = [0] * 8

        def producer(k):
            i = 0
            while not stop.is_set():
                ledger.append({"k": k, "i": i})
                i += 1
                # YIELD after every append: eight spinning producers had appended 1.3
                # million rows (1.6 s a round) before the main thread got to look.
                time.sleep(0)
            counts[k] = i

        threads = [threading.Thread(target=producer, args=(k,), daemon=True)
                   for k in range(len(counts))]
        try:
            for thread in threads:
                thread.start()
            target = 200
            _until(lambda: len(ledger) >= target, "appends flowing before the take")
            taken = ledger.take(written.append)
            _until(lambda: len(written) >= target, "rows written after the take")
        finally:
            stop.set()
            for thread in threads:
                thread.join(5)

        total = sum(counts)
        every = {(r["k"], r["i"]) for r in taken} | {(r["k"], r["i"]) for r in written}
        assert len(taken) + len(written) == total, (len(taken), len(written), total)
        assert len(every) == total, "a row was taken AND written, or neither"


class _ReleaseHook:
    """The ledger's lock, running `hook` once, the next time it is released — the exact
    instant a second thread would get in. What makes a narrow window testable at all."""

    def __init__(self, hook):
        self._inner, self._hook = threading.Lock(), hook

    def __enter__(self):
        self._inner.acquire()

    def __exit__(self, *exc):
        self._inner.release()
        hook, self._hook = self._hook, None
        if hook is not None:
            hook()


def test_a_row_appended_THE_INSTANT_the_take_lets_go_is_written_and_not_lost():
    """DETERMINISTIC, because the race test above cannot be about a window this narrow: a
    `take` split into two locked blocks — copy, release, arm — lets a row in between that is
    neither copied nor written, and with no sleep in the gap the scheduler almost never puts
    one there. Measured: the race test passed that mutation. Here the row arrives exactly
    in the gap, every time."""
    ledger, written = LateLedger([dict(_OK)]), []
    ledger._lock = _ReleaseHook(lambda: ledger.append(dict(_FAILED)))

    taken = ledger.take(written.append)

    assert (taken, written) == ([_OK], [_FAILED])


def test_append_WAITS_for_a_take_that_holds_the_lock():
    """The other half of "exactly once": `append` reads whether it is armed under the lock
    `take` arms it under. An `append` that skipped the lock passed the race test.

    A REAL `take`, frozen INSIDE its own locked section by a wrapper, and an `append` started
    in that moment — so the lock under test is the take's, not one this test holds by hand,
    and a rendezvous proves the worker reached `append` before its being
    alive is read as blocked: alive also means "not yet scheduled".
    """
    ledger, written, seen = LateLedger(), [], {}
    reached = threading.Event()

    class _FreezeInsideTake:
        def __init__(self):
            self._inner, self._armed = threading.Lock(), True

        def __enter__(self):
            self._inner.acquire()
            if self._armed:                          # the take's own acquisition
                self._armed = False
                worker = threading.Thread(
                    target=lambda: (reached.set(), ledger.append(dict(_OK))), daemon=True)
                worker.start()
                assert reached.wait(5), "the worker never reached `append`"
                worker.join(0.3)
                seen["waited"], seen["worker"] = worker.is_alive(), worker

        def __exit__(self, *exc):
            self._inner.release()

    ledger._lock = _FreezeInsideTake()
    taken = ledger.take(written.append)
    seen["worker"].join(5)

    assert seen["waited"], "append ran while the take held the lock"
    assert (taken, written) == ([], [_OK])


def test_take_hands_out_COPIES_and_keeps_its_own():
    """"As copies" is a promise, and equality cannot see it broken."""
    ledger = LateLedger([dict(_OK)])
    taken = ledger.take(lambda row: None)
    taken[0]["outcome"] = "mutated by a reader"

    assert ledger[0]["outcome"] == _OK["outcome"]


def test_extend_and_iadd_after_the_take_are_WRITTEN_too():
    """Every client records through `append` today; a future one that `extend`s must not
    slip past the writer with the row stored and never read."""
    written: list = []
    ledger = LateLedger()
    ledger.take(written.append)
    ledger.extend([dict(_OK)])
    ledger += [dict(_FAILED)]

    assert written == [_OK, _FAILED]


def test_a_ledger_extended_by_ITSELF_terminates_as_a_list_does():
    """`list.extend(self)` doubles the list; an `extend` that iterated while appending never
    returned. Run on a thread with a bound, so a regression fails instead
    of hanging the suite."""
    ledger = LateLedger([dict(_OK)])
    worker = threading.Thread(target=ledger.extend, args=(ledger,), daemon=True)
    worker.start()
    worker.join(2)

    assert not worker.is_alive(), "extend(self) did not return"
    assert list(ledger) == [_OK, _OK]


def test_append_keeps_the_client_s_OWN_row_so_an_in_place_relabel_still_counts():
    """🔴 THE REVIEWER ASKED FOR A COPY HERE, AND A COPY WOULD BREAK A FIX. OpenRouter's
    `_call` puts ONE dict into both `self.usage` and `_call_and_read`'s `own`, which then
    relabels it `discarded` IN PLACE (`llm/openrouter.py`). A ledger that stored a copy
    would keep `ok` for a call that produced nothing — the defect that relabel exists for."""
    ledger, own = LateLedger(), []
    row = dict(_OK)
    ledger.append(row)
    own.append(row)
    own[-1]["outcome"] = "discarded"                # what `_call_and_read` does

    assert ledger.take(lambda r: None)[0]["outcome"] == "discarded"


def test_a_SLOW_write_does_not_hold_the_next_late_row():
    """The writer can wait minutes for a review row to become visible; it runs outside the
    lock so a second abandoned call's row is not queued behind the first (moving it inside
    the lock broke no test)."""
    first_in, release, seen = threading.Event(), threading.Event(), []

    def write(row):
        seen.append(row["i"])
        if row["i"] == 0:
            first_in.set()
            release.wait(5)

    ledger = LateLedger()
    ledger.take(write)
    slow = threading.Thread(target=ledger.append, args=({"i": 0},))
    slow.start()
    assert first_in.wait(5)
    fast = threading.Thread(target=ledger.append, args=({"i": 1},))
    fast.start()
    fast.join(2)
    blocked = fast.is_alive()
    release.set()
    slow.join(5)
    fast.join(5)

    assert not blocked, "the second row waited on the first one's write"
    assert seen == [0, 1]


# ── what a late row says ─────────────────────────────────────────────────────────────

def test_a_late_OK_call_is_recorded_as_DISCARDED_and_says_why():
    row = handler._late_row(dict(_OK))

    assert row["outcome"] == "discarded"
    assert "deadline" in row["reason"]
    # THE MEASUREMENT SURVIVES THE RELABEL: its seconds and its price are the point.
    assert row["seconds"] == _OK["seconds"] and row["cost"] == _OK["cost"]


def test_a_late_FAILED_call_keeps_its_own_outcome():
    """A call that failed after the deadline was not billed and produced nothing: it is
    `failed` whether or not anyone was waiting."""
    assert handler._late_row(dict(_FAILED))["outcome"] == "failed"


# ── the seam: `_take_stage_calls` arms the ledger with the review's own writer ───────

def test_the_stage_seam_TAKES_what_is_there_and_WRITES_what_comes_after():
    written: list = []

    class _Client:
        def __init__(self):
            self.usage = LateLedger([dict(_OK)])

    client, calls, bill = _Client(), CallLog(late=written.append), Bill()
    handler._take_stage_calls(calls, client, stage="suggestions", bill=bill)
    client.usage.append(dict(_FAILED))

    assert calls.rows() == [_OK]
    assert written == [_FAILED]
    # AND THE BILL IS WHOLE. A ledger that was taken loses nothing, so the total is a sum
    # and not a floor — the control for `test_a_lost_stage_ledger_is_a_partial_bill`.
    assert bill.partial is False


def test_a_review_with_NO_late_writer_takes_as_it_always_did():
    """The CLI and every test that builds `CallLog()`: nothing is armed."""
    class _Client:
        def __init__(self):
            self.usage = [dict(_OK)]

    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _Client(), stage="suggestions", bill=bill)
    assert calls.rows() == [_OK]
    assert bill.partial is False


# ── the writer: its own connection, and a review row that is not committed yet ───────

_INSTALLATION = 90_081


@pytest.fixture
def _scratch(admin, _scratch_database):
    import psycopg  # noqa: PLC0415 - the service extra; `admin` has already skipped without it

    yield lambda: psycopg.connect(_scratch_database)
    admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def _review(conn, review_id):
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
                 "VALUES (%s, %s, 'o/r', 1, %s, '{}')", (review_id, _INSTALLATION, review_id))


def _landed(admin, review_id):
    return admin.execute("SELECT outcome, seconds FROM llm_calls WHERE review_id = %s",
                         (review_id,)).fetchall()


def test_the_writer_lands_the_row_on_ITS_OWN_connection(admin, _scratch):
    _review(admin, "late-1")
    write = handler._late_calls(_scratch, "late-1", delivery_id="d1", delivery_attempt=1,
                                _sleep=lambda s: None)
    write(dict(_OK))

    assert _landed(admin, "late-1") == [("discarded", _OK["seconds"])]


def test_a_review_row_NOT_YET_COMMITTED_is_waited_for_and_not_lost(admin, _scratch):
    """A mention's review row is filed inside the worker's claim and commits when the
    delivery does; a late call can end before that. The first write meets the foreign key,
    the writer waits, the claim commits, the second write lands."""
    claim = _scratch()
    _review(claim, "late-2")                       # filed, NOT committed
    attempts: list = []

    def _sleep(seconds):
        attempts.append(seconds)
        if len(attempts) == 2:                      # the delivery finishes meanwhile
            claim.commit()

    handler._late_calls(_scratch, "late-2", delivery_id="d2", delivery_attempt=1,
                        _sleep=_sleep)(dict(_OK))
    claim.close()

    assert _landed(admin, "late-2") == [("discarded", _OK["seconds"])]
    assert len(attempts) >= 2, "control: the first write really met an invisible review"


def test_a_review_that_NEVER_becomes_visible_is_journalled_and_raises_nothing(
        admin, _scratch, capsys):
    """The writer runs on an abandoned daemon thread; a raise there reaches nobody. What
    reaches the journal is the row's own seconds, so the measurement survives even this."""
    handler._late_calls(_scratch, "late-never", delivery_id="d3", delivery_attempt=1,
                        _sleep=lambda s: None)(dict(_OK))

    assert _landed(admin, "late-never") == []
    err = capsys.readouterr().err
    assert "late" in err and "late-never" in err and str(_OK["seconds"]) in err
    # AND WHAT KIND OF CALL IT WAS: the outcome left this line once in a refactor.
    assert "outcome=discarded" in err, err


def test_a_TRANSIENT_database_error_is_retried_and_the_row_lands(admin, _scratch):
    """A dropped connection is the same "not now" as an invisible review; losing the row to
    the first one is the single-attempt loss the retry exists to avoid."""
    import psycopg  # noqa: PLC0415

    _review(admin, "late-4")
    failures = iter([psycopg.OperationalError("the server closed the connection"),
                     psycopg.OperationalError("connection refused")])

    def flaky():
        for exc in failures:
            raise exc
        return _scratch()

    handler._late_calls(flaky, "late-4", delivery_id="d4", delivery_attempt=1,
                        _sleep=lambda s: None)(dict(_OK))

    assert _landed(admin, "late-4") == [("discarded", _OK["seconds"])]


def test_a_PROGRAMMING_error_is_journalled_at_once_and_NOT_retried(capsys):
    """Retrying a `TypeError` for three and a half minutes would dress a bug as weather."""
    calls: list = []
    waits: list = []

    def broken():
        calls.append(1)
        raise TypeError("connect() got an unexpected keyword")

    handler._late_calls(broken, "late-5", delivery_id="d5", delivery_attempt=1,
                        _sleep=waits.append)(dict(_OK))

    assert calls == [1]
    # "AT ONCE", OBSERVED: the schedule's first wait and none of the retry waits.
    assert waits == [handler._LATE_WRITE_WAITS[0]], waits
    assert "TypeError" in capsys.readouterr().err


def test_the_writer_raises_NOTHING_even_when_its_own_wait_fails(capsys):
    """It runs on an abandoned thread; "raises nothing" has to hold for every line of it —
    `_sleep` sat outside the `try`."""
    def boom(seconds):
        raise RuntimeError("the clock broke")

    handler._late_calls(lambda: None, "late-6", delivery_id="d6", delivery_attempt=1,
                        _sleep=boom)(dict(_OK))

    err = capsys.readouterr().err
    # THE FAILURE THIS TEST IS ABOUT, named — not any journalled error with the review's id.
    assert "late-6" in err and "RuntimeError" in err and "the clock broke" in err, err


def test_a_row_that_is_NOT_A_MAPPING_is_journalled_and_raises_nothing(capsys):
    """The description of the row sat outside the guard, so a row without `.get` raised
    from the one line meant to report it."""
    handler._late_calls(lambda: None, "late-7", delivery_id="d7", delivery_attempt=1,
                        _sleep=lambda s: None)(["not", "a", "row"])

    err = capsys.readouterr().err
    assert "late-7" in err and "the row could not be read" in err, err


# ── the wiring: the seam is only worth something if the two ends are connected ───────

def test_the_suggestion_stage_INSTALLS_the_late_ledger_before_its_batch(tmp_path, monkeypatch):
    """Every test above hands the seam a client that already carries a `LateLedger`, so a
    `_suggester` that forgot to install one would leave all of them green."""
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import Bill
    from diffox.service.settings import Settings
    from tests.service.test_the_button_is_wired import _capture

    class _Client:
        def __init__(self):
            self.usage = []

    client, written = _Client(), []
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")

    handler._suggester(_capture(tmp_path), bill=Bill(), calls=CallLog(late=written.append),
                       settings=on)({"abc123"})
    client.usage.append(dict(_OK))                  # the abandoned call ends now

    assert written == [_OK]


def test_a_client_whose_ledger_CANNOT_be_replaced_costs_the_late_rows_and_not_the_review(
        tmp_path, monkeypatch, capsys):
    """`_suggester` sits in front of the post, where a raise sends the delivery back to
    `pending` and buys the whole review again. Installing the ledger was unguarded."""
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import Bill
    from diffox.service.settings import Settings
    from tests.service.test_the_button_is_wired import _capture

    class _Client:
        usage = property(lambda self: [])            # readable, not replaceable

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={"abc123": "x"}, eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")

    out = handler._suggester(_capture(tmp_path), bill=Bill(), calls=CallLog(late=print),
                             settings=on)({"abc123"})

    assert out == {"abc123": "x"}, "the button survived"
    # WHAT IS LOST IS SAID. (An `isinstance(_Client().usage, LateLedger)` stood here and
    # could not fail: the property hands out a fresh list on every read.)
    assert "late rows" in capsys.readouterr().err


def test_a_client_whose_ledger_RAISES_on_read_costs_its_rows_and_not_the_review(
        tmp_path, monkeypatch, capsys):
    """`hasattr` swallows `AttributeError` and lets everything else out, and both the
    install and `_take_stage_calls` asked it in front of the post."""
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import Bill
    from diffox.service.settings import Settings
    from tests.service.test_the_button_is_wired import _capture

    class _Client:
        @property
        def usage(self):
            raise RuntimeError("the ledger is on fire")

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={"abc123": "x"}, eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")

    out = handler._suggester(_capture(tmp_path), bill=Bill(), calls=CallLog(late=print),
                             settings=on)({"abc123"})

    assert out == {"abc123": "x"}, "the review was lost to a ledger"
    err = capsys.readouterr().err
    assert "late rows" in err and "could not be taken" in err, err


def test_an_AttributeError_raised_INSIDE_the_ledger_is_said_at_the_install_too(
        tmp_path, monkeypatch, capsys):
    """`hasattr` turned it into a silent skip at the install, and the loss surfaced only a
    step later as "keeps no ledger". One read says it at both."""
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import Bill
    from diffox.service.settings import Settings
    from tests.service.test_the_button_is_wired import _capture

    class _Client:
        @property
        def usage(self):
            raise AttributeError("boom")

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={"abc123": "x"}, eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")

    handler._suggester(_capture(tmp_path), bill=Bill(), calls=CallLog(late=print),
                       settings=on)({"abc123"})

    err = capsys.readouterr().err
    assert "late rows" in err and "boom" in err, err


def test_the_review_hands_its_CallLog_a_writer_for_ITS_OWN_review(seeded, tmp_path,  # noqa: F811
                                                                  monkeypatch):
    from diffox.service.records import _ReviewKey, review_id_for_delivery
    from tests.service.test_handler import _USAGE, _review

    armed: list = []
    real = handler._late_calls

    def spy(connect, review_id, **kw):
        armed.append((review_id, kw))
        return real(connect, review_id, **kw)

    monkeypatch.setattr(handler, "_late_calls", spy)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE)
    # THE ID THIS DELIVERY FILES UNDER, derived the way the handler derives it — not a
    # membership test over every row of the pull request, which any stale id would pass.
    ours = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                             head_sha="abc123"))

    assert len(armed) == 1, armed
    assert armed[0][0] == ours, (armed, ours)
    assert armed[0][1]["delivery_id"], "the row must say which delivery paid for it"
