"""When the handler may say a review read "the changes since" an earlier one — and when it may not.

`tests/comment/test_a_later_round_says_what_it_read.py` settles what the comment does with the commit a review
started after. This file settles where that commit comes from: the base `prepare` was handed, and only when git
says the earlier head is an ANCESTOR of this one (`git merge-base --is-ancestor`: yes, no, or could not
say) — because `prepare` diffs from `merge-base(base, head)`, and that is the base itself in no other case. A rewritten history, a base that fell back to the branch point and an
answer git would not give all read more than "since", so each of them says what a first review says.

THE ROW IN THE MERGE BOX IS ASSERTED HERE TOO: it is written by this module from the same report, and it is the
line a reader meets before the comment.
"""
from __future__ import annotations

import subprocess

import pytest

from diffox.comment import i18n
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _USAGE, _completed, _review, _runner, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")

#: Shas as git prints them, forty hex characters: the handler compares git's answer with the base it holds.
_EARLIER = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
_FORK = "0f1e2d3c4b5a69788796a5b4c3d2e1f012345678"


def _git(work, *, ancestor: "bool | None", seen: "list | None" = None, exit_code: int = 128,
         raises: "BaseException | None" = None):
    """A `run` that answers the handler's questions about the clone.

    THE ANCESTRY QUESTION IS `git merge-base --is-ancestor <earlier> <head>` AND IT ANSWERS BY ITS EXIT, as
    git does: 0 for `ancestor=True`, 1 for `False` — history was rewritten — and `exit_code` for `None`, the
    question git could not answer (128 is what it exits with for a name it cannot resolve). It prints
    nothing either way. `raises` is the question that never comes back at all — the runner's timeout, a
    binary that is gone.

    The other `merge-base` calls are the fork-point pair, about `origin/<base branch>`, and get one fork for
    both refs: nothing was merged in.
    """
    inner = _runner(work, usage=_USAGE)

    def _run(argv, *, cwd, env, stdin=None, timeout=None):
        if seen is not None:
            seen.append(argv)
        if argv[:3] == ["git", "merge-base", "--is-ancestor"]:
            if raises is not None:
                raise raises
            code = exit_code if ancestor is None else (0 if ancestor else 1)
            return subprocess.CompletedProcess(argv, code, "", "" if code < 2 else "fatal: bad object")
        if argv[:2] == ["git", "merge-base"]:
            return subprocess.CompletedProcess(argv, 0, _FORK + "\n", "")
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def _asked_about_ancestry(seen: list) -> list:
    return [c for c in seen if c[:3] == ["git", "merge-base", "--is-ancestor"]]


def _one_review(seeded, tmp_path, monkeypatch, **kw):  # noqa: F811
    """Run one clean review and hand back the report it was published from and the rows it wrote."""
    sent: list = []
    rows: list = []

    def post(target, **k):
        sent.append(k["report"])
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=post,
            status=lambda *a, **k: rows.append((k.get("state"), k.get("description"))), **kw)
    assert sent, "the review did not publish; nothing below would be about a comment"
    return sent[0], rows


def test_a_review_based_at_an_earlier_one_says_which_commit_it_started_after(seeded, tmp_path, monkeypatch):  # noqa: F811
    _completed(seeded, head=_EARLIER, published=True)
    seen: list = []
    report, rows = _one_review(seeded, tmp_path, monkeypatch,
                               run_override=_git(tmp_path, ancestor=True, seen=seen))
    # ONE RESOLVED VALUE: what the report names is what `prepare` was handed, and what git was asked about.
    prepare = next(c for c in seen if c[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == _EARLIER, prepare
    assert [c[3] for c in _asked_about_ancestry(seen)] == [_EARLIER], _asked_about_ancestry(seen)
    assert report.get("since") == _EARLIER, report.get("since")
    assert rows[-1] == ("success", i18n.t("d.no_new_findings", "en")), rows[-3:]


def test_the_first_review_of_a_pull_request_names_no_such_commit(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The control. Nothing was reviewed before, the base is the branch point, and git is not even asked."""
    seen: list = []
    report, rows = _one_review(seeded, tmp_path, monkeypatch,
                               run_override=_git(tmp_path, ancestor=True, seen=seen))
    assert "since" not in report, report.get("since")
    assert rows[-1] == ("success", i18n.t("d.no_findings", "en")), rows[-3:]
    assert _asked_about_ancestry(seen) == [], "a whole read has no ancestry to ask about"


def test_a_rewritten_history_is_a_whole_read_and_says_so(seeded, tmp_path, monkeypatch):  # noqa: F811
    """🔴 THE CASE THE TWO OLDER CHECKS LET THROUGH. The earlier head is still in the clone and the fork point
    has not moved — an amend, a squash — so the base stays that head; but it is no ancestor of the new one, and
    `prepare` then diffs from where the two histories part, which is the whole branch. "No new findings since
    `a1b2c3d`" over that would name a range smaller than the one that was read."""
    _completed(seeded, head=_EARLIER, published=True)
    report, rows = _one_review(seeded, tmp_path, monkeypatch,
                               run_override=_git(tmp_path, ancestor=False))
    assert "since" not in report, report.get("since")
    assert rows[-1] == ("success", i18n.t("d.no_findings", "en")), rows[-3:]


@pytest.mark.parametrize("exit_code", [128, 129, 2, -9])
def test_an_answer_git_does_not_give_is_no_claim_and_costs_nothing(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                   exit_code, capsys):
    """The review runs and publishes exactly as it would have; it only declines to say "new".

    EVERY EXIT THAT IS NEITHER OF GIT'S TWO ANSWERS, and a signal among them: "yes" is one code, and a handler
    that read "not 1" as yes — or anything non-zero as "not an ancestor" — would journal a fact git never
    gave. The journal line is asserted for that second half."""
    _completed(seeded, head=_EARLIER, published=True)
    report, rows = _one_review(seeded, tmp_path, monkeypatch,
                               run_override=_git(tmp_path, ancestor=None, exit_code=exit_code))
    said = capsys.readouterr().err
    assert f"git could not say whether {_EARLIER[:12]} is an ancestor" in said and f"(exit {exit_code})" in said, said
    assert "is not an ancestor" not in said, said
    assert "since" not in report, report.get("since")
    assert rows[-1] == ("success", i18n.t("d.no_findings", "en")), rows[-3:]


def test_a_question_that_never_comes_back_does_not_cost_the_review(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """🔴 IT IS A WORD IN A HEADING. The first version asked git with no guard, so a runner that raised — its
    timeout, say — sent a review that was about to run back to `pending`, and on a paid delivery spent the one
    re-run the retry guard allows (found by the review of this branch). The review runs and publishes; it
    declines to say "new"; and the journal says why, because nothing else will remember."""
    _completed(seeded, head=_EARLIER, published=True)
    hung = subprocess.TimeoutExpired(["git", "merge-base"], 60)
    report, rows = _one_review(seeded, tmp_path, monkeypatch,
                               run_override=_git(tmp_path, ancestor=True, raises=hung))
    assert "since" not in report, report.get("since")
    assert rows[-1] == ("success", i18n.t("d.no_findings", "en")), rows[-3:]
    assert "could not ask whether a1b2c3d4e5f6 is an ancestor" in capsys.readouterr().err


def test_git_is_given_a_lookups_time_and_not_the_engines(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The runner's default is the engine's own ceiling, fifteen minutes. A question about a clone already
    on disk is asked with its own, far shorter one — read off the call, with the fork-point questions beside
    it as the control that the default is what an unbounded call looks like here."""
    from diffox.service import engine, handler

    _completed(seeded, head=_EARLIER, published=True)
    asked: list = []
    inner = _git(tmp_path, ancestor=True)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "merge-base"]:
            asked.append((argv[2], timeout))
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    _one_review(seeded, tmp_path, monkeypatch, run_override=run)
    ancestry = [t for first, t in asked if first == "--is-ancestor"]
    assert ancestry == [handler._ANCESTRY_TIMEOUT_S], asked
    assert [t for first, t in asked if first != "--is-ancestor"], "the control met no fork-point question"
    assert handler._ANCESTRY_TIMEOUT_S < engine.TIMEOUT_S


def test_the_journal_keeps_the_three_answers_apart(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """ "Read the range and said so", "git did not call it an ancestor" and "git could not be asked" end in
    two different comments and three different facts. The report carries one bit; the journal carries the
    rest, and it is the only record of the range after the next round folds this summary away."""
    _completed(seeded, head=_EARLIER, published=True)
    _one_review(seeded, tmp_path, monkeypatch, run_override=_git(tmp_path, ancestor=True))
    said = capsys.readouterr().err
    assert "reads a1b2c3d4e5f6.." in said and "its comment says so" in said, said
    assert "not an ancestor" not in said and "could not" not in said, said


def test_a_rewritten_history_is_journalled_as_gits_no(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _completed(seeded, head=_EARLIER, published=True)
    _one_review(seeded, tmp_path, monkeypatch, run_override=_git(tmp_path, ancestor=False))
    said = capsys.readouterr().err
    assert f"is based at {_EARLIER[:12]}, which is not an ancestor of" in said, said
    assert "its comment says so" not in said and "could not" not in said, said


def test_a_retry_that_finds_its_comment_already_posted_gives_the_row_the_same_answer(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """🔴 ONE REVIEW, TWO ANSWERS. Attempt 1 posts "No new findings … since `a1b2c3d`" and its process dies
    before the claim commits; the retry reruns, finds that comment, and writes the merge box's row from the
    bare artifact — which never carried the commit — so the row said "no findings" about the pull request
    under a comment that said "no new findings" about a range. Found by the review of this branch."""
    _completed(seeded, head=_EARLIER, published=True)
    rows: list = []
    posted: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  existing=lambda *a, **k: 5150, posted=lambda *a, **k: posted.append(1) or 1,
                  run_override=_git(tmp_path, ancestor=True),
                  status=lambda *a, **k: rows.append((k.get("state"), k.get("description"))))
    assert got == 5150 and posted == [], "the fixture no longer takes the already-posted return"
    assert rows[-1] == ("success", i18n.t("d.no_new_findings", "en")), rows[-3:]


def test_the_already_posted_row_of_a_whole_read_still_says_no_findings(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The control for the test above: the same return, on a first review."""
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  existing=lambda *a, **k: 5150, posted=lambda *a, **k: 1,
                  run_override=_git(tmp_path, ancestor=True),
                  status=lambda *a, **k: rows.append((k.get("state"), k.get("description"))))
    assert got == 5150
    assert rows[-1] == ("success", i18n.t("d.no_findings", "en")), rows[-3:]

