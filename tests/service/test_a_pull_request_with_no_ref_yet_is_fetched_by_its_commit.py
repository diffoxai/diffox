"""A pull request GitHub has not written `refs/pull/N/head` for yet is reviewed on its first handout.

GitHub sends the webhook of an opened pull request before that ref exists, and for some seconds of 2026-12-22 a worker
that asked got "couldn't find remote ref": the handout failed, the pull request read "not reviewed — something went
wrong on our side", and the review came two minutes later on the next handout. The commit is served all the while, so a
fetch of the ref that fails is followed by a fetch of the commit (`engine.fetch_head_by_commit_command`).

The command is run with real git; what the handler does with the two answers is read off the argv it runs.
"""
from __future__ import annotations

import http.client
import json
import subprocess

import pytest

from diffox.comment import i18n
from diffox.service import engine
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget
from diffox.service.pulls import HeadUnreadable
from diffox.service.worker import WorkerError
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _USAGE, _review, _runner

seeded = _handler_tests.seeded

_PR = 7
#: The ref the handler asks for: the pull request is the one `test_handler`'s delivery names.
_REF = f"refs/pull/{json.loads(_handler_tests._body())['pull_request']['number']}/head"


def _git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def test_the_commit_is_fetched_where_no_ref_names_it_yet(tmp_path):
    """The state GitHub leaves for some seconds after a pull request from a fork is opened: the commit is in the base
    repository's store, no branch of it holds the commit, and `refs/pull/N/head` is not written. The repository here
    answers for any object it has, as GitHub does."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "base")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "the pull request's head")
    head = _git(origin, "rev-parse", "HEAD")
    _git(origin, "reset", "-q", "--hard", "HEAD~1")
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=_PR, head_sha=head)
    clone = tmp_path / "clone"
    argv = engine.clone_command(target, str(clone))
    # `file://`, SO THAT GIT TALKS TO THE REPOSITORY: a clone of a bare path copies its whole store, the commit included.
    subprocess.run([f"file://{origin}" if part.startswith("https://github.com/") else part for part in argv],
                   check=True, capture_output=True)

    by_ref = subprocess.run(engine.fetch_head_command(target), cwd=clone, capture_output=True, text=True)
    assert by_ref.returncode == 128 and "couldn't find remote ref" in by_ref.stderr, "control: git's own answer"
    assert subprocess.run(engine.has_commit_command(head), cwd=clone, capture_output=True).returncode != 0, \
        "control: the clone does not bring the commit"

    subprocess.run(engine.fetch_head_by_commit_command(target), cwd=clone, check=True, capture_output=True)
    assert _git(clone, "rev-parse", engine.pull_head_ref(_PR)) == head, "where `fetch_head_command` would have put it"
    assert subprocess.run(engine.has_commit_command(head), cwd=clone, capture_output=True).returncode == 0


def _fetches(work, asked: list, *, by_ref: int, by_commit: int):
    """`_runner` with git's answer to each of the two fetches, told apart by what the refspec asks for."""
    inner = _runner(work, usage=_USAGE)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "fetch"]:
            asked.append((argv[-1].partition(":")[0], cwd))
            return subprocess.CompletedProcess(argv, by_ref if "refs/pull/" in asked[-1][0] else by_commit, "", "")
        if argv[:2] == ["git", "clone"]:
            asked.append(("clone", cwd))
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


def test_a_review_whose_ref_is_not_there_yet_runs_on_the_same_handout(seeded, tmp_path, monkeypatch, capsys):
    asked, posted = [], []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_fetches(tmp_path, asked, by_ref=128, by_commit=0),
            posted=lambda *a, **k: posted.append(1) or 7)

    head = seeded.execute("SELECT head_sha FROM reviews").fetchone()[0]
    assert [what for what, _ in asked] == ["clone", f"+{_REF}", f"+{head}"], "one clone, and the ref first"
    assert asked[1][1] == asked[2][1] != asked[0][1], "both inside the clone"
    assert posted, "and the review is published"
    assert f"{_REF} could not be fetched (git exited 128), so the head was fetched by its commit" \
        in capsys.readouterr().err


def test_a_ref_that_is_there_is_the_only_one_asked_for(seeded, tmp_path, monkeypatch, capsys):
    asked = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_fetches(tmp_path, asked, by_ref=0, by_commit=128),
            posted=lambda *a, **k: 7)
    assert [what for what, _ in asked] == ["clone", f"+{_REF}"]
    assert "could not be fetched" not in capsys.readouterr().err


def test_a_head_that_neither_brings_is_still_an_error_that_names_the_pull_request(seeded, tmp_path, monkeypatch):
    """A pull request that is gone, or a token that cannot read the repository: the handout fails and is tried again
    as before."""
    asked, posted = [], []
    with pytest.raises(WorkerError, match=r"could not fetch the head of acme/widgets#12 \(git exited 128, and 1 for its"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=_fetches(tmp_path, asked, by_ref=128, by_commit=1),
                posted=lambda *a, **k: posted.append(1) or 7)
    assert len(asked) == 3 and posted == []


#: The head GitHub names in the tests below where the pull request was pushed to again.
_NEWER = "c0ffee" + "0" * 34


def _asked_before_the_engine(work, order: list, *, by_ref: int, answer):
    """`run` and `moved` for `_review`, writing into one list what happened in which order."""
    inner = _fetches(work, [], by_ref=by_ref, by_commit=0)

    def run(argv, **kw):
        if argv[1] == "review":
            order.append("the engine")
        return inner(argv, **kw)

    def moved(target, **_):
        order.append("is it still the head")
        got = answer(order.count("is it still the head"))
        if isinstance(got, Exception):
            raise got
        return got
    return {"run_override": run, "moved_to": moved}


def test_a_head_that_was_replaced_before_its_ref_was_written_is_not_reviewed(seeded, tmp_path, monkeypatch, capsys):
    """GitHub serves the commit whether or not the pull request still names it, so the fetch cannot tell; the pull request
    is asked before a model is paid, and the head that replaced it is handed on as after any head that moved."""
    order, posted, said = [], [], []
    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=lambda *a, **k: posted.append(1) or 7,
                   status=lambda *a, **k: said.append(k.get("description")),
                   **_asked_before_the_engine(tmp_path, order, by_ref=128, answer=lambda nth: _NEWER)) is None

    assert order == ["is it still the head"] and posted == []
    assert said[-1] == i18n.t("d.moved_free_own_key", "en")
    settled, by, runs = seeded.execute(
        "SELECT funnel->>'settled', funnel->>'overtaken_by', (SELECT count(*) FROM engine_runs) FROM reviews").fetchone()
    assert (settled, by, runs) == ("moved", _NEWER, 0)
    assert seeded.execute("SELECT count(*) FROM webhook_deliveries WHERE kind = 'hand_on'").fetchone()[0] == 1
    assert f"is not reviewed — GitHub names {_NEWER[:12]} as the head now" in capsys.readouterr().err


@pytest.mark.parametrize("failure", [
    GitHubError("502"), HeadUnreadable("no head sha"), TimeoutError("timed out"), http.client.IncompleteRead(b"{"),
], ids=lambda failure: type(failure).__name__)
def test_an_unanswered_question_does_not_stop_the_review(seeded, tmp_path, monkeypatch, capsys, failure):
    """No answer is not a moved head: the review runs, and is asked about again before it is published."""
    order = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=lambda *a, **k: order.append("the comment") or 7,
            **_asked_before_the_engine(tmp_path, order, by_ref=128,
                                       answer=lambda nth: failure if nth == 1 else None))
    assert order[:4] == ["is it still the head", "the engine", "is it still the head", "the comment"]
    assert f"could not ask whether the head moved before the review ({type(failure).__name__}" in capsys.readouterr().err


def test_a_head_the_ref_brought_is_not_asked_about_before_the_engine(seeded, tmp_path, monkeypatch):
    """The ref is the pull request's current head, so the clone answers for it, and GitHub is asked once: before the
    comment."""
    order = []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=lambda *a, **k: order.append("the comment") or 7,
            **_asked_before_the_engine(tmp_path, order, by_ref=0, answer=lambda nth: None))
    assert order[:order.index("the comment")] == ["the engine", "is it still the head"]
