# tests/service/test_the_reader_stages_have_a_deadline.py
"""A reader stage that never answers must not hold the comment, or the worker.

🔴 THE TITLER HAD NO CLOCK ON EITHER SIDE. `_settled` called `.result()` with NO timeout
at `handler.py:1007` and again at `:1866`, both in front of `post`, and `titles_for` was
one bare synchronous call — the only one of the three reader stages without a batch
deadline (`translate/publish.DEADLINE_S` 90 s, `fix/publish.DEADLINE_S` 45 s).
`MECHANICAL_TIMEOUT_MS` is not the missing bound: httpx measures the gap BETWEEN received
bytes, so it never fires on a long streamed answer, and the run records hold `ok` calls of 2994,
2774 and 2201 s made under a client whose read timeout was 600 s.

AND THE POOL WAS THE HALF A TIMEOUT COULD NOT FIX. `ThreadPoolExecutor` registers an
`atexit` hook that JOINS its workers; `shutdown(wait=False)` does not lift it. Measured:
`.result(timeout=0.5)` gave up at 0.51 s and the interpreter exited at 4.00 s. On the box
that is a deploy sitting in `TimeoutStopSec`, then a SIGKILL, then a re-claimed delivery —
a review bought a second time. `tests/test_fanout.py` pins the daemon-thread half;
this file pins what a customer sees.
"""
from __future__ import annotations

import threading
import time

import pytest

from diffox.service import handler
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _PLACEABLE, _Settings, _USAGE, _review

# The fixture lives in `test_handler.py`, and pytest finds fixtures by module namespace.
seeded = _handler_tests.seeded


@pytest.fixture()
def _released():
    """An event no test sets until it is finished, released here so a leaked worker
    thread cannot outlive the test that made it."""
    gate = threading.Event()
    yield gate
    gate.set()


def test_a_titler_that_never_answers_still_posts_the_review(seeded, tmp_path,
                                                            monkeypatch, capsys,
                                                            _released):
    """The customer's comment arrives, without titles, and the journal says why."""
    seen: dict = {}

    def _blocks(*_a, **_k):
        _released.wait(30.0)
        return {"abcdef": "a title nobody will ever read"}

    def _post(*_a, **kw):
        seen["titles"] = kw.get("titles")
        return 4242

    monkeypatch.setattr(handler, "_titles", _blocks)
    monkeypatch.setattr(handler, "READER_STAGE_DEADLINE_S", 0.5)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    began = time.monotonic()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], settings=_Settings())
    elapsed = time.monotonic() - began

    assert elapsed < 20.0, (
        "the post waited for a title call that was never going to answer; the reader, "
        "the delivery slot and a deploy's TimeoutStopSec all wait with it")
    assert seen["titles"] == {}, (
        "a stage that never answered owes the comment nothing; `post_review` and "
        "`summary.render` both accept an empty title map")
    assert "titler" in capsys.readouterr().err, (
        "an expiry that leaves no journal line is a record that cannot tell 'the model "
        "refused every title' from 'the stage never came back'")


def test_a_translator_that_never_answers_still_posts_the_review(seeded, tmp_path,
                                                                monkeypatch, _released):
    """The titler's twin, and the reason the give-up lives on the handle rather than in
    one stage: both reader stages are started here and settled here."""
    seen: dict = {}

    def _blocks(*_a, **_k):
        _released.wait(30.0)
        return {"lang": "tr", "translations": {"abcdef": "çeviri"},
                "translation_attempted": ["abcdef"], "dollars": 0.004, "calls": 1}

    def _post(*_a, **kw):
        seen["diagram"] = kw.get("diagram")
        return 4242

    monkeypatch.setattr(handler, "_translations", _blocks)
    monkeypatch.setattr(handler, "READER_STAGE_DEADLINE_S", 0.5)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})

    began = time.monotonic()
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_post,
            diagnostics=[_PLACEABLE], settings=_Settings(default_lang="tr"))

    assert time.monotonic() - began < 20.0
    assert seen["diagram"] is None, (
        "an abandoned translation is no translation; `render` reads the absence")


def test_the_backstop_is_LONGER_than_every_stage_it_backs(seeded=None):
    """🔴 DERIVED, NOT TYPED TWICE. This clock is a backstop for a stage whose OWN
    deadline did not fire, so a value at or below one of those would cut a translation
    that `translate_fields` is entitled to spend 90 s on — turning a safety net into a
    second, shorter policy nobody declared. Read from the reader stages' own constants,
    because a number pinned here would go stale the day one of them moves."""
    from diffox.comment import change_line
    from diffox.comment import titles as titles_mod
    from diffox.fix import publish as fix_publish
    from diffox.translate import publish as translate_publish

    for name, own in (("translation", translate_publish.DEADLINE_S),
                      ("suggestions", fix_publish.DEADLINE_S),
                      ("titles", titles_mod.DEADLINE_S),
                      ("change line", change_line.DEADLINE_S)):
        assert handler.READER_STAGE_DEADLINE_S > own, (
            f"the handler would give up on {name} before its own deadline fired")
