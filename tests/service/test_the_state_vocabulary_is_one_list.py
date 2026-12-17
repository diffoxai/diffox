"""`states.py` and `schema.sql` name the same values, or this fails.

WHY IT PARSES TEXT INSTEAD OF IMPORTING. `webhook.py` imports psycopg, fastapi and
starlette at module scope and CI installs `--extra dev`, not `--extra service`; six of
the seven modules in `tests/service` therefore sit behind an `importorskip` and 86 of
this package's 107 tests never run on the machine that gates merges. A drift guard that
skips there guards the one environment that was never at risk. So this file imports
nothing from the package and opens no database: it reads both files as TEXT, which works
in every environment there is.

WHY IT EXISTS AT ALL. The column had no CHECK and `states.py`'s docstring said it did —
"`schema.sql` owns the column's CHECK, which is what actually refuses a value outside
it". A review found the gap and proposed a twelve-value constraint; the
vocabulary is longer, and the three it dropped (`db_timeout`, `db_unavailable`,
`replay`) are exactly the ones the front door writes when the DATABASE is what failed.
That fix would have refused the row recording a database timeout. The defect was never
the missing constraint on its own — it was that the two lists were hand-written in two
files with nothing comparing them, so any count was as plausible as any other.

CLAUDE.md: "Where the same derivation is written by hand in several places, the
duplication is the defect — collapse it." The lists cannot be collapsed into one file,
because one of them is SQL that a bootstrap runs before any Python is available. This
test is the collapse: two derivations, compared, with the disagreement thrown.
"""
from __future__ import annotations

import pathlib
import re

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox" / "service"


def _states_py() -> set[str]:
    """Every `STATE_* = "..."` constant, read as text."""
    text = (_SRC / "states.py").read_text(encoding="utf-8")
    return set(re.findall(r'^STATE_[A-Z_]+ = "([a-z_]+)"$', text, re.MULTILINE))


def _every_check_in_schema_sql() -> list[set[str]]:
    """One set per place the constraint is written — the CREATE TABLE and every ALTER."""
    text = (_SRC / "schema.sql").read_text(encoding="utf-8")
    found = re.findall(
        r"CONSTRAINT webhook_deliveries_state_is_known\s*"
        r"CHECK \(state IN \((.*?)\)\)",
        text,
        re.DOTALL,
    )
    assert found, "the CHECK is gone, or its constraint was renamed"
    return [set(re.findall(r"'([a-z_]+)'", block)) for block in found]


def _schema_sql() -> set[str]:
    """The vocabulary the schema admits, once every writing of it has been checked to
    agree. Reading only the first would leave a stale migration guarding nothing."""
    every = _every_check_in_schema_sql()
    assert all(block == every[0] for block in every), (
        "the constraint is written more than once and the writings disagree: "
        f"{[sorted(block) for block in every]}"
    )
    return every[0]


def test_neither_list_holds_a_value_the_other_does_not():
    from_py, from_sql = _states_py(), _schema_sql()
    assert from_py, "no STATE_* constants parsed — the regex has drifted from the file"
    assert from_py == from_sql, (
        f"only in states.py: {sorted(from_py - from_sql)}; "
        f"only in schema.sql: {sorted(from_sql - from_py)}"
    )


def test_the_three_database_failure_states_are_in_the_constraint():
    """Named individually, because dropping exactly these is the mistake that was made.

    A constraint missing them refuses the row that records a database failure — the
    delivery whose state exists precisely because writing state is what went wrong. The
    test above already covers it as a set difference; this one names them so a future
    reader trimming the list finds out WHY it is longer than it looks.
    """
    assert {"db_timeout", "db_unavailable", "replay"} <= _schema_sql()


def test_the_default_is_a_value_the_constraint_admits():
    """A `DEFAULT` outside its own CHECK makes every insert that omits the column fail."""
    text = (_SRC / "schema.sql").read_text(encoding="utf-8")
    default = re.search(r"state\s+text NOT NULL DEFAULT '([a-z_]+)'", text)
    assert default, "the state column's DEFAULT is no longer readable"
    assert default.group(1) in _schema_sql()


def test_a_MIGRATION_that_repeats_the_constraint_repeats_it_EXACTLY():
    """🔴 The list is written once per place the constraint is created, and a fresh
    database runs ALL of them. A migration whose list is stale would silently narrow the
    vocabulary on exactly the databases the migration exists for — the ones that already
    hold rows.

    `_schema_sql` throws on disagreement, so this test names the case rather than adding
    a check: it asserts the file really does carry more than one writing, so that the
    comparison above is doing work instead of trivially passing over a single list.
    """
    declared, *repeated = _every_check_in_schema_sql()
    assert repeated, (
        "only one writing of the constraint — if the migration section was removed this "
        "test is now the thing that is stale, not the schema"
    )
    assert all(block == declared for block in repeated)
