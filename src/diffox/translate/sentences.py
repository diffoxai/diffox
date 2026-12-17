"""Cutting a finding's field into the sentences a translator is asked about one by one.

WHY A FIELD IS CUT. Measured on Haiku 5.5 (2026-11-03, the reader seat's own path, 12 of the most literal-heavy
Turkish findings of the stored paid runs, 10 draws each, and finding a82b74 30 times): asked for a whole field,
the model dropped a whole sentence of a long one, and moved the claim's trailing "Fix: ..." sentence into the
schema's empty `fix` slot — where `fields.judge` never looks — so the claim lost `419`, `420` and the SQL span.
Today's call was refused on 30 of 120 and 14 of 29 draws; asked about one sentence at a time, and the sentence that
lost a literal asked once more, none was (0 of 120 and 0 of 30).

THE CUT IS CONSERVATIVE, AND "WHEN IN DOUBT, ONE ITEM" IS THE RULE. A cut through a literal would hand the translator
half of a backticked span, so a field that this cannot cut cleanly stays one item: an unbalanced backtick, a
parenthesis or a double quote left open, or a code fence (```), anywhere in the field. A boundary is a `.`, `!` or `?`
followed by whitespace and then an upper-case letter, a backtick or a double quote, found OUTSIDE backticks,
parentheses and quotes — and never after an abbreviation (`e.g.`, `i.e.`, `etc.`, ...), a single letter, a bare
number (`step 3. Then`), or a sentence shorter than `MIN_SENTENCE` characters.

THE SEPARATORS ARE KEPT, so `"".join(sentence + separator for ...) == field` for every field: what was between two
sentences (a space, a newline) goes back between their translations exactly as it was.

PURE AND STDLIB: no model, no I/O, so the property is held at $0 over every stored field (`tests/translate/`).
"""
from __future__ import annotations

import re

#: Words after which a full stop is not a sentence end.
ABBREVIATIONS = frozenset({
    "e.g", "i.e", "etc", "vs", "cf", "approx", "fig", "no", "st", "mr", "mrs", "dr", "inc", "ltd", "ex", "al",
    "resp", "incl", "esp",
})

#: A sentence shorter than this is not cut off ("No. Fix it" stays one). Measured as `split.py`'s.
MIN_SENTENCE = 8

_TERMINATOR = re.compile(r"[.!?]+(?=\s)")
_LAST_TOKEN = re.compile(r"(\S+)$")
_SINGLE_LETTER = re.compile(r"[a-z]\.?")
_BARE_NUMBER = re.compile(r"\d+")


def split(text: str) -> "list[tuple[str, str]]":
    """`[(sentence, separator_after)]`, with `"".join(s + sep) == text`. A field that cannot be cut cleanly is ONE
    item with an empty separator; an empty field is no items."""
    if not text:
        return []
    if "```" in text:
        return [(text, "")]
    n = len(text)
    cuts: "list[tuple[int, int, str]]" = []
    i = 0
    in_backticks = False
    depth = 0
    in_double = False
    in_single = False
    last = 0
    while i < n:
        c = text[i]
        if c == "`":
            in_backticks = not in_backticks
        elif not in_backticks:
            if c == "(":
                depth += 1
            elif c == ")":
                depth = depth - 1 if depth > 0 else depth
            elif c == '"':
                in_double = not in_double
            elif c == "'":
                # A single quote OPENS a quotation only after a space or an opening bracket and before a letter or
                # digit; an apostrophe (`v0.110'da`, `don't`) is not one.
                prev = text[i - 1] if i > 0 else " "
                nxt = text[i + 1] if i + 1 < n else " "
                if not in_single and (prev.isspace() or prev in "([\"") and nxt.isalnum():
                    in_single = True
                elif in_single and not nxt.isalnum():
                    in_single = False
            elif c in ".!?" and depth == 0 and not in_double and not in_single:
                found = _TERMINATOR.match(text, i)
                if found:
                    j = found.end()
                    k = j
                    while k < n and text[k].isspace():
                        k += 1
                    following = text[k] if k < n else ""
                    token_match = _LAST_TOKEN.search(text[last:i + 1]) if text[last:i + 1].strip() else None
                    token = token_match.group(1) if token_match else ""
                    word = token.strip("()[]\"'`*_").rstrip(".!?").lower()
                    ok = (following.isupper() or following in '`"') and k > j
                    if ok and (word in ABBREVIATIONS or _SINGLE_LETTER.fullmatch(word)
                               or _BARE_NUMBER.fullmatch(word) or token.lower().endswith(("e.g.", "i.e."))):
                        ok = False
                    if ok and len(text[last:j].strip()) < MIN_SENTENCE:
                        ok = False
                    if ok:
                        cuts.append((last, j, text[j:k]))
                        last = k
                        i = k
                        continue
        i += 1
    if in_backticks or depth != 0 or in_double:
        return [(text, "")]
    out = [(text[a:b], sep) for a, b, sep in cuts]
    out.append((text[last:], ""))
    return out
