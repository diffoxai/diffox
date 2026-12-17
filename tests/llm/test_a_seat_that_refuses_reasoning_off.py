"""A seat that refuses `{"enabled": False}` is asked again with its default — not failed.

🔴 THREE HOURS OF SILENT ENGLISH. The translation stage shipped with reasoning off on a
seat that answers that with a 400 — "Reasoning is mandatory for this endpoint and
cannot be disabled." — and production showed it as one call per review at $0.0000: every
Turkish review arrived in English with `x.untranslated` under each finding. The dial was
right for the seat it was measured on and wrong for the seat that shipped, and nothing
between the two said so.
"""
from __future__ import annotations

from diffox.config import Config
from diffox.llm.openrouter import OpenRouterClient


def _client(monkeypatch, answers):
    client = OpenRouterClient(Config(), model="vendor/seat", api_key="k", retries=0, reasoning="off")
    sent: list[dict] = []

    def _call_and_read(body):
        sent.append(body)
        step = answers.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    monkeypatch.setattr(client, "_call_and_read", _call_and_read)
    return client, sent


def test_a_refused_reasoning_off_is_retried_with_the_vendors_default(monkeypatch):
    client, sent = _client(monkeypatch, [
        RuntimeError('400 from OpenRouter: {"error":{"message":"Reasoning is mandatory for this '
                     'endpoint and cannot be disabled.","code":400}}'),
        '{"claim": "iddia"}',
    ])
    out = client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/seat")
    assert out == {"claim": "iddia"}
    assert len(sent) == 2, "asked twice: once as told, once as the seat accepts"
    assert sent[0]["reasoning"] == {"enabled": False}, "the first ask honoured the dial"
    assert "enabled" not in sent[1]["reasoning"], "the second did not"
    assert "effort" in sent[1]["reasoning"], sent[1]["reasoning"]


def test_any_other_400_is_still_raised(monkeypatch):
    """The fallback is for ONE refusal, by its own words. A different 400 — a schema the
    provider rejects, a model it does not serve — is a request this client built wrong,
    and asking again would spend latency on the same answer."""
    import pytest  # noqa: PLC0415

    client, sent = _client(monkeypatch, [RuntimeError("400 from OpenRouter: invalid schema")])
    with pytest.raises(RuntimeError, match="invalid schema"):
        client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/seat")
    assert len(sent) == 1


def test_a_seat_with_reasoning_on_never_takes_the_fallback(monkeypatch):
    """With the dial not set, the message cannot be about it: raise, do not loop."""
    import pytest  # noqa: PLC0415

    client = OpenRouterClient(Config(), model="vendor/seat", api_key="k", retries=0, reasoning=None)
    calls = []

    def _call_and_read(body):
        calls.append(body)
        raise RuntimeError("400 from OpenRouter: Reasoning is mandatory for this endpoint")

    monkeypatch.setattr(client, "_call_and_read", _call_and_read)
    with pytest.raises(RuntimeError):
        client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/seat")
    assert len(calls) == 1


_REFUSAL = RuntimeError('400 from OpenRouter: {"error":{"message":"Reasoning is mandatory for '
                        'this endpoint and cannot be disabled.","code":400}}')


def test_a_seat_that_refused_once_is_not_asked_the_refused_way_again(monkeypatch):
    """The refusal is a property of the seat, not of the request. With one translation
    call per two findings, asking the refused way first on every call paid the refused
    round trip in latency once per call of the review."""
    client, sent = _client(monkeypatch, [_REFUSAL, '{"claim": "iddia"}', '{"claim": "ikinci"}'])
    client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/seat")
    client.complete_structured(system="s", user="u2", schema={"type": "object"}, model="vendor/seat")

    assert len(sent) == 3, "three requests for two answers: the refusal, then never again"
    assert sent[2]["reasoning"] == sent[1]["reasoning"] == {"effort": "low"}, \
        "the second call went straight to the way the seat accepts"


def test_the_memo_is_per_seat(monkeypatch):
    """Another model on the same client is still asked as told: the dial is honoured
    until THAT seat refuses it."""
    client, sent = _client(monkeypatch, [_REFUSAL, '{"a": 1}', '{"b": 2}'])
    client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/seat")
    client.complete_structured(system="s", user="u", schema={"type": "object"}, model="vendor/other")

    assert sent[2]["model"] == "vendor/other"
    assert sent[2]["reasoning"] == {"enabled": False}, "a seat that never refused is asked as told"


def test_the_fallback_is_the_least_the_vendor_sells_and_not_the_engines_dial(monkeypatch):
    """The caller said OFF. The nearest honest substitute is the minimum — not
    `Config.effort`, which is the engine's own dial and `high` in production."""
    client, sent = _client(monkeypatch, [_REFUSAL, '{"claim": "iddia"}'])
    client.complete_structured(system="s", user="u", schema={"type": "object"},
                               model="vendor/seat", effort="high")

    assert sent[1]["reasoning"] == {"effort": "low"}, sent[1]["reasoning"]
