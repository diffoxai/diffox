"""The one door to Postgres: a connection, and the schema that connection expects.

EVERYTHING THAT WRITES GOES THROUGH `connect`. The webhook, the queue and the
reconciliation scan all need the same connection semantics — commit on a clean exit,
roll back on an exception — and three modules each opening their own would be three
places for those semantics to drift apart. Where the same derivation is written by hand
in several places, the duplication is the defect.

`migrate` IS A BOOTSTRAP AND NOT A MIGRATION TOOL, which `schema.sql`'s own header says
at more length. It is idempotent because it runs on every service start; it is not
incremental, and the first change that alters an existing column needs something this
module does not pretend to be.

IT READS NO ENVIRONMENT. `connect` takes a `Settings`, which is the object that already
refused to exist without a `DATABASE_URL` — a second reader of `os.environ` here would
make `Settings` decorative and a test's `monkeypatch` a lie about what the service sees.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from importlib import resources
from typing import TYPE_CHECKING, Optional

import json
import sys

import psycopg

from diffox.service import work_costs

if TYPE_CHECKING:  # pragma: no cover - typing only
    from diffox.service.settings import Settings

#: Seconds the driver may spend OPENING a socket before it gives up, in the libpq
#: parameter `psycopg.connect` forwards verbatim.
#:
#: 🔴 IT IS A SECOND BOUND AND NOT A DUPLICATE OF `webhook.STATEMENT_TIMEOUT_MS`, which
#: is what made its absence invisible: `statement_timeout` is server-side, so it binds
#: only once a statement has been SENT, and it cannot bind at all while the connection
#: is still being opened. With Postgres unreachable at the socket level — a dropped
#: firewall rule, a dead load balancer, a host that answers ARP and nothing else — libpq
#: blocks in the OS connect with no deadline of its own, and `/webhook` blows the whole
#: ten-second budget design §5.1 asks of it on a path where `STATEMENT_TIMEOUT_MS` cannot
#: fire at all. GitHub then counts the delivery failed, retries nothing, and the review
#: is lost; the 503 the bound was bought for never fires.
#:
#: FIVE SECONDS, which is half of §5.1's ten and is a CEILING ON ONE LEG rather than half
#: of a two-part sum. It is also the value `conftest.py` already passes on
#: its own admin connections, which is how it is known the parameter reaches this driver.
#:
#: 🔴 THIS COMMENT SAID THE TWO BOUNDS WERE "CONSECUTIVE HALVES OF THE SAME TEN SECONDS,
#: WHICH IS WHY NEITHER MAY BE RAISED WITHOUT READING THE OTHER", AND A GREEN TEST
#: ASSERTED THE SUM. The arithmetic was right and the model was wrong: `statement_timeout`
#: is PER STATEMENT and one accepted `pull_request` delivery issues many of them, so
#: "5s + 5s ≤ 10s" described a request the handler never makes — the real worst case is
#: 5s of connect plus that count times five seconds, every bound respected, §5.1's promise
#: missed several times over, and GitHub counting each of those deliveries failed. (The
#: count is deliberately not quoted here: it was written down as "eleven" in three places
#: and was ten by the time anyone measured it. `test_webhook.py` derives it.)
#:
#: 🔴 AND THE SENTENCE THAT REPLACED IT WAS FALSE TOO, WHICH IS WHY THERE IS NO CLAIM
#: HERE NOW. It read "what bounds the request is `webhook.REQUEST_BUDGET_S`, and the
#: mechanism that enforces it is a watchdog that CANCELS the statement in flight". That
#: watchdog was armed one statement too late and could not survive a cancel landing
#: between two statements; it was measured at 2.51x and 1.97x of the budget and has been
#: REMOVED. §5.1's ten-second REQUEST bound is UNMET — `webhook.py`'s §5.1 block is the record.
#:
#: SO THIS VALUE BOUNDS THE CONNECT AND NOTHING ELSE, and that is still worth having for
#: the reason above it: while libpq is still opening the socket no statement exists,
#: nothing server-side can fire, and `webhook.STATEMENT_TIMEOUT_MS` structurally cannot
#: reach this leg. What no longer follows is that the two of them together cover the
#: request; they cover two legs of it, and the sum is unbounded.
CONNECT_TIMEOUT_S = 5

#: Postgres 15, for ONE clause: `UNIQUE NULLS NOT DISTINCT` on `outcomes`. It is not a
#: preference — without it the four-column key of design §7.2 rule 5 stops being a key
#: for every verdict that carries no written reason, which is the most common kind.
#: Encoded the way `psycopg`'s own `server_version` reports it: major * 10000 + minor.
MINIMUM_SERVER_VERSION = 150_000


class UnsupportedServerVersion(RuntimeError):
    """The server cannot enforce a constraint this schema depends on.

    A distinct type rather than a bare `RuntimeError`, so a caller can tell "this
    database is the wrong version" from "this database is unreachable" without reading
    a message — the same distinction `ConfigurationError` draws for the environment.
    """


def _require_supported(server_version: int) -> None:
    """Refuse an old server BY NAME, before the DDL says something misleading.

    What Postgres 14 says to `UNIQUE NULLS NOT DISTINCT` is `syntax error at or near
    "NOT"`, which reads as a typo in `schema.sql` and sends the operator to the wrong
    file entirely. This is `settings._cap`'s rule in another shape: an error must name
    the thing that is wrong, not the mechanism that noticed.

    Takes the version as an ARGUMENT and not a connection, so the guard is testable on
    a machine with no Postgres at all — which is every machine that has not opted into
    the `service` extra.
    """
    if server_version < MINIMUM_SERVER_VERSION:
        raise UnsupportedServerVersion(
            f"diffox.service needs PostgreSQL "
            f"{MINIMUM_SERVER_VERSION // 10_000} or newer and this server is "
            f"{server_version // 10_000}: the `outcomes` key is UNIQUE NULLS NOT "
            f"DISTINCT, and without that clause one verdict becomes one row per push"
        )


def schema_sql() -> str:
    """`schema.sql` as text, read from the PACKAGE and never from a relative path.

    `importlib.resources` rather than `Path(__file__).parent`, because the deployed
    service is an installed wheel with no repository around it and this project's CI
    installs `--no-editable` on purpose — a path relative to this file resolves in a
    checkout and is a `FileNotFoundError` on the machine that matters.

    That the file is IN the wheel was checked by building one and listing it, not
    assumed: `pyproject.toml`'s `package-data` entry carries the reason, including the
    measured fact that setuptools ships it today even without that entry.
    """
    return resources.files(__package__).joinpath("schema.sql").read_text(
        encoding="utf-8"
    )


#: How long the migration waits for a lock before giving up, in milliseconds.
#:
#: 🔴 WITHOUT IT A DEPLOY CAN TAKE THE SERVICE DOWN, and the two documents that describe
#: this disagreed about whether that could happen. The deploy runbook says the
#: schema is applied BY HAND on purpose — "no service applies it, and wiring one to would
#: be wrong" — because `ALTER TABLE ... ADD CONSTRAINT` takes an ACCESS EXCLUSIVE lock.
#: The box's deploy script applies it anyway, in the middle of a deploy, with the
#: worker still running.
#:
#: A worker mid-review holds a transaction that has READ `installations`, so it holds
#: ACCESS SHARE on that table until the review ends — up to `engine.TIMEOUT_S`, which is
#: 55 minutes. An ALTER waiting on that lock does not merely wait: every later reader
#: queues BEHIND it, so one slow review plus one deploy is an outage. The odds stopped
#: being theoretical when the shipped seat moved to a model whose reviews take a quarter
#: of an hour.
#:
#: 30 SECONDS AND NOT 5. Short enough that a stuck worker cannot hold the site, long
#: enough that an ordinary transaction finishing is not a failed deploy. When it does
#: fire, `set -e` in the deploy script stops BEFORE the restart, so the RUNNING processes
#: keep serving the code they already hold and an operator retries. A failed deploy is the
#: good outcome here.
#:
#: 🔴 BUT NOT A CLEAN ONE, AND THIS SENTENCE USED TO SAY "the old code keeps serving" FULL
#: STOP. The wheel is installed BEFORE this step, so a failed migration leaves the NEW code
#: on disk against the OLD schema: survivable only because nothing restarts the units, and
#: a landmine until the next deploy succeeds. A comment once claimed the state was
#: impossible. What actually shrank the
#: window is in the box's deploy script: the schema step is skipped entirely when
#: the wheel's `schema.sql` hashes to what was last applied, which is most releases.
LOCK_TIMEOUT_MS = 30_000
#: How long `main` keeps retrying while a review holds the lock, and how often. 25 minutes
#: clears the shipped seat's longest measured review (p95 832 s, max 842 s in
#: one measured run, and 17 min tails since).
#:
#: 🔴 THE DEPLOY JOB'S WINDOW IS DERIVED FROM THIS NUMBER; IT IS NOT SOMETHING THIS NUMBER
#: STAYS UNDER. This comment said the retries "stay under the deploy job's 3660 s window"
#: — and `18d43cfc` had already moved the worker's `TimeoutStopSec` down, taking the
#: derived window to 1260 s without touching anything here. A schema-changing release
#: under load was then reported failed while it was still succeeding, and the operator's
#: re-run deleted the first request mid-flight. `deploy.yml` now reads this constant and
#: the unit's ceiling out of their own files and waits for the SUM; a deploy test runs
#: that arithmetic, because a relationship asserted in prose is one a change in another
#: file falsifies silently. A `sudo systemctl start diffox-migrate` by hand is bounded by
#: that unit's own `TimeoutStartSec` instead.
WAIT_FOR_LOCK_S = 1500.0
RETRY_LOCK_S = 15.0


#: The one-time repair for rows queued before `installation_id` existed.
#:
#: 🔴 PYTHON AND NOT SQL, AND THE SQL VERSION WOULD HAVE FAILED THE DEPLOY. The first
#: draft guarded a `convert_from(body, 'UTF8')::jsonb` cast with regexes — and
#: `convert_from` ITSELF raises before any guard in the same `WHERE` can help: measured on
#: PG16, `convert_from('\xff'::bytea, 'UTF8')` gives
#: `invalid byte sequence for encoding "UTF8": 0xff`. So a single delivery with
#: non-UTF-8 bytes would have failed the migration mid-deploy, with the wheel already
#: installed — which is precisely the state the guard was written to prevent, and the
#: comment claimed it did. Found by running it rather than by reading it.
#:
#: Per row, in Python, every failure caught and the row LEFT NULL: nothing reads a NULL
#: here except `scan_stranded`, which reports it. A visible ending beats a crash.
#:
#: NOT IN `schema.sql`, for the reason `_REJOIN_OUTCOMES` gives in the same words: that
#: file is DDL, and a data repair living inside it can only be exercised by running the
#: whole migration.
#:
#: ONLY `pending` ROWS. That is the one state `queue.installations_with_pending` reads the
#: column in, so a settled row's NULL costs nothing — and it keeps this repair small
#: instead of walking every delivery the service has ever received.
_DELIVERIES_MISSING_INSTALLATION = """
SELECT delivery_id, body
  FROM webhook_deliveries
 WHERE installation_id IS NULL
   AND body IS NOT NULL
   AND state = 'pending'
"""


def backfill_delivery_installation(conn: psycopg.Connection) -> int:
    """Fill `installation_id` for pending rows queued before the column existed.

    Idempotent, and returns how many rows it wrote so a caller can see a repair HAPPEN
    rather than infer it from silence — the distinction this repository pays for most.
    """
    wrote = 0
    for delivery_id, body in conn.execute(_DELIVERIES_MISSING_INSTALLATION).fetchall():
        try:
            installation = int(json.loads(bytes(body))["installation"]["id"])
        except (UnicodeDecodeError, ValueError, TypeError, KeyError):
            # LEFT NULL ON PURPOSE, and named rather than bare: these are the four ways a
            # stored body can fail to answer — bad bytes, bad JSON, a missing key, a
            # non-numeric id — and a bare `except` here would also swallow a driver fault,
            # which is not a fact about the body.
            continue
        conn.execute(
            "UPDATE webhook_deliveries SET installation_id = %s WHERE delivery_id = %s",
            (installation, delivery_id))
        wrote += 1
    return wrote


def migrate(conn: psycopg.Connection, *,
            lock_timeout_ms: int = LOCK_TIMEOUT_MS) -> None:
    """Apply `schema.sql`. Safe to run on every start, and a no-op on the second run.

    Does NOT commit. The caller owns the transaction — `connect` commits on a clean
    exit, and a test that wants to throw the schema away afterwards rolls back — and a
    commit in here would take that choice away from both. Postgres runs DDL inside a
    transaction, so this is a real choice and not a formality.

    REFUSES TO WAIT FOREVER FOR A LOCK; see `LOCK_TIMEOUT_MS` for the outage that buys.
    """
    _require_supported(conn.info.server_version)
    # `set_config` AND NOT `SET`, for two reasons that arrived in that order. `SET` is not
    # a parameterised statement — `SET lock_timeout = %s` is a syntax error at `$1`, found
    # by running it — so the value would have to be interpolated into SQL. And the third
    # argument is the scope, which has to be asked rather than assumed: outside a
    # transaction block `SET LOCAL` is answered with a WARNING and does nothing, a setting
    # that reads as applied and is not, in the one statement whose whole job is to prevent
    # an outage. Under autocommit the session-wide form is right and harmless —
    # `diffox-migrate` exits immediately afterwards.
    conn.execute("SELECT set_config('lock_timeout', %s, %s)",
                 (f"{int(lock_timeout_ms)}ms", not conn.autocommit))
    conn.execute(schema_sql())
    rejoin_outcomes(conn)
    backfill_delivery_installation(conn)
    # NOT IN `schema.sql` EITHER, for `_REJOIN_OUTCOMES`' reason: what the questions and scans still there cost, kept.
    work_costs.fill(conn)


#: The repair, as one statement. NOT in `schema.sql`: that file is DDL, and a data repair
#: living inside it can only be exercised by running the whole migration — which takes an
#: ACCESS EXCLUSIVE lock and blocks behind every open transaction in the suite. Named
#: here, `migrate` runs it on every deploy and a test can run exactly it.
_REJOIN_OUTCOMES = """
UPDATE outcomes AS o
   SET typed_id    = o.fingerprint,
       fingerprint = r.full_fingerprint,
       review_id   = COALESCE(o.review_id, r.finding_review)
  FROM (
        SELECT o2.ctid            AS row_id,
               min(f.fingerprint) AS full_fingerprint,
               min(f.review_id)   AS finding_review
          FROM outcomes o2
          JOIN findings f ON f.fingerprint LIKE o2.fingerprint || '%'
         WHERE length(o2.fingerprint) = 6
         GROUP BY o2.ctid
        HAVING count(DISTINCT f.fingerprint) = 1
       ) AS r
 WHERE o.ctid = r.row_id
"""


def rejoin_outcomes(conn: psycopg.Connection) -> int:
    """Resolve every verdict written before the resolution existed. Answers how many.

    🔴 EVERY ROW THIS STORE HELD WAS UNJOINABLE. The comment surface prints SIX characters
    and a finding is keyed on TWELVE, so the worker wrote the typed six into
    `outcomes.fingerprint` and nothing ever compared the widths. Measured in production
    on 2026-08-27: not one outcome joined its finding. Leaving the existing rows would
    keep the corpus's own history unreadable forever, and those rows are humans — the one
    thing this corpus exists to count.

    ONLY AN UNAMBIGUOUS MATCH IS RESOLVED, which is `collect_outcomes`'s "never guessed"
    rule applied backwards. Measured on production before this was written: of the
    six-character rows, 70.6% resolve to exactly one finding, the rest match nothing — their
    reviews ran while `findings` was recording no rows at all — and none are ambiguous. The
    unmatched keep their typed value and stay diagnosable rather than being repaired into a
    guess.

    IDEMPOTENT BY ITS OWN `WHERE`: a row it touches stops having a six-character
    fingerprint, so a second run matches nothing. `migrate` runs on every deploy.

    `ctid` is the row identity because `outcomes` has no primary key; it is stable within
    one statement, which is all this needs. Does not commit — `migrate`'s caller owns the
    transaction, for `migrate`'s own reason.
    """
    return conn.execute(_REJOIN_OUTCOMES).rowcount


@contextmanager
def connect(settings: "Settings") -> Iterator[psycopg.Connection]:
    """A connection for one unit of work: commit on a clean exit, roll back on a raise.

    That is `psycopg.Connection`'s own context manager and this wrapper does not
    reimplement it — what the wrapper adds is that the URL comes from `Settings` and
    from nowhere else, and that every caller in the service gets the same semantics.

    AUTOCOMMIT IS OFF, which is psycopg's default and is the behaviour the webhook
    needs: §5.1 puts the raw body in the database before anything else, and the row and
    the decision it leads to have to land or not land together. A handler that wants a
    row to survive its own later failure says so with its own transaction, visibly.

    NOT POOLED YET, and that is a real cost rather than an oversight: a connection per
    request costs a round trip that comes out of the ten seconds GitHub allows before
    it counts the delivery failed and never sends it again. `psycopg_pool` is the
    answer when there is a request path to measure it on; adding it now would be a
    second thing to get wrong in a task whose subject is the schema.

    `connect_timeout` IS PASSED HERE AND NOWHERE ELSE, which is the same argument as the
    URL: every writer in the service gets one connection semantics, and the OPEN is the
    leg `webhook.STATEMENT_TIMEOUT_MS` structurally cannot reach. `CONNECT_TIMEOUT_S`
    carries the reason.

    NO `options` ARE PASSED, AND THAT IS THE OPEN COST NAMED IN `CONNECT_TIMEOUT_S`. A
    session opened here starts with Postgres's own `statement_timeout`, which is `0` and
    means no bound at all; the first statement `webhook._run` sends is the `SET LOCAL`
    that installs the ceiling, so that statement runs unbounded.

    🔴 AND IT IS NOT "THAT ONE STATEMENT". This sentence said one and the measurement says
    FOUR of the ten statements of an accept path — positions 1, 3, 5 and 10, every one of
    them a `SET LOCAL` installer. `SET LOCAL` is transaction-scoped, so each of
    `webhook._commit`'s commits returns THIS session to `statement_timeout = 0`, and the
    next statement sent is the installer, under the 0 it is about to replace. Measured two
    ways that agree — reading the live `SHOW statement_timeout` before each statement, and
    sending a `pg_sleep(7)` past the 5000ms ceiling before each statement and recording
    whether it returned or was cancelled; `webhook.py`'s §5.1 block carries both traces.
    What follows for THIS function is that `options` is not a bound on one leg but the
    only thing that would cover 4 of 10 statements, because a connection-level default is
    the one setting a commit does not throw away.

    Passing `options="-c statement_timeout=..."` here is hole (a) of the deferred §5.1
    work and is deliberately NOT done as a drive-by: it changes what every caller of this
    function — the queue, the scan, the migration — gets, and the §5.1 plan owns that
    decision.
    """
    with connect_to(settings.database_url) as conn:
        yield conn


@contextmanager
def connect_to(url: str) -> Iterator[psycopg.Connection]:
    """The same connection, for a caller that has a URL and no `Settings` to get it from.

    🔴 THIS EXISTS SO THAT A MIGRATION DOES NOT NEED THE APP'S PRIVATE KEY. `main` below
    called `settings.load()`, which requires `GITHUB_WEBHOOK_SECRET` and `GITHUB_APP_ID`
    as well — credentials a schema change does not touch and an operator applying one
    should not have to hold. Measured on the first end-to-end run that got this far:

        diffox.service.settings.ConfigurationError: not set, or set to an empty
        value: GITHUB_WEBHOOK_SECRET, GITHUB_APP_ID

    `connect` keeps its own argument — inside the service the URL comes from `Settings`
    and from nowhere else, which is the invariant its docstring names. What moved here is
    the OPEN, so `CONNECT_TIMEOUT_S` is still applied in exactly one place; a second
    `psycopg.connect` spelled out for the migration is the duplication this repository
    calls the defect.
    """
    with psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
        yield conn


def _sleep(seconds: float) -> None:
    """A seam: the tests replace it, the operator waits through it."""
    import time  # noqa: PLC0415
    time.sleep(seconds)


def main(argv: Optional[list[str]] = None) -> int:
    """`diffox-migrate`: apply `schema.sql` to the configured database.

    🔴 AN OPERATOR RUNS THIS, AND NO SERVICE DOES. Wiring it into startup would be the
    obvious thing and it is the wrong thing: `ALTER TABLE ... ADD CONSTRAINT` takes an
    ACCESS EXCLUSIVE lock, and a worker holding a claim holds row locks on
    `webhook_deliveries` for as long as a review runs — up to `engine.TIMEOUT_S`. A
    service starting mid-review would block on that lock and put every other reader of the
    table behind it in the queue. So the step is explicit, it is named, and
    the deploy runbook says when to run it.

    It exists at all because the alternative was a python heredoc in a deployment note,
    which is a step that gets skipped and leaves the code and the database disagreeing —
    measured on 2026-08-26, when a new state reached the wheel and not the box.
    """
    import argparse  # noqa: PLC0415

    from diffox.service.settings import load_database_url  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="diffox-migrate", description=(
        "Apply the service schema. Safe to run again; run it after every deploy that "
        "changes schema.sql, and never while a review is in flight."
    ))
    parser.add_argument(
        "--wait-s", type=float, default=WAIT_FOR_LOCK_S,
        help="how long to keep retrying while a review holds the lock (default "
             f"{WAIT_FOR_LOCK_S:.0f}s; 0 = one attempt)")
    args = parser.parse_args(argv)
    # ONLY the database, and the reason is above `connect_to`: an operator applying a
    # schema change has no business needing the App's id or its webhook secret.
    url = load_database_url()
    # 🔴 A REVIEW HOLDS THE LOCK FOR MINUTES, AND THE DEPLOY DIED HERE TWICE (2026-09-01,
    # 2026-09-02). A claim stays open for the whole review; after the comment is posted the
    # worker still holds row locks on `reviews` and `balance_events` while it waits on a
    # model, and `ALTER TABLE` needs ACCESS EXCLUSIVE. One 30 s `lock_timeout` lost both
    # times, with the wheel already installed — new code against the old schema until a
    # human waited the review out. So the wait is here now, the way the human did it:
    # short attempts, repeated until the review lets go or `--wait-s` is spent. Killing
    # the review's connection is NOT an option (its comment is already posted; a retry
    # would post it twice), and the reviews cannot pause for a deploy.
    import time  # noqa: PLC0415
    deadline = time.monotonic() + max(0.0, args.wait_s)
    while True:
        try:
            with connect_to(url) as conn:
                migrate(conn)
            break
        except psycopg.errors.LockNotAvailable:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print("diffox: schema NOT applied — a review in flight held the lock for the "
                      f"whole wait ({args.wait_s:.0f}s). Run again when no review is "
                      "running, or with a longer --wait-s.", file=sys.stderr)
                return 1
            pause = min(RETRY_LOCK_S, remaining)
            print(f"diffox: the schema lock is held by a review in flight; retrying in "
                  f"{pause:.0f}s ({remaining:.0f}s left)", file=sys.stderr)
            _sleep(pause)
    # The DSN is NEVER printed: it carries a password. What is useful is the database
    # name, which `psycopg` parses out for us.
    print("diffox: schema applied")
    return 0
