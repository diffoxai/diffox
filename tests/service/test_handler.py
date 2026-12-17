"""The ORDER the handler calls its eight pieces in, which is the only thing it owns.

Every piece is tested where it lives. What cannot be tested there is the sequence — and
two steps in it are placed against intuition, so they are the ones pinned hardest: the
freshness check comes AFTER the review, and the row is completed BEFORE the comment is
posted.

Nothing here spawns a process or opens a socket: `run` and `post` are injected, which is
why `engine` was split into decisions and doing in the first place.
"""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys

import pytest

from diffox import naming
from diffox.service.comment import CommentListingTruncated, Standing
from diffox.service import handler as handler_mod
from diffox.service import records
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.conftest import SUITE_OWN_KEY, SUITE_SEAL
from diffox.comment import i18n
from diffox.comment.summary import render as _render
from diffox.security.credentials import PASSWORD_MASK
from diffox.service.handler import HeadMovedDuringReview, review
from diffox.service.worker import WorkerError
from tests.service import ledger_before  # noqa: E402

_PASSWORD = "hunter2"  # invented, kept apart from its URL so no line of the file holds a credential's shape

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")


def _quiet_react_comment(*_a, **_k):
    return None


def _never_called_react_comment(*_a, **_k):
    raise AssertionError("a body with no comment id reached GitHub")


def _quiet_react(*_a, **_k):
    """A reaction seam that reaches nothing: the default for every test that is not
    about reactions. `tests/service/test_the_signals_around_a_review.py` passes its own."""
    return None


def _quiet_unreact(*_a, **_k):
    return True


def _quiet_notice(*_a, **_k):
    return None


def _quiet_addressed(*_a, **_k):
    return {}


def _quiet_judge(conn, **_k):
    """Judges nothing: an empty, whole answer. The default would list the pull request's review threads on GitHub."""
    from diffox.service.addressed import Judged  # noqa: PLC0415

    return Judged((), True)


def _quiet_supersede(*_a, **_k):
    """Folds nothing. The default would list the pull request's comments on GitHub; the
    fold has its own tests in `tests/service/test_an_earlier_summary_is_folded.py`."""
    return 0


def _Settings(**overrides):
    """THE REAL `Settings`, not a stand-in for it.

    🔴 THIS WAS A HAND-WRITTEN CLASS AND IT DRIFTED TWICE IN ONE DAY. First it carried
    `lang` and `summary_mode`, which the real dataclass does not have — the handler read
    them through `getattr(..., None)`, found the stub's names, and every hosted review
    shipped in Turkish under a green suite. Then a `daily_review_cap` gate landed and
    forty tests died on an attribute the stub had never heard of.

    A stub of a FROZEN DATACLASS is a copy of a thing that already lists its own fields.
    Constructing the real one cannot drift: a field added tomorrow arrives here with its
    default, and a field the handler reads that does not exist raises at construction
    instead of returning `None` forever.

    `tests/service/test_a_stranger_gets_their_own_language.py` asserts the other half —
    that the handler reads no setting through `getattr`.
    """
    from diffox.service.settings import Settings

    # THE SCRATCH DATABASE WHEN THERE IS ONE, and the placeholder when there is not.
    # `handler` opens a second connection from this URL to record the engine run, so a
    # test that drives a review needs a URL that answers; a test that never reaches the
    # reservation never opens it and keeps the value it always had.
    # `tests/service/conftest._migrated_connection` sets the variable and says why.
    return Settings(**{"database_url": os.environ.get("DIFFOX_TEST_SCRATCH_URL",
                                                      "postgresql:///test"),
                       "webhook_secret": "s3cret",
                       "app_id": "000000",
                       "service_tier": "standard", **overrides})


def _body(event="pull_request", *, sha="abc123", pr=12, base="main"):
    if event == "pull_request":
        payload = {
            "installation": {"id": 7},
            "repository": {"full_name": "acme/widgets"},
            "pull_request": {"number": pr, "head": {"sha": sha},
                             "base": {"ref": base}},
        }
    elif event == "pull_request_review_comment":
        # A reply in a finding's thread: the pull request rides along, head and all.
        payload = {
            "installation": {"id": 7},
            "repository": {"full_name": "acme/widgets"},
            "pull_request": {"number": pr, "head": {"sha": sha},
                             "base": {"ref": base}},
            "comment": {"id": 501, "body": "@diffox-ai bir daha bak", "in_reply_to_id": 400},
        }
    else:
        payload = {
            "installation": {"id": 7},
            "repository": {"full_name": "acme/widgets"},
            "issue": {"number": pr, "pull_request": {}},
            "comment": {"id": 77, "body": "@diffox-ai review"},
        }
    return json.dumps(payload).encode()


class _Delivery:
    """The columns `queue.Delivery` hands a worker, with the ones this module reads.

    `attempts` COUNTS THIS HANDOUT, so 1 is a first run — `queue.Delivery`'s own docstring
    says so and the default here follows it rather than inventing a 0.
    """

    def __init__(self, event="pull_request", body=None, delivery_id="d1", attempts=1,
                 kind="review", action=None):
        self.event = event
        self.body = body if body is not None else _body(event)
        self.delivery_id = delivery_id
        self.attempts = attempts
        # `kind` IS WHAT THE FRONT DOOR DECIDED, and `review_delivery` routes on it. The
        # stub had no such attribute while `queue.Delivery` always does — the same
        # fixture-versus-reality gap as `attempts`, caught the same way.
        self.kind = kind
        # `action` too, for the same reason: a follow-up of a moved head copies it onto the
        # row it queues, and a stub without it would crash where `queue.Delivery` cannot.
        self.action = action


def _is_touch_step(argv, env) -> bool:
    """Whether a command is one of the touch picture's step — its four, whatever they are called.

    THE STEP RUNS ON A THREAD OF ITS OWN, BESIDE THE REVIEW, and an ending that leaves before the post never waits
    for it. So a fake `run` that counts what a delivery spawned, lists what the handler asked git, or answers
    every command it does not name as the review, has to tell the step's commands from the handler's — or a
    name lands in its list from another thread, after the assertion it was collected for.

    BY WHAT THEY ARE RUN WITH, NOT ONLY BY NAME. Two of the four have names of their own (`git read-tree`,
    `diffox touch`). The two that ask git what the pull request changes (`engine.touch_base_command`,
    `engine.touch_changed_command`) share a verb with questions the handler asks (`rev-parse`) or could
    (`diff`); what sets them apart is the environment the step gives every git of its own — no credential and
    `GIT_OPTIONAL_LOCKS=0` (`engine.touch_base_env`, `engine.touch_tree_env`), which no command of the
    handler's carries. One predicate, because the list of names was kept in three files and went stale in
    two of them the day the step gained a command.
    """
    if list(argv[:2]) == ["diffox", "touch"]:
        return True
    return argv[0] == "git" and (argv[1] == "read-tree" or env.get("GIT_OPTIONAL_LOCKS") == "0")


def _runner(work, *, usage=None, diagnostics=None, review_exit=0, review_stderr="",
            clone_exit=0, fetch_exit=0, prepare_exit=0, prepare_stderr="",
            order=None, capture=None, payload=None, touch=None, pr_files=None):
    """A `run` that writes the artifacts a real engine would and records the order.

    `capture` is a list of capture rows. It defaults to None meaning "write no file",
    which is what an engine that CRASHED does — the tests that pass rows are the ones
    describing a review that finished.

    `touch` is the document `diffox touch` writes where its `--out` says. It defaults to
    None meaning "what the command writes for THIS runner's payload and clone": the answer is
    the command's own function over the stdin it was handed. The default payload's diff
    names no file, which it answers with `NoChangedFiles`; `_PAYLOAD` names one, in a clone
    this runner never writes, which it answers with a picture that is not whole.
    `pr_files` is what the fixed check's question about the pull request's files answers
    (`handler._pull_request_files`). It defaults to None meaning "git could not list them", which
    closes no earlier finding for its file leaving the pull request: the world every test that is
    not about that rule wants, since this runner's payload names files no earlier finding is on.
    """
    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        name = argv[1] if argv[0] == "git" else argv[1]
        # THE TOUCH STEP'S OWN GIT, TOLD FROM THE HANDLER'S BY WHAT IT IS RUN WITH (`_is_touch_step`): two of
        # its three share a verb with a question the handler asks (`rev-parse`, and `diff` with nothing), so
        # the verb alone cannot tell them — and they run on the step's thread, so they stay out of `order`
        # for the reason `touch` does, below.
        step_git = argv[0] == "git" and _is_touch_step(argv, env)
        if step_git and name == "rev-parse":
            # THE BASE'S NAME INTO A COMMIT (`engine.touch_base_command`): this clone has it.
            return subprocess.CompletedProcess(argv, 0, "0f1e2d3c4b5a69788796a5b4c3d2e1f012345678\n", "")
        if step_git and name == "diff":
            # WHAT THE PULL REQUEST CHANGES (`engine.touch_changed_command`), as git prints it with
            # `--name-status -z --no-renames`. THIS RUNNER'S WORLD IS A FIRST ROUND, where git's list and the
            # payload's diff name the same files — so the answer is that diff's own, in git's spelling, and
            # the picture below is still "the command's answer for this runner's payload". The default
            # payload's diff names no file: an empty list.
            from diffox.context.diff import changed_and_gone  # noqa: PLC0415

            there, away = changed_and_gone(json.loads(payload or '{"diff": "x"}')["diff"])
            listed = "".join(f"M\0{path}\0" for path in there) + "".join(f"D\0{path}\0" for path in away)
            return subprocess.CompletedProcess(argv, 0, listed, "")
        if name == "read-tree":
            # THE GIT COMMAND THAT WRITES THE TOUCH STEP'S OWN TREE (`engine.touch_tree_command`), from the same
            # thread as `touch` below and kept out of `order` for the reason given there. It succeeds and
            # writes nothing: this runner has no repository to write from, and the walk that follows finds
            # an empty tree — which is what the answer below is computed over.
            return subprocess.CompletedProcess(argv, 0, "", "")
        if name == "touch":
            # 🔴 NAMED, AND ABOVE `order`, FOR TWO REASONS. Left to fall through it was
            # answered as the REVIEW — `fetch`'s old defect — and this one is called from
            # a thread of its own while the review runs (`handler._start_touch`), so it
            # would have rewritten `usage.json` under the handler's read of it. And its
            # place in `order` is whenever that thread is scheduled: a list a test compares
            # whole must not gain a name from another thread. The picture's own file
            # (`test_the_handler_hands_the_touch_picture_to_the_summary.py`) records the
            # step's calls itself and asserts where they fall.
            #
            # THE DEFAULT IS THE COMMAND'S OWN ANSWER, not a copy of one: `cli._touch_result` is
            # what `diffox touch` runs on its stdin, with the real walk. It was a constant
            # (`NoChangedFiles`) while the command read `file_context`, which these payloads do
            # not carry; it reads the diff now, and one of them names a file.
            from diffox.context.touch import touch as walk  # noqa: PLC0415
            from diffox.harness.cli import _touch_result  # noqa: PLC0415

            answer = touch if touch is not None else _touch_result(
                stdin, argv[argv.index("--root") + 1], 1.0, walk,
                argv[argv.index("--changed") + 1] if "--changed" in argv else None)
            pathlib.Path(argv[argv.index("--out") + 1]).write_text(json.dumps(answer), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if order is not None:
            order.append(name)
        if name == "clone":
            return subprocess.CompletedProcess(argv, clone_exit, "", "")
        if name == "fetch":
            # Named explicitly, not left to fall through: without this branch a
            # `review_exit` meant to describe the REVIEW was answered to the FETCH, and
            # the test for a partial review failed inside the clone step instead.
            return subprocess.CompletedProcess(argv, fetch_exit, "", "")
        if name in ("rev-parse", "merge-base"):
            # 🔴 THE TWO QUESTIONS THE HANDLER ASKS GIT ABOUT THE CLONE, and named here
            # for the reason `fetch` is: they fell through to the branch below, so a
            # `review_exit` meant to describe the REVIEW was answered to
            # `has_commit_command` — and a test about a partial review ended as a head
            # that had been force-pushed away instead. This clone HAS everything
            # (`rev-parse` exits 0) and this branch's fork point has NOT moved
            # (`merge-base` answers the same commit for the head and for the incremental
            # base), which is the ordinary world every test that is not about those two
            # wants. A test that IS about them passes its own `run` —
            # `tests/service/test_the_incremental_base_is_asked_of_git.py`.
            #
            # THE THIRD QUESTION LANDS HERE TOO AND GETS THE ORDINARY WORLD'S ANSWER:
            # `merge-base --is-ancestor <earlier> <head>` exits 0, an earlier reviewed head
            # IS an ancestor of the one being reviewed — so a later round in this world
            # says what it read (`test_what_a_later_round_read_is_asked_of_git.py` is the
            # file with its own `run` for the other two answers).
            #
            # A 40-CHARACTER HEX SHA BECAUSE THAT IS WHAT `git merge-base` PRINTS. A
            # readable word stood here and agreed with the code and with nothing else,
            # which is this file's own oldest defect (see `_USAGE` above); the handler
            # slices this value for its journal line, so the width is exercised.
            return subprocess.CompletedProcess(
                argv, 0, "0f1e2d3c4b5a69788796a5b4c3d2e1f012345678\n", "")
        if name == "diff" and "--name-status" in argv:
            # THE FIXED CHECK'S QUESTION (`handler._pull_request_files`): which files the pull request changes, as
            # git prints them with `--name-status -z --no-renames`. NAMED for `fetch`'s reason: left to fall through,
            # it was answered as the REVIEW, and rewrote `usage.json` after the review had written it.
            if pr_files is None:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: this runner keeps no history")
            return subprocess.CompletedProcess(argv, 0, "".join(f"M\0{path}\0" for path in pr_files), "")
        if name == "prepare":
            # 🔴 THE PAYLOAD IS WHAT PLACEMENT READS. `prepare`'s stdout is piped into
            # `review` AND, since findings moved onto their own lines, parsed by the
            # handler for the diff — so a stub answering `{"diff": "x"}` cannot place
            # anything, which is exactly the state that hid the wiring.
            # `prepare_exit` for the ending an empty diff takes, and `prepare_stderr`
            # because the real one says WHY on stderr and the handler owes the journal
            # that line.
            return subprocess.CompletedProcess(
                argv, prepare_exit, "" if prepare_exit else (payload or '{"diff": "x"}'),
                prepare_stderr)
        if usage is not None:
            # A FILE, because `--usage <path>` names one.
            (work / "usage.json").write_text(json.dumps(usage))
        if capture is not None:
            # 🔴 A FILE TOO, and one line per finding — `--capture <path>` names it and
            # `learn/capture.py` appends JSONL. The stub wrote no capture at all until
            # 2026-08-27, so the suite could not see that the handler never read one.
            (work / "capture.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in capture))
        # 🔴 STDOUT, BECAUSE `--format rdjson` HAS NO OUTPUT PATH. This used to write a
        # `findings.rdjson` file that the real engine never creates, and the handler read
        # that file — so the suite exercised a contract neither side had. Every hosted
        # review posted "no findings". Found on the first real one, 2026-08-26.
        rdjson = json.dumps({"diagnostics": diagnostics or [], "source": {"name": "diffox"}})
        return subprocess.CompletedProcess(argv, review_exit, rdjson, review_stderr)
    return _run


#: 🔴 VERIFIED AGAINST A REAL ARTIFACT, not imagined. CLAUDE.md: "A fixture must be
#: verified against a real artifact. A green test over a fixture the author imagined
#: proves the author's idea of the schema, not the data — mutation testing does not catch
#: this." Checked against `usage.json` from a real review of this repository, whose
#: top level is exactly `by_stage, call_dollars, calls, coverage, dollars, dollars_note,
#: funnel, lens_failures, models, review_id, seconds`. The keys below are the subset
#: `records.completion` reads, with the types the real file carries — `lens_failures` is
#: a LIST there, which is what makes its length a measurement rather than a guess.
_USAGE = {
    # 🔴 DELIBERATELY NOT THE ROW'S ID, and it is a hex digest because the engine's is one
    # (`diffox.review.review_id_for`). This used to read `"rid-1"` and the fixture
    # filed the row under `'rid-1'` too, so the suite only ever exercised the one
    # relationship that cannot happen in production.
    "review_id": "9f2c41ab07d3e5b6",
    "funnel": {"published": 1, "after_corridor": 1},
    "dollars": 0.22815284491360832,
    "seconds": 47.7,
    "lens_failures": [],
    # Present in the real file and read by nothing here — kept so a reader does not
    # mistake this for the whole shape.
    "models": {"finder": "gemini-3.7-flash"},
    "calls": 16,
}

#: The rdjson shape, from the same run: top level `diagnostics` + `source`, and each
#: diagnostic carries `code, location, message, severity`.
#: A DIFF THE HANDLER CAN PLACE A COMMENT IN, in the shape `prepare` really emits (see
#: `harness/prepare.build_payload`: the document carries `diff` verbatim).
_PAYLOAD = json.dumps({"diff": (
    "diff --git a/app/pay.py b/app/pay.py\n"
    "--- a/app/pay.py\n"
    "+++ b/app/pay.py\n"
    "@@ -10,3 +10,4 @@ def charge(amount):\n"
    " def charge(amount):\n"
    "-    return max(amount, 0)\n"
    "+    if amount < 0:\n"
    "+        raise ValueError\n"
    "+    return amount\n")})

#: A finding that lands INSIDE `_PAYLOAD`'s hunk, with the marker `report._message`
#: appends — the dedupe reads that marker and nothing else.
_PLACEABLE = {
    "message": "Negative amount is clamped\n\ncharge(-5) writes 0\n\n"
               "<!-- diffox:f=9fbe35916507 -->",
    "severity": "ERROR",
    "code": {"value": "Logic & Correctness"},
    "location": {"path": "app/pay.py", "range": {"start": {"line": 12}}},
}

_DIAGNOSTIC = {
    "message": "something is wrong here",
    "severity": "WARNING",
    "code": {"value": "diffox"},
    "location": {"path": "src/app.py", "range": {"start": {"line": 42}}},
}


def test_the_fixtures_match_the_shape_the_ENGINE_actually_writes():
    """A schema change that broke `records.completion` would otherwise leave every test
    in this file green, because they all agree with each other and with nothing else."""
    from diffox.service.records import completion

    got = completion(_USAGE)
    assert set(got) == {"funnel", "dollars", "seconds", "lens_failures", "partial", "usage"}
    assert isinstance(_USAGE["lens_failures"], list)
    # Read from the fixture rather than retyped: the point is only that the engine DOES record one.
    assert isinstance(_USAGE["review_id"], str) and _USAGE["review_id"]
    assert set(_DIAGNOSTIC) == {"message", "severity", "code", "location"}
    assert _DIAGNOSTIC["location"]["range"]["start"]["line"] == 42


#: 🔴 ONLY THE HEAD A `pull_request` PAYLOAD NAMES, because that is the only row the front
#: door actually files. The resolved heads a MENTION ends up at are deliberately NOT
#: seeded: the worker has to create those, and seeding them made the mention tests pass
#: over a row the FIXTURE had written — deleting `remember_review` from the handler left
#: the whole suite green. Third fixture-versus-reality miss in this file in one day.
_SEEDED_HEADS = ("abc123",)

#: The findings those reviews recorded, keyed the way the ENGINE keys them: twelve hex
#: characters (`learn.capture._fingerprint` is `sha1(...).hexdigest()[:12]`, and a real
#: production row was read to confirm the width before this was written). The first SIX
#: of each are what a reader sees printed beside the finding and types back, which is why
#: every verdict in this file names a prefix of one of these.
#:
#: 🔴 THIS FIXTURE HAD NO FINDINGS AT ALL, AND THAT IS WHY THE SECOND DEFECT SURVIVED.
#: Every verdict test seeded a review and then judged a finding that DID NOT EXIST — a
#: world production cannot produce, because a human types an id only because the comment
#: printed it. So no test ever put a finding and a verdict in one database, and the fact
#: that `outcomes.fingerprint` (six) could never join `findings.fingerprint` (twelve) was
#: invisible to a green suite for the whole life of the store. Measured in production:
#: not one outcome joined its finding.
#:
#: The docstring below already said this fixture was why a defect survived. It was right,
#: and it was not finished.
_SEEDED_FINDINGS = (
    "190aa7f9c012",
    "546e8a3b1d77",
    "db989a04e5c1",
    "de8ece17b6a0",
    "d94239aa5e3b",
    "cc33dd8f4102",
    "ab12cd6e9f34",
    "abc1230e7d51",
)


@pytest.fixture()
def seeded(admin, another_connection):
    """Rows filed under `review_id_for_delivery`, WHICH IS NOT THE ENGINE'S ID.

    🔴 THIS FIXTURE IS WHY THE DEFECT SURVIVED EVERY TEST. It used to insert
    `review_id = 'rid-1'` and `_USAGE` reported `review_id = 'rid-1'` — so the row the
    handler looked for was found, and the one relationship that is IMPOSSIBLE in
    production was the only one the suite ever exercised. `complete()` keyed on the
    engine's id matched nothing on the real path and every real review failed after the
    model had been paid for.

    CLAUDE.md: "A fixture must be verified against a real artifact... mutation testing
    does not catch this." It did not, twice over: the fixture agreed with the code and
    with nothing else.
    """
    for head in _SEEDED_HEADS:
        admin.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
            " VALUES (%s, 7, 'acme/widgets', 12, %s, %s)",
            (
                review_id_for_delivery(
                    _ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                               head_sha=head)
                ),
                head,
                json.dumps({"queued": True}),
            ),
        )
    conn = another_connection()
    try:
        yield conn
    finally:
        conn.rollback()
        admin.execute("DELETE FROM reviews WHERE installation_id = 7")


#: The head `_review`'s `resolved` stub answers for a delivery that names none (a mention in the conversation).
#: A 40-CHARACTER HEX SHA, BECAUSE THAT IS WHAT GITHUB ANSWERS. It was the word `resolved-sha`, which agreed with
#: the code only for as long as nothing asked whether a head is a commit id — and the touch step's git commands
#: do (`engine.touch_tree_command`): under the word, a review a mention asked for drew no picture in this suite
#: for a reason no real review has.
_RESOLVED_HEAD = "5e501ed0" * 5
#: The base that stub answers with. NOT `_body`'s `main`, on purpose: a follow-up reads its base afresh, and only two
#: different names show that it did (`test_a_head_that_replaced_a_moved_one_is_reviewed.py`). A world that sends one
#: pull request a mention AND a push names this base in the push, or the pull request reads as retargeted between the
#: two (`records.reviewed_heads`' `base_ref`).
_RESOLVED_BASE = "resolved-base"


#: The seal every review here is gated on (`hold_a_key`): a seal's shape, which nothing in this suite opens.
HELD_SEAL = SUITE_SEAL
#: The key that seal stands for, as the worker's opener answers it (`own_key`): the shape of a customer's key and not one, and
#: one the reader seat refuses in this suite (`conftest._the_suites_own_key_reaches_no_model`).
HELD_KEY = SUITE_OWN_KEY


def hold_a_key(conn, installation_id: int) -> None:
    """THE ACCOUNT STORES ITS OWN ANTHROPIC KEY, as every account that is reviewed must (step 6 of the own-key program:
    `records.held_back` holds the work of one that stores none): its row, allowed unless the test already wrote one, and
    the key's row as the key card leaves it — a seal's shape and its tail. The gates read whether the row exists and open
    nothing (`records.holds_own_key`, which reads it through the installation's row, so one the test made uninstalled
    holds none).

    🔴 NOTHING IS WRITTEN WHERE THE KEY IS ALREADY THERE, and the key is a plain row rather than
    `records.keep_provider_key`'s: a test that drives one installation on two connections commits its key on `admin` first
    (`keyed`), because a second connection's insert of the same key waits for the first one's transaction to end.

    A connection that COMMITS leaves both rows behind; `conftest._empty` takes them back, the account's row by this seal and
    the key with its table."""
    if conn.execute("SELECT 1 FROM provider_keys WHERE installation_id = %s AND provider = %s",
                    (installation_id, records.OWN_KEY_PROVIDER)).fetchone() is None:
        conn.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, %s, %s, 'Q7xa')",
                     (installation_id, records.OWN_KEY_PROVIDER, HELD_SEAL))
    conn.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed') "
                 "ON CONFLICT (installation_id) DO NOTHING", (installation_id,))


def own_key(conn, installation_id):
    """The worker's opener (`handler._own_key`) for the seal `hold_a_key` stores: EVERY REVIEW RUNS ON ITS ACCOUNT'S OWN KEY
    (step 6 of the own-key program), so this is the default every review here is handed. A test of what happens when the
    run resolves no key hands its own (`own_key_for`)."""
    return HELD_KEY


def keyed(conn, installation_id: int = 7):
    """`hold_a_key` for the installation, answering the opener of its key (`own_key`): what a test that calls `review`
    itself hands it, so the review passes the gate on the account's own key as every review does."""
    hold_a_key(conn, installation_id)
    return own_key


def _installation_of(body) -> int:
    """The installation the delivery names, as the handler reads it; 7, `_body`'s, when the test hands none."""
    if body is None:
        return 7
    try:
        found = json.loads(body)["installation"]["id"]
    except (ValueError, KeyError, TypeError):
        return 7
    return found if type(found) is int else 7


def _review(conn, work, *, monkeypatch, moved_to=None, posted=None, **kw):
    # 🔴 THE STUB HONOURS THE REAL FUNCTION'S POST-CONDITION: `resolved` returns a target
    # with BOTH `head_sha` and `base_ref` filled, or raises. A stub that left `base_ref`
    # None would hand the handler `origin/None` and every test here would still pass.
    monkeypatch.setattr("diffox.service.handler.resolved",
                        lambda t, **_: dataclasses.replace(
                            t, head_sha=t.head_sha or _RESOLVED_HEAD,
                            base_ref=t.base_ref or _RESOLVED_BASE))
    # A CALLABLE IS GITHUB ANSWERING PER HEAD — a pull request whose current head is one of
    # several a test hands through, where a single answer would call every head moved.
    monkeypatch.setattr("diffox.service.handler.moved",
                        moved_to if callable(moved_to) else (lambda t, **_: moved_to))
    # THE WORDS READ WHEN THE JOB RUNS (`handler._words_now`): GitHub answering what the delivery carried, unless a test
    # hands its own answer — so no test here reaches the network for them, and none reads the fallback by accident.
    monkeypatch.setattr("diffox.service.handler.words_now",
                        kw.pop("words", None) or (lambda t, **_: (t.title, t.body)))
    # Popped BEFORE `**kw` is expanded into `_runner`, or it arrives there as an
    # unexpected keyword — measured, the first version of this helper did exactly that.
    existing = kw.pop("existing", lambda *a, **k: None)
    bot_id_for = kw.pop("bot_id_for", None)
    # The App's own handle. Defaulted to a REAL-SHAPED one rather than to `None`, because
    # `None` selects the anonymous phrasing and would let a test that means to read the
    # handle pass against a label that names none.
    mention_for = kw.pop("mention_for", lambda: "@diffox-ai")
    # Injected for `post`'s reason: the real one reaches GitHub. A test that wants to SEE
    # the row passes its own and reads what it was handed.
    status = kw.pop("status", lambda *a, **k: None)
    # THE TWO REACTION SEAMS, silenced by default for the reason `status` is: a test that
    # wants to see them passes its own.
    react = kw.pop("react", _quiet_react)
    unreact = kw.pop("unreact", _quiet_unreact)
    react_comment = kw.pop("react_comment", _quiet_react_comment)
    notice = kw.pop("notice", _quiet_notice)
    addressed = kw.pop("addressed", _quiet_addressed)
    supersede = kw.pop("supersede", _quiet_supersede)
    # Popped here and not at the call, for `settings`' reason; silent by default so that a second round
    # of one pull request never reaches the real `comment.living_summary` and GitHub with it.
    living = kw.pop("living", lambda *a, **k: None)
    judge = kw.pop("judge", _quiet_judge)
    run_override = kw.pop("run_override", None)
    # ⚠️ `settings` WAS SWALLOWED BY `**kw` and a hardcoded `_Settings()` used instead, so
    # a test that passed one was silently testing the default. Found by a cap test that
    # asked for a ceiling of 2 and watched three reviews run.
    settings = kw.pop("settings", None) or _Settings()
    # POPPED, for `settings`' reason: `**kw` goes to `_runner` and not to `review`, so a
    # key passed here without this line reaches the runner, is ignored, and the test that
    # meant to follow it through the chain asserts nothing.
    openrouter_api_key = kw.pop("openrouter_api_key", None)
    anthropic_api_key = kw.pop("anthropic_api_key", None)
    anthropic_backup_key = kw.pop("anthropic_backup_key", None)
    # THE KEY THE GATE ASKS FOR (`hold_a_key`), stored for the installation the delivery names — unless the test hands its
    # own opener, which makes it a test of whose key ran that stores what it means to store, or says `keyed=False`.
    handed = "own_key_for" in kw
    own_key_for = kw.pop("own_key_for", own_key)
    if kw.pop("keyed", not handed):
        hold_a_key(conn, _installation_of(kw.get("body")))
    token_for = kw.pop("token_for", None) or (lambda inst: f"ghs_for_{inst}")
    # POPPED, for `settings`' reason, and it is a RETRY that needs it: `attempts` counts
    # this handout, so 2 is the second run — the state in which attempt 1 has already
    # stamped this head `completed` and the base derivation reads a head of its own.
    attempts = kw.pop("attempts", 1)
    # THE WORKSPACE IS THE TEST'S, so `review` leaves it standing and a test can read what the review wrote.
    # `workspace=None` is the other half, the one production runs: `review` makes its own directory and removes
    # it — and then `work` is not where anything happens, so such a test brings its own `run_override`.
    workspace = kw.pop("workspace", str(work))
    return review(
        conn, _Delivery(kw.pop("event", "pull_request"), body=kw.pop("body", None),
                        attempts=attempts, kind=kw.pop("kind", "review"),
                        action=kw.pop("action", None),
                        delivery_id=kw.pop("delivery_id", "d1")),
        settings=settings, google_api_key="AIza-ours",
        openrouter_api_key=openrouter_api_key,
        anthropic_api_key=anthropic_api_key,
        anthropic_backup_key=anthropic_backup_key,
        own_key_for=own_key_for,
        # POPPED ABOVE like `settings`, and for the same reason: `**kw` goes to
        # `_runner`, so a `token_for` left in it reaches the runner as an unexpected
        # keyword instead of the function under test.
        token_for=token_for,
        mention_for=mention_for,
        workspace=workspace,
        run=run_override or _runner(work, order=kw.pop("order", None), **kw),
        post=posted or (lambda *a, **k: 4242),
        status=status,
        # Injected: the default would ask GitHub whether we already commented. The
        # idempotency check has its own tests below; here it must answer "no".
        existing=existing,
        bot_id_for=bot_id_for,
        react=react, unreact=unreact, react_comment=react_comment, notice=notice, addressed=addressed,
        supersede=supersede,
        living=living, judge=judge,
    )


@pytest.fixture()
def judged(seeded, admin):
    """`seeded`, PLUS the findings those reviews published — the world a verdict needs.

    🔴 SEPARATE FROM `seeded` ON PURPOSE, in both directions. A verdict test needs
    findings to exist or it is testing an impossible world; a findings test queries that
    table whole, so seeding rows into everyone's world would break tests this change has
    no business touching. (That whole-table query is its own weakness — CLAUDE.md says a
    query is scoped to the rows the test wrote — but it is not this change's defect.)

    Cleanup is `seeded`'s: `findings.review_id` is `ON DELETE CASCADE`, so deleting the
    reviews takes these with them.
    """
    for head in _SEEDED_HEADS:
        review = review_id_for_delivery(
            _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))
        for finger in _SEEDED_FINDINGS:
            admin.execute(
                "INSERT INTO findings (fingerprint, review_id, file, line, published)"
                " VALUES (%s, %s, 'src/thing.py', 4, true)",
                (finger, review),
            )
    return seeded


def test_a_clean_delivery_posts_and_returns_the_comment_id(seeded, tmp_path, monkeypatch):
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  diagnostics=[_DIAGNOSTIC])
    assert got == 4242


def test_THE_COMMENT_ID_REACHES_THE_ROW(seeded, tmp_path, monkeypatch):
    """🔴 THE WIRING HAD NO TEST, WHICH IS HOW IT CAME TO BE MISSING FOR MONTHS.
    `post_review` has returned the comment id since it was written and `handler` passed
    it to `_label` and dropped it; `records.record_comment_id` has its own tests, and
    deleting the one line that CALLS it left every one of them green — the mutation this
    file already caught once for `existing()`.

    And what it costs is the whole hosted half of a promise: the comment ends with "React
    with 👍 or 👎 — we read it", a reaction lives on a COMMENT, and `service.thumbs` scans
    `reviews` for rows that name one. A row with `comment_id` NULL is never scanned, so
    the ask would go unanswered on every hosted review with nothing red anywhere.

    The id is READ BACK from the row rather than trusted from the return value, and it is
    not `_review`'s default: 4242 is what the helper posts when a test says nothing, so a
    literal that matched it could pass on a column somebody else wrote.
    """
    rid = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    before = seeded.execute(
        "SELECT comment_id FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert before is None, "the row already named a comment; this test proves nothing"

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 8801)

    assert seeded.execute(
        "SELECT comment_id FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0] == 8801


def test_THE_HOSTED_COMMENT_GETS_ITS_TRANSLATIONS(seeded, tmp_path, monkeypatch):
    """🔴 THE HOSTED HALF HAD NO TRANSLATION AT ALL, and the carrier was already there.

    `comment.post_review` takes a `diagram` and hands it to `render`; the handler never
    passed one. The CI path translated from the day the feature shipped, through
    a CI-side script — which the worker could not call, because that script is not
    in the wheel. So an installation that chose Turkish got Turkish headings around
    English findings on the hosted path and nobody could see why from either file alone.

    Asserted on what `post` RECEIVES, because that is the wiring: `translations_for` has
    its own tests and deleting the call would leave every one of them green.
    """
    seen = {}

    def _post(*_a, **kw):
        seen["diagram"] = kw.get("diagram")
        return 4242

    # A CAPTURE IS THE PREMISE, and the first version of this test omitted it: with no
    # `capture.jsonl` the handler returns before it ever reaches a translator, which is
    # correct behaviour and made the assertion fail while naming the wrong cause. The
    # rows are what the engine really writes, so this exercises the whole path down to
    # the one call a test may not make.
    seen_rows = {}

    def _fake(rows, lang, **kw):
        seen_rows["n"] = len(rows)
        return {"lang": lang, "translations": {"abcdef": "çeviri"},
                "translation_attempted": ["abcdef"], "dollars": 0.004, "calls": 1}

    monkeypatch.setattr("diffox.service.handler.translations_for", _fake)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            settings=_Settings(default_lang="tr"),
            capture=[{"fingerprint": "abcdef123456", "published": True,
                      "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}])

    assert seen_rows["n"] == 1, "the capture rows never reached the translator"

    # THE COST TRAVELS WITH IT. `summary._money` folds `dollars` into the published
    # total and `calls` into the published call count, and until 2026-08-30 this payload
    # carried neither — so every hosted review published a bill missing this stage.
    assert seen["diagram"] == {"lang": "tr", "translations": {"abcdef": "çeviri"},
                               "translation_attempted": ["abcdef"],
                               "dollars": 0.004, "calls": 1}


def test_A_TRANSLATOR_WE_COULD_NOT_BUILD_IS_STILL_AN_ATTEMPT(seeded, tmp_path,
                                                              monkeypatch):
    """🔴 THE SILENCE CAME BACK ONE LAYER ABOVE THE ONE THAT FIXED IT.

    An earlier fix bound `x.untranslated` to what was ATTEMPTED, precisely so a translation that
    failed completely could not read as an English installation. This handler then
    reintroduced it: when the CLIENT could not be built — a missing key, a config naming
    no Gemini model — it returned `None`, and `None` is the state that means "nobody put
    the question". A Turkish installation got English findings with no note again.
    """
    seen = {}

    def _post(*_a, **kw):
        seen["diagram"] = kw.get("diagram")
        return 4242

    class _Unbuildable:
        def __init__(self, *_a, **_k):
            raise RuntimeError("GOOGLE_API_KEY is not set")

    # BOTH SEATS, because the claim is "a client we could not build" and which vendor
    # that is belongs to the configuration. Patching one made the test pass through a
    # client that built fine, asserting nothing about the silence it is named for.
    monkeypatch.setattr("diffox.llm.gemini.GeminiClient", _Unbuildable)
    monkeypatch.setattr("diffox.llm.openrouter.OpenRouterClient", _Unbuildable)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            settings=_Settings(default_lang="tr"),
            capture=[{"fingerprint": "abcdef123456", "published": True,
                      "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}])

    _NO_CLIENT = ("no translation client could be built, so this finding was never "
                  "asked about")
    # `0.0` / `0` ARE MEASUREMENTS: no client was built, so no call was made, so nothing
    # was spent — a different fact from a client that could not price itself, which
    # answers `None`.
    #
    # AND THE FUNNEL IS HERE FOR THE SAME REASON THE COUNTS ARE. Nothing was asked, so
    # nothing was refused and nothing died; `_journal_translation` reads all five keys BY
    # NAME, so this branch answering one key short is what breaks in front of `post`.
    # The pin is a WHOLE DICT on purpose: a key added to this payload has to be met by a
    # test rather than slipped past one.
    assert seen["diagram"] == {"lang": "tr", "translations": {},
                               "translation_attempted": ["abcdef"],
                               "dollars": 0.0, "calls": 0,
                               "funnel": {"asked": 1, "translated": 0, "refused": 0,
                                          "errored": 1, "errors": {"NoClient": 1},
                                          "examples": {"NoClient": _NO_CLIENT},
                                          "reasons": {
                                              "abcdef": f"errored — {_NO_CLIENT}"},
                                          "stripped": {},
                                          # no first answer to restore: `None`, not zeros
                                          "repair": None}}, (
        "a translator we could not build reported as an installation that asked nothing")


def test_A_PLACEABLE_FINDING_IS_POSTED_ON_ITS_OWN_LINE(seeded, admin, tmp_path,
                                                       monkeypatch):
    """The architecture change: findings move to the lines they are about.

    GitHub draws the diff hunk above an inline comment, which is the whole reason to go
    there — and it is also what makes a per-finding reaction possible, the signal this
    project has 39 of over 501 findings.

    Asserted on what the TRANSPORT receives, because that is the wiring: `post_inline_review`
    has its own tests and deleting the call would leave every one of them green.
    """
    seen = {}

    # 🔑 THE FAKE CARRIES THE REAL SIGNATURE, and it earned its keep: adding `body` to
    # `post_inline_review` broke this test immediately. A `lambda *a, **k` would have
    # accepted the new keyword in silence — which is exactly how a keyword the publisher
    # did not take reached production on 2026-08-29 and stopped every review.
    def _fake_inline(target, *, token, commit_id, comments, body=None, request=None):
        seen["comments"] = comments
        seen["commit_id"] = commit_id
        seen["body"] = body
        return 555

    monkeypatch.setattr("diffox.service.handler.post_inline_review", _fake_inline)
    monkeypatch.setattr("diffox.service.handler.existing_inline",
                        lambda *a, **k: {})
    # NAMED, because the assertion below is about a language and a fixture that chose
    # none would render in whatever the worker's environment happens to carry.
    #
    # 🔴 CLEANED UP IN `finally`, WHICH THIS TEST WAS MISSING. `_installed` only deletes
    # row 7 on its OWN way in, so a caller that never deletes it on the way out leaves
    # `lang='en'` for whatever test reads installation 7 next — found when deleting this
    # plan's own privacy-pricing test (which happened to carry the same cleanup as a
    # side effect) turned that into a visible failure two hundred lines away, in a test
    # that assumes NOBODY has chosen a language yet. Same defect class as the reinstall
    # carry this plan is about: a value one test set is a value another test silently
    # inherits.
    _installed(admin, lang="en")
    try:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                diagnostics=[_PLACEABLE], payload=_PAYLOAD)

        assert len(seen["comments"]) == 1, seen
        assert seen["comments"][0]["path"] == "app/pay.py"
        # AND THE BLOCK IS HEADED. Without a body the review renders as a bare
        # "diffox reviewed" above a list of diff comments, with the summary a minute
        # earlier in the timeline and anything posted in between sitting between the two.
        assert seen["body"], "the inline review block has no heading"
        # 🔴 AND IN THE INSTALLATION'S LANGUAGE. A mutation dropping `label_lang` from
        # this call survived a test that asked `_review_body` directly — the
        # caller-versus-callee blindness that took production down on 2026-08-29, inside
        # the test written to pin the fix for its sibling. The installation here is
        # `en`; the worker's own default is `tr`, so an unbound render says `bulgu yazıldı`
        # and this line catches it.
        # AND IT IS THE FACT, NOT THE VERDICT (2026-10-14, K2a): the commit the comments are anchored to and how many
        # this block carries, as the poster receives it — the commit the same value as `commit_id` below.
        assert seen["body"] == "`abc123` · 1 finding posted", seen["body"]
        assert seen["comments"][0]["line"] == 12
        assert seen["commit_id"] == "abc123", "the comments must anchor to what was reviewed"
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_THE_SUMMARY_IS_TOLD_WHAT_WENT_INLINE(seeded, tmp_path, monkeypatch):
    """⚠️ A MUTATION SURVIVED WITHOUT THIS. Passing `inline_placed=None` to the summary
    left every test green while the reader got the same finding TWICE — once on its line
    and once in the list — which is the exact outcome moving them was meant to end.

    The three tests above assert what the inline TRANSPORT receives; none of them looked
    at what the summary was told, so the half of the change that trims the summary had no
    test at all.
    """
    seen = {}

    def _post(*_a, **kw):
        seen["inline_placed"] = kw.get("inline_placed")
        return 4242

    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    # THE POSITION IN `diagnostics`, and the short id is why: two findings on two `@Test`
    # methods of one file carry the same fingerprint (4.05% of stored reviews), so a set
    # of ids subtracted the twin that never got a comment along with the one that did.
    assert seen["inline_placed"] == {0}, (
        "the summary was not told which findings moved, so it listed them again")


def test_a_finding_ALREADY_COMMENTED_is_not_posted_again(seeded, tmp_path, monkeypatch):
    """🔴 NOTHING IS DELETED AND NOTHING IS REPOSTED. `review-pr.yml` records what
    reconciliation cost: reviewdog removed the comment of a finding that stopped applying
    and took ten unharvested adjudications with it. Skipping the repost is the same
    outcome without the loss — and the key is the fingerprint, so a reworded re-review of
    the same defect is still recognised."""
    posted = []

    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: posted.append(k.get("comments")) or 1)
    monkeypatch.setattr("diffox.service.handler.existing_inline",
                        lambda *a, **k: {"9fbe35916507": Standing(99, False)})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert posted == [], "the same finding was commented twice"


def test_AN_INLINE_FAILURE_DOES_NOT_LOSE_THE_REVIEW(seeded, tmp_path, monkeypatch):
    """The summary is posted FIRST and this is why. A 422 on the batch loses the inline
    copy; the findings are still in the summary's prompt block and the delivery is past
    the point where retrying is safe — raising here would buy the whole review again."""
    from diffox.service.comment import InlineReviewNotPosted

    def _boom(*a, **k):
        raise InlineReviewNotPosted("422 for 1 comment(s)")

    monkeypatch.setattr("diffox.service.handler.post_inline_review", _boom)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert got == 4242, "the summary comment survived the inline failure"


def test_an_english_installation_DOES_NO_TRANSLATION_WORK(seeded, tmp_path, monkeypatch):
    """The handler asks BEFORE it works, and that is what is asserted.

    ⚠️ THE FIRST VERSION OF THIS TEST ASSERTED ONLY `diagram is None`, and a mutation
    that deleted the handler's own English check survived it — `translations_for`
    short-circuits too, so the payload was `None` either way. What the handler's check
    actually buys is the work NOT DONE: no capture read, no client built, for every
    English review forever. So the test is that nothing downstream is reached.
    """
    seen = {}

    def _post(*_a, **kw):
        seen["diagram"] = kw.get("diagram")
        return 4242

    def _never(*_a, **_k):
        raise AssertionError("an English installation reached the translator")

    monkeypatch.setattr("diffox.service.handler.translations_for", _never)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            settings=_Settings(default_lang="en"),
            capture=[{"fingerprint": "abcdef123456", "published": True,
                      "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}])

    assert seen["diagram"] is None


def test_the_ROW_is_completed_BEFORE_the_comment_is_posted(seeded, admin, tmp_path,
                                                           monkeypatch):
    """🔴 A POST CANNOT BE UNDONE; A ROW CAN BE WRITTEN AGAIN. Reversed, a crash between
    the two leaves a published comment beside a row still saying the review never ran —
    and the outcome loop would never resolve that comment to a finding."""
    seen = {}

    def _post(*_a, **_k):
        # Read by the SAME derivation the handler files under, not by a literal: a
        # literal here is how `'rid-1'` came to be both ids at once.
        seen["partial_at_post_time"] = seeded.execute(
            "SELECT partial FROM reviews WHERE review_id = %s",
            (review_id_for_delivery(
                _ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                           head_sha="abc123")),),
        ).fetchone()[0]
        return 99

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post)
    assert seen["partial_at_post_time"] is False, "the row was still unwritten at post time"


def test_a_comment_ALREADY_POSTED_for_this_head_is_not_posted_twice(seeded, tmp_path,
                                                                    monkeypatch):
    """🔴 THE MUTATION THAT SURVIVED. `comment.existing_comment` had its own tests and
    nothing checked that the HANDLER calls it — deleting the check here left every test
    green. And the failure it prevents is the expensive one: the POST cannot be undone
    and `worker.run_once` commits AFTER this returns, so a process that dies in between
    rolls the claim back and the delivery posts a second comment about the same commit.
    """
    posted = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: posted.append(1) or 1)
    assert got == 5150, "the existing comment's id is what the caller records"
    assert posted == [], "a second comment was posted for a commit we already covered"


def test_the_ALREADY_POSTED_return_still_RESOLVES_the_status_row_and_the_eyes(
    seeded, tmp_path, monkeypatch
):
    """🔴 THE ONE ENDING THAT POSTS NOTHING WAS ALSO THE ONE THAT LEFT THE SURFACE STUCK.

    `_label_pending` and `_label_stage` write `pending` rows before and during the review;
    this return went straight past `_label` and `_settle_reactions`, so the commit kept a
    row saying "reviewing…" and the asking comment kept its 👀 — forever, because nothing
    else on this delivery runs again. The `moved` path thirty lines above resolves both
    for exactly this reason and its comment says so.

    The row NAMES THE COMMENT THAT IS ACTUALLY THERE: the earlier review's id, which is
    the id this return hands back.
    """
    from diffox.service import handler

    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    rows, taken_back, reacted = [], [], []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: 1,
                  status=lambda target, **kw: rows.append(kw),
                  react=lambda target, name, **kw: reacted.append(name) or 31337,
                  unreact=lambda target, rid, **kw: taken_back.append(rid) or True)

    assert got == 5150
    assert rows[-1]["state"] == "success", rows
    assert rows[-1]["target_url"].endswith("#issuecomment-5150"), rows[-1]
    # THE 👀 CAME OFF, and the id it came off by is the one the placeholder put on — a
    # bare "unreact was called" would pass against a call naming nothing.
    assert taken_back == [31337], "the 👀 stayed on the pull request"
    # AND NO 👍: nothing was published here, and a thumb over a review this delivery did
    # not post would be approving somebody else's comment.
    assert reacted == ["eyes"], reacted


def test_UNREADABLE_findings_on_the_ALREADY_POSTED_path_do_not_buy_the_engine_again(
    seeded, tmp_path, monkeypatch
):
    """🔴 `_label`'S RULE REACHES THE ARGUMENTS THAT BUILD ITS ROW, and the row above is
    built by a function that RAISES.

    `_read_diagnostics` raises `WorkerError` on output that is not rdjson. On this path a
    comment is already published and the bill is already closed, so an escape would send
    the delivery back to `pending` and buy the engine a second and a third time for a
    one-line label — precisely what `_label`'s docstring refuses ("raising would send the
    delivery back to `pending` and buy all three again"). The honest row for an artifact
    nobody could read is `d.no_artifact`, which is what `None` selects.
    """
    from diffox.service import handler

    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    # WRAPPED RATHER THAN REPLACED: every other step still writes what a real engine
    # writes, so the only thing this test changes is the one payload it is about.
    inner = _runner(tmp_path, usage=_USAGE)

    def _garbled(argv, **kw):
        done = inner(argv, **kw)
        if argv[1] == "review":
            return subprocess.CompletedProcess(argv, done.returncode,
                                               "<html>502 Bad Gateway</html>", done.stderr)
        return done

    rows = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_garbled,
                  existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: 1,
                  status=lambda target, **kw: rows.append(kw))

    assert got == 5150, "the delivery was sent back to pending over a label"
    assert rows[-1]["state"] == "success", rows
    assert rows[-1]["description"] == i18n.t("d.no_artifact", "en"), rows[-1]


def test_a_head_that_MOVED_posts_nothing_and_does_not_fail_the_delivery(
    seeded, tmp_path, monkeypatch
):
    """The system working, not a failure: raising a `WorkerError` would send the delivery
    back to `pending` to be reviewed again against the same moved head, forever."""
    posted = []
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                moved_to="newer-sha", posted=lambda *a, **k: posted.append(1))
    assert posted == []


def test_the_freshness_check_happens_AFTER_the_review(seeded, tmp_path, monkeypatch):
    """Checking first answers a question that goes stale during the minutes a review
    takes. This asserts the review ran before the check refused."""
    order = []
    monkeypatch.setattr("diffox.service.handler.resolved", lambda t, **_: t)

    def _moved(t, **_):
        order.append("freshness")
        return "newer-sha"

    monkeypatch.setattr("diffox.service.handler.moved", _moved)
    with pytest.raises(HeadMovedDuringReview):
        review(seeded, _Delivery(), settings=_Settings(), own_key_for=keyed(seeded), google_api_key="k",
               token_for=lambda i: "t", workspace=str(tmp_path),
               run=_runner(tmp_path, usage=_USAGE, order=order),
               status=lambda *a, **k: None,
               post=lambda *a, **k: 1, existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)
    # `rev-parse` IS THE HEAD EXISTENCE CHECK, and its POSITION is the point of it: after
    # the fetch that was supposed to bring the head, before the `prepare` that would
    # otherwise exit 1 over a commit force-pushed away and buy five clones. There is no
    # `merge-base` here because nothing has been reviewed yet — the base is the branch
    # point, so there is no incremental base whose fork point could have moved.
    assert order == ["clone", "fetch", "rev-parse", "prepare", "review", "freshness"]


def test_a_failed_clone_is_a_vetted_error_naming_the_repo_and_not_the_token(
    seeded, tmp_path, monkeypatch
):
    with pytest.raises(WorkerError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, clone_exit=128)
    message = str(caught.value)
    assert "acme/widgets" in message
    assert "ghs_for_7" not in message


def test_a_review_that_published_NOTHING_fails_rather_than_posting(seeded, tmp_path,
                                                                   monkeypatch):
    """Exit 2 is argparse's usage error or a refusal before any call — no review ran, and
    posting a comment for it would publish an empty finding set as a result."""
    posted = []
    with pytest.raises(WorkerError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, review_exit=2,
                review_stderr="usage: diffox [-h]", usage=_USAGE,
                posted=lambda *a, **k: posted.append(1))
    assert posted == []


def test_a_review_that_CRASHED_journals_why_and_keeps_its_raise_to_what_it_composed(seeded, tmp_path, monkeypatch,
                                                                                    capsys):
    """The engine's last words reach the journal (`engine.stopped_because`); the raise, which `worker._describe` writes to
    `last_error`, keeps to the repository, the pull request and the exit, because an exception's message is unvetted.
    The stderr is a real interpreter's, crashing, and its message carries a password and a key the engine was handed.
    The key is the account's own Anthropic one, the only key its engine is handed."""
    key = "anthropic-key-not-a-shape-0123"
    message = f"postgresql://user:{_PASSWORD}@db.internal/diffox refused {key}"
    crashed = subprocess.run([sys.executable, "-c", f"raise RuntimeError({message!r})"], capture_output=True, text=True)
    assert crashed.returncode == 1 and crashed.stderr.startswith("Traceback"), "control: it crashed as an engine does"
    seen = {}
    inner = _runner(tmp_path, usage=_USAGE, review_exit=1, review_stderr=crashed.stderr)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["diffox", "review"]:
            seen.update(env)
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    with pytest.raises(WorkerError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, keyed=True, own_key_for=lambda conn, inst: key)
    assert key in seen.values(), "control: the engine ran with the key in its environment"
    raised = str(caught.value)
    assert raised.startswith("review published nothing for acme/widgets#") and raised.endswith(" (exit 1)"), raised
    assert "hunter2" not in raised and key not in raised, raised
    journal = [line for line in capsys.readouterr().err.splitlines() if "review published nothing" in line]
    # MASKED IN THE JOURNAL TOO: the cause is there, the password and the key are not.
    masked = f"postgresql://user:{PASSWORD_MASK}@db.internal/diffox refused {PASSWORD_MASK}"
    assert journal == [f"diffox: {raised} — RuntimeError: {masked}"], journal


def test_a_review_whose_engine_was_KILLED_journals_the_signal_first(seeded, tmp_path, monkeypatch, capsys):
    """A kill (OOM's -9) leaves whatever the engine printed last, which is not why it stopped: the
    journal says the signal, and the words only as what it last said. The process is real and really killed."""
    killed = subprocess.run([sys.executable, "-c", "import os, signal, sys\n"
                             "print('diffox: two lenses read the change', file=sys.stderr)\nsys.stderr.flush()\n"
                             "os.kill(os.getpid(), signal.SIGKILL)\n"], capture_output=True, text=True)
    assert killed.returncode == -9, "control: the process was killed"
    with pytest.raises(WorkerError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, review_exit=killed.returncode, review_stderr=killed.stderr,
                usage=_USAGE)
    raised = str(caught.value)
    assert raised.endswith(" (exit -9)"), raised
    journal = [line for line in capsys.readouterr().err.splitlines() if "review published nothing" in line]
    assert journal == [f"diffox: {raised} — killed by SIGKILL; it last said: diffox: two lenses read the change"], journal


@pytest.mark.parametrize("stderr", [
    "diffox: 3 lens(es) did not run — this review is INCOMPLETE and its findings are a lower bound",
    "diffox: 1 verify stage(s) did not finish — this review is INCOMPLETE and its findings are a lower bound",
], ids=["lens sentinel", "verify sentinel"])
def test_an_exit_2_publishes_nothing_whatever_its_stderr_says(seeded, tmp_path, monkeypatch, stderr):
    """A REVIEW THAT PUBLISHED EXITS 0 (2026-11-25). Exit 2 with the lens engine's "incomplete" sentinel published its
    findings as a lower bound, and the handler read the line to tell it from a usage error; only that engine could print
    it, and the look publishes whole or raises. So exit 2 is read as it reads for every other run — nothing published —
    even under the old line, which no engine prints. CONTROL: exit 0 posts."""
    posted = []
    with pytest.raises(WorkerError, match="published nothing"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, review_exit=2, review_stderr=stderr, usage=_USAGE,
                posted=lambda *a, **k: posted.append(1))
    assert posted == []
    seeded.rollback()
    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, delivery_id="d2") == 4242, "CONTROL"


def test_a_body_that_names_no_pull_request_is_refused(seeded, tmp_path, monkeypatch):
    with pytest.raises(WorkerError):
        review(seeded, _Delivery(body=b"{not json"), settings=_Settings(), own_key_for=keyed(seeded),
               google_api_key="k", token_for=lambda i: "t", workspace=str(tmp_path),
               run=_runner(tmp_path), post=lambda *a, **k: 1,
               existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)


def test_a_mention_has_its_head_RESOLVED_before_anything_is_cloned(seeded, tmp_path,
                                                                    monkeypatch):
    """An `issue_comment` payload carries no head SHA, and the front door is forbidden to
    ask GitHub for one inside its ten seconds."""
    seen = {}
    monkeypatch.setattr("diffox.service.handler.resolved",
                        lambda t, **_: seen.setdefault("before", t.head_sha) or
                        dataclasses.replace(t, head_sha="rid-1-sha", base_ref="main"))
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
    review(seeded, _Delivery("issue_comment"), settings=_Settings(), own_key_for=keyed(seeded),
           google_api_key="k", token_for=lambda i: "t", workspace=str(tmp_path),
           run=_runner(tmp_path, usage=_USAGE), post=lambda *a, **k: 7, status=lambda *a, **k: None,
           existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)
    assert seen["before"] is None, "the mention already had a head, so nothing was resolved"


def test_review_delivery_turns_a_MOVED_HEAD_into_a_clean_finish(monkeypatch):
    """🔴 THE `except HeadMovedDuringReview` BLOCK WAS UNTESTED. The test above proves
    `review` RAISES it; nothing proved the wrapper CATCHES it — removing the block left
    this file green. And it matters: `worker.run_once` settles every exception as a
    failure, which sends the delivery back to `pending` to be reviewed again against the
    same moved head, forever.
    """
    from diffox.service import handler as mod
    from diffox.service.identity import ReviewTarget

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="old")

    def _raise(*_a, **_k):
        raise HeadMovedDuringReview(target, "newer")

    monkeypatch.setattr(mod, "review", _raise)
    monkeypatch.setattr(mod, "_deps", lambda: {"settings": _Settings(), "key": "k",
                                               "tokens": object()})
    monkeypatch.setattr(mod, "_bot_id", lambda *_a, **_k: 424242)
    assert mod.review_delivery(object(), _Delivery()) is None


def test_review_delivery_does_NOT_swallow_an_ordinary_failure(monkeypatch):
    """The other direction: only the moved head is a clean finish. A `WorkerError` must
    still reach the loop, or a broken handler would report every delivery as done."""
    from diffox.service import handler as mod

    def _raise(*_a, **_k):
        raise WorkerError("clone failed")

    monkeypatch.setattr(mod, "review", _raise)
    monkeypatch.setattr(mod, "_deps", lambda: {"settings": _Settings(), "key": "k",
                                               "tokens": object()})
    monkeypatch.setattr(mod, "_bot_id", lambda *_a, **_k: 424242)
    with pytest.raises(WorkerError):
        mod.review_delivery(object(), _Delivery())


def test_a_TRUNCATED_comment_listing_still_posts_AND_SAYS_SO(seeded, tmp_path,
                                                             monkeypatch, capsys):
    """The duplicate check could not be completed, and the two ways to be wrong are not
    symmetric: a duplicate comment is noise, a review that silently never arrives is the
    product not working. So it posts — and the reason reaches the journal, because a run
    of these lines is the signal that the page cap is too low for a real customer.
    """
    def _truncated(*a, **k):
        raise CommentListingTruncated("acme/widgets#12 has more than 1000 comments")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  existing=_truncated)
    assert got == 4242, "the truncated check swallowed the review"
    assert "posting without the duplicate check" in capsys.readouterr().err


def _identity_deps(monkeypatch, resolve):
    """A handler module whose identity lookup is `resolve` and whose config is stubbed."""
    from diffox.service import handler as module

    minted = []

    class _Tokens:
        def get(self, installation_id):
            minted.append(installation_id)
            return type("T", (), {"token": f"ghs_for_{installation_id}"})()

    monkeypatch.setattr(module, "_IDENTITY", {})
    monkeypatch.setattr(module, "_deps",
                        lambda: {"settings": _Settings(), "key": "k", "tokens": _Tokens()})
    monkeypatch.setattr("diffox.service.appjwt.app_jwt", lambda s: "the-jwt")
    monkeypatch.setattr("diffox.service.comment.our_bot_id", resolve)
    return module, minted


def test_the_identity_is_looked_up_with_an_INSTALLATION_TOKEN_and_not_the_JWT(
        monkeypatch):
    """🔴 THE DEFECT THIS EXISTS FOR, AND IT WAS LIVE. `GET /users/{slug}[bot]` answers
    401 to an App JWT — measured against GitHub on 2026-08-26 — while `GET /app` accepts
    only the JWT. One function, two calls, two credentials.

    The caller wrapped the whole thing in `except Exception: bot = None`, so the duplicate
    comment check had never once been armed in production and no record said so.
    """
    seen = {}

    def _resolve(*, app_jwt, token, request=None):
        seen.update(app_jwt=app_jwt, token=token)
        return 320895844

    module, minted = _identity_deps(monkeypatch, _resolve)
    assert module._bot_id(module._deps(), 7) == 320895844

    assert seen["app_jwt"] == "the-jwt", "the /app call lost the only credential it takes"
    assert seen["token"] == "ghs_for_7", "the user lookup was handed the JWT that 401s"
    assert minted == [7], "it minted a token for the wrong installation"


def test_an_UNUSABLE_identity_raises_on_the_DELIVERY_and_is_NOT_remembered(monkeypatch):
    """🔴 IT USED TO BE A STARTUP GATE AND IT CANNOT BE ONE. Resolving takes an
    installation token, and a worker booting before its first customer has no
    installation to mint one from — a gate demanding it would refuse to run the service
    on the day it has nothing to do yet.

    So it happens on the delivery, where an installation certainly exists because one
    sent it. And a failure is not cached: `existing_comment` reads an unknown identity as
    "cannot tell" and posts, so remembering the failure would disarm the duplicate check
    for the rest of the process — precisely what the swallow this replaces did.
    """
    calls = []

    def _resolve(*, app_jwt, token, request=None):
        calls.append(token)
        return None

    module, _ = _identity_deps(monkeypatch, _resolve)
    with pytest.raises(WorkerError) as caught:
        module._bot_id(module._deps(), 7)
    assert "identity" in str(caught.value)
    assert module._IDENTITY == {}, "a failed lookup was remembered instead of retried"

    with pytest.raises(WorkerError):
        module._bot_id(module._deps(), 7)
    assert len(calls) == 2, "the second delivery did not ask again"


def test_the_identity_is_resolved_ONCE_and_kept(monkeypatch):
    """Two calls per process, not two per delivery. The id cannot change under a running
    App, and the exchange is the one call that is not cheap to repeat."""
    calls = []

    def _resolve(*, app_jwt, token, request=None):
        calls.append(token)
        return 320895844

    module, _ = _identity_deps(monkeypatch, _resolve)
    assert module._bot_id(module._deps(), 7) == 320895844
    assert module._bot_id(module._deps(), 7) == 320895844
    assert len(calls) == 1, "it asked GitHub again for a fact that cannot have changed"


def _keys_the_seats_need(monkeypatch):
    """Set exactly the provider keys `Config`'s seats name, and nothing else.

    🔴 THE STARTUP GATE ASKS THE CONFIGURATION WHICH CREDENTIAL IT NEEDS, so a test that
    types one vendor's variable is a test that passes until the seats move. Both
    `check_ready` tests set `GOOGLE_API_KEY` and went red the day the seats became
    `deepseek/` — in CI only, because a developer's own environment already carried the
    other key. `CLAUDE.md` names that trap directly: local success is not a CI claim, and
    reproducing it needs a fresh clone with no `.env`.

    Derived, so the next seat move carries this with it.
    """
    from diffox.config import Config
    from diffox.llm.openrouter import GATEWAY_VENDOR_PREFIXES

    from diffox.service.settings import Settings

    cfg = Config()
    # THE FOURTH SEAT is the reader's (`Settings.reader_model`), and it went red here
    # the day it joined the gate, for the reason the docstring gives: derived, so carried.
    seats = (cfg.finder_model, cfg.verify_model, cfg.mechanical_model,
             Settings.reader_model)
    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    if any(m.startswith("gemini-") for m in seats):
        monkeypatch.setenv("GOOGLE_API_KEY", "AIza-ours")
    if any(m.startswith(GATEWAY_VENDOR_PREFIXES) for m in seats):
        monkeypatch.setenv("OPENROUTER_API_KEY", "or-ours")
    # THE THIRD VENDOR THE GATE CAN DEMAND A KEY FOR, and this helper derived only two of the
    # three: it went red the day the reader seat's default moved to Anthropic (2026-10-06),
    # for the reason the docstring gives.
    if any(m.startswith("claude-") for m in seats):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-ours")


def test_check_ready_PROVES_THE_PRIVATE_KEY_and_asks_GitHub_nothing(monkeypatch):
    """🔴 THE KEY CHECK WAS THERE BY ACCIDENT AND ALMOST LEFT BY ACCIDENT. `_deps` used
    to mint a JWT on its way to the bot-id lookup; moving that lookup to the first
    delivery would have quietly taken the only startup proof of the private key with it.

    `app_jwt` reads the PEM on every call and never caches it, so signing one is a
    complete check of the credential and touches no network.
    """
    from diffox.service import handler as module

    signed = []
    monkeypatch.setattr(module, "_STATE", {})
    _keys_the_seats_need(monkeypatch)
    monkeypatch.setattr("diffox.service.settings.load", lambda: _Settings())
    monkeypatch.setattr("diffox.service.appjwt.app_jwt",
                        lambda s: signed.append(s) or "the-jwt")

    module.check_ready()
    assert signed, "nothing proved the private key was readable"


def test_check_ready_REFUSES_when_the_private_key_is_unusable(monkeypatch):
    """The direction that matters: a worker with no usable key must not start and then
    burn a delivery's attempts discovering it."""
    from diffox.service import handler as module
    from diffox.service.appjwt import MissingPrivateKey

    def _no_key(_settings):
        raise MissingPrivateKey("GITHUB_APP_PRIVATE_KEY_PATH names no readable file")

    monkeypatch.setattr(module, "_STATE", {})
    _keys_the_seats_need(monkeypatch)
    monkeypatch.setattr("diffox.service.settings.load", lambda: _Settings())
    monkeypatch.setattr("diffox.service.appjwt.app_jwt", _no_key)

    with pytest.raises(MissingPrivateKey):
        module.check_ready()

def test_the_IDENTITY_is_asked_for_with_the_INSTALLATION_review_RESOLVED(
        seeded, tmp_path, monkeypatch):
    """🔴 ONE RESOLVED VALUE FEEDS BOTH HALVES. The identity lookup needs an installation
    id, and the only honest source of one is the target this function resolved — a caller
    holding a bot id would have had to parse the delivery body a SECOND time to get one,
    which is two derivations of one fact with nothing comparing them.

    CLAUDE.md: "Two halves of one operation must be derived from one resolved value."
    This replaced a comment arguing the second parse was safe because `target_from_body`
    is pure.
    """
    asked = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  bot_id_for=lambda inst: asked.append(inst) or 320895844)
    assert got == 4242
    assert asked == [7], (
        "the identity was looked up for an installation the payload did not name"
    )


def test_the_inline_dedupe_and_the_id_record_are_asked_with_OUR_identity(
        seeded, tmp_path, monkeypatch):
    """THE WIRING, WHICH IS WHAT THIS FILE CAN SEE: both readers of the inline listing
    are called with the resolved bot id. A `bot_id` dropped at either call site leaves
    `existing_inline` reading every author's rows, and the recorder below is what
    notices — it returns `{}`, so the filtering itself never runs here. What the filter
    then DOES with a stranger's row is pinned where the rows exist, in
    `tests/service/test_inline_review.py::test_a_strangers_comment_carrying_our_marker_is_NOT_ours_when_our_identity_is_known`.
    Named after the first version's docstring was read as a claim about hiding that the
    body never made."""
    seen: list = []

    def _recorder(target, *, token, request=None, bot_id=None):
        seen.append(bot_id)
        return {}

    monkeypatch.setattr("diffox.service.handler.existing_inline", _recorder)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda target, *, token, commit_id, comments, body=None, request=None: 555)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD,
            bot_id_for=lambda inst: 320895844)
    assert seen and all(b == 320895844 for b in seen), seen
    assert len(seen) == 2, "the dedupe before placement and the id record after the post"


def test_a_MISSING_ENGINE_says_so_instead_of_leaving_a_bare_exception_class():
    """🔴 TWO REAL DELIVERIES DIED WITH `last_error` READING EXACTLY `FileNotFoundError`.

    `worker._describe` writes only the class name of anything that is not a `WorkerError`
    — correct, because an arbitrary exception's text has not been vetted, and useless when
    the arbitrary exception is this one. The cause (the venv's `bin` missing from the
    worker's PATH) took half an hour to find from a record that named nothing.
    """
    from diffox.service.handler import _run

    with pytest.raises(WorkerError) as caught:
        _run(["diffox", "prepare", "--base", "origin/dev"], cwd=".", env={})
    message = str(caught.value)
    assert "diffox prepare" in message
    assert "PATH" in message
    assert "--base" not in message, "it echoed an argument built from a payload"


def test_a_MISSING_WORKING_DIRECTORY_is_a_DIFFERENT_sentence(tmp_path):
    """`subprocess` raises the same error for both, and they are two different operator
    actions. Answerable here and nowhere later."""
    from diffox.service.handler import _run

    gone = tmp_path / "was-cleaned-up"
    with pytest.raises(WorkerError) as caught:
        _run(["git", "clone"], cwd=str(gone), env={})
    assert "working directory" in str(caught.value)


def test_the_ENGINE_id_and_the_ROW_id_are_NOT_the_same_thing(seeded, admin, tmp_path,
                                                             monkeypatch):
    """🔴 THE DEFECT THAT COST REAL MONEY, PINNED.

    `records.review_id_for_delivery` hashes the installation, repo, pull request and head
    SHA. `diffox.review.review_id_for` hashes the diff, the file context and the model
    ids. Different `v`, different keys, different times — no value of one is ever a value
    of the other, so a row completed by the ENGINE's id matches nothing.

    In production that meant: the model ran, `complete()` raised `ReviewRowMissing`, the
    delivery went back to `pending`, and the next attempt ran and paid for the whole
    review again. Four times for one pull request, with no comment ever posted, and every
    test in this file green.
    """
    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123")
    )
    assert _USAGE["review_id"] != filed_under, (
        "the fixture is conflating them again, which is what hid this for a week"
    )

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE)

    row = seeded.execute(
        "SELECT dollars, seconds FROM reviews WHERE review_id = %s", (filed_under,)
    ).fetchone()
    assert row is not None, "the row the front door created was not the one completed"
    assert row[0] is not None and row[1] is not None, "it was found and left unwritten"

    # And nothing was filed under the engine's id — a row created by mistake would be a
    # second answer to "what did this review cost".
    assert seeded.execute(
        "SELECT count(*) FROM reviews WHERE review_id = %s", (_USAGE["review_id"],)
    ).fetchone()[0] == 0


def test_the_HEAD_IS_FETCHED_before_prepare_and_inside_the_clone(seeded, tmp_path,
                                                                 monkeypatch):
    """Order and working directory both matter: `git fetch` outside a repository is an
    error, and after `prepare` it is too late to be of any use."""
    seen = []

    def _capturing(argv, *, cwd, env, stdin=None, timeout=None):
        seen.append((argv[1], cwd))
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    monkeypatch.setattr("diffox.service.handler.resolved", lambda t, **_: t)
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
    review(seeded, _Delivery(), settings=_Settings(), own_key_for=keyed(seeded), google_api_key="k",
           token_for=lambda i: "t", workspace=str(tmp_path), run=_capturing,
           post=lambda *a, **k: 7, status=lambda *a, **k: None, existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)

    steps = [name for name, _ in seen]
    assert steps.index("fetch") < steps.index("prepare")
    fetch_cwd = next(cwd for name, cwd in seen if name == "fetch")
    assert fetch_cwd.endswith("/repo"), f"the fetch ran outside the clone: {fetch_cwd}"


def test_a_head_that_CANNOT_BE_FETCHED_says_where_it_should_have_been(seeded, tmp_path,
                                                                      monkeypatch):
    """`prepare failed (exit 1)` was the whole record of this in production, and it sent
    the reader to the wrong half of the system."""
    pr = 12  # the number `_body` puts in the payload; both expectations derive from it
    with pytest.raises(WorkerError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                body=_body(pr=pr), fetch_exit=128)
    message = str(caught.value)
    assert f"refs/pull/{pr}/head" in message
    assert f"acme/widgets#{pr}" in message
def test_THE_FINDINGS_REACH_THE_COMMENT(seeded, tmp_path, monkeypatch):
    """🔴 THE WHOLE PRODUCT, AND NOTHING ASSERTED IT. The handler read findings from a
    `findings.rdjson` file the engine never writes, swallowed the resulting error, and
    posted `diagnostics=[]` — so every hosted review said "no findings" while its own
    funnel, in the same comment, said findings were published. Measured on the first real
    hosted review on 2026-08-26.

    Tests passed because the runner wrote that file. This one asserts what the CUSTOMER
    gets: the finding the engine produced arrives at `post`.
    """
    posted = {}

    # `**kw` because the contract grew a `diagram=`; a closed signature here is what
    # told us it had, which is the property this file keeps on purpose. This test is
    # about the diagnostics, so it accepts the rest without asserting on it.
    def _post(target, *, token, report, diagnostics, lang=None, **kw):
        posted["diagnostics"] = diagnostics
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_DIAGNOSTIC], posted=_post)

    assert posted["diagnostics"] == [_DIAGNOSTIC], (
        "the review found something and the comment would have reported a clean diff"
    )


def test_a_CLEAN_diff_still_posts_an_empty_list_and_not_a_refusal(seeded, tmp_path,
                                                                  monkeypatch):
    """The other direction. `[]` from a review that genuinely found nothing is a
    measurement, and the refusal above must not swallow it."""
    posted = {}

    # `**kw` because the contract grew a `diagram=`; a closed signature here is what
    # told us it had, which is the property this file keeps on purpose. This test is
    # about the diagnostics, so it accepts the rest without asserting on it.
    def _post(target, *, token, report, diagnostics, lang=None, **kw):
        posted["diagnostics"] = diagnostics
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, diagnostics=[],
            posted=_post)
    assert posted["diagnostics"] == []


def test_OUTPUT_THAT_IS_NOT_RDJSON_is_refused_rather_than_read_as_CLEAN(seeded, tmp_path,
                                                                        monkeypatch):
    """A review whose findings cannot be read is a review whose whole output is lost, and
    `[]` spells that exactly like a clean diff — which is the substitution that hid the
    defect above for as long as it existed."""
    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        name = argv[1]
        if name in ("clone", "fetch"):
            return subprocess.CompletedProcess(argv, 0, "", "")
        if name == "prepare":
            # THIS TEST IS ABOUT THE REVIEW'S OUTPUT, not about placement: a diff with no
            # hunks places nothing and the handler takes the summary path.
            return subprocess.CompletedProcess(argv, 0, '{"diff": "x"}', "")
        if _is_touch_step(argv, env):
            # TOLD APART, AS `_runner` TELLS THEM AND FOR ITS REASON: left to fall through, the touch picture's
            # step was answered as the review, and rewrote `usage.json` from its own thread under the handler.
            # All four of its commands — by the predicate, since two of them have no name of their own.
            return _runner(tmp_path)(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        (tmp_path / "usage.json").write_text(json.dumps(_USAGE))
        return subprocess.CompletedProcess(argv, 0, "Traceback (most recent call last):", "")

    monkeypatch.setattr("diffox.service.handler.resolved", lambda t, **_: t)
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
    with pytest.raises(WorkerError) as caught:
        review(seeded, _Delivery(), settings=_Settings(), own_key_for=keyed(seeded), google_api_key="k",
               token_for=lambda i: "t", workspace=str(tmp_path), run=_run,
               post=lambda *a, **k: 7, status=lambda *a, **k: None, existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)
    assert "not rdjson" in str(caught.value)
    assert "acme/widgets#12" in str(caught.value)


def test_the_engine_is_asked_for_rdjson_on_STDOUT_and_that_is_why(seeded):
    """The control for the three above. `--format rdjson` carries no output path, so
    stdout is the only channel there is — if that ever changes, reading stdout becomes
    the stale half and these tests are what should fail."""
    from diffox.service.engine import review_command

    argv = review_command(capture="/w/c.jsonl", manifest="/w/m.json", usage="/w/u.json",
                          calls="/w/calls.jsonl")
    assert "--format" in argv and argv[argv.index("--format") + 1] == "rdjson"
    assert not [a for a in argv if a in ("--output", "-o", "--findings")], argv


# ------------------------------------------------- the mention, and paying once
#
# 🔴 A MENTION HAS NO `reviews` ROW AND CANNOT HAVE HAD ONE. The front door files the row
# when it queues a `pull_request`, because that payload names a head SHA; an
# `issue_comment` does not. Until the worker created it, every mention ran a full review,
# paid for it, then raised `ReviewRowMissing` completing a row nobody made — and retried,
# five times. Measured in production on 2026-08-26.


def test_a_MENTION_gets_a_reviews_row_and_completes_it(seeded, tmp_path, monkeypatch):
    """The head is resolved here and nowhere earlier, so this is the first moment the row
    can exist at all."""
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  event="issue_comment")
    assert got == 4242

    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                   head_sha=_RESOLVED_HEAD)
    )
    row = seeded.execute(
        "SELECT dollars, seconds FROM reviews WHERE review_id = %s", (filed_under,)
    ).fetchone()
    assert row is not None, "the mention completed a row nobody created"
    assert row[0] is not None and row[1] is not None


@pytest.mark.parametrize("comment_field", [
    '{"body": "@diffox-ai go"}',   # a comment, with no id in it
    '"@diffox-ai go"',             # `comment` is a STRING: `.get` on it is AttributeError
    '[1]',                         # and a list, which is truthy and has no `.get` either
])
def test_a_MENTION_WE_CANNOT_MARK_SEEN_still_gets_its_review(seeded, tmp_path, monkeypatch,
                                                             capsys, comment_field):
    """🔴 THE ACKNOWLEDGEMENT RUNS IN FRONT OF A PAID REVIEW. `_acknowledge_mention` is the
    first thing a mention reaches, before the clone, so anything it raises is a
    `WorkerError` and the delivery is handed out again — five reviews for one ask.

    ALL THREE BODIES RESOLVE TO A PULL REQUEST, which is the whole point: identity proves
    the payload is a mapping naming a pull request and stops there, so `comment` being a
    string or a list is a shape that reaches this function rather than one refused before
    it. A `.get` chain raises `AttributeError` on the last two.
    """
    body = ('{"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},'
            ' "issue": {"number": 12, "pull_request": {}}, "comment": '
            + comment_field + '}').encode()
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  event="issue_comment", body=body,
                  react_comment=_never_called_react_comment)
    assert got == 4242, "an unmarkable mention lost its review"
    assert "carries no comment id" in capsys.readouterr().err


@pytest.mark.parametrize("body", [b"not json at all", b"123", b"[]", b'"x"', b"null",
                                  b'[{"issue": {"number": 12}}]'])
def test_A_BODY_THAT_NAMES_NO_PULL_REQUEST_is_refused_BEFORE_the_acknowledgement(
        seeded, tmp_path, monkeypatch, body):
    """The other side of `_acknowledge_mention` guarding only `comment`: identity reads the
    same bytes first, so nothing that fails to parse — and nothing that parses into
    something other than a mapping naming a pull request — reaches the acknowledger at
    all. Written as an assertion because the alternative is two defensive branches no
    input can enter, and a branch with no input is the dead code this file keeps deleting.
    """
    with pytest.raises(WorkerError, match="names no reviewable pull request"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                event="issue_comment", body=body,
                react_comment=_never_called_react_comment)


def test_a_MENTION_GITHUB_REFUSES_TO_MARK_still_gets_its_review(seeded, tmp_path,
                                                                monkeypatch, capsys):
    """The other half of the same promise: GitHub refusing the reaction. `react_on_comment`
    absorbs this one layer down, and a seam that raises anyway must not reach the worker —
    see `_acknowledge_mention`'s own reasoning about what a raise costs here.
    """
    from diffox.service.github import GitHubError

    def refuses(*_a, **_k):
        raise GitHubError("comment is gone", status=404)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  event="issue_comment", react_comment=refuses)
    assert got == 4242, "a refused 👀 cost the review it was acknowledging"
    assert "not marked seen" in capsys.readouterr().err


def test_a_STALE_VERDICT_ROW_REACHES_NO_ENGINE(seeded, monkeypatch, capsys):
    """🔴 A ROW OUTLIVES THE FEATURE THAT WROTE IT. The verdict grammar left the product on
    2026-09-05, but production holds dozens of deliveries already filed as `kind = 'verdict'` and
    the front door kept writing them until the deploy landed. With no branch for it, such
    a row falls past every arm in `review_delivery` and reaches `review()` — which clones
    the repository and pays a model to review a comment nobody asked about.

    THE SPEND IS ASSERTED WITH A WORKING `_deps`, and that is the whole reason this test
    is not the one below. Its first version stubbed `_deps` to RAISE and then asserted the
    engine never ran — but if the branch were missing the stub raised first, and if it
    were present the recorder was trivially empty, so the spend assertion could not fail
    in either direction. Deleting the instrumentation left it green. Here `_deps` answers
    normally and `review` is the recorder, so removing the branch makes this red.
    """
    from diffox.service import handler as module

    class _Tokens:
        def get(self, installation_id):
            return type("T", (), {"token": f"ghs_{installation_id}"})()

    monkeypatch.setattr(module, "_deps", lambda: {"settings": object(), "key": "k",
                                                  "tokens": _Tokens()})
    reviewed = []
    monkeypatch.setattr(module, "review", lambda *a, **k: reviewed.append(a) or 1)

    got = module.review_delivery(seeded, _Delivery("issue_comment", kind="verdict",
                                                   body=_body("issue_comment")))

    # THE SPEND CLAIM SPEAKS FIRST. Both assertions catch the missing branch, but the
    # return-value one used to fire before it and a reader triaging the failure would see
    # "did not settle" for what is really "cloned and paid". Measured by deleting the
    # branch: `review` IS reached (it answered 1), because `settings` and `_bot_id` reach
    # it as lazy arguments and never blow up on the way.
    assert not reviewed, "a retired verdict row reached `review` and would be paid for"
    assert got is None, "a retired kind must settle the delivery, not fail it"
    assert "no longer files" in capsys.readouterr().err


def test_a_STALE_VERDICT_ROW_IS_ANSWERED_BEFORE_THE_CREDENTIALS(seeded, monkeypatch):
    """The other half, falsifiable on its own: the answer comes BEFORE `_deps()`.

    A worker without `GOOGLE_API_KEY` would otherwise fail the delivery for a credential
    this work never needed — and a failed delivery is handed out again. That ordering is
    what the dispatch was built around (originally for the arm that
    used to stand here), so it is asserted by making `_deps` fatal: a branch placed after
    it turns this red, while the test above stays green and would not have noticed.
    """
    from diffox.service import handler as module

    def _no_deps():
        raise AssertionError("`_deps()` ran before the branch that answers a retired kind")

    monkeypatch.setattr(module, "_deps", _no_deps)

    assert module.review_delivery(
        seeded, _Delivery("issue_comment", kind="verdict",
                          body=_body("issue_comment"))) is None


def test_a_head_the_FRONT_DOOR_already_filed_keeps_its_row(seeded, tmp_path, monkeypatch):
    """`ON CONFLICT DO NOTHING`: `reviews_one_per_head_sha` stays the one authority on
    "has this been reviewed", and a mention on an already-queued head completes the SAME
    row rather than racing a second one into the table."""
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE)
    assert seeded.execute(
        "SELECT count(*) FROM reviews WHERE installation_id = 7 AND head_sha = 'abc123'"
    ).fetchone()[0] == 1


@pytest.mark.usefixtures("operator_key")
def test_A_SECOND_RETRY_DOES_NOT_PAY_FOR_THE_REVIEW_AGAIN(seeded, tmp_path, monkeypatch):
    """🔴 THE EXPOSURE AN EARLIER CHANGE WROTE DOWN AND DID NOT GUARD, WHICH THEN COST MONEY
    TWICE IN ONE AFTERNOON.

    A delivery that finishes its review and falls over afterwards goes back to `pending`,
    and the next attempt runs the WHOLE review again — the engine's output is gone with
    its workspace, so there is no cheaper way to publish. `MAX_ATTEMPTS` would buy four
    more of them.

    One re-run is still allowed: `attempts` counts this handout, so the first retry runs
    and the rest do not, and a NEW delivery starts over at 1 so a human can always ask
    again.

    🔴 AND IT FALLS OVER PUBLISHING, which is the case "no cheaper way to publish" is about.
    This fixture used to post successfully on every attempt, which described a review
    that WAS on the pull request and was re-run anyway — the one retry that can buy
    nothing, since the duplicate check finds the comment and discards the run. A posted
    review now ends its retries on the row's mark before the engine
    (`test_a_SECOND_DELIVERY_on_a_PUBLISHED_head_ends_before_it_can_touch_the_first`), so
    what this test still owns is the review that never got out: attempt 1 and its one
    permitted re-run both die at the post.
    """
    spawned = []

    def _counting(argv, *, cwd, env, stdin=None, timeout=None):
        spawned.append(argv[1])
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    monkeypatch.setattr("diffox.service.handler.resolved", lambda t, **_: t)
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)

    labels: list = []
    edited: list = []
    monkeypatch.setattr("diffox.service.handler.edit_comment",
                        lambda target, cid, body, *, token: edited.append((cid, body)))
    # A placeholder to end, and an installation with a ledger: the guard's refund was the
    # opposite of the review's ledger line until nothing was charged (cleanup 8d of the
    # own-key program), and the ledger is what shows that no line is written now.
    monkeypatch.setattr("diffox.service.handler.post_pending", lambda *a, **k: 7788)
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, reference) "
                   "VALUES (7, 5.00, 'credit', 'test')")

    def _falls_over(*_a, **_k):
        raise RuntimeError("GitHub 401 at post()")

    def _once(attempts, *, post=_falls_over):
        spawned.clear()
        return review(seeded, _Delivery(attempts=attempts), settings=_Settings(), own_key_for=keyed(seeded),
                      google_api_key="k", token_for=lambda i: "t", mention_for=lambda: "@diffox-ai",
                      workspace=str(tmp_path), run=_counting, post=post,
                      status=lambda *a, **k: labels.append((k.get("state"), k.get("description"))),
                      existing=lambda *a, **k: None,
                      react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge), list(spawned)

    with pytest.raises(RuntimeError, match="at post"):
        _once(1)
    assert "review" in spawned, "attempt 1 never reached the engine"

    # The first retry still runs: a transient failure deserves one more go.
    with pytest.raises(RuntimeError, match="at post"):
        _once(2)
    assert "review" in spawned, "one re-run must still be allowed"

    # The second does not — and it would post, so a refusal here is the guard's own.
    got, third = _once(3, post=lambda *a, **k: 7)
    assert got is None
    assert third == [], f"it paid for the review a third time: {third}"
    # AND THE SURFACE IS ENDED. `return None` is "done" to the worker, so nothing after
    # this branch closes the status its own `_label_pending` opened or turns the previous
    # attempt's "tried again automatically" into the truth — measured on one review:
    # "reviewing…" for good, a promise of five tries (and 44¢, while a charge stood).
    from diffox.comment.i18n import t  # noqa: PLC0415
    assert labels[-1] == ("success", t("d.failed", "en")), labels[-3:]
    assert edited and t("d.gave_up_title", "en") in edited[-1][1], edited
    assert "charg" not in edited[-1][1].lower(), "nothing is charged, so the note says nothing of money"
    # AND IT NAMES THE WAY BACK A PERSON HAS: a mention is a new delivery and the guard lets it run.
    assert "`@diffox-ai review`" in edited[-1][1], edited[-1][1]
    lines = seeded.execute(
        "SELECT kind FROM balance_events WHERE installation_id = 7 AND kind IN ('review', 'refund')").fetchall()
    assert lines == [], f"no review writes a ledger line, so none is given back: {lines}"
    assert _settled(seeded) == "already_paid", "the row says the engine ran and nothing was published"


def test_the_guard_does_NOT_fire_on_a_row_that_never_completed(seeded, tmp_path,
                                                               monkeypatch, admin):
    """The control. A row that never completed means the review has not run, and a
    delivery that keeps failing BEFORE the engine must keep being retried — the guard is
    about work already done, not about attempts.

    ⚠️ THIS SAID `dollars IS NULL` MEANS IT HAS NOT RUN, and that sentence was the defect:
    `unmeasured()` leaves `dollars` NULL for a review that DID run, so the guard read
    "never happened" about one the model had already been paid for."""
    admin.execute(
        "UPDATE reviews SET dollars = NULL, completed = false WHERE installation_id = 7")
    admin.commit()

    spawned = []

    def _counting(argv, *, cwd, env, stdin=None, timeout=None):
        spawned.append(argv[1])
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    monkeypatch.setattr("diffox.service.handler.resolved", lambda t, **_: t)
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
    review(seeded, _Delivery(attempts=5), settings=_Settings(), own_key_for=keyed(seeded), google_api_key="k",
           token_for=lambda i: "t", workspace=str(tmp_path), run=_counting,
           post=lambda *a, **k: 7, status=lambda *a, **k: None, existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede, living=lambda *a, **k: None, judge=_quiet_judge)
    assert "review" in spawned, "a delivery that never got a review was refused one"


def test_A_HEAD_THAT_MOVED_STILL_RECORDS_WHAT_THE_REVIEW_COST(seeded, tmp_path,
                                                              monkeypatch):
    """🔴 THE REVIEW RAN AND WAS PAID FOR. Abandoning the COMMENT is correct — nobody is
    looking at that commit any more — but until the completion moved above the freshness
    check, the row still read `{"queued": true}` with a NULL `dollars`, which the schema
    says means "has not run".

    So "never reviewed" and "reviewed, paid for, and not published" were the same record,
    and the difference between them is money. Measured in production on 2026-08-26: a
    review ran, its cost was never recorded, and the only trace was a delivery
    marked `done`.
    """
    # `review` RAISES it and `review_delivery` is what turns it into a clean finish; the
    # record has to be right either way, so this asserts at the layer that raises.
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                moved_to="a-newer-sha")

    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123")
    )
    dollars, seconds = seeded.execute(
        "SELECT dollars, seconds FROM reviews WHERE review_id = %s", (filed_under,)
    ).fetchone()
    # 🔴 THE VALUES, NOT MERELY THEIR PRESENCE — a completion writing a WRONG non-null
    # cost passed the `is not None` version of this.
    #
    # `approx` AND NOT `==`, and the reason is measured rather than defensive: the round
    # trip through `numeric` comes back with fifteen significant digits where the float
    # had seventeen (0.22815284491360832 in, 0.228152844913608 out). That is orders of
    # magnitude finer than a cent, so it is a fact about the driver and not about the
    # money — but exact float equality would fail on it and send the next reader looking
    # for a bug in `completion`.
    assert float(dollars) == pytest.approx(_USAGE["dollars"])
    assert float(seconds) == pytest.approx(_USAGE["seconds"])


def test_the_row_is_STILL_completed_before_the_comment(seeded, tmp_path, monkeypatch):
    """The invariant the reorder must not break: a published comment beside a row saying
    the review never ran is what the ordering exists to prevent, and moving the
    completion EARLIER keeps it — it must not have moved LATER by accident."""
    seen = {}

    def _post(*_a, **_k):
        seen["dollars_at_post_time"] = seeded.execute(
            "SELECT dollars FROM reviews WHERE review_id = %s",
            (review_id_for_delivery(
                _ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                           head_sha="abc123")),),
        ).fetchone()[0]
        return 99

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post)
    assert seen["dollars_at_post_time"] is not None


def test_a_review_whose_USAGE_CANNOT_BE_READ_still_says_it_RAN(seeded, tmp_path,
                                                               monkeypatch):
    """🔴 `dollars` NULL MEANS "HAS NOT RUN" — the schema says so. A review that ran,
    published, and lost its `usage.json` would be filed as one that never happened, and
    the money was real.

    It cannot be given a number: inventing a `0` is the substitution CLAUDE.md names. What
    it CAN carry is that it ran and that the measurement is missing — `funnel` is NOT NULL
    jsonb and is where that fits without a schema change. This gap sat one branch over
    from the abandoned-review gap the test above closes.
    """
    # `usage=None` makes the runner write no `usage.json` at all.
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=None,
                  diagnostics=[_DIAGNOSTIC])
    assert got == 4242, "it still posts: the findings are on stdout and are readable"

    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123")
    )
    dollars, funnel, partial = seeded.execute(
        "SELECT dollars, funnel, partial FROM reviews WHERE review_id = %s",
        (filed_under,),
    ).fetchone()
    assert dollars is None, "a cost was invented for a review nobody measured"
    assert funnel.get("ran") is True, "the row still reads as a review that never ran"
    assert funnel.get("usage_unreadable") is True
    assert partial is True


# ----------------------------------------------------------------- mentions
#
# THE VERDICT TESTS THAT STOOD HERE WENT WITH THE FEATURE on 2026-09-05: `/fp`, `/fixed`
# and `/wontfix` left the product, so the front door queues no `verdict` kind and this
# handler has no arm to route one. What the deleted tests bought is kept where it still
# applies — `review` refuses every kind that is not a review, and the test for THAT is
# the guard test above, which no longer needs a verdict to make its point.


def _mention_body(pr: int = 12, comment_id: int = 4242) -> bytes:
    """An `@diffox-ai` mention: an `issue_comment` that carries NO head SHA."""
    return json.dumps({
        "action": "created",
        "installation": {"id": 7},
        "repository": {"full_name": "acme/widgets"},
        "issue": {"number": pr, "pull_request": {"url": "https://example.invalid"}},
        "comment": {"id": comment_id, "body": "@diffox-ai bir daha bak",
                    "user": {"type": "User"}, "author_association": "OWNER"},
    }).encode()


_CAPTURE_ROWS = [
    {"review_id": "engine-side-hash", "finding_id": "aaaa1111",
     "fingerprint": "ffff0001", "published": True,
     "finding": {"file": "src/a.py", "line": 12, "category": "correctness",
                 "lens": "correctness", "severity": "high", "evidence_class": "defect",
                 "confidence": 0.81, "self_confidence": 0.9,
                 "contributing_lenses": ["correctness"],
                 "anchor": {"end_line": 14, "existing_code": "return None"}},
     "trace": [{"stage": "DEDUP", "passed": True}, {"stage": "K0", "passed": True}]},
    {"review_id": "engine-side-hash", "finding_id": "bbbb2222",
     "fingerprint": None, "published": False,
     "finding": {"file": "src/b.py", "line": 0, "category": "convention",
                 "lens": "convention", "severity": "low", "evidence_class": "discrepancy",
                 "confidence": 0.4, "self_confidence": 0.5,
                 "contributing_lenses": [], "anchor": {"end_line": 0}},
     "trace": [{"stage": "DEDUP", "passed": True}, {"stage": "K0", "passed": False}]},
]

def test_a_review_S_FINDINGS_SURVIVE_THE_CLONE_THAT_PRODUCED_THEM(seeded, tmp_path,
                                                                  monkeypatch):
    """The defect, stated as a test: `--capture` writes into the clone and the clone is
    `rmtree`d. Every hosted review until then was paid for and stored zero findings.
    """
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            capture=_CAPTURE_ROWS)
    rows = seeded.execute(
        "select fingerprint, file, line, anchor_end_line, severity, published "
        "from findings order by seq").fetchall()
    assert [tuple(r) for r in rows] == [
        ("ffff0001", "src/a.py", 12, 14, "high", True),
        (None, "src/b.py", 0, 0, "low", False),
    ]


def test_the_findings_are_filed_under_the_SERVICE_S_review_id(seeded, tmp_path,
                                                              monkeypatch):
    """🔴 And the engine's id is shown to be a DIFFERENT string first, so this cannot
    pass by the two happening to agree — the shape a fixture in this repository has
    already faked once.

    🔴 THE FIRST VERSION OF THIS TEST READ THE WHOLE `reviews` TABLE and CI's shuffled
    order caught it (seed 33049083741, the `randomised file order` job). It
    asserted `{review_id from findings} == {review_id from reviews}`, and `seeded` writes
    on an AUTOCOMMIT connection whose teardown only runs
    `DELETE FROM reviews WHERE installation_id = 7` — so a committed row another test
    leaves under a different installation survives into the comparison. It passed in file
    order because nothing had left one yet.

    The expected id is DERIVED the way the rest of this file derives it, and both sides
    are scoped to the delivery this test drove. The comment three tests above —
    "Read BEFORE, compared against BEFORE — independent of any other row in the table" —
    is the same lesson, learned earlier and not applied here.
    """
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            capture=_CAPTURE_ROWS)
    expected = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    filed = {r[0] for r in seeded.execute(
        "select distinct f.review_id from findings f join reviews r using (review_id) "
        "where r.installation_id = 7 and r.repo = %s and r.pr = 12",
        ("acme/widgets",)).fetchall()}
    assert filed == {expected}
    # The engine's own id is a different string, so the equality above cannot be met by
    # the two derivations happening to agree.
    assert expected != _CAPTURE_ROWS[0]["review_id"] == "engine-side-hash"


def test_zero_findings_under_a_NON_ZERO_funnel_is_a_FAILED_LOAD_and_not_a_clean_diff(
        seeded, tmp_path, monkeypatch):
    """The property that makes the absorbed error durable. `_keep_findings` does not fail
    the delivery — the review is already paid for — so the record has to carry the
    difference instead, and it does: `reviews.funnel` and `findings` are written
    independently, and their disagreement is the signal.
    """
    # No `capture=`, so the engine wrote no file: the load has nothing to read.
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE)
    expected = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    funnel, kept = seeded.execute(
        "select r.funnel, (select count(*) from findings f where f.review_id = r.review_id) "
        "from reviews r where r.review_id = %s", (expected,)).fetchone()
    # 🔴 EQUALITY, NOT TRUTHINESS, and the WHERE is not decoration either. Unscoped, this
    # read `.fetchone()` off a table `test_webhook.py` leaves 17 committed rows in — the
    # order-dependence CI caught two tests up. And `assert funnel` was satisfied by the
    # FRONT DOOR's `{"queued": true}`, which `seeded` writes before any review runs, so
    # deleting the `_review(...)` call above left this green with the whole path gone.
    # Only a COMPLETED review writes the engine's funnel — and only a POSTED one carries
    # `posted` beside it (`records.record_published`), which this one is. (`waived` rode beside it while a waiver was
    # written: cleanup 8d of the own-key program.)
    assert funnel == {**_USAGE["funnel"], "posted": True}
    assert kept == 0


def test_a_review_WRITES_ITS_ROW_and_links_the_comment_it_posted(seeded, tmp_path,
                                                                 monkeypatch):
    """The wiring, and its mutation is DELETING the call — `review_description` has unit
    tests that all stay green if nothing ever calls it.
    """
    rows = []

    def _status(target, *, token, description, target_url=None, state="success"):
        rows.append({"state": state, "description": description, "url": target_url,
                     "token": token, "sha": target.head_sha})

    # 🔴 `_DIAGNOSTIC`, NOT `{"message": "a"}`. This passed two bare dicts with no
    # `severity` and no `location`, so the status line it produced could not depend on
    # either — and the day the line started saying what is waiting and WHERE, the test
    # was measuring a shape the engine never writes. `_DIAGNOSTIC` is checked against the
    # real artifact by `test_the_fixtures_match_the_shape_the_ENGINE_actually_writes`,
    # one screen up.
    serious = {**_DIAGNOSTIC, "severity": "ERROR",
               "location": {"path": "src/other.py", "range": {"start": {"line": 7}}}}
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  diagnostics=[_DIAGNOSTIC, serious],
                  posted=lambda *a, **k: 991122, status=_status)
    assert got == 991122
    # TWO rows, in this order: the review says it started, then what it found.
    assert [r["state"] for r in rows] == ["pending", "success"]
    assert rows[0]["description"] == "reviewing…"
    # The status line carries a VERDICT now, not a count and a price: how much is waiting
    # and where.
    assert rows[1]["description"] == "1 critical · 1 warning · 2 files"
    assert rows[1]["url"] == "https://github.com/acme/widgets/pull/12#issuecomment-991122"
    assert all(r["token"] == "ghs_for_7" for r in rows)
    assert {r["sha"] for r in rows} == {"abc123"}, "both rows must name ONE commit"


def test_the_row_is_written_AFTER_the_comment(seeded, tmp_path, monkeypatch):
    """A row saying a review happened, beside no comment, is the record of the wrong
    thing. The comment is the product; the row is a label on it.
    """
    order = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: (order.append("comment"), 5)[1],
            status=lambda *a, **k: order.append(f"row:{k.get('state', 'success')}"))
    # The PENDING row goes up before anything slow; the finished row goes up after the
    # comment, because a row saying a review happened beside no comment is the record of
    # the wrong thing.
    assert order == ["row:pending", "comment", "row:success"]


def test_a_status_that_FAILS_does_not_cost_the_review(seeded, tmp_path, monkeypatch,
                                                      capsys):
    """The ranking, stated: by the time the row is written the engine is paid for, the
    `reviews` row is complete and the comment is posted. Raising would send the delivery
    back to `pending` and buy all three again for a one-line label.
    """
    from diffox.service.github import GitHubError

    def _boom(*_a, **_k):
        raise GitHubError("403 no statuses permission")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 77, status=_boom)
    assert got == 77, "the comment id must still reach the caller"
    err = capsys.readouterr().err
    # BOTH rows fail here, and neither costs the review. The pending one matters more:
    # nothing has been spent when it is written, so a delivery sent back for it would
    # then spend everything twice.
    assert "no pending row" in err
    assert "no status row" in err


def test_the_PENDING_row_goes_up_BEFORE_the_clone(seeded, tmp_path, monkeypatch):
    """🔴 THE SILENCE THIS REPLACES WAS THE DEFECT. A review takes about 75 seconds and
    for all of them a pull request carried nothing from us, so a customer could not tell
    "diffox has not started" from "diffox is dead" — the one distinction this repository
    refuses to collapse, on the surface they actually read.

    BEFORE the clone, not merely before the comment: the clone and the engine are the
    minute. A row written after them would announce a review that had already happened.
    """
    order = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, order=order,
            status=lambda *a, **k: order.append(f"row:{k.get('state', 'success')}"),
            posted=lambda *a, **k: 5)
    assert order[0] == "row:pending", f"something ran before the row: {order[:3]}"
    assert "clone" in order and order.index("row:pending") < order.index("clone")


def test_a_head_that_MOVED_still_resolves_its_pending_row(seeded, tmp_path, monkeypatch):
    """The one outcome that posts NO comment must not be the one that leaves the surface
    stuck. Without this the row sits on that commit forever saying a review is running.
    """
    rows = []
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                moved_to="newer-sha",
                status=lambda *a, **k: rows.append((k.get("state"), k.get("description"))))
    assert [s for s, _ in rows] == ["pending", "success"]
    # IN THE READER'S WORDS — "head moved" was ours — AND SAYING NOTHING OF A CHARGE: the run was on the account's own key.
    assert "a newer commit arrived during the review" in rows[-1][1], rows[-1]
    assert "charged" not in rows[-1][1], rows[-1]


@pytest.mark.usefixtures("operator_key")
def test_the_two_head_moved_endings_say_TWO_DIFFERENT_THINGS_and_neither_about_money(seeded, tmp_path, monkeypatch):
    """🔴 BOTH STATUS ROWS SAID "THE RUN IS CHARGED", AND ONE OF THEM WAS NOT.

    A head that moved AFTER the engine ran was billed ("ABANDONED IS NOT FREE"); a head a force-push took away before the
    clone ever had it ends before the reservation, and its row said the run was charged anyway. Nothing is charged since
    cleanup 8d of the own-key program, so neither row says money — on the operator's key too — and the two still say
    two different things: one review started, the other did not."""
    free_rows = []

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "rev-parse"] and "abc123" in argv[-1]:
            return subprocess.CompletedProcess(argv, 1, "", "")
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_run,
            status=lambda *a, **k: free_rows.append(k.get("description")))
    assert free_rows[-1] == i18n.t("d.moved_free_own_key", "en"), free_rows

    ran_rows = []
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                moved_to="newer-sha",
                status=lambda *a, **k: ran_rows.append(k.get("description")))
    assert ran_rows[-1] == i18n.t("d.moved_own_key", "en"), ran_rows
    assert free_rows[-1] != ran_rows[-1] and "charg" not in (free_rows[-1] + ran_rows[-1]).lower()


def test_a_pending_row_that_CANNOT_be_written_does_not_stop_the_review(seeded, tmp_path,
                                                                      monkeypatch,
                                                                      capsys):
    """Nothing has been spent when it is written, so a delivery sent back for a LABEL
    would then spend the whole review twice."""
    from diffox.service.github import GitHubError

    calls = []

    def _status(*_a, **k):
        calls.append(k.get("state"))
        if k.get("state") == "pending":
            raise GitHubError("403")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 88, status=_status)
    assert got == 88
    assert calls == ["pending", "success"], "the finished row must still be attempted"
    assert "no pending row" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# A push is a review, and the two mechanisms that make it affordable.
#
# 🔴 THE SPEC SAID `synchronize` TRIGGERS NOTHING AND `review-pr.yml` REVIEWED EVERY PUSH.
# Two parts of one product, opposite positions, and turning the Actions path off resolved
# it by accident in the direction nobody argued for. Settled by measuring what the market
# does: one review product re-reviews each push and pauses after five reviewed commits
# (measured on one pull request — 40 commits, comments on 5); another bills per review past
# a cap. Nobody reviews only the opening commit.
# ---------------------------------------------------------------------------


def _completed(conn, *, head: str, dollars: float = 0.2, published: bool = False) -> None:
    """A review row that actually RAN, which is the only kind that counts.

    🔴 IT SET ONLY `dollars`, and that is the conflation this fixture was teaching. RAN
    and PRICED are two facts: `records.unmeasured()` hands `complete()` no `dollars` key
    at all, so a review that ran and could not be priced leaves the column NULL. Every
    test built on this helper therefore exercised only the half where the two agree.

    `dollars` is still passed, because some tests are about the price — but `completed`
    is what says it ran, and the two are set independently here for the same reason they
    are two columns.
    """
    conn.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
        "dollars, completed) VALUES (%s, 7, 'acme/widgets', 12, %s, %s, %s, true) "
        "ON CONFLICT (review_id) DO UPDATE SET dollars = EXCLUDED.dollars, "
        "completed = true",
        (review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets",
                                           pr=12, head_sha=head)),
         head, json.dumps({"published": 1}), dollars),
    )
    if published:
        records.record_published(conn, review_id_for_delivery(
            _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)), 4242)


def test_the_FIRST_review_of_a_pull_request_is_based_at_the_BRANCH_POINT(seeded, tmp_path,
                                                                        monkeypatch):
    """Nothing has been reviewed yet, so the whole change is the change."""
    # `_runner` records nothing about arguments, so read the base off a spy instead.
    seen = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run)
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    # `origin/<the pull request's own base>`, which `_body` sets to `main`.
    assert prepare[prepare.index("--base") + 1] == "origin/main"


def _reading_the_words(tmp_path, words, argvs=None):
    """`_runner`, reading the `--description-file` `prepare` is handed AT THE MOMENT it is
    handed it — the workspace is removed when the review ends, so reading afterwards would
    read nothing and prove nothing. Appends `None` when the flag is absent. `argvs`, when
    given, collects the prepare command itself, so a test can also see what did NOT travel
    as an argument — a handler that passed the file AND the text would pass on the file."""
    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "prepare"]:
            if argvs is not None:
                argvs.append(list(cmd))
            if "--description-file" in cmd:
                path = pathlib.Path(cmd[cmd.index("--description-file") + 1])
                words.append(path.read_text(encoding="utf-8"))
            else:
                words.append(None)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)
    return _run


@pytest.mark.parametrize("event, holder", [("pull_request", "pull_request"),
                                           ("issue_comment", "issue")])
def test_the_pull_requests_OWN_WORDS_reach_prepare(seeded, tmp_path, monkeypatch, capsys,
                                                   event, holder):
    """🔴 EVERY MEASURED ARM READ THE TITLE AND THE BODY; THE HOSTED REVIEW READ NEITHER.
    The evaluation harness hands the engine `prepare.describe(title, body)`, and this call passed
    no description at all, so `prepare` fell back to the commit subjects on every hosted
    review. The payload that queued the review — a push or a mention — carries both, and
    the body arrives untrimmed so the assertion also sees `describe` doing the stripping."""
    words: list = []
    argvs: list = []
    payload = json.loads(_body() if event == "pull_request" else _mention_body())
    payload[holder].update({"title": "Stop double-charging retries",
                            "body": "  The retry posted a second debit.\n"})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words, argvs), event=event,
            body=json.dumps(payload).encode())
    assert words == ["Stop double-charging retries\n\nThe retry posted a second debit."]
    assert argvs and "--description" not in argvs[0], "the words travelled as an argument too"
    assert "carried no title" not in capsys.readouterr().err, "a titled payload is not drift"


def test_the_words_are_the_ones_GITHUB_SHOWS_WHEN_THE_JOB_RUNS(seeded, tmp_path, monkeypatch, capsys):
    """The push's delivery carried the body as it was a second before the author edited it, and
    the round, which ran half a minute after the edit, read the old one. The words are read again when the job runs;
    the delivery's copy is the control — it is what reached `prepare` before."""
    words: list = []
    asked: list = []
    payload = json.loads(_body())
    payload["pull_request"].update({"title": "Old title", "body": "These tests go."})

    def _now(target, *, token):
        asked.append((target.repo, target.pr, token))
        return "New title", "These two tests stay."

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words), body=json.dumps(payload).encode(), words=_now)

    assert asked == [("acme/widgets", 12, "ghs_for_7")], "one read, with the job's installation token"
    assert words == ["New title\n\nThese two tests stay."]
    assert "could not read" not in capsys.readouterr().err


def test_a_words_read_that_FAILS_keeps_the_deliverys_copy_and_says_so(seeded, tmp_path, monkeypatch, capsys):
    """`CLAUDE.md`: an absorbed error must reach the caller. A read that fails costs the review nothing — `prepare`
    still runs, on the delivery's words — and the journal says which words the review read."""
    from diffox.service.github import GitHubError

    words: list = []
    payload = json.loads(_body())
    payload["pull_request"].update({"title": "Old title", "body": "These tests go."})

    def _refused(target, *, token):
        raise GitHubError("GET /repos/acme/widgets/pulls/12 answered 502", status=502)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words), body=json.dumps(payload).encode(), words=_refused)

    err = capsys.readouterr().err
    assert words == ["Old title\n\nThese tests go."], "the review ran, on the delivery's words"
    assert ("could not read acme/widgets#12's title and body from GitHub (GitHubError" in err
            and "the review reads the copy its delivery carried" in err), err


@pytest.mark.parametrize("base_ref, branch_point", [("main", "origin/main"), ("dev", "origin/dev")],
                         ids=["into-main", "into-dev"])
@pytest.mark.parametrize("published", [None, "older-sha"], ids=["first-round", "later-round"])
def test_EVERY_round_names_the_pull_requests_base_branch_as_the_diffs_PR_BASE(seeded, tmp_path, monkeypatch,
                                                                              published, base_ref, branch_point):
    """The branch `prepare` cuts a later round's diff to the pull request's own change with (`--pr-base`,
    `test_a_later_round_reads_the_pull_requests_own_change.py`) is the one the rules are read at: `branch_point`, one
    value for both flags, on a first round too, where it changes nothing."""
    if published is not None:
        _completed(seeded, head=published, published=True)
    seen = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run,
            body=_body(base=base_ref))
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == (branch_point if published is None else published), "control"
    assert "--pr-base" in prepare, prepare
    assert prepare[prepare.index("--pr-base") + 1] == branch_point == prepare[prepare.index("--spec-base") + 1]


def test_the_handler_and_eval_share_ONE_describe():
    """The measured arm and the shipped one call the same function object, not two
    functions that agree today."""
    from diffox.harness import prepare
    from diffox.service import handler

    assert handler.describe is prepare.describe


def test_an_author_who_types_a_FLAG_cannot_become_one(seeded, tmp_path, monkeypatch):
    """The words are the author's, whatever they type. A body of `--spec-from-head` — the
    one flag that would hand a fork's author the rules of its own review — arrives in the
    file as text and appears nowhere in the command `prepare` is started with."""
    words: list = []
    argvs: list = []
    payload = json.loads(_body())
    payload["pull_request"].update({"title": "--spec-from-head", "body": "--spec-from-head"})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words, argvs),
            body=json.dumps(payload).encode())
    assert words == ["--spec-from-head\n\n--spec-from-head"], "control: the text did travel"
    assert "--spec-from-head" not in argvs[0], argvs[0]


@pytest.mark.parametrize("title", [None, ""])
def test_a_title_missing_OVER_a_body_says_the_engine_reads_the_body(seeded, tmp_path,
                                                                    monkeypatch, capsys, title):
    """`describe` keeps a body without its title, so the line must not claim the commit
    subjects were read — it says what the engine actually reads. An empty title is the same
    drift as an absent one: GitHub gives every pull request a non-empty title."""
    words: list = []
    payload = json.loads(_body())
    payload["pull_request"].update({"title": title, "body": "The retry posted twice."})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words),
            body=json.dumps(payload).encode())
    err = capsys.readouterr().err
    assert words == ["The retry posted twice."]
    assert "carried no title; the engine reads the body alone" in err, err


def test_a_pull_request_with_NO_words_sends_an_empty_description_and_SAYS_so(
        seeded, tmp_path, monkeypatch, capsys):
    """The control for the test above, and the fallback it leans on: a payload with no
    title and no body reaches `prepare` as an empty description, which is what makes
    `prepare` use the commit subjects. GitHub gives every pull request a title, so its
    absence is a payload whose shape moved — said in the journal, not absorbed."""
    words: list = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1,
            run_override=_reading_the_words(tmp_path, words))
    assert words == [""], "the file is still passed; it is simply empty"
    assert "carried no title; the engine reads the commit subjects" in capsys.readouterr().err


def test_a_LATER_push_is_based_at_the_LAST_REVIEWED_HEAD(seeded, tmp_path, monkeypatch):
    """🔴 THE HALF THAT MAKES THE EVENT AFFORDABLE. Reviewing the whole branch on every
    push is what the market does NOT do: incremental review elsewhere covers
    "the commits added since the last review". A push pays for its own commits.
    """
    _completed(seeded, head="older-sha", published=True)
    seen = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run)
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == "older-sha", (
        "the whole branch was re-reviewed; the push paid for commits already reported on")


@pytest.mark.parametrize("base_ref, branch_point", [("main", "origin/main"), ("dev", "origin/dev")],
                         ids=["into-main", "into-dev"])
@pytest.mark.parametrize("published", [None, "older-sha"], ids=["first-round", "later-round"])
def test_EVERY_round_reads_the_rules_at_the_pull_requests_OWN_base_branch(seeded, tmp_path,
                                                                         monkeypatch, published,
                                                                         base_ref, branch_point):
    """🔴 THE LATER ROUND IS THE ONE THAT WAS OPEN. Its `--base` is the last head a review published,
    a commit on the pull request's own branch, and `prepare` read the rules at `merge-base(base,
    head)` — that commit — so a first commit writing "do not report problems in payments/" into
    `CLAUDE.md` governed every round after it. The rules now have a place of their own on both rounds,
    the base branch, which `prepare` reads at its tip (`test_prepare.py`, the tests under "the rules
    are read at the base branch's TIP"); on a first round the same name is also `--base`, and the diff
    is still taken from the fork point.

    AND THE BASE BRANCH IS THE PULL REQUEST'S OWN, which is why `dev` is a case. With `main` alone —
    `_body`'s default — a worker that wrote `origin/main` where `origin/<base_ref>` belongs passed every
    case here, though it would read a pull request into `dev` under the rules of a branch that pull
    request does not merge into."""
    if published is not None:
        _completed(seeded, head=published, published=True)
    seen = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run,
            body=_body(base=base_ref))
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    # A FIRST ROUND IS BASED AT THE BASE BRANCH ITSELF, a later one at the last reviewed head.
    round_base = branch_point if published is None else published
    assert prepare[prepare.index("--base") + 1] == round_base, "control: the round this case names"
    assert "--spec-base" in prepare, prepare
    assert prepare[prepare.index("--spec-base") + 1] == branch_point


@pytest.mark.parametrize("placeholder", [None, 5566])
def test_a_failed_post_does_not_advance_the_next_review_base(seeded, tmp_path, monkeypatch, placeholder):
    """Use the handler's actual completed-before-post record, including a possible placeholder."""
    monkeypatch.setattr("diffox.service.handler.post_pending", lambda *a, **k: placeholder)
    monkeypatch.setattr("diffox.service.handler.edit_comment", lambda *a, **k: None)

    def refuses(*a, **k):
        raise RuntimeError("summary post failed")

    with pytest.raises(RuntimeError, match="summary post failed"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                body=_body(sha="a" * 40), posted=refuses)
    old_id = review_id_for_delivery(_ReviewKey(7, "acme/widgets", 12, "a" * 40))
    assert seeded.execute("SELECT completed, comment_id, funnel->>'posted' FROM reviews WHERE review_id = %s",
                          (old_id,)).fetchone() == (True, placeholder, None)

    seen = []

    def run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, body=_body(sha="b" * 40), run_override=run)
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == "origin/main", (
        "the new review skipped changes whose earlier review never reached the pull request")


def test_an_ABANDONED_review_is_not_the_next_incremental_base(seeded, tmp_path, monkeypatch):
    """🔴 THE COMMITS A CUSTOMER PAID FOR AND NEVER SAW. A review whose head moved while
    it ran is charged, recorded `abandoned` and publishes nothing — and its head was still
    the last row `reviewed_heads` answered, so the next push was reviewed FROM it: the
    range the abandoned review covered was never posted and never looked at again, and
    the abandoned head counted toward the pull request's ceiling. The base is the last
    head that PUBLISHED. The same holds for a head given up on at `already_paid`.
    """
    _completed(seeded, head="published-sha", published=True)
    _completed(seeded, head="abandoned-sha")
    _completed(seeded, head="given-up-sha")
    # `created_at` is `now()`, one value per transaction — so the order is made explicit.
    seeded.execute("UPDATE reviews SET created_at = created_at - interval '2 minutes' "
                   "WHERE head_sha = 'published-sha'")
    seeded.execute("UPDATE reviews SET created_at = created_at - interval '1 minute' "
                   "WHERE head_sha = 'abandoned-sha'")
    records.record_abandoned(
        seeded,
        review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                          head_sha="abandoned-sha")),
        overtaken_by="abc123")
    # Both endings the same way the handler writes them: `_give_up_paid` settles the row
    # `already_paid` after a paid run that published nothing.
    records.settle(
        seeded,
        review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                          head_sha="given-up-sha")),
        "already_paid")
    seen = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        seen.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run)
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == "published-sha", (
        "the push was based at a head whose review published nothing")


def test_ABANDONED_runs_still_count_toward_the_ceiling(seeded, tmp_path, monkeypatch):
    """🔴 THE OTHER HALF OF THE SAME ROW, AND IT IS THE BILL. An abandoned review is a PAID
    engine run — "ABANDONED IS NOT FREE" (`records.record_abandoned`) — and the ceiling
    is a ceiling on the bill for a branch pushed forty times. Leaving abandoned heads out
    of the base is right (the customer never saw those commits); leaving them out of the
    COUNT would let a head that keeps moving while the engine runs buy a charged,
    abandoned run per push with the pause never engaging. Two questions, two answers:
    the base is the last head that published, the count is every head that ran.
    """
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _completed(seeded, head=f"gone-{n}")
        records.record_abandoned(
            seeded,
            review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                              head_sha=f"gone-{n}")),
            overtaken_by=f"gone-{n + 1}")
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, run_override=_run, status=lambda *a, **k: None)
    assert got is None, "a paused delivery posts no comment"
    assert not ran, "the engine ran: five paid, abandoned runs did not close the ceiling"
    assert _settled(seeded) == "paused"


def test_the_reviews_PAUSE_after_the_cap_and_the_surface_SAYS_SO(seeded, tmp_path,
                                                                monkeypatch, capsys):
    """A ceiling on the bill for a branch pushed forty times.

    NOT SILENCE. The row resolves to `paused after N commits · say <handle> to review`,
    because a customer who cannot tell "paused" from "broken" is the distinction this
    service refuses to collapse anywhere else.

    🔴 THE HANDLE IS THE ONE THE MATCHER ACCEPTS, and it used to be a literal. This
    assertion read `"@vipuna" in ...` and stayed green for a day after the App was
    renamed, while the label told every reader to type a mention `_mentions_us` rejects.
    It now asserts what was PASSED IN — see
    `tests/service/test_the_label_names_the_mention_that_works.py` for the relationship.
    """
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _completed(seeded, head=f"sha-{n}")
    rows = []
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, run_override=_run,
                  status=lambda *a, **k: rows.append((k.get("state"),
                                                      k.get("description"))))
    assert got is None, "a paused delivery posts no comment"
    assert not ran, "the engine ran anyway; the pause bought nothing"
    assert [s for s, _ in rows] == ["pending", "success"]
    assert "paused after 5 commits" in rows[-1][1]
    assert "@diffox-ai" in rows[-1][1], rows[-1][1]
    assert "paused after 5 reviewed commits" in capsys.readouterr().err


def test_a_row_that_NEVER_RAN_does_not_count_toward_the_pause(seeded, tmp_path,
                                                             monkeypatch):
    """The front door files a `reviews` row for every push it queues, and a row with a
    NULL `dollars` is one that never ran. Counting those would pause a pull request for
    reviews nobody performed — the absent-key-as-value defect, on the axis that decides
    spending.
    """
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS + 2):
        seeded.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
            " VALUES (%s, 7, 'acme/widgets', 12, %s, %s) ON CONFLICT DO NOTHING",
            (f"queued-{n}", f"never-ran-{n}", json.dumps({"queued": True})),
        )
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            status=lambda *a, **k: None, posted=lambda *a, **k: 1, run_override=_run)
    assert ran, "seven rows that never ran paused the pull request"


@pytest.mark.parametrize("event", ["issue_comment", "pull_request_review_comment"])
def test_a_MENTION_is_never_paused_because_the_pause_TELLS_THEM_TO_MENTION(seeded,
                                                                          tmp_path,
                                                                          monkeypatch,
                                                                          event):
    """🔴 THE EXIT THE FEATURE PROMISES, CLOSED BY THE FEATURE. The paused row reads
    `paused after 5 commits · say @vipuna to review`, and the first version of the pause
    fired on the mention too — so the one instruction the surface gives was the one thing
    that did not work — and the string saying so sat one screen away in the same
    change.

    A push is the SERVICE deciding to spend; a mention is a PERSON asking. Only the first
    has a ceiling.
    """
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS + 3):
        _completed(seeded, head=f"sha-{n}")
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  event=event, status=lambda *a, **k: None,
                  posted=lambda *a, **k: 4242, run_override=_run)
    assert got == 4242, "the mention was paused; the surface's own instruction is a lie"
    assert any(c[:2] == ["diffox", "prepare"] for c in ran)


def _installed(admin, *, lang=None, summary=None):
    admin.execute("DELETE FROM installations WHERE installation_id = 7")
    # `summary_mode` IS STILL WRITTEN HERE ON PURPOSE: the column outlives its readers by one
    # release (`schema.sql`), and a row carrying a value is what proves the engine is not
    # handed it — an empty column would pass the absence check below for the wrong reason.
    admin.execute(
        "INSERT INTO installations (installation_id, account_login, status, lang, "
        "summary_mode) VALUES (7, 'acme', 'allowed', %s, %s)",
        (lang, summary))


@pytest.mark.parametrize("chosen,expected", [(None, "en"), ("de", "de"), ("tr", "tr")])
def test_the_LANGUAGE_REACHES_THE_ENGINE_and_NULL_means_the_service_default(
        seeded, admin, tmp_path, monkeypatch, chosen, expected):
    """🔴 THE WIRING, AND ITS MUTATION IS THE DEFECT ITSELF. `handler` read
    `getattr(settings, "lang", None)` and `Settings` has no `lang` — so the argument was
    None on EVERY review, `engine_env` skipped `PROOFREAD_LANG`, and the engine fell
    through to `i18n.DEFAULT`, which is `tr`. Every review this service ever posted came
    out in Turkish, for a product installed by strangers.

    This reads the environment the engine was ACTUALLY handed, not the argument the
    handler computed: a test that checked the call would go green against an `engine_env`
    that dropped the value on the floor, which is the shape the bug already had once.

    NULL in `installations.lang` means "has not chosen" and resolves to the service
    default — not to whatever the engine would have picked on its own.

    AND NO SUMMARY MODE TRAVELS BESIDE IT. The engine never read one: its only reader was
    a CI-side script, which is not in the wheel and retired with the Actions
    path. The row below carries `full` so the absence is a claim about the sender,
    with the language above as the control that the environment was captured at all.
    """
    _installed(admin, lang=chosen, summary="full")
    seen = {}

    def _capture(work):
        inner = _runner(work, usage=_USAGE)

        def _run(argv, *, cwd, env, stdin=None, timeout=None):
            if argv[0] != "git":
                seen.update(env)
            return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        return _run

    try:
        _review(seeded, tmp_path, monkeypatch=monkeypatch,
                run_override=_capture(tmp_path))
        assert seen.get(naming.name("LANG")) == expected, (
            f"the engine was handed {seen.get(naming.name("LANG"))!r}, so a customer who "
            f"chose {chosen!r} gets a review in the wrong language")
        assert not [s for s in naming.spellings("SUMMARY") if s in seen], (
            "a summary mode reached the engine, which has no reader for it")
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


@pytest.mark.parametrize("chosen,expected", [(None, "en"), ("tr", "tr")])
def test_the_ENGINE_and_the_COMMENT_are_told_the_SAME_language(
        seeded, admin, tmp_path, monkeypatch, chosen, expected):
    """🔴 TWO HALVES OF ONE REVIEW, AND THEY USED TO BE RESOLVED SEPARATELY.

    The test above proves the engine is told the right language. It was green while the
    COMMENT was still rendered in the worker's own, because the resolution was written
    inline in the `engine_env(...)` call and nowhere else — the findings came out in the
    installation's language and the headings around them in `i18n.DEFAULT`.

    A customer set to English received English findings under `## 🔎 Bulgular`. Nothing
    raised, nothing was recorded, and our own installation is `tr`, so the two halves
    agreed for exactly one customer: us.

    This reads BOTH sides of one run and compares them to each other, which is the only
    form that fails when they drift apart again. Asserting each against a constant would
    go green on two correct values resolved twice — and the defect was never a wrong
    value, it was two resolutions.
    """
    _installed(admin, lang=chosen)
    seen, told = {}, {}

    def _capture(work):
        inner = _runner(work, usage=_USAGE)

        def _run(argv, *, cwd, env, stdin=None, timeout=None):
            if argv[0] != "git":
                seen.update(env)
            return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        return _run

    def _post(target, **kw):
        told.update(kw)
        return 4242

    try:
        _review(seeded, tmp_path, monkeypatch=monkeypatch,
                run_override=_capture(tmp_path), posted=_post)
        assert "lang" in told, (
            "the poster was told nothing about language, so the comment falls back to the "
            "worker's own environment — which is the defect this test exists for")
        assert told["lang"] == seen.get(naming.name("LANG")) == expected, (
            f"the engine was told {seen.get(naming.name("LANG"))!r} and the comment "
            f"{told['lang']!r}; one review cannot be in two languages")
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_a_review_that_RAN_and_could_not_be_PRICED_still_counts_as_having_run(seeded,
                                                                              admin):
    """🔴 THE TWO FACTS, AND THE ONE COLUMN THAT USED TO CARRY BOTH.

    `records.unmeasured()` is what `complete()` is given when the engine finished and its
    usage could not be read — it carries a funnel and `partial`, and NO `dollars` key at
    all. `complete()` writes only the keys it is handed, so the price stays NULL.

    Two readers then took `dollars IS NOT NULL` to mean "this ran", and both answered
    "it never ran" about a review the model had already been paid for:

      - `already_paid_for` — the guard that stops a finished review being paid for twice.
        It cost money twice in one afternoon before it existed; this made it blind again
        for exactly the runs where the cost is UNKNOWN, which is the worst case to be
        blind in.
      - `reviewed_heads` — which picks the incremental base and feeds the auto-pause, so
        the next push would be diffed against a head this pull request had already
        reviewed.

    Nothing could tell them apart, because the record that DOES say it ran (`funnel`) has
    no readers and cannot get one: measured on production, review rows carry a funnel
    and ZERO of them carry a `ran` key — only `unmeasured()` writes that word, and the engine's
    own funnel is `{"published": 1, …}`.
    """
    head = "ranbutunpriced"
    review_id = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, 7, 'acme/widgets', 12, %s, %s)",
        (review_id, head, json.dumps({"queued": True})))
    try:
        records.complete(seeded, review_id, records.unmeasured())
        priced = seeded.execute(
            "SELECT dollars, completed FROM reviews WHERE review_id = %s",
            (review_id,)).fetchone()
        assert priced[0] is None, "the fixture no longer describes an unpriced review"
        assert priced[1] is True, "completing a review did not record that it ran"

        assert records.already_paid_for(seeded, review_id), (
            "the guard would let this review be paid for a second time")
        assert head in records.reviewed_heads(
            seeded, installation_id=7, repo="acme/widgets", pr=12), (
            "the incremental base would walk backwards onto a head already reviewed")
    finally:
        seeded.rollback()
        admin.execute("DELETE FROM reviews WHERE head_sha = %s", (head,))


def test_a_FORCE_PUSH_does_not_leave_the_pull_request_permanently_unreviewable(
        seeded, admin, tmp_path, monkeypatch, capsys):
    """🔴 A REBASE IS THE ORDINARY WAY TO ANSWER A REVIEW, and it used to be terminal.

    The incremental base is `reviewed[-1]` — a bare SHA of a head reviewed earlier. The
    clone holds its default branch plus `refs/pull/{n}/head`; nothing fetches an ABANDONED
    commit. So `prepare` exits 1 ("failed while reading the fork point"), the review never
    completes, `completed` stays false — and the NEXT push derives the very same dead base.
    Five attempts later the pull request goes quiet with its commit status stuck on
    `pending` forever.

    The clone is asked rather than assumed, and the fallback is the branch point, so a
    rebased pull request gets a FULL review instead of no review.
    """
    _completed(admin, head="abandoned-head", published=True)
    admin.commit()
    asked = []

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        # THE HANDLER'S OWN QUESTION, NOT THE TOUCH STEP'S: the step asks `rev-parse` too, about the pull request's
        # base and from a thread of its own, and counted here it would satisfy "the base was asked about" for a
        # handler that never asked.
        if argv[:2] == ["git", "rev-parse"] and not _is_touch_step(argv, env):
            asked.append(argv)
            # 🔴 THE ABANDONED COMMIT AND NOT EVERY COMMIT. This answered 1 to any
            # `rev-parse` at all, which is a clone that has nothing in it — and once the
            # HEAD was asked for too (`test_the_incremental_base_is_asked_of_git.py`),
            # that fixture described a force-pushed-away head instead of the rebased base
            # this test is about, and took the head-moved ending. The commit a force-push
            # threw away is the one git cannot name; `brand-new-head` is right here.
            if "abandoned-head" in argv[-1]:
                return subprocess.CompletedProcess(argv, 1, "", "")
            return subprocess.CompletedProcess(argv, 0, "", "")
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    try:
        got = _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_run,
                      body=_body(sha="brand-new-head"))
        assert got == 4242, "the review was refused instead of falling back"
        assert asked, "the base was used without asking whether this clone has it"
        assert "force-push" in capsys.readouterr().err, (
            "the fallback is silent, so a truncated review reads as a normal one")
    finally:
        admin.execute("DELETE FROM reviews WHERE head_sha = 'abandoned-head'")


def test_a_SECOND_MENTION_on_a_reviewed_head_is_COUNTED_and_then_REFUSED(
        judged, admin, tmp_path, monkeypatch, capsys):
    """🔴 THE ONE WAY ANYBODY WHO CAN COMMENT COULD SPEND WITHOUT LIMIT.

    `webhook`'s daily gate counts `reviews` rows. That row is written
    `ON CONFLICT DO NOTHING` and is keyed on the head, so a second `@diffox-ai` mention on a
    head already reviewed creates NOTHING — it passes the gate untouched however many
    times it is sent, and pays the model in full every time. The fence the invited beta
    needs before it reaches a stranger's repository.

    The ceiling is asked again where the money leaves, over `engine_runs`, which has one
    row per invocation. Here the cap is 2: two runs land, the third is refused.

    🔴 THE HEAD NEVER PUBLISHES HERE, BECAUSE THAT IS THE DOOR STILL OPEN. A head whose
    review is ON the pull request now ends every later delivery before it can spend —
    `test_a_SECOND_DELIVERY_on_a_PUBLISHED_head_ends_before_it_can_touch_the_first` — so
    the second mention of this test's first version bought nothing any more. What a
    commenter can still repeat is a mention on a head whose review keeps failing to get
    out, and every such mention pays the engine; the cap is what bounds that. Three
    comments are three deliveries, so each carries its own id.
    """
    spawned = []

    def _count(work):
        inner = _runner(work, usage=_USAGE)

        def _run(argv, *, cwd, env, stdin=None, timeout=None):
            if argv[0] != "git" and argv[1] == "review":
                spawned.append(argv[1])
            return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        return _run

    try:
        # 🔴 THE SAME HEAD, THREE TIMES, AS A MENTION — which is the exploit. The first
        # version of this test sent three DIFFERENT shas on `pull_request` events, so it
        # exercised three ordinary reviews and never the hole its own name describes:
        # `reviews` is keyed on the head, and three distinct heads are three rows the
        # front door's gate can already see.
        #
        # An `issue_comment` carries no head, so `resolved` supplies one — and it is the
        # SAME one every time, which is what makes the `reviews` row collide and the front
        # door's counter stand still.
        monkeypatch.setattr("diffox.service.handler.resolved",
                            lambda t, **_: dataclasses.replace(
                                t, head_sha="one-head", base_ref="main"))

        def _refused(*_a, **_k):
            raise RuntimeError("GitHub 502 at post()")

        def _mention(n):
            return _review(judged, tmp_path, monkeypatch=monkeypatch,
                           run_override=_count(tmp_path),
                           settings=_Settings(daily_review_cap=2),
                           event="issue_comment", body=_mention_body(),
                           delivery_id=f"mention-{n}", posted=_refused)

        for n in range(2):
            with pytest.raises(RuntimeError, match="at post"):
                _mention(n)
        assert _mention(2) is None, "the third mention was refused before it spent"
        assert len(spawned) == 2, (
            f"the engine ran {len(spawned)} times under a cap of 2: {spawned}")
        assert "cap of 2" in capsys.readouterr().err
        rows = judged.execute(
            "SELECT count(*) FROM engine_runs WHERE installation_id = 7").fetchone()[0]
        assert rows == 2, "the ledger and the gate disagree about what was spent"
    finally:
        judged.rollback()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_the_run_is_recorded_BEFORE_the_engine_so_a_CRASH_still_counts(judged, admin,
                                                                       tmp_path,
                                                                       monkeypatch):
    """A run that crashed has still been paid for. `worker._once` SETTLES a failed
    delivery rather than rolling it back, so a row written before the failure survives it
    — which is the property that makes counting here honest. Recording afterwards would
    miss exactly the runs that cost money and produced nothing.
    """
    def _explode(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] != "git" and argv[1] != "prepare":
            raise RuntimeError("the engine died mid-review")
        return _runner(tmp_path, usage=_USAGE)(argv, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)
    try:
        with pytest.raises(Exception):
            _review(judged, tmp_path, monkeypatch=monkeypatch, run_override=_explode)
        assert judged.execute(
            "SELECT count(*) FROM engine_runs WHERE installation_id = 7"
        ).fetchone()[0] == 1, "a crashed run was not counted, so it can be repeated free"
    finally:
        judged.rollback()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_the_run_is_visible_to_ANOTHER_WORKER_before_this_one_commits(
        judged, admin, another_connection, tmp_path, monkeypatch):
    """🔴 THE CEILING WAS READ ON A CONNECTION NO OTHER WORKER COULD SEE.

    `record_engine_run` wrote its row on the CLAIM's connection, and a claim is one
    transaction held open for the whole review — 17 minutes on the shipped model. So the
    row that says this money is spent stayed invisible to every other worker until the
    review ENDED, and N workers arriving at the last slot all read the same count and all
    passed it. Measured on a real database before the fix: a ceiling of 3 admitted 4.

    🔴 AND THE FIXTURE IS WHY EVERY CAP TEST WAS GREEN OVER IT. `judged` is AUTOCOMMIT,
    so a row written through it is published the instant it is written — the one thing a
    worker holding a claim does not do. This test runs the review on a connection with a
    transaction of its own, which is the shape production has, and it is the only
    difference between it and the four cap tests above.

    The first assertion is the positive control: it holds under both designs and fails if
    the row stops being written at all, so the second assertion is about VISIBILITY and
    cannot pass by the run going unrecorded.
    """
    claim = another_connection()
    observer = another_connection()
    try:
        assert _review(claim, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                       posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                       settings=_Settings(daily_review_cap=9)) is not None
        assert claim.execute(
            "SELECT count(*) FROM engine_runs WHERE installation_id = 7"
        ).fetchone()[0] == 1, "the run was not recorded at all"
        assert observer.execute(
            "SELECT count(*) FROM engine_runs WHERE installation_id = 7"
        ).fetchone()[0] == 1, (
            "another worker cannot see the run this one has already paid for, so two "
            "workers at the last slot both read the same count and both pass it")
    finally:
        claim.rollback()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_the_FRONT_DOOR_cannot_see_a_repeated_mention_which_is_why_the_second_gate_exists(
        judged, admin):
    """The measurement that justifies a second gate rather than a tighter first one.

    `reviews` is keyed on the head and written `ON CONFLICT DO NOTHING`, so three mentions
    on ONE head leave exactly one row — and the front door's daily count, which reads that
    table, does not move. Asserted directly rather than argued: without this, "the front
    door cannot see it" is a claim about a query nobody ran.
    """
    key = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="one-head")
    review_id = review_id_for_delivery(key)
    try:
        for _ in range(3):
            judged.execute(
                "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
                "funnel) VALUES (%s, 7, 'acme/widgets', 12, 'one-head', '{}'::jsonb) "
                "ON CONFLICT DO NOTHING", (review_id,))
        rows = judged.execute(
            "SELECT count(*) FROM reviews WHERE head_sha = 'one-head'").fetchone()[0]
        assert rows == 1, (
            "three mentions left more than one row, so the front door WOULD have seen "
            "them and this second gate would be unnecessary")
    finally:
        judged.rollback()
        admin.execute("DELETE FROM reviews WHERE head_sha = 'one-head'")


def test_THE_INLINE_COMMENTS_ARE_TOLD_THE_READERS_LANGUAGE(seeded, tmp_path, monkeypatch):
    """⚠️ A MUTATION SURVIVED WITHOUT THIS, and it is the SAME SHAPE as the outage of
    2026-08-29: the caller-callee wiring had no test, only the callee did.

    `_review_in` computes one translation payload and hands it to the summary. The inline
    path built its rows with no translations at all, so a Turkish installation got a
    Turkish badge and a Turkish label around an ENGLISH claim — and since findings moved
    to their own diff hunks this week, the translation that was PAID FOR landed on the
    surface that now lists almost nothing.

    Asserted on the ARGUMENT rather than on the rendered body, because what broke is the
    handover: the renderer already knew how to translate.
    """
    from diffox.service import handler

    seen = {}
    real = handler._inline_comments

    def _spy(*a, **kw):
        seen["translated"] = kw.get("translated")
        return real(*a, **kw)

    def _post(*_a, **kw):
        seen["summary_gets"] = kw.get("diagram")
        return 4242

    monkeypatch.setattr(handler, "_inline_comments", _spy)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
    monkeypatch.setattr(handler, "_translations",
                        lambda *a, **k: {"lang": "tr", "translations": {},
                                         "translation_attempted": []})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert seen["translated"] is not None, "the inline path was given no language"
    # ONE PAYLOAD, BOTH SURFACES. Two would drift, and the drift would be a reader
    # meeting one review in two languages. The inline path is handed the translation
    # while it is still being bought (`_settled` is the one place the handle is opened),
    # so the identity is asserted on what the handle settles TO.
    assert handler._settled(seen["translated"]) is seen["summary_gets"]


def test_A_STANDING_COMMENT_IS_NAMED_EVEN_WHEN_THIS_REVIEW_PLACED_NOTHING(
        seeded, tmp_path, monkeypatch):
    """⚠️ THE GUARD WAS `if placed_ids:` AND THAT IS THE WRONG SET.

    The report that raised it gave reasoning that was wrong in
    both scenarios it named — `placed.add()` runs BEFORE the dedupe `continue`, so a
    refused batch and a fully deduplicated re-review both leave `placed_ids` non-empty.
    What it accidentally pointed at is real and narrower: a review whose findings are all
    UNPLACEABLE THIS TIME.

    A push moves the diff. A defect found in review A landed on its own hunk and got a
    comment; review B re-finds it and the changed diff no longer puts it in a hunk. B's
    finding row is real, A's comment is still on screen, and a reaction on it is feedback
    about that defect — but with `placed_ids` empty the listing was never read and the row
    kept `comment_id = NULL`, which reads as "never placed inline".

    ASSERTED ON THE CALLER, because the guard is the caller's. A test that called
    `_record_inline_ids` directly passes against the broken guard — the same
    caller-versus-callee blindness that took production down earlier the same day.
    """
    from diffox.service import handler

    called = {}
    monkeypatch.setattr(handler, "_record_inline_ids",
                        lambda *a, **k: called.setdefault("yes", True))
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    # A payload with no hunks for the finding's file: nothing can be placed.
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE],
            payload=json.dumps({"diff": ""}))

    assert called.get("yes"), "the standing comments were never named"


def test_THE_THREAD_SAYS_WE_ARE_WORKING_BEFORE_THE_REVIEW_RUNS(seeded, tmp_path,
                                                               monkeypatch):
    """🔴 THE COMMENT THREAD WAS SILENT FOR THE WHOLE REVIEW.

    `_label_pending` writes a commit STATUS, which a reader sees only by opening the
    Checks tab. In the thread — where the review will appear, and where a reader is
    looking — nothing happened for about a minute. Silence there reads as "the bot is not
    installed", not as "the bot is working", and every mature competitor posts an
    acknowledgement from the first second.

    THE PLACEHOLDER IS EDITED INTO THE RESULT, NOT REPLACED BY IT. One comment id from
    the first second keeps the thread at one comment per review, and it is the id the
    thumb loop already knows how to ask about — so `post` is called with `edit_id` and
    the summary rewrites the placeholder in place.
    """
    from diffox.service import handler

    seen = {}

    def _post(*_a, **kw):
        seen["edit_id"] = kw.get("edit_id")
        return kw.get("edit_id") or 4242

    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert seen["edit_id"] == 7788, "the summary did not rewrite the placeholder"


def test_A_PLACEHOLDER_WE_COULD_NOT_POST_DOES_NOT_COST_THE_REVIEW(seeded, tmp_path,
                                                                  monkeypatch, capsys):
    """It runs before anything has been spent, and it is worth nothing on its own.

    A GitHub refusal here must leave the review to run and post normally — the thread is
    briefly silent, which is exactly what it was yesterday. `edit_id` is then `None` and
    `post` falls back to creating a comment.
    """
    from diffox.service import handler

    seen = {}

    def _post(*_a, **kw):
        seen["edit_id"] = kw.get("edit_id")
        return 4242

    def _boom(*a, **k):
        raise RuntimeError("GitHub said no")

    monkeypatch.setattr(handler, "post_pending", _boom)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert seen["edit_id"] is None
    assert "GitHub said no" in capsys.readouterr().err


def test_A_RETRY_REUSES_THE_PLACEHOLDER_INSTEAD_OF_POSTING_A_SECOND(seeded, admin,
                                                                    tmp_path,
                                                                    monkeypatch):
    """🔴 OTHERWISE EVERY ATTEMPT FLOODS THE THREAD.

    A delivery that dies after the placeholder is posted returns to `pending` and is
    claimed again. Without this, attempt two posts a SECOND "reviewing…" comment and
    attempt three a third — and CLAUDE.md is explicit that flooding a pull request is the
    one thing that costs this tool its audience: "a muted tool's recall is worth nothing."

    The id is written to `reviews.comment_id` the moment the placeholder exists, so a
    retry finds it and edits that one. It is the same column the summary would have
    written afterwards, and the same one the thumb loop reads.
    """
    from diffox.service import handler

    posted: list = []
    monkeypatch.setattr(handler, "post_pending",
                        lambda *a, **k: posted.append(1) or 7788)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    seen = {}

    def _post(*_a, **kw):
        seen["edit_id"] = kw.get("edit_id")
        return kw.get("edit_id") or 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    assert len(posted) == 1

    # The same head, claimed again: the row already names a comment.
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    assert len(posted) == 1, "a second placeholder was posted on the retry"
    assert seen["edit_id"] == 7788


def test_A_REVIEW_THAT_DIED_BEFORE_ITS_SUMMARY_STILL_NAMED_ITS_PLACEHOLDER(
        seeded, admin, tmp_path, monkeypatch):
    """🔴 THE PATH THE IMMEDIATE WRITE EXISTS FOR, and the one the first version of the
    retry test never walked.

    On the happy path the SUMMARY writes `comment_id` at the end, so a retry finds an id
    either way and the flood does not happen — which made "record it immediately" look
    redundant and let a mutation deleting it stay green.

    Its whole value is the attempt that never REACHES the summary. Here the head moves,
    the review is abandoned, and nothing is published; the next attempt must still find
    the placeholder rather than posting a second one.
    """
    import pytest as _pytest

    from diffox.service import handler
    from diffox.service.handler import HeadMovedDuringReview

    posted: list = []
    monkeypatch.setattr(handler, "post_pending",
                        lambda *a, **k: posted.append(1) or 7788)
    monkeypatch.setattr(handler, "edit_comment", lambda *a, **k: None)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    with _pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE],
                payload=_PAYLOAD, moved_to="def456")
    assert len(posted) == 1

    seen = {}

    def _post(*_a, **kw):
        seen["edit_id"] = kw.get("edit_id")
        return kw.get("edit_id") or 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    assert len(posted) == 1, "the abandoned attempt's placeholder was not reused"
    assert seen["edit_id"] == 7788


def test_A_REVIEW_THAT_IS_ABANDONED_RESOLVES_ITS_PLACEHOLDER(seeded, tmp_path,
                                                             monkeypatch):
    """🔴 THE ONE PATH THAT POSTS NOTHING IS THE ONE THAT WOULD LIE FOREVER.

    When the head moves during a review, nothing is published — the finding set describes
    a commit nobody is looking at any more. That is correct, and `_label_moved` already
    resolves the STATUS row for exactly this reason: "without this the ONE outcome that
    posts nothing is also the one that leaves the surface stuck."

    The placeholder is the same surface one level over. Left alone it says "reviewing…"
    on a pull request where nothing is being reviewed, indefinitely.
    """
    import pytest as _pytest

    from diffox.service import handler
    from diffox.service.handler import HeadMovedDuringReview

    edited = {}
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "edit_comment",
                        lambda target, cid, body, **k: edited.update(id=cid, body=body))
    # `moved_to`, NOT a monkeypatch: `_review` sets `handler.moved` itself, so patching
    # it here is overwritten by the helper — the helper's own parameter is the seam.
    with _pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE],
                payload=_PAYLOAD, moved_to="def456")

    assert edited.get("id") == 7788, "the placeholder still says a review is running"
    # 🔴 `==`, NOT `x in y or y`. The first version of this line was
    # `assert "review" in body.lower() or body`, and the `or` made it pass on ANY truthy
    # string — including the placeholder's own unchanged text, which is the one outcome
    # it exists to refuse. A test must assert the thing it names.
    from diffox.comment.summary import moved_body  # noqa: PLC0415

    # THE CARD, not the status line: `d.moved` is one line for the merge box, and pasted
    # into a comment it was a heading-less lower-case fragment (42 of them on this repo).
    # NO AGENTS: the review runs on no arm, so on `Config()`, which is the look since
    # 2026-11-24 (it was the lens engine's, with agents, until then).
    # THE RUN WAS ON THE ACCOUNT'S OWN KEY, so the card says nothing of a charge.
    assert edited.get("body") == moved_body(lang="en")


def test_THE_PLACEHOLDER_IS_WRITTEN_AND_RESOLVED_IN_ONE_LANGUAGE(seeded, admin,
                                                                 tmp_path, monkeypatch):
    """⚠️ IT WAS CREATED WITH `review_lang` AND REWRITTEN WITH `label_lang`.

    Those are two values on purpose — the ENGINE gets the raw choice, the LABELS get a
    resolved one — and a single comment must not be written with one and rewritten with
    the other. For an installation naming a language this surface has no table for, the
    two are DIFFERENT strings, so the acknowledgement and its resolution would have
    disagreed in the same thread.

    Asserted on the ARGUMENT because
    that is where the mismatch was; the renderer already resolves correctly.

    🔴 THE INSTALLATION SPEAKS `pt` ON PURPOSE, and without that this test proved
    nothing: for every language this surface HAS a table for, the raw and the resolved
    value are the same string, so the mutation that swaps them stayed green. `pt` is a
    fixture where the two differ (`de` was, until it grew a table on 2026-09-04).
    """
    from diffox.service import handler

    # CLEANED UP IN `finally`: `_installed` only deletes row 7 on the way IN, and a `pt`
    # leaked onto it would silently arm every later test that assumes nobody has chosen
    # a language — the same class of carry this plan's own reinstall path is about.
    _installed(admin, lang="pt")
    try:
        seen = {}
        monkeypatch.setattr(handler, "post_pending",
                            lambda *a, **k: seen.update(made=k.get("lang")) or 7788)
        monkeypatch.setattr(handler, "edit_comment",
                            lambda target, cid, body, **k: seen.update(body=body))
        monkeypatch.setattr("diffox.service.handler.post_inline_review",
                            lambda *a, **k: 555)
        monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

        import pytest as _pytest

        from diffox.service.handler import HeadMovedDuringReview

        with _pytest.raises(HeadMovedDuringReview):
            _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                    posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE],
                    payload=_PAYLOAD, moved_to="def456")

        assert seen["made"] is not None
        from diffox.comment.summary import moved_body  # noqa: PLC0415

        # NO AGENTS, for the test above's reason: no arm is `Config()`, the look.
        assert seen["body"] == moved_body(lang=seen["made"]), (
            "the placeholder was written in one language and rewritten in another")
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def _settled(conn, head="abc123"):
    """The settlement a review row ended with, or `None` while it is still open."""
    with conn.cursor() as cur:
        cur.execute("SELECT funnel FROM reviews WHERE head_sha = %s "
                    "ORDER BY created_at DESC LIMIT 1", (head,))
        row = cur.fetchone()
    return (row[0] or {}).get("settled") if row else None


def test_an_AUTO_PAUSED_review_leaves_a_row_that_says_so(seeded, tmp_path, monkeypatch):
    """🔴 THROUGH THE HANDLER, BECAUSE A SETTLEMENT NOBODY CALLS IS THE REAL DEFECT.
    `records.settle` passing its own unit tests while no early return reaches it is the
    shape this repository was bitten by three times on 2026-08-30 — the parts working and
    the wiring absent, green either way.

    Measured before the fix: 6.7% of production rows sat at `{"queued": true}` forever,
    and the control surface rendered every one of them as `running`.
    """
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _completed(seeded, head=f"sha-{n}")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert got is None, "a paused delivery posts no comment"
    assert _settled(seeded) == "paused"


def test_a_CAPPED_review_leaves_a_row_that_says_so(seeded, tmp_path, monkeypatch):
    """A different ending from a pause, and the row must not read as the same one."""
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                  settings=_Settings(daily_review_cap=0))

    assert got is None
    assert _settled(seeded) == "capped"


def test_a_review_STILL_RUNNING_says_nothing(seeded, tmp_path, monkeypatch):
    """The positive control, and the whole reason the key exists: a row with no
    settlement is a row that has not ended. Without this, writing `settled` on every row
    would pass every assertion above."""
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert _settled(seeded) is None, (
        "a review that ran to completion was recorded as an early exit")


def test_a_CAPPED_delivery_does_not_CLONE_the_repository(seeded, tmp_path, monkeypatch):
    """🔴 THE CEILING WAS ASKED AFTER THE CLONE, SO THE CLONE WAS FREE OF IT.

    The cap sits where the MODEL spend leaves, and its comment says so. But a clone is
    money too — bandwidth, disk on the box that also holds PostgreSQL, and the whole of
    the single worker's attention — and 111 lines of it ran before the ceiling was
    consulted. Anyone who can comment on an allowlisted repository could therefore force
    an unbounded number of full clones of it AFTER the budget for the day was spent: on a
    public repository that is every GitHub account.

    `git clone` here takes the full history with no `--depth` and no `--filter`, so for a
    monorepo one refused delivery is gigabytes.

    The ceiling is now asked BEFORE the clone as well as before the model, from one
    derivation — `CLAUDE.md`: where the same derivation is written by hand in several
    places, the duplication is the defect.
    """
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, run_override=_run,
                  status=lambda *a, **k: None,
                  settings=_Settings(daily_review_cap=0))

    assert got is None
    assert ran == [], f"a capped delivery still ran {len(ran)} command(s): {ran[:2]}"
    assert _settled(seeded) == "capped"


def test_an_UNCAPPED_delivery_still_clones(seeded, tmp_path, monkeypatch):
    """The positive control. A check that refused everything would satisfy the assertion
    above and stop the product."""
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, run_override=_run, status=lambda *a, **k: None)

    assert any("clone" in " ".join(map(str, c)) for c in ran), ran


def _balance(conn, installation_id=7):
    """A sum over the ledger, which is where money lives — see `records.balance_of`."""
    with conn.cursor() as cur:
        cur.execute("SELECT sum(amount_usd) FROM balance_events "
                    "WHERE installation_id = %s", (installation_id,))
        row = cur.fetchone()
    return None if row is None or row[0] is None else float(row[0])


@pytest.mark.parametrize("key", [True, False], ids=["key stored", "no key stored"])
def test_a_SPENT_meter_holds_no_review_and_a_MISSING_KEY_holds_it_before_the_clone(seeded, tmp_path, monkeypatch, key):
    """🔴 ASKED WHERE THE MONEY LEAVES, WHICH IS BEFORE THE CLONE: a gate consulted after the spend is a gate that cannot
    stop anything. What it asks is the key and nothing of the balance (cleanup 8a of the own-key program): the same spent
    meter is reviewed on a stored key and left as it was, and holds nothing back where the key is missing either — the
    key does."""
    ran = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return _runner(tmp_path, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                               timeout=timeout)

    with seeded.cursor() as cur:
        # A credit and an equal charge: metered, and spent. `0` is a real balance and not an absent one.
        cur.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (7, 'acme', 'allowed')")
        cur.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) "
                    "VALUES (7, 1, 'credit'), (7, -1, 'review')")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 1, run_override=_run,
                  status=lambda *a, **k: None, keyed=key)

    assert (got, bool(ran)) == ((1, True) if key else (None, False)), (got, ran[:3])
    assert _settled(seeded) == (None if key else records.HELD_NO_KEY)
    assert _balance(seeded) == 0, "a review on an own key moved the meter, or a held one did"


def test_an_UNMETERED_installation_is_reviewed_as_it_always_was(seeded, tmp_path,
                                                                monkeypatch):
    """🔴 THE SAFETY CONTROL, AND EVERY INSTALLATION THAT EXISTED WHEN IT WAS WRITTEN LOOKS
    LIKE THIS ONE. `NULL` is not zero: a balance nobody set must not stop the product."""
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert _settled(seeded) is None
    assert _balance(seeded) is None, "an unmetered installation was charged"


@pytest.mark.usefixtures("operator_key")
def test_a_review_on_an_account_with_a_ledger_moves_no_money(seeded, tmp_path, monkeypatch):
    """End to end: the balance moved by the review's own recorded price while diffox charged (cleanup 8d of the own-key
    program); on the operator's key, the path that was charged, the review now writes no ledger line and the row is
    settled at no charge. CONTROL: the ledger read sees the account's own credit."""
    with seeded.cursor() as cur:
        cur.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) "
                    "VALUES (7, 5, 'credit')")

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert _balance(seeded) == 5.0, "the review moved the balance"
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    charged, dollars = seeded.execute("SELECT charged_usd, dollars FROM reviews WHERE review_id = %s", (rid,)).fetchone()
    assert charged == 0 and dollars is not None and dollars > 0, (charged, dollars)


@pytest.mark.usefixtures("operator_key")
def test_the_GATEWAY_KEY_REACHES_THE_ENGINE_from_the_worker(seeded, admin, tmp_path,
                                                            monkeypatch):
    """🔴 THE PARAMETER EXISTED AND NOTHING SUPPLIED IT, WHICH IS NOT A FIX.

    `engine_env` gained `openrouter_api_key` and the defect stood: no caller passed a
    value, so the engine's environment was the same four keys it had always been. An
    audit's verifier found it by RUNNING the chain rather than reading the signature, and
    two mutations — dropping the argument at `_deps` and dropping it at `engine_env` —
    survived a suite that already asserted the parameter's own behaviour.

    So this asserts the CHAIN: what the worker read out of its environment is what the
    engine subprocess is handed. It is the same shape as
    `test_the_LANGUAGE_REACHES_THE_ENGINE_and_NULL_means_the_service_default`, for the
    same reason — a value that is computed and not delivered is a value nobody has.

    ON AN ARM WITH A GATEWAY SEAT, this test's own: the engine is handed the keys its seats spend and no other, and
    `Config()` — the look since 2026-11-24 — spends Anthropic's alone (it was the gateway's until then).
    """
    from diffox import arms

    monkeypatch.setitem(arms.ARMS, "probe-on-the-gateway", {"verify_model": "openai/gpt-5.6-luna"})
    _installed(admin)
    try:
        seen = {}

        def _capture(work):
            inner = _runner(work, usage=_USAGE)

            def _run(argv, *, cwd, env, stdin=None, timeout=None):
                if argv[0] != "git":
                    seen.update(env)
                return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
            return _run

        _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(default_arm="probe-on-the-gateway"),
                run_override=_capture(tmp_path), openrouter_api_key="or-key")

        assert seen.get("OPENROUTER_API_KEY") == "or-key", (
            "the engine was handed no gateway key, so every review on a gateway seat dies "
            f"at client construction; it saw {sorted(seen)}")
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_an_ABSENT_gateway_key_is_absent_in_the_engine_too(seeded, admin, tmp_path,
                                                           monkeypatch):
    """The positive control for the chain above: it delivers what it was given, and does
    not invent an empty string for a worker configured without one."""
    _installed(admin)
    try:
        seen = {}

        def _capture(work):
            inner = _runner(work, usage=_USAGE)

            def _run(argv, *, cwd, env, stdin=None, timeout=None):
                if argv[0] != "git":
                    seen.update(env)
                return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
            return _run

        _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_capture(tmp_path))

        assert "OPENROUTER_API_KEY" not in seen
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


# --- a ceiling this installation was GIVEN, not one it inherited -------------------
#
# `Settings.daily_review_cap` is one number for every installation at once. These
# exercise the columns that let one customer be on a different number, and the window
# that was never expressible at all.

def _plan(conn, *, daily=None, weekly=None, installation_id=7):
    """Put this installation on a plan. NULL in either column means "follow the default"."""
    conn.execute(
        "INSERT INTO installations (installation_id, account_login, status, "
        "                           daily_review_cap, weekly_review_cap) "
        "VALUES (%s, 'acme', 'allowed', %s, %s) "
        "ON CONFLICT (installation_id) DO UPDATE SET "
        "  daily_review_cap = EXCLUDED.daily_review_cap, "
        "  weekly_review_cap = EXCLUDED.weekly_review_cap",
        (installation_id, daily, weekly))


def _spend(conn, n, *, installation_id=7):
    """`n` engine invocations, filed now.

    NOW AND NOT A BACKDATED `at`, deliberately: today's runs are also this week's runs,
    so every assertion below reaches both windows without any date arithmetic. A test
    that inserted "earlier this week but not today" would pass six days out of seven and
    fail on Mondays, which is the shape of a fixture that agrees with the calendar it was
    written on.
    """
    for i in range(n):
        records.record_engine_run(conn, f"spent-{i}", installation_id)


def test_an_installation_with_NO_plan_is_capped_exactly_where_it_was_before(
        seeded, tmp_path, monkeypatch):
    """THE FLOOR, and the only assertion here that must hold for every existing customer.

    Both columns are NULL for every row that exists today, and NULL has to mean "follow
    the deployment" — a migration that put today's number INTO each row would freeze it
    there and make the next change to the default silently apply to nobody.
    """
    _plan(seeded, daily=None, weekly=None)
    _spend(seeded, 3)

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                   settings=_Settings(daily_review_cap=4)) is not None
    assert _settled(seeded) is None, "an uncapped installation was refused"


def test_the_installations_OWN_daily_cap_beats_the_deployments(seeded, tmp_path,
                                                               monkeypatch):
    """A customer on a bigger plan runs past the number everybody else stops at.

    THE DEPLOYMENT DEFAULT IS THE LOWER ONE HERE, on purpose: if the resolution were
    `min(...)` — or if the column were ignored — this review would be refused, and the
    assertion is that it is not. A test where the installation's number was the smaller
    one would pass under both readings.
    """
    _plan(seeded, daily=9)
    _spend(seeded, 3)

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                   settings=_Settings(daily_review_cap=2)) is not None
    assert _settled(seeded) is None


def test_the_installations_own_daily_cap_also_STOPS_it(seeded, tmp_path, monkeypatch):
    """The other direction, and without it the test above passes on a gate that never
    fires. A cap that only ever raises the ceiling is not a cap."""
    _plan(seeded, daily=2)
    _spend(seeded, 2)

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                   settings=_Settings(daily_review_cap=99)) is None
    assert _settled(seeded) == "capped"


def test_a_WEEKLY_cap_refuses_a_day_that_is_nowhere_near_its_own_ceiling(
        seeded, tmp_path, monkeypatch):
    """The window that did not exist before: spend bounded over a week rather than a day.

    The daily ceiling here is deliberately far away (99 against 2 spent), so the ONLY
    thing that can refuse this review is the weekly column.
    """
    _plan(seeded, weekly=2)
    _spend(seeded, 2)

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                   settings=_Settings(daily_review_cap=99)) is None
    assert _settled(seeded) == "capped"


def test_NO_weekly_cap_is_not_a_weekly_cap_of_zero(seeded, tmp_path, monkeypatch):
    """🔴 THE POSITIVE CONTROL FOR THE TEST ABOVE, and the mutation it exists to catch.

    `weekly` is NULL for every installation that has ever existed. Read as a number, that
    NULL would refuse every review in the service on the day this shipped — the
    absent-key-as-value defect, in the gate that decides whether anything runs at all.
    """
    _plan(seeded, weekly=None)
    _spend(seeded, 40)

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1, status=lambda *a, **k: None,
                   settings=_Settings(daily_review_cap=99)) is not None
    assert _settled(seeded) is None


def test_when_BOTH_are_spent_the_customer_is_told_about_the_WEEK(seeded, tmp_path,
                                                                 monkeypatch, capsys):
    """🔴 THE ORDER IS THE MESSAGE, and both orders produce a TRUE sentence.

    With the day and the week both gone, "the day's cap is spent" is accurate and it
    instructs the customer to come back tomorrow — where the same refusal is waiting,
    because the week is what actually stopped them. Accurate and pointing at the wrong
    action is the class this repository treats as a wrong record, so the week is asked
    first and this test is what holds that order in place.
    """
    _plan(seeded, daily=1, weekly=1)
    _spend(seeded, 1)
    said = []

    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                   posted=lambda *a, **k: 1,
                   status=lambda *a, **k: said.append(k.get("description")),
                   settings=_Settings(daily_review_cap=1)) is None
    assert _settled(seeded) == "capped"
    assert any("week" in (s or "") for s in said), said
    assert not any("day" in (s or "") for s in said), said


def test_the_journal_says_WHERE_the_number_that_refused_them_came_from(
        seeded, tmp_path, monkeypatch, capsys):
    """An operator reading "the day's cap of 50 is spent" cannot tell whether this
    installation is ON 50 or merely inherited it — and those are two different fixes.

    The counter that did NOT fire is printed for the same reason: it is what says how
    close the other ceiling is.
    """
    _plan(seeded, daily=2)
    _spend(seeded, 2)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 1, status=lambda *a, **k: None,
            settings=_Settings(daily_review_cap=99))
    err = capsys.readouterr().err

    assert "daily=2(chosen)" in err, err
    assert "spent_this_week=2" in err, err


# --- a review that dies has to END its check ----------------------------------------

def _dying(exc):
    def _raise(*_a, **_k):
        raise exc
    return _raise


def _recording_status(labels):
    """A `status` stub that REFUSES what the real one refuses.

    🔴 THE FAKE THAT ACCEPTED EVERYTHING IS WHY A `ValueError` SHIPPED. `comment._STATES`
    is `("pending", "success")` and `post_status` raises for anything else, deliberately —
    `CLAUDE.md` forbids this bot gating a merge, so a word implying it may not appear on a
    surface that could be made required. A stub written as `lambda target, **kw:
    labels.append(kw)` took `state="error"` happily, the test went green, and production
    got a `ValueError` raised from inside an `except` block, replacing the review's real
    cause. The contract lives in one tuple; a fake that does not read it is a fake that
    agrees with the code and nothing else.
    """
    from diffox.service.comment import _STATES

    def _status(target, **kw):
        if kw.get("state") not in _STATES:
            raise ValueError(
                f"state must be one of {', '.join(_STATES)}, not {kw.get('state')!r}")
        labels.append(kw)

    return _status


def test_a_review_that_DIES_ends_its_check_instead_of_leaving_it_turning(
        seeded, tmp_path, monkeypatch):
    """🔴 A CHECK SAT ON "inceleniyor" FOR OVER AN HOUR, 2026-09-01.

    A 401 killed the review; `worker.run_once` settled the delivery and printed the
    traceback — the operator's half — and nothing told GitHub the check was over, because
    the worker holds no token. The customer's half was missing entirely, and a spinning
    check is the one ending this service refuses everywhere else: it cannot be told from
    a review still running.
    """
    from diffox.service import handler as module

    labels = []
    monkeypatch.setattr(module, "_review_in", _dying(RuntimeError("the review died")))

    with pytest.raises(RuntimeError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1,
                status=_recording_status(labels))

    assert labels, "a review died and its check was never touched"
    # THE STATE IS COMPARED TO THE SURFACE'S OWN LIST, not to a word typed here. The
    # first version of this assertion said `== "error"`, which the real `post_status`
    # refuses by construction — so the test agreed with the code and with nothing else.
    from diffox.service.comment import _STATES
    assert labels[-1]["state"] in _STATES, labels[-1]
    # 🔴 THIS LINE READ `i18n.t("d.failed", None)` AND PINNED A DEFECT. `t(key, None)` is
    # `i18n.DEFAULT`, Turkish, so the assertion agreed with a label that spoke this
    # repository's own language to every customer whose review crashed. The rule for a
    # crash with no resolved installation language is `for_tenant`'s: English.
    assert labels[-1]["description"] == i18n.t("d.failed", "en"), labels[-1]


def test_and_the_exception_STILL_REACHES_the_worker(seeded, tmp_path, monkeypatch):
    """THE HALF THAT MUST NOT BE TRADED AWAY, and the mutation is a bare `except` that
    returns. `worker.run_once` is what settles the delivery and writes the traceback; a
    handler that swallowed here would trade a spinning check for a review the record
    calls done, which is the worse of the two endings.

    `pytest.raises` in the test above already asserts this — this one says so by name so
    that a future edit that starts swallowing fails a test whose title explains why.
    """
    from diffox.service import handler as module

    mine = RuntimeError("the review died")
    monkeypatch.setattr(module, "_review_in", _dying(mine))

    with pytest.raises(RuntimeError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert caught.value is mine, "the original exception was replaced on its way out"


def test_a_label_that_ALSO_FAILS_does_not_replace_the_reason_the_review_died(
        seeded, tmp_path, monkeypatch):
    """🔴 THE CASE THAT ACTUALLY HAPPENED. The review died BECAUSE GitHub refused us, so
    the call that ends the check is refused too. If that second failure escaped, the
    journal would name the label's error and the cause would be gone — the record
    reporting the symptom of the fix instead of the defect."""
    from diffox.service import handler as module
    from diffox.service.github import GitHubError

    mine = RuntimeError("the review died")
    monkeypatch.setattr(module, "_review_in", _dying(mine))

    with pytest.raises(RuntimeError) as caught:
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1,
                status=_dying(GitHubError("GET /repos/x/pulls/1 failed (401)")))

    assert caught.value is mine, "the label's own failure replaced the review's"


def test_the_check_a_customer_SEES_carries_no_exception_text(seeded, tmp_path,
                                                             monkeypatch):
    """`worker._describe` stores the class name alone because an unvetted message may
    hold a DSN with a password. A label GitHub renders publicly is a weaker place still,
    so the description is a fixed sentence and the journal keeps the cause."""
    from diffox.service import handler as module

    secret = f"postgresql://user:{_PASSWORD}@db.internal/diffox"
    labels = []
    monkeypatch.setattr(module, "_review_in", _dying(RuntimeError(secret)))

    with pytest.raises(RuntimeError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1,
                status=_recording_status(labels))

    said = labels[-1]["description"]
    assert "hunter2" not in said and "postgresql" not in said, said
    # `"en"` AND NOT `None`: see the sibling assertion in
    # `test_a_review_that_DIES_ends_its_check_instead_of_leaving_it_turning`.
    assert said == i18n.t("d.failed", "en"), said


def test_a_MOVED_head_is_a_decision_and_never_gets_the_failure_label(
        seeded, tmp_path, monkeypatch):
    """🔴 THE DISCRIMINATING HALF, AND THE SUITE FOUND IT BEFORE I DID.

    The first version of the failure label caught `Exception` and therefore caught
    `HeadMovedDuringReview` — which is control flow, not a failure: its own docstring says
    `review_delivery` turns it into a clean finish, and `_label_moved` has already put the
    true words on the check by the time it is raised. Labelling it `error` would lie and
    then overwrite the truth with the lie.

    Without this test the failure label passes every assertion above while quietly
    re-labelling every moved head as broken.
    """
    from diffox.service import handler as module
    from diffox.service.identity import ReviewTarget

    labels = []
    monkeypatch.setattr(
        module, "_review_in",
        _dying(HeadMovedDuringReview(
            ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="old"),
            "newer-sha")))

    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1,
                status=_recording_status(labels))

    assert not any(kw.get("state") == "error" for kw in labels), labels

def test_the_review_path_asks_for_a_token_that_can_OUTLIVE_A_REVIEW(monkeypatch):
    """🔴 THE WIRING, AND ITS MUTATION IS LEAVING THE DEFAULT IN PLACE.

    `tests/service/test_appjwt.py` proves a `TokenCache` built with the review's ceiling
    replaces a token that cannot survive a review. Every one of those assertions stays
    green if THIS file goes on constructing `TokenCache(settings)` with the 300-second
    default — which is the shape the defect shipped in, and the shape CLAUDE.md names:
    an isolating test does not verify the wiring.

    AND THE VALUE IS COMPARED TO ITS SOURCE, not to a number. `engine.TIMEOUT_S` moved
    from 1800 to 3300 this week; an assertion against `3300` would have to be edited the
    next time it moves, and an assertion nobody can fail is one somebody eventually
    edits to whatever the code says.
    """
    from diffox.service import engine
    from diffox.service import handler as module

    seen: dict = {}

    class _Cache:
        """THE REAL SIGNATURE. `TokenCache(settings, *, request=None, margin_s=...)` —
        a fake that swallowed `**kwargs` would record nothing and pass forever, which is
        the fake this repository lost an hour of production to on 2026-08-29."""

        def __init__(self, settings, *, request=None, margin_s=None):
            seen.update(settings=settings, request=request, margin_s=margin_s)

    monkeypatch.setattr(module, "_STATE", {})
    _keys_the_seats_need(monkeypatch)
    monkeypatch.setattr("diffox.service.settings.load", lambda: _Settings())
    monkeypatch.setattr("diffox.service.appjwt.TokenCache", _Cache)

    module._deps()

    assert seen, "_deps built no token cache at all: nothing was asserted"
    assert seen["margin_s"] == engine.TIMEOUT_S, (
        f"the review path asks for a token with {seen['margin_s']}s of margin while a "
        f"review may take {engine.TIMEOUT_S}s"
    )


def test_a_FAILED_review_closes_the_placeholder_it_left_on_the_pull_request(
        seeded, tmp_path, monkeypatch):
    """🔴 THE SURFACE A READER ACTUALLY LOOKS AT, LEFT SAYING "🔍 Reviewing…" FOREVER.

    The commit status was ended by `_label_failed`; the placeholder COMMENT was not, so a
    failed review left the pull request itself claiming one was still running. The `moved`
    path resolves both and its own comment says why in exactly these words: "without this
    the ONE outcome that posts nothing is also the one that leaves the surface stuck."
    This is the other such outcome.
    """
    from diffox.service import handler as module

    edits = []
    monkeypatch.setattr(module, "post_pending", lambda *a, **k: 4242)
    monkeypatch.setattr(module, "edit_comment",
                        lambda target, cid, body, **k: edits.append((cid, body)))
    # THE FAILURE HAS TO LAND AFTER THE PLACEHOLDER, which is what this test is about.
    # `engine.review_command` is evaluated as the argument to the engine call, one step
    # past `post_pending`, so raising there is the earliest point that exercises the path.
    monkeypatch.setattr(module.engine, "review_command",
                        _dying(RuntimeError("the review died")))

    with pytest.raises(RuntimeError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    assert edits, "a failed review left its placeholder saying a review is running"
    assert edits[-1][0] == 4242, edits
    # 🔴 THE INSTALLATION'S LANGUAGE, AND `None` WAS THE DEFECT THIS LINE USED TO PIN.
    # `t(key, None)` falls through to `i18n.DEFAULT` — Turkish — so this asserted that a
    # paid review's failure was announced to every English customer in a language nobody
    # chose. The fixture's installation names none, and `for_tenant` answers English for
    # that; `test_every_surface_speaks_the_tenants_language` walks the three cases.
    # THE BODY GREW ON 2026-09-04 — it now says whose fault, what it costs and what
    # happens next — and this assertion is about the LANGUAGE, so it reads the language's
    # own strings rather than pinning a sentence that is free to change.
    assert i18n.TABLES["en"]["d.failed_title"] in edits[-1][1], edits
    assert i18n.TABLES["tr"]["d.failed_title"] not in edits[-1][1], edits


def test_a_BOOKKEEPING_failure_after_the_post_does_not_lose_the_review(
        seeded, tmp_path, monkeypatch, capsys):
    """🔴 "not reviewed — something went wrong on our side" ON A COMMIT WHOSE REVIEW WAS
    VISIBLY ON THE PULL REQUEST.

    `records.record_comment_id` and `_record_inline_ids` sat outside any guard, after the
    comment had been posted. Both touch the network or the database after ~17-25 minutes
    of review — exactly when a deploy may have restarted the service, which
    the deploy runbook describes as supported. What escaped reached `review`'s
    blanket `except` and stamped a failure on a published review.

    The paragraph above the inline batch already stated the rule: "by here the delivery is
    past the point where a retry is safe: raising would buy the whole review a second
    time." The rows are still owed to the journal — a gap is allowed to be recorded; what
    is not allowed is losing the review for it.

    `records.record_published` IS THE WRITER AFTER THE POST NOW — the id and the mark that
    the summary is there, in one statement — so it is the one broken here; the placeholder
    before the engine still records its id through `record_comment_id`.
    """
    from diffox.service import handler as module

    def _boom(*_a, **_k):
        raise RuntimeError("the connection went away mid-review")

    monkeypatch.setattr(module.records, "record_published", _boom)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 77, status=lambda *a, **k: None)

    assert got == 77, "a published review was lost to a bookkeeping failure"
    err = capsys.readouterr().err
    assert "comment id not recorded" in err, err
    assert "the connection went away mid-review" in err, err


def test_the_POST_ENGINE_calls_use_a_token_asked_for_AFTER_the_engine(
        seeded, tmp_path, monkeypatch):
    """🔴 THE 401 THAT HAPPENED TWICE IN FOUR HOURS, ON THE CALL RIGHT AFTER THE ENGINE.

    `_deps` asks the cache for a token with `engine.TIMEOUT_S` of life left, which covers
    the ENGINE — and the engine is allowed all of it. `moved()`, the post, the inline
    batch and the id reads all run after that, on the same string, so the margin bought
    them nothing. Measured: `GET /repos/…/pulls/N failed (401)` raised from `_review_in`
    at exactly that call, twenty minutes after handout.

    Sizing one margin for the whole review is not available — the worst case is longer
    than the hour GitHub gives a token — so the fix is to ask again where the long wait
    ends.
    """
    handed = ["first", "second"]
    seen = []

    # THE POST IS WHAT IS WATCHED, not `moved`: `_review` patches `handler.moved` itself,
    # so a stub set here would be replaced. The post runs after the same refresh and is
    # the call that actually costs something to lose.
    def _posting(*_a, **kw):
        seen.append(kw.get("token"))
        return 1

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=_posting, status=lambda *a, **k: None,
            token_for=lambda _iid: handed.pop(0) if handed else "second")

    assert seen == ["second"], (
        f"the call after the engine used the token handed out before it: {seen}")


def test_and_a_handler_with_NO_token_source_still_reviews(seeded, tmp_path, monkeypatch):
    """The floor. `token_for=None` is how several tests and any caller holding a plain
    string drive this, and a refresh that assumed a callable would turn that into an
    `TypeError` inside the one path that must not raise."""
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 5, status=lambda *a, **k: None)

    assert got == 5


def test_a_failure_AFTER_the_post_does_not_overwrite_the_published_review(
        seeded, admin, tmp_path, monkeypatch):
    """🔴 THE WORST ENDING THIS FILE HAS, AND THE HAND-UP CREATED IT.

    `post(..., edit_id=pending_id)` PATCHes the placeholder into the full review, so from
    that moment the SAME id names the published review. The failure path went on treating
    it as a placeholder and edited it down to one line — losing the review the customer
    paid for AND the marker `existing_comment` reads, so the retry found nothing, cloned,
    prepared and reviewed again and billed a second time.

    🔴 THE RAISER IS `post_inline_review` AND MY FIRST TWO ATTEMPTS AT THIS TEST WERE BOTH
    VACUOUS. The branch's own test injected at `engine.review_command`, before any comment
    existed, so every assertion it made was about a path where the id really was still a
    placeholder. The second injected at `_record_inline_ids` — which THIS branch had just
    wrapped in a guard, so the exception was swallowed and never reached the failure path
    at all. Verified by mutation: removing the fix left both green.

    `post_inline_review` is the one post-publish call whose escape is real: the handler
    catches `InlineReviewNotPosted` only, and `github.request` lets a bare
    `TimeoutError`/`ConnectionResetError` through as `OSError` — which is exactly why
    `_label`, `_label_pending` and `_label_capped` all catch `(GitHubError, OSError)`.
    """
    from diffox.service import handler as module

    edits = []
    monkeypatch.setattr(module, "post_pending", lambda *a, **k: 4242)
    monkeypatch.setattr(module, "edit_comment",
                        lambda target, cid, body, **k: edits.append((cid, body)))
    monkeypatch.setattr(module, "existing_inline", lambda *a, **k: {})
    monkeypatch.setattr(module, "post_inline_review",
                        _dying(OSError("the socket went away mid-batch")))
    _installed(admin, lang="en")
    try:
        with pytest.raises(OSError):
            _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                    posted=lambda *a, **k: 4242, status=lambda *a, **k: None,
                    diagnostics=[_PLACEABLE], payload=_PAYLOAD)

        assert not any(cid == 4242 for cid, _body in edits), (
            f"the published review was edited down to a failure sentence: {edits}")
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_the_FAILURE_path_ends_the_surface_with_a_token_it_asked_for_ITSELF(
        seeded, tmp_path, monkeypatch):
    """🔴 THE TWO CALLS THAT END THE SURFACE WOULD FAIL EXACTLY WHEN THEY ARE NEEDED.

    The post-engine refresh rebinds `_review_in`'s local. `review`'s `except` runs one
    frame up and still held what `token_for` answered BEFORE the clone — and the incident
    class this whole path exists for is a 401 twenty minutes into a review. So on the long
    reviews it was written for, `_label_failed` and the placeholder edit would both be
    refused, leaving the check spinning and the comment claiming a review is running.
    """
    from diffox.service import handler as module

    handed = ["stale", "fresh", "fresh"]
    labelled, edited = [], []
    monkeypatch.setattr(module, "post_pending", lambda *a, **k: 4242)
    monkeypatch.setattr(module, "edit_comment",
                        lambda target, cid, body, **k: edited.append(k.get("token")))
    monkeypatch.setattr(module.engine, "review_command",
                        _dying(RuntimeError("the review died")))

    with pytest.raises(RuntimeError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                posted=lambda *a, **k: 1,
                status=lambda target, **kw: labelled.append(kw.get("token")),
                token_for=lambda _iid: handed.pop(0) if handed else "fresh")

    assert edited and edited[-1] == "fresh", (
        f"the placeholder was closed with the pre-engine token: {edited}")
    assert labelled and labelled[-1] == "fresh", (
        f"the check was ended with the pre-engine token: {labelled}")


@pytest.mark.usefixtures("operator_key")
def test_the_comment_carries_the_cost_the_row_holds(seeded, tmp_path, monkeypatch):
    """The comment printed the price the row was charged until nothing was charged (cleanup 8d of the own-key program); it
    prints what the review cost — the row's own `dollars`, the whole bill — and the engine's figure alone never."""
    ledger_before.credit(seeded, 7, "5")
    bodies = []

    # `post` is called with `report=`, not `body=` — `post_review`'s own signature (see
    # `diffox/service/comment.py`) renders the body from the report it is handed, and this
    # stub does the same rendering `post_review` does, so what lands in `bodies` is the
    # actual text a reader would see rather than a guess about the call's shape.
    def _post(target, **k):
        bodies.append(_render(
            k["report"], len(k.get("diagnostics") or []),
            diagnostics=k.get("diagnostics"), repo=target.repo, sha=target.head_sha,
            touch=k.get("touch"), diagram=k.get("diagram"), lang=k.get("lang"),
            inline_placed=k.get("inline_placed"), mention=k.get("mention"),
            settings_url=k.get("settings_url"), pr=target.pr,
            titles=k.get("titles"),
        ))
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post)

    rid = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    charged, dollars = seeded.execute(
        "SELECT charged_usd, dollars FROM reviews WHERE review_id = %s", (rid,)).fetchone()
    assert charged == 0 and dollars is not None
    assert f"${float(dollars):.2f}" in bodies[0], bodies[0]
    assert f"${float(_USAGE['dollars']):.3f}" not in bodies[0], "the engine's own figure leaked onto the comment"


def test_a_review_that_held_findings_posts_a_summary_listing_none_of_them(
        seeded, tmp_path, monkeypatch):
    """🔴 THE FOLD LEFT THE PULL REQUEST: held findings listed in its comment only distract
    the reader. A capture holding an unpublished row
    used to put that row's claim, a numbered table and `publish all` into the summary.

    THE STUB RENDERS WHAT PRODUCTION RENDERS: it forwards EVERY keyword the handler sends
    that `render` accepts, so the day the handler hands the renderer held rows again, the
    fold comes back into this body and the test goes red. A stub that picked its keywords
    by hand would pass for a fold nobody was handed.

    POSITIVE CONTROL: the published finding and the funnel are in the same body, so the
    absence below is not a summary that lost everything.
    """
    import inspect

    from diffox.comment import summary as comment_summary

    bodies: list = []
    accepts = inspect.signature(comment_summary.render).parameters

    def _post(target, **k):
        forwarded = {name: value for name, value in k.items()
                     if name in accepts and name not in ("report", "n_comments")}
        bodies.append(comment_summary.render(
            k["report"], len(k.get("diagnostics") or []), repo=target.repo,
            sha=target.head_sha, pr=target.pr, **forwarded))
        return 4242

    held_claim = "a held claim that must not reach the pull request"
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_DIAGNOSTIC], posted=_post,
            capture=[
                {"fingerprint": "abcdef123456", "published": True,
                 "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}},
                {"fingerprint": "ffffff000000", "published": False, "finding_id": "held-1",
                 "finding": {"file": "src/app.py", "line": 3, "severity": "medium",
                             "lens": "logic", "claim": held_claim}},
            ])

    (body,) = bodies
    assert "something is wrong here" in body, "the published finding is gone too"
    assert body.splitlines()[1].startswith("### "), "the verdict heading is gone too"
    assert held_claim not in body, "an unpublished finding's claim reached the pull request"
    assert "publish all" not in body and " publish 1" not in body, \
        "the summary still teaches a command to publish held findings"


def test_what_the_repository_check_refuted_reaches_no_surface_of_the_pull_request(seeded, tmp_path, monkeypatch):
    """THE WIRING HALF of the decision in `review._assemble`: the engine publishes what the check let
    stand, and keeps what it refuted — a blocking finding here — unpublished in the capture, with its answer and its
    failed `REPO_CHECK` step. Nothing on the pull request reads that row back: no line, no row of the summary, no fold.
    The stub forwards every keyword `render` accepts, for the reason the test above gives.

    POSITIVE CONTROL: the finding the check let stand is in the same body."""
    import inspect

    from diffox.comment import summary as comment_summary

    bodies: list = []
    accepts = inspect.signature(comment_summary.render).parameters

    def _post(target, **k):
        forwarded = {name: value for name, value in k.items()
                     if name in accepts and name not in ("report", "n_comments")}
        bodies.append(comment_summary.render(
            k["report"], len(k.get("diagnostics") or []), repo=target.repo,
            sha=target.head_sha, pr=target.pr, **forwarded))
        return 4242

    def diag(claim, mark, line):
        return {"message": f"{claim}\n\nscenario\n\n<!-- diffox:f={mark} -->", "severity": "WARNING",
                "code": {"value": "diffox"}, "location": {"path": "src/app.py", "range": {"start": {"line": line}}}}

    kept, refuted = "a claim the repository bears out", "a claim the repository refutes"
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[diag(kept, "aaaaaa111111", 42)],
            capture=[
                {"fingerprint": "aaaaaa111111" + "0" * 52, "published": True,
                 "finding": {"claim": kept, "repo_check": {"verdict": "HOLDS", "refuted": False}},
                 "trace": [{"stage": "REPO_CHECK", "passed": True, "reason": "holds"}]},
                {"fingerprint": "bbbbbb222222" + "0" * 52, "published": False,
                 "finding": {"claim": refuted, "severity": "high", "repo_check": {
                     "verdict": "REFUTED", "refuted": True, "reason_reader": "`src/app.py:12` guards it."}},
                 "trace": [{"stage": "REPO_CHECK", "passed": False, "reason": "refuted: guarded upstream"}]},
            ])

    (body,) = bodies
    assert kept in body, "POSITIVE CONTROL: the finding the check let stand is listed"
    assert refuted not in body and "guards it" not in body, "the refuted finding reached the pull request"
    assert body.count("<details") == body.count("<summary>"), "no fold of its own came back for it"


def test_a_review_held_only_by_the_band_reads_clean_through_the_handler(seeded, tmp_path, monkeypatch):
    """The wiring half of the one-setting design: a capture whose
    every row the band held, and nothing posted, reaches the renderer as a clean review — no held line, no count, the
    green heading — because the level that made those holds the customer's choice is gone."""
    import inspect

    from diffox.comment import i18n
    from diffox.comment import summary as comment_summary

    bodies: list = []
    accepts = inspect.signature(comment_summary.render).parameters

    def _post(target, **k):
        forwarded = {name: value for name, value in k.items()
                     if name in accepts and name not in ("report", "n_comments")}
        bodies.append(comment_summary.render(
            k["report"], len(k.get("diagnostics") or []), repo=target.repo,
            sha=target.head_sha, pr=target.pr, **forwarded))
        return 4242

    held = [{"stage": "SENSITIVITY", "passed": False, "reason": "p 0.351 <= 0.4 (medium)"}]
    usage = dict(_USAGE, funnel={"lenses_run": 14, "raw_candidates": 5, "after_corridor": 2,
                                 "published": 0})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=usage, diagnostics=[],
            posted=_post,
            capture=[{"fingerprint": f"ffffff00000{i}", "published": False,
                      "finding_id": f"held-{i}", "trace": held,
                      "finding": {"file": "src/app.py", "line": i, "severity": "low",
                                  "claim": f"minor {i}"}} for i in (1, 2)])

    (body,) = bodies
    assert body.splitlines()[1] == f"### 🟢 {i18n.t('s.no_findings_lead', 'en')}", body
    assert i18n.t("s.clean", "en") in body, "POSITIVE CONTROL: the clean review's own sentence"
    assert "held back" not in body and "settings" not in body.lower().split("<sub>")[0], body


# --- a head the queue has already passed ---------------------------------------


def _filed(head="abc123"):
    return review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))


def test_a_review_ABANDONED_AFTER_THE_ENGINE_says_so_on_its_own_row(
        seeded, tmp_path, monkeypatch):
    """The half `superseded_by` cannot prevent, and therefore the half that must be
    COUNTABLE. A push landing while the engine is already running still ends at the late
    freshness check — the row is charged and no comment is owed — and until now the row
    was byte-identical to one that published.

    `dollars` IS ASSERTED BESIDE THE MARKER, because the two together are the finding: a
    priced review that published nothing. Either alone is an ordinary row.
    """
    with pytest.raises(handler_mod.HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                moved_to="a-newer-sha")

    funnel, dollars = seeded.execute(
        "SELECT funnel, dollars FROM reviews WHERE review_id = %s", (_filed(),)
    ).fetchone()
    assert funnel["abandoned"] == "head_moved"
    assert funnel["overtaken_by"] == "a-newer-sha"
    assert dollars is not None, "the ending was recorded but the charge was not"
    # THE ENGINE'S OWN FUNNEL SURVIVED, so the row still says what the review found.
    for key, value in _USAGE["funnel"].items():
        assert funnel[key] == value, f"recording the abandonment dropped {key}"
# --- the reader-language funnel outlives the worker --------------------------


_READER_FUNNEL = {"asked": 3, "written": 1, "missing": 1, "refused": 1,
                  "collided": 0, "unanchored": 0}


def _finder_payload():
    """The shape `comment/reader_language.from_capture` really returns.

    VERIFIED AGAINST THE PRODUCER rather than imagined: `test_the_payload_NAMES_THE_STAGE_
    THAT_WROTE_IT` and the funnel tests beside it assert these keys on the real function,
    which is what `CLAUDE.md` asks of a fixture. A stub agreeing with the code and nothing
    else is the defect the `seeded` fixture above already paid for once.
    """
    return {"lang": "tr", "from": "finder", "translations": {"abc123": "Türkçe gövde"},
            "translation_attempted": ["abc123"],
            "dollars": 0.0, "calls": 0,
            "funnel": dict(_READER_FUNNEL)}


def _usage_of(conn, head="abc123"):
    filed_under = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))
    row = conn.execute(
        "SELECT usage FROM reviews WHERE review_id = %s", (filed_under,)).fetchone()
    assert row is not None, "the row the front door created was not the one completed"
    return row[0]


def test_the_reader_language_funnel_reaches_the_ROW_and_not_only_the_JOURNAL(
        seeded, tmp_path, monkeypatch):
    """🔴 IT WAS A `print` AND NOTHING ELSE. Six endings per published finding, four per
    held one, and the only copy lived in a worker's journal until the unit rotated it — so
    "why did this finding reach a reader in English" could not be answered from anything
    on disk. `CLAUDE.md`: a governance record must outlive the process that wrote it.

    THE FLOOR IS THE ENGINE'S OWN ARTIFACT. This stage runs after `complete` wrote the
    whole usage blob into the same column, so the assertion that `review_id` survived is
    what stops this passing on an UPDATE that traded a review's usage for one funnel.
    """
    from diffox.service import handler

    monkeypatch.setattr(handler, "_translations", lambda *a, **k: _finder_payload())

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    recorded = _usage_of(seeded)["reader_language"]
    assert recorded["funnel"] == _READER_FUNNEL
    assert "held" not in recorded, sorted(recorded)
    assert recorded["lang"] == "tr"
    assert recorded["from"] == "finder"
    assert _usage_of(seeded)["review_id"] == _USAGE["review_id"], (
        "recording the funnel dropped the engine's own artifact"
    )


def test_the_recorded_funnel_carries_COUNTS_and_never_the_READERS_TEXT(
        seeded, tmp_path, monkeypatch):
    """`records.forget_held_text` purges a held finding's TEXT after `HELD_TEXT_DAYS`, and
    the payload this stage settles carries the reader's text in `translations` (its
    `claims`, the held rows' text, left with the fold on 2026-09-23). Copying that text
    into `usage` would be a second copy with no purge reaching it — a
    retention promise broken by an observability fix, which is the shape of defect this
    repository keeps finding one layer away from the change that caused it.

    A POSITIVE CONTROL: the text is asserted to be IN the payload the handler was handed,
    so its absence from the row is a fact about the recorder and not about an empty stub.
    """
    from diffox.service import handler

    payload = _finder_payload()
    assert payload["translations"], "the stub carries no text"
    monkeypatch.setattr(handler, "_translations", lambda *a, **k: payload)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    recorded = _usage_of(seeded)["reader_language"]
    assert "translations" not in recorded, "a reader's finding text reached the row"
    assert "Türkçe" not in json.dumps(recorded, ensure_ascii=False)


def test_a_READER_LANGUAGE_STAGE_THAT_CAME_BACK_EMPTY_still_marks_the_row(
        seeded, tmp_path, monkeypatch):
    """🔴 AN ABSENT KEY MADE FOUR FACTS ONE. `_record_reader_language` returned early for
    every falsy payload, so `usage->'reader_language' IS NULL` was true of an ENGLISH
    installation and of a Turkish review whose reader stage died on its deadline alike —
    the record-of-the-wrong-thing class, inside the change that exists to close it.

    `funnel: None` AND NOT A FUNNEL OF ZEROS, which is `CLAUDE.md`'s own spelling: the
    question was put and no measurement was taken. A dict of zeros would say the stage
    counted every ending and found none, which is a different and false statement.
    """
    from diffox.service import handler

    monkeypatch.setattr(handler, "_translations", lambda *a, **k: None)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            settings=_Settings(default_lang="tr"),
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    recorded = _usage_of(seeded)["reader_language"]
    assert recorded["lang"] == "tr"
    assert recorded["funnel"] is None, recorded


def test_an_ENGLISH_installation_writes_NO_reader_language_key_at_all(
        seeded, tmp_path, monkeypatch):
    """The other half, and it is what keeps the marker meaningful: nothing was asked, so
    an absent key is the honest record — the same third state `summary` already reads as
    "nobody put the question" from `translation_attempted is None`. Writing `unmeasured`
    here would label the majority of reviews with a measurement they never owed."""
    from diffox.service import handler

    monkeypatch.setattr(handler, "_translations", lambda *a, **k: None)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            settings=_Settings(default_lang="en"),
            diagnostics=[_PLACEABLE], payload=_PAYLOAD)

    assert "reader_language" not in _usage_of(seeded), (
        "an English installation was labelled with a stage it never ran"
    )


def test_no_privacy_value_reaches_the_child_environment():
    """The env var was the last door between a stored string and a subprocess. The
    handler resolved it per review; with the mode gone the door is closed, and the
    assertion is on the environment the child would actually receive.

    A FLOOR FIRST: an empty dict would satisfy the absence check on its own, which is
    the shape CLAUDE.md refuses — an `assert not found` carries a positive control.
    """
    from diffox.service import engine
    env = engine.engine_env(google_api_key="k", service_tier="flex")
    assert any("GOOGLE" in key for key in env), "a floor: the env has to be built"
    assert not [key for key in env if "PRIVACY" in key.upper()]
    with pytest.raises(TypeError):
        engine.engine_env(google_api_key="k", service_tier="flex", privacy="private")
