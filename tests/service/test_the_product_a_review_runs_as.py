"""Which product a review runs as: the design's precedence, row by row, each expected arm typed by hand but diffox
ultra's, which is the box's setting as an unset variable leaves it, read off the code (`ULTRA_ARM`, below).

    1. the operator's mapping          DIFFOX_ARM_REPOS
    2. the pull request's command      @diffoxai ultra review — refused where it cannot be asked
    3. the installation's default      installations.default_product
    4. the box's default arm           DIFFOX_DEFAULT_ARM
"""
from __future__ import annotations

import itertools

import pytest

from diffox import arms, pricing
from diffox.arms import ARMS
from diffox.service import products

#: THE BOX'S DEFAULT ARM: diffox's own (`arms.DEFAULT`). `sonnet-5.5-board` stood here until the lens arms were deleted on
#: 2026-11-24.
BOX = arms.DEFAULT
#: AN ARM THE OPERATOR MAPS A REPOSITORY TO, registered for this file alone (`_a_mapped_arm`): diffox's own recipe under a
#: name of its own, so the mapping's answer is told apart from the box's default and from ultra's arm.
#: `sonnet-5.5-board-bench` stood here until it was deleted on 2026-11-23.
MAPPED = "look-mapped-by-the-operator"


@pytest.fixture(autouse=True)
def _a_mapped_arm(monkeypatch):
    monkeypatch.setitem(arms.ARMS, MAPPED, dict(arms.ARMS[arms.DEFAULT]))


#: THE BOX'S ULTRA ARM AS AN UNSET `DIFFOX_ULTRA_ARM` LEAVES IT, read off the code and not typed: `products.ARM_OF`, which
#: reads `arms.ULTRA_DEFAULT` — ultra-lean from 2026-10-23, when `ultra` stopped being the edition (its judgment seat is
#: TypeSafe's), and the engine that runs live since 2026-11-20 (one engine everywhere). This table is today's
#: precedence, and `tests/service/test_the_ultra_edition_is_a_setting.py` asks the same doors with the setting written.
ULTRA_ARM = products.ARM_OF[products.ULTRA]


ARM, REFUSE = "arm", "refuse"

_ROWS = [
    # NO COMMAND — the eight rows this table had before the command existed.
    (None,   None,    None,    False, ARM,    BOX,           False),   # nobody chose
    (None,   None,    None,    True,  ARM,    BOX,           False),
    (None,   None,    "ultra", True,  ARM,    ULTRA_ARM,     False),   # the installation chose, the box serves it
    (None,   None,    "ultra", False, ARM,    BOX,           True),    # … and the box does not: said on the review
    (MAPPED, None,    None,    False, ARM,    MAPPED,        False),   # the operator's mapping wins over all of it
    (MAPPED, None,    None,    True,  ARM,    MAPPED,        False),
    (MAPPED, None,    "ultra", True,  ARM,    MAPPED,        False),
    (MAPPED, None,    "ultra", False, ARM,    MAPPED,        False),
    # THE COMMAND, on a box that serves ultra: ultra, whatever the installation chose.
    (None,   "ultra", None,    True,  ARM,    ULTRA_ARM,     False),
    (None,   "ultra", "ultra", True,  ARM,    ULTRA_ARM,     False),
    # THE COMMAND, on a box that does not: refused — and NOT the fallback a standing default gets, because
    # one person asked for one review and a cheaper one in its place is not what they asked for.
    (None,   "ultra", None,    False, REFUSE, "unavailable", False),
    (None,   "ultra", "ultra", False, REFUSE, "unavailable", False),
    # THE COMMAND, in a repository the operator mapped: refused, and the mapping is the reason whether or
    # not the box serves ultra — a benchmark fork's reviews are the measurement.
    (MAPPED, "ultra", None,    True,  REFUSE, "mapped",      False),
    (MAPPED, "ultra", None,    False, REFUSE, "mapped",      False),
    (MAPPED, "ultra", "ultra", True,  REFUSE, "mapped",      False),
    (MAPPED, "ultra", "ultra", False, REFUSE, "mapped",      False),
]


@pytest.mark.parametrize("mapped, command, default_product, selectable, kind, answer, ultra_off", _ROWS)
def test_the_precedence_row_by_row(mapped, command, default_product, selectable, kind, answer, ultra_off):
    refused = products.refusal(command=command, mapped=mapped, ultra_selectable=selectable)
    if kind == REFUSE:
        assert refused == answer
        with pytest.raises(ValueError, match="refused"):
            products.choose(mapped=mapped, default_product=default_product, box_default=BOX,
                            ultra_selectable=selectable, ultra_arm=ULTRA_ARM, command=command)
        return
    assert refused is None
    got = products.choose(mapped=mapped, default_product=default_product, box_default=BOX,
                          ultra_selectable=selectable, ultra_arm=ULTRA_ARM, command=command)
    assert (got.arm, got.ultra_off) == (answer, ultra_off)


def test_the_table_is_every_combination_and_none_twice():
    """Sixteen rows is a claim about a product of four two-valued inputs, so it is derived and not counted."""
    inputs = sorted((row[:4] for row in _ROWS), key=repr)
    assert inputs == sorted(itertools.product((None, MAPPED), (None, "ultra"), (None, "ultra"), (False, True)),
                            key=repr)


def test_a_call_that_names_no_command_is_the_review_it_always_was():
    """`command` is a keyword with a default: every caller from before it gets the answer the eight-row
    table gave."""
    for mapped, command, default_product, selectable, kind, answer, ultra_off in _ROWS:
        if command is None:
            got = products.choose(mapped=mapped, default_product=default_product, box_default=BOX,
                                  ultra_selectable=selectable, ultra_arm=ULTRA_ARM)
            assert (got.arm, got.ultra_off) == (answer, ultra_off)


def test_the_two_refusals_are_the_only_ones_and_have_names():
    assert {products.REFUSED_MAPPED, products.REFUSED_UNAVAILABLE} == {"mapped", "unavailable"}
    assert {row[5] for row in _ROWS if row[4] == REFUSE} == {products.REFUSED_MAPPED, products.REFUSED_UNAVAILABLE}


@pytest.mark.parametrize("mapped, selectable", [(None, True), (None, False), (MAPPED, True)])
def test_a_command_naming_no_product_is_refused_loudly_on_every_path(mapped, selectable):
    """The front door writes `mention_ultra` and the worker turns it into `"ultra"`; a caller that passed
    anything else would otherwise be answered with a review on some arm, charged."""
    with pytest.raises(ValueError, match="not a product"):
        products.refusal(command="pro", mapped=mapped, ultra_selectable=selectable)
    with pytest.raises(ValueError, match="not a product"):
        products.choose(mapped=mapped, default_product=None, box_default=BOX,
                        ultra_selectable=selectable, ultra_arm=ULTRA_ARM, command="pro")


def test_a_box_with_no_default_arm_reviews_on_the_shipped_seats():
    """`None` is an answer — the shipped seats — and it is the box's default like any other."""
    assert products.choose(mapped=None, default_product=None, box_default=None,
                           ultra_selectable=True, ultra_arm=ULTRA_ARM) == products.Choice(None)
    assert products.choose(mapped=None, default_product="ultra", box_default=None,
                           ultra_selectable=False, ultra_arm=ULTRA_ARM) == products.Choice(None, ultra_off=True)


@pytest.mark.parametrize("mapped, selectable", [(None, True), (None, False), (MAPPED, True)])
def test_a_stored_product_nobody_knows_is_refused_and_never_reviewed_as_diffox(mapped, selectable):
    """The column's CHECK keeps this out; a row that carried one anyway must not be read as "chose
    nothing" — a customer charged for a product they did not get is found on a ledger, not here.

    ON EVERY PATH, and the middle row is the one that would otherwise be SILENT: on a box not serving
    ultra an unknown product would fall through to the box's default with `ultra_off` set, and the
    review would tell its reader ultra was unavailable — about a product that is not ultra."""
    with pytest.raises(ValueError, match="not a product"):
        products.choose(mapped=mapped, default_product="pro", box_default=BOX, ultra_selectable=selectable,
                        ultra_arm=ULTRA_ARM)


def test_every_choosable_product_names_a_real_arm_and_ultra_is_priced_by_its_own_book():
    assert products.ARM_OF, "POSITIVE CONTROL: there is a product to check"
    for product, arm in products.ARM_OF.items():
        assert arm in ARMS, (product, arm)
        assert product in products.NAMES, "a product a form can offer has a name to offer it under"
    # THE EDITION'S ARM IS PRICED BY A BOOK OF ITS OWN (`pricing.ARM_BOOKS` names it), of ultra's mode, and not by
    # `pricing.ULTRA`, which prices the retired `ultra` arm and its benchmark twin. Asked of the code's ultra arm and not
    # typed: ultra-lean's book from 2026-10-23, and the live engine's since 2026-11-20 (one engine everywhere).
    arm = products.ARM_OF[products.ULTRA]
    book = pricing.book_for_arm(arm)
    assert arm in pricing.ARM_BOOKS, f"{arm} would be priced as the shipped seats"
    assert book.mode == pricing.ULTRA.mode and book is not pricing.ULTRA, book.tag
    assert pricing.book_for_arm(BOX).mode == pricing.NORMAL.mode, "POSITIVE CONTROL: the default is the other product's book"


def test_a_form_may_post_ultra_only_on_a_box_that_serves_it():
    assert products.choosable(False) == ("",)
    assert products.choosable(True) == ("", "ultra")


def test_a_box_whose_own_default_IS_ultra_gives_the_installation_what_it_chose_and_says_nothing():
    """`ultra_off` MEANS "THE PRODUCT THIS INSTALLATION CHOSE IS NOT THE ONE THAT RAN", not "the switch is
    off". On a box whose default arm is the ultra arm the two part: the switch is off, the installation
    chose ultra, and ultra is exactly what reviews it — at ultra's price. The first version answered
    `ultra_off` there, and the review told its reader it "ran on diffox" above an ultra review (the
    final review's probe)."""
    arm = products.ARM_OF[products.ULTRA]
    assert products.choose(mapped=None, default_product="ultra", box_default=arm,
                           ultra_selectable=False, ultra_arm=ULTRA_ARM) == products.Choice(arm, ultra_off=False)
    assert products.choose(mapped=None, default_product="ultra", box_default=BOX,
                           ultra_selectable=False, ultra_arm=ULTRA_ARM) == products.Choice(BOX, ultra_off=True), \
        "POSITIVE CONTROL: over any other default the same row falls back, and says so"


#: AN ULTRA ARM UNDER ANOTHER OF THE PRODUCT'S BOOKS, registered for the test below alone: `ultra` and `ultra-bench` were
#: such arms, priced by `pricing.ULTRA`, until they were deleted on 2026-11-23.
OTHER_ULTRA = "look-ultra-on-the-older-book"


def test_the_product_an_arm_IS_is_the_book_that_prices_it_and_not_its_name(monkeypatch):
    """THE BENCHMARK'S TWIN OF THE ULTRA ARM WAS ULTRA. `ultra-bench` was the same recipe posted another way and
    `pricing.ARM_BOOKS` priced it by ultra's book, so a box whose default was that arm gave an installation
    that chose ultra an ultra review at ultra's price. Comparing arm NAMES said it had fallen back to diffox —
    the flag in the report and the line in the operator's journal, both false.
    "What ran is the product that was chosen" is asked of the book: one definition of
    which arms are a product, the one the charge already uses.

    THE BOOK'S MODE, SINCE THE PRODUCT HAS MORE THAN ONE BOOK: the edition runs the code's ultra arm
    (`products.ARM_OF`) under that arm's own book, and an arm under another of the product's books (`pricing.ULTRA`,
    `OTHER_ULTRA` here; `ultra` and `ultra-bench` were two until 2026-11-23) is diffox ultra too, so a box whose default is
    any of them gives the same installation the ultra product.

    EVERY arm an ultra book prices, derived — so an arm added to one is held here without being named."""
    monkeypatch.setitem(ARMS, OTHER_ULTRA, dict(ARMS[products.ARM_OF[products.ULTRA]]))
    monkeypatch.setitem(pricing.ARM_BOOKS, OTHER_ULTRA, pricing.ULTRA.mode)
    chosen = pricing.book_for_arm(products.ARM_OF[products.ULTRA])
    twins = [arm for arm in ARMS if pricing.book_for_arm(arm).mode == chosen.mode]
    assert len(twins) >= 2, f"POSITIVE CONTROL: ultra's book prices more than the arm of that name: {twins}"
    assert OTHER_ULTRA in twins and pricing.book_for_arm(OTHER_ULTRA) is not chosen, \
        "POSITIVE CONTROL: an ultra arm under another of the product's books"
    for arm in twins:
        assert products.choose(mapped=None, default_product="ultra", box_default=arm,
                               ultra_selectable=False, ultra_arm=ULTRA_ARM) == products.Choice(arm, ultra_off=False), arm
    others = [arm for arm in ARMS if pricing.book_for_arm(arm).mode != chosen.mode]
    assert others, "POSITIVE CONTROL: and there are arms it does not price"
    for arm in others:
        assert products.choose(mapped=None, default_product="ultra", box_default=arm,
                               ultra_selectable=False, ultra_arm=ULTRA_ARM) == products.Choice(arm, ultra_off=True), arm
    assert products.choose(mapped=None, default_product="ultra", box_default=None, ultra_selectable=False,
                           ultra_arm=ULTRA_ARM) == products.Choice(None, ultra_off=True), "the shipped seats"
