"""A settled review records what it COST, and the row says cost, charge and book apart.

Three facts in three columns: `dollars` is what the models cost — the WHOLE review, every
stage of it — `charged_usd` is what the customer was charged, `price_version` is which
product's book ran it. A review was charged its PRICE here until nothing was charged
(cleanup 8d of the own-key program): `charged_usd` is a measured 0 since, no ledger line is
written, and a row charged before keeps its charge. A row from before the book has the last
two NULL and is not touched.

THE SETTLEMENT IS NOT WRITTEN BY `complete`. `complete` records that the engine ran, early,
as insurance against a crash; the bill is settled once from the finished bill, because three
more model calls are made after the engine and they are the review's cost too.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from diffox import pricing
from diffox.service import records
from diffox.service.bill import Bill
from diffox.service.records import _ReviewKey
from tests.service import ledger_before  # noqa: E402


def _install(conn, installation_id=42, *, balance=None):
    records.remember_installation(conn, installation_id, account_login="acme", account_id=7)
    if balance is not None:
        ledger_before.credit(conn, installation_id, balance)


def _row(conn, head="abc", installation_id=42):
    return records.remember_review(
        conn, _ReviewKey(installation_id=installation_id, repo="acme/api", pr=7, head_sha=head))


def _cols(conn, rid):
    return conn.execute(
        "SELECT dollars, charged_usd, price_version FROM reviews WHERE review_id = %s",
        (rid,)).fetchone()


def _engine_only(dollars, calls=20) -> Bill:
    bill = Bill()
    bill.add("engine", dollars, calls)
    return bill


def test_COMPLETE_records_the_engine_and_charges_NOTHING(db):
    _install(db, balance="5.00")
    rid = _row(db)

    got = records.complete(db, rid, {"dollars": 0.045, "seconds": 30})

    assert got is None, "completion is a record, not a price"
    dollars, charged, version = _cols(db, rid)
    assert float(dollars) == pytest.approx(0.045)
    assert charged is None and version is None, (
        "the price is settled from the WHOLE bill, and three stages have not run yet")
    assert ledger_before.balance(db, 42) == pytest.approx(5.00), "the ledger is untouched"
    assert db.execute("SELECT count(*) FROM balance_events WHERE kind = 'review'"
                      ).fetchone()[0] == 0


def test_SETTLE_records_the_COST_NO_CHARGE_and_the_BOOK(db):
    _install(db, balance="5.00")
    rid = _row(db)

    got = records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)

    dollars, charged, version = _cols(db, rid)
    assert float(dollars) == pytest.approx(0.20)
    assert Decimal(charged) == 0, "nothing is charged, a measured zero"
    assert version == pricing.BOOKS["normal"].tag
    assert got == pricing.Charge(pricing.BOOKS["normal"].tag, cost=Decimal("0.20"))

def test_the_row_carries_the_TOTAL_of_every_stage(db):
    _install(db, balance="5.00")
    rid = _row(db)
    bill = Bill()
    bill.add("engine", 0.20, 20)
    bill.add("translation", 0.0143, 1)
    bill.add("titles", 0.0074, 1)
    bill.add("suggestions", 0.0174, 3)

    got = records.settle_price(db, rid, bill, book=pricing.NORMAL)

    dollars, charged, _ = _cols(db, rid)
    assert Decimal(str(dollars)) == Decimal("0.2391") == got.cost, (
        "the engine alone was 0.20; the four stages are what the review cost")
    assert Decimal(charged) == 0

def test_SETTLE_writes_the_stage_breakdown_into_usage(db):
    _install(db, balance="5.00")
    rid = _row(db)
    records.complete(db, rid, {"dollars": 0.043, "usage": {"seconds": 12}})
    bill = Bill()
    bill.add("engine", 0.043, 20)
    bill.add("translation", None, 1)

    records.settle_price(db, rid, bill, book=pricing.NORMAL)

    usage = db.execute("SELECT usage FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert usage["stages"] == {"engine": {"dollars": 0.043, "calls": 20},
                               "translation": {"dollars": None, "calls": 1}}
    assert usage["seconds"] == 12, "the engine's own artifact is merged into, not replaced"
    assert "stages_partial" not in usage


def test_a_PARTIAL_bill_says_so_on_the_row(db):
    _install(db, balance="5.00")
    rid = _row(db)
    bill = _engine_only(0.043)
    bill.partial = True

    records.settle_price(db, rid, bill, book=pricing.NORMAL)

    usage = db.execute("SELECT usage FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert usage["stages_partial"] is True, (
        "the review crashed between the engine and the post; the total is a floor")


def test_the_ledger_takes_NOTHING(db):
    """A settlement wrote the price to the ledger until nothing was charged (cleanup 8d). CONTROL: the ledger read counts
    the account's own credit, so an untouched balance is this review's doing."""
    _install(db, balance="5.00")
    rid = _row(db)
    records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)

    assert ledger_before.balance(db, 42) == pytest.approx(5.00) and ledger_before.lines(db, 42) == 1
    assert db.execute("SELECT count(*) FROM balance_events WHERE review_id = %s", (rid,)).fetchone()[0] == 0

def test_an_UNMEASURED_review_is_settled_at_no_charge_and_the_row_says_why(db):
    """It paid its product's typical price until nothing was charged (cleanup 8d): the row's cost is NULL — nobody could
    measure it — and its tag says so."""
    _install(db, balance="5.00")
    rid = _row(db)
    records.complete(db, rid, records.unmeasured())

    got = records.settle_price(db, rid, _engine_only(None), book=pricing.NORMAL)

    dollars, charged, version = _cols(db, rid)
    assert dollars is None, "no stage could be priced and NULL is what that means"
    assert Decimal(charged) == 0 and got.cost is None
    assert version == f"{pricing.BOOKS['normal'].tag}/unmeasured"
    assert ledger_before.balance(db, 42) == pytest.approx(5.00)

def test_the_price_is_NOT_a_field_a_caller_may_pass(db):
    _install(db, balance="5.00")
    rid = _row(db)
    with pytest.raises(ValueError, match="charged_usd"):
        records.complete(db, rid, {"dollars": 0.045, "charged_usd": 0.01})
    with pytest.raises(ValueError, match="price_version"):
        records.complete(db, rid, {"dollars": 0.045, "price_version": "x"})


def test_privacy_is_GONE_from_both_SETTLE_and_COMPLETE():
    """The mode used to be a required keyword of `settle_price` and was never one of
    `complete`'s; now neither accepts it at all — the request path carries no privacy
    value for either to receive (`engine.engine_env` pins the same guard on the other
    end)."""
    with pytest.raises(TypeError):
        records.settle_price(object(), "rid", Bill(), privacy=None, book=pricing.NORMAL)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        records.complete(object(), "rid", {"dollars": 0.1}, privacy=None)  # type: ignore[call-arg]


def test_settling_twice_writes_no_ledger_line(db):
    _install(db, balance="5.00")
    rid = _row(db)
    records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)
    records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)
    assert ledger_before.balance(db, 42) == pytest.approx(5.00)
    assert db.execute("SELECT count(*) FROM balance_events WHERE review_id = %s", (rid,)
                      ).fetchone()[0] == 0

def test_a_SECOND_settlement_does_not_rewrite_a_charge_the_ledger_took_before(db):
    """🔴 THE ROW AND THE LEDGER SAID TWO DIFFERENT NUMBERS. The handler can settle twice with DIFFERENT bills — its
    `finally` closes a partial floor, then a retry closes the full total — and the row's charge was once rewritten while
    the ledger's stood. A review settled while diffox still charged has its ledger line, and the line is the charge: a
    settlement since cleanup 8d leaves its `charged_usd` and `price_version` as they are, writes what it COST, and says on
    the row that it settled again."""
    _install(db, balance="5.00")
    rid = _row(db)
    db.execute("UPDATE reviews SET charged_usd = 0.61, price_version = '2026-10c/normal' WHERE review_id = %s", (rid,))
    ledger_before.line(db, 42, "-0.61", kind="review", review_id=rid)

    richer = Bill()
    richer.add("engine", 0.25, 20)
    richer.add("translation", 0.010, 1)
    second = records.settle_price(db, rid, richer, book=pricing.LOOK)

    assert second.tag == "2026-10c/normal", "the tag the charge was taken under, not the book handed in"
    dollars, charged, version, usage = db.execute(
        "SELECT dollars, charged_usd, price_version, usage FROM reviews "
        "WHERE review_id = %s", (rid,)).fetchone()
    assert (Decimal(charged), version) == (Decimal("0.61"), "2026-10c/normal")
    assert Decimal(str(dollars)) == Decimal("0.26"), (
        "what the review COST is a record and the second pass knows more of it")
    assert usage["stages_resettled"] is True, (
        "the row has to explain why its cost and its charge do not agree")
    assert set(usage["stages"]) == {"engine", "translation"}
    ledger = db.execute(
        "SELECT amount_usd FROM balance_events WHERE review_id = %s", (rid,)).fetchall()
    assert [Decimal(r[0]) for r in ledger] == [Decimal("-0.61")], "the line written before stays, and no other joins it"

def test_a_SECOND_settlement_with_no_ledger_line_writes_the_truer_cost(db):
    """No ledger line exists, so nothing was taken: the second settlement writes the richer bill's cost, a charge of 0
    still, and nothing to explain."""
    _install(db)
    rid = _row(db)
    records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)

    richer = Bill()
    richer.add("engine", 0.25, 20)
    richer.add("translation", 0.010, 1)
    second = records.settle_price(db, rid, richer, book=pricing.NORMAL)

    assert second == pricing.Charge(pricing.NORMAL.tag, cost=Decimal("0.26"))
    dollars, charged, _v, usage = db.execute(
        "SELECT dollars, charged_usd, price_version, usage FROM reviews "
        "WHERE review_id = %s", (rid,)).fetchone()
    assert (Decimal(str(dollars)), Decimal(charged)) == (Decimal("0.26"), Decimal(0))
    assert "stages_resettled" not in usage, "nothing was anchored to, so nothing to explain"

def test_a_PARTIAL_flag_from_a_crashed_pass_does_NOT_survive_a_clean_one(db):
    """`||` only adds and overwrites. A `stages_partial` left by the handler's `finally`
    would have outlived the retry that settled a complete bill, and the row would go on
    calling a whole total a floor."""
    _install(db, balance="5.00")
    rid = _row(db)
    crashed = _engine_only(0.020)
    crashed.partial = True
    records.settle_price(db, rid, crashed, book=pricing.NORMAL)
    assert db.execute("SELECT usage FROM reviews WHERE review_id = %s", (rid,)
                      ).fetchone()[0]["stages_partial"] is True, "positive control"

    records.settle_price(db, rid, _engine_only(0.020), book=pricing.NORMAL)

    usage = db.execute("SELECT usage FROM reviews WHERE review_id = %s", (rid,)
                       ).fetchone()[0]
    assert "stages_partial" not in usage, (
        "the second bill was complete and says so; the flag is stated, never inherited")


def test_settling_a_row_that_does_not_exist_is_REFUSED(db):
    with pytest.raises(records.ReviewRowMissing):
        records.settle_price(db, "no-such-review", _engine_only(0.045), book=pricing.NORMAL)


def test_the_two_columns_exist_and_are_NULLABLE_with_no_default(db):
    rows = db.execute(
        "SELECT column_name, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'reviews' AND column_name IN ('charged_usd', 'price_version') "
        "ORDER BY column_name").fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("charged_usd", "YES", None), ("price_version", "YES", None)]


def test_the_settlement_hands_back_the_WHOLE_cost_or_none(db):
    """`Charge.cost` is what a review on its account's own key prints on its pull request (`summary._money`), so it is the
    row's `dollars` only when that is the whole cost. A stage nobody priced, or a bill the crash path
    closed early, leaves the row its floor and the answer `None`, so the comment prints no figure rather than a floor
    that reads as the whole of it."""
    _install(db, balance="5.00")
    whole = Bill()
    whole.add("engine", 0.20, 20)
    whole.add("translation", 0.0143, 1)
    unpriced = Bill()
    unpriced.add("engine", 0.20, 20)
    unpriced.add("translation", None, 1)
    early = _engine_only(0.20)
    early.partial = True
    for head, bill, expected in (("whole", whole, Decimal("0.2143")), ("unpriced", unpriced, None),
                                 ("early", early, None)):
        rid = _row(db, head=head)
        got = records.settle_price(db, rid, bill, book=pricing.NORMAL)
        dollars = _cols(db, rid)[0]
        # THE ROW KEEPS WHAT IT KNOWS EITHER WAY — the floor is a record — and only the answer the comment reads changes.
        assert dollars is not None and dollars > 0, (head, dollars)
        assert got.cost == expected, (head, got.cost)
        if expected is not None:
            assert got.cost == dollars, "the whole cost is the row's own figure, not a second reading"
