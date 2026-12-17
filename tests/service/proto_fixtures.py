"""The prototype's cast as a fixture: `proto`, and the module-scoped `_proto_cast` it reads.

Kept OUT of `conftest.py` because the cast is written by `proto_seed` and its pages are drawn by `shell_rows`, both of
which read the frozen design prototype: a module that needs the cast takes the two fixtures by name,

    from tests.service import proto_fixtures
    proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast

and every other test of the server loads without them. They run on `conftest.py`'s `_migrated_connection`.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any, NamedTuple

import pytest


class _ProtoCast(NamedTuple):
    """The module's seeded cast: the connection that holds it, what `proto_seed.seed` answered, the id of the one
    transaction it lives in, and the pages `Proto.seen` has rendered from it, by `(door, path, lang)`."""

    conn: Any
    cast: Any
    txid: int
    kept: dict


@pytest.fixture(scope="module")
def _proto_cast(_migrated_connection) -> Iterator[_ProtoCast]:
    """The prototype's cast (`proto_seed.seed`, traffic included), written ONCE for the module that asks for it, on the
    session's connection, in a transaction held open until the module's last test is done and then rolled back.

    🔴 SEEDED PER TEST IT WAS MOST OF THE SUITE. The seed writes the whole cast through the product's own writers —
    the traffic alone is one `traffic.Tally.add` per counted visit — and the premium panels' page tests each opened
    the world afresh: a parametrised walk over every panel screen paid one seed per screen, three walks to a file.
    One full-suite CI job (run 40641501008) hit its time limit inside two such files, where a single progress
    line of dots took over four minutes. The cast is the same for every test of a module, so it is written once and
    every test reads it through `proto` below, which takes back whatever that test wrote.

    MODULE AND NOT SESSION: the transaction lives on `_migrated_connection`, which every other module's `db` rolls
    back, and the cast's installations reuse `preview_seed`'s ids — a second connection holding them uncommitted for
    the whole session would block every other module's insert of the same keys. A module is run whole (the shuffle
    plugin moves files, never splits one), so nothing between its first and last test touches this connection."""
    from tests.service import proto_seed

    conn = _migrated_connection
    conn.rollback()
    try:
        cast = proto_seed.seed(conn)
        yield _ProtoCast(conn, cast, conn.execute("SELECT txid_current()").fetchone()[0], {})
    finally:
        conn.rollback()


def _rows_written(conn) -> int:
    """Rows `conn`'s open transaction has inserted, updated or deleted so far, as Postgres itself counts them
    (`pg_stat_xact_user_tables`, temporary tables included).

    THE COUNT ONLY RISES. It takes in every subtransaction, released or rolled back, so a write a savepoint took back
    still moves it, and a read never does — measured on the test database's Postgres 16 before `Proto.seen` was made
    to rest on it."""
    return conn.execute(
        "SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_xact_user_tables").fetchone()[0]


class _Untouched:
    """Where this test's cast was last known untouched: `_rows_written` at the `proto` fixture's savepoint, moved past
    each render `Proto.seen` rolled back itself. A NamedTuple's fields cannot be reassigned, so the mark lives here."""

    __slots__ = ("at",)

    def __init__(self, at: int) -> None:
        self.at = at


class Proto(NamedTuple):
    """One test's view of its module's cast: the connection the cast is seeded on (use it where a test once used `db`),
    the cast, the module's kept pages (`seen`), and where this test's writes begin (`untouched`)."""

    db: Any
    cast: Any
    kept: dict
    untouched: _Untouched

    def pages(self, *, github=None, ultra_selectable=None, daily_review_cap=None, mention=None, app_public=None,
              request_backfill=None):
        """Every door of the cast's world, built for this test (`shell_rows.open_pages` on the seeded cast)."""
        from tests.service import shell_rows

        return shell_rows.open_pages(self.db, cast=self.cast, github=github, ultra_selectable=ultra_selectable,
                                     daily_review_cap=daily_review_cap, mention=mention, app_public=app_public,
                                     request_backfill=request_backfill)

    def seen(self, door: str, path: str, lang: str = "tr") -> str:
        """The page `door` draws at `path` in `lang` from the module's untouched cast, rendered ONCE per module and
        kept on the module's `_proto_cast`.

        🔴 A PAGE READ BY SEVERAL TESTS WAS RENDERED BY EACH (premium panels S2's test-cost constraint): every
        render opens the doors — four clients, four sessions — and draws a whole panel page, and a module of a dozen
        tests reading one overview paid for twelve. A miss opens a savepoint, builds the doors, renders through
        `shell_rows.page` (read off the module at call time, so a test can watch for a second render), and rolls
        back to the savepoint, so the doors' sign-in rows do not outlive it and the next test reads the cast as the
        seed left it.

        REFUSED ONCE THE TEST HAS WRITTEN, hit or miss: the page is the cast's, not this test's. A miss would keep a
        page drawn from this test's rows for every later test of the module, and a hit would hand back a page that
        ignores the write. Postgres's own count of the rows this transaction wrote (`_rows_written`) is what says so,
        not a flag a writer has to remember to set; it rises with the render's own sign-in rows too, rolled back or
        not, so the mark moves past each render here. A write committed by ANOTHER connection is outside this count.
        A page read after a write comes from `pages()`."""
        from tests.service import shell_rows

        written = _rows_written(self.db) - self.untouched.at
        if written:
            raise AssertionError(
                f"proto.seen({door!r}, {path!r}) after this test wrote {written} row(s): a kept page is the module's "
                "untouched cast, not this test's. Read a page after a write from `proto.pages()` "
                "(`shell_rows.page(proto.pages(), door, path, lang)`).")
        key = (door, path, lang)
        if key not in self.kept:
            self.db.execute("SAVEPOINT proto_seen")
            try:
                self.kept[key] = shell_rows.page(shell_rows.open_pages(self.db, cast=self.cast), door, path, lang)
            finally:
                self.db.execute("ROLLBACK TO SAVEPOINT proto_seen")
                self.db.execute("RELEASE SAVEPOINT proto_seen")
                self.untouched.at = _rows_written(self.db)
        return self.kept[key]


@pytest.fixture
def proto(request, _proto_cast: _ProtoCast) -> Iterator[Proto]:
    """The module's cast, inside a savepoint this test's end rolls back: every row a test writes — the doors' sessions,
    an installation it plants, a meter it starts — is gone before the next test begins, so each test reads the cast as
    the seed left it, as it did when each test seeded its own.

    `db` IS REFUSED BESIDE IT: that fixture rolls the session's connection back, which would take the module's cast
    with it. A rollback that came from anywhere else — a writer that commits or rolls back on the shared connection —
    is caught by the transaction id: the cast lives in one transaction, and a test that finds another is reading an
    empty world."""
    if "db" in request.fixturenames:
        pytest.fail("`proto` and `db` share one connection, and `db`'s rollback would take the module's cast: "
                    "read and write through `proto.db`")
    conn, cast, txid, kept = _proto_cast
    held = conn.execute("SELECT txid_current()").fetchone()[0]
    assert held == txid, ("the module's cast was rolled back or committed under it "
                          f"(seeded in transaction {txid}, now in {held})")
    conn.execute("SAVEPOINT proto_test")
    try:
        yield Proto(conn, cast, kept, _Untouched(_rows_written(conn)))
    finally:
        conn.execute("ROLLBACK TO SAVEPOINT proto_test")
        conn.execute("RELEASE SAVEPOINT proto_test")
