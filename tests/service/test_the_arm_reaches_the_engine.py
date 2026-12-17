"""The arm travels the service's one channel: `engine_env` exports it, the review subprocess
reads it as `--arm`'s default; a blank value is no arm, and an unknown one is refused by name.

The two ends the publishing floor had until its reader was deleted on 2026-11-24, for the same
reason: the review runs in a SUBPROCESS whose `Config()` comes from defaults, so an arm the
service does not export does not exist for it — and the Anthropic key beside it would be a
credential with no reason to be used.
"""
from __future__ import annotations

import pytest

from diffox import naming
from diffox.arms import apply_arm
from diffox.config import Config
from diffox.harness.cli import build_parser, config_for
from diffox.service.engine import engine_env
from diffox.arms import ARMS, DEFAULT
from dataclasses import replace

VAR = naming.name("ARM")
#: An arm the variable names: diffox ultra's, so it is not the one nothing named runs (`sonnet-5.5` stood here until the lens
#: arms were deleted on 2026-11-24).
ARM = "look-ultra"


#: The configuration a review runs when nothing names an arm: the live engine (`arms.DEFAULT`, owner 2026-11-20),
#: no longer `Config()` untouched.
LIVE = replace(Config(), **ARMS[DEFAULT])


def _env(**kw):
    return engine_env(google_api_key="k", service_tier="standard", **kw)


def test_the_variable_is_written_only_when_there_is_an_arm():
    assert VAR not in _env()
    assert VAR not in _env(arm=None)
    assert _env(arm=ARM)[VAR] == ARM


def test_the_sender_settles_a_blank_and_a_padded_arm():
    """ABSENT, NOT EMPTY, the seat's and the floor's contract."""
    assert VAR not in _env(arm="   ")
    assert _env(arm=f" {ARM} ")[VAR] == ARM


@pytest.mark.parametrize("key", [None, ""])
def test_no_anthropic_key_is_no_variable(key):
    """ABSENT, NOT EMPTY: an exported `ANTHROPIC_API_KEY=` passes a presence check and fails
    at the vendor."""
    assert "ANTHROPIC_API_KEY" not in _env(anthropic_api_key=key)


def test_an_anthropic_key_is_exported_as_given():
    assert _env(anthropic_api_key="sk-ant-test")["ANTHROPIC_API_KEY"] == "sk-ant-test"


def _config(argv, monkeypatch, env=None):
    """EVERY ACCEPTED SPELLING IS CLEARED, for the reason the floor's `_config` gives."""
    for spelling in naming.spellings("ARM"):
        monkeypatch.delenv(spelling, raising=False)
    if env is not None:
        monkeypatch.setenv(VAR, env)
    return config_for(build_parser().parse_args(["review", *argv]))


def test_the_environment_applies_the_arm(monkeypatch):
    assert _config([], monkeypatch, env=ARM) == apply_arm(Config(), ARM)
    assert _config([], monkeypatch, env=ARM) not in (Config(), LIVE), \
        "POSITIVE CONTROL: the arm moves something, and is not what nothing named runs"


def test_nothing_set_is_the_live_engine(monkeypatch):
    assert _config([], monkeypatch) == LIVE


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_variable_is_no_arm(monkeypatch, value):
    assert _config([], monkeypatch, env=value) == LIVE


@pytest.mark.parametrize("value", ["sonnet", "LOOK-ULTRA", "sonnet-5.5-board", "shipped"])
def test_an_unknown_variable_is_refused_by_name_and_never_read_as_the_shipped_arm(
        monkeypatch, value):
    """A review that ran on the defaults while its caller asked for an arm is the absorbed
    error `CLAUDE.md` names. The refusal names the variable and the value. A deleted arm
    (`sonnet-5.5-board`, `shipped`: the lens arms went on 2026-11-24) is an unknown one."""
    with pytest.raises(SystemExit) as refused:
        _config([], monkeypatch, env=value)
    assert VAR in str(refused.value) and repr(value) in str(refused.value)


def test_the_flag_wins_over_the_variable_and_does_not_read_it(monkeypatch):
    assert _config(["--arm", "look"], monkeypatch, env=ARM) == apply_arm(Config(), "look")
    assert _config(["--arm", "look"], monkeypatch, env="junk") == apply_arm(Config(), "look")


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_flag_is_refused_and_never_falls_through_to_the_variable(monkeypatch, value):
    """`--arm "$ARM"` with the variable unset: the line named an arm and named it empty, so
    reading the environment instead would run an arm nobody asked for on the line."""
    with pytest.raises(SystemExit) as refused:
        _config(["--arm", value], monkeypatch, env=ARM)
    assert "--arm" in str(refused.value) and "names no arm" in str(refused.value)


def test_a_model_flag_beside_the_variable_is_a_hybrid_and_the_refusal_names_the_variable(
        monkeypatch):
    """Refused for `--arm`'s reason, and named by where the arm came from: the operator typed
    no `--arm`, so a refusal naming one would send them looking for it."""
    with pytest.raises(SystemExit) as refused:
        _config(["--finder-model", "claude-opus-5-5"], monkeypatch, env=ARM)
    said = str(refused.value)
    assert f"{VAR}={ARM}" in said and "--finder-model" in said and "--arm" not in said
    with pytest.raises(SystemExit) as flagged:  # POSITIVE CONTROL: the flag's own wording
        _config(["--arm", ARM, "--finder-model", "claude-opus-5-5"], monkeypatch)
    assert f"--arm {ARM}" in str(flagged.value)


def test_every_accepted_spelling_is_read(monkeypatch):
    old = naming.spellings("ARM")[-1]
    assert old != VAR, "POSITIVE CONTROL: there is a second spelling to read"
    for spelling in naming.spellings("ARM"):
        monkeypatch.delenv(spelling, raising=False)
    monkeypatch.setenv(old, ARM)
    assert config_for(build_parser().parse_args(["review"])) == apply_arm(Config(), ARM)
