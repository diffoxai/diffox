"""The look's two arms (`arms.ARMS["look"]`, `["look-ultra"]`): the model and effort each edition was measured and chosen
at (a review benchmark run of 2026-10-13, rows S84-S87 of its README), tagged by the book of the edition it serves, and
selectable by the box exactly where it may be: `look` as diffox, `look-ultra` as diffox ultra. Every seat of every arm
is on Anthropic: `test_the_privacy_page_names_the_ai_providers.py` holds that, beside the page it keeps true."""
from __future__ import annotations

import pytest

from diffox import arms, pricing
from diffox.arms import ARMS, READER_SEATS, apply_arm
from diffox.config import Config
from diffox.service import settings


@pytest.mark.parametrize("arm, model, effort", [("look", "claude-haiku-5-5", "high"),
                                                ("look-ultra", "claude-sonnet-5-6", "xhigh")])
def test_each_look_arm_reads_with_the_model_and_effort_chosen(arm, model, effort):
    """The arm is `Config()` with its model and effort and nothing else moved — the look being the one engine since
    `Config.pipeline` went on 2026-11-25, with the lens settings this checked each arm left off — and every arm in the
    registry brings its own reader seat, Haiku (`comment/titles.prompt` and `service/handler` point here)."""
    config = apply_arm(Config(), arm)
    assert vars(config) == {**vars(Config()), "finder_model": model, "effort": effort}
    assert READER_SEATS[arm] == "claude-haiku-5-5"
    assert set(ARMS) <= set(READER_SEATS), "every arm brings its own reader seat"


def test_each_look_arm_is_the_book_of_the_edition_it_serves(monkeypatch):
    """The look's two arms have books of their own (`pricing.LOOK`, `pricing.ULTRA_LOOK`), which name the product a
    review on them is — a price until cleanup 8d of the own-key program, an identity since. The control is an arm of
    this test's own with the look's recipe and no book (`shipped` was the arm with none, until the lens arms were
    deleted on 2026-11-24)."""
    assert pricing.book_for_arm("look") is pricing.LOOK
    assert pricing.book_for_arm("look-ultra") is pricing.ULTRA_LOOK
    monkeypatch.setitem(arms.ARMS, "probe-look-with-no-book", dict(ARMS["look"]))
    assert pricing.book_for_arm("probe-look-with-no-book") is pricing.NORMAL, \
        "POSITIVE CONTROL: an arm with no book of its own is not the look's book, whatever it runs"
    assert [book.tag for book in (pricing.LOOK, pricing.ULTRA_LOOK)] == ["2026-11b/normal", "2026-11b/ultra"]


def test_a_row_the_earlier_ultra_look_book_priced_reads_back_diffox_ultra_s_book():
    """`2026-11a` moved to `2026-11b` as a new version and not an edit (`pricing.ULTRA_LOOK`'s note): a row it priced is
    held against diffox ultra's book by mode, as every earlier version's row is."""
    assert pricing.ULTRA_LOOK.version != "2026-11a", "fixture: the version moved"
    assert pricing.book_from_tag("2026-11a/ultra") is pricing.book_for("ultra")
    assert pricing.book_from_tag(pricing.ULTRA_LOOK.tag) is pricing.ULTRA_LOOK, "POSITIVE CONTROL: its own tag names it"


def test_the_box_takes_look_ultra_as_diffox_ultra_and_refuses_look_there():
    settings._refuse_an_ultra_arm("look-ultra")
    with pytest.raises(settings.ConfigurationError, match="not priced as diffox ultra"):
        settings._refuse_an_ultra_arm("look")
    assert settings._default_arm("look") == "look"


def test_both_arms_exist():
    assert {"look", "look-ultra"} <= set(ARMS)


#: THE FIELDS THE BOARD ARM MOVED FROM THE DEFAULT FOR ITS RECIPE, whose status `Config` points at instead of restating it:
#: the history left out (`use_git_context`) and the numbered text (`description_shape`). (The local-support score,
#: `f2_select_weights`, left `Config` with the lens engine's settings on 2026-11-25, and the ten-line file window,
#: `file_window_radius`, with its rendering budgets on 2026-12-03.)
_BOARD_RECIPE = ("use_git_context", "description_shape")


def _moved_from_the_default() -> "set[tuple[str, str]]":
    """Every (arm, field) of `_BOARD_RECIPE` an arm in the registry moves from `Config()`'s value."""
    base = Config()
    return {(arm, name) for arm in ARMS for name in _BOARD_RECIPE
            if getattr(apply_arm(Config(), arm), name) != getattr(base, name)}


def test_no_arm_moves_a_field_of_the_board_arm_s_recipe_from_the_default():
    """THE STATUS, ASSERTED (`CLAUDE.md`: status that is a function of configuration is asserted in a test, not written in
    prose). The board arm moved all of them until it was deleted on 2026-11-24 with the lens arms, and the three tests that held
    which arms moved them went with it; `Config`'s notes on those fields point here. The history reaches the look's pack
    too (`pipeline_run`), so an arm that left it out would change what the live engine reads.

    The floor: the registry is not empty, so the loop cannot pass over nothing; and every field named here is one `Config`
    has, so a rename cannot turn the comparison into one of two missing attributes."""
    assert ARMS, "floor: there are arms to ask"
    assert all(hasattr(Config(), name) for name in _BOARD_RECIPE), _BOARD_RECIPE
    assert _moved_from_the_default() == set()


def test_the_status_above_sees_an_arm_that_leaves_the_history_out(monkeypatch):
    """POSITIVE CONTROL: the board arm's own history left out, on an arm of this test's own, is found and named."""
    monkeypatch.setitem(arms.ARMS, "probe-no-history", {**ARMS["look"], "use_git_context": False})
    assert _moved_from_the_default() == {("probe-no-history", "use_git_context")}
