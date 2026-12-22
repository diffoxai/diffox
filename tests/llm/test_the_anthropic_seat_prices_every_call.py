# tests/llm/test_the_anthropic_seat_prices_every_call.py
"""The Anthropic client records and prices every call itself.

WHY. Until 2026-10-01 `LLMClient` had no ledger and no `dollars()`: `RoutingClient.dollars()`
refused to total a review with a `claude-` route in it, and the service prices every
review from that total, so a Claude seat could run and be billed for nothing but the
floor. The research harness metered the same calls through a wrapper of its own
(`tools/real_smoke.MeteredClient`), which is the only reason any Claude figure existed.

The stand-in SDK below answers in the SDK's own field names (`input_tokens` excludes
both cache counts), so each row is the product's arithmetic over what the vendor would
report — not a typed copy of the row.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from diffox.config import Config
from diffox.llm import client as client_mod
from diffox.llm.client import PRICE_BY_MODEL, LLMClient

_VERDICT = json.dumps({"refuted": False, "reason": "r", "confidence": 0.8})


class _Stream:
    """`error` raises where the SDK sends the request (`__enter__`); `lost` raises after
    the stream opened, where the SDK reads it (`get_final_message`); `unclosed` raises
    after the final message arrived, where the SDK closes the response (`__exit__`)."""

    def __init__(self, response=None, error=None, lost=None, unclosed=None) -> None:
        self._response, self._error, self._lost = response, error, lost
        self._unclosed = unclosed

    def __enter__(self):
        if self._error is not None:
            raise self._error
        return self

    def __exit__(self, *exc):
        if self._unclosed is not None and exc == (None, None, None):
            raise self._unclosed
        return False

    def get_final_message(self):
        if self._lost is not None:
            raise self._lost
        return self._response


class _SDK:
    """`anthropic.Anthropic` as far as `LLMClient._create` reaches: `messages.stream`."""

    def __init__(self, *, usage=None, error=None, lost=None, unclosed=None, text="{}",
                 with_usage=True) -> None:
        self.usage = usage or dict(input_tokens=1000, output_tokens=500,
                                   cache_creation_input_tokens=0,
                                   cache_read_input_tokens=0)
        self.error, self.lost, self.unclosed = error, lost, unclosed
        self.text, self.with_usage = text, with_usage
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        self.messages = self

    def stream(self, **kwargs):
        with self._lock:                          # a client may be called from a thread pool
            self.requests.append(kwargs)
        if self.error is not None:
            return _Stream(error=self.error)
        if self.lost is not None:
            return _Stream(lost=self.lost)
        response = SimpleNamespace(
            model=kwargs["model"] + "-served", stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=self.text)])
        if self.with_usage:
            response.usage = SimpleNamespace(**self.usage)
        return _Stream(response, unclosed=self.unclosed)


def _llm(sdk: _SDK, **config) -> LLMClient:
    return LLMClient(Config(**config), client=sdk)


def _ask(llm: LLMClient, model: str = "claude-sonnet-5-5") -> None:
    llm.complete_structured(system="s", user="u", schema={"type": "object"}, model=model)


def test_a_call_is_one_row_priced_at_every_rate_the_vendor_billed() -> None:
    sdk = _SDK(usage=dict(input_tokens=1000, output_tokens=500,
                          cache_creation_input_tokens=200, cache_read_input_tokens=3000))
    llm = _llm(sdk)

    _ask(llm)

    [row] = llm.usage
    rate = PRICE_BY_MODEL["claude-sonnet-5-5"]
    want = (1000 * rate.input + 200 * rate.cache_write + 3000 * rate.cache_read
            + 500 * rate.output) / 1e6
    assert row["cost"] == pytest.approx(want)
    assert llm.dollars() == pytest.approx(want)
    # THE WHOLE PROMPT, as every other vendor's row counts it, and the cached part
    # beside it — so `input - cached` means the same thing on every row of a review.
    assert (row["input"], row["cached"]) == (4200, 3000)
    assert (row["uncached_input"], row["cache_write"], row["cache_read"]) == (1000, 200, 3000)
    assert row["thoughts"] is None, "the vendor reports no thinking split: unmeasured"
    assert (row["provider"], row["served"]) == ("anthropic", "claude-sonnet-5-5-served")
    assert (row["outcome"], row["reason"], row["cost_source"]) == ("ok", None, "table")
    assert isinstance(row["started_at"], float)
    # The SDK retries inside the call and reports no wait: unmeasured, not a zero. The
    # attempt is this client's own, and `llm_calls.attempt` is NOT NULL.
    assert (row["attempt"], row["slept"]) == (0, None)


def test_the_row_fills_every_llm_calls_column_the_client_can_know() -> None:
    """`records.call_row` reads each column BY KEY and stores NULL for a missing one.

    The two delivery columns come from the caller by design; every other column is a
    fact about the call, and a row without it would be a NULL nobody chose.
    """
    records = pytest.importorskip("diffox.service.records")
    llm = _llm(_SDK())
    _ask(llm)

    keys = {records._CALL_FIELD.get(column, column) for column in records._CALL_COLUMNS
            if column not in ("delivery_id", "delivery_attempt")}
    assert keys, "the column list itself shrank to nothing"
    assert keys <= set(llm.usage[0]), sorted(keys - set(llm.usage[0]))


def test_a_model_with_no_row_is_unpriced_rather_than_guessed() -> None:
    """A customer's price derives from this figure, and a guess is a wrong bill in one
    direction or the other. `None` reaches the service, which prices at the floor."""
    llm = _llm(_SDK())

    _ask(llm)                                     # priced
    _ask(llm, model="claude-nonesuch-9")          # not

    assert llm.usage[0]["cost"] is not None
    assert llm.usage[1]["cost"] is None
    assert llm.dollars() is None


def test_an_answer_that_reports_no_usage_is_unmeasured_not_free() -> None:
    llm = _llm(_SDK(with_usage=False))

    _ask(llm)

    [row] = llm.usage
    assert row["cost"] is None and row["input"] is None and row["output"] is None
    assert row["cost_source"] == "missing"
    assert llm.dollars() is None


@pytest.mark.parametrize("missing", ["cache_creation_input_tokens",
                                     "cache_read_input_tokens"])
def test_a_cache_count_that_is_missing_is_unmeasured(missing) -> None:
    """A missing attribute is nothing having reported it, and it must not price as zero.
    ONE AT A TIME: with both missing, a check that forgot either one still passes."""
    usage = dict(input_tokens=1000, output_tokens=500, cache_creation_input_tokens=200,
                 cache_read_input_tokens=3000)
    del usage[missing]
    llm = _llm(_SDK(usage=usage))

    _ask(llm)

    assert llm.usage[0]["cost"] is None and llm.dollars() is None


def test_a_cache_count_that_is_none_is_zero() -> None:
    """`None` is the SDK's value for a response that omitted the count — no cache used.
    POSITIVE CONTROL for the test above: a check that refused every `None` fails here."""
    llm = _llm(_SDK(usage=dict(input_tokens=1000, output_tokens=500,
                               cache_creation_input_tokens=None,
                               cache_read_input_tokens=None)))

    _ask(llm)

    rate = PRICE_BY_MODEL["claude-sonnet-5-5"]
    assert llm.dollars() == pytest.approx((1000 * rate.input + 500 * rate.output) / 1e6)
    assert (llm.usage[0]["cache_write"], llm.usage[0]["cache_read"]) == (0, 0)


def test_a_call_refused_before_its_stream_opened_billed_nothing() -> None:
    """A status error after the SDK's retries, or a connection that never answered: the
    request is sent in `__enter__`, so failing there means nothing was generated."""
    llm = _llm(_SDK(error=RuntimeError("overloaded")))

    with pytest.raises(RuntimeError, match="overloaded"):
        _ask(llm)

    [row] = llm.usage
    assert (row["outcome"], row["reason"]) == ("error", "RuntimeError")
    assert row["cost"] == 0.0 and row["input"] == 0, "nothing was billed"
    assert llm.dollars() == 0.0


def test_a_stream_lost_after_it_opened_is_unmeasured_and_still_raises() -> None:
    """The vendor accepted the request and may have billed what it generated before the
    stream broke; nothing here saw the count, so the row cannot say free."""
    llm = _llm(_SDK(lost=ConnectionError("peer closed the stream")))

    with pytest.raises(ConnectionError, match="peer closed"):
        _ask(llm)

    [row] = llm.usage
    assert (row["outcome"], row["reason"]) == ("error", "ConnectionError")
    assert row["cost"] is None and row["input"] is None and row["output"] is None
    assert row["cost_source"] == "missing"
    assert llm.dollars() is None


def test_a_stream_that_failed_to_close_keeps_the_bill_it_delivered() -> None:
    """The final message, usage included, arrived before the close failed: the row is
    priced from it, and the error still reaches the caller."""
    llm = _llm(_SDK(unclosed=OSError("close failed")))

    with pytest.raises(OSError, match="close failed"):
        _ask(llm)

    [row] = llm.usage
    rate = PRICE_BY_MODEL["claude-sonnet-5-5"]
    assert row["outcome"] == "error" and row["reason"] == "OSError"
    assert row["cost"] == pytest.approx((1000 * rate.input + 500 * rate.output) / 1e6)
    assert llm.dollars() == pytest.approx(row["cost"])


def test_the_sdk_is_built_with_the_retry_budget(monkeypatch) -> None:
    """The SDK's default of 2 retries lost a whole lens to overload on 2026-09-30."""
    anthropic = pytest.importorskip("anthropic")
    seen: dict = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: seen.update(kw) or object())

    LLMClient(Config())

    assert seen["max_retries"] == client_mod.MAX_RETRIES
    assert client_mod.MAX_RETRIES > anthropic.DEFAULT_MAX_RETRIES


@pytest.mark.parametrize("model", ["claude-sonnet-5-6", "claude-sonnet-5-5", "claude-opus-5-5"])
def test_the_5_5_pair_and_its_successor_are_sent_with_adaptive_thinking_and_its_effort(model) -> None:
    """An id missing from `_EFFORT_MODELS` is sent with neither, silently — so a medium
    arm and a high arm of the same model are one arm."""
    sdk = _SDK()
    llm = _llm(sdk)

    llm.complete_structured(system="s", user="u", schema={"type": "object"},
                            model=model, effort="high")

    assert sdk.requests[0]["thinking"] == {"type": "adaptive"}
    assert sdk.requests[0]["output_config"]["effort"] == "high"


def test_every_model_sent_with_effort_can_also_be_priced() -> None:
    """A gate and the value it selects must search the same set: a model this client
    tunes but cannot price would run and bill nothing."""
    assert client_mod._EFFORT_MODELS <= set(PRICE_BY_MODEL), sorted(
        client_mod._EFFORT_MODELS - set(PRICE_BY_MODEL))


def test_every_claude_model_an_arm_names_is_priced_and_takes_the_effort_the_arm_sets() -> None:
    """The service runs an arm per repository (`DIFFOX_ARM`), so an arm is a seat like any
    other: a Claude model this client cannot price would review and bill nothing, and one it
    does not tune would send the arm's effort nowhere — its medium and high arms one arm."""
    from diffox.arms import ARMS, model_fields

    seats = set(model_fields(Config))
    named, tuned = set(), set()
    for overrides in ARMS.values():
        claude = {v for f, v in overrides.items() if f in seats and str(v).startswith("claude-")}
        named |= claude
        if {"effort", "verify_effort"} & set(overrides):
            tuned |= claude
    assert "claude-sonnet-5-6" in tuned, "POSITIVE CONTROL: the Sonnet arm sets an effort"
    assert named <= set(PRICE_BY_MODEL), sorted(named - set(PRICE_BY_MODEL))
    assert tuned <= client_mod._EFFORT_MODELS, sorted(tuned - client_mod._EFFORT_MODELS)


def test_every_row_carries_the_three_facts_the_spend_figure_selects_by() -> None:
    """`metrics.model_spend` knows this client's rows by three things, and a row that lost any one of them
    would move in the operator's figure without a sound:

      * `provider` is `ANTHROPIC_PROVIDER` — the writer is held to the constant, not to a word of its own;
        without it the row is "other";
      * `started_at` is there — the row is placed in the figure's windows by its own instant, and only
        a row with none falls back to its review's;
      * `cost_source` is NOT one of the gateway client's words — or the row is the tank's share.

    On the two rows that are written with no answer to read them from — refused before the stream
    opened, and lost after it — as on the stored real one, which is an answered call."""
    import pathlib
    import time

    from diffox.llm.openrouter import GATEWAY_COST_SOURCES

    kwargs = {"model": "claude-sonnet-5-5"}
    refused = LLMClient._row(kwargs, time.monotonic(), time.time(), opened=False)
    lost = LLMClient._row(kwargs, time.monotonic(), time.time(), opened=True, outcome="failed")
    real = json.loads((pathlib.Path(__file__).parents[1] / "service" / "anthropic_call_row.json").read_text())
    assert (refused["cost"], lost["cost"]) == (0.0, None), (
        "POSITIVE CONTROL: the two rows are the two shapes — a measured zero and an unpriced call")
    for row in (refused, lost, real):
        assert row["provider"] == client_mod.ANTHROPIC_PROVIDER
        assert row["started_at"] is not None
        assert row["cost_source"] is not None and row["cost_source"] not in GATEWAY_COST_SOURCES
