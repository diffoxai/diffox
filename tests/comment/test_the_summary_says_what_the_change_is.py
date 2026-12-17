"""What the summary says about the change itself: one line, the engine's own sentence, and where it stands.

The renderer draws what it is handed and decides nothing — whether a review shows the line at all is
`comment/change_line.decide`'s, and which language the sentence is in is the handler's.

THE LINE SAYS WHOSE SENTENCE IT IS. The engine writes it from the pull request's title, description and commit
messages and never from the diff, so it is the author's account, summarised; under "No findings" an unattributed
sentence read as what the review established. `c.line_typed` and `c.line_plain` are the two forms.
"""
from __future__ import annotations

from diffox.comment import summary as comment_summary
from tests.comment.test_the_footer_is_the_particulars import _render, _report

#: A REAL SENTENCE, from the round's archive (`brief/translate_rows.jsonl`, diffox#1018): the engine's intent
#: sentence as the reader seat put it into Turkish on 2026-10-12.
_TEXT = ("Blog sayfası başlıklarında 'headline · diffox' ikilisi 70 karakter sınırını aşacaksa yalnızca başlığı "
         "(headline) kullanır; böylece Bing gibi arama motorları başlıkları artık çok uzun olarak işaretlemez.")
_CHANGE = {"type": "bugfix", "text": _TEXT}
#: The same sentence as the page prints it: `md_text` writes the apostrophe as an entity.
_PRINTED = _TEXT.replace("'", "&#x27;")
#: The line a Turkish reader gets for `_CHANGE`, whole, and the one for a change with no type word.
_LINE = "**Hata düzeltmesi**, yazar şöyle anlatıyor: " + _PRINTED
_PLAIN = "Yazar şöyle anlatıyor: " + _PRINTED
#: An English sentence about the same change. Written for this test and claiming no artifact: what is asserted
#: is the English template around it, and the Turkish fixture above is the recorded one.
_ENGLISH = ("Makes blog page titles fall back to the headline alone when the pair would exceed the 70-character limit, "
            "so search engines like Bing no longer flag the titles as too long.")


def _clean(**kw):
    return _render(_report(), n=0, diagnostics=[], **kw)


def test_a_clean_review_says_the_type_and_the_sentence_under_its_verdict():
    body = _clean(change=_CHANGE)
    lines = body.splitlines()

    assert lines.count(_LINE) == 1, "the whole line, once: the type, whose account it is, the sentence"
    line = lines.index(_LINE)
    assert line > next(i for i, text in enumerate(lines) if text.startswith("### ")), "under the verdict"
    assert "<details>" not in body.split("<sub>")[0], "open: there is nothing else to read on a clean review"


def test_an_english_reader_gets_the_same_line_in_english():
    body = _render(_report(), n=0, diagnostics=[], lang="en", change={"type": "bugfix", "text": _ENGLISH})

    assert body.splitlines().count("**Bug fix**, as the author describes it: " + _ENGLISH) == 1
    plain = _render(_report(), n=0, diagnostics=[], lang="en", change={"type": "chore", "text": _ENGLISH})
    assert plain.splitlines().count("As the author describes it: " + _ENGLISH) == 1


def test_no_payload_draws_no_line_and_no_fold():
    with_line, without = _clean(change=_CHANGE), _clean()

    assert "Hata düzeltmesi" in with_line and "yazar şöyle anlatıyor" in with_line, "the control"
    assert "Hata düzeltmesi" not in without and "Ne değişiyor" not in without
    assert "şöyle anlatıyor" not in without, "no attribution standing before no sentence"


def test_a_review_with_findings_keeps_the_line_in_one_closed_fold_after_them():
    body = _render(_report(), change=_CHANGE)
    title = "<summary>Ne değişiyor</summary>"
    prompt = body.index("<summary>Bunları bir yapay zekâ asistanıyla düzelt</summary>")

    assert body.count(title) == 1, "ONE fold"
    fold = body.index(title)
    assert body[:fold].endswith("<details>\n"), "closed: a plain `<details>`, not `<details open`"
    assert body.index("A claim") < fold, "the finding is read first"
    closes = body.index("</details>", fold)
    assert body.count(_LINE) == 1, "the whole attributed line, once"
    assert fold < body.index(_LINE) < closes, "the sentence sits inside the fold"
    assert closes < prompt, "the fold closes by itself, before the assistant-prompt fold opens"
    assert prompt < body.rindex("<sub>"), "the control: the prompt fold is real and stands before the footer"


def test_the_fallback_type_prints_the_sentence_with_no_type_word():
    body = _clean(change={"type": "chore", "text": _TEXT})

    assert body.splitlines().count(_PLAIN) == 1, "no type word: `chore` is also the engine's fallback"
    assert "**" not in body.split("<sub>")[0], "and no bold word standing in for one"
    assert _LINE in _clean(change=_CHANGE).splitlines(), "the control: a named type does print its word"


def test_a_sentence_over_the_limit_is_left_out_not_cut():
    long = "a" * (comment_summary.CHANGE_SENTENCE_MAX + 1)

    assert "aaaa" not in _clean(change={"type": "bugfix", "text": long})
    assert "a" * comment_summary.CHANGE_SENTENCE_MAX in _clean(
        change={"type": "bugfix", "text": "a" * comment_summary.CHANGE_SENTENCE_MAX}), "the control: at the limit it prints"


def test_markup_planted_in_the_sentence_prints_as_text():
    hostile = "Closes the fold </details> and pings @someone and <img src=x onerror=1> see http://evil.example"
    body = _render(_report(), change={"type": "bugfix", "text": hostile})

    fold = body.index("<summary>Ne değişiyor</summary>")
    assert ("**Hata düzeltmesi**, yazar şöyle anlatıyor: Closes the fold &lt;/details&gt; and pings @​someone and "
            "&lt;img src=x onerror=1&gt;") in body
    assert "</details> and pings" not in body, "the author's tag did not survive as a tag"
    assert "<img" not in body and "@someone" not in body and "http://evil.example" not in body
    assert body.index("</details>", fold) > body.index("&lt;/details&gt;"), "the fold closes where we closed it"


def test_a_payload_of_the_wrong_shape_draws_nothing():
    for bad in ("a string", {"type": "bugfix"}, {"type": "bugfix", "text": None}, {"type": "bugfix", "text": "  "}):
        assert "Hata düzeltmesi" not in _clean(change=bad), bad


def test_a_sentence_that_escapes_to_nothing_draws_no_type_word_either():
    marker = "<!-- diffox:summary -->"

    assert "Hata düzeltmesi" not in _clean(change={"type": "bugfix", "text": marker}), "`md_text` strips it to ''"
    assert "**" not in _clean(change={"type": "bugfix", "text": marker}).split("<sub>")[0], "no dangling word"
    assert "şöyle anlatıyor" not in _clean(change={"type": "bugfix", "text": marker}), "no attribution of nothing"
    assert "\n**Hata düzeltmesi**, yazar şöyle anlatıyor: x" in _clean(
        change={"type": "bugfix", "text": "x " + marker}), "the control: what is left of the sentence still prints"


def test_a_type_that_is_missing_unknown_or_not_a_string_prints_the_sentence_with_no_word():
    for payload in ({"text": _TEXT}, {"type": "weird", "text": _TEXT}, {"type": 7, "text": _TEXT},
                    {"type": None, "text": _TEXT}):
        body = _clean(change=payload)
        assert body.splitlines().count(_PLAIN) == 1, payload
        assert "Hata düzeltmesi" not in body, payload
    assert _LINE in _clean(change=_CHANGE).splitlines(), "the control: a named type prints its word"


def test_a_sentence_that_is_not_a_string_draws_nothing():
    for bad in (7, ["a list"], {"a": "dict"}):
        body = _clean(change={"type": "bugfix", "text": bad})
        assert "Hata düzeltmesi" not in body and "Ne değişiyor" not in body, bad
    assert "Hata düzeltmesi" in _clean(change=_CHANGE), "the control"


def test_braces_in_the_sentence_are_the_authors_text_and_not_slots_of_the_template():
    """The line is built by `i18n.t`, which is `str.format` over the TEMPLATE; the sentence is a slot's VALUE and
    is never read as a template itself. A description that names `{kind}`, a positional `{0}` or an unclosed brace
    prints those characters, cannot raise on the way to the post, and cannot pull the type word into the sentence."""
    planted = "Renames the {kind} slot to {sentence}, keeps {0} and {} and a lone { and } as they are"
    for payload, lead in (({"type": "bugfix", "text": planted}, "**Hata düzeltmesi**, yazar şöyle anlatıyor: "),
                          ({"type": "chore", "text": planted}, "Yazar şöyle anlatıyor: ")):
        assert _clean(change=payload).splitlines().count(lead + planted) == 1, payload


def test_a_sentence_that_opens_like_a_block_cannot_open_one():
    """THE LINE-LEADER CASES, RE-READ FOR THE ATTRIBUTED FORM. With no type word the sentence used to be the first
    thing on its line, so a `#`, a `>` or a list marker at its start was a block the author opened; `md_text` guards
    that. The attribution now stands in front of every sentence, typed or not, so what is asserted is the position:
    the planted opener is never at the start of a line."""
    for opener in ("# A heading the author wanted", "> a quote", "- a list item", "1. a numbered item",
                   "| a | table |"):
        body = _clean(change={"type": "chore", "text": opener})
        line = next(text for text in body.splitlines() if text.startswith("Yazar şöyle anlatıyor: "))
        assert opener[2:] in line, (opener, line)
        assert not any(text.lstrip("\u200b").startswith(opener[:2]) for text in body.splitlines()), opener


def test_a_sentence_with_nothing_a_reader_can_see_draws_no_word_and_no_attribution():
    """A zero-width space is not whitespace to `str.strip`, so a sentence made of one passed the renderer's test of
    emptiness and printed the type word and "as the author describes it:" in front of nothing visible."""
    for hollow in ("\u200b", "\u200b \u200b", "\ufeff\u2060"):
        body = _clean(change={"type": "bugfix", "text": hollow})
        assert "Hata düzeltmesi" not in body and "şöyle anlatıyor" not in body, repr(hollow)
    assert "\n**Hata düzeltmesi**, yazar şöyle anlatıyor: \u200bx" in _clean(
        change={"type": "bugfix", "text": "\u200bx"}), "the control: one visible character is a sentence"
