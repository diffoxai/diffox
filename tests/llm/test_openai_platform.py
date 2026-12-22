"""`OpenAIClient`: OpenAI's own platform runs the look's calls — a tool loop, a structured answer — on an OpenAI key.

Every request goes to a scripted transport (`httpx.MockTransport`) that answers in the Responses API's shapes and keeps the
body it was sent, serialized at the moment it was sent, so a test reads each turn's transcript as the vendor saw it.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import replace

import httpx
import pytest

from diffox.config import Config
from diffox.llm.call_stage import stage
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED, TruncatedResponse, key_refusal
from diffox.llm.openai_platform import (
    LONG_PROMPT_RATE, LONG_PROMPT_TOKENS, PRICE_BY_MODEL, RESPONSES_URL, OpenAIClient, OpenAIError, UnservedModel,
    call_cost, function_tool, strict_ready,
)

LUNA = "gpt-6-luna"
TOOLS = [
    {"name": "read_file", "description": "d", "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["path"],
        "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}}}},
    {"name": "submit_review", "description": "d", "strict": True, "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["comments"],
        "properties": {"comments": {"type": "array", "items": {"type": "string"}}}}},
]


def _usage(total=1000, read=0, write=0, out=200, reasoning=50):
    return {"input_tokens": total, "output_tokens": out, "total_tokens": total + out,
            "input_tokens_details": {"cached_tokens": read, "cache_write_tokens": write},
            "output_tokens_details": {"reasoning_tokens": reasoning}}


def _answer(*items, status="completed", reason=None, usage=None, tier="default"):
    body = {"id": "resp_1", "object": "response", "model": f"{LUNA}-2026-11-30", "status": status,
            "output": list(items), "usage": usage or _usage(), "service_tier": tier}
    if reason:
        body["incomplete_details"] = {"reason": reason}
    return body


def _reasoning(ident):
    return {"type": "reasoning", "id": ident, "summary": [], "encrypted_content": f"enc-{ident}"}


def _call(name, args, call_id):
    return {"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name,
            "arguments": args if isinstance(args, str) else json.dumps(args)}


def _message(text):
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


class _Script:
    """Answers request i with `script[i]`: a dict is a 200 with that body, an `httpx.Response` is sent as it is."""

    def __init__(self, *script):
        self.script, self.bodies, self.headers = list(script), [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == RESPONSES_URL
        self.bodies.append(json.loads(request.content))
        self.headers.append(dict(request.headers))
        answer = self.script.pop(0)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)


def _client(script, **kw):
    config = replace(Config(), finder_model=LUNA, mechanical_model=LUNA, effort="high")
    return OpenAIClient(config, api_key="sk-proj-test", transport=httpx.MockTransport(script),
                        sleep=kw.pop("sleep", lambda s: None), **kw)


def test_the_tool_loop_carries_each_turn_back_whole_and_ends_on_the_final_tool():
    """Turn 1 reads a file; turn 2 submits. The second request carries the first turn's reasoning item (with its encrypted
    content) and its function call exactly as they came, then the tool's output under the same `call_id`."""
    script = _Script(
        _answer(_reasoning("rs_1"), _call("read_file", {"path": "a.py"}, "call_1")),
        _answer(_reasoning("rs_2"), _call("submit_review", {"comments": ["x"]}, "call_2")),
    )
    client = _client(script)
    ran = []
    run = client.run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                           run_tool=lambda name, args: ran.append((name, args)) or "1: print()",
                           max_tool_calls=8)
    assert run.verdict == {"comments": ["x"]} and run.calls == 1 and run.stop == "tool_use"
    assert ran == [("read_file", {"path": "a.py"})]
    first, second = script.bodies
    assert first["input"] == [{"role": "user", "content": "U"}] and first["instructions"] == "S"
    assert second["input"] == [
        {"role": "user", "content": "U"},
        _reasoning("rs_1"),
        _call("read_file", {"path": "a.py"}, "call_1"),
        {"type": "function_call_output", "call_id": "call_1", "output": "1: print()"},
    ]
    assert len(client.usage) == 2


def test_every_request_is_stateless_on_the_standard_tier_with_the_configured_effort():
    script = _Script(_answer(_call("submit_review", {"comments": []}, "c")))
    _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review", run_tool=lambda n, a: "")
    body = script.bodies[0]
    assert body["store"] is False and body["service_tier"] == "default"
    assert body["include"] == ["reasoning.encrypted_content"]
    assert body["reasoning"] == {"effort": "high"} and body["model"] == LUNA
    assert script.headers[0]["authorization"] == "Bearer sk-proj-test"


def test_strict_is_sent_for_every_tool_and_only_the_final_tool_is_strict():
    """Left out, the vendor makes a compatible schema strict on its own; the reading tools were measured without it."""
    script = _Script(_answer(_call("submit_review", {"comments": []}, "c")))
    _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review", run_tool=lambda n, a: "")
    sent = {t["name"]: t for t in script.bodies[0]["tools"]}
    assert sent["read_file"]["strict"] is False and sent["submit_review"]["strict"] is True
    assert sent["read_file"]["type"] == "function" and sent["read_file"]["parameters"] == TOOLS[0]["input_schema"]


def test_a_tool_that_asks_for_strict_with_a_schema_strict_mode_cannot_hold_is_refused():
    with pytest.raises(ValueError, match="strict"):
        function_tool({**TOOLS[0], "strict": True})


def test_the_looks_own_tools_translate_and_its_answer_schema_is_strict_ready():
    """The look's real tool list, not this file's stand-in: the final tool is strict on both vendors."""
    from diffox.look.tools import FINAL_TOOL, TOOLS as LOOK_TOOLS

    sent = {t["name"]: function_tool(t) for t in LOOK_TOOLS}
    assert sent[FINAL_TOOL]["strict"] is True
    assert [name for name, t in sent.items() if t["strict"]] == [FINAL_TOOL]


def test_strict_ready_reads_every_level():
    closed = {"type": "object", "additionalProperties": False, "required": ["a"], "properties": {"a": {"type": "string"}}}
    assert strict_ready(closed)
    assert not strict_ready({**closed, "required": []})
    assert not strict_ready({k: v for k, v in closed.items() if k != "additionalProperties"})
    nested_open = {**closed, "properties": {"a": {"type": "array", "items": {"type": "object", "properties": {}}}}}
    assert not strict_ready(nested_open)


def test_a_turn_cut_by_the_output_budget_returns_no_verdict():
    """A function call in a cut turn may carry truncated arguments, so it is never read as a decision."""
    script = _Script(_answer(_call("submit_review", '{"comments": ["x"', "c"), status="incomplete",
                             reason="max_output_tokens"))
    run = _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                                    run_tool=lambda n, a: "")
    assert run.verdict is None and run.stop == "max_tokens"


def test_a_turn_with_no_tool_is_nudged_once_then_ends_and_text_answer_takes_the_text():
    script = _Script(_answer(_message("thinking aloud")), _answer(_call("submit_review", {"comments": []}, "c")))
    run = _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                                    run_tool=lambda n, a: "", nudges=1)
    assert run.verdict == {"comments": []}
    assert script.bodies[1]["input"][-1]["role"] == "user" and "submit_review" in script.bodies[1]["input"][-1]["content"]

    script = _Script(_answer(_message("The answer is 4.")))
    run = _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                                    run_tool=lambda n, a: "", text_answer="answer")
    assert run.verdict == {"answer": "The answer is 4."} and run.stop == "end_turn"


def test_arguments_that_are_not_json_are_answered_as_a_bad_input_and_the_loop_goes_on():
    script = _Script(_answer(_call("read_file", "{not json", "c1")),
                     _answer(_call("submit_review", {"comments": []}, "c2")))
    run = _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                                    run_tool=lambda n, a: pytest.fail("a bad input must not run the tool"))
    assert run.verdict == {"comments": []}
    assert script.bodies[1]["input"][-1]["output"].startswith("(bad tool input")


def test_over_the_budget_the_tool_does_not_run_and_the_model_is_told_to_decide():
    script = _Script(_answer(_call("read_file", {"path": "a"}, "c1"), _call("read_file", {"path": "b"}, "c2")),
                     _answer(_call("submit_review", {"comments": []}, "c3")))
    ran = []
    run = _client(script).run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review",
                                    run_tool=lambda n, a: ran.append(a) or "ok", max_tool_calls=1)
    assert ran == [{"path": "a"}] and run.calls == 2
    assert "budget" in script.bodies[1]["input"][-1]["output"]


def test_each_request_is_one_row_priced_from_the_table_under_the_callers_stage():
    """Whole prompt 10,000: 6,000 read from the cache, 1,000 written to it, 3,000 uncached; 500 out (200 of it reasoning)."""
    script = _Script(_answer(_call("submit_review", {"comments": []}, "c"),
                             usage=_usage(total=10_000, read=6_000, write=1_000, out=500, reasoning=200)))
    client = _client(script)
    with stage("look"):
        client.run_tools(system="S", user="U", tools=TOOLS, final_tool="submit_review", run_tool=lambda n, a: "")
    (row,) = client.usage
    rate = PRICE_BY_MODEL[LUNA]
    want = (3_000 * rate.input + 1_000 * rate.cache_write + 6_000 * rate.cache_read + 500 * rate.output) / 1e6
    assert row["cost"] == pytest.approx(want) and row["cost_source"] == "table"
    assert (row["input"], row["uncached_input"], row["cache_write"], row["cache_read"], row["output"],
            row["thoughts"]) == (10_000, 3_000, 1_000, 6_000, 500, 200)
    assert row["provider"] == "openai" and row["key_name"] == "OPENAI_API_KEY" and row["stage"] == "look"
    assert row["effort"] == "high" and row["served"] == f"{LUNA}-2026-11-30"
    assert client.dollars() == pytest.approx(want)


def test_the_usage_the_vendor_really_sent_is_split_into_parts_of_the_whole_prompt():
    """The three usage objects are the vendor's own answers of 2026-12-21, verbatim: the first call writes the prompt to
    the cache, the next two read it. Each count below is read off that file, not computed by the code under test."""
    path = pathlib.Path(__file__).parent / "fixtures" / "openai_responses_usage_luna_2026-12-21.json"
    recorded = json.loads(path.read_text())
    script = _Script(*(_answer(_message("21"), usage=u, tier=recorded["service_tier"]) for u in recorded["usage"]))
    client = _client(script)
    for _ in recorded["usage"]:
        client.complete_text(system="S", user="U")
    parts = [(r["input"], r["uncached_input"], r["cache_write"], r["cache_read"], r["output"]) for r in client.usage]
    assert parts == [(7632, 3, 7629, 0, 5), (7632, 3, 16, 7613, 5), (7632, 3, 16, 7613, 5)]
    rate = PRICE_BY_MODEL[recorded["model"]]
    assert [r["cost"] for r in client.usage] == pytest.approx([
        (3 * rate.input + 7629 * rate.cache_write + 5 * rate.output) / 1e6,
        (3 * rate.input + 16 * rate.cache_write + 7613 * rate.cache_read + 5 * rate.output) / 1e6,
        (3 * rate.input + 16 * rate.cache_write + 7613 * rate.cache_read + 5 * rate.output) / 1e6,
    ])


def test_a_prompt_past_the_threshold_pays_the_long_rates_for_all_of_it():
    over = LONG_PROMPT_TOKENS + 1
    long, short = LONG_PROMPT_RATE[LUNA], PRICE_BY_MODEL[LUNA]
    assert call_cost(LUNA, uncached=over, cache_write=0, cache_read=0, output=1_000) == pytest.approx(
        (over * long.input + 1_000 * long.output) / 1e6)
    assert call_cost(LUNA, uncached=LONG_PROMPT_TOKENS, cache_write=0, cache_read=0, output=1_000) == pytest.approx(
        (LONG_PROMPT_TOKENS * short.input + 1_000 * short.output) / 1e6)


@pytest.mark.parametrize("usage, tier", [
    ({"input_tokens": 10, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 0}}, "default"),
    ({"input_tokens": 10, "output_tokens": 5}, "default"),
    (_usage(total=10, read=8, write=5), "default"),
    (_usage(), "flex"),
    (_usage(), None),
])
def test_a_call_the_table_cannot_price_is_unmeasured_not_free(usage, tier):
    """No cache-write count, no details at all, parts that add up past the whole, or served on a tier the table does not
    hold: the row's cost is `None` and the client's total is `None` — never a guess, never zero."""
    script = _Script(_answer(_message("{}"), usage=usage, tier=tier))
    client = _client(script)
    client.complete_text(system="S", user="U")
    assert client.usage[0]["cost"] is None and client.usage[0]["cost_source"] == "missing"
    assert client.dollars() is None


def _refusal(status, code=None, kind=None, headers=None):
    return httpx.Response(status, json={"error": {"message": "vendor text", "type": kind, "code": code, "param": None}},
                          headers={"x-request-id": "req_123", **(headers or {})})


@pytest.mark.parametrize("status, code, kind, said", [
    (401, "invalid_api_key", "invalid_request_error", KEY_REFUSED),
    (403, None, None, KEY_REFUSED),
    (429, "credit_balance_exhausted", "insufficient_quota", KEY_NO_CREDIT),
    (429, "project_spend_limit_exceeded", None, KEY_NO_CREDIT),
])
def test_a_refused_key_is_named_once_and_never_sent_again(status, code, kind, said):
    """The command's exit code and the worker's sentence read `client.key_refusal`, which reads the error's own answer."""
    script = _Script(_refusal(status, code, kind))
    client = _client(script)
    with pytest.raises(OpenAIError) as caught:
        client.complete_text(system="S", user="U")
    assert key_refusal(caught.value) == said and len(script.bodies) == 1
    assert "vendor text" not in str(caught.value) and caught.value.vendor_message == "vendor text"
    assert client.usage[0]["cost"] == 0.0 and client.usage[0]["outcome"] == "error"


def test_a_rate_limit_is_waited_out_for_as_long_as_the_vendor_asks():
    slept = []
    script = _Script(_refusal(429, "rate_limit_exceeded", "requests", headers={"retry-after": "3"}),
                     _refusal(503, "server_is_overloaded", "service_unavailable_error"),
                     _answer(_message("done")))
    client = _client(script, sleep=slept.append)
    assert client.complete_text(system="S", user="U") == "done"
    assert slept[0] == 3.0 and len(slept) == 2 and len(script.bodies) == 3
    (row,) = client.usage
    assert row["attempt"] == 2 and row["slept"] == pytest.approx(sum(slept), abs=1e-3) and row["outcome"] == "ok"


def test_a_bad_request_is_raised_at_once_and_is_no_key_refusal():
    script = _Script(_refusal(400, None, "invalid_request_error"))
    with pytest.raises(OpenAIError) as caught:
        _client(script).complete_text(system="S", user="U")
    assert key_refusal(caught.value) is None and len(script.bodies) == 1


def test_a_request_lost_after_it_was_sent_is_not_sent_again_and_its_cost_is_unmeasured():
    sent = []

    def handler(request):
        sent.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    client = OpenAIClient(replace(Config(), finder_model=LUNA), api_key="k", transport=httpx.MockTransport(handler),
                          sleep=lambda s: None)
    with pytest.raises(httpx.ReadTimeout):
        client.complete_text(system="S", user="U")
    assert len(sent) == 1 and client.usage[0]["cost"] is None and client.dollars() is None


def test_a_model_the_table_does_not_price_is_refused_before_any_request():
    script = _Script()
    with pytest.raises(UnservedModel):
        _client(script).complete_text(system="S", user="U", model="gpt-9-nova")
    assert script.bodies == []


def test_an_effort_the_vendor_does_not_take_is_refused_and_think_off_sends_the_least():
    script = _Script(_answer(_message("ok")), _answer(_message("ok")))
    client = _client(script)
    with pytest.raises(ValueError, match="effort"):
        client.complete_text(system="S", user="U", effort="extreme")
    client.complete_text(system="S", user="U", think=False)
    client.complete_text(system="S", user="U", model="gpt-6.2-sol", think=False)
    assert [b["reasoning"]["effort"] for b in script.bodies] == ["none", "low"]


def test_a_structured_answer_is_strict_when_the_schema_allows_and_a_cut_answer_says_so():
    schema = TOOLS[1]["input_schema"]
    script = _Script(_answer(_message('{"comments": []}')),
                     _answer(_message('{"comments": ['), status="incomplete", reason="max_output_tokens"))
    client = _client(script)
    assert client.complete_structured(system="S", user="U", schema=schema, effort="low") == {"comments": []}
    fmt = script.bodies[0]["text"]["format"]
    assert fmt == {"type": "json_schema", "name": "answer", "schema": schema, "strict": True}
    assert script.bodies[0]["reasoning"] == {"effort": "low"}
    with pytest.raises(TruncatedResponse):
        client.complete_structured(system="S", user="U", schema=schema)


def test_the_key_is_required_when_none_is_handed_in(monkeypatch):
    from diffox.llm.envfile import MissingKeyError

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(MissingKeyError, match="OPENAI_API_KEY"):
        OpenAIClient(replace(Config(), finder_model=LUNA))
