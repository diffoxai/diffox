# tests/test_truncation.py
"""Truncated model responses — the failure a fake client cannot produce.

829 tests passed before the first real API call, and that call died. `max_tokens`
is shared between reasoning and the answer, and `thinking: adaptive` at effort=high
uses most of it: measured on real finder calls, reasoning consumed 8.7k-16k tokens
and one call hit the 16000 cap. That single cause produces two different crashes:

* the cap lands during thinking -> the response has no text block -> the old
  `next(b.text for b in ... if b.type == "text")` raised StopIteration;
* the cap lands mid-JSON -> a truncated text block -> json.loads raised
  JSONDecodeError.

`FakeLLMClient` always returns a well-formed dict, so no test could reach either.
These use a fake ANTHROPIC CLIENT instead — one layer lower, where the response
shape is what the API actually returns.
"""
import json
from types import SimpleNamespace

import pytest

from diffox.config import Config
from diffox.llm.client import LLMClient, TruncatedResponse
from diffox.llm.schemas import FINDING_LIST_SCHEMA


def _response(blocks, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type=t, text=x) for t, x in blocks],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=1, output_tokens=1),
    )


class _FakeAnthropic:
    """Fakes `messages.stream`, which is the path production takes.

    Faking `messages.create` instead would test a code path the engine no longer
    uses — and a fake that diverges from the real call is exactly how the
    truncation bugs below survived 829 green tests.
    """

    def __init__(self, response):
        self.seen = {}
        outer = self

        class _Stream:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *exc):
                return False

            def get_final_message(self_inner):
                return response

        class _Messages:
            def stream(self, **kwargs):
                outer.seen = kwargs
                return _Stream()

        self.messages = _Messages()


def _client(response, config=None):
    return LLMClient(config or Config(), client=_FakeAnthropic(response))


# --- no text block at all ------------------------------------------------------


def test_a_thinking_only_response_raises_a_named_error():
    """The real crash was StopIteration from inside a generator expression, which
    says nothing about what went wrong."""
    llm = _client(_response([("thinking", "...")], stop_reason="max_tokens"))

    with pytest.raises(TruncatedResponse, match="no text block"):
        llm.complete_structured(system="s", user="u", schema=FINDING_LIST_SCHEMA)


def test_the_error_names_the_stop_reason_and_the_blocks_it_did_get():
    llm = _client(_response([("thinking", "...")], stop_reason="max_tokens"))

    with pytest.raises(TruncatedResponse) as err:
        llm.complete_text(system="s", user="u")

    assert "max_tokens" in str(err.value)
    assert "thinking" in str(err.value)


def test_an_empty_response_is_truncation_not_an_index_error():
    llm = _client(_response([]))
    with pytest.raises(TruncatedResponse):
        llm.complete_text(system="s", user="u")


# --- text block present but cut ------------------------------------------------


def test_json_cut_off_at_the_cap_is_reported_as_truncation():
    """Constrained generation cannot emit invalid JSON, so unparsable output means
    the stream was cut. Calling it a decode error sends the reader looking at the
    prompt instead of at the budget."""
    llm = _client(_response([("text", '{"findings": [{"claim": "half a fin')],
                            stop_reason="max_tokens"))

    with pytest.raises(TruncatedResponse, match="max_tokens"):
        llm.complete_structured(system="s", user="u", schema=FINDING_LIST_SCHEMA)


def test_bad_json_that_was_NOT_truncated_still_raises_a_decode_error():
    """Only `stop_reason == max_tokens` means truncation. Relabelling every parse
    failure as truncation would send a real prompt bug to the retry path, where a
    bigger budget produces the same broken answer more expensively."""
    llm = _client(_response([("text", "not json at all")], stop_reason="end_turn"))

    with pytest.raises(ValueError) as err:
        llm.complete_structured(system="s", user="u", schema=FINDING_LIST_SCHEMA)
    assert not isinstance(err.value, TruncatedResponse)


def test_a_complete_response_still_parses():
    payload = {"findings": [{"claim": "c", "failure_scenario": "f"}]}
    llm = _client(_response([("text", json.dumps(payload))]))
    assert llm.complete_structured(system="s", user="u",
                                   schema=FINDING_LIST_SCHEMA) == payload


def test_thinking_before_text_is_normal_and_reads_the_text():
    llm = _client(_response([("thinking", "reasoning"), ("text", '{"findings": []}')]))
    assert llm.complete_structured(system="s", user="u",
                                   schema=FINDING_LIST_SCHEMA) == {"findings": []}


# --- the budget itself ---------------------------------------------------------


def test_max_tokens_comes_from_config():
    fake = _FakeAnthropic(_response([("text", "{}")]))
    LLMClient(Config(max_tokens=12345), client=fake).complete_text(system="s", user="u")
    assert fake.seen["max_tokens"] == 12345


def test_the_default_budget_leaves_room_for_high_effort_reasoning():
    """Measured reasoning on real finder calls reached 16000 tokens on its own, so
    a cap at that value cannot also fit an answer."""
    assert Config().max_tokens > 16000
