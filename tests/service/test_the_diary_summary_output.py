"""The diary summary's output: E3's validation rules plus a language check (P2 plan, Task 4).

E3 (a paid measurement of 2026-11-01) found that 7 of 50 real replies broke the format or the language, and that its own
`validate` (in the measurement's script) saw only 6 of the 7: it had no language rule, so a Turkish request answered in
Indonesian (c25) passed it. `parse` is that validate, ported, plus the language rule.

WHERE THE FIXTURE CAME FROM. Nothing here reads run records (CI has none). `diary_summary_e3_replies.jsonl` is E3's 50 rows
cut to `id, lang, output, stop_reason, input_tokens, output_tokens, cost`, WITH EVERY SUMMARY MADE UP: the recorded sentences
described other people's pull requests, so each is replaced by a made-up sentence about a made-up change, and everything
`parse` reads is kept: the reply's text around the summary byte for byte, the summary's language and its count of words,
the kind, and the verdict E3 found for the row (a reply over the word limit is still over it, the reply in Indonesian is
still in Indonesian, the first draft of c22 still carries Chinese). Tokens, stop reason and cost are the recorded ones.

The golden is the split E3 found, and a failing golden is a finding about `parse` and never a reason to edit the golden.
"""
import json
import pathlib

import pytest

from diffox.service import diary, records
from diffox.service import diary_summary as ds

_HERE = pathlib.Path(__file__).parent
_ROWS = [json.loads(line) for line in (_HERE / "diary_summary_e3_replies.jsonl").read_text(encoding="utf-8").splitlines()
         if line.strip()]

#: The 7 replies E3 found wrong, by (id, lang) and the violation `parse` must name. This is E3's own finding (FINAL.md); the
#: other 43 are accepted.
_BAD = {
    ("c03", "en"): "words", ("c04", "en"): "words", ("c07", "en"): "words", ("c11", "en"): "words",
    ("c14", "en"): "words", ("c22", "tr"): "not_json", ("c25", "tr"): "language",
}


def _obj(**over):
    base = {"summary": "Adds a retry to the upload step.", "kind": "feat"}
    base.update(over)
    return base


def _reply(obj):
    return json.dumps(obj, ensure_ascii=False)


def _summary_of(row):
    return json.JSONDecoder().raw_decode(row["output"])[0]["summary"]


# --- the fixture and the golden -----------------------------------------------------------------------------------


def test_the_fixture_is_fifty_rows_of_25_changes_in_two_languages():
    assert len(_ROWS) == 50
    assert {r["lang"] for r in _ROWS} == {"en", "tr"}
    assert len({r["id"] for r in _ROWS}) == 25
    assert all(set(r) == {"id", "lang", "output", "stop_reason", "input_tokens", "output_tokens", "cost"} for r in _ROWS)


def test_the_fifty_replies_split_as_e3_found_them():
    got = {(r["id"], r["lang"]): ds.parse(r["output"], r["lang"]) for r in _ROWS}
    rejected = {k: v.violation for k, v in got.items() if v.violation is not None}
    accepted = [k for k, v in got.items() if v.violation is None]
    assert rejected == _BAD
    assert len(accepted) == 43 and len(rejected) == 7        # both ways: a vacuous parser accepts 50 or rejects 50
    for key in accepted:
        assert got[key].summary and got[key].kind in ("feat", "fix", "docs", "other")
    for key in rejected:
        assert got[key].summary is None and got[key].kind is None


def test_every_english_summary_is_wrong_in_turkish_and_every_turkish_one_is_wrong_in_english():
    english = [_summary_of(r) for r in _ROWS if r["lang"] == "en"]
    turkish = [_summary_of(r) for r in _ROWS if r["lang"] == "tr" and r["id"] not in ("c22", "c25")]
    assert (len(english), len(turkish)) == (25, 23)
    assert all(ds.language_ok(s, "en") for s in english)                 # positive control for the `not`s below
    assert all(ds.language_ok(s, "tr") for s in turkish)
    assert not any(ds.language_ok(s, "tr") for s in english)
    assert not any(ds.language_ok(s, "en") for s in turkish)
    c25 = next(_summary_of(r) for r in _ROWS if (r["id"], r["lang"]) == ("c25", "tr"))
    assert not ds.language_ok(c25, "tr")                                  # Indonesian, asked for as Turkish


# --- E3's format rules, one by one --------------------------------------------------------------------------------


def test_a_well_formed_reply_is_accepted_and_returned_as_written():
    r = ds.parse(_reply(_obj()), "en")
    assert r == ds.Reply("Adds a retry to the upload step.", "feat", None)


def test_a_summary_with_only_a_leading_or_trailing_newline_is_stored_without_it():
    for raw in ("\nAdds a retry to the upload step.", "Adds a retry to the upload step.\n", " \n Adds a retry. \n"):
        r = ds.parse(_reply(_obj(summary=raw)), "en")
        assert r.violation is None and r.summary == raw.strip() and r.summary != raw     # the control: it did change


def test_whitespace_around_the_object_is_json_whitespace_and_is_accepted_as_e3_did():
    r = ds.parse("  \n" + _reply(_obj()) + "\n", "en")
    assert r.violation is None and r.summary == _obj()["summary"]


@pytest.mark.parametrize("text", [
    "[" + _reply(_obj()) + "]",                                           # a list, not an object
    "```json\n" + _reply(_obj()) + "\n```",                                # a fence
    _reply(_obj()) + "\n\nWait, this is wrong.",                           # trailing prose
    "Here it is: " + _reply(_obj()),                                       # leading prose
    "", "not json", "null", "3", '"a string"',
])
def test_text_that_is_not_one_json_object_is_not_json(text):
    assert ds.parse(text, "en") == ds.Reply(None, None, "not_json")


def test_a_non_string_text_is_not_json_and_is_not_an_exception():
    assert ds.parse(None, "en").violation == "not_json"   # type: ignore[arg-type]


def test_the_keys_are_exactly_summary_and_kind():
    assert ds.parse(_reply({**_obj(), "extra": 1}), "en").violation == "keys"
    assert ds.parse(_reply({"summary": "Adds a retry to the upload step."}), "en").violation == "keys"
    assert ds.parse(_reply({"kind": "fix"}), "en").violation == "keys"
    assert ds.parse("{}", "en").violation == "keys"


@pytest.mark.parametrize("summary", ["", "   ", "\n", None, 7, ["Adds a retry."], {"a": 1}])
def test_the_summary_is_a_non_empty_string(summary):
    assert ds.parse(_reply(_obj(summary=summary)), "en").violation == "summary"


def test_thirty_words_are_accepted_and_thirty_one_are_not():
    assert ds.MAX_WORDS == 30
    ok = " ".join(["word"] * (ds.MAX_WORDS - 1)) + " end."
    over = " ".join(["word"] * ds.MAX_WORDS) + " end."
    assert len(ok.split()) == ds.MAX_WORDS and len(over.split()) == ds.MAX_WORDS + 1
    assert ds.parse(_reply(_obj(summary=ok)), "en").violation is None
    assert ds.parse(_reply(_obj(summary=over)), "en").violation == "words"


@pytest.mark.parametrize("summary", [
    "Adds a retry. Removes the old queue.",
    "Does it fail? Yes, it did.",
    "Adds a retry! It now stops.",
    "Adds a retry… then stops",
    'Adds a "retry." Then stops',
    "Adds a retry (twice.) Then stops",
    "Adds a retry\nand removes the queue",
])
def test_one_sentence_means_no_terminator_before_more_text_and_no_newline(summary):
    assert ds.parse(_reply(_obj(summary=summary)), "en").violation == "sentences"


@pytest.mark.parametrize("summary", [
    "Adds a retry to the upload step",
    "Adds a retry to the upload step.",
    "Bumps the version to 1.2.3 in the build file.",                      # a dot that ends nothing
    "Adds a retry to the upload step.\n",                                 # E3 strips before it looks for the newline
])
def test_a_summary_that_ends_with_its_terminator_or_has_none_is_one_sentence(summary):
    assert ds.parse(_reply(_obj(summary=summary)), "en").violation is None


@pytest.mark.parametrize("kind", ["auto", "feature", "Feat", "", None, 3, ["fix"], {"a": 1}, True])
def test_a_kind_outside_the_four_is_refused(kind):
    assert ds.parse(_reply(_obj(kind=kind)), "en").violation == "kind"


def test_the_four_kinds_are_the_diary_kinds_without_auto():
    assert "auto" in diary.CHANGE_KINDS                                    # positive control
    for kind in (k for k in diary.CHANGE_KINDS if k != "auto"):
        assert ds.parse(_reply(_obj(kind=kind)), "en").violation is None
    assert {k for k in diary.CHANGE_KINDS if k != "auto"} == {"feat", "fix", "docs", "other"}


def test_the_violation_names_are_the_declared_ones_in_the_order_they_are_checked():
    assert ds.VIOLATIONS == ("not_json", "keys", "summary", "words", "sentences", "kind", "language")
    long_two_sentences = " ".join(["word"] * 40) + ". Then more."
    r = ds.parse(_reply({"summary": long_two_sentences, "kind": "auto"}), "en")
    assert r.violation == "words"                                          # the first of several broken rules
    for text, name in [("x", "not_json"), ("{}", "keys")]:
        assert ds.parse(text, "en").violation == name


def test_a_reply_is_frozen():
    r = ds.parse(_reply(_obj()), "en")
    with pytest.raises(Exception):
        r.summary = "x"                                                    # type: ignore[misc]


# --- the language -------------------------------------------------------------------------------------------------

_C22_FIRST_DRAFT = next(_summary_of(r) for r in _ROWS if (r["id"], r["lang"]) == ("c22", "tr"))


def test_the_c22_first_draft_with_chinese_inside_a_turkish_line_is_a_language_violation():
    assert any("武" <= ch <= "鿿" for ch in _C22_FIRST_DRAFT)       # positive control: it has CJK in it
    assert ds.parse(_reply({"summary": _C22_FIRST_DRAFT, "kind": "other"}), "tr").violation == "language"
    assert not ds.language_ok(_C22_FIRST_DRAFT, "tr")


def test_a_turkish_sentence_that_names_one_cjk_string_is_still_turkish():
    s = "Yerel dosyada “武器” dizesi yeni bir etiketle değiştirildi ve eski anahtar kaldırıldı."
    letters = [c for c in s if c.isalpha()]
    cjk = [c for c in letters if "一" <= c <= "鿿"]
    assert 0 < len(cjk) / len(letters) < 0.10                               # the case is what it claims to be
    assert ds.language_ok(s, "tr")
    assert ds.parse(_reply({"summary": s, "kind": "other"}), "tr").violation is None
    heavier = "武器基质分解任务 yeni bir etiketle değiştirildi ve kaldırıldı."
    assert not ds.language_ok(heavier, "tr")


def test_cyrillic_and_arabic_replies_are_not_any_of_the_six():
    assert not ds.language_ok("Добавляет повторную попытку при загрузке файла и убирает старую очередь заданий.", "en")
    assert not ds.language_ok("يضيف إعادة محاولة عند رفع الملف ويزيل قائمة الانتظار القديمة", "tr")


def test_code_in_backticks_and_file_paths_do_not_count_toward_a_language():
    # without the stripping, the path and the span below carry English function words and outweigh the one Turkish word
    s = "Yeni `from the and with` ve tests/with/the/and/for/README.md ile src/utils/ içinde."
    assert ds.language_ok(s, "tr") and not ds.language_ok(s, "en")
    only_code = "Yeni `the and with that from this` satırı."
    assert ds.language_ok(only_code, "tr") and not ds.language_ok(only_code, "en")
    plain = "Yeni the and with that from this satırı."                      # control: the same words, unquoted, win
    assert ds.language_ok(plain, "en") and not ds.language_ok(plain, "tr")
    readme = "README.md ve src/utils/ dosyalarındaki bağlantılar düzeltildi."
    assert ds.language_ok(readme, "tr") and not ds.language_ok(readme, "en")


def test_a_non_english_target_needs_evidence_of_its_own_and_english_does_not():
    assert not ds.language_ok("Resolve helpers", "tr")                      # no Turkish word, no Turkish letter
    assert ds.language_ok("Resolve helpers", "en")                          # nothing else wins
    assert ds.language_ok("", "en") and not ds.language_ok("", "de")
    assert ds.language_ok("Eski anahtar", "tr") is False                    # 'eski' is not a listed word: the stated cost
    assert ds.language_ok("Yeni anahtar", "tr")


def test_a_letter_unique_to_a_language_counts_as_evidence():
    assert ds.language_ok("Tıklama", "tr") and ds.language_ok("İlk", "tr")  # ı and the dotted capital
    assert ds.language_ok("Größe", "de") and ds.language_ok("Änderung", "de")
    assert ds.language_ok("Añade", "es") and ds.language_ok("¿Cuál", "es") and ds.language_ok("¡Listo", "es")
    assert ds.language_ok("Cœur", "fr") and ds.language_ok("Forêt", "fr")
    assert ds.language_ok("Perciò", "it") and ds.language_ok("Lunedì", "it")
    for word, lang in [("Tıklama", "en"), ("Größe", "en"), ("Añade", "en"), ("Cœur", "en"), ("Perciò", "en")]:
        assert not ds.language_ok(word, lang)                                # control: the same words, wrong target


def test_the_letters_shared_by_languages_do_not_decide_alone():
    for word in ("çözüm", "München", "Köln", "façade"):
        for lang in ("tr", "de", "fr"):
            assert not ds.language_ok(word, lang), (word, lang)


def test_the_cedilla_counts_for_french_only_beside_another_french_letter():
    assert ds.language_ok("garçon forêt", "fr") and ds.language_ok("garçon cœur", "fr") and ds.language_ok("leçon très", "fr")
    assert not ds.language_ok("leçon", "fr") and not ds.language_ok("très", "fr")   # ç alone, and è alone (Italian has it)
    assert not ds.language_ok("leçon très", "tr")


def test_no_other_language_scores_anything_on_an_accepted_summary():
    """The cross test that CAN fail for a list that is too wide: a word in the English list that Turkish prose also uses
    would give the English score on a Turkish row, and the row's accept/reject would still look right on a larger margin."""
    checked = 0
    for r in _ROWS:
        if (r["id"], r["lang"]) in _BAD:
            continue
        s = _summary_of(r)
        scores = ds.language_scores(s)
        assert scores[r["lang"]] > 0 or r["lang"] == "en", (r["id"], r["lang"])
        assert all(v == 0 for code, v in scores.items() if code != r["lang"]), (r["id"], r["lang"], scores)
        checked += 1
    assert checked == 43
    assert ds.language_scores("the and with") == {**dict.fromkeys(ds.FUNCTION_WORDS, 0), "en": 3}      # the scorer is live


def test_the_overlaps_kept_on_purpose_are_all_listed_with_a_reason():
    kept = {"ve", "der", "dem", "nur", "pero", "are"}              # the words the lists keep though another of the six spells them
    assert kept == set(ds.KNOWN_OVERLAPS)
    for word, (other, why) in ds.KNOWN_OVERLAPS.items():
        owner = next(code for code, words in ds.FUNCTION_WORDS.items() if word in words)
        assert owner != other and other in ds.FUNCTION_WORDS, word
        assert len(why.split()) >= 5, word
    for gone in ("entre", "los", "las", "para", "sobre", "les", "ses", "pas", "dont", "alle", "dove"):
        assert not any(gone in words for words in ds.FUNCTION_WORDS.values()), gone      # dropped as real words elsewhere


def test_identifiers_outside_backticks_do_not_count_toward_a_language():
    s = "Yeni with_the_cache ve with-the-cache and_the_with ile bağlantı eklendi."
    assert ds.language_ok(s, "tr") and not ds.language_ok(s, "en")
    plain = "Yeni with the cache ve with the cache and the with ile"        # control: spaces instead, the English words win
    assert ds.language_scores(plain)["en"] > ds.language_scores(plain)["tr"] > 0
    assert ds.language_scores("with_the_cache with-the-cache")["en"] == 0
    assert ds.language_scores("with the cache")["en"] == 2


def test_text_is_scored_in_its_composed_form():
    decomposed = "Tas\u0327ma"                                           # `s` + combining cedilla, which is `ş` once composed
    assert decomposed != "Taşma" and ds.language_ok(decomposed, "tr")
    assert not ds.language_ok("Tas", "tr")                                # control: the base letter alone proves nothing


def test_every_language_has_a_word_list_and_the_lists_are_disjoint():
    assert set(ds.FUNCTION_WORDS) == set(ds.LANGUAGE_IN_ENGLISH) == set(records.LANGS)
    seen = {}
    for lang, words in ds.FUNCTION_WORDS.items():
        assert words, lang
        for w in words:
            assert w == w.lower() and w.isalpha() and len(w) >= 2, (lang, w)
            assert w not in seen, f"{w!r} is in both {seen[w]} and {lang}"
            seen[w] = lang
    assert len(seen) == sum(len(w) for w in ds.FUNCTION_WORDS.values())


def test_a_word_is_matched_whole_and_in_any_case():
    assert ds.language_ok("THE AND", "en") and not ds.language_ok("THE AND", "tr")
    assert ds.language_ok("Yeni", "tr") and ds.language_ok("YENİ", "tr")    # Turkish dotted capital I
    assert ds.language_ok("İçin the and", "tr")                             # İ is a letter AND the start of 'için': two points
    assert not ds.language_ok("Yenilik", "tr")                              # 'yeni' inside a longer word is not 'yeni'


# Written in-session, NOT real replies. E3 measured only `en` and `tr`; the rate on real replies in de, es, fr and it is
# unmeasured, and these three sentences each only show that the lists can tell the languages apart on text the author
# thought of.
_HAND_WRITTEN = {
    "de": [
        "Der Export schreibt jetzt auch die Spaltennamen in die Datei und bricht bei leeren Tabellen nicht mehr ab.",
        "Die Suche zeigt nach dem Neuladen auch Treffer aus dem Archiv an, und der Filter wird nicht mehr zurückgesetzt.",
        "Beim Speichern wird die Konfiguration jetzt geprüft, und ein fehlender Wert führt zu einer Meldung statt zu einem Absturz.",
    ],
    "es": [
        "Los informes ahora también incluyen las columnas ocultas, y el botón de exportar funciona cuando la tabla está vacía.",
        "Se corrige el error que borraba los filtros guardados cuando el usuario volvía a cargar la página desde el historial.",
        "Las notificaciones se envían ahora desde la cola en segundo plano, y los reintentos se detienen después de tres intentos.",
    ],
    "fr": [
        "Les exports incluent désormais les noms de colonnes dans le fichier, et ne plantent plus lorsque la table est vide.",
        "La recherche affiche aussi les résultats de l'archive après le rechargement, et le filtre n'est plus réinitialisé.",
        "Les notifications sont envoyées depuis la file en arrière-plan, et les nouvelles tentatives s'arrêtent après trois essais.",
    ],
    "it": [
        "L'esportazione scrive anche i nomi delle colonne nel file e non si interrompe più quando la tabella è vuota.",
        "La ricerca mostra anche i risultati dell'archivio dopo il ricaricamento, e il filtro non viene più azzerato.",
        "Le notifiche vengono inviate dalla coda in background, e i nuovi tentativi si fermano dopo tre prove.",
    ],
}


@pytest.mark.parametrize("lang", sorted(_HAND_WRITTEN))
def test_language_ok_for_de_es_fr_it_on_hand_written_sentences(lang):
    """Hand-written sentences, NOT real replies: E3 has only `en` and `tr` replies, so the rate of this check on real
    replies in de, es, fr and it is unmeasured. Each sentence is accepted for its own language and rejected for the other
    five."""
    assert set(_HAND_WRITTEN) | {"en", "tr"} == set(ds.LANGUAGE_IN_ENGLISH)
    assert len(_HAND_WRITTEN[lang]) == 3
    for s in _HAND_WRITTEN[lang]:
        assert ds.language_ok(s, lang), s
        for other in ds.LANGUAGE_IN_ENGLISH:
            if other != lang:
                assert not ds.language_ok(s, other), (lang, other, s)
