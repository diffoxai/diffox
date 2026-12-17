# tests/fix/test_synth.py
#
# ⚠️ NOT `test_gate.py`-style bare names: `tests/` has no `__init__.py`, so pytest imports
# every test file as a TOP-LEVEL module named after its basename. See
# `tests/fix/test_patch_gate.py`'s header for the run this cost.
"""Synthesising the replacement a ```suggestion``` block offers.

WHAT THESE TESTS ARE REALLY DEFENDING is the relationship between two things that look
like the same text and are not: `anchor.existing_code` is what the FINDER re-emitted, and
what a suggestion block replaces is the reader's lines `start_line..end_line`. Measured
over 25,369 stored anchored findings, those agree on line count in 99.94% of cases — so
the 0.06% is refused deterministically, before anybody is charged for a model call.
"""
from __future__ import annotations

import threading
import time

import pytest

from diffox.fix import synth


def _row(**over) -> dict:
    row = {
        "id": "abc123",
        "file": "src/a.py",
        "claim": "The retry loop never sleeps, so a failing endpoint is hammered.",
        "fix": "Sleep with exponential backoff between attempts.",
        "anchor": {"existing_code": "    for i in range(3):\n        call()",
                   "start_line": 10, "end_line": 11, "method": "exact"},
    }
    row.update(over)
    return row


class _Client:
    """Records what it was asked, answers what it was told to."""

    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.calls = answer, raises, []

    def complete_structured(self, *, system, user, schema, model=None, effort=None):
        self.calls.append({"system": system, "user": user, "schema": schema})
        if self.raises is not None:
            raise self.raises
        return self.answer


# --- the free half: who never reaches the paid stage ------------------------------

def test_an_unanchored_finding_is_refused_without_a_model_call():
    # ⚠️ ASSERTS THE REASON, NOT THE TRUTHINESS. The first version of this test said
    # `assert synth.eligible(row)` and SURVIVED deleting the guard it names: an
    # unanchored row is also non-exact, so the list was non-empty either way and the
    # test passed while testing nothing. CLAUDE.md: a test must assert the thing it
    # names. And the phrase it looks for is DISCRIMINATING: the second version asserted
    # `"unanchored" in reasons[0]` and survived the same deletion, because the method
    # reason reads "the anchor is unanchored and not exact" and contains the word too.
    # The early return is asserted as well — an unanchored finding has nothing else
    # worth saying about it.
    reasons = synth.eligible(_row(anchor={"existing_code": "x", "start_line": 0,
                                          "end_line": 0, "method": "unanchored"}))
    assert len(reasons) == 1 and "no lines to attach" in reasons[0], reasons


def test_a_fuzzy_anchor_is_refused_because_the_file_may_not_say_what_we_read():
    reasons = synth.eligible(_row(anchor={"existing_code": "    for i in range(3):",
                                          "start_line": 10, "end_line": 10,
                                          "method": "fuzzy"}))
    assert any("fuzzy" in r for r in reasons), reasons


def test_a_span_longer_than_the_snippet_is_refused():
    # 🔴 THE ONE THE MEASUREMENT BOUGHT. Two lines of `existing_code` against a THREE
    # line span: a suggestion would replace all three and silently delete the line
    # nobody showed us. 14 stored findings in 25,369 look exactly like this.
    reasons = synth.eligible(_row(anchor={"existing_code": "    a()\n    b()",
                                          "start_line": 10, "end_line": 12,
                                          "method": "exact"}))
    assert any("3 lines" in r and "2" in r for r in reasons), reasons


def test_a_finding_with_no_fix_text_is_refused():
    assert synth.eligible(_row(fix="   "))


def test_the_good_row_is_eligible():
    # Positive control: without this the three refusals above pass on a function that
    # refuses everything.
    assert synth.eligible(_row()) == []


def test_an_ineligible_row_never_reaches_the_client():
    client = _Client(answer={"replacement": "whatever"})
    out = synth.patches_for([_row(fix="")], client=client)
    assert client.calls == []
    assert out[0].attempted is False
    assert out[0].refused


# --- the paid half ----------------------------------------------------------------

def test_an_accepted_patch_comes_back_as_a_replacement():
    client = _Client(answer={"replacement": "    for i in range(3):\n        retry()"})
    out = synth.patches_for([_row()], client=client)
    assert out[0].replacement == "    for i in range(3):\n        retry()"
    assert out[0].refused == ()
    assert out[0].attempted is True


def test_the_client_is_asked_about_the_anchored_slice_and_the_fix():
    client = _Client(answer={"replacement": "    pass"})
    synth.patches_for([_row()], client=client)
    user = client.calls[0]["user"]
    assert "for i in range(3):" in user
    assert "exponential backoff" in user


def test_a_client_that_raises_becomes_an_envelope_and_not_an_exception():
    client = _Client(raises=RuntimeError("502"))
    out = synth.patches_for([_row()], client=client)
    assert out[0].error and "502" in out[0].error
    assert out[0].replacement is None
    assert out[0].attempted is True


def test_an_answer_that_is_not_a_mapping_is_an_envelope_too():
    out = synth.patches_for([_row()], client=_Client(answer="just a string"))
    assert out[0].error and out[0].replacement is None


def test_a_gated_patch_keeps_the_text_that_was_refused():
    # CLAUDE.md: a gate change is settled by REPLAYING stored answers at $0. Storing the
    # reason and throwing the text away made the first paid translate run un-replayable.
    client = _Client(answer={"replacement": "    for i in range(3):\n        call()"})
    out = synth.patches_for([_row()], client=client)
    assert out[0].replacement is None
    assert out[0].raw == "    for i in range(3):\n        call()"
    assert any("identical" in r for r in out[0].refused), out[0].refused


@pytest.mark.parametrize("answer", ["", "   ", "\n  \n"])
def test_an_EMPTY_answer_is_the_MODELS_DECLINE_and_not_a_gate_refusal(answer):
    """🔴 ONE SENTENCE WAS COVERING TWO EVENTS, AND IT IS THE SECOND-LARGEST BUCKET.

    `_SYSTEM` ends "if the fix cannot be made within these lines alone, answer with an
    empty string" — so an empty answer is the decline channel THIS MODULE HANDED the
    model. It was being passed to `gate.check`, which called it "the patch is empty:
    deleting the lines may be right, but an empty block is a change the reader never
    saw": a sentence about a dangerous patch, recorded against a model that did as it
    was told.

    Measured in production 2026-09-12 over the findings the stage looked at: 23.6% ended
    here, second only to the 53.7% that got a button — and 61.8% of those
    are anchored to a SINGLE line, which is the shape of a fix that cannot fit rather
    than of a model misbehaving. The reader sees the same thing either way; whoever reads
    the record to decide whether widening the anchor is worth anything does not.

    `error_type` STAYS `None`: this is a refusal and not an envelope, which is what
    `test_a_patch_that_simply_failed_the_gate_has_no_error_type` fixes for the gate's own
    endings and what keeps a judgement out of the error taxonomy.
    """
    out = synth.patches_for([_row()], client=_Client({"replacement": answer}))
    assert out[0].replacement is None
    assert out[0].attempted is True and out[0].error_type is None
    assert any("declined" in r for r in out[0].refused), out[0].refused


def test_the_decline_does_not_BORROW_THE_GATES_WORDING_because_the_record_joins_on_it():
    """🔴 THE PREFIX IS A JOIN KEY, WHICH IS WHY REWORDING THE GATE WOULD NOT DO.

    `publish.suggestions_for` records `"; ".join(patch.refused)` and
    `records.record_fix_outcomes` writes that string into `findings.fix_refused`, so the
    FIRST reason is what a `LIKE 'the patch is empty%'` reads. 356 rows already on disk
    carry that prefix. A decline that reused it would be indistinguishable from them from
    the day it shipped — which is the whole defect this split exists to end, recreated one
    level down.
    """
    out = synth.patches_for([_row()], client=_Client({"replacement": ""}))
    assert len(out[0].refused) == 1, out[0].refused
    assert not out[0].refused[0].startswith("the patch is empty"), out[0].refused


class _OneIsSlow:
    """Answers everybody quickly except the FIRST caller, who waits to be released.

    A REAL WAIT AND NOT A SCRIPTED CLOCK. The test this replaced drove the deadline with
    `iter([0.0, 0.0, 0.0, 99.0, ...])`, which encoded the ORDER the sequential
    implementation happened to read the clock in — so it asserted the implementation
    rather than the behaviour, and it could not survive the calls being started together.
    """

    def __init__(self, answer, release):
        self.answer, self.release, self.calls = answer, release, []
        self._lock = threading.Lock()

    def complete_structured(self, *, system, user, schema, model=None, effort=None):
        with self._lock:
            mine = len(self.calls)
            self.calls.append(user)
        if mine == 0:
            self.release.wait(timeout=30)
        return self.answer


def test_ONE_SLOW_CALL_COSTS_ONE_BUTTON_AND_NOT_ALL_OF_THEM():
    """🔴 THE PRODUCTION FAILURE OF 2026-09-01, AS AN ASSERTION.

    One mechanical call streamed for 593s. Sequentially it blocked the queue behind it,
    so the reader waited ten minutes AND every finding after it was skipped by the
    deadline — `errored=4 errors={'RuntimeError': 1}` in the journal, where the gap
    between `errored` and the sum of `errors` counts findings never asked about at all.

    Started together, the slow one is the only casualty.
    """
    release = threading.Event()
    client = _OneIsSlow({"replacement": "    ok()"}, release)
    try:
        out = synth.patches_for([_row(), _row(), _row()], client=client, deadline_s=0.4)
    finally:
        release.set()

    assert len(out) == 3, out
    slow = [patch for patch in out if patch.error_type == "Deadline"]
    assert len(slow) == 1, [patch.error for patch in out]
    assert "still being asked about" in slow[0].error, slow[0].error
    # THE WHOLE CHANGE: sequentially this count was 0.
    assert sum(1 for patch in out if patch.replacement == "    ok()") == 2, out


def test_all_three_were_actually_ASKED_which_is_what_sequential_could_not_do():
    """THE CONTROL FOR THE TEST ABOVE. Two buttons could also come from a run that never
    started the slow call at all; what makes this the fix rather than a reordering is
    that every eligible finding REACHED the client."""
    release = threading.Event()
    client = _OneIsSlow({"replacement": "    ok()"}, release)
    try:
        synth.patches_for([_row(), _row(), _row()], client=client, deadline_s=0.4)
    finally:
        release.set()

    assert len(client.calls) == 3, client.calls


def test_no_deadline_means_every_answer_is_waited_for():
    """`deadline_s=None` is a real third state and not "zero": a caller that passes it is
    asking for every answer however long it takes, and a batch that abandoned work nobody
    put a clock on would be inventing a ceiling."""
    release = threading.Event()
    release.set()
    client = _OneIsSlow({"replacement": "    ok()"}, release)

    out = synth.patches_for([_row(), _row()], client=client, deadline_s=None)

    assert all(patch.replacement == "    ok()" for patch in out), out


@pytest.mark.parametrize("answer", [{}, {"replacement": None}, {"replacement": 7}])
def test_a_missing_or_non_string_replacement_is_refused_not_returned(answer):
    out = synth.patches_for([_row()], client=_Client(answer=answer))
    assert out[0].replacement is None and (out[0].refused or out[0].error)


def test_an_envelope_names_the_EXCEPTION_TYPE_separately():
    """🔴 THE FUNNEL COULD NOT TELL "WE CUT IT OFF" FROM "THE MODEL REFUSED".

    Measured 2026-08-30: three consecutive production runs each carried `errored=1`, and
    the button offer rate fell from 78.6% to about 17% — but the record counted errors
    without naming them, so whether the 25s per-call ceiling was cutting real work or the
    endpoint was refusing could not be read back. Tuning the ceiling on that record would
    have been changing a dial to fix a cause nobody had established.

    THE TYPE AND NOT THE MESSAGE. `worker._describe` refuses an unvetted exception message
    because it can name a host, a user or a password; a class name carries none of that
    and is exactly what that function does allow.
    """
    out = synth.patches_for([_row()], client=_Client(raises=TimeoutError("too slow")))
    assert out[0].error_type == "TimeoutError"
    assert out[0].error and "too slow" in out[0].error


def test_a_patch_that_simply_failed_the_gate_has_no_error_type():
    # `refused` and `errored` are different outcomes and the type belongs only to the
    # second. A refusal that carried one would inflate the error taxonomy with judgements.
    out = synth.patches_for([_row()], client=_Client({"replacement": ""}))
    assert out[0].refused and out[0].error_type is None


def test_a_patch_stays_with_ITS_OWN_row_when_the_answers_arrive_out_of_order():
    """ORDER IS THE CONTRACT — "one `Patch` per row, in order" — and threads finish in
    whatever order the endpoint answers. A patch that drifted one row over would attach a
    replacement to somebody else's anchor, which is the worst ending this stage has: a
    button that edits the wrong code.

    🔴 THE FIRST VERSION OF THIS TEST WAS VACUOUS AND PASSED. It marked the middle row
    with `_row(fingerprint="bbbbbb")` and slowed the call whose prompt contained that
    string — but `_user` does not render the fingerprint, so nothing was ever slow, the
    answers came back in order, and the assertion could not have failed. Caught by asking
    `_user` what it renders rather than by the suite. The marker is `file`, which the
    prompt does carry, and the two controls below are what keep it honest: one that the
    marker reaches the prompt, one that the middle row really did answer LAST.
    """
    rows = [_row(file="src/a.py"), _row(file="src/b.py"), _row(file="src/c.py")]
    assert "src/b.py" in synth._user(rows[1]), (
        "the marker this test slows on never reaches the prompt: nothing would be slow")

    class _SlowForB:
        """Answers the MIDDLE row last, however early it was asked. `done` records
        COMPLETION order — recording at entry would log the order calls started, which is
        the one thing this test must not assert on."""

        def __init__(self):
            self.done = []
            self._lock = threading.Lock()

        def complete_structured(self, *, system, user, schema, model=None, effort=None):
            which = "b" if "src/b.py" in user else ("a" if "src/a.py" in user else "c")
            if which == "b":
                time.sleep(0.25)
            with self._lock:
                self.done.append(which)
            return {"replacement": f"    ok_{which}()"}

    client = _SlowForB()
    out = synth.patches_for(rows, client=client, deadline_s=5.0)

    assert client.done[-1] == "b", (
        f"the middle row was not the last to answer, so ordering was never stressed: "
        f"{client.done}")
    assert [patch.replacement for patch in out] == [
        "    ok_a()", "    ok_b()", "    ok_c()"], [patch.replacement for patch in out]


def test_a_raise_from_the_GATE_is_reported_as_itself_and_not_as_a_deadline(monkeypatch):
    """`anchored_slice` and `gate.check` used to sit OUTSIDE the try. A raise from either
    killed the thread with the row's slot still `None`, and the post-join fill loop then
    called it a DEADLINE — with `deadline_s=None` that rendered as
    "deadline: Nones for the batch was spent", a sentence blaming a clock nobody set for
    a crash, and filing the real cause under the wrong name in the error taxonomy.

    It also broke the module's stated contract: `patches_for` "raises nothing", and
    sequentially a `gate.check` raise propagated straight out of it.
    """
    def _explodes(code, candidate):
        raise ValueError("the gate could not read this anchor")

    monkeypatch.setattr(synth.gate, "check", _explodes)

    out = synth.patches_for([_row()], client=_Client({"replacement": "    ok()"}),
                            deadline_s=None)

    assert len(out) == 1
    assert out[0].error_type == "ValueError", out[0]
    assert "the gate could not read this anchor" in out[0].error, out[0].error
    # THE WORD THAT WAS WRONG, asserted by name: a reader sent to a clock by this
    # message would be looking for a timing problem that did not happen.
    assert "deadline" not in (out[0].error or ""), out[0].error


def test_patches_for_RAISES_NOTHING_even_when_the_row_cannot_be_sliced(monkeypatch):
    """The contract in the docstring, asserted rather than left in prose.

    THE TWO HOLES WERE AT DIFFERENT DEPTHS and both are closed here. `eligible` reads the
    anchor in the MAIN thread before anything is submitted — a raise there escaped
    `patches_for` entirely — and `_answer` reads it again inside the worker, where a
    raise used to leave the slot `None` and be mislabelled a deadline.

    REFUSED AND NOT ERRORED: an anchor that cannot be read is discovered for free, before
    the client is touched, so it belongs beside the other anchor rules rather than in the
    error taxonomy. A `client.calls` of zero is what says the money was never spent."""
    def _explodes(row):
        raise KeyError("anchor")

    monkeypatch.setattr(synth, "anchored_slice", _explodes)
    client = _Client({"replacement": "    ok()"})

    out = synth.patches_for([_row(), _row()], client=client, deadline_s=5.0)

    assert len(out) == 2, out
    assert all(patch.error_type is None for patch in out), out
    assert all(patch.refused for patch in out), out
    assert client.calls == [], "a row whose anchor could not be read was still paid for"


@pytest.mark.parametrize("anchor", [
    "src/a.py:10-11",                                   # a string where a mapping goes
    {"existing_code": "    x()", "start_line": "10", "end_line": "11",
     "method": "exact"},                                # line numbers as strings
    {"existing_code": ["    x()"], "start_line": 10, "end_line": 11,
     "method": "exact"},                                # code as a list
])
def test_a_BADLY_TYPED_anchor_is_refused_and_never_raises(anchor):
    """🔴 A REVIEW THE MODEL HAD ALREADY BEEN PAID FOR, FAILED BY ONE FIELD'S TYPE.

    `anchored_slice` is defensive about a field being ABSENT and nothing was defensive
    about it being the WRONG TYPE. Every shape below comes out of a model's structured
    output by way of the capture file, and each one used to raise out of `eligible` —
    past `patches_for` ("raises nothing"), past `suggestions_for`, past `_suggest`, whose
    docstring says an exception there returns the delivery to `pending` and BUYS THE
    REVIEW TWICE.

    Refused rather than errored: nothing was spent discovering it.
    """
    reasons = synth.eligible(_row(anchor=anchor))

    assert reasons, "a malformed anchor was declared eligible for a paid call"
    assert all(isinstance(reason, str) for reason in reasons), reasons


def test_and_a_GOOD_anchor_is_still_eligible():
    """The control. A refusal path that swallowed everything would satisfy the test above
    while refusing every finding in production — no buttons, ever, and the funnel would
    read as a gate doing its job."""
    assert synth.eligible(_row()) == [], synth.eligible(_row())
