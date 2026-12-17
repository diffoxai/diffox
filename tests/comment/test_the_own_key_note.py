"""What a pull request is told about money and about the key, for a review that ran on the account's own Anthropic key.

Step 4 of the own-key program (2026-11-25): work on an account's own key is free. On the pull request that means
three things, each held here on the renderers alone:

* the comment of such a review prints what it cost, the bare figure where a charge used to stand, and no "not
  charged" (`summary._money`). Since cleanup 8d nothing is charged at all, so EVERY hosted review prints its cost
  — a review on the operator's key too, which no production account reaches since the key's gate;
* the placeholder of a review a newer commit overtook says nothing of a charge (`summary.moved_body`), and the commit's
  row says it in `d.moved_own_key`'s words, in every language;
* when Anthropic refuses the key, or its organisation has no credit, the pull request gets ONE short note, in the
  reader's language (the other five were written from the Turkish): what happened, what to do, never the key, never
  a limit, never a price.
"""
from __future__ import annotations

import re

import pytest

from diffox.comment import i18n, summary
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSALS, KEY_REFUSED

#: What the redrawn comment and the summary print the price and the duration from.
_REPORT = {"seconds": 95.0, "calls": 3}
#: A Turkish duration as the cost line prints it: the part that stays beside the cost, and alone when nothing priced it.
_DURATION = "1dk 35sn"
#: Every word a note about a refused key must not say: a limit of ours ("sınır", "kota", "limit"), a price or a charge,
#: and the failure words the customer's-ceiling cards refuse (`notice_body`).
_NEVER = ("sınır", "kota", "limit", "ücret", "$", "hata", "başarısız", "bizim tarafımızda")
_KEY_SHAPE = re.compile(r"sk-ant-")
_SETTINGS = "https://diffox.ai/console/i/5?tab=settings&view=key"


# --- the price ----------------------------------------------------------------------------------------

def _priced(report: dict, lang: str = "tr") -> str:
    with i18n.speaking(lang):
        return summary._priced(report, None)


def test_a_hosted_review_prints_its_cost_and_keeps_its_duration():
    assert _priced({**_REPORT, "cost_usd": 0.229}) == f"$0.23 · {_DURATION}"
    # A COST UNDER HALF A CENT IS NOT A ZERO, and a cost nobody priced prints no figure at all — never `$0.00`.
    assert _priced({**_REPORT, "cost_usd": 0.004}) == f"<$0.01 · {_DURATION}"
    assert _priced({**_REPORT, "cost_usd": 0.005}) == f"$0.01 · {_DURATION}"
    assert _priced({**_REPORT, "cost_usd": None}) == _DURATION
    # POSITIVE CONTROLS: a report the hosted handler did not settle (the CLI's) prints the engine's own cost line — so the
    # lines above are the settlement's figure and not that one — and a waiver word or a charge left on a report written
    # before cleanup 8d prints no price beside the cost.
    assert _priced({**_REPORT, "dollars": 0.0447}) == f"$0.045 · {_DURATION}"
    assert _priced({**_REPORT, "cost_usd": 0.229, "charged": 0.42, "waived": "own_key"}) == f"$0.23 · {_DURATION}"
    assert _priced({**_REPORT, "cost_usd": None, "charged": 0.0, "waived": "release"}) == _DURATION


@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_the_whole_summary_of_a_review_prints_its_cost_and_no_other_money(lang):
    """The renderer the publisher calls, in every language: the one figure, and no price beside it. CONTROL: a summary
    with no cost prints no figure, so the one figure is the cost's."""
    own = summary.render({**_REPORT, "cost_usd": 0.229}, 0, diagnostics=[], lang=lang)
    bare = summary.render({**_REPORT, "cost_usd": None}, 0, diagnostics=[], lang=lang)
    assert "$0.23" in own and own.count("$") == 1, own
    assert "$" not in bare, bare
    with i18n.speaking(lang):
        duration = summary._duration(95.0)
    assert duration in own and duration in bare, "the cost line is still drawn, with its duration"


# --- a head that moved under an own-key review -----------------------------------------------------------

#: The stem each language's money verb shares, proved on `n.no_key_why` ("diffox charges nothing"), a sentence still drawn.
_STEMS = {"en": "charg", "tr": "ücret", "de": "berechn", "fr": "factur", "es": "cobr", "it": "addebit"}


@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_the_moved_rows_say_nothing_of_a_charge(lang):
    table = i18n.TABLES[lang]
    stem = _STEMS[lang]
    assert stem in table["n.no_key_why"].lower(), "control: the stem is this language's money verb"
    for key in ("d.moved_own_key", "d.moved_free_own_key"):
        assert stem not in table[key].lower(), (key, table[key])
    assert "d.moved" not in table and "d.moved_free" not in table, "the charged siblings left the table"


@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_the_moved_placeholder_says_nothing_of_a_charge(lang):
    said = summary.moved_body(lang=lang)
    assert i18n.t("d.moved_title", lang) in said and i18n.t("d.moved_why", lang) in said, "control: the card is drawn"
    assert _STEMS[lang] not in said.lower(), said


# --- the note when Anthropic refuses the key ------------------------------------------------------------

@pytest.mark.parametrize("refusal", KEY_REFUSALS)
def test_the_note_is_written_in_turkish_and_says_what_happened_and_what_to_do(refusal):
    body = summary.key_note_body(refusal, lang="tr", settings_url=_SETTINGS)
    title = summary.key_note_title(refusal, lang="tr")
    assert body is not None and title is not None
    lines = body.split("\n")
    assert lines[0] == f"### ⏸️ {title}" and title.startswith("İncelenmedi — "), lines[0]
    assert "Anthropic konsolunuzda" in body and "Ayarlar'daki Anthropic anahtarı kartından" in body, body
    assert i18n.t("d.gave_up_next_anon", "tr") in lines, "the way back, in the approved sentence"
    assert f'href="{_SETTINGS.replace("&", "&amp;")}"' in body, "the link to the key card"
    # NEVER A LIMIT, A PRICE OR A FAILURE OF OURS, AND NEVER THE KEY — with its positive control: the same scan finds a
    # word of the list in a card that has one.
    lowered = body.lower()
    assert not [word for word in _NEVER if word in lowered], body
    assert not _KEY_SHAPE.search(body)
    assert [w for w in _NEVER if w in summary.failed_body(lang="tr", attempts=3).lower()], "control: the scan has teeth"
    # THE STATUS LINE IS THE TITLE, short enough for GitHub's 140 characters.
    assert len(title) <= 140


def test_the_two_notes_differ_in_what_they_say_happened():
    refused = summary.key_note_body(KEY_REFUSED, lang="tr")
    no_credit = summary.key_note_body(KEY_NO_CREDIT, lang="tr")
    assert "kabul etmedi" in refused and "kredi" not in refused.split("\n")[0]
    assert "kredi kalmadı" in no_credit and refused != no_credit


@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
@pytest.mark.parametrize("refusal", KEY_REFUSALS)
def test_every_language_says_the_note_as_the_ceiling_cards_say_theirs(lang, refusal):
    """THE NOTE IS IN ALL SIX: a reader in any language whose own key Anthropic refused is told so in that language, under
    a title of the customer's-ceiling family — its "not reviewed" half is the one the daily cap's card wears
    (`n.capped_day_title`; the spent balance's wore it too until that card left), so it reads as those cards do, never as
    "failed"."""
    title = summary.key_note_title(refusal, lang=lang)
    body = summary.key_note_body(refusal, lang=lang, settings_url=_SETTINGS)
    lines = body.split("\n")
    not_reviewed = i18n.t("n.capped_day_title", lang, n=1).split(" — ")[0]
    assert title.split(" — ")[0] == not_reviewed and title != not_reviewed, (title, not_reviewed)
    assert lines[0] == f"### ⏸️ {title}" and len(title) <= 140, lines[0]
    assert i18n.t("d.gave_up_next_anon", lang) in lines, "the way back, in the approved sentence"
    assert f">{i18n.t('x.settings', lang)}</a>" in body and f'href="{_SETTINGS.replace("&", "&amp;")}"' in body
    assert "Anthropic" in lines[2] and not _KEY_SHAPE.search(body)
    # THE TWO NOTES SAY DIFFERENT THINGS, AND NOT ONLY IN THEIR TITLES: the line that says what happened and what to do
    # is each refusal's own.
    other = summary.key_note_body(KEY_NO_CREDIT if refusal == KEY_REFUSED else KEY_REFUSED, lang=lang).split("\n")
    assert other[0] != lines[0] and other[2] != lines[2], (other[2], lines[2])
    if lang != "en":
        assert title != summary.key_note_title(refusal, lang="en"), "an untranslated title fell through to English"
