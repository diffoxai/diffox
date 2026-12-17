"""The `admit` job: with signup open, a stranger's installation is let in by a worker
that asks GitHub one question — how old is the account of the PERSON who installed —
and never by the front door.

WHY THE PERSON AND NOT THE ACCOUNT. An organisation is created in a click, free, without
limit, and is a fresh `account_id` every time; a GitHub user account costs an e-mail and,
increasingly, a phone number. So the age that means anything is the sender's, and it is
written beside the verdict (`sender_created_at`), which is what spotting a farm reads.

🔴 THE GATE NEVER HOLDS, AND GRANTS NOTHING. Every installation the gate looks at is ADMITTED.
It decided once whether the signup credit came with it; since every account's work runs on
its own Anthropic key (step 6 of the own-key program) no credit is given, and the verdict says
why (`VERDICT_OWN_KEY_ONLY`). What waited is released once the account stores its key.

WHY A FAILED LOOKUP FAILS LIKE WORK. `WorkerError` sends the delivery round the queue's
retry and then to `failed`, both of which the panel shows. A lookup failure written as a
verdict would be a dead gate reading as a strict one — CLAUDE.md's most expensive class.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest

from diffox.service import handler, records, webhook
from diffox.service.github import GitHubError
from diffox.service.settings import Settings
from diffox.service.worker import WorkerError
from tests.service.proto_seed import Uncommitted
from tests.service.test_webhook import _pr

pytestmark = pytest.mark.usefixtures("_database_gate")


def _install(db, installation_id, *, login, account_id, sender_id, sender_login):
    return records.remember_installation(
        db, installation_id, account_login=login, account_id=account_id,
        sender_id=sender_id, sender_login=sender_login)


def _row(db, installation_id):
    row = db.execute("SELECT status, sender_created_at, gate_verdict, gate_at "
                     "FROM installations WHERE installation_id = %s",
                     (installation_id,)).fetchone()
    return dict(zip(("status", "sender_created_at", "gate_verdict", "gate_at"), row))


def _ledger(db, installation_id):
    rows = db.execute("SELECT amount_usd, kind, reference FROM balance_events "
                      "WHERE installation_id = %s ORDER BY seq", (installation_id,)).fetchall()
    return [(float(a), k, r) for a, k, r in rows]


def _waiting(db, delivery_id, *, installation_id):
    """A pull request refused at the door while the installation waited.

    `head.repo` matches `repository` because this is the installation's own branch, not a
    fork — `release_waiting` asks `route_of` about the stored body, and `route_of` reads
    `head.repo.full_name` to tell the two apart."""
    body = json.dumps({"action": "opened", "installation": {"id": installation_id},
                       "repository": {"full_name": "acme/api"},
                       "pull_request": {"number": 1,
                                        "head": {"sha": "abc",
                                                 "repo": {"full_name": "acme/api"}}}}).encode()
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, action, body, state) "
               "VALUES (%s, 'pull_request', 'opened', %s, 'not_allowed')",
               (delivery_id, body))


def _state(db, delivery_id):
    return db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s",
                      (delivery_id,)).fetchone()[0]


def _hold_a_key(db, installation_id: int) -> None:
    """The account's own Anthropic key, as the key card stores one: a seal's shape and its tail (`records.held_back` reads the
    row and opens nothing)."""
    assert records.keep_provider_key(db, installation_id, provider=records.OWN_KEY_PROVIDER, sealed="v1.sealed.gate-test",
                                     tail="Q7xa")


def _github_user(created_days_ago, *, user_id=99):
    created = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=created_days_ago)
    calls: list = []

    def request(method, path, *, token, body=None, **kw):
        calls.append((method, path, token))
        return 200, {"login": "alice", "id": user_id,
                     "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ")}
    request.calls = calls
    return request


def test_an_old_first_time_installer_is_admitted_with_no_credit_and_the_age_written(db, capsys):
    """THE PERSON THE SIGNUP CREDIT WAS FOR — named, confirmed, years on GitHub, first time — is admitted with no credit
    (step 6 of the own-key program: every account's work runs on its own key, so the gate's grant and its age and budget rungs
    left `_admit`), and the lookup still writes the age, which is what spotting a farm reads."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    request = _github_user(created_days_ago=400)
    handler._admit(db, 100, token="tok", request=request)
    row = _row(db, 100)
    assert row["status"] == "allowed" and row["gate_verdict"] == records.VERDICT_OWN_KEY_ONLY, row
    assert row["sender_created_at"] is not None and len(request.calls) == 1, "the control: the lookup ran and was written"
    assert _ledger(db, 100) == [], "an admission puts nothing on the ledger: no credit, and no meter (cleanup 8b)"
    assert "no signup credit" in capsys.readouterr().err


def test_a_row_with_no_sender_is_admitted_without_credit_and_GitHub_is_not_asked(db):
    """There is nobody to key a grant on, and no question worth a call — but a customer
    who pays is a customer whoever clicked Install."""
    _install(db, 100, login="acme", account_id=1, sender_id=None, sender_login=None)
    request = _github_user(created_days_ago=400)
    handler._admit(db, 100, token="tok", request=request)
    assert request.calls == []
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"]) == ("allowed", "admitted_no_credit:no_sender")
    assert _ledger(db, 100) == []


def test_a_login_that_is_not_a_login_is_never_put_in_a_path(db):
    """`/users/{login}` is built from a payload field; a value carrying `/` or `?` would
    name another resource. `app.py` refuses the same shape for the App's own slug."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="../app")
    request = _github_user(created_days_ago=400)
    handler._admit(db, 100, token="tok", request=request)
    assert request.calls == []
    row = _row(db, 100)
    # THE WHOLE ENDING AND NOT THE VERDICT ALONE (the reviewer): a row left waiting, or one
    # handed the credit, would have passed a test that read the verdict by itself.
    assert (row["status"], row["gate_verdict"]) == ("allowed", records.VERDICT_NO_SENDER)
    assert _ledger(db, 100) == []


def test_a_login_now_answering_with_another_id_gets_no_credit(db):
    """GitHub frees a login when an account is deleted; the id is the person. We cannot
    say whose grant this would be, so there is none — and they may still pay."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    handler._admit(db, 100, token="tok", request=_github_user(created_days_ago=400, user_id=5))
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"]) == ("allowed", "admitted_no_credit:id_mismatch")
    assert row["sender_created_at"] is not None, "the age behind the decision is kept"
    assert _ledger(db, 100) == []


def test_a_failed_lookup_fails_like_work_and_writes_no_verdict(db):
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")

    def down(method, path, *, token, body=None, **kw):
        raise GitHubError("503 from GitHub")

    with pytest.raises(GitHubError):
        handler._admit(db, 100, token="tok", request=down)
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"], row["gate_at"]) == ("pending", None, None)


def test_an_answer_without_a_creation_date_is_a_worker_error(db):
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")

    def odd(method, path, *, token, body=None, **kw):
        return 200, {"login": "alice", "id": 99}

    with pytest.raises(WorkerError):
        handler._admit(db, 100, token="tok", request=odd)
    assert _row(db, 100)["gate_verdict"] is None


def test_an_answer_without_an_id_is_a_worker_error_and_not_a_mismatch(db):
    """A missing id is a lookup that did not answer, not a person who changed —
    it fails like work (retried, then `failed`) rather than being written as a hold."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    created = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def no_id(method, path, *, token, body=None, **kw):
        return 200, {"login": "alice", "created_at": created}

    with pytest.raises(WorkerError, match="no id"):
        handler._admit(db, 100, token="tok", request=no_id)
    assert _row(db, 100)["gate_verdict"] is None


def test_a_row_BLOCKED_between_the_two_reads_is_not_admitted(db, monkeypatch):
    """🔴 THE `no_sender` PATH WROTE WITHOUT THE LOCKED READ. It returns before the GitHub
    call, so it never reached the guard that path has — harmless while it only wrote a
    verdict, a check-then-act race the moment it began writing `status`: the operator's
    Block would be turned back into `allowed` and the held deliveries released. The guard
    now lives in the one writer, so every ending has it by construction."""
    _install(db, 100, login="acme", account_id=1, sender_id=None, sender_login=None)
    real, seen = records.admission_state, []

    def blocks_after_the_first_read(conn, iid, *, lock=False):
        answer = real(conn, iid, lock=lock)
        if not seen:  # between the unlocked read and the write, as a second session would
            seen.append(lock)
            conn.execute("UPDATE installations SET status = 'blocked' "
                         "WHERE installation_id = %s", (iid,))
        return answer

    monkeypatch.setattr(records, "admission_state", blocks_after_the_first_read)
    handler._admit(db, 100, token="tok", request=_github_user(created_days_ago=400))
    row = _row(db, 100)
    assert row["status"] == "blocked", "the gate undid the operator's Block"
    assert (row["gate_verdict"], row["gate_at"]) == (None, None)
    assert _ledger(db, 100) == [], "and it started a meter on a blocked account"


def test_every_verdict_the_gate_writes_has_words_for_the_operator(db, monkeypatch):
    """The verdicts are written in `handler` and read in `panel`, two hand-kept lists with
    nothing binding them — rename one and production falls back to showing the operator a
    raw code while both files' tests stay green (the reviewer). `records` owns the
    vocabulary; this is what keeps all three ends on it. THE GATE WRITES THREE OF THEM SINCE IT
    GRANTS NO CREDIT (step 6 of the own-key program); the rest stay in the vocabulary for the
    rows that carry them, and the panel has words for every one.

    🔴 AND IT RUNS THE GATE, which the first version did not: it compared two module-level
    sets and never called `_admit`, so a path writing a literal outside the vocabulary
    passed — a test whose name promised the gate's OUTPUT while its body read two lists
    (the reviewer, and `CLAUDE.md`'s assert-what-you-name rule). Every ending is driven
    here, so the set it collects is what the gate actually wrote.

    🔴 AND IT RUNS THE GATE, which the first version did not: it compared two module-level
    sets and never called `_admit`, so a path writing a literal outside the vocabulary
    passed (the reviewer, and `CLAUDE.md`'s assert-what-you-name rule). Every ending is driven
    here, so the set it collects is what the gate actually wrote."""
    from diffox.service import panel

    written = set()
    for iid, (sender, login, user_id) in enumerate([
        (None, None, 55),            # nobody to look up
        (55, "carol", 5),            # the login answers for another account
        (99, "alice", 99),           # named and confirmed
    ], start=700):
        _install(db, iid, login=f"org-{iid}", account_id=iid, sender_id=sender, sender_login=login)
        handler._admit(db, iid, token="tok", request=_github_user(created_days_ago=400, user_id=user_id))
        written.add(_row(db, iid)["gate_verdict"])

    assert written == {records.VERDICT_NO_SENDER, records.VERDICT_ID_MISMATCH, records.VERDICT_OWN_KEY_ONLY}, written
    assert written <= set(records.GATE_VERDICTS), "the gate writes what the vocabulary holds"
    assert set(panel._VERDICT_WORDS) == set(records.GATE_VERDICTS)


def test_a_body_that_is_not_an_object_fails_like_work_and_never_crashes(db):
    """A POSITIVE CONTROL FOR A CLAIM THAT DID NOT HOLD. The reviewer read the `id` check
    as reaching `user.get` on a non-dict and raising `AttributeError`; it cannot, because
    the `created_at` line above it guards `isinstance(user, dict)` and a non-dict makes
    `created` None, which raises first. The shape is refused ONCE at the top now, so the
    two lines no longer disagree about it — and this is what proves the refusal."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")

    for body in ([], None, "alice"):
        with pytest.raises(WorkerError, match="answered with no profile"):
            handler._admit(db, 100, token="tok",
                           request=lambda method, path, *, token, b=body, **kw: (200, b))
    assert _row(db, 100)["gate_verdict"] is None


def test_a_row_that_vanishes_between_the_two_reads_is_a_worker_error(db):
    """`admission_state` documents `None` as an error its caller must raise on, and the
    first read does. The second, locked one subscripted it — the reviewer's finding — so
    the same absence reached the queue as `TypeError` from one call site and `WorkerError`
    from the other."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    inner = _github_user(created_days_ago=400)

    def request(method, path, *, token, body=None, **kw):
        db.execute("DELETE FROM installations WHERE installation_id = 100")
        return inner(method, path, token=token, body=body, **kw)

    with pytest.raises(WorkerError, match="no row"):
        handler._admit(db, 100, token="tok", request=request)


#: What one concurrent writer changes about the installer, and each column ALONE —
#: because a test that moves both at once passes against a guard that reads only one of
#: them (the reviewer). NOTHING ELSE CATCHES EITHER ONE: `_github_user` answers for id 99
#: and the mismatch check below compares that against the PRE-CALL `sender_id`, also 99,
#: so a row shifted to `(5, 'alice')` or to `(99, 'bob')` would be ADMITTED if this guard
#: read only the other column. An earlier version of this comment had it backwards and
#: said the id-only shift was caught further down; the reviewer read the code instead.
_MOVED = {
    "both": "sender_id = 5, sender_login = 'bob'",
    "only the id": "sender_id = 5",
    "only the login": "sender_login = 'bob'",
}


@pytest.mark.parametrize("what", list(_MOVED))
def test_an_installer_who_changes_UNDER_the_call_decides_nothing(db, what):
    """The profile in hand describes the person the row named when the call went out. If
    the locked row now names somebody else, that profile answers a question nobody is
    asking any more — so nothing is written, least of all the wrong person's age beside
    the new installer (the reviewer, from three directions). It fails like work, and the
    retry asks about whoever the row names then."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    inner = _github_user(created_days_ago=400)

    def request(method, path, *, token, body=None, **kw):
        db.execute(f"UPDATE installations SET {_MOVED[what]} "  # noqa: S608
                   "WHERE installation_id = 100")
        return inner(method, path, token=token, body=body, **kw)

    with pytest.raises(WorkerError, match="installer changed"):
        handler._admit(db, 100, token="tok", request=request)
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"], row["sender_created_at"]) == ("pending", None, None)


@pytest.mark.parametrize("decided", ["blocked", "allowed"])
def test_an_installation_already_decided_is_left_alone(db, capsys, decided):
    """The operator blocked it, or admitted it by hand, before the worker got there —
    a redelivered `admit` must not reopen either."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    db.execute("UPDATE installations SET status = %s WHERE installation_id = 100", (decided,))
    request = _github_user(created_days_ago=400)
    handler._admit(db, 100, token="tok", request=request)
    assert request.calls == []
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"]) == (decided, None)
    assert _ledger(db, 100) == []
    assert "already" in capsys.readouterr().err


def test_a_decision_made_WHILE_GitHub_was_answering_is_not_overwritten(db, capsys):
    """🔴 THE REVIEWER'S RACE. The gate read `pending`, asked GitHub, and `approve`'s
    UPDATE then wrote `allowed` over whatever the operator had done in the meantime — a
    `blocked` row admitted under an `admitted` verdict. The row is re-read, locked,
    after the call and before any write."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    inner = _github_user(created_days_ago=400)

    def request(method, path, *, token, body=None, **kw):
        db.execute("UPDATE installations SET status = 'blocked' WHERE installation_id = 100")
        return inner(method, path, token=token, body=body, **kw)

    handler._admit(db, 100, token="tok", request=request)
    row = _row(db, 100)
    assert (row["status"], row["gate_verdict"]) == ("blocked", None)
    assert _ledger(db, 100) == []
    assert "became blocked" in capsys.readouterr().err


def test_an_admission_of_an_account_with_no_key_leaves_what_waited_waiting(db, capsys):
    """A delivery released onto an account that stores no key would only be held again for the key: what waited stays
    waiting, and the key's save releases it (`records.release_onto_own_key`), as `panel._approve` and `paddle` do."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    _waiting(db, "d-young", installation_id=100)
    handler._admit(db, 100, token="tok", request=_github_user(created_days_ago=3))
    assert _row(db, 100)["status"] == "allowed"
    assert _state(db, "d-young") == "not_allowed", "the pull request was released onto an account with no key"
    assert "stays waiting" in capsys.readouterr().err


def test_admission_releases_what_waited_at_the_door(db):
    """A pull request that arrived before the verdict was refused `not_allowed`; the
    admitted installation is owed that review, the way the panel's Allow owes it — once
    it stores the key to review it with."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    _hold_a_key(db, 100)
    _waiting(db, "d-waited", installation_id=100)
    # THE POSITIVE CONTROL: somebody else's refused delivery stays refused, or a release
    # that frees every installation's deliveries would pass this test (the reviewer).
    _install(db, 200, login="globex", account_id=2, sender_id=55, sender_login="bob")
    _waiting(db, "d-other", installation_id=200)
    handler._admit(db, 100, token="tok", request=_github_user(created_days_ago=400))
    assert _state(db, "d-waited") == "pending"
    assert _state(db, "d-other") == "not_allowed"


#: The front door as the cast's seed runs it (signup closed): a pull request from a waiting installation is refused.
_DOOR = Settings(database_url="postgresql://unused/unused", webhook_secret="gate-left", app_id="1", open_signup=False)
#: The first installation of the test below, from a block grepped unused across `tests/`; each next one is three on, its
#: account one past it and its person two.
_LEFT_FROM = 9_511_201


def _pr_guid(installation_id):
    return f"gate-left-pr-{installation_id}"


def _waiting_install(db):
    """A pending installation with one pull request refused at the door: recorded the file's way (`_install`, which is
    `remember_installation`), with a person and an account of its own, and its pull request through the front door
    (`webhook.handle`, `test_webhook`'s payload), its commits withheld so it writes into the test's own transaction
    (`proto_seed.Uncommitted`), which the fixture rolls back."""
    iid = db.execute("SELECT coalesce(max(installation_id) + 3, %s) FROM installations "
                     "WHERE installation_id BETWEEN %s AND %s", (_LEFT_FROM, _LEFT_FROM, _LEFT_FROM + 98)).fetchone()[0]
    _install(db, iid, login=f"waits-{iid}", account_id=iid + 1, sender_id=iid + 2, sender_login=f"person-{iid}")
    body = json.dumps(_pr(iid, repo=f"waits/r{iid}", sender_id=iid + 2)).encode("utf-8")
    signature = "sha256=" + hmac.new(b"gate-left", body, hashlib.sha256).hexdigest()
    decision = webhook.handle(Uncommitted(db), _DOOR, delivery_id=_pr_guid(iid), event="pull_request",
                              signature=signature, body=body, our_bot_id=1, our_mention="@gate")
    assert decision.state == webhook.STATE_NOT_ALLOWED, decision
    return iid


def _gate_verdict(db, installation_id):
    return _row(db, installation_id)["gate_verdict"]


def _states(db, installation_id):
    """The states of the installation's own pull request delivery."""
    return {r[0] for r in db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s",
                                     (_pr_guid(installation_id),))}


def test_an_installation_that_left_before_its_admit_job_is_neither_admitted_nor_released(db, capsys):
    """🔴 THE GATE READ ITS OWN ANSWER AND NOT `approve`'S. `_admitted` checked only `status == 'pending'` under its lock,
    and an installation uninstalled while its admit job waited is still `pending` — so the gate recorded a verdict, said
    "admitted by the gate" and released the waiting pull request (`release_waiting` asks no status) for an installation
    `approve` had refused (premium panels S4, defect 1: `approve` admits only a row that waits and is installed)."""
    left, stays = _waiting_install(db), _waiting_install(db)
    _hold_a_key(db, stays)
    records.forget_installation(db, left)                                    # uninstalled while its admit job waited
    for iid in (left, stays):
        handler._admitted(db, iid, records.VERDICT_OWN_KEY_ONLY)
    assert _gate_verdict(db, left) is None and _states(db, left) == {"not_allowed"} and _ledger(db, left) == []
    assert "left before the gate admitted it" in capsys.readouterr().err
    assert _gate_verdict(db, stays) is not None and "not_allowed" not in _states(db, stays)       # control: one admitted


def test_review_delivery_routes_an_admit_row_to_the_gate_with_the_installations_token(db, monkeypatch):
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    seen: list = []
    verdict = object()

    def _fake_admit(conn, installation_id, *, token, request=None):
        seen.append((installation_id, token))
        return verdict

    monkeypatch.setattr(handler, "_admit", _fake_admit)
    tokens = SimpleNamespace(get=lambda iid: SimpleNamespace(token=f"tok-{iid}"))
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": SimpleNamespace(), "key": "k", "tokens": tokens})
    body = json.dumps({"action": "created", "installation": {"id": 100, "account": {"login": "acme"}},
                       "sender": {"id": 99, "login": "alice"}}).encode()
    delivery = SimpleNamespace(delivery_id="d-admit", event="installation", body=body, kind="admit")
    assert handler.review_delivery(db, delivery) is verdict, "the job's own answer comes back"
    assert seen == [(100, "tok-100")]


def test_an_admit_row_naming_no_installation_is_a_worker_error(db, monkeypatch):
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": None, "key": "k", "tokens": None})
    delivery = SimpleNamespace(delivery_id="d-admit", event="installation",
                               body=b'{"action": "created"}', kind="admit")
    with pytest.raises(WorkerError, match="admission"):
        handler.review_delivery(db, delivery)
