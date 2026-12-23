"""A clone or a fetch that stalls is dropped and started once more on a new connection, on the same handout.

On 2026-12-22 one connection to GitHub held a review's clone for ten minutes and then broke, while the same box cloned for
other pull requests; the next try was done inside a minute. So the first try has a short clock (`engine.FIRST_TRY_S`), and
the two together have the one a single try had (`engine.TIMEOUT_S`).

The killing and the second start are run as real processes, with a `git` that stalls once in front of the real one; what
the handler does with a stall is read off the commands it runs.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

from diffox.service import engine, handler
from diffox.service.identity import ReviewTarget
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _USAGE, _review, _runner

seeded = _handler_tests.seeded


def _git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def test_a_clone_that_stalls_is_killed_and_the_second_one_clones(tmp_path, monkeypatch, capsys):
    """The first `git` here writes half a clone and stalls. It is killed (with its children, which is `_run`'s own rule), what
    it wrote is taken away, and the second is git itself — which clones into no folder that holds anything, the control."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "base")
    into, started = tmp_path / "clone", tmp_path / "started"
    stalls = tmp_path / "bin" / "git"
    stalls.parent.mkdir()
    stalls.write_text(f"""#!/bin/sh
echo $$ >> {started}
if [ "$(wc -l < {started})" -eq 1 ]; then mkdir -p {into}; echo half > {into}/half; sleep 60; fi
exec {shutil.which("git")} "$@"
""")
    stalls.chmod(0o755)
    monkeypatch.setattr(engine, "FIRST_TRY_S", 1)
    argv = ["git", "clone", "-q", f"file://{origin}", str(into)]
    env = {"PATH": f"{stalls.parent}:{os.environ['PATH']}"}

    done = handler._from_github(handler._run, argv, cwd=str(tmp_path), env=env, afresh=lambda: shutil.rmtree(into),
                                target=ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))

    assert done.returncode == 0, done.stderr
    assert _git(into, "rev-parse", "HEAD") == _git(origin, "rev-parse", "HEAD") and not (into / "half").exists()
    assert len(started.read_text().split()) == 2, "one stalled git and one more"
    assert "acme/widgets#12: `git clone` had not finished after 1s" in capsys.readouterr().err

    (into / "half").write_text("half")
    again = subprocess.run(argv, capture_output=True, text=True)
    assert again.returncode == 128 and "not an empty directory" in again.stderr, "control: git's own answer"


def _stalling(work, asked: list, *, at: str, times: int, no_ref: bool = False):
    """`_runner`, whose first `times` runs of `at` ("clone", "ref" or "commit": the clone and the two fetches of the head) run
    out of the clock they were given. A stalled clone leaves its folder behind, and `asked` says for each try which clock it
    had and whether a folder was in its way. `no_ref` is GitHub before it has written the pull request's ref."""
    inner = _runner(work, usage=_USAGE)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] == "git" and argv[1] in ("clone", "fetch"):
            what = "clone" if argv[1] == "clone" else "ref" if argv[-1].startswith("+refs/pull/") else "commit"
            into = pathlib.Path(argv[-1])
            asked.append((what, timeout, what == "clone" and into.exists()))
            if what == at and [one for one, _, _ in asked].count(at) <= times:
                if what == "clone":
                    into.mkdir(exist_ok=True)
                    (into / "half").write_text("half")
                raise subprocess.TimeoutExpired(argv, timeout or 0)
            if what == "ref" and no_ref:
                return subprocess.CompletedProcess(argv, 128, "", "")
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


_FIRST, _SECOND = engine.FIRST_TRY_S, engine.TIMEOUT_S - engine.FIRST_TRY_S


@pytest.mark.parametrize("at, no_ref, tries", [
    ("clone", False, [("clone", _FIRST, False), ("clone", _SECOND, False), ("ref", _FIRST, False)]),
    ("ref", False, [("clone", _FIRST, False), ("ref", _FIRST, False), ("ref", _SECOND, False)]),
    ("commit", True, [("clone", _FIRST, False), ("ref", _FIRST, False), ("commit", _FIRST, False), ("commit", _SECOND, False)]),
])
def test_a_review_whose_connection_stalls_once_is_published_on_the_same_handout(seeded, tmp_path, monkeypatch, at, no_ref,
                                                                                tries):
    asked, posted = [], []
    _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=lambda *a, **k: posted.append(1) or 7,
            run_override=_stalling(tmp_path, asked, at=at, times=1, no_ref=no_ref))
    assert asked == tries
    assert posted, "and the review is published"


def test_a_connection_that_stalls_twice_ends_the_review_as_a_single_one_did(seeded, tmp_path, monkeypatch):
    asked, posted = [], []
    assert _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=lambda *a, **k: posted.append(1) or 7,
                   run_override=_stalling(tmp_path, asked, at="ref", times=2)) is None
    assert [what for what, _, _ in asked] == ["clone", "ref", "ref"] and posted == []
    assert seeded.execute("SELECT funnel->>'settled' FROM reviews").fetchone()[0] == "timed_out"


def test_the_first_try_leaves_the_second_the_longer_clock():
    """A repository the first try is too short for is cloned by the second, so the second is the longer of the two."""
    assert 0 < _FIRST < _SECOND
