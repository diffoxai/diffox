"""An answer that ENDED IN AN ERROR is a failed attempt, not a successful empty one.

MEASURED IN PRODUCTION, 2026-09-23: the Concurrency lens's second call came back HTTP
200 with `finish_reason: "error"`, no tokens and no cost, provider `Google`. `_call` saw
no exception, so it recorded the attempt as `outcome="ok"` and returned it; the lens
then raised "empty response from google/gemini-3.8-flash (finish=error, reasoning=0
tokens)" OUTSIDE the retry loop, and the review was published as partial with one lens
missing. In the 14 days before, about 1.5% of lens calls on 3.8 ended this way.

The raw body is not stored, so `_ERRORED` is built from that ledger row's values — the
fields `_call` and `_record_attempt` read, nothing else invented.
"""
from __future__ import annotations

import pytest

from diffox.llm import openrouter

SCHEMA = {"type": "object", "properties": {"findings": {"type": "array"}}}

_ERRORED = {"choices": [{"message": {"content": ""}, "finish_reason": "error"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cost": 0},
            "provider": "Google"}
_OK = {"choices": [{"message": {"content": '{"findings": []}'}, "finish_reason": "stop"}],
       "usage": {"prompt_tokens": 19046, "completion_tokens": 549, "cost": 0.0047887},
       "provider": "Google"}


def _client(retries=2):
    c = openrouter.OpenRouterClient.__new__(openrouter.OpenRouterClient)
    c.usage = []
    c.provider = None
    c.model = "google/gemini-3.8-flash"
    c.alias = None
    c.reasoning = None
    c.retries = retries
    c.backoff = 0.0
    c._warned_models = set()
    return c


def _scripted(monkeypatch, *answers):
    queue = list(answers)
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: queue.pop(0))
    monkeypatch.setattr(openrouter.time, "sleep", lambda s: None)


def test_an_errored_generation_is_retried_and_its_row_says_so(monkeypatch):
    # Break: the errored answer is returned as a success and filed as `ok` — what
    # production recorded — so the lens dies outside the retry loop.
    _scripted(monkeypatch, _ERRORED, _OK)
    c = _client()
    data = c._call({"model": "google/gemini-3.8-flash", "messages": []})
    assert data is _OK
    assert [u["outcome"] for u in c.usage] == ["retried", "ok"]
    assert "finish=error" in c.usage[0]["reason"]


def test_an_errored_attempt_keeps_the_figure_the_gateway_sent(monkeypatch):
    # Break: the errored row is written from nothing (tokens and cost zeroed, the
    # `data=None` shape of a transport failure) although the gateway answered and
    # stated a figure. The production row's figure was 0, which cannot tell the two
    # apart, so this variant keeps its keys and changes only the value.
    billed = {**_ERRORED, "usage": {**_ERRORED["usage"], "prompt_tokens": 400, "cost": 0.0003}}
    _scripted(monkeypatch, billed, _OK)
    c = _client()
    c._call({"model": "google/gemini-3.8-flash", "messages": []})
    assert c.usage[0]["cost"] == pytest.approx(0.0003)
    assert c.usage[0]["input"] == 400


def test_when_every_attempt_errors_the_call_raises_and_the_last_row_failed(monkeypatch):
    # Break: the last errored answer is returned as data (the caller then reports a
    # misleading "empty response"), or the retries never stop.
    _scripted(monkeypatch, _ERRORED, _ERRORED)
    c = _client(retries=1)
    with pytest.raises(RuntimeError, match="finish_reason=error"):
        c._call({"model": "google/gemini-3.8-flash", "messages": []})
    assert [u["outcome"] for u in c.usage] == ["retried", "failed"]


def test_the_lens_gets_its_answer_after_an_errored_attempt(monkeypatch):
    # Break: the retry lives in `_call` but the structured entry point still sees the
    # errored answer first — the partial review this file exists for.
    _scripted(monkeypatch, _ERRORED, _OK)
    c = _client()
    from diffox.config import Config
    c.config = Config()
    c._api_key = "unit-test-key"
    assert c.complete_structured(system="s", user="u", schema=SCHEMA) == {"findings": []}
