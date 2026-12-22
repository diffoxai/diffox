"""`LLMClient.run_tools`: a model that reads the repository through tools, one billed row per request.

WHY IT EXISTS. The repository check (`verify/repo_check.py`) lets Claude Haiku 5.5 read the pull
request's files with read-only git tools before a finding is posted; until 2026-10-15 nothing in
`src/` could hand a model a tool, and `_first_text` raised on a reply that carried only `tool_use`.

The stand-in SDK below answers each request from a script, in the SDK's own block shapes.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from diffox.config import Config
from diffox.llm.call_stage import stage
from diffox.llm.client import LLMClient, call_cost

HAIKU = "claude-haiku-5-5"
TOOLS = [{"name": "read_file", "description": "d", "input_schema": {"type": "object"}},
         {"name": "submit_verdict", "description": "d", "input_schema": {"type": "object"}}]


def _use(name, args, ident):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=ident)


def _reply(*blocks, stop="tool_use", tokens=(1000, 200)):
    return SimpleNamespace(
        content=list(blocks), stop_reason=stop, model=HAIKU,
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1],
                              cache_creation_input_tokens=0, cache_read_input_tokens=0))


class _Stream:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._response


class _ScriptedSDK:
    """Answers request i with `script[i]`; keeps a COPY of each request's message list, because
    the loop grows one list in place and a reference would show every request its final form."""

    def __init__(self, script):
        self.script, self.requests, self.messages = list(script), [], self
        self._lock = threading.Lock()

    def stream(self, **kwargs):
        with self._lock:
            self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
            return _Stream(self.script.pop(0))


def _run(sdk, run_tool=lambda name, args: f"ran {name}", **kw):
    llm = LLMClient(Config(), client=sdk)
    with stage("repo_check"):
        got = llm.run_tools(system="s", user="u", tools=TOOLS, final_tool="submit_verdict",
                            run_tool=run_tool, model=HAIKU, effort="medium", **kw)
    return llm, got


def test_each_request_is_one_priced_row_under_the_callers_stage():
    sdk = _ScriptedSDK([_reply(_use("read_file", {"path": "a.py"}, "t1")),
                        _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t2"))])
    llm, got = _run(sdk)

    assert got.verdict == {"verdict": "HOLDS"}
    assert len(llm.usage) == 2 == len(sdk.requests)
    assert {row["stage"] for row in llm.usage} == {"repo_check"}
    want = call_cost(HAIKU, uncached=1000, cache_write=0, cache_read=0, output=200)
    assert [row["cost"] for row in llm.usage] == [pytest.approx(want)] * 2
    assert llm.dollars() == pytest.approx(2 * want)


def test_haiku_is_sent_the_tools_adaptive_thinking_and_its_effort():
    sdk = _ScriptedSDK([_reply(_use("submit_verdict", {"verdict": "UNSURE"}, "t1"))])
    _run(sdk)

    first = sdk.requests[0]
    assert first["tools"] == TOOLS
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"]["effort"] == "medium"


def test_the_transcript_carries_the_assistant_turn_unchanged_and_the_tool_result():
    """Thinking blocks go back exactly as they came: a model's thinking is bound to the turn
    that produced it, and an edited history is refused on the 5.5 models."""
    thinking = SimpleNamespace(type="thinking", thinking="", signature="sig")
    read = _use("read_file", {"path": "a.py"}, "t1")
    sdk = _ScriptedSDK([_reply(thinking, read),
                        _reply(_use("submit_verdict", {"verdict": "REFUTED"}, "t2"))])
    _run(sdk, run_tool=lambda name, args: "1  x = 1")

    second = sdk.requests[1]["messages"]
    assert second[1] == {"role": "assistant", "content": [thinking, read]}
    assert second[2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "1  x = 1"}]}


def test_the_budget_answers_the_model_instead_of_running_the_tool():
    ran = []
    sdk = _ScriptedSDK([_reply(_use("read_file", {"path": "a"}, "t1")),
                        _reply(_use("read_file", {"path": "b"}, "t2")),
                        _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t3"))])
    _, got = _run(sdk, run_tool=lambda name, args: ran.append(args) or "ok", max_tool_calls=1)

    assert ran == [{"path": "a"}]
    assert got.calls == 2
    assert "submit_verdict" in sdk.requests[2]["messages"][-1]["content"][0]["content"]
    assert got.seen[-1]["output"].startswith("(tool budget")


def test_a_reply_with_no_tool_is_no_verdict_and_not_a_crash():
    text = SimpleNamespace(type="text", text="I think it holds.")
    _, got = _run(_ScriptedSDK([_reply(text, stop="end_turn")]))
    assert got.verdict is None and got.stop == "end_turn"


def test_a_reply_cut_at_max_tokens_is_no_verdict_even_with_a_tool_block_in_it():
    """A tool block in a cut reply may carry a truncated input; it is never read as a decision."""
    cut = _reply(_use("submit_verdict", {"verdict": "REFUTED"}, "t1"), stop="max_tokens")
    _, got = _run(_ScriptedSDK([cut]))
    assert got.verdict is None and got.stop == "max_tokens"


def test_a_reply_that_failed_its_schema_is_discarded_and_the_request_sent_once_more():
    """The 5.6 models end such a reply as a billed 200; its tool block can be cut short, so nothing in it is run, read or
    sent back, and the second request is the first one again."""
    ran = []
    failed = _reply(_use("read_file", {"path": "a"}, "t0"), _use("submit_verdict", {"verdict": "REFUTED"}, "t1"),
                    stop="schema_enforcement_failed")
    sdk = _ScriptedSDK([failed, _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t2"))])
    llm, got = _run(sdk, run_tool=lambda name, args: ran.append(args) or "ok")

    assert got.verdict == {"verdict": "HOLDS"} and got.stop == "tool_use"
    assert ran == [] and got.calls == 0
    assert sdk.requests[1]["messages"] == sdk.requests[0]["messages"]
    assert len(llm.usage) == 2, "the discarded reply was billed, so it keeps its row"


def test_a_second_reply_in_a_row_that_failed_its_schema_is_no_verdict():
    failed = [_reply(_use("submit_verdict", {"verdict": "REFUTED"}, f"t{i}"), stop="schema_enforcement_failed")
              for i in range(2)]
    sdk = _ScriptedSDK(failed)
    _, got = _run(sdk)
    assert got.verdict is None and got.stop == "schema_enforcement_failed"
    assert len(sdk.requests) == 2


def test_two_failed_replies_on_two_turns_each_get_their_second_try():
    """The second try is the REQUEST's and not the run's: a long review that meets the failure on two turns still ends
    with its verdict."""
    def failed(ident):
        return _reply(_use("submit_verdict", {"verdict": "REFUTED"}, ident), stop="schema_enforcement_failed")

    sdk = _ScriptedSDK([failed("f1"), _reply(_use("read_file", {"path": "a"}, "t1")),
                        failed("f2"), _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t2"))])
    _, got = _run(sdk)
    assert got.verdict == {"verdict": "HOLDS"} and got.calls == 1
    assert len(sdk.requests) == 4


def test_a_structured_answer_that_failed_its_schema_is_refused_even_when_it_parses():
    text = SimpleNamespace(type="text", text='{"half": 1}')

    def ask(stop):
        llm = LLMClient(Config(), client=_ScriptedSDK([_reply(text, stop=stop)]))
        return llm.complete_structured(system="s", user="u", schema={"type": "object"}, model="claude-sonnet-5-6")

    assert ask("end_turn") == {"half": 1}, "POSITIVE CONTROL: the same text is an answer when the schema held"
    with pytest.raises(ValueError, match="schema_enforcement_failed"):
        ask("schema_enforcement_failed")


def test_a_tool_that_rejects_its_input_answers_the_model_and_the_loop_goes_on():
    def picky(name, args):
        raise ValueError("start must be an integer")

    sdk = _ScriptedSDK([_reply(_use("read_file", {"start": "[1, 2]"}, "t1")),
                        _reply(_use("submit_verdict", {"verdict": "UNSURE"}, "t2"))])
    _, got = _run(sdk, run_tool=picky)

    assert got.verdict == {"verdict": "UNSURE"}
    assert got.seen[0]["output"].startswith("(bad tool input: ValueError")


def test_the_turn_cap_ends_a_model_that_never_stops_asking():
    sdk = _ScriptedSDK([_reply(_use("read_file", {"path": str(i)}, f"t{i}")) for i in range(20)])
    llm, got = _run(sdk, max_tool_calls=2)
    assert got.verdict is None and got.stop == "turn_limit"
    assert len(llm.usage) == len(sdk.requests) < 20


def test_the_router_hands_the_loop_to_the_seat_that_serves_the_model():
    from diffox.llm.router import RoutingClient

    sdk = _ScriptedSDK([_reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t1"))])
    anthropic_seat = LLMClient(Config(), client=sdk)
    router = RoutingClient(Config(), {"claude-": anthropic_seat})
    got = router.run_tools(system="s", user="u", tools=TOOLS, final_tool="submit_verdict",
                           run_tool=lambda n, a: "", model=HAIKU, effort="medium")
    assert got.verdict == {"verdict": "HOLDS"}
    assert len(anthropic_seat.usage) == 1


def test_a_nudge_asks_once_more_for_the_final_tool_and_the_answer_is_read():
    """`nudges=1` (the look): a turn with text and no tool call is answered with one request for the final tool, and the
    verdict that follows is the run's. Both requests are billed rows."""
    text = SimpleNamespace(type="text", text="Here are the problems I found: ...")
    sdk = _ScriptedSDK([_reply(text, stop="end_turn"), _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t1"))])
    llm, got = _run(sdk, nudges=1)

    assert got.verdict == {"verdict": "HOLDS"} and len(llm.usage) == 2 == len(sdk.requests)
    nudge = sdk.requests[1]["messages"][-1]
    assert nudge["role"] == "user" and "call submit_verdict now" in nudge["content"]


def test_nudges_are_spent_and_then_the_loop_ends_as_without_them():
    text = SimpleNamespace(type="text", text="done")
    sdk = _ScriptedSDK([_reply(text, stop="end_turn"), _reply(text, stop="end_turn")])
    llm, got = _run(sdk, nudges=1)
    assert got.verdict is None and got.stop == "end_turn" and len(sdk.requests) == 2

    _, unasked = _run(_ScriptedSDK([_reply(text, stop="end_turn")]))
    assert unasked.verdict is None, "no nudge unless asked: every other caller keeps its measured loop"


def test_a_text_turn_is_the_answer_when_the_caller_asks_for_one():
    """`text_answer` (the console's question, `look.ask`): a turn with text and no tool call ends the loop with that text
    as the verdict, in ONE request, and the stop is the model's own, which is how the caller tells it from a final-tool
    verdict. A nudge left over is not spent: the answer was given."""
    text = SimpleNamespace(type="text", text="  INVITE_ONLY blocks every new user.  ")
    sdk = _ScriptedSDK([_reply(text, stop="end_turn")])
    llm, got = _run(sdk, text_answer="answer", nudges=1)

    assert got.verdict == {"answer": "INVITE_ONLY blocks every new user."}
    assert got.stop == "end_turn" and len(sdk.requests) == 1 == len(llm.usage)


def test_an_empty_text_turn_is_still_nudged_and_in_the_callers_own_words():
    """A turn that called no tool and wrote nothing is not an answer, so the nudge still asks — with `nudge`, the
    caller's sentence and not the look's "every problem you have verified" (which turned answers into problem lists)."""
    empty = SimpleNamespace(type="text", text="   ")
    sdk = _ScriptedSDK([_reply(empty, stop="end_turn"), _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t1"))])
    _, got = _run(sdk, text_answer="answer", nudges=1, nudge="(call submit_verdict now with your answer)")

    assert got.verdict == {"verdict": "HOLDS"} and got.stop == "tool_use"
    asked = sdk.requests[1]["messages"][-1]
    assert asked == {"role": "user", "content": "(call submit_verdict now with your answer)"}


def test_without_the_new_arguments_the_look_keeps_its_measured_nudge():
    """The default sentence is the look's, word for word: the look was measured with it (`look.pipeline`)."""
    text = SimpleNamespace(type="text", text="Here are the problems I found: ...")
    sdk = _ScriptedSDK([_reply(text, stop="end_turn"), _reply(_use("submit_verdict", {"verdict": "HOLDS"}, "t1"))])
    _run(sdk, nudges=1)
    assert sdk.requests[1]["messages"][-1]["content"] == (
        "(no tool was called — call submit_verdict now with every problem you have verified, or with an empty list)")


def test_the_router_passes_the_new_arguments_only_when_a_caller_asks():
    """`RoutingClient.run_tools` forwards `nudge` and `text_answer` only when set, so the repository check and the look
    send their seat exactly the call they sent before."""
    from diffox.llm.router import RoutingClient

    class _Seat:
        def __init__(self):
            self.calls = []

        def run_tools(self, **kwargs):
            self.calls.append(kwargs)
            return None

    seat = _Seat()
    router = RoutingClient(Config(), {"claude-": seat})
    base = dict(system="s", user="u", tools=TOOLS, final_tool="submit_verdict", run_tool=lambda n, a: "", model=HAIKU)
    router.run_tools(**base)
    router.run_tools(**base, nudges=1, nudge="(ask)", text_answer="answer")

    assert not {"nudges", "nudge", "text_answer"} & set(seat.calls[0])
    assert {k: seat.calls[1][k] for k in ("nudges", "nudge", "text_answer")} == {
        "nudges": 1, "nudge": "(ask)", "text_answer": "answer"}
