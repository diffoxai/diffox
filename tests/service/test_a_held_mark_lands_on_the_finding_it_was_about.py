"""A mark that says "the service kept this off the pull request" lands on the finding it kept off, and on no other.

`findings.held_by` was written per `(review_id, fingerprint)`. A fingerprint is a hash of file, the first line of the
anchor and category, so two findings on one line in one category carry ONE (`fingerprint.shared`, the reason
`join_keys` exists). While the agents dial held per diagnostic (until 2026-11-06), the twin that WAS posted inherited its
quiet neighbour's mark and `records.SHOWN_ON_PR` hid its comment from the customer's list and counts; the same statement
also reached the review's UNPUBLISHED rows of that fingerprint, whose own reason (`refuted`, `budget`) it overwrote. The
hold that stays decides per fingerprint (`handler._hold_declined_before`), so its mark agrees with posting by construction,
and these pin that agreement and the rows it must leave alone.
"""
from __future__ import annotations

import pytest

from diffox.service import handler, records
from diffox.service.identity import ReviewTarget

pytestmark = pytest.mark.usefixtures("_database_gate")

_FP, _OTHER = "9fbe35916507", "aaaaaaaaaaaa"
_LOUD = "Logic & Correctness"
#: An agent of the retired dial, whose `quiet:` marks rows written before 2026-11-06 still carry.
_QUIET = "Silent Failure Hunter"


def _install(db, iid):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')", (iid,))


def _review(db, iid, rid, *, pr=9):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
               "VALUES (%s, %s, 'acme/api', %s, %s, '{}'::jsonb, true)", (rid, iid, pr, f"head-{rid}"))


def _row(db, rid, fp, lens, *, severity="high", published=True, held_by=None, comment_id=None):
    """One finding row; answers its `seq`, the one thing that tells twins apart."""
    return db.execute(
        "INSERT INTO findings (review_id, fingerprint, lens, severity, published, held_by, comment_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING seq",
        (rid, fp, lens, severity, published, held_by, comment_id)).fetchone()[0]


def _diag(fp, lens, severity="ERROR"):
    return {"message": f"a claim by {lens}\n\n<!-- diffox:f={fp} -->", "severity": severity, "code": {"value": lens},
            "location": {"path": "a.py", "range": {"start": {"line": 3}}}}


def _held_by(db, rid):
    return dict(db.execute("SELECT seq, held_by FROM findings WHERE review_id = %s", (rid,)).fetchall())


def _shown(db, rid):
    """The rows the customer's list counts, by the SQL fragment every list is built from."""
    return {r[0] for r in db.execute(
        f"SELECT f.seq FROM findings f WHERE f.review_id = %s AND {records.SHOWN_ON_PR}", (rid,)).fetchall()}


# --- DECLINED ----------------------------------------------------------------------------------------------------
# `_hold_declined_before` decides PER FINGERPRINT: `shown` drops every diagnostic whose marker is declined. So the
# mark, which lands on every row of the fingerprint, agrees with posting for the rows posting saw. These pin that
# agreement and the two rows the fingerprint-wide statement reached that posting never decided.

def _declined_world(db, iid):
    _install(db, iid)
    _review(db, iid, f"old-{iid}", pr=7)
    _row(db, f"old-{iid}", _FP, _LOUD, comment_id=4001)
    _review(db, iid, f"new-{iid}", pr=9)
    return f"new-{iid}"


def _decline(db, monkeypatch, iid, rid, diags):
    monkeypatch.setattr(handler, "read_one_finding", lambda repo, comment_id, *, token, request=None: {"up": 0, "down": 1})
    return handler._hold_declined_before(db, ReviewTarget(installation_id=iid, repo="acme/api", pr=9, head_sha="new"),
                                         rid, diags, None, token="t")


def test_a_declined_fingerprint_marks_exactly_the_rows_posting_dropped(db, monkeypatch):
    rid = _declined_world(db, 7106)
    twins = [_row(db, rid, _FP, _LOUD), _row(db, rid, _FP, "Concurrency")]
    kept = _row(db, rid, _OTHER, _LOUD)
    shown, _ = _decline(db, monkeypatch, 7106, rid, [_diag(_FP, _LOUD), _diag(_FP, "Concurrency"), _diag(_OTHER, _LOUD)])
    assert [d["message"] for d in shown] == [_diag(_OTHER, _LOUD)["message"]], "posting drops every diagnostic of it"
    assert _held_by(db, rid) == {twins[0]: records.DECLINED, twins[1]: records.DECLINED, kept: None}
    assert _shown(db, rid) == {kept}, "what posting kept is what the customer's list counts"


def test_a_declined_fingerprint_leaves_the_reasons_other_holds_already_gave(db, monkeypatch):
    """A twin another hold already marked — here with the retired dial's `quiet:` mark, as a row written before
    2026-11-06 carries one — and the engine's own unpublished twin were never among the diagnostics
    `_hold_declined_before` is handed. Neither is "declined"."""
    rid = _declined_world(db, 7107)
    posted = _row(db, rid, _FP, _LOUD)
    quiet = _row(db, rid, _FP, _QUIET, held_by=f"quiet:{_QUIET}")
    refuted = _row(db, rid, _FP, _QUIET, published=False, held_by="refuted")
    _decline(db, monkeypatch, 7107, rid, [_diag(_FP, _LOUD)])
    assert _held_by(db, rid) == {posted: records.DECLINED, quiet: f"quiet:{_QUIET}", refuted: "refuted"}


def test_the_mark_never_reaches_a_row_the_engine_did_not_publish(db, monkeypatch):
    """The hold only ever saw published findings. An unpublished twin of the fingerprint was held by its own reason
    (`refuted` is the one `offered_for_publishing` refuses), and overwriting it offers a withdrawn claim for posting."""
    rid = _declined_world(db, 7105)
    held = _row(db, rid, _FP, _LOUD)
    refuted = _row(db, rid, _FP, _LOUD, published=False, held_by="refuted")
    _decline(db, monkeypatch, 7105, rid, [_diag(_FP, _LOUD)])
    assert _held_by(db, rid) == {held: records.DECLINED, refuted: "refuted"}
    assert records.offered_for_publishing("refuted") is False, "positive control: this is the reason that matters"


def test_an_unpublished_twin_with_no_reason_of_its_own_is_left_unmarked_too(db, monkeypatch):
    """The `published` clause alone: the twin above is also kept by its own mark, so it cannot tell the two guards
    apart. This one carries no mark and still was never among the diagnostics."""
    rid = _declined_world(db, 7108)
    held = _row(db, rid, _FP, _LOUD)
    unpublished = _row(db, rid, _FP, _LOUD, published=False, held_by=None)
    _decline(db, monkeypatch, 7108, rid, [_diag(_FP, _LOUD)])
    assert _held_by(db, rid) == {held: records.DECLINED, unpublished: None}
