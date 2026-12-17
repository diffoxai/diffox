"""The finder's own reader-language text is gated, and a refusal falls back to English.

🔴 THIS SHIPPED AND A CUSTOMER READ IT. `comment/reader_language` was written on the
argument that no gate is needed because nobody re-wrote the text — "no gate runs over
text nobody re-wrote", in its own docstring and in `service/handler._translations`. The
release round falsified that on one of this repository's own pull requests, whose three
findings reached the reader as `kontrol\x000fcnden`, `i\x015flevi` and `adlar\x1fn\x1f`
for `kontrolünden`, `işlevi` and `adlarını` (review comment `3965832939`; the fixtures
below are those bytes).

WHY IT CANNOT BE OUR TRANSFORM, WHICH IS WHAT MADE THIS CHEAP TO FIND. The same comment
carried `Modül`, `düzeltme` and `açıklaması` intact beside the mangled ones. No
deterministic function of a character maps it to two different results in one string, and
every step of ours is one — so the bytes arrived mangled, from a provider whose escape
went wrong, and `llm/openrouter._loads` accepts raw control characters on purpose
(measured: it recovers 24% of one arm's calls). That leniency is not the defect and is not
touched here; publishing its output ungated is.

WHAT THE GATE IS. `translate/gate` already refuses this class in two shapes for the
translation stage and for titles, and the two shapes are ONE failure: a control character
is a word boundary, so `bo\x015fluk` matches no letters-digits-letters pattern. This file
asserts the reader path refuses BOTH and that the pair is ONE derivation — a third
hand-written copy of it is the duplication `CLAUDE.md` calls the defect, and the comment
at the `titles` call site predicted this exact round.
"""
from __future__ import annotations

from diffox.comment import reader_language, titles
from diffox.comment.fingerprint import SHORT
from diffox.translate import gate

#: THE REAL BYTES, off that pull request's own review. Not invented: `CLAUDE.md` requires
#: a fixture verified against a real artifact, and an imagined mangling proves the
#: author's idea of the defect. `\x00` is the NUL that `comment/untrusted.md_text` later
#: renders as U+FFFD — which is why a reader saw `kontrol�0fcnden` and not a gap.
MANGLED_CONTROL = "`_data_files()` kontrol\x000fcnden muaf tutuyor"
CLEAN_CONTROL = "`_data_files()` kontrolünden muaf tutuyor"
#: The digit-in-word shape of the SAME mangling, measured 2026-09-06 (`translate/gate`).
MANGLED_DIGITS = "bu bir kural de1fil"
SOURCE = "`_data_files()` exempts these names from the wheel check"


def _row(fid: str, *, published: bool, **reader) -> dict:
    finding = {"id": f"id-{fid}", "claim": SOURCE,
               "failure_scenario": "add `service/foo.bak` and watch it pass",
               "fix": "name the exception in the docstring",
               "claim_reader": CLEAN_CONTROL,
               "failure_scenario_reader": "`service/foo.bak` ekleyip geçtiğini gör",
               "fix_reader": "muafiyeti docstring'de adıyla söyle"}
    finding.update(reader)
    return {"fingerprint": f"{fid}0123456789abcdef"[:12], "published": published,
            "finding_id": f"id-{fid}", "finding": finding}


#: The endings each population can reach, written down ONCE for every assertion in this
#: file. A seventh one fails every `_sums` call and the journal test together, which is
#: the point: an author adding an ending has one place to come to and cannot be carried
#: past it by a funnel that agrees with itself.
PUBLISHED_ENDINGS = frozenset({"written", "missing", "collided", "refused", "unanchored"})


def _sums(funnel: dict, endings: frozenset) -> bool:
    """Is `funnel` made of exactly `endings`, and do they add up to its own `asked`?

    🔴 THE SUM ALONE CANNOT SEE A MISSING ENDING. Summing the funnel's own keys is what
    made this general enough for both populations — and it also made it blind: a funnel
    that DROPPED an ending whose value would have been `0` still adds up, so
    `_sums({"asked": 1, "written": 1, "missing": 0, "collided": 0, "refused": 0})`
    returns `True` with `unanchored` gone. The version before it read the endings by
    name and raised `KeyError` there, so generalising it traded one property for
    another.

    So MEMBERSHIP AND ARITHMETIC, both, and the caller says which population it holds.
    That is also what makes `_sums` a real check rather than a restatement: a payload
    agreeing with itself passes the sum and fails the set.
    """
    return set(funnel) == {"asked", *endings} and \
        sum(v for k, v in funnel.items() if k != "asked") == funnel["asked"]


def test_a_mangled_reader_claim_is_refused_and_the_funnel_names_the_ending():
    """The reader gets the English with its `†` rather than a word with a control
    character in it, and the record says which ending that was. `refused` is its own
    ending because the repair is not the repair `missing` names: the finder ANSWERED."""
    rows = [_row("a", published=True, claim_reader=MANGLED_CONTROL)]
    payload = reader_language.from_capture(rows, "tr")
    fid = rows[0]["fingerprint"][:SHORT]
    assert fid not in payload["translations"]
    assert payload["funnel"]["refused"] == 1
    assert payload["funnel"]["missing"] == 0, "the finder answered — this is not missing"
    assert _sums(payload["funnel"], PUBLISHED_ENDINGS), payload["funnel"]


def test_a_mangled_scenario_refuses_the_WHOLE_finding_and_not_just_its_own_field():
    """A comment whose claim is Turkish and whose scenario is English argues with itself
    — the reason the stage this replaces gated all-or-nothing per comment, and the reason
    `reader_language` already refuses a claim whose scenario is absent."""
    rows = [_row("a", published=True, failure_scenario_reader=MANGLED_CONTROL)]
    payload = reader_language.from_capture(rows, "tr")
    assert rows[0]["fingerprint"][:SHORT] not in payload["translations"]
    assert payload["funnel"]["refused"] == 1
    assert _sums(payload["funnel"], PUBLISHED_ENDINGS)


def test_a_mangled_fix_refuses_the_finding_too():
    """`fix_reader` is nullable in the domain, so an ABSENT one travels — but a PRESENT
    one that is mangled is the same defect on the same surface, and the reader meets it
    in the same comment."""
    rows = [_row("a", published=True, fix_reader=MANGLED_CONTROL)]
    payload = reader_language.from_capture(rows, "tr")
    assert rows[0]["fingerprint"][:SHORT] not in payload["translations"]
    assert payload["funnel"]["refused"] == 1


def test_a_mangled_neighbour_does_not_cost_a_clean_finding_its_turkish():
    """THE FLOOR, and the reason the refusal is per finding rather than per comment: a
    provider mangles SOME rows of an answer (six of eight came back clean when this was
    measured), so refusing the whole payload would spend every other finding's Turkish on
    one broken row."""
    rows = [_row("a", published=True, claim_reader=MANGLED_CONTROL),
            _row("b", published=True)]
    payload = reader_language.from_capture(rows, "tr")
    clean = rows[1]["fingerprint"][:SHORT]
    assert clean in payload["translations"]
    assert CLEAN_CONTROL in payload["translations"][clean]
    assert payload["funnel"] == {"asked": 2, "written": 1, "missing": 0,
                                 "collided": 0, "unanchored": 0, "refused": 1}


def test_the_digit_shape_of_the_same_mangling_is_refused_on_this_path_too():
    """One gate family, and a caller reaching for only one of its two shapes is the
    defect the `titles` call site names: a control character is a word boundary, so
    neither pattern sees what the other does."""
    rows = [_row("a", published=True, claim_reader=MANGLED_DIGITS)]
    payload = reader_language.from_capture(rows, "tr")
    assert rows[0]["fingerprint"][:SHORT] not in payload["translations"]
    assert payload["funnel"]["refused"] == 1


def test_a_control_character_the_english_already_carried_is_not_the_readers_defect():
    """THE POSITIVE CONTROL AND THE GATE'S OWN EXCEPTION IN ONE. A control character in
    the SOURCE is a defect of the stage that wrote the English, and refusing the reader's
    text for it would report the wrong one. Without this the test above would pass for a
    gate that refuses every row."""
    rows = [_row("a", published=True,
                 claim="exempt\x00ed names", claim_reader="muaf\x00 adlar",
                 failure_scenario_reader="çağır", fix_reader=None)]
    payload = reader_language.from_capture(rows, "tr")
    assert rows[0]["fingerprint"][:SHORT] in payload["translations"]
    assert payload["funnel"]["refused"] == 0


def test_the_mangling_pair_is_ONE_derivation_and_both_surfaces_refuse_one_string():
    """A THIRD HAND-WRITTEN COPY OF THE PAIR IS THE DUPLICATION, not the fix. `titles`
    reached for the two gates by hand and the comment there says what that cost: one gate
    family, two callers, two different sets. This drives BOTH surfaces with one string
    and asserts they agree, which is the property a shared derivation has and two copies
    only have until someone edits one."""
    assert gate.mangled(SOURCE, MANGLED_CONTROL), "the pair must refuse the control shape"
    assert gate.mangled(SOURCE, MANGLED_DIGITS), "and the digit shape"
    assert gate.mangled(SOURCE, CLEAN_CONTROL) == [], "and accept the clean text"
    # THE TITLE SURFACE, DRIVEN WITH THE SAME STRINGS through its own public refusal.
    # `titles.check` refuses for reasons of its own too (word counts, a title that is the
    # claim again), so what is asserted is that the MANGLING reasons are among them —
    # word count is why the fixtures here are short enough to pass those.
    for text in (MANGLED_CONTROL, MANGLED_DIGITS):
        assert set(gate.mangled(SOURCE, text)) <= set(titles.check(SOURCE, text)), text


def test_the_journal_line_carries_EVERY_ending_including_ones_added_later(tmp_path, capsys):
    """The record is where an ending becomes actionable, and this line had no test at all.

    🔴 READING BY NAME CATCHES A REMOVAL AND NOT AN ADDITION. The line was written key by
    key with a comment promising "every ending", so a `KeyError` would have been loud if
    one disappeared — and `refused`, added here, would simply not have been printed. A
    funnel that sums in the payload and not in the record is the record of the wrong
    thing, which is the failure `CLAUDE.md` puts first.

    SO THERE ARE TWO ASSERTIONS AND THEY DO DIFFERENT WORK. `_sums` pins the key SET
    against `PUBLISHED_ENDINGS`, which is written down — a seventh ending
    fails there and has to be added BY HAND, which is what makes an author look. The loop
    then reads the funnel's own keys and checks the line carries each of them, so a line
    that stops carrying one fails without anything being written here.

    🔴 THIS DOCSTRING SAID THE OPPOSITE — "over the funnel's own keys rather than a list
    written here", beside code writing both key sets out. An author adding an ending
    would have read it and expected the line to follow by construction.
    """
    import json

    from diffox.service import handler

    rows = [_row("a", published=True, claim_reader=MANGLED_CONTROL),
            _row("b", published=True)]
    path = tmp_path / "capture.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    class _Bill:
        def add(self, *a, **k): pass

    out = handler._translations(str(path), "tr", bill=_Bill(), model="unused")
    assert out is not None and out["calls"] == 0, "the free path did not run"
    line = [ln for ln in capsys.readouterr().err.splitlines()
            if "reader language" in ln]
    assert len(line) == 1, line
    line = line[0]

    # 🔴 THE KEY SET IS WRITTEN DOWN, BECAUSE THE LOOP CANNOT SEE AN ABSENCE. Iterating
    # `out["funnel"]` and finding each `key=value` in a line DERIVED FROM THAT SAME DICT
    # is the payload agreeing with itself: what the loop proves is that the line carries
    # what the payload HAS, never that the payload has what it should. So an ending added
    # later and then lost from the payload passes the loop unasked.
    #
    # The loop looks as though an ending as common as `refused` could slip
    # through. It would not have — `assert out["funnel"]["refused"] == 1` below reads it
    # by NAME and raises `KeyError` — which was verified by removing the ending and
    # running the old test. What is really uncovered is the SEVENTH ending: nothing names
    # it, so nothing misses it. That is what these two lines close, and an author adding
    # one has to come here and say so.
    assert _sums(out["funnel"], PUBLISHED_ENDINGS), out["funnel"]
    for key, value in out["funnel"].items():
        name = "published_asked" if key == "asked" else key
        assert f"{name}={value}" in line, (name, value, line)
    # AND THE FRAGMENTS THIS FIXTURE MAKES TRUE, spelled out rather than read off the
    # payload: these hold whatever `from_capture` returns, so a payload that lost an
    # ending cannot make them pass by no longer mentioning it.
    for fragment in (" published_asked=2 ", " written=1 ", " refused=1 "):
        assert fragment in line, (fragment, line)
    # THE GATE ACTUALLY FIRED — without this the loop above would
    # pass for a payload where every ending is zero.
    #
    # 🔴 AND `"refused=1" in line` WAS NOT THAT ASSERTION. `refused=1` is a SUBSTRING of
    # `held_refused=1`, so this line passed with the published population's gate turned
    # off entirely — found by mutating exactly that. The published ending is read with
    # its separator, and the payload is asserted alongside so a line that agrees with a
    # broken payload cannot pass either.
    assert out["funnel"]["refused"] == 1, out
    assert " refused=1 " in line, line
    # AND THE HELD POPULATION IS GONE FROM THE LINE (2026-09-23): the fold that read it
    # left the pull request, so no `held_` ending may be printed.
    assert "held" not in out and "held_" not in line, line
