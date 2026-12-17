"""A letter from another writing system is the third shape of a mangled character.

🔴 IT REACHED A READER. A published summary listed a held finding in Turkish with a Korean
word in the middle of it: `정규식 değil` — 정규식 is "regular expression" — where the sentence
meant "not a regex". The finder switched language mid-sentence and nothing between it and
the page could see it: `translate/gate.mangled` refuses a control character and a digit
inside a word, and Hangul is neither.

ONE DERIVATION, THREE CALLERS. `mangled` is what the translation stage, the titles and both
reader paths (`reader_language`, published and held) ask, so the shape is added there and
all of them refuse it at once — `CLAUDE.md`: where one derivation is written by hand in
several places, the duplication is the defect.

WHAT THE SOURCE CARRIES TRAVELS, for the reason `control_characters` gives: a review of a
Korean application quotes Korean, and the English claim quotes it too. Only a letter the
source never had is refused.
"""
from __future__ import annotations

from diffox.comment import i18n, reader_language
from diffox.comment.fingerprint import SHORT
from diffox.translate import gate

#: THE REAL BYTES, off that published summary. Not invented: `CLAUDE.md` requires a
#: fixture verified against a real artifact.
LEAKED = ("Sistem konumu testindeki `setItem\\([^)]*system` 정규식 değil, "
          "`setItem\\([^)]*system` araması `c` değişkeniyle saklanan `system` sözcüğünü "
          "yakalayamaz, bu yüzden üçüncü konumdaki bir hata testten geçer.")
#: The same sentence with the word it meant. Written here, and it is the positive control:
#: everything that makes it Turkish — ş, ğ, ı, ü, ö, ç — must pass.
MEANT = LEAKED.replace("정규식", "düzenli ifade")
#: The English claim this finding was held under was not recorded on the page; the one
#: property of it this file reads is that it carries no Hangul, which an English sentence
#: about a regex does not.
SOURCE = ("The `system` position test's `setItem\\([^)]*system` is not a regex over the "
          "stored value, so a fault in the third position passes.")


def test_the_real_806_bytes_are_refused_and_the_reason_names_the_letter():
    reasons = gate.mangled(SOURCE, LEAKED)

    assert reasons, "the leak that reached a reader is still accepted"
    assert any("U+C815" in r for r in reasons), reasons  # 정


def test_the_sentence_it_MEANT_passes():
    """The floor: a Turkish sentence full of the letters English lacks is not foreign."""
    assert gate.mangled(SOURCE, MEANT) == []


def test_every_letter_the_six_reader_languages_use_passes():
    for word in ("şğıİöüç", "Straße", "cœur élève", "niño", "perché", "naïve"):
        assert gate.mangled("", word) == [], word


def test_the_letters_Latin_prose_writes_WITHOUT_the_name_LATIN_pass():
    """🔴 The first version asked only the Unicode NAME and refused these: Spanish and
    Italian ordinals — two of the six reader languages — and a unit's micro sign. The
    English source says `1st`, so the source exemption does not save them."""
    for text in ("el 1.º caso", "la 2.ª ronda", "il 3º tentativo", "5 µs"):
        assert gate.mangled("the 1st case takes 5 us", text) == [], text
    # AND THE BOUNDARY IS NOT A LICENCE FOR GREEK: the letter mu, as opposed to the micro
    # sign, is a letter of another script.
    assert gate.mangled("5 us", "5 μs"), "U+03BC is Greek, not the micro sign"


def test_a_letter_the_SOURCE_already_carries_travels():
    """A Korean application's string, quoted in both languages, is not a leak."""
    source = "The greeting `'안녕하세요'` is rendered twice"
    assert gate.mangled(source, "`'안녕하세요'` selamlaması iki kez çiziliyor") == []


def test_a_symbol_or_an_emoji_is_not_a_letter():
    assert gate.mangled("", "→ 🔴 ✓ ≤ ≠ · …") == []


def test_the_PUBLISHED_path_refuses_it_too():
    row = {"fingerprint": "bcdef01234567890"[:12], "published": True,
           "finding_id": "id-b",
           "finding": {"id": "id-b", "claim": SOURCE, "claim_reader": LEAKED,
                       "failure_scenario": "x", "failure_scenario_reader": "x",
                       "fix": None}}
    payload = reader_language.from_capture([row], "tr")

    assert row["fingerprint"][:SHORT] not in payload["translations"]
    assert payload["funnel"]["refused"] == 1, payload["funnel"]


#: THE ORACLE: letters whose writing system is a fact about Unicode, written down by hand
#: and derived from nothing in `gate`. Cyrillic, Greek, Hangul, CJK, Arabic, Hebrew,
#: Devanagari, Thai and Hiragana on one side; on the other, the Latin letters the rule has to
#: let through — Turkish, German, French and Spanish ones below `_FIRST_OTHER_SCRIPT`, the
#: ordinals and the micro sign whose names do not say LATIN, a spacing modifier, and two
#: Latin letters ABOVE the boundary (`ễ` U+1EC5, `Ａ` U+FF21).
_FOREIGN = "ЖΔμ정漢عאकกあ"
_LATIN = "şıİßœñºªµʰễＡ"


def test_the_PREDICATE_answers_letters_whose_script_is_KNOWN():
    """🔴 THE PREMISE TEST BELOW ASKS THE GATE, SO IT CANNOT CATCH THE GATE BEING WRONG.

    Two questions, two instruments. "Does the gate accept every table?" can only be asked
    with the gate's own predicate — the same-set rule, and a second copy of the predicate
    once drifted. "Is the predicate right?" needs an answer that is not the predicate: this
    table. Measured before it existed: a predicate that let Cyrillic through, and one that
    lost the `LATIN` exemption, both left every test in this file green.
    """
    assert [c for c in _FOREIGN if not gate.is_foreign_letter(c)] == []
    assert [c for c in _LATIN if gate.is_foreign_letter(c)] == []


def test_the_RULES_PREMISE_every_reader_language_writes_in_latin_letters():
    """The gate needs no per-language table because every language the product speaks is
    written in Latin letters — and that is a function of the tables, so it is asserted over
    them rather than stated in prose. A language added in another script fails HERE, with
    this sentence, instead of silently losing every one of its findings to English."""
    for code, table in i18n.TABLES.items():
        foreign = {c for text in table.values() for c in str(text) if gate.is_foreign_letter(c)}
        assert not foreign, (code, sorted(foreign))
    # POSITIVE CONTROLS, and the reason the predicate is the GATE'S and not re-derived here:
    # it sees Hangul, and it passes the Spanish ordinal the gate passes. A stricter copy
    # (the name alone) failed this second line.
    assert gate.is_foreign_letter("정") and gate.is_foreign_letter("μ")
    assert not gate.is_foreign_letter("º") and not gate.is_foreign_letter("ı")
    assert any("ı" in str(v) for v in i18n.TABLES["tr"].values())
