# tests/service/test_the_incremental_base_is_asked_of_git.py
"""What a push is diffed AGAINST, and whether the head it names is even in the clone.

Three endings of one derivation (`handler._review_in`, the block between the fetch and
`prepare`), each of which spent real money on the wrong range:

  - **The fork point moved.** GitHub's "Update branch" button merges the base branch INTO
    the pull request, so the new head C has parents B (the last reviewed head) and main's
    tip. `merge-base(B, C)` is B itself, so `B..C` is exactly main's own commits since the
    fork — the engine reviews upstream code as this pull request's change, charges for it,
    and anchors every inline comment to lines GitHub's pull request diff does not contain.
    Measured in a scratch repository: reviewed files `['lib.py', 'util.py']` against a
    pull request whose diff is `['app.py']` — zero overlap.

  - **A retry walks all the way back.** `reviewed[-1] if target.head_sha not in reviewed`
    reads as "do not base a review at its own head", and on a RETRY attempt 1 has already
    stamped this head `completed` — so the head IS in `reviewed`, the whole expression
    falls to `origin/<base>`, and the second attempt buys a full-branch review of commits
    earlier reviews already reported on.

  - **The head is not in the clone at all.** `fetch_head_command` fetches
    `+refs/pull/N/head`, which force-updates to the CURRENT head, so a head force-pushed
    away between the webhook and the claim is simply absent. Only the BASE was ever asked
    for; `prepare --head <gone>` then exits 1, which is a `WorkerError`, which is five
    clones of a repository over a commit nothing was wrong with.

The gate for the first is the FORK POINT and deliberately not `git rev-list --merges`:
an author who merges a SIBLING feature branch into their own also adds a merge commit,
and that code IS in the pull request's diff. Measured over four scenarios
(`--merges` fires on 2 of 4, the fork-point comparison on exactly the one that is wrong).
"""
from __future__ import annotations

import json
import subprocess

from diffox.service import records
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _USAGE, _body, _completed, _review, _runner

seeded = _handler_tests.seeded

#: The base branch `_body` names, so the branch-point fallback is spelled once here.
_BRANCH_POINT = "origin/main"


def _funnel(conn, *, head: str):
    with conn.cursor() as cur:
        cur.execute("SELECT funnel FROM reviews WHERE repo = 'acme/widgets' AND pr = 12 "
                    "AND head_sha = %s", (head,))
        rows = cur.fetchall()
    assert len(rows) == 1, rows
    funnel = rows[0][0]
    return funnel if isinstance(funnel, dict) else json.loads(funnel)


#: Fork points as `git merge-base` really prints them: a 40-character hex sha and a
#: newline. The stub used a readable word until the reviewer pointed out that a fixture
#: agreeing with nothing but the code is this repository's oldest fixture defect — the
#: handler slices these for the journal, so the WIDTH is part of what it exercises.
_FORK_A = "1a2b3c4d5e6f70819283a4b5c6d7e8f901234567"
_FORK_B = "9876543210fedcba0192837465ae5c6d7e8f9012"
_FORK_SHARED = "0f1e2d3c4b5a69788796a5b4c3d2e1f012345678"


def _git_answering(work, *, forks: "dict[str, str] | None" = None,
                   absent: "tuple[str, ...]" = (), unreadable: "tuple[str, ...]" = (),
                   seen: "list | None" = None):
    """A `run` that answers the two QUESTIONS the handler asks git about the clone.

    `forks` maps a ref to the fork point `git merge-base origin/<base> <ref>` reports for
    it, so a test can say "these two refs branched at different places" — which is the
    whole content of an "Update branch" merge. `absent` names the refs
    `has_commit_command` cannot resolve, which is what a force-push leaves behind;
    `unreadable` names the refs whose fork point git REFUSES to answer, which is what two
    histories with no common ancestor look like (`merge-base` exits 1 and prints nothing).

    Everything else falls through to `_runner`, so a review that gets past this block
    still finishes and still posts.
    """
    inner = _runner(work, usage=_USAGE)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if seen is not None:
            seen.append(argv)
        if argv[:2] == ["git", "rev-parse"]:
            # `has_commit_command` puts `<sha>^{commit}` last; a force-pushed-away commit
            # is one git cannot name at all.
            asked = argv[-1].removesuffix("^{commit}")
            return subprocess.CompletedProcess(argv, 1 if asked in absent else 0, "", "")
        if argv[:2] == ["git", "merge-base"]:
            if argv[-1] in unreadable:
                return subprocess.CompletedProcess(argv, 1, "", "")
            return subprocess.CompletedProcess(
                argv, 0, (forks or {}).get(argv[-1], _FORK_SHARED) + "\n", "")
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def _base_of(seen: list) -> str:
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    return prepare[prepare.index("--base") + 1]


# ---------------------------------------------------------------------------
# The fork point moved: "Update branch" (F02-1 / R1)
# ---------------------------------------------------------------------------

def test_an_UPDATE_BRANCH_merge_is_reviewed_from_the_BRANCH_POINT(seeded, tmp_path,
                                                                  monkeypatch, capsys):
    """🔴 THE INCREMENTAL BASE IS AN ANCESTOR AND STILL THE WRONG ONE. B is a parent of
    the merge commit C, so every existence check on B passes; what changed is where this
    branch now forks from `main`. Reviewing `B..C` charges the customer for reviewing
    `main`."""
    _completed(seeded, head="head-B", published=True)
    seen: list = []
    run = _git_answering(tmp_path, seen=seen, forks={
        # Where each side forks from `main`: the merge dragged the fork point forward.
        "head-B": _FORK_A,
        "merge-commit-C": _FORK_B,
    })

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run,
            posted=lambda *a, **k: 1, body=_body(sha="merge-commit-C"))

    assert _base_of(seen) == _BRANCH_POINT, (
        "the review was based at the last reviewed head, so its diff is the BASE "
        "BRANCH's own commits and not this pull request's")
    assert "fork point" in capsys.readouterr().err, (
        "the fallback is silent, so a full review reads as an incremental one")


def test_an_ORDINARY_push_after_that_merge_is_still_INCREMENTAL(seeded, tmp_path,
                                                                monkeypatch):
    """🔴 THE POSITIVE CONTROL, and the reason this gate is the fork point and not
    `git rev-list --merges`. The fork point is unchanged, so the affordability half of the
    feature survives — otherwise every pull request that ever pressed "Update branch"
    would pay for its whole branch on every push afterwards."""
    _completed(seeded, head="head-C", published=True)
    seen: list = []
    run = _git_answering(tmp_path, seen=seen, forks={
        "head-C": _FORK_B, "head-D": _FORK_B})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run,
            posted=lambda *a, **k: 1, body=_body(sha="head-D"))

    assert _base_of(seen) == "head-C", (
        "the whole branch was re-reviewed; the push paid for commits already reported on")


def test_a_fork_point_git_WILL_NOT_ANSWER_reviews_from_the_base_it_was_ASKED_for(
        seeded, tmp_path, monkeypatch, capsys):
    """🔴 BOTH ANSWERS OR NEITHER: an unreadable fork point is not a moved one. `git
    merge-base` exits 1 with no output when two histories have NO COMMON ANCESTOR — a real
    shape for a pull request — and reading that silence as "the fork point moved" would buy
    a full-branch review on a git answer nobody got. So the base stays the one asked for,
    the incremental one, and the journal carries what could not be read. That choice and
    that line are what this test pins.

    AND THE BASE IT KEEPS IS THE ONE THAT KEEPS THE ROUND ALIVE. As `--base`,
    `origin/<base_ref>` is the one base `prepare` cannot use in that world — "no common
    ancestor" → exit 1 → `WorkerError` → five clones. The rules need no such history: every
    round names `origin/<base_ref>` as `--spec-base`, this one included
    (`test_a_fork_point_git_WILL_NOT_ANSWER_still_reads_the_rules_at_the_BASE_BRANCH`), and
    `prepare` reads them at that branch's tip, which it resolves without asking how the head
    relates to it. While they were read at the fork point with the head, this round could not
    place them and was refused; what is still refused is a base branch git cannot resolve to a
    commit (`test_a_spec_base_that_names_no_commit_is_a_refusal_and_never_the_branchs_rules` in
    `tests/harness/test_prepare.py`).
    """
    _completed(seeded, head="head-B", published=True)
    seen: list = []
    run = _git_answering(tmp_path, seen=seen, unreadable=("unrelated-head",),
                         forks={"head-B": _FORK_A})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run,
            posted=lambda *a, **k: 1, body=_body(sha="unrelated-head"))

    assert _base_of(seen) == "head-B", (
        "an unreadable fork point was read as a moved one, so a git answer nobody got "
        "bought a full-branch review")
    assert "could not read the fork point" in capsys.readouterr().err, (
        "the branch is silent, so nothing distinguishes it from a fork point that agreed")


def test_a_fork_point_git_WILL_NOT_ANSWER_still_reads_the_rules_at_the_BASE_BRANCH(
        seeded, tmp_path, monkeypatch):
    """🔴 THE ONE ROUND WHERE LEAVING `--spec-base` OUT WOULD LOOK LIKE NOTHING AT ALL. The test above
    keeps the incremental base when git will not say where the head forks, and `prepare` runs that
    round: the rules are read at the base branch's tip, which needs no history in common with the head.
    Without the flag the round would run just as well — under the rules of the branch it is reviewing,
    read at the last reviewed head, with nothing to say so. The base this keeps is the one asked for,
    and the rules stay where every round reads them."""
    _completed(seeded, head="head-B", published=True)
    seen: list = []
    run = _git_answering(tmp_path, seen=seen, unreadable=("unrelated-head",),
                         forks={"head-B": _FORK_A})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run,
            posted=lambda *a, **k: 1, body=_body(sha="unrelated-head"))

    assert _base_of(seen) == "head-B", "control: this is the round the test above describes"
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert "--spec-base" in prepare, prepare
    assert prepare[prepare.index("--spec-base") + 1] == _BRANCH_POINT


# ---------------------------------------------------------------------------
# A retry (F02-1's sibling, V1 of the money/retry batch)
# ---------------------------------------------------------------------------

def test_a_RETRY_is_based_at_the_head_BEFORE_this_one(seeded, tmp_path, monkeypatch):
    """🔴 ATTEMPT 1 STAMPED THIS HEAD `completed`, WHICH IS WHAT BREAKS THE EXPRESSION.
    `target.head_sha not in reviewed` is there so a review is never based at its own head;
    on a retry that condition is FALSE, the whole expression falls to `origin/<base>`, and
    the retry buys a full-branch review — bigger than the one it is replacing, over
    commits an earlier review already published findings on."""
    _completed(seeded, head="older-sha", published=True)
    # What attempt 1 left behind: the engine ran on THIS head and something after it
    # (the comment, the settlement) did not.
    _completed(seeded, head="abc123")
    seen: list = []
    run = _git_answering(tmp_path, seen=seen)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, attempts=2,
            posted=lambda *a, **k: 1, body=_body(sha="abc123"))

    assert _base_of(seen) == "older-sha", (
        "the retry re-reviewed the whole branch instead of the push it was for")


def test_a_RETRY_of_a_FIRST_review_is_still_based_at_the_BRANCH_POINT(seeded, tmp_path,
                                                                      monkeypatch):
    """The other half of the same expression, and the reason the fix filters rather than
    dropping the condition: with no EARLIER head there is nothing to be incremental
    against, and basing this review at its own head is an empty diff."""
    _completed(seeded, head="abc123")
    seen: list = []
    run = _git_answering(tmp_path, seen=seen)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, attempts=2,
            posted=lambda *a, **k: 1, body=_body(sha="abc123"))

    assert _base_of(seen) == _BRANCH_POINT


# ---------------------------------------------------------------------------
# The head itself is gone (F02-5 / T5)
# ---------------------------------------------------------------------------

def test_a_head_FORCE_PUSHED_AWAY_ends_as_MOVED_and_is_not_retried(seeded, tmp_path,
                                                                   monkeypatch, capsys):
    """🔴 FIVE CLONES OVER A COMMIT NOTHING WAS WRONG WITH. The payload names S1; the
    branch is force-pushed to S2 before the claim; `+refs/pull/N/head` brings S2 and S1 is
    in no clone anywhere. `prepare --head S1` exits 1 → `WorkerError` → `pending` → four
    more clone/fetch/prepare cycles, back to back, ahead of the newer delivery for S2.

    The head moving is an ENDING and not a failure — the same sentence the empty diff
    earned on 2026-09-02, whose fix this is the sibling of. A newer delivery for the new
    head is already queued (`reviews_one_per_head_sha`), so there is nothing to retry.
    """
    order: list = []
    statuses: list = []
    seen: list = []
    run = _git_answering(tmp_path, seen=seen, absent=("gone-head",))

    def _record(argv, *, cwd, env, stdin=None, timeout=None):
        order.append(argv[1])
        return run(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_record,
                  status=lambda *a, **k: statuses.append((k.get("state"),
                                                          k.get("description"))),
                  body=_body(sha="gone-head"))

    # NO RAISE, which is the whole point: a `WorkerError` here is four more clones.
    assert got is None, "a head that is gone posts no comment"
    # 🔴 THE FLOOR UNDER THE ABSENCE, which CLAUDE.md requires of every `assert not
    # found`: an empty `order` satisfies both `not in`s, so a handler that returned
    # before touching git at all would pass the assertion below while proving nothing
    # about the check this test is named for. The positive control is that the three
    # steps up TO the check ran, in their order, and that the check is the third.
    assert order[:3] == ["clone", "fetch", "rev-parse"], order
    assert "prepare" not in order and "review" not in order, order
    # THE ROW SAYS WHICH ENDING THIS WAS, the way `paused`, `capped` and `empty` do.
    assert _funnel(seeded, head="gone-head")["settled"] == "moved"
    # And the pending row is resolved rather than left turning forever.
    assert statuses[-1][0] == "success", statuses
    # THE FREE ENDING'S OWN LINE: the clone never saw the commit, so nothing ran. (Of a charge it says nothing: the account
    # runs on its own key.)
    assert "a newer commit arrived before the review started" in statuses[-1][1], statuses
    assert "charged" not in statuses[-1][1], statuses
    assert "force-push" in capsys.readouterr().err


def test_moved_is_a_settlement_this_service_writes():
    """`records.settle` refuses a reason outside its vocabulary, so the ending above is
    only reachable if the word is in it."""
    assert "moved" in records.SETTLEMENTS
