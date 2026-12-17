# tests/service/test_the_comment_v2_switch.py
"""`DIFFOX_COMMENT_V2_REPOS` is read exactly as `DIFFOX_ONE_BLOCK_REPOS` is (spec 2026-11-02, "Rollout and rollback").

ONE PARSER, TWO SWITCHES (`settings._repo_list`). These tests ask the new switch the questions the one-block switch's own
tests ask it (`test_the_living_block_is_found_from_github.py`, "the switch"), so the day the two readings differ is a red
test here rather than a rollout that reads its list one way and its operator another.
"""
from __future__ import annotations

import pytest

from diffox import naming
from diffox.service.settings import (
    ConfigurationError, _comment_v2_repos, _one_block_repos, comment_v2, load, one_block,
)
from tests.service.test_handler import _Settings

OURS = "octo-lab/code-review"


def test_unset_or_blank_names_no_repository():
    assert _comment_v2_repos(None) == () and _comment_v2_repos("") == () and _comment_v2_repos(" , ,") == ()


def test_repositories_are_read_lower_cased_trimmed_and_blank_free():
    assert _comment_v2_repos(" octo-lab/code-review ,, acme/api ") == (OURS, "acme/api")


@pytest.mark.parametrize("raw", ["acme", "acme/", "acme/api/extra", "acme/api,ACME/API", "*,acme/api", "*,*"])
def test_a_list_that_is_not_owner_slash_name_is_refused_naming_the_variable(raw):
    with pytest.raises(ConfigurationError) as refused:
        _comment_v2_repos(raw)
    assert naming.name("COMMENT_V2_REPOS") in str(refused.value)
    assert "acme" not in str(refused.value), "a refusal carries names, never values"


@pytest.mark.parametrize("raw", [None, "", "*", " * ", f"{OURS},acme/api", "Acme/Api", "acme/api,*", "no-slash"])
def test_both_switches_read_one_string_the_same_way(raw):
    """THE SHARED DERIVATION, asserted rather than assumed: one string, one answer — or one refusal — from both."""
    def read(parse):
        try:
            return parse(raw)
        except ConfigurationError:
            return "refused"

    assert read(_comment_v2_repos) == read(_one_block_repos)


def test_the_switch_matches_the_repository_as_github_does_and_answers_false_elsewhere():
    s = _Settings(comment_v2_repos=(OURS,))

    assert comment_v2(s, OURS) is True and comment_v2(s, "octo-lab/code-review") is True
    assert comment_v2(s, "acme/api") is False and comment_v2(s, None) is False and comment_v2(s, "  ") is False
    assert comment_v2(_Settings(), OURS) is False, "no setting, no new comment"


def test_a_star_is_every_repository_and_still_no_repository_for_an_event_that_names_none():
    on = _Settings(comment_v2_repos=_comment_v2_repos("*"))

    assert comment_v2(on, OURS) is True and comment_v2(on, "a/b") is True
    assert comment_v2(on, None) is False and comment_v2(on, "") is False


def test_the_two_switches_are_independent_fields():
    """Turning the new comment on does not turn the one-block page off in the settings: the HANDLER decides which page a
    repository on both lists gets (`comment_v2` wins), so the settings must hand it both answers unchanged."""
    s = _Settings(one_block_repos=(OURS,), comment_v2_repos=(OURS,))

    assert one_block(s, OURS) is True and comment_v2(s, OURS) is True
    assert one_block(_Settings(comment_v2_repos=(OURS,)), OURS) is False


def test_load_reads_the_variable_under_either_spelling_and_emptied_is_the_rollback(monkeypatch, _min_env):
    assert load().comment_v2_repos == ()
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "COMMENT_V2_REPOS", raising=False)
        monkeypatch.setenv(prefix + "COMMENT_V2_REPOS", f"{OURS},acme/api")
        assert load().comment_v2_repos == (OURS, "acme/api")
        monkeypatch.setenv(prefix + "COMMENT_V2_REPOS", "no-slash")
        with pytest.raises(ConfigurationError) as refused:
            load()
        assert prefix + "COMMENT_V2_REPOS" in str(refused.value)
        monkeypatch.setenv(prefix + "COMMENT_V2_REPOS", "")
        assert comment_v2(load(), OURS) is False, "emptied is the rollback"


def test_a_value_that_was_set_leaves_a_line_and_the_star_says_every_repository(capsys):
    _comment_v2_repos(f"{OURS},acme/api")
    err = capsys.readouterr().err
    assert naming.name("COMMENT_V2_REPOS") in err and "these repositories get the redrawn" in err and OURS in err

    _comment_v2_repos("*")
    err = capsys.readouterr().err
    assert "every repository gets the redrawn" in err and "these repositories" not in err

    _comment_v2_repos("")
    assert capsys.readouterr().err == "", "unset is the shipped state and says nothing"


def test_the_one_block_journal_line_is_unchanged_by_the_shared_parser(capsys):
    """The deploy README quotes this line (the deploy runbook, the one-block section)."""
    _one_block_repos("*")
    assert "is *, so every repository keeps one review block per pull request" in capsys.readouterr().err
    _one_block_repos(OURS)
    assert f"is set, so these repositories keep one review block per pull request: {OURS}" in capsys.readouterr().err
