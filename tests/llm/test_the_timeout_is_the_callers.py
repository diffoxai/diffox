# tests/llm/test_the_timeout_is_the_callers.py
"""How long ONE call may take, and who decides.

🔴 THE FAILURE THAT BOUGHT THIS. `GeminiClient` has carried a hard-coded 600 000 ms HTTP
timeout since it was written, and its own comment says why: `effort=high` with adaptive
thinking legitimately runs for minutes on a large diff, and a bound that cut real work
would turn slow lenses into silent recall loss.

That argument is about LENSES. It is wrong for the two stages a READER IS WAITING BEHIND —
translation and patch synthesis — which sit between a review finishing and its comment
being posted. Both bound their BATCH with a deadline that only stops STARTING calls, on
the deliberate reasoning that cutting a call in flight spends the money and throws the
answer away. Composed with a 600 s per-call ceiling, the real bound was
`deadline + 600 s`: a call started at 89.9 s could run to 689.9 s.

Measured in production on 2026-08-29, the first hosted review after patch synthesis
shipped: reviews had taken 29–54 s across the previous six, and that one had not posted
after 27 minutes. The 600 s was reachable from the moment translation shipped; the new
stage is what made it likely.
"""
from __future__ import annotations

import pytest

from diffox.llm.gemini import GeminiClient


class _Options:
    def __init__(self, timeout=None):
        self.timeout = timeout


def _built(monkeypatch, **kw):
    """The `HttpOptions` the client hands the SDK, without a key or a network."""
    seen = {}

    class _FakeGenai:
        class types:
            HttpOptions = _Options

        @staticmethod
        def Client(**client_kw):
            seen.update(client_kw)
            return object()

    # `from google import genai` resolves the ATTRIBUTE on the package, and the attribute
    # only exists once the submodule has been imported — so the real one is imported here
    # and then replaced. This keeps the seam out of the production module, which would
    # otherwise grow an indirection whose only caller is a test.
    import google.genai  # noqa: F401 - imported so the attribute exists to patch

    monkeypatch.setattr("google.genai", _FakeGenai)
    # A GEMINI SEAT, NAMED. `Config()` no longer carries one — the shipped stages are
    # `deepseek/` — and this file is about the GEMINI client, so the vendor it tests
    # is stated rather than inherited from a default that has moved.
    kw.setdefault("model", "gemini-3.7-flash")
    GeminiClient(api_key="k", **kw)
    return seen


def test_a_lens_client_keeps_the_long_ceiling(monkeypatch):
    # UNCHANGED, and this is the control. `effort=high` on a large diff legitimately runs
    # for minutes, and cutting that is silent recall loss.
    seen = _built(monkeypatch)
    assert seen["http_options"].timeout == 600_000


def test_a_caller_may_ask_for_a_shorter_one(monkeypatch):
    seen = _built(monkeypatch, timeout_ms=30_000)
    assert seen["http_options"].timeout == 30_000


def test_the_ceiling_is_not_a_floor(monkeypatch):
    # A caller asking for LONGER than the default gets it too: the parameter is the
    # caller's bound, not a cap the client negotiates.
    seen = _built(monkeypatch, timeout_ms=900_000)
    assert seen["http_options"].timeout == 900_000


@pytest.mark.parametrize("bad", [0, -1])
def test_a_timeout_that_bounds_nothing_is_refused(monkeypatch, bad):
    # `0` is the shape an absent config reaches a constructor as, and a zero timeout is
    # either "no bound" or "fail instantly" depending on the library — neither is
    # something a caller meant to ask for.
    with pytest.raises(ValueError):
        _built(monkeypatch, timeout_ms=bad)
