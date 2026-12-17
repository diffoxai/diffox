"""Every schema the reader seat is asked with is closed — by one reading of the rule.

🔴 TWO STAGES DIED THE SAME WAY IN ONE DAY (2026-09-06). The gateway's strict structured
output answers an open object with `400 'additionalProperties' is required to be
supplied and to be false`, and the stage absorbs it into its envelope: translation ran as
one call per review at $0.0000 for three hours, and titles as
`titled=0 error=RuntimeError seconds=0.4` on every review after their stage moved to
the same seat. Neither said anything a reader could see. `llm/schemas.open_objects` is
the rule written once; this file holds the three shapes against it, and the control
below holds the rule against the exact answer the provider gave.
"""
from __future__ import annotations

import pytest

from diffox.comment import change_line, titles
from diffox.fix import synth
from diffox.llm import schemas
from diffox.service import fixed
from diffox.translate import fields as tf


def _reader_schemas() -> dict:
    _s, _u, title_schema = titles.prompt([{"id": "abc123", "claim": "a claim"}], "tr")
    _s, _u, translation = tf._prompt(
        [{"claim": "a", "failure_scenario": "b", "fix": "c"}], "tr", language_last=False)
    return {"comment/titles": title_schema, "translate/fields": translation,
            "fix/synth": synth._SCHEMA,
            "comment/change_line": change_line.prompt("a sentence", "tr")[2],
            # THE REDRAWN COMMENT'S FIXED CHECK (spec 2026-11-02, R4), on the same seat.
            "service/fixed": fixed.SCHEMA}


@pytest.mark.parametrize("name", sorted(_reader_schemas()))
def test_every_reader_seat_schema_is_closed(name):
    assert schemas.open_objects(_reader_schemas()[name]) == [], name


def test_the_rule_names_the_nested_object_the_provider_refused():
    """POSITIVE CONTROL, in the exact shape that died: measured live, closing only the root
    of this shape still answered 400 and closing `items` passed."""
    open_items = {
        "type": "object", "additionalProperties": False,
        "properties": {"titles": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
            "required": ["id", "title"]}}},
        "required": ["titles"],
    }
    assert schemas.open_objects(open_items) == [
        "$.properties.titles.items: additionalProperties is not false"]


def test_an_open_root_is_named_even_where_a_provider_tolerates_it():
    """`fix/synth._SCHEMA` was flat and open and kept working on the leniency of one
    provider. The rule reads every object, root included."""
    assert schemas.open_objects({"type": "object", "properties": {"r": {"type": "string"}},
                                 "required": ["r"]}) == [
        "$: additionalProperties is not false"]


def test_an_optional_property_is_named_too():
    assert schemas.open_objects({
        "type": "object", "additionalProperties": False,
        "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
        "required": ["a"],
    }) == ["$: required ['a'] != properties ['a', 'b']"]
