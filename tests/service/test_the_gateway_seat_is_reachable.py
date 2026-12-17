"""What a hosted review needs before a gateway model can serve it.

🔴 EVERY ONE OF THESE WAS FOUND BY RUNNING THE CODE, NOT BY READING IT, in a five-angle
audit of the swap from `gemini-3.7-flash` to `deepseek/deepseek-v4-flash-0731`. Two
independent sweeps reached the same four, which is what made them worth trusting before
any of them had a test.

The shape they share: the hosted path was built when one vendor served every seat, so the
places that name a vendor name Google. None of them fails loudly — the key is absent, the
pin is absent, the client refuses and the caller swallows. A review would post, look
ordinary, and be a different review than the one that was measured.
"""
from __future__ import annotations


import pytest

from diffox import naming
from diffox.service import engine


_GATEWAY = "deepseek/deepseek-v4-flash-0731"


def test_the_engine_gets_the_gateway_key_it_will_need():
    """`engine_env` builds the subprocess environment FROM SCRATCH — `subprocess.run`
    replaces the parent's rather than extending it — so a key it does not name does not
    exist for the engine. It named `GOOGLE_API_KEY` and nothing else credential-shaped,
    and `load_env()` cannot rescue it: the engine runs with `cwd` inside the customer's
    clone, where there is no `.env` of ours."""
    env = engine.engine_env(google_api_key="g", openrouter_api_key="o",
                            service_tier="standard")

    assert env["OPENROUTER_API_KEY"] == "o"
    assert env["GOOGLE_API_KEY"] == "g"


def test_an_absent_gateway_key_is_absent_and_not_empty():
    """`CLAUDE.md`: a missing measurement is recorded as `None`, never as a value. An
    exported `OPENROUTER_API_KEY=` would pass every presence check and fail at the
    vendor — the shape `service.settings._usable` exists to refuse."""
    env = engine.engine_env(google_api_key="g", openrouter_api_key=None,
                            service_tier="standard")

    assert "OPENROUTER_API_KEY" not in env


def test_the_engine_environment_is_written_in_the_spelling_this_project_writes():
    """Readers take every spelling and writers produce one. This writer produced the
    retired one."""
    env = engine.engine_env(google_api_key="g", openrouter_api_key="o",
                            service_tier="standard", lang="tr")

    assert env[naming.name("SERVICE_TIER")] == "standard"
    assert env[naming.name("LANG")] == "tr"


def test_the_gateway_model_is_pinned_to_no_endpoint_once_the_one_it_was_measured_on_left():
    """🔴 THE PROVIDER IS THE HAZARD, NOT THE MODEL — measured when the lite tier was
    chosen, where five of ten endpoints
    returned ZERO thinking tokens, and thinking is this pipeline's largest lever
    (F1 0.327 -> 0.553). So the id shipped pinned to Baidu, the endpoint the measured arm
    ran on, as a row of the shipped configuration and not an operator's export.

    BAIDU STOPPED SERVING THE ID ON 2026-12-10, and the row left with it: a pin that names
    nobody asks for an endpoint that does not exist, and no other company was measured. The
    hazard above is why this id is no review's seat (the factory test below, and the reader
    seat's own refusal), and a pin is not what stands between it and a review any more."""
    from diffox.llm.openrouter import _vendor_pin

    assert _vendor_pin(_GATEWAY) is None


def test_a_pin_reaches_the_wire_with_fallbacks_off():
    """A pin that allows fallbacks is not a pin: the run finishes on whatever weights
    were free, which is the condition being fixed. A refused request is visible; a
    quietly re-routed one is not. Asked of a gateway id that carries a row; the unpinned
    one beside it sends no `provider` block at all.

    THE MODEL IS PASSED TO THE CLIENT BY NAME. This test built its client from
    `Config(finder_model=...)` and never passed `model`, so what it asked was always the
    client's own default id — the same one by coincidence, which is why nobody saw it until
    that id lost its row and the test had to ask a different one."""
    from diffox.config import Config
    from diffox.llm.openrouter import OpenRouterClient, _vendor_pin

    pinned = "google/gemini-3.8-flash"
    client = OpenRouterClient(Config(), model=pinned, api_key="k")
    body = client._body("sys", "user", None, None, None)

    assert body["provider"]["only"] == _vendor_pin(pinned).split(",") == ["Google"]
    assert body["provider"]["allow_fallbacks"] is False
    unpinned = OpenRouterClient(Config(), model=_GATEWAY, api_key="k")
    assert "provider" not in unpinned._body("sys", "user", None, None, None)


def test_the_reader_seat_factory_builds_no_gateway_seat():
    """`_mechanical_client` named `GeminiClient` outright once, and then dispatched on the seat to whichever vendor
    it named — the gateway included. The reader seat carries the customer's code to whoever answers it, and the
    privacy page names Anthropic alone, so
    a gateway seat is refused by the factory itself, loudly, and every caller already reads a raise here as "no
    client" (`settings._reader_model` refuses the same seat before anything starts)."""
    from diffox.service.handler import _mechanical_client

    with pytest.raises(ValueError, match="reader seat"):
        _mechanical_client(anthropic_api_key="a", model=_GATEWAY)


def test_nor_a_gemini_seat_and_an_anthropic_seat_is_built():
    """Google's own API is a company the page does not name either. The positive control: the factory builds a seat
    it may serve, so the two refusals above are the seat's and not a factory that builds nothing."""
    from diffox.service.handler import _mechanical_client

    with pytest.raises(ValueError, match="reader seat"):
        _mechanical_client(anthropic_api_key="a", model="gemini-3.7-flash")
    client, model = _mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    assert model == "claude-sonnet-5-5"
    assert type(client).__name__ == "LLMClient"


# ── the wiring, which is what makes the parameter more than a parameter ──────────
# 🔴 THE FIRST VERSION OF THIS FIX ADDED `openrouter_api_key` TO `engine_env` AND
# STOPPED. No caller passed it and nothing read it, so end to end the defect stood
# exactly as before — the audit's verifier said so in those words, having run it. A
# parameter nobody supplies is documentation, and these are the assertions that tell the
# two apart.


def _settings(reader_model):
    """THE REAL `Settings`, because `_deps` reads `reader_model` off it now — an
    `object()` stood here and answered the gate with `AttributeError` the day the reader
    seat joined the list it checks. Same argument as `test_handler._Settings`."""
    from diffox.service.settings import Settings
    return Settings(database_url="x", webhook_secret="y", app_id="1",
                    reader_model=reader_model)


def _pin_seats(monkeypatch, model, **extra):
    """Every serving seat on `model`, patched where `_deps` reads it.

    `extra` reaches `Config` verbatim, for a gate that turns on a seat the three serving
    models do not name (the judgment seat's was one, until that seat was deleted on 2026-11-23).

    The object is built BEFORE the patch: a lambda that constructs `Config` while
    standing in for `Config` recurses until the stack ends, which is how the first
    version of this helper failed. AND SO ARE THE SETTINGS, by every caller: their
    validation applies each arm the box serves to `Config()`, and since 2026-11-24 an arm
    inherits every seat it does not name from it (`Config()` is the look, and the ultra arm
    names only its finder and effort), so settings built under the pin would see the ultra
    arm on the gateway and refuse it.
    """
    from diffox.config import Config

    seated = Config(finder_model=model, verify_model=model, mechanical_model=model, **extra)
    monkeypatch.setattr("diffox.config.Config", lambda *a, **k: seated)
    return seated


def test_the_startup_gate_demands_the_KEY_THE_SEATS_NEED(monkeypatch):
    """`CLAUDE.md`: a gate and the value it selects must search the same set — found four
    times in this file family. The gate demanded `GOOGLE_API_KEY` and nothing else, from
    a time when one vendor served every seat: with the seats on a gateway id it would
    demand a key no review spends and never demand the one every review needs."""
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    settings = _settings(_GATEWAY)
    _pin_seats(monkeypatch, _GATEWAY)
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(handler.MissingProviderKey) as caught:
        handler._deps()

    assert "OPENROUTER_API_KEY" in str(caught.value)
    assert _GATEWAY in str(caught.value), "the refusal must name the seat that needs it"


def test_the_gate_demands_the_READER_seat_s_key_too(monkeypatch):
    """🔴 THE FOURTH SEAT. `Settings.reader_model` serves the suggestion button and the
    translation, on a vendor of its own while the engine's three seats sit on the
    gateway here — Anthropic's, the one company it may reach (2026-10-23). A gate that
    read only `Config` would let a box holding the gateway key alone start, review, and
    publish every review without a button or a translation — two features gone, one
    stderr line each. Same rule, one more member of the set."""
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    settings = _settings("claude-sonnet-5-5")
    _pin_seats(monkeypatch, _GATEWAY)
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(handler.MissingProviderKey) as caught:
        handler._deps()

    assert "ANTHROPIC_API_KEY" in str(caught.value)
    assert "claude-sonnet-5-5" in str(caught.value), "the refusal must name the reader seat"


def test_the_gate_does_not_demand_a_key_NO_SEAT_SPENDS(monkeypatch):
    """The other half. A worker refused for a credential nothing calls is a worker that
    cannot start for a reason its operator cannot act on."""
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    settings = _settings(_GATEWAY)
    _pin_seats(monkeypatch, _GATEWAY)
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    # THE REAL SIGNATURE, AND THIS STUB EARNED ITS KEEP. It was `lambda s: object()`,
    # and it BROKE the day `_deps` started asking for a margin — which is what a narrow
    # fake is for. `lambda *a, **k` would have swallowed the new keyword and left the
    # contract unchecked, the shape this repository lost an hour of production to.
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")

    deps = handler._deps()

    assert deps["openrouter_key"] == "o"
    assert not deps["key"], "a key no seat names must not be required OR invented"


def test_the_shipped_seats_demand_no_gateway_key_at_startup(monkeypatch):
    """`Config()` is the look since 2026-11-24 (step 6b-3 of the one-engine removal): every seat it names is Anthropic's,
    so the worker's startup gate (`handler._deps`, which asks `provider_keys_needed(Config(), settings)`) demands
    `ANTHROPIC_API_KEY` and no gateway key — unpinned, the configuration as it ships, on a box that serves both products
    from their own arms. Until that day it demanded `OPENROUTER_API_KEY` for the lens engine's gateway seats, which no box
    had served since 2026-10-23. POSITIVE CONTROL: the same gate with the seats pinned to the gateway demands it
    (`test_the_startup_gate_demands_the_KEY_THE_SEATS_NEED`), and with no Anthropic key this one refuses."""
    from diffox import arms
    from diffox.config import Config
    from diffox.service import handler
    from diffox.service.settings import Settings

    settings = Settings(database_url="x", webhook_secret="y", app_id="1", default_arm=arms.DEFAULT,
                        ultra_selectable=True)
    needed = handler.provider_keys_needed(Config(), settings)
    assert needed["OPENROUTER_API_KEY"] == [] and needed["GOOGLE_API_KEY"] == [], needed
    assert Config().finder_model in needed["ANTHROPIC_API_KEY"], needed
    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())
    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(handler.MissingProviderKey, match="ANTHROPIC_API_KEY"):
        handler._deps()
    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")

    deps = handler._deps()

    assert deps["anthropic_key"] == "a" and deps["openrouter_key"] is None


def test_a_BLANK_key_is_refused_like_an_absent_one(monkeypatch):
    """An exported `OPENROUTER_API_KEY=` passes every presence check and fails at the
    vendor — the commonest deployment mistake there is."""
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    settings = _settings(_GATEWAY)
    _pin_seats(monkeypatch, _GATEWAY)
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setenv("OPENROUTER_API_KEY", "   ")

    with pytest.raises(handler.MissingProviderKey):
        handler._deps()


def test_the_WORKER_hands_on_the_key_it_read(monkeypatch):
    """The first link of the chain, and the one two other tests walk past.

    `review_delivery` is where the worker's own environment becomes an argument. A test
    that injects the key into `review` directly — which is how the engine-side assertions
    reach it — proves the last three links and leaves this one free: dropping
    `openrouter_api_key=deps.get(...)` survived those tests unchanged.
    """
    from diffox.service import handler

    passed = {}
    monkeypatch.setattr(handler, "_deps", lambda: {
        "settings": object(), "key": "g", "openrouter_key": "or-key",
        "tokens": object(), "bot": None})
    monkeypatch.setattr(handler, "review",
                        lambda *a, **kw: passed.update(kw) or 1)

    # A delivery that is NOT a verdict: `review_delivery` routes those away before it
    # ever reaches `_deps`, so `object()` would leave this test asserting nothing.
    import types

    handler.review_delivery(object(), types.SimpleNamespace(
        kind="pull_request", event="pull_request", body=b"{}", delivery_id="d-1"))

    assert passed["openrouter_api_key"] == "or-key"
    assert passed["google_api_key"] == "g"


def test_the_engine_timeout_clears_the_shipped_model_s_measured_tail():
    """🔴 A CEILING CHOSEN AGAINST A SENTENCE, AND THE SENTENCE WAS ABOUT ANOTHER MODEL.

    `TIMEOUT_S` was 900 and its comment read "well past the ~50s a shipped review takes",
    which described the gemini seat. Measured over a 50-PR corpus run
    on the seat that shipped THEN (2026-08):

        mean 509s · median 495s · p90 751s · p95 832s · MAX 842s · over 900s: 0 of 50

    So 900 was not wrong — it was 7% above the largest review anyone had seen, and no
    bigger diff would have survived it. The floor below began as that maximum with a
    factor and is now the maximum itself (the body says why), stated as a FLOOR so a
    reduction below the measured tail has to be deliberate: reverting the constant on
    its own once passed the whole suite, which is how a number chosen once becomes a
    number nobody owns. The seat has moved twice since (GLM, then muse); the body
    carries each move and its measured tail.
    """
    from diffox.config import Config
    from diffox.service.engine import TIMEOUT_S

    # 🔴 THE DOUBLING RULE DIED HERE, AND THAT IS THE SECOND FINDING. The floor above
    # was `2 * observed_max` because on every seat measured until now the doubling fit
    # comfortably under the ceiling below. On `z-ai/glm-5.3-flash` it does not: the
    # measured maximum is 3066s (a 50-PR corpus run, 2026-08-31) and twice
    # that is 6133s, against a ceiling of 3600. The seat's tail has grown into the same
    # order of magnitude as the credential's life, so one of the two had to give — and
    # it cannot be the ceiling, which is the vendor's and not ours.
    #
    # The floor is therefore the MAXIMUM ITSELF, not a multiple of it, and it is still a
    # floor: reverting the constant below the measured tail must fail, which is what this
    # test exists for. The numbers are a WRITTEN SNAPSHOT of the shipped arm, and what
    # ties them to the seat is the `Config` assertion below: the day the seat moves
    # again this test goes red there, and the snapshot is measured anew and rewritten.
    #
    # AND THE SEAT MOVED AGAIN ON 2026-09-03, to the id `Config.finder_model` now holds, whose
    # tail is an order shorter: a 19-PR corpus run maxes at
    # 317s, and the BOX — the distribution this constant actually guards — read 290.8s
    # over its completed reviews on 2026-09-05 (a production read over seven
    # days; 289.7s over the last 24 hours). The floor is the larger of the two
    # measurements, so a ceiling that clears the corpus arm clears the box too, and a
    # reversion below the tail still goes red here rather than on a customer's diff.
    #
    # THE TWO NUMBERS ARE A WRITTEN SNAPSHOT OF ONE SEAT, and a snapshot does not move on
    # its own. What makes it go red when the seat moves is the assertion on `Config`
    # below: the day `finder_model` names another model, this test fails before the
    # floor is read, and whoever moves the seat measures the new tail — on the box, per
    # `engine.TIMEOUT_S`'s own paragraph — and rewrites both numbers with it.
    # AND AGAIN ON 2026-09-22, to `google/gemini-3.8-flash` at `effort=low`, pinned to
    # Vertex. Its corpus tail is shorter than every seat before it: 162s is the largest of
    # 19 reviews in the pinned draw (mean 68s, p90 98s)
    # against 76s unpinned — the pin is the difference, because
    # a pinned pool waits out its own 429s instead of shedding them.
    #
    # 🔴 THE BOX NUMBER IS ABSENT AND IS RECORDED AS ABSENT, NOT AS A FIGURE. This seat has
    # never run on the box, so there is no production distribution to read — and the
    # previous seat's 291s describes a model this constant no longer guards. `CLAUDE.md`:
    # a missing measurement is recorded as `None`, never as a number that looks like one.
    # The floor therefore rests on the corpus arm alone until the release lands, and THE
    # BOX READING IS THE FIRST THING TO TAKE AFTER IT: the production read, the
    # same query that produced 291s for muse, then both numbers get rewritten here. On
    # every seat measured so far the corpus tail was the LARGER of the two (317 vs 291),
    # so resting on it is the conservative side of that pair rather than the loose one.
    #
    # AND AGAIN ON 2026-09-27, to `openai/gpt-6-luna` folded at `effort=high`, through
    # Azure's zero-retention endpoints. Two 31-PR corpus draws: max 181.9s and 176.8s
    # (mean 61s / 64s, p90 93s / 93s). The
    # box has not served it, so its figure is ABSENT again, for the reason above.
    #
    # 🔵 AND AGAIN ON 2026-11-24, TO THE LOOK (`claude-haiku-5-5` at `effort=high`), when `Config()` became it (step 6b-3
    # of the one-engine removal). The look had served the box as the default arm since before that day, but no artifact
    # this file can name records its wall clock — the reviewbench records that chose its seat (`s85/gen/*.json`) carry
    # cost and tool calls and no seconds — so BOTH ITS FIGURES ARE ABSENT, recorded as `None`, and the floor stays the
    # last seat measured until the box is read for this one (the production read over reviews whose finder is
    # the look's).
    measured_seat = "claude-haiku-5-5"
    assert Config().finder_model == measured_seat, (
        f"the seat moved to {Config().finder_model!r}; the timeout floor below was recorded "
        f"for {measured_seat!r} — read the box, then move the numbers")
    look_corpus_max = None      # no artifact records the look's wall clock; see the paragraph above
    look_box_max = None         # served on the box, not read here; see the paragraph above
    corpus_max = 182            # the seat before: a 31-PR corpus draw, 2026-09-27
    measured = [m for m in (look_corpus_max, look_box_max) if m is not None]
    observed_max = max(measured) if measured else corpus_max
    assert TIMEOUT_S >= observed_max, TIMEOUT_S
    # AND UNDER THE INSTALLATION TOKEN'S HOUR, which is the constraint on the other side:
    # a review that outlives its token cannot post what it found.
    assert TIMEOUT_S < 3600, TIMEOUT_S

