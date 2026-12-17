"""The loop that takes deliveries off the queue, and nothing that decides what to do.

WHAT WAS MISSING. The front door records a delivery and promotes it to `pending`;
`queue.claim_next` and `queue.release` implement the claim and its two endings; and
until this module nothing called either. A box running the front door under this
project's old name — `vipuna`, before the console scripts were renamed — served the
front door, recorded deliveries and queued them, and the queue only grew.

THE HANDLER IS INJECTED, AND THAT IS THE WHOLE DESIGN. Reviewing a pull request means
minting an installation token, fetching a diff, running the engine and posting a
comment — four failure surfaces this loop must not own. What the loop owns is the
transaction, the settling and the shutdown. Handed a callable, every one of those is
testable without a network, a clone or a model call.

🔴 A CLAIM IS A TRANSACTION AND IT STAYS OPEN FOR THE WHOLE REVIEW. `claim_next` states
it: "the transaction this runs in IS the claim, the row lock it holds is what excludes
every other worker, and it lasts until `release`. A caller that commits here has given
the row away while still working on it." Two consequences worth naming rather than
discovering:

  * A worker that DIES mid-review loses the transaction, so the `claimed` UPDATE was
    never committed and the row is still `pending` — claimable again by anybody, with
    no reaper and no lease to expire. That is the recovery path, and it is free.
  * PostgreSQL holds the snapshot for as long as the review runs. At this volume that
    is a note, not a problem; it becomes one if a review ever takes tens of minutes,
    and the fix then is a lease and not a longer transaction.
"""
from __future__ import annotations

import os
import socket
import sys
import time
import traceback
from typing import TYPE_CHECKING, Any, Callable, ContextManager, Optional

from psycopg.pq import TransactionStatus

from diffox.service.db import connect as _connect
from diffox.service.queue import Delivery, Later, Outcome, claim_next_fairly, release

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from diffox.service.settings import Settings

#: How long to wait after finding the queue empty. Nothing pushes, so this is the
#: latency a delivery pays before a worker looks at it — and it is spent AFTER the
#: front door has already answered GitHub, so §5.1's ten seconds do not run here.
#: Two seconds is one wasted round trip every two seconds against an idle database on
#: the same box; a `LISTEN`/`NOTIFY` would remove it and needs a reason to exist first.
POLL_SECONDS = 2.0

#: `last_error` is read by a human, and a row that carries a page of traceback is a row
#: nobody reads. Truncation is the handler's contract, not a suggestion.
MAX_ERROR_CHARS = 500


class WorkerError(Exception):
    """A failure whose message the handler has VETTED for `last_error`.

    🔴 THE DISTINCTION IS ABOUT SECRETS AND IT IS LOAD-BEARING. `last_error` is stored,
    read back and quoted. A driver's own message names a host and a user —
    `conftest._admin_connection` refuses to take one for exactly that
    reason — and a subprocess that failed can echo its environment. So an arbitrary
    exception contributes its CLASS NAME and nothing else, and only a `WorkerError`
    contributes text, because raising one is a statement that its author looked at what
    the text contains.
    """


def _describe(exc: BaseException) -> str:
    """What may be written to `last_error` about `exc`."""
    if isinstance(exc, WorkerError):
        text = str(exc).strip()
        # `Outcome.failed` refuses a blank reason, and a `WorkerError()` with no message
        # is exactly that. Fall back to the class rather than let the refusal escape and
        # lose the delivery's whole account of itself.
        return (text[:MAX_ERROR_CHARS] or type(exc).__name__)
    return type(exc).__name__


def said_by_us(exc: BaseException) -> str:
    """`: <its message>` for a failure this service worded itself (a `WorkerError`), and nothing for any other.

    FOR A JOURNAL LINE THAT NAMES A FAILURE BY A CODE WORD. A job that absorbs its own failures into a row (a console
    question, a code scan) writes `setup:WorkerError` there and printed the same word, so the one failure whose
    reason we wrote ourselves reached nobody: a stored key that could not be opened said neither which installation
    nor why. The rule is `_describe`'s and is not written a second time here: our
    own words may be written down, a library's or a vendor's may not."""
    return f": {_describe(exc)}" if isinstance(exc, WorkerError) else ""


def default_worker_name() -> str:
    """Host and pid, which is what `claimed_by` is for.

    Not a uuid: the column's job is to answer "who is holding this" while somebody is
    looking at a stuck row, and a name that outlives nothing is no answer.
    """
    return f"{socket.gethostname()}:{os.getpid()}"


def run_once(
    settings: "Settings",
    *,
    worker: str,
    handler: Callable[[Any, Delivery], Optional[int]],
    connect: Callable[["Settings"], ContextManager[Any]] = _connect,
    slots: int = 1,
    waited: "set[str] | None" = None,
) -> Optional[str]:
    """Claim one delivery, hand it to `handler`, settle it.

    Returns the state the row now carries, or `None` when there was nothing to claim —
    which is the same distinction `claim_next` draws and for the same reason: an empty
    queue and a broken database must not read alike, so every driver failure raises out
    of here rather than becoming a quiet `None`.

    `slots` IS A PARAMETER AND NOT A `settings` READ, WHICH IS DELIBERATE. `test_worker.py`
    hands this function a sentinel object in place of a `Settings` and says so out loud —
    "the loop takes a `Settings` and hands it STRAIGHT to `connect` without reading a
    field" — so reading one here would break every test in that file for a reason none of
    them is about. `main` reads the setting once and threads it down, which also puts the
    value where an operator can see it printed.

    `waited` IS THE LOOP'S MEMORY OF WHICH WAITS IT HAS ALREADY SAID (`queue._say_it_waits`):
    the deliveries this worker found behind a pull request in flight. One set per process,
    kept by `run_forever`; a delivery leaves it when this worker claims it, so a later wait
    of the same row is said again.
    """
    with connect(settings) as conn:
        # FAIRLY, AND NOT OLDEST-FIRST. `claim_next` alone lets one installation's burst
        # take every worker in the fleet — N workers, one customer, N pull requests, and
        # every other customer waits behind it. `queue.claim_next_fairly` carries the lock
        # that stops it and the measurement for why the lock is taken BEFORE the claim.
        #
        # 🔴 THE SWAP IS ASSERTED THROUGH THIS LOOP AND NOT ONLY IN `test_queue.py`: every
        # test proving that function fair stays green while this line still says
        # `claim_next`. `test_worker.py`'s two nested tests are what ask which one runs.
        delivery = claim_next_fairly(conn, worker=worker, slots=slots, waited=waited)
        if delivery is None:
            return None
        if waited is not None:
            waited.discard(delivery.delivery_id)
        # 🔴 A SAVEPOINT UNDER THE HANDLER, SO THE CLAIM SURVIVES THE HANDLER'S SQL. A
        # statement that fails on this connection outside a savepoint of its own leaves
        # the whole transaction aborted; `release` below then fails too, the exception
        # escapes, the process dies, and the rollback returns the row to `pending` with
        # `attempts` UNCHANGED — so the `attempts > 2` fence that stops a paid engine from
        # running again never engages, `Restart=always` brings the worker back, and the
        # same delivery runs the same engine until the daily cap. The `except` rolls back
        # to here ONLY when the transaction is already aborted: a handler that raised
        # from Python keeps its writes, which
        # `test_A_WRITE_THE_HANDLER_MADE_SURVIVES_THE_HANDLER_RAISING` pins.
        conn.execute("SAVEPOINT handler")
        try:
            # 🔴 THE CONNECTION IS HANDED OVER, AND IT IS THE CLAIM'S OWN. A handler that
            # opened its own would write the review's outcome in a DIFFERENT transaction
            # from the one that settles the delivery — so a crash between the two would
            # leave a review the record says both finished and never happened.
            # `records.complete` states the requirement from the other side and does not
            # commit for exactly this reason. The contract was `handler(delivery)` when
            # this loop shipped; widening it is what building the first real handler
            # showed was missing.
            handler(conn, delivery)
        except Later as later:
            # NOT A FAILURE: the handler asked for the row back at a time (a rate limit it
            # was told the end of, a fold it waits on). One journal line and no traceback,
            # because a limit that lasts an hour is not an event to page on; `release`
            # hands the attempt back, so the budget below is untouched. The rollback is
            # the same conditional as the catch-all's: a handler's writes survive unless
            # the transaction is aborted.
            print(f"diffox[{worker}]: delivery {delivery.delivery_id} "
                  f"({delivery.event}) put back for {later.outcome.wait_s}s: "
                  f"{later.outcome.error}", file=sys.stderr)
            if conn.info.transaction_status == TransactionStatus.INERROR:
                conn.execute("ROLLBACK TO SAVEPOINT handler")
            return release(conn, delivery.delivery_id, later.outcome)
        except BaseException as exc:  # noqa: BLE001 - see below
            # EVERY exception settles the row, including `KeyboardInterrupt` and
            # `SystemExit`. Letting one through would roll the transaction back, which
            # returns the delivery to `pending` with `attempts` unchanged — so a handler
            # that reliably kills the process would be retried forever and nothing would
            # ever record why. Settling first costs one UPDATE and then re-raises, so a
            # signal still stops the worker.
            # 🔴 AND IT REACHES AN OPERATOR, WHICH FOR HALF AN HOUR ON 2026-08-29 IT DID
            # NOT. Every hosted review after a deploy died at the moment of publishing
            # with a keyword-argument `TypeError`; `_describe` stored the class name
            # alone — deliberately, because an unvetted message may carry a DSN with a
            # password — the third attempt's `done` then overwrote even that, and the
            # journal said nothing whatsoever. Nothing published, the commit status stuck
            # at "reviewing…", and no artifact anywhere naming a cause.
            #
            # THE JOURNAL IS NOT `last_error`, and that distinction is what makes this
            # safe: the column may be read by anything the row is exported to, while the
            # journal is the box's own at the same trust boundary as the process writing
            # it. `handler` already prints to stderr in a dozen places for that reason.
            #
            # PRINTED BEFORE `release`, so a failure to settle cannot also swallow the
            # account of what went wrong.
            # THE WORKER NAME IS WHAT JOINS THIS LINE TO THE ROW. With N instances the
            # journal is interleaved, and systemd already tags every line with the unit —
            # but `claimed_by` holds `hostname:pid`, which appeared nowhere in the journal,
            # so a traceback and the delivery row it belongs to could not be put together.
            print(f"diffox[{worker}]: delivery {delivery.delivery_id} "
                  f"({delivery.event}) failed", file=sys.stderr)
            traceback.print_exception(exc, file=sys.stderr)
            # An aborted transaction cannot settle anything; see the savepoint above.
            if conn.info.transaction_status == TransactionStatus.INERROR:
                conn.execute("ROLLBACK TO SAVEPOINT handler")
            release(conn, delivery.delivery_id, Outcome.failed(_describe(exc)))
            if not isinstance(exc, Exception):
                raise
            return "failed-or-pending"
        return release(conn, delivery.delivery_id, Outcome.done())


def run_forever(
    settings: "Settings",
    *,
    worker: Optional[str] = None,
    handler: Callable[[Any, Delivery], Optional[int]],
    should_stop: Callable[[], bool],
    poll_seconds: float = POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    connect: Callable[["Settings"], ContextManager[Any]] = _connect,
    slots: int = 1,
) -> int:
    """Claim and settle until `should_stop()`. Returns how many were settled.

    `should_stop` is a CALLABLE and not a flag object, so a caller can stop on a signal,
    on a deadline or after N deliveries without this module knowing which. It is checked
    between deliveries and never during one: a claim in flight is a row locked in a
    transaction, and abandoning it is the one thing this loop must not do.
    """
    name = worker or default_worker_name()
    settled = 0
    # The waits this worker has journalled — see `run_once`. A row another worker took stays
    # in it until the process ends: one entry per wait this worker saw, emptied by a restart.
    waited: set[str] = set()
    while not should_stop():
        state = run_once(settings, worker=name, handler=handler, connect=connect,
                         slots=slots, waited=waited)
        if state is None:
            sleep(poll_seconds)
            continue
        settled += 1
    return settled


def _resolve_handler(spec: str) -> Callable[[Any, Delivery], Optional[int]]:
    """`module:function`, imported and returned. Raises `WorkerError` on anything else."""
    import importlib  # noqa: PLC0415 - only `main` needs it

    module_name, separator, attribute = spec.partition(":")
    if not separator or not module_name or not attribute:
        raise WorkerError(f"--handler must be `module:function`, not {spec!r}")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise WorkerError(f"--handler names no importable module: {module_name}") from exc
    try:
        handler = getattr(module, attribute)
    except AttributeError as exc:
        raise WorkerError(f"{module_name} has no attribute {attribute}") from exc
    if not callable(handler):
        raise WorkerError(f"{spec} is not callable")
    # 🔴 THE SHAPE IS CHECKED HERE, NOT ON THE FIRST DELIVERY. The contract widened to
    # `handler(conn, delivery)`; a handler still written for the old one is CALLABLE, so
    # it resolves — and then fails on the first claim, burning one of that delivery's
    # `MAX_ATTEMPTS` to discover a configuration error. Refusing at startup is the same
    # argument `--handler` itself is required for.
    import inspect  # noqa: PLC0415

    try:
        inspect.signature(handler).bind(None, None)
    except TypeError as exc:
        raise WorkerError(
            f"{spec} does not accept (connection, delivery): {exc}. The handler is given "
            "the CLAIM's own connection so the review's outcome and the delivery's "
            "settlement land in one transaction"
        ) from None
    except (ValueError, AttributeError):
        # A builtin or C callable has no introspectable signature. Let it through rather
        # than refuse something that may well be correct — the check is for the mistake
        # that is easy to make, not a proof.
        pass
    return handler


def main(argv: Optional[list[str]] = None) -> int:
    """Run the loop until SIGTERM or SIGINT.

    🔴 `--handler` IS REQUIRED AND HAS NO DEFAULT. A worker started without one would
    claim deliveries, fail them and — after `queue.MAX_ATTEMPTS` — mark them terminal:
    a process that EATS the queue while reporting healthy. Refusing to start is the
    behaviour that cannot silently destroy work, so the review handler is named by the
    caller, `--handler diffox.service.handler:review_delivery`, and not chosen here.
    """
    import argparse  # noqa: PLC0415
    import signal  # noqa: PLC0415

    from diffox.service.settings import load  # noqa: PLC0415

    parser = argparse.ArgumentParser(
        prog="diffox-worker",
        description="Claim queued deliveries and hand each to a handler.",
    )
    parser.add_argument("--handler", required=True, metavar="module:function")
    parser.add_argument("--poll-seconds", type=float, default=POLL_SECONDS)
    parser.add_argument("--worker", default=None, help="`claimed_by`; defaults to host:pid")
    args = parser.parse_args(argv)

    try:
        handler = _resolve_handler(args.handler)
    except WorkerError as exc:
        parser.error(str(exc))

    stopping = False

    def _stop(signum: int, frame: object) -> None:
        # Sets a flag and returns. `run_forever` checks it BETWEEN deliveries, so a
        # review in flight finishes and its row is settled — the systemd unit's
        # `TimeoutStopSec` has to outlast a review or the KILL undoes this.
        #
        # 🔴 AND THAT WAS FALSE AS DEPLOYED UNTIL 2026-09-01, FOR A REASON THIS FUNCTION
        # CANNOT SEE. The engine runs as a SUBPROCESS, and systemd's default
        # `KillMode=control-group` sends SIGTERM to every process in the cgroup — so this
        # handler set its flag correctly while the engine died with `exit -15` beside it.
        # Measured: `systemctl stop` returned in three seconds on a review eighteen minutes
        # in, and `WorkerError: review published nothing … (exit -15)` is what reached the
        # journal. `KillMode=mixed` in the `diffox-worker@.service` unit is what makes
        # this paragraph true, and the deploy's unit test is what keeps it true — a graceful
        # stop is a property of the UNIT and the CODE together, and neither half can assert
        # it alone.
        nonlocal stopping
        stopping = True

    # A handler that publishes a `check_ready` is asked to prove it can work BEFORE the
    # loop claims anything. Optional by design: the loop's contract is one callable, and
    # a handler with nothing to check simply does not offer this.
    ready = getattr(handler, "check_ready", None) or getattr(
        __import__(handler.__module__, fromlist=["check_ready"]), "check_ready", None
    )
    if callable(ready):
        try:
            ready()
        except Exception as exc:
            # 🔴 `_describe` AND NOT `str(exc)`, FOR THE SAME REASON `last_error` USES IT.
            # systemd keeps this line in the journal, where it is read back and quoted
            # exactly like the column is. A readiness check builds a settings object and
            # opens a connection, so the exception that escapes it can carry a DSN with a
            # password in it — and only a `WorkerError` has had its text looked at.
            # This was the one place the rule was not applied.
            parser.error(f"{args.handler} is not ready to run: {_describe(exc)}")

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    settings = load()
    # 🔴 PRINTED, BECAUSE THE OTHER HALF OF THIS DECISION IS NOT IN THIS REPOSITORY. With
    # N instances and K slots one installation can hold K of N, so K >= N voids fairness —
    # and N is `systemctl enable diffox-worker@…` on the box, which no code here can read.
    # An operator comparing `systemctl list-units 'diffox-worker@*'` with this line has
    # both halves in front of them; a K that lives only in an environment variable is a K
    # nobody checks against the fleet. The deploy runbook carries the rule.
    print(f"diffox[{args.worker or default_worker_name()}]: "
          f"slots={settings.reviews_in_flight_per_installation} per installation",
          file=sys.stderr)
    run_forever(
        settings,
        worker=args.worker,
        handler=handler,
        should_stop=lambda: stopping,
        poll_seconds=args.poll_seconds,
        slots=settings.reviews_in_flight_per_installation,
    )
    return 0
