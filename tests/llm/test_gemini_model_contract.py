# tests/llm/test_gemini_model_contract.py
"""Which model a `GeminiClient` ends up speaking to, and what it refuses.

WHY THIS FILE EXISTS. `GeminiClient.__init__` carries a long argument about refusing to
guess a model — "defaulting would send a model the configuration does not name" — and
nothing asserted any of it. The prose was the only enforcement, and prose is what this
repository has repeatedly watched rot (see `calibrate/rank.py`'s note on why status is
no longer recorded in a comment).

`self.model` is not merely a fallback for unnamed calls. `_cache_for` creates the
context cache with `caches.create(model=self.model)` and Gemini binds cached content to
ONE model, so a wrong value here does not simply route a call somewhere odd: it either
fails at the API or silently stops caching, and the cache serves 94.6% of input tokens
on the shipped arm. Construction is the last place the mistake is still legible.
"""
from __future__ import annotations

import pytest

from diffox.config import Config
from diffox.llm.gemini import GeminiClient, gemini_model_in

_KEY = "unit-test-key"   # no network is touched; construction only


def test_the_model_is_derived_from_the_config_when_none_is_passed():
    """A Gemini seat, named — the shipped stages are `deepseek/` now, so the id is unambiguous."""
    # A CONFIG THAT NAMES THIS CLIENT'S VENDOR — the derivation under test is
    # "the model comes from the config", and a config with no gemini seat tests
    # the refusal instead, which is a different contract with its own test.
    client = GeminiClient(Config(finder_model="gemini-3.7-flash"), api_key=_KEY)

    assert client.model == "gemini-3.7-flash"
    assert client.model.startswith("gemini-")


def test_a_config_naming_no_gemini_model_refuses_to_guess():
    """The behaviour the docstring claims, finally asserted.

    A literal fallback used to live here — `"gemini-3.6-flash"`, an id that stopped
    shipping on 2026-08-13. It was replaced by this raise, and the raise had no test.
    """
    config = Config(finder_model="claude-sonnet-5", mechanical_model="claude-sonnet-5",
                    verify_model="claude-sonnet-5")

    with pytest.raises(ValueError, match="needs a model"):
        GeminiClient(config, api_key=_KEY)


def test_an_explicit_gemini_model_wins_over_the_config():
    """Naming a seat is legitimate — replaying an older arm needs exactly this."""
    client = GeminiClient(Config(), model="gemini-3.6-flash", api_key=_KEY)

    assert client.model == "gemini-3.6-flash"


@pytest.mark.parametrize("foreign", [
    "claude-sonnet-5",
    "openai/gpt-5.6-luna",
    "deepseek/deepseek-v4",
    "google/gemini-3.7-flash",   # the OpenRouter spelling: a DIFFERENT road, same model
])
def test_an_explicit_foreign_model_is_refused(foreign):
    """The hole the derivation branch left open.

    `model is None` was checked and validated; an id passed in was taken on trust. So
    `GeminiClient(cfg, model=cfg.mechanical_model)` — the shape three research tools
    use — built a Gemini client around whatever that field held, safe only by
    coincidence of the current default. `google/gemini-3.7-flash` is in this list on
    purpose: it names the right MODEL by the wrong ROAD, and `floor_rescue_replay.py`
    records a replay that reached Google through OpenRouter and measured another
    gateway's pricing and thinking budget.
    """
    with pytest.raises(ValueError, match="not a `gemini-` id"):
        GeminiClient(Config(), model=foreign, api_key=_KEY)


def test_the_refusal_names_the_router_as_the_alternative():
    """A refusal that does not say what to do instead gets worked around."""
    with pytest.raises(ValueError, match="RoutingClient"):
        GeminiClient(Config(), model="claude-sonnet-5", api_key=_KEY)


# ---- the shared picker: one rule, four call sites ----

def test_the_picker_returns_the_first_gemini_id_in_the_caller_s_order():
    """Order is the caller's, because `self.model` binds the context cache.

    A caller must put the model its OWN calls use first; a judge or dedup id is the
    fallback. If this returned "whatever gemini id exists" the cache would be built on
    an incidental model.
    """
    assert gemini_model_in("claude-sonnet-5", "gemini-3.7-flash",
                           "gemini-3.6-flash") == "gemini-3.7-flash"
    assert gemini_model_in("gemini-3.6-flash",
                           "gemini-3.7-flash") == "gemini-3.6-flash"


def test_the_picker_ignores_empty_and_missing_candidates():
    """Call sites pass optional fields straight in — `dedup_model` is None by default."""
    assert gemini_model_in(None, "", "gemini-3.7-flash") == "gemini-3.7-flash"
    assert gemini_model_in(None, "", "claude-sonnet-5") is None
    assert gemini_model_in() is None


def test_the_picker_rejects_the_gateway_spelling():
    """`google/gemini-3.7-flash` is the same model by another road, not this client's."""
    assert gemini_model_in("google/gemini-3.7-flash") is None


def test_the_cli_seat_and_its_gate_search_the_same_set(monkeypatch):
    """The live instance of the drift, pinned at the call site rather than in the helper.

    `build_client` opens the seat from a set that INCLUDES the judge ids. Before the two
    were unified, the picker looked at three stage fields only, so this config opened a
    seat it could not name and raised at startup.
    """
    from diffox.harness import cli

    monkeypatch.setenv("GOOGLE_API_KEY", "dummy")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    config = Config(finder_model="claude-sonnet-5", mechanical_model="claude-sonnet-5",
                    verify_model="claude-sonnet-5",
                    judge_models=["gemini-3.7-flash"])

    seat = cli.build_client(config)._clients["gemini-"]

    assert seat.model == "gemini-3.7-flash"


def test_the_off_switch_for_thinking_is_exactly_zero():
    """ZERO IS THE ONLY `thinking_budget` THAT BINDS, so the mapping is pinned.

    `_THINKING`'s own comment records the probes: 512 produced 767 thinking tokens, 32768
    produced 2,116 — not binding and not monotonic. Probed again 2026-08-20 across six
    draws, `thinking_budget=0` returned thoughts=0 every time. So `none` means 0 or it means
    nothing: set to any other number it becomes "natural thinking" and the saving it exists
    for disappears without any test noticing — measured $0.00199 → $0.00054 on a
    digest-sized prompt, which is 73% of that call's bill.

    THE HEADLINE USED TO SAY "the only value that binds ON THIS MODEL", which was falsified
    on 2026-08-21: `thinking_level` binds on 3.7-flash and is monotonic across the three
    rungs this model accepts — the SDK offers a fourth, `MINIMAL`, and the model refuses
    it. The claim this test actually supports is narrower and still true — zero is the
    only binding value of the field `_THINKING` writes — and the wider one had quietly
    become a reason not to look for the dial that does work. A docstring is prose about
    status, so it rots the way `CLAUDE.md` says prose about status rots; this one names
    its field now, and a field cannot be read as a model.

    Pinned as a VALUE rather than as a behaviour because the behaviour needs a live call,
    and this is the constant that live call reads.
    """
    from diffox.llm.gemini import _THINKING

    assert _THINKING["none"] == 0
    assert all(v > 0 for k, v in _THINKING.items() if k != "none"), _THINKING
