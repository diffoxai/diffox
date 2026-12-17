"""The fetch: one commit without its files over 1 MB, lockfiles kept at any size (D4b's method)."""
from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

from diffox.security import fetch

#: `fetch.SAFE` without its refusal of the `file` protocol, which a fetch from a local bare repository needs.
_PAIRS = [fetch.SAFE[i:i + 2] for i in range(0, len(fetch.SAFE), 2)]
assert all(p[0] == "-c" for p in _PAIRS) and ("-c", "protocol.file.allow=never") in _PAIRS
_LOCAL = tuple(x for pair in _PAIRS if pair[1] != "protocol.file.allow=never" for x in pair)


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def bare(tmp_path) -> pathlib.Path:
    """A one-commit repository with a small file, a 2 MB binary and a 2 MB lockfile, served bare with filters on."""
    work = tmp_path / "work"
    work.mkdir()
    _git("init", "-q", "-b", "main", cwd=work)
    (work / "small.txt").write_text("hello\n")
    (work / "big.bin").write_bytes(os.urandom(2 * 1024 * 1024))
    (work / "package-lock.json").write_text('{"lockfileVersion": 3, "packages": {}}\n' + " " * (2 * 1024 * 1024))
    (work / "dir with space").mkdir()
    (work / "dir with space" / "[odd]*name.bin").write_bytes(os.urandom(2 * 1024 * 1024))
    _git("add", "-A", cwd=work)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "one", cwd=work)
    served = tmp_path / "served.git"
    _git("clone", "-q", "--bare", str(work), str(served), cwd=tmp_path)
    _git("config", "uploadpack.allowFilter", "true", cwd=served)
    _git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=served)
    return served


def test_the_large_files_stay_out_and_the_lockfile_comes_in(tmp_path, bare):
    into = tmp_path / "into"
    got = fetch.fetch("o/r", str(into), env=dict(os.environ), url=f"file://{bare}", safe=_LOCAL)
    assert got.branch == "main" and len(got.commit) == 40
    assert (into / "small.txt").read_text() == "hello\n"
    assert (into / "package-lock.json").stat().st_size > 2 * 1024 * 1024
    assert not (into / "big.bin").exists() and not (into / "dir with space" / "[odd]*name.bin").exists()
    assert got.left_out == 2 and got.large_lockfiles == 1
    assert sorted(got.left_out_paths) == ["big.bin", "dir with space/[odd]*name.bin"], \
        "the paths, as the tree names them: the code scan reads them as files left out and not as files deleted"
    assert (into / ".git").is_dir()


def test_a_repository_that_cannot_be_fetched_says_clone(tmp_path):
    with pytest.raises(fetch.FetchFailed) as raised:
        fetch.fetch("o/r", str(tmp_path / "into"), env=dict(os.environ), url=f"file://{tmp_path}/missing.git", safe=_LOCAL)
    assert raised.value.word == "clone"


def test_the_shipped_options_refuse_a_local_repository(tmp_path, bare):
    # CONTROL for `_LOCAL`: with `fetch.SAFE` itself, the same local fetch is refused, so the tests' option is the only
    # thing that lets it through.
    with pytest.raises(fetch.FetchFailed):
        fetch.fetch("o/r", str(tmp_path / "into"), env=dict(os.environ), url=f"file://{bare}")


@pytest.mark.parametrize("path,pattern", [("a/b.bin", "/a/b.bin"), ("dir with space/[odd]*name.bin",
                                                                       "/dir with space/\\[odd\\]\\*name.bin"),
                                           ("#hash!", "/\\#hash\\!"), ("trailing ", "/trailing\\ ")])
def test_a_path_is_a_pattern_that_matches_only_itself(path, pattern):
    assert fetch.pattern(path) == pattern


@pytest.mark.parametrize("path,lock", [("package-lock.json", True), ("web/yarn.lock", True), ("requirements-dev.txt", True),
                                       ("src/App.deps.json", True), ("notes/requirements.md", False), ("big.bin", False)])
def test_lockfiles_are_known_by_name(path, lock):
    assert fetch.is_lockfile(path) is lock
