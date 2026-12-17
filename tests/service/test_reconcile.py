"""What the scan asks GitHub for, and — harder — what it refuses to invent.

THE CLIENT IS FAKE AND THE DATABASE IS REAL, and the split is not a convenience. The
`tests/service` network guard stays armed: a test that reaches GitHub to prove we can
reach GitHub proves nothing about the logic, and the logic is the whole of this module —
which listed delivery gets asked for, which one does not, and what the report says when
the question could not be asked at all. The half that Postgres owns is "do we have a row
for this guid", so that half runs against Postgres, which is `conftest.py`'s argument:
a skip is honest and a mock is not.

🔴 ONE TEST HERE DELIBERATELY HAS NO DATABASE. `test_the_report_counts_are_None_when_...`
passes a connection object that raises on any use, because an empty listing and a failed
listing must both be answered WITHOUT a query — there is nothing to look up — and a
connection that would refuse is the only way to assert that rather than assume it. It is
also the one test in this file that runs on a machine with no Postgres at all, which is
the machine the None/0 distinction is most likely to be broken on.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

import pytest

from diffox.service.reconcile import (
    REDELIVERY_WINDOW,
    ReconcileReport,
    TruncatedListing,
    reconcile,
    scan_stranded,
)
from tests.service.priced import priced


class _ConnThatRefuses:
    """A connection that fails the test if anything touches it.

    NOT A MOCK OF POSTGRES — it models no query and answers none. Its only assertion is
    negative: the two listings that carry no guids must not reach the database, and the
    only way to say "did not query" out loud is to make a query fail loudly.
    """

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError(
            "reconcile() queried the database for a listing that carried no deliveries: "
            "there was nothing to look up, and a round trip per empty scan is a round "
            "trip per cron tick"
        )


class FakeClient:
    """The App-API surface `reconcile` uses, and nothing else.

    TWO METHODS, because `reconcile` calls two endpoints — `GET /app/hook/deliveries`
    and `POST /app/hook/deliveries/{id}/attempts`. Pagination, the JWT and the retry
    policy live behind this seam on purpose: they are the client's job, and a fake that
    modelled them would be a test of a client this task does not ship.

    `asked` RECORDS WHAT WAS PASSED AND NOT MERELY HOW MANY TIMES, because the defect
    this file exists to catch first is passing the wrong field: the listing's `guid` is
    what matches our primary key and the listing's `id` is what the redelivery endpoint
    takes, and the two are different values on the same object.
    """

    def __init__(
        self,
        deliveries: Sequence[dict],
        *,
        list_error: Optional[BaseException] = None,
        refuse: Sequence[Any] = (),
    ) -> None:
        self._deliveries = list(deliveries)
        self._list_error = list_error
        self._refuse = list(refuse)
        self.asked: list[Any] = []

    def list_deliveries(self) -> Sequence[dict]:
        if self._list_error is not None:
            raise self._list_error
        return list(self._deliveries)

    def redeliver(self, delivery: Any) -> None:
        self.asked.append(delivery)
        if delivery in self._refuse:
            raise RuntimeError("the App API refused this redelivery")


def _listed(
    *,
    delivery_id: int,
    guid: str,
    age: timedelta = timedelta(hours=1),
    **extra: Any,
) -> dict:
    """One row shaped like `GET /app/hook/deliveries` returns them.

    The timestamp is written the way GitHub writes it — RFC 3339 with a `Z` — rather than
    as a `datetime`, because what the scan actually receives is JSON and a fixture that
    hands it an already-parsed object would test a parse that never happens.
    """
    when = datetime.now(timezone.utc) - age
    row = {
        "id": delivery_id,
        "guid": guid,
        "delivered_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "OK",
        "status_code": 202,
        "event": "pull_request",
        "action": "opened",
    }
    row.update(extra)
    return row


def _seed(
    db: Any, guid: str, state: str = "received", *, age: timedelta = timedelta(0)
) -> None:
    """A delivery row we DID record, in the state the front door writes first.

    `state` IS A PARAMETER BECAUSE `reconcile` DELIBERATELY DOES NOT READ IT — the
    default is the front door's first state, and the stuck-row test below passes
    `claimed` to pin that a row nobody finished deciding still counts as recorded there.
    `scan_stranded` is the scan that DOES read it.

    `age` BACKDATES `received_at`, because "unprocessed" is a claim about time as well as
    about state: a `received` row a millisecond old is a request still in flight, and a
    scan that reported it would report every healthy delivery it ever saw.
    """
    db.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at) "
        "VALUES (%s, %s, %s, %s, now() - %s)",
        (guid, "pull_request", b'{"action": "opened"}', state, age),
    )


def test_a_delivery_we_have_no_row_for_is_redelivered(db: Any) -> None:
    client = FakeClient([_listed(delivery_id=778899, guid="guid-never-arrived")])

    report = reconcile(db, client)

    # 🔴 THE NUMERIC `id`, NOT THE `guid`. `POST /app/hook/deliveries/{id}/attempts`
    # takes the delivery's own integer id; the guid is the `X-GitHub-Delivery` header
    # and is what our primary key is. Passing the guid here is a 404 per lost review,
    # and every count in the report would still read exactly as it does now.
    assert client.asked == [778899]
    assert report.missing == 1
    assert report.requested == 1
    assert report.refused == 0
    assert report.expired == 0
    assert report.listed == 1


def test_a_delivery_we_already_recorded_is_NOT_redelivered(db: Any) -> None:
    _seed(db, "guid-we-have")
    client = FakeClient([_listed(delivery_id=1, guid="guid-we-have")])

    report = reconcile(db, client)

    assert client.asked == []
    assert report.listed == 1
    # 0 AND NOT None: we asked, and the answer was that nothing is missing. The
    # distinction is the whole of the fourth test below.
    assert report.missing == 0
    assert report.requested == 0


def test_a_delivery_older_than_the_window_is_reported_and_not_retried(db: Any) -> None:
    # Well past the boundary rather than one second over it: a test that straddles a
    # three-day edge is a test whose result depends on how long the suite took to get
    # here.
    client = FakeClient(
        [_listed(delivery_id=42, guid="guid-too-old", age=REDELIVERY_WINDOW * 2)]
    )

    report = reconcile(db, client)

    assert client.asked == []
    # STILL MISSING — the record does not stop being incomplete because the fix is out
    # of reach. What changed is what we could do about it, and that is a different
    # field.
    assert report.missing == 1
    assert report.expired == 1
    assert report.requested == 0


def test_the_report_counts_are_None_when_the_listing_failed_and_0_when_it_was_empty(
) -> None:
    """§7.2 rule 3, one layer up: "we could not ask" is not "we asked and found none"."""
    failed = reconcile(_ConnThatRefuses(), FakeClient([], list_error=TimeoutError()))
    empty = reconcile(_ConnThatRefuses(), FakeClient([]))

    # `is None` AND `== 0`, NEVER `assert not report.listed`. Both values are falsey, so
    # a truthiness assertion passes whichever one the code produces — which is the exact
    # defect these two objects exist to separate, asserted in a way that cannot see it.
    for name in ("listed", "missing", "requested", "refused", "expired", "unusable"):
        assert getattr(failed, name) is None, name
        assert getattr(empty, name) == 0, name

    # And the report says WHY it could not ask, by the exception's TYPE and never its
    # message: an HTTP client's message is unbounded text that can carry a credential,
    # and this report is a governance record that outlives the process holding it.
    assert failed.listing_error == "TimeoutError"
    assert empty.listing_error is None


def test_a_CUT_listing_asks_only_about_what_it_FETCHED(db: Any) -> None:
    """🔴 THE SCAN GAVE UP WHENEVER THE LISTING DID NOT FIT, which on a busy service is
    every time: read on the box on 2026-10-12, all 24 hourly scans of 2026-10-08, -09 and
    -10 ended `COULD NOT ASK GitHub (TruncatedListing)` and asked for nothing back.

    The pages the client DID walk are the newest ones, and a delivery lost an hour ago is
    on them. So a cut listing is compared like any other, and the report says it was cut.

    THE THIRD ROW IS THE OLD FEAR, PINNED: a delivery we hold that the cut listing never
    reached is not "missing" and is not asked for — the walk is listing → table, so what
    was not fetched is simply not examined."""
    _seed(db, "guid-we-have")
    _seed(db, "guid-on-a-page-nobody-fetched")
    fetched = [_listed(delivery_id=7, guid="guid-lost-an-hour-ago"),
               _listed(delivery_id=8, guid="guid-we-have")]
    client = FakeClient([], list_error=TruncatedListing("2 pages were not the end", fetched))

    report = reconcile(db, client)

    assert client.asked == [7]
    assert (report.listed, report.missing, report.requested) == (2, 1, 1)
    assert report.truncated is True
    assert report.listing_error is None, "it was asked; only part of the answer was read"


def test_truncated_is_None_when_nothing_was_asked_and_False_when_the_listing_ended(
) -> None:
    """THREE ANSWERS, AND `is` ON EACH: a truthiness check cannot tell "the listing ended"
    from "the listing failed", which is the pair this report keeps apart everywhere else."""
    failed = reconcile(_ConnThatRefuses(), FakeClient([], list_error=TimeoutError()))
    whole = reconcile(_ConnThatRefuses(), FakeClient([]))
    cut = reconcile(_ConnThatRefuses(),
                    FakeClient([], list_error=TruncatedListing("cut before a row", [])))

    assert failed.truncated is None
    assert whole.truncated is False
    assert cut.truncated is True and cut.listed == 0 and cut.listing_error is None


def test_one_refused_ask_does_not_abandon_the_rest(db: Any) -> None:
    """Every ask is a separate lost review, so one refusal may not cost the others."""
    client = FakeClient(
        [
            _listed(delivery_id=1, guid="guid-a"),
            _listed(delivery_id=2, guid="guid-b"),
            _listed(delivery_id=3, guid="guid-c"),
        ],
        refuse=[2],
    )

    report = reconcile(db, client)

    assert client.asked == [1, 2, 3]
    assert report.missing == 3
    assert report.requested == 2
    assert report.refused == 1


def test_two_attempts_of_one_delivery_are_counted_once_and_asked_for_once(db: Any) -> None:
    """🔴 THE LISTING IS PER ATTEMPT AND THE GUID IS NOT ITS IDENTITY.

    A redelivered attempt is its own listed object under the ORIGINAL's guid — that is
    what the object's `redelivery` field distinguishes — so this is what the second scan
    of a lost delivery sees. Per row it asked twice, and the scan after that four times:
    an unbounded doubling against a rate-limited App API, which `refused` would have
    absorbed and rendered as a permanent refusal rather than as throttling. It also made
    `missing` — documented as deliveries we hold no row for — over-state the loss by the
    number of attempts, while `missing == expired + requested + refused` still held, so
    the report read perfectly consistent and was wrong.

    THE NEWEST ATTEMPT IS THE ONE ASKED WITH, asserted by id and not by count: its age is
    what decides whether the delivery is still inside the window, so asking with the older
    id is an ask that starts failing three days before it needs to.
    """
    client = FakeClient(
        [
            _listed(delivery_id=1001, guid="guid-lost", age=timedelta(hours=5)),
            _listed(delivery_id=1002, guid="guid-lost", age=timedelta(hours=1)),
        ]
    )

    report = reconcile(db, client)

    assert client.asked == [1002]
    assert report.listed == 2
    assert report.missing == 1
    assert report.requested == 1
    assert report.refused == 0
    assert report.expired == 0


def test_a_repeated_guid_we_already_recorded_is_asked_for_zero_times(db: Any) -> None:
    """Two attempts, one row: nothing is asked, and `listed` still counts both rows.

    This is also where the half that collapsing CANNOT fix is visible.
    `webhook_deliveries.delivery_id` is the guid AND is the primary key, so if these two
    rows were genuinely distinct deliveries that merely shared a guid — GitHub documents
    it as shared across all installations that correspond to one event — our table could
    hold only one of them and this scan would read the other as recorded. The assertion
    below is the CURRENT behaviour and not an endorsement; the open question is recorded
    beside the primary key in `schema.sql`, which is where fixing it would happen.
    """
    _seed(db, "guid-recorded-once")
    client = FakeClient(
        [
            _listed(delivery_id=2001, guid="guid-recorded-once", age=timedelta(hours=5)),
            _listed(delivery_id=2002, guid="guid-recorded-once", age=timedelta(hours=1)),
        ]
    )

    report = reconcile(db, client)

    assert client.asked == []
    assert report.listed == 2
    assert report.missing == 0
    assert report.requested == 0


def test_a_row_stuck_in_claimed_is_recorded_HERE_and_reported_by_the_stranded_scan(
    db: Any,
) -> None:
    """`reconcile` asks about the BODY and never about the state, and that is still right.

    A delivery whose worker dies every time is rolled back to `received`/`claimed` and
    retried forever. Asking GitHub to send it AGAIN would not help — we have the body —
    so `_recorded`'s guid-presence question is the correct one for this scan, and the row
    is deliberately invisible to it.

    🔴 THIS TEST WAS NAMED `..._and_is_reported_nowhere` AND THE NAME WAS THE DEFECT
    WRITTEN DOWN. It was accurate: `queue.py`'s docstring named this scan as what sees
    such a row, this module's docstring declined it, and nothing anywhere counted it. The
    denominator objection that produced the standoff is honoured by a SECOND report
    rather than by leaving the question unowned, and the second half of the assertion
    below is what stops the standoff coming back.
    """
    _seed(db, "guid-stuck", state="claimed", age=timedelta(hours=2))
    client = FakeClient([_listed(delivery_id=3001, guid="guid-stuck")])

    report = reconcile(db, client)

    assert client.asked == []
    assert report.missing == 0
    # NOT None: the scan ran and answered. The row is invisible to THIS report, which is
    # a different fact from the scan having failed, and no field here carries it.
    assert report.listed == 1
    assert report.unusable == 0

    # And the report that does carry it. `db` IS THE CONNECTION THAT SEEDED THE ROW, so
    # this is the holder's own view and not the cron's — the sibling test below measures
    # what a scanner on another connection sees, which for a real claim is `pending`.
    assert scan_stranded(db).by_state == {"claimed": 1}


def test_a_listed_delivery_we_cannot_act_on_is_counted_and_never_guessed(
    db: Any,
) -> None:
    """A row with no guid, no id, or no readable date is counted — not dated by `now()`.

    Filling in a missing `delivered_at` with the current time would make an undatable
    delivery read as a fresh one, ask for it, and record a measurement nobody took. It
    is the absent-key-read-as-value class, and the honest answer is a bucket of its own.
    """
    client = FakeClient(
        [
            _listed(delivery_id=1, guid="guid-a", delivered_at=None),
            _listed(delivery_id=2, guid="guid-b", delivered_at="not a timestamp"),
            {"id": 3, "delivered_at": "2026-08-24T00:00:00Z"},  # no guid to compare
            {"guid": "guid-d", "delivered_at": "2026-08-24T00:00:00Z"},  # no id to ask
        ]
    )

    report = reconcile(db, client)

    assert client.asked == []
    assert report.listed == 4
    assert report.unusable == 4
    assert report.missing == 0


def test_the_report_is_a_record_and_not_a_bare_count() -> None:
    """`reconcile` returns a `ReconcileReport`, and it says asked — never "fixed".

    A scan that returns an int can only ever be quoted as one number, and the number
    everybody reaches for is "how many did it fix" — which this scan does not and cannot
    know: it asks GitHub to send a delivery again, and whether the second one arrives is
    the front door's story, in the front door's own table.
    """
    report = reconcile(_ConnThatRefuses(), FakeClient([]))

    assert isinstance(report, ReconcileReport)
    assert not hasattr(report, "fixed")
    with pytest.raises(Exception):
        report.listed = 1  # type: ignore[misc]  - frozen: a report is not a scratchpad


# ------------------------------------- §5.1(b): the scan over UNPROCESSED deliveries


class _ConnThatFails:
    """A connection whose every statement raises the way a dead database does.

    A `RuntimeError` and not the `AssertionError` `_ConnThatRefuses` raises, because
    THIS one is meant to be caught: the scan absorbs the failure into `scan_error` and
    the test asserts it did, so an assertion error here would be indistinguishable from
    the test's own failure.
    """

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the database did not answer")


def test_a_delivery_stranded_in_received_is_REPORTED(db: Any) -> None:
    """§5.1(b): "işlenmemiş teslimatları tarayan bir uzlaştırma taraması olur".

    🔴 THE OTHER HALF OF THE CRITICAL. `reconcile` compares GitHub's listing against guid
    PRESENCE, which covers only the deliveries never written at all. A delivery the
    handler died in the middle of IS written, so that scan reads it as recorded and asks
    for nothing — and `queue.claim_next` walks `pending` only, so no worker takes it
    either. Both modules noticed and each pushed the report to the other; the row was
    unreachable and invisible at the same time, which is this repository's most expensive
    defect class.
    """
    _seed(db, "guid-stranded-received", state="received", age=timedelta(hours=2))

    report = scan_stranded(db)

    assert report.stranded == 1
    assert report.by_state == {"received": 1}
    assert report.scan_error is None


def test_the_three_unfinished_states_are_counted_APART(db: Any) -> None:
    """The scan groups by state rather than returning one number.

    A `received` row is a front door that died mid-request; a `pending` row is a delivery
    the front door finished with that nothing has processed. One aggregate count would
    send an operator to tune the wrong half — the record-of-the-wrong-thing shape one
    layer up from the schema.

    🔴 THIS DOCSTRING SAID `claimed` MEANT "A WORKER THAT DIED HOLDING IT", AND EVERY ROW
    BELOW IS A DIRECT INSERT ON THE SCAN'S OWN CONNECTION. No producer in this service
    commits a `claimed` row — `queue.claim_next` marks it inside the transaction that IS
    the claim — so what this test pins is the GROUPING, which is real, and not the
    three-way fault split, which is not observable. `test_a_LIVE_CLAIM_reads_as_pending_...`
    measures the difference on real connections; `reconcile.UNFINISHED_STATES` carries
    what the `claimed` bucket does still report.
    """
    old = timedelta(hours=2)
    _seed(db, "guid-u-received", state="received", age=old)
    _seed(db, "guid-u-claimed", state="claimed", age=old)
    _seed(db, "guid-u-pending", state="pending", age=old)
    _seed(db, "guid-u-pending-2", state="pending", age=old)

    report = scan_stranded(db)

    assert report.stranded == 4
    assert report.by_state == {"received": 1, "claimed": 1, "pending": 2}


def test_a_LIVE_CLAIM_reads_as_pending_from_every_connection_BUT_THE_HOLDERS(
    another_connection: Any,
) -> None:
    """What the `claimed` bucket can and cannot tell an operator, measured not asserted.

    🔴 THE TWO TESTS ABOVE SEED `claimed` WITH A DIRECT INSERT ON THE SCAN'S OWN
    CONNECTION, AND NO PRODUCER IN THIS SERVICE WRITES SUCH A ROW. `queue.claim_next`
    sets `state = 'claimed'` and deliberately does NOT commit — `_CLAIM`'s own comment
    says so — so the value lives inside the claiming transaction and is rolled back when
    the worker dies. From the cron's connection, a live claim, a dead worker and an empty
    worker fleet are all `pending`. That is the exact distinction the scan was built to
    make, and it is the one it cannot make; a green test on one shared connection could
    not see it, which is CLAUDE.md's "a fixture must be verified against a real artifact".

    SO THE BUCKET IS NOT DELETED, IT IS RE-AIMED. A committed `claimed` row is what a
    worker that broke `claim_next`'s contract leaves behind — the one fault the bucket
    can actually report — and dropping the state from `UNFINISHED_STATES` would make that
    row invisible instead of rare. `pending` is what carries "a worker is holding this
    right now" and "nobody is", together, and the comments at both sites now say so.

    THREE CONNECTIONS AND NOT ONE, because two of the four facts below are facts about
    ISOLATION and are unobservable from inside the transaction that produced them. The
    seed COMMITS, so this test cleans up after itself in a `finally` rather than leaning
    on the `db` fixture's rollback — it is not using that fixture at all.

    🔴 `claim_next` IS IMPORTED IN THE BODY AND NOT AT MODULE SCOPE, AND THAT IS THIS
    FILE'S ONE RULE. This is the only module in `tests/service` with no
    `pytest.importorskip`, on purpose:
    `test_the_report_counts_are_None_when_the_listing_failed_and_0_when_it_was_empty` must
    run on a machine with no Postgres at all, so what this file imports at COLLECTION
    time is what CI can import — and a collection error here aborts the ENTIRE suite,
    which is exactly what happened at 491c1f1 (`ERROR tests/service/test_reconcile.py`,
    `Interrupted: 1 error during collection`, 3125 passed became 1 error). A later round
    put `from diffox.service.queue import claim_next` back at module scope; it was safe
    only by coincidence, because `queue.py`'s single `diffox` import happens to be
    `states`, which imports nothing. One constant pulled from `webhook` and CI is red the
    same way again. The import lives HERE, where the `another_connection` fixture has
    already skipped on a machine without the extra, so the collection surface of this file
    is `reconcile` and nothing else.
    """
    from diffox.service.queue import claim_next

    seeder = another_connection()
    worker = another_connection()
    scanner = another_connection()
    guid = "guid-live-claim"

    seeder.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at) "
        "VALUES (%s, %s, %s, %s, now() - %s)",
        (guid, "pull_request", b'{"action": "opened"}', "pending", timedelta(hours=2)),
    )
    seeder.commit()
    try:
        # A PRECONDITION AND NOT A COURTESY: the assertions below are exact dicts over a
        # database other tests commit into, so if anything else has left a row older than
        # the grace period this is where it says so, rather than three asserts later
        # where it would read as the isolation claim being wrong.
        assert scan_stranded(scanner).by_state == {"pending": 1}, (
            "another test left a stranded row committed in the scratch database"
        )

        claimed = claim_next(worker, worker="w-live")
        assert claimed is not None and claimed.delivery_id == guid

        # (1) The HOLDER's own view. This is what the two seeded tests above assert, and
        #     it is true of exactly one connection in the deployment.
        assert scan_stranded(worker).by_state == {"claimed": 1}

        # (2) The SCANNER's view of the same instant — the cron's view, and the one an
        #     operator reads. A worker is holding this delivery right now.
        assert scan_stranded(scanner).by_state == {"pending": 1}, (
            "a live claim became visible to another connection, which would mean "
            "`claim_next` had committed and the row was given away mid-review"
        )

        # (3) The worker DIES. Postgres aborts its transaction and releases the lock; the
        #     row reverts. The scanner's number does not move.
        worker.rollback()
        assert scan_stranded(scanner).by_state == {"pending": 1}

        # (4) And with no worker in the fleet at all it is the same number again. (2),
        #     (3) and (4) are three different faults and ONE reading.
        assert scan_stranded(scanner).by_state == {"pending": 1}
    finally:
        cleanup = another_connection()
        cleanup.execute(
            "DELETE FROM webhook_deliveries WHERE delivery_id = %s", (guid,)
        )
        cleanup.commit()


def test_a_decided_delivery_and_a_fresh_one_are_not_stranded(db: Any) -> None:
    """Two ways to be fine, and neither may be reported as a fault.

    A settled row — `no_trigger`, `forged`, `done` — is a delivery this service finished
    with, and there is nothing to recover. A `received` row seconds old is a REQUEST
    STILL IN FLIGHT, and a scan with no grace period would report every healthy delivery
    it happened to catch mid-write; a report that cries wolf on the ordinary case is a
    report nobody reads at 3am.

    🔴 THIS DOCSTRING SAID "§5.1 BOUNDS THE WHOLE HANDLER AT TEN SECONDS" AND NOTHING
    DOES. That bound was attempted three times and withdrawn — see `webhook.py`'s §5.1
    block — so an in-flight request has no ceiling to be shorter than `STRANDED_AFTER`,
    which is why that constant is thirty minutes and not ten seconds plus slack.
    """
    _seed(db, "guid-settled", state="no_trigger", age=timedelta(hours=2))
    _seed(db, "guid-done", state="done", age=timedelta(hours=2))
    _seed(db, "guid-in-flight", state="received")

    report = scan_stranded(db)

    assert report.stranded == 0
    # RAN AND FOUND NOTHING, which is not the same fact as "could not ask" below.
    assert report.by_state == {}
    assert report.scan_error is None
    assert report.oldest is None


def test_a_scan_that_could_not_ask_POSTGRES_reports_None_and_never_zero() -> None:
    """§7.2 rule 3 one layer up: an unmeasured count is None and never 0.

    `reconcile`'s counts go None when GITHUB cannot be asked; these go None when
    POSTGRES cannot be asked. That is exactly why they are two reports and not two more
    fields on one — two denominators side by side in one table is a defect this
    repository has already paid for twice — and it is also why the failure has to be
    absorbed into a record rather than raised: a cron that dies on a restarting database
    stops scanning.
    """
    report = scan_stranded(_ConnThatFails())

    assert report.stranded is None
    assert report.by_state is None
    assert report.oldest is None
    assert report.scan_error == "RuntimeError"


def test_a_row_waiting_for_its_not_before_is_not_stranded(db: Any) -> None:
    """A row waiting out a rate limit or a fold is work with a time on it, not work nobody
    is doing. The same row without a `not_before` is the control: it IS stranded, so the
    count reading 1 is the wait being honoured and not the scan being blind.

    Nothing from `queue` is imported here, so the module still collects without the
    service extra (the note at the live-claim test above); `metrics` is imported in the
    body for the same reason."""
    from diffox.service import metrics  # noqa: PLC0415

    for guid, ahead in (("guid-waits", timedelta(minutes=10)), ("guid-forgotten", None)):
        _seed(db, guid, state="pending", age=timedelta(minutes=31))
        if ahead is not None:
            db.execute("UPDATE webhook_deliveries SET not_before = now() + %s WHERE delivery_id = %s",
                       (ahead, guid))

    report = scan_stranded(db)

    assert report.stranded == 1
    # THE ROWS THE QUEUE NAMES AS STALLED, over the same predicate: `reconcile.stranded_rows` was deleted in premium
    # panels S4 and its readers read `metrics.queue_list`. Scoped to the two rows this test wrote.
    listed = metrics.queue_list(db, "attention", limit=10**6)[0]
    assert {r.delivery_id for r in listed if r.stalled} & {"guid-waits", "guid-forgotten"} == {"guid-forgotten"}


def test_the_stranded_report_names_the_OLDEST_row_it_found(db: Any) -> None:
    """How long the loss has been going on, and it is the one thing a count cannot say.

    Manual re-delivery reaches three days back and no further (`REDELIVERY_WINDOW`), so
    the age of the oldest stranded row is what tells an operator whether this is still
    fixable at all.
    """
    _seed(db, "guid-old", state="received", age=timedelta(days=2))
    _seed(db, "guid-newer", state="received", age=timedelta(hours=1))

    report = scan_stranded(db)

    assert report.stranded == 2
    assert report.oldest is not None
    age = datetime.now(timezone.utc) - report.oldest
    assert age > timedelta(days=1), age


def test_the_timer_sweeps_expired_customer_sessions_and_says_how_many(monkeypatch, capsys):
    """Customer-panel spec §3, last bullet: `sweep_sessions` runs on the reconcile timer.
    The seams are the module attributes `main` resolves at call time; nothing here reaches
    GitHub or a database."""
    from contextlib import contextmanager
    from diffox.service import deliveries, records
    from diffox.service import reconcile as reconcile_mod
    from diffox.service import db as db_mod
    from diffox.service import settings as settings_mod
    from diffox.service import appjwt

    monkeypatch.setattr(settings_mod, "load", lambda: object())
    monkeypatch.setattr(appjwt, "app_jwt", lambda settings: "jwt")

    @contextmanager
    def _connect(settings):
        yield object()

    monkeypatch.setattr(db_mod, "connect", _connect)
    monkeypatch.setattr(reconcile_mod, "reconcile", lambda conn, client: "report")
    monkeypatch.setattr(reconcile_mod, "scan_stranded", lambda conn: "stranded")
    monkeypatch.setattr(deliveries, "_report_lines", lambda report, stranded: ["line"])
    swept = []
    monkeypatch.setattr(records, "sweep_sessions", lambda conn: swept.append(conn) or 3)
    # THE API'S SIGN-INS, on the same timer: a family past its end, and one never finished.
    from diffox.service import api_store  # noqa: PLC0415

    api_swept = []
    monkeypatch.setattr(api_store, "sweep", lambda conn: api_swept.append(conn) or 8)
    forgotten = []
    monkeypatch.setattr(records, "forget_held_text", lambda conn: forgotten.append(conn) or 2)
    # THE FORGED ROWS RIDE THE SAME TIMER: a stranger's unsigned request is stored before
    # its signature is checked, and nothing ever deleted one. The window is
    # `REDELIVERY_WINDOW`, so a row still inside it is one `reconcile` above can still ask
    # GitHub to re-send.
    forged = []
    monkeypatch.setattr(records, "sweep_forged", lambda conn: forged.append(conn) or 4)
    # AND THE OLD BODIES OF SETTLED DELIVERIES: past the window a body keeps what an
    # admission still asks of it and nothing a person wrote.
    bodies = []
    monkeypatch.setattr(records, "forget_old_bodies", lambda conn: bodies.append(conn) or 5)
    # THE REPO DIARY'S THREE ERRANDS: forget an uninstalled account's diary, start the installations
    # allowed before it existed, and run the backfills a block stopped again.
    from diffox.service import diary_jobs, diary_store  # noqa: PLC0415

    diary = []
    monkeypatch.setattr(diary_store, "forget_uninstalled_diary", lambda conn: diary.append(conn) or 6)
    started = []
    monkeypatch.setattr(records, "queue_missing_diary_starts", lambda conn: started.append(conn) or 1)
    resumed = []
    monkeypatch.setattr(diary_jobs, "resume_stopped_backfills", lambda conn: resumed.append(conn) or 2)
    summaries = []
    monkeypatch.setattr(diary_jobs, "queue_summary_catch_up", lambda conn: summaries.append(conn) or 3)
    # AND WHAT WAS HELD FOR A KEY: the holds past their window lapse and a hold a key's save missed is released, on
    # the same connection. Its errand is stubbed whole: it opens a savepoint, which this fake connection has not.
    key_held = []
    monkeypatch.setattr(deliveries, "_key_held_errand", lambda conn: key_held.append(conn) or 2)
    # AND THE CONSOLE'S QUESTIONS PAST THEIR THIRTY DAYS (build plan part 1's retention).
    from diffox.service import ask_store  # noqa: PLC0415

    questions = []
    monkeypatch.setattr(ask_store, "forget_old", lambda conn: questions.append(conn) or 7)
    # THE RE-DECISION OF STRANDED ROWS RIDES THE SAME TIMER (2026-09-05): the App's
    # identity is asked once, the pass runs on the same connection, and its result is
    # printed as a line an operator can read — `left` is what the fleet page still shows.
    from diffox.service import app as app_mod  # noqa: PLC0415
    from diffox.service import webhook as webhook_mod  # noqa: PLC0415

    redecided = []
    monkeypatch.setattr(app_mod, "derived_identity", lambda settings: ("@the-app", 77))
    monkeypatch.setattr(webhook_mod, "redecide_stranded",
                        lambda conn, settings, *, our_bot_id, our_mention: redecided.append((conn, our_bot_id, our_mention))
                        or {"tried": 2, "decided": {"merge_recorded": 1}, "left": 1})
    assert deliveries.main([]) == 0
    assert len(swept) == 1
    assert redecided == [(swept[0], 77, "@the-app")], "the same connection, the identity it asked for"
    out = capsys.readouterr().out
    assert "stranded re-decided: tried 2, decided {'merge_recorded': 1}, left 1" in out
    assert "sessions swept: 3" in out
    assert api_swept == swept and "api sign-ins swept: 8" in out, "the API's sweep ran elsewhere, or not at all"
    assert forgotten == swept and "held finding texts forgotten: 2" in out, "the thirty days, on the same timer"
    assert forged == swept, "the forged sweep ran on some other connection, or not at all"
    assert "forged deliveries swept: 4" in out, (
        "the count is not printed, so an operator cannot tell a sweep that removed "
        "nothing from a sweep that never ran")
    assert bodies == swept, "the body sweep ran on some other connection, or not at all"
    assert "old delivery bodies forgotten: 5" in out
    assert diary == swept, "the diary sweep ran on some other connection, or not at all"
    assert "diary rows forgotten: 6" in out
    assert started == swept, "the diary starts ran on some other connection, or not at all"
    assert "diary starts queued: 1" in out
    assert resumed == swept, "the backfill resume ran on some other connection, or not at all"
    assert "diary backfills resumed: 2" in out
    assert summaries == swept, "the summaries' catch-up ran on some other connection, or not at all"
    assert "diary summaries queued: 3" in out
    assert key_held == swept, "the key-held errand ran on some other connection, or not at all"
    assert "held for a key, released: 2" in out
    assert questions == swept, "the questions' forgetting ran on some other connection, or not at all"
    assert "console questions forgotten: 7" in out


def test_the_reconcile_timer_prints_no_price_journal_line(
    monkeypatch, capsys, db: Any
) -> None:
    """The margin journal ("diffox: price ok|note|warn …") ran on the SAME connection the scans use, after they were
    gathered (Task 5), until nothing was charged and the book's margin left with the charge (cleanup 8d of the own-key
    program). Run against the real `db` connection with a settled review in it: the timer finishes, says its sweeps, and
    prints no price line. CONTROL: the sweeps' own line is read off the same run."""
    from contextlib import contextmanager
    from diffox.service import deliveries, records
    from diffox.service import reconcile as reconcile_mod
    from diffox.service import db as db_mod
    from diffox.service import settings as settings_mod
    from diffox.service import appjwt

    monkeypatch.setattr(settings_mod, "load", lambda: object())
    monkeypatch.setattr(appjwt, "app_jwt", lambda settings: "jwt")

    @contextmanager
    def _connect(settings):
        yield db

    monkeypatch.setattr(db_mod, "connect", _connect)
    monkeypatch.setattr(reconcile_mod, "reconcile", lambda conn, client: "report")
    monkeypatch.setattr(reconcile_mod, "scan_stranded", lambda conn: "stranded")
    monkeypatch.setattr(deliveries, "_report_lines", lambda report, stranded: ["line"])
    monkeypatch.setattr(records, "sweep_sessions", lambda conn: 0)
    monkeypatch.setattr(records, "forget_held_text", lambda conn: 0)
    # Same seam as the test above: the re-decision pass is unconditional now, and
    # unstubbed it would mint a real App JWT and reach GitHub.
    from diffox.service import app as app_mod  # noqa: PLC0415
    from diffox.service import webhook as webhook_mod  # noqa: PLC0415

    monkeypatch.setattr(app_mod, "derived_identity", lambda settings: (None, None))
    monkeypatch.setattr(webhook_mod, "redecide_stranded",
                        lambda conn, settings, *, our_bot_id, our_mention: {"tried": 0, "decided": {}, "left": 0})

    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, %s)", (42, "acme", "allowed"))
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES (%s, %s, %s, 1, %s, %s::jsonb)",
               ("priced1", 42, "acme/api", "sha1", "{}"))
    priced(db, "priced1", 0.5, seconds=1)

    assert deliveries.main([]) == 0
    captured = capsys.readouterr()
    assert "sessions swept: 0" in captured.out, "control: the timer ran on this connection"
    assert "diffox: price" not in captured.err and "diffox: price" not in captured.out, captured.err


def _install_row(db: Any, installation_id: int, status: str, *, gone: bool = False) -> None:
    db.execute(
        "INSERT INTO installations (installation_id, account_login, status, uninstalled_at) "
        "VALUES (%s, %s, %s, CASE WHEN %s THEN now() END)",
        (installation_id, f"acct-{installation_id}", status, gone),
    )


def _ids(db: Any, pattern: str) -> "list[str]":
    return [row[0] for row in db.execute(
        "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id LIKE %s ORDER BY delivery_id",
        (pattern,)).fetchall()]


def test_an_installation_allowed_before_the_diary_is_started_once(db: Any) -> None:
    """The only way an installation allowed before the diary existed ever starts: it will not be admitted
    again. The pending and the uninstalled account beside it are the controls, and the second hour starts nothing."""
    from diffox.service import records  # noqa: PLC0415

    _install_row(db, 14_001, "allowed")
    _install_row(db, 14_002, "pending")
    _install_row(db, 14_003, "allowed", gone=True)

    first = records.queue_missing_diary_starts(db)
    second = records.queue_missing_diary_starts(db)

    assert first >= 1
    assert second == 0
    assert _ids(db, "diary-start:1400%") == ["diary-start:14001"]
