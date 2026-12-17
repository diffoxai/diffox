# tests/llm/test_a_plain_call_sends_no_thinking.py
"""`think=False` sends `thinking: {"type": "disabled"}` and no `output_config` effort, on both
`complete_text` and `complete_structured`.

WHY. The repo diary's one-sentence summary is a plain call: thinking would spend the
answer's `max_tokens` budget on reasoning and cost more for a sentence. A model inside
`_EFFORT_MODELS` always got adaptive thinking, so a caller could not ask for none, and the
first fix (send nothing) did not turn it off either: an absent `thinking` key is the
model's own default, which on Haiku 5.5 thinks. Measured 2026-11-03 on one translation
prompt: 1777 output tokens and a thinking block with no key, 611 and none with
`{"type": "disabled"}`. Part of the evidence is a production translation call that ran to
64,000 output tokens.

The assertions read the request the stand-in SDK RECEIVED, not `_base_kwargs`' return:
`_base_kwargs` carries `output_config == {}` for a plain call and `complete_text` deletes
it, so only the received request says what the vendor would see.
"""
from __future__ import annotations

from types import SimpleNamespace

from diffox.config import Config
from diffox.llm import client as client_mod
from diffox.llm.client import LLMClient

_MODEL = "claude-haiku-5-5"


class _Stream:
    def __init__(self, response) -> None:
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._response


class _SDK:
    """`anthropic.Anthropic` as far as `LLMClient._create` reaches: `messages.stream`."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.messages = self

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        usage = SimpleNamespace(input_tokens=10, output_tokens=5,
                                cache_creation_input_tokens=0, cache_read_input_tokens=0)
        return _Stream(SimpleNamespace(
            model=kwargs["model"], stop_reason="end_turn", usage=usage,
            content=[SimpleNamespace(type="text", text="a sentence")]))


def _sent(model: str = _MODEL, **kwargs) -> dict:
    sdk = _SDK()
    text = LLMClient(Config(), client=sdk).complete_text(
        system="s", user="u", model=model, **kwargs)
    assert text == "a sentence"
    [request] = sdk.requests
    return request


def _sent_structured(model: str = _MODEL, **kwargs) -> dict:
    sdk = _SDK()
    sdk_text = '{"x": "a"}'
    original = sdk.stream

    def stream(**kw):
        ctx = original(**kw)
        ctx._response.content = [SimpleNamespace(type="text", text=sdk_text)]
        return ctx

    sdk.stream = stream
    answer = LLMClient(Config(), client=sdk).complete_structured(
        system="s", user="u", schema={"type": "object"}, model=model, **kwargs)
    assert answer == {"x": "a"}
    [request] = sdk.requests
    return request


def test_think_false_sends_thinking_disabled_and_no_output_config() -> None:
    kw = _sent(think=False, effort="high", max_tokens=200)   # an explicit effort is ignored

    assert kw["thinking"] == {"type": "disabled"}
    assert "output_config" not in kw
    assert kw["max_tokens"] == 200


def test_think_false_on_a_structured_call_disables_thinking_and_keeps_the_schema() -> None:
    """`complete_structured` takes the same two keywords; its `output_config` carries ONLY the
    schema, never an effort."""
    kw = _sent_structured(think=False, effort="high", max_tokens=300)

    assert kw["thinking"] == {"type": "disabled"}
    assert kw["output_config"] == {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert kw["max_tokens"] == 300


def test_the_default_structured_call_is_unchanged() -> None:
    kw = _sent_structured()

    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"]["effort"]
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["max_tokens"] == Config().max_tokens


def test_an_id_outside_the_effort_set_is_sent_the_same_bytes_with_and_without_think() -> None:
    """An id no `thinking` key was ever sent to stays byte-identical, whatever `think` says."""
    assert _MODEL in client_mod._EFFORT_MODELS            # positive control: the set is the right one
    outside = "claude-haiku-4-5"
    assert outside not in client_mod._EFFORT_MODELS

    for sender in (_sent, _sent_structured):
        off = sender(outside, think=False)
        on = sender(outside)
        assert off == on
        assert "thinking" not in off


def test_the_default_still_sends_adaptive_thinking() -> None:
    """The positive control: the same call without `think` carries both keys."""
    kw = _sent()

    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"]["effort"]
