"""One round of a pull request at a time, and of the pushes waiting behind it only the newest.

🔴 MEASURED ON ONE PULL REQUEST, 2026-10-13. Three pushes in six minutes were claimed
at 20:37:18, 20:38:20 and 20:42:26 by three workers. The first round was still posting when
the second started, so the second read "the last head that published" before the first had
committed its mark, found none, and reviewed the whole pull request again — paid again, and
posting on files its own push had not touched. With `slots=0` nothing kept two rounds of one
pull request apart: the row lock excludes a row, and two pushes are two rows.

The rule: the round that is running is waited for, and then only the newest
push is reviewed. Two halves, pinned apart and then together through the real queue:

  * `queue.claim_next` holds the pull request's lock with the claim and passes over a
    delivery whose pull request is held — under every `slots`, released by a commit and by a
    death alike, and the same key the summary hold takes;
  * `handler._superseded` ends a waiting push a newer waiting push stands in for — when
    GitHub agrees the head moved — before anything is cloned or charged, and never a command.

Real Postgres throughout, on separate connections: a lock is only a lock between backends.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import subprocess

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.comment.i18n import for_tenant, t  # noqa: E402
from diffox.service import records, webhook  # noqa: E402
from diffox.service import worker as worker_module  # noqa: E402
from diffox.service.handler import HeadMovedDuringReview  # noqa: E402
from diffox.service.queue import Outcome, claim_next_fairly, release  # noqa: E402
from diffox.service.records import _ReviewKey, review_id_for_delivery  # noqa: E402
from diffox.service.worker import WorkerError, run_once  # noqa: E402
from tests.service.test_handler import (  # noqa: E402,F401 - `seeded` is a fixture, found by name
    _Settings, _USAGE, _body, _completed, _review, _runner, hold_a_key, seeded,
)
from tests.service.test_queue import (  # noqa: E402,F401 - `worker`, `front_door` are fixtures
    SECRET, _ago, _row, _settings, front_door, worker,
)
from tests.service.test_worker import loop_connect  # noqa: E402,F401 - a fixture, found by name

#: The heads a pull request moves through, 40 hex characters because that is what GitHub
#: sends and what the touch step's git commands are asked about.
H0, H1, H2, H3 = ("0" * 39 + "a", "1" * 39 + "b", "2" * 39 + "c", "3" * 39 + "d")


def _payload(*, head: str, pr: int = 12, action: str = "synchronize",
             installation: int = 7) -> bytes:
    """A `pull_request` delivery in the fields `route_of` and `identity.target_of` read — the
    shape `test_queue.py`'s front-door test signs and `webhook.handle` queues."""
    return json.dumps({
        "action": action, "installation": {"id": installation},
        "repository": {"full_name": "acme/widgets"},
        "pull_request": {"number": pr, "draft": False,
                         "head": {"sha": head, "repo": {"full_name": "acme/widgets"}},
                         "base": {"ref": "main"}},
    }).encode()


def _queue(admin, delivery_id: str, *, body: bytes, ago: float, kind: str = "review",
           event: str = "pull_request", installation: int = 7) -> None:
    """A row as `webhook._queue` leaves it: `pending`, its kind and installation written in the
    same statement, the signature checked.
    `test_three_pushes_waiting_on_one_pull_request_review_ONLY_THE_NEWEST` queues through
    `webhook.handle` itself, which is what holds this shape to the real writer."""
    admin.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, signature_ok, "
        "state, installation_id, received_at) VALUES (%s, %s, %s, %s, %s, true, 'pending', %s, %s)",
        (delivery_id, event, json.loads(body).get("action"), kind, body, installation, _ago(ago)))


def _advisory_held(conn) -> int:
    """Advisory locks held by THIS connection's own backend — never the whole of `pg_locks`."""
    return conn.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                        "AND pid = pg_backend_pid()").fetchone()[0]


# --- the waiting half: `queue.claim_next` ---------------------------------------------


@pytest.mark.parametrize("slots", [0, 1, 2])
def test_a_SECOND_delivery_of_one_pull_request_waits_for_the_first_and_is_claimed_once_it_commits(
        slots, admin, worker):  # noqa: F811
    """The incident's own shape: round 1 is in flight, round 2 arrives. It is not claimed —
    and the worker that looked holds nothing and has marked nothing — and the next worker
    takes it after round 1 commits.

    ALL THREE `slots`, AND ONLY TWO OF THEM PROVE THE PULL REQUEST'S LOCK. With one slot the
    installation's fairness lock already refuses a second delivery; that case is here to show
    the walk composes with its savepoint. With none — production's — and with two, nothing
    else stands between the rounds.

    A THIRD CONNECTION TAKES IT AFTER THE COMMIT, so a passed-over claim that was kept rather
    than rolled back cannot hide: its row lock would make that claim skip the row, and its
    handout would read as attempt 2."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=200)
    holder, idle, later = worker(), worker(), worker()

    first = claim_next_fairly(holder, worker="w1", slots=slots)
    assert first is not None and first.delivery_id == "d-1"
    assert claim_next_fairly(idle, worker="w2", slots=slots) is None, (
        "two rounds of one pull request were in flight at once")
    assert _advisory_held(idle) == 0, "the worker that was turned away holds a lock"
    assert _row(admin, "d-2")["attempts"] == 0 and _row(admin, "d-2")["claimed_by"] is None
    idle.rollback()                    # `run_once`'s `with connect(...)` block, ending

    release(holder, "d-1", Outcome.done())

    second = claim_next_fairly(later, worker="w3", slots=slots)
    assert second is not None and second.delivery_id == "d-2", (
        "the waiting round was not claimable once the first had committed")
    assert second.attempts == 1, "the passed-over handout was kept and counted"


@pytest.mark.parametrize("slots", [0, 2])
def test_a_delivery_of_ANOTHER_pull_request_is_claimed_meanwhile(slots, admin, worker, capsys):  # noqa: F811
    """THE POSITIVE CONTROL, and without it the test above passes against a claim that refuses
    every second delivery of an installation — `slots=1` by another name. One slot is not
    here because refusing that is its promise."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=200)
    _queue(admin, "d-13", body=_payload(head=H3, pr=13), ago=100)
    holder, other = worker(), worker()

    assert claim_next_fairly(holder, worker="w1", slots=slots).delivery_id == "d-1"
    got = claim_next_fairly(other, worker="w2", slots=slots)

    assert got is not None and got.delivery_id == "d-13", (
        "a pull request with nothing in flight waited behind another one")
    # THE ROUND IT PASSED OVER IS UNTOUCHED ONCE THIS CLAIM COMMITS: a passed-over handout kept
    # in the same transaction would be committed with it, `claimed` and claimable by nobody.
    release(other, "d-13", Outcome.done())
    assert {k: _row(admin, "d-2")[k] for k in ("state", "attempts", "claimed_by")} == {
        "state": "pending", "attempts": 0, "claimed_by": None}
    err = capsys.readouterr().err
    assert "delivery d-2 (review) waits — acme/widgets#12 of installation 7" in err
    assert "d-13" not in err, "the delivery that was claimed is said to wait"


def test_a_wait_is_journalled_ONCE_per_worker_however_often_it_polls(admin, worker, capsys):  # noqa: F811
    """An idle worker polls every two seconds for as long as the round it waits behind runs,
    so a line per poll would count polls. The loop keeps the set (`run_forever`); a reader
    counts waits as the distinct delivery ids on these lines."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=200)
    holder, idle = worker(), worker()
    assert claim_next_fairly(holder, worker="w1", slots=0) is not None
    waited: set = set()

    for _ in range(3):
        assert claim_next_fairly(idle, worker="w2", slots=0, waited=waited) is None
        idle.rollback()

    lines = [line for line in capsys.readouterr().err.splitlines() if " waits — " in line]
    assert lines == [lines[0]] and "delivery d-2 " in lines[0], lines
    assert waited == {"d-2"}


def test_RUN_FOREVER_keeps_ONE_memory_of_the_waits_across_its_passes(monkeypatch):
    """The join the line count above depends on: a set made per pass would say every wait
    again on every poll."""
    kept = []
    passes = {"n": 0}

    def _once(settings, *, worker, handler, connect, slots, waited):  # noqa: F811
        kept.append(waited)
        return None

    def _stop():
        passes["n"] += 1
        return passes["n"] > 3

    monkeypatch.setattr(worker_module, "run_once", _once)
    worker_module.run_forever(object(), worker="w", handler=lambda c, d: None,
                              should_stop=_stop, poll_seconds=0, sleep=lambda _s: None)
    assert len(kept) == 3 and all(w is kept[0] for w in kept) and isinstance(kept[0], set)


def test_a_worker_that_DIES_lets_go_of_the_pull_request(admin, worker):  # noqa: F811
    """THE CONNECTION IS CLOSED RATHER THAN ROLLED BACK: a crash is not a worker choosing to
    let go. The round comes back to `pending` and the next worker takes it — which it can
    only do holding the pull request — and then holds it in turn."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=200)
    dying = worker()
    assert claim_next_fairly(dying, worker="w-doomed", slots=0).delivery_id == "d-1"

    dying.close()

    survivor, third = worker(), worker()
    back = claim_next_fairly(survivor, worker="w2", slots=0)
    assert back is not None and back.delivery_id == "d-1", "a dead worker kept the pull request"
    assert claim_next_fairly(third, worker="w3", slots=0) is None, (
        "the survivor took the round without the pull request's lock")


def test_the_pull_request_lock_ENDS_WITH_THE_TRANSACTION_and_not_the_connection(admin, worker):  # noqa: F811
    """`release` ends a round by COMMITTING and the worker's connection outlives it in a test
    as it may in a pool. A session-scoped lock passes the crash test above unchanged — closing
    a connection ends both scopes — and would hold the pull request after its round ended."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=200)
    holder, other = worker(), worker()
    assert claim_next_fairly(holder, worker="w1", slots=0).delivery_id == "d-1"
    assert _advisory_held(holder) == 1, "FLOOR: the holder holds the pull request"

    release(holder, "d-1", Outcome.done())

    assert _advisory_held(holder) == 0, "the lock outlived the round's transaction"
    got = claim_next_fairly(other, worker="w2", slots=0)
    assert got is not None and got.delivery_id == "d-2"


def test_the_claims_lock_IS_the_hold_the_summary_takes(admin, worker, monkeypatch):  # noqa: F811
    """ONE KEY, OR TWO LOCKS NOTHING ORDERS. `records.hold_pull_request` guards the summary
    comment, and on the claim's own transaction it must be this lock taken again — granted at
    once — while on any other connection it waits for the round. The control is another pull
    request, which waits for nothing."""
    monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 300)
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    holder, other = worker(), worker()
    assert claim_next_fairly(holder, worker="w1", slots=0).delivery_id == "d-1"

    # ASKED OF THE OTHER CONNECTION FIRST: once the holder has taken the hold itself, the hold
    # alone would refuse the other one, and the claim's key would be proved by nothing.
    with pytest.raises(psycopg.errors.LockNotAvailable):
        records.hold_pull_request(other, installation_id=7, repo="acme/widgets", pr=12)
    other.rollback()
    records.hold_pull_request(other, installation_id=7, repo="acme/widgets", pr=13)
    records.hold_pull_request(holder, installation_id=7, repo="acme/widgets", pr=12)


# --- the newest-push half: `handler._superseded`, through the real queue ------------------


def _github_names(current: str):
    """`pulls.moved` against a pull request whose head is `current`: `None` for that head and
    `current` for any other — GitHub answering per head, as `_review`'s callable form takes."""
    return lambda target, **_kw: None if target.head_sha == current else current


def _statuses():
    seen = []

    def _status(target, **kw):
        seen.append((target.head_sha, kw["state"], kw["description"]))
    return seen, _status


def _loop(monkeypatch, tmp_path, *, current, prepared, statuses):
    """The worker's handler, with `review`'s GitHub seams silenced the way `_review` silences
    them — `review_delivery` would hand it the real ones. Records which head was prepared
    against which base, which is where every question about what was reviewed ends."""
    engine = _runner(tmp_path, usage=_USAGE)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["diffox", "prepare"]:
            prepared.append((argv[argv.index("--head") + 1], argv[argv.index("--base") + 1]))
        return engine(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    def _worker(conn, delivery):
        work = tmp_path / delivery.delivery_id
        work.mkdir()
        try:
            return _review(conn, work, monkeypatch=monkeypatch, kind=delivery.kind,
                           event=delivery.event, delivery_id=delivery.delivery_id,
                           body=delivery.body, action=delivery.action,
                           moved_to=_github_names(current), status=statuses,
                           run_override=_run)
        except HeadMovedDuringReview:
            return None
    return _worker


def _funnel(admin, head):
    return admin.execute(
        "SELECT funnel, completed FROM reviews WHERE review_id = %s",
        (review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                           head_sha=head)),)).fetchone()


@pytest.mark.parametrize("slots", [0, 1])
def test_three_pushes_waiting_on_one_pull_request_review_ONLY_THE_NEWEST(
        slots, seeded, admin, front_door, loop_connect, tmp_path, monkeypatch, capsys):  # noqa: F811
    """Round 1 (H0) has published; three pushes then wait. The two older ones end before the
    clone — `moved`, `d.moved_free_own_key` on their commits, no engine run — and the newest is
    reviewed FROM H0, so its range runs through the two commits nobody read on their own.

    QUEUED BY THE REAL FRONT DOOR, signed, so the rows are what production writes rather than
    what this file believes it writes — and the `reviews` rows the endings settle are the ones
    `webhook.handle` filed."""
    _completed(admin, head=H0, published=True)
    admin.execute("INSERT INTO installations (installation_id, account_login, status) "
                  "VALUES (7, 'acct-7', 'allowed')")
    hold_a_key(admin, 7)
    try:
        for name, head in (("d-1", H1), ("d-2", H2), ("d-3", H3)):
            body = _payload(head=head)
            signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
            decision = webhook.handle(front_door, _settings(), delivery_id=name,
                                      event="pull_request", signature=signature, body=body,
                                      our_bot_id=None)
            assert decision.state == webhook.STATE_PENDING, decision
        prepared: list = []
        seen, status = _statuses()
        handler = _loop(monkeypatch, tmp_path, current=H3, prepared=prepared, statuses=status)

        for _ in range(3):
            assert run_once(object(), worker="w", handler=handler, connect=loop_connect,
                            slots=slots) == "done"
        assert run_once(object(), worker="w", handler=handler, connect=loop_connect,
                        slots=slots) is None

        assert prepared == [(H3, H0)], "only the newest push is reviewed, from the last published head"
        moved_free = t("d.moved_free_own_key", for_tenant(_Settings().default_lang))
        for head in (H1, H2):
            funnel, completed = _funnel(admin, head)
            assert (funnel.get("settled"), funnel.get("overtaken_by"), completed) == (
                "moved", H3, False), (head, funnel)
            assert [s for s in seen if s[0] == head] == [(head, "success", moved_free)], (
                "a superseded commit carries anything but the one closed status")
        assert _funnel(admin, H3)[1] is True
        assert admin.execute(
            "SELECT count(*) FROM engine_runs WHERE installation_id = 7").fetchone()[0] == 1
        err = capsys.readouterr().err
        assert err.count(" is superseded — ") == 2
        assert "delivery d-1 ends before the clone: delivery d-3" in err
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_a_COMMAND_older_than_a_waiting_push_is_reviewed_and_never_superseded(
        seeded, admin, loop_connect, tmp_path, monkeypatch, capsys):  # noqa: F811
    """`@diffoxai review` typed under a finding while H1 was the head, and H2 pushed after it.
    The command waits its turn and is then REVIEWED — a person asked, and rule 2 is about
    pushes. What it then meets is the existing ending for a head that moved while it ran
    (`HeadMovedDuringReview`); what this pins is that the newer push never decided it. The
    push before it is the control: same pull request, same waiting push, superseded."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "m-1", body=_body("pull_request_review_comment", sha=H1), ago=200,
           kind="mention", event="pull_request_review_comment")
    _queue(admin, "d-2", body=_payload(head=H2), ago=100)
    for head in (H1, H2):
        admin.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES (%s, 7, 'acme/widgets', 12, %s, '{\"queued\": true}') ON CONFLICT DO NOTHING",
            (review_id_for_delivery(_ReviewKey(7, "acme/widgets", 12, head)), head))
    prepared: list = []
    seen, status = _statuses()
    handler = _loop(monkeypatch, tmp_path, current=H2, prepared=prepared, statuses=status)

    for _ in range(3):
        assert run_once(object(), worker="w", handler=handler, connect=loop_connect,
                        slots=0) == "done"

    assert prepared[0][0] == H1, "the command was superseded by the push that came after it"
    assert [head for head, _base in prepared] == [H1, H2]
    err = capsys.readouterr().err
    assert "delivery d-1 ends before the clone" in err
    assert "delivery m-1 ends" not in err


def test_a_newer_arrival_GitHub_does_not_name_supersedes_nothing(
        seeded, admin, tmp_path, monkeypatch, capsys):  # noqa: F811
    """ARRIVAL IS NOT BRANCH ORDER — the lesson `records.record_abandoned` keeps from the
    prevention reverted on 2026-09-10. An old push redelivered (by hand, or by `reconcile`)
    arrives after the push that replaced it. The head GitHub still names is reviewed, and the
    line says why; the control is the same pair with GitHub naming the other head."""
    _queue(admin, "d-now", body=_payload(head=H2), ago=300)
    _queue(admin, "d-redelivered", body=_payload(head=H1), ago=100)
    prepared: list = []
    engine = _runner(tmp_path, usage=_USAGE)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["diffox", "prepare"]:
            prepared.append(argv[argv.index("--head") + 1])
        return engine(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, delivery_id="d-now",
            body=_payload(head=H2), moved_to=_github_names(H2), run_override=_run)
    assert prepared == [H2], "the head GitHub names was dropped for an older one that arrived later"
    assert "GitHub still names it as the head" in capsys.readouterr().err

    seeded.rollback()
    # The review above reserved its run on a connection of its own, and that commit outlives
    # the rollback — left here, it would read as this head already paid for.
    admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")
    prepared.clear()
    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, delivery_id="d-now",
                   body=_payload(head=H2), moved_to=_github_names(H1),
                   run_override=_run) is None
    assert prepared == [], "the control: with GitHub naming the other head, it is superseded"


def test_a_head_ALREADY_PAID_FOR_is_left_to_the_endings_that_give_money_back(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """This ending has no refund and says "nothing charged", so it may only end a head nothing
    was charged for. A head whose engine already ran goes on to `_review_in`, whose gates own
    that money. The control is the same push on an unpaid head."""
    _queue(admin, "d-1", body=_payload(head=H1), ago=300)
    _queue(admin, "d-2", body=_payload(head=H2), ago=100)
    seen, status = _statuses()

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        return subprocess.CompletedProcess(argv, 1, "", "")   # stops at the clone, a vetted error

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, delivery_id="d-1",
                   body=_payload(head=H1), moved_to=_github_names(H2), status=status,
                   run_override=_run) is None
    assert _funnel(seeded, H1)[0]["settled"] == "moved", "the control was not superseded"
    seeded.rollback()

    _completed(seeded, head=H1)
    with pytest.raises(WorkerError, match="could not clone"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, delivery_id="d-1",
                body=_payload(head=H1), moved_to=_github_names(H2), status=status,
                run_override=_run)
    assert "settled" not in _funnel(seeded, H1)[0], "a paid head was settled as nothing charged"
