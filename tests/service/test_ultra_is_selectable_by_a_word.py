"""`DIFFOX_ULTRA_SELECTABLE`: the box's one statement that it serves diffox ultra.

Off unless a word that means on is typed (`open_signup`'s polarity: a typo must not switch on a product
whose keys and spend nobody checked). A value the operator typed always gets one journal line saying
what the service read; an unset one is silent, because unset is the shipped state and the console shows
it — no choice is offered.
"""
from __future__ import annotations

import pytest

from diffox import naming
from diffox.service.settings import Settings, load


def _set(monkeypatch, suffix, value):
    for prefix in naming.PREFIXES:
        monkeypatch.delenv(prefix + suffix, raising=False)
    monkeypatch.setenv(naming.name(suffix), value)


def test_ultra_is_not_selectable_until_the_box_says_so(_min_env):
    assert Settings.ultra_selectable is False
    assert load().ultra_selectable is False


@pytest.mark.parametrize("value, want", [
    ("1", True), ("true", True), ("yes", True), ("on", True), ("ON", True), (" on ", True),
    ("0", False), ("false", False), ("off", False), ("yse", False),
    ("", False),   # blank is ABSENT (`naming.usable`), so the code's own default governs
])
def test_only_a_word_that_means_on_turns_it_on(monkeypatch, _min_env, value, want):
    _set(monkeypatch, "ULTRA_SELECTABLE", value)
    assert load().ultra_selectable is want


@pytest.mark.parametrize("value, state", [("1", "is selectable"), ("yse", "is NOT selectable"),
                                          ("0", "is NOT selectable")])
def test_a_value_the_operator_typed_gets_ONE_line_naming_the_variable_and_the_state(
        monkeypatch, _min_env, capsys, value, state):
    """One line carries all of it — `grep ULTRA_SELECTABLE` returns lines, and the operator must not get
    the half that names the variable without the half that names the state (`_announced_signup`)."""
    _set(monkeypatch, "ULTRA_SELECTABLE", value)
    load()
    named = [line for line in capsys.readouterr().err.splitlines() if "DIFFOX_ULTRA_SELECTABLE" in line]
    assert len(named) == 1, named
    assert f"diffox ultra {state}" in named[0] and repr(value) in named[0], named[0]


def test_the_line_names_the_SPELLING_the_operator_actually_typed(monkeypatch, _min_env, capsys):
    """A box that still carries the older prefix (`naming.PREFIXES`) is read, and the operator who greps
    the journal for the name THEY typed has to find it. A line that always printed this project's own
    spelling would answer them about a variable they never set — and passed the whole suite, because every
    other test here sets the new spelling (the final review's mutant)."""
    new, old = naming.name("ULTRA_SELECTABLE"), naming.spellings("ULTRA_SELECTABLE")[-1]
    assert old != new, "POSITIVE CONTROL: there is an older spelling to set"
    for spelling in naming.spellings("ULTRA_SELECTABLE"):
        monkeypatch.delenv(spelling, raising=False)
    monkeypatch.setenv(old, "1")
    assert load().ultra_selectable is True
    named = [line for line in capsys.readouterr().err.splitlines() if "ULTRA_SELECTABLE" in line]
    assert len(named) == 1, named
    assert old in named[0] and new not in named[0], named[0]


@pytest.mark.parametrize("value", [None, ""])
def test_an_unset_or_blank_switch_says_nothing(monkeypatch, _min_env, capsys, value):
    if value is not None:
        _set(monkeypatch, "ULTRA_SELECTABLE", value)
    load()
    assert "ULTRA" not in capsys.readouterr().err
