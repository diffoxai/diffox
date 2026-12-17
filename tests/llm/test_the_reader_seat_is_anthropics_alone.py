"""The reader seat answers on Anthropic alone: `route` names a priced `claude-` id and nothing else, because
no call goes through OpenRouter any more and its route is deleted too.

Until then a `claude-` seat needed a gateway id beside its price, for the ONE call to the same model through the
gateway that followed a failed direct one (`DirectThenGateway`, gone with it), and a gateway or a Gemini id was a seat of
its own. Each was a company the privacy page had to name; the page names Anthropic alone now
(`test_the_privacy_page_names_the_ai_providers.py`)."""
import pytest

from diffox.llm.reader_seat import ANTHROPIC, route


def test_every_priced_claude_id_is_anthropics():
    """Opus has no gateway id and is a seat now: what a `claude-` seat needed besides its price was the fallback's. The
    floor: the seats the code ships are among the ids asked, so an empty price table cannot pass this."""
    from diffox.arms import READER_SEATS
    from diffox.llm.client import PRICE_BY_MODEL
    from diffox.service.settings import Settings

    priced = [model for model in PRICE_BY_MODEL if model.startswith("claude-")]
    assert {Settings.reader_model, *READER_SEATS.values()} <= set(priced) and "claude-opus-5-5" in priced, priced
    for model in priced:
        assert route(model) == ANTHROPIC, model


def test_a_claude_id_nobody_prices_has_no_route(monkeypatch):
    """The price half of the rule: a call to an unpriced model is recorded with no cost and its stage billed as unpriced
    (`client.call_cost`), so the seat is refused instead. The same id, priced, is the positive control."""
    from diffox.llm import client

    assert route("claude-unpriced-0") is None
    monkeypatch.setitem(client.PRICE_BY_MODEL, "claude-unpriced-0", client.PRICE_BY_MODEL["claude-sonnet-5-5"])
    assert route("claude-unpriced-0") == ANTHROPIC


def test_no_id_on_the_gateway_or_on_google_has_a_route():
    """Every vendor prefix the gateway answers for (`openrouter.GATEWAY_VENDOR_PREFIXES`), the gateway's own spelling of
    Claude (`anthropic/`, which only the gateway serves) and Google's own API (`gemini-`): each is a company the privacy
    page does not name. The ids this seat has actually run on away from Anthropic are asked by name too — Gemini through
    the gateway until 2026-10-06, Gemini direct before it, and the fallback's own id until 2026-10-23 — so the prefixes
    are not the only reading."""
    from diffox.llm.gemini import GEMINI_PREFIX
    from diffox.llm.openrouter import GATEWAY_VENDOR_PREFIXES
    from diffox.service.settings import Settings

    for prefix in (*GATEWAY_VENDOR_PREFIXES, "anthropic/", GEMINI_PREFIX):
        assert route(f"{prefix}a-model") is None, prefix
    for model in ("google/gemini-3.8-flash", "gemini-3.7-flash", "anthropic/claude-sonnet-5.5"):
        assert route(model) is None, model
    # POSITIVE CONTROL, asked the same way: a priced `claude-` id — the seat the code ships — has its route, so the Nones
    # above are the ids' and not a `route` that answers nothing.
    assert route(Settings.reader_model) == ANTHROPIC


@pytest.mark.parametrize("model", ["", "   ", None, "vendorless-model"])
def test_nothing_else_has_a_route(model):
    assert route(model) is None
