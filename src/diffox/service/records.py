"""Filling in a `reviews` row once the review has actually run.

WHAT THE FRONT DOOR LEAVES BEHIND. `webhook.handle` inserts the row before anything has
been reviewed — `review_id`, the four identity columns and `funnel = {"queued": true}` —
because §5.4's `UNIQUE (installation_id, repo, pr, head_sha)` is what makes a second
delivery for the same commit a duplicate rather than a second review. Everything the run
itself measures is NULL until it has run: `usage`, `partial`, `lens_failures`, `dollars`,
`seconds`.

🔴 NULL HERE MEANS "HAS NOT RUN", AND THAT IS THE WHOLE POINT OF THE COLUMNS BEING
NULLABLE. A row whose `dollars` is `0` says the review cost nothing; a row whose `dollars`
is NULL says nobody has asked yet. Writing `0` for an artifact that did not report is the
substitution CLAUDE.md names — "an absent key read as a value once printed 100% saving
next to 58 minutes of work" — so every field here is read with `in` and left absent
otherwise.

WHY IT READS THE ARTIFACT AND NOT THE EXIT CODE. `usage.json` is what the engine wrote
about its own run; an exit code is what a shell saw. `lens_failures` is a LIST there, so
its length is a real measurement including a real zero — a clean review did measure that
no lens died, unlike a review nobody asked about.
"""
from __future__ import annotations

import datetime
import decimal
import hashlib
import re
import sys
import dataclasses
from dataclasses import dataclass

from diffox import pricing
from diffox.service import release_round
from diffox.service.bill import Bill
from diffox.govern.canonical import canonical_json
from diffox.service.identity import ReviewTarget, diary_start_id, follow_up_id, hand_on_id
# The two delivery states this module moves between. Imported rather than retyped:
# `states.py` is what the queue, the reconciler and the front door all read.
from diffox.service.queue import PULL_REQUEST_LOCK, cap_key, pull_request_key
from diffox.service.vault import PROVIDERS as _KEY_PROVIDERS
from diffox.service.states import (DIARY_KINDS, IS_DIARY, KIND_DIARY_START, STATE_BOT_LOOP, STATE_CAPPED,
                                   STATE_CLAIMED, STATE_DONE, STATE_DUPLICATE,
                                   STATE_FAILED, STATE_FORGED, STATE_INSTALLATION_RECORDED,
                                   STATE_MERGE_RECORDED, STATE_NO_KEY, STATE_NO_TRIGGER, STATE_NOT_ALLOWED,
                                   STATE_OUTSIDER, STATE_PENDING, STATE_UNKNOWN_INSTALLATION)

import json
import time
from typing import Any, Iterable, NamedTuple, Optional, Sequence
from diffox.comment import i18n as _i18n
from diffox.comment.badges import BLOCKING, SEVERITY_WORDS, stored_severities
from diffox.models import reader_lens



#: How many rows one scan of each kind asks about. THE DEFAULTS BELOW ARE THESE NAMES and
#: never a repeated literal: `thumbs` imports them, and a hand-typed copy in a signature
#: is what let `findings_awaiting_reaction` default to 200 while the scan's own constant
#: said 300 — the number derived from a measurement in one file, a stale copy in the
#: other, and a caller that omitted `limit` draining at two thirds of the designed rate
#: with nothing saying so.
#:
#: 50 REVIEWS AN HOUR is a policy and not a measurement: fifty requests against an
#: installation token's 5,000/hour is noise, and a backlog larger than the slice drains
#: over the following hours rather than in one burst that competes with the reviews.
REVIEW_SLICE = 50

#: 300 FINDINGS, DERIVED FROM THE ABOVE so the two halves drain at the same REVIEW rate:
#: a review carries a measured mean of 6.61 published findings (912 reviews in this
#: machine's run artifacts, median 5, p90 14), so 50 reviews' worth is about 330, rounded
#: down. 6% of the hourly budget, and the two scans together stay under a tenth.
FINDING_SLICE = 300

class ReviewRowMissing(LookupError):
    """The update matched no row.

    RAISED RATHER THAN RETURNED AS `False`, because the two outcomes a caller could
    otherwise confuse — "the review completed and its row is written" and "the review
    completed and we updated nobody" — look identical from a return value nobody
    inspects. A `reviews` row is inserted by the front door before the delivery is even
    claimed, so its absence means the identity drifted between the two halves, which is
    exactly the relationship defect this repository keeps paying for.
    """


def completion(usage: dict) -> dict[str, Any]:
    """The measured fields a finished review contributes, from its own artifact.

    Every key is read with `in`. A field the artifact did not report comes back absent
    from this dict, and `complete` then leaves that column alone — an unmeasured column
    keeps saying "has not run" rather than starting to say "measured zero".
    """
    out: dict[str, Any] = {}
    if "funnel" in usage:
        out["funnel"] = usage["funnel"]
    if "dollars" in usage:
        out["dollars"] = usage["dollars"]
    if "seconds" in usage:
        out["seconds"] = usage["seconds"]
    if "lens_failures" in usage:
        failures = usage["lens_failures"]
        # A LIST, so its length is a measurement and `0` here is a real zero: the engine
        # ran every lens and none died. That is a different fact from the column being
        # NULL, which means the review has not run at all.
        if isinstance(failures, list):
            out["lens_failures"] = len(failures)
    # `partial` IS ABOUT THE REVIEW AND `lens_failures` IS ABOUT THE LENSES, and they
    # were one expression until VERIFY's losses moved into their own key on 2026-09-07.
    # A corridor provider error used to arrive inside `lens_failures`, so this line kept
    # `partial` true for it by accident; once the engine stopped miscounting a dead K1
    # CALL as a dead lens, reading only that list would have written `partial=False`
    # about a review the engine itself calls INCOMPLETE. Either list makes it partial.
    # `in` rather than `.get(...)`: an artifact written by an engine that predates the
    # second key leaves the column exactly as `lens_failures` alone decided.
    # Only LISTS are measurements, the same rule the count above follows: a key holding
    # something else was not measured and must not decide a column.
    measured = [usage[key] for key in ("lens_failures", "corridor_failures")
                if key in usage and isinstance(usage[key], list)]
    if measured:
        out["partial"] = any(bool(lost) for lost in measured)
    # THE TIER AND THE SCORE THE ENGINE RAN AT (`calibrate/sensitivity.py`, the lens engine's, until 2026-11-24; a look
    # review records neither), from its own funnel, for the `reviews` columns the gate's preview filters by. ONLY A VALUE IS COPIED: an engine that predates the keys, and a review
    # that ran no selector (both `None`), leave the columns NULL — "not recorded", never High.
    funnel = usage["funnel"] if "funnel" in usage and isinstance(usage["funnel"], dict) else {}
    for key in ("sensitivity", "selector"):
        if key in funnel and funnel[key] is not None:
            out[key] = funnel[key]
    # The whole artifact, kept alongside the columns derived from it. A column can be
    # queried and a blob can be re-read when a question nobody anticipated comes up —
    # run artifacts are not in git and a hosted review has no other copy of this.
    out["usage"] = usage
    return out


def remember_review(conn: Any, key: _ReviewKey) -> str:
    """Make sure a `reviews` row exists for this head, and answer its id.

    🔴 A MENTION HAS NO ROW TO COMPLETE, AND CANNOT HAVE HAD ONE. The front door writes
    the row when it queues a `pull_request`, because that payload names a head SHA. An
    `issue_comment` does not — §5.4's "ask for a review by hand" carries a pull request
    number and nothing else — so the head is not known until the worker resolves it, which
    is the first moment this row CAN be written.

    Until it was, every mention ran a full review, paid for it, and then raised
    `ReviewRowMissing` completing a row nobody had created — and the delivery went back to
    `pending` and paid again. Measured in production on 2026-08-26: five attempts on one
    mention, the same shape as the two-review-ids defect and one path over.

    `ON CONFLICT DO NOTHING`, so a head the front door already filed keeps its row and the
    `reviews_one_per_head_sha` UNIQUE stays the one authority on "has this been reviewed".
    DOES NOT COMMIT, for `complete`'s reason.
    """
    file_review(conn, key)
    return review_id_for_delivery(key)


def file_review(conn: Any, key: _ReviewKey) -> bool:
    """File a `reviews` row for this head, and answer whether THIS call filed it.

    The question `remember_review` does not need and a moved head's ending does: a follow-up
    may only be queued for a head no delivery has filed, because a routed `synchronize` files
    its head at the front door and a second review of it is what `reviews_one_per_head_sha`
    exists to refuse. The INSERT's own row count is the check, with no SELECT beside it to
    race. DOES NOT COMMIT, for `complete`'s reason.
    """
    review_id, queued = review_id_for_delivery(key), json.dumps({"queued": True})
    if key.upgrade is None:
        # THE STATEMENT IT ALWAYS WAS, and it names no `upgrade`: the wheel is installed before the
        # migration runs (`db.main`), and in the window where that migration has failed the column
        # does not exist — which must cost the command below and nothing else.
        cursor = conn.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (review_id, key.installation_id, key.repo, key.pr, key.head_sha, queued),
        )
    else:
        cursor = conn.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, upgrade) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (review_id, key.installation_id, key.repo, key.pr, key.head_sha, queued, key.upgrade),
        )
    return cursor.rowcount == 1


def already_paid_for(conn: Any, review_id: str) -> bool:
    """Has a review under this id already run and recorded what it cost.

    🔴 THE MONEY QUESTION, AND IT IS ASKED BEFORE THE ENGINE IS SPAWNED. `dollars` is NULL
    until a review completes, so a non-NULL value is the one fact that says the model has
    already been paid for on this head. What it does NOT say is that the comment was
    posted: the failure this exists for is a delivery that finished its review and then
    fell over publishing, went back to `pending`, and ran the whole review again.
    """
    # 🔴 `completed`, NOT `dollars`. `unmeasured()` gives `complete()` no `dollars` key at
    # all, so a review that RAN and whose usage could not be read leaves the column NULL —
    # and this guard then said "never ran" about a review the model was already paid for,
    # which is the exact re-payment it exists to stop. Ran and priced are two facts.
    # 🔴 OR AN ENGINE RUN, AND THAT IS THE CASE THIS GUARD COULD NOT SEE. `_run` catches
    # only `FileNotFoundError`, so a `TimeoutExpired` from the 900-second child reaches
    # `worker.run_once`, which releases the delivery back to `pending` — and a timed-out
    # review never sets `completed`. The guard therefore answered "never ran" about a
    # review the model had already been paid for, and all five `MAX_ATTEMPTS` ran the
    # whole engine again: five clones, five paid runs, up to 75 minutes on a worker that
    # claims one delivery at a time. Our money, and every other tenant's turn.
    #
    # `engine_runs` ALREADY RECORDS EXACTLY THIS. `record_engine_run` writes its row
    # BEFORE the engine is spawned and its own comment calls that "the whole fence".
    # Completed says a review FINISHED; an engine run says the money LEFT. Two facts, the
    # same way ran and priced were two when this guard moved off `dollars`.
    #
    # THE CONTROL SURVIVES: a delivery failing before the engine — a clone that will not
    # clone, a base that cannot be resolved — records no run and is still retried.
    row = conn.execute(
        "SELECT r.completed OR EXISTS ("
        "         SELECT 1 FROM engine_runs e WHERE e.review_id = r.review_id) "
        "FROM reviews r WHERE r.review_id = %s", (review_id,)
    ).fetchone()
    # 🔴 `is True`, NOT `is not None`. The old expression was written for a NULLABLE
    # PRICE, where "absent" was the whole question; against a `boolean NOT NULL` column
    # `False is not None` is TRUE, so the guard fired on every row and refused every
    # retry. Caught by `test_the_guard_does_NOT_fire_on_a_row_that_never_completed`
    # within one run of changing the column underneath it — which is what that control
    # is for.
    return row is not None and row[0] is True


def unmeasured() -> dict[str, Any]:
    """What to write when the review RAN and its `usage.json` could not be read.

    🔴 `dollars` STAYS NULL BECAUSE NOBODY MEASURED IT, AND THE FUNNEL SAYS SO. The column
    means "has not run" when it is NULL — that is the schema's own comment — so a review
    that ran, published, and lost its artifact would otherwise be filed as one that never
    happened. It cannot be given a number: inventing a `0` is the substitution CLAUDE.md
    names, and the money was real.

    What CAN be recorded is that it ran and that the measurement is missing. `funnel` is
    `NOT NULL` jsonb and already carries `{"queued": true}` from the insert, so this is
    where the fact fits without a schema change.
    """
    return {"funnel": {"ran": True, "usage_unreadable": True}, "partial": True}


def installation_lang(conn: Any, installation_id: int) -> Optional[str]:
    """The language THIS installation chose, or None.

    NULL MEANS "HAS NOT CHOSEN", NOT "CHOSE THE DEFAULT", and `schema.sql` says so beside
    the column: a `lang` defaulted to anything would make "this customer picked English"
    and "nobody ever asked" the same row. The caller resolves None against
    `Settings.default_lang`; the column resolves nothing on its own.

    An installation with no row answers None — the same answer as one that has not chosen,
    and deliberately: both mean "fall back", and inventing a distinction the caller cannot
    act on would be a record of the wrong thing.

    RENAMED, NOT NARROWED IN PLACE (2026-09-21). This was `installation_preferences` and
    answered `(lang, summary_mode)`; the summary mode had no reader in the wheel and left. Returning a
    bare string under the old name would have let a caller still written as
    `lang, mode = installation_preferences(...)` unpack `"tr"` into `"t"` and `"r"` without
    a word — a rename makes that caller an `AttributeError` instead.
    """
    found = conn.execute(
        "SELECT lang FROM installations WHERE installation_id = %s",
        (installation_id,),
    ).fetchone()
    return None if found is None else found[0]


def default_product(conn: Any, installation_id: int) -> Optional[str]:
    """The product this installation chose for its reviews, or `None` for the box's own — and for no
    row, which means the same thing. Read as stored: the column's CHECK keeps anything but a known
    product out, and `products.choose` refuses one that got in anyway.

    THE INSTALLATION'S ALONE. A review reads this column through `preferences.resolve`, beside the
    repository's own setting that can override it, in the one statement that reads all of them."""
    found = conn.execute("SELECT default_product FROM installations WHERE installation_id = %s",
                         (installation_id,)).fetchone()
    return None if found is None else found[0]


def change_notes(conn: Any, installation_id: int) -> bool:
    """Whether this installation's reviews carry the change overview — the change line and the touch picture.

    `False` ONLY WHEN THE COLUMN IS `false`: NULL is on (the console stores On as NULL, `update_installation_settings`),
    and no row is on too, which means the same thing to the one caller (`handler._change_notes`) — an installation
    that has not chosen gets the default, and the default is on. A failure RAISES; the caller reads it under a
    savepoint and decides what an unreadable switch means."""
    found = conn.execute("SELECT change_notes FROM installations WHERE installation_id = %s",
                         (installation_id,)).fetchone()
    return found is None or found[0] is not False


@dataclass(frozen=True)
class Caps:
    """The ceilings that apply to ONE installation, and where each number came from.

    `daily` is always a number: the installation's own if it set one, otherwise the
    deployment's. `weekly` may be None, and None is NOT "zero a week" — it is "no weekly
    ceiling", which is what every installation has until somebody sets one.

    🔴 THERE IS NO DEPLOYMENT-WIDE WEEKLY DEFAULT, ON PURPOSE. Inventing one would put a
    ceiling on every existing installation the day this shipped, silently, without an
    operator choosing it — and a limit nobody set is indistinguishable from a limit that
    stopped working. Weekly is opt-in per installation; daily keeps the deployment
    default it has always had.

    `daily_is_chosen` exists so the record can say WHICH: "50 because this installation
    is on 50" and "50 because nobody chose and the deployment says 50" are two different
    facts, and a panel that prints one number for both is the record CLAUDE.md refuses.
    """

    daily: int
    weekly: "int | None"
    daily_is_chosen: bool


def caps_for(conn: Any, installation_id: int, *, deployment_daily: int) -> Caps:
    """This installation's ceilings, resolved against the deployment default.

    ONE DERIVATION FOR BOTH GATES. The daily cap is asked at two places — the front door
    counts work ACCEPTED, the worker counts work SPENT — and CLAUDE.md's rule is that a
    gate and the value it selects must search the same set, with the duplication itself
    named as the defect where the same derivation is written by hand more than once. So
    the resolution of NULL-against-default happens here and nowhere else.

    `deployment_daily` is passed rather than imported so this module keeps knowing
    nothing about `Settings` — the caller already holds it, and a second import direction
    between these two files would be the only thing standing between them and a cycle.

    An installation with no row falls back entirely, the same answer
    `installation_lang` gives for the same reason: both mean "fall back", and a
    distinction the caller cannot act on is a record of the wrong thing.
    """
    found = conn.execute(
        "SELECT daily_review_cap, weekly_review_cap FROM installations "
        "WHERE installation_id = %s",
        (installation_id,),
    ).fetchone()
    own_daily, weekly = (None, None) if found is None else (found[0], found[1])
    return Caps(daily=deployment_daily if own_daily is None else own_daily,
                weekly=weekly, daily_is_chosen=own_daily is not None)


#: THE DAY AND THE WEEK EVERY "TODAY" IN THE PRODUCT COUNTS FROM, AS SQL (premium panels S4, final review M5): the UTC calendar day
#: and week, whatever zone the database SESSION is in. `date_trunc('day', now())` is the SESSION'S day, and the service sets no
#: zone, so Müşteriler's head line, Ayarlar' "accepted today" and the two caps' counters meant "today" by the cluster's setting
#: while Teslimatlar and the head line's own docstring meant UTC. The service keeps no reader's timezone (`fmt.utc_day`), so the
#: day is UTC's, and the figures a page prints beside a ceiling are counted over the same instants the ceiling refuses by.
#: `AT TIME ZONE 'UTC'` twice: `now()` as the UTC wall clock, truncated, and back to the instant that wall time is in UTC.
UTC_DAY_START = "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
UTC_WEEK_START = "date_trunc('week', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


def runs_in_window(conn: Any, installation_id: int) -> "tuple[int, int]":
    """`(today, this week)` engine invocations for this installation.

    THE OTHER HALF OF THE CEILING. `webhook`'s gate counts `reviews` rows before the queue
    — work ACCEPTED — which is the burst guard and cannot be replaced by this one: sixty
    pushes in a minute have cost nothing at the moment they are asked about. What that
    gate cannot see is a second `@diffox-ai` mention on a head already reviewed: the row is
    written `ON CONFLICT DO NOTHING` and keyed on the head, so it creates nothing and
    passes untouched however many times it is sent.

    This one is asked immediately before the engine is invoked, where the money leaves —
    which is ALSO why the weekly ceiling is enforced only here and not at the front door.
    A week is a spend window, not a burst window, and the front door's counter has a
    known hole (a mention is checked against a counter it never increments, `webhook.py`
    §6). Inheriting that hole for a second ceiling would be adding a gate that cannot do
    its job, so the asymmetry is deliberate and this sentence is where it is written down.

    ONE ROUND TRIP FOR BOTH, which is why this replaced `runs_today` rather than gaining
    a sibling beside it. Two functions would be two `WHERE installation_id = %s` scans
    answering one question at one call site, and — the part that actually costs — two
    places for the window definition to drift: `date_trunc('week', ...)` written twice is
    written differently once.

    THE WEEK IS POSTGRES'S, WHICH STARTS ON MONDAY, AND IS UTC'S (`UTC_WEEK_START`). Not a rolling seven days: a rolling
    window means a customer's ceiling moves under them through the day and "how much is
    left this week" has no answer they can check. `UTC_DAY_START` and `UTC_WEEK_START` are one
    family, so the two windows cannot disagree about which clock they are on — nor with the
    front door's count (`webhook`) or the figures the operator's pages print beside them.
    """
    return conn.execute(
        f"SELECT count(*) FILTER (WHERE at >= {UTC_DAY_START}), "
        f"       count(*) FILTER (WHERE at >= {UTC_WEEK_START}) "
        "FROM engine_runs e WHERE e.installation_id = %(iid)s OR e.installation_id IN ("
        " SELECT i.installation_id FROM installations i JOIN installations me "
        " ON i.account_id = me.account_id WHERE me.installation_id = %(iid)s)",
        {"iid": installation_id},
    ).fetchone()


def refusing_window(caps: Caps, today: int,
                    this_week: int) -> "tuple[str, int, str] | None":
    """Which ceiling refuses one more run, or `None` when neither does.

    ONE COMPARISON FOR THE GATE AND FOR THE RESERVATION. `_refuse_if_capped` needs to know
    WHICH window refused so the record can name it; `reserve_engine_run` needs to know
    WHETHER one did. Writing the comparison at both call sites is the duplication
    CLAUDE.md names as the defect, and these two copies would drift in the direction that
    costs the most, because one of them decides whether money leaves.

    🔴 THE WEEK IS ASKED FIRST, AND THE ORDER IS THE MESSAGE. When both ceilings are spent,
    "the day's cap is spent" is TRUE and it instructs the customer to come back tomorrow —
    where the same refusal is waiting, because the week is what actually stopped them. A
    record that is accurate and points the reader at the wrong action is the class this
    repository treats as a wrong record.
    """
    if caps.weekly is not None and this_week >= caps.weekly:
        return "week", caps.weekly, "d.capped_week"
    if today >= caps.daily:
        return "day", caps.daily, "d.capped"
    return None


@dataclass(frozen=True)
class Reservation:
    """What one attempt to take a slot under the ceiling saw, and whether it took one."""

    today: int
    this_week: int
    refused_by: "tuple[str, int, str] | None"

    @property
    def taken(self) -> bool:
        """DERIVED AND NOT STORED: `refused_by` already answers this, and a second field
        is a second thing that can disagree with the first about whether money left."""
        return self.refused_by is None


#: How long a reservation waits for another worker's spend decision before giving up.
#: `db.connect` passes no `options`, so a session opens on Postgres's own
#: `statement_timeout = 0` — no bound at all — and the lock below BLOCKS. Without this a
#: worker stalled inside its two-statement reservation would hold every other worker on
#: the same installation indefinitely, and nothing in the record would say why.
RESERVE_LOCK_TIMEOUT_MS = 5000


def reserve_engine_run(conn: Any, *, review_id: str, installation_id: int,
                       caps: Caps, delivery_id: "str | None" = None) -> Reservation:
    """Take a slot under the ceiling, on a connection of the caller's OWN.

    🔴 THE CONNECTION IS THE FIX. `record_engine_run` alone wrote its row on the CLAIM's
    connection, and a claim is one transaction held open for the length of the review — 17
    minutes on the shipped model. The row saying the money was spent was therefore
    invisible to every other worker until the review ENDED, so the ceiling each one read
    counted only runs that had already FINISHED. Measured on a real database: a ceiling of
    3, one run in flight, admitted a fourth. The overshoot is bounded by the fleet size,
    which is why it arrived the day the fleet stopped being one worker.

    SO THE CALLER OPENS A SECOND CONNECTION AND COMMITS IT. It cannot commit the claim's:
    that commit ends the claim and hands the delivery back — the reason
    `record_engine_run` says it does not commit.

    THE LOCK IS WHY COUNT-AND-INSERT IS ONE DECISION. `READ COMMITTED` lets two
    transactions read the same count and both insert. The lock is transaction scoped, so
    the commit that publishes the row releases it and so does the rollback of a worker
    that died: there is no unlock to forget and none to hand back.

    IT IS HELD FOR TWO STATEMENTS AND NOT FOR THE REVIEW, which is the whole difference
    between this and giving each installation one seat. `queue`'s fairness lock bounds
    CONCURRENCY; this one bounds a DECISION. Holding it for the review would silently
    restore the ceiling of one that `slots=0` exists to remove.
    """
    # 🔴 AN AUTOCOMMIT CONNECTION WOULD FAIL AT THIS SILENTLY, IN BOTH HALVES: `SET LOCAL`
    # outside a transaction block is a WARNING and not an error, and
    # `pg_advisory_xact_lock` is released the instant its own statement commits — so the
    # count would be read with no lock held and the reservation would be neither bounded
    # nor atomic, while returning a perfectly well-formed answer. Read as an attribute and
    # not through `getattr(..., False)`: a driver that renamed it must raise here rather
    # than quietly report that every connection is fine.
    if conn.autocommit:
        raise ValueError(
            "reserve_engine_run needs a transaction of its own; it was handed an "
            "autocommit connection, on which neither the lock nor the timeout binds"
        )
    # `SET LOCAL` TAKES NO PARAMETERS — the string IS the statement, so the value is cast
    # through `int` here rather than passed, which is the same argument `_scratch_database`
    # makes about `CREATE DATABASE`.
    conn.execute(f"SET LOCAL lock_timeout = {int(RESERVE_LOCK_TIMEOUT_MS)}")
    account = _account_id(conn, installation_id)
    if account is None:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (cap_key(installation_id),))
    else:
        conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))",
                     (0x43415053, str(account)))
    today, this_week = runs_in_window(conn, installation_id)
    refused_by = refusing_window(caps, today, this_week)
    if refused_by is None:
        # THE DELIVERY TRAVELS WITH THE ROW, because this is the row that says the money
        # left and a refund has to know whose money it was. Passed through rather than
        # resolved here: the caller holds the delivery and a second derivation of it is
        # the duplication CLAUDE.md names.
        record_engine_run(conn, review_id, installation_id, delivery_id)
    return Reservation(today=today, this_week=this_week, refused_by=refused_by)


def record_engine_run(conn: Any, review_id: str, installation_id: int,
                      delivery_id: "str | None" = None) -> None:
    """One row per ENGINE INVOCATION, which is the moment the money is spent.

    🔴 THE DAILY CAP COUNTED `reviews` ROWS, AND A RE-REVIEW CREATES NONE. That row is
    written `ON CONFLICT DO NOTHING` and is keyed on the head, so a second `@diffox-ai`
    mention on a head already reviewed pays the model in full while the counter stays
    where it was. Anyone able to comment on an allowlisted repository could spend without
    limit — the one fence the invited beta needs before it reaches a stranger's repo.

    CALLED BEFORE THE ENGINE RUNS, never after. A run that crashes has still been paid
    for, and `worker._once` settles a failed delivery rather than rolling it back
    (`queue.release` commits), so a row written before the failure survives it. Counting
    afterwards would miss exactly the runs that cost money and produced nothing.

    `delivery_id` IS WHO SPENT IT, and it is what makes a REFUND answerable. This row is
    the money fence, so it is also the only place that can say which delivery the money
    left for: `review_id` is head-scoped and every delivery on the head shares it.
    `delivery_already_paid` is the reader.

    DEFAULTS TO `None`, WHICH RECORDS "NOBODY KNOWS" AND NOT "NOBODY". A caller with no
    delivery in hand writes a run that can be COUNTED against the cap and cannot be
    ATTRIBUTED to a refund — the same state every row written before the column is in,
    and the schema's own argument beside it. The one caller that spends real money
    (`handler._refuse_if_capped`) always names it, and the tests that reach the arm from
    both sides are what hold that.

    DOES NOT COMMIT, for `complete`'s reason: the caller is a worker holding a claim.
    """
    conn.execute(
        "INSERT INTO engine_runs (review_id, installation_id, delivery_id) "
        "VALUES (%s, %s, %s)",
        (review_id, installation_id, delivery_id),
    )


def delivery_already_paid(conn: Any, review_id: str, delivery_id: str) -> bool:
    """Has THIS DELIVERY already spawned an engine run under this review id.

    🔴 THE QUESTION A REFUND HAS TO ASK, AND `already_paid_for` CANNOT ANSWER IT. That
    guard reads the HEAD — `remember_review` upserts, so one `review_id` covers every
    delivery the head ever had — which is right for what it does (stop a finished review
    being paid for twice) and wrong for a refund, because a payment it finds may belong to
    a DIFFERENT delivery. Measured: `refund $0.49` against a review that had already
    posted its comment. The two questions are not one, so they are not one function; this
    is the narrower one and `already_paid_for` keeps its own job.

    🔴 A NULL `delivery_id` IS UNATTRIBUTABLE AND ANSWERS `False`, WHICH IS A CHOICE AND
    NOT A SIDE EFFECT OF SQL. Every row written before the column exists carries NULL, and
    nothing on disk says which delivery invoked those runs. Reading NULL as "might be
    mine" would refund exactly the payments this function exists to protect, so it is
    spelled out in the predicate rather than left to `= NULL` being NULL — a later reader
    changing the comparison must have to delete a clause to break it.

    🔴 AN ABSENT ARGUMENT IS NOT A LEGACY ROW, AND ANSWERING `False` TO IT WOULD TURN THE
    WHOLE REFUND OFF IN SILENCE. A NULL in the COLUMN is a fact about a row nobody can
    attribute; a missing or empty id from the CALLER is a caller that is wrong, and there
    is no delivery it could be describing — `webhook_deliveries.delivery_id` is a
    `text PRIMARY KEY`, so an empty one does not exist. Reading the two alike would end a
    charged delivery `done` with the money gone, no exception and no journal line,
    indistinguishable from a delivery that never spent: the absent-key-as-value defect at
    the gate that hands money back. So it raises, which is CLAUDE.md's rule that an
    absorbed error must reach the caller.
    """
    if not delivery_id:
        raise ValueError(
            "delivery_already_paid needs the delivery asking the question; it was given "
            f"{delivery_id!r}, and answering 'not paid' to that would silently refuse "
            "every refund this gate exists to make"
        )
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM engine_runs "
        "WHERE review_id = %s AND delivery_id IS NOT NULL AND delivery_id = %s)",
        (review_id, delivery_id),
    ).fetchone()
    # `is True` for `already_paid_for`'s reason: the column is a `boolean NOT NULL`, so
    # `is not None` would answer yes to a `False`.
    return row is not None and row[0] is True


#: Every way a review can end BEFORE the engine is spawned. An ending added without a name
#: here would put the row back in the state this vocabulary exists to leave — the record
#: that cannot say whether the stage ran.
#:
#: ⚠️ THE COUNT USED TO BE IN THIS SENTENCE ("there are exactly three") AND IT WENT WRONG
#: THE SAME DAY, when the balance's ending made it four. `CLAIM.md`'s rule about not hard-coding
#: a derivable number applies to prose as much as to an assertion, and
#: `test_a_row_says_why_it_stopped.py` is where the set is actually checked
#: against the early returns.
#: `empty` — `prepare` found no changes between the base and the head (an empty commit
#: pushed to re-run a check; an absorb whose tree already matched). Nothing ran and
#: nothing was wrong, and until 2026-09-02 that ending was recorded as `failed` with five
#: attempts behind it.
#: `moved` — the head the delivery names is in no clone: it was force-pushed away between
#: the webhook and the claim, and `fetch_head_command`'s `+refs/pull/N/head` follows the
#: branch to the CURRENT head. Nothing ran and nothing was wrong, and that ending was
#: recorded as `failed` with five clones behind it — the same shape as `empty`, on the
#: head side rather than the base side. AND A PUSH A NEWER ONE STOOD IN FOR
#: (`handler._superseded`, 2026-10-14): GitHub named another head before the review
#: started and a newer push of the pull request was waiting to review it. The same fact
#: about the head, so the same word — and the panel's "newer commit arrived" — with
#: `overtaken_by` beside it, which is what tells it from a force-push in the record.
#: `not_allowed` — the installation is not on the allowlist any more. It is the front
#: door's word for the same answer (`states.STATE_NOT_ALLOWED`) because it is the same
#: decision, arriving later: the delivery passed the allowlist while the account was
#: `allowed` and the operator blocked it before a worker got to it. Its own name and not
#: `capped`, the customer's ceiling, which would send an operator to change a number that is
#: not what stopped this.
#: `timed_out` — a clone or fetch that hit `engine.TIMEOUT_S` before anything was paid
#: for — ended, not retried, because the same repository will hit it again.
#: `already_reviewed` — a release that brings one pull request, reviewed at its final head,
#: and nothing else (`release_round.SKIP`): its code is the code that review read, so it is
#: not reviewed again and nothing is charged; a short page in the pull request's summary says
#: so (`handler._release_seen`). Nothing ran and nothing was wrong, as with `empty`.
#: `key_refused` and `key_no_credit` (2026-11-25, step 4 of the own-key program) — a review on the account's own
#: Anthropic key that Anthropic answered with a refusal of the key itself (401/403) or with its organisation out of credit
#: (a billing error, a spent balance or a spend limit; `llm.client.key_refusal`). No model answered, nobody is charged,
#: and the pull request is told what to do (`handler._key_refused`); ended, not retried, because the same key would be
#: refused again. Never the operator's key in its place.
#: `no_key` (2026-11-27, step 6 of the own-key program) — every account's work runs on its own Anthropic key and this
#: account stores none (`held_back`), found by the worker: a key removed between the front door, which holds such a pull
#: request itself (`states.STATE_NO_KEY`), and the run. Nothing ran, nothing is charged, and the
#: pull request is told to add the key (`handler._refuse_if_capped`'s key arm). Its own word and not the balance's, because
#: the key is not money and the reader is told something else.
#: `out_of_money` IS NOT HERE ANY MORE (cleanup 8b of the own-key program): the balance's ending, which nothing writes since
#: no work waits on a balance (cleanup 8a). Rows settled with it before keep the word, and a reader says them as it says any
#: ending it has no word for.
SETTLEMENTS = ("paused", "capped", "already_paid", "empty", "moved",
               "not_allowed", "timed_out", "already_reviewed", "key_refused", "key_no_credit", "no_key")


def settle(conn: Any, review_id: str, reason: str, *,
           overtaken_by: Optional[str] = None) -> None:
    """Record WHY a review ended without the engine ever running.

    🔴 THE PANEL FOUND THIS ON ITS FIRST DAY. Measured in production 2026-08-30: 6.7% of
    review rows sit permanently at `funnel = {"queued": true}`, `completed = false`
    — byte-identical, forever — and a surface that reads the record renders all of them as
    `running`. Three different things hide in there: a review in flight, a review the
    auto-pause deliberately declined, and a review that died before it started.
    `engine_runs` is ZERO for every one of them, so each is an early exit; the row simply
    could not say so.

    `handler` says the right thing twice and does not do it. Both early returns carry
    *"NOT A FAILURE, and it must not read as one … a customer who cannot tell 'paused'
    from 'broken' is the distinction this service refuses to collapse"* — true of the
    SURFACE, where a commit status says why, and false of the ROW.

    NOT `completed`. `complete` stamps that flag itself, on the argument that calling it
    IS the review having run; a paused review did not run and must not claim to have. So
    the settlement goes into `funnel`, BESIDE the `queued` the front door wrote rather
    than over it — that key is the record of having been accepted at all.

    REFUSED RATHER THAN DROPPED, for `complete`'s reason: this value is read back by a
    surface that renders it, and a free-text reason would be a fourth state nobody wrote
    a branch for.

    `overtaken_by` IS `record_abandoned`'s KEY, for `moved` alone: the head GitHub named
    instead, when the ending knows it. Refused beside any other reason, for the reason
    above.

    DOES NOT COMMIT, also for `complete`'s reason — the caller is a worker holding a claim.
    """
    if reason not in SETTLEMENTS:
        raise ValueError(
            f"{reason!r} is not a settlement this service writes; it is one of "
            f"{', '.join(SETTLEMENTS)}. A reason outside them would be a fourth state "
            "on a row a surface renders, with no branch anywhere that knows it"
        )
    if overtaken_by is not None and reason != "moved":
        raise ValueError(f"only a `moved` review was overtaken by a head, not a {reason!r} one")
    patch = {"settled": reason}
    if overtaken_by is not None:
        patch["overtaken_by"] = overtaken_by
    # `||` MERGES AND DOES NOT REPLACE: the front door's `{"queued": true}` is the record
    # that this review was ever accepted, and a settlement that overwrote the funnel would
    # trade one missing fact for another.
    cursor = conn.execute(
        "UPDATE reviews SET funnel = funnel || %s WHERE review_id = %s",
        (json.dumps(patch), review_id),
    )
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to settle: the front door inserts one "
            "before the delivery is claimable, so this means the identity drifted"
        )


def complete(conn: Any, review_id: str, fields: dict[str, Any]) -> None:
    """Write `fields` onto the `reviews` row for `review_id`. Records; does not charge.

    DOES NOT COMMIT, deliberately: the caller is a worker holding a claim, and the row
    that says a review finished and the row that says the delivery is done belong to one
    transaction. Committing here would let a crash between the two leave a review the
    record says both finished and never happened.

    🔴 AND IT DOES NOT PRICE. It used to: it took `privacy`, chose a book, wrote
    `charged_usd`/`price_version` and debited the ledger, all the moment the engine
    finished. That was wrong by a quarter of the bill — the handler goes on to buy the
    translation, the finding titles and the suggestion patches AFTER this call, and none of
    that money could reach a row that was already settled. The price now comes from the
    whole review's `Bill`, once, in `settle_price`, just before the first comment.

    THIS CALL STAYS EARLY ANYWAY, and that is the other half of the argument: it is the
    insurance. A crash between the engine and the post leaves a row that already says the
    engine ran and what it cost — "reviewed, paid for, not published" rather than "never
    reviewed" — which is a distinction worth one `UPDATE`.

    `charged_usd` AND `price_version` ARE STILL NOT FIELDS A CALLER MAY PASS: they are not
    in `known` below, so a caller carrying them is refused. The book is the only author of
    a price, and `settle_price` is the only place the book is opened.
    """
    known = ("funnel", "usage", "partial", "lens_failures", "dollars", "seconds", "sensitivity", "selector")
    unknown = sorted(set(fields) - set(known))
    if unknown:
        # 🔴 REFUSED, NOT DROPPED. `{"unknown": 1}` is non-empty, so the emptiness check
        # below passes it — and the column list then comes out EMPTY, producing
        # `UPDATE reviews SET  WHERE ...`, which PostgreSQL rejects as a syntax error a
        # long way from the caller that caused it. A mixed dict is worse: the known
        # fields are written and the unknown ones vanish, so a caller that misspelled
        # `dollars` gets a successful update that recorded no cost.
        raise ValueError(
            f"unknown completion field(s): {', '.join(unknown)}. The `reviews` row holds "
            f"{', '.join(known)}; a field written here that is not one of them would be "
            "discarded without a word"
        )
    if not fields:
        raise ValueError(
            "nothing to write: a completion with no measured field would silently leave "
            "the row saying the review has not run"
        )
    columns = [c for c in known if c in fields]
    # The column list is built from a FIXED tuple and never from the caller's keys, so a
    # field name that arrived from an artifact cannot become part of this statement.
    #
    # 🔴 `completed` IS STAMPED HERE AND IS NOT ONE OF THE CALLER'S FIELDS, which is the
    # whole point: calling this function IS the review having run, so the fact cannot be
    # something a caller forgets to pass. `unmeasured()` forgets `dollars` on purpose —
    # there was nothing to measure — and that absence used to be read as "it never ran".
    #
    # `charged_usd` AND `price_version` ARE NOT WRITTEN HERE AT ALL any more, and the
    # window that opens is deliberate: between this call and `settle_price` a row says
    # "the engine ran and cost this" with a NULL price, which is exactly what happened.
    # §6 of the price design calls that state "before the book"; it is now also the state
    # of a review still being written up.
    #
    # 🔴 THE FUNNEL IS REPLACED WHOLE, EXCEPT FOR WHAT A MOVE DELETED (`RETIRED_COMMENTS`). A round that moved its
    # review block and was not marked published runs its engine again under the same id, and this call would
    # drop the only record of the comments GitHub has already deleted: their readings, what their re-posts carry
    # (`_carried_sql`) and that they are gone (`_gone_sql`) — after which a re-post's next reading overwrites the
    # first post's 👎 and the deleted ids reach `addressed.judge` again. The engine never writes that key, so the
    # one kept here cannot shadow anything it measured; a funnel without it is written byte for byte as before.
    #
    # 🔴 AND THE MARK OF A ROUND PUBLISHED INTO A REVIEW BLOCK (`record_published_in_block`), by the same argument:
    # `block` (the review's id) and `posted` live in this funnel because `comment_id` is NULL for such a round, so
    # a rerun under the same id that replaced the funnel whole would read an up block as unpublished until the
    # duplicate guard recorded it again. The engine writes neither key. Both are carried only when `block` is
    # there, and `posted` only if the old funnel had one: today's issue-comment round has no `block`, and its
    # `posted` is the engine's to re-earn (`record_published`), so it is written exactly as before.
    # WHILE `block` IS THERE THE CARRIED `block` AND `posted` WIN over a value the engine wrote under either key:
    # the carried object is the right operand of `||`, and the right operand's key replaces the left's. Today the
    # engine writes neither, so nothing is replaced; an engine that began to would be overruled here without a word
    # (`test_the_carried_mark_wins_over_one_the_engine_wrote`).
    #
    # 🔴 AND WHAT A RELEASE ROUND DECIDED (`RELEASE_KEPT`, `record_release`), by the same argument: it is written before the
    # engine runs, and a retry of the review takes it instead of deciding again — so one review records one decision (it
    # said whether the round was charged until cleanup 8d of the own-key program). The engine never writes the key. AND WHY
    # (`RELEASE_WHY`, `record_release_why`), written at the same moment on every release round, kept or not: without it
    # the row of a release that ran its engine would say nothing of why it was decided as it was.
    kept = (f"(CASE WHEN jsonb_typeof(funnel->'{RETIRED_COMMENTS}') = 'object' "
            f"THEN jsonb_build_object('{RETIRED_COMMENTS}', funnel->'{RETIRED_COMMENTS}') ELSE '{{}}'::jsonb END) "
            f"|| (CASE WHEN jsonb_typeof(funnel->'block') = 'number' "
            f"THEN jsonb_strip_nulls(jsonb_build_object('block', funnel->'block', 'posted', funnel->'posted')) "
            f"ELSE '{{}}'::jsonb END) "
            f"|| (CASE WHEN jsonb_typeof(funnel->'{RELEASE_KEPT}') = 'object' "
            f"THEN jsonb_build_object('{RELEASE_KEPT}', funnel->'{RELEASE_KEPT}') ELSE '{{}}'::jsonb END) "
            f"|| (CASE WHEN jsonb_typeof(funnel->'{RELEASE_WHY}') = 'string' "
            f"THEN jsonb_build_object('{RELEASE_WHY}', funnel->'{RELEASE_WHY}') ELSE '{{}}'::jsonb END)")
    assignments = ", ".join([f"{c} = %({c})s::jsonb || {kept}" if c == "funnel" else f"{c} = %({c})s"
                             for c in columns] + ["completed = true"])
    params = {
        c: (json.dumps(fields[c]) if c in ("funnel", "usage") else fields[c])
        for c in columns
    }
    params["review_id"] = review_id
    cursor = conn.execute(
        f"UPDATE reviews SET {assignments} WHERE review_id = %(review_id)s",
        params,
    )
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r}: the front door inserts one before the "
            "delivery is claimable, so this means the identity drifted between the two"
        )


def record_base_ref(conn: Any, review_id: str, base_ref: str) -> None:
    """Say on the row which base branch this review was made against: the name the pull request
    merges into (`ReviewTarget.base_ref`, without `origin/`), which `reviewed_heads` matches a
    later round's base against.

    🔴 WRITTEN WHEN THE ENGINE HAS RUN, BESIDE `complete`, AND NEVER WHEN THE ROW IS FILED. One row
    is shared by every delivery on its head, and a delivery that arrives after the pull request was
    retargeted ends at the published row without reviewing anything (`handler._review_in`); written
    any earlier, it would rename the base a review was made against and make that review the next
    round's incremental base on a branch it never read.

    A NAME OR A REFUSAL, NEVER NULL: NULL is what a row completed before the column existed holds,
    and `reviewed_heads` reads it as made against whichever branch the pull request's other
    reviews name, so a review recorded without its base would be a base for a branch it never
    read whenever no other review says otherwise. DOES NOT COMMIT, for `complete`'s reason.
    """
    if not isinstance(base_ref, str) or not base_ref:
        raise ValueError(f"a review is made against a base branch, not {base_ref!r}")
    cursor = conn.execute("UPDATE reviews SET base_ref = %s WHERE review_id = %s", (base_ref, review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to name its base branch on; `complete` writes the same row "
            "a statement earlier, so the identity drifted between the two"
        )


def record_status(conn: Any, review_id: str, *, description: str, target_url: Optional[str]) -> None:
    """Keep on the row the status this review put in the merge box: the description and the link
    `handler._label` posted, the two values it posted them from.

    🔴 KEPT, NOT DERIVED AGAIN, because the one place that needs it comes later: a pull request
    retargeted away from the base its review was made against has that row replaced by the sentence
    that says so, and retargeted back it gets the review's own row back (`handler._base_changed`) —
    by when the findings' holds and the installation's settings may say something else, so a second
    derivation would put back a row this review never posted.

    A DESCRIPTION OR A REFUSAL, NEVER AN EMPTY ONE: NULL is "nothing kept" (a review published before
    the columns, or a write that failed), and an empty string would be the same absence spelled as a
    row. The link may be absent — `_label` posts none when the comment's id is unknown. DOES NOT
    COMMIT, for `complete`'s reason.
    """
    if not isinstance(description, str) or not description:
        raise ValueError(f"a status row says something, not {description!r}")
    cursor = conn.execute("UPDATE reviews SET status_description = %s, status_url = %s WHERE review_id = %s",
                          (description, target_url, review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to keep its status row on; the review that posted it is "
            "that row's, so the identity drifted"
        )


def record_abandoned(conn: Any, review_id: str, *, overtaken_by: str) -> None:
    """Say on the row that this review ran, was charged, and published nothing.

    🔴 THE ROW COULD NOT SAY IT. `handler` abandons a review whose head moved while it
    ran — no comment is owed — and `settle_price` charges for it anyway, on the argument
    that the model really did run ("ABANDONED IS NOT FREE"). That argument is about OUR
    cost and it is defensible; what was not defensible is that the record then looked
    exactly like a review that published: `completed = true`, a price, and no field
    telling the two apart. `review_delivery` states the intent in as many words —
    "Recorded by returning cleanly. The `reviews` row still says what it said."

    So the most expensive defect class in this repository, on the axis that decides
    whether a customer paid for something they never received. And its cost is not only
    the wrong bill: without this field nobody can count the ending, so a change that would
    PREVENT it cannot be priced either — and none exists yet.

    (This sentence pointed at `superseded_by` "one function up" — a symbol this same
    change DELETED, so it sent a reader looking for a prevention that is not here. The
    pointer-rot class `CLAUDE.md` names. The
    marker is `abandoned`, written below; the prevention does not exist yet, and the
    paragraph at the end of this docstring says why.)

    NOT `settle`, WHOSE CONTRACT IS THE OPPOSITE. That function records "why a review
    ended without the engine ever running" and validates against `SETTLEMENTS`; here the
    engine ran in full. Same mechanism — a merge into `funnel`, which is where an ending
    goes — and a name that cannot be mistaken for it.

    BUT THE SAME `settled` KEY, WHICH IS NOT A CONTRADICTION: the FUNCTIONS are not
    interchangeable and the COLUMN is a shared surface meaning "which ending was this".
    `SETTLEMENTS` deliberately does not gain `abandoned` — that tuple is what `settle`
    ACCEPTS, and a caller passing it there would be recording an ending the engine
    reached, through the door for endings it never got to.

    MERGED, NEVER ASSIGNED. `complete` has already written the engine's own funnel into
    this column by the time this runs, and what the engine found is still true of this
    review: it looked, and its findings went nowhere. Overwriting that would trade the
    review's whole record for the reason it was dropped.

    DOES NOT COMMIT, for `complete`'s reason: the caller owns the transaction, and the row
    that says a review was abandoned and the row that prices it belong to one.

    ⚠️ AND HERE IS WHAT THE CHEAP PREVENTION LOOKS LIKE AND WHY IT DOES NOT WORK, because
    it is the obvious next thought and it was written, tested and reverted on 2026-09-10.
    The idea: before the clone, ask this table whether a NEWER row exists for the same
    pull request and decline if so — no GitHub round trip, and it saves a full-history
    clone plus a model run on a review that was always going to end here.

    IT FAILS ON `created_at`, WHICH IS NOT BRANCH ORDER. A row is written whenever a head
    is first touched, and a `@handle` MENTION on an old commit writes that old head's row
    NOW — so the newest row can name a head the branch passed weeks ago, and a review of
    the genuinely current head would decline itself. That is a silent recall loss traded
    for a clone, which is the wrong direction on this project's only differentiator.
    `test_handler.py::test_a_LATER_push_is_based_at_the_LAST_REVIEWED_HEAD`
    is what caught it, because its own fixture inserts an EARLIER head LATER.

    A prevention has to compare COMMITS and not timestamps — ancestry, or GitHub's current
    head — and both are questions with a price. Which is why this field exists first: it
    is the only thing that can say how often the ending happens, and therefore whether
    either price is worth paying. Nothing in the record could count it before.
    """
    cursor = conn.execute(
        # THE SAME MERGE `settle` MAKES, AND NO `coalesce`: `funnel` is `NOT NULL` in the
        # schema, so a null guard here is a branch that cannot fire — and a guard that
        # cannot fire tells the next reader the column is nullable, which is prose
        # contradicting the schema. (`usage` IS nullable and its own writer does coalesce;
        # the two columns are not the same promise.)
        "UPDATE reviews SET funnel = funnel || %(patch)s::jsonb "
        " WHERE review_id = %(review_id)s",
        {
            # ONE KEY NAMING THE ENDING AND ONE NAMING WHAT CAUSED IT, both built here
            # and never from a caller's key set. `overtaken_by` is the half a count
            # cannot give you: "cancelled, head moved" with no second half is the record
            # this repository keeps paying to fix.
            # `settled` IS THE SHARED SURFACE AND THIS ENDING HAD NONE. `settle` writes
            # that key and every operator surface reads it — `metrics` groups its ending
            # histogram by `funnel->>'settled'` and `console` renders the value as the
            # row's pill. Without it an abandoned review was missing from the histogram
            # and, carrying `completed = true`, fell through the console's branches to a
            # green `clean` pill: a review that published nothing and was charged for it,
            # labelled the tidiest outcome there is. The first diagnosis
            # predicted `running` — that branch is guarded by `NOT
            # completed` and never saw this row, so the real misclassification was worse.
            #
            # THREE KEYS, THREE QUESTIONS. `settled` is WHICH ending (the enumeration),
            # `abandoned` is WHY in a word a human reads, and `overtaken_by` is what
            # caused it — the second half whose absence `pulls.moved` already refuses to
            # ship ("cancelled, head moved" with no second half).
            "patch": json.dumps({"settled": "abandoned",
                                 "abandoned": "head_moved",
                                 "overtaken_by": overtaken_by}),
            "review_id": review_id,
        },
    )
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r}: an abandonment is recorded onto a row "
            "the engine already completed, so this means the identity drifted"
        )


def record_reader_language(conn: Any, review_id: str, payload: dict[str, Any]) -> None:
    """Record how the reader's language went, onto the review's own row.

    🔴 THIS WAS A `print` TO STDERR AND NOTHING ELSE. `comment/reader_language` counts an
    ending for every finding — `written`, `missing`, `refused`, `collided`, `unanchored`
    for the published ones (the held ones had four of their own until they left the
    payload with the fold, 2026-09-23) — and
    `handler._translations` journalled the lot. So the only copy of "why did this finding
    reach a reader in English" lived in a worker's journal until the unit rotated it, and
    the question a reader actually asks about the `†` on their pull request could not be
    answered from anything on disk. `CLAUDE.md`: a governance record must outlive the
    process that wrote it, and an empty result must be separable from a dead stage.

    MERGED INTO `usage`, NOT ASSIGNED OVER IT. This stage runs AFTER `complete` has
    written the engine's whole artifact into the same column, so `SET usage = %(patch)s`
    would trade a review's entire usage record for one funnel. The `||` is done BY
    POSTGRES rather than by reading the column and writing it back: the caller is a worker
    holding a claim and `settle_price` touches this row in the same transaction, so a
    read-modify-write here is a lost update waiting for the first concurrent delivery.
    `coalesce` because `NULL || x` is `NULL` in jsonb, and a review whose usage could not
    be read is exactly the run whose funnel is worth having.

    COUNTS ONLY, AND THE CALLER IS WHERE THAT IS ENFORCED — but the reason belongs here,
    beside the write: `forget_held_text` purges a held finding's TEXT after
    `HELD_TEXT_DAYS`, and a translation copied into this column would be a second copy of
    that text with no purge reaching it. An observability fix must not quietly outlive a
    retention promise.

    DOES NOT COMMIT and does not stamp `completed`, for the reasons `complete` gives: the
    caller owns the transaction, and this function is not what makes a review finished.
    """
    cursor = conn.execute(
        # The patch is ONE key, built here and never from the caller's key set, so a
        # field name that arrived from an artifact cannot become part of this statement.
        "UPDATE reviews SET usage = coalesce(usage, '{}'::jsonb) || %(patch)s::jsonb "
        "WHERE review_id = %(review_id)s",
        {"patch": json.dumps({"reader_language": payload}), "review_id": review_id},
    )
    if cursor.rowcount != 1:
        # The same refusal `complete` makes, and for the same reason: "recorded the
        # funnel" and "updated nobody" are one return value nobody inspects.
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r}: the reader-language funnel is recorded "
            "onto a row the engine already completed, so this means the identity drifted"
        )


def _record_onto_usage(conn: Any, review_id: str, key: str, payload: dict[str, Any], *, what: str) -> None:
    """Merge `{key: payload}` into the review's `usage`. The one statement `record_change_line` and
    `record_touch` share; what each key holds, and why it is on the row, is in their docstrings.

    `record_touch` was `record_change_line` copied with a key and a noun changed. The statement is the part that
    must not differ between them — the merge is done by Postgres, with `coalesce`, on the row and never on a
    copy of the column, and a row that is not there is refused — so it is written once. `key` is always a
    literal of this module's own: the patch is one key built here from the caller's dict, never a field name
    from an artifact. `what` is the noun in the refusal. DOES NOT COMMIT; the caller owns the transaction.
    """
    cursor = conn.execute(
        "UPDATE reviews SET usage = coalesce(usage, '{}'::jsonb) || %(patch)s::jsonb "
        "WHERE review_id = %(review_id)s",
        {"patch": json.dumps({key: payload}), "review_id": review_id},
    )
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r}: {what} is written onto a row the engine "
            "already completed, so this means the identity drifted"
        )


def record_change_line(conn: Any, review_id: str, payload: dict[str, Any]) -> None:
    """Record what the review did about the change line, onto the review's own row (`usage->'change_line'`).

    `{"shown": True | False | None, "why_not": str | None, "lang": str, "first_round": True | False | None}`, and
    `"reasons"` (at most two) with `"seconds"` when a reader call was made (`comment/change_line.settle`) — the
    answer to "why did this summary carry no line", which was a journal line and a key on a throwaway copy of the
    report until it was stored here. Without it `shown: False` for a small change, a refused sentence and a stage
    that never came back all read the same from the row: an absent key (`CLAUDE.md`: a record that cannot tell
    "nothing was wrong" from "the stage never ran").

    `first_round` IS WHICH ROUND DREW IT (`comment/change_line.this_round`), on every record the handler writes:
    `True` for the pull request's first published review, `False` for a later one, `None` when the rounds could
    not be counted or were not asked about (on `board`, `off` and `turned_off` nobody asks). Since 2026-10-13 the
    round decides only the form — open on a clean first review, folded on every other — so "drawn on a later
    round" is read here without a join.

    `"basis": "code"` IS ON A RECORD WHOSE SENTENCE WAS WRITTEN FROM THE CODE (`comment/change_line.BASIS_CODE`) and on no
    other: its absence is how every record written before that, and every record of the engine's own sentence, says
    it. On such a record `"source"` and `"sentence"` are one text, written in the record's `lang`, and no reader call was made
    for it (no `reasons`, no `seconds`). A later round carries it in that language only (`change_line.follow`).

    EVERY LINE THAT IS SHOWN ALSO CARRIES `"source"` (the sentence the round wrote: the engine's, or — on a record whose
    `basis` is `code` — the one written from the code), `"sentence"` (what was drawn —
    the same text for an English installation), `"kind"` (the type word's key, or `None`) and `"carried"`:
    `False` when this round wrote the source, `True` when it drew the sentence an earlier round of the pull
    request had drawn (`comment/change_line.follow`, read back by `earlier_change_lines`). The line is the pull
    request's sentence and a later round reviews one push, so a later round carries; a carried record repeats
    all four, so the next round carries from it. A later round with nothing to carry draws no line:
    `why_not: "no_earlier_line"` when no earlier published round recorded a sentence, `"earlier_line_unread"`
    when that could not be read.

    A SENTENCE WHOSE READER FAILED KEEPS ITS SOURCE: `why_not` `"refused"`, `"late"`, `"died"`, `"no_client"` or
    `"not_asked"` with `"source"` and `"kind"`, so the next round translates it again instead of finding the
    pull request without a sentence.

    A SENTENCE HELD BACK FOR SIZE IS STORED UNSHOWN: `why_not: "small_change"` with `"source"`, `"kind"` and
    `"lines"`, the pull request's changed lines so far. The size rule is the pull request's, counted across
    rounds: a later round adds its push to `lines` and holds the sentence back again under the threshold, and
    the round that reaches it shows the first round's sentence. `"lines"` is on no other record but one: the
    ending that finds its comment posted by an earlier attempt (`shown: None`) keeps `"source"` and `"kind"`
    — and `"lines"` when the round was holding the sentence back — because its `complete` has just replaced the
    record of the line the page shows, and a later round has nothing else to carry from. They are the sentence the line
    prints, or will once the size rule is reached — the engine's restatement of the pull request author's words and its
    translation, or the sentence written from the code (`service/change_sentence`) — and nothing else of the customer's is
    stored here: the title, the description and the diff that sentence was written from are read live and never kept.

    THE THREE VALUES OF `shown`. `True`: the line was decided, and handed to the publisher BEFORE the post, so it
    says what the review handed the summary and not that a comment went up — whether one was published is the
    review's own ending, which a reader joins with (`funnel->>'settled'`); a review that ends after this line
    without publishing keeps the key. `False`: the review drew no line, and `why_not` says why — the decision's
    reasons (`comment/change_line.decide`), the reader's (`change_line.settle`), and three
    resolved before the engine ran, where nobody asked about the round: `board`, `off` (the deployment's switch,
    `DIFFOX_CHANGE_LINE`) and `turned_off` (the installation's own, from its console: `installations.change_notes`),
    two words so that an operator can tell "we turned it off" from "the customer did". `release` is a release round,
    whose summary lists the pull requests it brings in the line's place (`handler._release_round`). Among those
    reasons `why_not: "stood_down"` is written by a different hand: the commit's own review settled a line and
    then found the review a command bought of the same commit standing in the pull request's summary, so it
    printed no summary at all (`handler._standing_summary`) and overwrote whatever it had settled. `None`, with
    `why_not: "posted_by_an_earlier_attempt"`: written by the one ending that finds its comment already posted by
    an earlier attempt, because this attempt cannot know what the earlier one drew — its own `complete` had
    rewritten whatever the posting attempt stored here.

    MERGED INTO `usage` IN POSTGRES, for `record_reader_language`'s reason, and `coalesce` for its other one:
    this runs after `complete` has written the engine's whole artifact into the same column and before
    `settle_price` touches the row in the same transaction. DOES NOT COMMIT; the caller owns the transaction.
    The patch is one key built here from the caller's dict, never a field name from an artifact.
    """
    _record_onto_usage(conn, review_id, "change_line", payload, what="the change line's record")


def record_touch(conn: Any, review_id: str, payload: dict[str, Any]) -> None:
    """Record what became of the touch picture, onto the review's own row (`usage->'touch'`).

    `{"drawn": True | False | None, "why_not": str | None, "seconds": float | None, "indexed": int | None,
    "boxes": int | None, "reached": int | None, "first_round": True | False | None}` (`first_round` is
    `record_change_line`'s, from the same answer, and says which round drew it), `"error"` on a `died` whose class is known — a class name, or `Exit<code>` /
    `Signal<number>` for a `diffox touch` that did not exit 0, `TreeExit<code>` / `TreeSignal<number>` for the
    git command that writes the tree it reads — and `"cut"` on a
    `truncated` — which bound made the picture not whole, one of `context.touch.CUTS` (`files`, `bytes`,
    `names`, `paths`, `depth`, `unread`, `refused`, `unlistable`, `clock`) and absent when the step named none
    of them (`handler._settled_touch`) — `record_change_line`'s sibling, for the picture the same review draws under the
    line. The step that draws it reads the head's files and calls no model, so nothing of it reaches the bill; without this
    key a summary with no picture reads the same from the row whether the switch was off, nothing calls the
    changed code, or the step died (`CLAUDE.md`: a record that cannot tell "nothing was
    wrong" from "the stage never ran").

    THE THREE VALUES OF `drawn`, WHICH ARE `shown`'S. `True`: the command's document was handed to the publisher
    BEFORE the post — what the review handed the summary, not that a comment went up. `False`: no picture, and
    `why_not` says which nothing: `off` (the deployment's switch), `turned_off` (the installation's own, from its
    console: `installations.change_notes`), `board` (no step was started; since 2026-10-13 a step is started on
    every round otherwise, and the round decides only where the picture is drawn);
    `no_code`, `no_callers`, `truncated` (the step looked); `late`, `died` (it did not get to answer). And
    `stood_down`, which a different hand writes over any of the others, `drawn: True` included: the commit's own
    review settled its picture and then found the review a command bought of the same commit standing in the
    pull request's summary, so it printed no summary at all (`handler._standing_summary`) — the change line's
    record says the same word for the same ending. What it wrote over is kept beside it: `"was"` is the reason
    the record gave before (`None` when it said `drawn: True`), `"was_error"` the class a `died` had named and
    `"was_cut"` the bound a `truncated` had.
    `None`, with `why_not: "posted_by_an_earlier_attempt"`: the
    one ending that finds its comment already posted, which cannot know what the attempt that posted it drew.

    EVERY MEASUREMENT IS `None` WHERE NOBODY TOOK IT, never a zero: `seconds` is the handler's own clock around a
    step that came back, by returning or by raising (a `late` with seconds was ended by the service's kill, one
    without was still running when it was read); `indexed` is the count the step's file holds; `boxes` is the
    files in a picture that was drawn and `reached` the changed files a caller was found for, drawn or not (the
    picture's own caps can leave some out, and the sentence under it says both numbers) — and a `stood_down`
    keeps all four as they were settled, because the step did measure them and only the hand-off did not happen.

    MERGED INTO `usage` IN POSTGRES, with `coalesce`, and without a commit, for the reasons
    `record_reader_language` gives. The patch is one key built here from the caller's dict, never a field name
    from an artifact.
    """
    _record_onto_usage(conn, review_id, "touch", payload, what="the touch picture's record")


def record_titles(conn: Any, review_id: str, payload: dict[str, Any]) -> None:
    """Record what the title stage did, onto the review's own row (`usage->'titles'`).

    `{"asked", "titled", "refused", "invented", "stripped"}` — the stage's journal line, and `stripped`
    (`{short_id: label}`) for every title that opened with a label naming a translation, taken off before the title
    was checked (`comment/titles.Titled.stripped`). The translation stage keeps the same fact in its funnel
    (`usage->'reader_language'`); without this key the title stage kept it only in a journal line.

    WRITTEN ONLY WHEN A MODEL WAS ASKED (`handler._titles`), so an absent key still means the stage asked nothing —
    the switch was off, no client, nothing published — and `{"stripped": {}}` means it asked and nothing came off.
    The labels are words from `translate/gate._LABEL_WORDS`, never a finding's text. MERGED, without a commit, by
    `_record_onto_usage`, for the reasons `record_reader_language` gives.
    """
    _record_onto_usage(conn, review_id, "titles", payload, what="the title stage's record")


def record_change_sentence(conn: Any, review_id: str, payload: dict[str, Any]) -> None:
    """Record what the call that writes the change line's sentence from the code did, onto the review's own row
    (`usage->'change_sentence'`): `record_change_line`'s sibling, for the call that line's `basis` is the result of.

    `{"asked": bool, "wrote": bool, "why_not": str | None, "calls": int | None, "dollars": float | None,
    "seconds": float | None, "reasons": [str], "lang": str}`, built by `handler._change_sentence_record` from a
    `comment/change_line.FromCode`. COUNTS, DOLLARS AND WORDS FROM A FIXED VOCABULARY (`service/change_sentence.WHY_NOT`,
    `github_<status>`, an exception's class name), never the sentence and never anything the call was sent: the
    title and the diff are read, sent and dropped (the description is not read at all), and the sentence itself is on
    `change_line`'s record where it is printed on the pull request. `asked` is whether a model call was made; `calls`,
    `dollars` and `seconds` are `None` where nobody took them (no call, a call the vendor never priced, a stage that
    never came back) and never a zero.

    PRESENT ONLY ON A ROUND THAT WRITES ITS OWN SENTENCE (`comment/change_line.writes_its_own`): the first round of a
    pull request over the size rule, on a switch that is on. A round that does not — a later one, a small change, a
    board, a switch — has no key, and `change_line`'s own `why_not` says which of those it was; a round that does and
    could not call says why here (`no_client`, `no_title`, ...) and draws the engine's sentence.

    MERGED INTO `usage` BY POSTGRES, without a commit, by `_record_onto_usage`, for the reasons `record_reader_language` gives.
    """
    _record_onto_usage(conn, review_id, "change_sentence", payload, what="the change sentence's record")


def settle_price(conn: Any, review_id: str, bill: Bill, *, book: pricing.PriceBook) -> pricing.Charge:
    """Close the review's bill: write what it cost and which product ran it. NOTHING IS CHARGED (cleanup 8d of the own-key
    program, 2026-12-02): every account's work runs on its own Anthropic key and diffox charges nothing, so this writes no
    `balance_events` row and no price.

    `book` IS THE CALLER'S, AND IT HAS NO DEFAULT: it is the book of the arm the review ran on (`pricing.book_for_arm`), which
    only the caller knows, and its tag is how the row says which product reviewed (`products.review_product`). A default
    would record a caller that forgot to say as diffox and nothing amiss.

    ⚠️ NOT `settle`, WHICH IS A DIFFERENT FUNCTION IN THIS MODULE AND STAYS ONE.
    `settle(conn, review_id, reason)` records WHY a review ended without the engine ever
    running — `paused`, `capped`, `empty`. This one closes the bill and runs only when the
    engine DID run. Two things called `settle` on one module would be a name the caller
    has to disambiguate by argument type, which is the kind of overload that gets called
    with the wrong one exactly once.

    WHY IT IS SEPARATE FROM `complete`, WHICH IS THE WHOLE POINT OF THIS SPLIT. `complete`
    runs the moment the engine finishes and is the EARLY RECORD — insurance, so a crash
    before the comment still leaves "reviewed" and what the engine cost on the row. The
    WHOLE cost cannot be written there, because the handler goes on to buy the translation,
    the finding titles and the suggestion patches: measured on the box over 30 days to
    2026-09-05 they added about $0.011 to a $0.043 engine, a quarter of the bill that
    reached no record at all. So the record is early and the bill is late, and the moment
    the whole cost is known is the moment before the first comment.

    WHAT IT WRITES: `dollars`, the bill's total (`None` when not one stage could be priced), `usage.stages`, the bill's own
    record (`Bill.as_usage`), `charged_usd` 0 — what the review was charged, which is nothing, a measured zero and not an
    absent one — and `price_version`, the product's tag (`pricing.tag_for`: `/unmeasured` for a bill nobody priced).

    🔴 A ROW ALREADY CHARGED KEEPS ITS CHARGE. A review can be settled twice — the handler's own `finally` behind an
    exception, then a delivery released back to `pending` and re-claimed — and one settled while diffox still charged has
    a `balance_events` line under its id. That charge is history and not this function's to restate: its `charged_usd` and
    `price_version` are left exactly as they are, and `usage.stages_resettled` records that this happened. `dollars` and
    `usage.stages` ARE still written, because what a review COST is a record and the second pass knows more of it.

    DOES NOT COMMIT, for `complete`'s reason: the caller is a worker holding a claim.
    """
    total = bill.total()
    # THE ROW AND WHETHER IT WAS EVER CHARGED, ONE STATEMENT, under the row's lock: a charge taken while diffox charged is the
    # authority on the row's charge columns. A `review_id` that matches nothing answers `None` here and falls through to the
    # `UPDATE`, whose `rowcount` raises `ReviewRowMissing` with the message that names what actually went wrong.
    row = conn.execute(
        "SELECT r.charged_usd, r.price_version, "
        "       EXISTS (SELECT 1 FROM balance_events b "
        "               WHERE b.review_id = r.review_id) AS charged_already "
        "FROM reviews r WHERE r.review_id = %(review_id)s FOR UPDATE OF r",
        {"review_id": review_id},
    ).fetchone()
    taken = row is not None and row[0] is not None and row[2]
    # THE COST ON THE ANSWER, the same `total` the row's `dollars` is written from below: what a review prints on its pull
    # request (`comment/summary._money`), so the comment and the row say one number. ONLY A WHOLE ONE: a
    # bill with a stage nobody could price, or one the crash path closed early (`partial`), totals the stages it knows, and
    # that floor printed as the cost reads as the whole of it. The row still keeps the floor, with `usage.stages` naming
    # what is missing; the comment prints no figure.
    whole = total is not None and not bill.partial and not bill.unpriced
    settled = pricing.Charge(row[1] if taken else pricing.tag_for(total, book), cost=total if whole else None)
    patch = bill.as_usage()
    if taken:
        # WHY THE ROW'S COST AND ITS CHARGE DO NOT AGREE, ON THE ROW.
        patch["stages_resettled"] = True
    # `usage || {...}` MERGES AND DOES NOT REPLACE, the same argument `settle` makes about
    # the funnel: `usage` holds the engine's whole `usage.json` and a hosted review has no
    # other copy of it. `coalesce` because the column is nullable and `NULL || x` is NULL —
    # a review whose artifact could not be read still has stages to record.
    #
    # 🔴 THE TWO FLAGS ARE REMOVED BEFORE THE MERGE, so every settlement states them
    # rather than inheriting them. `||` only adds and overwrites: a `stages_partial` left
    # by a crashed first pass would survive a clean second pass whose own bill sets no
    # flag, and the row would go on calling a complete total a floor forever.
    assignments = ["dollars = %(dollars)s",
                   "usage = (coalesce(usage, '{}'::jsonb) - 'stages_partial' "
                   "         - 'stages_resettled') || %(stages)s::jsonb"]
    if not taken:
        assignments += ["charged_usd = 0", "price_version = %(version)s"]
    cursor = conn.execute(
        f"UPDATE reviews SET {', '.join(assignments)} WHERE review_id = %(review_id)s",
        {
            # THE TOTAL OVERWRITES THE ENGINE-ONLY FIGURE `complete` WROTE, on purpose:
            # `dollars` means what the review cost, and until the whole-cost change it meant
            # what the engine cost while claiming to be the first thing.
            "dollars": None if total is None else str(total),
            "stages": json.dumps(patch),
            "version": settled.tag,
            "review_id": review_id,
        },
    )
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to settle: the front door inserts one "
            "before the delivery is claimable, so this means the identity drifted"
        )
    return settled


#: The funnel key a release round's decision is kept under (`record_release`), which `complete` carries over.
RELEASE_KEPT = "release"

#: The funnel key why a release round decided as it did is kept under (`record_release_why`), which `complete` carries
#: over: BESIDE `RELEASE_KEPT` AND NEVER INSIDE IT, because a round the diary could not place keeps no decision, so that
#: its retry decides afresh, and its row must still say why it was charged.
RELEASE_WHY = "release_why"


def record_release_why(conn: Any, review_id: str, why: str) -> None:
    """Keep on the review's row why its release round decided as it did (`handler._release_round`): one word of
    `release_round.WHY`, on every round that is a release, whatever it decided and whether or not the decision is kept.
    THE GATE'S REACH IS COUNTED FROM THIS KEY, at no cost: a release the diary had not caught up with
    (`diary_not_ready`), one GitHub did not answer (`github_unreadable`) and one that was free are three different rows,
    and a round that is no release has no key at all (`CLAUDE.md`: a record that cannot tell "nothing was wrong" from
    "the stage never ran").

    MERGED, so a decision made again — a round somebody asks for on the same commit — names the reason it was made by
    now. REFUSED RATHER THAN DROPPED, for `settle`'s reason: a free-text reason is a state no reading of the key knows.
    DOES NOT COMMIT, for `complete`'s reason."""
    if why not in release_round.WHY:
        raise ValueError(f"{why!r} is not a reason a release round writes; it is one of {', '.join(release_round.WHY)}")
    cursor = conn.execute(
        f"UPDATE reviews SET funnel = funnel || jsonb_build_object('{RELEASE_WHY}', %s::text) WHERE review_id = %s",
        (why, review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(f"no reviews row for {review_id!r} to keep why its release was decided on")


def record_release(conn: Any, review_id: str, decided: dict[str, Any]) -> None:
    """Keep on the review's row what its release round decided and what its page lists (`handler._release_round`), so
    that a later attempt of the same review takes the decision as it was made. `complete` carries the key over when it
    replaces the funnel. MERGED INTO what the row keeps there, so a decision made again — a round somebody asks for on
    the same commit — leaves the page a skipped round put up named (`record_release_page`). DOES NOT COMMIT, for
    `complete`'s reason."""
    cursor = conn.execute(
        f"UPDATE reviews SET funnel = funnel || jsonb_build_object('{RELEASE_KEPT}', "
        f"(CASE WHEN jsonb_typeof(funnel->'{RELEASE_KEPT}') = 'object' THEN funnel->'{RELEASE_KEPT}' "
        "ELSE '{}'::jsonb END) || %s::jsonb) WHERE review_id = %s",
        (json.dumps(decided), review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(f"no reviews row for {review_id!r} to keep its release decision on")


def recorded_release(conn: Any, review_id: str) -> Optional[dict]:
    """What `record_release` kept for this review, or `None` when it kept nothing."""
    row = conn.execute(f"SELECT funnel->'{RELEASE_KEPT}' FROM reviews WHERE review_id = %s", (review_id,)).fetchone()
    return row[0] if row is not None and isinstance(row[0], dict) else None


def record_release_page(conn: Any, review_id: str, comment_id: int) -> None:
    """Name, beside the review's release decision, the comment its page went into: a release that was not reviewed again
    (`handler._release_seen`). `living_comment` then names that comment as the pull request's summary — to the rounds of
    later heads, and to this review's own later rounds: a redelivery of the head, a round somebody asks for on it — and
    `complete` carries it over with the decision.

    NOT `comment_id`, which a later attempt of the same review reads as its own placeholder (`recorded_comment_id`): a
    round asked for on this commit is to write into the page as the summary it is, under its searching head, and not
    take it for a placeholder its failure rewrites. DOES NOT COMMIT, for `complete`'s reason."""
    cursor = conn.execute(
        f"UPDATE reviews SET funnel = jsonb_set(funnel, '{{{RELEASE_KEPT},page}}', to_jsonb(%s::bigint)) "
        f"WHERE review_id = %s AND jsonb_typeof(funnel->'{RELEASE_KEPT}') = 'object'",
        (int(comment_id), review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(f"no release decision on reviews row {review_id!r} to name its page beside")


def release_page(conn: Any, review_id: str) -> Optional[int]:
    """The comment `record_release_page` named for this review, or `None`."""
    row = conn.execute(f"SELECT funnel->'{RELEASE_KEPT}'->'page' FROM reviews WHERE review_id = %s",
                       (review_id,)).fetchone()
    return row[0] if row is not None and type(row[0]) is int else None


# --- the identity a review row is FILED UNDER -----------------------------------
#
# 🔴 THERE ARE TWO REVIEW IDS IN THIS SYSTEM AND THEY CAN NEVER BE EQUAL. This one hashes
# WHO and WHERE — installation, repo, pull request, head SHA — and is computable the
# moment a delivery arrives. `diffox.review.review_id_for` hashes WHAT WAS REVIEWED —
# the diff, the file context, the model ids — and exists only after the engine has built
# its input; it is stamped into `usage.json`. Different `v`, different keys, different
# times, and no value of one is ever a value of the other.
#
# THE ROW IS FILED UNDER THIS ONE, because it is the one that exists when the row is
# created. The engine's travels in the `usage` column, which is what ties the artifact to
# the row. Completing a row by the ENGINE's id matched nothing: every real review failed
# with `ReviewRowMissing` AFTER the model had been paid for, and the delivery went back to
# `pending` and paid again — measured in production on 2026-08-26, four times over for one
# pull request, with no comment ever posted.
#
# IT LIVES HERE AND NOT IN `webhook.py` because both halves need it and `webhook` imports
# fastapi at module scope: a worker reaching for it would pull the whole front door in.

@dataclass(frozen=True)
class _ReviewKey:
    """The columns that ARE a review's identity (§5.4, §7.2 rule 1): the four that name a head, and
    `upgrade` — `None` for the head's own review, which is every review a push or a plain mention asks
    for, and the product's word for the one a command bought of the same commit under a row of its own:
    the commit's second review where it already carried one, its only one where it did not (`schema.sql`,
    `reviews.upgrade`; `handler._upgrade_for` says which a command's review is)."""

    installation_id: int
    repo: str
    pr: int
    head_sha: str
    upgrade: Optional[str] = None


def review_id_for_delivery(key: _ReviewKey) -> str:
    """A content-addressed review id, derived from the four identity columns.

    🔴 DERIVED AND NEVER INVENTED. §7.2 rule 2 keeps the Actions-era `publish_rows.py`'s (retired 2026-09-06)
    `ReviewIdMissing` refusal alive: a row must not be filed under an identity that
    names no run, and a serial or a uuid4 is exactly that identity. At webhook time the
    engine's own `review_id_for` cannot be computed — it hashes the diff, the file
    context and the model ids, none of which exist yet — so the id here is a hash of
    what IS known and fixed: the installation, the repository, the pull request and the
    head SHA — and, for the review a command bought of a commit under a row of its own, which
    review it is. Two deliveries naming the same review compute the same id, which is the
    property that matters, and anybody holding those values can recompute it.

    Hex, and therefore accepted by the id rule the retired `publish_rows._REVIEW_ID` carried (`[0-9a-f]{6,64}`) without
    a second rule about what an id may look like.
    """
    fields = {
        "v": "webhook-1",
        "installation_id": key.installation_id,
        "repo": key.repo,
        "pr": key.pr,
        "head_sha": key.head_sha,
    }
    # 🔴 A KEY ONLY WHEN THERE IS ONE. Every id ever filed is a hash of exactly the five entries above, and
    # it is a primary key `findings`, `llm_calls`, `engine_runs` and `balance_events` point at: an
    # `"upgrade": null` written for a head's own review would move all of them at once.
    if key.upgrade is not None:
        fields["upgrade"] = key.upgrade
    return hashlib.sha256(canonical_json(fields).encode("utf-8")).hexdigest()


# --- installations: who is on the beta, and what an uninstall does not erase ----
#
# 🔴 THE SPEC'S ORDERING CANNOT BE EXPRESSED IN THIS TABLE, AND SAYING SO IS THE POINT.
# §4.4 reads "önce login `allowed` yapılır, sonra kişi kurar" — the login is allowed
# first and the person installs second. `installations` is keyed by `installation_id`,
# which does not exist until they install, so there is no row to pre-authorise.
#
# What actually enforces the invite-only policy is the DEFAULT: a new row is `pending`,
# and §4.4 says a pending installation's webhook "202 alır, kaydedilir, hiçbir şey koşmaz
# ve hiçbir yorum yazılmaz". Installing does not buy a review; an operator flipping the
# column does. That is the same guarantee the spec's sentence describes, reached in the
# only order the schema can hold — written here rather than left as a discrepancy for
# the next reader to rediscover.


#: The three values `installations.status` admits, and the column's CHECK is the
#: authority — `test_the_status_vocabulary_is_one_list.py` compares them.
#: A fourth value typed by hand is what §4.4's own comment records as having happened:
#: an operator wrote 'active', the column had no CHECK, and a customer on the allowlist
#: got `not_allowed` on every delivery with their reviews silently never running.
STATUSES = ("pending", "allowed", "blocked")


def is_waiting(status: str, gone: bool) -> bool:
    """Is an installation WAITING FOR APPROVAL: `pending` and still installed (premium panels S4, final review M3). THE ONE
    DERIVATION of a set that the sidebar's Müşteriler count (`waiting_installations`), Müşteriler's Onay bekleyen chip and its
    Onayla rows (`admin_customers`), the overview's "awaiting approval" row and the Müşteri page's Onayla all name. It was
    written in SQL beside the sidebar and in Python beside the chip, held together by a test; a test between two copies
    is the duplication admitted rather than removed. An account uninstalled while it waited is Ayrılan's, and is no hand to
    lend."""
    return status == "pending" and not gone


def waiting_installations(conn: Any) -> int:
    """How many installations wait for approval (`is_waiting`), counted by the standings the table holds and not by a
    predicate of the query's own: one row per standing and departure, however many installations there are."""
    return sum(int(n) for status, gone, n in conn.execute(
        "SELECT status, uninstalled_at IS NOT NULL, count(*) FROM installations GROUP BY 1, 2").fetchall()
        if is_waiting(status, bool(gone)))


class UnknownInstallation(LookupError):
    """No row for that installation, so there is nothing to allow or block.

    NOT created here. §4.4's gate exists so an unexpected installation cannot spend
    anything; inventing a row for an id an operator typed would be the same door with a
    different key. The row appears when GitHub says the App was installed.
    """


class InstallationGone(ValueError):
    """`allowed` was asked of an installation GitHub uninstalled (premium panels S4, Task 18, defect 2).

    A `ValueError`, so `diffox-installations --set` — whose `except ValueError` prints a refusal — says it without a line of
    its own. NOT AN `UnknownInstallation`: the row is there, and it keeps its history; what it cannot do is review, because no
    installation token can be minted for an App that was removed."""


class StandingChanged(Exception):
    """`set_status(expect=…)` found the row in another standing than the one its caller drew it in (premium panels S4, final
    review M4), so nothing moved. `expected` is the standing the form carried and `actual` the one the row held under the
    lock. Not a `ValueError`: `diffox-installations --set` passes no `expect` and has no standing to be stale about."""

    def __init__(self, installation_id: int, expected: str, actual: str):
        super().__init__(f"installation {installation_id} is {actual!r}, not {expected!r} as the form was drawn; "
                         "nothing changed")
        self.installation_id, self.expected, self.actual = installation_id, expected, actual


def set_status(conn: Any, installation_id: int, status: str, *, expect: Optional[str] = None) -> str:
    """Move one installation between `pending`, `allowed` and `blocked`. Answers the old
    value.

    A move into `allowed` asks `held_back` before it releases what waited (`test_one_gate_holds_keyless_work.py`
    holds every door that does), and a block releases nothing.

    🔴 `expect` IS A COMPARE-AND-SET ON THE STANDING A FORM WAS DRAWN FROM (premium panels S4, final review M4). `approve` is
    one on `pending`, so a stale Onayla admits nothing; the restart is the mirror door and took any transition, so a paused
    row that another hand had put back to waiting was admitted by a stale "Yeniden başlat" — no gate verdict, and a toast
    saying it restarted. With `expect` given the `UPDATE` carries `AND status = <expected>`, and when it moves nothing
    `StandingChanged` is raised BEFORE the blocked sweep and the release, so nothing is written. With none (the default) the
    writer moves whatever the row is, as it always did: `diffox-installations --set` is that caller. This does not make
    `pending` to `allowed` a refusal.

    🔴 `allowed` IS REFUSED FOR AN INSTALLATION GITHUB UNINSTALLED (`InstallationGone`, premium panels S4, Task 18, defect
    2), read with the row under its lock and before anything moves. It used to land: the row went `allowed`, a meter was
    opened for an account no token can be minted for, and a reinstall that arrived later inherited a standing nobody had
    decided on. The guard is the WRITER'S so every door has it — the panel's routes and
    `diffox-installations --set` alike; a route only turns the refusal into words. `blocked` and `pending` stay allowed for a
    departed row: blocking is how it stays out (a reinstall inherits the block) and waiting is where it can be put back.

    🔴 THIS WAS A HAND-WRITTEN `UPDATE` AND THE SCHEMA COMMENT WAS THE OPERATING
    INSTRUCTION. That is not a hypothetical: §4.4's own note records an operator following
    it, typing `active`, and a customer sitting on the allowlist getting `not_allowed` on
    every delivery. The CHECK now refuses the typo; this refuses it one layer earlier, by
    name, with the three values printed.

    THE OLD VALUE IS ANSWERED, NOT SWALLOWED. "Allowed them" and "they were already
    allowed" are different facts, and an operator running this twice deserves to know
    which one happened.

    🔴 AND `blocked` STOPS WHAT WAS ALREADY ACCEPTED. Blocking used to run the UPDATE above
    and nothing else, while `queue._CLAIM` reads `webhook_deliveries` alone, with no
    join to this table — so every delivery through the front door before the block was
    still cloned, paid for and commented on afterwards. `installations.status` is read at
    four places (the allowlist, the merge stamp, Paddle's credit, the console's top-up) and
    at none of them on the worker's path; blocking is OUR concept, so GitHub goes on minting
    the token and nothing downstream refuses on its own. This is the reverse of
    `release_waiting`, in the same vocabulary, and the pair is why `not_allowed` rather than
    a deletion: un-blocking can hand the newest one back.

    IT LIVES HERE AND NOT IN THE PANEL so that the panel and `diffox-installations --set`
    cannot disagree about what blocking means — the duplication is the defect where the same
    derivation is written by hand in two places.

    DOES NOT COMMIT, for `complete`'s reason — which is what makes the status and the
    deliveries one decision rather than two.
    """
    if status not in STATUSES:
        raise ValueError(
            f"{status!r} is not a status; it is one of {', '.join(STATUSES)}"
        )
    _lock_account(conn, installation_id)
    # TWO PLAIN STATEMENTS RATHER THAN ONE CLEVER ONE. A subquery inside `RETURNING`
    # would answer the old value too — by a snapshot rule that is easy to state and hard
    # to test. The caller holds the transaction, so these two see one another and nobody
    # else sees either until it commits.
    row = conn.execute(
        "SELECT status, uninstalled_at IS NOT NULL FROM installations WHERE installation_id = %s FOR UPDATE",
        (installation_id,),
    ).fetchone()
    if row is None:
        raise UnknownInstallation(
            f"no installation {installation_id}; a row appears when GitHub says the App "
            "was installed, and one invented here would be the beta gate with a "
            "different key"
        )
    if status == "allowed" and row[1]:
        raise InstallationGone(
            f"installation {installation_id} was uninstalled from GitHub, so it cannot be allowed: no token can be "
            "minted for it and nothing would run. Blocking it, or putting it back to pending, still works; a reinstall "
            "inherits the standing."
        )
    # THE ROW IS LOCKED ABOVE, so the `AND status = expected` cannot lose a race; it is in the statement so that the guard is
    # the write's own and not a read that stood beside it. `%s::text IS NULL` is no `expect`: the old write, unchanged.
    moved = conn.execute(
        "UPDATE installations SET status = %s WHERE installation_id = %s AND (%s::text IS NULL OR status = %s)",
        (status, installation_id, expect, expect),
    )
    if moved.rowcount == 0:
        raise StandingChanged(installation_id, str(expect), row[0])
    if status == "blocked":
        # `pending` ONLY, AND `claimed` IS DELIBERATELY LEFT ALONE. A `claimed` row is one
        # a worker is holding right now, and rewriting its state would put the settlement
        # it is about to write onto a row that says something else. That window belongs to
        # the worker and `handler._refuse_if_capped` is where it is closed — it re-reads
        # this column on the claim's own connection before it clones and before it spends.
        #
        # THE COLUMN AND NOT THE BODY, for `queue._PENDING_TIERS`' reason: the
        # front door resolved the installation when it promoted the row, and a
        # `convert_from(body,'UTF8')::jsonb` here would be a second derivation of it that
        # RAISES on bytes that are not valid UTF-8.
        #
        # 🔴 AND THE REPO DIARY'S JOBS ARE LEFT `pending`. A refused row is never claimed, and
        # a diary job is the only thing that can end its own record: a backfill's next chunk
        # waits `pending` between chunks, so refusing it left `diary_backfills` reading
        # `running` for ever, and a refused `diary-start:<i>` was a start that never ran under
        # an id a later start cannot reuse. Left alone, each one runs, meets the diary's status
        # gate (`diary_jobs._refusal`) and stops itself — a chunk marks its backfill `stopped`,
        # which the hourly reconcile resumes once the account is allowed again. A diary job
        # spends nothing, so leaving it costs the block nothing. A NULL kind is a review, and
        # `states.IS_DIARY` is the one spelling of the question that says so.
        conn.execute(
            "UPDATE webhook_deliveries SET state = %(blocked)s, processed_at = now() "
            "WHERE delivery_id IN (SELECT delivery_id FROM webhook_deliveries "
            " WHERE installation_id = %(iid)s AND state = %(pending)s "
            f" AND NOT {IS_DIARY} "
            " FOR UPDATE SKIP LOCKED)",
            {"blocked": STATE_NOT_ALLOWED, "iid": installation_id, "pending": STATE_PENDING,
             "diary": list(DIARY_KINDS)},
        )
    if status == "allowed":
        # NO METER IS STARTED (cleanup 8b of the own-key program): it was started here so the panel and
        # `diffox-installations --set` agreed on what `allowed` means while a balance gated reviews; none does now.
        # AN ACCOUNT WITH NO KEY OF ITS OWN HOLDS WHAT WAITED UNTIL IT STORES ONE (step 6 of the own-key program), whatever
        # its balance: the key's save releases it (`release_onto_own_key`). One that stores a key has what waited released
        # onto work that can run (`held_back`).
        if held_back(conn, installation_id) == HELD_NO_KEY:
            print(f"diffox: installation {installation_id} is allowed with no Anthropic key of its own; "
                  "what waited stays waiting until it stores one", file=sys.stderr)
        else:
            freed = release_waiting(conn, installation_id)
            if freed:
                print(f"diffox: released {freed} waiting delivery(s) for installation "
                      f"{installation_id}", file=sys.stderr)
        if row[0] != "allowed":
            # THE REPO DIARY STARTS WHEN ADMISSION FLIPS, not when the installation arrived: a pending installation
            # starts no backfill (`diary_jobs`), and the diary spends nothing. Only a MOVE into `allowed` queues it (`queue_diary_start_on_admission` says which start).
            queue_diary_start_on_admission(conn, installation_id)
    return row[0]


#: The largest stored body `release_waiting` will parse, in bytes. NOT `webhook`'s
#: `MAX_BODY_BYTES` (25 MB), which bounds what the front door will ACCEPT; this bounds what
#: an admission will pull over the connection and hand to `json.loads`, and the two
#: questions have different answers. A `pull_request` payload is tens of kilobytes, so a
#: megabyte is generous by an order of magnitude and a 25 MB one is a shape GitHub does not
#: send for this event — reading such a row as undecidable costs a held pull request, and
#: parsing it costs the admission every operator click after it.
PARSEABLE_BODY_BYTES = 1024 * 1024



#: The verbs an `actions` row may carry — one per route a person uses to change state.
#: `settings` is a single verb reached from two doors, and `actor_kind` tells them apart:
#: it is the same act on the same row, and two names for it would make "every settings
#: change" a union a reader has to remember to write.
#: `requeue` is "Yeniden dene" (premium panels S4): an operator putting a delivery the queue gave up on back in it —
#: `target` the delivery's id, `before`/`after` its state and tries.
#: `publish`, `agents` and `credit` HAVE NO WRITER: their rows are history, which the audit page still says in its words
#: (`test_the_audit_page.py` names the three). `credit` was Kredi ekle's, which left with the signup credit
#: (step 6 of the own-key program; its route went in cleanup 8b).
#: `key_saved` and `key_removed` are the account's own Anthropic key stored and deleted (`key_writes`, both consoles,
#: 2026-12-07): `target` the provider, `before`/`after` the key's last four characters and never more. Until then only the
#: journal said so.
ACTIONS = ("publish", "agents", "settings", "top_up", "status", "approve", "credit", "internal", "requeue", "key_saved",
           "key_removed", "rule_check_requested", "code_scan_requested", "code_finding_closed", "code_finding_reopened",
           "diary_backfill_requested", "question_asked")
ACTOR_KINDS = ("customer", "operator")


def changed(before: dict, after: dict) -> "tuple[dict, dict] | None":
    """The keys whose value moved between two snapshots of THE SAME FIELDS, as a
    `(before, after)` pair of non-empty dicts, or `None` when nothing moved. A save that
    changes nothing is not a state change.

    ONE PLACE, TWO CALLERS: the console compared and the panel counted `rowcount`, and
    Postgres answers 1 for an UPDATE that sets a column to the value it already held — so the
    panel filed a row whose `before` equalled its `after` on every repeat. A derivation
    written by hand in two places is the defect; this is the one.

    🔴 DIFFERENT KEY SETS ARE REFUSED BY NAME, NOT RECONCILED. The first version read
    `after.get(k)`, so a key present on one side alone was read as `None` — vanishing when its
    value was `None`, raising `KeyError` when it was not. The second version reported such a
    key on its own side only, and answered `({"lang": None}, {})`: a pair whose `{}` half
    `record_action` refuses, so the two contracts this function exists to join could not both
    hold. Every caller compares two readings of one
    fixed set of columns, so a key on one side alone is a caller's bug — refused here, loudly,
    with the keys named, rather than turned into a value on the way to an audit row. With the
    sets equal, a moved key is present on both sides and neither half can be empty.
    """
    if set(before) != set(after):
        raise ValueError(
            "changed() compares two snapshots of the same fields; keys differ — "
            f"only before: {sorted(set(before) - set(after))}, "
            f"only after: {sorted(set(after) - set(before))}")
    moved = [k for k in before if before[k] != after[k]]
    if not moved:
        return None
    return {k: before[k] for k in moved}, {k: after[k] for k in moved}


def record_action(conn: Any, *, actor_kind: str, installation_id: int, action: str,
                  actor_login: "str | None" = None, actor_github_id: "int | None" = None,
                  target: "str | None" = None, before: "dict | None" = None,
                  after: "dict | None" = None) -> int:
    """Append one row to `actions` and answer its `seq`.

    🔴 ON THE CALLER'S CONNECTION, NEVER A NEW ONE. The row must commit with the change it
    records and roll back with it: a state change on one connection and its audit row on a
    second is the split `panel._set_status` already paid for once — the installation went
    `allowed` with no ledger row, and reviewed for free. An audit row that survives a
    change that did not happen is a record of the wrong thing.

    REFUSES A VERB OUTSIDE `ACTIONS` BY NAME, the way `set_status` refuses a status, because
    the table has no CHECK on `action` and cannot grow one (see `schema.sql`). A typo here
    would otherwise file a verb no reader filters for.

    🔴 AND REFUSES `{}` FOR `before` OR `after`. `None` is "not captured"; an empty object
    is a value that behaves like an absence, and a caller who meant "nothing changed" must
    say so with a real value rather than by omission.
    """
    if action not in ACTIONS:
        raise ValueError(f"not an action: {action!r} (one of {', '.join(ACTIONS)})")
    if actor_kind not in ACTOR_KINDS:
        raise ValueError(f"not an actor: {actor_kind!r} (one of {', '.join(ACTOR_KINDS)})")
    for name, value in (("before", before), ("after", after)):
        if value is not None and not value:
            raise ValueError(f"{name}={{}} reads as an absence; pass None for not captured")
    row = conn.execute(
        "INSERT INTO actions (actor_kind, actor_login, actor_github_id, installation_id, "
        "                     action, target, before, after) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb) RETURNING seq",
        (actor_kind, actor_login, actor_github_id, installation_id, action, target,
         None if before is None else json.dumps(before),
         None if after is None else json.dumps(after))).fetchone()
    return int(row[0])


#: What a reader of `actions` gets per row, and the order the dict is built in.
_ACTION_COLUMNS = ("action", "actor_kind", "actor_login", "actor_github_id", "target",
                   "before", "after", "at", "installation_id")


def _window_days(days: Any) -> int:
    """A window a reader was PASSED, or a `ValueError` naming what arrived instead.

    `make_interval(days => NULL)` matches no row and `days => 0` matches only this instant,
    so a `None`, a `0` or a `True` reaching the SQL would print a zero nobody measured, under
    a label that names a window. A window is a positive whole number of days that a caller
    chose; "all time" is spelled `None` where a reader offers it, and only there."""
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise ValueError(f"a window is a positive number of days, not {days!r}")
    return days


def actions_for(conn: Any, *, installation_id: "int | None" = None,
                actions: "tuple[str, ...]" = (), actor_kind: "str | None" = None,
                since_days: "int | None" = None, no_name: bool = False, stored_kind: "str | None" = None,
                limit: int = 200) -> "list[dict]":
    """Rows of `actions`, NEWEST FIRST, each a dict of `_ACTION_COLUMNS`.

    Every filter is explicit, and its empty value — `None`, `()` — is "not filtered":
    `installation_id=None` is the whole fleet, `since_days=None` is all time; `no_name` keeps the operator acts that
    carry no login (`action_tallies`'s own clause); `stored_kind` is an equality filter on the WORD AS STORED, whatever it is
    (`actions_page`'s: the column has no CHECK, so a newer build's kind is a row too). `before`/`after` come back exactly as the writer left them, so NULL is `None`
    ("not captured") and never `{}`.

    `at DESC, seq DESC`: every write in one transaction shares `now()`, so a tie on `at` is
    the ordinary case, and the later write is the newer act.

    REFUSES A VERB OR AN ACTOR THE TABLE CANNOT HOLD, by name, as `record_action` does. A
    filter on a misspelt verb would otherwise read as "nothing happened", for ever.
    """
    for verb in actions:
        if verb not in ACTIONS:
            raise ValueError(f"not an action: {verb!r} (one of {', '.join(ACTIONS)})")
    if actor_kind is not None and actor_kind not in ACTOR_KINDS:
        raise ValueError(f"not an actor: {actor_kind!r} (one of {', '.join(ACTOR_KINDS)})")
    where, args = "WHERE TRUE", []
    if installation_id is not None:
        where += " AND installation_id = %s"
        args.append(installation_id)
    if actions:
        where += " AND action = ANY(%s)"
        args.append(list(actions))
    if actor_kind is not None:
        where += " AND actor_kind = %s"
        args.append(actor_kind)
    if no_name:
        where += " AND actor_kind = 'operator' AND actor_login IS NULL"
    if stored_kind is not None:
        where += " AND action = %s"
        args.append(stored_kind)
    if since_days is not None:
        where += " AND at >= now() - make_interval(days => %s)"
        args.append(_window_days(since_days))
    rows = conn.execute(
        "SELECT " + ", ".join(_ACTION_COLUMNS) + " FROM actions " + where +
        " ORDER BY at DESC, seq DESC LIMIT %s", args + [limit]).fetchall()
    return [dict(zip(_ACTION_COLUMNS, row)) for row in rows]


#: WHAT "MONEY MOVED" SUMS, written once for `action_tallies` and `action_counts` (premium panels S5, Task 6): a SELECT
#: expression over `actions`, valid in a whole-table aggregate and in a `GROUP BY action` alike. `action_tallies`'s docstring
#: says which acts it counts and why a `top_up` counts only when its payment was credited.
_MONEY_MOVED_SQL = (
    "coalesce(sum((after->>'amount_usd')::numeric) "
    "         FILTER (WHERE action IN ('credit', 'approve') OR (action = 'top_up' AND EXISTS ("
    "             SELECT 1 FROM payments p WHERE p.transaction_id = actions.target "
    "                                        AND p.status = 'credited'))), 0) "
    "+ coalesce(sum((after->>'signup_grant_usd')::numeric) "
    "           FILTER (WHERE action = 'approve'), 0)")


def action_counts(conn: Any, *, since_days: int) -> dict:
    """What İşlem geçmişi's strip and chips read, IN ONE STATEMENT (`GROUP BY action`): `{"total", "by_kind", "no_name",
    "money_moved"}` over the last `since_days` days — `by_kind` is `{kind: rows}` for every kind that HAS rows (a kind with
    none is absent, so a chip is drawn for what exists), `no_name` the operator acts with no login (the break-glass password,
    `action_tallies`'s own clause), `money_moved` a `Decimal` summed by `action_tallies`'s expression (`_MONEY_MOVED_SQL`).

    A kind the table holds that `ACTIONS` does not name (a newer build's, after a rollback) is counted under its stored word:
    the sentence for it is the page's to word, and a count that dropped it would be a total that is not the sum of its parts.
    The window is refused the way `action_tallies` refuses one."""
    _window_days(since_days)
    rows = conn.execute(
        "SELECT action, count(*), count(*) FILTER (WHERE actor_kind = 'operator' AND actor_login IS NULL), "
        + _MONEY_MOVED_SQL +
        " FROM actions WHERE at >= now() - make_interval(days => %s) GROUP BY action", (since_days,)).fetchall()
    return {"total": sum(int(n) for _kind, n, _nameless, _money in rows),
            "by_kind": {kind: int(n) for kind, n, _nameless, _money in rows},
            "no_name": sum(int(nameless) for _kind, _n, nameless, _money in rows),
            "money_moved": sum((money for _kind, _n, _nameless, money in rows), decimal.Decimal(0))}


def actions_page(conn: Any, *, since_days: int, kind: "str | None" = None, no_name: bool = False,
                 limit: int) -> "list[dict]":
    """`actions_for`'s rows over the last `since_days` days, newest first, at most `limit` (one at least): one `kind` when
    given, only the operator acts that carry no name when `no_name` — the two chips of İşlem geçmişi that are not a kind.

    `kind` IS ANY STORED WORD, not only those of `ACTIONS`: `action_counts.by_kind` counts every kind the table holds (the
    column has no CHECK, so a newer build's kind survives a rollback), and a chip's count must equal its list's length. It is
    an equality filter, bound as a parameter. A `kind` that is not a non-empty string RAISES `ValueError`, which is a
    caller's bug; the route turns an unknown `?kind=` into "all" before it asks."""
    if kind is not None and (not isinstance(kind, str) or not kind):
        raise ValueError(f"a kind is a stored word, not {kind!r}")
    return actions_for(conn, stored_kind=kind, since_days=_window_days(since_days), no_name=no_name, limit=max(1, int(limit)))


def action_tallies(conn: Any, *, since_days: int) -> dict:
    """Whole-fleet counts and money for `actions`, over ONE resolved window — SQL counts and
    sums, never `len(actions_for(...))`, which stops at its `limit` (200 rows by default) and
    would silently undercount a window busier than that (task 2's own report to task 14: "the
    strip's counts should come from SQL counts, not `len(...)`").

    Keys:
    - `actions`: every row `at >= now() - since_days`.
    - `operator_actions` / `operator_installations`: `actor_kind = 'operator'` rows, and the
      DISTINCT installations they touch.
    - `no_name`: the same actor kind with `actor_login IS NULL` — the break-glass password,
      the one door `actions_identity_is_whole` guarantees carries no person.
    - `money_moved`: a `Decimal`, both directions — every balance change these actions
      recorded. `after->>'amount_usd'` on `credit`, AND `approve` (a FUNDED admission: the
      operator handed the installation real money on the spot), AND the console's `top_up`
      — 🔴 BUT ONLY A `top_up` WHOSE PAYMENT WAS CREDITED. That row is written when a
      checkout is STARTED (`console`: "a checkout started, not money landed"), and it was
      summed as it stood: an abandoned checkout of $100 read as $100 of money moved, under
      a tile whose note says "every balance change". The payment's own lifecycle answers
      whether it landed, joined on the transaction id the action carries as `target`; a
      checkout with no payment row, or one still `created`, `completed` or `refused`,
      moved nothing.
      PLUS `after->>'signup_grant_usd'` on `approve` (the automatic signup credit it
      granted, which lands under that second key, never under `amount_usd`). THE TWO NEVER
      DOUBLE-COUNT WITHIN ONE `approve` ROW: `panel._approve` writes a real `amount_usd`
      only for a funded admission and asks for the signup grant only when the form's
      amount is `0` (`panel.py`'s own guard, and `records.approve`'s `elif` beside it), so
      exactly one of the two keys is ever non-zero on a given row (task 14 fix round 1,
      I1 — task 2's original report undercounted a funded admission by reading only the
      second key; both are read now). Both summands are cast to `numeric` in SQL, so the
      total is exact — never a float's rounding.

    A window is required and refused the way every other reader here refuses one: `None`,
    `0`, a negative number or a `bool` all raise, because "all of `actions`, ever" is not the
    question this figure answers.
    """
    _window_days(since_days)
    row = conn.execute(
        "SELECT count(*), "
        "count(*) FILTER (WHERE actor_kind = 'operator'), "
        "count(DISTINCT installation_id) FILTER (WHERE actor_kind = 'operator'), "
        "count(*) FILTER (WHERE actor_kind = 'operator' AND actor_login IS NULL), "
        + _MONEY_MOVED_SQL +
        " FROM actions WHERE at >= now() - make_interval(days => %s)",
        (since_days,)).fetchone()
    return {"actions": int(row[0]), "operator_actions": int(row[1]),
            "operator_installations": int(row[2]), "no_name": int(row[3]),
            "money_moved": row[4]}


def latest_action_for(conn: Any, installation_id: int, actions: "tuple[str, ...]") -> "dict | None":
    """The newest of `actions` on ONE installation, or `None` when no such act is recorded —
    an absence, never an empty act.

    `installation_id` is required and `None` is refused: `actions_for` reads `None` as the
    whole fleet, and one installation's line naming another installation's act would be a
    confident answer about the wrong row.

    `actions` is required too, and an EMPTY one is refused for the same reason: `actions_for`
    reads `()` as every verb — right for a feed — so the newest act of any kind would come
    back as the answer to a question about some particular kind."""
    if installation_id is None:
        raise ValueError("latest_action_for reads one installation; pass its id")
    if not actions:
        raise ValueError("latest_action_for needs to know which acts to look for; "
                         "an empty list would answer with any act at all")
    rows = actions_for(conn, installation_id=installation_id, actions=actions, limit=1)
    return rows[0] if rows else None


def _readable_payload(body: "bytes | None") -> "dict | None":
    """The stored body as a JSON object, or `None` when it cannot be read as one.

    🔴 EVERY FAILURE CAUGHT, AND THE EXCEPTION TUPLE IS `webhook._decide`'s OWN.
    `RecursionError` is in it because `json.loads` raises that — not a `ValueError` — on a
    body nested past the interpreter's limit, which `webhook.py` records as the trigger of
    the one critical its recovery path could not answer; a `UnicodeDecodeError` is the
    non-UTF-8 body that no SQL guard could hold, measured in `db.py` against PG16.
    A `None` here is the honest answer for all of them AND for a body too large to fetch,
    which arrives as SQL `NULL` from the `octet_length` bound rather than as bytes.

    A LIST OR A STRING IS NOT A PAYLOAD EITHER. `json.loads(b'42')` succeeds and answers
    nothing about a pull request, so the type is checked here for `_decide`'s reason —
    `if not isinstance(payload, dict)` is the line it settles `no_trigger` on.
    """
    if body is None:
        return None
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _text_at(payload: dict, *path: str) -> "str | None":
    """A nested value rendered as text, or `None` when the path is absent.

    THE TEXT COMPARISON IS THE ONE THE SQL DID (`->>`), kept so the installation filter and
    the (repo, pr) key answer exactly what they answered before this function stopped
    asking PostgreSQL to parse. `route_of` still does its own typed reads, so nothing here
    decides whether a delivery triggers a review.
    """
    value: Any = payload
    for step in path:
        if not isinstance(value, dict) or step not in value:
            return None
        value = value[step]
    return None if value is None else str(value)


def _routes_to_a_review(body: dict) -> bool:
    """Would the front door have queued a review for this stored `pull_request` body?

    🔴 ASKED BY CALLING THE ROUTER, NOT BY SPELLING ITS PREDICATE AGAIN IN SQL. The
    allowlist (`webhook._decide` step 4) settles a pending installation's delivery
    `not_allowed` BEFORE `route_of` runs at step 6, so the draft and action decisions were
    never made for the rows `release_waiting` promotes. A hand-written
    `action IN (...) AND draft IS DISTINCT FROM 'true'` would be a second authority on
    §4.2's table — and the day `ready_for_review` was added to one of them is the day they
    disagree, in the direction that pays for a review nobody asked for.

    THE IMPORT IS LOCAL BECAUSE `webhook` IMPORTS THIS MODULE. A module-level import here
    is a cycle that fails at interpreter start (`webhook` binds names from a half-built
    `records`), and the alternative — a `wanted=` parameter with a permissive default —
    would be the absent-key-read-as-a-value class arriving where it spends money: a caller
    that forgot the argument would release everything, silently. `webhook.py`'s own
    `reconcile` import is the same shape for the same reason.

    `our_mention=None` IS NOT A GUESS. `route_of`'s third input decides comment events
    only; the `pull_request` branch never reads it, and this function is `pull_request`
    only — which is the very reason `route_of`'s docstring gives for exporting it under a
    public name: a caller asking the same question of a delivery it did not receive.

    A REVIEW AND NOT ANY WORK (`webhook.queues_a_review`, the greeting's question too): a
    retarget queues work that reviews nothing, and a row this function releases is reviewed.
    """
    from diffox.service.webhook import queues_a_review  # noqa: PLC0415 - webhook imports records

    return queues_a_review(body, "pull_request", our_mention=None)


def release_onto_own_key(conn: Any, installation_id: int) -> Optional[int]:
    """What an ALLOWED account held back for its key, released the moment the account stores a key of its own
    (2026-11-26, the last step before the key card opens): `release_waiting`'s count, or `None` for an account that is not
    allowed, whose admission releases instead (`set_status`, `panel`, the gate in `handler`, each asking `held_back`).

    WHY THIS HAND AT ALL: an account admitted with no key keeps what waited as `not_allowed` (`set_status`'s rule), and the key
    is what that wait was for. AND IT IS HOW A HELD PULL REQUEST IS REVIEWED BY ITSELF (step 6): the front door held it
    `no_key`, or the worker did (`hold_for_key`), the note on it promised exactly this, and `release_waiting` reads that state too, by its own rules — one per pull request at its newest routable head, a draft
    or a closed one dropped, for as long as the hold lasts (`lapse_key_holds`). On the caller's transaction, the one that
    stored the key; DOES NOT COMMIT."""
    found = conn.execute("SELECT status FROM installations WHERE installation_id = %s AND uninstalled_at IS NULL",
                         (installation_id,)).fetchone()
    if found is None or found[0] != "allowed":
        return None
    return release_waiting(conn, installation_id)


#: THE STATES A PULL REQUEST WAITS IN FOR ITS ACCOUNT, and the ones `release_waiting` reads and promotes: the allowlist's
#: refusal (`not_allowed`, a pending account) and the front door's hold for the account's own key (`no_key`, an allowed
#: account that stores none, step 6 of the own-key program; and the worker's, `hold_for_key`). ONE TUPLE FOR
#: THE READ AND THE WRITE, so the row chosen and the row promoted cannot be searched in two sets.
HELD_STATES = (STATE_NOT_ALLOWED, STATE_NO_KEY)


def hold_for_key(conn: Any, delivery_id: str, installation_id: int) -> bool:
    """The worker's half of the hold for an account's own key: the delivery a worker refused for the key is
    left `no_key`, as the front door leaves the one it holds, so storing the key releases it by the same rules
    (`release_onto_own_key` → `release_waiting`). Answers whether the row is held now.

    🔴 IT ENDED `done`, AND NO RELEASE READS `done`: the note on the pull request said a key's save would review it by itself,
    and for a delivery whose key was removed between the door and the run, the save released nothing. WRITTEN ON THE
    CLAIM'S OWN TRANSACTION WHILE THE ROW IS THIS WORKER'S (`claimed`), with the installation the hourly release asks by (`release_what_the_key_held`); `queue.release` keeps the state rather than
    writing `done` over it, and hands the attempt back, as a later does (`queue._RELEASE_DONE`). DOES NOT COMMIT."""
    return conn.execute(
        "UPDATE webhook_deliveries SET state = %s, installation_id = coalesce(installation_id, %s) "
        "WHERE delivery_id = %s AND state = %s",
        (STATE_NO_KEY, installation_id, delivery_id, STATE_CLAIMED)).rowcount == 1


def lapse_key_holds(conn: Any, *, days: "int | None" = None) -> int:
    """Settle as `no_trigger` every delivery held for its account's own key (`no_key`) that arrived more than `days` ago
    (`BODY_KEPT_DAYS` unless a caller says), so `forget_old_bodies` forgets its body as it forgets any settled delivery's.
    Answers how many.

    🔴 WITHOUT IT A HOLD KEPT ITS BODY FOR AS LONG AS THE ACCOUNT STORED NO KEY: `no_key` is not a forgettable state, because a
    key's save releases the body whole, so the title, the description and the sender of every pull request an account that
    never adds a key opened stayed as GitHub sent them, with no end. So a hold lasts the house's window for a body: a key
    stored inside it reviews the pull request by itself, as the note on it says, and one stored later reviews what is pushed
    next. `no_trigger` is what an older head a release supersedes already becomes — recorded, nothing to do. A mention held
    for the key, which nothing releases, ends here too. DOES NOT COMMIT."""
    return conn.execute(
        "UPDATE webhook_deliveries SET state = %s, processed_at = now() "
        "WHERE state = %s AND received_at < now() - make_interval(days => %s)",
        (STATE_NO_TRIGGER, STATE_NO_KEY, int(BODY_KEPT_DAYS if days is None else days))).rowcount


def release_what_the_key_held(conn: Any) -> int:
    """What was held for an account's own key, released once that account stores one, by the hourly errand. Answers how
    many deliveries were released: 0 at the cost of one read when nothing is held.

    A KEY'S SAVE RELEASES WHAT WAITED ITSELF (`release_onto_own_key`), so this is the backstop for a hold written after that
    release had already read the table: the front door (`webhook._decide`) or the worker (`hold_for_key`) asked the one gate,
    found no key, and wrote `no_key` while the key was being saved. Only a later save, an admission or a payment reads such a
    row again (`release_waiting`'s callers), and an account that is set up makes none of those, so without this the pull
    request waits for its next push under a note asking for a key the account already stores. EACH ACCOUNT BY THE ONE
    GATE (`held_back`): one that still stores no key keeps what waited. The accounts asked are those with a row held for the
    key now (the installation the front door or the worker wrote on it), allowed and installed. DOES NOT COMMIT."""
    # ONLY THE ACCOUNTS WITH A ROW HELD FOR THE KEY NOW: the front door writes the installation on the row it
    # holds (`webhook._decide`), and so does the worker (`hold_for_key`), so this is one indexed read, and an account whose held heads were released, or settled as
    # superseded, is not asked again — `release_waiting` reads every held row of the table, once per account it is asked of.
    accounts = [int(iid) for (iid,) in conn.execute(
        "SELECT DISTINCT d.installation_id FROM webhook_deliveries d JOIN installations i USING (installation_id) "
        "WHERE d.state = %s AND i.status = 'allowed' AND i.uninstalled_at IS NULL ORDER BY 1",
        (STATE_NO_KEY,)).fetchall()]
    return sum(release_waiting(conn, iid) for iid in accounts if held_back(conn, iid) is None)


def release_waiting(conn: Any, installation_id: int) -> int:
    """Make claimable what the allowlist refused while this installation was `pending`, and what the front door held for
    its own key (`HELD_STATES`; step 6 of the own-key program: the same rules for both, because both are pull requests the
    account was promised a review of once it is let through).

    🔴 ADMISSION RELEASED NOTHING, AND THAT WAS THE PANEL'S ONE JOB. Setting a row to
    `allowed` ran a single UPDATE on `installations` and touched no delivery. Meanwhile
    `not_allowed` is terminal in every direction: `queue.claim_next` selects
    `WHERE state = 'pending'`, `reconcile.UNFINISHED_STATES` excludes it so the stranded
    scan cannot see it, `reconcile._recorded` deliberately does not ask a row's state so
    the redelivery scan counts it handled, and GitHub's own Redeliver reuses the guid and
    lands on `ON CONFLICT DO NOTHING`. The state had a writer and no reader.

    So a stranger's first contact — install, open one pull request, wait — was silence on
    both sides of the admission. It never fired for any installation that existed then:
    each was allowed before it ever sent a `pull_request` delivery.

    ONE PER PULL REQUEST, AT ITS NEWEST HEAD. A branch pushed forty times while waiting
    refused forty deliveries, and releasing all of them buys forty reviews of one branch.
    `DISTINCT ON` keeps the last refusal per (repo, pr); the older ones stay refused,
    which is what they are.

    `pull_request` ONLY. A `@handle` mention is a request made at a moment — replaying one
    from last week answers a question the asker has forgotten, on our bill, and unlike a
    pull request it names no head for a newer delivery to supersede.

    NO NEW CEILING: released deliveries go back through the queue, so the daily cap and
    the auto-pause bound them exactly as they bound anything else.

    THE INSTALLATION COMES OUT OF THE DELIVERY'S OWN BODY, because `webhook_deliveries`
    has no column for it. A release that ignored it would admit one customer and review
    another's private repository.

    🔴 AND WHAT WOULD HAVE TRIGGERED NOTHING IS NOT RELEASED, WHICH THE `state` FILTER
    ALONE COULD NOT SAY. The allowlist runs at step 4 and `route_of` at step 6, so for a
    pending installation the draft/action decision was never made and every `pull_request`
    delivery — a DRAFT, a `labeled`, an `edited` — landed here as an equal candidate. The
    newest per pull request was promoted, cloned, reviewed, CHARGED and commented on: a
    paid review of a draft the design excludes by name. The candidate's stored body now
    goes back through `_routes_to_a_review`, one authority for §4.2's table.

    🔴 THE NEWEST **ROUTABLE** CANDIDATE, AND NOT THE ROUTABILITY OF THE NEWEST CANDIDATE.
    Asking `route_of` about the newest row alone answers a different question than the one
    this function has: "should this DELIVERY be reviewed" is not "is this PULL REQUEST
    reviewable now". A `labeled` arriving after an `opened` says nothing about
    reviewability, and reading it as a refusal let it hide the `opened` behind it forever —
    measured at `freed = 0`, with the greeting's "queued and will be reviewed once yours
    is" already sent and the customer's money already taken. That is this function's own
    defect class arriving from the opposite side: an over-release costs a wrong review, a
    silent UNDER-release costs the review the customer was promised.

    🔴 AND REACHING BACK IS SAFE ONLY WHILE THE PULL REQUEST IS STILL REVIEWABLE, which is
    the whole reason this is not simply "newest routable". On `opened(draft)` →
    `ready_for_review` → `converted_to_draft` the newest routable candidate is
    `ready_for_review`, and releasing it buys A PAID REVIEW OF A DRAFT — the defect above,
    re-entered. So a candidate is dropped when a LATER delivery for its pull request says
    the pull request is no longer reviewable. Both signals come out of the body GitHub
    sent: `pull_request.draft` is `true`, or the action is `closed`. THE DISTINCTION IS
    non-triggering but reviewability-NEUTRAL (`labeled`, `edited`) VERSUS non-triggering
    BECAUSE THE PULL REQUEST BECAME UNREVIEWABLE (`converted_to_draft`, `closed`) — and it
    is drawn from the body's own two fields rather than from a second list of action names,
    which is the authority `route_of` already is.

    🔴 A PULL REQUEST CLOSED WHILE THE ACCOUNT WAITED IS THE SAME RULE, and `route_of`
    could never have said so, because THE CLOSING DELIVERY IS NOT A CANDIDATE. Step 3c
    (`_record_merge`) runs BEFORE the allowlist, `record_merge` finds no review of ours to
    stamp, touches zero rows, and the delivery settles `no_trigger` — so the newest
    `not_allowed` row is still last week's `opened`, and nothing on the worker path asks
    GitHub whether the pull request is still open (`refs/pull/N/head` fetches after a
    merge, `pulls.moved` compares only the head SHA). An org that waited a week got its
    merged pull requests reviewed and billed. The action is read from the BODY and not the
    column, so a delivery refused at step 1 — before step 2 writes `action` — still counts
    as the close it is.

    🔴 NOTHING HOLDS EVERYTHING, AND EVERY HOLD IS ONE PULL REQUEST. Earlier drafts of this
    function made an unreadable body stop EVERY tenant's admission, and each new reason to
    do that became a new way for one row to shut the fleet on a money path. A row that
    cannot be attributed to a pull request is not evidence about one, so it is IGNORED —
    never held — and COUNTED.

    THE THREE IGNORE CLASSES ARE JOURNALLED BY NAME, IN ONE LINE, AT EVERY CALL, and the
    words here are the words that line uses so grepping this prose finds the log:
    `unsigned evidence` (ANY `pull_request` delivery in range refused for its signature —
    the count is not narrowed to closes and drafts, because narrowing it would mean spelling
    their predicate a second time in SQL), `unreadable evidence` (a delivery in range whose
    body would not parse) and `unattributable candidate` (a refused delivery whose own body
    would not parse). The first two read `unmeasured` when there was no candidate to
    suppress and the evidence scan therefore never ran. Zeros are printed too: a line of zeros says
    the scans ran and found nothing, and NO line says this function never reached the end.
    Each of the three can end in one paid review of a pull request that was already shut —
    that is the trade, taken deliberately against a fleet-wide hold, and visible rather
    than discovered.

    WHICH ROW IS EVIDENCE AT ALL IS DECIDED BY `signature_ok`, and that is what closes the
    remote denial of service: `webhook.handle` commits the row BEFORE `_decide` verifies it,
    so anybody who can reach the endpoint can leave a committed `pull_request` row naming
    somebody else's pull request. Only `true` decides; NULL and `false` are a stranger's to
    write and are ignored — and counted, because refusing them is a call and not a
    non-event.

    A ROW THAT PARSES AND DECIDES NOTHING HOLDS ITS OWN PULL REQUEST AND NO OTHER: with
    neither `action` nor `pull_request.draft` present, neither half of reviewability can be
    read — `action` absent hides a close, and an absent `draft` is only informative beside
    an `action` to decide with. It names a repository and a number, so it is scoped; that
    scoping is what makes holding it safe, and what an unreadable body cannot offer.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    # 🔴 PARSED PER ROW IN PYTHON, EVERY FAILURE CAUGHT, AND THAT IS THIS PACKAGE'S OWN
    # ANSWER RATHER THAN A NEW ONE. Three drafts of this function guarded a
    # `convert_from(body, 'UTF8')::jsonb` cast in SQL and each one still had a way to
    # raise: `pg_input_is_valid` answers about the jsonb cast, but `convert_from` is its
    # ARGUMENT and is evaluated first, so bytes that are not valid UTF-8 raise one call
    # deeper and the admission answers 500 instead of releasing. `db.py` had already
    # measured exactly that on PG16 (`convert_from('\xff'::bytea, 'UTF8')` →
    # `invalid byte sequence`), had already tried the SQL guard, and recorded that it
    # "WOULD HAVE FAILED THE DEPLOY" — its `backfill_delivery_installation` reads
    # `delivery_id, body` and parses per row in Python for that reason, twelve lines from
    # here. A PL/pgSQL helper in `schema.sql` was the other candidate and is worse twice
    # over: that file is DDL by its own header, and the deploy skips the schema step only
    # while the wheel's `schema.sql` hashes to what was applied — so a new function there
    # makes the next release migrate, and a failed migration leaves the new wheel against
    # the old schema with this function calling something that does not exist.
    #
    # WHAT THE PER-ROW READ BUYS IS THE WHOLE GATE ARGUMENT, DELETED. There is no set two
    # casting queries have to agree with any more, so no union to get wrong: each row
    # carries its own `signature_ok` and answers for itself.
    #
    # THE ONE COST IS THE TRANSFER, SO IT IS BOUNDED. `octet_length` decides in SQL and an
    # oversized body is never sent: it reads as undecidable rather than being parsed,
    # because a body this large is not a shape GitHub sends for a pull request and
    # spending an admission on it is worse than holding. Admission is a rare human click,
    # so the volume is a few hundred payloads.
    rows = conn.execute(
        "SELECT delivery_id, received_at, signature_ok,"
        "       CASE WHEN octet_length(body) <= %(cap)s THEN body END AS body "
        "FROM webhook_deliveries "
        "WHERE state = ANY(%(refused)s) AND event = 'pull_request' "
        "ORDER BY received_at DESC",
        {"refused": list(HELD_STATES), "cap": PARSEABLE_BODY_BYTES},
    ).fetchall()
    # NO `signature_ok` FILTER ON THE CANDIDATES, AND THE STATE IS WHY. `not_allowed` is
    # written at step 4, BELOW the signature check, so the state already proves the
    # delivery was verified and the column is redundant here — while the column is NULL on
    # every row that predates its migration, so filtering on it silently made legacy
    # refused rows unreleasable: `queue.claim_next` reads `pending` only and `reconcile`
    # excludes `not_allowed`, which is the writer-with-no-reader shape this whole function
    # exists to close, re-entered.
    # 🔴 NOTHING HOLDS EVERYTHING, AND THAT RULE REPLACES FOUR SEPARATE DEFECTS. Every
    # earlier round added a reason to hold every tenant's admission — an unreadable body, a
    # body over the size bound, valid JSON that is not an object — and each one became a
    # new way for ONE row to stop the whole fleet. Fail-closed is right for a row that
    # cannot be ATTRIBUTED TO A PULL REQUEST; it is wrong to then hold a pull request that
    # row says nothing about. So an unattributable row is IGNORED and COUNTED, and the
    # count reaches the journal: it is fail-open in a narrow case, chosen deliberately over
    # a fleet-wide hold, and the number is there so the choice is auditable rather than
    # invisible. A hold now only ever applies to the one pull request whose evidence
    # decided it.
    #
    # COUNTED BY `delivery_id`, ONCE. The candidate scan and the evidence scan overlap —
    # the evidence range covers every state, `not_allowed` included — so a set is what
    # makes the journalled number the number of rows rather than the number of visits.
    unreadable_candidates: "set[str]" = set()
    owed: "dict[tuple, tuple]" = {}
    # THE OLDER HELD HEADS OF EACH PULL REQUEST, which the release below settles: left held, the next call
    # — a second key save, a payment, the hourly release once the flag is off — found the newest of THEM and queued a review
    # of a commit the pull request had already moved past, one older head a call, for every pull request.
    older: "dict[tuple, list]" = {}
    for delivery_id, received_at, signature_ok, body in rows:
        payload = _readable_payload(body)
        if payload is None:
            unreadable_candidates.add(delivery_id)
            continue
        if _text_at(payload, "installation", "id") != str(installation_id):
            continue
        key = (_text_at(payload, "repository", "full_name"),
               _text_at(payload, "pull_request", "number"))
        if key in owed:
            older.setdefault(key, []).append(delivery_id)
            continue
        if _routes_to_a_review(payload):
            owed[key] = (delivery_id, received_at)
    # `None` AND NOT `0`, BECAUSE THE EVIDENCE SCAN MAY NOT RUN AT ALL. It lives under
    # `if owed:` — with no routable candidate there is nothing for a close to suppress —
    # and a zero left over from initialisation would report a measurement nobody took.
    # CLAUDE.md's rule in its own words: a missing measurement is `None`, never `0`.
    unreadable_evidence: "set[str] | None" = None
    dropped_unsigned: "int | None" = None
    if owed:
        # BOUNDED BY THE OLDEST THING ABOUT TO BE RELEASED, and by this installation's own
        # candidates rather than by every refusal in the table: nothing older than the
        # oldest owed candidate can be "later" than any of them.
        since = min(when for _, when in owed.values())
        # 🔴 `signature_ok` IN SQL, AND `IS TRUE` IS THE WHOLE OF RULE 1. NULL is not "not
        # yet". Until 2026-09-14 it was ATTACKER-WRITABLE, because `webhook.handle`
        # INSERTed and COMMITted the row before `_decide` verified anything, so a
        # stranger could POST unsigned JSON naming a victim's repository and pull
        # request number and, if NULL were honoured, hold that customer's release for as
        # long as they kept posting. THE ROUTE NOW VERIFIES BEFORE WRITING, so on the
        # public path a NULL here is not a stranger's forgery — it is a SIGNED delivery
        # whose decision did not land, and the commit-before-verify window below counts
        # it as `dropped_unsigned`. The rule stays fail-closed regardless, as defence in
        # depth for `webhook.handle` called directly: that path still INSERTs and
        # COMMITs the row before `_decide` verifies anything, so it can still be handed a
        # stranger's NULL. The asymmetry decides it either way: a legitimate close
        # becomes `true` inside the same request, and an admission is a human click, so
        # ignoring NULL costs a millisecond-wide race while honouring it hands a stranger
        # an indefinite hold.
        #
        # THE INSTALLATION COLUMN CANNOT SCOPE THIS, AND THAT IS WORTH WRITING DOWN because
        # it is the obvious bound and it is unavailable: `webhook._settle` writes
        # `state, processed_at, last_error` and NOT `installation_id`, so the close that
        # matters — a `pull_request.closed` settled `no_trigger` at step 3c — carries NULL
        # in that column, and scoping on it would drop exactly the evidence this query
        # exists to find. What IS excluded is every other tenant's PROMOTED row, which on a
        # busy box is most of the table: `_queue` fills the column at promotion, so a
        # foreign `done` delivery is `installation_id = <theirs>` and never crosses the
        # wire. Under the rule above no unattributable row is needed at all, so the
        # remainder is bounded by the signature and by `since`.
        evidence = conn.execute(
            "SELECT delivery_id, received_at,"
            "       CASE WHEN octet_length(body) <= %(cap)s THEN body END AS body "
            "FROM webhook_deliveries "
            "WHERE event = 'pull_request' AND signature_ok AND received_at >= %(since)s "
            "  AND (installation_id = %(installation_id)s OR installation_id IS NULL)",
            {"since": since, "cap": PARSEABLE_BODY_BYTES,
             "installation_id": installation_id},
        ).fetchall()
        # 🔴 AND WHAT THE PREDICATE ABOVE EXCLUDED IS COUNTED, BECAUSE A FAIL-OPEN NOBODY
        # CAN SEE IS THE DEFECT CLASS THIS REPOSITORY NAMES MOST. Dropping an unsigned
        # close is the right call (see the asymmetry above) and it is still a call: if
        # those bytes were a real `closed` caught in the commit-before-verify window, the
        # customer pays for a review of a shut pull request and the journal said nothing.
        # COUNTED WITHOUT FETCHING — `count(*)` over the same range and the same
        # installation bound, so the bodies this query refuses to trust never cross the
        # wire just to be tallied.
        dropped_unsigned = conn.execute(
            "SELECT count(*) FROM webhook_deliveries "
            "WHERE event = 'pull_request' AND received_at >= %(since)s "
            "  AND (installation_id = %(installation_id)s OR installation_id IS NULL) "
            "  AND signature_ok IS NOT TRUE",
            {"since": since, "installation_id": installation_id},
        ).fetchone()[0]
        # TWO VALUES AND NOT THREE. An earlier draft read the column as three answers and
        # let NULL hold one pull request; the paragraph above is why that was wrong. Only
        # `true` decides here — the query said so — and everything else is somebody else's
        # to write.
        unreadable_evidence = set()
        unreviewable = []
        for delivery_id, received_at, body in evidence:
            payload = _readable_payload(body)
            if payload is None:
                # ITS OWN CLASS, AND STILL COUNTED ONCE. The evidence range covers every
                # state, `not_allowed` included, so a refused row the candidate scan
                # already tallied would otherwise be tallied twice — the count has to be
                # the number of ROWS. An add-if-absent keeps the classes apart
                # without double counting.
                if delivery_id not in unreadable_candidates:
                    unreadable_evidence.add(delivery_id)
                continue
            if _text_at(payload, "installation", "id") != str(installation_id):
                continue
            pull = payload.get("pull_request")
            pull = pull if isinstance(pull, dict) else {}
            undecidable = not ("action" in payload or "draft" in pull)
            # `is True` AND NOT A TRUTHINESS TEST, which is `route_of`'s own rule for this
            # field in these words: an absent or non-boolean `draft` is not a draft, and
            # the two readers of one field must not disagree about it.
            if (undecidable
                    or pull.get("draft") is True
                    or payload.get("action") == "closed"):
                unreviewable.append((received_at,
                                     _text_at(payload, "repository", "full_name"),
                                     _text_at(payload, "pull_request", "number")))
    else:
        unreviewable = []
    # 🔴 THE WHOLE FAIL-OPEN SURFACE, IN ONE LINE, EVERY TIME. Three separate paths ignore
    # something rather than hold everything, and each one can end in a paid review of a
    # pull request that was already shut: evidence refused for its signature, evidence
    # whose body could not be read, and a candidate whose body could not be read. Ignoring
    # is the deliberate choice — a fleet-wide hold costs every tenant, and each of these
    # costs at most one review — but a choice nobody can see is indistinguishable from a
    # stage that never ran, which is the most expensive defect class in this repository.
    #
    # ALL THREE ARE PRINTED EVEN AT ZERO, so silence never has to be interpreted — and a
    # zero is printed ONLY where a scan actually ran. The two evidence classes read
    # `unmeasured` when there was no routable candidate to suppress, because the scan is
    # under `if owed:` and never happened; the candidate class is always a number, because
    # that scan always runs. No line at all says this function did not reach here. The
    # words are the ones the docstring names, so an operator grepping the prose finds the
    # log.
    print(f"diffox: release_waiting for installation {installation_id} dropped "
          f"{'unmeasured' if dropped_unsigned is None else dropped_unsigned} unsigned "
          f"evidence, "
          f"{'unmeasured' if unreadable_evidence is None else len(unreadable_evidence)} "
          f"unreadable evidence, "
          f"{len(unreadable_candidates)} unattributable candidate(s)", file=sys.stderr)
    if not owed:
        return 0
    # `>=` AND NOT `>`: the question is whether the pull request stopped being reviewable
    # at or after the moment the candidate arrived, and a close standing level with a
    # `synchronize` wins — a closed pull request is not reviewed. Under `>` the tie went
    # the other way and paid for a review of a merged branch, which is the expensive
    # direction. THE TIE GOES AGAINST THE CANDIDATE WHATEVER IT IS, INCLUDING A `reopened`:
    # one that arrives strictly later than its close is released, one that shares a stamp
    # with it is held. Both readings of a tie are guesses; only one of them charges the
    # customer for a review of a branch nobody can see, and a held pull request is one push
    # away from being asked for again.
    held = 0
    for when, repo, pr in unreviewable:
        owed_row = owed.get((repo, pr))
        if owed_row is not None and when >= owed_row[1]:
            del owed[(repo, pr)]
            held += 1
    # WITH THE DENOMINATOR IT WAS COUNTED OVER, because "held 1" said the same thing about
    # one pull request out of one — the customer still waiting — and one out of six, where
    # five went out. Both are derived from `owed` at this point rather than written down:
    # the survivors plus the held are every pull request that had a routable candidate.
    if held:
        print(f"diffox: release_waiting held {held} of {len(owed) + held} owed pull "
              f"request(s) for installation {installation_id}: closed or reviewability "
              f"undecidable", file=sys.stderr)
    if not owed:
        return 0
    releasable = [delivery_id for delivery_id, _ in owed.values()]
    cursor = conn.execute(
        # 🔴 `installation_id` IS WRITTEN HERE TOO, AND LEAVING IT NULL MADE THIS WHOLE
        # FUNCTION A NO-OP FOR THE FAIR CLAIM. `queue.installations_with_pending` only
        # names rows whose `installation_id IS NOT NULL`, so a delivery promoted by an
        # operator ACCEPTING an installation was `pending` and invisible: every worker
        # walked past it forever while the customer saw nothing happen. That is the exact
        # shape of the defect this function was written to close, one column later — the
        # state had a writer and no reader, and now the column did too.
        #
        # THE VALUE IS THE ONE THE ROWS WERE SELECTED BY, and it is worth saying where
        # that now happens: the `waiting` CTE lives in the SELECT above, not in this
        # statement, and `%(ids)s` is the list that CTE produced after routing. So the
        # id written here is still not re-derived — every id in the list came from a row
        # whose body names this installation — but the guarantee is carried by the list
        # rather than by a join this statement can show you. It is sent as a bigint
        # because the column is one.
        #
        # 🔴 AND `state` IS REPEATED HERE BECAUSE THIS IS NO LONGER ONE STATEMENT. The CTE
        # used to select and promote in a single UPDATE, so a second caller arriving at the
        # same moment found no `not_allowed` row and released nothing. Reading the bodies
        # out to ask `route_of` opens a window between the read and the write — two
        # operator clicks, or an "Allow" and a Paddle top-up landing together — and without
        # this test the second writer would push a row that is already `claimed` or `done`
        # back to `pending`, buying the customer's review a second time. Under READ
        # COMMITTED the loser of the row lock re-evaluates this predicate against the
        # committed state and touches nothing, so `rowcount` reports what was actually
        # promoted rather than what was read.
        #
        # `processed_at` BECOMES THE MOMENT IT WAS RELEASED (premium panels S4, Task 6's review): it held the moment the
        # gate refused it, and "stranded" is counted from `reconcile.DUE_SINCE` (which reads it through
        # `reconcile.IN_QUEUE_SINCE`) — so a pull request that waited a day for its account's approval read as stranded
        # the instant it was let through.
        "UPDATE webhook_deliveries "
        "SET state = %(pending)s, installation_id = %(installation_id)s, processed_at = now() "
        "WHERE delivery_id = ANY(%(ids)s) AND state = ANY(%(refused)s)",
        {"pending": STATE_PENDING, "refused": list(HELD_STATES),
         "installation_id": installation_id, "ids": releasable},
    )
    released = cursor.rowcount
    # AND WHAT THEY SUPERSEDE IS SETTLED, ONCE THEY ARE RELEASED: the older held heads of every pull request
    # released here become `no_trigger` — recorded, nothing to do, the state an older push already means — so no later
    # call releases a commit its pull request moved past. Only for the pull requests released: one this call held for a
    # close or a draft keeps every row it had. Under the same `state` guard as the release, for its reason.
    superseded = [row for key in owed for row in older.get(key, ())]
    if released and superseded:
        settled = conn.execute(
            "UPDATE webhook_deliveries SET state = %(settled)s, processed_at = now() "
            "WHERE delivery_id = ANY(%(ids)s) AND state = ANY(%(refused)s)",
            {"settled": STATE_NO_TRIGGER, "refused": list(HELD_STATES), "ids": superseded}).rowcount
        print(f"diffox: release_waiting settled {settled} older held head(s) of the pull request(s) it released for "
              f"installation {installation_id}", file=sys.stderr)
    return released


def _account_id(conn: Any, installation_id: int) -> "int | None":
    row = conn.execute("SELECT account_id FROM installations WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    return None if row is None else row[0]


def _lock_account(conn: Any, installation_id: int, *, account_id: "int | None" = None,
                  exclusive: bool = False) -> None:
    """Keep account money on one meter while an installation changes.

    Ordinary writers share the lock; their review, payment and installation locks guard
    idempotency. Lifecycle changes take it exclusively before moving the meter. A review
    keeps its transaction open through publishing, so serializing unrelated settlements
    here would let a slow GitHub call roll back another worker's completed charge.
    Acquired at settlement, never while the engine runs. Two-int advisory keys occupy
    PostgreSQL's separate key space from the queue's bigint fairness locks.
    """
    if conn.autocommit:
        raise ValueError("account money changes need a transaction, not autocommit")
    account = account_id if account_id is not None else _account_id(conn, installation_id)
    identity = f"account:{account}" if account is not None else f"installation:{installation_id}"
    conn.execute(f"SET LOCAL lock_timeout = {int(RESERVE_LOCK_TIMEOUT_MS)}")
    lock = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    conn.execute(f"SELECT {lock}(%s, hashtext(%s))", (0x4D455445, identity))


#: What the automatic gate writes in `installations.gate_verdict`, and the ONE place the words exist. `handler._admit` writes
#: them and `panel._VERDICT_WORDS` renders them: two hand-kept lists with nothing between them let a rename in one leave the
#: other showing an operator a raw code, with both files' tests green — the reviewer's finding, and `CLAUDE.md`'s rule about
#: a derivation written by hand in several places. `test_the_gate_admits_a_person_not_an_org.py` binds the
#: two ends.
#:
#: THERE IS NO `held:*` VALUE, because the gate holds nothing: every lookup that answers ends in an admission. A row left
#: `pending` with NO verdict is one the gate could not finish, which is a different fact and is why the column stays NULL
#: for it.
VERDICT_NO_SENDER = "admitted_no_credit:no_sender"
VERDICT_ID_MISMATCH = "admitted_no_credit:id_mismatch"
#: THE DEPLOYMENT GRANTS NO CREDIT AT ALL (step 6 of the own-key program): every account's work runs on its own Anthropic
#: key, so the lookup still answers — the installer's age is recorded (`sender_created_at`) — and the verdict says why no
#: credit came, rather than `already_granted`, which would claim a grant that never happened.
VERDICT_OWN_KEY_ONLY = "admitted_no_credit:own_key_only"
#: THE SIGNUP CREDIT'S VERDICTS, WHICH NOTHING WRITES ANY MORE (cleanup 8b of the own-key program): the gate decided the
#: credit with them — granted, already had, an installer too new, the day's budget spent, the OpenRouter tank too low —
#: until no account got one. Rows the gate wrote before still carry them and the operator's panel still says them in words
#: (`panel._VERDICT_WORDS`), so they stay as the column's history, and no writer names them.
VERDICT_ADMITTED = "admitted"
VERDICT_ALREADY_GRANTED = "admitted_no_credit:already_granted"
VERDICT_YOUNG = "admitted_no_credit:young"
VERDICT_BUDGET = "admitted_no_credit:budget"
VERDICT_TANK_LOW = "admitted_no_credit:tank_low"
#: Every value the column can hold: what the gate writes, and what it wrote before.
GATE_VERDICTS = (VERDICT_ADMITTED, VERDICT_ALREADY_GRANTED, VERDICT_YOUNG,
                 VERDICT_NO_SENDER, VERDICT_ID_MISMATCH, VERDICT_BUDGET, VERDICT_TANK_LOW,
                 VERDICT_OWN_KEY_ONLY)


class InstallationRow(NamedTuple):
    """One installation, by name (premium panels S4, Task 3): who it is (`login`,
    `status`, `lang`), when it came and whether it left (`installed_at`, `gone` — `uninstalled_at`), who installed it and
    what the gate said (`sender_login`, `sender_created_at`, `gate_verdict`), its newest review of ALL TIME (`last_review`,
    `None` for one never reviewed — not a window, so "henüz inceleme yok" is true of the account), whether its account
    is counted as internal on Growth (`internal`, `mark_internal`'s mark on this row)."""
    installation_id: int
    login: str
    status: str
    lang: Optional[str]
    installed_at: datetime.datetime
    gone: Optional[datetime.datetime]
    sender_login: Optional[str]
    sender_created_at: Optional[datetime.datetime]
    gate_verdict: Optional[str]
    last_review: Optional[datetime.datetime]
    internal: bool


def installation_rows(conn: Any) -> list[InstallationRow]:
    """Every installation, newest first (the id breaks a tie: rows written in one transaction share its `now()`), IN ONE
    STATEMENT however many there are — a list never asks per row."""
    rows = conn.execute(
        "SELECT i.installation_id, i.account_login, i.status, i.lang, i.installed_at, i.uninstalled_at, "
        "       i.sender_login, i.sender_created_at, i.gate_verdict, max(r.created_at), i.internal_at IS NOT NULL "
        "FROM installations i LEFT JOIN reviews r ON r.installation_id = i.installation_id "
        "GROUP BY i.installation_id ORDER BY i.installed_at DESC, i.installation_id DESC").fetchall()
    return [InstallationRow(int(iid), *rest, bool(internal)) for iid, *rest, internal in rows]


#: THE INSTALLATION A REFUSED DELIVERY NAMES, over the alias `d`: a `bigint`, or NULL for a row the gate did not refuse and
#: for a body that names no number. THE GATE NEVER PROMOTED IT, so its `installation_id` column is NULL and the body is
#: the answer. NESTED `CASE`, NOT `AND`: SQL promises no order for an `AND`'s halves, and `convert_from` raises on bytes
#: that are not UTF-8 (a forged body), so only a `not_allowed` row — written below the signature check — is ever cast.
#: ONE MATCHING, TWO READERS: `waiting_deliveries` (the fleet's waiting count, the head's Onayla) and Teslimatlar's account
#: still waiting for approval (`metrics.deliveries_on`, premium panels S4, Task 17's ruling).
_REFUSED_ID = "convert_from(d.body, 'UTF8')::jsonb->'installation'->>'id'"
REFUSED_INSTALLATION = (f"(CASE WHEN d.state = '{STATE_NOT_ALLOWED}' THEN "
                        f"CASE WHEN {_REFUSED_ID} ~ '^[0-9]{{1,18}}$' THEN ({_REFUSED_ID})::bigint END END)")


def waiting_deliveries(conn: Any, *, installation_id: Optional[int] = None) -> dict[int, int]:
    """`{installation_id: how many deliveries the gate refused}` for every installation still WAITING to be let in — pending
    and installed — with at least one (premium panels S4, Task 3: moved here from `panel._fleet_page`, which reads it). AN
    ABSENT ID HAS NONE: read it with `in`.

    THE INSTALLATION ID LIVES INSIDE THE DELIVERY BODY: `webhook_deliveries` has a column for it, written only when a row is
    PROMOTED — a refused row never was, so for these rows the column is NULL and the body is the answer (a body that names
    no number joins nothing).

    🔴 AND ONLY FOR AN INSTALLATION STILL WAITING. A refused delivery outlives the gate that refused it: one from
    2026-08-26 13:05 — thirty-seven seconds before this service's own installation was allowed, and before
    `release_waiting` existed — read "1 waiting" on an `allowed` row for eight days, and then on an UNINSTALLED one, for
    which no token can ever be minted. Neither is a hand to lend. The join is the filter, so every count read from this
    stops together; the row's own state stays `not_allowed`, which is what happened to it.

    `installation_id` ASKS FOR ONE (premium panels S4, Task 12's review: the Müşteri page's Onayla needs its own account's
    number, not the fleet's): the same count, its join and its filter, for that installation alone.

    THE MATCHING IS `REFUSED_INSTALLATION`, which Teslimatlar reads too (premium panels S4, Task 17's ruling): one way to
    say which account a refused delivery was for."""
    one = "" if installation_id is None else "AND i.installation_id = %s "
    rows = conn.execute(
        "SELECT i.installation_id, count(*) "
        f"FROM webhook_deliveries d JOIN installations i ON i.installation_id = {REFUSED_INSTALLATION} "
        "WHERE d.state = %s AND i.status = 'pending' AND i.uninstalled_at IS NULL " + one +  # noqa: S608
        "GROUP BY i.installation_id",
        (STATE_NOT_ALLOWED,) + (() if installation_id is None else (int(installation_id),))).fetchall()
    return {int(iid): int(n) for iid, n in rows}


def admission_state(conn: Any, installation_id: int, *, lock: bool = False) -> "tuple | None":
    """`(status, sender_id, sender_login)` for the gate, or `None` for a row we never
    recorded — which the caller must treat as an error and not as a stranger.

    `lock=True` takes the row (`FOR UPDATE`) until the transaction ends, so the answer
    cannot change under a decision made on it: the gate reads once WITHOUT the lock
    before its GitHub call — a row lock held across a network call would hold the panel's
    Block button for up to `github.TIMEOUT_S` — and once WITH it, immediately before it
    writes. The reviewer found the window between them: an operator who blocked the
    account while GitHub was answering was overwritten by `approve`.
    """
    if lock:
        _lock_account(conn, installation_id)
    return conn.execute(
        "SELECT status, sender_id, sender_login FROM installations "
        "WHERE installation_id = %s" + (" FOR UPDATE" if lock else ""),
        (installation_id,)).fetchone()


def record_gate_verdict(conn: Any, installation_id: int, verdict: str, *,
                        sender_created_at: "datetime.datetime | None" = None) -> None:
    """Write what the automatic gate decided and when. `sender_created_at` rides along
    when the lookup produced one, and is never blanked by a verdict that did not.

    DOES NOT COMMIT, for `complete`'s reason: the verdict and the status change it
    explains belong in one transaction.
    """
    conn.execute(
        "UPDATE installations SET gate_verdict = %s, gate_at = now(), "
        "  sender_created_at = COALESCE(%s, sender_created_at) "
        "WHERE installation_id = %s",
        (verdict, sender_created_at, installation_id))


def approve(conn: Any, installation_id: int) -> int:
    """The operator's one hand, and the gate's: admit a waiting installation. Answers how many installation rows changed (0 or
    1). The caller releases the waiting deliveries, asking `held_back` first; `set_status` says why it raises.

    NOTHING REACHES THE LEDGER (cleanup 8b of the own-key program): every account's work runs on its own Anthropic key, so an
    admission gives no signup credit and no amount, and starts no meter — the row of zero that once made an approved account
    "counted, and spent" had nothing left to gate once no work waited on a balance.

    🔴 IT ADMITS ONLY WHAT STILL WAITS: `pending` and installed, read by the `UPDATE` itself (a compare-and-set) after the
    account lock (premium panels S4, defect 1). It used to set `allowed` on whatever row it was named, so a stale Onayla
    form, a hand-made POST, a second operator's tab or the automatic gate racing an open dialog admitted a `blocked` or an
    uninstalled installation. Now each answers `0` and writes nothing. A CONCURRENT call waits on the first's row lock and,
    once it commits, re-reads the row under the `WHERE` — `allowed` is no longer `pending` — so the second of two never
    admits (`test_what_changed_page.py::test_two_concurrent_approvals_admit_once`). The guard is the writer's so every door
    gets it — the panel's routes and the gate (`handler._admitted`, which reads the `0`); each caller only turns the refusal
    into words.
    """
    _lock_account(conn, installation_id)
    changed = conn.execute(
        "UPDATE installations SET status = 'allowed' "
        "WHERE installation_id = %s AND status = 'pending' AND uninstalled_at IS NULL",
        (installation_id,)).rowcount
    if not changed:
        return 0
    # The repo diary's backfill starts at admission, whichever way the installation is admitted (see `set_status`). The
    # compare-and-set above moved a `pending` row and nothing else, so every call that reaches here IS a move into
    # `allowed`: v0.110's read of the status before the write, and its guard on it, had nothing left to decide.
    queue_diary_start_on_admission(conn, installation_id)
    return changed


def remember_installation(
    conn: Any,
    installation_id: int,
    *,
    account_login: str,
    account_id: Optional[int] = None,
    sender_id: Optional[int] = None,
    sender_login: Optional[str] = None,
) -> str:
    """Record an installation, or bring a returning one back. Returns its status.

    `sender_id`/`sender_login` name the GitHub USER who clicked "Install" — the person the
    automatic gate looks up (`handler._admit`), and the identity the signup credit was keyed
    on while there was one, because organisations are free to create and people are not.
    Written on INSERT and FILLED but never REPLACED on conflict: the person the row names is
    the one who installed, and a later event on the same id from a second admin
    (`unsuspend`, `new_permissions_accepted`) must not move it onto them — the reviewer's
    finding, against a first draft that let the latest event win. A redelivery that omits the sender erases nothing.

    THE TWO SENDER COLUMNS MOVE AS A PAIR, which the same reviewer found next: COALESCEd
    one at a time, a row holding an id whose event carried no login took the LOGIN from a
    second admin's event and stood as `(99, 'bob')` — an installer no delivery ever named.
    The id is what the person is keyed on, and `sender_id IS NULL` ALONE was not the
    condition, which the round after that found twice: it erased a known login on a
    senderless redelivery, and it left `(99, NULL)` uncompletable by the very person it
    names. So the rule is written as the cases it has to answer, and each is a test:

        stored          arriving         result            why
        (NULL, NULL)    (55, 'bob')      (55, 'bob')       nothing to lose
        (NULL, 'alice') (NULL, NULL)     (NULL, 'alice')   a redelivery erases nothing
        (NULL, 'alice') (55, 'bob')      (55, 'bob')       a named id beats a bare login
        (99,   NULL)    (99, 'alice')    (99, 'alice')     the same person completes it
        (99,   NULL)    (55, 'bob')      (99, NULL)        bob's name never joins 99
        (99, 'alice')   (55, 'bob')      (99, 'alice')     the first installer stays

    🔴 A RETURNING INSTALLATION KEEPS ITS STATUS, AND THAT IS THE SECURITY PROPERTY.
    Uninstalling and reinstalling is something anyone can do without credentials, and if
    it reset the row to `pending` a BLOCKED account would come back looking like a new
    one — an operator working through a list of pending installations would then allow
    it. So `status` is never written here: it is set on INSERT by the column's own
    default and left alone on conflict.

    `uninstalled_at` IS cleared, because that is a fact about the current installation
    and the row now describes a live one again.

    DOES NOT COMMIT, for `complete`'s reason: whatever else the caller is recording about
    this delivery belongs in the same transaction.
    """
    # 🔴 THE STATUS BELONGS TO THE ACCOUNT, NOT TO ONE INSTALLATION OF THE APP. GitHub
    # does not preserve an installation id across uninstall→reinstall: it deletes the
    # installation and issues a NEW one. So `ON CONFLICT (installation_id)` matches
    # nothing and the INSERT takes the column's `pending` default — which defeated the
    # property `webhook` says this function earns ("a BLOCKED account cannot clear itself
    # by reinstalling") and, in the other direction, shut off any admitted customer who
    # reinstalled. Reinstalling is the ordinary thing somebody tries when reviews stop, or
    # when they change which repositories are selected. `account_id` was already stored
    # for exactly this and read by no query in the tree.
    #
    # THE RULE IS ASYMMETRIC AND DELIBERATELY SO — the restrictive status inherits
    # liberally, the permissive one inherits strictly:
    #
    #   `blocked` by account id OR login. A login can be renamed, so matching only the id
    #   would miss a return, and missing one re-admits somebody who was shut off. A false
    #   match costs a wrongly-refused new account, which is a click in the panel.
    #
    #   `allowed` by account id ONLY. GitHub frees a login when an account is deleted, and
    #   inheriting `allowed` through a reused login would hand a stranger somebody else's
    #   paid seat.
    #
    # 🔴 AND THE ROW'S SETTINGS COME BACK WITH ITS STATUS, BECAUSE THE STATUS WAS THE ONLY
    # THING THAT FOLLOWED THE ACCOUNT. This SELECT answered `status` alone, so an
    # `allowed` customer who reinstalled came back admitted — in the deployment's language,
    # under the deployment's ceiling. (It carried the account's balance too, as a transfer
    # pair on the ledger, until nothing was charged: cleanup 8d of the own-key program.)
    #
    # ONE SELECT FOR ALL OF IT, and that is CLAUDE.md's rule rather than a saving: the
    # settings must come from THE ROW THE STATUS WAS INHERITED FROM, and a
    # second query keyed on `account_id` again is a second answer with nothing comparing
    # the two.
    #
    # 🔴 `pr_review_cap` IS ON THIS LIST BECAUSE ZERO IS A POLICY AND NOT AN ABSENCE.
    # `per_pr_cap` resolves NULL to `AUTO_PAUSE_AFTER_REVIEWED_COMMITS` and reads `0` as
    # the customer saying "review nothing automatically, I will ask" — opposite readings
    # through one column. So a reinstall that dropped it would not fall back to a default,
    # it would turn "spend nothing" into "spend on five commits of every pull request".
    # A COLUMN ADDED TO THIS TABLE AFTER THIS CARRY WAS WRITTEN HAS TO JOIN IT: every
    # per-installation choice here is one a customer set and expects to survive the
    # reinstall that GitHub forces on them. `publish_floor` is the one that did not join, for a week, and it
    # left the carry with its surfaces on 2026-10-08. `sensitivity`, `sensitivity_auto` and `sensitivity_manual` left it
    # on 2026-10-27 with the level: a new row carries no
    # level and its columns keep their own defaults. `summary_mode` left the list on 2026-09-21
    # with the setting — nothing ever read it. `default_product` joined on the day it was added
    # (`test_the_DEFAULT_PRODUCT_follows_the_account_too`): a customer who chose diffox ultra keeps it across the
    # reinstall. `change_notes` joined the day it was added too
    # (`test_the_CHANGE_OVERVIEW_switch_follows_the_account_too`): an overview switched off stays off.
    # `quiet_agents` and `agent_preferences` left the list on 2026-11-06 with the agents dial: no review reads them, and
    # the columns wait for their DROP (`schema.sql`, beside them).
    # `person_page_viewers` joined ONE RELEASE AFTER IT WAS ADDED, which is the gap this paragraph is here to stop: the
    # column and its writer landed without this statement, and the reviewer of that release found the list left behind
    # (`test_WHO_ELSE_MAY_OPEN_A_PERSONS_PAGE_follows_the_account_too`). An owner who named a team's lead and
    # reinstalled would have found nobody named, and nothing saying so. It travels as every choice here does: from
    # an `allowed` row matched by the account's id, and never through a login.
    _lock_account(conn, installation_id, account_id=account_id, exclusive=True)
    inherited = conn.execute(
        "SELECT status, installation_id, lang, "
        "       daily_review_cap, weekly_review_cap, pr_review_cap, "
        "       default_product, change_notes, repository_settings, person_page_viewers "
        "FROM installations "
        "WHERE installation_id <> %(id)s AND ("
        # `::bigint` ON EVERY USE, and not decoration: an untyped NULL parameter makes
        # PostgreSQL refuse the statement outright with `could not determine data type of
        # parameter` — the payload really does omit `account_id`, so the NULL case is the
        # ordinary one rather than the edge.
        "      (status = 'blocked' AND (account_login = %(login)s "
        "        OR (%(account_id)s::bigint IS NOT NULL "
        "            AND account_id = %(account_id)s::bigint)))"
        "   OR (status = 'allowed' AND %(account_id)s::bigint IS NOT NULL "
        "        AND account_id = %(account_id)s::bigint)) "
        # `blocked` FIRST when an account matches both ways. The refusal wins a tie,
        # because the cost of the two mistakes is not symmetric either.
        "ORDER BY (status = 'blocked') DESC, installed_at DESC LIMIT 1",
        {"id": installation_id, "login": account_login, "account_id": account_id},
    ).fetchone()

    # 🔴 THE SETTINGS TRAVEL ONLY WITH `allowed`, AND THE ASYMMETRY ABOVE IS THE REASON.
    # `blocked` matches by account id OR LOGIN, and GitHub frees a login when an account
    # is deleted — so a blocked row matched by login alone may belong to somebody else,
    # and copying its language and ceilings would hand a stranger another account's
    # choices. `allowed` matched on `account_id`, which is provably the same
    # account, and those are the choices that account already made.
    carried = inherited and inherited[0] == "allowed"
    row = conn.execute(
        "INSERT INTO installations (installation_id, account_login, account_id, status, "
        "  lang, daily_review_cap, weekly_review_cap, "
        "  pr_review_cap, default_product, change_notes, repository_settings, person_page_viewers, "
        "  sender_id, sender_login) "
        "VALUES (%(id)s, %(login)s, %(account_id)s, "
        # COALESCE, so the column's own default is still what a brand-new account gets.
        "        COALESCE(%(inherited)s, 'pending'), "
        "        %(lang)s, %(daily_cap)s, %(weekly_cap)s, "
        "        %(pr_cap)s, %(product)s, "
        "        %(change_notes)s, %(repository_settings)s::jsonb, %(viewers)s::text[], "
        "        %(sender_id)s, %(sender_login)s) "
        "ON CONFLICT (installation_id) DO UPDATE SET "
        # The login can be renamed on GitHub and the row must follow it, or a human
        # reading this table looks for an account that no longer answers to that name.
        "    account_login = EXCLUDED.account_login, "
        "    account_id = COALESCE(EXCLUDED.account_id, installations.account_id), "
        # The id only ever goes from absent to present; the login follows the id it
        # belongs to. `IS NOT DISTINCT FROM` and not `=`, because the second arm has to
        # answer for two NULL ids without reading NULL as a match on the first arm's case.
        "    sender_id = COALESCE(installations.sender_id, EXCLUDED.sender_id), "
        "    sender_login = CASE "
        "        WHEN installations.sender_id IS NULL AND EXCLUDED.sender_id IS NOT NULL "
        "            THEN EXCLUDED.sender_login "
        "        WHEN installations.sender_id IS NOT DISTINCT FROM EXCLUDED.sender_id "
        "            THEN COALESCE(installations.sender_login, EXCLUDED.sender_login) "
        "        ELSE installations.sender_login END, "
        "    uninstalled_at = NULL "
        # THE SETTINGS ARE NOT IN THE `DO UPDATE`, for the reason `status` is not: a row
        # that comes back under its own id IS this installation, and its own choices are
        # the newer ones. Only a row born here inherits.
        "RETURNING status",
        {"id": installation_id, "login": account_login, "account_id": account_id,
         "sender_id": sender_id, "sender_login": sender_login,
         "inherited": inherited[0] if inherited else None,
         "lang": inherited[2] if carried else None,
         "daily_cap": inherited[3] if carried else None,
         "weekly_cap": inherited[4] if carried else None,
         "pr_cap": inherited[5] if carried else None,
         "product": inherited[6] if carried else None,
         # NULL — on — FOR A ROW BORN WITHOUT A CARRY, the column's own reading and not a default written down.
         "change_notes": inherited[7] if carried else None,
         # GUARDED, NOT DUMPED WHOLE: `json.dumps(None)` is the text `null`, which `::jsonb` stores as a JSON null — a
         # value — where the source row held SQL NULL, nothing chosen.
         "repository_settings": json.dumps(inherited[8]) if carried and inherited[8] is not None else None,
         # NULL — NOBODY — FOR A ROW BORN WITHOUT A CARRY, and for one whose account named nobody: the column's own reading
         "viewers": inherited[9] if carried else None},
    ).fetchone()
    return row[0]


def mark_internal(conn: Any, installation_id: int, internal: bool) -> bool:
    """Count the installation's ACCOUNT as internal on Growth, or as a customer again, and
    answer whether it was marked before (spec 2026-09-21).

    EVERY INSTALLATION OF THE ACCOUNT, IN ONE STATEMENT. Growth reads the mark as "any row of
    the account", so marking one row would do — but unmarking one would not: an older row still
    marked would keep the account internal with nothing on the page saying why. The account is
    `coalesce(account_id, -installation_id)`, Growth's own key, so a row without an account id
    is an account of its own.

    A MARK KEEPS ITS FIRST MOMENT: marking an account that is already marked moves nothing.
    Refuses an installation that is not there by name, as `set_status` does. DOES NOT COMMIT,
    for `remember_installation`'s reason: the audit row belongs in the same transaction.
    """
    row = conn.execute(
        "SELECT coalesce(account_id, -installation_id) FROM installations "
        "WHERE installation_id = %s", (installation_id,)).fetchone()
    if row is None:
        raise UnknownInstallation(installation_id)
    was = conn.execute(
        "SELECT bool_or(internal_at IS NOT NULL) FROM installations "
        "WHERE coalesce(account_id, -installation_id) = %s", (row[0],)).fetchone()[0]
    conn.execute(
        "UPDATE installations SET internal_at = "
        "  CASE WHEN %(on)s THEN coalesce(internal_at, now()) END "
        "WHERE coalesce(account_id, -installation_id) = %(key)s",
        {"on": internal, "key": row[0]})
    return bool(was)


def queue_greeting(conn: Any, installation_id: int, *, body: bytes, action: Optional[str],
                   kind: str, state: str) -> bool:
    """Queue the one `greet` row for a pending installation, from the refused delivery's
    own bytes. Answers whether a row was written.

    TWO GUARDS, ONE ANSWER: the row's id is `greet:<installation id>`, so the primary key
    refuses a second, and the INSERT selects nothing once `greeted_at` is set — a
    greeting posted and then the row deleted by a sweep cannot come back. `kind` and
    `state` are passed in rather than imported: `states.py` is the vocabulary and the
    front door is the one that names them. DOES NOT COMMIT: `_settle` commits.
    """
    cursor = conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
        "  signature_ok, state, installation_id) "
        "SELECT %s, 'pull_request', %s, %s, %s, true, %s, %s "
        "WHERE EXISTS (SELECT 1 FROM installations WHERE installation_id = %s "
        "              AND greeted_at IS NULL) "
        "ON CONFLICT (delivery_id) DO NOTHING",
        (f"greet:{installation_id}", action, kind, body, state, installation_id,
         installation_id),
    )
    return cursor.rowcount == 1


def queue_capped_notice(conn: Any, installation_id: int, *, event: str, body: bytes,
                        action: Optional[str], repo: str, pr: int, kind: str,
                        state: str) -> bool:
    """Queue the one label-only row that tells a pull request its review was refused by
    the daily cap. Answers whether a row was written.

    ONE PER PULL REQUEST PER DAY, by the row's id: `capped:<installation>:<repo>:<pr>:`
    plus the UTC day — the day the cap counts on (`UTC_DAY_START`), so the row and the
    ceiling roll over together whatever zone the session is in. A pull request pushed ten times on a capped day gets one
    job, and the job's notice is deduplicated once more by its marker
    (`comment.post_notice`). `kind` and `state` are passed in for `queue_greeting`'s
    reason. DOES NOT COMMIT: `_settle` commits.

    THE BODY IS THE DAY'S FIRST REFUSED DELIVERY, so the status row lands on that head;
    a later push on the same capped day carries no row of its own and the notice in the
    thread is what explains it. Re-labelling every capped head would be one job per
    push — the shape this function exists to avoid.
    """
    cursor = conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
        "  signature_ok, state, installation_id) "
        "SELECT %s || to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD'), %s, %s, %s, %s, true, %s, %s "
        "ON CONFLICT (delivery_id) DO NOTHING",
        (f"capped:{installation_id}:{repo}:{int(pr)}:", event, action, kind, body, state,
         installation_id),
    )
    return cursor.rowcount == 1


def queue_no_key_notice(conn: Any, installation_id: int, *, event: str, body: bytes,
                        action: Optional[str], repo: str, pr: int, kind: str,
                        state: str) -> bool:
    """Queue the one label-only row that tells a pull request its review waits for the account's own Anthropic key
    (`states.KIND_NO_KEY_NOTICE`, step 6 of the own-key program). Answers whether a row was written.

    ONE PER PULL REQUEST, EVER, by the row's id: `no_key:<installation>:<repo>:<pr>`. `queue_capped_notice`'s shape without
    its day, because a cap opens again tomorrow and a missing key does not: a pull request pushed forty times while the
    account has no key gets one job, and the note's own marker keeps it to one comment (`comment.post_notice`). THE BODY
    IS THE FIRST HELD DELIVERY'S, so the status row lands on that head; a later push carries no row of its own and the note
    in the thread is what explains it. `kind` and `state` are passed in for `queue_greeting`'s reason. DOES NOT COMMIT:
    `_settle` commits."""
    cursor = conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
        "  signature_ok, state, installation_id) "
        "VALUES (%s, %s, %s, %s, %s, true, %s, %s) "
        "ON CONFLICT (delivery_id) DO NOTHING",
        (f"no_key:{installation_id}:{repo}:{int(pr)}", event, action, kind, body, state, installation_id),
    )
    return cursor.rowcount == 1


def _queue_from_a_claim(conn: Any, delivery_id: str, *, event: Optional[str], action: Optional[str],
                        kind: str, body: bytes, state: str, installation_id: int,
                        wait_s: Optional[int] = None) -> bool:
    """One row a worker queues from inside its claim. Answers whether it was written.

    `clock_timestamp()` AND NOT THE COLUMN'S `now()`. A claim's transaction started when the
    claim did — for a head that moved while the engine ran, minutes ago — and `now()` is that
    start, so the row would read as received before deliveries that arrived during the
    review, in a column read as an arrival and ordered on. `kind` and `state` are passed in
    for `queue_greeting`'s reason. DOES NOT COMMIT: the claim's release commits it.

    `wait_s` IS THE ROW'S OWN "NOT YET" (`not_before = clock_timestamp() + wait_s seconds`) and
    `None` leaves the column NULL, "claimable now", which every review row carries.
    `make_interval` is strict, so a NULL wait yields a NULL `not_before` in the same statement.
    """
    cursor = conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
        "  signature_ok, state, installation_id, received_at, not_before) "
        "VALUES (%s, %s, %s, %s, %s, true, %s, %s, clock_timestamp(), "
        "        clock_timestamp() + make_interval(secs => %s::int)) "
        "ON CONFLICT (delivery_id) DO NOTHING",
        (delivery_id, event, action, kind, body, state, installation_id, wait_s),
    )
    return cursor.rowcount == 1


def queue_diary_job(conn: Any, delivery_id: str, *, event: Optional[str], action: Optional[str],
                    kind: str, state: str, body: bytes, installation_id: int,
                    wait_s: Optional[int] = None) -> bool:
    """One repo-diary job row, written by the front door or by a worker. Answers whether it was written.

    `_queue_from_a_claim` UNDER THE DIARY'S NAME, and the one INSERT: `wait_s` (see there) is how
    a job says "not yet". THE ID IS THE JOB: a
    second queue of the same id writes nothing, so each id (`identity.diary_*_id`) spells
    what must run once. DOES NOT COMMIT: the caller's `_settle`, `_queue` or claim release does.
    """
    return _queue_from_a_claim(conn, delivery_id, event=event, action=action, kind=kind, body=body,
                               state=state, installation_id=installation_id, wait_s=wait_s)


def queue_console_job(conn: Any, delivery_id: str, *, event: str, kind: str, body: bytes, installation_id: int) -> bool:
    """One console job row (`ask_store.ask`), `pending` at once. Answers whether it was written.

    `_queue_from_a_claim` under the console's name, as `queue_diary_job` is under the diary's: one INSERT, and THE ID IS
    THE JOB (`identity.console_ask_id`). DOES NOT COMMIT: the request that asked commits the question and its job together.
    """
    return _queue_from_a_claim(conn, delivery_id, event=event, action=None, kind=kind, body=body,
                               state=STATE_PENDING, installation_id=installation_id)


def queue_diary_start(conn: Any, installation_id: int, *,
                      repository_ids: Optional[Sequence[int]] = None,
                      key: Optional[str] = None, everything: bool = False) -> bool:
    """Queue the diary's start for an installation: one for the account (`key=None`) or one per
    `key` (an `installation_repositories` delivery's id, a move back into `allowed`).
    `repository_ids=None` means the repositories the installation reaches and a list names exactly
    those; the two are different questions and a list is never padded into the other. Answers
    whether a row was written.

    WHICH START IS UNCAPPED IS SAID, NOT INFERRED. A start over the installation's repositories
    opens the `diary.BACKFILL_AT_INSTALL` most recently pushed ones that have no backfill yet,
    unless `everything=True` — the front door's answer to an `added` whose list it could not read,
    where the superset is what cannot lose a repository. It used to be read off "keyed and no list",
    which a keyed move back into `allowed` would have read as "every repository". `everything` with
    a list is two answers to one question and is refused.

    The body is `{"installation": {"id": i}, "repositories": [ids] | null, "all": bool}`, which is
    all the start job reads. The event is `diary_start` and not the delivery's own: the row is a
    job and not a copy of a delivery, so no router that reads a GitHub event name can mistake it.
    DOES NOT COMMIT: the caller's `_settle` does.
    """
    if everything and repository_ids is not None:
        raise ValueError("a diary start names its repositories or asks for every one, not both")
    body = json.dumps({"installation": {"id": installation_id},
                       "repositories": None if repository_ids is None else list(repository_ids),
                       "all": everything},
                      separators=(",", ":")).encode()
    return queue_diary_job(conn, diary_start_id(installation_id, key), event="diary_start",
                           action=None, kind=KIND_DIARY_START, state=STATE_PENDING,
                           body=body, installation_id=installation_id)


def queue_diary_start_on_admission(conn: Any, installation_id: int) -> bool:
    """THE DIARY'S START FOR A MOVE INTO `allowed`, through either door (`set_status`, `approve`). Answers whether
    a row was written.

    The account's own start (`diary-start:<i>`) when it has none. When it has one, a block came between: the start
    may have run while the account was blocked and opened nothing (a block leaves diary jobs to stop themselves),
    and ON CONFLICT would make this move start nothing at all. So the move queues a KEYED start, keyed by the moment
    (`allowed-<epoch nanoseconds>`), capped like the first. What the cap counts is `diary_jobs.start`'s: a repository
    that already has a backfill is left alone and does NOT spend it, so after a first start that did run, a move back
    opens up to `diary.BACKFILL_AT_INSTALL` repositories beyond it (the next most recently pushed). A backfill a block
    stopped is the hourly reconcile's to resume (`diary_jobs.resume_stopped_backfills`). DOES NOT COMMIT."""
    if queue_diary_start(conn, installation_id):
        return True
    key = f"allowed-{time.time_ns()}"
    queued = queue_diary_start(conn, installation_id, key=key)
    print(f"diffox: installation {installation_id} is allowed again and its diary start had been queued "
          f"before; {'queued' if queued else 'could not queue'} the start {diary_start_id(installation_id, key)}",
          file=sys.stderr)
    return queued


def queue_missing_diary_starts(conn: Any) -> int:
    """Queue the diary's start for every `allowed`, installed account, and answer how many were new.

    THE ONLY WAY AN INSTALLATION ALLOWED BEFORE THE DIARY EXISTED EVER STARTS: it will not be admitted again, and the
    move into `allowed` is what queues a start otherwise. `queue_diary_start` stays the one writer of the body, and its
    `ON CONFLICT DO NOTHING` on `diary-start:<id>` makes the next hour answer 0. An installation already started, or
    one with a backfill a block stopped, is not this function's: the first says False and the second is
    `diary_jobs.resume_stopped_backfills`'s. DOES NOT COMMIT: the caller's connection does.
    """
    ids = [row[0] for row in conn.execute(
        "SELECT installation_id FROM installations WHERE status = 'allowed' AND uninstalled_at IS NULL "
        "ORDER BY installation_id").fetchall()]
    return sum(1 for installation_id in ids if queue_diary_start(conn, installation_id))


def queue_hand_on(conn: Any, target: ReviewTarget, *, event: str, action: Optional[str],
                  body: bytes, kind: str, state: str) -> bool:
    """Queue the question a moved head's ending does not ask itself: who reviews the head
    that replaced `target.head_sha`. ONE PER LEFT HEAD, by the row's id
    (`identity.hand_on_id`), which is also where the worker reads that head back from; the
    body is the moved delivery's own bytes."""
    return _queue_from_a_claim(conn, hand_on_id(target), event=event, action=action,
                               kind=kind, body=body, state=state,
                               installation_id=target.installation_id)


def queue_follow_up(conn: Any, target: ReviewTarget, *, event: str, action: Optional[str],
                    body: bytes, kind: str, state: str) -> bool:
    """Queue the job that reviews `target.head_sha`, the head that replaced a moved one.
    Answers whether a row was written.

    ONE PER HEAD, by the row's id (`identity.follow_up_id`). The body is the moved delivery's
    own bytes, which name the head that is gone; the id is where the replacing head is read
    back from."""
    return _queue_from_a_claim(conn, follow_up_id(target), event=event, action=action,
                               kind=kind, body=body, state=state,
                               installation_id=target.installation_id)


def queue_redraw(conn: Any, delivery_id: str, *, event: str, body: bytes, installation_id: int, kind: str,
                 state: str) -> bool:
    """Queue the summary's redraw a command asks for (`states.KIND_REDRAW`), as a job of its own: the command's own
    body, which names the pull request, under the id `redraw:<the command's delivery id>`. Answers whether a row was
    written.

    ONE PER COMMAND, so an attempt that comes round again queues nothing new; a job is what makes a redraw GitHub
    refused a failure on a row of its own, tried again on its own, and not a line in the journal under a command that
    has already been answered. DOES NOT COMMIT, for `_queue_from_a_claim`'s reason."""
    return _queue_from_a_claim(conn, f"redraw:{delivery_id}", event=event, action=None, kind=kind, body=body,
                               state=state, installation_id=installation_id)


def greeting_state(conn: Any, installation_id: int):
    """`(status, lang, greeted_at)` for the installation, or `None` for a row that is gone."""
    return conn.execute(
        "SELECT status, lang, greeted_at FROM installations WHERE installation_id = %s",
        (installation_id,)).fetchone()


def mark_greeted(conn: Any, installation_id: int) -> bool:
    """The installation has been spoken to (or was admitted before it could be). Once."""
    cursor = conn.execute(
        "UPDATE installations SET greeted_at = now() "
        "WHERE installation_id = %s AND greeted_at IS NULL", (installation_id,))
    return cursor.rowcount == 1


def forget_installation(conn: Any, installation_id: int) -> bool:
    """Mark an installation uninstalled. Returns whether a row was there to mark.

    🔴 THE ROW IS KEPT. Deleting it would erase a `blocked` status — the one thing in
    this table that exists to survive the account's own actions — and would also throw
    away the `installed_at` an operator uses to tell a returning customer from a new one.
    The App can mint no token for an uninstalled installation, so the queued work is
    already dead; what must not die with it is the record of who this was.
    """
    _lock_account(conn, installation_id, exclusive=True)
    cursor = conn.execute(
        "UPDATE installations SET uninstalled_at = now() "
        "WHERE installation_id = %s AND uninstalled_at IS NULL",
        (installation_id,),
    )
    # THE ROW IS KEPT AND THE KEY IS NOT. An account that removed the App left a secret of
    # its own here (`provider_keys`), and what the docstring above keeps is a record of who
    # this was, which a key is no part of. Unconditional, so a second uninstall event for an
    # id already marked still leaves nothing behind.
    conn.execute("DELETE FROM provider_keys WHERE installation_id = %s", (installation_id,))
    return cursor.rowcount == 1


#: What `reviews.key_owner` says of a review that ran on its installation's own key. The operator's
#: is NULL there: "nobody's but ours" is the case every row before this column already was.
KEY_OWNER_CUSTOMER = "customer"


def keep_provider_key(conn: Any, installation_id: int, *, provider: str, sealed: str, tail: str,
                      by_id: "int | None" = None, by_login: "str | None" = None) -> bool:
    """Store an installation's own provider key, SEALED (`service/vault.seal`), in place of any it
    had. `False`, and nothing stored, for an installation that is unknown or has removed the App.

    NEVER THE KEY ITSELF: the column's CHECK refuses a value that is not a seal, so a caller
    that skipped the vault gets a constraint error and not a secret in the clear.

    🔴 THE INSTALLATION'S ROW IS READ `FOR SHARE` FIRST, and that is the whole reason this is
    two statements. `forget_installation` marks the row and then deletes the key; a save whose
    check read the row a moment before that mark committed would write a key the uninstall has
    already swept past, and nothing would ever delete it. Holding the row shared makes the two
    take turns: the save waits for the uninstall and then finds no installed row, or the
    uninstall waits for the save and deletes what it wrote. The wait is bounded like every
    lock here, and past the bound this RAISES `psycopg.errors.LockNotAvailable`, which the
    caller answers by asking the person to try again.
    """
    if conn.autocommit:
        raise ValueError("storing a key needs a transaction, not autocommit")
    conn.execute(f"SET LOCAL lock_timeout = {int(RESERVE_LOCK_TIMEOUT_MS)}")
    installed = conn.execute(
        "SELECT 1 FROM installations WHERE installation_id = %s AND uninstalled_at IS NULL FOR SHARE",
        (installation_id,)).fetchone()
    if installed is None:
        return False
    conn.execute(
        "INSERT INTO provider_keys (installation_id, provider, sealed, tail, set_by_id, set_by_login) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (installation_id, provider) DO UPDATE SET "
        "  sealed = EXCLUDED.sealed, tail = EXCLUDED.tail, set_at = now(), "
        "  set_by_id = EXCLUDED.set_by_id, set_by_login = EXCLUDED.set_by_login",
        (installation_id, provider, sealed, tail, by_id, by_login))
    return True


def forget_provider_key(conn: Any, installation_id: int, *, provider: str) -> bool:
    """Delete an installation's stored key. Returns whether there was one."""
    return conn.execute("DELETE FROM provider_keys WHERE installation_id = %s AND provider = %s",
                        (installation_id, provider)).rowcount == 1


def provider_key_shown(conn: Any, installation_id: int, *, provider: str) -> "tuple[str, Any, str | None] | None":
    """`(last four characters, when it was stored, who stored it)` for the page that says which
    key an installation has, or `None` for none. THE SEAL IS NOT READ HERE: the process that
    draws that page cannot open one and is handed nothing to try."""
    return conn.execute("SELECT tail, set_at, set_by_login FROM provider_keys "
                        "WHERE installation_id = %s AND provider = %s", (installation_id, provider)).fetchone()


#: WHERE AN INSTALLATION'S STORED KEY IS FOUND, for one installation (`sealed_provider_key`) and for a list at once
#: (`own_keys_stored`), so the two cannot disagree about which keys count: one for the provider, through
#: the installation's row, and none for an account that removed the App. `{installation}` is the installation it is asked
#: of; the provider is the statement's next parameter.
_STORED_KEY = ("FROM provider_keys k JOIN installations i USING (installation_id) "
               "WHERE k.installation_id = {installation} AND k.provider = %s AND i.uninstalled_at IS NULL")


def sealed_provider_key(conn: Any, installation_id: int, *, provider: str) -> "str | None":
    """An installation's stored key, still sealed, for the worker that will open it; `None`
    when it has given none. Read through the installation's row, so an account that removed
    the App answers `None` whatever is left in the table."""
    found = conn.execute("SELECT k.sealed " + _STORED_KEY.format(installation="%s"),
                         (installation_id, provider)).fetchone()
    return None if found is None else found[0]


#: THE PROVIDER AN ACCOUNT'S OWN KEY IS STORED FOR, read off the vault's one table (`vault.PROVIDERS`) HERE AND NOWHERE
#: ELSE: the worker opens the key for it (`handler._OWN_KEY_PROVIDER`), the card stores it (`console._KEY_PROVIDER`) and
#: every gate asks `holds_own_key`, all three this one name, so they search one set. Taken apart into exactly one: a
#: second provider fails here at import, because the card, the check and the review each know one.
(OWN_KEY_PROVIDER,) = _KEY_PROVIDERS


def holds_own_key(conn: Any, installation_id: int) -> bool:
    """Whether the installation stores a key of its own: the seal the worker opens (`handler._own_key`), asked and NOT
    opened — one read, no private half, so the front door can ask it as well as the worker. THE ONE QUESTION every gate
    and every admission asks of an own key (`held_back`), so none of them derives the provider again."""
    return sealed_provider_key(conn, installation_id, provider=OWN_KEY_PROVIDER) is not None


def holding_own_keys(conn: Any, installation_ids: Iterable[int]) -> set[int]:
    """`holds_own_key` for a list at once, in one statement over the same rows (`_STORED_KEY`): the installations among
    `installation_ids` that store a key of their own: the account menu's and Hesaplarım's one read of it (step 6 of the
    own-key program). It is `own_keys_stored`'s set, so the two cannot disagree."""
    return set(own_keys_stored(conn, installation_ids))


def own_keys_stored(conn: Any, installation_ids: Iterable[int]) -> "dict[int, Any]":
    """When each of `installation_ids` that stores a key of its own stored it (`provider_keys.set_at`), in one statement over
    `holds_own_key`'s rows (`_STORED_KEY`): the operator's Müşteriler draws the day beside the key, and its Anahtarsız chip
    and Özet's "anahtar eklemedi" count the accounts this leaves out (step 6 of the own-key program, PR 4). An installation
    with no key, or one that removed the App, is absent — never a `None` that would read as a key of unknown age."""
    ids = sorted({int(i) for i in installation_ids})
    if not ids:
        return {}
    rows = conn.execute("SELECT k.installation_id, k.set_at " + _STORED_KEY.format(installation="ANY(%s)"),
                        (ids, OWN_KEY_PROVIDER)).fetchall()
    return {int(iid): set_at for iid, set_at in rows}


#: WHY A PIECE OF AI WORK IS HELD BACK, `held_back`'s answer: the account stores no Anthropic key of its own. A word of the
#: record and never of a reader: each caller says it in its own surface's words (the pull request's note, the console's
#: refusal, the journal).
HELD_NO_KEY = "no_key"


def held_back(conn: Any, installation_id: int, *, own_key: "bool | None" = None) -> "str | None":
    """THE ONE GATE OF AN ACCOUNT'S AI WORK, AND THE ANSWER IS WHY: `HELD_NO_KEY`, or `None` for work that runs (step 6 of
    the own-key program, 2026-11-27; it replaced `short_of_money`, which answered for the balance).

    EVERY DOOR ASKS IT, so none of them derives the answer again (CLAUDE.md: a gate and the value it selects search one set):
      - a review, at the worker before the clone and again where the spend is reserved (`handler._refuse_if_capped`), and
        at the front door, which holds a pull request for the key (`webhook._decide`) and whose note job asks again
        before it speaks (`handler._say_no_key`);
      - a console question (`ask_writes.ask`, either console's door) and a code scan (`console`, `scan_writes`), and the
        scheduled scan's run (`code_scan_store.queue_due`), and each
        again at its worker before the first model call (`ask_job.run`, `code_scan_job.run`; 2026-12-08), where a key
        removed since the work was asked for ends it unanswered instead of on the worker's key;
      - every admission, which releases what waited only onto work that can run: `set_status`, `panel`'s approval and the
        gate's admission (`handler._admitted`);
      - the hourly release of a hold a key's save missed (`release_what_the_key_held`);
      - the repo diary's summaries and their catch-up (`diary_summary_job.facts_of`, `diary_store.installation_awaiting_summaries`).
    `test_one_gate_holds_keyless_work.py` enumerates them from the source.

    `own_key` is whether THIS work runs on the account's own key, when the caller already knows (the worker after it
    resolved the key); `None` asks the seal the work's key is resolved from (`holds_own_key`), unopened, so the front door
    can ask it too. NOTHING IS CHARGED (cleanup 8d of the own-key program), so no balance gates any of it, and the operator's
    key never runs for an account that stores none. A stored key that turns out unusable when the work runs is the work's
    own ending (`handler._key_refused`), never a fall back to the operator's key."""
    keyed = holds_own_key(conn, installation_id) if own_key is None else own_key
    return None if keyed else HELD_NO_KEY


def ran_on_own_key(conn: Any, review_id: str) -> bool:
    """Whether the review's run spent its account's own key: `reviews.key_owner`, which the run writes where its spend is
    reserved (`handler._review_in`), before it posts the placeholder an ending rewrites. So an ending that rewrites that
    placeholder (`handler._give_up`) asks the row and not the account: the run the placeholder announced is the one whose
    words it says (step 6 of the own-key program). `False` for
    the operator's NULL and for a row that is not there."""
    found = conn.execute("SELECT key_owner FROM reviews WHERE review_id = %s", (review_id,)).fetchone()
    return found is not None and found[0] == KEY_OWNER_CUSTOMER


#: The `findings` columns a capture row fills, in the order the INSERT names them.
#: `seq` is a `bigserial` and `review_id` comes from the SERVICE, so neither is here.
_FINDING_COLUMNS = (
    "fingerprint", "file", "line", "anchor_end_line", "anchor_quote_sha", "category",
    "lens", "severity", "evidence_class", "confidence", "self_confidence",
    # THE PROBABILITY THE PUBLISH RULE DECIDED BY (`Finding.selection_p`), NULL where no selector ran.
    "select_p",
    "contributing_lenses", "trace_stages", "published",
    # THE TEXT, FOR A HELD FINDING ONLY — see the column's note in `schema.sql`. A
    # published finding's three fields are written as NULL: its words are on GitHub.
    "claim", "failure_scenario", "fix",
    # WHY A HELD FINDING WAS HELD (one of `HELD_REASONS`), from `held_reason`
    # — what the console's Findings page and review page say for the row. NULL for a
    # published finding; the service's own holds later write theirs (`DECLINED`, `STOOD_DOWN`)
    # on rows the engine published.
    "held_by",
)

#: What kept a finding off the pull request, read off the steps the corridor stamped
#: (`held_reason`). `refuted`: a second check withdrew the claim — the corridor's verdict, or the
#: repository check's confirmed refutation (a failed `REPO_CHECK` step) — so the console never offers it
#: for publishing (`offered_for_publishing`); every other reason
#: means the finding stands and a gate only kept it off, so it is offered.
#:
#: - `duplicate` — it lost to a near-duplicate: a `-dedup` id, or a failed `DEDUP`,
#:   `CLAIM_OVERLAP` or `JUDGE_DEDUP` step;
#: - `floor` — the installation's publishing floor, retired with its surfaces on 2026-10-08; stored rows still read;
#: - `sensitivity` — the installation's raised sensitivity (`calibrate/sensitivity.py`): its probability cleared the
#:   product's own bar and not the customer's — a failed `SENSITIVITY` step;
#: - `scope` — it names no line the change touched: a failed `K0`, unanchored or anchored
#:   outside every changed range ("out of scope != claim is false", `learn/capture.py`);
#: - `agreement` — one agent raised it and the corridor's agreement floor wants two: a failed
#:   `FLOOR` step that ENDS the trace (the stage's name is the corridor's, the reason's is the
#:   reader's) — a deferred finding the corridor went on to verify is held by what came after;
#: - `unverified` — its check never came back: a failed `ERROR` step;
#: - `confidence` — the product's own bar (2026-10-08): the selector, the last stage, scored it at or below its
#:   threshold — a failed `F2_SELECT` step that ENDS the trace, in the words
#:   `calibrate/f2_select.below_the_bar_reason` wrote (`govern/trace_words.is_below_the_bar` reads them). "Not sure
#:   enough to post", where it used to read "kept the review short";
#: - `budget` — what is left, which is the ranker's cut (`calibrate/rank.py` stamped no step) and the selector's budget
#:   and window.
#:
#: THE STAGES NAMED ABOVE WERE THE LENS ENGINE'S, deleted on 2026-11-24. Every reason stays, for the stored rows that
#: carry them.
HELD_REASONS = ("budget", "confidence", "floor", "sensitivity", "duplicate", "refuted", "agreement", "scope",
                "unverified")

#: The steps whose failure means the finding lost an election to a near-duplicate.
_DUPLICATE_STAGES = frozenset({"DEDUP", "CLAIM_OVERLAP", "JUDGE_DEDUP"})


def offered_for_publishing(held_by: Any) -> bool:
    """May the console offer this held finding for publishing? Everything but a refutation.

    🔴 THE RULE WAS WRITTEN AND NEVER KEPT: the note above said a refuted claim is never
    published on request, while both pages drew "Publish" under every held row with text and
    the route posted whatever it was asked to — so a manager could put, under the App's name,
    a claim the product's own verifier took back. The rule has one half left, this one, which the
    operator's pages read (`NOT_REFUTED` is its SQL spelling); `test_publish_held_finding.py` holds it
    to a table written by hand rather than to its own output.
    """
    return held_by != "refuted"


def held_reason(row: dict) -> Optional[str]:
    """Why an unpublished capture row was held — one of `HELD_REASONS` — or `None` for a
    published one. ONE DERIVATION: the `findings.held_by` column and the zero-published
    sentence's count (`handler._held_by_you`) both read this, so the pull request
    and the console cannot disagree about why a finding was held.

    THE ORDER. The verdict first, and the repository check's refutation with it: a claim a second
    check took back is the strongest thing the record knows about a finding, whatever else held it.
    Then the installation's sensitivity:
    its step is stamped only on a finding whose probability the product's own bar let through,
    so whatever its trace says before it — a near-duplicate the selector re-admitted, a line the
    scope check put out that the selector brought back — the setting is the first thing that
    kept it off (the final review of the sensitivity, 2026-10-08). Then the duplicate and the
    installation's floor, as before. What the installation's own settings held — its
    sensitivity, and the floor it replaced — is a count the summary says (`s.held_more` / `s.held_all`,
    `handler._held_by_you`), so a row either stamped is counted there. Then the step that ENDED
    the finding's path: the scope check, a check that died, the agreement floor when nothing ran
    after it, the selector's own threshold (`confidence`); a deferred finding the corridor
    verified anyway and whose check then died reads `unverified`, because a second agent is not
    what kept it off. Settled by replaying this rule against the one before it over the stored
    captures, twice — on 2026-09-23, and on 2026-10-08 for
    `confidence`: every row that changed was a `budget` whose last step names the new reason, and
    no other row moved.
    """
    if "published" not in row or row["published"] is not False:
        return None
    finding = row["finding"] if isinstance(row.get("finding"), dict) else {}
    if str(finding.get("verdict") or "").lower() == "refuted":
        return "refuted"
    trace = row["trace"] if isinstance(row.get("trace"), list) else []
    failed = {step.get("stage") for step in trace
              if isinstance(step, dict) and step.get("passed") is False}
    # THE REPOSITORY CHECK'S REFUTATION, BESIDE THE VERDICT: the same fact from a later stage, and since 2026-10-26 the reason
    # such a finding is unpublished at all (`review._assemble`: it is posted nowhere). Held as `refuted`, so it is never
    # offered for publishing, and none of the customer's own holds counts it.
    if "REPO_CHECK" in failed:
        return "refuted"
    # THE INSTALLATION'S SENSITIVITY, read from the step the selector stamped when only the customer's setting held a
    # finding — its probability above the arm's own threshold and at or below the tier's (`calibrate/sensitivity.py`).
    # A finding the product's own bar held keeps `budget`, so "your setting held it" and "the product would not have
    # posted it either" stay two answers. SECOND ONLY TO THE VERDICT, for the docstring's reason.
    if "SENSITIVITY" in failed:
        return "sensitivity"
    fid = str(row.get("finding_id") or finding.get("id") or "")
    if re.search(r"-dedup\d+$", fid) or failed & _DUPLICATE_STAGES:
        return "duplicate"
    # THE INSTALLATION'S FLOOR, read from the step `calibrate/publish_floor.py` stamped and never
    # from severity: a finding the floor did not hold keeps its own reason whatever its
    # severity says.
    if "PUBLISH_FLOOR" in failed:
        return "floor"
    if "K0" in failed:
        return "scope"
    if "ERROR" in failed:
        return "unverified"
    # THE AGREEMENT FLOOR HELD IT ONLY IF NOTHING RAN AFTER IT. When nothing corroborated
    # survived, the corridor verified the deferred pool anyway (`verify/corridor.py`), and such a
    # finding kept its failed `FLOOR` step on its way to being published — the stored captures
    # carry published rows with one — or to whatever held it later: a check that died, the
    # ranker's cut.
    steps = [step for step in trace if isinstance(step, dict)]
    if steps and steps[-1].get("stage") == "FLOOR" and steps[-1].get("passed") is False:
        return "agreement"
    # THE PRODUCT'S OWN BAR (2026-10-08): the selector ended the path at its threshold — not its budget, not its
    # window, which keep `budget`. Read through the module the selector wrote the reason with, so the two could not drift
    # (the selectors went with the lens engine on 2026-11-24; the stored rows they held are read here still).
    from diffox.govern.trace_words import F2_SELECT_STAGE as SELECTED, is_below_the_bar  # noqa: PLC0415
    if (steps and steps[-1].get("stage") == SELECTED and steps[-1].get("passed") is False
            and is_below_the_bar(steps[-1].get("reason"))):
        return "confidence"
    return "budget"

#: How long a held finding's text is kept so it can still be published from the console.
#: Thirty days, which the console states to the customer (a review's "Kept text" box, the
#: overview, the publishing floor's help); the privacy page named the same span until it
#: was cut to a short form that names none.
#: `forget_held_text` is the purge, on the reconcile timer.
HELD_TEXT_DAYS = 30


def _anchor_quote_sha(anchor: dict) -> Optional[str]:
    """The hash of the quoted evidence, or None when there is no quotation.

    The prose never lands — `schema.sql` argues that at length, and the quotation
    survives only as this hash because equality is the whole of what `_same_quotation`
    and `_same_code` ask of it.
    """
    if "existing_code" not in anchor:
        return None
    quote = anchor["existing_code"]
    if not isinstance(quote, str) or not quote:
        return None
    return hashlib.sha256(quote.encode("utf-8")).hexdigest()


def without_nul(value: Any) -> Any:
    """`value` with every NUL byte gone from every string in it, however deep.

    🔴 ONE NUL COST A REVIEW TWICE AND LEFT ITS STATUS TURNING FOR GOOD (2026-09-06).
    A model wrote `\\u0000` inside a finding's text; `json` reads that
    as a real NUL; PostgreSQL refuses it in `text` and in `jsonb` alike — "text fields
    cannot contain NUL (0x00) bytes" — so `record_findings` raised, in front of the post,
    the delivery went back to `pending`, the whole review ran again for the same NUL, and
    the retry guard then gave up with the placeholder saying it would retry and the
    ledger saying it was paid. Nothing a finding says needs a NUL; a reader never sees
    one; the record refuses one. So it is dropped here, at the boundary that refuses it,
    and `handler._keep_findings` journals how many rows carried one.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: without_nul(v) for k, v in value.items()}
    if isinstance(value, list):
        return [without_nul(v) for v in value]
    return value


def finding_row(row: dict, *, review_id: str) -> tuple:
    """One capture record, flattened to the `findings` columns.

    🔴 `review_id` IS THE CALLER'S AND NEVER `row["review_id"]`. A capture row carries
    the ENGINE's review id — a hash of the diff — and `findings.review_id` is a foreign
    key to `reviews`, whose id the front door derives from the delivery. The two are
    different hashes of different things and CANNOT be equal, so copying the field out
    of the row would fail the key on every insert. This repository has already paid for
    that confusion once, in a test fixture where both sides read `'rid-1'` and agreed.

    Rule 3 throughout: every read is `in`, never `.get(x) or default`. A finding with no
    `confidence` was never asked; one with `0.0` was asked and answered "certainly not",
    and a default would print the second when the first is true. Measured on the stored
    artifacts: 3997 of 4001 rows carry `self_confidence`, `evidence_class` and
    `contributing_lenses` — so the four that do not are the case this handles, not a
    hypothetical.
    """
    row = without_nul(row)
    finding = row["finding"] if "finding" in row else {}
    anchor = finding["anchor"] if "anchor" in finding and isinstance(
        finding["anchor"], dict) else {}
    trace = row["trace"] if "trace" in row else []

    def field(source: dict, name: str) -> Any:
        return source[name] if name in source else None

    return (
        # NULLABLE ON PURPOSE: `learn/capture.py` records `fingerprint: None` for a
        # finding that never anchored. There is no honest cross-run identity for it, and
        # an invented one would attach one unanchored finding's history to another.
        field(row, "fingerprint"),
        field(finding, "file"),
        field(finding, "line"),
        field(anchor, "end_line"),
        _anchor_quote_sha(anchor),
        field(finding, "category"),
        # THE TITLE, NOT THE KEY: the reactions tally, the held worklist's chips and the
        # console's agent rows are all keyed by the lens title (`comment/badges.AGENTS`),
        # and several finder lenses share the key `correctness` (`learn/capture.py` says
        # why the title is the one to group by). A row written before titles existed
        # keeps its key, which `badges.lens_label` still resolves. A folded call's finding
        # names its MEMBER (`models.Finding.hunt`), which `reader_lens` puts first.
        reader_lens(field(finding, "hunt"), field(finding, "lens_title"), field(finding, "lens")),
        field(finding, "severity"),
        field(finding, "evidence_class"),
        field(finding, "confidence"),
        field(finding, "self_confidence"),
        # THE SAME POSITION AS IN `_FINDING_COLUMNS`, which the INSERT pairs with this tuple by hand
        # (`test_the_INSERT_NAMES_EACH_COLUMN_OVER_THE_VALUE_IT_HOLDS`).
        field(finding, "selection_p"),
        json.dumps(field(finding, "contributing_lenses")),
        # `stage:passed` pairs and no prose. Before this existed no artifact could say
        # WHICH gate absorbed a finding, and `dedup_cluster` and `claim_overlap` were
        # indistinguishable inside the largest pool in the funnel.
        json.dumps([
            {"stage": field(step, "stage"), "passed": field(step, "passed")}
            for step in trace if isinstance(step, dict)
        ]),
        bool(row["published"]) if "published" in row else False,
        *_held_text(finding, published=bool(row["published"]) if "published" in row else False),
        held_reason(row),
    )


def _held_text(finding: dict, *, published: bool) -> tuple:
    """`(claim, failure_scenario, fix)` for a finding the gate held back; three `None`s
    for a published one. The split is the whole privacy argument: what is on the pull
    request is not kept here, what is not on the pull request is kept for thirty days so
    the customer can put it there."""
    if published:
        return (None, None, None)
    return tuple((finding[name] if isinstance(finding.get(name), str) and finding[name].strip() else None)
                 for name in ("claim", "failure_scenario", "fix"))


def forget_held_text(conn: Any, *, days: int = HELD_TEXT_DAYS) -> int:
    """Wipe the text of held findings older than `days`; how many rows were wiped.

    ON THE RECONCILE TIMER, hourly, so the thirty days the console states are
    thirty days and not "until the next release". Keyed on the REVIEW's `created_at`,
    which is when the text was written.

    🔴 IT REACHES EVERY FIELD THE WRITER WRITES, WHICH `f.claim IS NOT NULL` DID NOT.
    `_held_text` keeps each of the three on its own test, so a finding whose `claim` is
    blank and whose `fix` is not lands as `(NULL, NULL, '…')` — and a purge selecting on
    `claim` alone left that prose on disk for good, past the thirty days the console
    states. AN OPEN SHAPE WITH NO MEMBER, on a reading of 2026-09-07 over 138 stored
    capture files: 0 of 31,804 findings carry a blank claim, and the
    schema requires `claim` while setting no `minLength`. It is closed anyway because the
    cost of being wrong is one-directional — a promise to the customer, and one predicate.

    NOT EVERY READER OF THESE COLUMNS IS WRONG TO ASK `claim IS NOT NULL`, so none was
    widened to match: a reader of held findings answers what has text to be shown. This one is different because its subject is bytes on disk rather than what
    can be shown."""
    return conn.execute(
        "UPDATE findings f SET claim = NULL, failure_scenario = NULL, fix = NULL "
        "FROM reviews r WHERE r.review_id = f.review_id "
        "AND num_nonnulls(f.claim, f.failure_scenario, f.fix) > 0 "
        "AND r.created_at < now() - make_interval(days => %s)", (int(days),)).rowcount


def _severity_sql(word: str) -> str:
    """`lower(btrim(f.severity)) IN ('critical', 'high', 'error', 'blocking')` — the rows a customer
    word selects, over `findings f`, with the keys `badges.stored_severities` built.

    THE COLUMN IS NORMALISED AS `badges.severity_key` NORMALISES WHAT THE PILL READS (fix round 1,
    M1): the pill drew `HIGH` as blocking while this matched only the exact stored spelling, so
    that row had a pill no chip, filter, count or category counted. Nothing writes such a spelling
    today — `finding_row` stores the enum's `.value` — but a pill and a count are one question.

    LITERALS AND NOT A PARAMETER, so `console._REVIEW_COLUMNS` stays a parameterless fragment its
    callers concatenate in front of their own `%s` arguments. Safe only for a value this has
    checked: each is a key of the word function's domain, and anything that is not bare lowercase
    letters raises here, at import, rather than reaching a query unquoted."""
    values = stored_severities(word)
    unsafe = [value for value in values if not re.fullmatch(r"[a-z]+", value)]
    if unsafe or not values:
        raise ValueError(f"cannot inline the stored severities for {word!r}: {values!r}")
    return "lower(btrim(f.severity)) IN (" + ", ".join(f"'{value}'" for value in values) + ")"


#: THE STORED SEVERITIES EACH CUSTOMER WORD SELECTS, as SQL over `findings f` — read by the
#: Reviews tab's blocking count (`console._REVIEW_COLUMNS`) and `metrics.findings_by_class`.
#:
#: 🔴 EVERY ONE OF THEM COMPARED THE COLUMN TO `'blocking'`/`'minor'`, which no writer stores:
#: `finding_row` writes the capture's engine word, so on every production review the pill said
#: nothing, the chips counted 0 and the categories split 0 · 0 (plan 2, task 8b; the positive
#: control is `test_one_severity_vocabulary.py`, over `capture_rows.json`).
SEVERITY_WHERE = {word: _severity_sql(word) for word in SEVERITY_WORDS}


#: THE LONGEST SEARCH A READER'S TEXT IS READ TO (Review Focus 2): a longer one is cut there, not refused, so a pasted
#: paragraph still searches and no statement is built over an unbounded pattern.
SEARCH_MAX = 200

def search_text(q: Any) -> str:
    """A reader's search as every search box reads it: a NUL taken out — Postgres refuses one in text
    (`psycopg.DataError`), and a search that carries one, pasted or typed into the address, is the search without it,
    never a 500 — the ends trimmed, and the length cut at `SEARCH_MAX`. ONE READING for the top bar's search, the
    operator's, the findings and reviews lists and the readers behind them (the review of premium panels S2)."""
    return str(q or "").replace("\x00", "").strip()[:SEARCH_MAX]


#: A pull request, as a reader writes one into ANY search box — the top bar's, the operator's, the console's findings
#: and reviews lists: `owner/name#7`, `#7` or `7`, with spaces around the `#` allowed, as in "acme/api #7". THE `#` IS
#: WHAT SEPARATES A REPOSITORY FROM A NUMBER (2026-09-07): `acme/api2` is a repository's name and `acme/api 9` is text.
#: NINE DIGITS AT MOST, so the number always fits the column; a longer run of digits is searched as text. ONE COPY
#: (`pull_request_query`): `metrics` held a second one that disagreed about the spaces and matched the repository as a
#: substring (the review of premium panels S2, Task 3).
PR_QUERY = re.compile(r"(?:(?P<repo>[\w.-]+/[\w.-]+)\s*#\s*|#\s*)?(?P<pr>\d{1,9})")


def pull_request_query(q: Any) -> Optional[tuple]:
    """`(repo, pr)` when a search names a pull request — `repo` is `None` for `#7` or `7` — else `None`."""
    m = PR_QUERY.fullmatch(str(q).strip())
    return (m.group("repo"), int(m.group("pr"))) if m else None


def pull_request_where(q: Any) -> Optional[tuple]:
    """The one `AND …` over `reviews r` a search that names a pull request adds, with its arguments, or `None`.

    THE REPOSITORY WHOLE, case aside: `acme/api#9` is one pull request, not also `acme/api-v2#9` — the top bar's search
    matched it as a substring until it read this one predicate."""
    got = pull_request_query(q)
    if got is None:
        return None
    repo, pr = got
    if repo:
        return " AND lower(r.repo) = lower(%s) AND r.pr = %s", [repo, pr]
    return " AND r.pr = %s", [pr]


def _like(text: str) -> str:
    """A substring pattern for `ILIKE … ESCAPE '\\'` that matches `text` and nothing wider: the reader's `\\`, `%` and
    `_` are escaped, so each matches itself."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


#: THE ONE ROW PUBLISHING REFUSED, as SQL over `findings f`: "still held" (`HELD_FINDING_WHERE`, below) reads it, so a refuted finding is offered and counted nowhere a publish was ever
#: possible from.
NOT_REFUTED = "f.held_by IS DISTINCT FROM 'refuted'"


#: The endings a reader filters the reviews by, as SQL over `reviews r`. `held` is the one
#: that answers the console's own question — which reviews still carry a finding I could
#: publish — and `clean` is a review that finished, whole, and posted nothing.
#:
#: 🔴 MOVED HERE FROM `console.py` SO THAT ONE DICT CAN HAVE TWO READERS: the console's table
#: and its CSV, and `review_counts_by_status` below, which counts what each ending holds.
#: `records` cannot import `console` (the import runs the other way), so a count written
#: here against a console-side dict could only have read a COPY of these strings — and a gate
#: and the value it selects would have searched two sets the first day one copy was edited.
#:
#: NOT A PARTITION: a review can sit under two endings or under none, so the endings' counts
#: need not add up to the window's reviews. `test_the_design_e_readers.py`
#: (`test_an_ending_is_a_filter_and_not_a_partition`) seeds both cases.
#:
#: 🔴 THE ONE DEFINITION OF "STILL HELD, WITH TEXT" (task 7 fix round 1, I1): a finding
#: counts for `held` exactly when it is unpublished AND still carries its claim — text
#: expires (`HELD_TEXT_DAYS`), so an unpublished finding whose claim has been wiped no
#: longer counts. `REVIEW_STATUS_WHERE["held"]` below and `console.py`'s own per-row
#: held count (`_REVIEW_COLUMNS`) both read THIS fragment, never retype it: a row's own
#: tag and the chip that would select it were disagreeing (found 3/published 0 with its
#: claims wiped still read "held" on the row while the `held` chip had stopped selecting
#: it) because the row derived its ending from `found - published` instead of this
#: predicate.
#:
#: AND NOT REFUTED (premium panels S2, Task 7): the one row a publish refused left the writable set in
#: Task 3 and stayed in this one, so a review whose only waiting finding was refuted still read "held" on its row and
#: under an old `?status=held` bookmark — a review "I could publish from" with nothing to publish.
#: `test_the_design_e_readers.py` (`test_a_refuted_finding_does_not_make_a_review_held`) holds the two sets one.
HELD_FINDING_WHERE = f"NOT f.published AND f.claim IS NOT NULL AND {NOT_REFUTED}"
#: THE ONE DEFINITION OF "SHOWN ON THE PULL REQUEST", as SQL over `findings f`: the engine published the finding AND
#: nothing marked it afterwards. `published` alone is the ENGINE's word and stays true for a finding this service kept
#: off the pull request after the engine published it: `DECLINED` (held BEFORE posting, because the same fingerprint was
#: 👎'd on an EARLIER comment) and `STOOD_DOWN` (a round that showed nothing) -- both carry `held_by`, and neither is on
#: the pull request. A finding 👎'd on THIS pull request stays published, unmarked and SHOWN, and is counted: its
#: comment is still there. Nobody fixes the predicate to exclude `reaction_down`. Every figure a customer reads counts this set (`service/posted.py`), and so does every operator figure
#: whose words say "shown" or "written" (Depolar, Kayıt arama, Genel bakış' tile and foot, the reviews list); `published` stays the
#: engine's measurement (`metrics.py`). `shown_on_pr` is the same predicate for a row already
#: read; `test_what_the_customer_counts_was_shown.py` holds the two to one set.
SHOWN_ON_PR = "(f.published AND f.held_by IS NULL)"


def shown_on_pr(published: Any, held_by: Any) -> bool:
    """`SHOWN_ON_PR` for a row already read: published, and no mark on it."""
    return bool(published) and held_by is None


#: `done` and `stopped` are İncelemeler's chips (premium panels S2, Task 7; spec §5.1): a review that finished whole,
#: and one that ended without running — the settled ones `running` leaves out. `held` and `clean` stay so an old
#: bookmark still filters; their questions are Bulgular's now (§6.1).
REVIEW_STATUS_WHERE = {
    "running": " AND NOT r.completed AND r.funnel->>'settled' IS NULL",
    "partial": " AND r.partial",
    "clean": (" AND r.completed AND NOT coalesce(r.partial, false) AND NOT EXISTS "
              "(SELECT 1 FROM findings f WHERE f.review_id = r.review_id AND f.published)"),
    "held": (f" AND EXISTS (SELECT 1 FROM findings f WHERE f.review_id = r.review_id "
             f"AND {HELD_FINDING_WHERE})"),
    "done": " AND r.completed AND NOT coalesce(r.partial, false)",
    "stopped": " AND NOT r.completed AND r.funnel->>'settled' IS NOT NULL",
}
#: The endings in the order the chips draw them: the map's own keys, so the list a page
#: offers and the predicates it honours are one set by construction.
REVIEW_STATUSES = tuple(REVIEW_STATUS_WHERE)

#: THE REVIEWS A POSTED FINDING MARKS, as SQL over `reviews r` (the panels' design of 2026-11-14: İncelemeler's tabs "Kritik
#: bulgulu" and "Değişmeden birleşen"): one whose findings shown on the pull request (`SHOWN_ON_PR`) hold a critical one
#: (`SEVERITY_WHERE`), and one with a shown finding whose lines the merge check found unchanged at the merge (`merged.UNCHANGED`,
#: the verdict `posted.OUTCOME_WHERE["unchanged"]` reads). NOT ENDINGS, so they stand beside `REVIEW_STATUS_WHERE` and not in it:
#: `review_ending` knows nothing of them and no ending's count moves. `reviews_where` reads either map by the same `status`, so
#: the table, its CSV and the count behind the tab are one set.
REVIEW_FINDING_WHERE = {
    "critical": (f" AND EXISTS (SELECT 1 FROM findings f WHERE f.review_id = r.review_id AND {SHOWN_ON_PR} "
                 f"AND {SEVERITY_WHERE[BLOCKING]})"),
    "unchanged": (f" AND EXISTS (SELECT 1 FROM findings f WHERE f.review_id = r.review_id AND {SHOWN_ON_PR} "
                  "AND f.at_merge = 'unchanged')"),
}


def review_ending(*, settled, completed: bool, partial: bool, held, published) -> str:
    """One review's ending, decided ONCE: `"settled"` -> `"running"` -> `"partial"` ->
    `"held"` -> `"clean"` -> `""` (something was published and nothing is still held — no
    chip in `REVIEW_STATUS_WHERE` selects this row, so it gets no ending rather than a
    borrowed one), in exactly that precedence.

    FIX ROUND 1, I1: the search page's own pill and the Reviews tab's tag (`console_reviews.ending` since premium panels S4)
    had drifted onto two ladders that agreed on four cases and disagreed on the fifth —
    search called a review "clean" on an unconditional `else`, the Reviews tab only when
    NOTHING was published (`REVIEW_STATUS_WHERE["clean"]`'s own predicate). A review with 2
    found, 1 published and nothing held read "clean" on one page and untagged
    ("posted 1 of 2") on the other, and a search test asserting the wrong one locked the
    disagreement in. Both pages now call this ONE function for "which case is this" and
    keep their own words and tones for it — the discipline `REVIEW_STATUS_WHERE` already
    gives the SQL half of the same four endings, extended to the Python half every reader
    of a review row was re-deriving by hand.

    `held` is truthy exactly when `HELD_FINDING_WHERE` selects a finding on this review (a
    count or a bool, both work); `published` is the review's published-finding count (or
    `None`, read the same as `0`)."""
    if settled:
        return "settled"
    if not completed:
        return "running"
    if partial:
        return "partial"
    if held:
        return "held"
    if not published:
        return "clean"
    return ""


class RepoScope(NamedTuple):
    """THE REPOSITORIES A READER MAY READ, for the reads that take a `scope` (`scope_where`): the ids GitHub gave and the
    names, lower-cased, of the same repositories. `None` in a `scope` argument is every repository of the account, an
    owner's; an empty one is none at all, which is what a list that could not be read narrows to.

    MATCHED AS DEPOLAR MATCHES A REVIEW TO ITS REPOSITORY (`metrics.reviewed_repositories`): by GitHub's id, which survives
    a rename, and by name for a review recorded before ids were (`repository_id` NULL)."""
    ids: frozenset
    names: frozenset

    @classmethod
    def of(cls, repos: Iterable) -> "RepoScope":
        """The scope of `repos`, each with an `id` and a `full_name` (`diary_access.Repo`)."""
        listed = tuple(repos)
        return cls(frozenset(int(r.id) for r in listed), frozenset(str(r.full_name).lower() for r in listed))


#: A scope that reads nothing: what a reader whose repositories could not be read is narrowed to, so a caller that forgot to
#: say the list was unreadable still shows nothing rather than everything.
NO_REPOSITORIES = RepoScope(frozenset(), frozenset())


def scope_where(scope: Optional[RepoScope]) -> tuple[str, list]:
    """`scope` as one `AND …` over `reviews r`, with its arguments: nothing for `None`, every repository of the account,
    and a clause no row passes for a scope of no repository."""
    if scope is None:
        return "", []
    if not scope.ids and not scope.names:
        return " AND FALSE", []
    return (" AND (r.repository_id = ANY(%s) OR (r.repository_id IS NULL AND lower(r.repo) = ANY(%s)))",
            [sorted(scope.ids), sorted(scope.names)])


#: `reader_scope`'s three states: the reader's repositories were read whole, read as far as GitHub's list was read, or not
#: read at all.
SCOPE_OK, SCOPE_CUT, SCOPE_UNREADABLE = "ok", "cut", "unreadable"


def reader_scope(visible: Any, *, owner: bool) -> tuple[Optional[RepoScope], str]:
    """WHAT ONE READER MAY READ OF ONE ACCOUNT, `(scope, state)`: THE ONE RULE both consoles read.
    An owner reads every repository (`None`), whatever GitHub lists them. Anybody else reads the repositories
    their own token lists, `visible` (`diary_access.visible_repositories`' answer): `SCOPE_CUT` when GitHub's list went on
    past what was read, and for a list that could not be read (`None`) `NO_REPOSITORIES` with `SCOPE_UNREADABLE`, so a
    reader that forgot to say so still reads nothing."""
    if owner:
        return None, SCOPE_OK
    if visible is None:
        return NO_REPOSITORIES, SCOPE_UNREADABLE
    return RepoScope.of(visible.repos), SCOPE_CUT if visible.cut else SCOPE_OK


def accounts_where(scopes: "dict[int, Optional[RepoScope]]") -> tuple[str, list]:
    """Several accounts as one condition over `reviews r`, each narrowed by its own reader's scope: `scopes` names every
    account read, `None` for one whose every repository is read. No account named is `FALSE`."""
    whole = sorted(int(iid) for iid, scope in scopes.items() if scope is None)
    parts: list = []
    args: list = []
    if whole:
        parts.append("r.installation_id = ANY(%s)")
        args.append(whole)
    for iid in sorted(int(i) for i, scope in scopes.items() if scope is not None):
        clause, among = scope_where(scopes[iid])
        parts.append(f"(r.installation_id = %s{clause})")
        args += [iid, *among]
    return ("(" + " OR ".join(parts) + ")" if parts else "FALSE"), args


def reviews_where(installation_id: int, days: int, repo: str = "", status: str = "", q: str = "", *,
                  scope: Optional[RepoScope] = None) -> tuple:
    """ONE PREDICATE FOR THE REVIEWS TABLE, ITS CSV AND `review_counts_by_status`, so the sheet
    a reader downloads is the table they filtered and not a wider one, and a count per ending
    is the number of rows that ending's filter shows (CLAUDE.md: a gate and the value it
    selects search the same set). Moved from `console._reviews_where` with its dict, because
    `records` cannot import `console`. A `status` is an ending of `REVIEW_STATUS_WHERE` or a mark of
    `REVIEW_FINDING_WHERE`; anything else is no filter: widened to something true, never narrowed to nothing.

    `q` IS İNCELEMELER'S "PR ARA" (premium panels S2, Task 7): a pull request by its three spellings through
    `pull_request_where` — the one reading every search box shares — else a repository whose name holds it, its `%`,
    `_` and `\\` matching themselves (`_like`). No title is searched: titles are read live and stored nowhere (D1).
    Stripped of a NUL and cut at `SEARCH_MAX` (`search_text`).

    (Ödeme's ledger day narrowed it to the reviews charged on one UTC day, until nothing was charged: cleanup 8d of the
    own-key program.)

    `scope` NARROWS ALL OF IT TO THE REPOSITORIES A READER MAY READ (`scope_where`; the API's member, 2026-12-07), so the
    rows, the counts and the repositories offered are one set for them too. `None`, every repository, is today's console."""
    where = "WHERE r.installation_id = %s AND r.created_at >= now() - make_interval(days => %s)"
    args: list = [installation_id, days]
    scoped, among = scope_where(scope)
    where += scoped
    args += among
    if repo:
        where += " AND r.repo = %s"
        args.append(repo)
    if status in REVIEW_STATUS_WHERE:
        where += REVIEW_STATUS_WHERE[status]
    elif status in REVIEW_FINDING_WHERE:
        where += REVIEW_FINDING_WHERE[status]
    query = search_text(q)
    if query:
        pr = pull_request_where(query)
        if pr is not None:
            where += pr[0]
            args += pr[1]
        else:
            where += " AND r.repo ILIKE %s ESCAPE '\\'"
            args.append(_like(query))
    return where, args


class EndingCounts(dict):
    """`review_counts_by_status`'s answer: `{ending: count}` in `REVIEW_STATUSES` order, and `everything`, every review of the
    scope whatever its ending — İncelemeler's Tümü — counted in the SAME statement (CLAUDE.md: two halves of one operation
    from one resolved value). A dict, so every reader of the counts reads them as it did; the total is an attribute and not
    a key, so the endings stay exactly the chips'. (Its `partial_lite`, the lite share of `partial`, left with the Reviews
    tab's notice that split by it, premium panels S2, Task 7.)"""

    def __init__(self, counts: "dict[str, int]", *, everything: int = 0, marked: "Optional[dict[str, int]]" = None):
        super().__init__(counts)
        #: Every review of the scope, whatever its ending: İncelemeler's Tümü, from the same statement.
        self.everything = everything
        #: `{mark: count}` for every `REVIEW_FINDING_WHERE` mark, from the same statement: İncelemeler's two tabs that are
        #: not endings. An attribute and not keys, for `everything`'s reason.
        self.marked = dict(marked or {})


def review_counts_by_status(conn: Any, installation_id: int, days: int,
                            repo: str = "", q: str = "", *, scope: Optional[RepoScope] = None) -> EndingCounts:
    """`{ending: count}` in `REVIEW_STATUSES` order — how many of an installation's reviews
    each ending filter of the Reviews table holds, under a window and a repository filter.

    EACH COUNT IS THE ROWS THAT ENDING'S FILTER SHOWS: the table's own scope (`reviews_where`)
    and that ending's own predicate from `REVIEW_STATUS_WHERE`, read and never retyped. ONE
    STATEMENT, so the counts come from one snapshot and cannot disagree about a review that
    finished between two queries. The endings are not a partition, so these need not add up
    to the window's reviews — see `REVIEW_STATUS_WHERE`; the scope's own total is one more column."""
    where, args = reviews_where(installation_id, _window_days(days), repo, "", q, scope=scope)
    counts = ", ".join(f"count(*) FILTER (WHERE TRUE{REVIEW_STATUS_WHERE[status]})"
                       for status in REVIEW_STATUSES)
    # THE MARKS RIDE IN THE SAME STATEMENT (`REVIEW_FINDING_WHERE`), after the endings and before the total.
    marks = "".join(f", count(*) FILTER (WHERE TRUE{REVIEW_FINDING_WHERE[mark]})" for mark in REVIEW_FINDING_WHERE)
    row = conn.execute(f"SELECT {counts}{marks}, count(*) FROM reviews r " + where, args).fetchone()  # noqa: S608
    marked = row[len(REVIEW_STATUSES):-1]
    return EndingCounts({status: int(n) for status, n in zip(REVIEW_STATUSES, row)}, everything=int(row[-1]),
                        marked={mark: int(n) for mark, n in zip(REVIEW_FINDING_WHERE, marked)})


#: ONE ROW OF A LIST OF REVIEWS, as İncelemeler, Genel bakış's newest seven, the operator's list, Özet's newest eight and
#: both CSVs select it (`console_reviews.ReviewRow` names its columns in this order). MOVED HERE FROM `console`
#: (`console._REVIEW_COLUMNS`, which aliases it) in premium panels S4, Task 13: the operator's pages read it too, and a page
#: module may not import `console`. A parameterless fragment its callers concatenate in front of their own `WHERE` and `%s`
#: arguments (`SEVERITY_WHERE`'s literals keep it so).
REVIEW_COLUMNS = (
    "SELECT r.repo, r.pr, r.created_at, r.dollars, r.seconds, r.completed, "
    "       r.partial, r.lens_failures, r.reaction_up, r.reaction_down, "
    "       r.funnel->>'settled', "
    "       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id),"
    "       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id "
    "          AND f.published), "
    "       r.usage->'lens_failures', r.review_id, r.merged_at, "
    # APPENDED, so `reviews_csv`'s `row[:14]`/`row[14]`/`row[15]` reads are untouched; the charge and the product's tag
    # ride at `row[16]`/`row[17]`, read the same defensive way. The tag says the product (`products.review_product`); the
    # charge is drawn nowhere since nothing is charged (cleanup 8d of the own-key program) and keeps its place so no
    # column after it moves.
    "       r.charged_usd, r.price_version, "
    # AND THE BLOCKING ONES SHOWN, at `row[18]`: the feed's lead pill says "2 critical"
    # before anything else about a review, because that is the one word a reader stops on.
    # THE STORED WORDS THAT READ AS `blocking` (`SEVERITY_WHERE`, task 8b): this compared
    # the column to `'blocking'`, which no writer stores, so the pill never lit on a real review.
    "       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id "
    f"          AND f.published AND {SEVERITY_WHERE[BLOCKING]}), "
    # AND HOW MANY ARE STILL HELD, WITH TEXT, at `row[19]` (fix round 1, I1): the SAME
    # `HELD_FINDING_WHERE` fragment `REVIEW_STATUS_WHERE["held"]` tests, never
    # retyped — a row derived its own "held" tag from `found - published` instead of this,
    # so a review whose claims had expired still read "held" on the row after the `held`
    # chip had stopped selecting it. The customer row's tag now reads this count instead.
    f"       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id "
    f"          AND {HELD_FINDING_WHERE}), "
    # AND TWO KEYS OF THE REVIEW'S FUNNEL, at `row[20]` — not the whole funnel per row (fix round 1): `units`,
    # which says whether it ran lite (`badges.review_has_agents`), and `dead_unit_files`, the FILES a dead lite unit is named by,
    # never the label `usage->'lens_failures'` carries (`badges.lost_reading`). EACH ONLY
    # WHERE THE RECORD HAS IT: the row carries what the record says, and nothing it does not.
    "       CASE WHEN jsonb_typeof(r.funnel) = 'object' THEN (SELECT jsonb_object_agg(e.key, e.value) "
    "            FROM jsonb_each(r.funnel) e WHERE e.key IN ('units', 'dead_unit_files')) END, "
    # AND WHAT THE CUSTOMER WAS SHOWN, at `row[21]` and `row[22]` (`SHOWN_ON_PR`): the engine's `published` (`row[12]`) stays true
    # for a finding held before posting because an earlier comment on the same fingerprint was 👎'd (`DECLINED`) and for a
    # stood-down one, so the CUSTOMER's Posted figure and Kritik pill read these two instead. A finding 👎'd on THIS pull request
    # is still shown and still counted. The operator's list reads `row[12]`, `row[18]` and `row[19]`, which are the engine's.
    # Appended with no default in `console_reviews.ReviewRow`, so a row one short is refused and never read as 0.
    f"       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id AND {SHOWN_ON_PR}), "
    f"       (SELECT count(*) FROM findings f WHERE f.review_id = r.review_id AND {SHOWN_ON_PR} "
    f"          AND {SEVERITY_WHERE[BLOCKING]}) "
    "FROM reviews r ")
#: A LIST OF REVIEWS' ORDER, newest first and the id breaking a tie, so a page of the list and the next never share or
#: skip a row: İncelemeler, the operator's list, Özet's newest eight — which are that list's first eight because they
#: read this order over the same predicate — and the operator's CSV.
REVIEW_ORDER = " ORDER BY r.created_at DESC, r.review_id"


class ReviewList(NamedTuple):
    """One page of a list of reviews (`review_list`): `rows` its `REVIEW_COLUMNS` rows, newest first; `total` the rows under
    every filter; `pages` how many pages of `size` that makes and `page_no` the page drawn, clamped to them; `repos` the
    repository select's options — the window's repositories, the asked one with them — and `counts` each ending's count
    under the window, the repository and the search (`review_counts_by_status`)."""
    rows: list
    total: int
    pages: int
    page_no: int
    repos: list
    counts: EndingCounts

    @property
    def chips(self) -> dict:
        """Each chip's count by its key, as `console_reviews.reviews_page` reads them: the endings, the marks
        (`REVIEW_FINDING_WHERE`) and `""`, Tümü — every review of the scope, the same statement's `count(*)`."""
        return {**self.counts, **self.counts.marked, "": self.counts.everything}


def review_repositories(conn: Any, installation_id: int, days: int, *, also: str = "",
                        scope: Optional[RepoScope] = None) -> list:
    """THE REPOSITORY SELECT'S OPTIONS: the repositories of the window's reviews (`reviews_where`), sorted — and `also`, the one an address asked for, so a bookmark's repository is the one the select
    shows. ONE READING for İncelemeler's select and Bulgular's (the design of 2026-11-14), each over its own window, and
    the API's, under the reader's `scope`."""
    where, args = reviews_where(installation_id, days, scope=scope)
    return sorted({r[0] for r in conn.execute("SELECT DISTINCT r.repo FROM reviews r " + where, args).fetchall() if r[0]}
                  | ({also} if also else set()))


def review_list(conn: Any, installation_id: int, *, days: int, repo: str = "", status: str = "", q: str = "",
                page_no: int = 1, size: int, scope: Optional[RepoScope] = None) -> ReviewList:
    """İNCELEMELER'S READS, FOR BOTH PANELS (premium panels S4, Task 13): the console's list (S2, Task 7) and the
    operator's (`admin_reviews`) draw one `console_reviews.reviews_page` from one set of reads — the count, the page's rows,
    the select's repositories and the chips' counts — each over `reviews_where`, so the table, its pager, its chips and
    the CSV that reads the same predicate are one set. Moved out of the console's route, which was its one copy. The API
    reads it too (`api_reviews`), every one of the four under the reader's `scope`."""
    where, args = reviews_where(installation_id, days, repo, status, q, scope=scope)
    total = int(conn.execute("SELECT count(*) FROM reviews r " + where, args).fetchone()[0])
    pages = max(1, -(-total // size))
    page_no = min(page_no, pages)
    rows = conn.execute(REVIEW_COLUMNS + where + REVIEW_ORDER + " LIMIT %s OFFSET %s",
                        args + [size, (page_no - 1) * size]).fetchall()
    repos = review_repositories(conn, installation_id, days, also=repo, scope=scope)
    # EACH CHIP'S COUNT UNDER THE PAGE'S WINDOW, REPOSITORY AND SEARCH — the chip's own predicate added (one statement):
    # what clicking it would list. Tümü is the same statement's `count(*)`.
    counts = review_counts_by_status(conn, installation_id, days, repo, q, scope=scope)
    return ReviewList(rows, total, pages, page_no, repos, counts)


def repository_ids(conn: Any, installation_id: int, review_ids: list) -> "dict[str, Optional[int]]":
    """`{review_id: repository_id}` for the asked reviews of `installation_id`: GitHub's id of each one's repository, `None`
    for a review recorded before ids were. `REVIEW_COLUMNS` does not carry it and every reader of that row reads it by
    position, so the API asks for it beside the row rather than widening it."""
    ids = sorted({str(rid) for rid in review_ids})
    if not ids:
        return {}
    return {str(rid): (None if repository_id is None else int(repository_id)) for rid, repository_id in conn.execute(
        "SELECT review_id, repository_id FROM reviews WHERE installation_id = %s AND review_id = ANY(%s)",
        (installation_id, ids)).fetchall()}


def reviewed_names(conn: Any, installation_id: int, names: Iterable[str], *, scope: Optional[RepoScope] = None) -> set:
    """Of `names` (`owner/name`), the ones a review of `installation_id` was recorded under, among the repositories the
    reader may read (`scope_where`), lower-cased: what the API asks GitHub about on an account's behalf (`api_search`), so
    it never reads a repository the account has nothing of."""
    asked = sorted({str(name).lower() for name in names})
    if not asked:
        return set()
    narrowed, among = scope_where(scope)
    return {str(row[0]) for row in conn.execute(
        "SELECT DISTINCT lower(r.repo) FROM reviews r WHERE r.installation_id = %s AND lower(r.repo) = ANY(%s)" + narrowed,
        (installation_id, asked, *among)).fetchall()}


#: A review that RAN and PUBLISHED, beside `completed`. Two endings keep `completed = true`
#: and published nothing — `abandoned` (the head moved while the engine ran) and
#: `already_paid` (a paid run given up); `reviewed_heads` says why each still counts toward
#: the ceiling. ONE STRING because more than one reader asks this one question — the incremental
#: base and a second delivery on a published head — and a copy per reader is how a reader
#: once answered about an abandoned review.
PUBLISHED_ENDING = "coalesce(funnel->>'settled', '') NOT IN ('abandoned', 'already_paid')"

#: WHAT HOLDS A ROW'S PUBLISHED SUMMARY, as SQL over `reviews`: the issue comment the row names, or — for a round
#: published INTO A REVIEW BLOCK (`record_published_in_block`) — that review's id, which the funnel keeps because
#: `comment_id` names issue comments and nothing else (`thumbs.scan`, `living_comment` and the console's
#: `#issuecomment-` links all read it so). NULL when the row names neither. A `CASE`, so the cast only meets a number.
_SUMMARY_HOLDER = ("CASE WHEN comment_id IS NOT NULL THEN comment_id "
                   "WHEN jsonb_typeof(funnel->'block') = 'number' THEN (funnel->>'block')::bigint END")

#: A ROW WHOSE SUMMARY IS ON THE PULL REQUEST, as SQL over `reviews`: completed, what holds its summary named and
#: marked (`record_published`, `record_published_in_block`), and ended in an ending that publishes. One string for
#: `published_comment` and `head_review`, which ask it of one row and must not come to disagree about a head.
_PUBLISHED = (f"completed AND ({_SUMMARY_HOLDER}) IS NOT NULL AND (funnel->>'posted') = 'true' "
              f"AND {PUBLISHED_ENDING}")

#: A ROW WHOSE RELEASE WAS NOT REVIEWED AGAIN AND PUT ITS PAGE ON THE PULL REQUEST (`record_release_page`), as SQL over
#: `reviews`: `living_comment` reads the page as the pull request's summary.
_RELEASE_PAGE = f"jsonb_typeof(funnel->'{RELEASE_KEPT}'->'page') = 'number'"

#: WHICH PRODUCT'S BOOK PRICED A ROW, as SQL over `reviews`: `price_version`'s second segment
#: (`pricing.PriceBook.mode`), the way `metrics` splits it, and `''` for a row no settlement has priced.
_PRICED_AS = "split_part(coalesce(price_version, ''), '/', 2)"


def unpublished_reviews_paid_by(conn: Any, delivery_id: str) -> list:
    """The reviews THIS DELIVERY spawned an engine for whose summary is not on the pull
    request — what a delivery that will never run again may still owe money for.

    BY DELIVERY AND NOT BY HEAD, for `delivery_already_paid`'s reason and one more: a
    mention names no commit, so a later handout of one delivery can resolve a head the
    earlier one did not review, and the charge sits under a `review_id` the delivery's
    last attempt never computes. `engine_runs.delivery_id` is the only record that follows
    the money across that.

    `_PUBLISHED` IS THE ONE STRING THAT SAYS "ON THE PULL REQUEST", read here as its
    negation — and `coalesce`d, because a row with no `posted` key makes that expression
    NULL and `NOT NULL` would drop exactly the rows this is asked about.

    AN ABANDONED REVIEW IS NOT ONE OF THEM. Its head moved while the engine ran, nothing
    was owed and the charge was kept on purpose (`record_abandoned`); that ending is a
    clean finish, so no failed handout follows it, and it is excluded by name rather than
    by that argument.

    AN ABSENT ID IS REFUSED, as `delivery_already_paid` refuses it: answering "none" to a
    caller that named no delivery would turn the refund off in silence.
    """
    if not delivery_id:
        raise ValueError(
            "unpublished_reviews_paid_by needs the delivery asking the question; it was "
            f"given {delivery_id!r}, and answering 'none' to that would silently refuse "
            "the refund this exists to make"
        )
    rows = conn.execute(
        "SELECT review_id FROM reviews r WHERE EXISTS ("
        "  SELECT 1 FROM engine_runs e "
        "  WHERE e.review_id = r.review_id AND e.delivery_id = %s) "
        f"AND NOT coalesce(({_PUBLISHED}), false) "
        "AND coalesce(funnel->>'settled', '') <> 'abandoned' "
        "ORDER BY review_id",
        (delivery_id,),
    ).fetchall()
    return [row[0] for row in rows]


def record_published(conn: Any, review_id: str, comment_id: int) -> None:
    """The summary is ON the pull request: name its comment and say so, in one statement.

    🔴 `comment_id` ALONE CANNOT SAY IT. The placeholder's id is recorded BEFORE the engine
    — so a retry edits it instead of posting another — and on a first round the summary IS
    that comment edited, so the id is the same before and after the post (on a later round
    it is the pull request's summary comment — `handler._standing_summary`). A row whose
    engine ran and whose post then fell over (`completed`, a price, that id) is exactly as
    `completed` as one that published, and `queue.release` commits both. `posted` is written
    only by the two paths that know the summary is there: the post itself, and the duplicate
    check that found it. MERGED INTO `funnel` with `||`, as `settle` and `record_abandoned`
    write their endings, so nothing the engine recorded is replaced.

    DOES NOT COMMIT, for `complete`'s reason."""
    cursor = conn.execute(
        "UPDATE reviews SET comment_id = %s, funnel = funnel || %s::jsonb WHERE review_id = %s",
        (comment_id, json.dumps({"posted": True}), review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to mark published: the front door inserts "
            "one before the delivery is claimable, so this means the identity drifted"
        )


def record_published_in_block(conn: Any, review_id: str, *, block_id: int) -> None:
    """The summary is ON the pull request as the body of review block `block_id`: say so, in one statement.

    `record_published`'s mark for a round whose summary is a review's body and not an issue comment
    (one-review-block, spec B1). `posted` as there, and the block's id beside it in the funnel, because
    `comment_id` names an ISSUE comment to every reader of it — `thumbs.scan` asks
    `/issues/comments/{id}/reactions`, `living_comment` takes it for the pull request's summary, the console links
    `#issuecomment-{id}` — and a review's number there answers 404 for ever or shadows the real summary.
    `published_comment` reads either (`_SUMMARY_HOLDER`), so a redelivery of the head ends at the row.

    AND THE COLUMN IS CLEARED, because the only id a round's row can carry there is its own placeholder, and a
    round published into a block has deleted it (`comment.retire_placeholder`, or the duplicate guard): a dead id
    left behind would be asked about by the summary's scan until the end of time.

    DOES NOT COMMIT, for `complete`'s reason."""
    cursor = conn.execute(
        "UPDATE reviews SET comment_id = NULL, funnel = funnel || %s::jsonb WHERE review_id = %s",
        (json.dumps({"posted": True, "block": int(block_id)}), review_id))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to mark published in block {block_id}: the front door "
            "inserts one before the delivery is claimable, so this means the identity drifted")


def hold_review(conn: Any, review_id: str) -> None:
    """Take this review's row until the transaction ends, waiting first for whoever has it.

    🔴 ONE DELIVERY AT A TIME ON ONE ROW. A claim is a transaction that stays open for the whole review (`worker`),
    so what a delivery writes about its review — the published mark above all — is invisible to every other delivery
    until its claim commits. A second delivery that read the row while the first was still reviewing read "not
    published" and reviewed the head again. `file_review`'s upsert did not stop
    it: an `INSERT … ON CONFLICT DO NOTHING` queues behind a row another transaction has UPDATED, not behind one it
    has only read, and the first delivery writes to its row only seconds in, after its gates and its placeholder.
    Held here, the second one waits for the first to finish, and its next statement reads what the first left.

    `FOR NO KEY UPDATE` AND NOT `FOR UPDATE`: the lighter one is enough to make a second holder wait, and it is the
    lock the claim's own first UPDATE of the row takes anyway. `FOR UPDATE` would also make every insert that names
    this row in a foreign key — `findings`, `llm_calls` — queue behind the claim, and `handler._late_calls` inserts
    `llm_calls` rows on a connection of its own while the claim may still be open. Both measured on PostgreSQL.

    THE WAIT IS NOT THE SECOND DELIVERY'S ALONE. Every other writer of this row queues behind the claim as well —
    the front door's `record_merge` stamp among them — and now does so from this hold, moments into the claim,
    rather than from the claim's first write, which comes after the gates, the reservation and the placeholder.
    The two waits are bounded differently. The worker's claim meets no timeout: the box sets neither a lock nor a
    statement timeout for it, so the second
    delivery waits the first review's length, as it did when it queued at its first write. The front door's
    statement carries a five-second ceiling (`webhook.STATEMENT_TIMEOUT_MS`): a merge stamp that waits longer is
    cancelled and the delivery is answered 503 with `db_timeout`. Whether that merge is recovered afterwards —
    GitHub redelivering it, or the reconcile timer — has not been verified.

    RAISES `ReviewRowMissing` when there is no row to hold: `remember_review` files one before this is asked, so
    an empty answer means the identity drifted, and a hold that held nothing would let the race back in silently.
    """
    cursor = conn.execute("SELECT 1 FROM reviews WHERE review_id = %s FOR NO KEY UPDATE", (review_id,))
    if cursor.rowcount != 1:
        raise ReviewRowMissing(
            f"no reviews row for {review_id!r} to hold: `remember_review` files one before this, so this means "
            "the identity drifted")


def published_comment(conn: Any, review_id: str) -> Optional[int]:
    """What holds the summary this head's review PUBLISHED — its issue comment, or the review block a round
    published into (`record_published_in_block`) — or `None` while it has not.

    `record_published`'s mark, on a row that is `completed` and ended in an ending that
    publishes (`PUBLISHED_ENDING`). `handler._review_in` asks it before a delivery touches
    anything, because the row is shared by every delivery on one head and a second one
    could only overwrite what the first published. A row published before the mark
    existed answers `None` until its next delivery's duplicate check writes the mark.
    TWO ID SPACES IN ONE ANSWER, and its callers only ask whether there is one."""
    row = conn.execute(
        f"SELECT {_SUMMARY_HOLDER} FROM reviews WHERE review_id = %s AND {_PUBLISHED}",
        (review_id,)).fetchone()
    return None if row is None else int(row[0])


def living_comment(conn: Any, *, installation_id: int, repo: str, pr: int,
                   review_id: str) -> Optional[int]:
    """The comment that holds this pull request's summary, by the record: the one the newest
    PUBLISHED review of the pull request named — any commit, any `upgrade` — or `None` when no
    other review of it has published.

    `_PUBLISHED` AND NOT `PUBLISHED_ENDING`, which asks for an ending and not for a comment:
    a row can end `completed` with its post lost, and the id it carries then is a placeholder that
    became a failure note. `review_id` IS LEFT OUT because a retry's own row can already carry the
    mark, and a review is not its own earlier round.

    WHAT ANOTHER TRANSACTION HAS NOT COMMITTED IS NOT HERE. A claim stays open for the whole review
    (`hold_review`), so two reviews of one commit running together do not see each other's rows.
    The caller reads the comment itself before it writes (`comment.living_summary`), and that read
    is what sees the other one.

    `None` TOO WHEN THE NEWEST PUBLISHED ROUND PUBLISHED INTO A REVIEW BLOCK (`record_published_in_block`): its
    summary is the block's body, so no issue comment holds it, and the block's id is a review's and never an
    answer here.

    AND A RELEASE THAT WAS NOT REVIEWED AGAIN NAMES ITS PAGE (`_RELEASE_PAGE`, `record_release_page`): no round ran, so
    the row is not `_PUBLISHED`, and its page is still the pull request's summary — the next head's round writes into it,
    as it would into a published round's. THIS REVIEW'S OWN ROW INCLUDED, there and only there: its later rounds are a
    redelivery of the same head, which writes the page again rather than a second one, and a round somebody asks for on
    the same commit, which writes its review into it."""
    row = conn.execute(
        f"SELECT CASE WHEN {_PUBLISHED} THEN comment_id ELSE (funnel->'{RELEASE_KEPT}'->>'page')::bigint END "
        "FROM reviews WHERE installation_id = %s AND repo = %s AND pr = %s "
        f"AND ((review_id <> %s AND {_PUBLISHED}) OR {_RELEASE_PAGE}) "
        "ORDER BY created_at DESC, review_id DESC LIMIT 1",
        (installation_id, repo, pr, review_id)).fetchone()
    return None if row is None or row[0] is None else int(row[0])


def hold_pull_request(conn: Any, *, installation_id: int, repo: str, pr: int) -> None:
    """Wait — up to `RESERVE_LOCK_TIMEOUT_MS` — for any other review of this pull request that is deciding where
    its summary goes, and hold the pull request until this transaction ends. RAISES
    `psycopg.errors.LockNotAvailable` past the bound.

    THE TWO REVIEWS OF ONE COMMIT ARE TWO ROWS (`reviews_one_per_head_sha` includes `upgrade`), so
    `hold_review` does not put one behind the other. With one summary comment per pull request the
    read of that comment, the decision and the write must not interleave, or the commit's own
    review writes over the one a command bought. An advisory lock and not a row lock: there is no
    row for a pull request. Transaction-scoped, so nothing has to remember to release it.

    🔴 THE BOUND IS SET HERE AND USED TO BE INHERITED. The caller reaches this after `settle_price`, whose
    ledger lock leaves `SET LOCAL lock_timeout` on the claim's transaction — so the wait was five seconds by
    an accident of call order, unbounded on any path that had not settled, and written down nowhere. The
    same constant, so nothing after this statement waits differently than it did. A holder's tail — the
    inline batch, the labels, the fold — can outlast it; the caller then keeps its own comment and
    `supersede_summaries` decides which summary stands, which is the page before there was one summary.

    THE CLAIM'S OWN KEY SINCE 2026-10-14 (`queue.PULL_REQUEST_LOCK`): a worker holds this pull request
    from the moment it claims a delivery of it, so on the claim's transaction this is the lock taken
    again, granted at once. A caller holding no claim — `review` driven directly — still waits here
    for one that does."""
    conn.execute(f"SET LOCAL lock_timeout = {int(RESERVE_LOCK_TIMEOUT_MS)}")
    conn.execute(f"SELECT pg_advisory_xact_lock({PULL_REQUEST_LOCK})",
                 (pull_request_key(installation_id, repo, pr),))


class HeadReview(NamedTuple):
    """What a head's OWN review row says to a command that wants the same commit reviewed again."""

    #: What holds the summary — its comment's id, or the review block's — or `None` while the review has not
    #: published (`published_comment`'s answer).
    published: Optional[int]
    #: The mode of the book that priced it (`pricing.PriceBook.mode`), or `None` before any settlement.
    mode: Optional[str]


def head_review(conn: Any, key: _ReviewKey) -> Optional[HeadReview]:
    """The head's OWN review — the row with no `upgrade`, whatever `key` carries — or `None` when no
    delivery has filed one. `handler._review_in` asks it before it decides which review of a commit a
    command is.

    NO ROW AND A ROW THAT HAS NOT PUBLISHED ARE TOLD APART HERE AND ARE ONE ANSWER TO THE CALLER: the
    commit's own review is not on the pull request. The first version of that caller did ask "is there a
    row", and was answered by the row its own first attempt had filed. Read with a SELECT and never by
    filing, because filing is the decision this answer feeds.

    WHICH PRODUCT REVIEWED IT IS READ FROM THE BOOK THAT PRICED IT (`_PRICED_AS`): the row has no other
    record of it, and `pricing.book_for_arm` is the one list of which arms are a product
    (`products.choose`)."""
    row = conn.execute(
        f"SELECT ({_PUBLISHED}), {_SUMMARY_HOLDER}, {_PRICED_AS} FROM reviews WHERE review_id = %s",
        (review_id_for_delivery(dataclasses.replace(key, upgrade=None)),)).fetchone()
    if row is None:
        return None
    return HeadReview(int(row[1]) if row[0] else None, row[2] or None)


class PublishedHead(NamedTuple):
    """What one published review of a head says to a change of its pull request's base branch."""

    #: Which review of the commit it is (`_ReviewKey.upgrade`): `None` for the head's own, whose status is the
    #: `diffox` row, and the product's word for the one a command bought, whose row is its own
    #: (`comment.status_context`).
    upgrade: Optional[str]
    #: The base branch it was made against (`record_base_ref`), or `None` for a review completed before the column.
    base_ref: Optional[str]
    #: The status it put in the merge box (`record_status`), or `None` where none was kept.
    status_description: Optional[str]
    status_url: Optional[str]


def published_heads(conn: Any, key: _ReviewKey) -> list[PublishedHead]:
    """EVERY review of `key`'s commit that is on the pull request (`_PUBLISHED`), whatever `key.upgrade` says — the
    head's own first, then the one a command bought — or `[]`. `handler._base_changed` asks it of the head the pull
    request names now, and marks each review's own row in the checks list by its own recorded base.

    BY THE IDENTITY'S COLUMNS AND `upgrade` READ BACK, NOT BY A LIST OF THE PRODUCTS A COMMAND CAN NAME: the rows of
    one commit share the first four columns of `reviews_one_per_head_sha`'s key, and its fifth, `upgrade`, says which
    review of the commit each is — so a product added to that list later is found without this function learning its
    name.
    A COMMAND'S REVIEW IS MARKED TOO, on its own row."""
    rows = conn.execute(
        "SELECT upgrade, base_ref, status_description, status_url FROM reviews "
        f"WHERE installation_id = %s AND repo = %s AND pr = %s AND head_sha = %s AND {_PUBLISHED} "
        "ORDER BY upgrade NULLS FIRST",
        (key.installation_id, key.repo, key.pr, key.head_sha)).fetchall()
    return [PublishedHead(*row) for row in rows]


def record_findings(conn: Any, review_id: str, rows: list[dict]) -> int:
    """Insert the review's capture rows and return how many landed.

    DOES NOT COMMIT — same argument as `complete`.

    🔴 THE INSERTION ORDER IS THE CALLER'S ORDER, AND IT IS NOT DECORATION.
    The readers in this module walk these rows `ORDER BY seq`, and a verdict walk takes the
    FIRST row that carries a fingerprint (`collect_outcomes.index_by_fingerprint` did,
    until it retired on 2026-09-13), so the walk order decides which row a verdict is filed
    under. `executemany` preserves the sequence it is given; a `set` or a dict keyed by
    fingerprint anywhere upstream would make the answer a property of whatever the
    reader iterated, which this repository has already lived through once as a
    `PYTHONHASHSEED` defect.
    """
    if not rows:
        return 0
    columns = ", ".join(_FINDING_COLUMNS)
    marks = ", ".join(["%s"] * (len(_FINDING_COLUMNS) + 1))
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO findings (review_id, {columns}) VALUES ({marks})",
            [(review_id,) + finding_row(row, review_id=review_id) for row in rows],
        )
    return len(rows)


_CALL_COLUMNS = (
    "delivery_id", "delivery_attempt", "stage", "label", "model", "served", "provider",
    "attempt", "outcome", "reason", "input_tokens", "output_tokens",
    "thoughts", "cached", "cost", "cost_source", "finish", "seconds",
    "slept", "started_at",
)

#: The ledger row's own key, where it differs from the column name. The clients call the
#: token counts `input` and `output`; a column may not, because `input` would need
#: quoting at every call site that ever selects it.
_CALL_FIELD = {"input_tokens": "input", "output_tokens": "output"}


def call_row(row: dict, *, delivery_id: "str | None",
             delivery_attempt: "int | None" = None) -> tuple:
    """One client ledger row, flattened to the `llm_calls` columns.

    EVERY READ IS `in`, NEVER `.get(k) or default` — Rule 3, and here it is load-bearing
    in both directions. A Gemini row carries no `provider`, so that must reach the table
    as NULL; and a retried attempt's `cost` is a measured `0` that `or None` would turn
    into "nobody could price it".

    BOTH CLIENTS NOW NAME THEIR `cost_source` — `"invoice"` from OpenRouter (the
    gateway's own billed figure), `"byok"` from it on the account's own provider key
    (our derivation, `openrouter._billed_cost`), and `"table"` from Gemini (our
    arithmetic over `PRICE_BY_MODEL`) — so a NULL in that column means a row written
    before either did, and nothing else. It read the other way round until 2026-09-13: OpenRouter wrote
    nothing there, so the column's NULL meant "invoiced" for one vendor and "unknown"
    for the other, in the one column that exists to keep an invoice apart from a guess.

    `started_at` IS CONVERTED HERE AND NOT IN THE INSERT. The row holds epoch seconds and
    the column is `timestamptz`; doing it in SQL would put one derivation in two places,
    and psycopg will not put a float in a timestamp column anyway. UTC explicitly — a
    naive datetime is read as the box's local time and the record shifts silently.

    `delivery_id` AND `delivery_attempt` COME FROM THE CALLER AND NEVER FROM THE ROW,
    because no client knows either: they describe the DELIVERY that bought the call, and
    the two together are what separates a re-run's rows from the first run's — see the
    column's own paragraph in `schema.sql`. A caller that cannot name the attempt passes
    nothing and the column says nobody knows, which is `None` and never `0`.
    """
    out = []
    for column in _CALL_COLUMNS:
        if column == "delivery_id":
            out.append(delivery_id)
            continue
        if column == "delivery_attempt":
            out.append(delivery_attempt)
            continue
        key = _CALL_FIELD[column] if column in _CALL_FIELD else column
        value = row[key] if key in row else None
        if column == "started_at" and value is not None:
            value = datetime.datetime.fromtimestamp(
                float(value), datetime.timezone.utc)
        out.append(value)
    return tuple(out)


def record_calls(conn: Any, review_id: str, rows: list[dict], *,
                 delivery_id: "str | None" = None,
                 delivery_attempt: "int | None" = None) -> int:
    """Insert a review's LLM attempt rows and return how many landed.

    DOES NOT COMMIT — `complete`'s argument: the caller is a worker holding a claim, and
    a record that commits on its own can outlive the transaction that says the review
    happened.

    `stage` AND `model` ARE NOT NULL AND NOTHING HERE INVENTS THEM. A row missing either
    is a client that did not keep its own ledger, and writing `"unknown"` over it would
    file a measurement nobody made — the defect this table exists to end, committed by
    the table itself.
    """
    if not rows:
        return 0
    columns = ", ".join(_CALL_COLUMNS)
    marks = ", ".join(["%s"] * (len(_CALL_COLUMNS) + 1))
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO llm_calls (review_id, {columns}) VALUES ({marks})",
            [(review_id,) + call_row(row, delivery_id=delivery_id,
                                     delivery_attempt=delivery_attempt)
             for row in rows],
        )
    return len(rows)


#: How many commits of one pull request are reviewed before the automatic reviews stop.
#:
#: 🔴 A CEILING ON THE BILL, AND IT IS THE ONE THE MARKET SETTLED ON. Every hosted
#: reviewer reviews each push; where they differ is who pays for a branch that is pushed
#: forty times. One widely used hosted reviewer stops after 5 reviewed commits by default —
#: measured on a pull request that carries 40 commits and drew comments on exactly 5 of them
#: before it stopped. Another moved the cost onto the customer instead ($1 per review past 50)
#: and took the backlash for it.
#:
#: FIVE, matching that default, because nothing here measures a better number and an
#: invented one would read as though something had. Reachable again by name: a
#: `@diffox-ai` mention is not an automatic review and is never paused.
#:
#: THE DEPLOYMENT'S NUMBER AND NOT THE ONLY ONE, since 2026-09-07: an installation that
#: set `pr_review_cap` uses its own, and `per_pr_cap` below is where the two meet. This
#: constant stays the fallback because a NULL column must resolve to something and
#: because the paragraph above is the measurement behind the number.
AUTO_PAUSE_AFTER_REVIEWED_COMMITS = 5


def per_pr_cap(conn: Any, installation_id: int) -> int:
    """How many commits of ONE pull request this installation reviews automatically.

    NULL is "has not chosen" and resolves to `AUTO_PAUSE_AFTER_REVIEWED_COMMITS`; a
    number is the customer's own, INCLUDING zero. Zero and NULL are opposite policies
    read through one column, which is why this reads the value with `is None` and never
    `or`: `own or default` would turn "review nothing automatically" into "review five",
    silently, on the axis that decides spending — the absent-key-as-value defect
    `CLAUDE.md` names, in the one place where its two readings are contradictory rather
    than merely different.

    THE INSTALLATION'S ALONE. A review reads the column through `preferences.resolve`, in the
    statement that also reads the repository's own mode, and both apply `per_pr_cap_of` — one
    rule for what NULL means, written once.

    An installation with no row falls back entirely, as every other reader of that table
    does — a distinction the caller cannot act on is a record of the wrong thing.
    """
    found = conn.execute(
        "SELECT pr_review_cap FROM installations WHERE installation_id = %s",
        (installation_id,),
    ).fetchone()
    return per_pr_cap_of(None if found is None else found[0])


def per_pr_cap_of(own: Optional[int]) -> int:
    """The `pr_review_cap` column's value as a ceiling: NULL is `AUTO_PAUSE_AFTER_REVIEWED_COMMITS`, a number
    is itself, zero included — read with `is None` and never `or`, for `per_pr_cap`'s reason."""
    return AUTO_PAUSE_AFTER_REVIEWED_COMMITS if own is None else int(own)


def reviewed_heads(conn: Any, *, installation_id: int, repo: str, pr: int,
                   published_only: bool = False, mode: Optional[str] = None,
                   but: Optional[str] = None, base_ref: Optional[str] = None) -> list[str]:
    """The head SHAs already reviewed for this pull request, OLDEST FIRST.

    Only rows that actually RAN: a row whose `dollars` is NULL was filed by the front
    door and never completed, so counting it would pause a pull request for reviews
    nobody performed — the absent-key-as-value defect, on the axis that decides spending.

    Ordered by `created_at` because the caller wants the LAST one as the incremental base,
    and because the count it takes must be a count of reviewed commits rather than of rows.

    🔴 TWO QUESTIONS, TWO ANSWERS, ONE QUERY. `abandoned` (the head moved while the engine
    ran) and `already_paid` (given up after a paid run) both carry `completed = true` and
    both published nothing. For the CEILING they count: an abandoned review is a paid
    engine run — "ABANDONED IS NOT FREE", `record_abandoned` — and the ceiling is a
    ceiling on the bill, so a head that keeps moving under the engine must not buy a
    charged run per push with the pause never engaging. For the BASE they do not: the
    commits they covered were never shown to anyone, and a push reviewed FROM such a
    head left the range the customer paid for unreviewed for good (found 2026-09-13).
    `published_only=True` is the base's question; the default is the count's. The base
    also requires the published marker and comment id (`_PUBLISHED`): completion is
    recorded before posting, and a failed post must not advance the next review's base.

    `mode` NARROWS BOTH QUESTIONS TO THE REVIEWS ONE PRODUCT'S BOOK PRICED (`pricing.PriceBook.mode`). A
    review a command asked for by product is based at the last commit THAT product published a review of
    (`handler._review_in`), so that it reads everything the product has not — the whole pull request the
    first time. `None` is every review — one entry per COMMIT, as the last lines of this function say, which
    is the list every other caller has always had: until a commit could carry two reviews, commits and rows
    were the same count.

    `but` LEAVES ONE REVIEW OUT, BY ITS ID: the one asking where to be based. A review is never based at
    itself — a retry's own first attempt has stamped its row completed, and from there the diff is empty —
    and that used to be said by dropping the asker's HEAD. A commit can carry two reviews now, and the other
    one of the same commit is exactly what the asker may be based at: where it is published there is
    nothing left to read, which is the answer the caller wants (`handler._review_in`).

    🔴 `base_ref` NARROWS THE BASE'S QUESTION TO THE REVIEWS MADE AGAINST THAT BASE BRANCH
    (`record_base_ref`). A pull request's author can retarget it to another branch, and a review read
    against the old one says nothing about the change as the new one sees it — its diff, its fork
    point and its rules were another branch's — so a later round is based incrementally only on a
    review made against the branch it now merges into, and with none is a review of the whole pull
    request from that branch. Never passed for the count: the ceiling is a ceiling on the bill, and a
    retarget refunds none of the reviews already paid for
    (`test_a_retarget_does_not_reset_the_ceiling`).

    🔴 AND A ROW WITH NO BASE MATCHES ONLY WHILE NO REVIEW OF THE PULL REQUEST NAMES ANOTHER.
    Every review completed before the column existed holds NULL there, and so does every review a
    rolled-back wheel completes; nothing can say which branch it was read against. Read as
    "another branch", the deploy would have made the next push of every pull request open across
    it a review of the whole pull request, charged as one. Read as "every branch", it was the
    retarget's way back in: a pull request reviewed into `main` after the deploy and then
    retargeted to `dev` had its next push based on its last review from BEFORE the deploy, which
    matched `dev` as readily as `main` (found by replaying a mixed history, 2026-10-25). So a NULL
    row is taken to be made against the branch the pull request's recorded reviews name, and
    against none once any of them names another — published or not, newer or older: each is the
    branch the pull request merged into when it ran. What is left is the push after a retarget
    whose old branch no recorded review names, a retarget made before the deploy or under a
    rolled-back wheel: that push is based on the newest review with no base, once, and the review
    it buys names the new branch. `record_base_ref` refuses to write the NULL itself.
    """
    published = f"  AND {_PUBLISHED} " if published_only else ""
    priced, asked = ("", ()) if mode is None else (f"  AND {_PRICED_AS} = %s ", (mode,))
    others, asked = ("", asked) if but is None else ("  AND review_id <> %s ", (*asked, but))
    # `named` IS EVERY ROW OF THIS PULL REQUEST, whatever the question's other filters keep out: which branch the pull
    # request merged into is a fact about the pull request, and a review that published nothing or was priced by
    # another book saw it as plainly as one that did.
    against, asked = (("", asked) if base_ref is None
                      else ("  AND (base_ref = %s OR (base_ref IS NULL AND NOT EXISTS ("
                            "SELECT 1 FROM reviews named WHERE named.installation_id = reviews.installation_id "
                            "AND named.repo = reviews.repo AND named.pr = reviews.pr AND named.base_ref <> %s))) ",
                            (*asked, base_ref, base_ref)))
    with conn.cursor() as cur:
        cur.execute(
            # `completed`, for `already_paid_for`'s reason: a review whose usage was
            # unreadable RAN, and reading its NULL price as "never happened" walks the
            # incremental base BACKWARDS onto a head this pull request already reviewed.
            "SELECT head_sha FROM reviews "
            "WHERE installation_id = %s AND repo = %s AND pr = %s AND completed "
            + published + priced + others + against +
            "ORDER BY created_at",
            (installation_id, repo, pr, *asked),
        )
        heads = [row[0] for row in cur.fetchall() if row[0]]
    # ONE ENTRY PER HEAD. A commit that carries two reviews is two rows (`reviews.upgrade`) and one
    # commit: the ceiling's label says "commits", and the base is asked for the last HEAD, which another
    # review of it does not change. First occurrence keeps the order, oldest first.
    return list(dict.fromkeys(heads))


def record_comment_id(conn: Any, review_id: str, comment_id: int) -> bool:
    """Name the comment this review posted. Answers whether a row was updated.

    🔴 WITHOUT THIS THE HOSTED HALF ASKED FOR A THUMB IT COULD NEVER READ.
    `comment.post_review` has always RETURNED the id — its docstring says "the caller has
    a row to put it in" — and `handler` passed it to `_label` to build a fragment and then
    dropped it. That was harmless while the comment said nothing about feedback. It stopped
    being harmless when `comment/summary` started ending every review with "we read it":
    a reaction lives on a COMMENT, and nothing here could name the comment.

    SEPARATE FROM `complete`, not a sixth field on it, because they happen at different
    moments and one must not wait for the other. `complete` is written BEFORE the comment
    is posted (`handler.py`), on purpose — a review that finished and failed to post is
    still a review that finished. Folding the id in would either delay that row until
    after a network call or write a column the caller does not have yet.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    cursor = conn.execute(
        "UPDATE reviews SET comment_id = %s WHERE review_id = %s",
        (comment_id, review_id),
    )
    return cursor.rowcount == 1



def recorded_comment_id(conn: Any, review_id: str) -> "int | None":
    """The comment this review already named, or `None`.

    🔴 WHAT IT STOPS IS A FLOOD. A delivery that dies after the placeholder is posted
    returns to `pending` and is claimed again; without reading this back, attempt two
    posts a SECOND "reviewing…" comment and attempt three a third. CLAUDE.md: "a tool
    that floods a pull request gets muted, and a muted tool's recall is worth nothing."

    ONE COLUMN, TWO WRITERS, AND THAT IS THE POINT. The placeholder writes it first and
    the summary would have written the same value afterwards — because on a first round the
    summary EDITS the placeholder rather than replacing it. What the column names is the
    round's own placeholder until its summary is written, and the comment the summary is in
    from then on (`record_published`).
    """
    row = conn.execute(
        "SELECT comment_id FROM reviews WHERE review_id = %s", (review_id,)
    ).fetchone()
    return row[0] if row is not None else None

def record_reaction(conn: Any, review_id: str, *, comment_id: int, up: int, down: int) -> bool:
    """Write what the scan found on the comment. Answers whether a row was updated.

    INTEGERS ONLY, AND `0` IS A MEASUREMENT. The columns are nullable so that "nobody has
    looked yet" and "somebody looked and found nothing" are different rows; a caller that
    could not read the reactions must therefore write NOTHING rather than pass zeroes.
    `TypeError` rather than a silent coercion, because the only way to reach here with
    `None` is a caller that skipped that distinction.

    A ROW ASKED FOR THE LAST TIME (`reaction_reread_at`) TAKES NO READING and answers False:
    its summary comment is gone (`record_summary_comment_gone`), and `reviews_awaiting_reaction`
    does not list it — `record_finding_reaction`'s rule, one table up. AND A ROW THAT NO LONGER
    NAMES `comment_id`, the comment the reading is of, takes none either: `record_finding_reaction`
    says why the writer is keyed on the comment it read as well as on the row.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    if up is None or down is None:
        raise TypeError(
            "record_reaction needs two integers: `None` means the reactions could not be "
            "read, and writing it as 0 would put 'nobody reacted' in the record for a "
            "comment nobody managed to ask about. Leave the row alone instead."
        )
    cursor = conn.execute(
        "UPDATE reviews SET reaction_up = %s, reaction_down = %s "
        "WHERE review_id = %s AND comment_id = %s AND reaction_reread_at IS NULL",
        (int(up), int(down), review_id, int(comment_id)),
    )
    return cursor.rowcount == 1


def reviews_awaiting_reaction(conn: Any, *, limit: int = REVIEW_SLICE) -> list[tuple[str, str, int]]:
    """`(review_id, repo, comment_id)` for reviews posted and never asked about.

    NEWEST FIRST, and bounded. The scan runs on a timer against a rate-limited API, so it
    takes a slice rather than the whole backlog; newest first because a reaction arrives
    soon after the comment far more often than long after it, and a scan that started at
    the oldest row would spend its budget on comments nobody is looking at any more.

    THE FILTER IS `reaction_up IS NULL`, matching `reviews_awaiting_reaction`'s partial
    index exactly. Reading `reaction_down` instead would return the same rows today and
    stop using the index the moment either column is written alone.

    AND NOT A ROW ASKED FOR THE LAST TIME (`reaction_reread_at`): one whose summary comment a
    review block deleted before anybody read it (`record_summary_comment_gone`) has no
    reading and never will. No other row is stamped without a reading, so this changes
    nothing else and the partial index still serves the filter it was built for —
    `findings_awaiting_reaction`'s argument, one table up.
    """
    rows = conn.execute(
        "SELECT review_id, repo, comment_id FROM reviews "
        "WHERE comment_id IS NOT NULL AND reaction_up IS NULL AND reaction_reread_at IS NULL "
        "ORDER BY created_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def record_merge(conn: Any, installation_id: int, repo: str, pr: int, *,
                 merged_at: Optional[Any], closed_at: Any) -> int:
    """Stamp when the pull request a review was written for was closed, and merged if
    it was, on EVERY review row of that pull request. Answers how many rows it reached —
    zero is "this service never reviewed that pull request", which the caller settles as
    `no_trigger`.

    IDEMPOTENT ON THE FIRST STAMP: `coalesce` keeps what is there, so a redelivery, or a
    reopen-and-close, cannot move a merge that already happened. A pull request merged
    once is merged once.

    KEYED ON `(installation_id, repo, pr)` AND NOT ON A HEAD SHA: a pull request with
    three pushes has three review rows, and all three belong to the merge.

    DOES NOT COMMIT, for `complete`'s reason: the front door's `_settle` commits.
    """
    cursor = conn.execute(
        "UPDATE reviews SET merged_at = coalesce(merged_at, %s), "
        "closed_at = coalesce(closed_at, %s) "
        "WHERE installation_id = %s AND repo = %s AND pr = %s",
        (merged_at, closed_at, installation_id, repo, pr),
    )
    return cursor.rowcount


def findings_awaiting_merge_check(conn: Any, installation_id: int, repo: str, pr: int) -> list:
    """`(seq, file, line, anchor_end_line, head_sha)` for every anchored finding of the
    pull request nobody has judged yet — shown or held back, across every review the
    pull request had. A finding without a file and a line has nothing to check."""
    return conn.execute(
        "SELECT f.seq, f.file, f.line, f.anchor_end_line, r.head_sha "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.file IS NOT NULL AND f.line IS NOT NULL AND f.line > 0 "
        "AND f.at_merge IS NULL ORDER BY f.seq",
        (installation_id, repo, pr)).fetchall()


def inline_findings_before(conn: Any, installation_id: int, repo: str, pr: int,
                           head_sha: str, *, at_head: bool = False) -> list:
    """`(seq, comment_id, file, line, anchor_end_line, head_sha, told, severity, fingerprint,
    published, reaction_up, reaction_down)` for every finding of the
    pull request that has its own inline comment and was reviewed at a head OTHER than
    `head_sha` — what a re-review at `head_sha` may find addressed.

    `at_head` ALSO ANSWERS THE COMMENTS ANOTHER ROUND RECORDED AT `head_sha` ITSELF, each with that head as its
    own (index 5), so `addressed.judge` calls it standing on lines this head did not change without reading a file:
    the engine found it at this very commit, and nothing changes within one commit. Asked only inside the
    one-review-block switch (`handler._earlier_findings`), where a review bought by command of the commit whose own
    review wrote the block is a round like any other (spec B9): without them, every one of that block's comments was
    neither open nor closed, nothing was re-posted when the block moved, and the old block stood as "an earlier
    review" over the commit's current findings (the final review's I2).

    ONE ROW PER COMMENT, AT THE LATEST HEAD THAT RECORDED IT. Two rows can share a
    `comment_id` (`record_finding_comment_ids` says why: a re-review that found the same
    defect records the standing comment), and the head to diff FROM is the newest one
    where the finding was still there — the defect was present at that head, by the
    engine's own word.

    THE LAST FIVE ARE WHAT A LATER ROUND SAYS ABOUT THE FINDING and never what it is judged by: the
    severity (THE COMMENT'S, not the chosen row's: see the query) and the fingerprint for the summary's
    "still open" row, `published` (index 9) — whether ANY row of the comment was published, the comment being
    on the page if one round put it there, whatever a later round did with the finding — and the reactions the
    thumbs timer wrote LAST on any row of the comment — `earlier_comments_by_fingerprint`'s order, because a
    standing comment hangs on a row per re-review and the timer writes on one. `None` twice for a comment it
    has not read.

    EVERY SUBQUERY STARTS FROM THIS PULL REQUEST'S REVIEWS, as `told`'s does: `findings` has no index on
    `comment_id`, and a subquery keyed on it alone reads the whole table for every row.

    NOT A COMMENT A MOVE DELETED (`retire_comment`): it has no thread to judge and no address to link, and its
    finding is either on its re-post now (`repost` moved the rows, so it is here under the new id) or no longer
    open. Its reading stays on its rows for every reader of reactions.
    """
    # AND NOT MERELY "ROWS AT OTHER HEADS": a pull request that moved `first → second →
    # first` recorded the same comment at both, and a query for `first` that only
    # dropped `first`'s rows would hand back `second`'s and judge a finding that is
    # present at `first` by the engine's own word. A comment with ANY row at the
    # requested head is out.
    # `told` RIDES ALONG RATHER THAN FILTERING THE ROW OUT. A finding dropped here would
    # make "we already told the reader" byte-identical to "there were no earlier
    # findings" in `settle`'s counts — the record this repository names as its most
    # expensive defect, which is the same defect the notice's repeat came from. The
    # caller skips it and counts it. It is `EXISTS` over the comment and not the row's
    # own column because two rows can share a `comment_id` (see above) and a notice is
    # written once per THREAD.
    # `at_head` KEEPS THOSE COMMENTS, AND THE ROW AT THE HEAD IS THE ONE ANSWERED: a comment recorded at this head and
    # at an earlier one is judged from this head (the engine's word that it is here), never diffed from the earlier.
    # THE SEVERITY IS THE COMMENT'S AND NOT THE CHOSEN ROW'S: its earliest published row's, the round that wrote the
    # comment's text (a re-post copies it, `block.repost_of`), because the newest row can be one nobody published. Lite
    # reads a unit twice and can say one problem twice; the copies share a fingerprint, the level publishes one and
    # holds the other, and `record_finding_comment_ids` names the comment on both — the held one recorded last. Read
    # off that row, the next round listed a comment whose text says 🟠 Uyarı as 🟡 and counted it an öneri. NOT BY
    # ORDERING THE PUBLISHED ROW FIRST: the chosen row is also the head the lines are diffed from. The row's own
    # severity answers only for a comment no round published. EARLIEST BY `seq`, NEVER BY `created_at`: a later round's
    # published re-find names the standing comment too (`handler._record_inline_ids`), and `created_at` is when a head's
    # row was filed, not when its round ran (`record_abandoned`) — a delivery retried after another round posted keeps
    # its older row. One pull request's rounds run one at a time (`queue.claim_next`) and each records its rows before
    # it posts, so the round that posted a comment holds the lowest `seq` among the rows that name it.
    if at_head:
        where_head, order_head, head_args = "", "(r.head_sha = %s) DESC, ", (head_sha,)
    else:
        where_head = ("AND r.head_sha <> %s AND f.comment_id NOT IN ("
                      "    SELECT f2.comment_id FROM findings f2 "
                      "    JOIN reviews r2 ON r2.review_id = f2.review_id "
                      "    WHERE r2.installation_id = %s AND r2.repo = %s AND r2.pr = %s "
                      "    AND r2.head_sha = %s AND f2.comment_id IS NOT NULL) ")
        order_head, head_args = "", (head_sha, installation_id, repo, pr, head_sha)
    return conn.execute(
        "SELECT DISTINCT ON (f.comment_id) f.seq, f.comment_id, f.file, f.line, "
        "       f.anchor_end_line, r.head_sha, "
        "       EXISTS (SELECT 1 FROM findings f3 JOIN reviews r3 "
        "               ON r3.review_id = f3.review_id "
        "               WHERE r3.installation_id = %s AND r3.repo = %s AND r3.pr = %s "
        "               AND f3.comment_id = f.comment_id "
        "               AND f3.addressed_notice_at IS NOT NULL) AS told, "
        "       coalesce((SELECT f6.severity FROM findings f6 JOIN reviews r6 "
        "                 ON r6.review_id = f6.review_id "
        "                 WHERE r6.installation_id = %s AND r6.repo = %s AND r6.pr = %s "
        "                 AND f6.comment_id = f.comment_id AND f6.published "
        "                 ORDER BY f6.seq LIMIT 1), f.severity) AS severity, "
        "       f.fingerprint, "
        "       EXISTS (SELECT 1 FROM findings f5 JOIN reviews r5 "
        "               ON r5.review_id = f5.review_id "
        "               WHERE r5.installation_id = %s AND r5.repo = %s AND r5.pr = %s "
        "               AND f5.comment_id = f.comment_id AND f5.published) AS shown, "
        "       said.reaction_up, said.reaction_down "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "LEFT JOIN LATERAL ("
        "    SELECT f4.reaction_up, f4.reaction_down FROM findings f4 "
        "    JOIN reviews r4 ON r4.review_id = f4.review_id "
        "    WHERE r4.installation_id = %s AND r4.repo = %s AND r4.pr = %s "
        "    AND f4.comment_id = f.comment_id "
        "    ORDER BY coalesce(f4.reaction_observed_at, f4.reaction_reread_at) DESC NULLS LAST, "
        "             f4.seq DESC LIMIT 1) said ON TRUE "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.comment_id IS NOT NULL AND f.file IS NOT NULL "
        "AND f.line IS NOT NULL AND f.line > 0 "
        "AND NOT " + _gone_sql("f.review_id", "f.comment_id") + " " + where_head +
        "ORDER BY f.comment_id, " + order_head + "r.created_at DESC, f.seq DESC",
        (installation_id, repo, pr, installation_id, repo, pr, installation_id, repo, pr,
         installation_id, repo, pr, installation_id, repo, pr, *head_args)
    ).fetchall()


def earlier_round_ran(conn: Any, installation_id: int, repo: str, pr: int, head_sha: str, *,
                      published_only: bool = False) -> bool:
    """Whether this pull request has a completed review on a head other than `head_sha`.

    ONE DERIVATION, TWO READERS: `findings_published_before` answers `None` for a first round by this question,
    and the hosted review asks it before the engine runs, for the round the change line and the touch picture are
    drawn on (`comment/change_line.this_round`). A round is a head that ran, for the reasons that function's
    docstring gives.

    TWO QUESTIONS, ONE QUERY, the way `reviewed_heads` asks its two. `abandoned` and `already_paid` both keep
    `completed = true` and both published nothing (`PUBLISHED_ENDING`). The recap's reader counts them, and keeps
    counting them: it asks whether a round RAN. `published_only=True` is the change line's question — whether
    anybody was SHOWN a review before this one. An author who pushes a fix-up while the first review runs gets
    that review abandoned, and the review of the new head is the first comment the pull request ever receives;
    counted as a round, it was recorded as a later round and drew no line, on the rule that then existed to stop a
    line being REPEATED (found by the whole-branch review of the change line, 2026-10-12). Since 2026-10-13 a
    later round draws the line too, folded, and this question decides only that form.
    """
    published = f" AND {PUBLISHED_ENDING}" if published_only else ""
    return bool(conn.execute(
        "SELECT count(*) FROM reviews WHERE installation_id = %s AND repo = %s "
        "AND pr = %s AND head_sha <> %s AND completed" + published,
        (installation_id, repo, pr, head_sha)).fetchone()[0])


def earlier_change_lines(conn: Any, installation_id: int, repo: str, pr: int, *,
                         review_id: str) -> "list[dict]":
    """The change-line records of this pull request's other published reviews that hold a sentence (`source`),
    newest first, as stored.

    WHAT A LATER ROUND DECIDES ITS LINE FROM (`comment/change_line.follow`): the line is the pull request's
    sentence and a later round reviews one push, so it takes the sentence an earlier round recorded — carried
    when that round showed it, counted towards the size rule when that round held it back — and draws no line
    when this answers nothing (`no_earlier_line`).

    ONE READ FOR BOTH, AND NO DECISION HERE. A shown line, a sentence held back for size and the record of an
    ending that could not know what it drew all carry a `source`; which of them answers, in which language and
    with which count, is `follow`'s to decide from the records' own fields, so two queries cannot drift apart.

    WHICH ROWS. Published reviews only (`completed`, and an ending that publishes: `PUBLISHED_ENDING`, the
    predicate `earlier_round_ran(published_only=True)` asks "is this a first round" with), whose record's
    `source` is a JSON string — which is no record written before 2026-10-13, so a pull request that was open at
    that deploy has no line on its later rounds. `review_id` is this review's own row, which is never its own
    earlier round. NEWEST FIRST BY `created_at`, `review_id` breaking a tie: `created_at` is when a head's row
    was first touched, which is not strictly the order of the rounds (`record_abandoned` says how a mention on
    an old commit writes that old head's row now) — it is the best order this table has, and `follow` does not
    lean on it for WHICH sentence when a first round's record is there. The two hundred newest: more rounds than
    a pull request has. DOES NOT COMMIT, and raises what the query raises: the caller holds the savepoint.
    """
    rows = conn.execute(
        "SELECT usage->'change_line' FROM reviews "
        "WHERE installation_id = %s AND repo = %s AND pr = %s AND review_id <> %s "
        f"AND completed AND {PUBLISHED_ENDING} "
        "AND jsonb_typeof(usage->'change_line'->'source') = 'string' "
        "ORDER BY created_at DESC, review_id DESC LIMIT 200",
        (installation_id, repo, pr, review_id)).fetchall()
    return [row[0] for row in rows if isinstance(row[0], dict)]


def findings_published_before(conn: Any, installation_id: int, repo: str, pr: int,
                              head_sha: str) -> "dict[str, int] | None":
    """`{fingerprint: rounds}` — for every finding an EARLIER round of this pull request
    published, how many of its reviewed heads published it — or `None` when no earlier
    round ran at all.

    WHAT `summary.render` BUILDS ITS ROUND RECAP FROM, and the two empty answers are two
    facts. `None` is a first round, and the summary then says nothing about rounds; `{}` is
    earlier rounds that ran and published nothing this one could repeat, and the summary
    says every finding is new. Answering `{}` for both would print a recap on every first
    review — an absent measurement read as a value (`CLAUDE.md`).

    A ROUND IS A HEAD, AND ONLY ONE THAT RAN. `reviews_one_per_head_sha` makes a head one
    row; `completed` is what says the row ran (`test_handler._completed`).
    The head under review now is excluded, so a re-review of the same head is not the
    round before itself — `inline_findings_before`'s rule, for its reason.

    PUBLISHED ONLY, because the recap tells a reader what they were already shown. A held
    finding never reached the diff, so "found in an earlier round" would be news to them. AND NOT
    ONE A ROUND THAT STOOD DOWN FOUND (`STOOD_DOWN`, one-review-block B9): the engine published it,
    and the round showed it nowhere — a later round that finds it again is told it is new, as its
    move to the page says it is.

    THE FINGERPRINT IS STABLE ACROSS REVIEWS BY DESIGN (`record_finding_comment_ids`), which
    is what lets one round's finding be recognised in the next with no model call.
    """
    if not earlier_round_ran(conn, installation_id, repo, pr, head_sha):
        return None
    rows = conn.execute(
        "SELECT f.fingerprint, count(DISTINCT r.head_sha) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND r.head_sha <> %s AND r.completed AND f.published AND f.held_by IS DISTINCT FROM %s "
        "AND f.fingerprint IS NOT NULL "
        "GROUP BY f.fingerprint",
        (installation_id, repo, pr, head_sha, STOOD_DOWN)).fetchall()
    return {fingerprint: int(rounds) for fingerprint, rounds in rows}


def record_addressed_notice(conn: Any, installation_id: int, repo: str, pr: int,
                            comment_id: int) -> int:
    """Remember that this thread has been told its code changed. Answers rows written.

    🔴 THE KEY IS OURS BECAUSE GITHUB WOULD NOT SET ITS OWN. `addressed.settle` named the
    thread's `isResolved` as what stops a second notice, and `resolveReviewThread` is
    refused for this App — so the notice went out again on every push. See the column's
    own comment in `schema.sql` for the measurement that bought it.

    EVERY ROW THAT SHARES THE COMMENT, so the column reads true of the whole thread
    rather than of whichever row happened to be selected. It is NOT what stops the second
    ask — `inline_findings_before` asks `EXISTS` over the COMMENT, so one marked row
    would do, and it has to: a re-review that finds the same defect records the standing
    comment on a NEW row (`record_finding_comment_ids`) that no earlier update could have
    reached. That row is the one the next pass selects, and it is why the key cannot be
    per row. `test_a_row_recorded_AFTER_the_notice_does_not_ask_again` is the shape that
    tells the two apart; two rows seeded up front do not.
    DOES NOT COMMIT, for `complete`'s reason.
    """
    return conn.execute(
        "UPDATE findings f SET addressed_notice_at = now() "
        "FROM reviews r WHERE r.review_id = f.review_id "
        "AND r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.comment_id = %s AND f.addressed_notice_at IS NULL",
        (installation_id, repo, pr, int(comment_id))).rowcount


def record_fixed(conn: Any, installation_id: int, repo: str, pr: int, comment_id: int, *, sha: str,
                 title: Optional[str], review_id: Optional[str] = None) -> int:
    """Remember that a later round CHECKED this thread's finding and called it fixed (spec 2026-11-02, R4). Answers rows
    written.

    THE THREAD'S EVERY ROW, and its notice with it, for `record_addressed_notice`'s reason: the next pass selects
    whichever row the comment was last recorded on, and a fixed finding is a told one — `addressed_notice_at` is what
    keeps a later round from checking it again when GitHub refused to resolve its thread and it was hidden instead.
    Written once: a finding already fixed keeps the head and the title it was fixed with.
    DOES NOT COMMIT, for `complete`'s reason.
    """
    return conn.execute(
        "UPDATE findings f SET fixed_at = now(), fixed_sha = %s, fixed_title = %s, fixed_review = %s, "
        "addressed_notice_at = coalesce(f.addressed_notice_at, now()) "
        "FROM reviews r WHERE r.review_id = f.review_id "
        "AND r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.comment_id = %s AND f.fixed_at IS NULL",
        (sha, title, review_id, installation_id, repo, pr, int(comment_id))).rowcount


def record_fixed_asked(conn: Any, installation_id: int, repo: str, pr: int, comment_id: int, *, digest: str) -> int:
    """Remember what the fixed check was asked over for this thread when it did NOT call it fixed (`findings.fixed_asked`):
    a later round asks again only when that digest changed (`handler._check_fixed`). Answers rows written.

    THE THREAD'S EVERY ROW, for `record_fixed`'s reason: the next pass selects whichever row the comment was last recorded
    on. OVERWRITTEN EACH TIME, unlike the fix: it is the latest question, not a fact that stays true.
    DOES NOT COMMIT, for `complete`'s reason.
    """
    return conn.execute(
        "UPDATE findings f SET fixed_asked = %s "
        "FROM reviews r WHERE r.review_id = f.review_id "
        "AND r.installation_id = %s AND r.repo = %s AND r.pr = %s AND f.comment_id = %s",
        (digest, installation_id, repo, pr, int(comment_id))).rowcount


def fixed_asked_in(conn: Any, installation_id: int, repo: str, pr: int) -> dict:
    """`{comment_id: digest}` — what the fixed check was last asked over, per thread of the pull request, where it was asked
    and did not call the finding fixed (`record_fixed_asked`). A thread never asked is not here."""
    rows = conn.execute(
        "SELECT DISTINCT f.comment_id, f.fixed_asked "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.comment_id IS NOT NULL AND f.fixed_asked IS NOT NULL",
        (installation_id, repo, pr)).fetchall()
    return {int(cid): digest for cid, digest in rows}


def fixed_in(conn: Any, installation_id: int, repo: str, pr: int) -> list:
    """Every finding of the pull request a round called fixed, one per thread, in the order they were fixed: what the
    redrawn comment's "Düzeltilenler" fold lists (`page.render`'s `fixed`). `title` is `None` where none was read."""
    rows = conn.execute(
        "SELECT DISTINCT ON (f.comment_id) f.comment_id, f.file, f.line, f.fixed_sha, f.fixed_title, f.fixed_at, "
        "f.fixed_review "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s AND f.fixed_at IS NOT NULL "
        "AND f.comment_id IS NOT NULL ORDER BY f.comment_id, f.fixed_at",
        (installation_id, repo, pr)).fetchall()
    return [{"comment_id": int(cid), "path": path, "line": line, "sha": sha, "title": title, "review": review}
            for cid, path, line, sha, title, _at, review in sorted(rows, key=lambda row: row[5])]


def one_row_per_comment_sql(scope: str, extra: str = "", per: str = "") -> str:
    """ONE FINDING ROW PER COMMENT: `(lens, reaction_up, reaction_down)` of the FIRST row
    hanging on each comment, over `findings f JOIN reviews r`, narrowed by `scope` — `" AND
    ..."` clauses whose placeholders the caller fills, in order. A row with no comment is its
    own unit (`-seq` cannot collide with a GitHub id, which is positive).

    THE UNIT A THUMB LANDS ON, and so the unit anything counted beside thumbs must count: a
    re-review that re-finds a fingerprint posts nothing and hangs its row on the STANDING
    comment, so a count of rows counts that one comment again on every push. The first row
    names the lens — the row whose finding the comment was posted for — so a re-review that
    files the same fingerprint under another lens does not move the reader's thumb to it.
    Written once, for `one_vote_per_comment_sql` and for the published column of
    `metrics.votes_by_lens_fleet`.

    `extra` IS ONE MORE COLUMN (`", r.repo AS vote_key"`), for a reader that groups the votes by something
    other than the lens — the Findings tab's repository table and the fleet's accounts table
    (`metrics._finding_votes_by`). It is chosen from a closed list by that one caller, never typed by a request,
    and it names the FIRST row's value, as the lens does: a standing comment belongs to one pull request, so
    its repository and its installation do not change between the rows that hang on it. The console's two lists of posted
    findings read more columns of that first row the same way (`posted.FOLD_COLUMNS`, one constant).

    `per` IS THE ONE UNIT THE FOLD IS TAKEN WITHIN (`"f.review_id"`), or `""` for none: İncelemeler counts and lists one
    REVIEW's findings, and a re-review whose row hangs on a comment an earlier round posted is that review's finding too —
    so there the rule is one row per comment per review, and a review's count and its detail's list fold alike. A column
    name chosen by its caller from code, as `extra` is."""
    unit = f"{per}, " if per else ""
    return (f"SELECT DISTINCT ON ({unit}coalesce(f.comment_id, -f.seq)) "
            "       f.lens, f.reaction_up, f.reaction_down" + extra + " "
            "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
            "WHERE TRUE" + scope +
            f" ORDER BY {unit}coalesce(f.comment_id, -f.seq), f.seq")


def one_vote_per_comment_sql(scope: str) -> str:
    """The query behind `metrics.totals`' found-useful figure and `metrics.votes_by_lens_fleet`: `(lens, up, down)`
    over the scanned rows of `one_row_per_comment_sql`, narrowed by `scope`.

    ONE VOTE PER STANDING COMMENT: a re-review that re-finds a fingerprint hangs its row on the
    comment already standing, and a table that summed rows would read one 👎 there once per
    re-review."""
    return ("SELECT d.lens, coalesce(sum(d.reaction_up), 0), coalesce(sum(d.reaction_down), 0) "
            "FROM (" + one_row_per_comment_sql(" AND f.reaction_up IS NOT NULL" + scope) + ") d "
            "GROUP BY d.lens")


#: What `findings.held_by` says of a finding this service kept off a pull request because the same
#: repository had already answered that fingerprint with a 👎 on an earlier one
#: (`handler._hold_declined_before`). Beside `STOOD_DOWN` and outside `HELD_REASONS`: the engine
#: published it, and the reader's own thumb is what held it.
DECLINED = "declined"


def _mark_held(conn: Any, review_id: str, marks: dict) -> int:
    """Write `held_by` on the review's rows: `marks` is `{fingerprint: mark}`. Answers how many rows were marked. DOES
    NOT COMMIT. The one writer for whatever the SERVICE holds after the engine.

    ONLY A PUBLISHED ROW THAT NOBODY HAS MARKED. The hold is handed the engine's published findings and nothing else; an
    unpublished twin has its own reason (`refuted` is the one `offered_for_publishing` refuses to offer), and a published
    one a hold already marked keeps the first reason, as `record_stood_down` keeps it. A fingerprint is every published,
    unmarked row of it, which is the decision `_hold_declined_before` takes: it drops every diagnostic of a declined
    fingerprint."""
    written = 0
    with conn.cursor() as cur:
        for fingerprint, mark in marks.items():
            cur.execute("UPDATE findings SET held_by = %s WHERE review_id = %s AND fingerprint = %s "
                        "AND published AND held_by IS NULL", (mark, review_id, fingerprint))
            written += cur.rowcount
    return written


#: What `findings.held_by` says of a finding of a commit's own review that stood down over the review a command bought
#: of the same commit (one-review-block, B9; `record_stood_down`). Beside `DECLINED` and outside `HELD_REASONS`: the
#: engine published it, and the round that found it showed it nowhere. EVERY READER THAT ASKS "WAS THIS SHOWN ON THE
#: PAGE" skips it — `findings_published_before` and `comments_shown_on`; every reader that asks "what did the engine
#: publish" (the console's counts and pages, the metrics) reads `published` as the engine wrote it.
STOOD_DOWN = "stood_down"


def record_stood_down(conn: Any, review_id: str) -> int:
    """Mark the findings of a review that stood down as shown nowhere: `held_by` says so — unless something held one
    already (`DECLINED`), whose mark is kept. Answers how many rows were marked.

    THE CONTROLLER'S RULINGS (one-review-block, B9, task 7 fix rounds 1 and 2): inside the switch a round that stands
    down posts nothing, so nothing it found was shown, and a later round that finds one again calls it new for the
    move (`block.fresh`) and for the tag (`summary._seen_before` over `findings_published_before`) alike. `published` IS
    NOT WRITTEN: it is the engine's word (`schema.sql`'s note on `held_by`), and the console keeps telling what the
    engine found. The readers that mean "shown" read this mark instead (`STOOD_DOWN`). DOES NOT COMMIT."""
    return conn.execute(
        "UPDATE findings SET held_by = coalesce(held_by, %s) WHERE review_id = %s AND published",
        (STOOD_DOWN, review_id)).rowcount


def record_held_by_reactions(conn: Any, review_id: str, fingerprints) -> int:
    """Mark the findings this service held because the repository had turned them down before
    (`DECLINED`). Answers how many rows were marked. DOES NOT COMMIT."""
    return _mark_held(conn, review_id, {fingerprint: DECLINED for fingerprint in fingerprints})


class EarlierComment(NamedTuple):
    """One comment that showed a fingerprint before (`earlier_comments_by_fingerprint`), as `handler._turned_down`
    judges it. The first four are the tuple this used to be, so a caller that hands a plain four-tuple is read the
    same way (`EarlierComment(*comment)`)."""

    comment_id: int
    #: What the thumbs timer wrote last on the comment — the finding's whole reading, what it carried included —
    #: or `None` twice when nothing has been read.
    up: Optional[int]
    down: Optional[int]
    pr: int
    #: What it carries from the comments its finding was on before it, deleted in a move (`_carried_sql`). GitHub
    #: asked about the comment counts its own reactions only, so a reading taken there adds these.
    carried_up: int = 0
    carried_down: int = 0
    #: A move deleted it (`retire_comment`): judged by its row, never asked about, never linked.
    gone: bool = False


def earlier_comments_by_fingerprint(conn: Any, installation_id: int, repo: str, pr: int,
                                    fingerprints) -> dict:
    """`{fingerprint: [EarlierComment, ...]}` — where this installation's OTHER pull requests of `repo`
    were already shown one of `fingerprints`, what the thumbs timer last read there (`None` twice for a
    comment it has not read), and the pull request the comment is on.

    ANOTHER PULL REQUEST, because inside one a re-found fingerprint already posts nothing and hangs
    its row on the standing comment (`record_finding_comment_ids`). THIS REPOSITORY AND THIS
    INSTALLATION, because a fingerprint is a hash of a place and a quote: the same vendored file
    in two repositories meets its twin, and neither reader answered for the other.

    AND THIS PULL REQUEST'S OWN COMMENTS THAT A MOVE DELETED (`retire_comment`, `gone`): the standing
    comment WAS what kept a re-found fingerprint off, and a finding its reader turned down goes with the
    old block and is not re-posted (spec B5.2) — so the record has to (R3). A deleted comment of another
    pull request comes back marked `gone` as well, so nobody reads it from GitHub or links it.

    One row per comment — a standing comment carries a row per re-review — with the counts of the
    row the timer wrote last (the order the automatic sensitivity's evidence used until 2026-10-27), and what the comment carries
    (`EarlierComment.carried_up`)."""
    wanted = sorted({str(f) for f in fingerprints if f})
    if not wanted:
        return {}
    rows = conn.execute(
        "SELECT DISTINCT ON (f.comment_id) f.fingerprint, f.comment_id, f.reaction_up, f.reaction_down, r.pr, "
        "       c.up, c.down, g.gone "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "CROSS JOIN LATERAL (" + _carried_sql("f.review_id", "f.comment_id") + ") c(up, down) "
        "CROSS JOIN LATERAL (SELECT " + _gone_sql("f.review_id", "f.comment_id") + ") g(gone) "
        "WHERE r.installation_id = %s AND r.repo = %s AND (r.pr <> %s OR g.gone) "
        "AND f.comment_id IS NOT NULL AND f.fingerprint = ANY(%s) "
        "ORDER BY f.comment_id, coalesce(f.reaction_observed_at, f.reaction_reread_at) DESC NULLS LAST, f.seq DESC",
        (installation_id, repo, pr, wanted)).fetchall()
    found: dict = {}
    for fingerprint, comment_id, up, down, earlier_pr, carried_up, carried_down, gone in rows:
        found.setdefault(fingerprint, []).append(EarlierComment(
            int(comment_id), up, down, int(earlier_pr), int(carried_up or 0), int(carried_down or 0), bool(gone)))
    return found


def record_fix_outcomes(conn: Any, review_id: str, *, offered, refused: dict) -> int:
    """Write, per finding, whether a one-click suggestion was offered and why not.

    `offered` is the short ids that got a button; `refused` is `{short_id: sentence}`.
    Answers how many rows were written.

    🔴 THE JOIN IS A PREFIX, because the two sides store different lengths of the same
    hash: the comment carries `fingerprint.SHORT` characters and this table stores the
    whole thing. `report._fingerprint12` and `learn.capture._fingerprint` are one
    function, so the prefix cannot mean two things — the same argument that makes the
    outcome loop's own join safe.

    A FINDING NOBODY ASKED ABOUT IS LEFT ALONE. Not published, not placed inline, or a
    review whose suggestion stage was switched off: the column stays NULL, which is the
    third state the CHECK constraint exists to preserve. DOES NOT COMMIT, for
    `complete`'s reason.
    """
    rows = [(True, None, rid) for rid in sorted(set(offered) - set(refused))]
    rows += [(False, str(why), rid) for rid, why in sorted(refused.items())]
    if not rows:
        return 0
    written = 0
    with conn.cursor() as cur:
        for offered_flag, why, short in rows:
            cur.execute(
                "UPDATE findings SET fix_offered = %s, fix_refused = %s "
                "WHERE review_id = %s AND left(fingerprint, %s) = %s",
                (offered_flag, why, review_id, len(short), short))
            written += cur.rowcount
    return written


def record_at_merge(conn: Any, seq: int, verdict: str) -> bool:
    """Write what the merge check found for one finding. Answers whether a row changed.
    Addressed by `seq`, `record_finding_reaction`'s reason. DOES NOT COMMIT."""
    cursor = conn.execute(
        "UPDATE findings SET at_merge = %s, at_merge_checked_at = now() WHERE seq = %s",
        (verdict, seq))
    return cursor.rowcount == 1


def record_finding_comment_ids(conn: Any, review_id: str, ids: dict) -> int:
    """Name the inline comment each finding got. Answers how many rows were updated.

    🔴 KEYED ON `(review_id, fingerprint)` AND NEVER ON THE FINGERPRINT ALONE. A
    fingerprint is stable across reviews BY DESIGN — that is the whole reason the inline
    dedupe works — so an UPDATE keyed on it alone would reach back into every earlier
    review that found the same defect and overwrite ids belonging to comments on other
    pull requests. Every reaction read afterwards would be filed against the wrong row.

    THE IDS ARE PULL-REVIEW COMMENT IDS (`/pulls/comments/{id}`), which is a different
    resource and a different id space from `reviews.comment_id`. See the schema.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    written = 0
    for fingerprint, comment_id in (ids or {}).items():
        cursor = conn.execute(
            "UPDATE findings SET comment_id = %s "
            "WHERE review_id = %s AND fingerprint = %s",
            (comment_id, review_id, fingerprint),
        )
        written += cursor.rowcount
    return written


def posted_ids(conn: Any, *, installation_id: int, repo: str, pr: int, head_sha: str) -> dict:
    """`{short id: inline comment id}` for the findings the reviews of one head published, the join a redrawn summary
    needs for the rows its own round listed (`page.regroup`'s `ids`): a row the page drew before its comment was posted
    carries the id a reader sees, and the thread is found by the comment this names.

    AN ID TWO COMMENTS SHARE IS LEFT OUT, never resolved to either: two findings on one line in one category carry one
    id (`fingerprint.shared`), and so does a finding a second review of the same head posted again. A row the join
    cannot name stays where the round drew it, and the next round draws the page whole. A twin of the page itself never
    asks: one of the two may be all the record holds, and its stamp key is not a bare id (`page._STAMP_ROW`).

    By `(installation, repository, pull request, head)` and nothing narrower, because the page is stamped with its
    head and not with the review that drew it — a retry and a commanded review of one commit write the same page."""
    from diffox.comment.fingerprint import SHORT  # noqa: PLC0415

    rows = conn.execute(
        "SELECT left(f.fingerprint, %s), array_agg(DISTINCT f.comment_id) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s AND r.head_sha = %s "
        "AND f.published AND f.comment_id IS NOT NULL AND f.fingerprint IS NOT NULL "
        "GROUP BY 1",
        (SHORT, installation_id, repo, pr, head_sha)).fetchall()
    return {key: int(ids[0]) for key, ids in rows if len(ids) == 1}


# --- a comment deleted when its review block moved (one-review-block, spec R1–R4) -----------------------------
#
# A later round with something new posts a new review block, re-posting every open finding, and deletes the old
# block's inline comments (spec B5). The record assumed a comment lives for ever, and a ROW HOLDS ONE READING while a
# moved finding has had two comments: the deleted one, whose reactions can never be read again, and its re-post,
# which starts at nothing on GitHub. So the round that deletes a comment keeps what it held (`retire_comment`), a
# re-post moves the finding's rows onto the new comment (`repost`) so every reader keyed on `comment_id` still
# meets ONE finding, and every reading of a re-post is written as its own count PLUS what it carried. The rows keep
# holding the finding's whole reading, and every reader of them — the console, the metrics, the holds — reads on as
# before.

#: THE FUNNEL KEY OF THE ROUND THAT MOVED ITS REVIEW BLOCK: every inline comment it deleted, as
#: `{"<comment id>": {"up": int|null, "down": int|null, "reposted_as": int|null}}` — the finding's reading as the
#: comment went, what it carried from any comment before it included; and the comment its finding was re-posted
#: as, `null` while it was not (it went with the old block: its lines changed, its thread was resolved, its reader
#: said no). IN THE MOVING ROUND'S FUNNEL AND NOT IN A COLUMN: the reaction columns hold one reading per row, a
#: deleted comment has no row of its own to hold it, and `schema.sql` is a release's schema path; the funnel is
#: where a round already keeps what it did (`posted`, `settled`, the block it published into). The record outlives
#: the process (`CLAUDE.md`), and nothing else does.
RETIRED_COMMENTS = "retired_comments"


def _retired_of(review: str) -> str:
    """SQL: `{review}.funnel`'s retired comments as a JSON object — `{}` for a round that deleted none."""
    return (f"CASE WHEN jsonb_typeof({review}.funnel->'{RETIRED_COMMENTS}') = 'object' "
            f"THEN {review}.funnel->'{RETIRED_COMMENTS}' ELSE '{{}}'::jsonb END")


def _gone_sql(review_id: str, comment: str) -> str:
    """SQL: whether `comment` is one a move deleted — some round of `review_id`'s pull request retired it. Both
    arguments are SQL (a column, or `%s`). A comment belongs to one pull request, so the pull request is the scope,
    which is also what keeps the lookup on `reviews`' own index."""
    return ("EXISTS (SELECT 1 FROM reviews own JOIN reviews retirer ON retirer.installation_id = own.installation_id "
            "AND retirer.repo = own.repo AND retirer.pr = own.pr "
            f"WHERE own.review_id = {review_id} AND {_retired_of('retirer')} ? ({comment})::text)")


def _carried_sql(review_id: str, comment: str) -> str:
    """SQL, one row: `(up, down)` that `comment` CARRIES — summed over the comments of `review_id`'s pull request
    that a move deleted and re-posted as it — NULL twice when it carries nothing. Arguments as `_gone_sql`'s.

    WHAT EVERY READING OF A COMMENT ADDS ITS OWN COUNT TO (`record_finding_reaction`,
    `record_finding_second_reading`, `retire_comment`, and `handler._turned_down` reading GitHub live): GitHub counts
    the re-post's reactions only, and the finding's are the deleted comment's too. A chain carries through, because
    each deleted comment's entry is its whole reading as it went."""
    return ("SELECT sum((moved.value->>'up')::int), sum((moved.value->>'down')::int) "
            "FROM reviews own JOIN reviews mover ON mover.installation_id = own.installation_id "
            "AND mover.repo = own.repo AND mover.pr = own.pr "
            f"CROSS JOIN LATERAL jsonb_each({_retired_of('mover')}) moved "
            f"WHERE own.review_id = {review_id} AND moved.value->>'reposted_as' = ({comment})::text")


#: SQL after `UPDATE findings ... FROM`: the rows of `%s`'s pull request that name the comment `%s`. Through the pull
#: request's reviews and not by `comment_id` alone: `findings` has no index on it, and the reviews and
#: `findings_by_review` do the narrowing (`inline_findings_before` says the same of its subqueries).
_ROWS_OF_THE_COMMENT = ("reviews r JOIN reviews own ON own.installation_id = r.installation_id "
                        "AND own.repo = r.repo AND own.pr = r.pr "
                        "WHERE own.review_id = %s AND r.review_id = findings.review_id AND findings.comment_id = %s")


def _retired_by(conn: Any, review_id: str, *, doing: str) -> dict:
    """The comments `review_id`'s round has retired so far, by id, from its funnel. RAISES `ReviewRowMissing` with no
    row: the round that moves a block is a review whose row the front door filed."""
    row = conn.execute("SELECT funnel FROM reviews WHERE review_id = %s", (review_id,)).fetchone()
    if row is None:
        raise ReviewRowMissing(f"no reviews row for {review_id!r} {doing}: the round that moves a review block "
                               "has a row before it posts anything, so this means the identity drifted")
    funnel = row[0] if isinstance(row[0], dict) else {}
    retired = funnel[RETIRED_COMMENTS] if RETIRED_COMMENTS in funnel else {}
    return retired if isinstance(retired, dict) else {}


def retire_comment(conn: Any, *, comment_id: int, up: "int | None", down: "int | None",
                   review_id: str) -> None:
    """Keep what an inline comment held, because the round `review_id` is deleting it: write its final reading onto
    the rows of the finding it carried, and see that nothing asks about it again.

    `up`/`down` ARE GITHUB'S COUNTS ON THE COMMENT, read just before the delete (`thumbs.read_one_finding`), and the
    finding's reading is that PLUS what the comment carried from any comment before it (`_carried_sql`). `None`
    twice is a read that failed, and is never written as 0: the rows keep what the thumbs timer last wrote on them,
    and that is the reading kept. Half a reading is a caller's mistake, refused.

    NOTHING ASKS AGAIN, on two marks. The rows are stamped `reaction_reread_at` — read for the last time, the state
    a second reading after the close leaves — which takes them out of both thumbs queues and refuses both writers.
    And the round records the comment in its funnel (`RETIRED_COMMENTS`), which is what `inline_findings_before`
    (no deleted comment is handed to `addressed.judge`, or linked from the table) and
    `earlier_comments_by_fingerprint` (a deleted comment is judged by its row, never read or linked, and its 👎
    keeps a re-found finding off this pull request too) read. A finding re-posted afterwards leaves both behind
    (`repost`).

    `review_id` IS THE ROUND THAT MOVES THE BLOCK: the record is its own, and its pull request is what narrows the
    rows. It survives that round's engine running again (`complete` keeps `RETIRED_COMMENTS`).

    DOES NOT COMMIT, AND NEITHER DOES THE CALLER BEFORE THE DELETE (ruling 3 of one-review-block's Task 5): the caller
    writes this in the claim's own transaction BEFORE it deletes the comment on GitHub (`handler._block_keep`, ordered
    by `block.publish`), and the reading is committed with the review when the worker commits it. Not committed
    mid-round, because committing the claim would hand its row away while the review runs; and not on a connection of
    its own, because that one would wait on the row `complete` locked. So the one window that loses a reading is a
    process that dies between the DELETE and the worker's commit: this rolls back, the comment is gone, and the thumbs
    timer takes the 404 it answers as final (`record_finding_gone`) — the rows keep what the timer last wrote on them
    and are asked nothing more. The reactions given since that reading are lost in that window only (R1)."""
    if (up is None) != (down is None):
        raise TypeError("retire_comment needs both counts or neither: `None` is a read that failed, and half a "
                        f"reading ({up!r}, {down!r}) would be written as a count nobody took")
    retired = _retired_by(conn, review_id, doing=f"to retire comment {comment_id}")
    carried_up, carried_down = conn.execute(_carried_sql("%s", "%s"), (review_id, int(comment_id))).fetchone()
    if up is not None:
        final = (int(up) + (carried_up or 0), int(down) + (carried_down or 0))
        conn.execute("UPDATE findings SET reaction_up = %s, reaction_down = %s, "
                     "reaction_observed_at = statement_timestamp(), reaction_reread_at = statement_timestamp() "
                     "FROM " + _ROWS_OF_THE_COMMENT, (*final, review_id, int(comment_id)))
    else:
        last = conn.execute(
            "SELECT f.reaction_up, f.reaction_down FROM findings f "
            "JOIN reviews r ON r.review_id = f.review_id JOIN reviews own ON own.installation_id = r.installation_id "
            "AND own.repo = r.repo AND own.pr = r.pr "
            "WHERE own.review_id = %s AND f.comment_id = %s AND f.reaction_up IS NOT NULL "
            "ORDER BY coalesce(f.reaction_observed_at, f.reaction_reread_at) DESC NULLS LAST, f.seq DESC LIMIT 1",
            (review_id, int(comment_id))).fetchone()
        final = tuple(last) if last is not None else (carried_up, carried_down)
        conn.execute("UPDATE findings SET reaction_reread_at = statement_timestamp() FROM " + _ROWS_OF_THE_COMMENT,
                     (review_id, int(comment_id)))
    entry = retired[str(comment_id)] if str(comment_id) in retired else {}
    reposted_as = entry["reposted_as"] if isinstance(entry, dict) and "reposted_as" in entry else None
    conn.execute(
        "UPDATE reviews SET funnel = funnel || jsonb_build_object(%s::text, "
        + _retired_of("reviews") + " || jsonb_build_object(%s::text, %s::jsonb)) WHERE review_id = %s",
        (RETIRED_COMMENTS, str(comment_id),
         json.dumps({"up": final[0], "down": final[1], "reposted_as": reposted_as}), review_id))


def repost(conn: Any, *, old_comment_id: int, new_comment_id: int, review_id: str) -> None:
    """The comment `new_comment_id` carries the finding `old_comment_id` did: the round `review_id` re-posted it in
    the block it moved to, and the old one is deleted. AFTER `retire_comment` of the old one, in the same round —
    refused otherwise, because moved first, the old comment would name no row when its reading arrived.

    THE ROWS MOVE ONTO THE NEW COMMENT, every one of the pull request's that named the old. That is what keeps one
    finding one comment to every reader keyed on `comment_id` — the votes counted once (`one_row_per_comment_sql`),
    one row in the next round's table, linked to the thread that exists (`inline_findings_before`) — and what puts
    the re-post in the thumbs queues at all: a carried finding that this round did not find again has no row of its
    own. Their reading, the old comment's final one, is what the round recorded the new one as carrying, so a
    later reading of the re-post adds to it (`_carried_sql`). Their `reaction_reread_at` is cleared: the stamp said
    the old comment would be asked nothing more, and the new one is asked once more after the pull request closes.

    DOES NOT COMMIT, for `complete`'s reason."""
    if int(old_comment_id) == int(new_comment_id):
        raise ValueError(f"comment {old_comment_id} cannot be re-posted as itself")
    retired = _retired_by(conn, review_id, doing=f"to re-post comment {old_comment_id}")
    if str(old_comment_id) not in retired or not isinstance(retired[str(old_comment_id)], dict):
        raise ValueError(
            f"retire_comment(comment_id={old_comment_id}, review_id={review_id!r}) first: the reading has to be "
            "kept before the rows move, or the deleted comment's reactions have nowhere to go")
    entry = dict(retired[str(old_comment_id)])
    if "reposted_as" in entry and entry["reposted_as"] not in (None, int(new_comment_id)):
        raise ValueError(f"comment {old_comment_id} was already re-posted as {entry['reposted_as']}, "
                         f"not {new_comment_id}: one finding is one comment")
    conn.execute("UPDATE findings SET comment_id = %s, reaction_reread_at = NULL FROM " + _ROWS_OF_THE_COMMENT,
                 (int(new_comment_id), review_id, int(old_comment_id)))
    entry["reposted_as"] = int(new_comment_id)
    conn.execute("UPDATE reviews SET funnel = jsonb_set(funnel, ARRAY[%s, %s]::text[], %s::jsonb) "
                 "WHERE review_id = %s",
                 (RETIRED_COMMENTS, str(old_comment_id), json.dumps(entry), review_id))


def record_finding_reaction(conn: Any, seq: int, *, comment_id: int, up: int, down: int) -> bool:
    """Write what the scan found on one finding's comment. Answers whether a row changed.

    INTEGERS ONLY, AND `0` IS A MEASUREMENT — `record_reaction`'s rule, one level down and
    for the same reason: the columns are nullable so that "nobody has looked yet" and
    "somebody looked and found nothing" are different rows.

    ADDRESSED BY `seq` AND NOT BY FINGERPRINT, because a fingerprint names a defect and
    this names a ROW. The same defect found in two reviews has two comments and two
    readings, and only the primary key can tell them apart.

    🔴 AND BY `comment_id`, THE COMMENT THE READING IS OF, because a row can change comments under the scan
    (one-review-block, the final review's I1). The timer lists `(seq, comment_id)` at the start of one long
    transaction and writes later; a move that commits in between deletes the listed comment and moves the row onto
    its re-post (`repost`, which also clears `reaction_reread_at`). Keyed on `seq` alone, the deleted comment's
    counts were written onto the re-post's row, counted again on top of what the re-post carries — and its 404 made
    `record_finding_gone` stamp the RE-POST read for the last time, so no reaction on it was ever read. A row that
    names another comment now answers False: the move kept the old comment's reading (`retire_comment`).

    The observation time belongs to this successful write, not the transaction start:
    one timer transaction reads shared comments on several rows in sequence.

    WHAT IS WRITTEN IS THE COUNTS PLUS WHAT THE COMMENT CARRIES (`_carried_sql`): a re-post's
    reactions on GitHub are its own, and the finding's include the comment a move deleted
    under it. Nothing for every comment that was never re-posted. A ROW ASKED FOR THE LAST
    TIME (`reaction_reread_at`: after the close, or as its comment was deleted —
    `retire_comment`) takes no reading, for `record_finding_second_reading`'s reason, and
    answers False; `findings_awaiting_reaction` does not list it.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    if up is None or down is None:
        raise TypeError(
            "record_finding_reaction needs two integers: `None` means the reactions "
            "could not be read, and writing it as 0 would put 'nobody reacted' in the "
            "record for a comment nobody managed to ask about. Leave the row alone."
        )
    cursor = conn.execute(
        "UPDATE findings f SET (reaction_up, reaction_down) = ("
        "    SELECT %s + coalesce(c.up, 0), %s + coalesce(c.down, 0) "
        "    FROM (" + _carried_sql("f.review_id", "f.comment_id") + ") c(up, down)), "
        "reaction_observed_at = statement_timestamp() "
        "WHERE f.seq = %s AND f.comment_id = %s AND f.reaction_reread_at IS NULL",
        (int(up), int(down), seq, int(comment_id)),
    )
    return cursor.rowcount == 1


def findings_awaiting_reaction(conn: Any, *, limit: int = FINDING_SLICE) -> list:
    """`(seq, repo, comment_id)` for findings commented on and never asked about.

    NEWEST FIRST by `seq`, which is `findings`' own insertion order — this table has no
    `created_at`, and rule 6 at the top of it says that order is a recorded fact rather
    than an accident. Newest first for `reviews_awaiting_reaction`'s reason: a reaction
    arrives soon after the comment far more often than long after it.

    THE FILTER IS `reaction_up IS NULL`, matching `findings_awaiting_reaction`'s partial
    index exactly. Reading `reaction_down` instead would return the same rows today and
    stop using the index the moment either column is written alone.

    THE JOIN IS TO `reviews` FOR THE REPO, because `findings` does not carry one — and it
    must not: a finding belongs to a review and a review belongs to a repository, and a
    second copy of the name is a second thing that can be wrong.

    AND NOT A ROW ASKED FOR THE LAST TIME (`reaction_reread_at`): one whose comment a move
    deleted before anybody read it, and whose final read failed (`retire_comment`), has no
    reading and never will — listed, it is a 404 asked every hour for ever. No other row is
    stamped without a reading, so this changes nothing else, and the partial index still
    serves the filter it was built for. `record_finding_reaction` refuses the same rows.
    """
    rows = conn.execute(
        "SELECT f.seq, r.repo, f.comment_id FROM findings f "
        "JOIN reviews r ON r.review_id = f.review_id "
        "WHERE f.comment_id IS NOT NULL AND f.reaction_up IS NULL AND f.reaction_reread_at IS NULL "
        "ORDER BY f.seq DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


# --- the second reading, when the pull request closes ---------------------------------
#
# The two queries above ask each comment ONCE, at the first hourly tick after it exists.
# Measured 2026-09-21 on this repository's own comments with GitHub's own timestamps: a third of the
# human 👍/👎 arrived after that tick and were never read. So a comment read once is asked
# ONE more time after its pull request closes — the moment the conversation is over, which
# bounds the cost at one more request per comment instead of a scan that asks forever.
#
# `reaction_reread_at` NULL is "not read a second time yet"; a timestamp is when it was.
# The counts overwrite the first reading's: it is the same comment asked later, and a
# thumb taken back is as much the reader's answer as a new one. Every reader of the thumbs
# reads the columns, so it follows without a step of its own.


#: WHAT "DUE A SECOND READING" MEANS, written ONCE and read by both the queue and the
#: writer. A gate and the value it selects must search the same set, and the first guard
#: on the writer restated three of the queue's four conditions by hand — the dropped one was
#: `comment_id IS NOT NULL`. The partial
#: indexes in `schema.sql` carry the same predicate.
_REVIEW_DUE = ("comment_id IS NOT NULL AND reaction_up IS NOT NULL "
               "AND closed_at IS NOT NULL AND reaction_reread_at IS NULL")
#: The finding's own half. The close is its REVIEW'S, which the queue joins and the writer
#: asks through `EXISTS` — the one condition `findings` cannot answer about itself. `{t}` is
#: the table prefix: the queue reads `findings f`, the writer the bare table.
_FINDING_DUE = ("{t}comment_id IS NOT NULL AND {t}reaction_up IS NOT NULL "
                "AND {t}reaction_reread_at IS NULL")


def reviews_awaiting_second_reading(conn: Any, *, limit: int = REVIEW_SLICE) -> list[tuple[str, str, int]]:
    """`(review_id, repo, comment_id)` for reviews read once whose pull request has closed
    since, and that have not been read a second time.

    READ ONCE FIRST, DELIBERATELY: a row the first pass never reached is still in ITS
    queue (`reviews_awaiting_reaction`). A comment the first pass reads AFTER the close is
    eligible from then on, and `thumbs.main` takes this queue before its first pass so
    that comment is asked again at the next tick rather than seconds later. The filter
    matches the partial index `reviews_awaiting_second_reading` exactly, for the first
    pass's reason. Most recently closed first: the conversation that just ended is the one
    whose late votes are still arriving, and it is served ahead of any backlog.
    """
    rows = conn.execute(
        "SELECT review_id, repo, comment_id FROM reviews "
        "WHERE " + _REVIEW_DUE + " ORDER BY closed_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def findings_awaiting_second_reading(conn: Any, *, limit: int = FINDING_SLICE) -> list:
    """`(seq, repo, comment_id)` for findings read once whose pull request has closed since.

    THE CLOSE IS THE REVIEW'S, joined for the repo in the first pass's way: `findings`
    carries neither, and `record_merge` stamps `closed_at` on every review row of the pull
    request, so every finding of it becomes eligible together.
    """
    rows = conn.execute(
        "SELECT f.seq, r.repo, f.comment_id FROM findings f "
        "JOIN reviews r ON r.review_id = f.review_id "
        "WHERE " + _FINDING_DUE.format(t="f.") + " AND r.closed_at IS NOT NULL "
        "ORDER BY r.closed_at DESC, f.seq DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def record_second_reading(conn: Any, review_id: str, *, comment_id: int, up: int, down: int) -> bool:
    """Write what the second reading found on one review's comment, and when. Answers
    whether the row took it.

    INTEGERS ONLY, for `record_reaction`'s reason: `None` is a reading that failed, and
    writing it would stamp the row read and lose its one second chance.

    THE WRITER SEARCHES THE QUEUE'S SET — `_REVIEW_DUE`, the one predicate
    `reviews_awaiting_second_reading` selects on, because a gate and the value it selects
    must search the same set. Without them a direct call could stamp an
    open pull request, whose second chance would then be gone before it closed, and a
    second call would overwrite a reading already taken. A row outside the set answers
    False and is left exactly as it was — and so does one that no longer names `comment_id`,
    the comment the reading is of (`record_finding_reaction` says why). DOES NOT COMMIT.
    """
    if up is None or down is None:
        raise TypeError("record_second_reading needs two integers; leave the row alone "
                        "when the reactions could not be read (see `record_reaction`)")
    return conn.execute(
        "UPDATE reviews SET reaction_up = %s, reaction_down = %s, reaction_reread_at = now() "
        "WHERE review_id = %s AND comment_id = %s AND " + _REVIEW_DUE,
        (int(up), int(down), review_id, int(comment_id)),
    ).rowcount == 1


def record_finding_second_reading(conn: Any, seq: int, *, comment_id: int, up: int, down: int) -> bool:
    """`record_second_reading` one level down, addressed by `seq` and the comment the reading is of for
    `record_finding_reaction`'s reasons, and guarded by the set its queue selects:
    `_FINDING_DUE` plus a review whose pull request has closed. The counts are written with
    what the comment carries added, `record_finding_reaction`'s rule (`_carried_sql`): the
    second reading of a re-post is the finding's too.
    DOES NOT COMMIT."""
    if up is None or down is None:
        raise TypeError("record_finding_second_reading needs two integers; leave the row "
                        "alone when the reactions could not be read (see `record_reaction`)")
    return conn.execute(
        "UPDATE findings SET (reaction_up, reaction_down) = ("
        "    SELECT %s + coalesce(c.up, 0), %s + coalesce(c.down, 0) "
        "    FROM (" + _carried_sql("findings.review_id", "findings.comment_id") + ") c(up, down)), "
        "reaction_reread_at = statement_timestamp(), reaction_observed_at = statement_timestamp() "
        "WHERE seq = %s AND comment_id = %s AND " + _FINDING_DUE.format(t="") + " "
        "AND EXISTS (SELECT 1 FROM reviews r WHERE r.review_id = findings.review_id "
        "AND r.closed_at IS NOT NULL)",
        (int(up), int(down), seq, int(comment_id)),
    ).rowcount == 1


def record_summary_comment_gone(conn: Any, *, installation_id: int, repo: str, pr: int, comment_id: int) -> int:
    """The summary issue comment `comment_id` is gone from the pull request: every row of it that names the comment is
    asked nothing more. Answers how many rows took it.

    WHO DELETES ONE (one-review-block, B1): a round that publishes into a review block takes off the page the summary
    comment earlier rounds of the pull request — rounds with no findings, before there was a block — wrote into
    (`handler._off_the_page`). Each of those rows names it in `reviews.comment_id`, and the two summary passes would
    ask a 404 every hour for ever. Each is stamped `reaction_reread_at`, read for the last time, keeping what it read
    (nothing, or the first reading): `reviews_awaiting_reaction`, `record_reaction` and `_REVIEW_DUE` leave it out.
    THE PULL REQUEST IS THE SCOPE, because an issue comment belongs to one, and the column is kept: the row's summary
    WAS published (`_PUBLISHED`), which is what a redelivery of its head reads.

    DOES NOT COMMIT, for `complete`'s reason."""
    return conn.execute(
        "UPDATE reviews SET reaction_reread_at = statement_timestamp() "
        "WHERE installation_id = %s AND repo = %s AND pr = %s AND comment_id = %s AND reaction_reread_at IS NULL",
        (installation_id, repo, pr, int(comment_id))).rowcount


def record_review_gone(conn: Any, review_id: str, *, comment_id: int) -> bool:
    """GitHub answered 404 for `review_id`'s summary comment `comment_id` (`thumbs`, both summary passes): it and every
    row of the pull request naming it are asked nothing more (`record_summary_comment_gone`). Answers whether a row
    took it. The finding's twin is `record_finding_gone`, for its reason: the round that deleted the comment may have
    died before its record of that committed.

    🔴 THE COMMENT IS THE ONE THE 404 WAS FOR, never the one the row names by the time this runs: a round that commits
    between the scan's listing and this write can have pointed the row at the pull request's living summary, and
    stamping THAT comment's rows would stop reading a comment that stands (`record_finding_reaction` says the same
    one table down). A row that names another comment now answers False. DOES NOT COMMIT."""
    row = conn.execute("SELECT installation_id, repo, pr, comment_id FROM reviews "
                       "WHERE review_id = %s AND comment_id = %s AND reaction_reread_at IS NULL",
                       (review_id, int(comment_id))).fetchone()
    if row is None:
        return False
    installation_id, repo, pr, comment_id = row
    return record_summary_comment_gone(conn, installation_id=installation_id, repo=repo, pr=pr,
                                       comment_id=comment_id) > 0


def comments_shown_on(conn: Any, *, installation_id: int, repo: str, pr: int, review_id: str) -> set:
    """The fingerprints an inline comment of this pull request has shown and still names, by the record: every other
    round's finding that carries a comment id no move retired (`retire_comment`, `_gone_sql`).

    WHAT IT IS FOR (one-review-block, ruling 4): a finding found again whose comment is NOT on the page was taken
    off it by a person — a move that took it is in the record, and a re-post moved its rows onto the comment that
    replaced it (`repost`). Such a comment is not posted again (`block.fresh`). `review_id`'s own rows are left out:
    they name what this round itself placed. NOR A ROUND'S THAT STOOD DOWN (`STOOD_DOWN`, B9): it showed nothing, and
    names no comment (`handler._review_in`) — said here too, so a comment id written on such a row by any other path
    could not make its finding read as one a person deleted."""
    rows = conn.execute(
        "SELECT DISTINCT f.fingerprint FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s AND r.review_id <> %s "
        "AND f.comment_id IS NOT NULL AND f.fingerprint IS NOT NULL AND f.held_by IS DISTINCT FROM %s "
        "AND NOT " + _gone_sql("f.review_id", "f.comment_id"),
        (installation_id, repo, pr, review_id, STOOD_DOWN)).fetchall()
    return {str(row[0]) for row in rows}


def record_finding_gone(conn: Any, seq: int, *, comment_id: int) -> bool:
    """GitHub answered 404 for this finding's comment `comment_id`: the row is asked nothing more. Answers whether the
    row took it.

    THE ROW KEEPS WHAT IT HOLDS — the last reading the timer or a move wrote (`retire_comment`), or none — and is
    stamped `reaction_reread_at`, read for the last time, which takes it out of both finding queues
    (`findings_awaiting_reaction`, `_FINDING_DUE`). Nothing is written as a count: a comment that is gone said nothing.

    WHY A 404 IS FINAL (one-review-block, Task 5): a move deletes inline comments, and the reading it keeps first
    lives in the claim's transaction, committed only after the review returns. A process that dies between the
    DELETE and that commit leaves a row naming a comment that is gone and no stamp — and without this it would be
    asked about every hour for ever. A comment a maintainer deleted ends the same way, which is what it always meant.

    🔴 ONLY WHILE THE ROW STILL NAMES `comment_id`, the comment the 404 was for (`record_finding_reaction` says why):
    after a move the row names the re-post, which stands, and stamping it would leave every reaction on it unread.

    DOES NOT COMMIT, for `complete`'s reason."""
    return conn.execute(
        "UPDATE findings SET reaction_reread_at = statement_timestamp() "
        "WHERE seq = %s AND comment_id = %s AND reaction_reread_at IS NULL", (seq, int(comment_id))).rowcount == 1



# --- sessions and payments (customer-panel spec 2026-09-02) -------------------------

def _utcnow():
    import datetime as _dt  # noqa: PLC0415
    return _dt.datetime.now(_dt.timezone.utc)


def open_session(conn: Any, *, token_id_hash: str, github_user_id: int, login: str,
                 token: str, expires_at) -> None:
    """Record a signed-in customer. The cookie carries the id; this row carries the token.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    conn.execute(
        "INSERT INTO user_sessions (token_id_hash, github_user_id, login, token, expires_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (token_id_hash, github_user_id, login, token, expires_at),
    )


def session_by_token_id(conn: Any, token_id_hash: str, now=None) -> "tuple | None":
    """`(github_user_id, login, token, expires_at)`, or `None` — and an expired row is
    deleted on the way out, so "absent" and "expired" are one answer for every caller."""
    row = conn.execute(
        "SELECT github_user_id, login, token, expires_at FROM user_sessions "
        "WHERE token_id_hash = %s", (token_id_hash,)).fetchone()
    if row is None:
        return None
    moment = now if now is not None else _utcnow()
    if row[3] <= moment:
        close_session(conn, token_id_hash)
        return None
    return (row[0], row[1], row[2], row[3])


def close_session(conn: Any, token_id_hash: str) -> None:
    conn.execute("DELETE FROM user_sessions WHERE token_id_hash = %s", (token_id_hash,))


def sweep_sessions(conn: Any, now=None) -> int:
    """Delete every expired session; answers how many. For `reconcile`'s timer."""
    moment = now if now is not None else _utcnow()
    return conn.execute("DELETE FROM user_sessions WHERE expires_at <= %s",
                        (moment,)).rowcount


def sweep_forged(conn: Any) -> int:
    """Delete `forged` deliveries past the redelivery window; answers how many.

    🔴 A `forged` ROW IS A STRANGER'S REQUEST AND NOTHING EVER DELETED ONE. Until
    2026-09-14 the front door stored the raw body before the signature was checked — it
    had to, the bytes are what the HMAC is computed over — and flipped the row to
    `forged` when the check failed; every unsigned request that reached the public
    route left a permanent row, and its body, on the box that also holds production
    Postgres, and there was no `DELETE FROM webhook_deliveries` anywhere in this package
    to clear one. SINCE THAT DATE the `/webhook` route refuses a bad signature before
    its first statement, so the public path writes no `forged` row at all any more —
    only a direct `handle()` caller, which keeps its own step 2 for exactly this, and a
    row written before 2026-09-14, can still carry the state. This sweep remains for
    those. `webhook.MAX_BODY_BYTES` bounds how big each one was; this bounds how long
    they stay.

    THE WINDOW IS `reconcile.REDELIVERY_WINDOW` AND IS READ FROM IT rather than retyped:
    it is GitHub's own retention for a manual re-delivery, so inside it a row is still
    something `reconcile` can be asked about, and a number written down twice is a number
    that drifts. IMPORTED IN THE FUNCTION because `reconcile` is the reconcile timer's
    module and this one is imported by the request path; the edge is real but it does not
    need to exist at import time.

    ONLY `forged`, and the state is what the `WHERE` keys on: a `done` row is the record
    that a review happened and a `received` row is what `scan_stranded` reports. Does not
    commit; the caller owns the transaction, which is this module's rule throughout.
    """
    from diffox.service.reconcile import REDELIVERY_WINDOW  # noqa: PLC0415

    return conn.execute(
        "DELETE FROM webhook_deliveries WHERE state = %s AND received_at < now() - %s",
        (STATE_FORGED, REDELIVERY_WINDOW),
    ).rowcount


#: HOW LONG A DELIVERY'S BODY STAYS AS GITHUB SENT IT (2026-09-21). Everything that takes a
#: body whole — the claim, the replay check, the re-decision of a stranded row, an admission's
#: release — reads rows still `received`, `pending`, `claimed`, `not_allowed` or `no_key`, which
#: `forget_old_bodies` never touches; this many days is long past all of them, and long enough
#: that last month's traffic can still be asked about in the bytes it arrived as.
BODY_KEPT_DAYS = 30

#: THE STATES WHOSE BODY NO READER TAKES WHOLE AGAIN, LISTED RATHER THAN DERIVED AS
#: "EVERYTHING BUT". A state added later is then kept until somebody lists it here, which is
#: the safe direction: a new state a worker still claims from would otherwise lose its body
#: the day it aged past `BODY_KEPT_DAYS` — and
#: `test_every_stored_state_is_either_forgotten_or_named_as_kept` makes that default a
#: decision somebody took. `no_key` is not here either, for `not_allowed`'s first reason: a key's save releases it
#: whole (`release_onto_own_key`) — and it is not kept for ever, because a hold lapses to `no_trigger` after
#: `BODY_KEPT_DAYS` (`lapse_key_holds`), which is here. `not_allowed` is the terminal-looking state that is NOT here: an
#: admission releases it whole through `route_of` (`release_waiting`), and two readers cast
#: its body to JSON in SQL, both through `REFUSED_INSTALLATION`: `waiting_deliveries` (the
#: fleet page's waiting count and the Müşteri head's Onayla) and the Teslimatlar tab of an
#: account still waiting (`metrics.deliveries_on`, which lists and counts those rows).
FORGETTABLE_STATES = (STATE_DONE, STATE_FAILED, STATE_NO_TRIGGER, STATE_DUPLICATE, STATE_BOT_LOOP,
                      STATE_OUTSIDER, STATE_CAPPED, STATE_INSTALLATION_RECORDED,
                      STATE_MERGE_RECORDED, STATE_UNKNOWN_INSTALLATION, STATE_FORGED)

#: WHAT AN OLD BODY IS STILL ASKED, AND SO ALL THAT IS KEPT OF IT. `release_waiting` reads
#: every signed `pull_request` delivery since an installation's oldest refused one, IN ANY
#: STATE, to learn whether a waiting pull request was closed or turned back into a draft;
#: these are the fields it reads. Each is kept at its own path with its own JSON type, so
#: every answer — "absent" included — is the one the whole body gave. A title, a
#: description, a comment, a sender's profile: nothing a person wrote is on this list.
_KEPT_PATHS = (("action",), ("installation", "id"), ("repository", "full_name"),
               ("pull_request", "number"), ("pull_request", "draft"))

#: How many bodies one pass forgets, and how many it reads at once. The first pass after a
#: deploy meets every row older than the window together; the limit spreads that over
#: hourly ticks, and the chunk bounds what one read brings over the wire.
FORGET_PER_PASS = 2000
_FORGET_CHUNK = 100


def forgotten_body(body: "bytes | None") -> bytes:
    """What an old delivery keeps of `body`: the fields in `_KEPT_PATHS`, as JSON.

    JSON `null` FOR A BODY THAT CANNOT BE READ AS AN OBJECT, and that keeps its answer rather
    than changing it: every reader already treats such bytes — and a body too large to fetch,
    which arrives here as `None` — as unreadable and ignores them (`release_waiting` counts
    them), and `null` is unreadable to them too. It is still JSON, so a query that casts
    bodies to `jsonb` in SQL reads it as nothing rather than failing on it, which an empty
    body would not be. Inventing `{}` instead would move such a row from "unreadable" to
    "about nobody", which is a different line in the journal.
    """
    payload = _readable_payload(body)
    if payload is None:
        return b"null"
    kept: dict = {}
    for path in _KEPT_PATHS:
        source, target = payload, kept
        # `source` IS AN OBJECT AT EVERY STEP: the payload is one, and a step descends only
        # after checking the next one is.
        for depth, step in enumerate(path, start=1):
            if step not in source:
                break
            if depth == len(path):
                target[step] = source[step]
                break
            source = source[step]
            if not isinstance(source, dict):
                break
            target = target.setdefault(step, {})
    return json.dumps(kept, separators=(",", ":")).encode()


def forget_old_bodies(conn: Any, *, days: int = BODY_KEPT_DAYS,
                      limit: int = FORGET_PER_PASS) -> int:
    """Replace the body of every delivery in `FORGETTABLE_STATES` older than `days` with
    `forgotten_body` of it, oldest first, at most `limit` of them; answers how many.

    🔴 EVERY BODY GITHUB SENT STAYED WHOLE UNTIL THIS. A pull request's title and
    description, every comment typed under a finding and the sender's profile were kept for
    as long as the table lived — the only delete in this package was `sweep_forged`, and it
    reaches strangers' requests only. THE ROW STAYS: its key is the replay guard, and its
    state and times are the record that the delivery came and what was decided.

    A SKELETON AND NOT A BLANK wherever there is something to keep, because an old body
    still has a reader: `release_waiting`'s evidence scan.
    A close that aged past the window and read as unreadable would be ignored by design,
    and the admission would review and bill a pull request merged a month earlier.
    `body_forgotten_at` says which rows hold the skeleton, so "what is stored is what was
    signed" (`schema.sql`, beside `body`) stays a claim a reader can check row by row.

    THE `WHERE` IS REPEATED ON THE `UPDATE`, the writers' rule this module keeps elsewhere:
    a row that left a forgettable state between the read and the write is not touched.
    Does not commit; the caller owns the transaction.
    """
    states = list(FORGETTABLE_STATES)
    forgotten = 0
    while forgotten < limit:
        rows = conn.execute(
            "SELECT delivery_id, CASE WHEN octet_length(body) <= %(cap)s THEN body END "
            "FROM webhook_deliveries "
            "WHERE body_forgotten_at IS NULL AND state = ANY(%(states)s) "
            "  AND received_at < now() - make_interval(days => %(days)s) "
            "ORDER BY received_at LIMIT %(chunk)s",
            {"cap": PARSEABLE_BODY_BYTES, "states": states, "days": int(days),
             "chunk": min(_FORGET_CHUNK, limit - forgotten)},
        ).fetchall()
        written = 0
        for delivery_id, body in rows:
            written += conn.execute(
                "UPDATE webhook_deliveries SET body = %s, body_forgotten_at = now() "
                "WHERE delivery_id = %s AND body_forgotten_at IS NULL AND state = ANY(%s)",
                (forgotten_body(None if body is None else bytes(body)), delivery_id, states),
            ).rowcount
        forgotten += written
        # A CHUNK THAT WROTE NOTHING ENDS THE PASS. Empty, there is nothing left; full and
        # unwritten, every row moved on under the read, which is a race this sweep has no
        # reason to win now — the next hourly tick meets whatever is left.
        if not written:
            break
    return forgotten


def payments_for(conn: Any, installation_id: int, limit: int = 20) -> list:
    """The last Paddle transactions for an installation, newest first — the operator's Ödemeler, a history: nothing has
    written a payment since cleanup 8c of the own-key program took the checkout and its webhook away, and the rows
    written before stay. An `orphan` or a `refused` row is what a customer's "I paid and nothing happened" was answered
    with, and a `created` row with no `credited` after it is a checkout that was started and not finished."""
    return conn.execute(
        "SELECT transaction_id, status, amount_usd, currency, created_at, completed_at, login "
        # The id breaks ties: rows written in one transaction share `now()`, and a
        # list that reorders itself between two reads is a list nobody can quote.
        "FROM payments WHERE installation_id = %s "
        "ORDER BY created_at DESC, transaction_id DESC LIMIT %s",
        (installation_id, limit),
    ).fetchall()


def paddle_fees(conn: Any, installation_id: int, days: int = 30) -> Optional[decimal.Decimal]:
    """What Paddle's own reported fee summed to, in dollars, for this installation's
    credited payments over the window — or `None`, for BOTH "no credited payment in the
    window" and "not one of them carried a fee".

    NEVER ESTIMATED. `5% + 50¢` is a guess, and CLAUDE.md forbids exactly that shape for a
    cost figure that can instead be read: Paddle Billing reports `details.totals.fee`, in
    minor units as a string, on a `transaction.completed` event WHEN IT CHOSE TO — nothing
    here compensates for one that did not. The webhook (gone since cleanup 8c) copied just that block
    into `raw->'totals'` at credit time (never the whole payload — the rest of `details`
    and `custom_data` is the customer's own billing information, and this row is not where
    that lives a second time); `raw->'totals'->>'fee'` on a payment whose `raw` carries no
    such key is SQL `NULL`, which `sum()` ignores — `None` here, not a zero.

    `sum()` OVER ZERO MATCHING ROWS IS ALSO `NULL` IN POSTGRES, which is why one query
    answers both absent cases with one `None` rather than needing a second round trip to
    tell them apart — the panel's note ("no fee recorded") is true of either, and is a
    statement about this record rather than a claim about what Paddle reported, which
    `None` alone cannot tell apart from a block we never kept.
    """
    row = conn.execute(
        "SELECT sum((raw->'totals'->>'fee')::numeric) FROM payments "
        "WHERE installation_id = %s AND status = 'credited' "
        "  AND created_at >= now() - make_interval(days => %s)",
        (installation_id, days)).fetchone()
    total = row[0]
    return None if total is None else (decimal.Decimal(str(total)) / 100)


# DERIVED, NOT LISTED. The gate that accepts a language and the tables that render one
# are one set: a table added to `i18n.TABLES` is a language a customer may choose, and a
# list here would be a second copy that drifts (`CLAUDE.md`, "a gate and the value it
# selects must search the same set").
LANGS = tuple(_i18n.TABLES)


#: What Postgres `integer` holds, which is what every ceiling column is.
_INT4_MAX = 2_147_483_647


#: A typed ceiling as a person writes one: ASCII digits, with the minus an explicit negative takes. NOT `int()`'s own
#: reading, which also takes another script's digits ("١٢" is twelve to it), underscores ("1_0") and a plus sign — a number a
#: person would not have typed on purpose, stored as a ceiling all the same.
_TYPED_NUMBER = re.compile(r"-?[0-9]+")


def number_of_reviews(typed: Any) -> int:
    """A typed ceiling as an int, or `ValueError` — INCLUDING when it is too large.

    `int("9999999999")` succeeds and the `UPDATE` that follows raises
    `NumericValueOutOfRange`, which is not the exception the two settings handlers map to
    400 — so a value one digit too long answered 500 where `-2` answered 400 cleanly.
    One function for both ceilings, because
    two copies of this check are what the day's cap and the pull request's cap had.
    PUBLIC because `panel`'s own settings POST builds its SQL by hand and needs the same
    bound; a second spelling of it there is how the two surfaces disagreed in the first
    place.

    NO TYPED VALUE IS QUOTED IN THE MESSAGE: a refused ceiling is answered, on a form that names no page, with this text,
    and a paste of five thousand digits would be handed back whole. Python's own limit on the digits of an int
    (`sys.set_int_max_str_digits`, 4300 by default) is a `ValueError` of its own and is read as "not a number of reviews"
    like every other refusal here.
    """
    text = str(typed).strip()
    if not _TYPED_NUMBER.fullmatch(text):
        raise ValueError("not a number of reviews")
    try:
        value = int(text)
    except ValueError:
        raise ValueError("not a number of reviews") from None
    # THE RANGE IS ASYMMETRIC BECAUSE `integer` IS. `abs(value) > _INT4_MAX` stood here
    # and refused `-2147483648`, which the column holds perfectly well — the check said
    # "Postgres integer" and meant something narrower by one. The value is refused later
    # anyway for being negative, so nothing shipped wrong; what was wrong was a comment
    # the code did not keep.
    if not -_INT4_MAX - 1 <= value <= _INT4_MAX:
        raise ValueError("more reviews than the column can hold")
    return value


#: THE LOWEST EACH CEILING MAY BE, which is also what tells the three apart. Zero is refused as a DAILY cap for the reason
#: the panel gives — `status` is where "never review this" is said, and a week of none is the same refusal — and taken as a
#: per-pull-request one, where it means "only when asked". The column's CHECK (`> 0`, `schema.sql`) is the weekly one's
#: second copy.
CEILING_FLOORS = {"daily_review_cap": 1, "weekly_review_cap": 1, "pr_review_cap": 0}


#: WHAT EACH CEILING SAYS WHEN IT IS BELOW ITS FLOOR (no typed value in it, `number_of_reviews`' reason).
_BELOW_ITS_FLOOR = {"daily_review_cap": "a daily ceiling is a positive number; zero is a status",
                    "weekly_review_cap": "a weekly ceiling is a positive number; blank is no ceiling",
                    "pr_review_cap": "a pull-request ceiling is zero or more reviews"}


class CeilingRefused(ValueError):
    """A typed ceiling no column can hold. `fields` names every ceiling of the post that was refused (`CEILING_FLOORS`' keys),
    so the page it came from can say which, beside each one's own box — the form is refused WHOLE, never half-applied."""

    def __init__(self, fields: "tuple[str, ...]", message: str) -> None:
        super().__init__(message)
        self.fields = fields


def read_ceiling(name: str, typed: Any) -> "int | None":
    """A typed ceiling as the column stores it: blank is `None` (NULL, "no ceiling of its own"), anything else a whole
    number at or above that ceiling's floor (`CEILING_FLOORS`), else `CeilingRefused`. STRIPPED BEFORE THE EMPTY TEST, and it
    used not to be: `"   "` from a paste or an autofill failed `== ""`, reached `int("")`, and answered 400 — while the
    operator's panel stripped first and cleared the column."""
    if str(typed).strip() == "":
        return None
    try:
        value = number_of_reviews(typed)
    except ValueError as exc:
        raise CeilingRefused((name,), str(exc)) from None
    if value < CEILING_FLOORS[name]:
        raise CeilingRefused((name,), _BELOW_ITS_FLOOR[name])
    return value


#: How many logins an account's owner may name as readers of its people's pages (`installations.person_page_viewers`).
PERSON_PAGE_VIEWERS_MOST = 50
#: A GitHub login: letters, digits and hyphens, an underscore in an enterprise's managed accounts; it starts with a letter
#: or a digit, does not end with a hyphen, and is at most 39 characters long.
_GITHUB_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,37}[A-Za-z0-9_])?")


class ViewersRefused(ValueError):
    """A list of logins `person_page_viewers_of` refuses, and why in a word: `invalid` (not a list of logins) or
    `too_many`."""

    def __init__(self, code: str, said: str):
        super().__init__(said)
        self.code = code


def person_page_viewers_of(value: Any) -> list[str]:
    """The logins a list names, as they are stored: each as it was typed without the spaces around it and without a leading
    `@`, ONE PER ACCOUNT however it was cased (the first spelling is kept; GitHub compares logins without case), in the
    alphabet's order. RAISES `ViewersRefused` for anything that is not a list of GitHub logins (`_GITHUB_LOGIN`), and for
    more than `PERSON_PAGE_VIEWERS_MOST` of them."""
    if not isinstance(value, (list, tuple)) or not all(isinstance(one, str) for one in value):
        raise ViewersRefused("invalid", "the logins are a list of strings")
    kept: dict[str, str] = {}
    for typed in value:
        login = typed.strip().removeprefix("@")
        if not _GITHUB_LOGIN.fullmatch(login):
            raise ViewersRefused("invalid", f"{typed!r} is not a GitHub login")
        kept.setdefault(login.casefold(), login)
    if len(kept) > PERSON_PAGE_VIEWERS_MOST:
        raise ViewersRefused("too_many", f"at most {PERSON_PAGE_VIEWERS_MOST} logins can be named")
    return [kept[key] for key in sorted(kept)]


def who_may_open_person_pages(conn: Any, installation_id: int) -> tuple[str, ...]:
    """The logins the account's owner named as readers of its people's pages (`installations.person_page_viewers`); none
    for an account that named nobody, and for one with no row."""
    row = conn.execute("SELECT person_page_viewers FROM installations WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    return () if row is None or row[0] is None else tuple(row[0])


def record_author(conn: Any, review_id: str, login: Optional[str]) -> bool:
    """File who opened a review's pull request on its row (`reviews.author_login`), for the cost screen, where the spend
    is reserved (`handler`, beside `key_owner`). A login nobody gave writes nothing. Answers whether it was written.

    🔴 IN A SAVEPOINT, AND A FAILURE IS SAID AND NOT RAISED: the wheel is installed before the migration runs (`db.main`),
    and in a window where that migration failed the column is not there. That must cost the cost screen a name and
    nothing else — not every review of the box, which a raise here would refuse until the migration was fixed. The
    journal line is how the loss is seen."""
    if not login:
        return False
    try:
        with conn.transaction():
            conn.execute("UPDATE reviews SET author_login = %s WHERE review_id = %s", (login, review_id))
    except Exception as exc:  # noqa: BLE001 - see above: journalled, and the review goes on
        print(f"diffox: the author of review {review_id} was not filed ({type(exc).__name__}: {exc})", file=sys.stderr)
        return False
    return True


def oversees(conn: Any, installation_id: int, login: str, *, owner: bool) -> bool:
    """WHETHER `login` READS THE WHOLE TEAM OF ONE ACCOUNT: every
    person's own page and the account's costs. Whoever manages the account (`owner`, its role as the sign-in last read it)
    and whoever its owner named beside themselves (`who_may_open_person_pages`); GitHub compares logins without case. THE
    ONE RULE the account list says (`api_accounts`, `oversees`) and the costs are read by (`api_costs`)."""
    return owner or login.casefold() in {named.casefold() for named in who_may_open_person_pages(conn, installation_id)}


def update_installation_settings(conn: Any, installation_id: int, *, lang=None,
                                 daily_review_cap=None, weekly_review_cap=None, pr_review_cap=None,
                                 default_product=None,
                                 # shadows the reader `change_notes` above, which this body never calls
                                 change_notes=None,
                                 person_page_viewers=None) -> bool:
    """Write the customer's own knobs. Each argument is a VALUE or `None` for "leave it";
    an empty string clears the column (back to the deployment default). Answers whether a row was written.
    NO LEVEL SINCE 2026-10-27: the level and its automatic mode left the product, and their columns stay, unwritten.

    `change_notes` is a bool or None, and ON IS STORED AS NULL, OFF AS `false`: the column's NULL is on
    (`schema.sql`), so "never touched" and "turned back on" are one value — which is all its reader
    (`change_notes`, the handler) needs to know — and `true` is never written as a second spelling of it.
    The settings history (`actions`) still shows the change, as NULL against `false`.

    `person_page_viewers` is a list of GitHub logins or None, and A LIST THAT NAMES NOBODY IS STORED AS NULL
    (`schema.sql`). What is stored is `person_page_viewers_of`'s answer, and THE SAME PEOPLE ARE NOT WRITTEN AGAIN: a
    list that names exactly the accounts already stored, in any order and any case, leaves the row as it is, so a login
    keeps the spelling it was first named in and the settings history files no change that changed nobody. RAISES
    `ViewersRefused` (a `ValueError`).

    VALIDATED HERE for the console: a language outside `LANGS`, a product outside `products.ARM_OF`, and a ceiling
    `read_ceiling` refuses are `ValueError`, never a row — the ceilings as ONE `CeilingRefused` naming every one that was
    refused. The panel builds its own statement and checks the same things with the same pieces (`LANGS`,
    `read_ceiling`); both doors write `weekly_review_cap`, and a blank one stores NULL — no weekly ceiling, where the
    day's blank follows the deployment default.

    DOES NOT COMMIT, for `complete`'s reason.
    """
    sets: list = []
    args: list = []
    if lang is not None:
        if lang not in ("",) + LANGS:
            raise ValueError(f"{lang!r} is not a language; it is one of {', '.join(LANGS)}")
        sets.append("lang = %s")
        args.append(lang or None)
    if default_product is not None:
        # THE PRODUCTS ARE `products.ARM_OF`'S KEYS — the column's CHECK is the second copy, pinned to
        # this one by a test. STRIPPED BEFORE THE TEST, the caps' rule for the caps' reason.
        # WHETHER THE BOX IS SERVING THE PRODUCT IS THE DOOR'S QUESTION AND NOT THIS FUNCTION'S: it has
        # no settings to ask, and both doors ask `products.choosable` before they get here.
        from diffox.service import products  # noqa: PLC0415
        picked = str(default_product).strip()
        if picked not in ("", *products.ARM_OF):
            raise ValueError(f"{default_product!r} is not a product; it is one of "
                             f"{', '.join(products.ARM_OF)}, or empty for the default")
        sets.append("default_product = %s")
        args.append(picked or None)
    refused: list[str] = []
    said = ""
    for column, typed in (("daily_review_cap", daily_review_cap), ("weekly_review_cap", weekly_review_cap),
                          ("pr_review_cap", pr_review_cap)):
        if typed is None:
            continue
        try:
            cap = read_ceiling(column, typed)
        except CeilingRefused as exc:
            refused.append(column)
            said = said or str(exc)
            continue
        # A BLANK IS NULL, WRITTEN AS NULL AND NOT AS A PARAMETER: the three ceilings read an empty field the same way.
        if cap is None:
            sets.append(f"{column} = NULL")
        else:
            sets.append(f"{column} = %s")
            args.append(cap)
    if refused:
        raise CeilingRefused(tuple(refused), said)
    if change_notes is not None:
        if not isinstance(change_notes, bool):
            raise ValueError(f"{change_notes!r} is not on or off; the change overview is True or False")
        sets.append("change_notes = %s")
        args.append(None if change_notes else False)
    if person_page_viewers is not None:
        named = person_page_viewers_of(person_page_viewers)
        held = who_may_open_person_pages(conn, installation_id)
        # BOTH ARE IN THE ALPHABET'S ORDER WITHOUT CASE (`person_page_viewers_of` wrote what is held), so the same accounts
        # are the same list once the case is folded
        if [login.casefold() for login in named] != [login.casefold() for login in held]:
            sets.append("person_page_viewers = %s")
            args.append(named or None)
    if not sets:
        return False
    args.append(installation_id)
    return conn.execute(
        f"UPDATE installations SET {', '.join(sets)} WHERE installation_id = %s", args
    ).rowcount == 1


def review_for(conn: Any, installation_id: int, review_id: str, *, scope: Optional[RepoScope] = None):
    """One review's header, scoped to the installation that asks — a review id from
    another customer is `None` here, not a 200 with somebody else's repository — and to the repositories the reader may
    read (`scope`, `scope_where`'s; `None` is all of them): a review of one kept from them is `None` too.

    `charged_usd` AND `price_version` ARE APPENDED, past `closed_at`, so every caller
    that already unpacked sixteen columns (`review[:14]` plus the merge/close pair read
    with `len(row) > 15`) keeps reading unchanged; a caller that wants the price reads
    `review[16]`/`review[17]` the same defensive way.

    `usage->'stages'`, `'stages_partial'` AND `'stages_resettled'` ARE APPENDED PAST THAT,
    at `review[18:21]`, the SAME defensive pattern one more time: the admin panel's
    "cost by stage" table is the only reader (`panel._review_page`; console.py, the
    customer's, never unpacks past `review[13]` and gains nothing new here) and it reads
    them with `len(review) > 20`, so a test or a caller built from a shorter tuple still
    round-trips. `usage->'stages'` is `None` for every row from before this change — no
    key was ever written for them — which is the "no breakdown recorded" case the panel
    renders, not an invented zero.

    `funnel`, `usage->'coverage'` AND `usage->'corridor_failures'` ARE APPENDED PAST THAT, at
    `review[21:24]` (2026-10-08, the console's review details): the customer's "Review details"
    card reads them through `panel.review_details`, which reads every position defensively and
    answers `None` for a row built shorter or a record that does not carry the key. Each is `None`
    for a review from before the engine wrote it — "not recorded", never an invented zero.
    """
    scoped, among = scope_where(scope)
    return conn.execute(
        "SELECT r.review_id, r.repo, r.pr, r.head_sha, r.created_at, r.dollars, r.seconds, "
        "       r.completed, r.partial, r.funnel->>'settled', r.comment_id, "
        "       r.reaction_up, r.reaction_down, r.usage->'lens_failures', "
        "       r.merged_at, r.closed_at, r.charged_usd, r.price_version, "
        "       r.usage->'stages', r.usage->'stages_partial', r.usage->'stages_resettled', "
        "       r.funnel, r.usage->'coverage', r.usage->'corridor_failures' "
        "FROM reviews r WHERE r.installation_id = %s AND r.review_id = %s" + scoped,
        (installation_id, review_id, *among)).fetchone()


def findings_for(conn: Any, review_id: str) -> list:
    """Every finding of a review, published first, then by file and line: what the agents
    proposed and what the gate let through."""
    return conn.execute(
        "SELECT fingerprint, file, line, anchor_end_line, category, lens, severity, "
        "       evidence_class, confidence, published, comment_id, reaction_up, reaction_down, "
        # APPENDED, so every reader that unpacked fourteen columns still does.
        "       at_merge, fix_offered, fix_refused, held_by, "
        # AND THE ROW'S OWN ID, and whether its text is still here to read.
        "       seq, (claim IS NOT NULL) AS has_text, "
        # AND THE TEXT ITSELF, at `row[19:22]` (2026-09-06): the console's review page reads
        # a held finding to its owner instead of asking them to publish it blind. NULL for
        # a shown row (the pull request holds it) and after the thirty days.
        "       claim, failure_scenario, fix "
        "FROM findings WHERE review_id = %s "
        "ORDER BY published DESC, file NULLS LAST, line NULLS LAST, seq", (review_id,)).fetchall()
