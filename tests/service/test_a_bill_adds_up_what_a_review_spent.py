"""The `Bill` a review carries: what every stage cost, and what nobody could price.

PURE, so these tests need no database and no clock. The bill exists because the row used
to hold only the engine's `usage.json` while four more model calls were made after it —
so the property under test is that a total is either the sum of everything KNOWN or
`None`, and never a zero standing in for a measurement nobody took.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from diffox.service.bill import Bill


def test_an_EMPTY_bill_has_no_total_and_it_is_not_zero():
    bill = Bill()
    assert bill.total() is None, "nothing was priced, and $0.00 is a different claim"
    assert bill.unpriced == ()
    assert bill.as_usage() == {"stages": {}}


def test_one_priced_stage_is_the_total():
    bill = Bill()
    bill.add("engine", 0.0426, 20)
    assert bill.total() == Decimal("0.0426")
    assert bill.unpriced == ()


def test_a_stage_that_ran_and_could_NOT_be_priced_leaves_the_total_alone_and_is_NAMED():
    bill = Bill()
    bill.add("engine", 0.0426, 20)
    bill.add("translation", None, 1)

    assert bill.total() == Decimal("0.0426"), "an unpriced stage adds nothing, not zero"
    assert bill.unpriced == ("translation",)
    assert bill.as_usage() == {
        "stages": {"engine": {"dollars": 0.0426, "calls": 20},
                   "translation": {"dollars": None, "calls": 1}},
    }


def test_a_bill_where_NOTHING_could_be_priced_totals_None():
    bill = Bill()
    bill.add("engine", None, 20)
    bill.add("titles", None, 1)
    assert bill.total() is None
    assert bill.unpriced == ("engine", "titles")


def test_the_same_stage_added_twice_ADDS_UP_rather_than_replacing():
    bill = Bill()
    bill.add("suggestions", 0.01, 2)
    bill.add("suggestions", 0.02, 3)
    assert bill.total() == Decimal("0.03")
    assert bill.as_usage()["stages"]["suggestions"] == {"dollars": 0.03, "calls": 5}


def test_an_unpriced_contribution_does_not_erase_a_priced_one_on_the_same_stage():
    bill = Bill()
    bill.add("suggestions", 0.01, 2)
    bill.add("suggestions", None, 1)
    assert bill.total() == Decimal("0.01")
    assert bill.unpriced == (), "one call was priced; the stage has a floor under it"
    assert bill.as_usage()["stages"]["suggestions"] == {"dollars": 0.01, "calls": 3}


def test_a_stage_name_nobody_declared_is_REFUSED():
    bill = Bill()
    with pytest.raises(ValueError, match="reranking"):
        bill.add("reranking", 0.01, 1)
    assert bill.as_usage() == {"stages": {}}, "a refused stage writes nothing"


def test_the_stage_roster_is_the_one_the_record_reads():
    # `fixed` JOINED ON 2026-11-02: the redrawn comment's check of the earlier findings whose lines changed (spec
    # 2026-11-02, R4), a model call a review makes inside `DIFFOX_COMMENT_V2_REPOS`.
    assert Bill.STAGES == ("engine", "translation", "titles", "suggestions", "summary", "fixed")


def test_floats_are_added_as_DECIMALS_so_the_cent_carries_no_binary_noise():
    bill = Bill()
    bill.add("engine", 0.1, 1)
    bill.add("titles", 0.2, 1)
    assert bill.total() == Decimal("0.3"), (
        "0.1 + 0.2 in binary floating point is 0.30000000000000004, and that difference "
        "reaches a ledger column")


def test_calls_with_no_measurement_stay_None():
    bill = Bill()
    bill.add("engine", 0.0426, None)
    assert bill.as_usage()["stages"]["engine"] == {"dollars": 0.0426, "calls": None}


def test_a_PARTIAL_bill_says_so_in_the_usage_it_writes():
    bill = Bill()
    bill.add("engine", 0.0426, 20)
    assert "stages_partial" not in bill.as_usage(), (
        "a complete bill must not carry the flag at all; an always-present false would "
        "make the crash path unreadable from the row")
    bill.partial = True
    assert bill.as_usage()["stages_partial"] is True


class _WatchesTheLock(dict):
    """A `_dollars` that records whether the bill's lock was held for every item read.

    DETERMINISTIC ON PURPOSE, and the alternative was not: a thread that calls `add` in a
    loop while another iterates reproduces `RuntimeError: dictionary changed size during
    iteration` only when the interpreter switches inside the reader's loop, which is a
    schedule and not an assertion — green on a fast machine with the lock removed. This
    dict answers the question the lock actually settles: was the READ inside it.
    """

    def __init__(self, lock, held, source):
        super().__init__(source)
        self._watch_lock = lock
        self._held = held

    def values(self):
        return self._watched(super().values())

    def items(self):
        return self._watched(super().items())

    def _watched(self, source):
        for item in source:
            self._held.append(self._watch_lock.locked())
            yield item


def test_every_reader_iterates_the_stages_UNDER_the_lock():
    """`total()`, `unpriced` and `as_usage()` all read a dict a live thread may still be
    writing: the handler's `finally` joins nothing — the reader stages are daemon threads
    — so the translator can be inside `add` while the bill is being read. An unguarded
    iteration raises inside that `finally` and loses the settlement."""
    bill = Bill()
    bill.add("engine", 0.043, 20)
    bill.add("translation", 0.0143, 1)
    held: list = []
    bill._dollars = _WatchesTheLock(bill._lock, held, bill._dollars)

    bill.total()
    assert held and all(held), "total() iterated without the lock"

    held.clear()
    assert bill.unpriced == ()
    assert held and all(held), "unpriced iterated without the lock"

    held.clear()
    bill.as_usage()
    assert held and all(held), "as_usage() iterated without the lock"


class _CountsAcquisitions:
    """The bill's lock, counting how many times it is entered."""

    def __init__(self, inner):
        self._inner = inner
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return self._inner.__enter__()

    def __exit__(self, *exc):
        return self._inner.__exit__(*exc)

    def locked(self):
        return self._inner.locked()


def test_as_usage_reads_BOTH_dicts_in_ONE_acquisition():
    """A stage added between a `_dollars` read and a `_calls` read would render with the
    other one's count. Two holds are two moments; this counts the holds."""
    bill = Bill()
    bill.add("engine", 0.043, 20)
    bill._lock = _CountsAcquisitions(bill._lock)

    usage = bill.as_usage()

    assert bill._lock.entered == 1, "the two dicts are snapshotted in one hold, not two"
    assert usage["stages"]["engine"] == {"dollars": 0.043, "calls": 20}
