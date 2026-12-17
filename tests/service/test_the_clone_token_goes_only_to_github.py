"""The clone's token header reaches `https://github.com/` and nothing else, and the clone reads no configuration but its
own.

Asked of a real `git` with `git config --get-urlmatch`, which is how git itself decides what applies to a URL, so the
answer is git's and not this repository's idea of it. Nothing reaches the network: every question is about
configuration. The repository being cloned is a stranger's, and an lfs filter defined anywhere on the machine would let
its `.lfsconfig` name a host for the token to go to.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from diffox.security import fetch
from diffox.service import ask_job, engine
from diffox.service.identity import ReviewTarget


def _git_config(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "config", *args], env=env, capture_output=True, text=True, timeout=30)


def _header_for(env: dict, url: str) -> bool:
    done = _git_config(env, "--get-urlmatch", "http.extraHeader", url)
    return done.returncode == 0 and done.stdout.startswith("Authorization: Basic ")


@pytest.mark.parametrize("url", ["https://github.com/acme/widgets.git",
                                 "https://github.com/acme/widgets.git/info/lfs/objects/batch"])
def test_the_header_goes_to_github(url):
    assert _header_for(engine.clone_env("ghs_secret"), url)


@pytest.mark.parametrize("url", ["https://lfs.example.net/objects/batch", "https://github.com.example.net/acme/w.git",
                                 "http://github.com/acme/widgets.git", "https://api.github.com/repos/acme/widgets"])
def test_the_header_goes_to_no_other_host(url):
    env = engine.clone_env("ghs_secret")
    assert not _header_for(env, url)
    # CONTROL: the same question, with the header unscoped as it was, answers yes.
    assert _header_for(dict(env, GIT_CONFIG_KEY_0="http.extraHeader"), url)


def test_the_clone_reads_no_system_or_user_configuration(tmp_path):
    """What turns a stranger's `.gitattributes` into a request is a filter some other configuration defined."""
    for scope in ("system", "user"):
        (tmp_path / scope).write_text(f'[filter "lfs"]\n\tsmudge = git-lfs smudge -- %f\n[diffox]\n\tscope = {scope}\n')
    elsewhere = {"GIT_CONFIG_SYSTEM": str(tmp_path / "system"), "GIT_CONFIG_GLOBAL": str(tmp_path / "user"),
                 "HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    # CONTROL: an environment that reads both sees both.
    assert _git_config(elsewhere, "--get-all", "diffox.scope").stdout.split() == ["system", "user"]
    env = engine.clone_env("t", elsewhere)
    assert _git_config(env, "--get-all", "diffox.scope").returncode == 1
    assert _git_config(env, "--get", "filter.lfs.smudge").returncode == 1
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"


def test_every_clone_goes_to_where_the_header_is_scoped(monkeypatch, tmp_path):
    """A clone URL outside `CLONE_ORIGIN` would go without its token, and fail the way a private repository does."""
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=1, head_sha="abc")
    urls = [a for a in engine.clone_command(target, "into") if "://" in a]
    seen: list = []

    def refuse(args, *_, **__):
        seen.append(args)
        raise subprocess.CalledProcessError(1, args[:2])

    monkeypatch.setattr(fetch, "_git", refuse)
    with pytest.raises(fetch.FetchFailed):
        fetch.fetch("acme/widgets", str(tmp_path / "scan"), env={})
    monkeypatch.setattr(ask_job, "_git", refuse)
    with pytest.raises(ask_job.Refused):
        ask_job.clone("acme/widgets", "t")
    urls += [a for args in seen for a in args if "://" in a]
    assert len(urls) == 3
    assert all(u == f"{engine.CLONE_ORIGIN}acme/widgets.git" for u in urls)
