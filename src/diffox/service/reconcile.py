"""The reconciliation scan: what GitHub says it sent, against what we recorded.

🔴 IT EXISTS BECAUSE GITHUB RETRIES NOTHING (§5.1). A response slower than ten seconds
is a delivery counted as failed, there is no automatic second attempt, and a delivery
that arrived while this service was down was never written at all — so nothing in
`webhook_deliveries` can tell us about it, by construction. The only record of it is
GitHub's own, and §5.1's second design rule is this scan: "GitHub'a 'en az bir kez'
garantisi için güvenilmez" — we do not trust GitHub for an at-least-once guarantee.

TWO ENDPOINTS, BOTH UNDER THE APP JWT, verified against the GitHub docs on 2026-08-24:

* `GET  /app/hook/deliveries` — what the App was sent
* `POST /app/hook/deliveries/{id}/attempts` — send it again

🔴 THE LISTING IS ONE OBJECT PER ATTEMPT, AND `guid` IS NOT ITS IDENTITY. A redelivered
attempt is listed as a row of its own carrying the SAME `guid` as the original — that is
what the object's `redelivery` field distinguishes — and GitHub documents `guid` as
"shared with all deliveries for all installations that correspond to this event". So the
listing is collapsed by guid before anything is counted or asked (`_collapse` below).
Counting rows made one lost delivery read as two; asking per row asked AGAIN for the
attempt the previous scan asked for, which doubles the asks every scan against a
rate-limited API — and this module counts the resulting 403s as `refused`, so the
amplification would have rendered as a permanent refusal rather than as throttling.

🔴 THE WINDOW IS THREE DAYS AND IT IS A CEILING ON THE CRON, NOT A DETAIL OF THIS FILE.
Manual re-delivery reaches three days back and no further, so a scan that runs less often
than that is a scan whose findings are already unfixable when it makes them. `REDELIVERY_WINDOW`
carries the number; what schedules it is deployment (§8), which is not in this plan.

WHAT THE REPORT MAY SAY, AND THE ONE WORD IT MAY NOT. It reports how many redeliveries it
ASKED FOR. It never reports how many it "fixed", and there is no such field to write:
this module asks GitHub to send a delivery again, and whether the second one arrives,
verifies, and gets reviewed is the front door's story told in the front door's own table.
A "fixed" count here would be this repository's most expensive defect class — a record
that cannot tell "nothing was wrong" from "the stage never ran" — written the other way
round, a record claiming an outcome it never observed.

IT SHIPS NO CLIENT, AND THAT IS DELIBERATE RATHER THAN UNFINISHED. `DeliveryClient`
below is a Protocol; the credentialed implementation needs an RS256 JWT signed with the
App private key, which needs a dependency this project does not have and a real App that
§4 says does not exist yet. More to the point it could not be TESTED here: the
the server's tests network guard is armed, and a test that reaches GitHub to prove we can
reach GitHub proves nothing about the logic in this file. The seam is where the untested
half stops.

TWO SCANS AND TWO REPORTS, BECAUSE §5.1 ASKS TWO QUESTIONS. `reconcile` answers (a):
what GitHub says it sent that we never wrote down. `scan_stranded` answers (b) — "işlenmemiş
teslimatları tarayan bir uzlaştırma taraması" — our OWN rows that nothing finished
deciding, which the first scan cannot see by construction, because such a row IS recorded
and `_recorded` asks presence and not state.

🔴 THE SECOND HALF WAS DESCRIBED AND NOT BUILT, AND THAT COST A DELIVERY CLASS. This
docstring used to say only that the question was "deliberately not counted here" while
`queue.py`'s docstring said this scan was where such a row would be seen: two modules
each naming the other, and no reporter anywhere. Combined with the replay short-circuit
in `webhook.handle`, a `received` row was unreachable by any worker, unrecoverable by
re-delivery and absent from every record — the shape `CLAUDE.md` calls the most expensive
defect class in this repository.

WHAT STAYS TRUE IS THE OBJECTION, AND IT IS WHY THERE ARE TWO REPORTS RATHER THAN SIX
MORE FIELDS: these counts come from Postgres and go None when POSTGRES cannot be asked,
while every count in `ReconcileReport` goes None when GITHUB cannot be asked. One report
carrying both would put two denominators side by side in one table, which is a defect
this repository has already paid for twice. Two objects keep the denominators apart and
still make a stranded delivery visible.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol, Sequence

# 🔴 FROM `states`, WHICH IMPORTS NOTHING, AND NEVER FROM `queue`/`webhook` AGAIN. These
# three names were taken from those two modules, and `webhook.py` imports psycopg,
# fastapi and starlette at module scope. `test_reconcile.py` imports THIS
# module at collection time and deliberately carries no `importorskip` — its fake-client
# half is the half that runs on a machine with no database — so those two lines turned
# every CI run (`uv sync --locked --extra dev --no-editable`) into one collection error,
# which aborts the WHOLE suite.
from diffox.service.states import NOT_WAITING, STATE_CLAIMED, STATE_PENDING, STATE_RECEIVED

#: How far back a delivery can be asked for again. Three days, from §5.1 — it is
#: GitHub's retention for manual re-delivery and not a policy of ours, which is why it is
#: stated once here rather than passed in: a caller who could shorten it would be
#: describing a window that is not the one the API enforces.
REDELIVERY_WINDOW = timedelta(days=3)


class TruncatedListing(RuntimeError):
    """The window did not fit in the client's page bound; `rows` is what it did fetch.

    RAISED RATHER THAN RETURNED, because `list_deliveries` promises the whole window and
    the newest pages are not that. CARRYING `rows`, because `reconcile` can still use
    them: the listing is newest first, so the pages that were walked are the ones a
    delivery lost in the last hours is on.

    🔴 IT CARRIED NOTHING UNTIL 2026-10-12, AND THE SCAN THEN ASKED ABOUT NOTHING. The
    reason written here was that a partial listing "compared against the whole table"
    would report every unfetched delivery as missing and ask for all of them back.
    `reconcile` never walks the table: it walks the listing and looks each guid up, so an
    unfetched delivery is one it does not examine. Read on the box that day, every hourly
    scan of 2026-10-08, -09 and -10 had ended `COULD NOT ASK GitHub (TruncatedListing)`.
    """

    def __init__(self, message: str, rows: Sequence[Any] = ()) -> None:
        super().__init__(message)
        self.rows = list(rows)


class DeliveryClient(Protocol):
    """The two calls this scan makes, and nothing else.

    PAGINATION IS THE CLIENT'S JOB, and `list_deliveries` returns the whole window
    already assembled — or raises `TruncatedListing` carrying the pages it did walk. A
    scan that paged here would need a cursor, a page size and a stopping rule — three
    things whose correctness is about HTTP and none of which this module can test with
    the network guard armed.

    `redeliver` TAKES THE LISTING'S NUMERIC `id`, and the name of the parameter is the
    warning: the same listed object also carries `guid`, which is the
    `X-GitHub-Delivery` header and our primary key. They are two different values on one
    object, and the endpoint answers 404 to the wrong one — silently, once per lost
    review.
    """

    def list_deliveries(self) -> Sequence[Any]:  # pragma: no cover - a Protocol body
        ...

    def redeliver(self, delivery: Any) -> None:  # pragma: no cover - a Protocol body
        ...


@dataclass(frozen=True)
class ReconcileReport:
    """One scan's account of itself. Every count is `Optional[int]`, for one reason.

    🔴 §7.2 RULE 3, ARRIVING A LAYER ABOVE THE SCHEMA IT WAS WRITTEN FOR: an unmeasured
    field is None and never 0. "We could not ask GitHub" and "we asked GitHub and there
    was nothing missing" are two different facts about a service, and a report that
    renders both as `0` is a dashboard that reads green through an outage — the
    `findings: []` plus `corridor: {}` shape that `CLAUDE.md` names the most expensive
    defect class in this repository. The reader that would be fooled is a human at 3am,
    and the fields are typed so the type checker asks the question too.

    FROZEN: a report is a record, and a record that a caller can edit after the fact is
    the self-confirming-record class this project measures separately.

    THE COUNTS COMPOSE, AND THE IDENTITY IS WORTH KNOWING WHEN READING ONE:
    `missing == expired + requested + refused`, and `listed >= missing + unusable`. The
    slack in the second is the deliveries we already have rows for, which is the number
    this scan hopes is all of them and does not name — naming it would invite quoting a
    hit rate over a denominator that changes with GitHub's retention.

    THAT SLACK GREW A SECOND SOURCE WHEN THE LISTING STARTED BEING COLLAPSED: the extra
    ATTEMPTS of one delivery. `listed` counts rows and `missing` counts guids, so a
    delivery that was redelivered adds two to the first and at most one to the second.
    The inequality still holds; what it no longer supports is reading
    `listed - missing - unusable` as "deliveries we already hold".
    """

    #: How many deliveries GitHub listed. `0` is a real answer; None means the listing
    #: itself failed.
    #:
    #: ONE PER ATTEMPT, WHICH IS NOT ONE PER DELIVERY: a redelivered attempt is its own
    #: row under the original's guid. It is the only count here that is a number of rows,
    #: and the reason `missing` below is taken after the listing is collapsed.
    listed: Optional[int]
    #: Of those, how many we hold no row for. A fact about OUR records, which is why an
    #: expired one still counts here: the record does not stop being incomplete because
    #: the fix is out of reach.
    #:
    #: COUNTED PER GUID AND NEVER PER LISTED ROW. Per row it over-stated the number of
    #: lost events by the number of attempts, while the identity below still held
    #: arithmetically — a report that reads perfectly consistent and is wrong.
    missing: Optional[int]
    #: Missing, and older than `REDELIVERY_WINDOW`. Reported and not asked for — the API
    #: will not send it, and an ask that is known to fail is noise in a refusal count
    #: that is supposed to mean something.
    expired: Optional[int]
    #: Redeliveries we ASKED for. Not "fixed", not "recovered": see the module docstring.
    requested: Optional[int]
    #: Asks the API refused. Counted rather than raised, because every remaining ask is
    #: a separate lost review and one refusal may not cost the others.
    refused: Optional[int]
    #: Listed rows we could neither compare nor act on: no `guid` to match our key, no
    #: numeric `id` to ask with, or no readable `delivered_at`. They are counted and
    #: never guessed at — dating an undatable delivery with `now()` would make it read
    #: as fresh, ask for it, and record a measurement nobody took.
    unusable: Optional[int]
    #: Whether the listing was cut by the client's page bound: False when it ended by
    #: itself, True when only the newest pages were compared (every count above is then
    #: over those pages), None when nothing could be asked at all.
    truncated: Optional[bool]
    #: Why the listing could not be made: the exception's TYPE NAME, never its message,
    #: and None when the listing succeeded.
    #:
    #: THE TYPE AND NOT THE MESSAGE, because an HTTP client's exception text is
    #: unbounded and is the one place in this path a credential can surface — a redirected
    #: URL, a repr'd session, a header mapping in an assertion — and this report is a
    #: governance record that outlives the process that held the secret. `CLAUDE.md`:
    #: a mask is not acceptable, so nothing is masked and the message is simply not taken.
    listing_error: Optional[str]


#: The report a failed listing produces: every count absent, and the reason present. Built
#: by a function rather than held as a module constant so that a caller who mutates it
#: cannot — the dataclass is frozen, but a shared instance would still tempt an `is`
#: comparison into meaning something it does not.
def _could_not_ask(exc: BaseException) -> ReconcileReport:
    return ReconcileReport(
        listed=None,
        missing=None,
        expired=None,
        requested=None,
        refused=None,
        unusable=None,
        truncated=None,
        listing_error=type(exc).__name__,
    )


def _field(row: Any, name: str) -> Any:
    """`row[name]`, or None when the key is absent — read with `in`, never `.get() or`.

    `.get(name) or default` is the absent-key-read-as-value class this repository names
    twice in its own rules: it collapses "GitHub did not send this field" into whatever
    the default was, and here the default would be a date, an id, or a guid that nobody
    ever sent. Non-mappings answer None too, so one malformed element in a JSON list
    cannot end a scan whose every remaining element is a lost review.
    """
    try:
        return row[name] if name in row else None
    except TypeError:
        return None


def _delivered_at(value: Any) -> Optional[datetime]:
    """GitHub's `delivered_at` as an aware datetime, or None when it cannot be read.

    None IS AN ANSWER AND NOT A FAILURE. An unreadable timestamp means we cannot say
    whether this delivery is still inside the three-day window, and the honest handling
    of that is `unusable` — not `now()`, which would date an undatable row as fresh and
    then ask for it.

    A `datetime` is accepted as well as a string because a client that already parses is
    not doing anything wrong; a NAIVE one is read as UTC, which is what the API sends and
    what the `timestamptz` column beside it stores.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        # `fromisoformat` in 3.12 accepts a trailing `Z`; this normalises it anyway
        # rather than depending on a version-specific tolerance in a service that will
        # outlive this interpreter.
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _recorded(conn: Any, guids: Sequence[str]) -> set[str]:
    """Which of `guids` we already hold a delivery row for.

    ONE STATEMENT FOR THE WHOLE LISTING, not one per delivery: a scan over a three-day
    window can list hundreds, and a round trip each would make the scan's cost a function
    of how badly it is needed.

    THE STATE OF THE ROW IS NOT ASKED, and that is the point rather than an omission. The
    question here is whether the BODY was recorded — a row in any state, `forged` and
    `no_trigger` included, is a delivery that reached us and was decided about. Asking
    GitHub to send it again would produce a second delivery under a new guid for a
    decision already made.

    ITS COST IS A ROW NOTHING FINISHED DECIDING — a delivery crash-looping in `received`
    or `claimed` is recorded, so THIS scan skips it and says nothing about it. That cost
    is now paid by `scan_stranded` rather than merely admitted to: it asks the question
    this function refuses to, over Postgres-sourced counts in a report of their own.
    Asserted rather than described, at
    `test_reconcile.py::test_a_row_stuck_in_claimed_is_recorded_HERE_and_reported_by_the_stranded_scan`.
    """
    if not guids:
        return set()
    rows = conn.execute(
        "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id = ANY(%s)",
        (list(guids),),
    ).fetchall()
    return {row[0] for row in rows}


def _collapse(
    usable: Sequence[tuple[str, Any, datetime]],
) -> list[tuple[str, Any, datetime]]:
    """One entry per `guid`, keeping the NEWEST attempt of each.

    🔴 THE LISTING IS PER ATTEMPT AND OUR KEY IS PER GUID, AND THIS SCAN ONCE ASSUMED THEY
    WERE THE SAME THING. A redelivered attempt is listed as its own object under the
    original's guid, so counting and asking per row asked again for the attempt the
    previous scan asked for: one ask, then two, then four, against a rate-limited App API
    whose refusals this module absorbs into `refused`. The doubling would have been read
    as a permanent refusal rather than as throttling, and the case that produces it is the
    ordinary one — the scan is the first thing a recovering operator runs, so the second
    scan happens while the redelivery is still unrecorded.

    THE NEWEST ATTEMPT AND NOT THE FIRST, for two reasons that agree: its age is what
    decides whether the delivery is still inside `REDELIVERY_WINDOW`, and an id GitHub has
    already aged out is an ask known to fail. Ties keep the first seen, so the result is a
    function of the listing and not of iteration order.

    WHAT IT CANNOT FIX is the other half of the same confusion. `webhook_deliveries.
    delivery_id` IS the guid and IS the primary key, so two genuinely distinct deliveries
    that share one guid — GitHub documents it as "shared with all deliveries for all
    installations that correspond to this event" — can only ever produce one row, and the
    second is then a lost delivery this scan reads as recorded. Collapsing here does not
    make that true and does not make it worse; it is a schema question, and it is written
    down where the schema decision is, beside the primary key in `schema.sql`.
    """
    newest: dict[str, tuple[Any, datetime]] = {}
    order: list[str] = []
    for guid, delivery, when in usable:
        # `guid not in newest` and never `newest.get(guid, default)`: the default would be
        # a delivery id and a date nobody sent, which is the absent-key-read-as-value class
        # this file's `_field` exists to refuse.
        if guid not in newest:
            order.append(guid)
            newest[guid] = (delivery, when)
        elif when > newest[guid][1]:
            newest[guid] = (delivery, when)
    return [(guid, newest[guid][0], newest[guid][1]) for guid in order]


def reconcile(conn: Any, client: DeliveryClient) -> ReconcileReport:
    """Ask GitHub what it sent, compare it with what we recorded, ask for what is gone.

    Returns a `ReconcileReport` and never a bare count — see its docstring for why the
    two falsey answers must stay distinguishable, and the module docstring for why there
    is no "fixed" among them.

    A LISTING THAT FAILED ABSORBS NO ERROR SILENTLY: the exception does not propagate,
    because a cron that dies on a 502 stops scanning, but the report says outright that
    nothing could be asked and names the exception's type. `CLAUDE.md`'s rule is that an
    absorbed error must REACH THE CALLER, and this is the shape that does it — the caller
    gets None counts it cannot mistake for zeros plus the reason, rather than a traceback
    it must catch or a green scan it must not believe.

    A LISTING THAT WAS CUT IS COMPARED AND SAID TO BE CUT (`TruncatedListing`). It was
    asked; what came back is the newest part of the answer, and `truncated` is what keeps
    "nothing missing on the pages we read" from being quoted as "nothing missing".
    """
    truncated = False
    try:
        listing = list(client.list_deliveries())
    except TruncatedListing as exc:
        listing, truncated = list(exc.rows), True
    except Exception as exc:  # noqa: BLE001 - the reason is in the docstring above
        return _could_not_ask(exc)

    # Everything well-formed enough to have both halves of an identity: a `guid` to
    # compare against our primary key, and a numeric `id` to ask the redelivery endpoint
    # with. A row missing either is `unusable` — we can neither say we have it nor do
    # anything about not having it.
    usable: list[tuple[str, Any, Optional[datetime]]] = []
    unusable = 0
    for row in listing:
        guid = _field(row, "guid")
        delivery = _field(row, "id")
        when = _delivered_at(_field(row, "delivered_at"))
        # `isinstance(delivery, int)` and not a truthiness check: the value that most
        # plausibly arrives here by mistake is the guid, which is a string and would
        # sail through anything weaker, straight into a 404 per lost review.
        if not isinstance(guid, str) or not guid or not isinstance(delivery, int):
            unusable += 1
            continue
        if when is None:
            unusable += 1
            continue
        usable.append((guid, delivery, when))

    # ONE ENTRY PER DELIVERY FROM HERE DOWN, NOT ONE PER LISTED ATTEMPT — see
    # `_collapse`. Everything below counts and asks over this list, which is what makes
    # `missing` a number of deliveries and what stops the asks doubling scan over scan.
    deliveries = _collapse(usable)

    recorded = _recorded(conn, [guid for guid, _, _ in deliveries])

    # Read ONCE for the whole scan rather than per delivery. A listing takes real time to
    # walk, and a boundary that moves underneath the walk makes two deliveries of the
    # same age land on opposite sides of it.
    cutoff = datetime.now(timezone.utc) - REDELIVERY_WINDOW

    missing = expired = requested = refused = 0
    for guid, delivery, when in deliveries:
        if guid in recorded:
            continue
        missing += 1
        if when < cutoff:
            expired += 1
            continue
        try:
            client.redeliver(delivery)
        except Exception:  # noqa: BLE001 - one refusal may not cost the remaining asks
            refused += 1
        else:
            requested += 1

    return ReconcileReport(
        listed=len(listing),
        missing=missing,
        expired=expired,
        requested=requested,
        refused=refused,
        unusable=unusable,
        truncated=truncated,
        listing_error=None,
    )


# --------------------------------------------------------------------------------
# §5.1(b): the scan over UNPROCESSED deliveries. Its counts come from Postgres, which
# is why they live in their own report — see the module docstring.
# --------------------------------------------------------------------------------

#: The three states that mean "this service has not finished with this delivery".
#:
#: THREE AND NOT ONE, because they are three different failures. `received` is a front
#: door that died between the body being committed and the decision being settled;
#: `pending` is a delivery the front door finished with that nothing has finished
#: processing; `claimed` is a row somebody committed mid-claim.
#:
#: 🔴 THEY ARE NOT THREE FAULTS ONE PER STATE, AND SAYING SO HERE WAS THE DEFECT.
#: This comment read "`claimed` is a worker that died holding the row" and "`pending` is
#: work nobody has taken", which is a split no scanner can make: `queue.claim_next` marks
#: the row and does NOT commit (`queue._CLAIM` carries the reason), so from any
#: connection but the holder's a LIVE claim, a DEAD worker and an EMPTY fleet are all
#: `pending`. Measured on three real connections in
#: `test_reconcile.py::test_a_LIVE_CLAIM_reads_as_pending_from_every_connection_BUT_THE_HOLDERS`:
#: the holder's own view is `{'claimed': 1}` and the scanner's is `{'pending': 1}`, before
#: and after the worker dies. The two tests that assert a `claimed` bucket seed it with a
#: direct INSERT on the scan's own connection, which is a fixture nothing in the service
#: produces.
#:
#: SO `claimed` STAYS AND MEANS SOMETHING SMALLER THAN IT DID: a row a caller committed
#: while holding a claim, which is `claim_next`'s contract broken rather than a worker
#: that died. Dropping it from this tuple would make that row invisible instead of rare —
#: the same argument as counting `None` apart from `0` — and `pending` is where a reader
#: is now told to look for both of the faults that used to have separate names. Telling
#: a live claim from an idle queue needs a claim that COMMITS, which needs a lease, which
#: `queue.py`'s docstring refuses on measured grounds; that is this branch's open cost
#: and it is recorded rather than papered over.
#:
#: Every other value in the vocabulary is a DECISION, and a decision is not an omission.
#: They are named by EXCLUSION rather than listed, because the states are exported
#: constants and a second hand-written list of them is the duplication this repository
#: calls the defect — a paragraph here used to give the list anyway, it read as
#: exhaustive, and it was already missing `unknown_installation`, which
#: `webhook._settle` writes at step 4. The exclusion was right and the gloss beside it
#: was the thing that rotted, so the gloss is gone: `states.py` is the vocabulary, and
#: nothing here keeps a second copy of it for a future state to be missing from.
UNFINISHED_STATES = (STATE_RECEIVED, STATE_CLAIMED, STATE_PENDING)

#: How long a delivery may sit unfinished before it is a fault rather than a delivery in
#: progress.
#:
#: A POLICY AND NOT A MEASUREMENT, and it is bounded from below by the longest legitimate
#: hold there is: a claim lasts the length of a review, and this repository's own pull
#: requests measure 7-8 minutes of it (`queue.MAX_ATTEMPTS`' paragraph carries that
#: number). Thirty minutes is that with room. A `received` row ought to be stranded far
#: sooner — §5.1 ASKS for a ten-second request — but 🔴 NOTHING ENFORCES THAT and this
#: comment used to say it did: the front door bounds one statement and one connect, not
#: the request, and a request measured at 29.56s against those ten seconds is the shape
#: recorded in `webhook.py`'s §5.1 block. Thirty minutes is generous against either
#: number, and generous is the right direction here: a grace period that is too generous
#: merely reports late, while one that is too tight reports a working service as broken,
#: and a report that cries wolf on the ordinary case is a report nobody reads.
#:
#: 🔴 AND THIS SCAN CANNOT ANSWER "DID A DELIVERY BLOW §5.1?" — WHICH IS WORTH KNOWING
#: HERE, because this is the only operator-facing report the branch has and a reader
#: arrives at it with exactly that question. A request that overruns still FINISHES: it
#: answers 202, the row reaches `pending` or a settled state, and thirty minutes later
#: there is nothing stranded to report. MEASURED against a real PostgreSQL 16: a delivery
#: whose request took 29.56s of wall clock answered 202/`pending`, and `scan_stranded` at
#: this grace reported `stranded=0, by_state={}` — correctly, by its own contract. The
#: overrun is invisible in the ROW too (`processed_at` is NULL for a `pending` row the front door queued; for a
#: settled row the derivable span understated a 24.67s request as 9.87s, because `now()`
#: is frozen at transaction start). `webhook.py`'s §5.1 block carries both measurements
#: and names what would close it. Nothing here should be widened to compensate: a
#: too-tight grace is the failure mode this constant's own paragraph rejects.
STRANDED_AFTER = timedelta(minutes=30)


@dataclass(frozen=True)
class StrandedReport:
    """What WE hold that nothing finished, and — as always — what could not be asked.

    A SECOND REPORT AND NOT SIX MORE FIELDS ON `ReconcileReport`. Every count here goes
    None when Postgres cannot be asked; every count there goes None when GitHub cannot
    be asked. Side by side in one object they would be two denominators in one table,
    which is the defect the module docstring names — and a reader could not tell which
    half of a half-None report had failed.

    FROZEN, for `ReconcileReport`'s reason: a record a caller can edit after the fact is
    the self-confirming-record class this project measures separately.
    """

    #: How many deliveries are older than `grace` and still in an unfinished state. `0`
    #: is a real answer — the scan ran and everything is finished — and None means the
    #: scan could not ask at all.
    stranded: Optional[int]
    #: The same number split by state, so a dead front door (`received`) never reads as
    #: the same fault as a delivery nothing has processed (`pending`). `{}` is the
    #: healthy answer and None is the unasked one, exactly as above. States with no rows
    #: are ABSENT rather than present as zeros: a key that is there says a row was
    #: counted.
    #:
    #: 🔴 THIS SAID `claimed` MEANT "A DEAD WORKER" AND `pending` MEANT "NO WORKER AT
    #: ALL". It cannot: a claim is an uncommitted transaction, so a live claim, a dead
    #: worker and an empty fleet all reach a scanner as `pending`. `UNFINISHED_STATES`
    #: carries the measurement and what the `claimed` key does still mean.
    by_state: Optional[dict[str, int]]
    #: The `received_at` of the oldest stranded row, or None when there is none — and
    #: None when the scan failed, which is the one place the two Nones share a field.
    #: It is here because manual re-delivery reaches three days back and no further
    #: (`REDELIVERY_WINDOW`), so the age of the oldest row is what says whether this is
    #: still fixable at all; a count cannot say it.
    oldest: Optional[datetime]
    #: The grace period this scan actually applied. A count of "stranded" means nothing
    #: without the threshold it was taken over — the same argument as publishing a number
    #: with its denominator — and it is NOT Optional, because it is configuration the
    #: caller chose rather than a measurement that can be absent.
    grace: timedelta
    #: Why the scan could not be made: the exception's TYPE NAME and never its message,
    #: for `ReconcileReport.listing_error`'s reason — a driver's message names a host and
    #: a user, and this is a governance record that outlives the process.
    scan_error: Optional[str]
    #: Since when the oldest stranded row could have been taken by a worker (`DUE_SINCE`): its
    #: arrival, the moment a writer put it back in the queue, or the end of its own wait. `oldest`
    #: is GitHub's moment, which the redelivery window reads; this is the one "stuck since" means,
    #: and a delivery put back three days after it arrived and stranded again is stuck since it
    #: came back, not since it arrived (premium panels S4, Task 7). None exactly when `oldest` is.
    since: Optional[datetime] = None


#: SINCE WHEN AN UNFINISHED DELIVERY HAS BEEN WORK, over the alias `d`. `processed_at` is NULL on a
#: row the front door queued — it has been work since it ARRIVED — and the writers that put a
#: delivery back in the queue stamp it with the moment they did (`queue.requeue`,
#: `records.release_waiting`); a retry keeps that stamp (`queue._RELEASE_FAILED`, `queue._RELEASE_LATER`),
#: and settling the row overwrites it with the moment it came to rest. `received_at` itself never
#: moves: it is when GitHub sent it, which the redelivery window and the body's retention read.
IN_QUEUE_SINCE = "coalesce(d.processed_at, d.received_at)"

#: SINCE WHEN A WORKER COULD HAVE TAKEN IT, over the alias `d`: `IN_QUEUE_SINCE`, or the end of the
#: row's own wait (`not_before`: a diary job's rate limit, a push's fold) when that is later.
#: `GREATEST` skips a NULL, so a row that never waited — every review — reads `IN_QUEUE_SINCE`
#: itself; for a row still waiting it is a moment to come.
#:
#: THE ONE MOMENT "STUCK" AND "LATE" ARE BOTH COUNTED FROM: `STRANDED_PREDICATE`'s grace,
#: `StrandedReport.since`, `metrics.deliveries`' two latenesses and the moment İş kuyruğu draws an
#: unfinished row at (`metrics.queue_list`). So the overview's overdue row (`admin_overview.OVERDUE_S`)
#: and its stalled row are two thresholds over one clock. Counted from `IN_QUEUE_SINCE` alone, a
#: diary job that arrived three hours ago and whose hour-long rate limit ended a minute ago read
#: "stalled" the instant it became claimable — before any worker could have taken it, the defect
#: `STRANDED_PREDICATE`'s 🔴 below names for a requeued row — while its lateness read one minute
#: (the merge of v0.110's repo diary into premium panels S4).
DUE_SINCE = f"GREATEST({IN_QUEUE_SINCE}, d.not_before)"


#: THE ONE PREDICATE EVERY READER OF "STRANDED" SHARES, so the count on the overview, the rows
#: the queue names and İş kuyruğu's count in the sidebar (`metrics.attention_sql`) cannot drift
#: apart — a count of three beside a list of two is the two-denominators table `CLAUDE.md`
#: forbids.
#:
#: OVER THE ALIAS `d`, AND EVERY READER WRITES `FROM webhook_deliveries d`, so the text can
#: be joined into a larger statement without a second copy. Named placeholders
#: (`%(unfinished)s`, `%(grace)s`) for the same reason: a reader that adds its own (`%(days)s`)
#: passes one mapping, never a tuple whose order two texts must agree on. `states.NOT_WAITING`
#: names `not_before` bare: it resolves to `d` because no table a reader joins (`installations`)
#: carries that column.
#:
#: READ AT CALL TIME, NEVER COPIED AT IMPORT. Every statement that names it is built when it
#: runs, so one seam reaches every reader alike: a copy taken at import would let a test make
#: one reader fail in Postgres while another still printed a number.
#:
#: 🔴 THE GRACE RUNS FROM THE MOMENT THE DELIVERY BECAME WORK (`DUE_SINCE`), NOT FROM ITS
#: ARRIVAL (premium panels S4, Task 6's review). It read `received_at`, and a delivery put back
#: in the queue — an operator's "Yeniden dene", an approval releasing what the gate held — keeps
#: the moment GitHub sent it, which is usually more than `STRANDED_AFTER` ago by then: it read
#: "stranded" the instant it came back, before any worker could have taken it.
#:
#: A ROW WAITING OUT A `not_before` IS NOT STRANDED (v0.110): it is work with a time on it, the
#: same "not yet" (`states.NOT_WAITING`) `queue._CLAIMABLE` honours, and reporting it would page on
#: a diary job doing exactly what it was told. The grace over `DUE_SINCE` already implies the
#: clause; it is written anyway, in the claim's own words, so this set can be held to the claim's
#: without the arithmetic. One that has outlived its wait and still sits `pending` past the grace
#: is counted again — the clause stops being true by itself.
STRANDED_PREDICATE = (f"d.state = ANY(%(unfinished)s) AND {NOT_WAITING} "
                      f"AND {DUE_SINCE} < now() - %(grace)s")


def stranded_params(grace: timedelta = STRANDED_AFTER) -> dict:
    """The values `STRANDED_PREDICATE`'s placeholders take, for every statement that reads it."""
    return {"unfinished": list(UNFINISHED_STATES), "grace": grace}


def scan_stranded(conn: Any, *, grace: timedelta = STRANDED_AFTER) -> StrandedReport:
    """Count our own deliveries that nothing finished deciding, by state and by age.

    ABSORBS THE FAILURE AND REPORTS IT, exactly as `reconcile` does with a failed
    listing and for the same reason: a cron that dies on a restarting database stops
    scanning, and a scan that stopped is the thing this whole module exists to notice.
    The caller gets Nones it cannot mistake for zeros, plus the exception's type.

    `grace` IS A PARAMETER AND `REDELIVERY_WINDOW` IS NOT, and the difference is who owns
    the number: the window is GitHub's retention and a caller who shortened it would be
    describing a rule that is not the one the API enforces, while the grace period is
    ours — a deployment with slower reviews has a real reason to raise it.

    IT WRITES NOTHING AND ASKS GITHUB FOR NOTHING. What to DO about a stranded row is a
    decision with a cost — a re-delivery, a manual release, a rebuild — and this scan's
    job is to make the row visible. A scan that also acted would be a record that
    confirms itself, which is the class this repository measures separately.
    """
    try:
        rows = conn.execute(
            f"SELECT d.state, count(*), min(d.received_at), min({DUE_SINCE}) "
            f"  FROM webhook_deliveries d WHERE {STRANDED_PREDICATE} GROUP BY d.state",
            stranded_params(grace),
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - the reason is in the docstring above
        return StrandedReport(
            stranded=None,
            by_state=None,
            oldest=None,
            grace=grace,
            scan_error=type(exc).__name__,
        )

    by_state = {row[0]: row[1] for row in rows}
    oldest = min((row[2] for row in rows), default=None)
    return StrandedReport(
        stranded=sum(by_state.values()),
        by_state=by_state,
        oldest=oldest,
        grace=grace,
        scan_error=None,
        since=min((row[3] for row in rows), default=None),
    )
