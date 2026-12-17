# tests/test_llm.py
import json
from types import SimpleNamespace

import pytest

from diffox.config import Config
from diffox.llm.client import LLMClient
from diffox.llm.schemas import (
    FINDING_LIST_SCHEMA,
    INTENT_SCHEMA,
)
from tests.fakes import FakeLLMClient, RecordedCall


class _StubStream:
    """Context manager shaped like `client.messages.stream(...)`.

    The engine streams every request — not for speed, but because the SDK refuses
    a non-streaming call whose `max_tokens` could run past ten minutes, and
    `max_tokens` has to be large since reasoning shares it. A stub that kept
    faking `create` would test a path the engine no longer takes.
    """

    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._response


class _StubMessages:
    def __init__(self, response_text):
        self.response_text = response_text
        self.calls = []

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        return _StubStream(SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.response_text)],
            stop_reason="end_turn",
        ))


class _StubAnthropic:
    def __init__(self, response_text):
        self.messages = _StubMessages(response_text)


# ---- LLMClient request shaping (deterministic; injected stub, no network) ----

def test_complete_structured_parses_json_and_applies_defaults():
    stub = _StubAnthropic(json.dumps({"findings": []}))
    # EXPLICIT finder id, not the default. This asserts that the Anthropic client
    # falls back to `config.finder_model` for an unnamed model — which is true
    # whatever the default is. Pinning it to the default made this test fail the day
    # the shipped finder moved to Flash, for a reason that had nothing to do with
    # the fallback it exists to cover.
    # AND THE EFFORT IS EXPLICIT FOR THE SAME REASON THE MODEL IS. The assertion below is
    # about the mapping `effort -> output_config`, which is true whatever the shipped dial
    # says; reading it from the default made this test fail on 2026-09-22 when the seat
    # moved to `low`, for a reason that has nothing to do with the mapping it covers.
    llm = LLMClient(Config(finder_model="claude-sonnet-5", effort="high"), client=stub)
    result = llm.complete_structured(
        system="you are a finder", user="the diff", schema=FINDING_LIST_SCHEMA
    )
    assert result == {"findings": []}
    call = stub.messages.calls[0]
    assert call["model"] == "claude-sonnet-5"  # the configured finder
    assert call["system"] == "you are a finder"
    assert call["messages"] == [{"role": "user", "content": "the diff"}]
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"]["effort"] == "high"
    assert call["output_config"]["format"] == {
        "type": "json_schema",
        "schema": FINDING_LIST_SCHEMA,
    }
    # forbidden sampling params must never be sent
    for banned in ("temperature", "top_p", "top_k", "budget_tokens"):
        assert banned not in call


def test_complete_structured_splits_cache_prefix():
    stub = _StubAnthropic(json.dumps({"summary": "s", "change_type": "fix"}))
    llm = LLMClient(Config(), client=stub)
    llm.complete_structured(
        system="volatile lens body",
        user="claim",
        schema=INTENT_SCHEMA,
        model="claude-opus-4-8",
        effort="max",
        cache_prefix="STABLE CONTEXT PACK",
    )
    call = stub.messages.calls[0]
    assert call["model"] == "claude-opus-4-8"
    assert call["output_config"]["effort"] == "max"
    assert call["system"] == [
        {
            "type": "text",
            "text": "STABLE CONTEXT PACK",
            "cache_control": {"type": "ephemeral"},
        },
        {"type": "text", "text": "volatile lens body"},
    ]


def test_structured_haiku_omits_thinking_and_effort():
    stub = _StubAnthropic(json.dumps({"x": 1}))
    llm = LLMClient(Config(), client=stub)
    llm.complete_structured(
        system="s", user="u", schema={"type": "object"}, model="claude-haiku-4-5"
    )
    call = stub.messages.calls[0]
    assert "thinking" not in call
    assert "effort" not in call["output_config"]
    assert call["output_config"]["format"]["schema"] == {"type": "object"}


def test_complete_text_returns_text_block():
    stub = _StubAnthropic("plain answer")
    llm = LLMClient(Config(), client=stub)
    out = llm.complete_text(system="s", user="u", model="claude-sonnet-5")
    assert out == "plain answer"
    call = stub.messages.calls[0]
    assert "output_config" in call and "format" not in call["output_config"]


# ---- Schema well-formedness ----

def test_finding_list_schema_is_structured_output_safe():
    items = FINDING_LIST_SCHEMA["properties"]["findings"]["items"]
    assert items["additionalProperties"] is False
    props = set(items["properties"])
    assert props == {
        "file",
        "line",
        "existing_code",
        "claim",
        "failure_scenario",
        "severity",
        "category",
        "fix",
        "self_confidence",
    }
    assert set(items["required"]) == props  # all properties required
    assert items["properties"]["existing_code"]["type"] == "string"
    assert items["properties"]["line"]["type"] == ["integer", "null"]
    assert items["properties"]["fix"]["type"] == ["string", "null"]
    assert "critical" in items["properties"]["severity"]["enum"]
    assert "silent_failure" in items["properties"]["category"]["enum"]


def test_other_schemas_shapes():
    """The intent's, the one other schema left since the corridor's verdict schema went with the lens engine on
    2026-11-24 (step 6b-3)."""
    assert set(INTENT_SCHEMA["properties"]) == {"summary", "change_type"}
    assert INTENT_SCHEMA["additionalProperties"] is False
    assert set(INTENT_SCHEMA["required"]) == set(INTENT_SCHEMA["properties"])


# ---- FakeLLMClient (the shared test double) ----

def test_fake_llm_client_queues_and_records():
    fake = FakeLLMClient()
    fake.queue_structured({"findings": [1]})
    fake.queue_structured({"findings": [2]})
    fake.queue_text("verdict text")

    r1 = fake.complete_structured(system="s1", user="u1", schema={"type": "object"})
    r2 = fake.complete_structured(
        system="s2", user="u2", schema={}, model="claude-opus-4-8", effort="max"
    )
    t1 = fake.complete_text(system="s3", user="u3", cache_prefix="PREFIX")

    assert r1 == {"findings": [1]}
    assert r2 == {"findings": [2]}
    assert t1 == "verdict text"
    assert len(fake.calls) == 3
    assert fake.calls[0].method == "complete_structured"
    assert fake.calls[0].system == "s1"
    assert fake.calls[1].model == "claude-opus-4-8"
    assert fake.calls[1].effort == "max"
    assert fake.calls[2].method == "complete_text"
    assert fake.calls[2].cache_prefix == "PREFIX"


def test_fake_llm_client_raises_when_queue_empty():
    fake = FakeLLMClient()
    with pytest.raises(AssertionError):
        fake.complete_structured(system="s", user="u", schema={})


def test_fake_llm_client_structured_list_seeds_fifo():
    fake = FakeLLMClient(structured=[{"a": 1}, {"a": 2}])
    r1 = fake.complete_structured(system="s", user="u", schema={})
    r2 = fake.complete_structured(system="s", user="u", schema={})
    assert r1 == {"a": 1}
    assert r2 == {"a": 2}


def test_fake_llm_client_structured_single_dict_returned_every_call_as_copy():
    fake = FakeLLMClient(structured={"score": 1})
    r1 = fake.complete_structured(system="s", user="u", schema={})
    # mutate the returned dict: reassign an existing key and add a new one
    r1["score"] = 999
    r1["extra"] = "junk"
    r2 = fake.complete_structured(system="s", user="u", schema={})
    assert r2 == {"score": 1}
    assert r1 is not r2


def test_fake_llm_client_structured_callable_receives_documented_kwargs():
    received = {}

    def responder(**kwargs):
        received.update(kwargs)
        return {"result": "ok"}

    fake = FakeLLMClient(structured=responder)
    result = fake.complete_structured(
        system="sys",
        user="usr",
        schema={"type": "object"},
        model="claude-opus-4-8",
        effort="max",
        cache_prefix="PFX",
    )
    assert result == {"result": "ok"}
    assert received == {
        "system": "sys",
        "user": "usr",
        "schema": {"type": "object"},
        "model": "claude-opus-4-8",
        "effort": "max",
        "cache_prefix": "PFX",
    }


def test_fake_llm_client_structured_responses_alias_seeds_fifo():
    fake = FakeLLMClient(structured_responses=[{"a": 1}, {"a": 2}])
    r1 = fake.complete_structured(system="s", user="u", schema={})
    r2 = fake.complete_structured(system="s", user="u", schema={})
    assert r1 == {"a": 1}
    assert r2 == {"a": 2}


def test_fake_llm_client_text_list_seeds_fifo():
    fake = FakeLLMClient(text=["first", "second"])
    t1 = fake.complete_text(system="s", user="u")
    t2 = fake.complete_text(system="s", user="u")
    assert t1 == "first"
    assert t2 == "second"


def test_fake_llm_client_text_single_str_returned_every_call():
    fake = FakeLLMClient(text="same answer")
    t1 = fake.complete_text(system="s", user="u")
    t2 = fake.complete_text(system="s", user="u")
    assert t1 == "same answer"
    assert t2 == "same answer"


def test_fake_llm_client_text_callable_receives_documented_kwargs():
    received = {}

    def responder(**kwargs):
        received.update(kwargs)
        return "dynamic text"

    fake = FakeLLMClient(text=responder)
    result = fake.complete_text(
        system="sys",
        user="usr",
        model="claude-sonnet-5",
        effort="high",
        cache_prefix="PFX",
    )
    assert result == "dynamic text"
    assert received == {
        "system": "sys",
        "user": "usr",
        "model": "claude-sonnet-5",
        "effort": "high",
        "cache_prefix": "PFX",
    }


def test_fake_llm_client_handler_used_for_both_methods_and_beats_queue():
    calls = []

    def handler(method, kwargs):
        calls.append((method, kwargs))
        if method == "complete_structured":
            return {"handled": True}
        return "handled text"

    fake = FakeLLMClient(
        handler=handler,
        structured=[{"queued": True}],
        text=["queued text"],
    )
    r = fake.complete_structured(system="s", user="u", schema={"type": "object"})
    t = fake.complete_text(system="s", user="u")

    assert r == {"handled": True}
    assert t == "handled text"
    assert calls[0][0] == "complete_structured"
    assert calls[0][1]["schema"] == {"type": "object"}
    assert calls[1][0] == "complete_text"

    # Prove the seeded queues were never touched while the handler was
    # active: remove the handler and the still-intact queued values pop out.
    fake._handler = None
    assert fake.complete_structured(system="s", user="u", schema={}) == {
        "queued": True
    }
    assert fake.complete_text(system="s", user="u") == "queued text"


def test_fake_llm_client_positional_config_with_keyword_args():
    cfg = Config()
    fake = FakeLLMClient(cfg, structured=[{"a": 1}], text=["hello"])
    assert fake.config is cfg
    assert fake.complete_structured(system="s", user="u", schema={}) == {"a": 1}
    assert fake.complete_text(system="s", user="u") == "hello"


def test_fake_llm_client_precedence_handler_then_callable_then_queue_then_single():
    def handler(method, kwargs):
        return {"source": "handler"}

    def responder(**kwargs):
        return {"source": "callable"}

    fake = FakeLLMClient(handler=handler, structured=responder)
    fake.queue_structured({"source": "queue"})

    # 1. handler beats callable and queue
    assert fake.complete_structured(system="s", user="u", schema={}) == {
        "source": "handler"
    }

    # 2. handler removed -> callable beats queue.
    # There is no public API to strip one convention from a fake that was
    # built with several at once, so this end-to-end precedence walk pokes
    # the private attributes directly to peel off each rung in turn.
    fake._handler = None
    assert fake.complete_structured(system="s", user="u", schema={}) == {
        "source": "callable"
    }

    # 3. callable removed -> queue wins
    fake._structured_fn = None
    assert fake.complete_structured(system="s", user="u", schema={}) == {
        "source": "queue"
    }

    # 4. queue drained -> single dict value wins
    assert len(fake._structured_q) == 0
    fake._structured_single = {"source": "single"}
    assert fake.complete_structured(system="s", user="u", schema={}) == {
        "source": "single"
    }


def test_fake_llm_client_constructor_list_and_queue_structured_share_one_queue():
    fake = FakeLLMClient(structured=[{"n": 1}, {"n": 2}])
    fake.queue_structured({"n": 3})
    results = [
        fake.complete_structured(system="s", user="u", schema={}) for _ in range(3)
    ]
    assert results == [{"n": 1}, {"n": 2}, {"n": 3}]


def test_fake_llm_client_calls_record_recorded_call_dataclass_with_all_fields():
    fake = FakeLLMClient(structured=[{"ok": True}])
    fake.complete_structured(
        system="sys",
        user="usr",
        schema={"type": "object"},
        model="claude-opus-4-8",
        effort="max",
        cache_prefix="PFX",
    )
    call = fake.calls[0]
    assert isinstance(call, RecordedCall)
    assert call.method == "complete_structured"
    assert call.system == "sys"
    assert call.user == "usr"
    assert call.model == "claude-opus-4-8"
    assert call.effort == "max"
    assert call.cache_prefix == "PFX"
    assert call.schema == {"type": "object"}


def test_a_retried_gemini_call_still_carries_its_context():
    """The retry dropped `cache_name`, so the second attempt saw NO context.

    `_call(self, system, user, schema, effort, _attempt=0, cache_name=None)` was
    re-entered as `self._call(system, user, schema, effort, _attempt + 1)`. With
    the cache attached, `complete_structured` deliberately sends the prefix ONLY in
    the cache (`body = user if name else ...`), so losing `cache_name` does not
    fall back to an inline prefix - it removes the diff, the file context and every
    derived section from the request entirely.

    Measured on a 4037-character context pack, the retried attempt carried 13
    characters and no cached content. Nothing raises, the model answers, and the
    lens reports on an empty change: a silent recall loss that fires precisely
    under the 429/503 pressure that makes retries happen at all.
    """
    import types as pytypes

    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    sent = []

    class _Models:
        def __init__(self):
            self.n = 0

        def generate_content(self, *, model, contents, config):
            self.n += 1
            sent.append({"contents": contents,
                         "cached": getattr(config, "cached_content", None)})
            if self.n == 1:
                raise RuntimeError("503 UNAVAILABLE: model overloaded")
            response = pytypes.SimpleNamespace()
            response.text = '{"findings": []}'
            response.usage_metadata = pytypes.SimpleNamespace(
                prompt_token_count=1, candidates_token_count=1,
                thoughts_token_count=0, cached_content_token_count=0)
            response.candidates = [pytypes.SimpleNamespace(finish_reason="STOP")]
            return response

    client = GeminiClient.__new__(GeminiClient)
    client.config = Config()
    client.model = "gemini-3.6-flash"
    client.retries = 2
    client.backoff = 0
    client.service_tier = None
    client.fallback_tier = None
    client.usage = []
    client.tiers_used = []
    client._init_cache_ledger(600)
    client._client = pytypes.SimpleNamespace(models=_Models())
    client._RETRYABLE = ("503", "UNAVAILABLE", "429")
    client._cache_for = lambda prefix, system: "cachedContents/ctx"
    # The stubbed `_cache_for` hands out a name the fake provider never created, so
    # the release path has nothing to delete and must not care.
    client._release_cache = lambda name: None

    client.complete_structured(system="You are a lens.", user="Find defects.",
                               schema={"type": "object"},
                               cache_prefix="## DIFF\n" + "x" * 4000)

    assert len(sent) == 2, "the retryable error must produce a second attempt"
    assert sent[1]["cached"] == sent[0]["cached"] == "cachedContents/ctx", (
        f"the retry lost its context: {sent[1]}"
    )


# --- what an explicit cache COSTS, which nothing has ever recorded ---------------

def _gemini_with_fake_caches(created: list):
    """A GeminiClient whose `caches.create` succeeds and is observable.

    Built field by field rather than through `__init__` for the same reason the
    tests above are: the constructor requires an API key and a `google.genai`
    install, and neither is available to a unit test.
    """
    import types as pytypes

    from diffox.llm.gemini import GeminiClient

    class _Caches:
        def create(self, *, model, config):
            created.append({"model": model, "ttl": config.ttl,
                            "contents": config.contents,
                            "system": config.system_instruction})
            return pytypes.SimpleNamespace(name=f"cachedContents/{len(created)}")

    client = GeminiClient.__new__(GeminiClient)
    client.config = Config()
    client.model = "gemini-3.6-flash"
    client.usage = []
    client.tiers_used = []
    client._cache_min = 1024
    client._client = pytypes.SimpleNamespace(caches=_Caches())
    # THE CONSTRUCTOR'S OWN INITIALISER, not a hand-written copy of it. Every cache
    # field this client has ever grown was added to `__init__` and then to this
    # helper separately, and the second edit is the one that gets forgotten — a
    # fixture that describes the author's idea of the schema rather than the code.
    client._init_cache_ledger(600)
    return client


def test_the_constructor_opens_the_cache_ledger() -> None:
    """The helper above sets `cache_events` by hand, exactly as it sets `usage`, so
    on its own it would pass against a client that never initialises the list. This
    is the test that pins the real constructor."""
    from diffox.llm.gemini import GeminiClient

    # THE GEMINI SEAT, NAMED: the ledger under test is this client's, and the
    # shipped stages no longer route to it.
    client = GeminiClient(Config(finder_model="gemini-3.7-flash"),
                          api_key="unit-test-key")

    assert client.cache_events == []


def test_creating_a_cache_records_what_it_will_be_billed_for() -> None:
    """The cost of an explicit cache is storage x tokens x ttl, and nothing in this
    client has ever recorded any of the three.

    `dollars()` therefore reports a Gemini bill with no storage term at all, and the
    shipped ensemble creates ONE ENTRY PER LENS over the same block — so the term it
    omits scales with the lens count. The measurement cannot be made from
    `self.usage`, because `_cache_for` appends nothing to it: a create is not a
    generate call and leaves no trace at all.
    """
    created: list = []
    client = _gemini_with_fake_caches(created)
    prefix = "## DIFF\n" + "x" * 8000

    client._cache_for(prefix, "You are the Security lens.")

    assert len(created) == 1, "precondition: the fake must have been asked to create"
    assert len(client.cache_events) == 1, (
        f"a created cache left no record: {client.cache_events}"
    )
    event = client.cache_events[0]
    assert event["ttl_seconds"] == 600
    assert event["name"] == "cachedContents/1"
    # Storage is billed on what the entry HOLDS, which is the prefix AND the system
    # instruction that `_cache_for` pins alongside it — leaving the system prompt out
    # understates every entry by the size of a lens prompt.
    assert event["chars"] == len(prefix) + len("You are the Security lens.")


def test_a_second_lens_over_one_block_records_a_second_entry() -> None:
    """The shape that makes the omitted term matter. The key is (prefix, system), so
    N lenses over ONE byte-identical block create N entries, each held for the full
    ttl and each read exactly once."""
    created: list = []
    client = _gemini_with_fake_caches(created)
    prefix = "## DIFF\n" + "x" * 8000

    client._cache_for(prefix, "You are the Security lens.")
    client._cache_for(prefix, "You are the Concurrency lens.")
    client._cache_for(prefix, "You are the Security lens.")  # memo hit, not a create

    assert len(created) == 2
    assert len(client.cache_events) == 2


def test_cache_events_do_not_desynchronise_usage_from_its_tiers() -> None:
    """The bug this record was nearly written as. `dollars()` pairs `usage[i]` with
    `tiers_used[i]` POSITIONALLY (gemini.py), so appending a create to `usage` would
    shift every later call onto the wrong tier and silently mis-price a whole run —
    a measurement defect introduced by an instrument meant to remove one."""
    created: list = []
    client = _gemini_with_fake_caches(created)

    client._cache_for("## DIFF\n" + "x" * 8000, "lens")

    assert client.usage == [], "a create is not a generate call"
    assert len(client.usage) == len(client.tiers_used)
    # `_Caches.create` above (like the real SDK on a response with no usage metadata)
    # reports no token count, so the entry it records carries `tokens: None`. Since
    # 2026-08-16 that makes the RUN unpriceable rather than free: `dollars()` returns
    # `None`, never a silent `0.0` that would under-bill by exactly the storage term.
    assert client.dollars() is None, (
        "an unpriced cache entry must make the run unpriceable, not free"
    )


def test_a_refused_cache_records_no_event() -> None:
    """`_cache_for` negative-caches a refusal and returns None. Recording an event
    there would bill storage for an entry that does not exist."""
    import types as pytypes

    class _Caches:
        def create(self, *, model, config):
            raise RuntimeError("cache quota exceeded")

    created: list = []
    client = _gemini_with_fake_caches(created)
    client._client = pytypes.SimpleNamespace(caches=_Caches())

    assert client._cache_for("## DIFF\n" + "x" * 8000, "lens") is None
    assert client.cache_events == []


def test_a_block_under_the_minimum_records_no_event() -> None:
    """Below `_cache_min` no cache is created, so there is nothing to bill."""
    created: list = []
    client = _gemini_with_fake_caches(created)

    assert client._cache_for("short", "lens") is None
    assert created == []
    assert client.cache_events == []


# --- the K2 panel sends one prompt three times ----------------------------------

def _kwargs(cache_user: bool) -> dict:
    """The request `LLMClient` would build for a seat call."""
    client = LLMClient(Config(), client=object())
    return client._base_kwargs("SKEPTIC SYSTEM", "FILE: a.py\nCLAIM: c\n\nCODE:\nx = 1",
                               "claude-opus-5", "high", None, cache_user=cache_user)


def test_the_user_turn_can_be_marked_for_the_cache() -> None:
    """K2's three seats send a byte-identical system AND user under the shipped
    `diverse_skeptics=False`, so seats 2 and 3 re-pay full input price for a block
    seat 1 already sent. Marking the user turn lets them read it instead.

    NOT routed through `cache_prefix`: that block is prepended to the SYSTEM prompt,
    which would put the code slice ahead of the skeptic's instructions and break the
    context-asymmetry contract `k2_adversarial` documents. That is a prompt change,
    and a prompt change owes an A/B.
    """
    blocks = _kwargs(True)["messages"][0]["content"]

    assert blocks == [{
        "type": "text",
        "text": "FILE: a.py\nCLAIM: c\n\nCODE:\nx = 1",
        "cache_control": {"type": "ephemeral"},
    }]


def test_the_marked_turn_is_token_identical_to_the_unmarked_one() -> None:
    """The mechanical proof that this is not a prompt change. `cache_control` is
    request metadata, not content: the text the model reads is the same bytes in the
    same order, so no A/B is owed and no measurement is invalidated."""
    plain = _kwargs(False)["messages"][0]["content"]
    marked = _kwargs(True)["messages"][0]["content"]

    assert isinstance(plain, str)
    assert "".join(b["text"] for b in marked) == plain


def test_the_default_leaves_the_request_byte_identical() -> None:
    """Every other stage keeps the frozen shape: a bare string, no block list."""
    assert _kwargs(False)["messages"] == [
        {"role": "user", "content": "FILE: a.py\nCLAIM: c\n\nCODE:\nx = 1"}
    ]


def test_the_system_block_is_untouched_by_a_marked_user_turn() -> None:
    """The two mechanisms are independent: `cache_prefix` marks the system prefix,
    `cache_user` marks the user turn. Marking one must not silently restructure the
    other, or a stage using both would move its breakpoints without saying so."""
    assert _kwargs(True)["system"] == "SKEPTIC SYSTEM"


def test_the_cache_event_records_the_tokens_the_provider_just_reported() -> None:
    """`caches.create` returns `usage_metadata.total_token_count` — the exact
    quantity storage is billed on — and the first version of this record threw it
    away in favour of a character count.

    Storage is $1 per 1M TOKENS per hour, so pricing from characters forces whoever
    computes the bill later to pick a divider. This repo's own precedent is `//4`
    (`gemini.py`), source diffs run nearer 3, and CJK or base64 content 1-2 — a
    25%-to-4x undetectable error, in a record whose stated purpose is "record first,
    price after, because guessing is how the Opus rate sat 3x wrong for a year".
    """
    import types as pytypes

    from diffox.llm.gemini import GeminiClient

    class _Caches:
        def create(self, *, model, config):
            return pytypes.SimpleNamespace(
                name="cachedContents/1",
                usage_metadata=pytypes.SimpleNamespace(total_token_count=17663),
                expire_time="2026-08-10T12:34:56Z",
            )

    client = GeminiClient.__new__(GeminiClient)
    client.config, client.model = Config(), "gemini-3.6-flash"
    client.usage, client.tiers_used = [], []
    client._cache_min = 1024
    client._init_cache_ledger(600)
    client._client = pytypes.SimpleNamespace(caches=_Caches())

    client._cache_for("## DIFF\n" + "x" * 8000, "lens")

    event = client.cache_events[0]
    assert event["tokens"] == 17663
    assert event["expire_time"] == "2026-08-10T12:34:56Z"
    # The character count stays as a fallback for a provider response that omits
    # usage metadata — it is a worse unit, not a wrong one.
    assert event["chars"] == 8008 + len("lens")


def test_a_cache_event_survives_a_provider_that_reports_no_usage() -> None:
    """`usage_metadata` is not guaranteed. A missing count must leave the field
    absent-but-present rather than crashing the review that was about to run."""

    created: list = []
    client = _gemini_with_fake_caches(created)

    client._cache_for("## DIFF\n" + "x" * 8000, "lens")

    assert client.cache_events[0]["tokens"] is None


def test_every_client_accepts_the_same_call_surface() -> None:
    """K2 calls `complete_structured(..., cache_user=...)` through whatever client
    the router picks. Each client is strict-keyword with no `**kwargs`, so a class
    that missed the parameter raises TypeError mid-corridor — AFTER HUNT and K1 have
    already been billed. The comments in those files assert exactly this risk and
    nothing tested it: deleting any of the four signatures left the suite green.
    """
    import inspect

    from diffox.llm.exec_client import ExecClient
    from diffox.llm.gemini import GeminiClient
    from diffox.llm.router import RoutingClient

    required = {"system", "user", "schema", "model", "effort",
                "cache_prefix", "cache_user"}
    clients = [LLMClient, GeminiClient, ExecClient, RoutingClient, FakeLLMClient]
    for cls in clients:
        params = set(inspect.signature(cls.complete_structured).parameters)
        missing = required - params
        assert not missing, f"{cls.__name__}.complete_structured is missing {missing}"

    text_required = required - {"schema"}
    for cls in clients:
        params = set(inspect.signature(cls.complete_text).parameters)
        missing = text_required - params
        assert not missing, f"{cls.__name__}.complete_text is missing {missing}"


# --- what an explicit cache costs for HOW LONG, which nothing ever ended ----------
#
# Measured on `holdout_g37` before this section existed: 252 entries, 274,446 cached
# tokens read per PR against 260,638 entry tokens created — 1.05 reads per entry —
# each entry billing 600s of storage for one call's worth of use, $0.04345 of the
# arm's $0.34309 per PR. The provider contract these tests encode was probed, not
# assumed: `ttl="60s"` is accepted, `caches.delete` works, a call naming a deleted
# entry returns `403 PERMISSION_DENIED / CachedContent not found`, and
# `cached_content` cannot be sent alongside `system_instruction` at all.

def _gemini_with_a_real_looking_cache(*, tokens: int = 20_000, delete_fails: bool = False,
                                      generate=None):
    """A client whose fake provider can create, delete AND generate.

    One fixture for both halves of the lifetime question: the entry has to be created
    to be billed and deleted to stop being billed, and a test that stubs only one of
    the two proves nothing about the pair.
    """
    import types as pytypes

    from diffox.llm.gemini import GeminiClient

    deleted: list[str] = []

    class _Caches:
        def create(self, *, model, config):
            return pytypes.SimpleNamespace(
                name=f"cachedContents/{len(deleted) + 1}",
                usage_metadata=pytypes.SimpleNamespace(total_token_count=tokens),
                expire_time="2026-08-19T12:34:56Z",
            )

        def delete(self, *, name):
            if delete_fails:
                raise RuntimeError("500 INTERNAL")
            deleted.append(name)

    class _Models:
        def generate_content(self, **kwargs):
            if generate is not None:
                return generate(**kwargs)
            return pytypes.SimpleNamespace(
                text='{"findings": []}',
                usage_metadata=pytypes.SimpleNamespace(
                    prompt_token_count=tokens, candidates_token_count=10,
                    thoughts_token_count=100, cached_content_token_count=tokens),
                candidates=[pytypes.SimpleNamespace(finish_reason="STOP")],
            )

    client = GeminiClient.__new__(GeminiClient)
    client.config, client.model = Config(), "gemini-3.7-flash"
    client.usage, client.tiers_used = [], []
    client.retries, client.backoff = 2, 0
    client.service_tier = client.fallback_tier = None
    client._cache_min = 1024
    client._init_cache_ledger(600)
    client._client = pytypes.SimpleNamespace(caches=_Caches(), models=_Models())
    return client, deleted


def test_a_finished_call_releases_its_cache_entry() -> None:
    """The entry exists for one call and must stop existing when that call returns.

    Nothing ended an entry before this: `_cache_for` created it and the run walked
    away, so the provider stored it for the rest of the TTL. The delete is the whole
    saving and it changes no prompt byte, which is why it is testable here rather
    than only measurable in an arm.
    """
    client, deleted = _gemini_with_a_real_looking_cache()

    client.complete_structured(system="You are the Security lens.", user="Find defects.",
                               schema={"type": "object"},
                               cache_prefix="## DIFF\n" + "x" * 8000)

    assert deleted == ["cachedContents/1"], f"the entry was never deleted: {deleted}"
    event = client.cache_events[0]
    assert event["released"] is True
    assert event["lifetime_seconds"] is not None
    assert event["lifetime_seconds"] < 60, "a unit-test call cannot have lived a minute"


def test_a_released_entry_is_recreated_rather_than_named_again() -> None:
    """The memo must forget a deleted entry, or the next identical call names a
    resource the provider has thrown away — the `403` this file's `_CACHE_GONE`
    markers were probed from. `review._hunt_with_redraw` re-runs the whole ensemble
    when a lens died and the pool came back empty, so a second call with the same
    prefix AND system prompt is a shipped path, not a contrivance.
    """
    client, deleted = _gemini_with_a_real_looking_cache()
    prefix = "## DIFF\n" + "x" * 8000

    for _ in range(2):
        client.complete_structured(system="lens", user="go", schema={"type": "object"},
                                   cache_prefix=prefix)

    assert deleted == ["cachedContents/1", "cachedContents/2"], (
        f"the second call reused a deleted entry: {deleted}"
    )
    assert len(client.cache_events) == 2


def test_a_second_holder_keeps_the_entry_alive() -> None:
    """Refcounted, because 16 lens threads share one client and a check-then-delete
    race would pull the entry out from under a sibling that is still reading it.
    Deleting on the first release would be invisible in a single-threaded test and
    fatal in the ensemble.
    """
    client, deleted = _gemini_with_a_real_looking_cache()
    prefix = "## DIFF\n" + "x" * 8000

    first = client._cache_for(prefix, "lens")
    second = client._cache_for(prefix, "lens")   # a second holder, same entry
    assert first == second

    client._release_cache(first)
    assert deleted == [], "the entry was deleted while a second caller still held it"

    client._release_cache(second)
    assert deleted == [first]


def test_storage_is_priced_on_the_measured_lifetime_not_the_asked_ttl() -> None:
    """Storage is billed by duration, so the bill must read the duration that was
    MEASURED whenever one exists. Pricing a released entry at its TTL would report
    the saving as zero — the shape of defect this repo keeps finding: a real change
    invisible in the record that describes it.
    """
    client, _ = _gemini_with_a_real_looking_cache(tokens=1_000_000)

    client.complete_structured(system="lens", user="go", schema={"type": "object"},
                               cache_prefix="## DIFF\n" + "x" * 8000)

    ttl_price = 1.0 * client.CACHE_STORAGE_PER_MTOK_HOUR * (600 / 3600.0)
    total = client.dollars()
    assert total is not None
    calls = client._row_cost(client.usage[0], "standard")
    storage = total - calls
    assert storage < ttl_price / 100, (
        f"storage {storage} was priced at the TTL, not the measured lifetime"
    )


def test_a_delete_that_failed_is_priced_at_the_full_ttl() -> None:
    """The pessimistic branch, and it must be reachable: an entry we could not delete
    will be billed until it expires, and reporting the cheap number for it would be
    the `flex` defect again — a figure that describes a day the provider behaved.
    """
    client, deleted = _gemini_with_a_real_looking_cache(tokens=1_000_000,
                                                       delete_fails=True)

    client.complete_structured(system="lens", user="go", schema={"type": "object"},
                               cache_prefix="## DIFF\n" + "x" * 8000)

    assert deleted == []
    event = client.cache_events[0]
    assert event["released"] is False
    assert event["lifetime_seconds"] is None
    storage = client.dollars() - client._row_cost(client.usage[0], "standard")
    assert abs(storage - 1.0 * client.CACHE_STORAGE_PER_MTOK_HOUR * (600 / 3600.0)) < 1e-9


def test_a_vanished_cache_entry_costs_input_and_not_a_lens() -> None:
    """`403 PERMISSION_DENIED` is not in `_RETRYABLE`, so a cache that had expired or
    been deleted used to arrive at `run_ensemble` as a DEAD LENS — recall loss booked
    as a saving. The retry sends the prefix inline at full input rate and the miss is
    recorded, because a fallback nobody can see is a cost with no cause.
    """
    import types as pytypes

    seen: list[dict] = []

    def _generate(**kwargs):
        seen.append(kwargs)
        if getattr(kwargs["config"], "cached_content", None):
            raise RuntimeError(
                "403 PERMISSION_DENIED. {'error': {'code': 403, 'message': "
                "'CachedContent not found (or permission denied)'}}")
        return pytypes.SimpleNamespace(
            text='{"findings": [{"claim": "real"}]}',
            usage_metadata=pytypes.SimpleNamespace(
                prompt_token_count=20_000, candidates_token_count=10,
                thoughts_token_count=100, cached_content_token_count=0),
            candidates=[pytypes.SimpleNamespace(finish_reason="STOP")],
        )

    client, _ = _gemini_with_a_real_looking_cache(generate=_generate)

    out = client.complete_structured(system="lens", user="go", schema={"type": "object"},
                                     cache_prefix="## DIFF\n" + "x" * 8000)

    assert out == {"findings": [{"claim": "real"}]}, "the lens was lost, not repriced"
    assert len(client.cache_misses) == 1, f"the miss went unrecorded: {client.cache_misses}"
    assert client.cache_misses[0]["name"] == "cachedContents/1"
    assert len(seen) == 2 and getattr(seen[1]["config"], "cached_content", None) is None


def test_a_refused_cache_stays_refused_as_None_not_as_an_empty_string() -> None:
    """`_cache_for` memoises a refusal as `""` and its signature promises
    `Optional[str]`. The first lookup returns `None` correctly; the SECOND read the
    marker straight out of the memo and handed it back, so the negative path returned
    two different types for one state.

    Nothing consumed it wrongly — every caller here tests truthiness — which is exactly
    why a test is the right place for it: the contract is now pinned before a caller
    writes `if name is not None`.
    """
    import types as pytypes

    from diffox.llm.gemini import GeminiClient

    class _Caches:
        def create(self, *, model, config):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    client = GeminiClient.__new__(GeminiClient)
    client.config, client.model = Config(), "gemini-3.7-flash"
    client.usage, client.tiers_used = [], []
    client._cache_min = 1024
    client._init_cache_ledger(600)
    client._client = pytypes.SimpleNamespace(caches=_Caches())
    prefix = "## DIFF\n" + "x" * 8000

    assert client._cache_for(prefix, "lens") is None      # the refusal
    assert client._cache_for(prefix, "lens") is None      # the memo of the refusal
    assert client.cache_events == []
