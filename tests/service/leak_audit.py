"""What is committed in the scratch database, counted per table, from outside any test's transaction.

Read by `test_webhook._forget_what_the_test_committed`, before and after every test of that file.

A TEST'S OWN CONNECTION CANNOT DO THIS COUNTING. The session connection (`db`) also sees what it has
written and not yet committed, and that is not what another file's reader is shown; the rows in question
are exactly the ones that survived its rollback. So the caller passes a connection of its own, and
`committed_rows` refuses one that is not in autocommit mode — inside a transaction it would hold a
snapshot and report a count from the moment that snapshot began.
"""
from __future__ import annotations

from psycopg import sql


def committed_rows(conn) -> dict[str, int]:
    """Row count of every non-empty table in `public`, committed rows only.

    EVERY TABLE, not a list of the ones the caller knows it writes: a test that starts committing into
    a table nobody named is the leak this exists to find. One statement for the counts, so that an audit
    run twice per test costs two round trips and not two per table."""
    if not conn.autocommit:
        raise ValueError("committed_rows needs an autocommit connection: inside a transaction it counts "
                         "what that transaction's snapshot saw, which is not what another reader sees")
    tables = [name for (name,) in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
    if not tables:
        return {}
    counts = sql.SQL(" UNION ALL ").join(
        sql.SQL("SELECT {name} AS name, count(*) AS n FROM {table}").format(
            name=sql.Literal(table), table=sql.Identifier(table))
        for table in tables)
    return {name: n for name, n in conn.execute(counts) if n}


def leftovers(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """Per table, how many rows `after` holds that `before` did not (negative: rows it no longer holds)."""
    return {name: after.get(name, 0) - before.get(name, 0)
            for name in sorted(set(before) | set(after)) if after.get(name, 0) != before.get(name, 0)}
