"""A fixed-check call the deadline abandoned still reaches `llm_calls`, and the bill that missed it says it is a floor.

🔴 IT WAS MONEY NO RECORD HELD. `fixed.ask` stops waiting at `fixed.DEADLINE_S` and does not
cut a call in flight, so the call ends later and is billed. Its row landed on a client nobody read again, and the stage's
price had been read without it: `reviews.dollars`, and the cost on the pull request, were a floor that said it was the
whole. `handler._ask_fixed` does what `_suggester` does for the same shape — a ledger that keeps late rows, installed
before the batch — and marks the bill a floor when any call came late (`Answer.late`), so the comment prints no cost
(`records.settle_price`: only a whole bill's).
"""
from __future__ import annotations

import json
import pathlib

from diffox.fanout import DONE, RAISED, SKIPPED, UNFINISHED, Ran
from diffox.service import fixed, handler
from diffox.service.bill import Bill, CallLog, LateLedger
from tests.service.test_the_fixed_check import _fan, _q

_ROWS = json.loads((pathlib.Path(__file__).parent / "llm_call_rows.json").read_text(encoding="utf-8"))
#: REAL ROWS, off disk (`test_call_ledger.py` says where they came from).
_OK = next(r for r in _ROWS if r["outcome"] == "ok")
_STILL = {"evidence": "e", "verdict": "still_present", "reason": ""}


class _Client:
    """A reader-seat client as `_ask_fixed` reads one: a `usage` ledger, already holding the answered call's row, and
    `dollars()` over it, as `LLMClient.dollars` totals its rows' `cost`."""

    def __init__(self):
        self.usage = [dict(_OK)]

    def dollars(self):
        return sum(row["cost"] for row in self.usage)


def test_a_late_call_is_told_apart_from_a_dead_one_and_from_one_never_started():
    """Only a call still RUNNING is billed after the stage: a call that raised ended, and one never started cost nothing."""
    qs = [_q(comment_id=n) for n in (1, 2, 3, 4)]
    got = fixed.ask(qs, client=object(), lang="en", fan_out=_fan([
        Ran(state=UNFINISHED), Ran(state=RAISED, error="APIError: 529"), Ran(state=SKIPPED), Ran(state=DONE, value=_STILL)]))
    assert [a.late for a in got] == [True, False, False, False]
    assert [a.answered for a in got] == [False, False, False, True], "control: a late call is still not an answer"


def test_a_late_call_writes_its_own_row_when_it_ends_and_the_bill_says_floor():
    client, written, bill = _Client(), [], Bill()
    answers, dollars = handler._ask_fixed([_q(comment_id=1), _q(comment_id=2)], client=client,
                                          calls=CallLog(late=written.append), bill=bill, lang="en",
                                          fan_out=_fan([Ran(state=DONE, value=_STILL), Ran(state=UNFINISHED)]))
    assert isinstance(client.usage, LateLedger), "installed before the batch, as `_suggester` installs its own"
    client.usage.append(dict(_OK))                  # the abandoned call ends now
    assert written == [_OK], "its row reaches llm_calls on its own"
    assert bill.partial is True, "the price was read before that call's row existed"
    assert dollars == _OK["cost"] and bill.as_usage()["stages"]["fixed"]["calls"] == 2
    assert [a.late for a in answers] == [False, True]


def test_a_batch_that_answered_in_time_leaves_the_bill_whole():
    """POSITIVE CONTROL for the floor: the same seam with every call back in time is a sum, not a floor."""
    client, written, bill = _Client(), [], Bill()
    handler._ask_fixed([_q(comment_id=1)], client=client, calls=CallLog(late=written.append), bill=bill, lang="en",
                       fan_out=_fan([Ran(state=DONE, value=_STILL)]))
    assert bill.partial is False and written == []
    assert bill.as_usage()["stages"]["fixed"] == {"dollars": float(_OK["cost"]), "calls": 1}


def test_a_client_whose_ledger_cannot_be_replaced_costs_the_late_rows_and_not_the_review(capsys):
    """In front of the post, where a raise sends the delivery back to `pending` and buys the review again: what is lost
    is said, and the answers stand."""
    class _Fixed(_Client):
        usage = property(lambda self: [dict(_OK)])  # readable, not replaceable

        def __init__(self):
            pass

    answers, _dollars = handler._ask_fixed([_q(comment_id=1)], client=_Fixed(), calls=CallLog(late=print), bill=Bill(),
                                           lang="en", fan_out=_fan([Ran(state=DONE, value=_STILL)]))
    assert [a.verdict for a in answers] == ["still_present"]
    assert "late rows" in capsys.readouterr().err
