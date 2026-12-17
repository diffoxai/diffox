# tests/llm/test_router.py
"""Cross-vendor routing — without it the measured architecture cannot run at all.

The engine took one client for the whole review, which assumed one vendor. The
configuration the measurements arrived at spans two: the cheap stages on Gemini, K2
on Sonnet because cheap models delete real findings there. So the review needs both
in one pass.

The failure this must prevent is a misroute, and a misroute does not look like a
routing bug. A Gemini id sent to the Anthropic client raises an error naming the
MODEL, and the natural reading of that is "wrong model id in the config".
"""
import pytest

from diffox.config import Config
from diffox.llm.router import RoutingClient


class _Spy:
    def __init__(self, name, cost=0.0):
        self.name = name
        self.calls = []
        self._cost = cost

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        return {"who": self.name}

    def complete_text(self, **kwargs):
        self.calls.append(kwargs)
        return self.name

    def dollars(self):
        return self._cost


def _router(**kw):
    gem, ant = _Spy("gemini"), _Spy("anthropic")
    return RoutingClient(Config(), {"gemini-": gem, "claude-": ant}, **kw), gem, ant


def _ask(router, model):
    return router.complete_structured(system="s", user="u", schema={}, model=model)


def test_each_model_reaches_its_own_vendor():
    router, gem, ant = _router()

    assert _ask(router, "gemini-3.6-flash") == {"who": "gemini"}
    assert _ask(router, "claude-sonnet-5") == {"who": "anthropic"}
    assert len(gem.calls) == 1 and len(ant.calls) == 1


def test_a_stage_that_names_no_model_uses_the_configured_finder():
    """`model=None` is how several stages call; it must not be unroutable."""
    router, gem, _ = _router()          # set explicitly: the default id may be either vendor
    router.config.finder_model = "gemini-3.6-flash"

    assert _ask(router, None) == {"who": "gemini"}


def test_an_unknown_model_raises_instead_of_picking_a_vendor():
    """Falling through to whichever client is first would send the call to a vendor
    that does not have the model, and the resulting error would name the MODEL —
    sending the reader to the config instead of to the routing."""
    router, _, _ = _router()

    with pytest.raises(ValueError, match="no client for model"):
        _ask(router, "grok-4.5")


def test_an_explicit_default_catches_the_unknown_model():
    fallback = _Spy("fallback")
    router, _, _ = _router(default=fallback)

    assert _ask(router, "grok-4.5") == {"who": "fallback"}


def test_the_longest_matching_prefix_wins():
    """So one model of a family can be split out later without disturbing the rest."""
    cheap, strong = _Spy("cheap"), _Spy("strong")
    router = RoutingClient(Config(), {"claude-": strong, "claude-haiku": cheap})

    assert _ask(router, "claude-haiku-4-5") == {"who": "cheap"}
    assert _ask(router, "claude-sonnet-5") == {"who": "strong"}


def test_the_call_reaches_the_vendor_unchanged():
    """Every argument matters downstream: cache_prefix drives the context cache,
    effort drives the thinking budget, the schema constrains generation, and
    cache_user marks K2's repeated seat prompt as a cache breakpoint.

    A router that silently dropped an argument would be invisible: the call still
    succeeds and the only symptom is a bill nobody reconciles. Asserting the whole
    dict rather than individual keys is what makes a forgotten passthrough fail
    here — as `cache_user` did when it was added."""
    router, gem, _ = _router()

    router.complete_structured(system="sys", user="usr", schema={"x": 1},
                               model="gemini-3.6-flash", effort="high",
                               cache_prefix="BLOCK", cache_user=True)

    assert gem.calls[0] == {"system": "sys", "user": "usr", "schema": {"x": 1},
                            "model": "gemini-3.6-flash", "effort": "high",
                            "cache_prefix": "BLOCK", "cache_user": True}


def test_complete_text_routes_too():
    router, gem, ant = _router()

    assert router.complete_text(system="s", user="u", model="claude-sonnet-5") == "anthropic"
    assert not gem.calls


def test_cost_sums_across_vendors():
    """Each client prices its own calls — Gemini subtracts cached tokens before
    applying the cache rate, Anthropic bills cache writes at 1.25x — so the total is
    a sum, not a re-derivation."""
    gem, ant = _Spy("gemini", cost=0.041), _Spy("anthropic", cost=0.126)
    router = RoutingClient(Config(), {"gemini-": gem, "claude-": ant})

    assert router.dollars() == pytest.approx(0.167)


def test_routing_is_recorded_for_the_audit():
    router, _, _ = _router()
    _ask(router, "gemini-3.6-flash")
    _ask(router, "claude-sonnet-5")

    assert router.routed == [("gemini-3.6-flash", "gemini-"),
                             ("claude-sonnet-5", "claude-")]


def test_a_router_with_no_clients_is_rejected():
    with pytest.raises(ValueError, match="at least one"):
        RoutingClient(Config(), {})


def test_an_unnamed_call_is_dispatched_with_the_finder_model_not_the_clients_default():
    """Routing and dispatch must read the same field.

    They did not: `_client_for` resolved `None` to `config.finder_model` to pick a
    client, then the wrapper forwarded `None` and the client fell back to its own
    default. On `--flash --finder-model deepseek/deepseek-v4-pro-0813` that sent 66
    lens calls to `deepseek-v4-flash-0731` — the plain OpenRouter client's
    constructor default — while k1/k2, which name their model, went to `-0813`.
    """
    from diffox.config import Config
    from diffox.llm.router import RoutingClient

    class Spy:
        def __init__(self) -> None:
            self.seen: list = []

        def complete_structured(self, *, model=None, **kw):
            self.seen.append(model)
            return {}

        def complete_text(self, *, model=None, **kw):
            self.seen.append(model)
            return ""

    spy = Spy()
    config = Config(finder_model="deepseek/deepseek-v4-pro-0813")
    router = RoutingClient(config, {"deepseek/": spy})

    router.complete_structured(system="s", user="u", schema={})
    router.complete_text(system="s", user="u")
    assert spy.seen == ["deepseek/deepseek-v4-pro-0813"] * 2

    # A caller that DOES name a model still wins over the finder default.
    router.complete_structured(system="s", user="u", schema={},
                               model="deepseek/deepseek-v4-flash-0731")
    assert spy.seen[-1] == "deepseek/deepseek-v4-flash-0731"


def test_one_client_on_two_prefixes_is_billed_once():
    """OpenRouter is a gateway, not a vendor: `deepseek/` and `x-ai/` resolve to the
    SAME client object, and summing over routes billed it once per route.

    MEASURED 2026-08-13, on one pull request of the `hybrid` arm: openrouter $0.276 +
    anthropic $0.048 = $0.324, while `dollars()` returned $0.600 — $0.276 counted twice.
    """
    import pytest

    from diffox.config import Config
    from diffox.llm.router import RoutingClient

    class Priced:
        def __init__(self, amount: float) -> None:
            self.amount = amount

        def dollars(self) -> float:
            return self.amount

    gateway = Priced(0.276)
    anthropic = Priced(0.048)
    router = RoutingClient(Config(), {"deepseek/": gateway, "x-ai/": gateway,
                                      "claude-": anthropic})
    assert router.dollars() == pytest.approx(0.324)

    # Two clients of the same vendor with different settings (the reasoning-off
    # alias seat) are distinct objects with distinct ledgers — both counted.
    alias = Priced(0.010)
    router = RoutingClient(Config(), {"deepseek/": gateway, "x-ai/": gateway,
                                      "deepseek-fast/": alias})
    assert router.dollars() == pytest.approx(0.286)


# --- a cost total may not silently omit a vendor ---------------------------------
#
# `dollars()` filtered with `if hasattr(c, "dollars")`, which drops any client that cannot
# price itself — and `diffox.llm.client.LLMClient`, the Anthropic client the PRODUCT
# builds, had none until 2026-10-01. Only the research harness's own metered client did,
# so the harness could report Anthropic spend and the shipped entry point could not: the
# moment a stage named a `claude-` model, the total came back missing a vendor and looked
# exactly like a correct one. The raise below stays for a client written later.


class _Unmetered:
    """A client with no `dollars()` — the shape `LLMClient` had until 2026-10-01."""

    def complete_structured(self, **kwargs):
        return {}

    def complete_text(self, **kwargs):
        return ""


def test_an_unmetered_vendor_makes_the_total_refuse_rather_than_understate():
    from diffox.llm.router import RoutingClient

    class Priced:
        def dollars(self):
            return 0.5

    router = RoutingClient(Config(), {"gemini-": Priced(),
                                      "claude-": _Unmetered()})

    with pytest.raises(NotImplementedError) as caught:
        router.dollars()

    # The message must name WHICH seat cannot price itself; "cost unavailable" sends
    # the reader looking in the wrong client.
    assert "claude-" in str(caught.value)


def test_every_client_the_cli_can_build_prices_itself():
    """THE PREMISE MOVED ON 2026-10-01, and this test is what moved with it.

    It used to pin `not hasattr(LLMClient, "dollars")`, with the note that the day the
    Anthropic client gained metering the guard above would guard no shipped client and
    had to be revisited. That day came: `LLMClient` prices itself from an audited table.
    The guard stays for a client written later; what this pins is that no client
    `cli.build_client` can construct today would trip it — so a total missing a vendor
    cannot come from the shipped entry point.
    """
    from diffox.llm.client import LLMClient
    from diffox.llm.exec_client import ExecClient
    from diffox.llm.gemini import GeminiClient
    from diffox.llm.openrouter import OpenRouterClient

    # The judgment seat's `TypeSafeClient` was the fifth until it was deleted with the seat on 2026-11-23.
    for cls in (LLMClient, GeminiClient, OpenRouterClient, ExecClient):
        assert callable(getattr(cls, "dollars", None)), f"{cls.__name__} cannot price itself"


def test_a_fully_metered_router_still_sums():
    """The guard must not have turned a working total into an error."""
    from diffox.llm.router import RoutingClient

    class Priced:
        def __init__(self, amount):
            self.amount = amount

        def dollars(self):
            return self.amount

    gateway = Priced(0.276)
    router = RoutingClient(Config(), {"deepseek/": gateway, "x-ai/": gateway,
                                      "claude-": Priced(0.048)})

    assert router.dollars() == pytest.approx(0.324)


# ---- a metered route that cannot price ITSELF must not crash or under-bill ----
#
# Distinct from the unmetered case above: `hasattr(client, "dollars")` is still True
# here — `GeminiClient.dollars()` returns `None` since 2026-08-16 when a context-cache
# entry never reported a token count, rather than raising. `sum(...)` over a list
# containing `None` raises a bare TypeError, and the CATCH for that would either have
# been a second, undocumented failure mode or — the actual risk — a bug that turns the
# None into a silent 0.0 on the way out, which is exactly the under-billing this whole
# mechanism exists to prevent.


class _MaybePriced:
    """A metered client whose `dollars()` can itself return `None` — the shape
    `GeminiClient.dollars()` takes on an unpriced cache entry, as opposed to
    `_Unmetered` above, which has no `dollars()` attribute at all."""

    def __init__(self, amount):
        self._amount = amount

    def dollars(self):
        return self._amount


def test_an_unpriceable_route_makes_the_total_none_not_a_crash_or_a_zero():
    router = RoutingClient(Config(), {"gemini-": _MaybePriced(None),
                                      "claude-": _MaybePriced(0.048)})

    assert router.dollars() is None


def test_a_priceable_router_is_unaffected_by_the_none_check():
    """The guard above must not have turned a working total into `None`."""
    router = RoutingClient(Config(), {"gemini-": _MaybePriced(0.10),
                                      "claude-": _MaybePriced(0.048)})

    assert router.dollars() == pytest.approx(0.148)


# ---- the fallback client is a route, and routes get priced ----

class _Metered:
    def __init__(self, amount): self._amount = amount
    def dollars(self): return self._amount


class _Unmetered:
    """No `dollars()` — the shape of the Anthropic client the PRODUCT builds."""


def test_the_fallback_client_is_included_in_the_total():
    """`default=` receives real calls, so its spend is real spend.

    `_client_for` dispatches to the default whenever no prefix matches and records the
    route as `"*"`. Pricing only `_clients` dropped that spend while returning a number
    that looked complete — the exact failure this method raises to prevent.
    """
    router = RoutingClient(Config(), {"gemini-": _Metered(0.10)},
                           default=_Metered(0.25))
    assert router.dollars() == pytest.approx(0.35)


def test_an_unmetered_fallback_raises_instead_of_billing_zero():
    """Silently contributing zero is the defect; naming the seat is the fix."""
    router = RoutingClient(Config(), {"gemini-": _Metered(0.10)},
                           default=_Unmetered())
    with pytest.raises(NotImplementedError, match=r"\*"):
        router.dollars()


def test_a_fallback_that_is_also_a_prefixed_client_bills_once():
    """Identity dedup covers the default too, or the gateway double-bill returns."""
    shared = _Metered(0.10)
    router = RoutingClient(Config(), {"gemini-": shared, "x-ai/": shared},
                           default=shared)
    assert router.dollars() == pytest.approx(0.10)


# ---- usage_rows: reporting a run's cost without dollars()' refusal ----

class _Rows:
    def __init__(self, rows, amount=0.0):
        self.usage = list(rows)
        self._amount = amount
    def dollars(self):
        return self._amount


def test_usage_rows_merges_distinct_clients_and_bills_a_shared_one_once():
    """Same identity dedup as `dollars()`, and for the same measured reason.

    One client answers for several prefixes — OpenRouter is a gateway, so `deepseek/`
    and `x-ai/` are one object — and iterating routes counted it once per route. That
    inflated a published bill by exactly the gateway's share.
    """
    shared = _Rows([{"stage": "lens", "cost": 0.01}])
    other = _Rows([{"stage": "k1", "cost": 0.02}])
    router = RoutingClient(Config(), {"deepseek/": shared, "x-ai/": shared,
                                      "gemini-": other})

    rows = router.usage_rows()

    assert len(rows) == 2, "a shared client contributed its rows once per prefix"
    assert sorted(r["stage"] for r in rows) == ["k1", "lens"]


def test_usage_rows_includes_the_fallback_client():
    """`_default` receives calls, so its rows are part of the run."""
    router = RoutingClient(Config(), {"gemini-": _Rows([{"stage": "lens"}])},
                           default=_Rows([{"stage": "judge"}]))

    assert sorted(r["stage"] for r in router.usage_rows()) == ["judge", "lens"]


def test_usage_rows_does_not_raise_on_a_client_that_cannot_meter():
    """The deliberate asymmetry with `dollars()`.

    `dollars()` refuses when a vendor cannot price itself, because a total missing a
    vendor looks exactly like a correct one. A per-call listing has no such failure
    mode — a client with no `usage` contributes nothing and the caller can see which
    stages are present — so this returns what it has and lets the caller judge coverage.
    """
    router = RoutingClient(Config(), {"gemini-": _Rows([{"stage": "lens"}]),
                                      "claude-": _Unmetered()})

    assert [r["stage"] for r in router.usage_rows()] == ["lens"]
    with pytest.raises(NotImplementedError):
        router.dollars()
