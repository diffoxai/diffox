"""Which product a piece of work ran as, and the tag its row records. Pure: no I/O, no clock, no DB.

THIS WAS THE PRICE BOOK, AND IT IS THE PRODUCT'S IDENTITY NOW (cleanup 8d of the own-key program, 2026-12-02). Every
account's work runs on its own Anthropic key and diffox charges nothing, so the prices — the floors, the caps, the
multipliers, the pass-through arm, the payment share and the low-balance window — left with the charge they computed. What
stays is what the rest of the service still asks of a book:

- ITS MODE, which is how an arm is a product: `book_for_arm(arm).mode` tells diffox (`normal`) from diffox ultra (`ultra`)
  in the hosted service's products and settings, the handler, the console and the code scan's queue;
- ITS TAG, `<version>/<mode>`, which a settlement still writes to `reviews.price_version` (and a console question's or
  a code scan's row to its own), and which the hosted service reads a stored review's product back from
  (`book_from_tag`). The rows priced while diffox charged keep their tags; a tag of a book no longer here is read by
  its mode, as it always was.

The name `pricing` and the class's name are kept: renaming them would touch every reader of a product for no change in
what it answers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional, Union


class UnknownPriceMode(KeyError):
    """A mode, or an arm, with no book. Refused rather than read as diffox's: `CLAUDE.md`, the gate and the value it selects
    search the same set."""


@dataclass(frozen=True)
class PriceBook:
    """A product's IDENTITY, not a price (cleanup 8d): its `mode` (`normal` is diffox, `ultra` diffox ultra, and the console's
    jobs have modes of their own) and the `version` its rows were tagged under when diffox still charged."""
    mode: str
    version: str

    @property
    def tag(self) -> str:
        """What `reviews.price_version` records: which book, which mode."""
        return f"{self.version}/{self.mode}"


#: THE TAG OF A PIECE OF WORK NOBODY COULD MEASURE carries this third part (`tag_for`), as it did while such work was charged
#: a typical price: the row still says that its cost was not read.
UNMEASURED = "unmeasured"


def tag_for(cost_usd: Union[float, Decimal, str, None], book: PriceBook) -> str:
    """What a settlement writes to `price_version` for work `book`'s product ran: the book's tag, and `/unmeasured` after it
    when nobody measured the work's cost (`cost_usd` is `None`). ONE DERIVATION for a review and the console's two jobs."""
    return book.tag if cost_usd is not None else f"{book.tag}/{UNMEASURED}"


@dataclass(frozen=True)
class Charge:
    """What a settlement answers: the tag it wrote (`tag_for`) and WHAT THE WORK COST.

    `cost` is the review's whole cost as the settlement wrote it to the row's `dollars`, or `None` where that is not the
    whole cost — a stage nobody priced, a bill closed early — or nobody measured it. A review's pull request prints that
    very figure (`comment/summary._money`) rather than a second reading of the bill. Nothing is charged (cleanup 8d), so
    there is no amount; the name is the settlement's, kept for its readers. Not part of equality."""
    tag: str
    cost: Optional[Decimal] = field(default=None, compare=False)


# THE BOOKS, as identities. `NORMAL` and `ULTRA` are what a tag of a book no longer here is read by (`_by_mode`): every
# diffox row of an earlier version is `normal` and every diffox ultra row `ultra`. `LOOK` and `ULTRA_LOOK` are the tags the
# look's two arms write today (`ARM_BOOKS`). The versions are the ones each book was priced under, so a row written now
# reads exactly as one written the day before nothing was charged.
NORMAL = PriceBook(mode="normal", version="2026-10c")
ULTRA = PriceBook(mode="ultra", version="2026-10c")
LOOK = PriceBook(mode="normal", version="2026-11b")
ULTRA_LOOK = PriceBook(mode="ultra", version="2026-11b")


#: Every book, by mode — and the look's two by their own tags. A lookup BY MODE reads only a key that is its book's mode
#: (`_by_mode`), so `LOOK`, which is diffox's beside `NORMAL`, is never answered for the word `normal`. A mode that is not
#: a key here has no book: `book_for` refuses it and `book_from_tag` answers `None` for a tag of it.
BOOKS: dict[str, PriceBook] = {"normal": NORMAL, "ultra": ULTRA, LOOK.tag: LOOK, ULTRA_LOOK.tag: ULTRA_LOOK}

#: The arms (`diffox.arms.ARMS`) with a book of their own, and which. An arm left out is diffox's (`NORMAL`).
ARM_BOOKS: dict[str, str] = {"look": LOOK.tag, "look-ultra": ULTRA_LOOK.tag}

# THE CONSOLE'S JOBS, each under a mode of its own so their tags stay apart from a review's (`console_questions.price_version`,
# `code_scans.price_version`), and the version of the review book their product follows. NOT IN `BOOKS`: no review is
# tagged by them.
ASK = PriceBook(mode="ask", version=LOOK.version)
SCAN = PriceBook(mode="scan", version=LOOK.version)
ULTRA_SCAN = PriceBook(mode="ultra_scan", version=ULTRA_LOOK.version)
#: The code scan's book by the repository's product, the review book's mode (`look.scan.SEATS` is keyed alike): the set
#: the hosted service's code scan queue refuses any other product by.
SCAN_BOOKS: dict[str, PriceBook] = {LOOK.mode: SCAN, ULTRA_LOOK.mode: ULTRA_SCAN}


def _by_mode(word: str) -> Optional[PriceBook]:
    """The book `BOOKS` holds under `word` when `word` is that book's MODE, else `None` — the one reading of "a book by
    its mode" for `book_for` and `book_from_tag`, so neither answers a book for a key that is not a mode (`LOOK`'s tag)."""
    book = BOOKS.get(word)
    return book if book is not None and book.mode == word else None


def book_for(privacy: Optional[str]) -> PriceBook:
    """The book of a mode, `normal` for `None`; a mode with no book is refused (`UnknownPriceMode`)."""
    key = "normal" if privacy is None else privacy
    book = _by_mode(key)
    if book is None:
        raise UnknownPriceMode(
            f"{privacy!r} is not a mode with a book; the modes with a book are "
            f"{sorted(word for word in BOOKS if _by_mode(word) is not None)}")
    return book


def book_for_arm(arm: Optional[str]) -> PriceBook:
    """The book of the product a review on `arm` runs as: its own when `ARM_BOOKS` names one, diffox's otherwise, and for
    `None` — no arm — the book of the arm a review that names none runs (`arms.DEFAULT`).

    AN ARM THAT IS NOT ONE IS REFUSED, not read as diffox's: the service validates the arm at startup
    (`settings._arm_repos`), so a name that reaches here unknown is a caller's defect, and a review recorded as the wrong
    product is the kind of error that leaves no trace.
    """
    from diffox.arms import ARMS, DEFAULT  # noqa: PLC0415 - pure, and the registry is the arms' own

    if arm is None:
        return book_for_arm(DEFAULT)
    if arm not in ARMS:
        raise UnknownPriceMode(f"{arm!r} is not an arm; the arms are {sorted(ARMS)}")
    return BOOKS[ARM_BOOKS.get(arm, "normal")]


def book_from_tag(tag: Optional[str]) -> Optional[PriceBook]:
    """The book a `reviews.price_version` names, or `None` for a row that carries no tag.

    The format is `<version>/<mode>` with an optional `/unmeasured`, `PriceBook.tag` and `tag_for` are what write it, and
    this is what reads it — a caller splitting the string itself would be a second copy of a format this module owns.

    A TAG THAT IS A BOOK'S OWN NAMES THAT BOOK, matched first; ANY OTHER IS READ BY ITS MODE, which is how a row tagged by a
    book no longer here — every version priced before the look's, and the books deleted with the charge — still says its
    product. A TAG NAMING A MODE WITH NO BOOK ANSWERS `None` RATHER THAN GUESSING.
    """
    if not tag:
        return None
    parts = tag.split("/")
    if len(parts) < 2:
        return None
    own = next((book for book in BOOKS.values() if book.tag == f"{parts[0]}/{parts[1]}"), None)
    return own if own is not None else _by_mode(parts[1])
