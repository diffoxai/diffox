"""The repair that joined the verdicts this store had already written.

🔴 MEASURED IN PRODUCTION, 2026-08-27: every outcome, every finding, and a join between them
of **zero**. Not "some were dropped" — no verdict this service had ever recorded could be
attached to the finding it judged. The comment surface printed `fingerprint.SHORT`, six
characters, "short enough to copy"; the engine keys a finding on twelve. The worker wrote
the typed six into `outcomes.fingerprint` and nothing ever compared the two widths.

WHAT IS LEFT OF THAT STORY, AND WHY THIS FILE IS SHORTER THAN IT WAS. The live grammar —
`/fp`, `/wontfix`, `/fixed` — left the product on 2026-09-05: it was advertised under
every finding in five languages and was never going to be used, so the front door no
longer routes it, the worker no longer files it, and `records.resolve_verdict_target` is
gone with the tests that covered it. THE ROWS DID NOT GO. The outcomes,
from 2026-08-26, are still in the table, and `db.rejoin_outcomes` still runs on every
deploy over them. That repair is what this file now tests: a data migration with no
writer in front of it any more, which is exactly when a repair stops being exercised by
accident and needs a test of its own.
"""
from __future__ import annotations

import pytest  # noqa: F401 - `monkeypatch` and the fixtures below arrive by name


def test_the_BACKFILL_resolves_the_rows_written_before_the_resolution_existed(admin, db):
    """Every row the store already holds was written with the typed six. Leaving them
    would keep the corpus's own history unjoinable forever, so the migration resolves
    them by the same rule — and only where exactly one finding matches, which is "never
    guessed" applied backwards.

    Measured on production before this was written: of 17 six-character rows, 12 resolve
    to exactly one finding, 5 match nothing (their reviews ran while `findings` was
    recording no rows at all) and 0 are ambiguous.
    """
    from diffox.service.db import rejoin_outcomes

    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
        " VALUES ('rev-old', 7, 'acme/widgets', 4, 'head', '{}'::jsonb)")
    admin.execute(
        "INSERT INTO findings (fingerprint, review_id, published)"
        " VALUES ('beef01aa55c0', 'rev-old', true)")
    # The shape the store held for its whole life: the six the human typed, and no review.
    admin.execute(
        "INSERT INTO outcomes (fingerprint, outcome, source) "
        "VALUES ('beef01', 'false_positive', 'comment-1')")
    # ...and one that names nothing, which must survive rather than be repaired away.
    admin.execute(
        "INSERT INTO outcomes (fingerprint, outcome, source) "
        "VALUES ('0d0d0d', 'already_fixed', 'comment-2')")
    try:
        assert rejoin_outcomes(db) == 1, "the repair touched the wrong number of rows"
        resolved = db.execute(
            "SELECT fingerprint, typed_id, review_id FROM outcomes "
            "WHERE source = 'comment-1'").fetchone()
        assert resolved[0] == "beef01aa55c0", "the row is still unjoinable"
        assert resolved[1] == "beef01", "what the human typed was lost in the repair"
        assert resolved[2] == "rev-old", "the review it belongs to was not filled in"

        unmatched = db.execute(
            "SELECT fingerprint, typed_id FROM outcomes "
            "WHERE source = 'comment-2'").fetchone()
        assert unmatched == ("0d0d0d", None), (
            "a row that matched nothing was altered; only an unambiguous match is resolved")

        # IDEMPOTENT, and not by inspection: `migrate` runs this on every deploy.
        assert rejoin_outcomes(db) == 0, "the second run repaired something again"
        assert db.execute(
            "SELECT fingerprint, typed_id FROM outcomes WHERE source = 'comment-1'"
        ).fetchone() == ("beef01aa55c0", "beef01")
        db.rollback()
    finally:
        admin.execute("DELETE FROM outcomes WHERE source IN ('comment-1', 'comment-2')")
        admin.execute("DELETE FROM reviews WHERE review_id = 'rev-old'")


def test_MIGRATE_runs_the_repair_and_the_mutation_is_DELETING_THE_CALL(monkeypatch):
    """The repair has its own tests above and every one of them stays green if `migrate`
    never calls it — which is precisely how the outcome loop shipped a library with no
    wiring, three times by this repository's own count. So this asserts the CALL, and it
    asserts the connection reaches it rather than merely that something ran.
    """
    from diffox.service import db as module

    reached = []
    monkeypatch.setattr(module, "schema_sql", lambda: "SELECT 1")
    monkeypatch.setattr(module, "_require_supported", lambda _v: None)
    monkeypatch.setattr(module, "rejoin_outcomes", lambda conn: reached.append(conn))

    class _Conn:
        """THE FIELDS THE REAL CONNECTION HAS, and both are read by `migrate`.

        `autocommit` was added when the migration learned a `lock_timeout`: it chooses
        between `SET LOCAL` and a session-wide set, and a fake without it made `migrate`
        raise `AttributeError` here rather than anywhere a reader would look. That is what
        a fake is FOR — a `lambda *a, **k` would have swallowed the new read and left the
        contract unchecked, which this repository lost an hour of production to once.

        AND `execute` RETURNS A CURSOR, which it did not until `migrate` learned to
        backfill `webhook_deliveries.installation_id`: that repair READS its candidates
        (`.fetchall()`) before it writes. The fake broke immediately, which is the second
        time this one class has caught a new read on the real connection.
        """

        class _Cursor:
            """`fetchall` and `rowcount` — what `migrate`'s two repairs actually read.

            EMPTY, deliberately: this test is about which statements `migrate` sends and in
            what order. What the repairs DO with rows is asserted against a real Postgres
            in `tests/service/test_schema.py`, where an imagined row would be a fixture
            that agrees with the code and nothing else.
            """

            rowcount = 0

            @staticmethod
            def fetchall():
                return []

            @staticmethod
            def fetchone():
                return None

        info = type("i", (), {"server_version": 160000})()
        autocommit = False

        def __init__(self):
            self.statements = []

        def execute(self, sql, params=None):
            self.statements.append((sql, params))
            return self._Cursor()

    conn = _Conn()
    module.migrate(conn)
    assert reached == [conn], "migrate applied the schema and skipped the repair"
    # AND THE CEILING IS SET BEFORE THE DDL THAT NEEDS IT. Ordering is the whole point:
    # a `lock_timeout` applied after `schema.sql` is a `lock_timeout` that protected
    # nothing, and both statements ran either way.
    kinds = [sql.split()[0].upper() for sql, _ in conn.statements]
    assert "SELECT" in kinds and kinds.index("SELECT") == 0, conn.statements
    assert "lock_timeout" in conn.statements[0][0], conn.statements[0]
