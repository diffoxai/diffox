"""An old delivery keeps what the service still asks of it, and forgets what a person wrote.

🔴 EVERY BODY GITHUB EVER SENT STAYED IN `webhook_deliveries.body`, WHOLE, FOREVER. A pull
request's title and description, every comment typed under a finding, the sender's
profile: kept for as long as the table lived, long after the delivery was decided and
nothing would read it again. The only delete in the package was `sweep_forged`, which
reaches strangers' requests and nothing a customer sent.

WHY NOT A PLAIN DELETE OR A BLANK. The row's primary key is the replay guard, so the row
stays. And a blank is not free either: `records.release_waiting` reads OLD bodies when an
installation is admitted — every signed `pull_request` delivery since the oldest refused
one, whatever its state — to learn whether a waiting pull request was closed or turned
back into a draft. A blanked close reads as unreadable evidence, is ignored by design, and
the admission reviews and bills a pull request that was merged a month ago. So what stays
is exactly the handful of fields those readers ask, and nothing a person wrote.
"""
from __future__ import annotations

import json

from diffox.service import records, states
from diffox.service.states import (STATE_CLAIMED, STATE_DB_TIMEOUT, STATE_DB_UNAVAILABLE, STATE_DONE,
                                   STATE_NO_TRIGGER, STATE_NOT_ALLOWED, STATE_PENDING, STATE_RECEIVED,
                                   STATE_REPLAY)

#: File-unique, for the reason `test_admission_releases_what_waited` gives: some test files
#: commit, and an id shared with one of them is a coupling nobody declared.
_INST = 730017
_D = "forget-bodies-"

_PRIVATE = ("a title somebody typed", "a description somebody typed", "someone-private")


def _payload(*, action="closed", installation=_INST, repo="acme/api", pr=7, draft=False):
    """The shape GitHub sends for a `pull_request` event, at the paths this service reads —
    checked against every `pull_request` example in `@octokit/webhooks-examples` 7.6.1 —
    with the parts a person wrote beside them, which are what must go."""
    return {
        "action": action,
        "number": pr,
        "installation": {"id": installation, "node_id": "MDIz"},
        "repository": {"full_name": repo, "private": True, "owner": {"login": "acme"}},
        "pull_request": {"number": pr, "draft": draft, "title": _PRIVATE[0], "body": _PRIVATE[1],
                         "user": {"login": _PRIVATE[2]},
                         "head": {"sha": "0" * 40, "repo": {"full_name": repo}}},
        "sender": {"login": _PRIVATE[2], "type": "User"},
    }


#: Past the window by a margin, derived from it so a moved window moves the fixture too.
_OLD = records.BODY_KEPT_DAYS + 10


def _row(conn, delivery_id, *, state=STATE_DONE, days_old=_OLD, body=None, action="closed",
         event="pull_request", pr=7, draft=False):
    """One delivery `days_old` days old, by the database's own clock — the one the sweep
    reads, so the fixture and the query cannot disagree about how old a row is."""
    raw = body if body is not None else json.dumps(_payload(action=action, pr=pr, draft=draft)).encode()
    conn.execute(
        "INSERT INTO webhook_deliveries "
        "  (delivery_id, event, action, body, state, signature_ok, received_at) "
        "VALUES (%s, %s, %s, %s, %s, true, now() - make_interval(days => %s))",
        (_D + delivery_id, event, action, raw, state, days_old))


def _stored(conn, delivery_id):
    return conn.execute(
        "SELECT body, body_forgotten_at FROM webhook_deliveries WHERE delivery_id = %s",
        (_D + delivery_id,)).fetchone()


def _answers(payload):
    """Every question `release_waiting` asks of a body, restated here rather than taken
    from it, so the oracle is not the code it checks: whose installation, which pull
    request, and whether it could still be reviewed. `_text_at` only renders an answer the
    way `->>` did; it decides nothing."""
    pull = payload.get("pull_request")
    pull = pull if isinstance(pull, dict) else {}
    return (records._text_at(payload, "installation", "id"),
            records._text_at(payload, "repository", "full_name"),
            records._text_at(payload, "pull_request", "number"),
            "action" in payload, "draft" in pull,
            pull.get("draft") is True, payload.get("action") == "closed")


def test_what_an_old_body_is_still_asked_survives_and_what_a_person_wrote_does_not():
    shapes = [
        _payload(), _payload(action="opened"), _payload(action="converted_to_draft", draft=True),
        # THE SHAPES THAT DECIDE BY ABSENCE: no `action`, no `draft`, a `pull_request` that
        # is not an object. Each answers "undecidable" today and must go on answering it.
        {k: v for k, v in _payload().items() if k != "action"},
        {**_payload(), "pull_request": {"number": 7, "title": _PRIVATE[0]}},
        {**_payload(), "pull_request": "not an object"},
        {**_payload(), "installation": {"node_id": "no id here"}},
        {"action": None, "zen": "an event with nothing this service reads"},
    ]
    for payload in shapes:
        kept = records.forgotten_body(json.dumps(payload).encode())
        assert _answers(records._readable_payload(kept)) == _answers(payload), payload
        for private in _PRIVATE:
            assert private.encode() not in kept, (private, kept)
    # THE FLOOR UNDER THE LOOP: the payload really carried the words that were dropped, so
    # the absence above is the function's doing and not the fixture's — and the oracle
    # answers what a whole close is known to say, so a helper that answered nothing for
    # both sides could not pass it.
    assert _PRIVATE[0].encode() in json.dumps(_payload()).encode()
    assert _answers(_payload()) == (str(_INST), "acme/api", "7", True, True, False, True)


def test_a_body_that_cannot_be_read_is_forgotten_as_one_that_still_cannot():
    """Bytes that are not a JSON object are unreadable evidence today and are ignored by
    design; the blank keeps them exactly that, rather than inventing an object."""
    for unreadable in (b"\xff\xfe", b"[1, 2]", b"", None):
        kept = records.forgotten_body(unreadable)
        assert kept == b"null" and records._readable_payload(kept) is None, unreadable
        # AND STILL JSON: a query that casts bodies to `jsonb` in SQL reads it as nothing.
        assert json.loads(kept) is None


def test_an_old_SETTLED_body_is_forgotten_and_nothing_else_is(db):
    _row(db, "old-done", state=STATE_DONE)
    _row(db, "old-no-trigger", state=STATE_NO_TRIGGER, action="labeled")
    _row(db, "fresh-done", state=STATE_DONE, days_old=records.BODY_KEPT_DAYS - 1)
    # THE STATES A READER CAN STILL ACT ON, OLD AS THEY ARE: a refused delivery is what an
    # admission releases, and the other three are work in flight or not yet decided.
    for state in (STATE_NOT_ALLOWED, STATE_PENDING, STATE_RECEIVED, STATE_CLAIMED):
        _row(db, f"old-{state}", state=state, days_old=400)

    assert records.forget_old_bodies(db) >= 2

    for gone in ("old-done", "old-no-trigger"):
        body, when = _stored(db, gone)
        assert when is not None, gone
        assert _PRIVATE[0].encode() not in bytes(body), gone
        assert records._readable_payload(bytes(body))["installation"]["id"] == _INST, gone
    for kept in ["fresh-done"] + [f"old-{s}" for s in (STATE_NOT_ALLOWED, STATE_PENDING,
                                                      STATE_RECEIVED, STATE_CLAIMED)]:
        body, when = _stored(db, kept)
        assert when is None and _PRIVATE[0].encode() in bytes(body), kept


def test_a_forgotten_row_is_not_rewritten(db):
    """THE MARK IS MOVED TO A DAY NO PASS COULD WRITE, because a pass that re-forgot the row
    inside this test's one transaction would write the same `now()` and the same skeleton,
    and an equality check would pass either way."""
    _row(db, "once", state=STATE_DONE)
    records.forget_old_bodies(db)
    db.execute("UPDATE webhook_deliveries SET body_forgotten_at = '2000-01-01T00:00:00Z' "
               "WHERE delivery_id = %s", (_D + "once",))
    records.forget_old_bodies(db)
    when = _stored(db, "once")[1]
    assert (when.year, when.month, when.day) == (2000, 1, 1), "a second pass rewrote a forgotten row"


def test_the_oldest_go_first_and_a_pass_stops_at_its_limit(db):
    """ORDERED BY AGE AND BOUNDED, so the first pass after a deploy — every row older than
    the window at once — is spread over ticks instead of reading them all into one."""
    for name, days in (("oldest", 3000), ("older", 2999), ("old", 2998)):
        _row(db, name, state=STATE_DONE, days_old=days)

    assert records.forget_old_bodies(db, limit=2) == 2
    assert _stored(db, "oldest")[1] is not None and _stored(db, "older")[1] is not None
    assert _stored(db, "old")[1] is None, "the limit was not a limit"
    # AND THE NEXT PASS MOVES ON rather than meeting the same oldest rows again, which is
    # what a backlog larger than the limit would otherwise do every hour, forever.
    records.forget_old_bodies(db, limit=2)
    assert _stored(db, "old")[1] is not None, "the second pass never reached the rest"


def test_an_ADMISSION_still_sees_a_close_whose_body_was_forgotten(db):
    """🔴 THE READER THAT MAKES A BLANK WRONG. The installation waited a month; its pull
    request was opened, refused at the allowlist, and closed while it waited — the close
    settled `no_trigger` and aged past the window. Admitting the installation must still
    hold that pull request back. The control on another pull request shows the release ran.
    """
    _row(db, "waiting-opened", state=STATE_NOT_ALLOWED, action="opened", pr=7)
    _row(db, "waiting-closed", state=STATE_NO_TRIGGER, action="closed", pr=7, days_old=_OLD - 5)
    _row(db, "control-opened", state=STATE_NOT_ALLOWED, action="opened", pr=8)

    records.forget_old_bodies(db)
    assert _stored(db, "waiting-closed")[1] is not None, "the premise: the close was forgotten"

    assert records.release_waiting(db, _INST) == 1
    states = dict(db.execute("SELECT delivery_id, state FROM webhook_deliveries "
                             "WHERE delivery_id LIKE %s", (_D + "%",)).fetchall())
    assert states[_D + "waiting-opened"] == STATE_NOT_ALLOWED, "a closed pull request was released"
    assert states[_D + "control-opened"] == STATE_PENDING, "the release did not run at all"



def test_a_body_too_large_to_fetch_is_forgotten_as_the_readers_read_it(db):
    """THE READERS FETCH A BODY ONLY UP TO `PARSEABLE_BODY_BYTES`, and a larger one is
    undecidable to them — `release_waiting` counts it and holds nothing on it. The sweep
    reads with the same bound, so what it keeps answers what the whole bytes answered then:
    nothing. Parsing it instead would turn a row the readers ignore into evidence they act
    on, which is a change of decision this sweep has no business making."""
    huge = {**_payload(), "padding": "x" * (records.PARSEABLE_BODY_BYTES + 1)}
    _row(db, "huge", state=STATE_DONE, body=json.dumps(huge).encode())
    records.forget_old_bodies(db)
    body, when = _stored(db, "huge")
    assert when is not None and bytes(body) == b"null"


def test_a_row_that_moves_on_between_the_read_and_the_write_keeps_its_body(db):
    """THE `UPDATE` REPEATS THE `WHERE`, and this is the moment it exists for: the row is read
    as forgettable and something moves it on before the write lands. Entered
    deterministically — a hook runs between the two statements — rather than raced."""
    _row(db, "moved", state=STATE_DONE)

    class _MovedUnderTheRead:
        def __init__(self, conn):
            self.conn, self.moved = conn, False

        def execute(self, sql, params=None):
            result = self.conn.execute(sql, params)
            if not self.moved and sql.startswith("SELECT delivery_id"):
                self.moved = True
                self.conn.execute("UPDATE webhook_deliveries SET state = %s WHERE delivery_id = %s",
                                  (STATE_PENDING, _D + "moved"))
            return result

    hooked = _MovedUnderTheRead(db)
    records.forget_old_bodies(hooked)
    assert hooked.moved, "the premise: the hook ran between the read and the write"
    body, when = _stored(db, "moved")
    assert when is None and _PRIVATE[0].encode() in bytes(body), "a pending row lost its body"


def test_every_stored_state_is_either_forgotten_or_named_as_kept():
    """A NEW STATE HAS TO BE DECIDED. `FORGETTABLE_STATES` is a list so that a state added later
    is kept by default; this is what makes the default a decision rather than an accident:
    every state a row can be stored in sits on exactly one side, and the three that are never
    stored (`states.py` says so beside each) sit on neither."""
    every = {value for name, value in vars(states).items() if name.startswith("STATE_")}
    assert {STATE_DONE, STATE_RECEIVED, STATE_REPLAY} <= every, "a floor: the vocabulary was read"
    stored = every - {STATE_DB_TIMEOUT, STATE_DB_UNAVAILABLE, STATE_REPLAY}
    # `no_key` (step 6 of the own-key program) is kept for `not_allowed`'s reason: a key's save releases it whole.
    kept = {STATE_RECEIVED, STATE_PENDING, STATE_CLAIMED, STATE_NOT_ALLOWED, states.STATE_NO_KEY}
    forgettable = set(records.FORGETTABLE_STATES)
    assert not forgettable & kept
    assert forgettable | kept == stored, (stored - forgettable - kept, (forgettable | kept) - stored)
