"""A reader model that is not Anthropic's is refused when the service starts — naming the variable, never the value —
instead of being found at four call sites by reviews that publish without titles or buttons.

ANTHROPIC'S AND NOTHING ELSE: no call goes through OpenRouter any more, and its path is deleted. The reader seat
carries a finding's text — the customer's code, quoted — to whoever answers it, and the privacy page names Anthropic
alone. A gateway or a Gemini seat passed here once; each is refused now, as an unpriced `claude-` id always was."""
import pytest

from diffox.service.settings import ConfigurationError, Settings, _reader_model


def test_unset_or_blank_is_the_shipped_seat():
    assert _reader_model(None) == Settings.reader_model
    assert _reader_model("   ") == Settings.reader_model


@pytest.mark.parametrize("seat", ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"])
def test_an_anthropic_seat_passes_stripped(seat):
    assert _reader_model(f"  {seat} ") == seat


@pytest.mark.parametrize("seat", ["google/gemini-3.8-flash", "deepseek/deepseek-v4-flash-0731",
                                  "anthropic/claude-sonnet-5.5", "gemini-3.7-flash",
                                  "claude-no-such-model", "vendorless-model"])
def test_a_seat_that_is_not_a_priced_anthropic_model_is_refused_by_name(seat):
    with pytest.raises(ConfigurationError) as raised:
        _reader_model(seat)
    assert "READER_MODEL" in str(raised.value)
    assert raised.value.reason == "names a reader model that is not a priced Anthropic model"
    assert seat not in str(raised.value)


def test_a_claude_reader_seat_makes_the_anthropic_key_mandatory_and_the_gateway_key_optional():
    """Passes on arrival: it pins the half of the startup gate this seat relies on (`provider_keys_needed`),
    so a later edit that drops the `claude-` row is caught here and not by a worker that starts keyless."""
    from diffox.config import Config
    from diffox.service.handler import provider_keys_needed

    on = Settings(database_url="x", webhook_secret="y", app_id="1", reader_model="claude-sonnet-5-5")
    needs = provider_keys_needed(Config(), on)
    assert "claude-sonnet-5-5" in needs["ANTHROPIC_API_KEY"]
    assert "claude-sonnet-5-5" not in needs["OPENROUTER_API_KEY"]
