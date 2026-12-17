"""Claiming work out of `webhook_deliveries`, because the delivery row IS the queue.

THERE IS NO QUEUE COMPONENT AND THERE MUST NOT BE ONE (§5.1, §7.1). The raw body is
already written before anything else can reject it, and the row already carries a
processing state — a broker beside it would be a second record of the same fact, and two
records of one fact are two records that can disagree. `SELECT ... FOR UPDATE SKIP
LOCKED` gives dispatch, exclusion and retry out of the table that exists.

🔴 THE ROW LOCK IS THE CLAIM, AND THAT IS THE WHOLE DESIGN. `claim_next` marks the row
and does NOT commit; the caller's transaction stays open for the length of the review and
`release` is what ends it. So a worker that DIES — the process killed, the container
evicted, the connection torn down — has its transaction aborted by the server, its lock
released by the server, and its row is claimable again with nothing to reap and nobody to
notice. The alternative was measured on paper and refused: a claim that commits needs a
LEASE, and a lease is a guess about how long a review takes. This repository's own pull
requests measure 7-8 minutes; a lease shorter than a slow review hands the same delivery
to a second worker, and §5.4(2) says what that costs — a finding comment is never
deleted, so the duplicate's findings are permanent. A lock is not a guess.

🔴 THE PRICE, PAID WITH OPEN EYES: a crash rolls back the attempt it was making. The
`attempts` increment is part of the claiming transaction, so a delivery that kills its
worker every time is retried forever and this module bounds nothing about it. Counting a
crash would need a write that SURVIVES the crash, which needs a second connection and a
second place where the state of a delivery is written — the thing the first paragraph
refuses. What sees such a row instead is Task 6's reconciliation scan, where it reads as
what it is: a delivery that has been sitting unprocessed. `MAX_ATTEMPTS` bounds the
REPORTED failures, which is a different and smaller claim than the name suggests, and it
is said here rather than left to be discovered.

🔴 AMENDED TWICE, AND BOTH AMENDMENTS ARE KEPT BECAUSE THE SECOND IS ONLY LEGIBLE AGAINST
THE FIRST. When Task 6 shipped, the sentence above became false: `reconcile` compares
GitHub's delivery listing against guid PRESENCE in `webhook_deliveries` and asks nothing
about `state`, so a delivery crash-looping in `received` or `claimed` was recorded,
skipped, and reported NOWHERE. Two module docstrings each named the other as the place it
would be seen, and the retry loop this paragraph admits to had no reporter at all.

WHAT SEES IT NOW is `reconcile.scan_stranded`, which is §5.1(b)'s second design rule
built rather than described: it counts unfinished rows by state — `received` kept apart
from `pending`, because a front door that died and a delivery nothing has processed are
different faults — with the oldest `received_at` beside them, in a REPORT OF ITS OWN.

🔴 AND IT SEES LESS THAN THIS PARAGRAPH CLAIMED. It said `received`, `claimed` and
`pending` were "three different faults" told apart, one of them being "a dead worker".
That one is not observable and the reason is the first paragraph above: the claim does
not commit, so from the scan's own connection a live claim, a dead worker and an empty
fleet are all `pending` — measured on three real connections in
`test_reconcile.py::test_a_LIVE_CLAIM_reads_as_pending_from_every_connection_BUT_THE_HOLDERS`.
The price named in the paragraph above is therefore larger than it read: a crash rolls
back the attempt AND leaves nothing that says a worker was ever there. Separating them
needs a committed claim, which needs a lease, which the first paragraph refuses on
measured grounds — so this is an open cost of the design and not a defect in the scan. The separate report is the objection above honoured rather than dropped:
those counts go None when POSTGRES cannot be asked and `ReconcileReport`'s go None when
GITHUB cannot be asked, and two denominators in one table is a defect this repository has
paid for twice. What pins it rather than describing it is
`test_reconcile.py::test_a_delivery_stranded_in_received_is_REPORTED` and
`::test_the_three_unfinished_states_are_counted_APART`.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple, Optional

# `identity` imports the standard library and `verify._field` and nothing else, which is
# what keeps this module on `reconcile`'s import path without fastapi or psycopg behind it.
from diffox.service.identity import ReviewTarget, target_from_body
# `reconcile` imports the standard library and `states` and nothing else, so the unfinished
# states it names are read from there rather than written down a second time here.
from diffox.service.reconcile import UNFINISHED_STATES
from diffox.service.states import (AUTOMATIC_REVIEW_KINDS, CLAIM_TIER, CLAIM_TIERS, CONSOLE_KINDS, DIARY_KINDS, IS_DIARY,
                                   NOT_REQUEUED_KINDS, NOT_WAITING, SCAN_KINDS, STATE_NO_KEY, TIER_CONSOLE, TIER_SCAN)

# The state vocabulary lives in `states.py`, which imports nothing. This module used to
# take `STATE_PENDING` from `webhook` and write the other three down itself; both halves
# of that are gone, because `webhook` is where psycopg and fastapi enter and this module
# is on `reconcile`'s import path. The three names below are RE-EXPORTED, so
# `queue.STATE_CLAIMED` and `from ...queue import STATE_DONE` still resolve.
from diffox.service.states import (  # noqa: F401  (re-export)
    STATE_CLAIMED,
    STATE_DONE,
    STATE_FAILED,
    STATE_PENDING,
)

#: How many times one delivery may be handed out before it is given up on.
#:
#: FIVE, AND IT IS A POLICY AND NOT A MEASUREMENT — said out loud because an unmarked
#: number in this repository reads as a measured one. What it is bounding is spend: a
#: review that fails late has already paid for the model calls, so every retry of a
#: genuinely broken delivery costs another review. Five leaves room for the transient
#: kind (a 5xx from GitHub, a token mint that timed out, a database that was restarting)
#: and caps the wasted spend on the other kind at five reviews.
#:
#: A BUDGET PER DECISION, NOT PER DELIVERY FOR EVER: an operator's "Yeniden dene" (`requeue`) puts a given-up delivery
#: back with its tries at zero, so a person can buy another round of it — the automatic retries cannot.
MAX_ATTEMPTS = 5

#: How far apart the HANDOUTS of a failing delivery are kept, per attempt already made:
#: the second is not made within one spacing of the first, the third not within two
#: spacings of the second, and so on.
#:
#: 🔴 THERE WAS NO WAIT, AND FIVE ATTEMPTS WERE THEREFORE ONE. `_RELEASE_FAILED` writes
#: `pending`, the loop sleeps only on an empty queue, and the next poll took the row
#: straight back — `test_worker.py::
#: test_a_SHORT_outage_does_not_spend_every_attempt` is that loop. A 502 from GitHub that
#: lasted seconds spent the whole budget above before it was over, which is the opposite
#: of the "room for the transient kind" its comment promises.
#:
#: A POLICY AND NOT A MEASUREMENT, like the budget it paces. Long enough that the last
#: attempt comes minutes after the first, which outlasts a short incident; short enough
#: that every wait is over before `reconcile.STRANDED_AFTER`, so a delivery in its waits
#: is not yet reported as stranded. The second half is a function of three constants and
#: is asserted, not stated: `test_queue.py::
#: test_every_wait_is_over_before_the_scan_calls_the_row_STRANDED`.
#:
#: COUNTED FROM THE HANDOUT (`claimed_at`) AND NOT FROM THE FAILURE, because the handout
#: is the timestamp the row already has and a failure time would be a column of its own.
#: So what is bounded is how close two handouts START: an attempt that failed at once — a
#: token that could not be minted, a pull request that could not be read — waits in full,
#: and that is the case that spent five attempts in a second. One that failed after
#: minutes of review has used its wait up already and is due at once, into whatever made
#: it fail; the budget still cannot be spent faster than the spacings add up to, because
#: the attempt after it is paced from its own handout.
RETRY_SPACING_S = 120

#: "IS THIS ROW A DIARY JOB", WRITTEN ONCE AND READ BY THE CLAIM'S ORDER BY AND BY THE FAIRNESS
#: WALK. Two spellings of one question are a gate and its value searching two sets: the claim
#: put review work first inside an installation while the walk ordered installations by their
#: oldest row of ANY kind, so an installation with only an old diary job was offered a worker
#: ahead of another's review. `kind IS NOT NULL AND` matters: a NULL kind is a review
#: (`REVIEWED_KINDS` — `records.release_waiting` promotes without one) and `NULL = ANY(...)`
#: is NULL, which sorts after every `true`. Needs `%(diary)s` (`list(DIARY_KINDS)`). The fragment is
#: `states.IS_DIARY`, which the block's sweep and the lateness metric read too.
_IS_DIARY = IS_DIARY

#: THE ORDER BOTH STATEMENTS SORT BY SINCE THE CONSOLE'S QUESTIONS (`states.CLAIM_TIER`): review work, then the console's
#: jobs, then the diary's — `_IS_DIARY`'s argument with a third place in it, so the walk and the claim still agree. Needs
#: `%(console)s` (`list(CONSOLE_KINDS)`) beside `%(diary)s`.
_TIER = CLAIM_TIER

#: WHAT "THERE IS WORK HERE, NOW" MEANS, WRITTEN ONCE AND READ BY BOTH STATEMENTS BELOW.
#: `_CLAIM` takes a row on it and `_PENDING_TIERS` lists installations on it; a
#: list that named an installation whose only row is waiting would win that
#: installation's fairness slot for a claim that then answers nothing.
#:
#: `claimed_at IS NULL` IS THE ROW NOBODY HAS TAKEN — and the one whose worker died, since
#: a crash rolls the handout back with its timestamp. NULL compares as unknown, so
#: without that clause such a row would wait for ever.
#:
#: `not_before` IS A ROW'S OWN "NOT YET" (`states.NOT_WAITING`, shared with the stranded scan and the queue-lateness
#: reading), and it is the one clause here that a job writes
#: for itself: a diary job that met a rate limit (`Later`) or a push that waits for its
#: siblings to settle. NULL is "no wait" and is the value every review row carries, so a
#: review's claim is the statement it always was. It stops being true by itself, which is
#: why it belongs in this predicate and not in a state of its own.
_CLAIMABLE = f"""state = %(pending)s
   AND (claimed_at IS NULL
        OR claimed_at <= now() - make_interval(secs => %(spacing)s::int * attempts))
   AND {NOT_WAITING}"""


#: THE SHORTEST A ROW MAY ASK TO WAIT (`Outcome.later`). `github._retry_after` answers 0 for a
#: reset time already in the past, and a `Later(0)` would be claimed again at once and call a
#: GitHub that may still be limiting, in a loop with no pause in it. A POLICY AND NOT A
#: MEASUREMENT: long enough that a hot loop cannot form, short enough to be a pause and not
#: a wait.
LATER_MIN_WAIT_S = 30


class UnknownDelivery(LookupError):
    """`release` was given an id no row answers to.

    A named type and not a silent return, because the statement it would otherwise be is
    an `UPDATE` that matched nothing — which succeeds, reports success, and loses the
    outcome of a review that has already been paid for. `LookupError` so a caller may
    catch it as the "no such thing" it is without importing this name.
    """


@dataclass(frozen=True)
class Delivery:
    """One claimed delivery, in the columns a worker actually needs.

    `kind` IS THE FRONT DOOR'S ANSWER, READ AND NEVER RECOMPUTED (§4.2: `review`,
    `mention` or `verdict`).

    🔴 "IT IS NOT NULL ON EVERY ROW THIS CAN HAND BACK, BECAUSE ONLY `webhook._queue`
    WRITES `pending`" STOOD HERE AND THE REASON IS FALSE. `_RELEASE_FAILED`, in this
    module, writes `pending` too — measured: the front door queues a row `('pending',
    'review')`, `claim_next` hands it back, `release(Outcome.failed(...))` puts it back
    to `pending` and it reads `('pending', 'review', 'w1')`. The invariant SURVIVES,
    because a row `release` puts back was promoted by `_queue` earlier and keeps the
    `kind` that promotion wrote; what does not survive is "only one writer", which is the
    sentence a future reader would have checked a third writer against. The column is
    nullable with no CHECK, so nothing enforces this — the true claim is the narrow one
    `webhook._queue` makes about itself, "the ONLY place THIS MODULE ever writes
    `pending`", and this copy had dropped the qualifier. `requeue` is a third writer, and it
    too keeps the `kind` of a row only `_RELEASE_FAILED` could have written `failed` — a row
    a claim had taken, so one the front door had promoted.

    🔴 THIS PARAGRAPH READ "`body` IS THE RAW BYTES GITHUB SENT and this is what makes
    the queue legible without a `kind` column: `webhook.route_of` is a pure function of
    those bytes and the event, so the worker asks the same question of the same bytes the
    front door asked and cannot get a different answer." It could get a different answer.
    `route_of` takes a third input — the App's `@`-handle — which is a deployment
    argument stored in no column, so a worker built without it re-derives a queued
    mention as a verdict and releases the row `done` having thrown a customer's review
    request away, and one built with a handle the front door did not have re-derives a
    stored verdict as a mention and runs a review nobody authorised. One authority, one
    column, and the claim is now true because it is about a value that was WRITTEN rather
    than about a function that is not pure.

    `body` IS STILL THE RAW BYTES GITHUB SENT, for the reason the `bytea` column carries:
    what is stored has to be what was signed.

    `attempts` is the count INCLUDING this handout, so a worker reading `attempts == 5`
    against `MAX_ATTEMPTS == 5` knows it is holding the last try.

    `signature_ok` IS TRUE ON EVERY ROW THIS CAN HAND BACK, and no worker is asked to
    re-check it: the front door verifies before it promotes anything to `pending`, and a
    worker that re-decided the question would be the second authority on it. It is
    carried anyway because a claimed row saying anything else is a row nothing in this
    design writes, and a field that can show that is worth more than an assumption.
    """

    delivery_id: str
    event: Optional[str]
    action: Optional[str]
    kind: Optional[str]
    body: bytes
    signature_ok: Optional[bool]
    received_at: datetime
    attempts: int


@dataclass(frozen=True)
class Outcome:
    """How a claim ended: it finished, it failed and here is why, or it asks for later.

    THREE CONSTRUCTORS AND NO STATE STRING, so an unknown state is not representable rather
    than being validated. `webhook_deliveries.state` carries no CHECK constraint — a
    typo'd state writes a row that no claim will ever pick up and no reader recognises,
    silently — and the way to make that impossible is to give the caller nowhere to type
    one. Same argument as the diagram renderer that emits its own mermaid: invalid by
    construction beats invalid caught.
    """

    ok: bool
    error: Optional[str] = None
    #: Seconds to wait before the row is claimable again, or None when this outcome is not a
    #: "later". None and not 0: a zero wait is a value (try at once), absence is "not asked".
    wait_s: Optional[int] = None

    @staticmethod
    def done() -> "Outcome":
        return Outcome(ok=True)

    @staticmethod
    def failed(error: str) -> "Outcome":
        """A failure, and the reason is REQUIRED — blank included.

        A terminal row explains itself with `last_error` and with nothing else, so an
        empty reason produces a delivery that stopped being claimed for reasons nobody
        recorded. Refused where it is written rather than where it is read, because by
        the time a dashboard notices the blank the run that could have explained it is
        over.
        """
        if not error or not error.strip():
            raise ValueError(
                "a failed outcome must say why: `last_error` is the only account a "
                "terminal delivery gives of itself"
            )
        return Outcome(ok=False, error=error)

    @staticmethod
    def later(wait_s: int, reason: str) -> "Outcome":
        """Not now, and the attempt is not spent: put the row back to be tried in `wait_s`.

        FOR A WAIT THAT IS NOT THE DELIVERY'S FAULT — a rate limit the vendor named the end of,
        a push whose siblings have not all arrived. `failed` would spend an attempt on it, and
        `MAX_ATTEMPTS` of them in an hour-long limit is a job that is terminal before the
        limit is over. The reason is required for `failed`'s reason, and a negative wait is
        refused here, once, so `Later` and every other caller inherit the check. A wait
        shorter than `LATER_MIN_WAIT_S` is raised to it.
        """
        if not reason or not reason.strip():
            raise ValueError(
                "a later outcome must say why: `last_error` is the only account a waiting "
                "delivery gives of itself"
            )
        if wait_s < 0:
            raise ValueError(f"a later outcome waits forward, not {wait_s}s back")
        return Outcome(ok=False, error=reason, wait_s=max(int(wait_s), LATER_MIN_WAIT_S))


class Later(Exception):
    """Raised by a handler that wants its delivery tried again at a time, attempt unspent.

    CARRIES AN `Outcome` AND NOT ITS OWN FIELDS, so the refusal of a blank reason and of a
    negative wait is `Outcome.later`'s and exists once. `worker.run_once` catches it before
    its catch-all and releases the row with `.outcome`.
    """

    def __init__(self, wait_s: int, reason: str) -> None:
        self.outcome = Outcome.later(wait_s, reason)
        super().__init__(reason)


#: 🔴 `pending` IS A PROMOTED STATE, AND THAT IS WHAT MAKES THIS ONE-COLUMN PREDICATE A
#: DECIDED FACT. IT WAS NOT, AND THE HOLE WAS REPRODUCED AGAINST A REAL POSTGRES.
#: `webhook.handle` writes the raw body and COMMITS it before it has checked anything
#: (§5.1), and while the row was born `pending` this statement claimed exactly that row:
#: a delivery whose signature was unverified, whose installation had not been read
#: against the allowlist and whose daily cap had not been asked — a review run on our
#: bill for a delivery the front door was in the middle of refusing. It also blocked the
#: refusal, which is the sharper half: the front door's settling UPDATE queues behind
#: this claim's row lock, the claim is held for the length of a review and its
#: `STATEMENT_TIMEOUT_MS` is five seconds, so the handler cancelled, answered 503 —
#: teaching GitHub the delivery failed — and logged it as left UNRECORDED while a worker
#: had it. (That log line no longer says UNRECORDED: it was measured false five times in
#: six and `webhook._run` carries the correction. The history above is unchanged.)
#: The row is now born `webhook.STATE_RECEIVED` and only §5.1's last step writes
#: `pending`, so "claimable" and "checked by the front door" are one fact and this
#: predicate reads it.
#:
#: `signature_ok` IS NOT TESTED BESIDE IT, for the reason the `attempts` paragraph below
#: gives: a second predicate here would make a row that reads `pending` one no worker
#: will ever take, and two predicates are two records of one fact that can disagree. The
#: state is the whole answer, which is only true because the front door made it true.
#:
#: 🔴 `SKIP LOCKED` IS THE LOAD-BEARING CLAUSE AND `state = 'pending'` IS NOT.
#:
#: The claim's own `state = 'claimed'` write is invisible to other connections until the
#: transaction commits, and it does not commit until the review is over — so during the
#: whole of a review every other worker still sees this row as `pending` and it is the
#: LOCK, and only the lock, that keeps them off it. Remove `SKIP LOCKED` and a second
#: worker does not claim the row twice; it queues behind the first one and waits for a
#: review to finish, which is a dispatcher that dispatches one delivery at a time.
#:
#: The ordering is review kinds, then the console's, then diary kinds (`_TIER`), then oldest first. The
#: index `webhook_deliveries_claimable (state, received_at)` serves the `state` filter and no
#: longer the sort: the ORDER BY leads with an expression, so the claimable rows are sorted
#: per claim. That set is the queue's waiting work and not the table. `LIMIT 1` before the
#: locking clause is the ordering the grammar wants and the one Postgres documents for this
#: pattern. What the order guarantees is pinned by
#: `test_queue.py::test_review_work_is_claimed_before_older_diary_work`; it
#: does not pre-empt a job that is already running.
#:
#: NO `attempts < MAX_ATTEMPTS` PREDICATE HERE, DELIBERATELY. Whether a row is work is
#: exactly its `state`; a budget test beside it would make a row that reads `pending` —
#: the state that means "there is work here" — one that no worker will EVER take, which
#: is a record contradicting the behaviour it describes. `release` is the one place the
#: budget is spent, and it spends it by writing a state.
#:
#: THE WAIT IN `_CLAIMABLE` IS A DIFFERENT KIND OF PREDICATE AND DOES NOT BREAK THAT: it
#: says "not yet" about a row that is still work, and it stops being true by itself. No
#: `pending` row is left that nobody will take.
_CLAIM = f"""
UPDATE webhook_deliveries AS d
   SET state      = %(claimed)s,
       claimed_at = now(),
       claimed_by = %(worker)s,
       attempts   = d.attempts + 1
 WHERE d.delivery_id = (
           SELECT delivery_id
             FROM webhook_deliveries
            WHERE {_CLAIMABLE}
              -- ONE STATEMENT FOR BOTH CALLERS. `%(installation)s` NULL means "any", so
              -- the unfiltered claim keeps the plan and the behaviour it always had and
              -- there is no second copy of this statement to drift from it.
              --
              -- THE COLUMN AND NOT THE BODY, for `_PENDING_TIERS`' measured
              -- reason: a `convert_from(body,'UTF8')::jsonb` here would be a second
              -- derivation of what the front door already resolved, and one that RAISES
              -- on bytes that are not valid UTF-8 — inside the claim.
              --
              -- 🔴 NOT `pg_try_advisory_xact_lock` HERE, AND THE OTHER ORDER IS
              -- MEASURABLY WRONG: a lock in this subquery is taken for every row the
              -- predicate TOUCHED, including the ones `LIMIT 1` discarded — three
              -- candidate rows produced THREE held locks for ONE returned row on
              -- Postgres 16. `claim_next_fairly` takes the lock first, for one named
              -- installation, and then calls this with that name.
              AND (%(installation)s::bigint IS NULL
                   OR installation_id = %(installation)s::bigint)
              -- ONE TIER OF THE CLAIM'S ORDER (`claim_next_fairly`, which wins each tier's
              -- seat before it asks): NULL is any row, as every other caller asks.
              AND (%(only_tier)s::int IS NULL OR {_TIER} = %(only_tier)s::int)
              -- THE ROWS THIS CLAIM ALREADY PASSED because their pull request has a
              -- delivery in flight (`claim_next`). Empty on every first pass.
              AND delivery_id <> ALL(%(passed)s::text[])
            -- REVIEW WORK, THEN THE CONSOLE'S, THEN DIARY WORK, THEN OLDEST FIRST (spec §5.4;
            -- `_TIER`, and `_IS_DIARY` says why NULL is a review). Unfiltered (`slots=0`) the
            -- order is global; filtered by installation it is per installation, and
            -- `_PENDING_TIERS` orders the walk's candidates the same way, tier first, so the
            -- walk and the claim agree.
            ORDER BY {_TIER}, received_at
            LIMIT 1
              FOR UPDATE SKIP LOCKED
       )
RETURNING d.delivery_id, d.event, d.action, d.kind, d.body, d.signature_ok,
          d.received_at, d.attempts
"""

#: 🔴 A ROW ITS HANDLER HELD FOR THE ACCOUNT'S OWN KEY KEEPS THAT STATE (`records.hold_for_key`): the
#: handler wrote `no_key` on the claim's own transaction, and writing `done` over it is what left a pull request the note
#: promised a review of where no key's save reads (`records.release_waiting`). The attempt is handed back, as a later's is
#: (`_RELEASE_LATER`), because a hold is not the delivery's fault and its release is a handout of its own. Both `CASE`s read
#: the row as the handler left it: PostgreSQL evaluates every `SET` expression against the old row.
_RELEASE_DONE = """
UPDATE webhook_deliveries
   SET state = CASE WHEN state = %(held)s THEN state ELSE %(done)s END,
       attempts = CASE WHEN state = %(held)s THEN greatest(attempts - 1, 0) ELSE attempts END,
       processed_at = now(),
       -- THE FOURTH STATEMENT. `webhook._settle`, `webhook._queue` and step 2's forged
       -- UPDATE all clear this column on the same argument — "what was decided" and
       -- "the account of why an earlier attempt did not" are one fact — and this
       -- statement was missed, so a row that failed, retried and SUCCEEDED came to rest
       -- in `done` still carrying the text of a failure a later attempt superseded.
       -- The tests asserted `last_error` on the failed and terminal paths only, which
       -- is why four rounds of review did not see it.
       --
       -- NOT the erasure §4.5 of the deferred-C-B record argues about. That one is
       -- `_record_body_mismatch`'s text, which is a fact about a DIFFERENT document
       -- rather than about this delivery's own earlier attempt — and by the time a
       -- worker can reach `release`, the recovery path has already cleared and logged
       -- it. This clause erases nothing that is still here to erase.
       last_error = NULL
 WHERE delivery_id = %(delivery_id)s
RETURNING state
"""

#: The budget is spent HERE, in one statement, and `attempts` is read in the same
#: statement that writes the state — the row is locked by this transaction's own claim,
#: so a read-then-write would be correct and would still be two round trips and a rule
#: written in two places.
#:
#: `processed_at` IS WRITTEN BY NO RETRY, and that is not housekeeping: a row that is
#: claimable again has not been processed, and a timestamp left by a failed attempt would
#: say it had. Only the terminal answer sets it. A retry KEEPS what the row carried — NULL for
#: a delivery queued at its arrival, and for one put back in the queue (`requeue`,
#: `records.release_waiting`) the moment it came back, which `reconcile.IN_QUEUE_SINCE` reads:
#: writing NULL there would make a retry's wait read "stranded since the day it arrived".
#: (It wrote NULL until premium panels S4 Task 6's review, when only a NULL could be there.)
_RELEASE_FAILED = """
UPDATE webhook_deliveries
   SET state = CASE WHEN attempts >= %(max_attempts)s
                    THEN %(failed)s ELSE %(pending)s END,
       last_error = %(error)s,
       processed_at = CASE WHEN attempts >= %(max_attempts)s
                           THEN now() ELSE processed_at END
 WHERE delivery_id = %(delivery_id)s
RETURNING state
"""

#: PUT BACK FOR LATER: the attempt `_CLAIM` just counted is handed back, and `not_before` is
#: now plus the wait. `greatest(..., 0)` because a row whose attempts were already 0 (an
#: out-of-band reset) must not go negative. `clock_timestamp()` and not `now()`: `now()` is
#: the TRANSACTION's start, and a claim lasts as long as a handler ran — minutes — so a wait
#: counted from it would already be partly over when it was written.
#:
#: IT LEAVES `claimed_at` ALONE, so `_CLAIMABLE`'s retry spacing still applies to a row that
#: had attempts before this one: a later on a row with attempts >= 1 waits
#: max(wait, `RETRY_SPACING_S` x attempts).
#:
#: AND `processed_at` ALONE, for `_RELEASE_FAILED`'s reason: a retry keeps what the row carried —
#: NULL, or the moment a writer put it back in the queue (`reconcile.IN_QUEUE_SINCE`). It wrote NULL
#: when `_RELEASE_FAILED` did; the merge of v0.110 into premium panels S4 met the two rules side by
#: side. What a later's row is counted from is the end of its wait either way: `reconcile.DUE_SINCE`
#: is the later of the two moments, and `not_before` is the later one here.
_RELEASE_LATER = """
UPDATE webhook_deliveries
   SET state = %(pending)s,
       not_before = clock_timestamp() + make_interval(secs => %(wait)s::double precision),
       attempts = greatest(attempts - 1, 0),
       last_error = %(reason)s
 WHERE delivery_id = %(delivery_id)s
RETURNING state
"""


#: The candidate list the fairness lock is tried against: one (installation, tier) pair for
#: every tier an installation has claimable work in, EVERY installation's review work before
#: any question and every question before any diary job, each tier oldest waiting work first.
#: Tier first and not installation first: walked one installation at
#: a time, an installation whose review seat was busy had its question claimed ahead of
#: another installation's waiting review.
#:
#: 🔴 IT READS THE COLUMN THE FRONT DOOR WROTE, AND THE FIRST DRAFT RE-DERIVED IT FROM THE
#: BODY. `webhook.handle` already resolves `installation_id` before it queues a row —
#: three separate places call `_field(payload, "installation", "id")` — so parsing
#: `convert_from(body,'UTF8')::jsonb` here would be a second derivation of one fact, which
#: CLAUDE.md names as the defect. It would also put a cast that CAN RAISE into the claim's
#: hot path: measured on Postgres 16, `convert_from('\xff'::bytea, 'UTF8')` errors with
#: `invalid byte sequence for encoding "UTF8"` and no guard in the same `WHERE` can stop
#: it, so one non-UTF-8 delivery would turn every claim into an exception.
#:
#: ORDERED BY TIER, then by the pair's oldest waiting row, and deliberately not by
#: installation id: numeric order would let a low id starve a high one for as long as it
#: keeps sending work. A walk that ignored kind let a diary-only installation hold a worker
#: ahead of another's paid review; one that ignored the other installations' tiers let a
#: question do the same. `GROUP BY 1, 2` and `ORDER BY 2` name the output columns, so the
#: tier expression is written once in the statement.
#:
#: `installation_id IS NOT NULL` BECAUSE A NULL CANNOT BE LOCKED. Such a row is not
#: offered here and is therefore never claimed by the fair path; it stays `pending` and
#: `reconcile.scan_stranded` reports it. Nothing the front door writes is shaped like that
#: since the column exists, and `db.backfill_delivery_installation` fills in the rows that
#: predate it — so this clause describes a repaired past rather than a live case.
#:
#: NO `LIMIT`, AND THE WALK IS STILL BOUNDED — which is why there is no silent cap here.
#: A review or diary pair is skipped only when every review seat of its installation is
#: held, and each worker holds one claim, so at most N_workers installations — two pairs
#: each — are skipped that way. A question's pair is skipped when its installation's own
#: seat is held (at most `CONSOLE_FLEET_SEATS` of them) or when the fleet's seats are all
#: held, and then the walk passes over every question left without asking again. The list's
#: LENGTH does not bound the round trips; the fleet size does.
_PENDING_TIERS = f"""
SELECT installation_id, {_TIER}
  FROM webhook_deliveries
 WHERE {_CLAIMABLE}
   AND installation_id IS NOT NULL
 GROUP BY 1, 2
 ORDER BY 2, min(received_at)
"""


def pending_by_tier(conn: Any) -> "list[tuple[int, int]]":
    """The fair walk's candidates (`_PENDING_TIERS`): (installation, tier) pairs, every installation's review work first,
    then every question, then every diary job, each tier with the one waiting longest first.

    Read on the SAME predicate `claim_next` uses — `_CLAIMABLE`, one literal — because
    two predicates for "is there work here" are two records of one fact and two records
    of one fact can disagree.

    AN EMPTY LIST MEANS "NOTHING CLAIMABLE" AND NEVER "SOMETHING WENT WRONG", for
    `claim_next`'s reason: every failure the driver can have raises, so a worker that
    polls cannot read an outage as an idle queue.
    """
    return [
        (row[0], row[1])
        for row in conn.execute(
            _PENDING_TIERS,
            {"pending": STATE_PENDING, "spacing": RETRY_SPACING_S,
             "diary": list(DIARY_KINDS), "console": list(CONSOLE_KINDS)},
        ).fetchall()
    ]


def installations_with_pending(conn: Any) -> "list[int]":
    """Installations with claimable work, in the order the fair walk first reaches them (`pending_by_tier`): those with a
    review waiting first, then those whose best is a question, then the diary-only ones. Derived from the walk's own
    candidates rather than asked a second time, so the two cannot disagree; an empty list means `pending_by_tier`'s."""
    return list(dict.fromkeys(installation for installation, _tier in pending_by_tier(conn)))


def pull_request_key(installation_id: int, repo: str, pr: int) -> str:
    """The text one pull request's advisory lock is hashed from — see `PULL_REQUEST_LOCK`."""
    return f"{int(installation_id)}/{repo}#{int(pr)}"


#: ONE PULL REQUEST'S ADVISORY KEY, as SQL over `pull_request_key`'s text. `claim_next`
#: tries it for every delivery about a pull request and holds it for the claim, and
#: `records.hold_pull_request` takes the SAME key around the summary comment — so that
#: hold is this lock taken again on the claim's own transaction, which an advisory lock
#: grants re-entrantly, and not a second lock with an order of its own to get wrong.
#: Written once here because two spellings of one key are two keys the day one of them
#: changes; `test_a_pull_request_is_reviewed_one_round_at_a_time.py` holds
#: the two together.
#:
#: HASHED, SO NOT READ BACK FROM `pg_locks` the way a fairness key is, and in the same
#: 64-bit space as those keys. A collision there costs a wait and can never let two rounds
#: of one pull request through; `hold_pull_request` has lived with the same odds since it
#: was written. It also means `_fairness_key`'s recovery query now meets one more row per
#: round in flight, held for the whole round: a seat decodes to an installation in
#: `installations` and a slot no higher than `slots`, and this decodes to noise.
PULL_REQUEST_LOCK = "hashtextextended(%s, 0)"


def _say_it_waits(worker: str, delivery: Delivery, target: ReviewTarget,
                  waited: "set[str] | None") -> None:
    """The journal line for a delivery passed over because its pull request is in flight.

    ONCE PER DELIVERY PER WORKER when the caller keeps `waited` (`worker.run_forever` does),
    because an idle worker polls every `worker.POLL_SECONDS` for as long as the round it
    waits behind runs — minutes — and a line per poll would count polls, not waits. So a
    reader counts waits as the distinct delivery ids on these lines. A caller with no set
    gets a line every time it is turned away, which is never fewer than the waits.
    """
    if waited is not None:
        if delivery.delivery_id in waited:
            return
        waited.add(delivery.delivery_id)
    print(f"diffox[{worker}]: delivery {delivery.delivery_id} ({delivery.kind}) waits — "
          f"{target.repo}#{target.pr} of installation {target.installation_id} has a delivery "
          "in flight, and this one is claimed once that one has committed", file=sys.stderr)


def claim_next(
    conn: Any, *, worker: str, installation: "int | None" = None,
    waited: "set[str] | None" = None, tier: "int | None" = None,
) -> Optional[Delivery]:
    """Take the oldest claimable delivery, or `None` if there is nothing to take.

    `tier` LIMITS THE CLAIM TO ONE TIER OF ITS ORDER (`states.CLAIM_TIER`: 0 review work, 1 the console's questions, 2
    the diary), for `claim_next_fairly`, which wins the seat a tier needs before it asks; `None` takes any row, as every
    other caller asks.

    DOES NOT COMMIT, and that is the contract rather than an omission: the transaction
    this runs in IS the claim, the row lock it holds is what excludes every other worker,
    and it lasts until `release`. A caller that commits here has given the row away while
    still working on it.

    🔴 ONE DELIVERY OF A PULL REQUEST AT A TIME, AND THE ROW LOCK NEVER SAID SO. It excludes
    a ROW, so two deliveries of one pull request were two rows two workers could hold at
    once. Measured on one pull request of this repository, 2026-10-13: three pushes in six minutes,
    claimed at 20:37:18, 20:38:20 and 20:42:26 by three workers. The first round posted
    at 20:38:21-24 and finished about 20:38:30, so the second STARTED WHILE THE FIRST WAS
    STILL POSTING, read the incremental base ("the last head that published") before the
    first had committed its mark, found none, and reviewed the whole pull request again —
    paid again, posting on files its own push had not touched. 2% of later rounds in 30
    days started inside the previous round's engine time plus 45 seconds, on a handful of
    pull requests, most of them in other repositories — an estimate of the overlap and not a
    count of it, because `reviews.seconds` is engine time and nothing records when a round
    ENDED. With `slots=0` — the operator's choice since 2026-09-01 — nothing else stood
    between them.

    So a delivery about a pull request is claimed only together with that pull request's
    advisory lock (`PULL_REQUEST_LOCK`), tried and never waited for, and transaction-scoped
    like the claim it belongs to: a worker that dies lets go of both. A delivery whose
    pull request is held is passed over — rolled back to the savepoint, which gives back
    its row lock, its `attempts` and its stamp untouched — journalled once
    (`_say_it_waits`), and the walk goes on to the next oldest. The next poll after the
    holder commits takes it, and reads everything that round wrote.

    THE BODY AND NOT A COLUMN, and the column this module prefers everywhere else would be
    the second derivation here. `handler.review_delivery` learns which pull request a
    delivery is about from `identity.target_from_body` over the claimed bytes, for every
    kind; reading the lock's pull request through that same function is what makes the
    lock and the review it guards one resolved value. Python and not SQL, for
    `_PENDING_TIERS`' measured reason — `target_from_body` answers `None` for bytes
    that are not JSON instead of raising inside the claim. And every body this can read is
    whole: `records.forget_old_bodies` touches no `pending` row (`FORGETTABLE_STATES`).

    A BODY THAT NAMES NO PULL REQUEST IS CLAIMED AS BEFORE — an admission names an
    installation, and an unreadable body is the handler's to refuse loudly. Every other
    kind is about one pull request and takes its lock: a cap notice or a merge check that
    waits a review out costs a few minutes, and a set of exempt kinds would be one more list
    to keep in step with `review_delivery`'s dispatch.

    THE WALK IS BOUNDED BY THE WAITING, NOT BY THE FLEET. Each pass either claims or passes
    over a row whose pull request somebody holds, so a poll reads at most the rows waiting
    behind the rounds in flight, plus one.

    `installation` BOUNDS THE TAKE TO ONE CUSTOMER, and `claim_next_fairly` is the only
    caller that passes it: the fairness lock is held for a specific installation, so a
    claim that took a different one would hold a lock that does not describe the work.
    `None` means any — the default, and the behaviour every existing caller has.

    A BOUNDED TAKE THAT MATCHES NOTHING ANSWERS `None` AND NEVER SOMEBODY ELSE'S ROW.
    Said out loud because the fallback is the tempting shape and it is a hole: a worker
    holding 1002's fairness lock would be handed 1001's delivery, which is a path around
    the rule the lock exists to enforce.

    `None` MEANS "NOTHING CLAIMABLE" AND NEVER "SOMETHING WENT WRONG". Every failure the
    driver can have raises; the empty answer is only ever the empty answer, so a worker
    that polls cannot read an outage as an idle queue.
    """
    passed: list[str] = []
    # ONE SAVEPOINT, ROLLED BACK TO AS OFTEN AS THE WALK NEEDS: a rollback leaves it in
    # place, and only the claim that is kept releases it.
    conn.execute("SAVEPOINT pull_request_candidate")
    while True:
        row = conn.execute(
            _CLAIM,
            {
                "claimed": STATE_CLAIMED,
                "worker": worker,
                "pending": STATE_PENDING,
                "spacing": RETRY_SPACING_S,
                "installation": installation,
                "only_tier": tier,
                "passed": passed,
                "diary": list(DIARY_KINDS),
                "console": list(CONSOLE_KINDS),
            },
        ).fetchone()
        if row is None:
            conn.execute("RELEASE SAVEPOINT pull_request_candidate")
            return None
        delivery = Delivery(
            delivery_id=row[0],
            event=row[1],
            action=row[2],
            kind=row[3],
            # `bytes(...)` because what a driver hands back for `bytea` is its own decision —
            # bytes on this one, a memoryview on others — and a `Delivery` that sometimes
            # holds a view of a buffer the cursor owns is a body that changes under its
            # reader. The copy is one webhook payload.
            body=bytes(row[4]),
            signature_ok=row[5],
            received_at=row[6],
            attempts=row[7],
        )
        # A DIARY JOB TAKES NO PULL REQUEST'S LOCK, THOUGH ITS BODY NAMES ONE. A merged pull
        # request's job keeps event `pull_request` and the delivery's bytes (the worker reads
        # the pull request from them), so `target_from_body` would answer a target and the
        # job would hold, or wait for, the lock of a pull request that is being reviewed or
        # mentioned: a history job making a review wait, and a review making history wait.
        # It writes no review and posts nothing, so there is no round to keep apart. A CONSOLE
        # QUESTION neither: its body names an installation and a question, never a pull request;
        # nor a SCAN, whose body names an installation and repositories.
        target = (None if delivery.kind in DIARY_KINDS or delivery.kind in CONSOLE_KINDS or delivery.kind in SCAN_KINDS
                  else target_from_body(delivery.event, delivery.body))
        if target is None or conn.execute(
                f"SELECT pg_try_advisory_xact_lock({PULL_REQUEST_LOCK})",
                (pull_request_key(target.installation_id, target.repo, target.pr),),
        ).fetchone()[0]:
            conn.execute("RELEASE SAVEPOINT pull_request_candidate")
            return delivery
        conn.execute("ROLLBACK TO SAVEPOINT pull_request_candidate")
        passed.append(delivery.delivery_id)
        _say_it_waits(worker, delivery, target, waited)


#: The newer automatic deliveries of one installation that are still to be handled,
#: NEWEST FIRST. `pending` and not `_CLAIMABLE`: a push waiting out a retry's spacing is
#: still one this pull request will be reviewed at.
#:
#: ITS OWN `received_at` IS READ FROM ITS OWN ROW, in the same statement. An id no row
#: answers to compares as NULL and finds nothing, which is the answer that reviews.
_NEWER_PUSHES = """
SELECT delivery_id, event, body
  FROM webhook_deliveries
 WHERE state = %(pending)s
   AND kind = ANY(%(kinds)s)
   AND installation_id = %(installation)s
   AND received_at > (SELECT received_at FROM webhook_deliveries
                       WHERE delivery_id = %(own)s)
 ORDER BY received_at DESC
"""


def newer_push(conn: Any, delivery_id: str, target: ReviewTarget) -> Optional[str]:
    """A newer automatic delivery of `target`'s pull request still waiting, or `None`.

    The question `handler._superseded` asks before anything is cloned, and only the first
    of three: an ARRIVAL ORDER is not branch order, so this says a push may have been
    overtaken and GitHub says whether it was. Matched on `target_from_body`'s
    installation, repository and number — `claim_next`'s lock reads the same three from the
    same function — and filtered to `states.AUTOMATIC_REVIEW_KINDS`, so a waiting mention
    never stands in for a push and a push never stands in for one.

    No lock of its own: the claim holding this pull request's lock is the only one that
    can be handling a delivery of it, so a row that reads `pending` here is waiting.
    """
    rows = conn.execute(
        _NEWER_PUSHES,
        {"pending": STATE_PENDING, "kinds": list(AUTOMATIC_REVIEW_KINDS),
         "installation": target.installation_id, "own": delivery_id},
    ).fetchall()
    for other, event, body in rows:
        theirs = target_from_body(event, bytes(body))
        if theirs is not None and (theirs.installation_id, theirs.repo, theirs.pr) == (
                target.installation_id, target.repo, target.pr):
            return other
    return None


#: Of the asked ids, the rows this connection's snapshot reads as `pending` or as a COMMITTED `claimed`. No lock.
_UNFINISHED_OF = """
SELECT delivery_id, state
  FROM webhook_deliveries
 WHERE delivery_id = ANY(%(ids)s)
   AND state = ANY(%(states)s)
"""

#: Of the asked ids, the `pending` rows NO transaction holds: `SKIP LOCKED` passes over a row a live claim has locked,
#: and never waits on it. `FOR SHARE` and not `FOR UPDATE`: the weakest lock a claim's `FOR UPDATE` conflicts with.
_FREE_TO_TAKE = """
SELECT delivery_id
  FROM webhook_deliveries
 WHERE delivery_id = ANY(%(ids)s)
   AND state = %(pending)s
   FOR SHARE SKIP LOCKED
"""


def in_flight(conn: Any, delivery_ids: "list[str]") -> "set[str]":
    """Which of `delivery_ids` a worker is processing right now (queue map D1).

    A LIVE CLAIM CANNOT BE READ FROM `state`. `claim_next` writes `claimed` and does not commit until `release`, so
    every other connection — the panel's among them — reads a row in review as `pending`. What does say a worker
    holds it is its ROW LOCK, so this asks for each row with a lock of its own, `SKIP LOCKED`: a `pending` row
    it cannot have is held by a live claim. Plus any `claimed` row a reader can see, which only a committed claim
    leaves. A `received` row, a settled one and an id no row answers to are in nobody's hands, and are not returned.

    NEVER WAITS AND KEEPS NOTHING. `SKIP LOCKED` passes a held row over instead of queueing behind a review — the
    panel's connections carry no statement ceiling — and the locks this takes are given back by rolling back to its
    savepoint, so a reader holds no row after the call and a worker polling in the same instant skips the row for one
    poll at most. Commits nothing."""
    ids = list(delivery_ids)
    if not ids:
        return set()
    conn.execute("SAVEPOINT in_flight")
    try:
        seen = dict(conn.execute(_UNFINISHED_OF, {"ids": ids,
                                                  "states": [STATE_PENDING, STATE_CLAIMED]}).fetchall())
        free = {row[0] for row in conn.execute(_FREE_TO_TAKE, {"ids": ids, "pending": STATE_PENDING}).fetchall()}
    finally:
        conn.execute("ROLLBACK TO SAVEPOINT in_flight")
        conn.execute("RELEASE SAVEPOINT in_flight")
    return {i for i, state in seen.items() if state == STATE_CLAIMED or i not in free}


#: How many low bits of the fairness key belong to the slot number.
#:
#: EIGHT, SO 255 SLOTS AND AN INSTALLATION ID UP TO 2^55. The alternative was
#: `pg_try_advisory_xact_lock(installation, slot)` — the two-int form, which reads far
#: better in `pg_locks` (`classid` IS the installation) and was MEASURED AND REFUSED: its
#: keys are `int4`, so an installation id above 2147483647 answers
#: `UndefinedFunction: pg_try_advisory_xact_lock(bigint, smallint) does not exist`, and
#: with an explicit cast `NumericValueOutOfRange: integer out of range`. Both are loud, and
#: both mean that customer's reviews stop entirely. Measured 2026-09-01 on PG16, together
#: with the shifted form answering fine at 3e9 and at 9e15.
#:
#: Today's real installation id is 156694141, so int4 has 14x of headroom and this has
#: 1e8x. "It fits today" is the reasoning this repository distrusts most.
_SLOT_BITS = 8

#: The most slots one installation can be given, derived from `_SLOT_BITS` rather than
#: written down: a 256th slot would carry into the installation's own bits and lock a
#: DIFFERENT customer out — and the 255th is the console's (`CONSOLE_SLOT`), so a review
#: seat can never be the key a running question holds.
MAX_SLOTS = (1 << _SLOT_BITS) - 2

#: THE CONSOLE'S OWN SEAT, ONE PER INSTALLATION. A question used to be
#: claimed under the installation's review seat and held it for its whole run, so with one
#: seat per installation that installation's next review waited until the question ended —
#: "bir PR incelemesini asla bekletmez" was false for the account asking. A question now
#: holds this key instead: a review never waits for one, and one installation runs one
#: question at a time. The highest slot number, above every review seat (`MAX_SLOTS`) and
#: apart from `CAP_SLOT`; the non-collision is asserted in
#: `test_the_cap_is_a_reservation_not_a_reading.py`.
CONSOLE_SLOT = (1 << _SLOT_BITS) - 1

#: HOW MANY QUESTIONS THE WHOLE FLEET RUNS AT ONCE: each running question
#: holds one of these seats, so however many questions wait, N − CONSOLE_FLEET_SEATS of the
#: N workers stay free for reviews. This holds under any `slots`, including 0 (no
#: per-installation ceiling), where nothing else bounds questions. It is a POLICY, the build
#: plan's cap on console jobs at once, and it only protects reviews while N stays above it;
#: N lives on the box (the deploy runbook, "K < N"). The seats' keys are
#: `CONSOLE_FLEET_KEYS`, below every real installation's keys (installation ids start at 1,
#: so theirs start at 1 << `_SLOT_BITS`). A test beside `CONSOLE_SLOT`'s asserts this.
CONSOLE_FLEET_SEATS = 2


def _fairness_key(installation: int, slot: int) -> int:
    """The advisory-lock key for one slot of one installation.

    🔴 `pg_locks` SPLITS A BIGINT KEY AND THE OPERATOR HAS TO PUT IT BACK. A key under
    2^32 lands in `objid` alone, which is why the K=1 version was directly readable — but
    `156694141 << 8` is 4.0e10, so a real key arrives as `classid=9, objid=1458994433`.
    Recovering it is one expression, and it is ASSERTED in
    `test_queue.py::test_the_fairness_key_can_be_READ_BACK_from_pg_locks`
    rather than left as a claim here:

        SELECT ((classid::bigint << 32) | objid::bigint) >> 8  AS installation,
               ((classid::bigint << 32) | objid::bigint) & 255 AS slot
          FROM pg_locks WHERE locktype = 'advisory';

    The casts are load-bearing: `classid` and `objid` are `oid`, and `bigint | oid` is not
    an operator Postgres has.

    SLOT NUMBERS START AT 1. Zero would make slot 1 of installation N the plain key of
    N*256, which is a key another installation could legitimately own if ids were ever
    dense — and a fairness lock that can name the wrong customer is worse than no lock.
    """
    return (installation << _SLOT_BITS) | slot


#: THE FLEET'S QUESTION SEATS AS KEYS (`CONSOLE_FLEET_SEATS`), derived once so the claim and the test that
#: checks them for collisions read the same values: installation 0's slots 1.., under `1 << _SLOT_BITS`.
CONSOLE_FLEET_KEYS = tuple(_fairness_key(0, seat) for seat in range(1, CONSOLE_FLEET_SEATS + 1))

#: HOW MANY SECURITY SCANS THE WHOLE FLEET RUNS AT ONCE (`states.SCAN_KINDS`), and their keys: installation 0's next
#: slots after the questions'. One, so the box runs one scan at a time: a scan is seconds to
#: minutes of clone and osv-scanner, whose memory reached 924 MB on one repository (D4b), on a box of 3.8 GB.
SCAN_FLEET_SEATS = 1
SCAN_FLEET_KEYS = tuple(_fairness_key(0, CONSOLE_FLEET_SEATS + seat) for seat in range(1, SCAN_FLEET_SEATS + 1))
#: The tiers that hold a fleet seat instead of an installation's review seats, and which keys.
FLEET_KEYS = {TIER_CONSOLE: CONSOLE_FLEET_KEYS, TIER_SCAN: SCAN_FLEET_KEYS}


#: The slot number `claim_next_fairly` never asks for, and therefore the one key in this
#: namespace that cannot collide with a seat: the loop counts `range(1, slots + 1)`, so
#: slot 0 is free for a lock about the same installation that is not about a seat.
CAP_SLOT = 0


def cap_key(installation: int) -> int:
    """The advisory-lock key that serialises ONE installation's spend decision.

    THE SAME ENCODING AS A SEAT, ON PURPOSE. Two hand-written derivations over one 64-bit
    namespace is the duplication CLAUDE.md names as the defect, and the failure it buys
    is silent in both directions: a collision would let a worker holding a fairness seat
    block a different worker's cap check, and `pg_locks` would show one number with
    nothing on it to say which of the two locks it was.

    THE NON-COLLISION IS ASSERTED IN A TEST AND NOT ARGUED HERE, because it is a function
    of `_SLOT_BITS` and of the loop's lower bound — two values in two places that a
    comment cannot keep in step. See
    `test_the_cap_is_a_reservation_not_a_reading.py`.
    """
    return _fairness_key(installation, CAP_SLOT)


def claim_next_fairly(
    conn: Any, *, worker: str, slots: int = 1, waited: "set[str] | None" = None
) -> Optional[Delivery]:
    """Claim the oldest claimable delivery whose installation is not already reviewing.

    🔴 LOCK FIRST, CLAIM SECOND, AND THE OTHER ORDER IS MEASURABLY WRONG. Putting
    `pg_try_advisory_xact_lock` in `_CLAIM`'s `LIMIT 1` subquery holds a lock for every
    row the predicate touched, including the ones it discarded: measured on Postgres 16,
    three candidate rows produced THREE held locks for ONE returned row. So a claim that
    reached the third row would silently be holding the first two installations' locks and
    stall them. See the spec's §4 for the probe.

    A FAILED TRY HOLDS NOTHING — also measured — which is what makes this loop free to
    walk the candidates one at a time instead of in one statement.

    ADVISORY AND TRANSACTION-SCOPED (`_xact_`), so the lock's lifetime is exactly the
    review's and a worker that dies releases it the same way it releases the claim. That is
    the property `claim_next` ALREADY depends on rather than a new one, which is why this
    design adds no reaper, no lease and no table.

    🔴 AND THAT IS ASSERTED RATHER THAN WRITTEN DOWN, BECAUSE DROPPING `_xact_` PASSED
    EVERY TEST THERE WAS. A session-scoped lock is released when a connection closes, so
    the crash test could not tell the two apart — measured: the one-word mutation left all
    23 tests in `test_queue.py` green. What pins the scope now is
    `::test_the_fairness_lock_ENDS_WITH_THE_TRANSACTION_and_not_the_connection`, and the
    crash path is `::test_a_worker_that_DIES_releases_its_fairness_lock_TOO`. Under session
    scope the lifetime would silently become the CONNECTION's — a longer thing this design
    bounds nowhere — so an installation would stay locked out after its review committed.

    🔴 A ROW WHOSE INSTALLATION CANNOT BE READ IS NOT CLAIMED HERE, AND THE FIRST DRAFT OF
    THIS FUNCTION HAD A HOLE. It ended with `claim_next(installation=None)` for that case
    — and `None` means ANY row, so the fallback could take a readable installation's
    delivery while holding no fairness lock at all: a path around the very rule this
    function exists to enforce. Found while reviewing the plan against itself. THERE IS NO
    SUCH ROW IN PRACTICE: GitHub sends `installation` on every event a GitHub App
    receives, which is why `webhook` can file `reviews.installation_id` at all, and
    `db.backfill_delivery_installation` repairs the rows queued before the column existed.
    If one ever appears it stays `pending` and `reconcile.scan_stranded` reports it —
    a visible, investigable ending, and strictly better than a bypass nobody would notice.

    `slots` IS HOW MANY REVIEWS ONE INSTALLATION MAY HAVE IN FLIGHT, and it defaults to 1
    — the behaviour every existing caller had. Each slot is its own key, walked in order
    until one is won, which is why raising it was described here as deliberate work rather
    than a constant change: there is no single number to edit.

    🔴 AND `slots` IS ONLY MEANINGFUL AGAINST THE FLEET SIZE, WHICH THIS MODULE CANNOT
    SEE. With N workers and K slots, one installation can hold K of N — so K >= N voids
    fairness entirely: one customer's burst takes the whole fleet and every other customer
    waits, which is the exact starvation this function exists to prevent. K < N is the
    rule, it CANNOT be asserted here because N lives on the box as
    `systemctl enable diffox-worker@…`, and the deploy runbook is where it is
    written down. `worker.main` prints the value it is running with so an operator can see
    one half beside the other.

    A `_IN_FLIGHT_PER_INSTALLATION = 1` once stood in this module saying "raising it is
    not a constant change" — and nothing read it, so a reader could set it to 3 for no
    effect. The parameter replaces it: now the number is read where it is used.

    `None` MEANS "NOTHING CLAIMABLE RIGHT NOW", which is a WIDER answer than
    `claim_next`'s: it also covers "every installation with work is already reviewing".
    Both are the same instruction to a polling worker — wait and ask again — so they are
    not separated here. What separates them for an operator is
    `installations_with_pending`, which answers "is there work at all" without taking
    anything.

    THE CLAIM WALKS `states.CLAIM_TIERS` IN ORDER, EVERY INSTALLATION'S TIER BEFORE THE NEXT TIER (`_PENDING_TIERS`,
    `_claim_tier`), and each tier has its own seats. Review work and the diary hold the installation's review seats. A console question holds two other keys: one of the fleet's
    question seats (`CONSOLE_FLEET_SEATS`) and its installation's own seat (`CONSOLE_SLOT`, outside `slots`). So a
    question running for its minute or two never holds the seat its installation's next review needs. An installation
    runs at most one question beside its reviews, and the fleet runs at most `CONSOLE_FLEET_SEATS`. A security scan
    holds one of the fleet's `SCAN_FLEET_SEATS` and no seat of its installation, so the fleet runs that many at once.

    THE PULL REQUEST'S LOCK IS `claim_next`'s AND HOLDS UNDER EVERY `slots`. With one slot
    it adds nothing — one installation already has one delivery in flight — and with none,
    or several, it is the only thing keeping two rounds of one pull request apart. An
    installation whose waiting rows all belong to pull requests in flight is one whose
    slot is won and given back below, exactly like the in-flight row that comment is about.
    """
    if not 0 <= slots <= MAX_SLOTS:
        # REFUSED RATHER THAN CLAMPED. A clamp would let a deployment ask for 300 slots
        # and silently get 255 — a fleet behaving differently from the way it is
        # configured, which is the record this repository refuses. `settings` refuses the
        # same value at startup; this is the module's own floor for a direct caller.
        raise ValueError(
            f"slots must be between 0 and {MAX_SLOTS}, not {slots}: a higher slot number "
            f"carries into the installation's own bits and locks a different customer out"
        )
    if slots == 0:
        # 🔴 NO CEILING, AND IT IS A VALUE RATHER THAN AN ABSENCE. Chosen by the operator
        # on 2026-09-01 for a reason that is a measurement: there is ONE installation and
        # 351 reviews, so every reserved slot protected a customer who does not exist. A
        # reservation is only worth a worker when somebody else is waiting.
        #
        # AND IT EXISTS TO SURVIVE A CHANGE IN N. With a numeric K, raising the fleet from
        # 3 to 6 and leaving K at 3 silently RESERVES three workers again — the reservation
        # returning without anyone deciding it, which is exactly the defect class this
        # repository is built around. Zero cannot drift that way.
        #
        # NO INSTALLATION'S FAIRNESS LOCK IS TAKEN, not a lock with a huge ceiling: with no
        # ceiling there is nothing to enforce, so the round trip and the `pg_locks` row would
        # both be theatre. What an operator loses is the observability — and there is nothing
        # to observe when nothing is bounded. (A pull request's own lock is still taken, by
        # `claim_next`: it bounds rounds of one pull request, not an installation's share.)
        #
        # `settings.reviews_in_flight_per_installation` still DEFAULTS to 1, because the
        # safe half of this trade-off belongs in the default: a deployment that serves two
        # customers and never set the variable should protect them.
        #
        # THE CONSOLE'S QUESTIONS ARE THE ONE EXCEPTION: they still hold a fleet question seat (`CONSOLE_FLEET_SEATS`).
        # With no ceiling per installation, a burst of questions could otherwise hold every worker and keep a review
        # waiting. The tiers are walked in order over every installation at once, which is what `_CLAIM` sorts by.
        conn.execute("SAVEPOINT fairness_candidate")
        claimed = None
        for tier in CLAIM_TIERS:
            claimed, _fleet_full = _claim_tier(conn, None, 0, tier, worker=worker, waited=waited)
            if claimed is not None:
                break
        conn.execute("RELEASE SAVEPOINT fairness_candidate")
        return claimed
    # A JOB REFUSED EVERY FLEET SEAT OF ITS TIER MEANS EVERY JOB LEFT IN THAT TIER WOULD BE: the walk passes over them
    # instead of asking again (`_PENDING_TIERS`' bound). Per tier, so a full set of question seats skips no scan.
    full: set = set()
    for installation, tier in pending_by_tier(conn):
        if tier in full:
            continue
        conn.execute("SAVEPOINT fairness_candidate")
        claimed, refused = _claim_tier(conn, installation, slots, tier, worker=worker, waited=waited)
        conn.execute("RELEASE SAVEPOINT fairness_candidate")
        if claimed is not None:
            return claimed
        if refused:
            full.add(tier)
    return None


def _take_one(conn: Any, keys: "list[int]") -> bool:
    """Lock the first of `keys` no other transaction holds (`pg_try_advisory_xact_lock`, so it ends with the claim's
    transaction); True when one was taken, or when `keys` is empty (nothing to hold)."""
    if not keys:
        return True
    return any(conn.execute("SELECT pg_try_advisory_xact_lock(%(key)s)", {"key": key}).fetchone()[0] for key in keys)


def _claim_tier(conn: Any, installation: "int | None", slots: int, tier: int, *, worker: str,
                waited: "set[str] | None") -> "tuple[Optional[Delivery], bool]":
    """The row `tier` offers `installation` (any installation when None, the unbounded mode), if the tier's seats can be
    won. Review work and the diary hold one of `installation`'s review seats (1..`slots`; none in the unbounded mode); a
    question holds one of the fleet's question seats (`CONSOLE_FLEET_KEYS`) and `installation`'s own (`CONSOLE_SLOT`); a
    security scan holds the fleet's scan seat (`SCAN_FLEET_KEYS`) and nothing of its installation's.
    Answers (the claimed row or None, whether a job of a fleet-seated tier found every seat of its tier held). Runs inside the caller's
    `fairness_candidate` savepoint and rolls back to it when it takes nothing, so no seat outlives the candidate that
    asked for it."""
    if tier in FLEET_KEYS:
        if not _take_one(conn, list(FLEET_KEYS[tier])):
            conn.execute("ROLLBACK TO SAVEPOINT fairness_candidate")
            return None, True
        # A QUESTION ALSO HOLDS ITS INSTALLATION'S OWN SEAT (one question per installation); a scan holds only the fleet's.
        seats = [] if installation is None or tier != TIER_CONSOLE else [_fairness_key(installation, CONSOLE_SLOT)]
    else:
        seats = [] if installation is None else [_fairness_key(installation, slot) for slot in range(1, slots + 1)]
    if _take_one(conn, seats):
        claimed = claim_next(conn, worker=worker, installation=installation, waited=waited, tier=tier)
        if claimed is not None:
            return claimed, False
    # A claimed row stays visibly pending until its review commits. Returning
    # here would hit the same unused slot on every poll and starve later
    # customers. Rolling back this savepoint releases only the unused slot;
    # walking on without that rollback would hold it throughout another
    # customer's review. Successful claims retain their transaction-scoped lock.
    conn.execute("ROLLBACK TO SAVEPOINT fairness_candidate")
    return None, False


def release(conn: Any, delivery_id: str, outcome: Outcome) -> str:
    """End the claim and record how it ended. Returns the state the row now carries.

    COMMITS, unlike `db.migrate`, and the difference is the point rather than an
    inconsistency: `migrate` leaves the transaction to its caller because a caller may
    legitimately want to throw the schema away, while here the transaction is the claim
    and this function's whole job is to end it. Until this commits, the row is still
    locked and still held.

    Returns the new state so the caller can tell a delivery that will be tried again from
    one that has been given up on, without a second round trip to ask.
    """
    if outcome.ok:
        cursor = conn.execute(
            _RELEASE_DONE, {"done": STATE_DONE, "held": STATE_NO_KEY, "delivery_id": delivery_id}
        )
    elif outcome.wait_s is not None:
        cursor = conn.execute(
            _RELEASE_LATER,
            {
                "pending": STATE_PENDING,
                "wait": outcome.wait_s,
                "reason": outcome.error,
                "delivery_id": delivery_id,
            },
        )
    else:
        cursor = conn.execute(
            _RELEASE_FAILED,
            {
                "max_attempts": MAX_ATTEMPTS,
                "failed": STATE_FAILED,
                "pending": STATE_PENDING,
                "error": outcome.error,
                "delivery_id": delivery_id,
            },
        )
    row = cursor.fetchone()
    if row is None:
        # Raised BEFORE the commit, so the caller's transaction unwinds with the claim
        # still held rather than half-written under an id that names nothing.
        raise UnknownDelivery(
            f"no delivery row to release under {delivery_id!r}: the outcome of a review "
            f"that already ran has nowhere to go"
        )
    conn.commit()
    return row[0]


class Requeued(NamedTuple):
    """What `requeue` moved: the delivery's installation, and how many handouts it had made before its tries were reset."""

    installation_id: int
    attempts: int


#: "YENİDEN DENE" AS ONE COMPARE-AND-SET (premium panels S4, Task 6): a delivery the queue gave up on, whose body is still
#: the bytes GitHub sent and which names an installation, goes back to `pending` with its tries at zero and its claim
#: cleared — `last_error`, `body` and `kind` kept, so the row still says why it stopped and what it is.
#:
#: `processed_at` BECOMES THE MOMENT IT CAME BACK, and `received_at` stays when GitHub sent it: "stranded" is counted from
#: the first (`reconcile.DUE_SINCE`, which reads it through `reconcile.IN_QUEUE_SINCE`), so a delivery that arrived
#: hours ago is not stranded the instant an operator puts it back; the second is the record, and the body's retention
#: reads it.
#:
#: 🔴 THE `FOR UPDATE` IS IN THE CTE AND IT IS LOAD-BEARING TWICE. It locks only a row it reads `failed` — a state no
#: worker holds, because a live claim reads `pending` to every other connection — so a stale tab pressing the button on a
#: row a worker has just taken answers "nothing moved" at once instead of queueing behind a review the panel would wait
#: minutes for (its connections carry no statement ceiling). And two operators pressing at once are put one behind the
#: other: the second waits for the first's short transaction and, under READ COMMITTED, reads the row it left again —
#: `pending` now — and moves nothing. Without the lock the CTE would read its snapshot unlocked, the UPDATE would re-check
#: only its join, and the second press would move the row a second time.
#:
#: A FORGOTTEN BODY IS REFUSED BECAUSE `claim_next` READS EVERY `pending` BODY AS WHOLE: `failed` is a state
#: `records.forget_old_bodies` may replace the bytes of (`FORGETTABLE_STATES`), and a skeleton handed to a worker would be
#: reviewed as a pull request it no longer describes. A row with no installation could never be claimed fairly
#: (`_PENDING_TIERS`) and has nobody to write the audit row to.
#:
#: THE OLD TRIES ARE READ IN THE SAME STATEMENT THAT RESETS THEM (`RETURNING old.attempts`), so the audit row says what
#: was there and not what a second read found.
#:
#: A KIND IN `states.NOT_REQUEUED_KINDS` IS REFUSED (a repo-diary backfill chunk): it would settle `done` without
#: running, and its run is put back another way (that constant says which). A NULL kind is a review's and moves.
_REQUEUE = """
WITH old AS (
    SELECT delivery_id, attempts, installation_id
      FROM webhook_deliveries
     WHERE delivery_id = %(delivery_id)s
       AND state = %(failed)s
       AND body_forgotten_at IS NULL
       AND installation_id IS NOT NULL
       AND (kind IS NULL OR kind <> ALL(%(refused)s::text[]))
       FOR UPDATE
)
UPDATE webhook_deliveries AS d
   SET state = %(pending)s, attempts = 0, claimed_at = NULL, claimed_by = NULL, processed_at = now()
  FROM old
 WHERE d.delivery_id = old.delivery_id
RETURNING old.installation_id, old.attempts
"""


def requeue(conn: Any, delivery_id: str) -> Optional[Requeued]:
    """Put a delivery the queue gave up on back in it, or `None` when nothing moved (`_REQUEUE` says which row moves).

    DOES NOT COMMIT: the audit row the caller writes joins this transaction, so a requeue nobody recorded and a record of
    a requeue that did not happen are both impossible. `requeue_outcome` says why a `None` was one.

    WHAT THE RESET RE-ARMS IS THE ENGINE. With its tries at zero the delivery's next handouts are its first and second, so
    the handler's paid guard lets them run the engine again, as a fresh mention would. Nothing is charged (cleanup 8d of the
    own-key program), and a review charged before then keeps that charge when it is settled again (`records.settle_price`)."""
    row = conn.execute(_REQUEUE, {"delivery_id": delivery_id, "failed": STATE_FAILED,
                                  "pending": STATE_PENDING, "refused": list(NOT_REQUEUED_KINDS)}).fetchone()
    return None if row is None else Requeued(int(row[0]), int(row[1]))


def requeue_outcome(conn: Any, delivery_id: str) -> str:
    """Why `requeue` moved nothing: `"missing"` — no row answers to the id; `"queued"` — the delivery is already work
    (`reconcile.UNFINISHED_STATES`: received, waiting, or in a worker's hands); `"refused"` — any other state, a body that
    was forgotten, a delivery that names no installation, or a kind the queue does not put back
    (`states.NOT_REQUEUED_KINDS`). One read, no lock."""
    row = conn.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s", (delivery_id,)).fetchone()
    if row is None:
        return "missing"
    return "queued" if row[0] in UNFINISHED_STATES else "refused"
