# tests/service/test_a_paid_review_refused_by_a_gate_is_refunded.py
"""The one permitted retry of an ALREADY PAID review — its engine ran — refused by a gate.

🔴 THE ENGINE RAN AND THE DELIVERY ENDED `done`. Attempt 1 runs the engine, the row is
completed and the `finally` settles it — and then the post falls over (a GitHub 401 twenty
minutes in, 2026-09-01; the NUL byte, 2026-09-06). The delivery goes back to `pending`.
Attempt 2 meets a gate BEFORE the engine — the pull request's ceiling, a missing key, the
day's cap — each of which `return`s "done", while the placeholder attempt 1 left behind still
reads "It is tried again automatically."

THE MONEY CAME BACK HERE UNTIL NOTHING WAS CHARGED (cleanup 8d of the own-key program): the
gate refunded the charge attempt 1 took, and the file is named for that. What is left is the
ENDING — the row settled `already_paid`, the placeholder and the commit's row ended, the engine
not run a second time — and the question the refund was decided by, which still decides whose
ending it is: `engine_runs.delivery_id`, which delivery paid, and never an attempt number.
`already_paid_for` is keyed on the head and `remember_review` upserts, so the payment record
cannot say WHOSE payment it was. The two that must NOT be ended as ours — somebody else's
delivery, and a payment too old to be attributed — are controls rather than afterthoughts.
And every arm holds that no money moves: no ledger line, the row settled at no charge.

WHAT THESE TESTS PIN IS THE ENDING AND NOT THE GATES. A gate that let a paid delivery
through would run the engine a second time, which is the defect
`test_A_SECOND_RETRY_DOES_NOT_PAY_FOR_THE_REVIEW_AGAIN` exists to stop — so every arm
here asserts that the engine did NOT run on the retry as well as how the delivery ended.

THE SETTLEMENT IS WRITTEN BY THE REAL PATH. Attempt 1 is a real review through `handler`,
not a seeded row: `records.settle_price` is the only author of `charged_usd`, and a fixture
that wrote it by hand would agree with this test's idea of the schema rather than with
production's.
"""
from __future__ import annotations

import dataclasses
import subprocess

import pytest

from diffox import arms, pricing
from diffox.comment.i18n import t
from diffox.service import products, records
from diffox.service.github import GitHubError
from diffox.service.handler import ReviewTarget, _refuse_if_capped, review
from diffox.service.queue import MAX_ATTEMPTS
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.states import KIND_MENTION_ULTRA
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    keyed, _PAYLOAD,
    _PLACEABLE,
    _USAGE,
    _is_touch_step,
    _Delivery,
    _Settings,
    _completed,
    _mention_body,
    _quiet_addressed, _quiet_judge, _quiet_supersede,
    _quiet_notice,
    _quiet_react,
    _quiet_react_comment,
    _quiet_unreact,
    _runner,
    _settled,
    seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate", "operator_key")

#: The head the default `pull_request` body names, and the row `seeded` files for it.
_HEAD = "abc123"

#: Two deliveries for ONE head. `remember_review` is an upsert keyed on the head, so both
#: land on the same `reviews` row and the same `review_id` — which is the whole reason a
#: payment record scoped to that id cannot say whose payment it is. Named constants and
#: not literals, so a test asserting "not A's money" cannot accidentally spell A.
_A = "delivery-A"
_B = "delivery-B"


def _rid() -> str:
    return review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))


def _asked_rid() -> str:
    """The review of the same commit that `@diffox-ai ultra review` buys under a row of its own
    (`reviews.upgrade`) — which is what a command is here: `seeded` has filed the commit's own review and
    nothing has published it, and this installation's reviews do not run as ultra by themselves."""
    return review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD, upgrade="ultra"))


class _World:
    """One pull request driven twice, with every surface the handler writes captured."""

    def __init__(self, conn, tmp_path, monkeypatch, *, settings=None):
        self.conn = conn
        self.tmp_path = tmp_path
        self.settings = settings or _Settings()
        self.spawned: list = []
        self.edited: list = []
        self.labels: list = []
        #: Which row of the checks list each label went to: `None` is the commit's own (`diffox`).
        self.contexts: list = []
        self.said: list = []
        #: The review this world's delivery runs as. The commit's own, unless a test says otherwise.
        self.rid = _rid()
        #: The App's handle on a delivery nobody typed. `None` is this file's world as it always was: the
        #: handle could not be read. A command always knows its own.
        self.handle: "str | None" = None
        # A COMMENT NAMES NO COMMIT, so a mention is resolved to the head every other delivery here carries:
        # one head, one `reviews` row, whichever door the delivery came through.
        monkeypatch.setattr("diffox.service.handler.resolved",
                            lambda t, **_: t if t.head_sha else dataclasses.replace(
                                t, head_sha=_HEAD, base_ref="main"))
        # What a refused command is answered with. `_say`'s own POST is `test_publish_command.py`'s.
        monkeypatch.setattr("diffox.service.handler._say",
                            lambda target, comment_id, body, *, token, review_comment:
                            self.said.append(body) or True)
        monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
        monkeypatch.setattr("diffox.service.handler.edit_comment",
                            lambda target, cid, body, *, token:
                            self.edited.append((cid, body)))
        # A placeholder to end: the ending edits the comment the row names, and a review
        # that never posted one has nothing to correct.
        monkeypatch.setattr("diffox.service.handler.post_pending", lambda *a, **k: 7788)

    def run(self, argv, *, cwd, env, stdin=None, timeout=None):
        # NOT THE TOUCH PICTURE'S STEP, for `_runner`'s reason about `order`: the handler calls it from a
        # thread of its own, and an ending that leaves before the post never waits for that thread — so its
        # name could land in this list after the NEXT handout's `spawned.clear()`, under an assertion that
        # the list is empty. What this list answers is what a delivery BOUGHT, and the step buys nothing —
        # none of its commands: the two that ask git what the pull request changes, the git that writes its
        # tree, the walk of it. BY `_is_touch_step` AND NOT BY A LIST OF NAMES: the list stood here, the step
        # gained `rev-parse` and `diff`, and under load those two landed in this list from the step's thread
        # ("the next delivery bought the engine again: ['rev-parse', 'diff']").
        if not _is_touch_step(argv, env):
            self.spawned.append(argv[1])
        return _runner(self.tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                                    timeout=timeout)

    def once(self, attempts, *, post, run=None, delivery_id=_A, existing=None, command=False,
             settings=None):
        """One handout. `delivery_id` NAMES THE DELIVERY, and it is a parameter because
        the distinction it carries is the subject of half this file.

        `command` MAKES IT `@diffox-ai ultra review` typed in the conversation — the kind the front door
        queues for it — and `settings` is the box THIS handout runs on, because the command's arm is about a
        box that changed between two handouts of one delivery.

        Two handouts of ONE delivery share an id and differ in `attempts`; a SECOND
        delivery on the same head carries a different id and starts over at 1. The
        default is delivery A, so a test that never mentions an id is describing one
        delivery being retried — which is what every test here did while the stub gave
        them all the same `"d1"`, so "our own retry" and "somebody else's redelivery"
        were the same fixture.
        """
        self.spawned.clear()
        if command:
            delivery = _Delivery("issue_comment", body=_mention_body(), attempts=attempts,
                                 delivery_id=delivery_id, kind=KIND_MENTION_ULTRA)
        else:
            delivery = _Delivery(attempts=attempts, delivery_id=delivery_id)
        return review(self.conn, delivery,
                      settings=settings or self.settings, own_key_for=keyed(self.conn),
                      google_api_key="k", token_for=lambda i: "t",
                      anthropic_api_key="sk-ant-not-a-real-key" if command else None,
                      mention_for=((lambda: "@diffox-ai") if command
                                   else (lambda: self.handle) if self.handle else None),
                      workspace=str(self.tmp_path), run=run or self.run, post=post,
                      status=self._label,
                      existing=existing or (lambda *a, **k: None),
                      react=_quiet_react, unreact=_quiet_unreact,
                      react_comment=_quiet_react_comment, notice=_quiet_notice,
                      addressed=_quiet_addressed, supersede=_quiet_supersede,
                      living=lambda *a, **k: None, judge=_quiet_judge)

    def _label(self, *_a, **k):
        self.labels.append((k.get("state"), k.get("description")))
        self.contexts.append(k.get("context"))

    def settled(self) -> "str | None":
        """How this world's review ended, by its id — a commit can have two rows, so not by its head."""
        row = self.conn.execute("SELECT funnel->>'settled' FROM reviews WHERE review_id = %s",
                                (self.rid,)).fetchone()
        return row[0] if row else None

    def charged_attempt_one(self, *, delivery_id=_A, **how):
        """Attempt 1: the engine runs, the row is settled (at no charge since cleanup 8d), and the POST falls over."""
        def _boom(*_a, **_k):
            raise RuntimeError("GitHub 401 at post()")

        with pytest.raises(RuntimeError):
            self.once(1, post=_boom, delivery_id=delivery_id, **how)
        assert "review" in self.spawned, "attempt 1 never reached the engine"
        assert records.already_paid_for(self.conn, self.rid) is True
        assert self.charged() == 0 and self.ledger() == [], "attempt 1 settled, and moved no money"
        self.edited.clear()
        self.labels.clear()

    def forget_which_delivery_paid(self):
        """Turn this review's engine runs into rows written before the column existed.

        A LEGACY ROW AND NOT AN INVENTED ONE: the run is recorded by the real path first,
        and only the attribution is taken away — which is exactly the state every row on
        the box is in until a delivery arrives after the migration.
        """
        with self.conn.cursor() as cur:
            cur.execute("UPDATE engine_runs SET delivery_id = NULL WHERE review_id = %s",
                        (_rid(),))
            assert cur.rowcount > 0, "no engine run to forget: attempt 1 never spent"

    def ledger(self):
        """This review's money, newest first — scoped to the rows this test wrote."""
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT b.kind, b.amount_usd, r.charged_usd FROM balance_events b "
                "JOIN reviews r ON r.review_id = b.review_id "
                "WHERE b.review_id = %s AND b.kind IN ('review', 'refund') "
                "ORDER BY b.seq DESC", (self.rid,))
            return cur.fetchall()

    def charged(self):
        """What the row says it was charged: 0 for a settled review since cleanup 8d, `None` for one never settled."""
        row = self.conn.execute("SELECT charged_usd FROM reviews WHERE review_id = %s", (self.rid,)).fetchone()
        return None if row is None or row[0] is None else float(row[0])

    def assert_no_money_moved(self):
        """No ledger line and the row settled at no charge: nothing was charged, so nothing goes back (cleanup 8d)."""
        assert self.ledger() == [], self.ledger()
        assert self.charged() == 0.0, "the row is not the settlement attempt 1 left"

    def assert_the_surface_was_ended(self):
        assert self.labels and self.labels[-1] == ("success", t("d.failed", "en")), self.labels[-3:]
        assert self.edited and t("d.gave_up_title", "en") in self.edited[-1][1], self.edited
        assert "charg" not in self.edited[-1][1].lower(), "nothing is charged, so the note says nothing of money"

    def assert_the_engine_did_not_run_again(self):
        assert "review" not in self.spawned, (
            f"the retry paid for the review a second time: {self.spawned}")


def _credit(conn, amount):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, "
                    "reference) VALUES (7, %s, 'credit', 'test')", (amount,))


def test_a_PAUSED_retry_of_a_paid_review_is_ended_as_paid(seeded, tmp_path,  # noqa: F811
                                                                 monkeypatch):
    """🔴 THE ARM THAT NEVER REACHED THE REFUND AT ANY ATTEMPT NUMBER. The pull-request
    ceiling's branch sits ABOVE the `attempts > 2` re-payment guard, so a pull request
    whose LAST allowed head is the one being retried ended `done` with the charge
    standing.

    THE CEILING IS ASKED THROUGH `per_pr_cap`, WHICH IS WHAT THE GATE ASKS. It resolves
    the installation's own `pr_review_cap` against the deployment default, so seeding
    from the bare constant would set this world up from a number the gate may not be
    using — a gate and the value it selects must search the same set."""
    _credit(seeded, 5)
    cap = records.per_pr_cap(seeded, 7)
    for n in range(cap - 1):
        _completed(seeded, head=f"sha-{n}")
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one()
    # Attempt 1 completed this head too, so the pull request now stands at the ceiling.
    assert len(records.reviewed_heads(seeded, installation_id=7, repo="acme/widgets",
                                      pr=12)) >= cap

    # ATTEMPT 3, WHICH IS A LATER HANDOUT OF THE SAME DELIVERY AND NOT A THRESHOLD. The
    # attempt number no longer decides anything here; what this arm proves is that the
    # ceiling, which returns above the re-payment guard, reaches the paid ending. Attempt
    # 2 is the arm the threshold used to lose and it has a test of its own below.
    assert world.once(3, post=lambda *a, **k: 4242, delivery_id=_A) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_a_retry_refused_by_a_ceiling_of_ZERO_is_ended_as_paid(seeded, tmp_path,  # noqa: F811
                                                                   monkeypatch):
    """🔴 THE DIAL'S OWN ARM OF THE SAME BRANCH (`pr_review_cap = 0`). Zero is
    "review nothing automatically", so it refuses every `pull_request` delivery — and a
    customer who switches it off after an attempt that ran and was charged is refusing
    their own paid retry. Not a second gate: `per_pr <= 0` only changes the sentence the
    pause arm prints, so ONE paid ending at the head of that branch covers both arms.
    Asserted rather than argued, because the ending sits where a later edit could move it
    below the split.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one()
    # The dial goes to zero BETWEEN the attempts: with it at zero from the start, attempt
    # 1 would have been refused by this same gate and there would be no charge to give
    # back. The row is CREATED here — `seeded` files `reviews` only, so an UPDATE would
    # change nothing and this test would read the fallback.
    seeded.execute(
        "INSERT INTO installations (installation_id, account_login, status, pr_review_cap)"
        " VALUES (7, 'acme', 'allowed', 0) ON CONFLICT (installation_id)"
        " DO UPDATE SET pr_review_cap = 0")
    assert records.per_pr_cap(seeded, 7) == 0, "the arm is not set up: the dial is not off"

    # ATTEMPT 3, WHICH IS A LATER HANDOUT OF THE SAME DELIVERY AND NOT A THRESHOLD. The
    # attempt number no longer decides anything here; what this arm proves is that the
    # ceiling, which returns above the re-payment guard, reaches the paid ending. Attempt
    # 2 is the arm the threshold used to lose and it has a test of its own below.
    assert world.once(3, post=lambda *a, **k: 4242, delivery_id=_A) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_a_FIRST_attempt_refused_by_a_gate_ends_nothing_as_paid(seeded, tmp_path, monkeypatch):  # noqa: F811
    """🔴 THE CONTROL, AND IT IS WHAT KEEPS THE ENDING OFF THE ORDINARY PAUSE. A delivery
    on its FIRST handout has paid for nothing of its own; a pull request that is merely at
    its ceiling must still end as a pause — not as a failure, and not by refunding a
    review some earlier delivery published and was rightly charged for."""
    _credit(seeded, 5)
    for n in range(records.per_pr_cap(seeded, 7)):
        _completed(seeded, head=f"sha-{n}")
    world = _World(seeded, tmp_path, monkeypatch)

    assert world.once(1, post=lambda *a, **k: 4242) is None
    assert _settled(seeded) == "paused"
    assert world.ledger() == [], "a delivery that spent nothing was refunded"
    assert world.edited == [], "the placeholder was ended as a failure"


def test_an_engine_TIMEOUT_ends_the_delivery_instead_of_buying_a_second_run(
        seeded, admin, tmp_path, monkeypatch):  # noqa: F811
    """🔴 900 SECONDS, TWICE, FOR NOTHING. `_run` catches only `FileNotFoundError`, so a
    `subprocess.TimeoutExpired` from the engine escaped to `worker.run_once`, which
    releases the delivery back to `pending` — and attempt 2 ran the whole engine again,
    because the re-payment guard needs `attempts > 2`. The same diff times out again.

    A handler that RETURNS settles the delivery `done` (`worker.run_once`'s last line);
    one that RAISES sends it back to `pending`. So the second run is bought by the
    exception and stopped by the return, which is what this asserts.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)

    def _times_out(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] != "git" and argv[1] == "review":
            world.spawned.append("review")
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    try:
        assert world.once(1, post=lambda *a, **k: 4242, run=_times_out) is None, (
            "a timeout that raises is handed out again, and the next attempt pays again")
        assert world.spawned.count("review") == 1, world.spawned
        assert _settled(seeded) == "already_paid"
        assert world.labels[-1] == ("success", t("d.failed", "en")), world.labels[-3:]
        assert world.edited and t("d.gave_up_title", "en") in world.edited[-1][1]
        # Nothing is charged (cleanup 8d), and the note says nothing of money.
        assert "charg" not in world.edited[-1][1].lower()
        assert world.ledger() == [], "a timed-out review charged the customer"
    finally:
        seeded.rollback()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_a_CLONE_timeout_ends_the_delivery_instead_of_buying_four_more_clones(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """A clone that ran out of `engine.TIMEOUT_S`, over two connections, will run out of it on the next handout too.
    `_run` catches only `FileNotFoundError`; the `TimeoutExpired` reached `worker.run_once`,
    the delivery went back to `pending`, and `queue.MAX_ATTEMPTS` bought `MAX_ATTEMPTS - 1`
    more full clones of the same repository — `MAX_ATTEMPTS` × `engine.TIMEOUT_S` of one
    worker and gigabytes of disk for a delivery that had paid for nothing and so passed
    `already_paid_for` every time (dev @ adf67234). Ended almost the way the engine's own
    timeout is ended: settled, labelled and RETURNED — minus the placeholder, because
    `post_pending` runs AFTER this step (`_review_in`'s own "HERE AND NOT EARLIER") and a
    first attempt that never got past the clone never had one to correct."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)

    def _clone_hangs(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] == "git" and argv[1] == "clone":
            world.spawned.append("clone")
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    assert world.once(1, post=lambda *a, **k: 4242, run=_clone_hangs) is None, (
        "a timeout that raises is handed out again")
    assert world.spawned.count("clone") == 2 and "review" not in world.spawned, (
        "a stalled clone is started once more on the same handout (`handler._from_github`), and never a third time")
    assert _settled(seeded) == "timed_out"
    assert world.labels[-1] == ("success", t("d.failed", "en")), world.labels[-3:]
    # NOT `assert_the_surface_was_ended()`: that helper asserts an EDITED placeholder,
    # and there is none here — `post_pending` sits AFTER the clone in `_review_in`, so a
    # first attempt that dies at the clone never posted one for `_give_up` to correct.
    # `world.edited == []` is the same shape `test_a_FIRST_attempt_refused_by_a_gate_...`
    # pins for the identical reason, one gate earlier.
    assert world.edited == [], (
        "there was no placeholder yet for a timeout this early to rewrite")
    assert world.ledger() == [], "a clone that never ran charged the customer"


def test_a_RECLONE_TIMEOUT_ends_OUR_OWN_paid_delivery_on_attempt_TWO(seeded,  # noqa: F811
                                                                           tmp_path,
                                                                           monkeypatch):
    """🔴 THE ARM ABOVE HARDCODED `paid=False`, AND ATTEMPT 2 CAN BE PAID. Delivery A runs
    the engine on attempt 1, is charged, and falls over publishing (`charged_attempt_one`).
    Attempt 2 of THE SAME delivery re-clones before it can even retry the engine, and
    THAT clone times out — reaching the catch above with `records.delivery_already_paid`
    already `True` for this delivery. A version that called `_give_up(..., paid=False)`
    unconditionally settled `timed_out` instead of `already_paid`, skipped the refund, and
    told the placeholder `not_charged=True` over a charge that was never given back.

    `paid` is the fix: the same delivery-scoped flag
    `test_the_CEILING_ends_OUR_OWN_paid_delivery_on_attempt_TWO`,
    `test_a_MISSING_KEY_ends_OUR_OWN_paid_delivery_on_attempt_TWO` and
    `test_the_DAYS_CAP_ends_OUR_OWN_paid_delivery_on_attempt_TWO` already rely on for
    their own gates, read once (line ~681) and reused rather than re-derived — this is
    the fourth gate CLAUDE.md's rule about that duplication covers.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one()

    def _reclone_hangs(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] == "git" and argv[1] == "clone":
            world.spawned.append("clone")
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    assert world.once(2, post=lambda *a, **k: 7777, run=_reclone_hangs) is None
    assert world.spawned.count("clone") == 2 and "review" not in world.spawned
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_a_SECOND_DELIVERY_on_a_PAID_head_does_not_end_the_first(seeded,  # noqa: F811
                                                                    tmp_path,
                                                                    monkeypatch):
    """🔴 THE MEASUREMENT THAT SET THE THRESHOLD, AND IT IS SOMEBODY ELSE'S MONEY.

    `already_paid_for` answers about the HEAD and `remember_review` is an upsert, so a
    SECOND delivery on a head an earlier one was rightly charged for reads that payment
    as its own. Delivery A reviews this head and is charged.
    Delivery B — a redelivery, or a mention on the same head — dies before the engine on
    its attempt 1 and meets the ceiling on attempt 2. Nothing of B's was ever paid for,
    so nothing of A's may be given back.

    Driven against a `paid` of `attempts > 1`: ledger `[refund 0.49, review -0.49]` and
    `charged_usd = 0` on a review that had posted comment 4242. That measurement is what
    put the refund behind an attempt number at all.

    🔴 A AND B ARE TWO DELIVERY IDS NOW, AND THIS TEST DID NOT HAVE THEM. `_World.once`
    handed every run the stub's default `"d1"`, so "delivery B on A's head" and "A's own
    attempt 2" were the same fixture — the test named the first and could only exercise
    the second, and both answered "no refund" under an attempt threshold. The refusal is
    keyed on the delivery now, so the id is the variable and it has to differ.

    🔴 A IS PAID AND NOT PUBLISHED NOW, AND THE NAME SAYS SO. A head whose review IS on the
    pull request ends every later delivery before any gate —
    `test_a_SECOND_DELIVERY_on_a_PUBLISHED_head_ends_before_it_can_touch_the_first` — so
    the gate this control guards is only met on a head A paid for and has not published
    yet: its post fell over and its retry is still queued when B arrives.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    # Delivery A: the engine ran and A was charged, and its post fell over.
    world.charged_attempt_one(delivery_id=_A)
    # The account's key is gone by the time B arrives, so the pre-clone gate refuses B.
    _the_key_is_missing_now(monkeypatch)

    assert world.once(2, post=lambda *a, **k: 7777, delivery_id=_B) is None
    assert world.ledger() == [], (
        f"a later delivery that spent nothing moved money: {world.ledger()}")
    assert _settled(seeded) == records.HELD_NO_KEY, (
        "B ended as a paid delivery, which is A's payment wearing B's name")


def test_a_SECOND_DELIVERY_giving_up_at_attempt_THREE_leaves_the_first_s_review_alone(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """🔴 THE RE-PAYMENT GUARD ENDED SOMEBODY ELSE'S REVIEW. `attempts > 2 AND
    already_paid_for` is head-scoped, which is right for the REFUSAL — nobody may run the
    engine twice on a paid head — and wrong for the ENDING it reached: `_give_up_paid`
    gives back whatever charge the review ROW carries, stamps the row `already_paid` and
    rewrites the comment the row names into a give-up note, and the row is shared by
    every delivery on this head. Delivery A reviews it and is rightly charged. Delivery
    B — a mention on the same head — dies twice before its engine ever runs (a token
    mint, a clone) and reaches attempt 3 below every ceiling: it has nothing of its own
    to give back, so the guard refunded A's price, rewrote the comment the row names and
    labelled A's review failed (found 2026-09-13, when that comment was A's published
    review).

    A IS PAID AND NOT PUBLISHED HERE, for the reason the out-of-money control above gives:
    a PUBLISHED head ends B before this guard is reached at all. What is left for the guard
    to get wrong is a head A paid for and is still retrying — the money is as much A's.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)

    assert world.once(3, post=lambda *a, **k: 7777, delivery_id=_B) is None
    world.assert_the_engine_did_not_run_again()
    assert world.ledger() == [], (
        f"a later delivery that spent nothing moved money: {world.ledger()}")
    assert world.edited == [], "the comment A's row names was rewritten into a give-up note"
    assert _settled(seeded) is None, "B's ending was written onto A's review row"
    # B's own surface is still ended: its check closes as failed, not left "reviewing…".
    assert world.labels[-1] == ("success", t("d.failed", "en")), world.labels[-3:]


def _engine_times_out(world):
    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] != "git" and argv[1] == "review":
            world.spawned.append("review")
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


def _engine_crashes(world):
    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] != "git" and argv[1] == "review":
            world.spawned.append("review")
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


def _clone_times_out(world):
    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "clone"]:
            world.spawned.append("clone")
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


@pytest.mark.parametrize("how_b_fails", [_engine_times_out, _engine_crashes, _clone_times_out])
def test_a_SECOND_DELIVERY_on_a_PUBLISHED_head_ends_before_it_can_touch_the_first(
        seeded, tmp_path, monkeypatch, how_b_fails):  # noqa: F811
    """🔴 THE TWO TESTS ABOVE CLOSED TWO DOORS AND THE ROOM HAD MORE. A and B share one
    `reviews` row, one placeholder id, one ledger line and one commit status, and every
    ending B could reach acted on the HEAD while `paid` spoke for the DELIVERY. Measured
    by the 2026-09-21 audit with B as a second delivery on A's published, charged head:
    an engine TIMEOUT refunded A ($0.79), rewrote A's comment 4242 into "This review could
    not be published" and labelled the commit "not reviewed — something went wrong"; an
    engine CRASH rewrote 4242 into "This review did not finish"; a CLONE timeout settled
    A's row `timed_out` and replaced 4242 with a give-up note.

    AND B HAD NOTHING TO PUBLISH EVEN WHEN IT SUCCEEDED: the duplicate check before the
    post finds 4242 and returns it — one comment per commit. So a delivery arriving on a
    head whose review is already on the pull request can buy nothing and break everything,
    and it now ends at the row, before the status, the gates, the clone and the engine.

    A's side is written by the real path and asserted first: that is the floor under
    every "nothing changed" below."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    assert world.once(1, post=lambda *a, **k: 4242, delivery_id=_A) == 4242
    assert world.ledger() == [], world.ledger()
    assert records.recorded_comment_id(seeded, _rid()) == 4242
    world.edited.clear()
    world.labels.clear()

    try:
        out = world.once(1, post=lambda *a, **k: 7777, run=how_b_fails(world),
                         delivery_id=_B)
    except Exception as exc:  # noqa: BLE001 - the ending is what is being asserted
        pytest.fail(f"B raised on a head whose review was already published: {exc!r}")

    assert out == 4242, "B answers with the review that is on the pull request"
    assert world.spawned == [], f"B bought work for a head already reviewed: {world.spawned}"
    assert world.ledger() == [], (
        f"money moved on A's review: {world.ledger()}")
    assert world.edited == [], f"A's published comment was rewritten: {world.edited}"
    assert world.labels == [], f"A's commit status was overwritten: {world.labels}"
    assert _settled(seeded) is None, "B's ending was written onto A's review row"


def test_a_row_published_BEFORE_THE_MARK_is_marked_by_the_first_duplicate_hit_and_the_next_delivery_ends(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE MARK IS NEW, SO A ROW PUBLISHED BEFORE IT CARRIES NONE — and without a second
    writer it never would: the post is the only path that wrote it, and a head whose summary
    is already up is exactly the head whose later deliveries never post. The duplicate check
    is the other path that KNOWS the summary is there, and it marks the row, so the first
    redelivery on such a head heals it and the one after ends before the engine.
    `record_published`'s docstring promised the second writer before this test made it
    exist.

    The unmarked row is built by the real path and then has only the mark taken away — the
    state every head published before this change is in."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    assert world.once(1, post=lambda *a, **k: 4242, delivery_id=_A) == 4242
    seeded.execute("UPDATE reviews SET funnel = funnel - 'posted' WHERE review_id = %s",
                   (_rid(),))
    assert records.published_comment(seeded, _rid()) is None, "the floor: the row is unmarked"

    def _the_summary_is_up(*_a, **_k):
        return 4242

    assert world.once(1, post=lambda *a, **k: 7777, delivery_id=_B,
                      existing=_the_summary_is_up) == 4242
    assert records.published_comment(seeded, _rid()) == 4242, (
        "the duplicate check found the summary and left the row unmarked")

    assert world.once(1, post=lambda *a, **k: 7777, delivery_id="delivery-C",
                      existing=_the_summary_is_up) == 4242
    assert world.spawned == [], f"the next delivery bought the engine again: {world.spawned}"


def _at_the_ceiling(conn):
    """Fill the pull request to one head short of its ceiling, and answer the ceiling.

    ASKED THROUGH `per_pr_cap`, which is what the gate asks: it resolves the
    installation's own `pr_review_cap` against the deployment default, so seeding from
    the bare constant would set the world up from a number the gate may not be using.
    """
    cap = records.per_pr_cap(conn, 7)
    for n in range(cap - 1):
        _completed(conn, head=f"sha-{n}")
    return cap


def _stands_at_the_ceiling(conn, cap):
    assert len(records.reviewed_heads(conn, installation_id=7, repo="acme/widgets",
                                      pr=12)) >= cap, "the ceiling is not closed"


def test_the_CEILING_ends_OUR_OWN_paid_delivery_on_attempt_TWO(seeded, tmp_path,  # noqa: F811
                                                                     monkeypatch):
    """🔴 THE DEFECT THE ATTEMPT THRESHOLD BOUGHT, AND IT IS LIVE MONEY. Delivery A runs
    the engine on attempt 1, is charged, and falls over publishing. Attempt 2 of THE SAME
    delivery meets the pull request's ceiling — closed by attempt 1's own completed head —
    and ended `done` with the charge standing, because the refund was held behind
    `attempts > 2`.

    The threshold was never the question. `already_paid_for` is keyed on the head and
    `remember_review` upserts, so it cannot say WHOSE payment it found; `> 1` refunded
    somebody else's and `> 2` loses ours. `engine_runs.delivery_id` is what answers it,
    and the attempt number stops being consulted at all.
    """
    _credit(seeded, 5)
    cap = _at_the_ceiling(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    # Attempt 1 completed this head too, so the pull request now stands at the ceiling.
    _stands_at_the_ceiling(seeded, cap)

    # ATTEMPT 2 AND NOT 3, which is the whole of this test: it is the first handout on
    # which a delivery can hold a charge of its own, and it is the one the shipped
    # threshold skipped.
    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_a_PUBLISHED_review_is_not_ended_as_paid_when_what_FOLLOWED_the_post_fell_over(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """🔴 THE SAME CEILING, AND THIS TIME THE REVIEW IS ON THE PULL REQUEST. Attempt 1 runs
    the engine, is charged, and PUBLISHES — the placeholder is edited into the summary —
    and then something after the post raises. The row said the comment's id and did not
    yet say the review was published, because that mark was written further down, behind
    the inline batch. So attempt 2 read a charged, unpublished review, met the ceiling its
    own completed head had closed, refunded the customer for a review they could read, and
    edited that review into "this review did not finish".

    THE RAISER IS THE INLINE BATCH WITH A RAW `OSError`, which is what
    `test_handler.py::test_a_failure_AFTER_the_post_does_not_overwrite_the_published_review`
    uses for the first attempt and where that test stops. `comment.post_inline_review` no
    longer lets one out; the mark must not depend on that, so the escape is injected.
    """
    from diffox.service import handler as module

    _credit(seeded, 5)
    cap = _at_the_ceiling(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr(module, "existing_inline", lambda *a, **k: {})

    def _socket_went_away(*_a, **_k):
        raise OSError("the socket went away mid-batch")

    monkeypatch.setattr(module, "post_inline_review", _socket_went_away)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        # A finding the handler can place, so the inline batch is reached at all.
        world.spawned.append(argv[1])
        return _runner(tmp_path, usage=_USAGE, diagnostics=[_PLACEABLE], payload=_PAYLOAD)(
            argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    # 7788 IS THE PLACEHOLDER'S ID (`_World`), handed back by the post that edits it into
    # the summary — the hand-up that makes one id name both.
    with pytest.raises(OSError):
        world.once(1, post=lambda *a, **k: 7788, run=_run)
    assert "review" in world.spawned, "attempt 1 never reached the engine"
    assert world.ledger() == [], "attempt 1 wrote a ledger line"
    _stands_at_the_ceiling(seeded, cap)
    world.edited.clear()

    def _posted_twice(*_a, **_k):
        raise AssertionError("the retry posted the review a second time")

    got = world.once(2, post=_posted_twice, run=_run)

    assert got == 7788, "the retry did not end on the review that is already there"
    world.assert_the_engine_did_not_run_again()
    assert world.ledger() == [], (
        f"a review the customer can read moved money: {world.ledger()}")
    assert world.edited == [], f"the published review was edited: {world.edited}"


def test_a_SECOND_DELIVERY_meeting_the_CEILING_does_not_end_the_first(seeded,  # noqa: F811
                                                                        tmp_path,
                                                                        monkeypatch):
    """THE CONTROL FOR THE ARM ABOVE, and it is the same money the out-of-money control
    protects. Delivery A reviews this head and is rightly charged. Delivery B — a
    redelivery, or a mention on the same head — dies before the engine and meets the
    ceiling on its attempt 2. B spent nothing, so nothing of A's may be given back, and
    the attempt number is no longer what keeps them apart.

    A's post fell over, for the out-of-money control's reason: a head whose review is
    PUBLISHED ends B before the ceiling is asked.
    """
    _credit(seeded, 5)
    cap = _at_the_ceiling(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    _stands_at_the_ceiling(seeded, cap)

    assert world.once(2, post=lambda *a, **k: 7777, delivery_id=_B) is None
    assert world.ledger() == [], (
        f"a later delivery that spent nothing moved money: {world.ledger()}")
    assert _settled(seeded) == "paused", (
        "B ended as a paid delivery, which is A's payment wearing B's name")
    assert world.edited == [], "the placeholder was ended as a failure"


def test_an_UNATTRIBUTABLE_payment_meeting_the_CEILING_is_not_ended_as_ours(seeded, tmp_path,  # noqa: F811
                                                                      monkeypatch):
    """🔴 THE FALLBACK, WRITTEN DOWN AS AN ASSERTION BECAUSE IT IS A CHOICE. Every
    `engine_runs` row on the box predates the column and carries `delivery_id IS NULL`,
    and no artifact anywhere says which delivery invoked those runs — so they belong to
    nobody that can be named.

    An unattributable payment is NOT refunded, because the other reading — "NULL might be
    mine" — is the $0.49 defect with a different query. Absent is not "mine".
    """
    _credit(seeded, 5)
    cap = _at_the_ceiling(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    world.forget_which_delivery_paid()
    _stands_at_the_ceiling(seeded, cap)

    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    assert world.ledger() == [], (
        f"a payment nobody can attribute moved money: {world.ledger()}")
    assert _settled(seeded) == "paused"


def test_an_UNATTRIBUTABLE_payment_at_attempt_THREE_is_not_ended_as_ours_EITHER(seeded,  # noqa: F811
                                                                          tmp_path,
                                                                          monkeypatch):
    """🔴 THE ONE PLACE THIS CHANGE DOES NOT KEEP TODAY'S BEHAVIOUR, PINNED SO IT IS A
    DECISION RATHER THAN AN ACCIDENT. A comment once claimed the opposite.

    The shipped ceiling arm asked `attempts > 2 AND already_paid_for` — head-scoped — so a
    review charged before `delivery_id` existed, retried at attempt 3 and refused by the
    ceiling, WAS refunded. Asking about the delivery instead answers `False` on a NULL row,
    so that refund is gone for exactly the rows written before the migration.

    IT IS NOT RESTORED, and the reason is what that refund was made of: the head-scoped
    answer is the one that cannot say whose payment it found, and reinstating it at
    attempts 3-5 puts the `$0.49` back for every second delivery on a published head. The
    exposure it costs is bounded — a legacy row only matters for a delivery still retrying
    across the one deploy that adds the column, and every run recorded afterwards is
    attributable — while the exposure it would buy back is unbounded in time.

    ⚠️ IT MAY BE DECIDED OTHERWISE, which is why this is a test and not a paragraph:
    restoring it is `paid = ... or (delivery.attempts > 2 and already_paid_for(...))` and
    this assertion is what would go red.
    """
    _credit(seeded, 5)
    cap = _at_the_ceiling(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    world.forget_which_delivery_paid()
    _stands_at_the_ceiling(seeded, cap)
    # The head-scoped guard still SEES this payment, which is what makes the difference a
    # choice about scope rather than a row nobody can find.
    assert records.already_paid_for(seeded, _rid()) is True

    assert world.once(3, post=lambda *a, **k: 4242, delivery_id=_A) is None
    assert world.ledger() == [], (
        f"a payment nobody can attribute moved money: {world.ledger()}")
    assert _settled(seeded) == "paused"


def test_the_paid_ending_gate_REFUSES_a_delivery_with_no_id_rather_than_going_quiet(seeded):  # noqa: F811
    """🔴 A MISSING CALLER ARGUMENT IS NOT A LEGACY ROW, AND READING THEM ALIKE TURNS THE
    WHOLE REFUND OFF IN SILENCE.

    `delivery_id IS NULL` on a ROW means "written before the column existed" and answers
    `False` on purpose. An ABSENT argument from a caller means the caller is wrong, and
    answering `False` to that ends a charged delivery `done` with the money gone, no
    exception and no journal line — indistinguishable from a delivery that never spent.
    That is the absent-key-as-value defect at the gate that hands money back.

    So the row's NULL stays an answer and the caller's is an error, and the gate that
    reads it cannot be called without one.
    """
    with pytest.raises(ValueError):
        records.delivery_already_paid(seeded, _rid(), None)
    with pytest.raises(ValueError):
        records.delivery_already_paid(seeded, _rid(), "")
    # AND THE GATE ITSELF, because a default on the parameter is how the argument goes
    # missing in the first place: the refusal must be unreachable without a delivery.
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                          head_sha=_HEAD, base_ref="main")
    with pytest.raises(TypeError):
        _refuse_if_capped(seeded, target, review_id=_rid(), token="t",
                          status=lambda *a, **k: None, settings=_Settings(), lang="en")


#: The gate as it ships, kept before `operator_key` takes it out of the way.
_KEY_GATE = records.held_back


def _the_key_is_missing_now(monkeypatch) -> None:
    """The gate back in its place between two attempts: the account's key is gone by the retry (a key removed, or an attempt
    charged before every account had to store one)."""
    monkeypatch.setattr(records, "held_back", _KEY_GATE)


def test_a_MISSING_KEY_ends_OUR_OWN_paid_delivery_on_attempt_TWO(seeded,  # noqa: F811
                                                                       tmp_path,
                                                                       monkeypatch):
    """🔴 THE SECOND DOOR, AND IT REFUNDED AT NO ATTEMPT NUMBER AT ALL. `_refuse_if_capped`
    asked no money question: its own comment argued that the re-payment guard above it
    refunds first, which is true only from attempt 3. A delivery charged on attempt 1
    that the gate refuses on attempt 2 ended `done` with the money gone. (The gate was the
    balance until cleanup 8a of the own-key program; it is the account's key.)
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    _the_key_is_missing_now(monkeypatch)

    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_an_UNATTRIBUTABLE_payment_meeting_a_MISSING_KEY_is_not_ended_as_ours(seeded,  # noqa: F811
                                                                         tmp_path,
                                                                         monkeypatch):
    """The fallback again, at the other door: a run nobody can attribute is not this
    delivery's, so the key arm ends the way it ends a delivery that paid for nothing."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    world.forget_which_delivery_paid()
    _the_key_is_missing_now(monkeypatch)

    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    assert world.ledger() == [], (
        f"a payment nobody can attribute moved money: {world.ledger()}")
    assert _settled(seeded) == records.HELD_NO_KEY


def _with_a_days_cap_of_one(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A world whose deployment allows ONE engine run a day, charged once already.

    THE CEILING IS CLOSED BY ATTEMPT 1'S OWN RECORDED RUN, which is the same shape the
    pull-request ceiling arm is set up with: the retry is refused by a counter its own
    first attempt moved. Nothing is seeded into `engine_runs` by hand — `reserve_engine_run`
    writes that row on the real path, and a fixture writing it would agree with this test's
    idea of the money fence rather than with the fence.
    """
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch,
                   settings=_Settings(daily_review_cap=1))
    world.charged_attempt_one(delivery_id=_A)
    today, _week = records.runs_in_window(seeded, 7)
    assert today >= 1, "the arm is not set up: the day's cap is not closed"
    return world


def test_the_DAYS_CAP_ends_OUR_OWN_paid_delivery_on_attempt_TWO(seeded, tmp_path,  # noqa: F811
                                                                      monkeypatch):
    """🔴 THE THIRD DOOR, AND IT WAS THE ONE LEFT OPEN WHEN THE OTHER TWO CLOSED.

    `_refuse_if_capped`'s window arm labels, says why and settles `capped` with no money
    question anywhere in it — so a delivery that already spawned a paid run and then meets
    the day's (or the week's) cap on a retry kept losing its charge by exactly the
    mechanism the ceiling and key arms now close.

    It is not a narrower defect than those two; it was a shorter list. A refund that knew
    which delivery paid at two gates out of three is the partial-selector-list class this
    repository names — a guard is as partial as its selector list.
    """
    world = _with_a_days_cap_of_one(seeded, tmp_path, monkeypatch)

    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert _settled(seeded) == "already_paid"


def test_an_UNATTRIBUTABLE_payment_meeting_the_DAYS_CAP_is_not_ended_as_ours(seeded, tmp_path,  # noqa: F811
                                                                       monkeypatch):
    """The same fallback at the third door: a run nobody can attribute is not this
    delivery's, so the window arm ends the way it ends today. The row still COUNTS against
    the cap — attribution and accounting are two different readings of it."""
    world = _with_a_days_cap_of_one(seeded, tmp_path, monkeypatch)
    world.forget_which_delivery_paid()

    assert world.once(2, post=lambda *a, **k: 4242, delivery_id=_A) is None
    assert world.ledger() == [], (
        f"a payment nobody can attribute moved money: {world.ledger()}")
    assert _settled(seeded) == "capped"


# --- the fifth door: `@diffoxai ultra review`, refused -----------------------------------------------

#: A box that serves ultra, on diffox's own arm (`arms.DEFAULT`; the board arm until the lens arms were deleted on
#: 2026-11-24). The box that stopped is this with the switch off — the runbook's rollback (the deploy runbook,
#: "Geri dönüş").
_SERVING = {"default_arm": arms.DEFAULT, "ultra_selectable": True}
_STOPPED = {**_SERVING, "ultra_selectable": False}
#: THE BOOK A REVIEW ON THE EDITION IS PRICED BY, on a box that names no arm for it (`products.ARM_OF`): ultra-lean's since
#: 2026-10-23, when the edition stopped running `ultra`. Read and not typed: what these tests hold is the ending.
_EDITION_BOOK = pricing.book_for_arm(products.ARM_OF[products.ULTRA])


def _priced_by(conn, rid) -> "str | None":
    return conn.execute("SELECT price_version FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


def _ultra_is_the_default(conn) -> None:
    """Installation 7 chose ultra, so its reviews run as ultra by themselves and a command on a commit
    nothing has published is that commit's own review."""
    conn.execute("INSERT INTO installations (installation_id, account_login, status, default_product)"
                 " VALUES (7, 'acme', 'allowed', 'ultra') ON CONFLICT (installation_id)"
                 " DO UPDATE SET default_product = 'ultra'")


def _refusals(capsys) -> list:
    return [ln for ln in capsys.readouterr().err.splitlines() if "ultra command refused" in ln]


def test_a_COMMAND_refused_on_its_retry_is_ended_as_paid(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                             capsys):
    """🔴 THE FIFTH DOOR, AND THE ONE THAT STANDS BEFORE `_review_in`. `@diffoxai ultra review` is refused
    where the box does not serve ultra or the operator mapped the repository (`products.refusal`): one reply
    line, decided before any row is filed. That is right on a first handout and it was the whole function —
    so a commanded review whose first attempt RAN, was charged by ultra's book and fell over at the post came
    back on a worker whose switch had gone off in between, was told "ultra is unavailable", and ended `done`
    with the charge standing and the placeholder still promising a retry, while the journal said "nothing
    filed, nothing charged".

    Reproduced by the whole-branch review of the pull request that added the command, before its first push."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.rid = _asked_rid()
    world.charged_attempt_one(command=True, settings=_Settings(**_SERVING))
    assert _priced_by(seeded, _asked_rid()) == _EDITION_BOOK.tag, (
        "POSITIVE CONTROL: attempt 1 was the command's review, under its own row")
    capsys.readouterr()

    assert world.once(2, post=lambda *a, **k: 4242, command=True, settings=_Settings(**_STOPPED)) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert world.settled() == "already_paid"
    assert world.contexts and set(world.contexts) == {"diffox ultra"}, (
        f"the ending was written to a row of the checks list that is not this review's: {world.contexts}")
    own = seeded.execute("SELECT funnel->>'settled', charged_usd FROM reviews WHERE review_id = %s",
                         (_rid(),)).fetchone()
    assert own == (None, None), f"the commit's own review was ended with it: {own}"
    assert world.said == [t("x.ultra_unavailable", "en", mention="@diffox-ai")], (
        "the money went back and the asker was told nothing about why there is no review")
    said = _refusals(capsys)
    assert len(said) == 1 and "its earlier attempt paid for was given up" in said[0], said


def test_a_COMMAND_that_was_the_commits_OWN_review_is_ended_as_paid_too(seeded, tmp_path,  # noqa: F811
                                                                           monkeypatch):
    """THE OTHER IDENTITY. Where the installation's reviews run as ultra by themselves, a command on a commit
    nothing has published IS that commit's own review (`handler._upgrade_for`): one row, the plain `diffox`
    row of the checks list. Its paid, unpublished attempt is ended there, and not looked for under a row the
    command never had."""
    _credit(seeded, 5)
    _ultra_is_the_default(seeded)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(command=True, settings=_Settings(**_SERVING))
    assert _priced_by(seeded, _rid()) == _EDITION_BOOK.tag, "POSITIVE CONTROL: the commit's own review ran as ultra"
    assert seeded.execute("SELECT count(*) FROM reviews WHERE review_id = %s", (_asked_rid(),)).fetchone()[0] == 0

    assert world.once(2, post=lambda *a, **k: 4242, command=True, settings=_Settings(**_STOPPED)) is None
    world.assert_the_engine_did_not_run_again()
    world.assert_no_money_moved()
    world.assert_the_surface_was_ended()
    assert world.settled() == "already_paid" and set(world.contexts) == {None}, world.contexts


def test_a_COMMAND_refused_after_its_attempt_DIED_WITH_ITS_PROCESS_is_still_ended(seeded,  # noqa: F811
                                                                                  admin, tmp_path,
                                                                                  monkeypatch):
    """🔴 THE SPEND CAN OUTLIVE THE ROW IT WAS FOR. An engine run is recorded on a connection of its own before
    the engine starts (`records.reserve_engine_run`), and the row it belongs to is written in the claim's
    transaction — so a worker killed mid-review takes the row with it and leaves the run. An ordinary retry
    files the row again before it asks anything, and the refusal asks WITHOUT filing.

    WHAT THAT USED TO DO: the refusal found a delivery that had spent under a review nothing described, and
    its paid ending raised `ReviewRowMissing` — on every remaining attempt, with the line never said and the
    check left on "reviewing…". WHAT IT DOES NOW, and what this holds: once it knows the delivery paid, it
    files the row again and ends the run on it.

    Found by running the real surfaces."""
    class Killed(BaseException):
        pass

    head = "died-with-its-process"
    # The review the command buys of a commit nothing has filed: under a row of its own (`_asked_rid`'s reason).
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head,
                                            upgrade="ultra"))
    world = _World(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr("diffox.service.handler.resolved",
                        lambda t, **_: t if t.head_sha else dataclasses.replace(t, head_sha=head,
                                                                                base_ref="main"))

    def _dies_in_the_engine(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["diffox", "review"]:
            raise Killed()
        return world.run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    try:
        with pytest.raises(Killed):
            world.once(1, post=lambda *a, **k: 4242, run=_dies_in_the_engine, command=True,
                       settings=_Settings(**_SERVING))
        seeded.rollback()        # the process is gone, and the claim's transaction with it
        assert records.delivery_already_paid(seeded, rid, _A) is True, (
            "POSITIVE CONTROL: the run this delivery reserved outlived the process")
        assert seeded.execute("SELECT count(*) FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0] == 0, (
            "POSITIVE CONTROL: … and the row it was reserved under did not")
        world.labels.clear()

        assert world.once(2, post=lambda *a, **k: 4242, command=True, settings=_Settings(**_STOPPED)) is None
        assert _settled(seeded, head) == "already_paid", "the run is ended on a row that says how"
        assert world.labels and world.labels[-1] == ("success", t("d.failed", "en")), world.labels
        assert world.said == [t("x.ultra_unavailable", "en", mention="@diffox-ai")]
        assert seeded.execute("SELECT count(*) FROM balance_events WHERE review_id = %s",
                              (rid,)).fetchone()[0] == 0, "nothing was charged, so nothing is given back"
    finally:
        seeded.rollback()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_a_COMMAND_refused_on_its_FIRST_handout_ends_nobody_elses_review(seeded, tmp_path,  # noqa: F811
                                                                         monkeypatch, capsys):
    """🔴 THE CONTROL, AND IT IS SOMEBODY ELSE'S MONEY. The commit's own review — delivery B — ran, was
    charged and has not published yet when the command — delivery A — arrives on a box that does not serve
    ultra. The head's row, its charge and its surface are B's: A is told why it gets no review and ends
    nothing, which is what `engine_runs.delivery_id` is asked for at every other door."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_B)
    capsys.readouterr()

    assert world.once(1, post=lambda *a, **k: 4242, delivery_id=_A, command=True,
                      settings=_Settings(**_STOPPED)) is None
    assert world.spawned == []
    assert world.ledger() == [], (
        f"a refused command gave back a review it never paid for: {world.ledger()}")
    assert world.settled() is None and world.labels == [] and world.edited == [], (
        "a refused command ended a review that is not its own")
    assert world.said == [t("x.ultra_unavailable", "en", mention="@diffox-ai")]
    said = _refusals(capsys)
    assert len(said) == 1 and "this delivery had paid for nothing" in said[0], said


def test_a_COMMAND_refused_on_a_head_somebody_else_PUBLISHED_is_still_told(seeded, tmp_path,  # noqa: F811
                                                                           monkeypatch):
    """THE ORDINARY REFUSAL, and the control for the test below: the commit carries its own published review —
    delivery B's — and somebody asks for ultra on a box that does not serve it. That is the case the line was
    written for. A published head silences the refusal only for the delivery whose review it IS."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    assert world.once(1, post=lambda *a, **k: 4242, delivery_id=_B) == 4242
    assert records.published_comment(seeded, _rid()) == 4242, "POSITIVE CONTROL: the head carries B's review"
    world.labels.clear()
    world.edited.clear()

    assert world.once(1, post=lambda *a, **k: 9999, delivery_id=_A, command=True,
                      settings=_Settings(**_STOPPED)) is None
    assert world.said == [t("x.ultra_unavailable", "en", mention="@diffox-ai")]
    assert world.ledger() == [] and world.labels == [] and world.edited == []


def test_a_COMMAND_whose_review_is_already_PUBLISHED_is_not_refused_on_a_retry(seeded,  # noqa: F811
                                                                              tmp_path, monkeypatch):
    """A PUBLISHED HEAD IS LEFT ALONE — `_review_in`'s first rule, kept at the door that stands before it. The
    command was honoured when it was asked: its review is on the pull request, and the delivery came back only
    because something after the post fell over. "ultra is unavailable" under a published ultra review would be
    false, and so would a refund."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.rid = _asked_rid()
    assert world.once(1, post=lambda *a, **k: 4242, command=True, settings=_Settings(**_SERVING)) == 4242
    assert (records.published_comment(seeded, _asked_rid()) == 4242
            and _priced_by(seeded, _asked_rid()) == _EDITION_BOOK.tag), (
        "POSITIVE CONTROL: the review the command bought is published")
    world.labels.clear()
    world.edited.clear()

    assert world.once(2, post=lambda *a, **k: 9999, command=True, settings=_Settings(**_STOPPED)) == 4242
    assert world.spawned == [] and world.said == [], "a published review was answered with a refusal"
    assert world.ledger() == [], f"… or refunded: {world.ledger()}"
    assert world.labels == [] and world.edited == [], "… or had its surface ended"


# --- a delivery with no handouts left ------------------------------------------------
#
# Every arm above ends at a GATE inside `_review_in`. These end in front of all of them.


def _github_is_down_before_any_gate(monkeypatch, *, ends_with=None):
    """Drive `review_delivery` — the wrapper the worker really calls — into the state a
    GitHub outage leaves a mention's retry in: `resolved` raises above every gate.

    THE REAL `review` RUNS, so "in front of the gates" is where the code puts it and not
    where a stub says it is. Only what `_deps()` would read from the box is stood in for.

    `ends_with` IS WHAT THE HANDOUT DIES OF when it is not GitHub's 502.
    """
    from diffox.service import handler as module

    class _Tokens:
        def get(self, _installation):
            return type("T", (), {"token": "t"})()

    def _down(_target, **_k):
        raise ends_with or GitHubError("GET /repos/acme/widgets/pulls/12 failed (502)",
                                       status=502)

    monkeypatch.setattr(module, "resolved", _down)
    monkeypatch.setattr(module, "_deps", lambda: {"settings": _Settings(), "key": "k",
                                                  "tokens": _Tokens()})
    monkeypatch.setattr(module, "_bot_id", lambda *_a, **_k: 424242)
    return module


def test_a_paid_delivery_that_DIES_ON_ITS_LAST_ATTEMPT_is_settled_as_paid(
        seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """🔴 CHARGED, NEVER SHOWN, AND ENDED `failed` WITH THE MONEY GONE. Attempt 1 runs the
    engine, is charged, and the post falls over. GitHub is still failing when the delivery
    comes round again, and for a mention the handout dies reading the pull request —
    above the ceiling, the key and the caps, which are the only places a refund was
    ever made. The last handout dies the same way and `queue.release` writes `failed`.

    AND NOT BEFORE THE LAST ONE: while the delivery has handouts left it may still publish
    what it paid for, and a refund made early would be a review given away."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    module = _github_is_down_before_any_gate(monkeypatch)

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS - 1, delivery_id=_A))
    assert world.ledger() == [], (
        "money moved while the delivery could still publish")

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_A))
    world.assert_no_money_moved()
    assert _settled(seeded) == "already_paid"
    assert f"delivery {_A} ended on its last attempt" in capsys.readouterr().err


def test_a_last_attempt_ended_by_SYSTEM_EXIT_is_settled_as_paid_too(seeded, tmp_path,  # noqa: F811
                                                                   monkeypatch):
    """THE SET IS THE WORKER'S. `worker.run_once` settles the row under `except
    BaseException`, so a last handout ended by `SystemExit` is written `failed` like any
    other — and a refund asked only under `except Exception` would leave that one charged."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    module = _github_is_down_before_any_gate(monkeypatch, ends_with=SystemExit(1))

    with pytest.raises(SystemExit):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_A))

    world.assert_no_money_moved()


def test_ANOTHER_delivery_dying_on_its_last_attempt_settles_nobody_elses(seeded, tmp_path,  # noqa: F811
                                                                 monkeypatch):
    """THE CONTROL `delivery_already_paid` EXISTS FOR, ON THIS PATH TOO. Delivery A paid
    and has not published — it may yet. Delivery B on the same head runs out of handouts
    having spawned nothing; A's charge is not B's to give back."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    module = _github_is_down_before_any_gate(monkeypatch)

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_B))

    assert world.ledger() == [], world.ledger()
    assert _settled(seeded) is None


def test_a_PUBLISHED_review_is_not_settled_as_paid_by_a_last_attempt_that_failed(seeded,  # noqa: F811
                                                                          tmp_path, monkeypatch):
    """THE OTHER CONTROL: what the customer can read is not given back. The review
    publishes, and a later handout of the same delivery then fails on its last attempt —
    which the published mark normally prevents and this path must not depend on."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    assert world.once(1, post=lambda *a, **k: 4242, delivery_id=_A) == 4242
    assert records.published_comment(seeded, world.rid) == 4242
    module = _github_is_down_before_any_gate(monkeypatch)

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_A))

    assert world.ledger() == [], world.ledger()


def test_an_ABANDONED_review_keeps_its_ending_whatever_the_last_attempt_does(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE THIRD CONTROL, AND A DECISION THIS PATH MUST NOT UNDO. A review whose head moved
    while the engine ran is charged and publishes nothing on purpose (`record_abandoned`:
    "ABANDONED IS NOT FREE"). Charged and not published is also exactly what this refund
    looks for, so the ending is excluded by its name. No handout follows an abandoned
    review in production — it ends the delivery cleanly — so the state is built here by
    hand: the real path charges and abandons, and the last attempt is then asked."""
    from diffox.service.handler import HeadMovedDuringReview

    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: "a-newer-head")
    with pytest.raises(HeadMovedDuringReview):
        world.once(1, post=lambda *a, **k: 4242, delivery_id=_A)
    assert world.ledger() == [], "an abandoned review wrote a ledger line"
    assert world.settled() == "abandoned"
    module = _github_is_down_before_any_gate(monkeypatch)

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_A))

    assert world.ledger() == [], world.ledger()
    assert world.settled() == "abandoned"


def test_a_settlement_that_CANNOT_be_made_does_not_replace_the_failure(seeded, tmp_path,  # noqa: F811
                                                                 monkeypatch, capsys):
    """THE CAUSE IS WHAT `last_error` AND THE JOURNAL MUST CARRY. If the question itself
    fails, the handout still ends on the exception that ended it, and what could not be
    given back is said beside it with the delivery that owes it."""
    _credit(seeded, 5)
    world = _World(seeded, tmp_path, monkeypatch)
    world.charged_attempt_one(delivery_id=_A)
    module = _github_is_down_before_any_gate(monkeypatch)

    def _cannot_ask(*_a, **_k):
        raise RuntimeError("the transaction is aborted")

    monkeypatch.setattr(module.records, "unpublished_reviews_paid_by", _cannot_ask)

    with pytest.raises(GitHubError):
        module.review_delivery(seeded, _Delivery(attempts=MAX_ATTEMPTS, delivery_id=_A))
    said = capsys.readouterr().err
    assert f"delivery {_A} ended on its last attempt" in said and "could NOT be settled" in said


def test_the_last_attempt_REFUSES_a_delivery_with_no_id_rather_than_settling_nothing(seeded):  # noqa: F811
    """`delivery_already_paid`'s rule, for the same reason: "none" answered to a caller
    that named no delivery is the refund switched off with nothing said."""
    for absent in (None, ""):
        with pytest.raises(ValueError, match="needs the delivery"):
            records.unpublished_reviews_paid_by(seeded, absent)
