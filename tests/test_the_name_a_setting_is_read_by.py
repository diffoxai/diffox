"""Which environment names this project WRITES and which it still READS.

🔴 THE RULE THIS FILE EXISTS FOR WAS PAID FOR BY THE LAST RENAME. `proofread` → `diffox`
broke six strings that left the process and came back — markers, bot marks, artifact
names — and every one of them broke the same way: the writer moved and a reader did not.
What was learned, and what this file pins, is that **readers take every spelling and
writers produce one**.

An environment variable is exactly that kind of string. It is written on the box, in a
systemd unit and in a CI secret, and read here — three writers a repository cannot change
in one commit. So the reader accepts `DIFFOX_*` and `PROOFREAD_*` both, the code writes
only `DIFFOX_*`, and the old spelling leaves when nothing live carries it — a query, not
a date.
"""
from __future__ import annotations

import pytest

from diffox import naming


def test_the_name_this_project_writes_is_the_new_one():
    assert naming.name("LANG") == "DIFFOX_LANG"


def test_a_reader_takes_the_new_spelling(monkeypatch):
    monkeypatch.delenv("PROOFREAD_LANG", raising=False)
    monkeypatch.setenv("DIFFOX_LANG", "tr")

    assert naming.value("LANG") == "tr"


def test_a_reader_still_takes_the_OLD_spelling(monkeypatch):
    """The half that makes the box safe to convert in either order."""
    monkeypatch.delenv("DIFFOX_LANG", raising=False)
    monkeypatch.setenv("PROOFREAD_LANG", "tr")

    assert naming.value("LANG") == "tr"


def test_the_NEW_spelling_wins_when_both_are_set(monkeypatch):
    """A box mid-conversion carries both. The one this project writes is the one that
    means what it says; the survivor is left over."""
    monkeypatch.setenv("PROOFREAD_LANG", "en")
    monkeypatch.setenv("DIFFOX_LANG", "tr")

    assert naming.value("LANG") == "tr"


def test_an_absent_name_is_None_and_not_the_empty_string(monkeypatch):
    """`CLAUDE.md`: a missing measurement is recorded as `None`, never as a value."""
    for spelling in naming.spellings("LANG"):
        monkeypatch.delenv(spelling, raising=False)

    assert naming.value("LANG") is None
    assert naming.value("LANG", default="en") == "en"


def test_a_BLANK_value_is_absent_when_the_caller_asks_for_usable(monkeypatch):
    """`PROOFREAD_ADMIN_TOKEN=` in a compose file is the commonest deployment mistake
    there is, and a panel guarded by the empty string is guarded by nothing — the rule
    behind the hosted service's settings reader, kept here across both spellings."""
    monkeypatch.setenv("DIFFOX_ADMIN_TOKEN", "   ")
    monkeypatch.delenv("PROOFREAD_ADMIN_TOKEN", raising=False)

    assert naming.usable("ADMIN_TOKEN") is None
    assert naming.value("ADMIN_TOKEN") == "   ", "value() does not judge, usable() does"


def test_a_blank_NEW_spelling_does_not_hide_a_usable_OLD_one(monkeypatch):
    """The precedence rule above is about which name MEANS something; a name exported
    with nothing behind it does not, and letting it mask the old value would take the
    panel down on a box halfway through the conversion."""
    monkeypatch.setenv("DIFFOX_ADMIN_TOKEN", "")
    monkeypatch.setenv("PROOFREAD_ADMIN_TOKEN", "hunter2")

    assert naming.usable("ADMIN_TOKEN") == "hunter2"


def test_a_suffix_is_never_given_with_its_prefix():
    """The one way to misuse this: `value("PROOFREAD_LANG")` would look for
    `DIFFOX_PROOFREAD_LANG` and answer `None` forever, silently."""
    with pytest.raises(ValueError):
        naming.value("PROOFREAD_LANG")
    with pytest.raises(ValueError):
        naming.name("DIFFOX_LANG")


def test_no_migrated_read_uses_the_MASKING_primitive():
    """🔴 A BLANK NEW SPELLING MUST NOT HIDE A USABLE OLD ONE, AND THIS IS THE CODE FORM
    OF A FAILURE THAT ALREADY HAPPENED ON THE BOX. `PROOFREAD_ADMIN_TOKEN` was renamed in
    the env file before the reader that takes both spellings was deployed; the panel
    stopped mounting and answered 404. `usable` is written for exactly that, and `value`
    — which returns a blank canonical spelling verbatim — reintroduces it at any call
    site that treats blank as absent. Every migrated read does.
    """
    import pathlib

    offenders = []
    for path in list(pathlib.Path("src").rglob("*.py")) + list(pathlib.Path("tools").rglob("*.py")):
        if path.name == "naming.py":
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if "naming.value(" in line and not line.lstrip().startswith("#"):
                offenders.append(f"{path}:{n}")

    assert not offenders, ("these read a setting through the primitive that lets a blank "
                           f"DIFFOX_* mask a usable PROOFREAD_*: {offenders}")
