"""The mechanical half of trusting a translation: did every literal survive?

Nothing here reads meaning. It asks one question a model cannot be trusted to answer
about itself — is every symbol the source field named still present, character for
character — and answers it over the text alone.

ASYMMETRIC ON PURPOSE. A false positive refuses a good translation and costs the
language; a false negative publishes a claim about `hepsiniSil` when the code says
`deleteMany`. So the detector is broad and refusal is cheap.
"""
from __future__ import annotations

import re
import unicodedata

#: Inline code the model was told to write. The cheapest literal to detect and the one
#: a translator is most likely to preserve — and 33.59% blind on its own, measured over
#: 6,022 published findings.
_BACKTICKED = re.compile(r"`([^`\n]+)`")

#: 🔴 WHAT THE PAIRING HANDS OVER IS NOT ALWAYS CODE. `_BACKTICKED` pairs backticks in order, so a claim
#: that quotes code holding backticks of its own between single ones — finding 2aad24, live on a
#: customer's pull request on 2026-11-04 — pairs the END of one span with the START of the next from
#: there on, and the English between them arrives as a "literal": `. The ` and a 21-word passage. The
#: translator translated that English, as it should, and a critical finding reached its reader in English
#: under "çevrilemedi"; the next round's f48487 went the same way. `_a_passage` sets such a span aside;
#: these three are its parts.
#:
#: A full stop, whitespace and a capital letter: one sentence ending and the next beginning. The letter
#: is read with `str.isupper`, so a sentence opening on `İ` or `Ü` is one too.
_SENTENCE_BREAK = re.compile(r"\.\s+(\w)")
#: More words than this in one span is a passage.
_PASSAGE_WORDS = 12
#: Backticks that face AWAY from what they hold: whitespace just inside the opening one, behind at most
#: two marks that CLOSE what came before (`. The `, `'. The`), or just inside the closing one, before at
#: most one that OPENS what comes next (` (`). That is the shape of the text BETWEEN two spans, which is
#: what a shifted pairing hands over. The marks are named and counted, because code ends on ` })` and on
#: an empty string ` ''` without facing anywhere.
_FACING_OUT = re.compile(r"""^[.,;:!?)'"]{0,2}\s|\s[(\['"]?$""")


def _a_passage(span: str) -> bool:
    """Whether a backticked span is a passage of the sentence that the pairing handed over, and no
    literal: its backticks face away from it (`_FACING_OUT`) AND it reads as prose — a sentence break
    (`_SENTENCE_BREAK`) or more than `_PASSAGE_WORDS` words.

    🔴 BOTH, BECAUSE EITHER ALONE TAKES CODE FOR PROSE. Measured at $0 over 135,188 distinct stored finding
    texts on 2026-11-06: a sentence break alone set aside 126 spans and a word count alone 329, most of them
    code a translation must keep — `INSERT ... SELECT ... WHERE NOT EXISTS`, a compiler's two-sentence error
    message, the 14-word `new InsightsBookingService({ … })`. Facing out as well, 39, each read by hand and
    each English between two spans. "Its line's backticks do not pair" (an odd count) took 466, most of them
    names (`ValueError`, `getCalendar()`): which backtick is the stray is what the line does not say.
    """
    return bool(_FACING_OUT.search(span)) and (
        any(m.group(1).isupper() for m in _SENTENCE_BREAK.finditer(span))
        or len(span.split()) > _PASSAGE_WORDS)


#: Code SHAPE, for the symbol a model wrote bare. Anchored at word boundaries so a
#: sentence's ordinary words cannot match: a dotted or slashed path, `snake_case`,
#: `camelCase`, and a call with parentheses. This is what takes the blindness from
#: 33.59% to 1.08%.
#: 🔴 A SLASH IS PROSE UNTIL IT LOOKS LIKE A PATH. The second paid run refused 50 of 300
#: translations and every literal in them was an English word pair — `key/value`,
#: `start/end`, `implement/delete`, `retry/dead`, `emails/SMS` — which a translator is
#: right to rewrite. So a slashed token counts as code only with a file suffix or three
#: segments, and `src/diffox/harness/report.py` still does.
#:
#: 🔴 EVERY SEGMENT NEEDS TWO CHARACTERS, and that clause is the whole difference
#: between a symbol and an English abbreviation. Measured on a paid run of 300 real
#: findings: `I/O` matched the path branch and `e.g` matched the dotted one, and between
#: them they refused a large share of 158 refusals — translations a human would call
#: correct, of prose a translator is RIGHT to rewrite (`G/Ç`, `örn.`). A gate that
#: refuses half of everything is a gate nobody turns on, and the "a false positive only
#: costs the language" argument holds at a few per cent, not at fifty.
_CODE_SHAPED = re.compile(
    r"(?<![\w`])("
    # MOST SPECIFIC FIRST, because `re` takes the first branch that matches and the
    # order was wrong once: the three-segment branch matched `src/diffox/harness/
    # report` and stopped, dropping the `.py` a translator is exactly as likely to
    # mangle as the rest of the path.
    r"[A-Za-z_][\w.-]*(?:/[\w.-]+)+\.\w{2,}"            # a path with a file suffix
    r"|[A-Za-z_]\w*(?:/\w{2,}){2,}"                    # a path: three segments or more
    r"|[A-Za-z_]\w*(?:\.\w{2,})+"                      # dotted: a suffix or a member
    r"|[a-z]+_[a-z_0-9]+"                             # snake_case
    r"|[a-z]+[A-Z]\w*"                                # camelCase
    r"|[A-Za-z_]\w*\(\)"                              # a call
    # 🔴 PASCALCASE WAS INVISIBLE, and it is how C#, Java and TypeScript name every type: `CheckDeviceAsync`,
    # `PlatformNotSupportedException` and `HTTPClient` were protected by nothing, so a translation that bent them
    # passed. Measured 2026-10-28: replayed over the stored English and Turkish field pairs, these two branches
    # change 6 verdicts in 5,745, and each is a translation that dropped a name. AFTER THE CALL, so `Foo()` keeps
    # its parentheses.
    r"|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\w*"          # PascalCase: two capitalised humps or more
    # AN ACRONYM RUN INTO A WORD, with two lowercase letters after it: `HTTPClient`, `XMLHttpRequest`. Two and not
    # one, because a plural acronym (`PRs`, `URLs`, `NULLs`) is English a translator is right to inflect, and the
    # one-letter form refused exactly those on the same replay.
    r"|[A-Z]{2,}[a-z]{2,}\w*"                         # an acronym, then a word
    r")")

#: A number states a fact. A translation that moves one states a different fact and
#: nothing downstream would notice.
#: 🔴 IT MAY NOT SWALLOW THE PUNCTUATION AFTER IT. This read `\d[\d.,]*`, so "retries 4,
#: then gives up" yielded the literal `4,` — which no translation can contain unless it
#: keeps the English comma too. 60 of the 158 refusals on the paid run were this.
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")

#: THE SAME NUMBER, READ OFF THE TRANSLATION. The source side keeps `_NUMBER`'s lookbehind (a digit inside `v0.110`
#: or `utf8` is part of a name, which the symbol rules own); the translation side may not, because a language
#: writes a line number with a letter or a dot in front of it (`L419`, `s.419`, `satır 419`) and a translation that
#: carries the number has kept it. Only a digit or a digit-and-separator in front of it makes it part of ANOTHER
#: number (`1419` and `3.419` are not `419`).
#:
#: WHY IT MATTERS: a Turkish translation of "schema.sql lines 419-420" that wrote `L419-L420` or `s.419` was refused
#: for losing 419, because `_NUMBER`'s `(?<![\w.])` does not see a number after a letter or a dot. The disagreement
#: set between the two readings over every stored field pair is replayed, at $0, by
#: `tests/translate/test_the_number_gate_reads_a_prefixed_number.py`.
_NUMBER_IN_TRANSLATION = re.compile(r"(?<!\d)(?<!\d[.,])\d+(?:[.,]\d+)*")


def protected(text: str) -> set[str]:
    """Every literal that must survive a translation of `text`, verbatim.

    A backticked span is one unless the pairing handed it over as a passage (`_a_passage`), and the names
    INSIDE such a passage still are: the code-shape pass skips a name right after a backtick, which a
    passage's first word is.
    """
    found: set[str] = set()
    for m in _BACKTICKED.finditer(text or ""):
        if _a_passage(m.group(1)):
            found.update(name.group(1) for name in _CODE_SHAPED.finditer(m.group(1)))
        else:
            found.add(m.group(1))
    found.update(m.group(1) for m in _CODE_SHAPED.finditer(text or ""))
    found.update(m.group(0) for m in _NUMBER.finditer(text or ""))
    return found


#: The escapes a JSON string may carry (RFC 8259 §7), and the character a parser reads each as.
_JSON_ESCAPE = re.compile(r'\\(["\\/bfnrt]|u[0-9A-Fa-f]{4})')
_JSON_CHARACTER = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _parsed(literal: str) -> str:
    """`literal` as a JSON parser reads it when it stands unescaped inside a JSON string: every escape in
    it turned into the character it names, and nothing else touched (`\\d` is no JSON escape: it stays)."""
    return _JSON_ESCAPE.sub(lambda m: _JSON_CHARACTER.get(m.group(1)) or chr(int(m.group(1)[1:], 16)),
                            literal)


def _says_where_it_stood(parsed: str) -> bool:
    """Whether a literal's parsed form (`_parsed`) is one a translation does not write between backticks of its own
    accord, so that finding it there says the answer's parsing made it: it holds a CONTROL CHARACTER (`\\b \\f \\n
    \\r \\t`, a `\\u` below 0x20), or it STILL HOLDS A BACKSLASH AND IS TWO CHARACTERS OR MORE — the half of an
    escape a translator wrote once instead of twice: `\\\\n` read back as `\\n`, `\\\\d+` as `\\d+`, `C:\\\\Users` as
    `C:\\Users`. A quote, a slash or a letter alone (`\\"`, `\\/`, a `\\u` from 0x20 up), anything else with neither,
    and a lone backslash (`\\\\`) say nothing: an unrelated `"` or `\\` put back would become the lost literal, and
    the gate would pass a translation that lost it."""
    return any(ord(c) < 0x20 for c in parsed) or ("\\" in parsed and len(parsed) >= 2)


def with_backslash_literals(source: str, text: str) -> str:
    """`text` with each backslash literal of `source` put back where the translator's parsed answer holds
    it as the characters it names. Nothing else changes.

    🔴 THE ANSWER'S OWN PARSING TOOK THE LITERAL APART. Finding 03e646 (2026-11-04, a customer's pull
    request) quoted a literal shaped like `${ORTAK}\\n\\n` — a backslash and an `n`, twice; the name is
    invented here — and was refused for losing it. The translator answers in JSON, where a model that
    writes the span as it reads it writes `\\n`, and that IS a newline once parsed: the field reached the
    gate as `${ORTAK}` and two line breaks. Nothing was lost but a level of escaping, and the reader got
    English.

    The stored paid runs hold the same loss four times — one claim's `\\\\n` came back `\\n` in four Turkish
    runs of one seat, while another seat's German, Spanish, French and Turkish runs kept it — and those four
    are all this changes there.

    🔴 ONLY A PARSED FORM THAT SAYS WHERE IT STOOD (`_says_where_it_stood`): a control character, or a
    backslash in two characters or more. A quote, a slash, a letter or a lone backslash is a span a
    translation writes between backticks of its own accord, and the lost `\\"` put back over an unrelated `"`
    would pass a translation that lost the literal (the whole-branch review, 2026-11-06). The guard moves no
    stored verdict: `test_over_the_stored_pairs_the_two_rules_move_only_the_verdicts_judged` replays both.

    ONLY INSIDE BACKTICKS, AND ONLY A LITERAL THE SOURCE WROTE ONE WAY. A backslash literal is always a
    backticked span (no code shape or number holds one), and its backticks are what say where it stood: a
    newline the translator wrote between two paragraphs is a newline. A span the source ALSO wrote in its
    parsed form is the source's own literal, and is left as it is. A literal truly gone is still refused
    by `check`.
    """
    if not isinstance(text, str) or "\\" not in (source or ""):
        return text
    for literal in sorted(protected(source)):
        parsed = _parsed(literal)
        if (parsed == literal or "`" in parsed or f"`{parsed}`" in source
                or not _says_where_it_stood(parsed)):
            continue
        text = text.replace(f"`{parsed}`", f"`{literal}`")
    return text


#: A thousands GROUP and nothing else: one to three digits, then repeated groups of
#: exactly three behind the same separator. `1,000` and `1.000` are this; `1.5` is not,
#: and neither is `403`.
_THOUSANDS = re.compile(r"^\d{1,3}(?:([.,])\d{3})+$")


def _as_number(literal: str) -> "str | None":
    """A number in a form two languages can be compared in, or None if it is not one.

    🔴 THE SEPARATOR TOLERANCE MAY REACH A THOUSANDS GROUP AND NOTHING ELSE. This
    stripped `.` and `,` from every number, so `_digits("1.5")` was `"15"` and a timeout
    of 1.5 seconds could come back as 15 — a tenfold change, accepted by the gate whose
    whole job is that numbers do not move.

    So a thousands GROUP loses its separator (`1,000` and `1.000` are the same number
    written by two languages, which is measured noise), and every other number is
    compared as it was written.
    """
    if not _NUMBER.fullmatch(literal):
        return None
    if _THOUSANDS.match(literal):
        return literal.replace(",", "").replace(".", "")
    return literal


#: Letters, then digits, then letters, inside ONE word: "kapsaml0n1yor", "de1fil", "hi0d".
#: `\w*` takes the rest of the word so the reason names the whole token; `\b` is
#: Unicode-aware, so "ğ" and "ı" are letters here.
_DIGIT_IN_WORD = re.compile(r"\b[^\W\d_]+\d+[^\W\d_]+\w*\b")


def digits_where_letters_should_be(source: str, text: str) -> list[str]:
    """Why `text` may not stand as a rendering of `source`: a word with a digit inside it
    that the source never had. Empty means nothing of the kind.

    🔴 THE SEAT MANGLES NON-ASCII LETTERS, SOMETIMES, FOR A WHOLE ANSWER. Measured on
    2026-09-06 against the seat `Settings.reader_model` then named: eight held findings of our own
    reviews translated to Turkish in chunks of two — two rows of one call came back as
    "kapsaml0n1yor … de1fil … y1z" and "c1mlesini hi0d" (for "kapsanıyor … değil …
    yüzden", "cümlesini hiç"), the other six clean; the same two rows asked again came
    back clean. The native-reader reports carried the same fingerprints in the model's
    own suggestions ("l3nea", "revisi93n", "F44D" for 👍). Every gate before this one
    reads LITERALS — backticks, numbers, code-shaped names — and a plain word with a
    digit in it is none of those, so the mangled Turkish passed straight to the reader.

    A word the source itself carries is allowed ("utf8mb4", "sha256sum", "b2b" travel
    from the finding into its translation); a word with digits only at the end
    ("python3", "arm64", "v2") is not a mangled letter and is not matched.
    """
    have = source or ""
    return [f"`{word}` has a digit where a letter should be and the source never had it: "
            f"the seat mangled a character"
            for word in dict.fromkeys(_DIGIT_IN_WORD.findall(text or ""))
            if word not in have]


#: The two control characters a translated FIELD legitimately carries: a failure scenario
#: is multi-line prose and a fix may be indented. `\r` rides along because a CRLF is a
#: newline somebody's editor wrote, not a mangling.
_FORMAT_CONTROLS = frozenset("\n\t\r")


def control_characters(source: str, text: str) -> list[str]:
    """Why `text` may not stand as a rendering of `source`: a control character the source
    never had. Empty means nothing of the kind.

    🔴 THIS IS WHAT `digits_where_letters_should_be` COULD NOT SEE, and the two are one
    failure with two shapes. That gate's pattern is letters-digits-letters inside ONE
    word, and a control character is a NON-WORD character — so it is a word BOUNDARY. In
    `bo\x015fluk` the token after the boundary is `5fluk`, which begins with a digit and
    has no letters in front of it, and the pattern cannot match; the same text with the
    control character removed (`bo5fluk`) matches immediately.

    MEASURED ON A REAL PUBLISHED COMMENT. A pull request's own review reached a reader as
    "Yaln^_z bo^A5fluk i^E2feren lang" for "Yalnız boşluk içeren lang" — `ı` as a raw
    U+001F, `ş` as U+0001 then the literal "5f", `ç` as U+0005 then "2f" (the carets are
    GitHub rendering the raw bytes; `check` was handed the bytes and returned nothing).
    The mangling is a DRAW rather than a mapping: the same `ı` was recorded as `^S1` on an
    earlier run, which is why this refuses the CLASS and does not decode it.

    NOTHING IN A TRANSLATED SENTENCE HAS A USE FOR U+0001, so the rule is the whole of C0
    minus `_FORMAT_CONTROLS`, plus DEL and C1. The exceptions are NAMED rather than
    counted here: this sentence said "the two characters the FORMAT needs" while the set
    held three, and a later cleanup reconciling code to that prose would drop `\r` and
    start refusing every CRLF translation. And what the SOURCE already carries
    travels into the translation — the same rule its sibling lives under, because a
    control character in the ENGLISH is a defect of its own stage and refusing the
    translation for it would report the wrong one.
    """
    have = set(source or "")
    seen = {c for c in (text or "")
            if c not in _FORMAT_CONTROLS and c not in have
            and (ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F)}
    return [f"`U+{ord(c):04X}` is a control character the source never had: "
            f"the seat mangled a character"
            for c in sorted(seen, key=ord)]


#: Where the Greek block begins. Every letter before it — Basic Latin, Latin-1, the Latin
#: Extended blocks, IPA and the spacing modifiers — belongs to Latin-script writing.
_FIRST_OTHER_SCRIPT = 0x0370


def is_foreign_letter(c: str) -> bool:
    """Whether `c` is a letter of a writing system other than the Latin one every reader
    language is written in. `foreign_script` refuses by it and
    `test_the_RULES_PREMISE_every_reader_language_writes_in_latin_letters` asserts the
    premise by it — ONE predicate, because a test that re-derived it with a stricter set
    (the name alone, without `_FIRST_OTHER_SCRIPT`) would fail on a Spanish `1.º` the gate
    accepts.
    """
    return (ord(c) >= _FIRST_OTHER_SCRIPT and unicodedata.category(c).startswith("L")
            and "LATIN" not in unicodedata.name(c, ""))


def foreign_script(source: str, text: str) -> list[str]:
    """Why `text` may not stand as a rendering of `source`: a LETTER from another writing
    system that the source never had. Empty means nothing of the kind.

    🔴 THE THIRD SHAPE, AND IT REACHED A READER. A published summary printed a held
    finding as `…system` 정규식 değil, …` — the finder switched to Korean for one word
    ("regular expression") in a Turkish sentence. It is the same failure as the other two,
    a seat producing a character the sentence has no use for, and neither of them could
    see it: Hangul is not a control character and has no digits in it.

    NO PER-LANGUAGE TABLE, BECAUSE EVERY READER LANGUAGE IS WRITTEN IN LATIN LETTERS —
    and that is a property of `comment.i18n.TABLES`, so it is asserted over them
    (`test_the_RULES_PREMISE_every_reader_language_writes_in_latin_letters`) rather than
    stated here. A letter is Latin when its Unicode name says so, which covers `ş`, `ı`,
    `ß`, `œ` and `ñ` without naming them — OR when it sits below `_FIRST_OTHER_SCRIPT`.

    🔴 THE NAME ALONE REFUSED SPANISH. `ª` and `º` — the ordinals of `1.º` and `2.ª`, in
    two of the six reader languages — and the micro sign of `5 µs` are Latin-1 letters
    whose Unicode names do not say LATIN, and so are 37 modifier letters. Measured by
    scanning the Latin blocks before this shipped; a hand list of them would be the next
    omission, so the boundary is Unicode's own: everything before the Greek block is
    Latin-script writing.

    ONLY LETTERS, AND ONLY NEW ONES. Symbols, arrows and emoji are not letters and pass.
    What the SOURCE already carries travels, for `control_characters`' reason: a review of
    a Korean application quotes Korean, and the English claim quotes it too.
    """
    have = set(source or "")
    seen = {c for c in (text or "") if c not in have and is_foreign_letter(c)}
    return [f"`{c}` (U+{ord(c):04X}) is a letter from another writing system that the "
            f"source never had: the seat switched language mid-sentence"
            for c in sorted(seen, key=ord)]


#: A letter, but not a spacing modifier letter: early comments wrote `ˋ` (U+02CB) where a backtick belonged,
#: and as a "letter" it joined `ˋ'en'ˋ` into one word with two apostrophes.
_LETTER = r"[^\W\d_\u02b0-\u02ff]"
_WORD_START = r"(?:(?<=\s)|^)"

#: An apostrophe standing where a letter was, in the three shapes one review's four titles showed, each
#: narrowed by what the bot's 4,781 inline comments on this repository flagged that was written correctly:
#:
#: 1. opening a word ("kural 'elişiyor") — unless an apostrophe follows on the line (a quote closes, so
#:    "'pending' etiketi" passes) or an ellipsis does (a quote the text was cut inside lost its close:
#:    "'the lock costs nothing until …");
#: 2. twice inside one run of letters with letters after the second ("d'nd'r'yor") — a closing quote is not
#:    a letter, so "message'ıdır'" and "b'x'" pass;
#: 3. after a single lowercase letter that opens a word ("g'n", "i'eriyor") — unless a closing quote follows
#:    on the line, which makes it a quoted literal ("b'not json at all'", "f'href=…'"), or what follows the
#:    apostrophe is a Turkish suffix, which makes the letter a name ("arm b'nin").
#:
#: A word opens after whitespace or at the start, so the suffix Turkish writes after code, a number or a
#: capitalised name ("`x`'te", "#942'nin", "PR'ı", "A'nın") is never matched. Narrowed, the same scan flags
#: five lines, every one a real mangling: those four titles and one more comment's "i'cin".
_APOSTROPHE_SHAPES = (
    re.compile(_WORD_START + rf"'{_LETTER}+(?![^\n]*['…])"),
    re.compile(rf"{_LETTER}+'{_LETTER}+'{_LETTER}+"),
    re.compile(_WORD_START + rf"(?=[a-zçğıöşü]')({_LETTER})'({_LETTER}+)(?![^\n]*'(?!{_LETTER}))"),
)
#: What Turkish writes after an apostrophe on a name: case, plural, copula and relative endings, one or two
#: deep ("b'nin", "x'in", "A'daki"). The third shape's remainder is a stem cut short instead ("g'n" for gün).
_SUFFIXES = frozenset("""a e ı i u ü ya ye yı yi yu yü da de ta te dan den tan ten ın in un ün nın nin nun nün
la le yla yle lar ler dır dir dur dür tır tir tur tür daki deki taki teki ki na ne nı ni nu nü nda nde ndan nden
ndaki ndeki dı di du dü ydı ydi ydu ydü sı si su sü""".split())


def _a_suffix(rest: str) -> bool:
    rest = rest.lower()
    return rest in _SUFFIXES or any(rest.startswith(s) and rest[len(s):] in _SUFFIXES for s in _SUFFIXES)


def apostrophes_where_letters_should_be(source: str, text: str) -> list[str]:
    """Why `text` may not stand as a rendering of `source`: an apostrophe where a letter should be, in a word
    the source never had. Empty means nothing of the kind.

    🔴 THE FOURTH SHAPE, AND IT REACHED A READER. One review's single title call answered all four titles
    with ç, ö and ü written as `'` while ı survived — "kural 'elişiyor", "g'n altında None d'nd'r'yor" — and
    the three shapes above passed every one. The model's answer, not the code's: the same path writes the
    letters intact from any encoding.

    TURKISH ONLY, and `mangled` is where that is decided: French and Italian elide with the third shape
    exactly ("l'état", "d'accord", "un'altra"), and the measured failure is Turkish."""
    have = source or ""
    found = dict.fromkeys(
        m.group(0) for i, shape in enumerate(_APOSTROPHE_SHAPES) for m in shape.finditer(text or "")
        if not (i == 2 and _a_suffix(m.group(2))))
    return [f"`{word}` has an apostrophe where a letter should be and the source never had it: "
            f"the seat mangled a character" for word in found if word not in have]


def _turkish(lang: "str | None") -> bool:
    return (lang or "").strip().lower().split("-")[0] == "tr"


def mangled(source: str, text: str, *, lang: "str | None" = None) -> list[str]:
    """Why `text` may not stand as a rendering of `source`: THE SEAT MANGLED A CHARACTER,
    in any of its four shapes — a digit where a letter should be, a control character,
    a letter from another writing system, and, in Turkish text only (`lang`), an apostrophe
    where a letter should be. Empty means none is present.

    ONE DERIVATION FOR ONE FAILURE. `digits_where_letters_should_be` and
    `control_characters` are two patterns over one defect — a control character is a word
    boundary, so `bo\x015fluk` matches no letters-digits-letters pattern and the same text
    without it (`bo5fluk`) matches immediately. Every caller wants both, and reaching for
    them by hand is what put `titles` and `check` on different sets for a release: the
    comment at that call site names the cost, and the reader path then shipped with
    NEITHER of them, which is how `kontrol\x000fcnden` reached a customer.

    So the shapes are named here once and the callers ask for all of them — which is what
    let the third (`foreign_script`) reach every caller in one line. `CLAUDE.md`:
    where the same derivation is written by hand in several places, the duplication IS the
    defect — collapse it.
    """
    return (digits_where_letters_should_be(source, text)
            + control_characters(source, text)
            + foreign_script(source, text)
            + (apostrophes_where_letters_should_be(source, text) if _turkish(lang) else []))


def unchanged(source: str, text: str) -> bool:
    """Whether `text` is `source` handed back: the same words once whitespace, case and a
    closing full stop are set aside.

    🔴 THE GATE BELOW ASKS WHAT A TRANSLATION LOST AND NEVER WHETHER THERE WAS ONE, so the
    English handed back unchanged keeps every literal and passes it. One review's second
    round journalled `translation lang=tr attempted=3 translated=3 refused=0` over two
    English bodies, published under Turkish titles with no `x.untranslated` beside them. The
    change line had refused exactly this since it was written ("came back untranslated"),
    and the title stage refused a title that is the claim again — each with its own copy
    of this comparison and the field translator with none. ONE COMPARISON, every caller.

    NOT INSIDE `check`, because `fix/synth` calls that over code patches, where a line
    handed back unchanged is not a failure at all. Each caller decides which of its fields
    must come back in other words (`translate/fields.PROSE` for a finding's).
    """
    def flat(value) -> str:
        return " ".join(str(value or "").split()).strip().rstrip(".").lower()
    return flat(text) == flat(source)


def echoed(source: str, text: str, *, already_in_language) -> bool:
    """Whether `text` is `source` handed back WITHOUT a translation: unchanged, and the
    source was not already in the reader's language. Only `already_in_language is True`
    lets an unchanged answer stand — false, absent or anything looser is not the evidence.

    ONE PREDICATE FOR BOTH STAGES THAT ASK IT, AND EACH BRINGS ITS OWN EVIDENCE. The change
    line's seat is ASKED whether its sentence was already in the reader's language and
    answers a boolean (`comment/change_line.prompt`); the field translator is asked no such
    thing, so its evidence is read off the source (`already_in_language` below). Asking the
    field seat too would put "return it unchanged" into a paid prompt whose measured
    failure is returning things unchanged.
    """
    return unchanged(source, text) and already_in_language is not True


#: Backtick spans are code, not words of the sentence.
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_EDGE_PUNCTUATION = ".,;:!?()[]{}\"'«»…"


def words(text: str) -> list[str]:
    """The words of `text` as a sentence has them, lower-cased: backtick spans dropped, the
    punctuation around a token taken off, and only tokens made of letters and nothing else —
    so "N/A", `retry_count`, "e.g." and "403" are no words. "İ" is lowered to "i" first,
    because Python lowers it to "i" plus a combining dot, which is not a letter."""
    out = []
    for token in _CODE_SPAN.sub(" ", text or "").split():
        token = token.strip(_EDGE_PUNCTUATION).replace("İ", "i").lower()
        if token and token.isalpha():
            out.append(token)
    return out


#: The grammar words of each reader language — articles, conjunctions, prepositions, the
#: copula, negation — leaving out every word another of these languages also writes as a
#: word ("a", "in", "no", "per", "var", "her", "come", "was"), and the letters only that
#: language's writing has. What they answer is narrow: is this text written in the reader's
#: language rather than in English?
_GRAMMAR_WORDS = {
    "en": frozenset("""the is are was were be been and or not to of for with that this it its when
        if as by from but which does do never only than then there will has have can cannot
        should would on at so into because without""".split()),
    "tr": frozenset("""bir ve bu şu için ile değil da de ki olarak olan ama ancak veya daha gibi hiç
        yok sonra önce kadar ise göre yerine eğer çünkü hem tüm bütün mı mi mu mü ne""".split()),
    "de": frozenset("""der die das und ist nicht ein eine einen einem dem den des zu mit von für auf
        wird werden sich auch im wenn oder aber kein keine sind wurde bei nach nur noch als wie
        dass""".split()),
    "fr": frozenset("""le la les est une un des du de et pas que qui pour dans sur ne au aux avec
        sont ce cette il elle ou mais lorsque quand être sans""".split()),
    "es": frozenset("""el la los las es una un que por para del al con se lo su sus como pero cuando
        está son sin de en""".split()),
    "it": frozenset("""il la le lo gli è una un che non di del della dei con si da al alla ma se
        quando sono senza anche nel nella questo questa""".split()),
}
_OWN_LETTERS = {"tr": frozenset("çğıöşü"), "de": frozenset("äöüß"),
                "fr": frozenset("àâçéèêëîïôûùœ"), "es": frozenset("ñáéíóú"),
                "it": frozenset("àèéìòù")}


def already_in_language(text: str, lang: "str | None") -> bool:
    """Whether `text` reads as written in `lang` rather than in English: at least two of its
    words carry that language's grammar or letters, and more of them than carry English
    grammar. False for English, for an unknown language, and whenever the text does not say.

    🔴 IT FAILS CLOSED, BECAUSE ITS MISTAKES COST UNEQUALLY. Calling English text Turkish lets
    an echo through as a translation — the defect this exists beside; calling a short
    Turkish text English refuses it and the reader is told it was not translated, which is
    what happened to every finding before this. So it says True only on evidence.

    MEASURED AT $0 ON 2026-10-22, both directions. Over 94,628 distinct stored claims and
    failure scenarios (the engine's English) it read two as a reader language, one German
    and one Spanish, and both are English claims ABOUT a word of that language. Over the
    stored paid translations it read as written in their language 1492 of 1493 Turkish
    texts (the miss is the fragment "idp-alias-"), 199 of 200 German, 200 of 200 French and
    200 of 200 Spanish. No Italian text is stored, so the Italian row is unmeasured.
    """
    code = (lang or "").strip().lower().split("-")[0]
    if code not in _OWN_LETTERS:
        return False
    found = words(text)
    own = sum(1 for w in found if w in _GRAMMAR_WORDS[code] or _OWN_LETTERS[code] & set(w))
    english = sum(1 for w in found if w in _GRAMMAR_WORDS["en"])
    return own >= 2 and own > english


def another_language(text: str, lang: "str | None") -> "str | None":
    """The reader language `text` reads as when it does not read as `lang`, or `None`.

    🔴 THE SEAT ANSWERED IN ANOTHER LANGUAGE, AND NOTHING SAW IT. A lite review (2026-10-23)
    put an ITALIAN claim under a Turkish title for a Turkish reader. The text was not the
    source unchanged, so `echoed` let it through. It was written in Latin letters, so
    `foreign_script` let it through too. Measured the same day on Haiku over the 39 English
    claims lite wrote on 8 of this repository's pull requests, in two draws: the prompt as
    it stood answered four, then two, in Russian, and one each time in a mix of French and
    Spanish. The Russian was refused for its letters. The mix was refused only because its
    French elisions (`n'est`, `d'autres`) tripped Turkish's apostrophe rule. The Italian
    claim had no such elision, which is why nothing stopped it.

    BOTH HALVES, SO A TRANSLATION THAT QUOTES ANOTHER LANGUAGE STANDS: a Turkish sentence
    about a Spanish string reads as Turkish as well, and is not refused for the quote.
    `already_in_language` is the one reading of "written in", and it fails closed, so this
    names a language only on evidence. An unknown `lang` names none."""
    code = (lang or "").strip().lower().split("-")[0]
    if code not in _OWN_LETTERS or already_in_language(text, code):
        return None
    # THE ONE WITH THE MOST EVIDENCE, NOT THE FIRST: the Romance languages share short words ("la", "le", "un"), and
    # the Italian claim above reads as French as well — named by table order, the refusal called it French.
    found = words(text)
    readings = [(sum(1 for w in found if w in _GRAMMAR_WORDS[other] or _OWN_LETTERS[other] & set(w)), other)
                for other in _OWN_LETTERS if other != code and already_in_language(text, other)]
    return max(readings)[1] if readings else None


#: A label naming a translation, in English and in each reader language's own word order:
#: "Translation:", "Turkish translation:", "Türkçe çeviri:", "Deutsche Übersetzung:",
#: "Traduction française :", "Traducción al español:", "Traduzione italiana:". A WHOLE LABEL
#: OR NOTHING, ending in its colon — so "Çeviri anahtarı eksik:" (a claim ABOUT a
#: translation key) and "Bu fonksiyonda iki sorun var:" are content and stay.
_LABEL_WORDS = (
    "translation",
    *(f"{name} translation" for name in ("english", "turkish", "german", "french",
                                         "spanish", "italian")),
    "çeviri", "türkçe çeviri", "türkçe çevirisi", "türkçeye çeviri",
    "übersetzung", "deutsche übersetzung", "übersetzung ins deutsche",
    "traduction", "traduction française", "traduction en français",
    "traducción", "traducción al español", "traducción española",
    "traduzione", "traduzione italiana", "traduzione in italiano",
)
_LABEL = re.compile(
    r"\s*(?P<label>(?:"
    + "|".join(r"\s+".join(map(re.escape, words.split())) for words in _LABEL_WORDS)
    # French writes a space before the colon ("Traduction :").
    + r")[ \t]*:)\s*",
    re.IGNORECASE)


def without_label(source: str, text: str) -> "tuple[str, str | None]":
    """`text` without a leading label naming a translation, and the label, or None.

    🔴 THE SEAT ANNOUNCED ITS ANSWER, AND THE READER READ THE ANNOUNCEMENT. Two inline
    comments of one review opened their claims with "Türkçe çeviri: " — the translator's
    preamble, published as the first words of the finding. `check` asks what a
    translation LOST, so a label it ADDED passed: every literal was still there.

    ONLY AT THE START, ONLY A WHOLE LABEL FROM `_LABEL_WORDS`, AND NEVER WHEN THE SOURCE
    OPENS WITH ONE ITSELF — an English claim that begins "Translation:" is translated
    faithfully by one that begins "Çeviri:". What follows the colon is kept whole; this
    takes the label off and nothing else.
    """
    found = _LABEL.match(text or "")
    if found is None or _LABEL.match(source or ""):
        return text, None
    return text[found.end():], found.group("label")


_LOST_NUMBER = "the number `{}` is in the source and no number in the translation matches it"
_LOST_SYMBOL = "`{}` is in the source and not in the translation"


def is_lost_literal_reason(reason: str) -> bool:
    """Whether `reason` is one of `check`'s two "this literal went missing" sentences — so a record that names
    the literals itself (`Translated.lost`) can leave those sentences out and keep every other reason."""
    return ((reason.startswith("the number `") and reason.endswith("no number in the translation matches it"))
            or (reason.startswith("`") and reason.endswith("is in the source and not in the translation")))


def _lost_literals(source: str, translated: str) -> "list[tuple[str, str]]":
    """`[(literal, reason)]` for every literal of `source` the translation does not keep, in a stable order.

    ONE DERIVATION FOR TWO READERS. `check` turns the pairs into its reasons, and `translate/restore` asks the same
    question of ONE field and of ONE sentence of it, so those checks and the finding's gate cannot disagree about what
    "kept" means.

    🔴 A NUMBER IS COMPARED AGAINST THE TRANSLATION'S NUMBERS, NEVER AS A SUBSTRING.
    The substring test ran FIRST here, so `0` "survived" into a sentence saying 500 —
    `"0" in "500"` is true and the numeric comparison never ran. For `0` and `1` that
    is barely a check at all. Symbols keep the substring test, which is the right one
    for them: a name has to appear inside the text.
    """
    numbers = {n for n in (_as_number(m.group(0))
                           for m in _NUMBER_IN_TRANSLATION.finditer(translated or "")) if n}
    lost: "list[tuple[str, str]]" = []
    for literal in sorted(protected(source)):
        number = _as_number(literal)
        if number is not None:
            if number not in numbers:
                lost.append((literal, _LOST_NUMBER.format(literal)))
            continue
        if literal not in (translated or ""):
            lost.append((literal, _LOST_SYMBOL.format(literal)))
    return lost


def lost_literals(source: str, translated: str) -> "list[str]":
    """The literals of `source` that `translated` does not keep — what `check` would say about them, as the
    literals themselves, so a caller can name EVERY one and not only the first."""
    return [literal for literal, _reason in _lost_literals(source, translated)]


def ceiling_for(source: str, max_length: int) -> int:
    """The longest translation `check` accepts of `source`: the caller's lid or a margin over the source, whichever is
    larger (the reason is in `check`). ONE DERIVATION for two readers — `check` refuses past it and `translate/restore`
    asks a translator to tighten past it, and a second spelling of the margin is how they would come to disagree."""
    return max(max_length, int(len(source) * 1.3))


def check(source: str, translated: str, *, max_length: "int | None" = None,
          lang: "str | None" = None) -> list[str]:
    """Why this translation must be refused. Empty means accept.

    A LIST OF REASONS AND NOT A BOOLEAN, because the caller records why: a refusal that
    cannot say which literal went missing is a number in a report nobody can act on.

    `max_length` is the caller's, because only `claim` has a measured ceiling to sit
    under — published claims have a p90 of 394 characters, so 400 is the lid.
    """
    reasons: list[str] = []
    if max_length is not None:
        # 🔴 GROWTH, NOT LENGTH — and this was absolute until a dry run refused an
        # IDENTITY translation. Published claims have a p90 of 394 characters, so about
        # one finding in ten is already past a 400 lid in English; refusing those said
        # "something other than translation happened" about text nobody had touched
        # (measured: 2 of 20 in a dry run, at 3,456 and 851 characters). What the cap is
        # for is a translation that BALLOONED — a model that explained the finding instead
        # of translating it — so the ceiling is the lid OR a margin over the source,
        # whichever is larger. Turkish runs longer than English; the margin is what that
        # costs, and it is not a licence to double.
        ceiling = ceiling_for(source, max_length)
        if len(translated) > ceiling:
            reasons.append(
                f"the translation is {len(translated)} characters against a source of "
                f"{len(source)}, past the {ceiling} ceiling: something other than "
                f"translation happened")

    reasons.extend(reason for _literal, reason in _lost_literals(source, translated))
    other = another_language(translated, lang)
    if other is not None:
        reasons.append(f"the translation reads as `{other}` and not as `{lang}`: the seat answered in "
                       f"another language")
    # EVERY SHAPE OF ONE FAILURE, asked for together: a caller that ran some of them
    # would be a gate searching a smaller set than its sibling. `mangled` is where the
    # shapes are enumerated, so this function and every other caller move together.
    reasons.extend(mangled(source, translated, lang=lang))
    return reasons
