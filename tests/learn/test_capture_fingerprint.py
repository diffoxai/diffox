# tests/learn/test_capture_fingerprint.py
"""Every captured row carries the cross-run identity, or explicitly carries none.

`finding_id` is content-addressed on `(file, claim, existing_code)` and is correct
for what it does — within-run uniqueness, hard-fail on collision in
`govern/manifest.py`. It is useless for outcomes, because it hashes `claim`, which
is model prose: the same defect found on two different days gets two different ids,
so a dismissal recorded on Monday would never be found again on Tuesday.

So the row carries BOTH: `finding_id` unchanged, and `fingerprint` beside it.

The `None` case is deliberate rather than defensive. A finding whose anchor never
resolved cannot be identified across runs by any means, and inventing an id for it
would attach one unanchored finding's history to the next. `learn/outcome.py`
raises on an empty anchor for exactly that reason; the capture writer is the layer
that turns the raise into a recorded absence, because a capture must never drop a
row — the negatives are the whole point of the file.
"""
import json

from diffox.learn.capture import CaptureRecord, capture_review
from diffox.learn.outcome import Outcome, finding_fingerprint
from diffox.models import Anchor, Category, Finding, ReviewOutput, Severity


def _finding(*, anchor, claim="the retry loop never terminates", cat=Category.CORRECTNESS):
    return Finding(
        file="m.py",
        line=3,
        claim=claim,
        failure_scenario="a 500 keeps attempts at 0",
        severity=Severity.HIGH,
        category=cat,
        id="fid-1",
        anchor=anchor,
    )


def test_the_row_carries_a_fingerprint_beside_the_finding_id(tmp_path):
    f = _finding(anchor=Anchor(existing_code="while True:\n    retry()"))
    out = ReviewOutput(findings=[f], all_findings=[f], summary="", risk_score=0.0)
    path = tmp_path / "capture.jsonl"

    capture_review("r1", out, str(path))
    row = json.loads(path.read_text(encoding="utf-8").strip())

    assert row["finding_id"] == "fid-1"
    assert row["fingerprint"] == finding_fingerprint("m.py", "while True:", Category.CORRECTNESS)
    assert row["fingerprint"] != row["finding_id"]


def test_two_runs_that_word_the_claim_differently_share_a_fingerprint(tmp_path):
    """The defect this whole module exists to fix."""
    anchor = Anchor(existing_code="while True:\n    retry()")
    monday = _finding(anchor=anchor, claim="the retry loop never terminates")
    tuesday = _finding(anchor=anchor, claim="unbounded retry: `attempts` is never incremented")

    rows = []
    for review_id, finding in (("r1", monday), ("r2", tuesday)):
        path = tmp_path / f"{review_id}.jsonl"
        capture_review(review_id, ReviewOutput(findings=[finding], all_findings=[finding],
                                               summary="", risk_score=0.0), str(path))
        rows.append(json.loads(path.read_text(encoding="utf-8").strip()))

    assert rows[0]["fingerprint"] == rows[1]["fingerprint"]


def test_an_unanchored_finding_records_a_null_fingerprint_rather_than_being_dropped(tmp_path):
    f = _finding(anchor=None)
    out = ReviewOutput(findings=[], all_findings=[f], summary="", risk_score=0.0)
    path = tmp_path / "capture.jsonl"

    written = capture_review("r1", out, str(path))
    row = json.loads(path.read_text(encoding="utf-8").strip())

    assert written == 1, "a capture must never drop a row — the negatives are the point"
    assert row["fingerprint"] is None
    assert row["published"] is False


def test_an_empty_anchor_string_is_also_a_null_fingerprint(tmp_path):
    f = _finding(anchor=Anchor(existing_code="   \n  "))
    out = ReviewOutput(findings=[f], all_findings=[f], summary="", risk_score=0.0)
    path = tmp_path / "capture.jsonl"

    capture_review("r1", out, str(path))

    assert json.loads(path.read_text(encoding="utf-8").strip())["fingerprint"] is None


def test_outcome_serialises_as_its_string_value(tmp_path):
    """A consumer of the JSONL must not need to import our enum."""
    rec = CaptureRecord(
        review_id="r1", finding_id="f1", finding={}, trace=[], published=True,
        fingerprint="fp1", outcome=Outcome.ALREADY_FIXED,
    )

    assert rec.outcome.value == "already_fixed"
    assert json.dumps({"o": rec.outcome}) == '{"o": "already_fixed"}'


def test_outcome_still_defaults_to_none(tmp_path):
    """Nothing writes an outcome at review time — it is filled in later, by the
    labeler or by a human. The default must stay the absence, not a guess."""
    rec = CaptureRecord(review_id="r1", finding_id="f1", finding={}, trace=[], published=True)

    assert rec.outcome is None
    assert rec.fingerprint is None


def test_outcome_keeps_its_positional_slot():
    """New fields are APPENDED, never inserted.

    The first revision put `fingerprint` between `published` and `outcome`, so a
    caller passing `outcome` positionally bound it to `fingerprint` instead and
    silently lost the outcome.
    """
    rec = CaptureRecord("r1", "f1", {}, [], True, Outcome.WONT_FIX)

    assert rec.outcome is Outcome.WONT_FIX
    assert rec.fingerprint is None
