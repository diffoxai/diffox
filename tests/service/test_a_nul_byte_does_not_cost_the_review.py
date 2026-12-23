"""A NUL byte in a finding's text used to cost the review twice and leave its status
turning for good (2026-09-06).

The chain: a model wrote `\\u0000` in a claim → `json` read a real NUL → PostgreSQL
refused it ("text fields cannot contain NUL (0x00) bytes") → `record_findings` raised in
front of the post → the delivery went back to `pending` and the whole review ran again
for the same NUL → the retry guard gave up with the placeholder promising a retry, the
status saying "reviewing…", and the ledger saying 44¢. (The ledger's half — the charge given
back once — left with the charge: cleanup 8d of the own-key program.) The claim itself is
stored no more (2026-12-23), and any other string a model writes can carry the same byte:
the rows here carry it in the path and the category, which are.
"""
from __future__ import annotations

import json


from diffox.comment.i18n import t
from diffox.comment.summary import gave_up_body
from diffox.service import handler, records
from diffox.service.records import _FINDING_COLUMNS


def _row(**finding) -> dict:
    base = {"claim": "a\x00b", "failure_scenario": "s\x00", "fix": "f", "file": "x\x00.py",
            "line": 1, "category": "correctness\x00", "lens": "logic", "severity": "high"}
    base.update(finding)
    return {"fingerprint": "nul-fingerprint", "published": False, "finding": base,
            "trace": [{"stage": "K1\x00", "passed": True}]}


def test_finding_row_strips_the_NUL_a_model_wrote():
    out = records.finding_row(_row(), review_id="r")

    assert not any("\x00" in v for v in out if isinstance(v, str)), out
    assert out[_FINDING_COLUMNS.index("file")] == "x.py"
    assert out[_FINDING_COLUMNS.index("category")] == "correctness"
    assert "\\u0000" not in out[_FINDING_COLUMNS.index("trace_stages")]


def test_without_nul_reaches_every_string_however_deep_and_touches_nothing_else():
    deep = {"a": ["x\x00", {"b": "\x00y", "n": 3, "f": 1.5, "t": True, "z": None}]}

    assert records.without_nul(deep) == {"a": ["x", {"b": "y", "n": 3, "f": 1.5, "t": True, "z": None}]}


def _review(conn, rid: str = "nul-review", installation_id: int = 7) -> str:
    """A completed review row for the tests below; the `db` fixture rolls it back."""
    conn.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
        "dollars, completed) VALUES (%s, %s, 'acme/widgets', 12, %s, %s, 0.03, true)",
        (rid, installation_id, rid + "-head", json.dumps({"published": 1})))
    return rid


def test_a_NUL_row_is_recorded_stripped_and_not_refused(db):
    rid = _review(db)

    assert records.record_findings(db, rid, [_row()]) == 1
    stored = db.execute(
        "SELECT file, category FROM findings WHERE review_id = %s AND fingerprint = 'nul-fingerprint'",
        (rid,)).fetchone()
    assert stored == ("x.py", "correctness")


def test_a_record_that_fails_leaves_the_connection_usable_and_the_delivery_alive(
        db, monkeypatch, tmp_path, capsys):
    """🔴 THE SAVEPOINT IS THE TEST. A statement that fails inside a transaction leaves
    the connection refusing every statement after it, and the settlement is written on
    this connection next — so `_keep_findings` catching the error would not have been
    enough on its own. Mutation: drop `with conn.transaction()` and the `SELECT 1`
    below raises `InFailedSqlTransaction`."""
    capture = tmp_path / "capture.jsonl"
    capture.write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    monkeypatch.setattr(records, "record_findings",
                        lambda conn, rid, rows: conn.execute("SELECT 1/0").fetchone())

    handler._keep_findings(db, "rid-nul", capture)  # must not raise

    assert db.execute("SELECT 1").fetchone() == (1,), "the connection is poisoned"
    err = capsys.readouterr().err
    assert "not kept" in err and "DivisionByZero" in err, err
    assert "1 finding(s) for rid-nul carried a NUL byte" in err, err


# ---- the note tells the truth ---------------------------------------------------------

def test_the_gave_up_note_refuses_a_retry_and_says_nothing_of_money():
    body = gave_up_body(lang="en")

    assert body.startswith("### ⚠️ " + t("d.gave_up_title", "en"))
    assert t("d.gave_up_next_anon", "en") in body, "no handle was passed, so none is named"
    assert "tried again automatically" not in body, "that is the ATTEMPT's ending, not this one"
    assert "charg" not in body.lower(), "nothing is charged, so nothing is said to go back"
