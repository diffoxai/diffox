"""Claude Haiku 5.5 bills by prompt length: over 100,000 tokens every token pays the long rate.

The vendor's rule, read 2026-10-15 from the pricing page the price audit checks ("A request's prompt
length counts all of its input tokens, including cache reads and cache writes. Each request is
priced on its own"): a request one token over the line pays five times the base rate on ALL of its
tokens, output included. The repository check runs on this model (`verify/repo_check.py`), so a
price that ignored the tier would under-bill a long request five times.
"""
from __future__ import annotations

import pytest

from diffox.llm import client as client_mod
from diffox.llm.client import LONG_PROMPT_RATE, PRICE_BY_MODEL, call_cost

HAIKU = "claude-haiku-5-5"


def _cost(uncached=0, cache_write=0, cache_read=0, output=1000):
    return call_cost(HAIKU, uncached=uncached, cache_write=cache_write, cache_read=cache_read, output=output)


def test_a_prompt_of_exactly_100000_tokens_pays_the_base_rate():
    assert _cost(uncached=100_000) == pytest.approx((100_000 * 0.10 + 1000 * 0.50) / 1e6)


def test_one_token_over_pays_the_long_rate_on_every_token_output_included():
    assert _cost(uncached=100_001) == pytest.approx((100_001 * 0.50 + 1000 * 2.50) / 1e6)


def test_cache_reads_and_writes_count_toward_the_prompt_length():
    got = _cost(uncached=10_000, cache_write=40_000, cache_read=60_000)
    assert got == pytest.approx((10_000 * 0.50 + 40_000 * 0.625 + 60_000 * 0.05 + 1000 * 2.50) / 1e6)


def test_a_model_without_a_long_tier_keeps_one_rate_at_any_length():
    assert "claude-sonnet-5-5" not in LONG_PROMPT_RATE, "POSITIVE CONTROL: the Sonnet seat has one rate"
    got = call_cost("claude-sonnet-5-5", uncached=500_000, cache_write=0, cache_read=0, output=1000)
    assert got == pytest.approx(PRICE_BY_MODEL["claude-sonnet-5-5"].cost(
        uncached=500_000, cache_write=0, cache_read=0, output=1000))


def test_every_long_tier_belongs_to_a_priced_model():
    assert set(LONG_PROMPT_RATE) <= set(PRICE_BY_MODEL), sorted(set(LONG_PROMPT_RATE) - set(PRICE_BY_MODEL))


def test_haiku_5_5_is_tuned_by_effort_like_the_5_5_pair():
    """An id missing from `_EFFORT_MODELS` is sent with no thinking and no effort, silently."""
    assert HAIKU in client_mod._EFFORT_MODELS
