# tests/translate/test_an_answer_that_is_the_source_is_not_a_translation.py
"""What the seat hands back is a translation only if it is in other words and opens with the finding.

🔴 A TURKISH PULL REQUEST, ROUND 2: three lite findings, two of them came back as the English source, and the
journal read `translation lang=tr attempted=3 translated=3 refused=0`. `gate.check` asks what a translation LOST — a
literal, a number, a letter — and the English handed back loses nothing, so both were published as translated:
English bodies under Turkish titles, with no `x.untranslated` beside them. The change line had refused exactly this
answer since it was written; the field translator had no such rule.

🔴 THE OTHER DIRECTION: two of four translated claims opened with "Türkçe çeviri: " — the seat announcing its
answer — and the reader met the announcement as the finding's first words. The gate never asks what was ADDED.
"""
from __future__ import annotations

import html
import re

from diffox.translate import fields, gate, publish

#: The two claims as GitHub returned them, verbatim: line 3 of the bodies of two published inline comments. The
#: renderer escaped the apostrophes (`md_text`), so `html.unescape` gives back the translator's own characters; the
#: first was cut at the inline claim cap, which is the trailing `…`.
REAL_4349347512 = ("Türkçe çeviri: Modül, blog README&#x27;si (adım 9) ve topic-row docstring&#x27;i, "
                   "`tests/service/test_blog_topics.py` dosyasının her yayınlanmış yazının tam olarak bir konuya "
                   "sahip olduğunu, adlandırılan her slug&#x27;ın var olduğunu ve satır sayımlarının kartlarla "
                   "eşleştiğini zorunlu kıldığını söylüyor. Bu test dosyası bu diff&#x27;te yok, dolayısıyla bu "
                   "korumaların hiçbiri mevcut değil. Testi ekleyin ve bir slug ya…")
REAL_4349347540 = ("Türkçe çeviri: `ai-security` konusu üç yazıyı adlandırıyor, ancak PR açıklaması AI güvenliği "
                   "yazılarının henüz yazılmadığını ve konunun 27 Ekim&#x27;de açılacağını belirtiyor. Bu üç "
                   "slug&#x27;ın `src/diffox/service/blog/` altında gerçek dosyalar olarak var olduğunu doğrulayın. "
                   "Yoksa konu boş kalır ve &#x27;burada adlandırılan her slug yayınlanmış bir yazıdır&#x27; "
                   "değişmezi bozulur.")
#: 🔴 SYNTHETIC — WRITTEN BY HAND FOR THIS TEST, NOT READ FROM A CAPTURE. The English claim behind 4349347540 lives
#: in the box's capture, which a session does not reach. Only the Turkish ANSWER above is the real artifact; this
#: source carries the literals that answer keeps — the backticked topic, the path and the 27 — so that the gate
#: judges the label and nothing else. A test reading it verifies the label rule, not anything about the real claim.
SOURCE_4349347540 = ("The `ai-security` topic names three posts, but the PR description says the AI security posts "
                     "are not written yet and the topic opens on October 27. Verify that these three slugs exist as "
                     "real files under `src/diffox/service/blog/`. Otherwise the topic stays empty and the invariant "
                     "'every slug named here is a shipped post' breaks.")

CLAIM = "No test covers a reactions read that answers 404 (GONE) for `plan`."
TURKISH = "`plan` için 404 (GONE) yanıtı veren reactions okumasını kapsayan bir test yok."


class _Seat:
    """The reader seat in the batched shape: every finding answered by its own `i`, the claim it was given passed
    through `answer`. A lite finding has a claim and nothing else, so nothing else is asked."""

    def __init__(self, answer):
        self.answer, self.usage = answer, []

    def complete_structured(self, *, system, user, schema, model=None, effort=None):
        self.usage.append({"input": 1, "output": 1})
        claims = re.findall(r'<finding i="(\d+)">\n<claim>\n(.*?)\n</claim>', user, re.S)
        return {"findings": [{"i": int(i), "claim": self.answer(claim), "failure_scenario": "", "fix": ""}
                             for i, claim in claims]}

    def dollars(self):
        return 0.0001 * len(self.usage)


def _one(answer, claim=CLAIM) -> fields.Translated:
    [out] = fields.translate_fields([{"claim": claim, "failure_scenario": "", "fix": ""}], "tr",
                                    client=_Seat(answer), language_last=False)
    return out


# ---- the echo -------------------------------------------------------------------------------------------------

def test_a_seat_that_hands_the_claim_back_has_translated_nothing():
    out = _one(lambda claim: claim)

    assert out.fields == {}, "the English source was accepted as its own translation"
    assert out.refused == {"claim": ["the translator returned the source unchanged"]}, out.refused
    assert out.attempted is True, "the reader is owed `x.untranslated`, not silence"


def test_CONTROL_a_seat_that_translates_is_accepted():
    """Without it the test above passes on a gate that refuses everything."""
    out = _one(lambda claim: TURKISH)

    assert out.fields == {"claim": TURKISH}, out.refused
    assert out.refused == {}


def test_the_echo_is_the_source_whatever_its_spacing_case_or_closing_stop():
    """`gate.unchanged` is the change line's comparison, now everyone's: a reflowed or re-cased copy of the English
    is still the English."""
    out = _one(lambda claim: "  " + claim.upper().replace(" ", "\n").rstrip(".") + "  ")

    assert out.fields == {} and "unchanged" in out.refused["claim"][0], out.refused


def test_an_unchanged_FIX_is_not_an_echo_because_code_comes_back_as_it_went():
    """🔴 THE MEASURED REASON `PROSE` LEAVES `fix` OUT. Replayed at $0 over every stored paid translation, the only
    fields handed back unchanged were fixes — the ones read by hand all code — and not one claim or scenario. Refusing
    those would send a finding with a correct translation to the reader in English.
    """
    row = {"claim": "The `retryCount` is never reset.", "failure_scenario": "a 403 leaves it at 3",
           "fix": "retryCount = 0"}

    class _Code:
        def complete_structured(self, **_):
            return {"findings": [{"i": 0, "claim": "`retryCount` hiç sıfırlanmıyor.",
                                  "failure_scenario": "bir 403 onu 3'te bırakıyor", "fix": "retryCount = 0"}]}

    [out] = fields.translate_fields([row], "tr", client=_Code(), language_last=False)

    assert out.refused == {}, out.refused
    assert out.fields["fix"] == "retryCount = 0"
    assert fields.PROSE == ("claim", "failure_scenario"), "a field added here has to be measured first"


def test_an_unchanged_SCENARIO_is_an_echo_too():
    row = {"claim": "The `retryCount` is never reset.", "failure_scenario": "a 403 leaves it at 3", "fix": ""}

    class _Half:
        def complete_structured(self, **_):
            return {"findings": [{"i": 0, "claim": "`retryCount` hiç sıfırlanmıyor.",
                                  "failure_scenario": "a 403 leaves it at 3", "fix": ""}]}

    [out] = fields.translate_fields([row], "tr", client=_Half(), language_last=False)

    assert out.fields == {}, "a finding half in each language reached the caller"
    assert out.refused == {"failure_scenario": ["the translator returned the source unchanged"]}


def test_a_source_too_short_to_be_prose_can_be_its_own_translation():
    """"N/A", a bare identifier or a backticked name is translated faithfully by itself, so an unchanged answer
    there is no echo: under `fields.ECHO_MIN_WORDS` alphabetic words — backtick spans dropped — the rule stays out."""
    for source, answer in (
            # A scenario with no word in it: "N/A" is "N/A" in Turkish too.
            ({"claim": "The `retryCount` is never reset.", "failure_scenario": "N/A"},
             {"claim": "`retryCount` hiç sıfırlanmıyor.", "failure_scenario": "N/A"}),
            # A claim that is one bare identifier.
            ({"claim": "retryCount", "failure_scenario": "The lock is held."},
             {"claim": "retryCount", "failure_scenario": "Kilit tutuluyor."}),
            # A claim that is one backticked command: the span is code, so "clean" and "test" are no words of it.
            ({"claim": "`make clean test all`", "failure_scenario": "The lock is held."},
             {"claim": "`make clean test all`", "failure_scenario": "Kilit tutuluyor."})):
        out = fields.judge(source, answer, lang="tr")

        assert out.refused == {}, (source, out.refused)


def test_CONTROL_two_words_are_enough_to_be_an_echo():
    """The floor is two words and not more: a two-word scenario handed back is still the English."""
    out = fields.judge({"claim": "The `retryCount` is never reset.", "failure_scenario": "Never reset."},
                       {"claim": "`retryCount` hiç sıfırlanmıyor.", "failure_scenario": "Never reset."}, lang="tr")

    assert out.refused == {"failure_scenario": ["the translator returned the source unchanged"]}, out.refused


TURKISH_SOURCE = "Önbellek süresi hiç dolmuyor ve eski değer bir saat boyunca okunuyor."
ENGLISH_SOURCE = "The cache never expires and the stale value is read for an hour."


def test_a_source_ALREADY_in_the_readers_language_handed_back_is_its_own_translation():
    """A finder may write the reader's language itself (lite's prompt names none), and the translator is then right
    to hand the claim back. It is the change line's predicate (`gate.echoed`); the evidence that the source needed
    no translation is read off the source, because this seat is not asked."""
    out = fields.judge({"claim": TURKISH_SOURCE}, {"claim": TURKISH_SOURCE}, lang="tr")

    assert out.refused == {} and out.fields == {"claim": TURKISH_SOURCE}, out.refused


def test_CONTROL_an_english_source_handed_back_to_a_turkish_reader_is_still_an_echo():
    out = fields.judge({"claim": ENGLISH_SOURCE}, {"claim": ENGLISH_SOURCE}, lang="tr")

    assert out.refused == {"claim": ["the translator returned the source unchanged"]}, out.refused


def test_the_language_test_reads_the_readers_language_and_fails_closed():
    assert gate.already_in_language(TURKISH_SOURCE, "tr") is True
    assert gate.already_in_language("Der Cache läuft nie ab und der alte Wert wird gelesen.", "de") is True
    assert gate.already_in_language("La cache n'expire jamais et la valeur est lue pendant une heure.", "fr") is True
    assert gate.already_in_language("La caché nunca expira y el valor se lee durante una hora.", "es") is True
    assert gate.already_in_language("La cache non scade mai e il valore è letto per un'ora.", "it") is True
    # English is never the reader's language here, whatever language is named.
    for lang in ("tr", "de", "fr", "es", "it"):
        assert gate.already_in_language(ENGLISH_SOURCE, lang) is False, lang
    # An English claim QUOTING Turkish is English: three Turkish words against seven English ones. Verbatim from a
    # stored capture — the engine wrote it about a copy change.
    quoting = ("The PR says the bot's first finding was fixed by changing \"ulaşılamadığında\" to \"bir sorun "
               "olduğunda\" in six languages. The shipped pages still carry the old, narrower wording.")
    assert gate.already_in_language(quoting, "tr") is False
    # And it says nothing it has no evidence for: one Turkish word, English, a language it does not know.
    assert gate.already_in_language("Önbellek", "tr") is False
    assert gate.already_in_language(TURKISH_SOURCE, "en") is False
    assert gate.already_in_language(TURKISH_SOURCE, "pt") is False


def test_the_change_line_and_the_field_translator_ask_one_predicate():
    """`echoed` is the change line's own rule, `unchanged and the evidence is not True`, now in one place: `True`
    lets an unchanged answer stand, and false, absent or anything looser does not."""
    assert gate.echoed(ENGLISH_SOURCE, ENGLISH_SOURCE, already_in_language=None) is True
    assert gate.echoed(ENGLISH_SOURCE, ENGLISH_SOURCE, already_in_language=False) is True
    assert gate.echoed(ENGLISH_SOURCE, ENGLISH_SOURCE, already_in_language="true") is True
    assert gate.echoed(TURKISH_SOURCE, TURKISH_SOURCE, already_in_language=True) is False
    assert gate.echoed(ENGLISH_SOURCE, TURKISH_SOURCE, already_in_language=None) is False


def test_an_english_installation_asks_the_seat_nothing():
    assert publish.translations_for([{"fingerprint": "feda58aa0000", "published": True,
                                      "finding": {"claim": CLAIM}}], "en", client=_Seat(lambda claim: claim)) is None


def test_the_funnel_counts_an_echo_as_refused_and_says_why():
    """The journal line and the review's record read this funnel: `refused=1` and the sentence under it."""
    rows = [{"fingerprint": "feda58aa0000", "published": True,
             "finding": {"claim": CLAIM, "failure_scenario": "", "fix": None}}]

    out = publish.translations_for(rows, "tr", client=_Seat(lambda claim: claim))

    assert out["translations"] == {}
    assert (out["funnel"]["translated"], out["funnel"]["refused"], out["funnel"]["errored"]) == (0, 1, 0)
    assert out["funnel"]["reasons"] == {"feda58": "refused — claim: the translator returned the source unchanged"}


# ---- the label ------------------------------------------------------------------------------------------------

def test_both_real_labels_come_off_and_leave_the_claim_whole():
    for verbatim, first_words in ((REAL_4349347512, "Modül, blog README'si (adım 9)"),
                                  (REAL_4349347540, "`ai-security` konusu üç yazıyı")):
        answer = html.unescape(verbatim)
        text, label = gate.without_label("an English claim", answer)

        assert label == "Türkçe çeviri:", (label, answer[:40])
        assert text.startswith(first_words), text[:60]
        assert answer.endswith(text), "something other than the label was taken off"


def test_the_real_labelled_answer_over_a_written_source_is_judged_without_its_label_and_the_label_is_recorded():
    """The ANSWER is the seat's, verbatim. The SOURCE is written here to carry the literals the answer keeps: the
    English claim it translated is not stored. So this holds the label rule and the gate over a real answer, and not
    that the finding as published would have passed."""
    answer = html.unescape(REAL_4349347540)

    out = fields.judge({"claim": SOURCE_4349347540}, {"claim": answer}, lang="tr")

    assert out.refused == {}, out.refused
    assert out.fields["claim"].startswith("`ai-security` konusu"), out.fields["claim"][:40]
    assert out.stripped == {"claim": "Türkçe çeviri:"}
    assert out.raw == {"claim": answer}, "the replay has to see what the seat actually said"


def test_the_label_reaches_the_funnel_and_never_the_message():
    rows = [{"fingerprint": "bbf965532c3c", "published": True,
             "finding": {"claim": SOURCE_4349347540, "failure_scenario": "", "fix": None}}]

    out = publish.translations_for(rows, "tr", client=_Seat(lambda claim: html.unescape(REAL_4349347540)))

    assert out["funnel"]["translated"] == 1, out["funnel"]
    assert out["funnel"]["stripped"] == {"bbf965": "claim: Türkçe çeviri:"}
    assert not out["translations"]["bbf965"].startswith("Türkçe çeviri"), out["translations"]["bbf965"][:40]


def test_CONTROL_a_first_line_that_merely_ends_in_a_colon_is_content():
    """Narrow on purpose: a label is a whole label from the list, ending at its colon. A sentence that introduces
    what follows, and a claim ABOUT a translation key, are what the finding says."""
    for answer in ("Bu fonksiyonda iki sorun var:\n`retryCount` sıfırlanmıyor ve 403 yeniden denenmiyor.",
                   "Çeviri anahtarı eksik: `t('x.untranslated')` İngilizce dönüyor.",
                   "Translations: the `tr` table has no `x.untranslated` key."):
        assert gate.without_label("an English claim", answer) == (answer, None), answer


def test_CONTROL_a_label_that_is_not_at_the_start_is_content():
    """Only the opening words can be the seat announcing its answer. A label further in is part of what the finding
    says, and taking it off would throw away everything before it."""
    answer = "Modül. Türkçe çeviri: yok"

    assert gate.without_label("The module has no Turkish translation.", answer) == (answer, None)


def test_CONTROL_a_source_that_opens_with_a_label_keeps_its_translation_whole():
    """An English claim that begins "Translation:" is translated faithfully by one that begins "Çeviri:"."""
    answer = "Çeviri: `x.untranslated` anahtarı `tr` tablosunda yok."

    assert gate.without_label("Translation: the `tr` table has no `x.untranslated` key.", answer) == (answer, None)


def test_every_reader_language_has_its_label():
    for label in ("Translation:", "Turkish translation:", "Türkçe çeviri:", "Çeviri:", "Deutsche Übersetzung:",
                  "Übersetzung:", "Traduction française :", "Traduction :", "Traducción al español:",
                  "Traducción:", "Traduzione italiana:", "Traduzione:"):
        assert gate.without_label("source", f"{label}\nmetin") == ("metin", label), label


def test_a_label_over_the_source_unchanged_is_an_echo():
    out = _one(lambda claim: f"Türkçe çeviri: {claim}")

    assert out.fields == {}
    assert out.refused == {"claim": ["the translator returned the source unchanged"]}
    assert out.stripped == {"claim": "Türkçe çeviri:"}


def test_a_label_and_nothing_after_it_is_no_text():
    out = _one(lambda claim: "Türkçe çeviri:")

    assert out.fields == {}
    assert out.refused == {"claim": ["the translator returned the label 'Türkçe çeviri:' and no text for this "
                                     "field"]}
