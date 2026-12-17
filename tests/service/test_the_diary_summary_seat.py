# tests/service/test_the_diary_summary_seat.py
"""The summary seat of the repo diary: its model, its ceilings, and what its calls cost.

The model id and the ceilings are pinned HERE and nowhere else (spec §5.4); every other test derives them
from the constants in `diffox.service.diary`.

The three cost rows below are E3's recorded calls c03, c16 and c18 in English, as
`(uncached input tokens, output tokens, recorded cost)`, copied from
the experiment's raw output of 2026-11-01 (fields `input_tokens`,
`output_tokens`, `cost`; `cache_tokens` was 0 on all three). The test does not read
the run records, which CI does not have.
"""
from __future__ import annotations

import pytest

from diffox.llm import reader_seat
from diffox.llm.client import PRICE_BY_MODEL, call_cost
from diffox.service import diary

_E3_ROWS = {
    "c03": (10252, 75, 0.0010627),
    "c16": (2444, 66, 0.0002774),
    "c18": (3316, 63, 0.0003631),
}


def test_the_summary_model_is_priced_and_served_by_anthropic() -> None:
    assert diary.SUMMARY_MODEL in PRICE_BY_MODEL
    assert reader_seat.route(diary.SUMMARY_MODEL) == reader_seat.ANTHROPIC


def test_the_policy_literals_are_the_specs() -> None:
    """The model id, the ceilings and the call count are policy the spec fixes; this is
    the one test that owns them, so a price update cannot turn a model test red."""
    assert diary.SUMMARY_MODEL == "claude-haiku-5-5"
    assert diary.SUMMARY_CEILING_PER_REPOSITORY == 300
    assert diary.SUMMARY_CEILING_PER_INSTALLATION == 1500
    assert diary.SUMMARY_CALLS == 2, "one call plus one retry"


@pytest.mark.parametrize("name", sorted(_E3_ROWS))
def test_the_price_of_E3s_calls_is_the_tables(name: str) -> None:
    uncached, output, cost = _E3_ROWS[name]

    assert call_cost(diary.SUMMARY_MODEL, uncached=uncached, cache_write=0,
                     cache_read=0, output=output) == pytest.approx(cost)
