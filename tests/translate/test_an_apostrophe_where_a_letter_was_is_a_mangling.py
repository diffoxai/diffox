"""One title call wrote ç, ö and ü as `'` in all four of its titles while ı survived, and every gate shape
passed them. Turkish writes an apostrophe legitimately after a name, a number or code, and French and Italian
elide with exactly the shape "one lowercase letter, apostrophe, letters" — so the shape is Turkish-only and both
directions are pinned."""
import pytest

from diffox.comment import reader_language, titles
from diffox.translate import gate
from diffox.translate.fields import translate_fields

MANGLED = [
    "`_upgrade_for` docstring'indeki kural 'elişiyor",
    "`_per_day` g'n altında None d'nd'r'yor",
    "Canlı komut 'zeti katlama dışında kalıyor",
    "`_refuse_the_command` docstring'i yanıltıcı bilgi i'eriyor",
    # NOT ONE OF THOSE TITLES: the scan of every inline comment found this one in a body ("için").
    "tek bir tablo okuması i'cin yalın `ui._ICON_LINKS` tablosunu okuduğunu iddia ediyor",
]
LEGITIMATE = [
    "docstring'i yanıltıcı", "PR'ı açıyor", "#942'nin turu", "Markdown'da kod bloğu",
    "docstring'indeki kural", "`_own_words`'te bir satır", "GitHub'ın listesi", "v0.45'te canlı",
    "Özel dosya yolları diff'te eşleşmiyor", "A'nın değeri", "'pending' etiketi kalıyor",
    "'beklemede olan iş' diye yazıyor", "`x`'in değeri", "API'nin yanıtı", "JSON'u okuyor",
    "README'de yazan", "Bob'un PR'ı",
    # WHAT THE SCAN FLAGGED THAT WAS WRITTEN CORRECTLY, one sentence per class it found: `ˋ` standing
    # for a backtick, inline code, a quote the text was cut inside, a closing quote after a suffix,
    # Python string literals outside backticks, and a one-letter name with its suffix.
    "sözleşmesini (ˋ'en'ˋ) döndürüyor", "ˋ'dollars'ˋ ve ˋ'calls'ˋ sözleşmesinden",
    "`_REALM = f'Basic realm=\"{naming.PREFIX}\"'`", "`/tmp/o'clock` olan bir depo", "gezip `b'tRNS'` olmadığını",
    "gerekçe olan 'the lock costs nothing until the transaction ends, and…", "'PROVENANCE IS N…",
    "Diff'in kendi testi 'Concurrency' message'ıdır' diyor", "'call is the review's' when assigning",
    "assert f'p.pending_{m}' in i18n.TABLES['en']", "assert f'href=\"/lang/{code}?next=/' in switcher",
    "body b'not json at all' ile geçerli", "content=b'x' ve Content-Length=MAX+1 ile",
    "kopya arm b'nin çağrısı",
]
#: One form per shape, each found by that shape ALONE — the titles above cannot pin the second on their own,
#: because the third also finds "d'nd'r'yor". "ger'ek'i" is "gerçekçi" with both ç's gone.
ONE_SHAPE_EACH = ["kural 'elişiyor", "bu yaklaşım ger'ek'i değil", "bilgi i'eriyor"]


@pytest.mark.parametrize("text", MANGLED)
def test_each_of_939s_titles_is_found(text):
    assert gate.apostrophes_where_letters_should_be("", text), text


@pytest.mark.parametrize("text", ONE_SHAPE_EACH)
def test_each_shape_finds_its_own_form(text):
    assert gate.apostrophes_where_letters_should_be("", text), text


@pytest.mark.parametrize("text", LEGITIMATE)
def test_a_legitimate_apostrophe_is_not(text):
    assert gate.apostrophes_where_letters_should_be("", text) == [], text


def test_what_the_source_carries_travels():
    assert gate.apostrophes_where_letters_should_be("x'in değeri", "x'in değeri değişiyor") == []


def test_mangled_applies_the_shape_to_turkish_alone():
    assert gate.mangled("", MANGLED[0], lang="tr")
    assert gate.mangled("", MANGLED[0], lang="TR-tr")
    assert gate.mangled("", MANGLED[0]) == []
    assert gate.mangled("", "L'état d'accord se perd", lang="fr") == []


class _Answers:
    def __init__(self, answer):
        self.answer, self.usage = answer, []

    def complete_structured(self, **_kwargs):
        return self.answer

    def dollars(self):
        return 0.0


def test_a_turkish_title_in_the_shape_is_refused():
    out = titles.titles_for(
        [{"id": "abc123", "claim": "Kural tutarsız çalışıyor"}], "tr",
        client=_Answers({"titles": [{"id": "abc123", "title": "Kural 'elişiyor ve kırılıyor"}]}))
    assert out.by_id == {} and "abc123" in out.refused


def test_a_french_title_with_elisions_is_published():
    """Review Focus 5."""
    title = "L'état d'accord se perd"
    out = titles.titles_for([{"id": "abc123", "claim": "La règle se contredit"}], "fr",
                            client=_Answers({"titles": [{"id": "abc123", "title": title}]}))
    assert out.by_id == {"abc123": title}


def test_a_turkish_translation_in_the_shape_is_refused():
    done = translate_fields(
        [{"claim": "The rule misbehaves", "failure_scenario": "call it twice", "fix": ""}], "tr",
        client=_Answers({"findings": [{"i": 0, "claim": "Kural 'elişiyor",
                                       "failure_scenario": "iki kez çağır", "fix": ""}]}), language_last=False)
    assert done[0].fields == {} and "claim" in done[0].refused


def test_a_finders_turkish_text_in_the_shape_is_refused():
    row = {"fingerprint": "abc123def456", "published": True, "finding_id": "id-1", "finding": {
        "claim": "The rule misbehaves", "failure_scenario": "call it twice",
        "claim_reader": "Kural 'elişiyor", "failure_scenario_reader": "iki kez çağır"}}
    payload = reader_language.from_capture([row], "tr")
    assert payload["translations"] == {} and payload["funnel"]["refused"] == 1
