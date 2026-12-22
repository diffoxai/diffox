"""A `gpt-` model id reaches OpenAI's own platform client from the command line, on `OPENAI_API_KEY` alone.

`harness/cli.build_client` registers the seat for a setting a review sends calls to, the look's gate finds a tool loop
behind it, a dry run does not refuse it, and the usage report does not count its key as one of Anthropic's.
"""
from __future__ import annotations

import os
from dataclasses import replace

import pytest

from diffox.config import Config
from diffox.harness import cli
from diffox.llm.envfile import MissingKeyError, load_env
from diffox.llm.openai_platform import OPENAI_PREFIX, OpenAIClient

LUNA = "gpt-6-luna"


def _openai_only():
    return replace(Config(), finder_model=LUNA, mechanical_model=LUNA)


def test_an_openai_only_configuration_builds_one_seat_and_needs_no_anthropic_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    llm = cli.build_client(_openai_only())
    assert list(llm._clients) == [OPENAI_PREFIX] and isinstance(llm._clients[OPENAI_PREFIX], OpenAIClient)
    assert llm.can_run_tools(LUNA)


def test_the_seat_demands_its_own_key_before_any_call(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(MissingKeyError, match="OPENAI_API_KEY"):
        cli.build_client(_openai_only())


def test_a_finder_on_openai_beside_an_anthropic_change_line_builds_both_seats(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    llm = cli.build_client(replace(Config(), finder_model=LUNA))
    assert sorted(llm._clients) == ["claude-", OPENAI_PREFIX]


def test_an_unpriced_model_is_refused_before_the_review_and_only_on_a_setting_a_call_reaches(monkeypatch):
    """`verify_model` is sent no call by the look, so an unpriced `gpt-` id there is neither given a seat nor refused."""
    from diffox.config import Refused
    from diffox.llm.openai_platform import UnservedModel

    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    with pytest.raises(UnservedModel, match="gpt-9-nova") as caught:
        cli.build_client(replace(_openai_only(), mechanical_model="gpt-9-nova"))
    assert isinstance(caught.value, Refused)
    llm = cli.build_client(replace(_openai_only(), verify_model="gpt-9-nova"))
    assert list(llm._clients) == [OPENAI_PREFIX]


@pytest.mark.parametrize("setting", ["finder_model", "mechanical_model"])
def test_a_dry_run_refuses_an_unpriced_model_as_the_review_does(setting, monkeypatch):
    """Exit 2 on both paths: the dry run's sentence is the one `build_client` raises."""
    from diffox.llm.openai_platform import UnservedModel

    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-test")
    config = replace(_openai_only(), **{setting: "gpt-9-nova"})
    said = cli._dry_run_refusal(config, None)
    with pytest.raises(UnservedModel) as caught:
        cli.build_client(config)
    assert said is not None and said == str(caught.value) and f"Config.{setting}='gpt-9-nova'" in said
    assert cli._dry_run_refusal(replace(_openai_only(), verify_model="gpt-9-nova"), None) is None


def test_a_dry_run_does_not_refuse_an_openai_finder_and_still_refuses_the_gateways():
    """The gateway's `openai/` id reaches the same model through a client with no tool loop."""
    assert cli._dry_run_refusal(_openai_only(), None) is None
    refusal = cli._dry_run_refusal(replace(Config(), finder_model="openai/gpt-6-luna"), None)
    assert refusal is not None and "openai/gpt-6-luna" in refusal


def test_the_usage_report_counts_only_anthropic_keys_as_anthropics():
    rows = [{"key_name": "ANTHROPIC_API_KEY"}, {"key_name": "OPENAI_API_KEY"}, {"key_name": "ANTHROPIC_API_KEY2"}]
    assert cli._anthropic_keys(rows) == {"ANTHROPIC_API_KEY": 1, "ANTHROPIC_API_KEY2": 1}
    assert cli._anthropic_keys([{"key_name": "OPENAI_API_KEY"}]) is None


def test_the_env_file_hands_the_openai_key_to_the_process(tmp_path, monkeypatch):
    """Absent from the loader's allow-list, a key in `.env` would never reach the client's `require_key`."""
    # SET, THEN DELETED, so the patch records the variable and takes back what `load_env` writes after the test.
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.delenv("OPENAI_API_KEY")
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=sk-proj-from-file\n")
    load_env(str(env))
    assert os.environ["OPENAI_API_KEY"] == "sk-proj-from-file"
