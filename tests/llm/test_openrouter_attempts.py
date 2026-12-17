import sys
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from diffox.llm import openrouter


def _client(retries=2, backoff=0.0):
    """`__init__` asks for OPENROUTER_API_KEY; the skeleton is built by hand so the
    test does not depend on an environment variable. `tests/llm/test_call_stage.py`
    uses the same pattern."""
    c = openrouter.OpenRouterClient.__new__(openrouter.OpenRouterClient)
    c.usage = []
    c.provider = None
    c.model = "m"
    c.retries = retries
    c.backoff = backoff
    return c


_OK = {"choices": [{"message": {"content": "{}"}}],
       "usage": {"prompt_tokens": 1, "completion_tokens": 1},
       "provider": "TestProvider"}


def test_a_retried_call_records_every_attempt(monkeypatch):
    """THE CAUSE OF THE MEASURED GAP. `_call` slept and called itself again after
    a failed attempt, and `usage.append` was on the success path only, so the time
    of two failed attempts and two backoff sleeps was NOT in the ledger at all. A
    median of 140s per PR (48% of the wall clock) showed inside no call."""
    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("429 rate limit exceeded")
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert [u["attempt"] for u in c.usage] == [0, 1, 2]
    assert [u["outcome"] for u in c.usage] == ["retried", "retried", "ok"]


def test_retried_and_failed_rows_record_the_model_actually_sent(monkeypatch):
    """`:518`/`:527` pass `model=model` where `model = body.get("model", self.model)`
    — the id put on the wire for THIS attempt, not `self.model`. Every existing
    retry/failure test only ever calls with `body["model"] == c.model == "m"`, so
    none of them can see a row that recorded the wrong one. Here the body names a
    different model than the client's own, exactly the `--verify-model` shape a
    per-call override produces."""
    def always_429(self, body):
        raise RuntimeError("429 rate limit exceeded")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", always_429)
    c = _client(retries=1)
    try:
        c._call({"model": "deepseek/deepseek-v4-pro", "messages": []})
    except RuntimeError:
        pass

    assert [u["outcome"] for u in c.usage] == ["retried", "failed"]
    assert [u["model"] for u in c.usage] == ["deepseek/deepseek-v4-pro"] * 2, (
        "a retried/failed row must name the model this attempt actually sent, "
        "not the client's configured self.model"
    )


def test_a_failed_attempt_carries_no_tokens_and_no_cost(monkeypatch):
    """A failed attempt has NO bill. `dollars()` and every dollar total are summed
    over `usage`, so a failed row that carried tokens would invent a bill."""
    def always_429(self, body):
        raise RuntimeError("429 rate limit exceeded")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", always_429)
    c = _client(retries=1)
    try:
        c._call({"model": "m", "messages": []})
    except RuntimeError:
        pass

    assert [u["outcome"] for u in c.usage] == ["retried", "failed"]
    for u in c.usage:
        assert u["input"] == 0 and u["output"] == 0 and u["thoughts"] == 0
        assert u["cost"] == 0


def test_the_backoff_is_recorded_on_the_row_that_waited(monkeypatch):
    """The sleep sits on the row of the attempt that waited, not on the next
    attempt's. Otherwise the last attempt carries a sleep it never waited."""
    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("503 service unavailable")
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    monkeypatch.setattr(openrouter.time, "sleep", lambda s: None)
    c = _client(retries=2, backoff=4.0)
    c._call({"model": "m", "messages": []})

    assert c.usage[0]["slept"] == 4.0
    assert c.usage[1]["slept"] == 0.0


def test_a_provider_named_window_overrides_the_exponential_backoff(monkeypatch):
    """`Throttled` carries the provider's own window, and that window wins: the
    contract `Throttled`'s docstring states. The sleep recorded must be the sleep
    actually waited, not the one computed.

    `Throttled` is built from its real class (it needs no HTTP response object:
    `retry_after` is keyword-only and set directly) rather than by hanging an
    attribute on a bare `RuntimeError`. `_call` reads the attribute with `getattr`,
    so both would work, but this is the type production really raises."""
    exc = openrouter.Throttled("429 slow down", retry_after=7.5)
    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 2:
            raise exc
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    monkeypatch.setattr(openrouter.time, "sleep", lambda s: None)
    c = _client(retries=2, backoff=1.0)
    c._call({"model": "m", "messages": []})

    assert c.usage[0]["slept"] == 7.5


def test_a_provider_named_window_is_capped_so_one_429_cannot_outlast_the_engine(monkeypatch):
    """`Retry-After: 3600` is a real answer from a rate-limited endpoint, and honouring
    it whole sleeps the lens thread past the hosted worker's timeout: the worker kills
    the engine, every billed lens is discarded, and the one permitted re-run can meet
    the same window. The window is honoured up to `_MAX_RETRY_WAIT`, and the row
    records what was actually slept rather than what was asked."""
    exc = openrouter.Throttled("429 slow down", retry_after=3600.0)
    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 2:
            raise exc
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    slept = []
    monkeypatch.setattr(openrouter.time, "sleep", slept.append)
    c = _client(retries=2, backoff=1.0)
    c._call({"model": "m", "messages": []})

    # THE LITERAL, NOT THE CONSTANT: an assertion derived from `_MAX_RETRY_WAIT` stays
    # green for any cap at all, and sixty seconds is the number the docstring argues for.
    assert slept == [60.0]
    assert c.usage[0]["slept"] == 60.0


def test_a_successful_first_call_is_one_row_that_slept_nothing(monkeypatch):
    """Regression guard: the path WITHOUT a retry keeps its single-row shape; it
    only gains new columns."""
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: _OK)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert len(c.usage) == 1
    row = c.usage[0]
    assert row["attempt"] == 0 and row["outcome"] == "ok" and row["slept"] == 0.0
    assert row["started_at"] > 0 and row["seconds"] >= 0


# --- transport failures ------------------------------------------------------------
#
# 🔴 EVERY TEST ABOVE RAISES A SYNTHETIC STRING, WHICH IS WHY NONE OF THEM SAW THIS.
# `_call` classifies by `str(exc).lower()` against `_RETRYABLE`, and no httpx transport
# error's text contains any of those keys: `ReadTimeout` says `'timed out'` while the
# list has `"timeout"`, `ReadError` says `'Connection reset by peer'`,
# `RemoteProtocolError` says `'peer closed connection without sending complete message
# body'`. Measured over 2851 stored `findings.json`: 1235 recorded `lens_failures`, of
# which 217 are transport failures (RemoteProtocolError 156, ReadTimeout 60, ConnectError
# 1) and ZERO matched the rule — so a reset connection killed a lens on attempt 0 while a
# 503 body got two more tries. The exceptions below are REAL httpx objects for exactly
# that reason: a fixture that agrees with the code and nothing else is what let this ship.


def _request():
    import httpx

    return httpx.Request("POST", openrouter.URL)


def test_a_reset_connection_is_retried_under_the_existing_budget(monkeypatch):
    """`RemoteProtocolError` is the gateway closing a chunked response early — 156 of the
    217 recorded transport failures. It is transient and the same body may be sent
    again."""
    import httpx

    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.RemoteProtocolError(
                "peer closed connection without sending complete message body "
                "(incomplete chunked read)", request=_request())
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["retried", "retried", "ok"]


def test_a_refused_connection_is_retried(monkeypatch):
    """`ConnectError` never reached the endpoint at all, so nothing was spent and the
    request is not the one at fault."""
    import httpx

    calls = {"n": 0}

    def flaky(self, body):
        calls["n"] += 1
        if calls["n"] < 2:
            raise httpx.ConnectError("[Errno 61] Connection refused", request=_request())
        return _OK

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", flaky)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["retried", "ok"]


def test_a_read_timeout_is_NOT_retried_and_raises(monkeypatch):
    """🔴 THE NEGATIVE CONTROL, AND IT IS THE HALF THAT COSTS MONEY. A `ReadTimeout` on a
    lens has already spent the client's whole 600 s read gap out of `engine.TIMEOUT_S`
    900 s, so retrying it does not rescue the lens — it guarantees the review dies. The
    whole `httpx.TimeoutException` branch (`ReadTimeout`, `ConnectTimeout`, `PoolTimeout`,
    `WriteTimeout`) is excluded for that reason, and a rule that retried every
    `TransportError` would pass the test above while breaking this one."""
    import httpx
    import pytest

    def always_slow(self, body):
        raise httpx.ReadTimeout("timed out", request=_request())

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", always_slow)
    c = _client(retries=2)
    with pytest.raises(httpx.ReadTimeout):
        c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["failed"], (
        "a read timeout has already spent most of the engine's wall clock; retrying it "
        "spends the rest"
    )


@pytest.mark.parametrize("exc_name,message", [
    # 🔴 THE MESSAGE THE TEST ABOVE HAPPENED TO PICK IS WHAT MADE IT PASS. httpx says
    # `timed out`, `_RETRYABLE` holds `timeout`, and the two miss each other by one
    # space — so `test_a_read_timeout_is_NOT_retried_and_raises` was green while the
    # exclusion it certifies was not enforced at all. That is the fixture that agrees
    # with the code and nothing else, and CLAUDE.md says mutation testing does not catch
    # it. These are the messages a timeout REALLY carries when the text does overlap.
    ("ReadTimeout", "timeout"),
    # `PoolTimeout`'s own wording contains the marker with no contriving needed, which is
    # what makes this reachable rather than hypothetical: every connection-pool timeout
    # on the shipped path took the retry branch.
    ("PoolTimeout", "timeout waiting for a connection"),
    # AND THE MESSAGES THAT MATCH NOTHING, because the name promises the wording does not
    # matter and a body that only tried the matching half would leave the other half
    # certified by nobody. `timed out` is what httpx actually says; it misses `timeout` by
    # one space, which is the whole reason the original control was green over a hole.
    ("ReadTimeout", "timed out"),
    ("ConnectTimeout", "timed out"),
    ("PoolTimeout", ""),
    # A vendor wording carrying a DIFFERENT marker: the veto is about the TYPE, so a 503
    # in a timeout's text may not buy it a retry either.
    ("ReadTimeout", "503 UNAVAILABLE: upstream timed out"),
])
def test_a_TYPED_TIMEOUT_is_not_retried_however_its_MESSAGE_reads(exc_name, message,
                                                                  monkeypatch):
    """A timeout is excluded BY TYPE, so no wording may put it back in the retry branch.

    The exclusion used to sit behind an `or` with the text classifier — `any(k in text
    for k in _RETRYABLE) or transport_blip(exc)` — so `transport_blip` refusing a
    `TimeoutException` decided nothing whenever the vendor's message happened to say
    `timeout`. The whole justification for excluding timeouts is that a read timeout has
    already spent 600 of `engine.TIMEOUT_S`'s 900 s; a retry then kills the review rather
    than one lens, and the message text has no bearing on that.
    """
    import httpx

    exc_type = getattr(httpx, exc_name)

    def always_slow(self, body):
        raise exc_type(message, request=_request())

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", always_slow)
    monkeypatch.setattr(openrouter.time, "sleep", lambda s: None)
    c = _client(retries=2)
    with pytest.raises(exc_type):
        c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["failed"], (
        f"{exc_name}({message!r}) was retried because its TEXT matched _RETRYABLE; the "
        "type exclusion has to gate both classifiers, not sit beside one of them"
    )


def test_a_400_from_the_gateway_is_still_not_retried(monkeypatch):
    """The rule this change adds is about TRANSPORT, and a `RuntimeError` carrying a 400
    is a request this client built wrong. Positive control that the new branch did not
    widen `_RETRYABLE` itself."""
    import pytest

    def bad_request(self, body):
        raise RuntimeError("400 from OpenRouter: messages: field required")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", bad_request)
    c = _client(retries=2)
    with pytest.raises(RuntimeError):
        c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["failed"]


def test_a_lost_attempt_records_WHY_it_was_lost(monkeypatch):
    """Only 123 of 1,620 lost attempts had a reason, because ONLY the Gemini client
    wrote this column. A 429 is our concurrency hitting a quota and a 503 is the
    provider out of capacity; the two call for opposite answers, and their rows could
    not be told apart."""
    def refuse(self, body):
        raise RuntimeError("503 Service Unavailable")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", refuse)
    c = _client(retries=1)
    with pytest.raises(RuntimeError):
        c._call({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["retried", "failed"]
    assert [u["reason"] for u in c.usage] == ["503", "503"]


def test_the_happy_path_carries_the_reason_column_as_None(monkeypatch):
    """POSITIVE CONTROL, for the column's PRESENCE. The Gemini client's own row
    states the reason: a key that appears only on failures makes `row["reason"]` a
    KeyError in the ordinary case, and that is how a diagnostic column stops being
    read."""
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: _OK)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert c.usage[0]["outcome"] == "ok"
    assert "reason" in c.usage[0]
    assert c.usage[0]["reason"] is None


def test_a_timeout_is_named_by_its_TYPE_and_not_by_the_word_in_its_message(monkeypatch):
    """THE CLASSIFIER'S ORDER IS NO ACCIDENT. `_RETRYABLE` looks for "timeout" in
    the text and `is_timeout` is a VETO; in the opposite order a `PoolTimeout("timeout
    waiting for a connection")` would match on its text and land in the same bucket as
    the 429s. The same veto comes first in `_call`'s retry decision, for the same
    reason."""
    import httpx

    def slow(self, body):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", slow)
    c = _client(retries=2)
    with pytest.raises(httpx.ReadTimeout):
        c._call({"model": "m", "messages": []})

    # A timeout is NOT retried: one row, and its reason is the TYPE's answer, not the text's.
    assert [u["outcome"] for u in c.usage] == ["failed"]
    assert c.usage[0]["reason"] == "timeout"


def test_a_discarded_answer_is_not_recorded_as_ok(monkeypatch):
    """THE ONE RETRY CLASS THAT BURNS MONEY, and it was not written as a retry.

    `_call_and_read` asks once more, with reasoning off, when a call spent its
    ceiling on thinking and came back empty. The first call WAS BILLED and produced
    nothing, but while the ledger says `ok` it cannot be told apart from an ordinary
    successful call on a panel. The docstring's own measurement: 13 of 258 calls on
    the `flash50` arm, 17.3% of the bill.
    """
    empty = {"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
             "usage": {"prompt_tokens": 5, "completion_tokens": 32000,
                       "completion_tokens_details": {"reasoning_tokens": 32000},
                       "cost": 0.02},
             "provider": "TestProvider"}
    answers = [empty, _OK]
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: answers.pop(0))
    c = _client()
    c._call_and_read({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["discarded", "ok"]
    # 🔴 AND IT KEEPS ITS PRICE. The whole point of the mark is money: marking the row
    # `discarded` and zeroing its cost would erase the burnt money exactly where it shows.
    assert c.usage[0]["cost"] == 0.02


def test_an_answer_that_is_kept_stays_ok(monkeypatch):
    """NEGATIVE CONTROL. The test above shows only that `discarded` IS WRITTEN; this
    one shows it is not written on every call. Without both, an implementation fixed
    at `outcome = "discarded"` would pass too."""
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: _OK)
    c = _client()
    c._call_and_read({"model": "m", "messages": []})

    assert [u["outcome"] for u in c.usage] == ["ok"]


def test_a_row_is_born_carrying_the_stage_its_caller_opened(monkeypatch):
    """THE STAGE IS NOT STAMPED AFTERWARDS; THE ROW IS BORN CARRYING IT.

    `_record_attempt` reads `current_stage()`, so a caller that opens a stage around
    its calls gets rows that carry it; the hosted service opens its own, such as
    `titles`. Opening the context is the one derivation: stamping the stage again
    where the rows are collected would write the same answer in two places.
    """
    from diffox.llm import call_stage

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: _OK)
    c = _client()
    with call_stage.stage("titles"):
        c._call({"model": "m", "messages": []})

    assert c.usage[0]["stage"] == "titles"


def test_without_a_stage_context_the_row_says_unknown(monkeypatch):
    """NEGATIVE CONTROL: what the test above sees is the context itself, not a fixed
    string. Without both, an implementation that wrote `stage = "titles"` would pass
    too."""
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: _OK)
    c = _client()
    c._call({"model": "m", "messages": []})

    assert c.usage[0]["stage"] == "unknown"


def test_the_gateways_own_figure_is_recorded_as_an_INVOICE_and_never_as_an_ABSENCE(
        monkeypatch):
    """🔴 `cost_source IS NULL` MEANT TWO OPPOSITE THINGS IN ONE COLUMN.

    `cost` on these rows is `usage["cost"]` — what OpenRouter says it BILLED us — while
    `GeminiClient._attempt_row` writes a number this repository computed from
    `PRICE_BY_MODEL` and marks it `"table"`. The column exists to keep an invoice apart
    from a guess (`gemini.py`: "a consumer summing `cost` across both vendors is mixing
    an invoice with a guess"), and this client wrote nothing into it — so NULL said
    "invoiced" for one vendor and "nobody knows" for every other row in the table, which
    is this repository's NULL rule exactly inverted, in the column written to uphold it.

    THE LOST ATTEMPT IS ASSERTED TOO, and that is the half a happy-path-only test would
    miss: a diagnostic column that appears only on success is one no reader can filter
    on, which is the rule `reason` is held to four tests up. The value is the same on
    both because the column names the PRICING AUTHORITY this client answers to — a
    property of the client — while `cost` says what that authority charged.
    """
    billed = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
              "usage": {"prompt_tokens": 19, "completion_tokens": 1996, "cost": 0.000562},
              "provider": "TestProvider"}
    monkeypatch.setattr(openrouter.OpenRouterClient, "_post",
                        lambda self, body: billed)
    c = _client()
    c._call({"model": "m", "messages": []})

    ok_row = c.usage[0]
    # THE PAIR: the figure and whose figure it is. Asserting the token alone would stay
    # green against a client that stopped reading `usage["cost"]` and priced from a
    # table while still calling it an invoice.
    assert ok_row["cost"] == 0.000562
    assert ok_row["cost_source"] == "invoice"
    assert ok_row["cost_source"] != "table", (
        "the two vendors must not be indistinguishable on this column; "
        "`tests/llm/test_gemini_pricing.py` pins the other side of the pair")

    def always_429(self, body):
        raise RuntimeError("429 rate limit exceeded")

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", always_429)
    lost = _client(retries=1)
    try:
        lost._call({"model": "m", "messages": []})
    except RuntimeError:
        pass

    assert [u["outcome"] for u in lost.usage] == ["retried", "failed"], (
        "positive control: these really are the lost-attempt rows")
    for row in lost.usage:
        assert "cost_source" in row and row["cost_source"] == "invoice", (
            "a column that only exists on the happy path is a column a reader cannot "
            "filter on")
    # 🔴 AND EVERY ONE OF THEM IS A WORD THE GATEWAY'S SHARE COUNTS. `metrics._TANK_ROW`
    # recognises a gateway row by this column against `GATEWAY_COST_SOURCES`, an ALLOWLIST:
    # a row of this client carrying a word outside it would fall out of the spend's OpenRouter
    # share in silence (the fuel gauge's burn read the same rows until cleanup 8b). The writer spells its
    # words from that tuple; this is what fails if it ever stops.
    for row in [ok_row, *lost.usage]:
        assert row["cost_source"] in openrouter.GATEWAY_COST_SOURCES, row["cost_source"]
