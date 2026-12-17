"""The change line's sentence written from the code (`change_line.FromCode`, `Decision.basis`): the decision, the carrying,
the settling and the label it wears. The call that writes it is `test_the_change_sentence_from_the_code.py`'s; the wire
to the handler is `test_the_handler_writes_the_change_line_from_the_code.py`'s.

Every test that expects a refusal carries a positive control: the same input, made to qualify, is accepted.
"""
from __future__ import annotations

import pytest

from diffox.comment import change_line, i18n
from diffox.comment import summary as comment_summary
from diffox.comment.summary import CHANGE_SENTENCE_MAX
from diffox.service import diary_summary as ds

_INTENT = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}
_CODE = change_line.FromCode(text="Rejects a negative amount before it is charged.", kind="bugfix", attempted=True,
                             calls=1, dollars=0.0007, seconds=1.2)


def _decide(intent=_INTENT, *, first=True, changed=200, why_not=None, code=_CODE):
    return change_line.decide(intent, this=change_line.Round(why_not, first), changed=changed, code=code)


# --- the type word -------------------------------------------------------------------------------------------------------

def test_every_kind_the_diary_accepts_has_a_type_word_or_none_and_nothing_else_is_mapped():
    """DERIVED FROM THE DIARY'S OWN SET (`diary_summary._KINDS`), not retyped: a kind the diary gains is a failing test here
    and not a sentence with no type word. Every value is a word of ours (`summary._CHANGE_TYPE_KEYS`) or `None`, and `other`
    is the one that has none."""
    assert set(change_line.CODE_KIND_TYPES) == set(ds._KINDS)
    for kind, word in change_line.CODE_KIND_TYPES.items():
        assert word is None or word in comment_summary._CHANGE_TYPE_KEYS, (kind, word)
        assert change_line.type_of_code_kind(kind) == word
    assert change_line.type_of_code_kind("other") is None
    assert [change_line.type_of_code_kind(k) for k in ("feat", "fix", "docs")] == ["feature", "bugfix", "docs"]
    for not_a_kind in ("auto", "bugfix", "", None, 3, ["fix"]):
        assert change_line.type_of_code_kind(not_a_kind) is None, not_a_kind


def test_the_installations_languages_are_the_diarys():
    """The line speaks `i18n.resolve(lang)` and the stage asks `ds.system_text(lang)`: a language one of them has and the
    other has not would put a sentence under a heading it was not written for."""
    assert set(i18n.TABLES) == set(ds.LANGUAGE_IN_ENGLISH)


# --- who writes ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("why_not,first,changed,expected", [
    (None, True, 200, True),
    (None, True, None, True),                                   # an unreadable diff is not a small one
    (None, True, change_line.SMALL_CHANGE_LINES, True),
    (None, True, change_line.SMALL_CHANGE_LINES - 1, False),    # held back for size: not worth a call
    (None, False, 200, False),                                  # a later round follows
    (None, None, 200, False),                                   # a round nobody could count may carry a line
    ("board", True, 200, False),
    ("off", True, 200, False),
    ("turned_off", True, 200, False),
])
def test_only_a_known_first_round_over_the_size_rule_writes_from_the_code(why_not, first, changed, expected):
    assert change_line.writes_its_own(change_line.Round(why_not, first), changed) is expected


# --- the decision -------------------------------------------------------------------------------------------------------

def test_a_sentence_from_the_code_is_the_line_with_its_own_type_word_and_basis():
    got = _decide()
    assert (got.show, got.why_not, got.sentence, got.kind, got.basis) == (True, None, _CODE.text, "bugfix", "code")
    assert got.carried is False
    control = _decide(code=None)
    assert (control.sentence, control.kind, control.basis) == (_INTENT["summary"], "feature", None), "the control"


def test_a_sentence_from_the_code_needs_no_intent():
    """The engine's intent failing (not recorded, or too long) no longer costs the pull request its line when the code's
    sentence was written; without it the reasons are what they always were."""
    for missing in (None, {}, {"summary": "  "}):
        assert _decide(missing).show is True
        assert _decide(missing, code=None).why_not == "not_recorded", "the control"
    too_long = {"summary": "x" * (CHANGE_SENTENCE_MAX + 1), "change_type": "feature"}
    assert _decide(too_long).show is True
    assert _decide(too_long, code=None).why_not == "too_long", "the control"


@pytest.mark.parametrize("text", [None, "", "   ", "​", "<!-- diffox:summary -->", "x" * (CHANGE_SENTENCE_MAX + 1)])
def test_a_sentence_the_line_cannot_print_is_no_sentence_and_the_engines_stands(text):
    got = _decide(code=change_line.FromCode(text=text, kind="fix", attempted=True, calls=1))
    assert (got.sentence, got.kind, got.basis) == (_INTENT["summary"], "feature", None), repr(text)
    ok = _decide(code=change_line.FromCode(text="x", kind="bugfix", attempted=True, calls=1))
    assert (ok.sentence, ok.basis) == ("x", "code"), "the control: one thing a reader can see"


def test_a_failed_call_leaves_the_engines_sentence_exactly_as_it_was():
    failed = change_line.FromCode(why_not="invalid", attempted=True, calls=2, dollars=0.0013, reasons=("words", "kind"))
    assert _decide(code=failed) == _decide(code=None)
    assert _decide(code=failed).basis is None


def test_the_switches_and_a_later_round_come_before_the_sentence():
    assert _decide(why_not="board") == change_line.Decision(False, "board")
    assert _decide(first=False).why_not == "no_earlier_line"
    assert _decide().show is True, "the control"


def test_a_small_change_keeps_a_code_sentence_with_its_basis():
    got = _decide(changed=3)
    assert (got.show, got.why_not, got.sentence, got.kind, got.lines, got.basis) == (
        False, "small_change", _CODE.text, "bugfix", 3, "code")


# --- settling ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_a_sentence_from_the_code_is_drawn_as_it_stands_in_every_language_and_no_reader_is_asked(lang):
    payload, record = change_line.settle(_decide(), lang=lang, sentence=None)
    assert payload == {"type": "bugfix", "text": _CODE.text, "basis": "code"}
    assert record == {"shown": True, "why_not": None, "lang": lang, "source": _CODE.text, "kind": "bugfix",
                      "carried": False, "basis": "code", "sentence": _CODE.text}
    assert "reasons" not in record and "seconds" not in record, "no reader call was made"


def test_the_engines_sentence_settles_with_no_basis_key_at_all():
    payload, record = change_line.settle(_decide(code=None), lang="en", sentence=None)
    assert payload == {"type": "feature", "text": _INTENT["summary"]}
    assert "basis" not in record
    not_asked = change_line.settle(_decide(code=None), lang="tr", sentence=None)[1]
    assert not_asked["why_not"] == "not_asked", "the control: a non-English engine sentence still needs its reader"


def test_a_held_code_sentence_is_stored_with_its_basis_and_the_ending_that_cannot_know_keeps_it():
    decision = _decide(changed=3)
    record = change_line.settle(decision, lang="tr", sentence=None)[1]
    assert record == {"shown": False, "why_not": "small_change", "lang": "tr", "source": _CODE.text, "kind": "bugfix",
                      "lines": 3, "basis": "code"}
    assert change_line.unsettled(decision) == {"source": _CODE.text, "kind": "bugfix", "lines": 3, "basis": "code"}
    assert change_line.unsettled(_decide()) == {"source": _CODE.text, "kind": "bugfix", "basis": "code"}
    assert change_line.unsettled(_decide(code=None)) == {"source": _INTENT["summary"], "kind": "feature"}


# --- carrying ----------------------------------------------------------------------------------------------------------

def _earlier(**over):
    return {"shown": True, "why_not": None, "lang": "tr", "source": _CODE.text, "sentence": _CODE.text, "kind": "bugfix",
            "carried": False, "first_round": True, "basis": "code", **over}


def test_a_later_round_carries_a_code_sentence_in_the_language_it_was_written_in():
    decision, ready = change_line.follow([_earlier()], lang="tr", changed=5)
    assert (decision.show, decision.carried, decision.sentence, decision.kind, decision.basis) == (
        True, True, _CODE.text, "bugfix", "code")
    assert ready is not None and ready.text == _CODE.text and ready.attempted is False
    settled = change_line.settle(decision, lang="tr", sentence=ready)
    assert settled[0] == {"type": "bugfix", "text": _CODE.text, "basis": "code"}
    assert settled[1]["carried"] is True and settled[1]["basis"] == "code", "the chain does not end"


def test_a_code_sentence_is_not_carried_into_another_language_but_the_engines_is():
    """It was not translated from anything, so the reader that puts the engine's sentence into a language is not asked
    about it, and a sentence under a heading it was not written for is the defect `settle` exists to refuse."""
    assert change_line.follow([_earlier()], lang="en", changed=5) is None
    assert change_line.follow([_earlier(lang="de")], lang="tr", changed=5) is None
    assert change_line.follow([_earlier(lang=None)], lang="tr", changed=5) is None
    no_lang = {k: v for k, v in _earlier().items() if k != "lang"}
    assert change_line.follow([no_lang], lang="tr", changed=5) is None
    engines = _earlier(source=_INTENT["summary"], sentence=_INTENT["summary"], kind="feature")
    del engines["basis"]
    got = change_line.follow([engines], lang="en", changed=5)
    assert got is not None and got[0].basis is None, "the control: the engine's sentence is carried across languages"


def test_a_held_code_sentence_is_counted_and_shown_with_its_basis_when_the_pull_request_grows():
    held = {"shown": False, "why_not": "small_change", "lang": "tr", "source": _CODE.text, "kind": "bugfix",
            "lines": 5, "first_round": True, "basis": "code"}
    again, _ = change_line.follow([held], lang="tr", changed=3)
    assert (again.show, again.why_not, again.lines, again.basis) == (False, "small_change", 8, "code")
    shown, _ = change_line.follow([held], lang="tr", changed=change_line.SMALL_CHANGE_LINES)
    assert (shown.show, shown.carried, shown.basis) == (True, True, "code")


def test_the_first_round_that_is_passed_over_for_its_language_lets_the_next_record_speak():
    """A first round's record in another language is passed over like any record that cannot be drawn: the newest record
    that can be is what the round follows (`follow` says which sentence — the first round's when one can be drawn)."""
    newer = _earlier(first_round=False, source="Renames a helper.", sentence="Renames a helper.", kind=None)
    got = change_line.follow([newer, _earlier(lang="de")], lang="tr", changed=5)
    assert got is not None and got[0].sentence == "Renames a helper."


# --- the label ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_a_sentence_from_the_code_wears_its_own_label_and_the_engines_keeps_the_authors(lang):
    table = i18n.TABLES[lang]
    with i18n.speaking(lang):
        typed = comment_summary._change_line({"type": "bugfix", "text": "x", "basis": "code"})
        plain = comment_summary._change_line({"type": "chore", "text": "x", "basis": "code"})
        engines = comment_summary._change_line({"type": "bugfix", "text": "x"})
        engines_plain = comment_summary._change_line({"type": "chore", "text": "x"})
    assert typed == [table["c.line_typed_code"].format(kind=table["c.type_bugfix"], sentence="x"), ""]
    assert plain == [table["c.line_plain_code"].format(sentence="x"), ""]
    assert engines == [table["c.line_typed"].format(kind=table["c.type_bugfix"], sentence="x"), ""]
    assert engines_plain == [table["c.line_plain"].format(sentence="x"), ""]
    # THE POINT OF THE TWO KEYS: the author's account is not claimed for a reading of the code.
    assert typed[0] != engines[0] and plain[0] != engines_plain[0]
    assert typed[0].startswith(f"**{table['c.type_bugfix']}**"), typed
    assert "author" not in typed[0].lower() and table["c.line_plain"].split("{")[0].strip() not in plain[0]


def test_a_basis_that_is_not_the_one_value_is_the_engines_sentence_and_wears_its_label():
    """Only `"code"` takes the unattributed label; a payload that is hand-made, stale or wrong gets the one that says whose
    account it is, because the unattributed label is the claim."""
    engines = comment_summary._change_line({"type": "bugfix", "text": "x"})
    for basis in (None, "", "author", "Code", 1, True, ["code"]):
        assert comment_summary._change_line({"type": "bugfix", "text": "x", "basis": basis}) == engines, basis
    assert comment_summary._change_line({"type": "bugfix", "text": "x", "basis": "code"}) != engines, "the control"


def test_the_two_new_keys_are_in_every_table_with_the_slots_their_renderer_fills():
    for code, table in i18n.TABLES.items():
        assert "{kind}" in table["c.line_typed_code"] and "{sentence}" in table["c.line_typed_code"], code
        assert "{kind}" not in table["c.line_plain_code"] and "{sentence}" in table["c.line_plain_code"], code
