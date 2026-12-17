# tests/comment/test_a_claim_can_carry_code.py
"""An identifier in a claim renders as code, and survives being copied.

🔴 THE FIRST SENTENCE A READER SEES WAS THE ONE SURFACE THAT COULD NOT SHOW A NAME.
Measured over the 73 findings this reviewer has published on its own pull requests:

    real backticks in a claim line   0 of 73
    U+02CB (ˋ) instead             43 of 73, 252 occurrences
    U+200B inside an identifier    16, across 11 claims

So `_credit` arrived as `ˋ_creditˋ` — proportional text with a stray modifier letter glued
to each end — while the evidence block and the suggestion block below it got REAL fences.
The claim line was the only place the tool's own symbol names were unreadable, which is
backwards.

AND THE ZERO-WIDTH SPACE IS WORSE THAN UGLY. `directives[checks[0]​]` copied out of a
published finding and grepped for matches nothing, because the pasted string carries
invisible characters the file does not have. Verified against the real files: the source
line has no U+200B.

WHY THIS IS NOT THE RULE THE MODULE REFUSED. `untrusted`'s docstring rejects "a rule that
tries to tell a safe backtick from a dangerous one", and it is right to. This is a
different rule, and the module already applies it one level up: `md_block` passes through
a CLOSED fence, parsed the way GFM parses one. A closed pair on ONE line is an inline code
span by the same reading, and `md_code` — this module's own hardened inline path — is what
renders one. An UNPAIRED backtick is not a span and is still substituted.

Inside a code span CommonMark parses no link, so the `]`-follower guard does not apply
there either — which is what returns copy-paste to the reader.
"""
from __future__ import annotations

from diffox.comment.untrusted import md_text

_ZWSP = "​"
_SUB = "ˋ"


def test_a_closed_span_survives_as_real_code():
    """Verbatim from a published claim, which rendered `ˋ_creditˋ`."""
    out = md_text("`_credit`, `installation_id` değerini kontrol etmeden yazar.")

    assert "`_credit`" in out, out
    assert "`installation_id`" in out
    assert _SUB not in out


def test_an_identifier_can_be_COPIED_and_grepped():
    """🔴 THE HARM THAT IS NOT COSMETIC. Verbatim from a published claim, where the real
    source line carries no zero-width space and the published one did."""
    out = md_text("checks[0] ve directives[checks[0]] yalnız o satırdan ibarettir")

    assert _ZWSP not in out, repr(out)
    assert "directives[checks[0]]" in out


def test_an_UNPAIRED_backtick_is_still_neutralised():
    """The half that must not move: one backtick is not a span, and at the start of a
    line three of them open a fence the reader cannot see the end of."""
    out = md_text("the model wrote one ` and stopped")

    assert "`" not in out
    assert _SUB in out


def test_a_backtick_pair_spanning_a_NEWLINE_is_not_a_span():
    """CommonMark closes an inline span on one line. A pair across lines is two loose
    backticks, and treating it as a span would be the guess this module refuses."""
    out = md_text("open ` here\nand close ` there")

    assert "`" not in out, out


def test_a_LINK_cannot_hide_inside_a_span():
    """The threat the `]` guard exists for, checked at the new boundary: text OUTSIDE a
    span is escaped exactly as before."""
    out = md_text("see [click](https://evil.example) and `ok[0]`")

    assert "](" not in out.split("`ok[0]`")[0], out
    assert "`ok[0]`" in out


def test_a_span_cannot_smuggle_a_TAG_or_a_FENCE():
    """A tag inside a span is INERT, and the reason is precedence rather than escaping.

    🔴 THIS TEST USED TO ASSERT THE TAG WAS ESCAPED, and that assertion was written for a
    version that escaped inside spans — which printed `dict[&#x27;key&#x27;]` at the
    reader and was the defect. What matters is not that we rewrote the characters; it is
    that the renderer cannot open a tag from them.

    CommonMark §6 gives code spans, raw HTML and autolinks THE SAME precedence, resolved
    left to right by whichever opener comes first. Every `<` outside a span is escaped, so
    the leftmost `<` in the output is always inside one, and the span's own opening
    backtick is always to its left. The tag therefore never opens.

    VERIFIED AGAINST GITHUB'S OWN RENDERER — the surface this text is published to — by
    POSTing this body to `/markdown?mode=gfm`, which returned
    `<code>&lt;/details&gt;&lt;script&gt;alert(1)&lt;/script&gt;</code>`. Reasoning from
    the spec alone would not have been enough to keep here.
    """
    out = md_text("try `</details><script>alert(1)</script>` please")

    assert out.count("`") == 2, out
    before, span, after = out.split("`")
    assert "<" not in before and "<" not in after, out
    assert span == "</details><script>alert(1)</script>", span


def test_an_UNPAIRED_bracket_before_a_span_is_still_escaped():
    """The positive control for the precedence argument above.

    If a `<` outside a span survived, it could open a tag to the LEFT of a span's
    backtick and win the precedence race. This is the assertion that keeps that
    impossible — measured on GitHub, `a <img onerror=x ` b ` > c` renders the `<img` as
    text and `b` as code.
    """
    out = md_text("a <img onerror=x ` b ` > c")

    assert "&lt;img" in out
    assert "<" not in out
    assert "`b`" in out


def test_the_claim_of_a_REAL_finding_reads_as_code():
    """End to end on the sentence this whole file exists for — a claim published as
    `ˋtranslations_forˋ`."""
    out = md_text("`translations_for` docstring'i döndürülen yapıyı "
                  "`{'lang', 'translations'}` olarak tanımlıyor.")

    assert "`translations_for`" in out
    assert _SUB not in out and _ZWSP not in out


def test_the_input_cannot_forge_our_intermediate_representation():
    """🔴 A SENTINEL THE MODEL CAN TYPE IS NOT A SENTINEL.

    The first draft lifted each span to a `\\x00<n>\\x00` placeholder and put it back by
    string replacement, so a claim containing those bytes had them replaced with a span it
    never wrote — the model's text speaking our intermediate language. Measured before the
    fix: `md_text("x\\x000\\x00 y `a` z")` returned TWO copies of `` `a` ``.

    There is no sentinel now: the split already separates inside from outside, so the
    substitution is applied only to the outside parts and nothing has to be put back.
    The NUL itself is also gone, by CommonMark's own rule for one (§2.3).
    """
    out = md_text("x\x000\x00 y `a` z")
    assert out.count("`a`") == 1
    assert "\x00" not in out


# ── What a span must be IMMUNE to ────────────────────────────────────────────────
# Five defects with two roots, and both roots are the same mistake: the split was done
# in the MIDDLE of the pipeline, so every step written for prose ran over the spans too.
# `md_code`'s own docstring already refused the first one in writing — "escaping is not
# only unnecessary here, it is WRONG" — which is what makes these regressions and not
# omissions.


def test_a_span_shows_the_character_and_not_its_entity():
    """CommonMark parses NO entity reference inside a code span (§6.1).

    So `html.escape` before the span is built is not a safe extra: it is the difference
    between the reader seeing `dict['key']` and seeing `dict[&#x27;key&#x27;]`. Escaping
    exists to stop a TAG, and a code span already stops one — GitHub escapes the span's
    contents itself when it renders `<code>`.
    """
    out = md_text("compare `a < b` and `dict['key']` and `x & y`")
    assert "`a < b`" in out
    assert "`dict['key']`" in out
    assert "`x & y`" in out
    assert "&" not in out.replace("`x & y`", "").replace("`a < b`", "")


def test_the_same_characters_outside_a_span_are_still_escaped():
    """The positive control for the test above: this is a NARROWING, not a removal."""
    out = md_text("compare a < b and x & y")
    assert "&lt;" in out and "&amp;" in out
    assert "<" not in out


def test_no_zero_width_space_is_added_inside_a_span():
    """A `]` and a URL inside a span are already inert, so the guards must not fire.

    `matrix[0][1]` is the case that makes it visible: the link guard fired on the inner
    `]` and put an invisible character in the middle of an identifier — which is the
    exact defect this whole change set exists to remove, reintroduced one layer in.
    """
    out = md_text("see `matrix[0][1]` and `https://api.internal/v1`")
    assert "`matrix[0][1]`" in out
    assert "`https://api.internal/v1`" in out
    assert "​" not in out


def test_a_link_outside_a_span_is_still_broken():
    """The positive control: the guards still fire where markdown would parse them."""
    out = md_text("see [click](https://evil.example) and https://evil.example")
    assert "](" not in out
    assert "​" in out


def test_a_DOUBLE_backtick_span_reads_as_code_and_not_as_modifier_letters():
    """As it was posted: `ˋˋusage_rowsˋˋ liste olarak tutulunca…`. The model had
    written ``usage_rows`` — a double-backtick span, which CommonMark renders exactly as a
    single one — and only single runs were recognised, so both runs became U+02CB. 279
    comments on this repository carried it."""
    assert md_text("``usage_rows`` liste") == "`usage_rows` liste"
    # A BACKTICK INSIDE is the ambiguous case, and it stays the substitution's: this change
    # widens what counts as a span by exactly the unambiguous shape and no further.
    # EXACT OUTPUTS, because "no double run left" also holds for a renderer that turned the
    # ambiguous case into a span — the over-widening this test exists to refuse.
    assert md_text("x ``a `b` c`` y") == f"x {_SUB * 2}a `b` c{_SUB * 2} y"
    assert md_text("a ` b `` c") == f"a {_SUB} b {_SUB * 2} c"
