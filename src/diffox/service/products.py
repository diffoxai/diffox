"""Which product a review runs as.

Two products, one arm each (`diffox.arms.ARMS`): diffox is the box's default arm — lite where the box names
none (`DIFFOX_ARM`) — and has no product key here, because "chose nothing" is how an installation says it;
diffox ultra is the one an installation can ask for. The precedence, first match wins:

    1. the operator's mapping          `DIFFOX_ARM_REPOS` — a benchmark fork, this product's own repository
    2. the pull request's command      `@diffoxai ultra review` (`refusal` says where it cannot be asked)
    3. the installation's default      `installations.default_product`
    4. the box's default arm           `DIFFOX_DEFAULT_ARM`

Pure, and it imports nothing from the service: the settings module, the handler, the console and the
operator's page all read it, and none of them is a thing this may depend on. `diffox.pricing` is pure
too, and is asked one thing: which book prices an arm, which is what makes an arm a product.

WHICH ARM DIFFOX ULTRA RUNS IS THE BOX'S (`Settings.ultra_arm`, `DIFFOX_ULTRA_ARM`), so it is an INPUT here,
as the box's default arm is: `product_arms` is the one place a product is turned into an arm, and every
caller — `choose`, the handler's product line and base, both startup gates — reads it, so a gate and the
value it selects search one set.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from diffox import arms, pricing

#: The product an installation can choose beside the box's own, and the value its column stores.
ULTRA = "ultra"

#: The choosable products, and the arm each reviews on WHEN ITS BOX NAMES NONE — the default of
#: `Settings.ultra_arm`, so an unset `DIFFOX_ULTRA_ARM` is this arm. NEVER INDEXED FOR A REVIEW:
#: `product_arms` is, with the box's own setting in it. The column's CHECK in `schema.sql` is the second copy of
#: these keys — SQL cannot import — and `test_the_default_product_is_the_installations.py`
#: pins the two to each other.
#:
#: ULTRA-LEAN FROM 2026-10-23, the edition having run `ultra` until then, whose judgment seat is TypeSafe's — an arm with a
#: seat that is not Anthropic's is refused (`settings._refuse_an_ultra_arm`). LOOK-ULTRA SINCE 2026-11-20, the arm the
#: box had served ultra on for weeks: one engine everywhere (`arms.ULTRA_DEFAULT` says why).
ARM_OF: dict[str, str] = {ULTRA: arms.ULTRA_DEFAULT}

#: THE ARM DIFFOX REVIEWS ON WHEN ITS BOX NAMES NONE: what an unset `DIFFOX_DEFAULT_ARM` reads as (`settings._default_arm`),
#: and the arm an installation that chose diffox OUTRIGHT reviews on where the box's own default is another product's
#: (`diffox_default`). LITE SINCE 2026-10-23: it became every installation's default on 2026-10-22, ours and customers'
#: alike, and the shipped seats an unset setting meant until then are on the
#: gateway, which the privacy page does not name. LOOK SINCE 2026-11-20, the arm the box serves (`DIFFOX_DEFAULT_ARM`):
#: the code's default and the box's are one engine (`arms.DEFAULT`).
DIFFOX_ARM = arms.DEFAULT

#: What a form calls each choice. NAMES, so no language table carries them: `""` is the box's own.
NAMES: dict[str, str] = {"": "diffox", ULTRA: "diffox ultra"}

#: WHY A PULL REQUEST'S COMMAND IS REFUSED (`refusal`). Two reasons, and each is said in one reply line
#: (`comment/i18n.py`, `x.ultra_mapped` and `x.ultra_unavailable`; `handler._refuse_the_command`).
REFUSED_MAPPED = "mapped"
REFUSED_UNAVAILABLE = "unavailable"


def review_product(price_version: Optional[str]) -> str:
    """The product a RECORDED review ran as, by name (`NAMES`), read off its price tag (`reviews.price_version`).

    THE BOOK SAYS IT: a tag `pricing.book_from_tag` reads as a book of the mode that prices diffox ultra's arm
    (`pricing.book_for_arm(ARM_OF[ULTRA])`) is diffox ultra — the comparison the repository settings' "effective"
    line makes for a review still to run (`console`, `book_for_arm(selection.arm).mode`). `book_from_tag` is the one
    reader of that format; splitting the string here would be a second copy of it. Anything else — no tag, or a tag no
    book answers — is diffox's: a row priced before the books existed predates diffox ultra (premium panels S2, §0)."""
    book = pricing.book_from_tag(price_version)
    return mode_product(None if book is None else book.mode, ultra_arm=ARM_OF[ULTRA])


def mode_product(mode: Optional[str], *, ultra_arm: str) -> str:
    """The product a price MODE is, by name (`NAMES`): diffox ultra's when it is the mode of the book `ultra_arm` — the arm
    diffox ultra runs on — is priced by, diffox's for any other and for `None`. `review_product`'s comparison. (The figures
    counted per mode — the margin by product — read it too, until nothing was charged: cleanup 8d of the own-key program.)

    THE ARM IS THE CALLER'S, REQUIRED: a page that knows its box's `Settings.ultra_arm` names products by it, the same value
    that picked the book it prices by — two halves of one operation from one resolved value (CLAUDE.md)."""
    return NAMES[ULTRA] if mode is not None and mode == pricing.book_for_arm(ultra_arm).mode else NAMES[""]


def choosable(ultra_selectable: bool) -> tuple[str, ...]:
    """What a settings form may post for the default product: `""` — back to the box's own — always,
    and a product only on a box that serves it (`Settings.ultra_selectable`). The console's door and
    the operator's both read this, so neither is the way around the other."""
    return ("", *ARM_OF) if ultra_selectable else ("",)


@dataclass(frozen=True)
class Choice:
    """The arm a review runs on — `None` for the shipped seats — and whether its installation asked for
    ultra and got something else: the box is not serving ultra, so `arm` is the box's default and the
    review's own comment says so (`comment/summary.py`, `c.ultra_off`). "Got something else", and not
    "the switch is off": on a box whose own default already IS the product — an arm a book of the
    product's mode prices — the installation got what it chose, and a comment saying otherwise would be
    false above the very review it describes."""
    arm: Optional[str]
    ultra_off: bool = False


def product_arms(ultra_arm: str) -> dict[str, str]:
    """The arm each choosable product reviews on, on a box whose diffox ultra runs `ultra_arm` (`Settings.ultra_arm`).

    THE ONE PLACE A PRODUCT BECOMES AN ARM. `choose` selects by it; the handler names the product and bases a command's
    review by it; the worker's key gate (`handler._arms_served`) and the judgment-seat refusal
    (`settings._refuse_a_seat_an_arm_overrules`) search its values. While `ARM_OF` was read directly the edition's arm was
    a code constant, and a gate that read the constant beside a choice that read the setting would demand the keys of one
    arm and serve another."""
    return {**ARM_OF, ULTRA: ultra_arm}


def _known(product: str) -> str:
    """`product`, or a refusal that names it: one sentence for the stored choice and the command alike."""
    if product not in ARM_OF:
        raise ValueError(f"{product!r} is not a product; it is one of {', '.join(ARM_OF)}")
    return product


def refusal(*, command: Optional[str], mapped: Optional[str], ultra_selectable: bool) -> Optional[str]:
    """Why this pull request's COMMAND cannot be honoured here, or `None` — it can, or there is none.

    ASKED BEFORE `choose` AND BEFORE ANYTHING IS FILED, CLONED OR LABELLED: a refusal is one reply line and
    nothing else, and a command that got as far as a `reviews` row would leave one behind that says
    "running" for good.

    THE MAPPING FIRST, as in the precedence: a repository the operator mapped is a benchmark fork or this
    product's own, and its reviews do not change arm per comment whatever the box serves.

    NOT THE FALLBACK A STANDING DEFAULT GETS (`Choice.ultra_off`). That keeps every pull request of an
    installation reviewed while the switch is off; this is one person asking for one review, and a cheaper
    one in its place is not what they asked for."""
    if command is None:
        return None
    _known(command)
    if mapped is not None:
        return REFUSED_MAPPED
    if not ultra_selectable:
        return REFUSED_UNAVAILABLE
    return None


def choose(*, mapped: Optional[str], default_product: Optional[str], box_default: Optional[str],
           ultra_selectable: bool, ultra_arm: str, command: Optional[str] = None) -> Choice:
    """The precedence above, for one review. `mapped` is the operator's arm for this repository or
    `None`; `default_product` is the installation's column as stored; `box_default` is
    `Settings.default_arm`; `ultra_selectable` is the box's switch; `ultra_arm` is the arm the box runs diffox
    ultra on (`Settings.ultra_arm`), REQUIRED — a default here would be the arm a caller forgot to pass, reviewed
    and charged as the product while the box serves another; `command` is the product the pull request's own
    comment named, or `None`.

    A REFUSED COMMAND IS NOT THIS FUNCTION'S TO ANSWER, AND IT SAYS SO LOUDLY. `refusal` decides it, before a
    row exists; a caller that skipped the question and came here would otherwise be handed the mapped arm or
    the box's default — a review nobody asked for, under a command that asked for another.

    A STORED PRODUCT THIS MODULE DOES NOT KNOW IS REFUSED, not read as "chose nothing": the column's
    CHECK keeps one out, and a row that carried one anyway would otherwise be reviewed — and charged —
    as a product its customer did not pick."""
    if default_product is not None:
        _known(default_product)
    if refusal(command=command, mapped=mapped, ultra_selectable=ultra_selectable) is not None:
        raise ValueError(
            f"a command for {command!r} is refused here and was asked for an arm anyway; `refusal` is "
            "asked first, and a refused command runs nothing")
    arms = product_arms(ultra_arm)
    if mapped is not None:
        return Choice(mapped)
    if command is not None:
        return Choice(arms[command])
    if default_product is None:
        return Choice(box_default)
    if not ultra_selectable:
        # NOT SERVED HERE, so the box's default runs — which is a fallback only if that default is another
        # PRODUCT. Which product an arm is, is asked of the book that prices it (`pricing.book_for_arm`), not of
        # its name: the benchmark's twin of the ultra arm is ultra under another name, and one list of "the arms
        # that are ultra" is the one the charge already reads. BY THE BOOK'S MODE, NOT THE BOOK: diffox ultra has
        # more than one book (`pricing.ULTRA`, `pricing.ULTRA_LOOK`), and a box whose default is either ultra arm gives the
        # installation that chose ultra the ultra product, whichever arm the setting names.
        chosen = pricing.book_for_arm(arms[default_product])
        return Choice(box_default, ultra_off=pricing.book_for_arm(box_default).mode != chosen.mode)
    return Choice(arms[default_product])


def diffox_default(box_default: Optional[str]) -> Optional[str]:
    """Explicit diffox keeps a normal-priced box default, or uses diffox's own arm (`DIFFOX_ARM`). It used the shipped seats
    until 2026-10-23, which are on the gateway, and the privacy page names Anthropic alone."""
    return DIFFOX_ARM if pricing.book_for_arm(box_default).mode != pricing.NORMAL.mode else box_default
