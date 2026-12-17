"""The two stages a reader waits behind run on THEIR OWN seat, and the seat is named
once.

`_mechanical_client` used to fall back to `Config().mechanical_model` — the engine's seat,
which also serves K1 grounding, reanchor and dedup, so it is chosen for the measured
review and not for a 45 s deadline with `retries=0`. Measured on the box, 2026-09-02, with
both stages on `z-ai/glm-5.3-flash`: of the hosted reviews read, 4.8% lost every button to a
429, 14.3% lost one to the deadline, 4.8% one to a `TypeError`. `Settings.reader_model` is the seat
now, and these tests walk it from the environment to both clients, because a parameter
nobody supplies is documentation (`test_the_gateway_seat_is_reachable`).
"""
from __future__ import annotations

import threading
import time

import pytest

from diffox.service.bill import Bill

from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _PAYLOAD, _PLACEABLE, _Settings, _USAGE, _review
from tests.service.test_the_button_is_wired import _capture

seeded = _handler_tests.seeded


def test_the_synthesiser_asks_for_the_READER_seat(tmp_path, monkeypatch):
    from diffox.fix import publish as fix_publish
    from diffox.service import handler
    from diffox.service.settings import Settings

    asked: dict = {}

    def _client(*, anthropic_api_key=None, anthropic_backup_key=None, model):
        asked["model"] = model
        return object(), model

    monkeypatch.setattr(handler, "_mechanical_client", _client)
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(by_id={}))
    on = Settings(database_url="x", webhook_secret="y", app_id="1",
                  reader_model="vendor/the-reader-seat")
    handler._suggester(_capture(tmp_path), bill=Bill(), settings=on)({"abc123"})
    assert asked["model"] == "vendor/the-reader-seat"


def test_the_translator_asks_for_the_READER_seat(monkeypatch):
    from diffox.service import handler

    asked: dict = {}

    def _client(*, anthropic_api_key=None, anthropic_backup_key=None, model):
        asked["model"] = model
        return object(), model

    monkeypatch.setattr(handler, "_mechanical_client", _client)
    # PUBLISHED, or the review has nothing in front of its reader and never asks for a
    # client at all — which is `_translations`' answer to a capture with nothing published.
    monkeypatch.setattr(handler, "_capture_rows",
                        lambda p: ([{"x": 1, "published": True}], None))
    monkeypatch.setattr(handler, "translations_for", lambda *a, **k: None)
    handler._translations("capture.jsonl", "tr", bill=Bill(),
                         model="vendor/the-reader-seat")
    assert asked["model"] == "vendor/the-reader-seat"


def test_the_review_hands_the_translator_the_seat_from_SETTINGS(seeded, tmp_path,
                                                                 monkeypatch):
    """The link the two tests above walk past: `_review_in` is where `Settings` becomes
    an argument, and dropping `model=settings.reader_model` there would leave both of
    them green."""
    from diffox.service import handler

    seen: dict = {}

    def _translations(*_a, **kw):
        seen.update(kw)
        return None

    monkeypatch.setattr(handler, "_translations", _translations)
    monkeypatch.setattr(handler, "_suggester", lambda *a, **k: None)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE], payload=_PAYLOAD,
            settings=_Settings(default_lang="tr", reader_model="vendor/the-reader-seat"))
    assert seen["model"] == "vendor/the-reader-seat"


def test_the_client_refuses_to_GUESS_a_seat():
    """No default: a caller that names no seat is a caller the startup gate cannot
    vouch for, because the gate demanded keys for the seats it could see."""
    from diffox.service.handler import _mechanical_client

    with pytest.raises(TypeError):
        _mechanical_client(anthropic_api_key="a")  # type: ignore[call-arg]


def test_a_translator_that_dies_after_the_review_left_reaches_the_journal(
        seeded, tmp_path, monkeypatch, capsys):
    """🔴 The handler lets a placement failure out without joining the translator —
    deliberately — and so leaves the translator's handle with no reader: whatever it then
    dies of would be stored and never seen. The wait is not the fix (an earlier change
    removed it); a journal line written ON THE STAGE'S OWN THREAD is. The translator here
    is held until the review has already raised, then dies, and the line must still
    appear."""
    from diffox.service import handler

    release = threading.Event()

    def _translations(*_a, **_k):
        release.wait(timeout=8.0)
        raise FileNotFoundError("capture.jsonl vanished under the translator")

    def _boom(*_a, **_k):
        raise RuntimeError("placement failed for the test")

    monkeypatch.setattr(handler, "_translations", _translations)
    monkeypatch.setattr(handler, "_inline_comments", _boom)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
    try:
        with pytest.raises(RuntimeError, match="placement failed"):
            _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                    posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE],
                    payload=_PAYLOAD, settings=_Settings(default_lang="tr"))
    finally:
        release.set()

    err = ""
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and "translator died" not in err:
        err += capsys.readouterr().err
        time.sleep(0.05)
    assert "translator died" in err, err
    assert "FileNotFoundError" in err and "vanished" in err, err


def test_the_reader_seat_runs_at_its_own_effort_and_not_the_engines():
    """The reader stages pass no effort of their own, so their client's config answers for
    them — and `_mechanical_client` used to build it from `Config()`, which made every
    reader call run at the ENGINE's effort. On 2026-09-27 the engine moved to `high` with
    the folded finder; the reader's deadline table was measured at `low`. So the dial the
    reader runs at is its own, on every seat the code ships — the box's and each arm's."""
    from diffox.arms import READER_SEATS
    from diffox.config import Config
    from diffox.service import handler
    from diffox.service.settings import Settings

    # The case that bites: the two dials differ in the shipped config, so a builder that
    # read the engine's would fail below rather than agree by coincidence.
    assert Config().effort != handler.READER_EFFORT == "low"
    for seat in sorted({Settings.reader_model, *READER_SEATS.values()}):
        client, _ = handler._mechanical_client(anthropic_api_key="a", model=seat)
        assert client.config.effort == handler.READER_EFFORT, (seat, client.config.effort)
        # Only the dial and the seat moved: the rest of the config is the engine's.
        assert client.config.finder_model == seat
        assert client.config.verify_model == Config().verify_model, seat


def test_a_claude_reader_seat_is_anthropics_api_direct_with_its_own_bounds():
    """THE WHOLE CLIENT IS ANTHROPIC'S: no call goes through OpenRouter any more, and its path is deleted. It was
    the vendor's API first and ONE call through the gateway after a raised one (`reader_seat.DirectThenGateway`, gone
    with the fallback); what is built now is the direct half alone, with that half's bounds."""
    import anthropic

    from diffox.llm.client import LLMClient
    from diffox.service import handler

    client, model = handler._mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    assert type(client) is LLMClient and model == "claude-sonnet-5-5"
    assert isinstance(client._client, anthropic.Anthropic)
    # THE KEY IT WAS HANDED, NO RETRY, AND THE READER'S READ GAP: a retry here is a reader waiting twice. A key is
    # never compared INSIDE the assert: on a failure pytest prints both sides, and the other side would be the
    # credential the client found on the host instead.
    handed = client._client.api_key == "a"
    assert handed, "the client holds a key other than the one handed to the factory"
    assert client._client.max_retries == 0
    assert client._client.timeout == handler.MECHANICAL_TIMEOUT_MS / 1000.0
    assert client.config.effort == handler.READER_EFFORT


def test_a_call_that_names_no_model_asks_the_vendor_for_the_seat(monkeypatch):
    """🔴 THE DIRECT HALF ANSWERED AN UNNAMED MODEL FROM THE ENGINE'S CONFIG. `LLMClient` asks
    `config.finder_model` when a call names none, and the reader's config is `Config()` at the reader's effort —
    so Anthropic's own API was asked for the engine's default seat, a gateway id it does not serve, and the
    gateway answered every such call after a failed one. No caller names none today; the seat is the one model
    this client is built for."""
    from diffox.service import handler

    client, model = handler._mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    asked = []

    def _create(kwargs):
        asked.append(kwargs["model"])
        raise RuntimeError("stop: the request is what this test reads")

    monkeypatch.setattr(client, "_create", _create)
    with pytest.raises(RuntimeError, match="stop: the request"):
        client.complete_structured(system="s", user="u", schema={"type": "object"})
    assert asked == [model] == ["claude-sonnet-5-5"]


def test_a_reader_seat_nobody_serves_is_refused_by_the_factory():
    from diffox.service import handler

    with pytest.raises(ValueError, match="reader seat"):
        handler._mechanical_client(anthropic_api_key="a", model="claude-no-such-model")


def test_a_claude_reader_seat_without_a_key_is_refused_and_never_reaches_the_hosts_own(monkeypatch):
    """The SDK builds `Anthropic(api_key=None)` without complaint and then reaches for the host's own credentials
    — the environment, a profile chain — or fails every call. The factory refuses first, whatever the environment
    holds."""
    from diffox.llm.envfile import MissingKeyError
    from diffox.service import handler

    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key-the-caller-did-not-pass")
    with pytest.raises(MissingKeyError, match="ANTHROPIC_API_KEY"):
        handler._mechanical_client(model="claude-sonnet-5-5")


def test_a_failed_reader_call_is_the_stages_answer_and_no_other_company_is_asked(monkeypatch):
    """🔴 THE FALLBACK IS GONE, WHATEVER THE ENVIRONMENT SAYS. Until 2026-10-23 a raised direct call was followed by ONE
    call to the same model through the gateway, and the box's workers hold the gateway's key — so it is in the
    environment here, beside `DIFFOX_PROVIDER`, the research dial that once could move a gateway client's pin. The
    direct call fails, its error is what the stage gets, and the gateway client is never asked: the privacy page names
    Anthropic alone."""
    from diffox import naming
    from diffox.llm import openrouter
    from diffox.service import handler

    monkeypatch.setenv("OPENROUTER_API_KEY", "a-gateway-key-the-box-holds")
    monkeypatch.setenv(naming.name("PROVIDER"), "Google")
    gateway_asked = []
    monkeypatch.setattr(openrouter.OpenRouterClient, "complete_structured",
                        lambda self, **kwargs: gateway_asked.append(kwargs) or {"answered": "by the gateway"})

    class _AnthropicTimingOut:
        """Anthropic's SDK, failing at the request: the direct call raises from inside `LLMClient`, whatever the
        factory wraps it in — so a fallback put back around it is asked, and not stepped over by the fake."""

        def __init__(self, **kwargs):
            self.api_key, self.messages = kwargs.get("api_key"), self

        def stream(self, **kwargs):
            raise TimeoutError("the direct call timed out")

    monkeypatch.setattr("anthropic.Anthropic", _AnthropicTimingOut)
    client, model = handler._mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    with pytest.raises(TimeoutError, match="the direct call timed out"):
        client.complete_structured(system="s", user="u", schema={"type": "object"}, model=model)
    assert gateway_asked == []


_DIAG = {"message": "a claim about the roster\n\n<!-- diffox:f=abc123def456 -->", "severity": "ERROR",
         "location": {"path": "src/a.py", "range": {"start": {"line": 10}, "end": {"line": 11}}},
         "code": {"value": "Logic & Correctness"}}


#: Both keys a review holds (`llm/envfile.ANTHROPIC_KEYS`): the backup travels every road the first one does.
_KEYS = {"anthropic_api_key": "sk-ant-ours", "anthropic_backup_key": "sk-ant-our-backup"}


def _recording(seen):
    def _client(*, model, anthropic_api_key=None, anthropic_backup_key=None):
        seen["anthropic_api_key"] = anthropic_api_key
        seen["anthropic_backup_key"] = anthropic_backup_key
        return object(), model
    return _client


def test_the_titler_hands_the_anthropic_key_to_its_client(monkeypatch):
    from types import SimpleNamespace

    from diffox.service import handler

    seen: dict = {}
    monkeypatch.setattr(handler, "_mechanical_client", _recording(seen))
    handler._titles([_DIAG], "tr", bill=Bill(), **_KEYS,
                    settings=SimpleNamespace(finding_titles=True, reader_model="claude-sonnet-5-5"))
    assert seen == _KEYS


def test_the_synthesiser_hands_the_anthropic_key_to_its_client(tmp_path, monkeypatch):
    from diffox.fix import publish as fix_publish
    from diffox.service import handler
    from diffox.service.settings import Settings

    seen: dict = {}
    monkeypatch.setattr(handler, "_mechanical_client", _recording(seen))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(by_id={}))
    on = Settings(database_url="x", webhook_secret="y", app_id="1", reader_model="claude-sonnet-5-5")
    handler._suggester(_capture(tmp_path), bill=Bill(), settings=on, **_KEYS)({"abc123"})
    assert seen == _KEYS


@pytest.mark.parametrize("published", [
    # NOTHING THE FINDER WROTE: the model path, `_model_translations` directly.
    [{"x": 1, "published": True}],
    # THE FINDER'S OWN TEXT, AND ONE ROW IT LEFT: the model path behind `_translate_what_the_finder_left`.
    None,
], ids=["model-path", "finders-text-and-a-row-it-left"])
def test_the_translator_hands_the_anthropic_key_to_its_client(monkeypatch, published):
    from diffox.service import handler

    seen: dict = {}
    monkeypatch.setattr(handler, "_mechanical_client", _recording(seen))
    monkeypatch.setattr(handler, "translations_for", lambda *a, **k: None)
    if published is not None:
        monkeypatch.setattr(handler, "_capture_rows", lambda p: (published, None))
    else:
        monkeypatch.setattr(handler, "_capture_rows", lambda p: ([], None))
        monkeypatch.setattr(handler.reader_language, "has_published", lambda rows: True)
        monkeypatch.setattr(handler.reader_language, "carries_reader_language", lambda rows: True)
        monkeypatch.setattr(handler.reader_language, "from_capture", lambda rows, lang: {
            "lang": lang, "funnel": {}, "missing_ids": ["k1"], "translations": {},
            "translation_attempted": ["k1"], "dollars": 0.0, "calls": 0})
    handler._translations("capture.jsonl", "tr", bill=Bill(), model="claude-sonnet-5-5", **_KEYS)
    assert seen == _KEYS


def test_the_change_line_hands_the_anthropic_key_to_its_client(monkeypatch):
    from types import SimpleNamespace

    from diffox.service import handler

    from diffox.comment import change_line

    seen: dict = {}
    monkeypatch.setattr(handler, "_mechanical_client", _recording(seen))
    monkeypatch.setattr(change_line, "reader_sentence",
                        lambda *a, **k: change_line.Sentence(attempted=False, why_not="not_asked"))
    handler._change_sentence("the change", "tr", bill=Bill(), seat="claude-sonnet-5-5",
                             settings=SimpleNamespace(reader_model="claude-sonnet-5-5"), **_KEYS)
    assert seen == _KEYS


@pytest.mark.usefixtures("operator_key")
def test_the_review_hands_the_anthropic_key_to_all_three_stages(seeded, tmp_path, monkeypatch):
    """The link the tests above walk past: `_review_in` holds the keys and handed them to the engine alone.
    The backup is handed beside the first key, or the first key's refusal would end the stage's call."""
    from diffox.service import handler

    seen: dict = {}

    def _stage(name, returns):
        def _run(*_a, **kwargs):
            seen[name] = {key: kwargs.get(key) for key in _KEYS}
            return returns
        return _run

    monkeypatch.setattr(handler, "_translations", _stage("translator", None))
    monkeypatch.setattr(handler, "_titles", _stage("titler", {}))
    monkeypatch.setattr(handler, "_suggester", _stage("synthesiser", None))
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: 4242, diagnostics=[_PLACEABLE], payload=_PAYLOAD, **_KEYS,
            settings=_Settings(default_lang="tr", reader_model="claude-sonnet-5-5"))
    assert seen == {"translator": _KEYS, "titler": _KEYS, "synthesiser": _KEYS}
