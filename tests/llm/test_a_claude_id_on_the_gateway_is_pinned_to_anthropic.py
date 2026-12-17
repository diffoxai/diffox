"""A Claude id sent through the gateway is answered by Anthropic's own endpoint and nowhere else, with fallbacks off
(`llm/openrouter._VENDOR_PIN`). The gateway serves Claude from more than one company, so the pin is the whole guarantee.

NO CUSTOMER PATH SENDS ONE SINCE 2026-10-23. The reader seat's fallback was this pin's reason — one call to the same model
through the gateway after a failed direct one — and it is gone. The pin stays a property of the gateway client, which
tools and benchmarks still use, and every id `GATEWAY_ANTHROPIC_MODEL` names is held to it."""
from diffox.config import Config
from diffox.llm.openrouter import GATEWAY_ANTHROPIC_MODEL, OpenRouterClient


def test_every_claude_id_the_gateway_table_names_is_the_gateways_spelling_of_anthropic():
    assert GATEWAY_ANTHROPIC_MODEL, "POSITIVE CONTROL: an empty table would pass the loop below"
    for model, gateway_id in GATEWAY_ANTHROPIC_MODEL.items():
        assert model.startswith("claude-") and gateway_id.startswith("anthropic/"), (model, gateway_id)


def test_a_call_for_a_claude_id_is_pinned_to_anthropic_with_no_fallback():
    for gateway_id in GATEWAY_ANTHROPIC_MODEL.values():
        client = OpenRouterClient(Config(), model=gateway_id, api_key="k", retries=0)
        body = client._body("system", "user", {"type": "object"}, None, None, gateway_id)
        assert body["model"] == gateway_id
        assert body["provider"]["only"] == ["Anthropic"], gateway_id
        assert body["provider"]["allow_fallbacks"] is False, gateway_id
        # The data policy the probe found the endpoint answering under (`gateway_probe.txt`).
        assert body["provider"]["data_collection"] == "deny", gateway_id
