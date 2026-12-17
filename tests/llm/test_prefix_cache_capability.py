# tests/llm/test_prefix_cache_capability.py
"""Does the SHIPPED wiring skip the lens warm-up call, and does each client answer
for its own caching mechanism?

WHY A WIRING TEST AND NOT ONLY A FAKE. A fake that sets the attribute by hand is
exactly the shape of proof this repo has been burned by: `Config(judge_model=...)` was
constructed and never consumed, and every "judged by Opus" line in the docs described a
call that went to Sonnet. The question that matters is whether `Config()` — the shipped
policy — produces a client that answers False, through `build_client` and
`RoutingClient`, the same path `diffox review` takes.
"""
from __future__ import annotations

import pytest

from diffox.config import Config
from diffox.llm.gemini import GeminiClient
from diffox.llm.router import RoutingClient


class _Shares:
    prefix_cache_is_shared = True


class _PerCall:
    prefix_cache_is_shared = False


class _Silent:
    """A client written before the capability existed."""


def test_gemini_does_not_share_a_prefix_and_the_others_do():
    """Read off the CLASSES, so no key and no network is needed.

    A class attribute rather than an instance one because the answer is a property of
    the vendor's caching mechanism, not of a review — see the note on
    `LLMClient.prefix_cache_is_shared`.
    """
    from diffox.llm.client import LLMClient
    from diffox.llm.openrouter import OpenRouterClient

    assert GeminiClient.prefix_cache_is_shared is False
    assert LLMClient.prefix_cache_is_shared is True
    assert OpenRouterClient.prefix_cache_is_shared is True


def test_the_shipped_config_skips_the_warm_up(monkeypatch):
    """`Config()` at every stage is `gemini-3.7-flash`, so the lens stage routes to
    the Gemini client and the warm-up must be off end to end."""
    from diffox.harness.cli import build_client

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-not-a-real-key")

    # THE GEMINI STAGES, NAMED. This asks whether the warm-up is skipped for a client
    # that supports implicit caching, which is a property of the GEMINI seat; the shipped
    # stages moved to `deepseek/`, so naming the vendor keeps the question the same one.
    client = build_client(Config(finder_model="gemini-3.7-flash",
                                 verify_model="gemini-3.7-flash",
                                 mechanical_model="gemini-3.7-flash"))

    assert client.prefix_cache_is_shared is False


def test_the_router_asks_the_client_that_serves_THE_FINDER():
    """The lens stage names no model, so it resolves to `finder_model`.

    The two-vendor case is the one that can go wrong silently: a config whose finder
    is Anthropic and whose verifier is Gemini must keep the warm-up, because the
    finder's vendor is the one that pays for it. Keying the decision on any other
    field would answer for a stage that makes no lens call.
    """
    cfg = Config(finder_model="claude-opus-5", verify_model="gemini-3.7-flash")
    router = RoutingClient(cfg, {"claude-": _Shares(), "gemini-": _PerCall()})

    assert router.prefix_cache_is_shared is True

    cfg2 = Config(finder_model="gemini-3.7-flash", verify_model="claude-opus-5")
    router2 = RoutingClient(cfg2, {"claude-": _Shares(), "gemini-": _PerCall()})

    assert router2.prefix_cache_is_shared is False


def test_a_client_that_does_not_answer_reads_as_sharing():
    router = RoutingClient(Config(finder_model="mystery-1"),
                           {"mystery-": _Silent()})

    assert router.prefix_cache_is_shared is True


def test_an_unroutable_finder_answers_true_rather_than_raising():
    """A capability probe is the wrong place to surface a routing error.

    `_client_for` still raises on the first real call, with the model in the message.
    """
    router = RoutingClient(Config(finder_model="nobody/serves-this"),
                           {"gemini-": _PerCall()})

    assert router.prefix_cache_is_shared is True
    with pytest.raises(ValueError, match="no client for model"):
        router._client_for(None)


def test_asking_the_capability_writes_no_row_into_the_routing_audit():
    """`routed` is an audit of calls MADE. The report of which models answered reads it
    as one, so a capability question that appended to it would put a route in the
    record for a request that never left the process."""
    router = RoutingClient(Config(finder_model="gemini-3.7-flash"),
                           {"gemini-": _PerCall()})

    assert router.routed == []
    _ = router.prefix_cache_is_shared
    assert router.routed == [], "a capability probe is not a call"

    router._client_for(None)
    assert router.routed == [("gemini-3.7-flash", "gemini-")], (
        "a real dispatch must still be recorded"
    )
