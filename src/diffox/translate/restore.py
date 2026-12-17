"""What a translation of a finding is checked for BEFORE the gate judges it, and what a translator is asked when it fell
short — the pure half of `translate/fields`' repair path (the calls themselves are `fields`').

WHY A FIRST PASS IS NOT THE END. Measured on Haiku 5.5 (2026-11-03, the reader seat's own path, Turkish, the 12
findings of the stored paid runs with the most literals, ten draws each, and finding a82b74 thirty times):
today's call was refused on 30 of 120 and 14 of 29 draws. The cause of a82b74's "çevrilemedi" was not a lost
sentence. A row with no `fix` has an empty `fix` slot in the schema, and the model moved the claim's trailing "Fix: ..."
sentence into it; `fields.judge` reads only the fields a row carries, so the claim lost `419`, `420` and the SQL span.
The rest were a sentence dropped or condensed.

WHAT WAS DECIDED, AND WHY EACH PART IS THE SHAPE IT IS. Any change to the FIRST request (a fidelity sentence, one item
per field, one per sentence) made the Turkish measurably more dictionary-like in blind reads, so the first pass is
byte-identical to what it always was. Everything here happens AFTER it, only for the fields that fail, in this order:
the stray text goes back where it belongs (`fields`), the fields are checked (`gaps`), ONE repair call asks about the
failing fields with the specific gap named, and a field that still fails is asked about a sentence at a time
(`sentences`). Measured over the same draws, that left no literal missing and no length or ceiling failure at the end
(120 findings and 10 draws of a82b74); relocation alone rescued 4 of the 5 a82b74 refusals; the checks flagged 0 of 18
answers read by hand as complete and 6 of 6 read as condensed. Repaired fields are complete (12 of 12 against 1 of 12
on the first pass) and read somewhat stiffer, which is the price and was accepted.

PURE AND STDLIB, so the floors and the wording are held at $0. `fields.judge` stays the authority over what ships:
these checks decide what to ASK AGAIN, never what to publish.
"""
from __future__ import annotations

from diffox.translate import gate, sentences

#: A translation shorter than this fraction of its source, counted in characters that are not whitespace, left content
#: out. Measured with `LENGTH_FLOOR_MIN_SOURCE` and `SENTENCE_SLACK` below as ONE rule: it flagged none of the 18
#: answers read by hand as complete and all 6 read as condensed. A SHORT source is exempt: a field of a few words has
#: no room to be condensed, and Turkish compresses it by more than this on its own.
LENGTH_FLOOR = 0.75

#: The shortest source, in characters that are not whitespace, that `LENGTH_FLOOR` is asked of.
LENGTH_FLOOR_MIN_SOURCE = 80

#: How many sentences a translation may have fewer than its source, which has to have at least two. One fewer was the
#: first rule measured and its survivors were five faithful merges (Turkish joins two English sentences with a
#: connective); two fewer is the rule the later draws were run under, and it flagged no answer read as complete.
SENTENCE_SLACK = 2

#: One answer item of a repair or last-resort call: the key it was asked under and its text. A separate shape from the
#: first pass's, on purpose — it carries one FIELD (or one sentence) per item and not one finding.
ITEMS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "properties": {"k": {"type": "string"}, "text": {"type": "string"}},
        "required": ["k", "text"]}}},
    "required": ["items"],
}

# The instruction paragraph and the digits sentence, as measured. The Turkish examples stand only in Turkish: they were
# measured only there, and `0 tabanlı` in a German translation is the model being told what to write in Turkish.
_FIDELITY_HEAD = (
    "Translate every sentence and every parenthetical, including `(e.g. …)` and `Fix: …` clauses; never drop, merge or "
    "shorten one. Every number, line number and line range (`419-420`, `lines 12-14`), version (`v0.110`), file name "
    "and quoted error message must appear in the sentence that carries it, character for character and in the same "
    "form: no `L419`, no `419-20`, no spelled-out numbers, no added or removed punctuation inside it.")
_FIDELITY_SUFFIXES_TR = (
    "Turkish and other suffixes go after an apostrophe: `v0.110'da`, `schema.sql'deki`, `419'dan`.")
_FIDELITY_TAIL = (
    "Before answering, check that every backticked span and every number of the source is in your answer.")
_DIGITS_TR = ("Write every number as digits, as the source does: '4th' → '4.', '0-indexed' → '0 tabanlı', "
              "'2nd' → '2.'; never spell a number out.")
_DIGITS = "Write every number as digits, as the source does; never spell a number out."


def instructions(lang: str) -> str:
    """The fidelity paragraph and the digits sentence for a repair, in the form measured for `lang`."""
    turkish = (lang or "").strip().lower().split("-")[0] == "tr"
    parts = [_FIDELITY_HEAD] + ([_FIDELITY_SUFFIXES_TR] if turkish else []) + [
        _FIDELITY_TAIL, _DIGITS_TR if turkish else _DIGITS]
    return " ".join(parts)


def repair_system(head: str, lang: str) -> str:
    """The system turn of the ONE repair call: today's own opening sentences (`head`), the items shape, and the
    instructions."""
    return (head + " You are given several items, each one field of a finding, each with a key `k`; answer with one "
            "item per `k` you were given. " + instructions(lang))


def last_resort_system(head: str, lang: str) -> str:
    """The system turn of the last resort: the same, for items that are one SENTENCE of a field."""
    return (head + " You are given several items, each one sentence of a field, each with a key `k`; answer with one "
            "item per `k` you were given, translating each on its own, never merging, splitting, moving or dropping an "
            "item. " + instructions(lang))


def non_space(text: "str | None") -> int:
    """How many characters of `text` are not whitespace."""
    return len("".join((text or "").split()))


def sentence_count(text: "str | None") -> int:
    return len(sentences.split(text or ""))


def gaps(source: str, text, *, claim_limit: "int | None") -> dict:
    """What is wrong with `text` as the translation of the field `source`, as `{kind: detail}`; empty means nothing the
    repair path asks about.

    `empty` — no usable text; `literal` — the literals of `source` the text lost (`gate.lost_literals`, the gate's own
    question); `length` — `(characters kept, characters in the source)` under `LENGTH_FLOOR`; `sentences` —
    `(sentences in the text, in the source)` below the source's by more than `SENTENCE_SLACK`; `ceiling` —
    `(length, the lid)` past `gate.ceiling_for`, which only a field with a `claim_limit` has.
    """
    if not isinstance(text, str) or not text.strip():
        return {"empty": True}
    found: dict = {}
    # A LITERAL ONLY THE ANSWER'S PARSING TOOK IS NOT A GAP: `fields.judge` puts it back
    # (`gate.with_backslash_literals`), and a repair call would ask the translator for what it already wrote.
    lost = gate.lost_literals(source, gate.with_backslash_literals(source, text))
    if lost:
        found["literal"] = lost
    kept, had = non_space(text), non_space(source)
    if had >= LENGTH_FLOOR_MIN_SOURCE and kept < LENGTH_FLOOR * had:
        found["length"] = (kept, had)
    had_sentences = sentence_count(source)
    if had_sentences >= 2 and sentence_count(text) < had_sentences - SENTENCE_SLACK:
        found["sentences"] = (sentence_count(text), had_sentences)
    if claim_limit is not None and len(text) > gate.ceiling_for(source, claim_limit):
        found["ceiling"] = (len(text), gate.ceiling_for(source, claim_limit))
    return found


def note(key: str, source: str, previous, found: dict) -> str:
    """What the repair call is told about ONE failing field: the specific gap, the source's sentences when content was
    left out, the previous text, and the instruction to change only what is needed.

    LITERALS AND COUNTS ONLY ABOUT THE GAP, and the previous text because the model is asked to keep its wording: that
    text goes to the vendor in this call and nowhere else — it is not stored or journalled.
    """
    said = []
    if found.get("empty"):
        said.append(f"You gave no usable text for k={key}.")
    if "literal" in found:
        said.append(f"Your text for k={key} lost " + ", ".join(f"`{literal}`" for literal in found["literal"]) + ".")
    if "length" in found:
        said.append(f"Your text for k={key} is much shorter than the source ({found['length'][0]} characters against "
                    f"{found['length'][1]}); content was left out.")
    if "sentences" in found:
        said.append(f"Your text for k={key} has {found['sentences'][0]} sentences where the source has "
                    f"{found['sentences'][1]}; sentences were merged or dropped.")
    if "ceiling" in found:
        said.append(f"Your text for k={key} is longer than the limit ({found['ceiling'][0]} characters, at most "
                    f"{found['ceiling'][1]}); tighten it without dropping anything.")
    text = " ".join(said)
    if "length" in found or "sentences" in found:
        listed = " / ".join(f"({n + 1}) {sentence.strip()}" for n, (sentence, _sep) in enumerate(sentences.split(source)))
        text += f"\nThe source sentences are: {listed}"
    if isinstance(previous, str) and previous.strip():
        text += f"\nYour previous text was:\n{previous}"
    return (text + "\nKeep the wording of your previous translation and change only what is needed to restore what is "
            "missing; keep every literal exactly as written.")


def user_turn(items: list, *, notes: "list | None" = None, language_line: str = "") -> str:
    """The user turn: every item as `<s k="...">`, then the notes, then the language line when the review's seat has
    one (`fields._prompt`'s `language_last`)."""
    body = "\n".join(f'<s k="{key}">\n{text}\n</s>' for key, text in items)
    if notes:
        body += "\n\n" + "\n\n".join(notes)
    return body + language_line


def max_tokens_for(items: list) -> int:
    """The generation cap of one repair or last-resort call, thinking AND answer (`max_tokens` is shared under adaptive
    thinking). Sized from the characters asked about, with the room the measured calls needed: a production
    translation call once ran to its vendor ceiling with none."""
    chars = sum(len(text) for _key, text in items)
    return int((chars * 1.4 / 2.6 + 25 * len(items) + 100) * 2) + 3000


def by_key(answer, expected: set) -> dict:
    """`{key: text}` for the items of a repair answer that answer a key that was asked, the first one of each. Anything
    else — a key nobody asked, a repeated key, a text that is not a non-empty string, an answer that is not the shape —
    is not read, so a model that drops or invents an item changes nothing it was not asked about."""
    got: dict = {}
    if isinstance(answer, dict) and isinstance(answer.get("items"), list):
        for item in answer["items"]:
            if not isinstance(item, dict):
                continue
            key, text = item.get("k"), item.get("text")
            if key in expected and key not in got and isinstance(text, str) and text.strip():
                got[key] = text
    return got
