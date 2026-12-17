"""Run a handful of paid calls at once, under one clock.

🔴 IT EXISTS BECAUSE THE SAME LOOP WAS WRITTEN TWICE AND FAILED THE SAME WAY BOTH TIMES.
`fix/synth.patches_for` and `translate/fields.translate_fields` each ran their calls
SEQUENTIALLY with a batch deadline that only stopped calls being STARTED. One slow
answer therefore blocked the queue behind it, and everything after it was skipped —
so a single 593-second call cost a review every suggestion button, and a slow
translation left findings in English inside a Turkish comment. Measured on the box over
four days: 30% of Turkish reviews had at least one untranslated finding, and two thirds
of those were the deadline never asking.

The two loops were near-identical and drifted anyway: one of them raised out of a
function whose docstring said it raised nothing. CLAUDE.md names that duplication as the
defect rather than the symptom, so the threading, the clock and the catching live here
once and the callers keep only their own vocabulary.

WHAT THIS DOES NOT DO: cut off a call. Nothing here can — the clients are synchronous and
`httpx`'s timeouts measure the gap between bytes rather than total elapsed, which is what
let a 593-second answer through in the first place. What a spent deadline buys is the
right to STOP WAITING, and the price is that the abandoned answer is paid for and thrown
away. That price was accepted deliberately: sequentially the same money was spent AND
every other answer was lost with it.
"""
from __future__ import annotations

import contextvars
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

#: How many calls may be in flight AT ONCE. Not how many are made.
#:
#: 🔴 THE FIRST VERSION DROPPED EVERYTHING PAST THIS NUMBER, and called it "a ceiling
#: nobody normally reaches". The shipped `Config.attention_budget` was 8, and CONFIRMED
#: findings published OUTSIDE that budget — so an ordinary full-budget review lost its 7th
#: and 8th buttons for no time and no money reason, and the funnel reported them as calls
#: that reached a client and failed. Rising `errored` is what an operator reads as "the
#: endpoint is refusing", so the record pointed at the vendor for a number typed here.
#:
#: It is a real concurrency limit now: every item is asked about, at most this many at a
#: time. Deliberately NOT derived from how many findings a review may publish
#: (`attention_budget` then, `look.pipeline.MAX_COMMENTS` since 2026-11-25) — this bounds connections to
#: one endpoint, which is a property of the endpoint and not of how many findings a
#: review chose to publish.
WORKERS = 6

#: Every way a call can end. The caller turns these into its own record — a `Patch`, a
#: `Translated` — because the WORDS are the caller's: "deadline" is the right noun in one
#: stage's funnel and "still running" in another's.
DONE = "done"
RAISED = "raised"
#: Started, and still running when the clock ran out. The money IS spent.
UNFINISHED = "unfinished"
#: Never started, because the clock ran out first. Nothing was spent.
#:
#: THE TWO ARE SEPARATE BECAUSE THE BILL IS. A caller that collapsed them would report a
#: price it did not pay for one and miss one it did for the other, in the record whose
#: whole job is the bill.
SKIPPED = "skipped"


@dataclass(frozen=True)
class Ran:
    """What became of one item.

    `seconds` is measured around the WHOLE of `work`, including anything the caller does
    after its network call. That is deliberately the reader's question — how long this
    item took — rather than the client's.

    🔴 AND IT IS `None` WHEN THERE IS NO MEASUREMENT, NEVER `0.0`. It defaulted to `0.0`,
    so the two endings that measure nothing — UNFINISHED, whose call is still running,
    and SKIPPED, whose call never started — both reported "it took no time".
    `comment/titles` passes this field straight into its journal line, so a title stage
    that waited out its entire 45 s deadline printed `seconds=0.0`: an operator reads that
    as a stage nobody asked, in the one column they would use to decide whether the
    deadline is sized right. `CLAUDE.md` states the rule for exactly this shape — "a
    missing measurement must be recorded as `None`, never as `0`" — and all three
    consumers (`Titled`, `Patch`, `Translated`) already type their own field
    `float | None`.
    """

    state: str = DONE
    value: Any = None
    error: Optional[str] = None
    error_type: Optional[str] = None
    seconds: Optional[float] = None


def fan_out(items: list, work: Callable[[Any], Any], *,
            deadline_s: Optional[float] = None, workers: int = WORKERS,
            _now=time.monotonic) -> "list[Ran]":
    """`work(item)` for every item, at most `workers` at a time, answered IN ORDER.

    EVERY ITEM IS ASKED ABOUT while the clock has time on it. `workers` bounds how many
    calls are open at once, not how many are made — the version that dropped the tail is
    the defect `WORKERS` documents.

    Never raises: a `work` that raises comes back as `RAISED` with its type and message,
    which is what lets a caller promise the same. Both callers sit in front of the post,
    where an escaping exception returns the delivery to `pending` and buys the review a
    second time.

    DAEMON THREADS AND NOT A POOL. `ThreadPoolExecutor` registers an `atexit` hook that
    JOINS its workers, so an abandoned call would hold the worker's shutdown for as long
    as the endpoint kept streaming — into `TimeoutStopSec` on a deploy that is trying to
    restart the service. A daemon thread is abandoned by the interpreter instead.

    🔴 `_now` IS READ ON THE WORKER THREADS TOO, so an injected clock MUST be thread-safe.
    The first version of this docstring claimed the opposite — "read only on THIS thread
    … so an injected clock never has to be thread-safe" — while `_run` timed each item on
    its own thread two lines below. A scripted `iter` clock under that instruction races,
    and when it is exhausted the `StopIteration` kills a worker before it writes anything.
    """
    out: "list[Ran | None]" = [None] * len(items)
    started: "set[int]" = set()
    cursor = {"next": 0}
    lock = threading.Lock()
    began = _now()

    def _spent() -> bool:
        return deadline_s is not None and _now() - began >= deadline_s

    def _run() -> None:
        while True:
            # THE DEADLINE IS CHECKED BEFORE TAKING WORK, NOT BEFORE FINISHING IT. A call
            # already open is not cut off — nothing here can cut one off — so what a spent
            # clock buys is the right not to START another.
            with lock:
                if _spent() or cursor["next"] >= len(items):
                    return
                index = cursor["next"]
                cursor["next"] += 1
                started.add(index)
            item_began = _now()
            try:
                value = work(items[index])
            except Exception as exc:  # noqa: BLE001 - see the docstring
                out[index] = Ran(state=RAISED, error=f"{type(exc).__name__}: {exc}",
                                 error_type=type(exc).__name__,
                                 seconds=round(_now() - item_began, 3))
                continue
            out[index] = Ran(state=DONE, value=value,
                             seconds=round(_now() - item_began, 3))

    # 🔴 EACH WORKER RUNS INSIDE A COPY OF THE CALLING THREAD'S CONTEXT, AND THIS IS WHY
    # `_titles`/`_suggester`/`_translations` wrapping their call in
    # `call_stage.stage(...)` used to write "unknown" anyway: `threading.Thread` starts a
    # worker with a FRESH, EMPTY context — the caller's `ContextVar` is invisible on the
    # other side — so `_record_attempt`'s `current_stage()` read the default no matter
    # what the caller had opened. `contextvars.copy_context()` snapshots what is set on
    # THIS thread at the moment each worker is spawned (already inside `deadline`'s
    # opened stage, if the caller opened one) and `Context.run` replays it on the new
    # thread. ONE SNAPSHOT PER THREAD, NOT ONE SHARED: a `Context` may only be entered by
    # one thread at a time and raises if a second tries, so `copy_context()` is called
    # once per worker rather than once for all of them.
    threads = [threading.Thread(target=contextvars.copy_context().run, args=(_run,),
                                daemon=True)
               for _ in range(min(workers, len(items)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        left = None if deadline_s is None else max(0.0, deadline_s - (_now() - began))
        thread.join(timeout=left)

    # RE-READ AFTER THE JOINS, because a thread may finish between its own timeout and
    # this line. Reporting an unfinished call for an answer we actually hold would throw
    # away something that was paid for and arrived.
    #
    # AND `started` IS WHAT SEPARATES THE TWO EMPTY STATES. An item a worker had begun was
    # paid for and its answer abandoned; an item no worker ever reached cost nothing. Only
    # the caller can spend a price it knows about.
    with lock:
        began_indices = set(started)
    return [ran if ran is not None
            else Ran(state=UNFINISHED if index in began_indices else SKIPPED)
            for index, ran in enumerate(out)]


class Detached:
    """One call started NOW and read LATER, under the same clock and the same states.

    🔴 IT REPLACES A `ThreadPoolExecutor`, AND THE EXECUTOR WAS THE HALF A TIMEOUT COULD
    NOT FIX. The hosted service starts the translator and the titler before placement
    and settles them after the synthesiser, so a review pays the LONGEST of them rather
    than their sum — a shape `fan_out` cannot serve, because it blocks its caller until
    the batch is done. The executor it used instead registers an `atexit` hook that
    JOINS its workers, and `shutdown(wait=False)` does not lift it: measured, a
    `.result(timeout=0.5)` gave up at 0.51 s and the interpreter exited at 4.00 s — the
    full length of the abandoned call. On the box that is `TimeoutStopSec` during a
    deploy, then a SIGKILL, then a re-claimed delivery and a review bought twice. The
    daemon thread is the same instrument this module's header already argues for.

    THE DONE / RAISED / UNFINISHED VOCABULARY IS `fan_out`'S, deliberately — but only
    those three. SKIPPED cannot occur here and a caller must not branch on it: `__init__`
    always starts the call, so there is no "never started, nothing spent" ending to
    report. (Said explicitly because the first version of this paragraph claimed the
    states were `fan_out`'s without qualification, and a caller that copied `fan_out`'s
    billing logic would have written a dead SKIPPED branch and mis-classified nothing.)
    UNFINISHED means the call was started and its answer abandoned — the money IS spent —
    and the caller turns that into its own vocabulary. A handle that answered `None` for
    both "the stage said nothing" and "the stage never came back" would be the record
    that cannot tell an empty result from a dead pipeline.
    """

    __slots__ = ("name", "_thread", "_ran", "_verdict", "_began", "_deadline_s", "_now")

    def __init__(self, work: Callable[[], Any], *, name: str = "stage",
                 deadline_s: Optional[float] = None,
                 journal: "Optional[Callable[[BaseException], None]]" = None,
                 _now=time.monotonic) -> None:
        #: THE CALLER'S NOUN, CARRIED AND NEVER PRINTED HERE. "deadline" is the right
        #: word in one stage's funnel and "still running" in another's, so the words stay
        #: the caller's — but a handle that could not say which stage it was would make
        #: the caller's journal line say `stage` about one of two.
        self.name = name
        #: WRITTEN BY THE WORKER, READ BY THE READER. One attribute assignment, so the
        #: reader either sees the whole `Ran` or `None`.
        self._ran: "Ran | None" = None
        #: WHAT THE READER DECIDED, AND ONLY THE READER TOUCHES IT. Kept apart from
        #: `_ran` so the two threads never write one field.
        self._verdict: "Ran | None" = None
        self._deadline_s = deadline_s
        self._now = _now
        self._began = _now()
        self._thread = threading.Thread(target=self._run, args=(work, journal),
                                        daemon=True)
        self._thread.start()

    def _run(self, work, journal) -> None:
        began = self._now()
        try:
            value = work()
        # 🔴 `BaseException` AND NOT `Exception`, BECAUSE THE ALTERNATIVE IS A FALSE
        # RECORD. Catching only `Exception` left `_ran` as `None` for a
        # `KeyboardInterrupt`, a `SystemExit` or a `MemoryError` — and `ran()` then built
        # an UNFINISHED, which `handler._settled` prints as "did not answer within
        # 120.0s". The stage answered instantly, by dying, and the journal named a clock
        # that never ran out: a record of the wrong thing about the one event an operator
        # most needs the real cause of. `fan_out` keeps its own narrower catch, and that
        # is right there — an item is one of many and the batch's funnel says what
        # happened — but here the handle IS the whole record.
        except BaseException as exc:
            self._ran = Ran(state=RAISED, error=f"{type(exc).__name__}: {exc}",
                            error_type=type(exc).__name__,
                            seconds=round(self._now() - began, 3))
            # 🔴 ON THE WORKER THREAD, BECAUSE A DEATH WITH NO READER IS THE CASE THIS
            # EXISTS FOR. The handler's exception path never settles the handle, so a
            # journal line written by `ran()` would be written by nobody — the absorbed
            # error `CLAUDE.md` says must reach the caller. This is the property an
            # `add_done_callback` once added, kept.
            if journal is not None:
                journal(exc)
            # AND NOT RE-RAISED, which was tried and is strictly worse here. Re-raising
            # on a DAEMON thread nothing joins reaches no caller: it cannot stop the
            # process, `threading` discards a `SystemExit` outright, and a
            # `KeyboardInterrupt` is delivered to the MAIN thread rather than arising in
            # this one. All it produces is `threading.excepthook` printing the same cause
            # this line has already journalled — one event, two records, and a test suite
            # whose output stops being clean. The record is the fix; the raise was
            # ceremony.
            return
        self._ran = Ran(state=DONE, value=value,
                        seconds=round(self._now() - began, 3))

    def ran(self) -> Ran:
        """Wait out what is left of the deadline and answer. Never raises.

        🔴 THE FIRST READ DECIDES, AND EVERY LATER READ REPEATS IT. The handler settles
        the same handle at TWO sites — once to render the inline comments, once to post
        the summary — and those two surfaces have to say the same thing about one review:
        a title map that arrived between them would put titles in the index above findings
        whose own comments have none. Re-deriving per read is what makes that possible,
        because a call abandoned at the deadline can still land a microsecond later.
        Freezing the answer also makes the give-up idempotent, which the old
        `Future.result()` was for free.
        """
        if self._verdict is not None:
            return self._verdict
        if self._ran is None:
            left = (None if self._deadline_s is None
                    else max(0.0, self._deadline_s - (self._now() - self._began)))
            self._thread.join(timeout=left)
        # RE-READ AFTER THE JOIN, for `fan_out`'s reason: the thread may finish between
        # its own timeout and this line, and reporting an unfinished call for an answer we
        # actually hold would throw away something that was paid for and arrived.
        self._verdict = self._ran if self._ran is not None else Ran(state=UNFINISHED)
        return self._verdict


def detach(work: Callable[[], Any], *, name: str = "stage",
           deadline_s: Optional[float] = None,
           journal: "Optional[Callable[[BaseException], None]]" = None,
           _now=time.monotonic) -> Detached:
    """Start `work()` on a daemon thread now; read it with `.ran()` when it is needed."""
    return Detached(work, name=name, deadline_s=deadline_s, journal=journal, _now=_now)
