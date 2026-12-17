"""No pull request reads a money word about its own review — the renderers' half.

Step 6 of the own-key program took the money clauses off every note an account with its own key read: a cap, a pause, a
failed or given-up review, a head that moved before its review started, a release that was not reviewed again. Each
renderer kept both forms, the balance's for an account without a key. NOTHING IS CHARGED SINCE CLEANUP 8d (2026-12-02),
so the balance's forms left the six tables and the renderers lost their `own_key`: every account reads what an own-key
account read, and these tests hold that no renderer says money in any language.

THE POSITIVE CONTROL IS A SENTENCE THAT STILL SAYS MONEY: `n.no_key_why`, the note on a pull request held for its key, says
diffox charges nothing — so each stem below is proved to be its language's money word on a sentence the product still
draws, and a scan that found nothing could not pass on a stem that matches nothing.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n, page, summary
from diffox.comment.untrusted import md_code

LANGS = sorted(i18n.TABLES)
#: EACH LANGUAGE'S MONEY STEM: the part its "is charged" and "is not charged" share. Pinned against the table, not against
#: an idea of the language — `test_every_stem_is_its_language_s_money_word` proves each one is in that language's
#: `n.no_key_why`, so a stem that matched nothing would fail there before it passed anything here.
STEMS = {"en": "charg", "tr": "ücret", "de": "berechn", "fr": "factur", "es": "cobr", "it": "addebit"}
#: The App's handle a reader is told to type, as `_paused_next` draws it.
HANDLE = "@diffoxai"
#: A head the banners name.
SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f012345678"
#: THE APPROVED TURKISH, letter for letter, `@diffoxai` as the slot it fills.
APPROVED_TR = {
    "n.capped_next_own_key": ("Kota yeni dönemde yeniden açılır ve bu pull request'e gelen sonraki commit o zaman "
                              "incelenir. Kotayı ayarlardan değiştirebilirsiniz."),
    "n.paused_next_own_key": "Son commit'i incelemek için `{mention} review` yazın.",
    "n.paused_next_anon_own_key": "Son commit'i incelemek için uygulamayı etiketleyin.",
    "d.moved_free_own_key": "inceleme başlamadan yeni commit geldi; PR'a hiçbir şey yazılmadı",
}
#: THE KEYS THAT SAID A CHARGE, which left every table with it (cleanup 8d of the own-key program).
GONE = ("d.moved", "d.moved_free", "d.moved_cost_no_agents", "d.failed_cost", "n.capped_next", "n.paused_next",
        "n.paused_next_anon", "g.not_charged", "g.release_all_reviewed")


def _money(text: str, lang: str) -> bool:
    return STEMS[lang] in text.lower()


def _drawn(text: str, lang: str) -> str:
    """The floor every test here stands on: the renderer drew something, and it says no money."""
    assert text.strip(), "the renderer drew nothing"
    assert not _money(text, lang), {"lang": lang, "text": text}
    return text


def test_every_stem_is_its_language_s_money_word():
    assert set(STEMS) == set(LANGS), "a language grew a table and no stem"
    for lang in LANGS:
        assert _money(i18n.TABLES[lang]["n.no_key_why"], lang), lang


def test_no_table_holds_a_sentence_that_said_a_charge():
    for lang in LANGS:
        assert not [key for key in GONE if key in i18n.TABLES[lang]], lang
    assert "n.no_key_why" in i18n.TABLES["en"], "control: the scan reads a table that holds the keys it names"


@pytest.mark.parametrize("lang", LANGS)
def test_no_sentence_these_notes_are_built_from_says_money(lang):
    table = i18n.TABLES[lang]
    for key in APPROVED_TR:
        assert len(table[key]) >= 20 and not _money(table[key], lang), (lang, key, table[key])


def test_the_turkish_is_the_owner_s_approved_words():
    for key, approved in APPROVED_TR.items():
        assert i18n.TABLES["tr"][key] == approved, key


# --- the cap and the pause ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", ["capped_day", "capped_week"])
def test_the_cap_note_says_nothing_about_money(lang, kind):
    said = _drawn(summary.notice_body(kind, lang=lang, cap=3), lang)
    assert i18n.t("n.capped_next_own_key", lang) in said
    title = i18n.t({"capped_day": "n.capped_day_title", "capped_week": "n.capped_week_title"}[kind], lang, n=3)
    assert title in said


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", ["paused", "auto_off"])
@pytest.mark.parametrize("mention", [HANDLE, None], ids=["handle", "no handle"])
def test_the_pause_note_says_nothing_about_money(lang, kind, mention):
    said = _drawn(summary.notice_body(kind, lang=lang, reviewed=5, mention=mention), lang)
    way = (i18n.t("n.paused_next_own_key", lang, mention=md_code(HANDLE, limit=80)) if mention
           else i18n.t("n.paused_next_anon_own_key", lang))
    assert way in said, (way, said)
    if mention:
        assert HANDLE in said, "the way out of a pause is still named"


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("mention", [HANDLE, None], ids=["handle", "no handle"])
def test_the_pause_banner_says_nothing_about_money(lang, mention):
    said = _drawn(summary.banner_paused(5, SHA, mention, lang), lang)
    assert SHA[:7] in said and i18n.t("n.paused_title", lang) in said


# --- a review that did not finish, or was not published -------------------------------------------------------------

@pytest.mark.parametrize("lang", LANGS)
def test_the_failed_placeholder_says_nothing_about_money(lang):
    said = _drawn(summary.failed_body(lang=lang, attempts=5), lang)
    for kept in (i18n.t("d.failed_title", lang), i18n.t("d.failed_why", lang), i18n.t("d.failed_next", lang, n=5)):
        assert kept in said, kept


@pytest.mark.parametrize("lang", LANGS)
def test_the_gave_up_placeholder_says_nothing_about_money(lang):
    said = _drawn(summary.gave_up_body(lang=lang, retry="@diffoxai review"), lang)
    assert i18n.t("d.gave_up_title", lang) in said and "`@diffoxai review`" in said


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", ["failed", "gave_up"])
def test_the_failed_banner_says_nothing_about_money(lang, kind):
    said = _drawn(summary.banner_failed(SHA, kind, lang), lang)
    assert SHA[:7] in said and i18n.t("d.failed_why", lang) in said


@pytest.mark.parametrize("lang", LANGS)
def test_the_moved_placeholder_says_nothing_about_money(lang):
    said = _drawn(summary.moved_body(lang=lang), lang)
    assert i18n.t("d.moved_title", lang) in said and i18n.t("d.moved_next", lang) in said


# --- a release that is not reviewed again -----------------------------------------------------------------------------

@pytest.mark.parametrize("lang", LANGS)
def test_the_release_page_says_nothing_about_money(lang):
    """Whatever the report carries — a waiver word written before cleanup 8d included — the page says the release and no
    price."""
    for report in ({"release_seen": 9}, {"release_seen": 9, "waived": "release"}, {"release_seen": 9, "waived": "own_key"}):
        said = _drawn(page.render(report, 0, root=None, lang=lang), lang)
        with i18n.speaking(lang):
            assert i18n.t("g.release_seen") in said and i18n.t("g.release_one", pr=9) in said
