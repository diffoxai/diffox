"""A C0 control character in a translation is a word boundary, and that blinded the one
gate written to catch a mangled letter.

🔴 MEASURED ON A REAL PUBLISHED COMMENT, not imagined. A review posted this to a reader
(the caret forms below are what GitHub renders the raw control bytes as):

    Yaln^_z bo^A5fluk i^E2feren lang, prompt i^E2finde bo^A5f dil ad^_yla …

for "Yalnız boşluk içeren lang, prompt içinde boş dil adıyla …" — so `ı` came back as a
raw U+001F, `ş` as U+0001 followed by the literal text "5f", and `ç` as U+0005 followed
by "2f". The seat's mangling is a DRAW and not a mapping: the same `ı` was recorded as
`^S1` on an earlier run.

THE MECHANISM. `_DIGIT_IN_WORD` is `\\b[^\\W\\d_]+\\d+[^\\W\\d_]+\\w*\\b` — letters, then
digits, then letters, inside ONE word. A control character is a non-word character, so it
is a word BOUNDARY: in `bo\\x015fluk` the token after the boundary is `5fluk`, which
begins with a digit and has no letters in front of it, and the pattern cannot match. The
same text with the control character removed (`bo5fluk`) matches immediately. So the
gate's own measured failure mode — "the seat mangles non-ASCII letters" — passed straight
through in the exact form the seat produces it.

Verified with `gate.check` over the published text BOTH ways before this was written: six
reasons for the caret form GitHub rendered, and zero for the raw form the gate actually
sees.
"""
from __future__ import annotations

from diffox.translate import gate

#: The published Turkish, reconstructed as the RAW bytes the gate is handed — GitHub
#: renders U+0001 as `^A`, so the comment body is not what `check` ever saw.
PUBLISHED_RAW = ("Yaln\x1fz bo\x015fluk i\x052feren lang, prompt i\x052finde bo\x015f "
                 "dil ad\x1fyla bir reader-field \x015femas\x1f olu\x015fturur.")
SOURCE = ("Whitespace-only lang produces a reader-field schema with an empty language "
          "name in the prompt.")


def test_the_word_gate_is_blind_to_a_mangling_that_carries_a_control_character():
    """The positive control for the whole file: the SAME mangling without the control
    characters is caught, so what follows is about the control character and not about
    the gate being weak in general."""
    without = PUBLISHED_RAW.replace("\x1f", "").replace("\x01", "").replace("\x05", "")
    assert gate.digits_where_letters_should_be(SOURCE, without), (
        "the sibling gate must catch the digit-in-word form, or this file proves nothing")
    # And with them, it sees nothing — which is why a separate reason is needed.
    assert gate.digits_where_letters_should_be(SOURCE, PUBLISHED_RAW) == []


def test_a_control_character_is_its_own_refusal():
    reasons = gate.control_characters(SOURCE, PUBLISHED_RAW)
    assert reasons, "the published text was refused by nothing"
    # NAMED, not counted: the funnel records reasons per field, and "a control character"
    # with no codepoint is a reason nobody can act on.
    joined = " ".join(reasons)
    for point in ("U+0001", "U+0005", "U+001F"):
        assert point in joined, f"{point} is in the text and not in the reasons"


def test_check_refuses_the_text_that_was_actually_published():
    """The whole point. `gate.check` is what `translate_fields._judge` calls, and it
    returned nothing for this text on 2026-09-08."""
    assert gate.check(SOURCE, PUBLISHED_RAW), "this exact text reached a reader"


def test_the_newline_and_tab_a_field_may_legitimately_carry_are_not_refused():
    """A failure scenario is multi-line prose and a fix may be indented, so the two
    control characters the FORMAT needs are not manglings. Everything else in C0 is:
    nothing in a translated sentence has a use for U+0001."""
    fine = "İki satır:\n\tbir girinti, ve bir `tab`."
    assert gate.control_characters("Two lines:\n\tan indent, and a `tab`.", fine) == []
    assert gate.control_characters("x", "a\rb") == [], "CR travels with CRLF"
    assert gate.control_characters("x", "a\x0bb"), "a vertical tab is not prose"


def test_DEL_and_C1_are_refused_too_because_a_partial_selector_is_a_partial_guard():
    """🔴 THIS RANGE SURVIVED ITS FIRST MUTATION. Deleting `0x7F <= ord(c) <= 0x9F` from
    the predicate broke no test, so the gate claimed to refuse control characters while
    half of them were unasserted — "a guard is as partial as its selector list".

    C1 is where a Latin-1 byte lands when it is decoded as one: a `ş` (U+015F) whose
    UTF-8 bytes were read singly gives U+00C5 and U+009F, and the second is a C1 control
    character. So this half of the range is the shape a MOJIBAKE takes, not a hypothetical."""
    for point in (0x7F, 0x80, 0x9F):
        char = chr(point)
        assert gate.control_characters("x", f"a{char}b"), f"U+{point:04X} accepted"
        assert f"U+{point:04X}" in " ".join(gate.control_characters("x", f"a{char}b"))
    # And U+00A0 is where C1 ends: a non-breaking space is punctuation somebody typed.
    assert gate.control_characters("x", "a\u00a0b") == [], "U+00A0 is not a control char"


def test_a_control_character_the_source_ITSELF_carries_is_not_the_seats_doing():
    """The same rule its sibling lives under: what the source already had travels into
    the translation. A control character in the ENGLISH is a defect of its own, and
    refusing the translation for it would report the wrong stage."""
    assert gate.control_characters("a\x01b", "ç\x01d") == []
    # But a SECOND one the source never had is still the seat's.
    assert gate.control_characters("a\x01b", "ç\x01d\x05e")


def test_BOTH_shapes_of_the_seats_mangling_are_refused_on_a_field_AND_on_a_title():
    """🔴 TWO CALLERS OF ONE GATE FAMILY, AND ONE OF THEM WAS SEARCHING LESS.

    `comment/titles` refuses a translated title on the same measured grounds — its own
    comment says "the same seat writes the titles, and mangles the same letters" — but it
    called only `digits_where_letters_should_be`, so a title carrying the control-character
    shape of that mangling passed while a field carrying it was refused. A title is the
    one line a reader meets first.

    🔴 THE NAME USED TO SAY "THE SAME SET" AND THAT WAS BROADER THAN THE BODY. The two do
    NOT search one set: `titles.check` never calls `gate.protected`, so a title that
    loses a backticked literal is not refused the way a field is — by design, since a
    title is a summary and not a rendering. What they must agree on is the SEAT'S
    MANGLING, in both shapes.

    🔴 AND THE FIXTURES USED TO PROVE IT BY ACCIDENT. They dropped `deleteMany`, so
    `gate.check` refused them for a MISSING PROTECTED LITERAL whatever the mangling gates
    did — deleting both of those gates left this test green, which is the regression it
    names. The fixtures now CARRY every literal the claim protects (`deleteMany` and the
    `3`), so the only thing left to refuse them for is the mangling itself.
    """
    from diffox.comment import titles

    claim = "The `deleteMany` call drops 3 rows"
    # EVERY PROTECTED LITERAL SURVIVES IN BOTH, and no code fence, so a title may carry
    # them too: `titles.check` refuses a fence and the identifier travels bare.
    shapes = {
        "control character": "deleteMany \x015fa\x1frmas\x1f 3 sat\x1fr\x1f bozuk",
        "digit in word": "deleteMany 3 sat1r1 d5f1r1yor bozuk",
    }
    for name, mangled in shapes.items():
        # 🔴 NO UNION. This read `<= set(_words(mangled)) | {"3", "deleteMany"}`, and the
        # right-hand side therefore contained both protected literals unconditionally —
        # a tautology, so a future edit that dropped one from a fixture would pass this
        # line and leave the catch to the missing-literal check below, while the prose
        # above claims this line already pins survival. Verified by running it against a
        # fixture with both literals removed: the union form answered True.
        assert gate.protected(claim) <= set(_words(mangled)), name
        field = gate.check(claim, mangled)
        assert field, f"a FIELD accepted the {name} shape"
        # AND FOR THE RIGHT REASON: no reason may be about a missing literal, or this
        # assertion is the protected-literal gate answering for the mangling gates.
        assert not [r for r in field if "in the source and not in the translation" in r], (
            f"the {name} fixture is refused for a lost literal, not for the mangling: "
            f"{field}")
        assert titles.check(claim, mangled), f"a TITLE accepted the {name} shape"

    # THE POSITIVE CONTROL, AND IT IS UNFILTERED. It used to keep only the digit and
    # control reasons, so a `titles.check` that refused EVERY input for some unrelated
    # reason satisfied both halves of this test. Clean Turkish that carries the claim's
    # literals must come back with NOTHING from either side — which also pins the title
    # rules this fixture has to satisfy: one line, no fence, 2-9 words, under 60
    # characters, and not the claim again.
    clean = "deleteMany 3 satırı düşürüyor"
    assert gate.check(claim, clean) == []
    assert titles.check(claim, clean) == []


def _words(text: str) -> list[str]:
    """The tokens a mangled fixture carries, for the literal-survival assertion above."""
    import re

    return re.findall(r"[\w.]+", text)
