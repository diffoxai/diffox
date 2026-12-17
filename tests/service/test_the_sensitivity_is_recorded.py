"""The record of a sensitivity: every finding row carries the probability its selector decided by, the review row the
tier and the score its engine ran at, and the held reason names the customer's setting.

The finding rows come from a REAL review's capture (`capture_review` over the look's own review fixture), never from a
row written by hand, and their columns are read off the EMITTED SQL — never zipped against `_FINDING_COLUMNS`, the
constant under test (`test_findings_are_kept.py` says why). The selector that wrote a probability went with the lens
engine on 2026-11-24 (step 6b-3), and its test with it; a look review is the one left, and it ran no selector.
"""
from __future__ import annotations

import json

import pytest

from diffox.config import SELECTOR_SCORES, SENSITIVITY_TIERS, Config
from diffox.learn.capture import capture_review
from diffox.review import review
from diffox.service import records
from diffox.service.records import complete, completion
from tests.look.review_fixtures import Looker, comment, pr_on_a_head
from tests.service import test_records as tr

#: `test_records`' fixture — a queued review row and a worker's own connection — bound by assignment, so no test
#: argument redefines an import.
seeded = tr.seeded
_USAGE = tr._USAGE


def _look_rows(tmp_path):
    """The capture of a look review that published one comment, read back as the service reads it."""
    llm = Looker({"comments": [comment("src/a.py", 1, "renamed total, caller.py:1 still imports it", severity="high")]})
    out = review(pr_on_a_head(tmp_path), llm, Config())
    path = tmp_path / "capture.jsonl"
    capture_review("r-1", out, str(path))
    return [json.loads(line) for line in path.read_text().splitlines()]


def _inserted(rows):
    seen = {}

    class _Cursor:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def executemany(self, sql, params): seen["sql"], seen["params"] = sql, params

    class _Conn:
        def cursor(self): return _Cursor()

    records.record_findings(_Conn(), "svc-1", rows)
    names = seen["sql"].split("(", 1)[1].split(")", 1)[0].split(", ")
    return [dict(zip(names, params)) for params in seen["params"]]


def test_a_review_that_ran_no_selector_writes_null_and_never_zero(tmp_path):
    """REVIEW FOCUS 3, on the row: nobody asked, so the column says so. A look review, which runs no selector; the
    POSITIVE CONTROL is the row itself, so an empty capture cannot pass for a review whose rows all say null."""
    rows = _look_rows(tmp_path)
    inserted = _inserted(rows)
    assert len(inserted) == len(rows) == 1 and rows[0]["published"] is True, rows
    assert all("select_p" in g and g["select_p"] is None for g in inserted), inserted


def test_every_column_the_INSERT_names_exists_in_the_migrated_table(db):
    """`handler._keep_findings` swallows a failed INSERT and journals it, so a column the schema lacks would lose every
    finding of every review in silence: the names are read against the table `migrate` leaves."""
    from diffox.service.db import migrate

    migrate(db)
    cols = {r[0] for r in db.execute("SELECT column_name FROM information_schema.columns "
                                     "WHERE table_name = 'findings'").fetchall()}
    assert "fingerprint" in cols, "a floor: this is reading the real table"
    assert set(records._FINDING_COLUMNS) <= cols, sorted(set(records._FINDING_COLUMNS) - cols)


def _ran(admin, review_id="rec-1"):
    return admin.execute("SELECT sensitivity, selector FROM reviews WHERE review_id = %s", (review_id,)).fetchone()


def test_a_completed_review_records_the_tier_and_the_score_its_engine_ran(admin, seeded):
    usage = {**_USAGE, "funnel": {**_USAGE["funnel"], "sensitivity": "medium", "selector": "union"}}
    complete(seeded, "rec-1", completion(usage))
    seeded.commit()
    assert _ran(admin) == ("medium", "union")


@pytest.mark.parametrize("funnel", [{}, {"sensitivity": None, "selector": None}],
                         ids=["an engine before the keys", "no selector ran"])
def test_a_review_that_recorded_no_tier_leaves_both_columns_null(admin, seeded, funnel):
    complete(seeded, "rec-1", completion({**_USAGE, "funnel": {**_USAGE["funnel"], **funnel}}))
    seeded.commit()
    assert _ran(admin) == (None, None)


def test_the_columns_take_exactly_the_engines_words(db):
    psycopg = pytest.importorskip("psycopg")
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('chk-1', 90002, 'acme/widgets', 1, 'h', '{}'::jsonb)")
    for tier in SENSITIVITY_TIERS:
        for score in SELECTOR_SCORES:
            db.execute("UPDATE reviews SET sensitivity = %s, selector = %s WHERE review_id = 'chk-1'", (tier, score))
    for column in ("sensitivity", "selector"):
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                db.execute(f"UPDATE reviews SET {column} = 'quiet' WHERE review_id = 'chk-1'")  # noqa: S608


def test_a_refutation_still_outranks_the_setting_and_a_passed_step_holds_nothing():
    step = {"stage": "SENSITIVITY", "passed": False, "reason": "p 0.351 <= 0.4 (medium)", "evidence": []}
    assert records.held_reason({"published": False, "finding": {"verdict": "refuted"}, "trace": [step]}) == "refuted"
    assert records.held_reason({"published": False, "finding_id": "abc", "trace": [dict(step, passed=True)]}) == "budget"
    assert records.held_reason({"published": True, "trace": [step]}) is None
