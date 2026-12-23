"""diffox stores no finding's words (2026-12-23).

What a finding says is read on the pull request. For a time the words of a finding diffox did NOT post were kept for thirty
days as well, so that a reader could post it from the console afterwards; the button left, then the last page that showed the
words, and a text nobody can read is kept for nobody. `findings` keeps what became of a finding: its place, its class, its
reason and its outcome.

Three halves, each against a real Postgres: nothing writes a text, the hourly sweep wipes what an earlier version wrote, and the
three empty columns stay until no release that names them can be rolled back to.
"""
from __future__ import annotations

import copy
import json
import pathlib

import pytest

from diffox.service import records
from tests.service import test_the_panel as tp

pytestmark = pytest.mark.usefixtures("_database_gate")

#: One row of each shape a real capture file holds (`test_findings_are_kept.py` says how it was cut).
_ROWS = json.loads((pathlib.Path(__file__).parent / "capture_rows.json").read_text(encoding="utf-8"))
_TEXTS = ("claim", "failure_scenario", "fix")


def _review(db, rid, *, days_ago=0):
    tp._review_row(db, rid)
    db.execute("UPDATE reviews SET created_at = now() - make_interval(days => %s) WHERE review_id = %s", (days_ago, rid))


def test_a_review_s_findings_reach_the_table_without_their_words(db):
    """EVERY COLUMN OF THE STORED ROW IS READ, not the three that once held the text: a word that moved into another column
    is stored too. The capture rows carry the words, posted and held, which is what the engine hands the service."""
    tp._install(db, 42, "acme", "allowed")
    _review(db, "r-words")
    handed = []
    for shape, row in _ROWS.items():
        row = copy.deepcopy(row)
        row["finding"].update({name: f"words-{shape}-{name}" for name in _TEXTS})
        handed.append(row)
    assert {row["published"] for row in handed} == {True, False}, "fixture: a posted finding and a held one"

    assert records.record_findings(db, "r-words", handed) == len(handed) >= 3
    stored = [r[0] for r in db.execute("SELECT to_jsonb(f)::text FROM findings f WHERE review_id = 'r-words' ORDER BY seq")]
    assert len(stored) == len(handed)
    for row, kept in zip(handed, stored):
        assert json.dumps(row["finding"]["file"]) in kept, "positive control: the row that is read is this finding's"
        assert "words-" in json.dumps(row), "positive control: the words were handed over"
        assert "words-" not in kept, kept


def _left(db, rid, fp, *, claim=None, scenario=None, fix=None):
    """A finding as a version before 2026-12-23 stored it."""
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, severity, lens, published, held_by, claim, "
               "failure_scenario, fix) VALUES (%s, %s, 'src/a.py', 7, 'minor', 'security', false, 'budget', %s, %s, %s)",
               (rid, fp, claim, scenario, fix))


def test_the_sweep_wipes_what_an_earlier_version_stored_whatever_its_age(db):
    """A row of today goes as one of last month does, and one that carries a single text of the three does too: the older
    writer kept each on its own test, so a `fix` could stand without a `claim`. What became of the finding stays."""
    tp._install(db, 42, "acme", "allowed")
    _review(db, "r-today")
    _review(db, "r-old", days_ago=29)
    db.execute("UPDATE findings SET claim = NULL, failure_scenario = NULL, fix = NULL")     # rows other tests committed
    _left(db, "r-today", "f-all", claim="the claim", scenario="how", fix="the fix")
    _left(db, "r-old", "f-old", claim="the claim")
    _left(db, "r-old", "f-scenario", scenario="how")
    _left(db, "r-old", "f-fix", fix="do this instead")
    _left(db, "r-old", "f-none")

    assert records.forget_held_text(db) == 4, "every row with a text, and not the one without"
    rows = db.execute("SELECT fingerprint, claim, failure_scenario, fix, file, line, severity, held_by, published "
                      "FROM findings WHERE review_id IN ('r-today', 'r-old')").fetchall()
    assert len(rows) == 5
    for fp, *texts, file, line, severity, held_by, published in rows:
        assert texts == [None, None, None], fp
        assert (file, line, severity, held_by, published) == ("src/a.py", 7, "minor", "budget", False), fp
    assert records.forget_held_text(db) == 0, "nothing left for the next hour"


def test_the_three_columns_wait_for_their_drop_and_their_index_does_not(db):
    """v0.211 names the three columns in the INSERT of every finding, so dropping them in the release that removes that writer
    turns `gh workflow run deploy.yml --ref v0.211` into `UndefinedColumn` on every review. This flips the day the release
    carrying the removal is the oldest rollback target. The index over them goes now: the queries it served answer without it.

    THE PRODUCTION SHAPE: the index is built first, as v0.211's schema left it on the box."""
    from diffox.service.db import migrate

    def index() -> int:
        return db.execute("SELECT count(*) FROM pg_indexes WHERE indexname = 'findings_held_with_text'").fetchone()[0]

    db.execute("CREATE INDEX IF NOT EXISTS findings_held_with_text ON findings (review_id) INCLUDE (severity, lens) "
               "WHERE NOT published AND claim IS NOT NULL")
    assert index() == 1, "positive control: the index is there to be dropped"
    migrate(db)
    assert index() == 0
    cols = {r[0] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'findings'")}
    assert set(_TEXTS) < cols, "this release's migration dropped a column v0.211 writes"
