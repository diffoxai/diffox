"""The head that replaced a moved one is reviewed — which the moved ending promised and never did.

🔴 MEASURED ON ONE OF THIS REPOSITORY'S OWN PULL REQUESTS, 2026-09-14. A draft was force-pushed
and marked ready in the same second. `ready_for_review` was recorded first and carried the
OLD head (`b28603c1`); the worker cloned, did not find that commit, and ended the delivery
with "the head that replaced it has its own delivery". Nothing checked that sentence, and
nothing reviewed the new head (`17d3ae23`): no status, no comment, no review — while the old
commit carried a green `diffox` row the pull request page does not show.

So the ending no longer assumes it, and does not ask either. Three pieces, pinned apart and
then together through the real queue:

  * both head-moved endings queue a `hand_on` row and ask GitHub nothing — except for a
    mention, which a person asked for;
  * the `hand_on` job asks where the pull request stands and files and queues a
    `follow_head` row only for an open, non-draft pull request whose new head GitHub names
    and no delivery has filed; a read that fails raises, so it is retried like work;
  * the `follow_head` job reviews the head its id names, against a base read afresh.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from diffox.service import handler as handler_mod
from diffox.service.github import GitHubError
from diffox.service.handler import HeadMovedDuringReview
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.worker import WorkerError, run_once
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _RESOLVED_HEAD, _Delivery, _Settings, _USAGE, _body, _review, _runner, seeded,
)
from tests.service.test_worker import loop_connect  # noqa: F401 - a fixture, found by name

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

#: The head the delivery named — `_SEEDED_HEADS`, the row the front door filed for it.
_LEFT = "abc123"
#: The head a force-push put in its place: that pull request's own, so the width is a real one.
_NOW = "17d3ae23b8e2dca4f2437213937bc9f818b3ecfa"
#: The rows the chain writes: the question names the head that was left, the follow-up the
#: head that replaced it.
_HAND_ON = f"hand-on:7:acme/widgets:12:{_LEFT}"
_FOLLOW_UP = f"follow:7:acme/widgets:12:{_NOW}"


def _pull(*, state="open", draft=False, head=_NOW, base="main"):
    """`GET /repos/{owner}/{repo}/pulls/{n}`, in the fields and types that pull request's own
    answer carried on 2026-09-14 (read with `gh api`)."""
    return {"number": 12, "state": state, "draft": draft, "head": {"sha": head},
            "base": {"ref": base}, "changed_files": 16, "additions": 771, "deletions": 72}


def _github(monkeypatch, *answers):
    """GitHub as `pulls` asks it — one answer per read in turn, the last one repeating —
    patched one level under `reviewable_now`, so the handler's own reading of the answer is
    what runs. Returns the reads, so a test can say whether anything was asked at all."""
    reads = []

    def _fake(target, **_kw):
        reads.append(target)
        answer = answers[min(len(reads), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr("diffox.service.pulls._pull", _fake)
    return reads


def _clone_without(work, head, *, prepared=None):
    """A clone holding every commit but `head` — what a force-push leaves behind. `prepared`
    collects what `prepare` was asked, which is where every question about which diff was
    reviewed ends."""
    engine = _runner(work, usage=_USAGE)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "rev-parse"] and head in argv[-1]:
            return subprocess.CompletedProcess(argv, 1, "", "")
        if prepared is not None and argv[:2] == ["diffox", "prepare"]:
            prepared.append((argv[argv.index("--head") + 1], argv[argv.index("--base") + 1]))
        return engine(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def _queued(conn, prefix):
    return conn.execute(
        "SELECT delivery_id, event, action, kind, body, signature_ok, state, installation_id "
        "FROM webhook_deliveries WHERE delivery_id LIKE %s ORDER BY delivery_id",
        (prefix + "%",)).fetchall()


def _ids(conn, prefix):
    return [row[0] for row in _queued(conn, prefix)]


def _as_values(rows):
    return [(r[0], r[1], r[2], r[3], bytes(r[4]), r[5], r[6], r[7]) for r in rows]


def _filed(conn, head):
    return conn.execute(
        "SELECT count(*) FROM reviews WHERE review_id = %s",
        (review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                           head_sha=head)),),
    ).fetchone()[0]


def _file_as_the_front_door_does(admin, head):
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, 7, 'acme/widgets', 12, %s, %s)",
        (review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                           head_sha=head)),
         head, json.dumps({"queued": True})),
    )


class _Tokens:
    """`_deps()["tokens"]`, answering the one thing `review_delivery` asks of it."""

    def get(self, installation_id):
        return type("_Token", (), {"token": f"ghs_for_{installation_id}"})()


def _take_hand_on(conn, monkeypatch, *, body=None, delivery_id=_HAND_ON, event="pull_request"):
    """A `hand_on` row as a worker takes it: through `review_delivery`'s own dispatch."""
    monkeypatch.setattr(handler_mod, "_deps",
                        lambda: {"settings": _Settings(), "key": "k", "tokens": _Tokens()})
    return handler_mod.review_delivery(conn, _Delivery(
        event, kind="hand_on", delivery_id=delivery_id, action="ready_for_review",
        body=body if body is not None else _body(sha=_LEFT)))


# --- the endings queue the question, and ask nothing ---------------------------------


def test_a_head_a_FORCE_PUSH_took_away_queues_the_question_and_asks_GitHub_nothing(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    reads = _github(monkeypatch, _pull())
    body = _body(sha=_LEFT)
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, body=body,
                  action="ready_for_review", run_override=_clone_without(tmp_path, _LEFT))

    assert got is None, "the delivery whose head moved still posts nothing"
    assert reads == [], "the ending asked GitHub itself"
    assert _as_values(_queued(seeded, "hand-on:")) == [
        (_HAND_ON, "pull_request", "ready_for_review", "hand_on", body, True, "pending", 7)]

    # AND THE ROW IS THE QUESTION: taken, it asks — the control for `reads == []` above.
    _take_hand_on(seeded, monkeypatch, body=body)
    assert len(reads) == 1


def test_a_head_that_moved_WHILE_THE_ENGINE_RAN_queues_the_question_too(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, moved_to=_NOW,
                action="synchronize")
    assert _ids(seeded, "hand-on:") == [_HAND_ON]


@pytest.mark.parametrize("ending", ["before_the_clone", "after_the_engine"])
def test_a_MENTION_whose_head_moved_queues_no_question(
        ending, seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """A person asked for THAT review, and the pause a follow-up obeys is one a mention
    skips — so a follow-up of a mention would be an automatic review wearing a person's
    request. BOTH endings, because each passes its own `asked_for`. The positive control is
    the same ending for an automatic review, first."""
    def _end(event, kind, body):
        if ending == "before_the_clone":
            # A mention names no head; `_review`'s `resolved` answers `_RESOLVED_HEAD`.
            missing = _RESOLVED_HEAD if event == "issue_comment" else _LEFT
            _review(seeded, tmp_path, monkeypatch=monkeypatch, event=event, kind=kind,
                    body=body, run_override=_clone_without(tmp_path, missing))
        else:
            with pytest.raises(HeadMovedDuringReview):
                _review(seeded, tmp_path, monkeypatch=monkeypatch, event=event, kind=kind,
                        body=body, usage=_USAGE, moved_to=_NOW)

    _end("pull_request", "review", _body(sha=_LEFT))
    assert _ids(seeded, "hand-on:") == [_HAND_ON], "the control: an automatic review queues"
    seeded.rollback()

    _end("issue_comment", "mention", None)
    assert _ids(seeded, "hand-on:") == []


def test_the_question_is_RECEIVED_when_it_was_queued_and_not_when_the_claim_began(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """A claim's transaction started when the claim did — minutes before a head that moved
    while the engine ran — and `received_at` is read as an arrival and ordered on."""
    began = seeded.execute("SELECT now()").fetchone()[0]
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, moved_to=_NOW)
    received = seeded.execute(
        "SELECT received_at FROM webhook_deliveries WHERE delivery_id = %s",
        (_HAND_ON,)).fetchone()[0]
    assert received > began


# --- the question, asked by a worker ------------------------------------------------


def test_a_handed_on_head_is_FILED_and_its_review_queued_as_the_front_door_would(
        seeded, monkeypatch):  # noqa: F811
    """Filed first, so a `synchronize` for that head arriving later is refused as a
    duplicate at the front door instead of reviewing it a second time."""
    _github(monkeypatch, _pull())
    body = _body(sha=_LEFT)
    assert _take_hand_on(seeded, monkeypatch, body=body) is None
    assert _as_values(_queued(seeded, "follow:")) == [
        (_FOLLOW_UP, "pull_request", "ready_for_review", "follow_head", body, True,
         "pending", 7)]
    assert _filed(seeded, _NOW) == 1


def test_the_follow_up_is_RECEIVED_when_it_was_queued_and_not_when_the_claim_began(
        seeded, monkeypatch):  # noqa: F811
    """The same clock as the question's row, asked of the other writer: both are queued from
    inside a claim, and `received_at` is read as an arrival and ordered on."""
    began = seeded.execute("SELECT now()").fetchone()[0]
    _github(monkeypatch, _pull())
    _take_hand_on(seeded, monkeypatch)
    received = seeded.execute(
        "SELECT received_at FROM webhook_deliveries WHERE delivery_id = %s",
        (_FOLLOW_UP,)).fetchone()[0]
    assert received > began


@pytest.mark.parametrize("case, handed_on, filed", [
    ("open", [_FOLLOW_UP], 1),  # the positive control: each case below differs in one fact
    ("draft", [], 0),
    ("closed", [], 0),
    ("filed_by_its_own_delivery", [], 1),  # the front door's row, and no second one
    ("still_the_head", [], 0),
])
def test_the_question_hands_on_ONLY_a_head_nothing_else_will_review(
        case, handed_on, filed, seeded, admin, monkeypatch):  # noqa: F811
    _github(monkeypatch, {"open": _pull(), "draft": _pull(draft=True),
                          "closed": _pull(state="closed"),
                          "filed_by_its_own_delivery": _pull(),
                          "still_the_head": _pull(head=_LEFT)}[case])
    if case == "filed_by_its_own_delivery":
        _file_as_the_front_door_does(admin, _NOW)

    assert _take_hand_on(seeded, monkeypatch) is None
    assert _ids(seeded, "follow:") == handed_on, case
    assert _filed(seeded, _NOW) == filed, case


def test_a_GitHub_that_cannot_answer_fails_the_question_LIKE_WORK_and_decides_nothing(
        seeded, monkeypatch):  # noqa: F811
    """The read raises out of `review_delivery` — which is all this test sets up: that raise
    is what `worker.run_once` answers by handing the row back, and its own tests
    (`test_worker.py`) pin the `failed` ending a row reaches when every attempt raises.
    Nothing is filed or queued by the attempt that could not read; the positive control is
    the next attempt, which can."""
    _github(monkeypatch, GitHubError("GET /repos/acme/widgets/pulls/12 failed (502)",
                                     status=502), _pull())
    with pytest.raises(GitHubError):
        _take_hand_on(seeded, monkeypatch)
    assert _ids(seeded, "follow:") == []
    assert _filed(seeded, _NOW) == 0

    _take_hand_on(seeded, monkeypatch)
    assert _ids(seeded, "follow:") == [_FOLLOW_UP]
    assert _filed(seeded, _NOW) == 1


def test_a_head_FILED_BUT_NOT_QUEUED_is_taken_back_and_the_question_fails_loudly(
        seeded, admin, monkeypatch):  # noqa: F811
    """A head filed with no follow-up queued is one nothing would review, and a later
    `synchronize` for it would be refused as a duplicate. Both are written in one transaction
    and nothing in this service deletes a `reviews` row, so only a hand at the database leaves
    a follow-up row without the row it was queued beside — and then the filing is taken back
    and the question raises, to be retried and then `failed` with its reason, rather than end
    `done`. The positive control is the same question with the queue empty, first."""
    _github(monkeypatch, _pull())
    _take_hand_on(seeded, monkeypatch)
    assert (_ids(seeded, "follow:"), _filed(seeded, _NOW)) == ([_FOLLOW_UP], 1)
    seeded.rollback()

    admin.execute(
        "INSERT INTO webhook_deliveries "
        "(delivery_id, event, action, kind, body, signature_ok, state, installation_id) "
        "VALUES (%s, 'pull_request', 'ready_for_review', 'follow_head', %s, true, 'done', 7)",
        (_FOLLOW_UP, _body(sha=_LEFT)))
    with pytest.raises(WorkerError, match="taken back"):
        _take_hand_on(seeded, monkeypatch)
    assert _filed(seeded, _NOW) == 0, "the filing outlived the refusal"


def test_a_head_GitHub_STILL_names_is_said_as_such_and_not_as_filed_elsewhere(
        seeded, admin, monkeypatch, capsys):  # noqa: F811
    """Nothing is queued with or without this branch — without it, the left head's own row
    would refuse a second filing — so what tells the case apart is the line an operator
    reads, and a line saying another delivery reviews a head that is gone would send them
    looking for it. The control is that other line, printed where it is true."""
    _github(monkeypatch, _pull(head=_LEFT))
    _take_hand_on(seeded, monkeypatch)
    err = capsys.readouterr().err
    assert "still names" in err
    assert "filed by a delivery of its own" not in err

    _file_as_the_front_door_does(admin, _NOW)
    _github(monkeypatch, _pull())
    _take_hand_on(seeded, monkeypatch)
    assert "filed by a delivery of its own" in capsys.readouterr().err


@pytest.mark.parametrize("row, why", [
    ({"body": b"not json at all"}, "names no pull request"),
    ({"delivery_id": "hand-on:7:acme/widgets:13:abc123"}, "does not name"),
    ({"event": "issue_comment", "body": _body("issue_comment")}, "a mention"),
])
def test_a_question_this_service_would_not_have_queued_is_refused_before_anything_is_asked(
        row, why, seeded, monkeypatch):  # noqa: F811
    """A body naming no pull request, an id naming another one, and a mention's bytes —
    `_hand_on_later` writes none of these, so each is refused as work, before GitHub is asked
    or anything is filed. The control is the row it does write, asked about once."""
    reads = _github(monkeypatch, _pull())
    with pytest.raises(WorkerError, match=why):
        _take_hand_on(seeded, monkeypatch, **row)
    assert reads == []
    _take_hand_on(seeded, monkeypatch)
    assert len(reads) == 1, "the control: the row this service writes is asked about"


def test_a_FOLLOW_UPS_own_moved_ending_asks_about_the_head_IT_left_not_the_bodys(
        seeded, admin, tmp_path, monkeypatch, capsys):  # noqa: F811
    """Down a chain the body keeps naming the first delivery's head while each follow-up
    reviews a later one. A follow-up whose own head was force-pushed away leaves THAT head,
    so the question it queues names it — and GitHub still naming it is then said as such,
    where the body's head would have been compared and the wrong line printed."""
    _file_as_the_front_door_does(admin, _NOW)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="follow_head",
            delivery_id=_FOLLOW_UP, body=_body(sha=_LEFT),
            run_override=_clone_without(tmp_path, _NOW))
    left_now = f"hand-on:7:acme/widgets:12:{_NOW}"
    assert _ids(seeded, "hand-on:") == [left_now]

    _github(monkeypatch, _pull(head=_NOW))
    _take_hand_on(seeded, monkeypatch, delivery_id=left_now)
    assert "still names" in capsys.readouterr().err


def test_REVIEW_refuses_a_hand_on_row_that_reached_it_by_mistake(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The question is not a review, and `review_delivery` answers it before `review` is
    reached. This is the loud floor under that dispatch: a caller that gets it wrong is told,
    rather than handed a clone and a bill."""
    with pytest.raises(WorkerError, match="routes them"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="hand_on",
                run_override=_clone_without(tmp_path, "never-missing"))


# --- the follow-up reviews what it was handed ---------------------------------------


def test_the_follow_up_reviews_the_head_its_id_names_against_a_base_read_AFRESH(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """The body names the head that is gone and the base that head had. A base kept from
    that body beside a head from a later read is two halves of one diff from two values, so
    the base goes back to `resolved` — which `_review` answers with `resolved-base`, where
    the body says `main`."""
    _file_as_the_front_door_does(admin, _NOW)
    prepared = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="follow_head",
            delivery_id=_FOLLOW_UP, body=_body(sha=_LEFT, base="main"),
            action="ready_for_review",
            run_override=_clone_without(tmp_path, "never-missing", prepared=prepared))
    assert prepared == [(_NOW, "origin/resolved-base")]


def test_the_follow_up_does_not_announce_the_SIZE_of_the_head_that_moved(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """The body's size describes the commit that is gone. The placeholder says a size when it
    has one, so carrying that one over would announce the old change on the new head."""
    _file_as_the_front_door_does(admin, _NOW)
    announced = []

    def _pending(target, **_kw):
        announced.append((target.head_sha, target.changed_files, target.additions,
                          target.deletions))
        return 9001

    monkeypatch.setattr("diffox.service.handler.post_pending", _pending)
    body = json.dumps({"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
                       "pull_request": {"number": 12, "head": {"sha": _LEFT},
                                        "base": {"ref": "main"}, "changed_files": 3,
                                        "additions": 40, "deletions": 5}}).encode()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="follow_head",
            delivery_id=_FOLLOW_UP, body=body,
            run_override=_clone_without(tmp_path, "never-missing"))
    assert announced == [(_NOW, None, None, None)]


def test_a_follow_up_whose_id_names_ANOTHER_pull_request_is_refused(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """The id and the body are two halves of one job, and only this service writes either.
    A pair that disagrees is not a head to review — refused loudly, before anything is
    cloned. The control is the agreeing pair, first."""
    _file_as_the_front_door_does(admin, _NOW)
    prepared = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="follow_head",
            delivery_id=_FOLLOW_UP, body=_body(sha=_LEFT),
            run_override=_clone_without(tmp_path, "never-missing", prepared=prepared))
    assert len(prepared) == 1

    with pytest.raises(WorkerError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, kind="follow_head",
                delivery_id=f"follow:7:acme/widgets:13:{_NOW}", body=_body(sha=_LEFT),
                run_override=_clone_without(tmp_path, "never-missing", prepared=prepared))
    assert len(prepared) == 1, "the refused follow-up reached `prepare`"


# --- and the pair that lost a review, end to end through the real queue --------------


def test_the_760_PAIR_ends_with_the_new_head_reviewed_exactly_once(
        seeded, admin, loop_connect, tmp_path, monkeypatch):  # noqa: F811
    """The two rows the front door left for that one second: a `ready_for_review` queued on
    the head the payload still named, and the `synchronize` for the new head settled as it
    arrived — the door's half is `test_webhook.py`'s
    `test_a_draft_pull_request_does_not_trigger_and_ready_for_review_does`. From there the
    real claim, savepoint and commit carry it through three rows: the review whose head
    moved, the question, and the follow-up."""
    ready = json.dumps({"action": "ready_for_review", "installation": {"id": 7},
                        "repository": {"full_name": "acme/widgets"},
                        "pull_request": {"number": 12, "draft": False, "head": {"sha": _LEFT},
                                         "base": {"ref": "main"}}}).encode()
    push = json.dumps({"action": "synchronize", "installation": {"id": 7},
                       "repository": {"full_name": "acme/widgets"},
                       "pull_request": {"number": 12, "draft": True, "head": {"sha": _NOW},
                                        "base": {"ref": "main"}}}).encode()
    admin.execute(
        "INSERT INTO webhook_deliveries "
        "(delivery_id, event, action, kind, body, signature_ok, state, installation_id) "
        "VALUES ('d-ready', 'pull_request', 'ready_for_review', 'review', %s, true, "
        "        'pending', 7), "
        "       ('d-push', 'pull_request', 'synchronize', NULL, %s, true, 'no_trigger', 7)",
        (ready, push))
    _github(monkeypatch, _pull())
    monkeypatch.setattr(handler_mod, "_deps",
                        lambda: {"settings": _Settings(), "key": "k", "tokens": _Tokens()})

    prepared = []

    def _worker(conn, delivery):
        # The question goes through the real dispatch; a review cannot, because
        # `review_delivery` would hand `review` seams that reach GitHub — `_review` is the
        # same call with those silenced.
        if delivery.kind == "hand_on":
            return handler_mod.review_delivery(conn, delivery)
        work = tmp_path / delivery.delivery_id.replace(":", "_").replace("/", "_")
        work.mkdir()
        try:
            return _review(conn, work, monkeypatch=monkeypatch, kind=delivery.kind,
                           delivery_id=delivery.delivery_id, body=delivery.body,
                           action=delivery.action,
                           run_override=_clone_without(work, _LEFT, prepared=prepared))
        except HeadMovedDuringReview:
            return None

    for _ in range(3):
        assert run_once(object(), worker="w", handler=_worker, connect=loop_connect) == "done"
    assert run_once(object(), worker="w", handler=_worker, connect=loop_connect) is None

    assert prepared == [(_NOW, "origin/resolved-base")]
    assert admin.execute(
        "SELECT delivery_id, state FROM webhook_deliveries "
        "WHERE delivery_id = ANY(%s) ORDER BY delivery_id",
        (["d-push", "d-ready", _HAND_ON, _FOLLOW_UP],)).fetchall() == [
        ("d-push", "no_trigger"), ("d-ready", "done"), (_FOLLOW_UP, "done"),
        (_HAND_ON, "done")]
    # Scoped by kind of row rather than by the ids above, so a SECOND question or follow-up
    # the chain should not have written is one these would show.
    assert _ids(admin, "hand-on:") == [_HAND_ON]
    assert _ids(admin, "follow:") == [_FOLLOW_UP]
