"""The sensitivity is the installation's: a column whose CHECK is the engine's tiers, a reader, a writer that stores
every tier as its own word (High included, since 2026-10-23), clears to NULL — the arm's own default — and refuses what no
tier is, and a new installation that gets the product's default written down — while one that already exists, or comes
back under its own id, keeps what it had. The tiers are `config.SENSITIVITY_TIERS`, which `calibrate/sensitivity.TIERS`
was until the lens engine went on 2026-11-24 (step 6b-3); the column's CHECK holds the same words for its stored rows."""
from __future__ import annotations

import pytest

from diffox.config import SENSITIVITY_TIERS

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")



def _row(db, iid, value) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, sensitivity) "
               "VALUES (%s, 'acme', 'allowed', %s)", (iid, value))


def test_the_column_takes_exactly_the_engines_tiers(db):
    for i, tier in enumerate(SENSITIVITY_TIERS):
        _row(db, 80 + i, tier)
    for bad in ("quiet", "", "High"):
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                _row(db, 90, bad)


def test_the_manual_column_takes_the_same_tiers(db):
    _row(db, 75, None)
    for tier in SENSITIVITY_TIERS:
        db.execute("UPDATE installations SET sensitivity_manual = %s WHERE installation_id = 75", (tier,))
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            db.execute("UPDATE installations SET sensitivity_manual = 'quiet' WHERE installation_id = 75")


