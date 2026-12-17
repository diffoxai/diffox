"""Why a finding was offered no one-click suggestion, recorded on the finding itself.

Found 2026-09-03, when the operator asked exactly that about a real comment and the
record could not answer: `synth.eligible` and `gate.check` answer in sentences,
`Patch.refused` carries them per finding, and `suggestions_for` counted them into
`refused` and dropped the text. The counts said how many; nothing said which, or why.
"""
from __future__ import annotations

import pytest

from diffox.fix import publish as fix_publish
from diffox.fix.synth import Patch
from diffox.service import records

pytestmark = pytest.mark.usefixtures("_database_gate")


def _row(fid, *, anchor=None, fix="do the thing", published=True):
    return {"fingerprint": fid + "aaaaaa", "published": published,
            "finding": {"anchor": anchor or {"existing_code": "x = 1\n", "start_line": 4,
                                             "end_line": 4, "method": "exact"},
                        "fix": fix}}


class _Client:
    def dollars(self):
        return 0.001


def test_the_free_half_keeps_the_sentence_it_has_always_written(monkeypatch):
    rows = [_row("aaa111", anchor={"existing_code": "", "start_line": 0, "end_line": 0}),
            _row("bbb222", fix="")]
    out = fix_publish.suggestions_for(rows, client=None, model="m")
    assert out.eligible == 0, "neither survives the free half"
    assert "unanchored" in out.reasons["aaa111"]
    assert "no fix" in out.reasons["bbb222"]


def test_a_finding_nobody_could_ask_about_says_so_rather_than_reading_as_refused():
    out = fix_publish.suggestions_for([_row("ccc333")], client=None, model="m")
    assert out.eligible == 1 and out.attempted == 0
    assert "nobody was asked" in out.reasons["ccc333"], "a stage that never ran is not a refusal"


def test_a_gate_refusal_and_a_failed_call_are_told_apart(monkeypatch):
    answers = [Patch(attempted=True, refused=("the patch is identical to the code it replaces",)),
               Patch(attempted=True, error="503 from the gateway", error_type="RuntimeError")]
    monkeypatch.setattr(fix_publish.synth, "patches_for", lambda *a, **k: answers)
    out = fix_publish.suggestions_for([_row("ddd444"), _row("eee555")],
                                      client=_Client(), model="m")
    assert out.refused == 1 and out.errored == 1
    assert out.reasons["ddd444"] == "the patch is identical to the code it replaces"
    assert "RuntimeError" in out.reasons["eee555"] and "503 from the gateway" in out.reasons["eee555"]
    assert out.by_id == {}


def _finding(db, review_id, fingerprint, *, published=True):
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, published) "
               "VALUES (%s, %s, 'a.py', 4, %s)", (review_id, fingerprint, published))


def _review(db, review_id, iid=4801):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed') "
               "ON CONFLICT DO NOTHING", (iid,))
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
               "VALUES (%s, %s, 'acme/api', 7, 'abc', '{}'::jsonb, true)", (review_id, iid))


def test_the_reason_lands_on_the_finding_and_a_finding_nobody_asked_about_stays_null(db):
    _review(db, "r-4801")
    _finding(db, "r-4801", "aaa111ffffff")
    _finding(db, "r-4801", "bbb222ffffff")
    _finding(db, "r-4801", "ccc333ffffff", published=False)
    wrote = records.record_fix_outcomes(db, "r-4801", offered={"aaa111"},
                                        refused={"bbb222": "the anchor is fuzzy and not exact"})
    assert wrote == 2, "the two it was told about, and nothing else"
    got = dict(db.execute(
        "SELECT left(fingerprint, 6), (fix_offered, fix_refused)::text FROM findings "
        "WHERE review_id = 'r-4801'").fetchall())
    assert got["aaa111"] == "(t,)"
    assert got["bbb222"] == '(f,"the anchor is fuzzy and not exact")'
    assert got["ccc333"] == "(,)", "nobody asked: NULL, which is not a refusal"


def test_a_refusal_without_a_reason_is_refused_by_the_database(db):
    _review(db, "r-4802", iid=4802)
    _finding(db, "r-4802", "ddd444ffffff")
    with pytest.raises(Exception) as caught:
        db.execute("UPDATE findings SET fix_offered = false, fix_refused = NULL "
                   "WHERE review_id = 'r-4802'")
    assert "findings_fix_reason_iff_refused" in str(caught.value)
