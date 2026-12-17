# tests/service/test_the_translation_overlaps_the_suggestions.py
"""The translation is bought WHILE the suggestions are, not before them.

Both stages sit between the engine and `post`, both are reader-facing LLM batches
with their own deadlines (`translate.publish.DEADLINE_S`, `fix.publish.DEADLINE_S`
45s), and neither reads the other's output: the translator takes the capture rows, the
synthesiser takes the placed ids. They ran back to back — `_translations` first, then
`_inline_comments` which calls the synthesiser in the middle of placement — so a
Turkish installation paid the SUM of two waits every review, for two answers that do
not depend on each other.

THE ORDER IS ASSERTED, NOT THE CLOCK. A test that sleeps and measures is a test of the
machine it runs on; this one makes the translator WAIT for the synthesiser and asks
whether it was ever released. Serial code deadlocks that wait, and the timeout turns
the deadlock into a failure that names the order.
"""
import threading

import pytest

from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _PAYLOAD, _PLACEABLE, _Settings, _USAGE, _review

# The fixture lives in `test_handler.py`, and pytest finds fixtures by module
# namespace, so it is bound here under its own name.
seeded = _handler_tests.seeded


def test_the_translator_is_still_running_when_the_synthesiser_is_called(
        seeded, tmp_path, monkeypatch):
    from diffox.service import handler

    synthesiser_called = threading.Event()
    seen: dict = {}

    def _translations(*_a, **_k):
        # Released ONLY by the synthesiser. Under the serial order this returns before
        # the synthesiser exists, so the wait times out and `overlapped` is False.
        seen["overlapped"] = synthesiser_called.wait(timeout=5.0)
        return {"lang": "tr", "translations": {}, "translation_attempted": [],
                "dollars": 0.0, "calls": 0}

    def _suggester(*_a, **_k):
        def _suggest(wanted):
            synthesiser_called.set()
            return {}
        return _suggest

    def _post(*_a, **kw):
        seen["summary_gets"] = kw.get("diagram")
        return 4242

    monkeypatch.setattr(handler, "_translations", _translations)
    monkeypatch.setattr(handler, "_suggester", _suggester)
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD,
            settings=_Settings(default_lang="tr"))

    assert seen["overlapped"] is True, (
        "the translator finished before the synthesiser was asked: the two stages "
        "ran back to back")
    # THE SUMMARY STILL GETS THE SETTLED PAYLOAD, not a handle to one.
    assert seen["summary_gets"] == {"lang": "tr", "translations": {},
                                    "translation_attempted": [], "dollars": 0.0,
                                    "calls": 0}


def test_an_exception_during_placement_does_not_wait_for_the_translator(
        seeded, tmp_path, monkeypatch):
    """🔴 A DEFECT OF THE CHANGE THAT INTRODUCED THE OVERLAP. The
    translator ran inside `with ThreadPoolExecutor(...)`, whose `__exit__` is
    `shutdown(wait=True)`: any exception raised inside the block — a placement failure,
    the worker's shutdown signal — first JOINED the translator, up to its 60s batch
    deadline, before it could reach `review`'s `except`. The failure label, the
    placeholder edit and the clone's `rmtree` all waited behind a translation nobody was
    going to read. In the serial code the same exception surfaced at once. The stages are
    `fanout.detach` daemon threads now, which nothing joins on the way out — including the
    interpreter, which the executor's `atexit` hook did.

    The translator here blocks until the test releases it, so a join would hang this
    test for `timeout` seconds; the assertion is that the exception comes back first.
    """
    import time
    from diffox.service import handler

    release = threading.Event()

    def _translations(*_a, **_k):
        release.wait(timeout=8.0)
        return None

    def _boom(*_a, **_k):
        raise RuntimeError("placement failed for the test")

    monkeypatch.setattr(handler, "_translations", _translations)
    monkeypatch.setattr(handler, "_inline_comments", _boom)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    started = time.monotonic()
    try:
        with pytest.raises(RuntimeError, match="placement failed"):
            _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post_ok,
                    diagnostics=[_PLACEABLE], payload=_PAYLOAD,
                    settings=_Settings(default_lang="tr"))
        elapsed = time.monotonic() - started
    finally:
        release.set()
    assert elapsed < 3.0, f"the exception waited {elapsed:.1f}s for the translator"


def _post_ok(*_a, **_k):
    return 4242
