import json

import pytest


def test_each_model_is_billed_at_its_own_rate(monkeypatch) -> None:
    """`PRICE` is a class constant and the client honours a per-call `model=`, so one
    client serves several models at several prices.

    ON A SYNTHETIC TABLE, and that is the point of the 2026-08-26 rewrite. This test
    used to assert `1.50 + 0.375` against the two REAL rows, on the premise that
    "3.7-flash lists at half 3.6-flash". The vendor prices them IDENTICALLY, so the
    premise was wrong AND the test lost all power the moment the rows were corrected:
    two equal rates cannot show that a per-row lookup happened. Separating the
    mechanism from the data keeps the guarantee and lets the real prices be pinned
    against the vendor's page instead, where they belong.
    """
    from diffox.llm.gemini import GeminiClient

    monkeypatch.setattr(GeminiClient, "PRICE_BY_MODEL", {
        "cheap-model": ((1.0, 1.0), (0.5, 0.5)),
        "dear-model": ((8.0, 8.0), (4.0, 4.0)),
    })
    client = GeminiClient.__new__(GeminiClient)
    client.model = "cheap-model"
    client.service_tier = None
    client.tiers_used = ["default", "default"]
    client.cache_events = []
    client.usage = [
        {"model": "cheap-model", "input": 1_000_000, "output": 0,
         "thoughts": 0, "cached": 0},
        {"model": "dear-model", "input": 1_000_000, "output": 0,
         "thoughts": 0, "cached": 0},
    ]
    assert client.dollars() == 1.0 + 8.0, (
        "each row must price from ITS OWN model entry, not the client default")

    # An unknown model falls back to the client's own constants rather than to
    # zero: a model missing from the table must read expensive, not free. Asserted
    # against `PRICE` itself rather than a literal, because that constant is 3.6's
    # LIST rate and is deliberately NOT the corrected campaign row -- writing the
    # number here again would be a second copy to drift.
    client.usage = [{"model": "gemini-9-unreleased", "input": 1_000_000,
                     "output": 0, "thoughts": 0, "cached": 0}]
    client.tiers_used = ["default"]
    assert client.dollars() == GeminiClient.PRICE[0]


# --- a Gemini row must be as readable as an OpenRouter one ----------------------
#
# FOUND BY ASKING THE ARTIFACT A QUESTION IT COULD NOT ANSWER. On 2026-08-15 the
# shipped stack's bill was split by stage — lens 97.2%, k1 2.7%, intent 0.1% — and
# that was only possible because the arm ran on OpenRouter, whose usage rows carry
# `stage` and `cost`. The same question put to a `gemini-3.7-flash` arm came back
# `{None: 12}`.
#
# The gap pointed the wrong way for how this project works: exploration runs on the
# cheap, fast model, so the arms iterated on most were the ones that could not be
# attributed to a stage.


def _client_with(usage_rows, tiers):
    from diffox.llm.gemini import GeminiClient

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.7-flash"
    client.service_tier = None
    client.tiers_used = list(tiers)
    client.usage = list(usage_rows)
    client.cache_events = []
    return client


# --- cache creation and storage were never billed -------------------------------
#
# `_row_cost` prices one CALL from a usage row; cache creation is a separate event,
# recorded per entry in `self.cache_events` (`_cache_for`), not in `usage`. So the
# storage term belongs in `dollars()`, which sums the run — not in `_row_cost`.


def test_cache_storage_is_billed():
    """Every dollar figure this project published was wrong twice over: measured under
    flex while the CLI paid standard, and with cache storage unbilled. The $1 per 1M
    tokens per hour rate is stated at gemini.py:416-417 and was never used by dollars().

    Measured on the shipped arm: 4,953,250 tokens written across 252 entries at a 600s
    TTL = $0.0435/PR, +26.7% on the published $0.163.

    INDEPENDENT ARITHMETIC, not a re-derivation of `dollars()`'s own loop: 1,000,000
    tokens held for 3600s (1 hour) at $1/1M-tokens/hour is exactly $1.00.
    """
    c = _client_with([], [])
    c.cache_events = [{"name": "n", "tokens": 1_000_000, "chars": 0,
                       "expire_time": None, "ttl_seconds": 3600}]

    assert c.dollars() == pytest.approx(1.00, rel=1e-3)


def test_a_run_with_no_cache_events_prices_exactly_as_before():
    """488 runs are on disk. The fix must not silently re-price any of them.

    INDEPENDENT ARITHMETIC, not `c._row_cost(...)` — comparing `dollars()` against a
    call to the method it wraps proves only that the wrapper forwards its argument,
    which cannot fail if the underlying pricing breaks. `gemini-3.7-flash` standard
    is (0.75, 3.75) per 1M tokens (`PRICE_BY_MODEL`, corrected 2026-08-26 against the
    vendor's page); this row has no cached tokens, so `fresh == input`:
    1000 x 0.75/1e6 + 100 x 3.75/1e6 = $0.001125.

    ⚠️ THE FIGURE DOUBLED WITH THE ROW, and the docstring's promise above — "488 runs
    are on disk, the fix must not silently re-price any of them" — is exactly what was
    violated by the row being wrong in the first place: every one of those runs was
    priced at half. Re-pricing them is the correction, not a regression.
    """
    c = _client_with(
        [{"model": "gemini-3.7-flash", "input": 1000, "output": 100,
          "thoughts": 0, "cached": 0}],
        ["standard"],
    )
    c.cache_events = []

    assert c.dollars() == pytest.approx(0.001125)


def test_a_cache_entry_with_no_token_count_makes_the_run_unpriceable():
    """`gemini.py:430` reads total_token_count with a None default, and the file's own
    comment at :418-426 refuses to divide `chars` by a guessed divider (//4 vs 3 vs 1-2
    is a 25%-to-4x error). An unpriced entry must therefore make dollars() return None —
    a missing measurement recorded as 0 is this repository's most expensive defect
    class, and here it would under-bill rather than merely mislead."""
    c = _client_with([], [])
    c.cache_events = [{"name": "n", "tokens": None, "chars": 4000,
                       "expire_time": None, "ttl_seconds": 600}]

    assert c.dollars() is None


def test_a_cache_entry_with_no_ttl_makes_the_run_unpriceable():
    """The OTHER half of the same fact the token guard above protects, and until this
    fix it got the opposite treatment: `.get("ttl_seconds") or 0` sat three lines below
    a comment banning exactly that pattern. A `None` TTL divided to zero hours and
    priced this entry's storage at a silent, complete-looking $0.00 — the identical
    under-billing shape as a missing token count, inside the one function whose stated
    job is to stop it."""
    c = _client_with([], [])
    c.cache_events = [{"name": "n", "tokens": 1_000_000, "chars": 4000,
                       "expire_time": None, "ttl_seconds": None}]

    assert c.dollars() is None


def test_a_cache_entry_missing_the_ttl_key_entirely_makes_the_run_unpriceable():
    """`in` must be checked, not just `is None`: a producer that omits the key (an old
    artifact, a hand-built fixture, a future writer) is the same absence as one that
    writes it as `None`, and `.get(...)` alone cannot tell a caller which."""
    c = _client_with([], [])
    c.cache_events = [{"name": "n", "tokens": 1_000_000, "chars": 4000,
                       "expire_time": None}]

    assert c.dollars() is None


def test_a_cache_entry_with_a_real_zero_ttl_prices_that_entry_at_zero():
    """The guard is against ABSENCE read as zero, not against a genuinely reported
    zero: an entry that truly held for no time truly costs nothing, and the fix must
    not have turned a real zero into a false `None`."""
    c = _client_with([], [])
    c.cache_events = [{"name": "n", "tokens": 1_000_000, "chars": 4000,
                       "expire_time": None, "ttl_seconds": 0}]

    assert c.dollars() == pytest.approx(0.0)


def test_the_per_row_cost_sums_to_the_run_total():
    """One arithmetic, two readers. Two copies is how an artifact comes to publish
    a per-stage breakdown that does not add up to its own bill.

    DRIVEN THROUGH THE REAL `_call`, and the assertion READS `row["cost"]` instead of
    re-deriving it. Until 2026-08-16 this test built its rows by hand — with no `cost`
    key on them at all — and then compared `dollars()` against a loop over `_row_cost`,
    i.e. against a copy of `dollars()`'s own body. It could not fail: if `_call` stopped
    writing the per-row `cost`, or wrote the wrong number, the test stayed green while
    the artifact's per-stage breakdown stopped adding up to its bill.

    THREE ROWS AND TWO TIERS on purpose: `dollars()` pairs `usage` with `tiers_used` BY
    POSITION, and a single-tier run cannot detect a misalignment. The retried attempt is
    the third case — a row that must price to exactly zero rather than to an invented
    invoice.

    TWO CASES, both load-bearing. `cache_events == []` (below) is a real input — a run
    that never opens a cache — and the per-row sum really does equal `dollars()` there;
    that assertion stays. But it is also the ONLY shape this test exercised until
    2026-08-16, and every shipped ensemble creates one cache entry PER LENS, so the
    fixture was hiding the case that actually ships. The second block adds a non-empty
    `cache_events` and asserts the DOCUMENTED relationship — `dollars()` is the per-row
    sum plus storage, because storage has no row to land on — rather than equality,
    which would be false the moment a cache entry exists.
    """
    client = _client_that_fails(1)
    client._call("sys", "user", None, "high")
    client.service_tier = "standard"       # a second call served at another tier
    client._call("sys", "user", None, "high")

    assert [u["outcome"] for u in client.usage] == ["retried", "ok", "ok"]
    assert client.tiers_used == ["flex", "flex", "standard"]
    # The field must EXIST on every row: a missing key here is the failure the old
    # version of this test could not see, so name it separately from the sum.
    assert all("cost" in u for u in client.usage)
    assert sum(u["cost"] for u in client.usage) == pytest.approx(client.dollars())
    # Nothing was billed for the attempt that never returned; the later rows were.
    assert client.usage[0]["cost"] == 0.0
    assert client.usage[1]["cost"] > 0 and client.usage[2]["cost"] > 0

    # NON-EMPTY `cache_events`: the shape every real run has, and the one the fixture
    # above hid. `harness/cli.py`'s `by_stage` breakdown sums `row["cost"]` — it can
    # never see storage — so on a real run its total (`call_dollars`) and `dollars()`
    # (the run total) MUST differ by exactly the storage term, not agree.
    client.cache_events = [{"name": "n", "tokens": 1_000_000, "chars": 0,
                            "expire_time": None, "ttl_seconds": 3600}]
    call_total = sum(u["cost"] for u in client.usage)
    assert client.dollars() == pytest.approx(call_total + 1.00)
    assert client.dollars() != pytest.approx(call_total)


def test_a_row_is_priced_at_the_tier_that_actually_served_it():
    """A flex request that fell back bills at standard, and that difference IS the
    number the tier is being evaluated on."""
    row = {"model": "gemini-3.7-flash", "input": 1_000_000, "output": 0,
           "thoughts": 0, "cached": 0}
    client = _client_with([row], ["flex"])

    assert client._row_cost(row, "standard") > client._row_cost(row, "flex")


def test_the_recorded_row_carries_its_stage_and_its_cost():
    """The two fields the OpenRouter row has had all along.

    Driven through the REAL `_call`, with only the SDK's transport faked, because
    the property under test is what that method records — a hand-built dict would
    assert the test's own idea of the row shape and stay green if `_call` stopped
    writing either field.
    """
    from diffox.config import Config
    from diffox.llm import call_stage
    from diffox.llm.gemini import GeminiClient

    class _Usage:
        prompt_token_count = 1_000
        candidates_token_count = 40
        thoughts_token_count = 12
        cached_content_token_count = 800

    class _Response:
        usage_metadata = _Usage()
        candidates = ()

    class _Models:
        def generate_content(self, **kwargs):
            return _Response()

    class _SDK:
        models = _Models()

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.7-flash"
    client.config = Config(mechanical_model="gemini-3.7-flash")
    client.service_tier = "flex"
    client.fallback_tier = "standard"
    client.retries = 2
    client.backoff = 0.0
    client.tiers_used = []
    client.usage = []
    client.cache_events = []
    client._client = _SDK()

    with call_stage.stage("lens"):
        client._call("sys", "user", None, "high")

    recorded = client.usage[0]
    assert recorded["stage"] == "lens"
    assert recorded["cost"] > 0
    # An ESTIMATE, and the record says so: OpenRouter reports its own `cost`, this
    # is our table. A consumer summing both is mixing an invoice with a guess.
    assert recorded["cost_source"] == "table"
    # The row and the run total are the same arithmetic.
    assert recorded["cost"] == client.dollars()


def test_a_call_outside_any_stage_records_the_honest_label():
    """`unknown` is a legitimate value — judge calls and offline tools make no
    stage — and must not be silently rewritten into a review stage."""
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    class _Response:
        usage_metadata = None
        candidates = ()

    class _Models:
        def generate_content(self, **kwargs):
            return _Response()

    class _SDK:
        models = _Models()

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.7-flash"
    client.config = Config(mechanical_model="gemini-3.7-flash")
    client.service_tier = None
    client.fallback_tier = None
    client.retries = 0
    client.backoff = 0.0
    client.tiers_used = []
    client.usage = []
    client._client = _SDK()

    client._call("sys", "user", None, None)

    assert client.usage[0]["stage"] == "unknown"


# --- a failed attempt is time that elapsed, and it goes on the record -----------
#
# FOUND BY NEEDING IT. An arm spent 473 minutes on 18 PRs (`holdout_ship2`) and the
# artifact could not say where: Gemini rows carried no `seconds`, and a retried
# attempt appended no row at all, so a PR whose calls were denied capacity three
# times looked identical to one answered first try. The diagnosis had to be INFERRED
# from the tier-fallback rate, which is exactly the "a stored total is a number
# nobody can check" gap the ledger exists to close.


class _Boom(Exception):
    pass


def _client_that_fails(n_failures, *, retries=2, fallback="standard",
                       text="503 UNAVAILABLE currently experiencing high demand"):
    """A client whose first `n_failures` attempts raise `text`.

    `text` is a parameter because the retry REASON is now part of the record, and a
    fixture that can only produce one error class cannot show that the record
    distinguishes them.
    """
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    class _Usage:
        prompt_token_count = 100
        candidates_token_count = 10
        thoughts_token_count = 5
        cached_content_token_count = 0

    class _Response:
        usage_metadata = _Usage()
        candidates = ()

    calls = {"n": 0}

    class _Models:
        def generate_content(self, **kwargs):
            calls["n"] += 1
            if calls["n"] <= n_failures:
                raise _Boom(text)
            return _Response()

    class _SDK:
        models = _Models()

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.7-flash"
    client.config = Config(mechanical_model="gemini-3.7-flash")
    client.service_tier = "flex"
    client.fallback_tier = fallback
    client.retries = retries
    client.backoff = 0.0          # no real sleeping in a unit test
    client.tiers_used = []
    client.usage = []
    client.cache_events = []
    client._client = _SDK()
    return client


def test_a_retried_attempt_lands_on_the_ledger():
    client = _client_that_fails(2)

    client._call("sys", "user", None, "high")

    assert [r["outcome"] for r in client.usage] == ["retried", "retried", "ok"]
    # Zero on every billed field: nothing was billed, and inventing an invoice for a
    # call that never returned is its own defect.
    for row in client.usage[:2]:
        assert (row["input"], row["output"], row["thoughts"], row["cost"]) == (0, 0, 0, 0.0)
    assert client.usage[-1]["input"] == 100


def test_every_row_keeps_its_tier_so_pricing_cannot_shift():
    """`dollars()` pairs `usage[i]` with `tiers_used[i]` BY POSITION. A row without
    its tier would move every later call onto the wrong price — the alignment is
    load-bearing, not bookkeeping."""
    client = _client_that_fails(2)

    client._call("sys", "user", None, "high")

    assert len(client.tiers_used) == len(client.usage)
    # And the zero-token rows contribute nothing, so the bill is the successful call.
    assert client.dollars() == client._row_cost(client.usage[-1], client.tiers_used[-1])


def test_the_attempt_index_and_the_stage_survive_the_retry():
    from diffox.llm import call_stage

    client = _client_that_fails(1)

    with call_stage.stage("lens"):
        client._call("sys", "user", None, "high")

    assert [r["attempt"] for r in client.usage] == [0, 1]
    assert {r["stage"] for r in client.usage} == {"lens"}


def test_a_terminal_failure_is_recorded_before_it_raises():
    """The arm must be able to see the time a lost call spent. Without the row the
    only trace is the exception, which the caller may turn into a lens_failure with
    no duration attached."""
    client = _client_that_fails(99, retries=1, fallback=None)

    with pytest.raises(_Boom):
        client._call("sys", "user", None, "high")

    assert [r["outcome"] for r in client.usage] == ["retried", "failed"]
    assert len(client.tiers_used) == len(client.usage)


def test_the_backoff_falls_outside_the_measured_span(monkeypatch):
    """`seconds` is network time and `slept` is the wait, kept apart on purpose: a
    stage that is slow because the provider is slow and one that is slow because it
    keeps being denied capacity need opposite fixes.

    The sleep is a fake that ADVANCES the module's monotonic clock by what it was
    asked to wait, so the 2 seconds cost nothing here and still land inside
    `seconds` if the row were recorded after the wait."""
    import time as real_time

    from diffox.llm import gemini

    slept_so_far = [0.0]

    class _Clock:
        def __getattr__(self, name):
            return getattr(real_time, name)

        def monotonic(self):
            return real_time.monotonic() + slept_so_far[0]

        def sleep(self, seconds):
            slept_so_far[0] += seconds

    monkeypatch.setattr(gemini, "time", _Clock())
    client = _client_that_fails(1)
    client.backoff = 2.0

    client._call("sys", "user", None, "high")

    retried, ok = client.usage
    assert retried["slept"] == 2.0    # backoff * 2**0
    assert ok["slept"] == 0.0
    # STRICTLY LESS THAN THE SLEEP, which is the whole claim. `seconds >= 0.0` was the
    # assertion here until 2026-08-16 and elapsed monotonic time is never negative, so
    # it passed vacuously — including in the world where `_attempt_row` ran AFTER
    # `time.sleep(slept)` and folded the 2 seconds into `seconds`, the exact confusion
    # this pair of fields exists to prevent.
    assert retried["seconds"] < retried["slept"]
    assert ok["seconds"] >= 0.0


# --- the per-call model override must reach the wire ------------------------------
#
# The last open audit item read "`llm/gemini.py` ignores the `model=` argument" and was
# never verified. Measured 2026-08-15: it is honoured, and the usage row records the id
# actually SENT rather than the client's default.
#
# It is pinned here because the failure mode is silent and expensive. The same defect on
# the OpenRouter side — a `model=` accepted and dropped — invalidated three arms and a
# published mechanism story before anyone noticed: the arm runs the client's default,
# the artifact records the default, and nothing disagrees. A wire check was the only
# thing that caught it.


def test_a_per_call_model_override_is_sent_and_recorded():
    from diffox.config import Config
    from diffox.llm import call_stage
    from diffox.llm.gemini import GeminiClient

    sent = {}

    class _Models:
        def generate_content(self, **kwargs):
            sent["model"] = kwargs.get("model")

            class _R:
                usage_metadata = None
                candidates = ()

            return _R()

    class _SDK:
        models = _Models()

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.6-flash"          # the client's own default
    client.config = Config(mechanical_model="gemini-3.7-flash")
    client.service_tier = None
    client.fallback_tier = None
    client.retries = 0
    client.backoff = 0.0
    client.tiers_used = []
    client.usage = []
    client._client = _SDK()

    with call_stage.stage("lens"):
        client._call("sys", "user", None, "high", model="gemini-3.7-flash")

    assert sent["model"] == "gemini-3.7-flash", (
        "the per-call model was dropped: the arm would run the client's default while "
        "every artifact recorded the requested id"
    )
    # And the LEDGER agrees with the wire — recording the default here is what makes
    # the drop self-confirming.
    assert client.usage[0]["model"] == "gemini-3.7-flash"


def test_the_client_derives_its_model_from_the_config():
    """No stale literal default. This was `model="gemini-3.6-flash"`, the shipped id
    when the parameter was written and wrong since 2026-08-13 — so any caller that
    omitted `model` ran a model the config did not name, and every artifact credited
    the config.

    Found live: a tool built `GeminiClient(cfg)` for its `--semantic-dedup` replay,
    whose own comment still said "(gemini-3.6-flash)".
    """
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    client = GeminiClient.__new__(GeminiClient)
    GeminiClient.__init__(
        client, Config(finder_model="gemini-3.7-flash",
                       mechanical_model="gemini-3.7-flash",
                       verify_model="gemini-3.7-flash"),
        api_key="unit-test-key",
    )

    assert client.model == "gemini-3.7-flash"


def test_a_config_that_names_no_gemini_model_refuses_rather_than_guessing():
    """`self.model` is not merely a fallback: `_cache_for` creates the context cache
    with `caches.create(model=self.model)` and Gemini binds cached content to ONE model,
    so a guessed id costs the cache as well as the call. And a measurement that
    describes a model nobody selected is this repo's most expensive defect class."""
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    shipped_elsewhere = Config(finder_model="openai/gpt-5.6-luna",
                               mechanical_model="openai/gpt-5.6-luna",
                               verify_model="openai/gpt-5.6-luna")

    with pytest.raises(ValueError) as caught:
        GeminiClient.__init__(GeminiClient.__new__(GeminiClient), shipped_elsewhere,
                              api_key="unit-test-key")

    assert "does not name" in str(caught.value)


# --- a retried row must say WHICH condition fired --------------------------------
#
# FOUND BY NEEDING IT, again. `ship_fresh31` (31 PRs, 2026-08-18) recorded 775 of its
# 1,201 lens attempts as `outcome: "retried"` with every token field zero — 92% of the
# shipped stack's lens calls failing twice and succeeding on the third, burning 43% of
# the arm's lens wall clock for no dollars. The record could prove THAT and could not
# say WHY: `429` (our own concurrency against a quota) and `503` (the provider having a
# bad hour) need opposite responses — fewer workers versus retry harder — and the row
# was identical under both. This is the rule `CLAUDE.md` states about records that
# cannot distinguish two states, applied to the retry path.


@pytest.mark.parametrize("text,expected", [
    ("503 UNAVAILABLE currently experiencing high demand", "503"),
    ("429 RESOURCE_EXHAUSTED quota exceeded for this project", "429"),
    ("RESOURCE_EXHAUSTED without a numeric code", "RESOURCE_EXHAUSTED"),
    ("UNAVAILABLE without a numeric code", "UNAVAILABLE"),
])
def test_a_retried_row_names_the_condition_that_caused_it(text, expected):
    client = _client_that_fails(1, text=text)

    client._call("sys", "user", None, "high")

    retried, ok = client.usage
    assert retried["reason"] == expected
    # The successful row has nothing to explain, and inventing a reason for it would
    # make the column unreadable by any counter.
    assert ok["reason"] is None


def test_a_terminal_failure_names_its_condition_too():
    """The give-up row is the one an operator reads first, so it must not be the one
    row that says nothing. A non-retryable error never matches `_RETRYABLE`, so it is
    classified by exception type — the message itself is deliberately NOT recorded:
    provider messages can echo request content, and recorded rows are quoted into
    documents."""
    client = _client_that_fails(99, retries=0, fallback=None,
                                text="INVALID_ARGUMENT schema is not supported")

    with pytest.raises(_Boom):
        client._call("sys", "user", None, "high")

    failed, = client.usage
    assert failed["outcome"] == "failed"
    assert failed["reason"] == "type:_Boom"
    assert "schema is not supported" not in json.dumps(client.usage)


def test_the_reason_counts_are_what_diagnoses_a_storm():
    """The whole point: summing the column separates a quota problem from an outage."""
    import collections

    client = _client_that_fails(2, text="429 RESOURCE_EXHAUSTED quota exceeded")

    client._call("sys", "user", None, "high")

    counts = collections.Counter(r["reason"] for r in client.usage
                                 if r["outcome"] == "retried")
    assert counts == {"429": 2}


# --- the service tier is a POLICY FIELD, and it was invisible ---------------------
#
# THE DEFECT. The shipped configuration is documented as including `--no-flex`, but the
# tier was not a `Config` field: an eval sweep set it as `None if no_flex else "flex"`,
# so flex was the DEFAULT and `--shipped` — which measures `Config()` exactly and
# refuses flags that would be ignored — could not express the shipped policy at all.
# Every `--shipped` arm therefore ran flex-first.
# `_arm.json` stamps `vars(Config())`, so none of the 172 arms on disk records which
# tier it ran; it can only be recovered from the `tiers_used` column after the fact.
#
# Measured cost of that invisibility: on 2026-08-18 flex returned 503 on ~100% of
# attempts, so 775 of `ship_fresh31`'s 1,201 lens attempts were refused flex calls —
# 43% of the arm's lens wall clock for no output. And `holdout_g37`'s published
# $0.16259/PR was 94% flex-served, i.e. half price; the same rows at standard are
# $0.29964.
#
# The code's own comment said "FLEX IS OPT-IN NOW" while the code made it the default.


def test_the_shipped_config_does_not_ask_for_flex():
    """The field exists so the shipped policy is expressible AND stampable. Default is
    the documented one, and flex is opt-in — asserted against `Config()` rather than a
    literal so the test follows the shipped value instead of pinning a second copy."""
    from diffox.config import Config

    assert Config().service_tier is None
    assert Config().fallback_tier is None


def test_a_flex_config_still_falls_back_rather_than_failing():
    """Opting in must not mean giving up the standard retry: flex's whole failure mode
    is refusal, and an arm that asked for cheap capacity still wants an answer."""
    from diffox.config import Config

    # THE GEMINI SEAT IS NAMED: the tier is this client's question and the shipped
    # stages no longer route to it.
    cfg = Config(service_tier="flex", fallback_tier="standard",
                 mechanical_model="gemini-3.7-flash")
    assert (cfg.service_tier, cfg.fallback_tier) == ("flex", "standard")


def test_the_client_takes_its_tier_from_the_config_when_not_told():
    """`GeminiClient(config)` with no explicit tier must follow the config, or the
    field would be decoration while `_one` kept deciding — which is the arrangement
    that hid the policy in the first place."""
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    plain = GeminiClient.__new__(GeminiClient)
    # THE SEAT NAMED: this client refuses a config that does not name its vendor,
    # and that refusal has its own test — feeding it one here would assert that
    # gate instead of the tier derivation this test is about.
    GeminiClient.__init__(plain, Config(mechanical_model="gemini-3.7-flash"),
                          api_key="x")
    assert (plain.service_tier, plain.fallback_tier) == (None, None)

    flexed = GeminiClient.__new__(GeminiClient)
    GeminiClient.__init__(flexed, Config(service_tier="flex",
                                        fallback_tier="standard",
                                        mechanical_model="gemini-3.7-flash"),
                          api_key="x")
    assert (flexed.service_tier, flexed.fallback_tier) == ("flex", "standard")


def test_an_explicit_tier_argument_still_wins_over_the_config():
    """The argument is how a sweep asks one arm for a different tier without mutating
    the object every other arm shares."""
    from diffox.config import Config
    from diffox.llm.gemini import GeminiClient

    c = GeminiClient.__new__(GeminiClient)
    GeminiClient.__init__(c, Config(service_tier="flex",
                                    mechanical_model="gemini-3.7-flash"),
                          api_key="x",
                          service_tier="standard")
    assert c.service_tier == "standard"


# ---------------------------------------------------------------------------
# THE PRICE ROW AGAINST THE VENDOR'S OWN PAGE, which is the only control this table
# has ever had. The price audit says in its docstring that it deliberately cannot
# audit Gemini -- `_row_cost` computes cost FROM this constant, so solving our own
# rows recovers the constant and proves nothing, and Google publishes no pricing
# endpoint. So the check has to be against the published page, and these are the two
# facts from it that no arithmetic here can regenerate.
#
# READ 2026-08-26 from https://ai.google.dev/gemini-api/docs/pricing, page stamped
# "Last updated 2026-08-26 UTC", for BOTH gemini-3.7-flash and gemini-3.6-flash:
#
#     standard   $0.75  in / $3.75  out   through 2026-12-31, then $1.50 / $7.50
#     flex       $0.375 in / $1.875 out   through 2026-12-31, then $0.75 / $3.75
#     batch      $0.375 in / $1.875 out   through 2026-12-31
#     priority   $1.35  in / $6.75  out   through 2026-12-31
#
# and the page states the two models are priced IDENTICALLY. Corroborated by a second,
# independent source the same day: OpenRouter's per-endpoint listing for
# `google/gemini-3.7-flash` gives `google-ai-studio` 0.750/3.750 and
# `google-ai-studio/flex` 0.375/1.875.
# ---------------------------------------------------------------------------

_VENDOR_STANDARD = (0.75, 3.75)
_VENDOR_FLEX = (0.375, 1.875)


def test_the_two_flash_models_are_priced_IDENTICALLY_because_the_vendor_says_so():
    """The single assertion that catches the defect, and it needs no absolute number.

    Google prices 3.6-flash and 3.7-flash the same. Our table had them FOUR times
    apart -- 3.6 at (1.50, 7.50) and 3.7 at (0.375, 1.875) -- each wrong by 2x in the
    OPPOSITE direction, so no ratio between an arm and its own baseline could reveal
    it. Only the vendor's identity claim can.
    """
    from diffox.llm.gemini import GeminiClient

    assert (GeminiClient.PRICE_BY_MODEL["gemini-3.6-flash"]
            == GeminiClient.PRICE_BY_MODEL["gemini-3.7-flash"])


def test_the_standard_column_is_the_vendors_standard_rate_not_its_flex_rate():
    """The defect's exact shape: the standard column held the FLEX rate.

    The old comment reasoned "list is $0.75/$3.75 under a 50% campaign, so the
    invoice is $0.375/$1.875" -- but $0.75/$3.75 IS the campaign-discounted STANDARD
    rate on the vendor's page, so the 50% was applied twice. CLAUDE.md names this
    exact failure: "measured under `flex` while the CLI paid `standard`".
    """
    from diffox.llm.gemini import GeminiClient

    for model in ("gemini-3.6-flash", "gemini-3.7-flash"):
        std, flex = GeminiClient.PRICE_BY_MODEL[model]
        assert std == _VENDOR_STANDARD, f"{model} standard column"
        assert flex == _VENDOR_FLEX, f"{model} flex column"
        assert std != flex, "a table whose two tiers agree cannot price a fallback"


def test_the_tier_the_cli_defaults_to_is_billed_at_the_standard_rate():
    """The two halves of the defect only meet at the call site.

    `harness/cli.py` defaults `PROOFREAD_SERVICE_TIER` to "standard", and
    `GeminiClient` builds `genai.Client(api_key=...)` -- AI Studio, not Vertex. So
    every shipped review is a standard-tier AI Studio call, and pricing it from the
    flex column understates the bill by exactly 2x. One million output tokens is the
    unit that makes the rate readable straight off the assertion.
    """
    from diffox.llm.gemini import GeminiClient

    client = GeminiClient.__new__(GeminiClient)
    client.model = "gemini-3.7-flash"
    client.service_tier = "standard"
    client.tiers_used = ["standard"]
    client.cache_events = []
    client.usage = [{"model": "gemini-3.7-flash", "input": 0, "output": 1_000_000,
                     "thoughts": 0, "cached": 0}]
    assert client.dollars() == pytest.approx(_VENDOR_STANDARD[1])
