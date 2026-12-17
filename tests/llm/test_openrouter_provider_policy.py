"""The routing policy is a property of the REVIEW, not of one seat.

The `fp8wire` failure is what these assert against: an arm launched to hold the finder
on fp8 weights took 30 of its 34 calls elsewhere, one of them on Sail Research — fp4 —
because `--finder-provider` builds a pinned client for the finder and the corridor,
dedup and K1 seats route themselves.
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from diffox.config import Config
from diffox.llm import openrouter


#: THE GATEWAY SEATS `Config()` NAMED until it became the look on 2026-11-24 (step 6b-3 of the one-engine removal): the
#: finder, and the corridor's two stages on one id. No review puts either on the wire since; the gateway client and its
#: pins stand until they go (step 7), so the promises below are asked of these ids by name rather than of `Config()`.
GATEWAY_FINDER = "openai/gpt-6-luna"
GATEWAY_CORRIDOR = "google/gemini-3.8-flash"


def _client(config=None, provider=None, model="deepseek/deepseek-v4-flash-0731"):
    c = openrouter.OpenRouterClient.__new__(openrouter.OpenRouterClient)
    c.usage = []
    c.provider = provider
    c.alias = None
    c.reasoning = None
    c.model = model
    c.config = config or Config()
    c._warned_models = set()
    return c


def _body(client):
    return client._body("sys", "usr", None, "high", None)


def test_the_quantization_allowlist_applies_without_any_pin():
    """THE WHOLE POINT. The provider block used to be built only `if pin:`, so an arm
    that asked for fp8 weights and named no company got no constraint at all — and the
    seats that are never pinned (corridor, dedup, K1) are most of the calls.
    """
    # AN UNPINNED ID BY NAME, because this test is about the filter standing ALONE and
    # whether the fixture default carries a `_VENDOR_PIN` row has changed twice.
    body = _body(_client(Config(provider_quantizations="fp8,bf16"), model="x-ai/grok-4.6"))
    assert body["provider"]["quantizations"] == ["fp8", "bf16"]
    assert "only" not in body["provider"]


def test_a_model_with_NO_pin_still_sends_no_provider_block():
    """Every arm on disk was measured without one. Sending an empty or defaulted block
    would change routing for every historical configuration at once, which is a silent
    re-measurement of things already published.

    🔴 THE CLAIM NARROWED WHEN THE SHIPPED MODEL GAINED A PIN, AND THE OLD WORDING WOULD
    HAVE HIDDEN THAT. This asserted that an unconfigured client sends no block AT ALL,
    over a fixture whose model happens to be `deepseek-v4-flash-0731` — the id that now
    carries a `_VENDOR_PIN` row, because five of ten of its endpoints were measured
    returning zero thinking tokens. So the sentence above is still true and is now about
    models this project has NOT pinned; the pinned case is asserted directly below.
    """
    assert "provider" not in _body(_client(model="x-ai/grok-4.6"))


def test_the_default_id_carries_no_pin_since_the_endpoint_it_was_measured_on_left():
    """`deepseek/deepseek-v4-flash-0731` was pinned to Baidu, the one endpoint the measured
    arm ran on, and on 2026-12-10 the vendor's listing of the id stopped carrying Baidu. A
    pin is the name of a measurement and nobody measured another company, so the row was
    removed rather than renamed: the id is reached unpinned, and a number measured on it
    now does not continue the Baidu arms. THIS IS THE TEST `_VENDOR_PIN`'S NOTE POINTS AT:
    whether the id carries a row is configuration, so it is asserted here and not only
    said there."""
    assert openrouter._vendor_pin(openrouter.OpenRouterClient.DEFAULT_MODEL) is None
    assert _client().model == openrouter.OpenRouterClient.DEFAULT_MODEL, "the fixture's default is that id"
    assert "provider" not in _body(_client())


def test_a_PINNED_model_ships_its_pin_without_being_configured():
    """The other half, and the reason the pin is a table row rather than an environment
    variable: what ships must not depend on an operator remembering a name."""
    body = _body(_client(model=GATEWAY_CORRIDOR))

    assert body["provider"]["only"] == ["Google"]
    assert body["provider"]["allow_fallbacks"] is False


def test_a_pin_and_a_quantization_filter_compose():
    """They answer different questions — which company, which weights — and an arm may
    ask both. Replacing one with the other is how a merged block would fail.
    """
    body = _body(_client(Config(provider_quantizations="bf16"), provider="Morph"))
    assert body["provider"]["quantizations"] == ["bf16"]
    assert body["provider"]["only"] == ["Morph"]
    assert body["provider"]["allow_fallbacks"] is False


def test_fallbacks_stay_on_for_a_bare_quantization_filter():
    """A pin means "this company or nothing", so fallbacks off is the point of it. A
    precision filter has already removed every endpoint the arm refuses, so a fallback
    inside it lands on weights the arm accepted — and turning fallbacks off there would
    trade a satisfied constraint for a dead review the first time one endpoint is busy.
    """
    body = _body(_client(Config(provider_quantizations="fp8"), model="x-ai/grok-4.6"))
    assert "allow_fallbacks" not in body["provider"]


def test_require_parameters_is_sent_only_when_asked():
    """strict `json_schema` support is an ENDPOINT property: the two cheapest fp8
    endpoints of the shipped flash id do not declare `structured_outputs`, and without
    this flag such an endpoint can be picked and will ignore the schema.
    """
    assert "require_parameters" not in _body(
        _client(Config(provider_quantizations="fp8")))["provider"]
    assert _body(_client(Config(provider_require_parameters=True)))["provider"][
        "require_parameters"] is True


def test_the_sort_dial_reaches_the_wire():
    """The endpoint catalogue reports `throughput_last_30m: null` for all 28 endpoints
    of this model, so ordering by throughput cannot be done by us picking from the
    catalogue — it has to be asked of the gateway.
    """
    assert _body(_client(Config(provider_sort="throughput")))["provider"]["sort"] == \
        "throughput"


def test_an_ignore_list_removes_named_endpoints_and_keeps_fallbacks_on():
    """The tail of the shipped policy is the fallback chain. Measured on the
    `glm19_shipped` arm (2026-09-02): `sort=throughput` moved the mean from 584s to
    390s and the p90 not at all (993s -> 956s), because the four slowest PRs each
    had one lens call land on DeepInfra (14 tok/s) or Novita (35) when the fast
    endpoints were busy. `ignore` is the gateway's own knob for that: the named
    endpoints leave the pool and fallbacks stay on among the rest — unlike `only`,
    which turns them off and buys a 429 instead of a slow answer.
    """
    body = _body(_client(Config(provider_ignore="DeepInfra, Novita"),
                         model="x-ai/grok-4.6"))
    assert body["provider"]["ignore"] == ["DeepInfra", "Novita"]
    assert "allow_fallbacks" not in body["provider"]
    assert "only" not in body["provider"]


def test_no_ignore_list_sends_no_ignore_key():
    body = _body(_client(Config(provider_quantizations="fp8"), model="x-ai/grok-4.6"))
    assert "ignore" not in body["provider"]


def test_no_config_dial_can_put_a_data_policy_constraint_on_a_request():
    """The two dials were deleted with the mode on 2026-09-12. A config that still
    accepted them would build a body asking a gateway for a promise no page makes — a
    guarantee with no reader, which is how a half-claim survives a deletion.

    NARROWED 2026-09-27, AND THE OLD NAME WOULD HAVE HIDDEN IT. It read "no request can
    carry" one, which stopped being true the day the shipped finder moved to an id whose
    own policy row (`_VENDOR_POLICY`) asks for zero retention: that promise belongs to the
    MODEL's seat — its rule is "does not keep and does not train on what we send" — and
    not to a per-customer mode. What the 09-12 deletion removed was the DIAL, and that
    is what this asserts; the seat's own row is asserted in
    `test_the_shipped_seats_carry_their_privacy_pins_with_no_config_at_all`.
    """
    import dataclasses
    fields = {f.name for f in dataclasses.fields(Config)}
    assert "finder_model" in fields, "a floor: this is reading the real dataclass"
    assert "provider_data_collection" not in fields
    assert "provider_zdr" not in fields
    body = _body(_client(Config(provider_quantizations="fp8")))
    assert "data_collection" not in body["provider"]
    assert "zdr" not in body["provider"]


def test_the_config_allowlist_pins_every_seat_and_turns_fallbacks_off():
    """`Config.provider_only` is the promise "this review is answered HERE and nowhere
    else", so it has to reach the seats nobody pins by hand — the corridor, K1, dedup.

    MEASURED, 2026-09-22: unpinned, 16 of 264 lens calls on `google/gemini-3.8-flash`
    were answered by `Google AI Studio` rather than `Google` (Vertex). Only the second
    answers under the no-retention policy, so those sixteen carried a customer's diff to
    the endpoint the privacy claim excludes.
    """
    # EVERY ID A SHIPPED REVIEW PUTS ON THE WIRE — which is what the fp8wire failure was
    # about: a constraint that covered the finder and not the corridor did not constrain
    # the run. The provider block is a function of the CONFIG and the MODEL ID, never of
    # which stage asked, so two seats can only diverge by naming different ids. Today all
    # three engine seats name one id, and iterating them three times would test one thing
    # three times; the SET is what is iterated, so the day a seat moves to another id
    # this loop covers it without an edit.
    #
    # 🔴 AND THAT DAY CAME, 2026-09-27, AND THE LOOP DID NOT COVER IT: the allowlist was the
    # literal "Google", which serves no endpoint of the finder's new id, so the finder's
    # seat raised on an empty intersection. The allowlist is now built from each seat's
    # OWN pin — one endpoint of each — so every seat is narrowed to exactly the name the
    # allowlist gave it, whatever id it moves to.
    seats = sorted({GATEWAY_FINDER, GATEWAY_CORRIDOR})
    first = {model: openrouter._vendor_pin(model).split(",")[0].strip() for model in seats}
    assert len(set(first.values())) > 1, "the seats must not all share one endpoint name"
    cfg = Config(provider_only=",".join(sorted(set(first.values()))))
    for model in seats:
        body = _body(_client(cfg, model=model))
        assert body["provider"]["only"] == [first[model]], model
        # A pin without this is a pin in name only: the gateway would answer elsewhere
        # the first time Vertex is busy, which is precisely the case the record excludes.
        assert body["provider"]["allow_fallbacks"] is False, model


def test_the_allowlist_and_a_seat_pin_intersect_rather_than_widen():
    """Both fields NARROW. A seat pin that names a company the config excluded must not
    reintroduce it — and the empty intersection is refused rather than resolved, because
    either resolution silently answers on a name one of the two lists forbade."""
    both = _body(_client(Config(provider_only="Google,Google AI Studio"),
                         provider="Google", model="google/gemini-3.8-flash"))
    assert both["provider"]["only"] == ["Google"]

    import pytest
    with pytest.raises(ValueError) as caught:
        _body(_client(Config(provider_only="Google"), provider="Google AI Studio",
                      model="google/gemini-3.8-flash"))
    # The message has to name both lists: a refusal that says only "no endpoint" sends
    # the reader to the vendor's status page for a configuration mistake.
    assert "Google AI Studio" in str(caught.value) and "provider_only" in str(caught.value)


def test_no_allowlist_leaves_the_pool_open():
    """The default may not constrain anything: a field that silently pinned every review
    to one company would be a routing change disguised as a new option."""
    # AN ID WITH NO `_VENDOR_PIN` ROW, which the shipped seat no longer is: its Vertex pin
    # moved into that table on 2026-09-22, so asking this question of it would now measure
    # the pin rather than the default.
    body = _body(_client(Config(), model="x-ai/grok-4.6"))
    assert (body.get("provider") or {}).get("only") is None
    # AND FALLBACKS STAY ON. `allow_fallbacks=False` is set beside `only` and turning it
    # off without a pin would narrow nothing while making every busy endpoint a failed
    # review — a routing change the default must not smuggle in.
    assert (body.get("provider") or {}).get("allow_fallbacks") is None


def test_an_allowlist_that_names_nobody_is_refused_rather_than_opened():
    """`provider_only=" , , "` is truthy and comprehends to nothing.

    Without this the field reads as set, names no provider, and leaves the pool WIDE
    OPEN — the review answered anywhere while the config says it is pinned, which is the
    exact failure the field exists to prevent, wearing the shape of the field working.
    `provider_probe._candidates` refuses an empty `--providers` for the same reason.
    """
    import pytest
    for spelling in (" , , ", " ", ",,,"):
        with pytest.raises(ValueError) as caught:
            _body(_client(Config(provider_only=spelling), model="google/gemini-3.8-flash"))
        assert "names no provider" in str(caught.value), spelling


def test_the_shipped_seats_carry_their_privacy_pins_with_no_config_at_all():
    """The privacy promise must hold for a `Config()` nobody configured — on the seats it named until 2026-11-24, by name
    since (`GATEWAY_FINDER`, `GATEWAY_CORRIDOR`): `Config()` is the look now, and its seats are Anthropic's.

    THE COVERAGE THIS RESTORES. `test_no_allowlist_leaves_the_pool_open` used to ask this
    question of the shipped id and was moved to an unpinned one when the seat gained a
    `_VENDOR_PIN` row — correct for that test, and it left the shipped seat's own default
    unasserted: a future edit that dropped the pin would have gone green. The seat is
    the reason the pin exists, so the pin is asserted ON the seat, from `Config()` and
    not from a literal.

    THE PIN ITSELF IS WRITTEN OUT, NOT DERIVED FROM `_VENDOR_PIN`: an expectation read from the table would
    move with the table, and the edit this exists to catch is a row that moved.

    TWO SEATS SINCE 2026-09-27, TWO PROMISES. The finder reaches Azure's zero-retention
    endpoints and asks the gateway to hold them to it on every call — the vendor's own
    endpoint for that id is not ZDR, and the `openai/` row below it would have sent the
    finder there. Its first attempt goes to the EU endpoint alone (`_TIERS`: Azure's own
    endpoint and then `azure/us` are the fallbacks, asked in order). The corridor's seats
    keep their Vertex pin.
    """
    cfg = Config()
    finder = _body(_client(cfg, model=GATEWAY_FINDER))["provider"]
    assert finder["only"] == ["azure/eu"] and "ignore" not in finder, (
        "the shipped finder lost its Azure route; the vendor's own endpoint for this id is "
        "not zero-retention (probed 2026-09-27)")
    assert openrouter._vendor_pin(GATEWAY_FINDER) == "azure,azure/us,azure/eu"
    assert finder["allow_fallbacks"] is False
    assert finder["zdr"] is True and finder["data_collection"] == "deny"
    assert "quantizations" not in finder, "Azure declares `unknown`; an allowlist leaves no endpoint"
    corridor = _body(_client(cfg, model=GATEWAY_CORRIDOR))["provider"]
    assert corridor["only"] == ["Google"], (
        "the corridor's seat lost its Vertex pin: unpinned, 16 of 264 lens calls on "
        "2026-09-22 were answered by Google AI Studio, which the data policy excludes")
    assert corridor["allow_fallbacks"] is False
