# tests/service/test_a_lost_stage_ledger_is_a_partial_bill.py
"""A stage whose attempt ledger cannot be taken costs `llm_calls` its rows — and the
review's total has to say so.

The gap is in `handler._take_stage_calls`. The swallow itself is
deliberate and its reason is in the function's docstring: all three call sites sit in
front of `post`, where raising returns the delivery to `pending` and buys the whole
review a second time. What was missing is the RECORD. Rows that never arrive are calls
that were made and billed by the vendor, so the review's total reads SMALLER than it was
— which is exactly what a review whose stage never ran looks like, the separation
`CLAUDE.md` calls this repository's most expensive defect class.

`bill.partial` is the answer that already existed: `reviews.partial` is a column the
console, the panel and `metrics.totals` all read as "this total is a floor, not a sum".
"""
from __future__ import annotations

import json
import pathlib

from diffox.service import handler
from diffox.service.bill import Bill, CallLog, LateLedger

#: A REAL ROW, off disk — the same file the sibling ledger suite reads, so what a healthy
#: stage hands over here has the shape production writes rather than the shape this test
#: imagined. `CLAUDE.md`: a fixture must be verified against a real artifact.
_ROWS = json.loads((pathlib.Path(__file__).parent / "llm_call_rows.json")
                   .read_text(encoding="utf-8"))
_OK = next(r for r in _ROWS if r["outcome"] == "ok")


class _Healthy:
    """A stage client that keeps its ledger, like both of today's do."""

    usage = [dict(_OK)]


class _Ledgerless:
    """A client whose `usage` RAISES `AttributeError` from its property.

    The ledger is THERE and could not be read. One exception carries both this and the
    client that never had a `usage` at all (`_NoLedger`), which is why the seam asks the
    CLASS rather than the instance before it writes the line.
    """

    @property
    def usage(self):
        raise AttributeError("the ledger is behind a closed door")


class _NoLedger:
    """The other half of that exception: an object with no `usage` anywhere."""


class _Unreadable:
    """A ledger that raises on iteration: the rows exist and cannot be copied."""

    class _Rows:
        def __iter__(self):
            raise RuntimeError("the ledger is gone")

    usage = _Rows()


def test_a_healthy_stage_takes_its_rows_and_leaves_the_bill_whole() -> None:
    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _Healthy(), stage="titles", bill=bill)
    # THE ROW ITSELF, not how many: a seam that took the wrong dict would count the same.
    assert calls.rows() == [_OK]
    assert bill.partial is False, "the control: nothing was lost, so nothing is a floor"


def test_a_client_with_no_ledger_makes_the_total_a_floor() -> None:
    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _NoLedger(), stage="titles", bill=bill)
    assert calls.rows() == []
    assert bill.partial is True
    assert bill.as_usage()["stages_partial"] is True, "and it reaches the usage document"


def test_an_unreadable_ledger_is_not_journalled_as_a_missing_one(capsys) -> None:
    """Both arrive as `AttributeError` and the line has to separate them, because the two
    send a reader to different places: one to a client that keeps no ledger, one to a
    property that raised. The `AttributeError`'s own text is not that separation — a
    property is free to raise with any message, and `_Ledgerless` raises with one that
    names no attribute at all."""
    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _Ledgerless(), stage="titles", bill=bill)
    kept = capsys.readouterr().err
    handler._take_stage_calls(CallLog(), _NoLedger(), stage="titles", bill=Bill())
    absent = capsys.readouterr().err

    assert "keeps a `usage` ledger that could not be read" in kept
    assert "keeps no `usage` ledger" in absent
    # THE POSITIVE CONTROL for the pair: each line must be wrong about the other case.
    assert "keeps no `usage` ledger" not in kept
    assert bill.partial is True, "and both are still a floor"


def test_a_ledger_that_cannot_be_read_makes_the_total_a_floor() -> None:
    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _Unreadable(), stage="suggestions", bill=bill)
    assert calls.rows() == []
    assert bill.partial is True


def test_a_late_ledger_whose_copy_fails_still_delivers_what_lands_after() -> None:
    """`Bill.partial`'s note, held here rather than in its prose: the loss is not always
    every row. `LateLedger.take` arms the ledger BEFORE it copies, so a copy that fails
    loses the rows already there while a row that lands afterwards still reaches the late
    writer — and the bill is a floor either way, because some of the stage is missing."""
    ledger = LateLedger([_OK])
    list.append(ledger, 42)  # past the override: a row `dict()` cannot copy
    written: list = []
    calls, bill = CallLog(late=written.append), Bill()
    handler._take_stage_calls(calls, type("_Client", (), {"usage": ledger})(),
                              stage="titles", bill=bill)
    assert calls.rows() == [], "the rows before the failed copy are lost"
    assert bill.partial is True
    ledger.append(dict(_OK))
    assert written == [_OK], "and the row that landed after it was still delivered"


def test_the_loss_returns_rather_than_raises_and_still_journals(capsys) -> None:
    """The half that must NOT change. This seam is what the three call sites in front of
    `post` rely on — raising there returns the delivery to `pending` and buys the review
    a second time — so the function returns, and the journal still names the stage
    beside the record. A journal line and a record are two different things, not one."""
    calls, bill = CallLog(), Bill()
    handler._take_stage_calls(calls, _Unreadable(), stage="translation", bill=bill)
    said = capsys.readouterr().err
    assert "translation" in said and "llm_calls" in said
    assert "floor" in said
