"""A number the translation carries after a letter or a dot (`L419`, `s.419`) is still that number.

WHY. A published finding says "schema.sql lines 419-420"; a Turkish rendering that wrote `L419-L420` or
`s.419-420` was refused for losing 419 and 420, because the number read off the TRANSLATION used the source side's
`(?<![\\w.])` lookbehind (`gate._NUMBER`), which a letter or a dot in front of a number defeats. The translation side
reads `gate._NUMBER_IN_TRANSLATION` now: only a digit (or a digit and a separator) in front of a number makes it part of
ANOTHER number.

THE DISAGREEMENT SET IS REPLAYED, NOT SAMPLED (CLAUDE.md: a deterministic gate is settled by enumerating where the old and
the new rule disagree). The replay reads the stored paid translation runs; they are gitignored, so it SKIPS where they
are absent and says why, and carries a floor so that an emptied corpus cannot pass it.
"""
from __future__ import annotations

import glob
import json
import os

import pytest

from diffox.translate import fields, gate

#: A real claim's tail, as published: the span a Turkish rendering has to keep.
_SOURCE = "in the file's existing ALTER style (e.g. schema.sql lines 419-420)."


def _numbers_lost(translated: str) -> "list[str]":
    return gate.lost_literals(_SOURCE, translated)


def test_the_plain_rendering_keeps_both_numbers() -> None:
    """The positive control: the form that always passed still passes."""
    assert _numbers_lost("(örn. schema.sql 419-420 satırları).") == []


@pytest.mark.parametrize("rendering", [
    "(örn. schema.sql L419-L420).",
    "(örn. schema.sql s.419-420).",
    "(örn. schema.sql satır 419 ve 420).",
])
def test_a_number_after_a_letter_or_a_dot_is_kept(rendering: str) -> None:
    assert _numbers_lost(rendering) == []
    assert not [r for r in gate.check(_SOURCE, rendering) if "419" in r or "420" in r]


@pytest.mark.parametrize("rendering", [
    "(örn. schema.sql 1419-1420).",        # another number that merely contains the digits
    "(örn. schema.sql 3.419 ve 3.420).",   # a decimal whose fraction is the digits
    "(örn. schema.sql satırları).",        # the numbers are gone
])
def test_a_number_inside_another_number_or_gone_is_still_lost(rendering: str) -> None:
    assert _numbers_lost(rendering) == ["419", "420"]


def test_the_source_side_is_unchanged() -> None:
    """`L419` in a SOURCE is a name and not the number 419: the source still reads with `_NUMBER`. (`v0.110` is a
    literal of its own, by its code shape; the digits inside it are not numbers.)"""
    assert gate.protected("see L419 and v0.110 on line 12") == {"v0.110", "12"}


def test_every_lost_literal_is_named_not_only_the_first() -> None:
    lost = gate.lost_literals("`a_b` and `c_d` at 7", "bir şey")
    assert set(lost) == {"a_b", "c_d", "7"}


def _stored_pairs() -> "list[tuple[str, str, str, str, str]]":
    """`(file, lang, field, source, translated)` for every field the stored paid runs kept in both forms."""
    pairs = []
    for path in sorted(glob.glob(".runs/translate_probe/*.json")):
        name = os.path.basename(path)
        if name.startswith("dry"):          # a dry run's "translation" is the echo client's
            continue
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        lang = data["report"]["lang"]
        for row in data["rows"]:
            source, translated = row.get("source"), row.get("translated")
            if not source or translated is None:
                continue
            for field in fields.TRANSLATABLE:
                if (source.get(field) or "").strip() and (translated.get(field) or "").strip():
                    pairs.append((name, lang, field, source[field], translated[field]))
    return pairs


def test_over_the_stored_pairs_the_new_reading_disagrees_with_the_old_nowhere_else(monkeypatch) -> None:
    pairs = _stored_pairs()
    if not pairs:
        pytest.skip("`.runs/translate_probe/` is absent (gitignored): nothing to replay on this checkout")
    # THE FLOOR. The replay settled the question over 3,298 stored pairs when it was written; a corpus an order of
    # magnitude smaller would pass any rule.
    assert len(pairs) >= 3000, f"only {len(pairs)} stored field pairs: the replay would prove little"

    def verdicts() -> "list[list[str]]":
        return [gate.check(source, translated, max_length=fields.CLAIM_LIMIT if field == "claim" else None,
                           lang=lang)
                for _name, lang, field, source, translated in pairs]

    new = verdicts()
    monkeypatch.setattr(gate, "_NUMBER_IN_TRANSLATION", gate._NUMBER)
    old = verdicts()
    disagreements = [(pairs[i][0], pairs[i][2]) for i in range(len(pairs)) if old[i] != new[i]]
    assert disagreements == [], f"{len(disagreements)} stored pairs change verdict: {disagreements[:5]}"

    # POSITIVE CONTROL: the same swap DOES move a verdict on a pair built for it, so an empty set above is a
    # measurement and not a replay that cannot see the difference.
    assert gate.lost_literals(_SOURCE, "(örn. schema.sql L419-L420).") == ["419", "420"]
