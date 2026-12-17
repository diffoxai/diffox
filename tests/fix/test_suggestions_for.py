# tests/fix/test_suggestions_for.py
#
# ⚠️ NOT `test_publish.py`, which `tests/translate/` already owns. `tests/` has no
# `__init__.py`, so pytest imports every test file as a TOP-LEVEL module named after
# its basename, and two files with one name refuse the WHOLE run. This is the SECOND
# time it happened in one afternoon.
"""Which findings in a review get a button, and what the record says about the rest."""
from __future__ import annotations

import threading
import time

from diffox.fix import publish


def _cap(fid="abc123def456", published=True, **over):
    finding = {"file": "src/a.py", "claim": "c", "fix": "sleep between attempts",
               "anchor": {"existing_code": "    for i in range(3):\n        call()",
                          "start_line": 10, "end_line": 11, "method": "exact"}}
    finding.update(over)
    return {"fingerprint": fid, "published": published, "finding": finding}


class _Client:
    """🔴 IT CARRIES `dollars()` BECAUSE THE REAL CLIENT DOES.

    A fake that answers only the methods a test happens to call is how a contract goes
    unchecked — this repository lost production for an hour on 2026-08-29 to a
    `lambda *a, **k` that accepted a keyword the real function did not take. `dollars()`
    returns `Optional[float]` on `GeminiClient`, and `None` there means the run's bill is
    unknown rather than zero.
    """

    def __init__(self, answer=None, dollars=0.004):
        self.answer, self.calls, self._dollars = answer, [], dollars

    def complete_structured(self, *, system, user, schema, model=None, effort=None):
        self.calls.append(user)
        return self.answer

    def dollars(self):
        return self._dollars


_GOOD = {"replacement": "    for i in range(3):\n        retry(call)"}


def test_a_published_row_gets_a_suggestion_keyed_by_its_short_id():
    out = publish.suggestions_for([_cap()], client=_Client(_GOOD))
    assert out.by_id == {"abc123": "    for i in range(3):\n        retry(call)"}


def test_an_unpublished_row_is_never_asked_about():
    client = _Client(_GOOD)
    out = publish.suggestions_for([_cap(published=False)], client=client)
    assert client.calls == [] and out.by_id == {}


def test_only_bounds_the_spend_to_the_findings_being_shown():
    # The Actions capture ACCUMULATES across pushes: without this bound a review pays to
    # patch every finding the pull request ever produced, including ones nobody is
    # looking at. `translate/publish` carries the same bound for the same reason.
    client = _Client(_GOOD)
    out = publish.suggestions_for([_cap("aaaaaa111111"), _cap("bbbbbb222222")],
                                  client=client, only={"bbbbbb"})
    assert len(client.calls) == 1 and set(out.by_id) == {"bbbbbb"}


def test_two_published_rows_sharing_a_short_id_get_no_button_and_the_reason_says_so():
    """🔴 `by_id` is keyed by the six-character id and the last row wins, so two capture
    rows sharing one — the measured 4.05% collision (`learn/outcome.py`) — put the OTHER
    finding's replacement behind the shown finding's button: one click writes the twin's
    lines over this finding's anchor. The handler refuses the button for twins it can
    still see (`dupes`), but a twin the agent dial held is no longer in `diagnostics`
    while its capture row is still `published`. The consumer gates on the set it reads.
    """
    client = _Client(_GOOD)
    twins = [_cap("abcdef000001", claim="shown"), _cap("abcdef000002", claim="held")]
    out = publish.suggestions_for(twins, client=client, only={"abcdef"})
    assert out.by_id == {} and client.calls == [], "nobody is asked about either twin"
    assert "collision" in out.reasons.get("abcdef", "")


def test_no_client_asks_nothing_and_says_so():
    out = publish.suggestions_for([_cap()], client=None)
    assert out.by_id == {} and out.attempted == 0 and out.eligible == 1


def test_the_record_separates_refused_from_declined_from_errored_from_never_eligible():
    # 🔴 THE RULE THIS EXISTS FOR. An empty `by_id` is what a clean review, a dead client
    # and a repository of unanchored findings all look like from the outside.
    #
    # ALL FIVE OUTCOMES ARE IN THIS FIXTURE, and each was added the day its counter could
    # go wrong unseen: the errored row because "count every error as a refusal" is
    # invisible while that counter is never non-zero, and the DECLINED row on 2026-09-12
    # for the same reason one level down.
    #
    # ⚠️ AND THE GATE ROW USED TO BE A LIE. It answered `{"replacement": ""}` and was
    # labelled "refused by the gate" — which it was, until `synth` started naming an empty
    # answer as the model's own ending, at which point this fixture went on asserting
    # `refused == 1` about a row that no longer reached the gate at all. A fixture the
    # author imagined proves the author's idea of the flow. It now answers the anchored
    # slice VERBATIM, which is the one refusal `gate.check` makes with no prompt to
    # provoke it.
    #
    # 🔴 THE DISPATCH TAKES A LOCK, AND THE COMMENT HERE USED TO SAY IT DID NOT NEED ONE:
    # "which row gets which answer is not fixed — but exactly one row gets each". That is
    # false. `patches_for` runs these through `fanout`, whose `WORKERS` is more than one,
    # so the eligible rows are in flight together — and `append` being atomic does not
    # make `append`-then-`len` so: two workers can append and then read the SAME length,
    # which returns one answer twice and another never. (No count is written here on
    # purpose. `WORKERS` is `fanout`'s to choose and the race needs only two threads, so
    # a comment naming today's value would be a number that can be derived, pinned in
    # prose — and wrong the day it moves, about a claim that never depended on it.)
    # The counts asserted below would then be wrong — or, worse, right by
    # timing, which is the shape of a test that passes while covering nothing. `_OneIsSlow`
    # in `test_synth.py` already locks its fake for this reason.
    #
    # WHAT IS STILL NOT FIXED IS THE PAIRING: with the lock exactly one row gets each
    # answer, but WHICH row is still the thread pool's to decide. That is fine here —
    # these assertions are about counts — and
    # `test_a_patch_stays_with_ITS_OWN_row_when_the_answers_arrive_out_of_order` in
    # `test_synth.py` is where the pairing is pinned.
    lock = threading.Lock()
    identical = {"replacement": "    for i in range(3):\n        call()"}
    rows = [_cap("aaaaaa111111"),                       # accepted
            _cap("bbbbbb222222", fix="  "),             # never eligible: no fix
            _cap("cccccc333333"),                       # refused by the gate
            _cap("dddddd444444"),                       # declined by the model
            _cap("eeeeee555555")]                       # the client raises
    class _Mixed(_Client):
        def complete_structured(self, **kw):
            with lock:
                self.calls.append(kw["user"])
                nth = len(self.calls)
            if nth == 1:
                return _GOOD
            if nth == 2:
                return identical
            if nth == 3:
                return {"replacement": ""}
            raise RuntimeError("502 from the patch model")
    out = publish.suggestions_for(rows, client=_Mixed())
    assert (out.eligible, out.attempted, len(out.by_id)) == (4, 4, 1)
    assert (out.refused, out.declined, out.errored) == (1, 1, 1)


def test_a_DECLINE_is_COUNTED_APART_from_a_gate_refusal():
    """🔴 THE FUNNEL WAS REPRODUCING THE DEFECT ITS OWN DOCSTRING IS ABOUT.

    `Suggestions` exists because "an empty `by_id` is byte-identical for a review whose
    findings were all unanchored, a client that could not be built, and a gate that
    refused everything" — and then `refused` went on counting two endings as one: a model
    declining through the channel `_SYSTEM` gave it, and a patch the gate judged unsafe.
    In production on 2026-09-12 the first was 23.6% of the findings and the second a
    handful of them, so the conflated number was ~98% the thing it was not named for.

    BOTH HALVES, BECAUSE EITHER ALONE SURVIVES A RENAME. A test asserting only
    `declined == 1` passes if `refused` is simply renamed; one asserting only
    `refused == 1` passes if declines are still swept into it. The gate's half is the
    positive control — an identical patch is the one refusal that needs no prompt to
    provoke.

    AND THE SENTENCE STILL HAS TO LAND. `reasons` is what `record_fix_outcomes` writes
    into `findings.fix_refused`; a decline counted but not described would leave the
    durable record saying less than the funnel does.
    """
    declined = publish.suggestions_for([_cap()], client=_Client({"replacement": ""}))
    assert (declined.declined, declined.refused) == (1, 0), declined
    assert "declined" in declined.reasons["abc123"], declined.reasons

    identical = {"replacement": "    for i in range(3):\n        call()"}
    gated = publish.suggestions_for([_cap()], client=_Client(identical))
    assert (gated.refused, gated.declined) == (1, 0), gated


def test_an_unanchored_finding_never_reaches_the_client():
    client = _Client(_GOOD)
    out = publish.suggestions_for(
        [_cap(anchor={"existing_code": "x", "start_line": 0, "end_line": 0,
                      "method": "unanchored"})], client=client)
    assert client.calls == [] and out.eligible == 0


def test_SECONDS_SUMS_THE_CALLS_AND_ELAPSED_TIMES_THE_STAGE():
    """🔴 THE TWO NUMBERS SEPARATED, AND WHY THE OLD TEST COULD NOT SEE IT.

    It drove a scripted `iter([0.0, 0.0, 1.5, 10.0, 12.25])` and asserted
    `out.seconds == 3.75`. Once the calls run at once that script no longer describes
    anything: the clock is read on the worker threads, so which reading each call gets is
    the SCHEDULER's answer, not the test's. It stayed green only because the fake client
    returned instantly and `Thread.start()` happened to let each worker finish before the
    next began — give the same fake a 10ms body and the identical script yields a
    different number.

    NOT `>= 0.0` EITHER, which elapsed monotonic time can never violate — the exact shape
    of one of the two tests here that were green and asserted nothing. What names a number
    now is the sleep: two calls of 0.2s each SUM to ~0.4 while the stage ELAPSES ~0.2,
    and that gap is the whole reason the second field exists. `DEADLINE_S` is a wall-clock
    ceiling and names the funnel as the evidence to revise it from; against `seconds` an
    operator would read double. (`MECHANICAL_TIMEOUT_MS` stood beside it here as a second
    wall-clock ceiling and is not one — it is httpx's per-read gap.)
    """
    class _Slow(_Client):
        def complete_structured(self, **kw):
            time.sleep(0.2)
            return super().complete_structured(**kw)

    out = publish.suggestions_for([_cap("aaaaaa111111"), _cap("bbbbbb222222")],
                                  client=_Slow(_GOOD), deadline_s=None)

    assert out.seconds >= 0.4, out.seconds
    assert out.elapsed_s is not None and out.elapsed_s < out.seconds, (
        f"elapsed {out.elapsed_s} did not come in under the sum {out.seconds}: the calls "
        f"did not overlap, so this test proved nothing about the two fields")


def test_the_record_says_what_the_stage_COST():
    """🔴 THE FUNNEL COUNTED EVERYTHING BUT THE MONEY.

    It recorded eligible/attempted/offered/refused/errored/seconds, and the cost of the
    stage was published as an ESTIMATE — "about $0.02 a review", derived from
    translation's measured per-finding price. This repository does not let an estimate
    stand in for a number: `CLAUDE.md` requires a cost figure to name the tier and the
    vendor that produced it, and the client already prices its own calls.
    """
    out = publish.suggestions_for([_cap()], client=_Client(_GOOD, dollars=0.004))
    assert out.dollars == 0.004


def test_a_stage_nobody_asked_about_has_NO_cost_and_not_a_zero():
    # `0.0` is a measurement: the calls were made and were free. `None` is the absence of
    # one. A review with no client made no calls and cannot be said to have cost nothing.
    out = publish.suggestions_for([_cap()], client=None)
    assert out.dollars is None


def test_an_unpriceable_run_records_None_rather_than_a_number():
    """`GeminiClient.dollars()` answers `None` when any cache entry did not report a
    token count — its own docstring refuses to under-bill silently. That `None` must
    survive into the record rather than becoming a `0.0` on the way."""
    out = publish.suggestions_for([_cap()], client=_Client(_GOOD, dollars=None))
    assert out.dollars is None
    assert out.attempted == 1, "the calls still happened; only the price is unknown"


def test_the_record_counts_error_CAUSES_and_not_just_errors():
    """🔴 `errored=1` THREE TIMES IN A ROW AND NOBODY COULD SAY WHY.

    Measured 2026-08-30 in production: three consecutive runs each errored once and the
    button offer rate fell from 78.6% to about 17%, with `seconds` sitting at the 25s
    per-call ceiling. Whether that ceiling was cutting real work or the endpoint was
    refusing was unanswerable from the record — so the only way to act was to guess at a
    dial, which is the mistake this repository names most often.

    A COUNTER AND NOT A LIST, because what a taxonomy needs is how often, and a list of
    identical strings is a log line pretending to be a measurement.
    """
    class _Boom(_Client):
        def complete_structured(self, **kw):
            self.calls.append(kw["user"])
            raise TimeoutError("too slow") if len(self.calls) < 3 else ValueError("nope")

    out = publish.suggestions_for(
        [_cap("aaaaaa111111"), _cap("bbbbbb222222"), _cap("cccccc333333")],
        client=_Boom())
    assert out.errored == 3
    assert out.errors == {"TimeoutError": 2, "ValueError": 1}


def test_a_clean_run_has_an_EMPTY_taxonomy_and_not_a_missing_one():
    # `{}` is a measurement: calls were made and none failed. It is not the same as a
    # stage nobody ran, which carries `attempted == 0` beside it.
    out = publish.suggestions_for([_cap()], client=_Client(_GOOD))
    assert out.errored == 0 and out.errors == {}


def test_a_price_we_CANNOT_KNOW_is_None_and_not_a_low_number():
    """🔴 THE RECORD WHOSE ENTIRE JOB IS THE BILL, SILENTLY SHORT.

    A call abandoned at the deadline is still running: the gateway bills it, and its usage
    row lands in the client MINUTES after `suggestions_for` has read `dollars()`. Summing
    the rows that happened to arrive publishes a figure short by exactly the largest
    call — on precisely the runs that motivated making this stage concurrent.

    `CLAUDE.md`: a missing measurement is recorded as `None`, never as `0` or as whatever
    partial number is to hand.
    """
    release = threading.Event()

    class _OneHangs(_Client):
        def __init__(self, answer):
            super().__init__(answer)
            self._lock = threading.Lock()

        def complete_structured(self, **kw):
            with self._lock:
                mine = len(self.calls)
            if mine == 0:
                release.wait(timeout=30)
            return super().complete_structured(**kw)

    try:
        out = publish.suggestions_for(
            [_cap("aaaaaa111111"), _cap("bbbbbb222222"), _cap("cccccc333333")],
            client=_OneHangs(_GOOD), deadline_s=0.4)
    finally:
        release.set()

    assert out.dollars is None, (
        f"a stage that abandoned a call in flight published {out.dollars} as its price")


def test_and_a_price_we_CAN_know_is_still_a_number():
    """THE CONTROL. `dollars=None` on every run would satisfy the test above and take the
    stage's cost out of the record entirely — the defect the field was added to fix."""
    out = publish.suggestions_for([_cap("aaaaaa111111")], client=_Client(_GOOD))

    assert out.dollars == 0.004, out.dollars
