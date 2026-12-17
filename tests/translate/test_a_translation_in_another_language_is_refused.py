"""A translation that reads as another reader language is refused, so the reader gets the source and the note instead.

A lite review once put an Italian claim in front of a Turkish reader. It was not the source unchanged (`echoed`), and
it was written in Latin letters (`foreign_script`), so no rule stopped it. `gate.another_language` is the rule that
does: refused when the answer reads as another reader language AND not as the reader's own, so a translation that
quotes another language stands. The $0 replay over every stored translation refuses none that was accepted before.
"""
from __future__ import annotations

import pytest

from diffox.translate import gate
from diffox.translate.fields import judge

#: The claim that review published, the first sentence as GitHub shows it.
ITALIAN = ("Quando ogni commento viene rimosso, lo strumento chiama remove_review con emptied=True, ma `going - gone <= "
           "set(chosen)` consente la rimozione della review anche quando `left` è true perché un id non è stato "
           "eliminato")
#: The measured French-and-Spanish answer, with its French elisions taken out: as answered, `n'est` tripped
#: Turkish's apostrophe rule, and without one nothing but this rule refuses it.
MIXED = ("La leyenda en francés afirma que un dépôt situé derrière un dossier lié symboliquement est compté dans le "
         "dossier vers lequel pointe le lien, ce qui est vrai seulement lorsque cette cible est un dossier racine")
TURKISH = ("Her yorum silindiğinde araç `remove_review` çağrısını yapıyor, ama bu koşul bir kimlik silinmediğinde de "
           "incelemenin kaldırılmasına izin veriyor")
#: A Turkish sentence ABOUT a Spanish string, quoting it: it reads as Spanish too, and as Turkish.
QUOTING = ("Bu satır İspanyolca metni “para los usuarios del sistema que no tienen una cuenta” olarak gösteriyor ve "
           "çeviri tablosunda karşılığı yok")


def test_the_italian_claim_a_turkish_reader_got_is_refused_and_named_italian():
    assert gate.already_in_language(ITALIAN, "it") and not gate.already_in_language(ITALIAN, "tr"), (
        "POSITIVE CONTROL: the live answer reads as Italian and not as Turkish")
    assert gate.another_language(ITALIAN, "tr") == "it", "named by the most evidence, and not French by table order"
    refused = judge({"claim": "When every comment is removed, the tool calls remove_review"},
                    {"claim": ITALIAN}, lang="tr").refused
    assert refused["claim"] == ["the translation reads as `it` and not as `tr`: the seat answered in another language"]


def test_an_answer_no_other_rule_stops_is_refused_by_this_one_alone():
    assert "'" not in MIXED and gate.mangled("x", MIXED, lang="tr") == [], "POSITIVE CONTROL: no character rule fires"
    reasons = gate.check("The French caption claims a repository", MIXED, lang="tr")
    assert len(reasons) == 1 and "the seat answered in another language" in reasons[0]


def test_a_turkish_translation_stands():
    assert gate.another_language(TURKISH, "tr") is None
    assert judge({"claim": "When every comment is deleted the tool calls `remove_review`"},
                 {"claim": TURKISH}, lang="tr").fields == {"claim": TURKISH}


def test_a_turkish_sentence_quoting_another_language_stands():
    assert gate.already_in_language(QUOTING, "es"), "POSITIVE CONTROL: the quote alone reads as Spanish"
    assert gate.another_language(QUOTING, "tr") is None, "it reads as Turkish as well, so it is the reader's"


@pytest.mark.parametrize("answer, lang, named", [(ITALIAN, "de", "it"), (TURKISH, "de", "tr"),
                                                  (TURKISH, "es", "tr"), (TURKISH, "it", "tr")])
def test_another_reader_s_language_refuses_an_answer_in_another(answer, lang, named):
    assert gate.another_language(answer, lang) == named


@pytest.mark.parametrize("answer, lang", [(ITALIAN, "fr"), (ITALIAN, "es"), (TURKISH, "fr")])
def test_KNOWN_LIMIT_the_romance_languages_and_turkish_s_c_read_as_french(answer, lang):
    """NOT REFUSED, AND SAID SO. French, Spanish and Italian share the short words `already_in_language` counts ("la",
    "le", "un"), and French's own letters include Turkish's `ç`, so an answer can read as the reader's language while
    written in another. The rule is sharp for a Turkish or German reader and blunt among these three. Pinned so a
    change that sharpens it fails here and is seen."""
    assert gate.already_in_language(answer, lang) and gate.another_language(answer, lang) is None


@pytest.mark.parametrize("lang", [None, "", "en", "ja"])
def test_a_language_the_gate_cannot_read_names_none(lang):
    assert gate.another_language(ITALIAN, lang) is None
