"""A reader of another language gets the sentence in theirs or not at all (C3)."""
from __future__ import annotations

import threading

import pytest

from diffox.comment import change_line, i18n
from diffox.comment.summary import CHANGE_SENTENCE_MAX
from diffox.translate import gate

#: A REAL PAIR, from the round's archive (`brief/translate_rows.jsonl`, diffox#1018, 2026-10-12): the engine's
#: sentence and the reader seat's Turkish for it. `gate.check` accepted 36 of the 37 pairs in that file.
_SOURCE = ("Makes blog page titles fall back to the headline alone when the 'headline · diffox' pair would exceed "
           "the 70-character limit, so search engines like Bing no longer flag the titles as too long, and adds "
           "tests covering the rule.")
_TURKISH = ("Blog sayfası başlıklarında 'headline · diffox' ikilisi 70 karakter sınırını aşacaksa yalnızca başlığı "
            "(headline) kullanır; böylece Bing gibi arama motorları başlıkları artık çok uzun olarak işaretlemez, "
            "ayrıca bu kuralı kapsayan testler ekler.")

#: THE ENGINE'S OWN OUTPUT FOR A PULL REQUEST DESCRIBED IN TURKISH (recorded 2026-10-12, one draw): the intent
#: sentence came back in Turkish, so a Turkish installation's reader call is handed a sentence that needs nothing.
_ALREADY_TURKISH = ("Blog sayfası başlık üretimini, 'başlık · diffox' çifti 70 karakteri aşınca yalnızca başlığı "
                    "kullanacak şekilde değiştirir (Bing'in çok uzun diye işaretlediği sayfalar için) ve bu kuralı "
                    "sınayan testler ekler.")


class _Client:
    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.asked, self.usage = answer, raises, [], []

    def complete_structured(self, **kwargs):
        self.asked.append(kwargs)
        if self.raises is not None:
            raise self.raises
        return self.answer

    def dollars(self):
        return 0.0021


def _ask(client, lang="tr", **kw):
    return change_line.reader_sentence(_SOURCE, lang, client=client, **kw)


def test_a_translation_the_gate_accepts_is_the_text():
    got = _ask(_Client({"text": _TURKISH}))

    assert (got.attempted, got.text, got.why_not) == (True, _TURKISH, None)
    assert got.dollars == 0.0021


def test_the_prompt_names_the_language_carries_its_glossary_and_closes_its_schema():
    client = _Client({"text": _TURKISH})
    _ask(client)
    asked = client.asked[0]

    assert "Turkish" in asked["system"] and asked["user"] == _SOURCE
    for word in change_line.GLOSSARY["tr"].values():
        assert word in asked["system"], word
    assert asked["schema"]["additionalProperties"] is False


def _console_table(code: str) -> dict:
    import json
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox" / "service" / "strings"
    return json.loads((root / f"{code}.json").read_text(encoding="utf-8"))


def test_every_glossary_word_is_a_word_the_products_own_tables_use():
    """The comment's tables and the console's: since the level left the pull request (2026-10-27) the product's word for
    "sensitivity" is the console's alone — the operator's history feed still names the setting it once was."""
    assert sorted(change_line.GLOSSARY) == sorted(code for code in i18n.TABLES if code != "en")
    for code, words in change_line.GLOSSARY.items():
        blob = ("\n".join(i18n.TABLES[code].values()) + "\n" + "\n".join(_console_table(code).values())).lower()
        assert sorted(words) == ["finding", "pull request", "review", "sensitivity"], code
        for term, word in words.items():
            assert word.lower() in blob, (code, term, word)


def test_the_glossarys_word_for_sensitivity_is_the_plain_word():
    """THE PLAIN WORD, NOT THE UNITS ARMS' NOUN (2026-10-24): the glossary goes to the translator with every customer's change
    sentence, where "sensitivity" can be a sensor's or a search's case sensitivity, so its value is the language's plain word —
    the console's own word for the setting (`tx("sensitivity")`, the label the operator's history feed still prints), read
    off the console's table, never typed here."""
    for code, words in change_line.GLOSSARY.items():
        plain = _console_table(code)["sensitivity"]
        assert plain and plain.lower() != _console_table(code)["Settings"].lower(), (code, "POSITIVE CONTROL: a word was read")
        assert words["sensitivity"].lower() == plain.lower(), (code, words["sensitivity"], plain)


@pytest.mark.parametrize("answer", [{"text": _SOURCE}, {"text": _SOURCE, "already_in_language": False}])
def test_the_english_sentence_handed_back_is_refused(answer):
    """FAILS CLOSED: the reader did not say the sentence was already Turkish — it said no, or said nothing — so an
    English sentence under a Turkish heading is what this is, and it draws no line (C3)."""
    got = _ask(_Client(answer))

    assert (got.text, got.why_not) == (None, "refused")
    assert any("untranslated" in reason for reason in got.reasons), got.reasons


# --- a sentence that was already in the reader's language --------------------------------------------------------

def test_the_gate_has_no_quarrel_with_a_sentence_handed_back_unchanged():
    """The premise of the tests below: `gate.check` reads literals and growth, and an identity pair loses none and
    grows by nothing. If it refused one, the reader's word could not carry the sentence through `check` at all."""
    assert gate.check(_ALREADY_TURKISH, _ALREADY_TURKISH, max_length=CHANGE_SENTENCE_MAX, lang="tr") == []


def test_a_sentence_already_in_the_readers_language_is_accepted_on_the_readers_word():
    """A pull request described in Turkish gets a Turkish sentence from the engine. The reader hands it back
    unchanged, which is the right answer, and `check` refused it as untranslated: a paid call and no line, every
    time, for the installations the call exists for. The reader now says so itself, and its word is what is read."""
    got = change_line.reader_sentence(
        _ALREADY_TURKISH, "tr", client=_Client({"text": _ALREADY_TURKISH, "already_in_language": True}))

    assert (got.attempted, got.text, got.why_not, got.reasons) == (True, _ALREADY_TURKISH, None, [])
    assert got.dollars == 0.0021, "the call was made and is priced like any other"


@pytest.mark.parametrize("answer", [
    {"text": _ALREADY_TURKISH, "already_in_language": False},
    {"text": _ALREADY_TURKISH},
    {"text": _ALREADY_TURKISH, "already_in_language": None},
    {"text": _ALREADY_TURKISH, "already_in_language": "true"},
    {"text": _ALREADY_TURKISH, "already_in_language": 1},
])
def test_an_unchanged_sentence_without_the_readers_word_is_refused_as_untranslated(answer):
    """`is True` and nothing looser: a flag that is false, absent, null, a string or a number is not the reader
    saying so, and the same Turkish sentence that is accepted above is refused here — which is what makes that test
    one about the flag and not about the sentence."""
    got = change_line.reader_sentence(_ALREADY_TURKISH, "tr", client=_Client(answer))

    assert (got.attempted, got.text, got.why_not) == (True, None, "refused"), answer
    assert got.reasons == ["the sentence came back untranslated"], got.reasons


@pytest.mark.parametrize("flag", [True, False])
def test_a_sentence_that_differs_is_read_without_the_flag(flag):
    """The flag answers one question — may an UNCHANGED sentence stand — and a translation does not ask it."""
    got = _ask(_Client({"text": _TURKISH, "already_in_language": flag}))

    assert (got.text, got.why_not) == (_TURKISH, None)


def test_the_readers_word_carries_an_unchanged_sentence_past_one_rule_and_no_other():
    """Everything else `check` refuses is still refused with the flag set: here, an unchanged sentence in a fence."""
    fenced = "```\n" + _ALREADY_TURKISH + "\n```"

    assert change_line.check(_ALREADY_TURKISH, _ALREADY_TURKISH, lang="tr", already_in_language=True) == []
    assert change_line.check(fenced, fenced, lang="tr", already_in_language=True) != []


def test_the_reader_is_asked_whether_the_sentence_was_already_in_its_language():
    system, _user, schema = change_line.prompt(_ALREADY_TURKISH, "tr")

    assert "already written in Turkish" in system and "unchanged" in system
    assert schema["properties"]["already_in_language"] == {"type": "boolean"}
    assert sorted(schema["required"]) == ["already_in_language", "text"]


@pytest.mark.parametrize("answer", [
    {"text": _TURKISH + "\n\nİkinci paragraf."},
    {"text": "```\n" + _TURKISH + "\n```"},
    {"text": ""},
    {"text": None},
    {},
    "not a mapping",
    {"text": _TURKISH + " " + "Bu değişiklik ayrıca başka şeyler de yapar. " * 12},
])
def test_an_answer_of_the_wrong_shape_is_refused_with_its_reasons(answer):
    got = _ask(_Client(answer))

    assert (got.attempted, got.text, got.why_not) == (True, None, "refused"), answer
    assert got.reasons, "a refusal that cannot say why is a number nobody can act on"


#: A pair built for the gap between the gate's ceiling and the printed line's: a 413-character source (`decide`
#: admits it, at most 420) and a 486-character one-line Turkish sentence that `gate.check(source, text,
#: max_length=420, lang="tr")` ALONE accepts, because its ceiling is 1.3 x the source = 536. `_SHORT_TURKISH` is
#: the control: 324 characters, accepted by both.
_LONG_SOURCE = ("Makes the settings page remember which tab the reader last opened, so that coming back to it from "
                "another page lands on the same tab instead of the first one, and moves the remembered choice out "
                "of the URL into the browser's own storage so shared links no longer carry it, with tests covering "
                "both the restore and the fallback when nothing was stored, and a note for the maintainers on "
                "where the choice now lives.")
_LONG_TURKISH = ("Ayarlar sayfasının okuyucunun en son açtığı sekmeyi hatırlamasını sağlar; böylece başka bir "
                 "sayfadan geri dönüldüğünde ilk sekme yerine aynı sekme açılır, ayrıca hatırlanan seçimi adres "
                 "çubuğundan çıkarıp tarayıcının kendi depolama alanına taşır, bu sayede paylaşılan bağlantılar "
                 "artık bu seçimi taşımaz, ve hem geri yüklemeyi hem de hiçbir şey saklanmamışken devreye giren "
                 "yedek davranışı kapsayan testler ekler, ayrıca seçimin artık nerede durduğunu bakımcılara "
                 "anlatan bir not ekler.")
_SHORT_TURKISH = ("Ayarlar sayfasının en son açılan sekmeyi hatırlamasını sağlar; böylece başka sayfadan "
                  "dönüldüğünde ilk sekme yerine aynı sekme açılır, seçimi adres çubuğundan tarayıcının depolama "
                  "alanına taşır ve paylaşılan bağlantılar bunu taşımaz, ayrıca geri yükleme ile yedek davranışı "
                  "kapsayan testler ve bakımcılar için bir not ekler.")


def test_the_fixture_for_the_printed_limit_is_the_shape_the_gate_alone_lets_through():
    """The pair is only a control if the gate really accepts it: this is the premise of the two tests below."""
    assert 330 <= len(_LONG_SOURCE) <= CHANGE_SENTENCE_MAX
    assert CHANGE_SENTENCE_MAX < len(_LONG_TURKISH) <= 540 and "\n" not in _LONG_TURKISH
    assert len(_SHORT_TURKISH) <= CHANGE_SENTENCE_MAX
    assert gate.check(_LONG_SOURCE, _LONG_TURKISH, max_length=CHANGE_SENTENCE_MAX, lang="tr") == []
    assert gate.check(_LONG_SOURCE, _SHORT_TURKISH, max_length=CHANGE_SENTENCE_MAX, lang="tr") == []


def test_a_translation_the_renderer_would_drop_is_refused_though_the_gate_accepts_it():
    long = change_line.reader_sentence(_LONG_SOURCE, "tr", client=_Client({"text": _LONG_TURKISH}))
    short = change_line.reader_sentence(_LONG_SOURCE, "tr", client=_Client({"text": _SHORT_TURKISH}))

    assert (long.attempted, long.text, long.why_not) == (True, None, "refused")
    assert any("longer than 420 characters" in reason for reason in long.reasons), long.reasons
    assert (short.text, short.why_not) == (_SHORT_TURKISH, None)


def test_a_refused_long_translation_is_settled_as_no_line_and_not_as_a_shown_one():
    long = change_line.reader_sentence(_LONG_SOURCE, "tr", client=_Client({"text": _LONG_TURKISH}))
    decision = change_line.Decision(show=True, why_not=None, sentence=_LONG_SOURCE, kind="feature")

    assert len(long.reasons) == 1 and isinstance(long.seconds, float), "the control: there is a why and a how long"
    assert change_line.settle(decision, lang="tr", sentence=long) == (
        None, {"shown": False, "why_not": "refused", "lang": "tr", "reasons": long.reasons, "seconds": long.seconds,
               "source": _LONG_SOURCE, "kind": "feature"})


def test_a_readers_text_that_prints_nothing_is_no_sentence():
    """The reader's half of `decide`'s rule: a text of zero-width characters is truthy, differs from the source and
    loses no literal the gate protects when the source has none — and would be settled `shown: True` over a line
    the renderer does not draw. The source here has no number, name or quote for the gate to miss."""
    plain = "Adds a configurable limit on the number of anonymous devices."

    assert gate.check(plain, "\u200b", max_length=CHANGE_SENTENCE_MAX, lang="tr") == [], "the premise: the gate alone accepts it"
    got = change_line.reader_sentence(plain, "tr", client=_Client({"text": "\u200b"}))
    assert (got.text, got.why_not, got.reasons) == (None, "refused", ["the model returned no sentence"])


@pytest.mark.parametrize("answer", [{"text": 123}, {"text": ["a"]}])
def test_a_truthy_text_that_is_not_a_string_is_refused_with_a_reason(answer):
    got = _ask(_Client(answer))

    assert (got.attempted, got.text, got.why_not) == (True, None, "refused")
    assert got.reasons


def test_a_client_that_cannot_price_itself_still_hands_back_the_accepted_text():
    class _Unpriced(_Client):
        def dollars(self):
            raise RuntimeError("no ledger")

    got = _ask(_Unpriced({"text": _TURKISH}))

    assert (got.text, got.why_not, got.dollars) == (_TURKISH, None, None)


def test_a_call_that_raises_is_died_and_raises_nothing_here():
    got = _ask(_Client(raises=RuntimeError("the vendor said no")))

    assert (got.attempted, got.text, got.why_not) == (True, None, "died")


def test_no_client_is_not_an_attempt():
    got = _ask(None)

    assert (got.attempted, got.text, got.why_not) == (False, None, "no_client")


def test_a_deadline_already_spent_is_late_and_nothing_was_attempted():
    """SKIPPED: the call never started, so it is no attempt and there is no price to read."""
    got = _ask(_Client({"text": _TURKISH}), deadline_s=0.0)

    assert (got.attempted, got.text, got.why_not, got.dollars) == (False, None, "late", None)


def test_a_call_still_running_when_the_deadline_passes_is_late_and_was_attempted():
    """UNFINISHED: the call began and its answer was abandoned, which `attempted` must say.

    THE CLOCK IS THE TEST'S, SO THE OUTCOME IS NOT THE SCHEDULER'S. With a real deadline the worker thread had to
    take the item inside it or `fan_out` answered SKIPPED — `attempted=False`, a different record — and a margin
    of half a second is a bet on how loaded the machine is (the CI box runs this suite shuffled beside production).
    `fan_out` reads `_now` once for its start and once more, on the calling thread, to size its wait; that second
    reading is held here until the fake client says it has been entered, and then answers a time past the deadline.
    So the wait is zero and the call is open, in that order, on any machine. The worker threads read the same
    clock (`fan_out`'s docstring), and to them it stands still.
    """
    entered, release = threading.Event(), threading.Event()
    waiting_thread = threading.get_ident()
    read_here: list = []

    def clock():
        if threading.get_ident() != waiting_thread:
            return 0.0
        read_here.append(1)
        if len(read_here) == 1:
            return 0.0
        entered.wait(timeout=30)   # a way out if the call never opens; the assertion below says so
        return change_line.DEADLINE_S + 1.0

    class _Slow(_Client):
        def complete_structured(self, **kwargs):
            entered.set()
            release.wait(timeout=30)
            return {"text": _TURKISH}

    try:
        got = _ask(_Slow(), _now=clock)
    finally:
        release.set()

    assert entered.is_set(), "the call was never opened, so this is not the state the test names"
    assert len(read_here) >= 2, "positive control: `fan_out` did size its wait from this clock"
    assert (got.attempted, got.text, got.why_not, got.dollars) == (True, None, "late", None)
    assert got.seconds is None


def _decision(**kw):
    base = dict(show=True, why_not=None, sentence=_SOURCE, kind="bugfix")
    base.update(kw)
    return change_line.Decision(**base)


def test_an_english_installation_is_settled_with_the_engines_sentence_and_no_call():
    change, record = change_line.settle(_decision(), lang="en", sentence=None)

    assert change == {"type": "bugfix", "text": _SOURCE}
    # WHAT A LATER ROUND NEEDS TO DRAW IT AGAIN: for an English installation the sentence IS the source.
    assert record == {"shown": True, "why_not": None, "lang": "en", "source": _SOURCE, "sentence": _SOURCE,
                      "kind": "bugfix", "carried": False}


def test_another_language_is_settled_with_the_readers_text():
    change, record = change_line.settle(
        _decision(), lang="tr", sentence=change_line.Sentence(attempted=True, text=_TURKISH, seconds=2.6))

    assert change == {"type": "bugfix", "text": _TURKISH}
    # THE SOURCE, WHAT WAS DRAWN AND THE TYPE WORD ARE KEPT, so a later round draws the same line (`follow`).
    assert record == {"shown": True, "why_not": None, "lang": "tr", "reasons": [], "seconds": 2.6,
                      "source": _SOURCE, "sentence": _TURKISH, "kind": "bugfix", "carried": False}


@pytest.mark.parametrize("why", ["refused", "late", "died", "no_client"])
def test_another_language_with_no_text_shows_nothing_and_never_the_english(why):
    attempted = why != "no_client"
    change, record = change_line.settle(
        _decision(), lang="tr", sentence=change_line.Sentence(attempted=attempted, why_not=why))

    assert change is None
    # A call that was made says why and how long even when it has neither: an empty list and `None` are answers,
    # and an absent key is the call that was never made (`no_client`).
    asked = {"reasons": [], "seconds": None} if attempted else {}
    # THE SOURCE IS KEPT WITH ITS TYPE WORD: the sentence was due and no translation of it stood, so the next
    # round translates it again instead of saying the pull request never had a sentence (`follow`).
    assert record == {"shown": False, "why_not": why, "lang": "tr", **asked, "source": _SOURCE, "kind": "bugfix"}


# --- the record says why and how long, for a call that was made and for no other ---------------------------------

def test_a_refusal_is_recorded_with_its_first_two_reasons_and_its_seconds():
    """`refused` alone is a number nobody can act on: the first non-English reviews will be read from the row, and
    the row has to say which rule refused. Two reasons at most — a sentence that broke five rules is described by
    its first two, in the order `check` found them."""
    refused = change_line.Sentence(attempted=True, why_not="refused", seconds=3.1,
                                   reasons=["the sentence is one line", "the sentence carries no code fence",
                                            "the sentence came back untranslated"])

    change, record = change_line.settle(_decision(), lang="tr", sentence=refused)

    assert change is None
    assert record == {"shown": False, "why_not": "refused", "lang": "tr", "seconds": 3.1,
                      "reasons": ["the sentence is one line", "the sentence carries no code fence"],
                      "source": _SOURCE, "kind": "bugfix"}
    assert len(refused.reasons) == 3, "the stage's own list is not cut by recording it"


def test_a_call_that_was_never_made_keeps_the_three_keys_it_had():
    """Each of these made no reader call, and none has `reasons` or `seconds`: a decision not to show, an English
    installation, a stage that was never started, a client that could not be built, and the board. The last
    carries a Sentence whose `attempted` is False WITH reasons and seconds, so it is the flag that is read and
    not whether the fields happen to be empty. A record with no line is exactly the three keys."""
    shown = _decision()
    unbuilt = change_line.Sentence(attempted=False, why_not="no_client", reasons=["RuntimeError"], seconds=0.1)
    cases = [
        (change_line.Decision(False, "too_long"), "tr", None, {"shown": False, "why_not": "too_long"}),
        (change_line.Decision(False, "board"), "tr", None, {"shown": False, "why_not": "board"}),
        (shown, "en", None, {"shown": True, "why_not": None, "source": _SOURCE, "sentence": _SOURCE,
                             "kind": "bugfix", "carried": False}),
        (shown, "tr", None, {"shown": False, "why_not": "not_asked", "source": _SOURCE, "kind": "bugfix"}),
        (shown, "tr", unbuilt, {"shown": False, "why_not": "no_client", "source": _SOURCE, "kind": "bugfix"}),
    ]
    for decision, lang, sentence, want in cases:
        _change, record = change_line.settle(decision, lang=lang, sentence=sentence)
        assert record == {**want, "lang": lang}, (decision, lang, sentence)


def test_a_stage_that_was_never_started_for_another_language_is_said_so():
    change, record = change_line.settle(_decision(), lang="tr", sentence=None)

    assert (change, record["why_not"]) == (None, "not_asked")


def test_a_decision_not_to_show_is_recorded_with_its_own_reason():
    change, record = change_line.settle(change_line.Decision(False, "too_long"), lang="tr", sentence=None)

    assert change is None
    assert record == {"shown": False, "why_not": "too_long", "lang": "tr"}
