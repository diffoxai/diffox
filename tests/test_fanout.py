"""What `diffox.fanout` promises the two stages that sit in front of the post.

Both callers say "raises nothing" in their own docstrings, and both are called where an
exception returns the delivery to `pending` and buys the review a second time. Everything
below is that promise, and the ORDER promise, asserted against real threads rather than a
scripted clock — the two tests this file replaced drove their deadlines with hand-written
clock sequences that encoded the sequential implementation's read order, and neither
could survive the calls being started together.
"""
from __future__ import annotations

import threading
import time

import pytest

from diffox import fanout


def _gate():
    """An event a slow worker waits on, so a test never depends on wall-clock length."""
    return threading.Event()


def test_every_item_gets_an_answer_IN_ITS_OWN_POSITION():
    """ORDER IS THE CONTRACT and threads finish in whatever order the endpoint answers.
    A result that drifted one slot over would attach one finding's patch to another's
    anchor — a button that edits the wrong code."""
    def _work(item):
        if item == "b":
            time.sleep(0.25)          # answers LAST however early it was asked
        return item.upper()

    out = fanout.fan_out(["a", "b", "c"], _work, deadline_s=5.0)

    assert [ran.state for ran in out] == [fanout.DONE] * 3, out
    assert [ran.value for ran in out] == ["A", "B", "C"], out


def test_a_slow_item_is_ABANDONED_and_the_others_keep_their_answers():
    """The whole reason this module exists. Sequentially the slow one blocked the queue
    and everything behind it was skipped; here it is the only casualty."""
    release = _gate()
    seen = []
    lock = threading.Lock()

    def _work(item):
        with lock:
            mine = len(seen)
            seen.append(item)
        if mine == 0:
            release.wait(timeout=30)
        return item

    try:
        out = fanout.fan_out([1, 2, 3], _work, deadline_s=0.4)
    finally:
        release.set()

    assert len(seen) == 3, "an item was never asked about: this is a reordering, not a fix"
    assert sum(1 for ran in out if ran.state == fanout.DONE) == 2, out
    assert sum(1 for ran in out if ran.state == fanout.UNFINISHED) == 1, out


def test_a_work_that_RAISES_comes_back_as_a_record_and_never_escapes():
    """Both callers promise to raise nothing, and both sit in front of the post — an
    exception there returns the delivery to `pending` and pays for the review twice."""
    def _work(item):
        raise ValueError(f"no good: {item}")

    out = fanout.fan_out(["x"], _work)

    assert out[0].state == fanout.RAISED
    assert out[0].error_type == "ValueError"
    assert "no good: x" in out[0].error


# THE WARNING IS THE EVIDENCE, not noise to be hidden. pytest raises
# `PytestUnhandledThreadExceptionWarning` precisely BECAUSE the `KeyboardInterrupt`
# reached the interpreter's thread hook instead of being caught — which is the thing this
# test asserts. Silenced here rather than suite-wide so that the same warning from any
# other test still surfaces.
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_BaseException_is_NOT_swallowed():
    """🔴 THE FLOOR UNDER THE CATCH. `except Exception` is deliberate: a `KeyboardInterrupt`
    or a `SystemExit` inside a worker must not be recorded as a failed call and forgotten
    — the process is being asked to stop. The item comes back UNFINISHED, which is what
    the callers turn into their honest "the thread ended without an answer" wording."""
    def _work(item):
        raise KeyboardInterrupt

    out = fanout.fan_out(["x"], _work, deadline_s=1.0)

    assert out[0].state == fanout.UNFINISHED, out[0]
    assert out[0].error_type is None, out[0]


def test_the_CEILING_bounds_HOW_MANY_AT_ONCE_and_not_how_many_are_asked():
    """🔴 THE FIRST VERSION DROPPED THE TAIL AND THIS TEST ASSERTED THAT.

    `WORKERS` was applied as `items[:workers]` and everything past it came back as a
    failed call. The shipped `Config.attention_budget` is 8 and CONFIRMED findings publish
    outside it, so an ordinary review lost buttons for no time and no money reason — and
    the funnel reported them as calls that reached a client and failed, which is what an
    operator reads as "the endpoint is refusing".

    A concurrency ceiling is a promise about CONNECTIONS, so that is what is measured
    here: every item is asked about, and never more than `workers` at the same moment.
    """
    workers = 3
    live = {"now": 0, "peak": 0}
    asked = []
    lock = threading.Lock()

    def _work(item):
        with lock:
            live["now"] += 1
            live["peak"] = max(live["peak"], live["now"])
            asked.append(item)
        time.sleep(0.05)
        with lock:
            live["now"] -= 1
        return item

    out = fanout.fan_out(list(range(9)), _work, workers=workers, deadline_s=30.0)

    assert sorted(asked) == list(range(9)), asked
    assert [ran.state for ran in out] == [fanout.DONE] * 9, out
    assert live["peak"] <= workers, live["peak"]
    # AND THE CEILING WAS ACTUALLY REACHED, or this test would pass on a run that never
    # got two calls open at once and proved nothing about the bound.
    assert live["peak"] > 1, live["peak"]


def test_NO_DEADLINE_waits_for_every_answer():
    """`deadline_s=None` is a real third state and not "zero": a caller passing it is
    asking for every answer however long it takes, and a run that abandoned work nobody
    put a clock on would be inventing a ceiling."""
    def _work(item):
        time.sleep(0.1)
        return item

    out = fanout.fan_out([1, 2, 3], _work, deadline_s=None)

    assert [ran.state for ran in out] == [fanout.DONE] * 3, out


def test_an_empty_list_is_an_empty_answer_and_starts_nothing():
    """The floor. A stage with nothing eligible must not open a thread, and must not
    report a deadline for a batch it never began."""
    started = []
    assert fanout.fan_out([], lambda item: started.append(item), deadline_s=1.0) == []
    assert started == []


@pytest.mark.parametrize("deadline", [0.0, -1.0])
def test_a_deadline_ALREADY_SPENT_asks_NOTHING_and_says_nothing_was_spent(deadline):
    """A zero or negative deadline means no worker ever takes work, so the honest answer
    is SKIPPED and not UNFINISHED: the difference between the two is whether the money
    was spent, and here it was not. A caller that collapsed them would publish a price it
    never paid."""
    asked = []
    out = fanout.fan_out([1, 2], lambda item: asked.append(item), deadline_s=deadline)

    assert asked == [], "a call was started under a deadline that was already spent"
    assert [ran.state for ran in out] == [fanout.SKIPPED] * 2, out


def test_AN_ENDING_WITH_NO_MEASUREMENT_reports_None_and_never_ZERO():
    """🔴 A MISSING MEASUREMENT MUST BE RECORDED AS `None`, NEVER AS `0` — `CLAUDE.md`,
    verbatim, and this field broke it for the two endings that have no measurement.

    `Ran.seconds` defaulted to `0.0`, so an abandoned call and a call nobody started both
    reported "it took no time". `comment/titles` passes this straight into its journal
    line, so a title stage that waited out its whole 45 s deadline printed
    `seconds=0.0` — which an operator reads as a stage that was never asked, in the one
    field they would use to decide whether the deadline is sized right. The three
    consumers (`Titled`, `Patch`, `Translated`) all type this `float | None` already.

    DONE AND RAISED KEEP A REAL NUMBER: those were measured, and `None` there would throw
    away a measurement that exists.
    """
    out = fanout.fan_out([1, 2], lambda item: None, deadline_s=-1.0)
    assert [ran.state for ran in out] == [fanout.SKIPPED] * 2, out
    assert [ran.seconds for ran in out] == [None, None], (
        "nothing was started, so there is no duration; `0.0` says the call was instant")

    blocked = _gate()
    slow = fanout.fan_out([1], lambda item: blocked.wait(30.0), deadline_s=0.3)
    assert slow[0].state == fanout.UNFINISHED, slow
    assert slow[0].seconds is None, (
        "the call was abandoned mid-flight; how long it ends up taking is unknowable "
        "from here, and 0.0 is the one answer that is certainly wrong")
    blocked.set()

    done = fanout.fan_out([1], lambda item: None, deadline_s=5.0)
    assert done[0].seconds is not None and done[0].seconds >= 0.0, done


def test_a_detached_giveup_reports_no_duration_rather_than_zero():
    """`Detached`'s twin of the rule above: the handle's UNFINISHED is built by `ran()`
    rather than by `fan_out`, so it needs its own assertion or the give-up path keeps the
    dataclass default."""
    blocked = _gate()
    ran = fanout.detach(lambda: blocked.wait(30.0), deadline_s=0.3).ran()

    assert ran.state == fanout.UNFINISHED and ran.seconds is None, ran
    blocked.set()


def test_UNFINISHED_and_SKIPPED_are_told_apart_in_the_SAME_batch():
    """🔴 THE DISTINCTION THE BILL DEPENDS ON, in the one run where both happen.

    With one worker and three items: the first is started and abandoned when the clock
    runs out — its money IS spent — and the other two are never taken. A single word for
    both would report a price the caller did not pay for two of the three.
    """
    release = _gate()
    asked = []

    def _work(item):
        asked.append(item)
        release.wait(timeout=30)
        return item

    try:
        out = fanout.fan_out([1, 2, 3], _work, workers=1, deadline_s=0.3)
    finally:
        release.set()

    assert asked == [1], asked
    assert out[0].state == fanout.UNFINISHED, out[0]
    assert [ran.state for ran in out[1:]] == [fanout.SKIPPED] * 2, out


def test_seconds_is_measured_around_the_WHOLE_of_work():
    """The reader's question is how long the item took, not how long the client did."""
    out = fanout.fan_out([1], lambda item: time.sleep(0.2), deadline_s=5.0)

    assert out[0].seconds >= 0.2, out[0]
    # AND IT IS NOT THE BATCH'S. A per-item field carrying the batch's elapsed time would
    # make `sum(seconds)` meaningless, which is the number the funnel publishes.
    assert out[0].seconds < 5.0, out[0]


# --- detach ------------------------------------------------------------------------
#
# `fan_out` blocks its caller until the batch is done, which is right for a stage whose
# answer is needed on the next line. The handler needs the other half: two reader stages
# started BEFORE placement and read AFTER the synthesiser, so a review pays the longest
# of the three rather than their sum. That was a `ThreadPoolExecutor`, and the executor
# registers an `atexit` hook that JOINS its workers — measured with `pool_exit.py`, a
# `.result(timeout=0.5)` gave up at 0.51 s and the interpreter did not exit until 4.00 s,
# the whole length of the abandoned call. On the box that is `TimeoutStopSec` during a
# deploy, with a SIGKILL and a re-claimed delivery behind it. So the same daemon threads
# `fan_out`'s docstring already argues for, with the waiting moved to the reader.


def test_a_detached_stage_that_never_answers_gives_up_at_its_deadline():
    """THE DEFECT, IN ONE LINE. `_settled` called `.result()` with no timeout at all, in
    front of the post, so a title call that streamed for 2994 s (a real row on disk, under
    a client whose read timeout was 600 s) held the customer's comment for the whole of
    it."""
    blocked = _gate()
    began = time.monotonic()

    handle = fanout.detach(lambda: blocked.wait(30.0), deadline_s=0.3)
    ran = handle.ran()

    assert ran.state == fanout.UNFINISHED, ran
    assert ran.value is None, ran
    assert time.monotonic() - began < 5.0, "the reader waited for the abandoned call"
    blocked.set()


def test_a_detached_stage_runs_on_a_DAEMON_thread():
    """WHAT MAKES THE GIVE-UP REAL. Giving up on the answer buys nothing if the
    interpreter still joins the thread on the way out — that is exactly what
    `ThreadPoolExecutor.shutdown(wait=False)` does NOT lift, and it is the half
    `.result(timeout=…)` alone would have left in place."""
    seen: dict = {}
    blocked = _gate()

    def _work():
        seen["daemon"] = threading.current_thread().daemon
        blocked.wait(30.0)

    handle = fanout.detach(_work, deadline_s=0.3)
    handle.ran()

    assert seen.get("daemon") is True, (
        "an abandoned reader call must be abandoned by the interpreter too, or a deploy "
        "waits out the endpoint at TimeoutStopSec")
    blocked.set()


def test_a_detached_answer_comes_back_whole_and_the_state_says_DONE():
    """The positive control: the mechanism must still deliver an ordinary answer, or the
    test above is satisfied by a stage that never works at all."""
    handle = fanout.detach(lambda: {"lang": "tr"}, deadline_s=5.0)
    ran = handle.ran()

    assert ran.state == fanout.DONE and ran.value == {"lang": "tr"}, ran
    assert ran.seconds >= 0.0


def test_a_detached_stage_that_RAISES_is_a_record_and_never_escapes():
    """Both callers promise to raise nothing and both sit in front of the post, where an
    escaping exception returns the delivery to `pending` and buys the review twice. This
    is `fan_out`'s promise, on the same mechanism."""
    def _boom():
        raise RuntimeError("the endpoint hung up")

    ran = fanout.detach(_boom, deadline_s=5.0).ran()

    assert ran.state == fanout.RAISED and ran.error_type == "RuntimeError", ran
    assert "hung up" in ran.error


def test_a_detached_BaseException_is_RECORDED_and_not_reported_as_a_deadline():
    """🔴 A `BaseException` WAS READ BACK AS "THE STAGE DID NOT ANSWER IN TIME".

    `_run` caught only `Exception`, so a `KeyboardInterrupt`, a `SystemExit` or a
    `MemoryError` left `_ran` as `None` — and `ran()` then built an UNFINISHED, which
    `handler._settled` prints as `did not answer within 120.0s`. That is a record of the
    wrong thing in the most literal way: the stage answered instantly, by dying, and the
    journal names a clock that never ran out. The cause has to reach the record.

    `fan_out` keeps its own `except Exception` and its own UNFINISHED-with-no-error, and
    that stays: there the item is one of many and the batch's own funnel says what
    happened. Here the handle IS the record, and it had nothing else to say.
    """
    heard: list = []

    def _work():
        raise KeyboardInterrupt

    ran = fanout.detach(_work, deadline_s=5.0, journal=heard.append).ran()

    assert ran.state == fanout.RAISED, ran
    assert ran.error_type == "KeyboardInterrupt", ran
    assert [type(exc).__name__ for exc in heard] == ["KeyboardInterrupt"], heard


def test_a_detached_death_is_journalled_even_when_NOBODY_READS_IT():
    """🔴 A THREAD NOBODY WAITS FOR IS A THREAD NOBODY HEARS — the property once added
    with `add_done_callback`, which a bare result box would have silently dropped. On the
    handler's exception path the stage is never settled, so the journal is the only place
    its death can land."""
    heard: list = []

    def _boom():
        raise RuntimeError("the endpoint hung up")

    handle = fanout.detach(_boom, deadline_s=5.0, journal=heard.append)
    handle.ran()          # settled here only so the test does not race the thread

    assert [type(exc).__name__ for exc in heard] == ["RuntimeError"], heard


def test_reading_a_detached_stage_TWICE_gives_the_same_answer():
    """`_settled` is called at two sites for the same handle — `_inline_comments` renders
    with it and `review` posts with it — and a second read that answered UNFINISHED for an
    answer already held would throw away something that was paid for and arrived."""
    handle = fanout.detach(lambda: "answered", deadline_s=5.0)

    assert handle.ran().value == "answered"
    assert handle.ran().value == "answered"


def test_AN_ABANDONED_STAGE_STAYS_ABANDONED_even_if_the_answer_lands_after():
    """🔴 THE TWO SURFACES HAVE TO AGREE ABOUT ONE REVIEW. The handler settles the same
    handle twice, microseconds apart: once to render the inline comments and once to post
    the summary. A verdict re-derived on each read lets a call abandoned at the deadline
    land in between — and then the summary's index carries titles above findings whose own
    comments have none. The first read decides.

    The answer really does arrive here, which is what makes this a test and not a
    tautology: the second assertion is against a handle whose `work` has by then
    returned."""
    landed = _gate()
    handle = fanout.detach(lambda: landed.wait(30.0) and "late", deadline_s=0.3)

    first = handle.ran()
    assert first.state == fanout.UNFINISHED, first

    landed.set()
    # Wait for the abandoned call to actually finish, so the second read is genuinely
    # racing an answer the handle now holds.
    for _ in range(200):
        if handle._ran is not None:
            break
        time.sleep(0.01)
    assert handle._ran is not None, "the fixture never let the late answer land"

    assert handle.ran() is first, (
        "a second read re-derived the verdict; the comment and the summary would then "
        "disagree about the same review")
