"""The book as a product's identity: which product an arm is, and the tag a settlement writes and a reader reads back.

IT WAS THE PRICE BOOK — five regions and one promise, `price >= cost` everywhere — until nothing was charged (cleanup 8d
of the own-key program, 2026-12-02). The prices left with the charge; what every reader of a product still asks of a book
is held here: `book_for_arm`'s answer for every arm, `book_for` refusing a mode it has no book for, and `book_from_tag`
reading every tag production holds — the books deleted with the charge included — back to the product it names.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from diffox import pricing
from diffox.service import products


def test_the_look_s_arms_are_their_own_books_and_every_other_arm_is_normal():
    """`book_for_arm` looks an arm up by its exact name. The look's two arms have books of their own (`LOOK`,
    `ULTRA_LOOK`); every other arm is diffox's (`NORMAL`)."""
    from diffox.arms import ARMS

    own = {"look": pricing.LOOK, "look-ultra": pricing.ULTRA_LOOK}
    assert set(own) <= set(ARMS), "FLOOR: every arm named here is one the loop below reaches"
    for arm in ARMS:
        assert pricing.book_for_arm(arm) is own.get(arm, pricing.NORMAL), arm


def test_no_arm_is_the_default_arms_book_and_an_unknown_arm_is_refused():
    """No arm is `Config()` untouched, which is the look since 2026-11-24, so a review on no arm is tagged by the book of
    the arm a review naming none runs (`arms.DEFAULT`); a name that is not an arm is a caller's defect."""
    from diffox import arms

    assert pricing.book_for_arm(None) is pricing.book_for_arm(arms.DEFAULT)
    assert pricing.book_for_arm(arms.DEFAULT) is not pricing.NORMAL, "POSITIVE CONTROL: the default arm has a book of its own"
    with pytest.raises(pricing.UnknownPriceMode):
        pricing.book_for_arm("no-such-arm")


def test_an_arm_the_registry_names_is_its_own_book(monkeypatch):
    """The mechanism the registry feeds, on two arms of this test's own."""
    from diffox import arms

    own = pricing.PriceBook(mode="armtest", version="t1")
    monkeypatch.setitem(pricing.BOOKS, "armtest", own)
    for probe in ("probe-with-a-book", "probe-without-one"):
        monkeypatch.setitem(arms.ARMS, probe, dict(arms.ARMS["look"]))
    monkeypatch.setitem(pricing.ARM_BOOKS, "probe-with-a-book", "armtest")
    assert pricing.book_for_arm("probe-with-a-book") is own
    assert pricing.book_for_arm("probe-without-one") is pricing.NORMAL


def test_every_arm_that_names_a_book_is_an_arm_and_every_book_it_names_exists():
    """The gate and the value it selects search the same set: a book keyed on a renamed arm would record that arm's reviews
    as diffox's and say nothing."""
    from diffox.arms import ARMS
    assert set(pricing.ARM_BOOKS) <= set(ARMS), sorted(set(pricing.ARM_BOOKS) - set(ARMS))
    assert set(pricing.ARM_BOOKS.values()) <= set(pricing.BOOKS)


def test_a_book_is_a_mode_and_a_version_and_nothing_of_a_price():
    """THE PRICE LEFT THE BOOK (cleanup 8d): no floor, cap, base, slope or typical price is left to read, and the tag is
    `<version>/<mode>` as `reviews.price_version` holds it."""
    for book in (*pricing.BOOKS.values(), pricing.ASK, pricing.SCAN, pricing.ULTRA_SCAN):
        assert book.tag == f"{book.version}/{book.mode}"
        for gone in ("floor", "cap", "base", "slope", "typical", "warn_price"):
            assert not hasattr(book, gone), (book, gone)
    for gone in ("charge", "true_cost", "above_the_cap", "at_cost", "low_balance_at", "kept_share", "IN_FORCE",
                 "nothing_under", "WAIVERS", "OWN_KEY_WAIVER", "RELEASE_WAIVER", "PRO", "LITE", "ULTRA_LEAN"):
        assert not hasattr(pricing, gone), gone
    assert hasattr(pricing, "book_for_arm"), "control: the scan reads the module it means"


def test_no_privacy_choice_is_the_NORMAL_book():
    assert pricing.book_for(None) is pricing.BOOKS["normal"] is pricing.NORMAL


def test_an_UNKNOWN_mode_is_refused_not_read_as_normal():
    with pytest.raises(pricing.UnknownPriceMode):
        pricing.book_for("sekret")
    with pytest.raises(pricing.UnknownPriceMode):
        pricing.book_for("pro")


def test_every_tag_production_holds_reads_back_to_its_product():
    """🔴 THE REAL REGRESSION RISK OF DELETING BOOKS. Rows keep their tag forever, and `products.review_product` names a stored
    review's product off it — so a tag of a book deleted with the charge (`2026-10a/pro`, the lite book's `2026-10f/normal`,
    the ultra-lean book's `2026-10f/ultra`) must still read as the product it was, and one whose mode has no book as diffox,
    never raise."""
    assert set(pricing.BOOKS) == {"normal", "ultra", pricing.LOOK.tag, pricing.ULTRA_LOOK.tag}
    diffox, ultra = products.NAMES[""], products.NAMES[products.ULTRA]
    cases = {
        pricing.NORMAL.tag: diffox, pricing.LOOK.tag: diffox, f"{pricing.LOOK.tag}/unmeasured": diffox,
        pricing.ULTRA.tag: ultra, pricing.ULTRA_LOOK.tag: ultra, f"{pricing.ULTRA_LOOK.tag}/unmeasured": ultra,
        "2026-10f/normal": diffox, "2026-10f/normal/unmeasured": diffox, "2026-09e/normal": diffox,
        "2026-10f/ultra": ultra, "2026-10b/ultra": ultra, "2026-11a/ultra": ultra,
        "2026-10a/pro": diffox, "2026-09b/private": diffox, None: diffox, "": diffox, "garbage": diffox,
    }
    for tag, product in cases.items():
        assert products.review_product(tag) == product, tag
    assert pricing.book_from_tag("2026-10a/pro") is None and pricing.book_from_tag("2026-09b/private") is None
    assert pricing.book_from_tag("2026-10f/ultra") is pricing.ULTRA, "an older ultra row reads back the ultra book"
    assert pricing.book_from_tag(pricing.LOOK.tag) is pricing.LOOK, "a book's own tag names that book first"


def test_a_tag_says_when_nobody_measured_the_cost():
    """`tag_for` is the one derivation of what a settlement writes: the book's tag, and `/unmeasured` after it only for a cost
    nobody measured — a measured zero is a measurement."""
    assert pricing.tag_for(Decimal("0.12"), pricing.LOOK) == pricing.LOOK.tag
    assert pricing.tag_for(Decimal("0"), pricing.LOOK) == pricing.LOOK.tag
    assert pricing.tag_for(0.0, pricing.LOOK) == pricing.LOOK.tag
    assert pricing.tag_for(None, pricing.LOOK) == f"{pricing.LOOK.tag}/unmeasured"


def test_no_source_writes_a_ledger_row():
    """NOTHING IS CHARGED (cleanup 8d of the own-key program), so nothing the product runs writes `balance_events`: no
    settlement, no refund, no credit, no transfer. The rows production holds stay and are read (Müşteri › Ödemeler); this
    scans every source and box read for a statement that writes one. CONTROL: the same scan finds the write the tests'
    own ledger helper makes, so a silent scan is not a scan that cannot see."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    writes = re.compile(r"\b(insert\s+into|update|delete\s+from)\s+balance_events\b", re.IGNORECASE)
    sources = [*sorted((root / "src" / "diffox").rglob("*.py")), *sorted((root / "src" / "diffox").rglob("*.sql")),
               *sorted((root / "site" / "src").rglob("*.py")),
               *sorted((root / "tools").glob("*.py")), *sorted((root / "tools").glob("*.sql"))]
    assert len(sources) > 200, "floor: the scan read the product's sources"
    found = [str(path.relative_to(root)) for path in sources if writes.search(path.read_text(encoding="utf-8"))]
    assert found == [], found
    assert writes.search((root / "tests" / "service" / "ledger_before.py").read_text(encoding="utf-8")), \
        "control: the scan sees a ledger write where one is"


def test_the_console_s_jobs_are_tagged_apart_from_a_review_and_by_their_product():
    """A question and a code scan keep modes of their own, so their tags never read as a review's product, and a code scan's
    book is its repository's product's (`code_scan_store.queue` refuses any other product)."""
    assert pricing.ASK.mode == "ask" and pricing.ASK.version == pricing.LOOK.version
    assert pricing.SCAN_BOOKS == {pricing.LOOK.mode: pricing.SCAN, pricing.ULTRA_LOOK.mode: pricing.ULTRA_SCAN}
    assert pricing.SCAN.version == pricing.LOOK.version and pricing.ULTRA_SCAN.version == pricing.ULTRA_LOOK.version
    for job in (pricing.ASK, pricing.SCAN, pricing.ULTRA_SCAN):
        assert job.tag not in pricing.BOOKS and pricing.book_from_tag(job.tag) is None, job
