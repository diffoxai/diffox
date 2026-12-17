# tests/service/test_admission_releases_what_waited.py
"""Admitting an installation reviews what was already waiting for it.

🔴 THE PANEL'S ONE JOB DID NOT CONNECT TO THE DELIVERIES IT WAS BUILT TO RELEASE. A
stranger installs, opens a pull request, and the front door refuses the delivery as
`not_allowed` — correctly, the budget gate exists for that. The operator then clicks
`allowed`, which ran exactly one statement:

    UPDATE installations SET status = %s WHERE installation_id = %s

and nothing else. The refused delivery is terminal in every direction: `queue.claim_next`
selects `WHERE state = 'pending'`, `reconcile.UNFINISHED_STATES` excludes `not_allowed` so
the stranded scan cannot see it, `reconcile._recorded` deliberately does not ask a row's
state so the redelivery scan counts it handled, and GitHub's own Redeliver button reuses
the guid and lands on `ON CONFLICT DO NOTHING`. `not_allowed` had a writer and no reader.

So the customer's first contact — install, open one pull request, wait for the tool to
speak — produced permanent silence on BOTH sides of the admission, and the evaluation ends
before the product has run once. This never fired for any installation that existed then:
each was allowed before it ever sent a `pull_request` delivery, and an operator who reads
the journal pushes again anyway.

ONE REVIEW PER PULL REQUEST, NOT ONE PER REFUSED DELIVERY. A branch pushed forty times
while waiting refused forty deliveries; what the customer wants is each waiting pull
request reviewed once, at its newest head. The older ones are already superseded, and
re-driving them would buy forty reviews of the same branch.

NO NEW CEILING. Released deliveries go back through the queue, so the daily cap and the
auto-pause bound them exactly as they bound anything else.
"""
from __future__ import annotations

import json

from diffox.service import records
from diffox.service.states import STATE_NOT_ALLOWED, STATE_PENDING

#: 🔴 FILE-UNIQUE, BECAUSE A TEST DATABASE ACCUMULATES COMMITTED ROWS. Several test files
#: commit, so an id shared with another file is a coupling nobody declared — and the
#: randomised-order job finds it as a `UniqueViolation` on whichever order runs first.
#: The same trap took `test_admin.py`'s account login the day before.
_INST = 720001
_D = "release-waiting-"


def _refused(conn, delivery_id, *, repo="acme/api", pr=7, head="sha-1", head_repo=None,
             event="pull_request", state=STATE_NOT_ALLOWED, installation=_INST,
             minute=0, action="synchronize", draft=False, signature_ok=True):
    """A delivery as the front door filed it, refused at the allowlist.

    🔴 `head.repo` JOINS `action`/`draft` BELOW FOR THE SAME REASON: `_routes_to_a_review`
    calls `route_of`, and `route_of` now reads `pull_request.head.repo.full_name` to tell
    a fork from the repository's own branch. `head_repo` defaults to `repo` — this
    fixture's candidates are this installation's OWN pull requests, never a stranger's
    fork — so a body without it described a delivery `route_of` reads as an outsider's
    and this whole file's "released" assertions would fail for a reason none of them
    names.

    🔴 `received_at` IS SET EXPLICITLY, and the default is why. `now()` in PostgreSQL is
    the TRANSACTION timestamp, and this fixture writes every row in one transaction — so
    two pushes to the same branch came out with identical arrival times and the
    newest-per-pull-request rule had nothing to order by. In production they arrive in
    separate transactions, minutes apart; a fixture that collapses them is one that agrees
    with the code and with nothing else.

    `signature_ok` DEFAULTS TO `true` BY CONSTRUCTION, NOT BY CONVENIENCE: `not_allowed` is
    written at step 4, downstream of the signature check, so a refused row is one GitHub
    really sent, and a fixture leaving it NULL would describe a row the allowlist never
    saw. It is a PARAMETER because this helper also builds rows in other states, and a
    `forged` delivery with `signature_ok = true` is a shape production cannot produce —
    the column's own comment defines `false` as "we looked and it was forged".

    🔴 `action` AND `draft` ARE HERE BECAUSE THE FIXTURE THAT OMITTED THEM AGREED WITH THE
    CODE AND WITH NOTHING ELSE. Every real `pull_request` body carries both, and the front
    door writes `action` into its own column at step 2 (`webhook.py`'s "signature_ok,
    action" UPDATE) before anything decides anything — so a body without them is a shape
    GitHub never sends, and the release rule that reads them had no test that could fail.
    `synchronize` is the default because it is what a branch pushed while waiting sends.
    """
    body = json.dumps({
        "action": action,
        "installation": {"id": installation},
        "repository": {"full_name": repo},
        "pull_request": {"number": pr, "draft": draft,
                          "head": {"sha": head, "repo": {"full_name": head_repo or repo}}},
    }).encode()
    conn.execute(
        "INSERT INTO webhook_deliveries "
        "  (delivery_id, event, action, body, state, signature_ok, received_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s))",
        (delivery_id, event, action, body, state, signature_ok, minute))


def _states(conn):
    """Only THIS file's deliveries. A whole-table query would answer about rows other
    test files committed, which is the shape `CLAUDE.md` names: a whole-table query
    scoped to the rows the test wrote."""
    with conn.cursor() as cur:
        cur.execute("SELECT delivery_id, state FROM webhook_deliveries "
                    "WHERE delivery_id LIKE %s ORDER BY delivery_id", (_D + "%",))
        return dict(cur.fetchall())


def test_a_waiting_delivery_becomes_claimable(db):
    """The whole point: what the gate refused while the installation was pending is what
    the worker picks up once it is allowed."""
    _refused(db, _D + "1")

    released = records.release_waiting(db, _INST)

    assert released == 1
    assert _states(db)[_D + "1"] == STATE_PENDING


def _stored(conn, delivery_id, body, *, state="no_trigger", minute=5, signature_ok=True):
    """A delivery whose body is written RAW, as the front door stores it — before any
    parse. Step 1 INSERTs the bytes with the header's `event` and COMMITS; only then does
    step 2 call `json.loads`, and a body that is signed by us and does not parse settles
    `no_trigger` with those bytes still in the column. So this shape is not invented: it
    is what `webhook.py` says it leaves behind, reproduced there against a real
    PostgreSQL 16 with a body of 60,000 nested arrays.

    🔴 `signature_ok` IS A PARAMETER BECAUSE THE ROW IS COMMITTED BEFORE THE SIGNATURE IS
    CHECKED — `schema.sql` says so where the column is defined, and `webhook.handle`
    inserts and commits before `_decide` calls `verify_signature`. So `True` here is a
    delivery GitHub really sent, and `False`/`None` is one ANYBODY can put in this table
    by POSTing to the endpoint. The two must not be treated alike by anything that decides
    whether a customer's review runs.
    """
    conn.execute(
        "INSERT INTO webhook_deliveries "
        "  (delivery_id, event, body, state, signature_ok, received_at) "
        "VALUES (%s, 'pull_request', %s, %s, %s, now() + make_interval(mins => %s))",
        (delivery_id, body, state, signature_ok, minute))


def test_a_pull_request_TITLE_carrying_a_NUL_is_READ_and_released(db, capsys):
    """🔴 THE CASE THAT KILLED THREE SQL DRAFTS AND IS SIMPLY NOT A CASE ANY MORE. A NUL in
    a pull request title needs only a contributor who pasted one; GitHub serialises it as
    the six ASCII characters `\\u0000`, so the bytes are valid UTF-8 and PostgreSQL's
    `jsonb` refuses that one escape because it cannot represent it. Every draft that asked
    Postgres to parse the body either raised on it or had to hold everything because of
    it — and `json.loads` reads it perfectly well, because the limitation was jsonb's and
    never JSON's.

    SO THE ASSERTION IS THAT THE CUSTOMER'S PULL REQUEST IS RELEASED. That is the whole
    argument for parsing per row in Python rather than guarding a cast: the guard could
    only ever choose which way to be wrong about this body, and the reader is simply
    right about it.

    THIS REPOSITORY HAS ALREADY PAID FOR A NUL ONCE — it arrived in model output rather
    than in a webhook body and bought one review twice — so this is the honest version of
    a real event rather than an imagined shape.
    """
    _refused(db, _D + "nul-owed", pr=7, action="opened", minute=0)
    _stored(db, _D + "nul-title", json.dumps({
        "action": "synchronize",
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-1"}, "draft": False,
                         "title": "fix\x00crash"},
    }).encode(), minute=5)

    assert records.release_waiting(db, _INST) == 1

    assert _states(db)[_D + "nul-owed"] == STATE_PENDING
    assert "0 unreadable evidence, 0 unattributable candidate(s)" in \
        capsys.readouterr().err, (
            "a body Python reads perfectly well was counted against a fail-open")


def test_an_UNSIGNED_post_naming_a_victims_pull_request_holds_NOTHING(db):
    """🔴🔴 THE ATTACK, ASSERTED AS AN ATTACK. `webhook.handle` INSERTs the delivery and
    COMMITS it BEFORE `_decide` verifies anything, so `signature_ok` NULL is not "not yet"
    — it is a value ANY stranger can put in this table by POSTing to the endpoint. An
    earlier draft read the column as three answers and let NULL make a pull request's
    reviewability undecidable, which handed that stranger an indefinite hold on a paying
    customer's release: post unsigned JSON naming the victim's repository and number, keep
    posting, and the release never happens.

    THE ASYMMETRY IS THE ARGUMENT. A legitimate close becomes `signature_ok = true` inside
    the same request, and an admission is a human click — so ignoring NULL costs a
    millisecond-wide race, and honouring it costs the customer everything. Only `true`
    decides.
    """
    _refused(db, _D + "victim", pr=7, action="opened", minute=0)
    _stored(db, _D + "attack", json.dumps({
        "action": "closed",
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-x"}, "draft": False},
    }).encode(), state="received", signature_ok=None, minute=5)

    assert records.release_waiting(db, _INST) == 1, (
        "an unsigned POST naming the victim's pull request held their release")

    assert _states(db)[_D + "victim"] == STATE_PENDING


def test_a_FORGED_close_holds_nothing_either(db):
    """`false` is "we looked and it is not GitHub's", so a forged `closed` is evidence of
    nothing. This is the same rule as the test above with the check completed."""
    _refused(db, _D + "forged-victim", pr=7, action="opened", minute=0)
    _stored(db, _D + "forged-close", json.dumps({
        "action": "closed",
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-y"}, "draft": False},
    }).encode(), state="forged", signature_ok=False, minute=5)

    assert records.release_waiting(db, _INST) == 1
    assert _states(db)[_D + "forged-victim"] == STATE_PENDING


def test_an_UNREADABLE_signed_body_is_IGNORED_and_counted_never_held(db, capsys):
    """🔴 NOTHING HOLDS EVERYTHING, AND THAT RULE REPLACED FOUR DEFECTS AT ONCE. Round
    after round added a reason to hold every tenant's admission — a body that does not
    parse, one over the size bound, valid JSON that is not an object — and each became a
    new way for ONE row to stop the whole fleet, on a money path, for as long as nobody
    looked.

    Fail-closed is right for a row that cannot be attributed to a PULL REQUEST. It is
    wrong to then hold a pull request that row says nothing about: an unreadable body
    names a repository and a number nobody can read, so it is evidence about nothing. It
    is ignored, and COUNTED, so the fail-open is on the record rather than invisible.
    """
    _refused(db, _D + "owed-anyway", pr=7, action="opened", minute=0)
    _stored(db, _D + "garbage", b"not json at all", minute=5)

    assert records.release_waiting(db, _INST) == 1, (
        "one unreadable delivery stopped a paying customer's admission")

    assert _states(db)[_D + "owed-anyway"] == STATE_PENDING
    assert "1 unreadable evidence" in capsys.readouterr().err, (
        "the fail-open left no record of WHICH fail-open it was")


def test_a_body_that_is_not_valid_UTF_8_is_ignored_and_counted(db, capsys):
    """The residual no SQL guard could close — `db.py` measured `convert_from` raising on
    these bytes on PG16 — reads as unattributable here and costs one count, not the
    fleet's admissions."""
    _refused(db, _D + "utf8-owed", pr=7, action="opened", minute=0)
    _stored(db, _D + "utf8-bad", b'\xff\xfe not utf8 at all', minute=5)

    assert records.release_waiting(db, _INST) == 1
    assert _states(db)[_D + "utf8-owed"] == STATE_PENDING
    assert "1 unreadable evidence" in capsys.readouterr().err


def test_a_body_TOO_LARGE_to_fetch_is_ignored_and_counted(db, capsys):
    """DELIBERATELY FAIL-OPEN, AND RECORDED AS SUCH. The transfer is bounded in SQL by
    `octet_length`, so an oversized body never crosses the connection and arrives as NULL
    — attributable to an installation, not to a pull request. Holding on it would stop
    every tenant's admission for a payload GitHub does not send for this event; ignoring it
    costs at most one unreviewed pull request, and the count says it happened."""
    _refused(db, _D + "big-owed", pr=7, action="opened", minute=0)
    _stored(db, _D + "big", b'{"action":"closed"}'
            + b" " * (records.PARSEABLE_BODY_BYTES + 1), minute=5)

    assert records.release_waiting(db, _INST) == 1
    assert _states(db)[_D + "big-owed"] == STATE_PENDING
    assert "1 unreadable evidence" in capsys.readouterr().err


def test_ANOTHER_TENANTS_promoted_row_never_crosses_the_wire(db, capsys):
    """🔴 EVERY ALLOW CLICK USED TO PAY FOR THE WHOLE FLEET'S HISTORY. With parsing moved
    into Python the SQL installation predicate went away — it needed the parsed body — so
    the evidence query fetched every tenant's `pull_request` bodies since the oldest owed
    candidate and filtered them here. On a busy table that is the bulk of it, per click,
    growing as `since` ages.

    THE COLUMN IS THE BOUND, AND IT IS PARTIAL ON PURPOSE. `webhook._settle` writes
    `state, processed_at, last_error` and NOT `installation_id`, so the close that matters
    — `pull_request.closed` settled `no_trigger` at step 3c — carries NULL there and must
    stay in range. What the predicate DOES exclude is every other tenant's PROMOTED row,
    where `_queue` filled the column: on a busy box that is most of the table.

    ASSERTED THROUGH THE COUNT, because that is the one place a fetched row shows up: this
    foreign row is unreadable, so if it crossed the wire it would be counted and journalled
    as ignored. Silence means it was never sent.
    """
    _refused(db, _D + "mine", pr=7, action="opened", minute=0)
    # THE POSITIVE CONTROL, AND WITHOUT IT THIS TEST PASSED AGAINST A DELETED JOURNAL LINE.
    # An `assert not found` over stderr is satisfied by silence, and silence is what a
    # broken counter, a broken query and a correct filter all produce. This own-tenant
    # unreadable row proves the word WOULD appear, so the foreign row's absence from the
    # count means something.
    _stored(db, _D + "mine-garbage", b"not json at all", minute=5)
    db.execute(
        "INSERT INTO webhook_deliveries "
        "  (delivery_id, event, body, state, signature_ok, installation_id, received_at) "
        "VALUES (%s, 'pull_request', %s, 'done', true, %s, "
        "        now() + make_interval(mins => 5))",
        (_D + "theirs-done", b"not json at all", 999_777))

    assert records.release_waiting(db, _INST) == 1

    assert "1 unreadable evidence" in capsys.readouterr().err, (
        "another tenant's promoted delivery was fetched and counted on this admission, "
        "or this installation's own unreadable row was not counted at all")


def test_one_unreadable_row_is_counted_ONCE_not_once_per_scan(db, capsys):
    """The candidate scan and the evidence scan overlap — the evidence range covers every
    state, `not_allowed` included — so a signed unreadable refused row was visited twice
    and journalled as two. A count that is not the number of rows is a number published
    wrong, and this one is the operator's only view of the fail-open."""
    _refused(db, _D + "count-owed", pr=7, action="opened", minute=0)
    _refused(db, _D + "count-bad", pr=9, minute=5)
    db.execute("UPDATE webhook_deliveries SET body = %s WHERE delivery_id = %s",
               (b"not json at all", _D + "count-bad"))

    assert records.release_waiting(db, _INST) == 1

    err = capsys.readouterr().err
    assert "1 unattributable candidate(s)" in err, (
        "one row was counted once per scan rather than once")
    assert "0 unreadable evidence" in err, (
        "the same row was tallied a second time under the evidence class")


def test_a_SKIPPED_evidence_scan_is_unmeasured_and_not_a_measured_zero(db, capsys):
    """🔴 THE JOURNAL LINE I JUST ADDED MADE THE CLAIM THIS REPOSITORY BANS. Its comment
    said "a line of zeros says the scans ran and found nothing" — and the evidence scan
    lives inside `if owed:`, so with no routable candidate it never runs and both evidence
    counters keep the zero they were initialised with. `0 unreadable evidence` then meant
    either "looked, found none" or "never looked", which is precisely the record class the
    line exists to close.

    A MISSING MEASUREMENT IS `unmeasured`, NEVER `0` — CLAUDE.md's rule in its own words,
    and the reason an absent key must be read with `in` rather than defaulted. The
    candidate class is still a number here, because that scan always runs.
    """
    _stored(db, _D + "skip-garbage", b"not json at all", minute=5)

    assert records.release_waiting(db, _INST) == 0

    err = capsys.readouterr().err
    assert "unmeasured unsigned evidence" in err, (
        "a scan that never ran reported a measured zero")
    assert "unmeasured unreadable evidence" in err
    assert "0 unattributable candidate(s)" in err, (
        "the candidate scan DID run, so its zero is a measurement")


def test_evidence_dropped_for_its_SIGNATURE_is_counted_by_name(db, capsys):
    """🔴 THE FAIL-OPEN THAT WAS COMPLETELY SILENT. Refusing an unsigned close is the right
    call — NULL is attacker-writable, and the asymmetry is in `release_waiting`'s comment —
    but it is still a call: if those bytes were a real `closed` caught in the
    commit-before-verify window, the customer pays for a review of a shut pull request. The
    predicate did that in SQL and reported nothing, so "no close arrived" and "a close
    arrived and we would not trust it" were one silence.

    COUNTED WITHOUT FETCHING, by `count(*)` over the same range — the bodies this query
    refuses to trust do not cross the wire just to be tallied.
    """
    _refused(db, _D + "sig-owed", pr=7, action="opened", minute=0)
    _stored(db, _D + "sig-unsigned", json.dumps({
        "action": "closed",
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-z"}, "draft": False},
    }).encode(), state="received", signature_ok=None, minute=5)

    assert records.release_waiting(db, _INST) == 1

    assert "1 unsigned evidence" in capsys.readouterr().err, (
        "a close was dropped for its signature and the journal did not say so")


def test_an_UNVERIFIED_unreadable_delivery_holds_NOTHING(db):
    """🔴🔴 THE HOLD ABOVE, UNSCOPED, IS A REMOTE DENIAL OF SERVICE, AND THIS BRANCH
    INTRODUCED IT. `webhook.handle` INSERTs the row and COMMITS it before `_decide` calls
    `verify_signature` — `schema.sql` says exactly that where `signature_ok` is defined —
    so ANYBODY who can reach the endpoint can leave a committed row with
    `event = 'pull_request'` and a body that does not parse, by POSTing garbage with no
    signature at all. A hold that counted every state and every installation then blocked
    EVERY tenant's admission, permanently, until somebody deleted the row by hand: the
    operator clicks Allow, nothing happens, and nothing says why to the customer.

    `signature_ok` IS THE INSTRUMENT AND ITS COLUMN COMMENT IS THE ARGUMENT: NULL is "we
    have not looked", `false` is "we looked and it was forged", `true` is GitHub's. Only
    the third can hold a customer's review, so what is left to hold on is a body GitHub
    signed and we cannot read — a real anomaly, and one nobody can plant.
    """
    _refused(db, _D + "unsigned-owed", pr=7, action="opened", minute=0)
    _stored(db, _D + "unsigned-forged", b"not json at all", state="forged",
            signature_ok=False, minute=5)
    _stored(db, _D + "unsigned-unchecked", b"{ nope", state="received",
            signature_ok=None, minute=6)

    assert records.release_waiting(db, _INST) == 1, (
        "an unsigned POST held a paying customer's admission")

    assert _states(db)[_D + "unsigned-owed"] == STATE_PENDING


def test_a_hold_for_UNDECIDABLE_reviewability_leaves_a_RECORD(db, capsys):
    """The unreadable branch says how many it held and this one said nothing, so "nothing
    was waiting" and "everything waiting was held" were the same bare zero — the record
    class CLAUDE.md names, on the branch where it matters most: the customer has paid and
    is waiting, and the operator's only view is this line.

    🔴 THE SUPPRESSING ROW IS AN UNDECIDABLE ONE AND NOT A CLOSE, WHICH IS WHAT THIS TEST'S
    NAME PROMISES. It built a `closed` delivery first, so the undecidable arm of the same
    branch was never entered and a regression there would have stayed green behind the
    close — production counts the two as different reasons, so neither stands in for the
    other. The close's own hold has its own test above.

    AND THE COUNT CARRIES ITS DENOMINATOR: one held out of one is the customer still
    waiting; one out of six is five reviews that went out.
    """
    _refused(db, _D + "rec-opened", pr=7, action="opened", minute=0)
    _stored(db, _D + "rec-blind", json.dumps({
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-1"}},
    }).encode(), minute=5)

    assert records.release_waiting(db, _INST) == 0

    assert "held 1 of 1 owed" in capsys.readouterr().err, (
        "everything waiting was held and the record cannot say so, or cannot say of how "
        "many")


def test_a_delivery_that_DECIDES_NOTHING_holds_only_its_own_pull_request(db):
    """A body that PARSES and names the pull request but carries neither `action` nor
    `pull_request.draft` decides neither half of reviewability: `action` absent means a
    close cannot be read, and `draft` absent means nothing either — `route_of` reads an
    absent `draft` as "not a draft" by name, so its absence is only informative when
    `action` is there to decide with it.

    SCOPED, AND THAT IS THE DIFFERENCE FROM THE TEST ABOVE. This row names a repository
    and a number, so it holds THAT candidate and no other — the unreadable row above
    names nothing and holds them all.
    """
    _refused(db, _D + "undec-opened", pr=7, action="opened", minute=0)
    _stored(db, _D + "undec-blind", json.dumps({
        "installation": {"id": _INST},
        "repository": {"full_name": "acme/api"},
        "pull_request": {"number": 7, "head": {"sha": "sha-1"}},
    }).encode(), minute=5)
    _refused(db, _D + "undec-control", pr=8, action="opened", minute=0)

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "undec-opened"] == STATE_NOT_ALLOWED, (
        "a candidate was released past a delivery that decides nothing about it")
    assert states[_D + "undec-control"] == STATE_PENDING, "the release did not run at all"


def test_only_the_NEWEST_delivery_per_pull_request_is_released(db):
    """A branch pushed while waiting refused one delivery per push. Releasing all of them
    buys one review per push of a branch nobody has looked at yet.

    AND THE OLDER ONE IS SETTLED, NOT LEFT WAITING: left `not_allowed`, the next release — a payment, a key
    saved — found it the newest still waiting and queued a review of a commit the pull request had moved past. It is
    `no_trigger`, the state an older push already means, and a second release finds nothing."""
    _refused(db, _D + "old", pr=7, head="sha-1", minute=0)
    _refused(db, _D + "new", pr=7, head="sha-2", minute=5)
    _refused(db, _D + "other", pr=9, head="sha-3", minute=1)

    released = records.release_waiting(db, _INST)

    states = _states(db)
    assert released == 2, states
    assert states[_D + "new"] == STATE_PENDING
    assert states[_D + "other"] == STATE_PENDING
    assert states[_D + "old"] == "no_trigger", "a superseded push was left waiting, or reviewed anyway"
    assert records.release_waiting(db, _INST) == 0, "a second release queued the superseded push"


def test_ANOTHER_TENANTS_refusal_is_left_alone(db):
    """The id comes out of the delivery's own body. A release that ignored it would admit
    one customer and review another's private repository."""
    _refused(db, _D + "ours", installation=_INST)
    _refused(db, _D + "theirs", installation=9999, repo="someone/else")

    records.release_waiting(db, _INST)

    assert _states(db)[_D + "theirs"] == STATE_NOT_ALLOWED


def test_a_delivery_that_was_never_REFUSED_is_not_touched(db):
    """`done`, `bot_loop`, `no_trigger`, `forged` are decisions, not waiting. Re-driving a
    finished delivery would pay for a review that already happened.

    THE `forged` ROW CARRIES `signature_ok = false`, which is what makes it a `forged` row:
    the column's own comment defines `false` as "we looked and it was forged", so pairing
    that state with `true` would be a shape production cannot produce — and a later guard
    that trusted `false` to exclude forgeries would be tested against a row that lies."""
    for i, state in enumerate(("done", "bot_loop", "no_trigger", "forged", "capped")):
        _refused(db, f"{_D}{i}", pr=100 + i, state=state,
                 signature_ok=(False if state == "forged" else True))

    assert records.release_waiting(db, _INST) == 0
    assert set(_states(db).values()) == {"done", "bot_loop", "no_trigger", "forged",
                                         "capped"}


def test_a_DRAFT_pull_request_is_not_released(db):
    """🔴 THE REFUSAL HAPPENS BEFORE THE ROUTING, SO THE ROUTING NEVER HAPPENED AT ALL.
    `webhook._decide` settles a pending installation's delivery `not_allowed` at step 4
    and reaches `route_of` at step 6 only for an allowed one — so the decision "this is a
    draft, review nothing" was never made for the rows this function promotes, and a
    release that filtered on `state` alone bought a paid review of a draft that
    `route_of` excludes by name.

    ASKED BY CALLING `route_of`, not by a predicate spelled again in SQL: two authorities
    on one fact is how `ready_for_review` gets added to one of them.

    THE SECOND ROW IS THE POSITIVE CONTROL, and without it this test passes against a
    `release_waiting` that returns 0 without running: "the draft was filtered" and "the
    query never ran" would be the same green.
    """
    _refused(db, _D + "draft", pr=7, action="opened", draft=True)
    _refused(db, _D + "ready", pr=8, action="opened")

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "draft"] == STATE_NOT_ALLOWED
    assert states[_D + "ready"] == STATE_PENDING, "the release did not run at all"


def test_a_LONE_non_triggering_action_releases_nothing(db):
    """A `labeled` with no triggering delivery behind it is nothing owed: `labeled`,
    `edited` and `converted_to_draft` run nothing when the installation is allowed, so
    they run nothing when it is admitted later either.

    "LONE" IS THE WHOLE OF WHAT THIS ASSERTS. The label sitting IN FRONT of an `opened`
    is a different fact and the opposite answer — see
    `test_a_LABEL_after_an_opened_does_not_swallow_the_review_it_owes`.

    Positive control beside it, for the test above's reason."""
    _refused(db, _D + "labeled", pr=7, action="labeled")
    _refused(db, _D + "opened", pr=8, action="opened")

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "labeled"] == STATE_NOT_ALLOWED
    assert states[_D + "opened"] == STATE_PENDING, "the release did not run at all"


def test_a_LABEL_after_an_opened_does_not_swallow_the_review_it_owes(db):
    """🔴 ASKING `route_of` ABOUT THE NEWEST ROW ANSWERS THE WRONG QUESTION, AND THE WRONG
    ANSWER WAS SILENCE. "Should this DELIVERY be reviewed" is not "is this PULL REQUEST
    reviewable now": a `labeled` says nothing about reviewability, and reading it as a
    refusal let the newest non-triggering row hide the `opened` behind it forever. The
    customer had already been greeted with "queued and will be reviewed once yours is",
    then paid, then got nothing — the same promise M4 was about, broken from the other
    side. Measured at `freed=0` before this changed.

    SO THE NEWEST **ROUTABLE** CANDIDATE IS THE ONE RELEASED, not the routability of the
    newest candidate. The label does not move the head, so the `opened` still names the
    head that is owed a review.
    """
    _refused(db, _D + "owed-opened", pr=7, action="opened", head="sha-1", minute=0)
    _refused(db, _D + "owed-labeled", pr=7, action="labeled", head="sha-1", minute=5)

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "owed-opened"] == STATE_PENDING, (
        "a label swallowed the review the greeting had already promised")
    assert states[_D + "owed-labeled"] == STATE_NOT_ALLOWED, (
        "the label itself was released, and a label triggers nothing")


def test_a_pull_request_CONVERTED_BACK_TO_DRAFT_releases_nothing(db):
    """🔴 THE OTHER HALF OF THE RULE, AND THE REASON IT IS NOT SIMPLY "NEWEST ROUTABLE".
    Reaching back past a non-triggering row is safe for a `labeled` and RUINOUS for a
    `converted_to_draft`: the newest routable candidate here is `ready_for_review`, and
    releasing it buys a PAID REVIEW OF A DRAFT — the exact defect this whole change
    exists to close, re-entered from the other direction.

    So a candidate is dropped when a LATER delivery for its pull request says the pull
    request is no longer reviewable, and both signals come out of the body GitHub sent:
    `pull_request.draft` is `true`, or the action is `closed`. That is the distinction the
    rule turns on — non-triggering but reviewability-NEUTRAL (`labeled`, `edited`) versus
    non-triggering BECAUSE the pull request became unreviewable.
    """
    _refused(db, _D + "d-opened", pr=7, action="opened", draft=True, minute=0)
    _refused(db, _D + "d-ready", pr=7, action="ready_for_review", minute=5)
    _refused(db, _D + "d-back", pr=7, action="converted_to_draft", draft=True, minute=10)
    _refused(db, _D + "d-control", pr=8, action="opened", minute=0)

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "d-ready"] == STATE_NOT_ALLOWED, (
        "a paid review was queued for a pull request that is a draft again")
    assert states[_D + "d-control"] == STATE_PENDING, "the release did not run at all"


def test_a_pull_request_CLOSED_while_waiting_is_not_released(db):
    """🔴 AND THE CLOSING DELIVERY IS NOT IN THE CANDIDATE SET, WHICH IS WHY `state` ALONE
    CANNOT SEE IT. `pull_request.closed` reaches step 3c BEFORE the allowlist;
    `record_merge` finds no review of ours to stamp, touches zero rows, and the delivery
    settles `no_trigger` — so the newest `not_allowed` row is still the older `opened`,
    and releasing it clones, reviews, charges for and comments on a pull request that was
    merged a week ago.

    Positive control on another pull request, so a release that never ran cannot pass.
    """
    _refused(db, _D + "opened", pr=7, action="opened", minute=0)
    _refused(db, _D + "closed", pr=7, action="closed", state="no_trigger", minute=5)
    _refused(db, _D + "still-open", pr=8, action="opened", minute=0)

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "opened"] == STATE_NOT_ALLOWED
    assert states[_D + "still-open"] == STATE_PENDING, "the release did not run at all"


def test_a_close_that_arrived_in_the_SAME_INSTANT_still_suppresses(db):
    """🔴 THE TIE GOES TO THE CLOSE, AND UNDER `>` IT DID NOT. `received_at` comes from
    two different transactions in production, so equal stamps are rare — but the direction
    the comparison falls in decides between not reviewing something that may be owed and
    cloning, reviewing, CHARGING and commenting on a merged pull request. Only one of
    those two takes the customer's money for nothing.
    """
    _refused(db, _D + "level-opened", pr=7, action="opened", minute=0)
    _refused(db, _D + "level-closed", pr=7, action="closed", state="no_trigger", minute=0)
    _refused(db, _D + "level-other", pr=8, action="opened", minute=0)

    assert records.release_waiting(db, _INST) == 1

    states = _states(db)
    assert states[_D + "level-opened"] == STATE_NOT_ALLOWED
    assert states[_D + "level-other"] == STATE_PENDING, "the release did not run at all"


def test_a_pull_request_CLOSED_and_then_REOPENED_is_released_after_all(db):
    """THE FLOOR under the test above: "there is a `closed` delivery somewhere" is a
    different rule from "the pull request was closed AFTER the row we are about to
    release", and only the second one is true. A branch closed and reopened while the
    account waited is open, and the customer is owed its review."""
    _refused(db, _D + "closed-first", action="closed", state="no_trigger", minute=0)
    _refused(db, _D + "reopened", action="reopened", head="sha-2", minute=5)

    assert records.release_waiting(db, _INST) == 1
    assert _states(db)[_D + "reopened"] == STATE_PENDING


def test_ANOTHER_TENANTS_closed_pull_request_does_not_hold_ours_back(db):
    """The close is matched inside this installation, like every other half of this
    query. Repositories are renamed and re-installed under new ids, so a `full_name` and
    a number name one pull request only once the installation is fixed too."""
    _refused(db, _D + "ours", action="opened", minute=0)
    _refused(db, _D + "theirs-closed", action="closed", state="no_trigger",
             installation=9999, minute=5)

    assert records.release_waiting(db, _INST) == 1
    assert _states(db)[_D + "ours"] == STATE_PENDING


def test_a_delivery_that_MOVED_ON_between_the_read_and_the_write_is_not_re_DRIVEN(db,
                                                                                 monkeypatch):
    """🔴 ASKING `route_of` COST THIS FUNCTION ITS ATOMICITY, AND THIS IS THE PRICE PAID
    BACK. The promotion used to be ONE statement — the CTE selected and the UPDATE wrote —
    so a second caller arriving at the same moment found no `not_allowed` row and released
    nothing. Reading the bodies out to route them opens a window between the read and the
    write, and two callers meet in it for ordinary reasons: an operator clicking Allow
    twice, or an Allow and a Paddle top-up landing together.

    Without the `state` test on the UPDATE, the loser pushes a row that is already
    `claimed` or `done` back to `pending` and the customer's review is CLONED, RUN AND
    CHARGED a second time.

    THE WINDOW IS OPENED FROM INSIDE, by a router that moves the row before answering.
    That is the only way to place a writer between the two statements deterministically on
    one connection, and what it simulates is the committed state the real loser re-reads
    under READ COMMITTED once it wins the row lock.
    """
    _refused(db, _D + "racy")
    router = records._routes_to_a_review

    def _someone_else_gets_there_first(body):
        db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s",
                   (_D + "racy",))
        return router(body)

    monkeypatch.setattr(records, "_routes_to_a_review", _someone_else_gets_there_first)

    assert records.release_waiting(db, _INST) == 0
    assert _states(db)[_D + "racy"] == "done", (
        "a delivery that had already been claimed and reviewed was pushed back to "
        "`pending`: the customer is cloned, reviewed and charged twice")


def test_a_stale_MENTION_is_not_re_fired(db):
    """A `@handle` comment is a request made at a moment. Replaying one from last week
    would answer a question the asker has forgotten, on our bill — and unlike a pull
    request it names no head to be superseded by."""
    _refused(db, _D + "pr", event="pull_request")
    _refused(db, _D + "mention", event="issue_comment", pr=8)

    records.release_waiting(db, _INST)

    states = _states(db)
    assert states[_D + "pr"] == STATE_PENDING
    assert states[_D + "mention"] == STATE_NOT_ALLOWED


def test_releasing_when_nothing_waited_is_zero_and_not_an_error(db):
    """The ordinary case: an installation admitted before it ever sent anything."""
    assert records.release_waiting(db, _INST) == 0


def test_a_released_delivery_carries_the_INSTALLATION_the_fair_claim_reads(db):
    """🔴 WITHOUT THIS COLUMN THE WHOLE FUNCTION IS A NO-OP FOR THE FAIR CLAIM, and the
    customer it exists to admit never gets a single review.

    `queue.installations_with_pending` only names rows whose `installation_id IS NOT NULL`
    — a NULL cannot be locked, so it is not offered — and this UPDATE wrote `pending`
    without it. So an operator moving an installation to `allowed` promoted its waiting
    deliveries into a state every worker walks past forever, while the customer sees
    nothing happen and the surface reports nothing wrong. That is the same shape this
    function was written to close, one column later: the state had a writer and no reader,
    and then so did the column.

    IT IS THE FIRST THING A NEW CUSTOMER TOUCHES. Deliveries arrive while the installation
    is `pending`, get refused, and this is the call that hands them to the fleet.

    ASSERTED THROUGH `installations_with_pending` AND NOT BY READING THE COLUMN, because
    the column is a means: what the customer needs is for a worker to be able to SEE the
    row. A test that read the column would still pass if the query's predicate changed.
    """
    from diffox.service.queue import installations_with_pending

    _refused(db, _D + "waiting")

    assert records.release_waiting(db, _INST) == 1

    assert _INST in installations_with_pending(db), (
        "the released delivery is invisible to the fair claim: `installation_id` is NULL, "
        "so no worker will ever offer this customer a slot")


def test_a_release_does_not_hand_one_tenants_delivery_to_ANOTHERS_id(db):
    """THE FLOOR, and it is not decoration: the test above passes against an UPDATE that
    stamps every released row with the same hard-coded number. The id written has to be
    the id the `waiting` CTE matched on — one fact, from one place.
    """
    from diffox.service.queue import installations_with_pending

    _refused(db, _D + "ours", installation=_INST)
    _refused(db, _D + "theirs", installation=9999, repo="someone/else")

    records.release_waiting(db, _INST)

    named = installations_with_pending(db)
    assert _INST in named, named
    assert 9999 not in named, (
        f"another tenant's delivery was released or stamped with the wrong id: {named}")
