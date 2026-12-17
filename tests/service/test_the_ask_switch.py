"""`DIFFOX_ASK_REPOS` — which repositories the console takes questions about — is read exactly as `DIFFOX_ONE_BLOCK_REPOS`
is (`settings._repo_list`), and asked in one place (`settings.asks`): the rollout of the console's questions is our own
repositories first, then `*`, and emptying the variable is the rollback.
"""
from __future__ import annotations

import pytest

from diffox import naming
from diffox.service.settings import ConfigurationError, _ask_repos, _one_block_repos, asks, load
from tests.service.test_handler import _Settings

OURS = "octo-lab/code-review"


@pytest.mark.parametrize("raw", [None, "", "*", " * ", f"{OURS},acme/api", "Acme/Api", "acme/api,*", "no-slash"])
def test_it_reads_one_string_as_the_one_block_switch_does(raw):
    def read(parse):
        try:
            return parse(raw)
        except ConfigurationError:
            return "refused"

    assert read(_ask_repos) == read(_one_block_repos)


def test_the_switch_matches_the_repository_as_github_does_and_a_star_is_every_one():
    s = _Settings(ask_repos=(OURS,))
    assert asks(s, OURS) is True and asks(s, "octo-lab/code-review") is True
    assert asks(s, "acme/api") is False and asks(s, None) is False and asks(s, " ") is False
    assert asks(_Settings(), OURS) is False, "no setting, no questions"
    on = _Settings(ask_repos=_ask_repos("*"))
    assert asks(on, "a/b") is True and asks(on, None) is False


def test_load_reads_the_variable_and_emptied_is_the_rollback(monkeypatch, _min_env, capsys):
    assert load().ask_repos == ()
    monkeypatch.setenv("DIFFOX_ASK_REPOS", f"{OURS},acme/api")
    assert load().ask_repos == (OURS, "acme/api")
    assert "these repositories take questions in the console" in capsys.readouterr().err
    monkeypatch.setenv("DIFFOX_ASK_REPOS", "no-slash")
    with pytest.raises(ConfigurationError) as refused:
        load()
    assert naming.name("ASK_REPOS") in str(refused.value)
    monkeypatch.setenv("DIFFOX_ASK_REPOS", "")
    assert asks(load(), OURS) is False, "emptied is the rollback"
