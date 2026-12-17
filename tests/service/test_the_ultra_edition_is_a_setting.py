"""The ultra edition's arm is a box setting: `DIFFOX_ULTRA_ARM` (the engine design's Rollout).

Diffox ultra is the product an installation can choose and a pull request can command; WHICH ARM IT RUNS is the box's,
read from one line in the environment. UNSET IT IS THE CODE'S ULTRA ARM (`products.ARM_OF`, which reads
`arms.ULTRA_DEFAULT`): the engine that runs live, since one engine came to run everywhere on 2026-11-20. It was
ultra-lean from 2026-10-23 until then, and ultra-lean was deleted on 2026-11-23. The `ultra` arm, which the edition ran
until 2026-10-23, was refused, because its judgment seat was TypeSafe's Jev and the privacy page names Anthropic alone;
it was deleted on 2026-11-23 with that seat. Every door below is held
with the setting unset and with it naming
`SECOND` — an arm that is not the unset one, so a door that read the code's arm in place of the setting fails. Since
ultra-lean went, the code's ultra arm is the only arm in the registry the setting accepts, so `SECOND` is registered for
this file alone (`_a_second_edition_arm`).

    the command             `@diffoxai ultra review`
    the installation        `installations.default_product = 'ultra'`
    the fallback            ultra chosen on a box that does not serve it (`products.Choice.ultra_off`)
    the mapping             a repository the operator mapped refuses the command and keeps its arm

The setting is refused at startup by name when it names no arm or an arm that is not priced as diffox ultra: a misspelt arm
read as the default would leave the edition where it was while the operator believed it had moved. (An arm with a seat on a
provider other than Anthropic was refused too, from 2026-10-23 until 2026-11-25, when no arm left could be one — every arm is
held on Anthropic in `test_the_privacy_page_names_the_ai_providers.py` — and an arm that posted as a benchmark
board until the board and its arms were deleted on 2026-11-23.) THE
REFUSAL IS HELD WHERE EVERY `Settings` IS MADE and not only in `load()`, so a settings object built by hand cannot name
every normal review "diffox ultra". And a value that WAS set leaves a line in the journal, as the other rollout settings do.
"""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from diffox import arms, naming, pricing
from diffox.service import preferences, products
from diffox.service.settings import ConfigurationError, Settings, _ultra_arm, load

#: AN ARM A REPOSITORY IS MAPPED TO, for the doors a mapping decides, registered for this file alone
#: (`_a_second_edition_arm`): diffox's own recipe under a name of its own and with no book, so it is neither the box's default,
#: nor the edition's arm, nor priced as diffox ultra. `ultra-bench` stood here until it was deleted on 2026-11-23, and
#: `sonnet-5.5` until the lens arms were deleted on 2026-11-24.
MAPPED = "look-mapped-by-the-operator"
OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
#: THE ARM AN UNSET SETTING NAMES, read off the code and not typed: `products.ARM_OF`, which reads `arms.ULTRA_DEFAULT`
#: (one engine everywhere). `test_unset_or_blank_is_the_code_s_ultra_arm` holds the two together.
DEFAULT = products.ARM_OF[products.ULTRA]
#: DIFFOX'S OWN ARM (`arms.DEFAULT`), priced by diffox's book and not by diffox ultra's.
DIFFOX = arms.DEFAULT
#: A SECOND ARM THE EDITION MAY RUN ON, registered for this file alone (`_a_second_edition_arm`): the code's ultra arm with its
#: finder moved to Opus and priced by the older ultra book (`pricing.ULTRA`) — priced as diffox ultra, posted as the standard
#: review and on Anthropic at every seat, so the setting accepts it, while it is neither the unset arm nor priced by its book.
SECOND = "look-ultra-on-opus"
#: A THIRD ULTRA-PRICED ARM, registered for this file alone (`_a_second_edition_arm`): the code's ultra arm under a name of its
#: own, priced by the older ultra book — neither the unset arm nor `SECOND`, so a repository mapped to it is held apart from
#: the edition's arm whichever arm the setting names. It stood here with its finder on the gateway, as an arm the setting
#: refused for that seat (`OFF_ULTRA`), until 2026-11-25, when no arm left could have such a seat and the refusal went.
MAPPED_ULTRA = "look-ultra-mapped-by-the-operator"
#: Each door is asked twice: the setting unset (`None`), which is what an operator who never writes the line gets, and
#: naming `SECOND`, which is not the unset arm — so each door is shown to read the setting and not `ARM_OF`.
SETTINGS = [(None, DEFAULT, pricing.book_for_arm(DEFAULT)), (SECOND, SECOND, pricing.ULTRA)]


@pytest.fixture(autouse=True)
def _a_second_edition_arm(monkeypatch):
    """`SECOND`, in the registry and in the book table for the length of one test, beside the code's ultra arm it is derived
    from — its reader seat too (`arms.READER_SEATS`), so it declares the seats the unset arm declares, and Opus."""
    monkeypatch.setitem(arms.ARMS, SECOND, {**arms.ARMS[DEFAULT], "finder_model": OPUS})
    monkeypatch.setitem(arms.READER_SEATS, SECOND, arms.READER_SEATS[DEFAULT])
    monkeypatch.setitem(pricing.ARM_BOOKS, SECOND, pricing.ULTRA.mode)
    assert pricing.book_for_arm(SECOND) is pricing.ULTRA is not pricing.book_for_arm(DEFAULT), "fixture: a book of its own"
    monkeypatch.setitem(arms.ARMS, MAPPED_ULTRA, dict(arms.ARMS[DEFAULT]))
    monkeypatch.setitem(pricing.ARM_BOOKS, MAPPED_ULTRA, pricing.ULTRA.mode)
    monkeypatch.setitem(arms.ARMS, MAPPED, dict(arms.ARMS[DIFFOX]))
    assert pricing.book_for_arm(MAPPED).mode != pricing.ULTRA.mode, "fixture: the mapped arm is not diffox ultra's"


def _settings(**over):
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", **over)


def _with(setting, **over):
    """`Settings` with the ultra arm as the operator left it: unset, or named."""
    return _settings(**over) if setting is None else _settings(ultra_arm=setting, **over)


@pytest.fixture
def _service_extra():
    """Asked for by each test below that imports a module of the `service` extra which opens with the database driver
    (`handler`, `panel`, `console`): on an install without the extra THOSE skip, and the rest of this file runs. A
    module-level `importorskip` skips the whole file, which is what stood here; the tests that need the test database
    are in `test_the_ultra_edition_runs_through_the_handler.py`."""
    pytest.importorskip("psycopg", reason="the `service` extra is not installed")


def _set(monkeypatch, suffix, value):
    """The setting under the spelling this project writes, with every other spelling cleared."""
    for prefix in naming.PREFIXES:
        monkeypatch.delenv(prefix + suffix, raising=False)
    monkeypatch.setenv(naming.name(suffix), value)


# --- the setting ---------------------------------------------------------------------------------------------------------

def test_unset_or_blank_is_the_code_s_ultra_arm():
    """The service's arm for the product is the code's own (`arms.ULTRA_DEFAULT`), so the box's unset setting and the code's
    default cannot name two engines (one engine everywhere)."""
    assert _ultra_arm(None) == _ultra_arm("") == _ultra_arm("   ") == DEFAULT
    assert Settings.ultra_arm == products.ARM_OF[products.ULTRA] == arms.ULTRA_DEFAULT
    assert DEFAULT != SECOND, "the doors' second case names an arm that is not the unset one"


def test_a_named_arm_is_read_trimmed():
    assert _ultra_arm(f" {SECOND} ") == SECOND


@pytest.mark.parametrize("arm", ["ultra", "ultra-bench"])
def test_the_deleted_ultra_arms_are_refused_as_arms_that_do_not_exist(arm):
    """`ultra` and its bench twin were deleted on 2026-11-23 with the union and the judgment seat: a box that still named one
    is refused at startup, by name, as a misspelt arm is."""
    with pytest.raises(ConfigurationError) as refused:
        _ultra_arm(arm)
    assert refused.value.reason == "names an arm diffox.arms does not have"


def _accepts(name):
    try:
        return _ultra_arm(name) == name
    except ConfigurationError:
        return False


def test_the_arms_the_setting_accepts_are_every_ultra_priced_arm():
    """THE SET, ENUMERATED OFF THE ARMS AND NOT TYPED: each accepted arm is priced by an ultra-mode book, and each refused arm
    is not. The floor names the arm the edition runs, the second one it may, and one it may not. (Resolving every seat to
    Anthropic was the second condition until 2026-11-25, and posting as the standard review the third until the board was
    deleted on 2026-11-23.)"""
    accepted = {name for name in arms.ARMS if _accepts(name)}
    expected = {name for name in arms.ARMS if pricing.book_for_arm(name).mode == pricing.ULTRA.mode}
    assert accepted == expected
    assert DEFAULT in accepted and SECOND in accepted and DIFFOX not in accepted, sorted(accepted)


def test_a_misspelt_arm_is_refused_by_name():
    with pytest.raises(ConfigurationError) as refused:
        _ultra_arm("ultra-leen")
    assert refused.value.reason == "names an arm diffox.arms does not have"


@pytest.mark.parametrize("arm", [DIFFOX, MAPPED])
def test_an_arm_not_priced_as_diffox_ultra_is_refused_by_name(arm):
    """An arm diffox's book prices would sell diffox's review under ultra's name — and at diffox's price, so the product an
    installation chose and the one on its bill would part with nothing to say so."""
    with pytest.raises(ConfigurationError) as refused:
        _ultra_arm(arm)
    assert refused.value.reason == "names an arm that is not priced as diffox ultra"


def test_load_reads_the_variable_in_either_spelling_and_refuses_naming_the_one_set(monkeypatch, _min_env):
    assert load().ultra_arm == DEFAULT, "unset: the code's ultra arm"
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "ULTRA_ARM", raising=False)
        monkeypatch.setenv(prefix + "ULTRA_ARM", SECOND)
        assert load().ultra_arm == SECOND
        for wrong in ("no-such-arm", DIFFOX, "ultra", "ultra-bench"):
            monkeypatch.setenv(prefix + "ULTRA_ARM", wrong)
            with pytest.raises(ConfigurationError) as refused:
                load()
            assert prefix + "ULTRA_ARM" in str(refused.value)
            assert wrong not in str(refused.value), "a refusal carries names, never values"


def test_the_one_helper_puts_the_setting_in_the_product_s_place():
    """`products.product_arms` is what every caller reads a product's arm through — the review's choice, the handler's
    product line and base, both startup gates — so the gate and the value it selects search one set. Asked with an arm
    that is not the default too, so the answer is the argument's and not `ARM_OF`'s."""
    assert products.product_arms(DEFAULT) == products.ARM_OF
    assert products.product_arms(SECOND) == {**products.ARM_OF, products.ULTRA: SECOND}
    assert set(products.product_arms(SECOND)) == set(products.ARM_OF), "the products themselves do not change"


# --- the rule is held where every `Settings` is made, not only in `load()` -------------------------------------------------

_REFUSED = [(DIFFOX, "names an arm that is not priced as diffox ultra"),
            (MAPPED, "names an arm that is not priced as diffox ultra"),
            ("ultra", "names an arm diffox.arms does not have"),
            ("no-such-arm", "names an arm diffox.arms does not have")]


@pytest.mark.parametrize("arm, reason", _REFUSED)
def test_a_settings_object_made_by_hand_refuses_what_load_refuses(arm, reason):
    """`Settings(ultra_arm="look")` would have made the summary's product line name every normal review "diffox ultra"
    (`handler`: the product is named by the book the setting's arm is priced by). The refusal is the construction's, so
    nothing that builds a `Settings` — a test, a tool, a later caller — can hold the value `load()` would refuse."""
    with pytest.raises(ConfigurationError) as refused:
        _settings(ultra_arm=arm)
    assert refused.value.reason == reason and refused.value.names == (naming.name("ULTRA_ARM"),)
    assert arm not in str(refused.value), "a refusal carries names, never values"
    with pytest.raises(ConfigurationError) as replaced:
        dataclasses.replace(_settings(), ultra_arm=arm)
    assert replaced.value.reason == reason, "and a settings object cannot be copied into one either"


def test_the_construction_and_load_accept_one_set_of_arms():
    """A GATE AND THE VALUE IT SELECTS SEARCH THE SAME SET (`CLAUDE.md`): every arm `_ultra_arm` accepts constructs, every one
    it refuses does not, and the default — the code's ultra arm — constructs. The floor: both answers occur."""
    constructs = {}
    for name in arms.ARMS:
        try:
            constructs[name] = _settings(ultra_arm=name).ultra_arm == name
        except ConfigurationError:
            constructs[name] = False
    assert constructs == {name: _accepts(name) for name in arms.ARMS}
    assert True in constructs.values() and False in constructs.values(), constructs
    assert _settings().ultra_arm == DEFAULT, "POSITIVE CONTROL: unset is the code's ultra arm, and it constructs"


# --- the doors, through `products.choose` ----------------------------------------------------------------------------------

@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_installation_that_chose_ultra_and_the_command_review_on_the_setting_s_arm(setting, arm, book):
    ultra_arm = setting or Settings.ultra_arm
    for default_product, command in (("ultra", None), (None, "ultra"), ("ultra", "ultra")):
        assert products.refusal(command=command, mapped=None, ultra_selectable=True) is None
        got = products.choose(mapped=None, default_product=default_product, box_default=DIFFOX, ultra_selectable=True,
                              command=command, ultra_arm=ultra_arm)
        assert got == products.Choice(arm), (default_product, command)
        assert pricing.book_for_arm(got.arm) is book


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_a_mapped_repository_refuses_the_command_and_keeps_its_arm(setting, arm, book):
    ultra_arm = setting or Settings.ultra_arm
    for selectable in (True, False):
        assert products.refusal(command="ultra", mapped=MAPPED, ultra_selectable=selectable) == products.REFUSED_MAPPED
        assert products.choose(mapped=MAPPED, default_product="ultra", box_default=DIFFOX, ultra_selectable=selectable,
                               ultra_arm=ultra_arm) == products.Choice(MAPPED)


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_fallback_on_a_box_not_serving_ultra_is_untouched(setting, arm, book):
    ultra_arm = setting or Settings.ultra_arm
    assert products.refusal(command="ultra", mapped=None, ultra_selectable=False) == products.REFUSED_UNAVAILABLE
    assert products.choose(mapped=None, default_product="ultra", box_default=None, ultra_selectable=False,
                           ultra_arm=ultra_arm) == products.Choice(None, ultra_off=True)
    assert products.choose(mapped=None, default_product="ultra", box_default=DIFFOX, ultra_selectable=False,
                           ultra_arm=ultra_arm) == products.Choice(DIFFOX, ultra_off=True), "diffox is diffox"


def test_the_fallback_asks_which_PRODUCT_ran_and_every_ultra_arm_is_ultra():
    """`ultra_off` says "the product you chose is not the one that ran". A box whose default is an ultra arm gives the
    installation that chose ultra the ultra product — on whichever engine — at an ultra book's price, and a line saying
    otherwise would be false above the very review it describes. The box's default is not the edition's setting
    (`DIFFOX_DEFAULT_ARM`), so `choose` reads any arm an ultra book prices as ultra — `SECOND` among them, on a box whose
    edition runs another."""
    assert products.choose(mapped=None, default_product="ultra", box_default=SECOND, ultra_selectable=False,
                           ultra_arm=DEFAULT) == products.Choice(SECOND, ultra_off=False)
    assert products.choose(mapped=None, default_product="ultra", box_default=DEFAULT, ultra_selectable=False,
                           ultra_arm=SECOND) == products.Choice(DEFAULT, ultra_off=False)


def test_choose_cannot_be_asked_without_the_box_s_ultra_arm():
    """REQUIRED, like every gating input: a default here would be the arm a caller forgot to pass, reviewed and charged
    as the product while the box serves another."""
    with pytest.raises(TypeError):
        products.choose(mapped=None, default_product="ultra", box_default=DIFFOX, ultra_selectable=True)


# --- the doors, through the service's own resolution -------------------------------------------------------------------

def _preferences(product):
    from diffox.service import preferences, records

    return preferences.ReviewPreferences(product=product,
                                         per_pr_cap=records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS,
                                         sources={"mode": "account", "product": "account"})


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_service_resolves_every_door_through_the_setting(setting, arm, book):
    from diffox.service import preferences

    box = _with(setting, default_arm=DIFFOX, ultra_selectable=True)
    assert preferences.choose(_preferences("ultra"), box, "acme/api").arm == arm, "the installation's choice"
    assert preferences.choose(_preferences(None), box, "acme/api", "ultra").arm == arm, "the command"
    assert preferences.choose(_preferences(None), box, "acme/api").arm == DIFFOX, "POSITIVE CONTROL: nobody chose"
    assert preferences.account_choice("ultra", box).arm == arm, "the console's account level reads the same arm"
    mapped = _with(setting, default_arm=DIFFOX, ultra_selectable=True, arm_repos=(("acme/api", MAPPED),))
    assert preferences.choose(_preferences("ultra"), mapped, "acme/api").arm == MAPPED


# --- the startup gates -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_box_serves_the_setting_s_arm_exactly_when_it_serves_ultra(_service_extra, setting, arm, book):
    from diffox.service import handler

    assert handler._arms_served(_with(setting, ultra_selectable=True)) == [arm]
    assert handler._arms_served(_with(setting, ultra_selectable=False)) == [], "not served: nothing to demand"


def _declared_seats(arm):
    """The models an arm DECLARES — each `*_model` it sets, and its reader seat (`arms.READER_SEATS`) — read off the
    registry, not off the gate's own loop, so the gate and this expectation are two readings."""
    return ({model for key, model in arms.ARMS[arm].items() if key.endswith("_model") and model}
            | ({arms.READER_SEATS[arm]} if arm in arms.READER_SEATS else set()))


def test_the_worker_demands_the_anthropic_key_for_every_seat_of_the_ultra_arm(_service_extra):
    """Named `SECOND`: the finder (Opus), the two cheap seats and the arm's reader seat (Haiku). Unset: every seat the code's
    ultra arm declares. `provider_keys_needed` is what the worker refuses to start without (`handler._deps`)."""
    from diffox.config import Config
    from diffox.service.handler import provider_keys_needed

    gemini = "gemini-3.7-flash"
    cfg = Config(finder_model=gemini, mechanical_model=gemini, verify_model=gemini)
    served = provider_keys_needed(cfg, _with(SECOND, ultra_selectable=True, reader_model=gemini))["ANTHROPIC_API_KEY"]
    assert set(served) == {OPUS, HAIKU}, served
    assert _declared_seats(SECOND) == {OPUS, HAIKU}, "POSITIVE CONTROL: the reading below agrees with the typed seats"
    off = provider_keys_needed(cfg, _with(SECOND, ultra_selectable=False, reader_model=gemini))["ANTHROPIC_API_KEY"]
    assert off == [], "POSITIVE CONTROL: a box not serving ultra demands nothing for it"
    unset = provider_keys_needed(cfg, _with(None, ultra_selectable=True, reader_model=gemini))["ANTHROPIC_API_KEY"]
    assert set(unset) == _declared_seats(DEFAULT), ("unset: the code's ultra arm's seats", unset)


#: (the box serves diffox ultra, the box's default arm, the account's stored product) -> (the arm the account's own
#: repositories review on, `ultra_off`), each read off `products.choose`: a stored ultra on a box that does not serve it
#: reviews on the box's default, and is "off" only when that default is not itself priced as ultra (e616a6e9).
ACCOUNT_CHOICES = [
    (True, DIFFOX, None, DIFFOX, False),
    (True, DIFFOX, products.ULTRA, SECOND, False),
    (False, DIFFOX, products.ULTRA, DIFFOX, True),
    (False, DEFAULT, products.ULTRA, DEFAULT, False),
    (False, DIFFOX, None, DIFFOX, False),
    (True, None, None, None, False),
    (False, None, products.ULTRA, None, True),
]


@pytest.mark.parametrize("selectable, box_default, stored, arm, off", ACCOUNT_CHOICES)
def test_the_account_choice_is_the_engine_choice(selectable, box_default, stored, arm, off):
    """WHAT GENEL BAKIŞ SAYS ABOUT AN ACCOUNT'S PRODUCT IS WHAT ITS REVIEWS RUN: `preferences.account_choice` — the
    overview's "Ultra is not available right now" line and the console's words for a pull request — answers as the engine's own
    `preferences.choose` does for a repository the operator mapped to nothing, on every row."""
    box = SimpleNamespace(default_arm=box_default, ultra_selectable=selectable, ultra_arm=SECOND, arm_repos=())
    choice = preferences.account_choice(stored, box)
    assert (choice.arm, choice.ultra_off) == (arm, off)
    engine = preferences.choose(preferences.ReviewPreferences(product=stored, per_pr_cap=0, sources={}), box, "acme/api")
    assert (engine.arm, engine.ultra_off) == (arm, off), "the engine reviews the account's repository on the same arm"
