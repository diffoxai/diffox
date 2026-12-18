# tests/llm/test_openrouter.py
"""The third vendor, and the `flash` tier that runs every stage on it.

`OpenRouterClient` is duck-typed to `LLMClient` exactly as `GeminiClient` is, so the
engine takes it unchanged. What it must NOT do is re-learn the lessons `gemini.py`
already paid for:

  * an unbounded request — a 50-PR run once sat at 36/50 for 13h42m with its
    process alive and healthy in `ps`;
  * a retry that drops the context it is retrying with — measured on a 4037-char
    pack, the retried attempt carried 13 characters, nothing raised, and the lens
    reported on an empty change;
  * an empty response swallowed as "no findings" rather than raised.

Two gates were measured against the live model before any of this was written, for
$0.000244: strict `json_schema` output parses, and quoted spans come back EXACT.
Neither is measured by any public index and both would have killed the design.
"""
from __future__ import annotations

import json

import pytest

from diffox.config import Config
from diffox.llm.openrouter import OpenRouterClient as _ORC

#: The default model's rates, READ FROM THE TABLE THAT SHIPS THEM rather than retyped.
#: Four assertions in this file were pinned to `(0.08, 0.252)` and went red on
#: 2026-08-18 when the price audit found the table stale against `/api/v1/models` — a
#: price move, not a behaviour change, so a red test here was noise about the wrong
#: thing. `CLAUDE.md`: *a number must not be hard-coded into a comment or an assertion
#: when it can be derived.* The MECHANISM each test asserts (reasoning billed inside
#: output, cache below fresh, the fallback used, the mismatch guard) is unchanged and
#: still fails if it breaks.
_IN, _OUT = _ORC.PRICE


#: A model the strict-schema path is still expected to take. The tests below
#: assert the SHAPE of a normal request, so their exemplar must be a model that is
#: not in `_NO_STRICT_JSON_SCHEMA` — `deepseek-v4-flash-0731` was that exemplar
#: until it joined the set, at which point six tests failed for the right reason.
#: Named rather than inlined so the next model to join the set breaks one line.
STRICT_MODEL = "x-ai/grok-4.6"


def _client(post, **kw):
    """An `OpenRouterClient` whose HTTP layer is a recording stub."""
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    c.config = kw.get("config", Config())
    c.model = kw.get("model", "deepseek/deepseek-v4-flash-0731")
    c.alias = kw.get("alias")
    c.retries = kw.get("retries", 2)
    c.backoff = 0.0
    c.usage = []
    c._api_key = "unit-test-key"
    c.reasoning = kw.get("reasoning")
    c.provider = kw.get("provider")
    c._warned_models = set()
    c._post = post
    return c


def _response(text="{}", *, prompt=100, completion=50, reasoning=40, cached=0):
    return {
        "choices": [{"message": {"content": text, "reasoning": "..."}}],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "completion_tokens_details": {"reasoning_tokens": reasoning},
            "prompt_tokens_details": {"cached_tokens": cached},
        },
    }


SCHEMA = {"type": "object", "properties": {"findings": {"type": "array"}}}


# --- request shape --------------------------------------------------------------

def test_the_schema_is_sent_as_a_strict_json_schema() -> None:
    """Measured against the live model: `response_format.json_schema` with
    `strict: true` returns parseable JSON. Every stage of the engine does
    `json.loads` on the answer, so this is not a nicety."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{"findings": []}'))[1], model=STRICT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    fmt = sent[0]["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"] is SCHEMA


def test_the_system_prompt_stays_a_system_message() -> None:
    """The lens instructions are the system turn and the case is the user turn, the
    same split every other client makes — `k2_adversarial`'s context-asymmetry
    contract depends on the code slice NOT preceding the skeptic's instructions."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1], model=STRICT_MODEL)

    c.complete_structured(system="LENS", user="CASE", schema=SCHEMA)

    assert sent[0]["messages"] == [
        {"role": "system", "content": "LENS"},
        {"role": "user", "content": "CASE"},
    ]


# The block used to be prepended to the USER turn, on the assumption that "the
# provider's own automatic caching decides what the repeated prefix costs". Measured
# and false: this provider does no automatic caching for this model, and a block
# behind the per-lens system prompt could never be shared anyway. The contract is now
# `test_the_shared_block_is_marked_and_the_lens_prompt_follows_it`, which carries the
# four measurements that settled it.


def test_cache_user_is_accepted_and_ignored() -> None:
    """K2 passes it on every seat call. A client that rejected the keyword would
    raise mid-corridor, after HUNT and K1 had already been billed."""
    c = _client(lambda body: _response('{}'))

    c.complete_structured(system="s", user="u", schema=SCHEMA, cache_user=True)


@pytest.mark.parametrize("effort,expected", [
    ("low", "low"), ("medium", "medium"), ("high", "high"),
    ("xhigh", "high"), ("max", "high"),
])
def test_the_effort_vocabulary_maps_onto_the_reasoning_dial(effort, expected) -> None:
    """The engine speaks five levels; this provider takes three. `xhigh` and `max`
    saturate rather than erroring — a stage that asked for more thinking than the
    vendor offers should get the most it has, not a 400 in the middle of a review."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1])

    c.complete_structured(system="s", user="u", schema=SCHEMA, effort=effort)

    assert sent[0]["reasoning"] == {"effort": expected}


# --- the ledger -----------------------------------------------------------------

def test_usage_is_recorded_in_the_shape_the_ledger_persists() -> None:
    """`parallel_eval._one` stores these rows so a later correction is a re-pricing
    rather than a guess from the arm's tag name. The row must carry its own model."""
    c = _client(lambda body: _response('{}', prompt=1200, completion=900,
                                       reasoning=800, cached=1000))

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    row = c.usage[0]
    assert row["model"] == "deepseek/deepseek-v4-flash-0731"
    assert row["input"] == 1200
    assert row["output"] == 900
    assert row["thoughts"] == 800
    assert row["cached"] == 1000


def test_reasoning_tokens_are_billed_as_output() -> None:
    """The measured shape: 85% of this model's completion tokens are reasoning, and
    the provider counts them inside `completion_tokens`. Adding them again would
    double-count the term that dominates the bill."""
    c = _client(lambda body: _response('{}', prompt=0, completion=1_000_000,
                                       reasoning=850_000))

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.dollars() == pytest.approx(_OUT)


def test_cached_input_is_priced_below_fresh_input() -> None:
    """`prompt_tokens` INCLUDES the cached tokens, so billing it whole would price
    the cache at full rate and report no saving — the same trap `GeminiClient.dollars`
    documents."""
    fresh = _client(lambda body: _response('{}', prompt=1_000_000, completion=0))
    cached = _client(lambda body: _response('{}', prompt=1_000_000, completion=0,
                                            cached=1_000_000))

    fresh.complete_structured(system="s", user="u", schema=SCHEMA)
    cached.complete_structured(system="s", user="u", schema=SCHEMA)

    assert fresh.dollars() == pytest.approx(_IN)
    assert cached.dollars() < fresh.dollars()


# --- the failure modes gemini.py already paid for -------------------------------

def test_an_empty_answer_is_raised_not_returned_as_no_findings() -> None:
    """A budget spent before the answer begins must not read as a clean file."""
    c = _client(lambda body: _response(""))

    with pytest.raises(RuntimeError, match="empty response"):
        c.complete_structured(system="s", user="u", schema=SCHEMA)


def test_the_empty_response_message_names_the_model_actually_sent() -> None:
    """The diagnostic used to quote `self.model` unconditionally — the client's
    configured id, not the model the request actually named. Once a per-call
    `model=` is honoured, a `v4-pro` arm that comes back empty must not report
    "empty response from deepseek-v4-flash-0731": that sends the next
    investigation to the wrong seat."""
    c = _client(lambda body: _response(""), model="deepseek/deepseek-v4-flash-0731")

    with pytest.raises(RuntimeError, match=r"empty response from deepseek/deepseek-v4-pro"):
        c.complete_structured(system="s", user="u", schema=SCHEMA,
                              model="deepseek/deepseek-v4-pro")


def test_unparseable_output_says_so_loudly() -> None:
    """Still loud — but no longer a bare `ValueError`.

    It used to be whatever `json.loads` raised, which is a `JSONDecodeError` reading
    "Expecting value: line 1 column 1 (char 0)" and naming neither the model nor how much
    it said. The `flash_v2` run died on exactly that message after 24.4 minutes and
    the message was the entire evidence. `RuntimeError` now, naming the seat and the size
    of the answer; the callers that catch `ValueError` were checked and every one of them
    is a field coercion (`float`, `Enum`), not a wrapper around this call.

    🔴 IT NAMED THE TEXT ITSELF UNTIL THE QUOTE WAS FOUND IN POSTGRES. This asserted
    `match="not json at all"` — the model's own words, which reach `reviews.usage` and the
    operator console through `lens_failures` and are, for a finder, the customer's code.
    What the message must be loud ABOUT is unchanged; where the evidence may live is not.
    See `test_the_failure_does_NOT_quote_what_the_model_SAID`.
    """
    said = "not json at all"
    c = _client(lambda body: _response(said))

    with pytest.raises(RuntimeError) as exc:
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    # BOTH HALVES THE DOCSTRING PROMISES, because a length alone would pass against a
    # message that named no seat — which is the failure this test was written for.
    assert f"{len(said)} chars that are not JSON" in str(exc.value)
    assert _ORC.DEFAULT_MODEL in str(exc.value)


def test_the_unparseable_output_message_names_the_model_actually_sent() -> None:
    """Same self-confirming shape as the empty-response message: the diagnostic
    used to quote `self.model`, the client's configured id, rather than the model
    the failing request actually named."""
    c = _client(lambda body: _response("not json at all"),
                model=_ORC.DEFAULT_MODEL)

    with pytest.raises(RuntimeError, match=r"deepseek/deepseek-v4-pro was sent"):
        c.complete_structured(system="s", user="u", schema=SCHEMA,
                              model="deepseek/deepseek-v4-pro")


def test_a_retried_call_still_carries_its_context() -> None:
    """The measured defect on the Gemini side: the retry dropped the context and the
    lens reported on an empty change — silently, under exactly the 429/503 pressure
    that causes retries. Same body, or the retry is worse than the failure."""
    sent = []

    def post(body):
        sent.append(body)
        if len(sent) == 1:
            raise _Retryable("503 UNAVAILABLE")
        return _response('{}')

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA,
                          cache_prefix="## DIFF\n" + "x" * 4000)

    assert len(sent) == 2, "a retryable error must produce a second attempt"
    assert sent[1]["messages"] == sent[0]["messages"], "the retry lost its context"


def test_a_non_retryable_error_is_not_retried() -> None:
    sent = []

    def post(body):
        sent.append(body)
        raise ValueError("400 invalid request")

    c = _client(post)
    with pytest.raises(ValueError):
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert len(sent) == 1


class _Retryable(RuntimeError):
    pass


def test_an_unknown_effort_does_not_reach_the_provider_verbatim() -> None:
    """A stage asking for a level this vendor does not sell must degrade, not 400.
    The corridor discovers such a mismatch AFTER HUNT has been billed."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1])

    c.complete_structured(system="s", user="u", schema=SCHEMA, effort="nonesuch")

    assert sent[0]["reasoning"]["effort"] in {"low", "medium", "high"}


def test_the_effort_levels_are_a_documented_assumption_not_a_measured_one() -> None:
    """Pins the SHAPE of the request, which is all that has been verified.

    Measured against the live model on one draw: all four forms are accepted, and
    `{"effort": "low"}` produced MORE reasoning (754 tokens) than `{"effort":
    "high"}` (380). That is not evidence the dial is inverted — it is evidence its
    effect is smaller than the noise at n=1. The mapping table carries the numbers;
    this test exists so a later reader does not mistake "the request is well formed"
    for "the level does what its name says".
    """
    from diffox.llm.openrouter import _REASONING

    assert set(_REASONING) == {"low", "medium", "high", "xhigh", "max"}
    assert set(_REASONING.values()) <= {"low", "medium", "high"}
    assert _REASONING["xhigh"] == _REASONING["max"] == "high", "saturate, never error"


# --- what the rate-limit docs actually say ---------------------------------------

def test_a_throttled_call_waits_as_long_as_the_provider_asked(monkeypatch) -> None:
    """OpenRouter returns `Retry-After` (and `X-RateLimit-Reset`) with a 429, and
    ignoring it is worse than not retrying at all.

    Paid models carry no platform-level request cap — the documented 20/minute
    applies to `:free` variants only — so a 429 here comes from the UPSTREAM
    provider, and its own window is the only thing that knows how long to wait. The
    fixed 2s/4s backoff burns both attempts inside six seconds; against a 30-second
    provider window that is a PR lost in a 50-way sweep, not a call retried.
    """
    from diffox.llm.openrouter import Throttled

    slept: list = []
    monkeypatch.setattr("diffox.llm.openrouter.time.sleep", slept.append)

    calls = {"n": 0}

    def post(body):
        calls["n"] += 1
        if calls["n"] == 1:
            raise Throttled("429 rate limit", retry_after=30.0)
        return _response('{}')

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert calls["n"] == 2
    assert slept == [30.0], f"waited {slept} instead of the window the provider named"


def test_an_unthrottled_retry_still_uses_the_backoff(monkeypatch) -> None:
    """A 5xx carries no window, so the exponential backoff remains the fallback."""
    slept: list = []
    monkeypatch.setattr("diffox.llm.openrouter.time.sleep", slept.append)

    calls = {"n": 0}

    def post(body):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("503 temporarily unavailable")
        return _response('{}')

    c = _client(post)
    c.backoff = 2.0
    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert slept == [2.0]


def test_a_payment_error_is_never_retried(monkeypatch) -> None:
    """402 means the balance is gone or a per-key cap is exhausted. Retrying spends
    latency on a condition that cannot clear, and in a 50-way sweep it multiplies a
    single billing problem by fifty."""
    slept: list = []
    monkeypatch.setattr("diffox.llm.openrouter.time.sleep", slept.append)
    calls = {"n": 0}

    def post(body):
        calls["n"] += 1
        raise RuntimeError("402 Payment Required: insufficient credits")

    c = _client(post)
    with pytest.raises(RuntimeError, match="402"):
        c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert calls["n"] == 1
    assert slept == []


def test_the_timeout_catches_a_hang_and_never_a_long_answer() -> None:
    """The timeout is for a HUNG REQUEST, and 60s was the wrong instrument.

    It was set to 60s off a 34-call sample, to cut a tail believed to be slow
    answers. 258 calls later the tail turned out to be answers that never came, and
    the two populations do not separate by duration at all:

        timeout   productive calls killed   dead calls killed
           30s          62 / 245  (25.3%)         9 / 13
           60s          36 / 245  (14.7%)         9 / 13
          120s          13 / 245  ( 5.3%)         7 / 13
          240s           0 / 245  ( 0.0%)         0 / 13

    The largest productive call generated 30,273 tokens (215s); the SMALLEST call
    that came back empty generated 279 (2s). Overlapping completely, so no duration
    tells them apart, and 60s was buying 9 of 13 runaways at the price of 36
    productive lenses — a recall tax dressed as a cost control.

    It also never needed to. A runaway does not hang; it hits `max_tokens` and
    RETURNS, empty. The ceiling already bounds it, and `_call_and_read` now recovers
    it with a reasoning-free retry — the instrument that can actually see the
    difference, because the difference is reasoning, not seconds.

    So the timeout goes back to guarding the failure it was written for, recorded in
    this file's header: a 50-PR run that sat at 36/50 for 13h42m with its process
    alive in `ps`. The contract below is that shape — longer than the longest
    response the ceiling permits — rather than a number to be re-tuned.
    """
    from diffox.llm.openrouter import OpenRouterClient
    import inspect

    sig = inspect.signature(OpenRouterClient.__init__).parameters
    default = sig["timeout"].default
    ceiling = Config().max_tokens if hasattr(Config(), "max_tokens") else 32_000
    RATE = 141.0  # tokens/s, this model, measured

    assert default * RATE > ceiling, (
        f"a {default}s timeout cuts a call still generating at {ceiling} tokens "
        f"({ceiling / RATE:.0f}s), so it fires on work rather than on a hang"
    )
    assert default <= 600, "and it must still fire — 13h42m was the failure it exists for"


# --- the provider's own number beats our arithmetic ------------------------------

def _response_with_cost(cost=0.000562, **kw):
    r = _response(**kw)
    r["usage"]["cost"] = cost
    return r


def test_the_request_asks_the_provider_what_it_charged() -> None:
    """`usage: {include: true}` makes the response carry `cost` and `cost_details`.

    This project spent a year reporting Opus at three times its real rate because a
    constant in a table was wrong and nothing ever compared it to an invoice. Where
    the provider will simply state the number, maintaining a table is choosing to
    repeat that.
    """
    sent = []
    c = _client(lambda body: (sent.append(body), _response_with_cost())[1])

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert sent[0]["usage"] == {"include": True}


def test_the_bill_is_the_providers_figure_when_it_gives_one() -> None:
    """Measured against the live API on one call: prompt 19, completion 1,996,
    reasoning 424. Our table said $0.000505; the provider charged $0.000562 — 11%
    more. The gap is not a rounding error, it is the open question about whether
    reasoning is inside `completion_tokens`, and asking removes the need to answer it.
    """
    c = _client(lambda body: _response_with_cost(0.000562, prompt=19,
                                                 completion=1996, reasoning=424))

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.usage[0]["cost"] == pytest.approx(0.000562)
    assert c.dollars() == pytest.approx(0.000562)


def test_the_table_is_the_fallback_when_the_provider_stays_quiet() -> None:
    """A response without `cost` must still price, or a provider change would
    silently report a free run."""
    c = _client(lambda body: _response(prompt=1_000_000, completion=0))

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.usage[0]["cost"] is None
    assert c.dollars() == pytest.approx(_IN)


def test_the_fallback_refuses_the_flash_sticker_for_a_different_model(capsys) -> None:
    """`--verify-model deepseek/deepseek-v4-pro` on the shared client is intended
    usage once the per-call model is honoured. Before that, every call on a client
    really was `self.model`, so pricing every row at `self.PRICE` was sound; now a
    row can carry a different model, and applying the flash sticker to it would
    silently understate exactly the number a model comparison exists to measure.

    `self.PRICE` is the default model's `(input, output)` pair; the row is 1M output
    tokens with no reported `cost`, so priced at flash's rate it would land on exactly
    that output figure — and the fallback must NOT land there for a row that was not
    sent to flash. Both bounds below derive from the table for the reason given at
    `_OUT`.
    """
    c = _client(lambda body: _response(prompt=0, completion=1_000_000),
                model=_ORC.DEFAULT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA,
                          model="deepseek/deepseek-v4-pro")

    assert c.usage[0]["cost"] is None
    assert c.usage[0]["model"] == "deepseek/deepseek-v4-pro"
    billed = c.dollars()
    assert billed != pytest.approx(_OUT), (
        "priced at flash's sticker rate despite the row naming a different model"
    )
    assert billed > _OUT, "the fallback for an unpriced model must over-report, not under"
    assert "deepseek/deepseek-v4-pro" in capsys.readouterr().err, (
        "a silently mispriced row is the exact failure this fallback exists to avoid"
    )


def test_the_fallback_still_uses_the_sticker_for_its_own_model() -> None:
    """The mismatch guard must not fire on the ordinary path — every HUNT/dedup
    call with no per-call `model=` at all, which is still most of the traffic."""
    c = _client(lambda body: _response(prompt=1_000_000, completion=0),
                model=_ORC.DEFAULT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.dollars() == pytest.approx(_IN)


def test_a_client_built_on_an_unpriced_model_does_not_borrow_the_default_sticker(capsys) -> None:
    """A client's own model is no promise of a row: a hand-run `--finder-model` can name an
    id the table does not hold, and so can an id whose row went when the gateway stopped
    serving it. Its rows carry `self.model`, so they used to skip the guard above and land
    silently on `self.PRICE`, the default model's sticker. Both bounds derive from the
    table, as in the guard's own test."""
    unpriced = "meta/muse-spark-1.3-contributor"
    assert unpriced not in _ORC.PRICE_BY_MODEL, "control: the id has no row"
    c = _client(lambda body: _response(prompt=0, completion=1_000_000), model=unpriced)

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.usage[0]["cost"] is None
    assert c.usage[0]["model"] == unpriced
    billed = c.dollars()
    assert billed != pytest.approx(_OUT), "priced at the default sticker for a model with no row"
    assert billed > _OUT, "the fallback for an unpriced model must over-report, not under"
    assert unpriced in capsys.readouterr().err, "the unpriced row must be named, not billed in silence"


def test_a_run_mixing_both_adds_them_once_each() -> None:
    """The row, not the run, decides which rule applies — a provider that starts or
    stops reporting mid-sweep must not double-count or drop a call."""
    calls = {"n": 0}

    def post(body):
        calls["n"] += 1
        return (_response_with_cost(0.001, prompt=0, completion=0) if calls["n"] == 1
                else _response(prompt=1_000_000, completion=0))

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.dollars() == pytest.approx(0.001 + _IN)


# --- caching: explicit breakpoints, because nothing else works -------------------

def test_the_shared_block_is_marked_and_the_lens_prompt_follows_it() -> None:
    """Measured, in this order, because the first three hypotheses were wrong.

        two byte-identical calls, block in the user turn      cached 0
        same block, different system prompt                   cached 0
        block moved into the system turn, no marking          cached 0
        block in the system turn WITH cache_control           cached 5,120 / 5,411

    So this provider does no automatic prompt caching at all for this model, and the
    only mechanism is an explicit breakpoint. It is worth having: across 107 real
    calls input was 33% of the bill and 1.9% of it was cached, so a working cache is
    ~30% of everything.

    The shape is `LLMClient._build_system`'s, deliberately — shared block first and
    marked, lens prompt after it, case in the user turn. Prefix caching only sees
    what precedes the first varying byte, so a block sitting behind the per-lens
    prompt can never be shared however it is marked. NOTE this reorders the prompt
    relative to what `flash50` measured (block in the user turn); it matches the
    arrangement the Anthropic tiers have always shipped.
    """
    sent = []
    c = _client(lambda body: (sent.append(body), _response_with_cost())[1], model=STRICT_MODEL)

    c.complete_structured(system="LENS", user="CASE", schema=SCHEMA,
                          cache_prefix="## DIFF\nshared")

    assert sent[0]["messages"] == [
        {"role": "system", "content": [
            {"type": "text", "text": "## DIFF\nshared",
             "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "LENS"},
        ]},
        {"role": "user", "content": "CASE"},
    ]


def test_without_a_shared_block_the_request_keeps_its_plain_shape() -> None:
    """Nothing to share, nothing to mark — and a one-off call must not pay a cache
    write for a block no later call can read."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response_with_cost())[1], model=STRICT_MODEL)

    c.complete_structured(system="LENS", user="CASE", schema=SCHEMA)

    assert sent[0]["messages"] == [
        {"role": "system", "content": "LENS"},
        {"role": "user", "content": "CASE"},
    ]


def test_the_marked_request_carries_the_same_text_as_the_unmarked_one() -> None:
    """The reorder is real and is called out; the CONTENT is not invented. Every
    byte that used to reach the model still does."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response_with_cost())[1], model=STRICT_MODEL)
    c.complete_structured(system="LENS", user="CASE", schema=SCHEMA,
                          cache_prefix="BLOCK")

    blocks = sent[0]["messages"][0]["content"]
    assert "".join(b["text"] for b in blocks) == "BLOCKLENS"
    assert sent[0]["messages"][1]["content"] == "CASE"


# --- the model that thinks itself to death --------------------------------------
#
# Measured on the 11-PR `flash50` arm: 13 of 258 calls returned NO content at all, five
# of them stopping at exactly the 32,000-token ceiling with the whole budget spent on
# reasoning. Those 13 calls were 17.3% of the bill and produced nothing — and because a
# dead lens is a lens whose findings never exist, they were also a silent recall loss.

def _empty(*, reasoning=32000, finish="length"):
    r = _response("", completion=reasoning, reasoning=reasoning)
    r["choices"][0]["finish_reason"] = finish
    return r


def test_a_lens_that_thought_itself_to_death_is_retried_without_reasoning() -> None:
    sent = []

    def post(body):
        sent.append(body)
        return _empty() if len(sent) == 1 else _response('{"findings": []}')

    c = _client(post)
    assert c.complete_structured(system="s", user="u", schema=SCHEMA) == {"findings": []}
    assert len(sent) == 2, "the dead call was not retried"
    assert sent[0]["reasoning"] != {"enabled": False}
    assert sent[1]["reasoning"] == {"enabled": False}, (
        "the retry must turn reasoning OFF — `effort` was measured non-monotonic and "
        "`reasoning.max_tokens` measured non-binding, so lowering either one retries "
        "into the same runaway"
    )


def test_the_retry_keeps_the_request_that_was_asked_for() -> None:
    """Everything except the reasoning dial survives, or the retry answers another
    question — the recall loss `gemini.py` records from a retry that dropped its
    context prefix."""
    sent = []

    def post(body):
        sent.append(body)
        return _empty() if len(sent) == 1 else _response('{"findings": []}')

    c = _client(post)
    c.complete_structured(system="SYS", user="USER", schema=SCHEMA,
                          cache_prefix="SHARED BLOCK")
    first, second = ({k: v for k, v in b.items() if k != "reasoning"} for b in sent)
    assert first == second


def test_the_thinking_that_bought_nothing_is_still_billed() -> None:
    """Both calls land in `usage`. The wasted one was charged; a ledger that hides it
    reports a cheaper run than the invoice."""
    sent = []

    def post(body):
        sent.append(body)
        return _empty() if len(sent) == 1 else _response('{"findings": []}')

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert len(c.usage) == 2
    assert c.usage[0]["output"] == 32000 and c.usage[0]["finish"] == "length"


def test_an_empty_answer_that_spent_no_reasoning_still_raises() -> None:
    """Not every empty response is a runaway. One that never thought will not be
    fixed by thinking less, and masking it would turn a broken provider into a clean
    file."""
    c = _client(lambda body: _empty(reasoning=0, finish="stop"))
    with pytest.raises(RuntimeError, match="empty response"):
        c.complete_structured(system="s", user="u", schema=SCHEMA)


def test_the_reasoning_free_retry_is_tried_once_not_in_a_loop() -> None:
    calls = []

    def post(body):
        calls.append(body)
        return _empty()

    c = _client(post)
    with pytest.raises(RuntimeError, match="empty response"):
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert len(calls) == 2, "a retry that can itself run away must not recurse"


def test_plain_text_calls_get_the_same_second_chance() -> None:
    """K2 seats and the intent check come through `complete_text`; a fix that only
    covered the structured path would leave the corridor dying the same way."""
    sent = []

    def post(body):
        sent.append(body)
        return _empty() if len(sent) == 1 else _response("VERDICT: keep")

    c = _client(post)
    assert c.complete_text(system="s", user="u") == "VERDICT: keep"
    assert sent[1]["reasoning"] == {"enabled": False}


# --- a 24-minute failure must name itself ----------------------------------------
#
# The flash_v2 run died after 24.4 minutes with the whole message being
# "Expecting value: line 1 column 1 (char 0)". That string is produced by TWO
# completely different failures — a gateway returning a 200 whose body is not JSON,
# and the model answering in prose despite a strict json_schema — and the fixes point
# in opposite directions. It named neither.

class _FakeResponse:
    def __init__(self, text, *, status=200, ctype="text/html"):
        self.text = text
        self.status_code = status
        self.headers = {"content-type": ctype}

    def json(self):
        return json.loads(self.text)


def test_a_gateway_body_that_is_not_json_says_what_it_was() -> None:
    from diffox.llm.openrouter import OpenRouterClient

    with pytest.raises(RuntimeError) as e:
        OpenRouterClient._parse(_FakeResponse("<html>502 Bad Gateway</html>"))
    msg = str(e.value)
    assert "502 Bad Gateway" in msg, "the body itself must reach the operator"
    assert "text/html" in msg, "content-type separates a gateway page from model output"


def test_a_gateway_body_that_is_not_json_is_retried() -> None:
    """Transient by nature, and the alternative is losing a PR that has already paid
    for every call before this one."""
    from diffox.llm.openrouter import _RETRYABLE, OpenRouterClient

    with pytest.raises(RuntimeError) as e:
        OpenRouterClient._parse(_FakeResponse(""))
    assert any(k in str(e.value).lower() for k in _RETRYABLE), (
        "an unparseable gateway response must match the retry vocabulary, or one "
        "hiccup in call 30 of 40 discards a PR that already paid for calls 1-29"
    )


def test_the_retry_actually_fires_on_an_unparseable_body(monkeypatch) -> None:
    """The vocabulary test above passes on a typo; this one calls the retry path."""
    monkeypatch.setattr("diffox.llm.openrouter.time.sleep", lambda s: None)
    calls = []

    def post(body):
        calls.append(body)
        if len(calls) == 1:
            from diffox.llm.openrouter import OpenRouterClient
            OpenRouterClient._parse(_FakeResponse("<html>502</html>"))
        return _response('{"findings": []}')

    c = _client(post)
    assert c.complete_structured(system="s", user="u", schema=SCHEMA) == {"findings": []}
    assert len(calls) == 2


@pytest.mark.parametrize("model,envelope", [
    # The default model is in `_NO_STRICT_JSON_SCHEMA`, so its request carries
    # `json_object` — and this test used to assert the message said `json_schema`,
    # i.e. it PINNED A FALSE SENTENCE about the request it had just made. The message
    # is now derived from `body["response_format"]`, so the parametrisation is what
    # keeps it honest: one model per envelope, each asserting its own.
    ("deepseek/deepseek-v4-flash-0731", "json_object"),
    (STRICT_MODEL, "json_schema"),
])
def test_prose_where_json_was_demanded_names_the_envelope_it_ignored(model, envelope) -> None:
    """The other half of the ambiguity: this one is the MODEL, and no retry of the
    gateway fixes it.

    🔴 THIS TEST WAS CALLED `..._quotes_the_prose` AND THAT IS THE DEFECT IT NOW GUARDS
    AGAINST. The prose was quoted into `reviews.usage` and the operator console; a finder's
    prose quotes the customer's code. What the message owes a reader is which seat, which
    envelope, how much came back and which rule the decoder broke — asserted here and,
    for the leak itself, in `test_the_failure_does_NOT_quote_what_the_model_SAID`.
    """
    said = "Here is my analysis of the diff:"
    c = _client(lambda body: _response(said), model=model)
    with pytest.raises(RuntimeError) as e:
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    msg = str(e.value)
    assert "Here is my analysis" not in msg, "the model's words are not the record"
    assert f"{len(said)} chars that are not JSON" in msg, "how much it said, instead"
    assert model in msg, "and which seat said it"
    assert envelope in msg, "say which envelope was asked for and ignored"


def test_the_two_failures_do_not_read_alike() -> None:
    from diffox.llm.openrouter import OpenRouterClient

    try:
        OpenRouterClient._parse(_FakeResponse(""))
    except RuntimeError as exc:
        gateway = str(exc)
    said = "not json"
    c = _client(lambda body: _response(said))
    try:
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    except RuntimeError as exc:
        model = str(exc)
    assert gateway != model
    # NEITHER may fall back to json's own wording ALONE. "Expecting value: line 1
    # column 1 (char 0)" is what both used to say, and saying ONLY that is what made
    # the `flash_v2` failure cost 24 minutes and name nothing.
    #
    # THE SUBSTRING BAN WAS A PROXY AND THE PROXY EXPIRED. What the rule protects is
    # that a reader learns which model, which envelope, and how much came back — and on
    # 2026-08-21 the opposite failure was measured: the decoder's sentence was the one
    # piece MISSING, so a second malformed-JSON class on the `oxalpha5b` arm could
    # not be named at all, its 300-char quote spent entirely on a long Java path. The
    # decoder's reason is now carried IN ADDITION, so the contract is asserted as what
    # the message must NAME rather than as a word it must avoid.
    #
    # 🔴 AND WHAT IT SAID IS NO LONGER ONE OF THOSE NAMES. `"not json"` — the body — stood
    # in this list, and the model half of this pair was where the customer's code entered
    # `reviews.usage`. The two messages still cannot read alike: the gateway half names an
    # HTTP status and a content type, this half names a seat, an envelope, a length and a
    # decoder rule.
    assert "Expecting value" not in gateway, "the gateway half has no decoder error"
    for named in ("deepseek/deepseek-v4-flash-0731", "json_object",
                  f"{len(said)} chars"):
        assert named in model, f"the model half must name {named}"
    assert said not in model, "and must not repeat what the model said"
    assert "not JSON from OpenRouter" in gateway
    # `json_object`, not `json_schema`: the default model is in
    # `_NO_STRICT_JSON_SCHEMA`, and the message now names the envelope the request
    # ACTUALLY carried rather than restating one. See the parametrised test above.
    assert "json_object" in model and "prose" not in gateway


# --- the arm that turns thinking off ---------------------------------------------
#
# 98% of this model's billed output is reasoning, and output is 63% of the flash bill,
# so thinking is ~62% of everything paid to this vendor. It is also ~62% of the
# GENERATION TIME, which makes the cost lever and the latency lever the same lever and
# the reasoning-off arm the one experiment that answers both.
#
# Deliberately NOT an effort level. `_REASONING` maps five engine levels onto three
# provider names whose effect measured non-monotonic; turning thinking off entirely is
# a different kind of decision and hiding it inside that lookup would make an arm's
# largest variable invisible in its own config.

def test_thinking_can_be_turned_off_for_an_arm() -> None:
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"findings": []}'))[1],
                reasoning="off")
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert sent[0]["reasoning"] == {"enabled": False}


def test_the_default_arm_still_thinks() -> None:
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"findings": []}'))[1])
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert sent[0]["reasoning"] != {"enabled": False}
    assert "effort" in sent[0]["reasoning"]


def test_the_environment_can_select_the_arm(monkeypatch) -> None:
    """So a sweep picks it up without a Config field. `_arm_fingerprint` stamps
    `vars(config)` into `_arm.json`, and adding a field there breaks `--resume` on
    every arm already on disk."""
    monkeypatch.setenv("PROOFREAD_REASONING", "off")
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    OpenRouterClient.__init__(c, Config(), api_key="k")
    assert c.reasoning == "off"


def test_an_arm_that_thought_is_distinguishable_from_one_that_did_not() -> None:
    """The artifact has to say which arm it was, and it does — without a new field.
    `thoughts` is recorded per call, so a reasoning-off run is provably one."""
    c = _client(lambda b: _response('{"findings": []}', reasoning=0), reasoning="off")
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert c.usage[0]["thoughts"] == 0


# --- the model that answers correctly in the wrong format ------------------------
#
# Measured on the `flash_on` arm: a K2 skeptic returned
#
#     'refuted: false\n\nConfidence: 0.95\n\nThe code at line 121 does literally
#      contain `-ms-align-items: $alignment;`...'
#
# despite `response_format: json_schema, strict: true`. The CONTENT is right and the
# FORMAT is wrong, so the answer was bought and then thrown away — and it took the PR
# with it. This is very likely the same failure that killed `flash_v2` 24.4 minutes in
# before the message named which of the two parse failures it was.

def test_prose_where_json_was_demanded_is_given_one_more_try() -> None:
    sent = []

    def post(body):
        sent.append(body)
        if len(sent) == 1:
            return _response("refuted: false\n\nConfidence: 0.95\n\nThe code at line 121")
        return _response('{"refuted": false}')

    c = _client(post)
    assert c.complete_structured(system="s", user="u", schema=SCHEMA) == {"refuted": False}
    assert len(sent) == 2


def test_the_second_prose_answer_is_raised_rather_than_retried_forever() -> None:
    calls = []
    c = _client(lambda b: (calls.append(b), _response("still prose"))[1])
    with pytest.raises(RuntimeError, match="not JSON"):
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert len(calls) == 2


def test_the_repair_attempt_asks_for_the_same_thing() -> None:
    """Same request, not a reworded one. A retry that changed the prompt would answer
    a different question — the recall loss `gemini.py` records — and would also mean
    an arm's measured behaviour silently depends on how often it slipped."""
    sent = []

    def post(body):
        # A SNAPSHOT, not the object. `complete_structured` hands the same `body` dict
        # to both attempts, so recording the reference made the assertion below `x ==
        # x` — it would have passed against code that mutated the body between calls,
        # which is the only thing it exists to catch.
        sent.append(json.loads(json.dumps(body)))
        return _response("prose") if len(sent) == 1 else _response('{"ok": 1}')

    c = _client(post)
    c.complete_structured(system="SYS", user="USER", schema=SCHEMA,
                          cache_prefix="BLOCK")
    assert sent[0] == sent[1]
    assert sent[0]["messages"][0]["content"][0]["text"] == "BLOCK", (
        "and the shared block must still be there on the retry — a repair attempt "
        "that dropped it would answer a different question at full price"
    )


def test_both_wasted_answers_are_billed() -> None:
    sent = []

    def post(body):
        sent.append(body)
        return _response("prose") if len(sent) == 1 else _response('{"ok": 1}')

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert len(c.usage) == 2, "the discarded answer was charged for"


# --- how long it actually took ---------------------------------------------------
#
# Every latency claim about this tier so far has been MODELLED, not measured: token
# counts divided by an assumed 141 tokens/s that nothing ever checked. Today three
# separate conclusions were wrong for exactly that shape of reason, so the wall clock
# becomes a recorded fact per call.

def test_each_call_records_how_long_it_took(monkeypatch) -> None:
    ticks = iter([100.0, 104.5])
    monkeypatch.setattr("diffox.llm.openrouter.time.monotonic", lambda: next(ticks))
    c = _client(lambda body: _response('{"ok": 1}'))

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert c.usage[0]["seconds"] == pytest.approx(4.5)


def test_a_retry_times_itself_rather_than_the_pair(monkeypatch) -> None:
    """Two rows, two durations. A retry folded into one number would hide which half
    was slow — and the reasoning-free retry exists precisely because the first half
    can run to the ceiling."""
    ticks = iter([0.0, 30.0, 30.0, 31.0])
    monkeypatch.setattr("diffox.llm.openrouter.time.monotonic", lambda: next(ticks))
    sent = []

    def post(body):
        sent.append(body)
        return _empty() if len(sent) == 1 else _response('{"ok": 1}')

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert [u["seconds"] for u in c.usage] == [pytest.approx(30.0), pytest.approx(1.0)]


# A test that derived the measured rate from the row was deleted here. It set
# `completion=1410` and monkeypatched the clock 0.0 -> 10.0, then asserted
# `1410 / 10.0 == 141.0` — it verified its own arithmetic, not the client, and the
# 141 tokens/s figure it appeared to check is an observation about the vendor that no
# unit test can hold. The two tests above already pin what is checkable: that
# `seconds` comes from the clock, and that a retry times its halves separately.


# --- which of the 25 answered ----------------------------------------------------
#
# This model is served by 25 upstream providers whose quantization ranges over fp8,
# fp4 and unknown, and whose output price ranges from $0.160 to $0.560 per 1M — a
# 3.5x spread on what is nominally one model. Routing is automatic, so two identical
# arms can be answered by different weights at different prices, and nothing in the
# artifact would say so.
#
# That is the shape of defect this project keeps paying for: a variable that moves the
# result and is not recorded. Two open oddities — prose returned under a strict schema,
# and reasoning running to the 32,000 ceiling — are both candidates for being one
# provider's behaviour rather than the model's, and neither is answerable without this.

def _response_with_provider(name="DigitalOcean", **kw):
    r = _response(**kw)
    r["provider"] = name
    return r


def test_the_row_records_which_provider_answered() -> None:
    c = _client(lambda body: _response_with_provider("Baidu"))
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert c.usage[0]["provider"] == "Baidu"


def test_a_response_without_a_provider_says_unknown_rather_than_going_missing() -> None:
    """The key must always be present. `anchor_method` was absent from the row for one
    arm, the reader's counter fell to its default, and the run was read as 100%
    unanchored — a missing key reads as a value."""
    c = _client(lambda body: _response())
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert c.usage[0]["provider"] == "unknown"


def test_each_attempt_records_its_own_provider() -> None:
    """A retry can land somewhere else — that is the whole point of `allow_fallbacks`.
    Folding both into one row would attribute the second answer to the first's
    weights."""
    sent = []

    def post(body):
        sent.append(body)
        return (_response_with_provider("Ambient", text="")
                if len(sent) == 1 else _response_with_provider("Baidu", text='{"ok": 1}'))

    c = _client(post)
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert [u["provider"] for u in c.usage] == ["Ambient", "Baidu"]


# --- one client, twenty-four threads ---------------------------------------------
#
# `harness/cli.py` and `parallel_eval` each build ONE OpenRouterClient, and
# `run_ensemble` fans lenses over 16 threads while `verify_corridor` fans findings
# over 8 — all on that object. `self.usage` is a plain list appended from every one of
# them, so ANY decision read back out of `usage[-1]` is reading whichever call
# happened to finish last, not this one.

def test_the_recovery_retry_reads_its_own_call_not_a_neighbours() -> None:
    """The window is between `_call`'s append and the `usage[-1]` read; `_content`
    runs inside it, so appending there models a neighbour landing exactly there.

    Without this the reasoning-free retry — the whole of commit 3242c3e, worth 13 of
    258 calls — silently does not fire whenever a neighbour's row shows no thinking.
    """
    from diffox.llm.openrouter import OpenRouterClient

    sent = []

    def post(body):
        sent.append(body)
        return _empty(reasoning=32000) if len(sent) == 1 else _response('{"ok": 1}')

    c = _client(post)
    real_content = OpenRouterClient._content

    def content_with_a_neighbour_landing(data):
        c.usage.append({"model": "m", "input": 1, "output": 1, "thoughts": 0,
                        "cached": 0, "finish": "stop", "provider": "other",
                        "seconds": 0.1})
        return real_content(data)

    c._content = content_with_a_neighbour_landing

    assert c.complete_structured(system="s", user="u", schema=SCHEMA) == {"ok": 1}
    assert len(sent) == 2, (
        "the retry was decided from another thread's row: that row spent no reasoning, "
        "so a call that burned 32,000 tokens was declared un-retryable"
    )


def test_the_empty_answer_message_quotes_its_own_call() -> None:
    """The same shared slot feeds the diagnostic. A raise that reports another call's
    token count sends the next investigation to the wrong place — which is what today
    already cost 24 minutes once."""
    from diffox.llm.openrouter import OpenRouterClient

    c = _client(lambda body: _empty(reasoning=0, finish="stop"))
    real_content = OpenRouterClient._content

    def content_with_a_neighbour_landing(data):
        c.usage.append({"model": "m", "input": 1, "output": 1, "thoughts": 999_999,
                        "cached": 0, "finish": "length", "provider": "other",
                        "seconds": 0.1})
        return real_content(data)

    c._content = content_with_a_neighbour_landing

    with pytest.raises(RuntimeError) as e:
        c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert "reasoning=0" in str(e.value) and "999999" not in str(e.value)


# --- pinning the weights ---------------------------------------------------------
#
# Measured on `flash_split11`, 283 calls, using the `provider` column added the same
# day: NINETEEN providers served one arm.
#
#     fp4      114 calls  40%   DeepInfra 72, Decart 25, Ambient 13, Ionstream 4
#     unknown   53 calls  19%
#     fp8      116 calls  41%
#
# So 40% of an arm's calls ran on aggressively quantized weights and 41% on the
# model's native precision, decided per call by a router we never asked. Two identical
# arms draw different mixtures, which makes every quality number on this tier a
# measurement over an uncontrolled variable.
#
# Measured throughput per provider spans 39x — Morph 4 tok/s to Venice 155 — against
# the 141 tok/s this file assumed everywhere. The real median is 40.

def test_an_UNPINNED_model_sends_no_provider_block() -> None:
    """Unpinned stays unpinned: every arm on disk was measured that way and a silent
    default change would make them incomparable.

    🔴 THE FIXTURE'S OWN MODEL STOPPED BEING UNPINNED, AND THEN BECAME UNPINNED AGAIN. This
    read `_client(...)` with the default id, `deepseek/deepseek-v4-flash-0731`, which gained
    a `_VENDOR_PIN` row (five of its ten endpoints were measured returning ZERO thinking
    tokens) and lost it on 2026-12-10, when the one endpoint that row named stopped serving
    the id. The claim is about models this project has not pinned, so it names one, and
    asks the default id the same question now that it is one of them.
    """
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"ok": 1}'))[1],
                model="x-ai/grok-4.6")
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert "provider" not in sent[0]

    default = _client(lambda b: (sent.append(b), _response('{"ok": 1}'))[1])
    default.complete_structured(system="s", user="u", schema=SCHEMA)
    assert default.model == "deepseek/deepseek-v4-flash-0731" and "provider" not in sent[1]


def test_a_PINNED_model_carries_its_pin_with_no_configuration() -> None:
    """What a row buys: the endpoint that was measured is the endpoint that answers,
    on a box where nobody exported anything. Asked of `google/gemini-3.8-flash`, whose row
    names the one company that answers under the policy that seat was chosen for; it was
    asked of the fixture's default id until that id's row left (the test above)."""
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"ok": 1}'))[1], model="google/gemini-3.8-flash")
    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert sent[0]["provider"]["only"] == ["Google"]
    assert sent[0]["provider"]["allow_fallbacks"] is False


def test_a_pinned_arm_names_its_provider_and_refuses_the_rest() -> None:
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"ok": 1}'))[1], provider="baidu")
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert sent[0]["provider"]["only"] == ["baidu"]
    assert sent[0]["provider"]["allow_fallbacks"] is False, (
        "fallbacks defeat the purpose: the arm would silently finish on whatever "
        "weights were free, which is the condition being fixed"
    )


def test_the_environment_selects_the_pin(monkeypatch) -> None:
    """Like `PROOFREAD_REASONING`, and for the same reason: `_arm_fingerprint` stamps
    `vars(config)`, so a new Config field refuses to resume every arm on disk."""
    monkeypatch.setenv("PROOFREAD_PROVIDER", "atlascloud")
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    OpenRouterClient.__init__(c, Config(), api_key="k")
    assert c.provider == "atlascloud"


def test_several_providers_may_be_named_in_preference_order() -> None:
    """One name is a single point of failure — `uptime_last_30m` on the first-party
    endpoint is 99.07%, so roughly one call in a hundred needs somewhere to go. A
    short list of same-quantization providers keeps the arm honest and running."""
    sent = []
    c = _client(lambda b: (sent.append(b), _response('{"ok": 1}'))[1],
                provider="baidu,atlascloud,siliconflow")
    c.complete_structured(system="s", user="u", schema=SCHEMA)
    assert sent[0]["provider"]["only"] == ["baidu", "atlascloud", "siliconflow"]


# --- the per-call model, honoured rather than accepted-and-dropped --------------
#
# THE DEFECT THIS SECTION PINS. `complete_structured`/`complete_text` have always
# taken a `model=` keyword and never used it — both built their body from
# `self.model` unconditionally. Three evaluation arms run with `--verify-model
# deepseek/deepseek-v4-pro` and `--mechanical-model deepseek/deepseek-v4-pro` made
# ZERO calls to `v4-pro`; every one of 265+285+259 calls went to the constructor's
# default (`deepseek-v4-flash-0731`), and the usage row said `v4-pro` throughout
# because it too was stamped from `self.model` rather than the request. A whole
# "model ladder" result was three runs of one configuration wearing three labels.

def test_a_per_call_model_reaches_the_wire() -> None:
    """The caller's `model=` must be what lands in the request body, not whatever
    the client was constructed with."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1],
                model=_ORC.DEFAULT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA,
                          model="deepseek/deepseek-v4-pro")

    assert sent[0]["model"] == "deepseek/deepseek-v4-pro"


def test_an_alias_model_resolves_to_the_configured_id() -> None:
    """`deepseek-fast/...` is a routing alias, not a real model id — it exists so
    `RoutingClient`'s longest-prefix match can hand the finder to this
    reasoning-off seat while the corridor stays on the thinking one, both speaking
    the SAME id on the wire. A literal per-call model would send the vendor an id
    that does not exist and fail the split arm's very first lens call."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1],
                model="deepseek/deepseek-v4-flash-0731",
                alias="deepseek-fast/deepseek-v4-flash-0731")

    c.complete_structured(system="s", user="u", schema=SCHEMA,
                          model="deepseek-fast/deepseek-v4-flash-0731")

    assert sent[0]["model"] == "deepseek/deepseek-v4-flash-0731"


def test_no_model_argument_still_sends_self_model() -> None:
    """The path every HUNT/dedup call actually takes — no `model=` at all — must
    behave exactly as it always has: the client's own configured model."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1],
                model=_ORC.DEFAULT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert sent[0]["model"] == "deepseek/deepseek-v4-flash-0731"


def test_complete_text_also_honours_the_per_call_model() -> None:
    """`complete_text` took the same `model=` keyword and dropped it the same way
    `complete_structured` did — both routes must be fixed, not just the structured
    one the corridor happens to exercise most."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('some text'))[1],
                model=_ORC.DEFAULT_MODEL)

    c.complete_text(system="s", user="u", model="deepseek/deepseek-v4-pro")

    assert sent[0]["model"] == "deepseek/deepseek-v4-pro"


@pytest.mark.parametrize("client_kwargs,call_model,expected_model", [
    # A per-call override reaches the wire — and the ledger must say so.
    ({}, "deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-pro"),
    # The alias resolves to the real id — and the ledger must record the REAL id,
    # not the routing alias the caller happened to name.
    ({"alias": "deepseek-fast/deepseek-v4-flash-0731"},
     "deepseek-fast/deepseek-v4-flash-0731", "deepseek/deepseek-v4-flash-0731"),
    # No override — the ledger still says what was actually sent, self.model.
    ({}, None, "deepseek/deepseek-v4-flash-0731"),
])
def test_the_usage_row_records_the_model_actually_sent(
    client_kwargs, call_model, expected_model
) -> None:
    """Recording `self.model` unconditionally is the other half of the defect: it
    is why the ledger for the `v4-pro` arms read `v4-pro` while every call actually
    went to flash — a self-confirming record that made the bug invisible."""
    c = _client(lambda body: _response('{}'), model="deepseek/deepseek-v4-flash-0731",
                **client_kwargs)

    c.complete_structured(system="s", user="u", schema=SCHEMA, model=call_model)

    assert c.usage[0]["model"] == expected_model


# --- json_object fallback for models that reject a strict json_schema ----------
#
# `deepseek/deepseek-v4-pro-0813` — the sole model behind `review-lite` — answers a
# strict `response_format: json_schema` with a live 400: "This response_format type
# is unavailable now". Its only upstream provider is DeepSeek itself and OpenRouter's
# own endpoint metadata says `structured_outputs: False`, so there is no provider pin
# that routes around it — the fix has to be in what this client sends, not in `provider=`.
#
# `json_object` was probed live and works, but it guarantees only that the reply
# PARSES as JSON, not that it matches any shape — that guarantee lived in `strict`,
# and dropping to `json_object` drops it too. So the schema has to move into the
# prompt instead.

def test_a_model_needing_the_fallback_gets_json_object_not_json_schema() -> None:
    """The capability keys on the RESOLVED model id, not client state — one client
    now serves several models via the per-call `model=` argument."""
    from diffox.llm.openrouter import _NO_STRICT_JSON_SCHEMA

    sent = []
    c = _client(lambda body: (sent.append(body), _response('{"ok": 1}'))[1])

    c.complete_structured(system="s", user="u", schema=SCHEMA,
                          model=next(iter(_NO_STRICT_JSON_SCHEMA)))

    assert sent[0]["response_format"] == {"type": "json_object"}


def test_the_fallback_request_carries_the_schema_in_the_prompt() -> None:
    """`json_object` cannot enforce the schema, so the prompt has to state it — the
    only place left that can."""
    from diffox.llm.openrouter import _NO_STRICT_JSON_SCHEMA

    sent = []
    c = _client(lambda body: (sent.append(body), _response('{"ok": 1}'))[1])

    c.complete_structured(system="LENS", user="u", schema=SCHEMA,
                          model=next(iter(_NO_STRICT_JSON_SCHEMA)))

    system_text = sent[0]["messages"][0]["content"]
    assert isinstance(system_text, str)
    assert "LENS" in system_text
    assert json.dumps(SCHEMA) in system_text or all(
        str(v) in system_text for v in SCHEMA.values()
    ), "the schema itself must reach the model, not just a mention that one exists"


def test_a_normal_model_still_gets_the_strict_schema_byte_identical() -> None:
    """Default stays strict. No arm running today may see a single changed byte."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{"ok": 1}'))[1], model=STRICT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA)

    assert sent[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "strict": True, "schema": SCHEMA},
    }


def test_an_unlisted_model_that_the_provider_rejects_names_the_fix() -> None:
    """A bare provider 400 sent someone down a two-hour detour today. A model that
    hits this wall and is NOT in `_NO_STRICT_JSON_SCHEMA` must fail with a message
    that names the remedy, not just the vendor's own opaque text."""
    def post(body):
        raise RuntimeError(
            '400 from OpenRouter: {"error": {"message": '
            '"This response_format type is unavailable now"}}'
        )

    c = _client(post)
    with pytest.raises(RuntimeError) as e:
        c.complete_structured(system="s", user="u", schema=SCHEMA,
                              model="some/unlisted-model")
    msg = str(e.value)
    assert "some/unlisted-model" in msg
    assert "_NO_STRICT_JSON_SCHEMA" in msg, "must name the actual fix, not just fail"


def test_an_empty_string_model_is_not_read_as_no_override() -> None:
    """`x.get(k) or default` is the defect class this codebase names explicitly —
    `""` is falsy but it is a caller asking for something, however malformed, not
    a caller asking for nothing. `_resolve_model` must check `is None`, not
    truthiness, or an empty string would silently substitute `self.model`."""
    sent = []
    c = _client(lambda body: (sent.append(body), _response('{}'))[1],
                model=_ORC.DEFAULT_MODEL)

    c.complete_structured(system="s", user="u", schema=SCHEMA, model="")

    assert sent[0]["model"] == ""


def test_the_cached_token_is_priced_at_the_ROUTE_S_rate() -> None:
    """🔴 A SINGLE GLOBAL FRACTION CAN ONLY BE RIGHT FOR ONE VENDOR.

    `CACHE_READ_RATE = 0.10` was conservative when nothing was pinned. Baidu published
    `input_cache_read` at $0.028/1M against a $0.140 prompt rate — 0.20 — so the shipped
    model's cached tokens were priced at HALF what they cost, in the one direction that
    makes a cache look like a saving it is not.

    This exercises the FALLBACK path on purpose: `dollars()` prefers the gateway's own
    `cost` and only reaches this arithmetic when a row came back without one, which is
    exactly where a wrong constant hides.

    🔴 THE EXPECTATION WAS THE PRODUCT OF TWO OF OUR OWN CONSTANTS, TYPED AS ONE NUMBER.
    It read `0.028`, which was `0.140 x 0.20` on the day it was written — so when Baidu
    moved BOTH numbers this test failed for a reason having nothing to do with what it is
    named for. `CLAUDE.md`: a number must not be hard-coded when it can be derived.

    🔴 AND DERIVING IT ALONE IS SELF-CONFIRMING, which is the other half and the reason
    both assertions stand below. An expectation computed from `PRICE_BY_MODEL` and
    `CACHE_READ_BY_MODEL` agrees with any values those two hold, right or wrong. So there
    is one DERIVED check — which cannot break for the wrong reason — and one ABSOLUTE
    anchor: the cached million cost `$0.016`, the figure Baidu published on 2026-09-22
    (`$0.014` on 2026-09-14, and the prompt rate under it fell 0.440 -> 0.040 in between),
    until Baidu left the id on 2026-12-10; the anchor's own note below says what it is now
    (`/api/v1/models/deepseek/deepseek-v4-flash-0731/endpoints`, read as a URL so a reader
    can check it rather than trust a copy).

    🔴 THAT ANCHOR IS A REGRESSION GUARD AND NOT A VENDOR WATCH, and this docstring
    said the opposite: "the line that fails when the catalogue moves". NOTHING here
    reads the catalogue — `c.dollars()` comes off our own two tables — so a vendor
    change leaves this test green and only an edit to OUR constants turns it red.
    Which is worth having, and is what it is: somebody re-deriving the ratio and
    getting the cached cost wrong fails on this line.

    SO WHO WATCHES WHAT, measured rather than assumed:

      * OUR prompt and completion rates against the live catalogue — the price
        audit, the only check here that reads the vendor at all (verified: putting
        `(0.140, 0.280)` back makes it say `UNDERSTATES`);
      * OUR cached cost against the figure last read from the vendor — this anchor
        (verified: changing the ratio's numerator fails here);
      * the VENDOR'S `input_cache_read` moving — `price_audit.audit_cache_read_live`
        since 2026-09-22. It reads that field for every id either price table names and
        compares the PRODUCT `sticker x fraction`, which is what `dollars()` bills; this
        line used to read "⚠️ NOTHING" and was true when written. The two checks are not
        redundant: the audit watches the VENDOR and needs the network, this anchor watches
        OUR constants and does not.

    AND THE ANCHOR IS BLIND TO THE PROMPT RATE, which was verified by moving both
    constants together and watching this test stay green: the ratio is stored as a
    quotient with the prompt rate underneath it, so their product does not move. That is
    why the audit's half of the table above is not redundant.
    """
    from diffox.llm.openrouter import OpenRouterClient

    c = _client(lambda b: _response('{"ok": 1}'))
    c.usage = [{"model": OpenRouterClient.DEFAULT_MODEL, "input": 1_000_000,
                "cached": 1_000_000, "output": 0, "cost": None}]

    prompt_rate = OpenRouterClient.PRICE_BY_MODEL[OpenRouterClient.DEFAULT_MODEL][0]
    route_fraction = OpenRouterClient.CACHE_READ_BY_MODEL[OpenRouterClient.DEFAULT_MODEL]
    assert abs(c.dollars() - prompt_rate * route_fraction) < 1e-9, c.dollars()
    # THE LAST NUMBER READ FROM THE VENDOR: 1M cached tokens cost what Baidu publishes as
    # `input_cache_read` — $0.016 on 2026-09-22, against $0.014 read on 2026-09-14. A
    # regression guard on OUR constants — it does not read the catalogue, so a vendor move
    # leaves it green (see the docstring's table), which is why the figure is updated by
    # hand when somebody reads the catalogue and not by this line noticing.
    #
    # THE PAIR BEHIND IT MOVED ON BOTH SIDES: the vendor's prompt rate fell 0.440 -> 0.040
    # while this table's sticker stayed at 0.440, so the fraction's denominator is OURS and
    # the numerator is the vendor's — see `CACHE_READ_BY_MODEL`'s row. Copying the vendor's
    # own quotient here would price the cached million at $0.176.
    #
    # AND SINCE 2026-12-10 THE NUMBER IS $0.125, NOT BAIDU'S $0.016. Baidu stopped serving the
    # id and its pin went, so a call lands on whichever endpoint the gateway picks: the
    # numerator is the dearest `input_cache_read` any endpoint of the id published that day
    # (the same listing, `wafer/fast`), which is what makes the row a ceiling and not one
    # company's price. Everything above about who watches what still holds.
    assert abs(c.dollars() - 0.125) < 1e-9, c.dollars()
    # THE CLAIM IS THAT THE ROUTE'S FRACTION WON, so the global default must give a
    # DIFFERENT answer — otherwise this passes whichever one the code reached for.
    #
    # 🔴 SCALED BY THE RATE AND COMPARED WITH THE SAME EPSILON. This was an exact `!=`
    # beside an epsilon check on the dollars, so two fractions differing by 5e-10 gave a
    # contradictory verdict: the first assertion passed because the floats are not equal
    # and the second failed because the dollar amounts are. One tolerance, one question.
    assert abs(route_fraction - OpenRouterClient.CACHE_READ_RATE) * prompt_rate > 1e-9, (
        "the per-route fraction equals the global default, so this test cannot see which "
        "one was used")
    assert abs(c.dollars() - prompt_rate * OpenRouterClient.CACHE_READ_RATE) > 1e-9


def test_a_route_with_no_published_cache_rate_stays_conservative() -> None:
    """The positive control: the default did not move, it stopped being the only answer."""

    c = _client(lambda b: _response('{"ok": 1}'))
    c.usage = [{"model": "openai/gpt-5.6-luna", "input": 1_000_000,
                "cached": 1_000_000, "output": 0, "cost": None}]

    # 1M cached at the default 0.10 of this route's $0.400 input rate.
    assert abs(c.dollars() - 0.40 * 0.10) < 1e-9, c.dollars()
