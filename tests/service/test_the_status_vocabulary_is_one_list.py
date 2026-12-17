"""`records.STATUSES` and the column's CHECK name the same values, or this fails.

WHY IT PARSES TEXT INSTEAD OF IMPORTING, and why it is a separate file: exactly
`test_the_state_vocabulary_is_one_list.py`'s reasons. `records` imports psycopg, CI
installs `--extra dev`, and a drift guard that skips there guards the one environment
that was never at risk. This file imports nothing from the package and opens no database.

WHY IT EXISTS. §4.4's note records an operator typing `active` into a column that had no
CHECK, and a customer on the allowlist getting `not_allowed` on every delivery. The CHECK
closed that; two hand-written lists reopen it one level up, where `set_status` refuses a
value the column would have taken — or, worse, accepts one it would not.
"""
from __future__ import annotations

import pathlib
import re

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox" / "service"


def _from_records() -> list[str]:
    """The SEQUENCE, not a set: a duplicate is a defect this file has to be able to see.

    `STATUSES` is what the CLI prints back to an operator who typed a bad value, so a
    repeated entry would show them the same word twice — and comparing sets discards
    exactly that.
    """
    text = (_SRC / "records.py").read_text(encoding="utf-8")
    match = re.search(r"^STATUSES = \((.*?)\)$", text, re.MULTILINE | re.DOTALL)
    assert match, "STATUSES is gone, or no longer a literal tuple"
    return re.findall(r'"([a-z_]+)"', match.group(1))


def _from_schema() -> list[str]:
    text = (_SRC / "schema.sql").read_text(encoding="utf-8")
    match = re.search(r"CHECK \(status IN \((.*?)\)\)", text, re.DOTALL)
    assert match, "the status CHECK is gone, or its shape changed"
    return re.findall(r"'([a-z_]+)'", match.group(1))


def test_NEITHER_LIST_REPEATS_A_STATUS():
    """A duplicate survives a set comparison and reaches an operator's screen twice."""
    for name, values in (("records.py", _from_records()), ("schema.sql", _from_schema())):
        assert len(values) == len(set(values)), f"{name} repeats a status: {values}"


def test_neither_list_holds_a_status_the_other_does_not():
    from_py, from_sql = set(_from_records()), set(_from_schema())
    assert from_py, "no statuses parsed — the regex has drifted from the file"
    assert from_py == from_sql, (
        f"only in records.py: {sorted(from_py - from_sql)}; "
        f"only in schema.sql: {sorted(from_sql - from_py)}"
    )


def test_the_DEFAULT_is_a_status_both_lists_admit():
    """A `DEFAULT` outside the vocabulary makes every remembered installation invalid, and
    §4.4 needs it to be `pending` specifically — an install must not be an
    authorisation."""
    text = (_SRC / "schema.sql").read_text(encoding="utf-8")
    default = re.search(r"status\s+text NOT NULL DEFAULT '([a-z_]+)'", text)
    assert default, "the status column's DEFAULT is no longer readable"
    assert default.group(1) == "pending"
    # BOTH, which is what the name says. Checking only `records.py` would keep passing if
    # the CHECK itself drifted away from the default — the exact failure this file exists
    # for, one column over.
    assert default.group(1) in set(_from_records())
    assert default.group(1) in set(_from_schema())
