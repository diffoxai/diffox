"""The ultra edition's arm setting through the handler and the console: the half of `test_the_ultra_edition_is_a_setting.py`
that needs the test database.

A FILE OF ITS OWN BECAUSE A MODULE-LEVEL `importorskip` SKIPS THE WHOLE MODULE. It stood in the middle of the one file, after
the tests that need nothing from the `service` extra, and on an install without it none of those ran either. The setting, its
refusals and the doors asked of `products.choose` are in the other file; what is here is every door that runs a review or draws
a page. The constants and `_with` are that file's, imported and not copied: two copies of the arm names are two authorities on
what the setting accepts.
"""
from __future__ import annotations


import pytest

from diffox import pricing
from diffox.service import products

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service.states import KIND_MENTION_ULTRA  # noqa: E402
from tests.service import test_handler as th  # noqa: E402
from tests.service.test_a_mention_can_name_the_product import ARM, KEY, _charges, _metered, _rows, _World  # noqa: E402
from tests.service.test_the_default_product_is_the_installations import (  # noqa: E402
    BOX, BOX_BOOK, _price_version, _product, _reviewed,
)
from tests.service.test_the_ultra_edition_is_a_setting import (  # noqa: E402
    MAPPED_ULTRA, SECOND, SETTINGS, _with,
    _a_second_edition_arm,  # noqa: F401 - the autouse fixture that registers SECOND, active here as there
)

seeded = th.seeded


# --- the doors, through the handler -----------------------------------------------------------------

def _over(setting):
    return {} if setting is None else {"ultra_arm": setting}


@pytest.mark.usefixtures("operator_key")
@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_command_runs_the_setting_s_arm_and_is_priced_and_named_as_ultra(seeded, tmp_path, monkeypatch, setting,
                                                                            arm, book):
    _metered(seeded)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True, **_over(setting))
    assert world.engine and world.engine[0][ARM] == arm and world.engine[0]["ANTHROPIC_API_KEY"] == KEY
    assert _rows(seeded) == [(book.tag,)] and _charges(seeded) == 1
    assert world.reports[0].get("product") == "diffox ultra", "the cost line names the product"
    assert "ultra_hint" not in world.reports[0], "and does not sell the review it is"


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_installation_that_chose_ultra_runs_the_setting_s_arm(seeded, tmp_path, monkeypatch, setting, arm, book):
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True, **_over(setting))
    assert env[ARM] == arm and _price_version(seeded) == book.tag
    assert report.get("product") == "diffox ultra" and "ultra_off" not in report and "ultra_hint" not in report


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_the_fallback_runs_the_box_s_default_and_says_so_whatever_the_setting(seeded, tmp_path, monkeypatch, setting,
                                                                              arm, book):
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=False, **_over(setting))
    assert env[ARM] == BOX and _price_version(seeded) == BOX_BOOK.tag
    assert report.get("ultra_off") is True and "product" not in report


@pytest.mark.parametrize("setting, arm, book", SETTINGS)
def test_a_mapped_repository_s_command_is_refused_and_its_reviews_keep_its_arm(seeded, tmp_path, monkeypatch, setting,
                                                                               arm, book):
    """MAPPED TO AN ULTRA-PRICED ARM THAT IS NOT THE EDITION'S (`MAPPED_ULTRA`; an arm the setting refused for a seat on
    another provider stood here until 2026-11-25, and the `ultra` arm the edition ran until 2026-10-23 before it): the
    repository keeps the arm its mapping names, so it is not moved by a line meant for the edition."""
    from diffox.comment import i18n

    mapped = (("acme/widgets", MAPPED_ULTRA),)
    world = _World()
    assert world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True, arm_repos=mapped,
                     **_over(setting)) is None
    assert world.envs == [] and world.said == [(None, i18n.t("x.ultra_mapped", "en"), False)]
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True, arm_repos=mapped, **_over(setting))
    assert env[ARM] == MAPPED_ULTRA and _price_version(seeded) == pricing.ULTRA.tag
    assert report.get("product") == "diffox ultra", "an ultra review, named as one whichever ultra arm the box runs"


def test_a_command_where_the_default_already_runs_ultra_is_the_commit_s_own_review(seeded):
    """ONE ULTRA REVIEW PER COMMIT, asked of the product and not of the arm (`handler._upgrade_for`): where the
    installation's reviews already run as ultra, a command is the head's own review, whichever ultra arm each names —
    the box's default may name an ultra-priced arm that is not the edition's (`DIFFOX_DEFAULT_ARM` is not the edition's
    setting)."""
    from diffox.service import handler
    from diffox.service.records import _ReviewKey

    own = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=th._RESOLVED_HEAD)

    def which(default_arm, setting):
        return handler._upgrade_for(seeded, own, command="ultra", default=products.Choice(default_arm),
                                    settings=_with(setting), delivery_id="d1")

    assert which(SECOND, SECOND) is None
    assert which(MAPPED_ULTRA, None) is None
    assert which(MAPPED_ULTRA, SECOND) is None and which(SECOND, None) is None, "two ultra arms are one product"
    assert which(BOX, SECOND) == "ultra" and which(BOX, None) == "ultra", \
        "POSITIVE CONTROL: where they run as diffox, a row of its own"


# --- the console, on an account that chose ultra (the test database) -------------------------------------------------
