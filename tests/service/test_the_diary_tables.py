"""The repo diary's tables: the constraints the recorder relies on, asserted at the database.

`tests/service/test_schema.py` holds the rule-3 guard over every table, these included; this file holds what is
particular to them. Each test names a constraint in `schema.sql` and fails when that constraint is removed.
"""

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")


def _change(db, *, repository_id: int, sha: str, change_kind: str | None = None) -> None:
    """An INSERT that names every NOT NULL column of `changes` and nothing else."""
    db.execute(
        "INSERT INTO changes (installation_id, repository_id, repo, sha, branch, kind, state, source, "
        "author_is_bot, occurred_at, change_kind) "
        "VALUES (1, %s, 'o/r', %s, 'main', 'commit', 'final', 'live', false, now(), %s)",
        (repository_id, sha, change_kind),
    )


def _release(db, *, repository_id: int, sha: str, tag: str | None) -> None:
    db.execute(
        "INSERT INTO releases (installation_id, repository_id, tag, sha, released_at) "
        "VALUES (1, %s, %s, %s, now())",
        (repository_id, tag, sha),
    )


def test_one_change_per_repository_and_commit(db):
    _change(db, repository_id=501, sha="abc")
    # A savepoint, so the refused INSERT does not leave the transaction aborted for the line after it.
    with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
        _change(db, repository_id=501, sha="abc")
    _change(db, repository_id=502, sha="abc")  # another repository may hold the same sha


def test_a_kind_outside_the_five_is_refused(db):
    _change(db, repository_id=503, sha="ok", change_kind="fix")  # positive control: a member of the five is accepted
    with pytest.raises(psycopg.errors.CheckViolation):
        _change(db, repository_id=503, sha="d", change_kind="feature")


def test_a_tag_and_its_release_pull_request_are_one_marker(db):
    _release(db, repository_id=501, sha="r1", tag="v0.107")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _release(db, repository_id=501, sha="r1", tag=None)


def test_not_before_is_nullable_with_no_default(db):
    assert db.execute(
        "SELECT is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'webhook_deliveries' AND column_name = 'not_before'"
    ).fetchone() == ("YES", None)


def test_the_flip_candidate_is_nullable_with_no_default(db):
    """NULL is "the last derivation agreed with the stored branch", which every row derived before the column says."""
    assert db.execute(
        "SELECT is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'diary_branches' AND column_name = 'flip_candidate'"
    ).fetchone() == ("YES", None)


def test_the_flip_candidate_reaches_a_diary_branches_table_that_already_exists(db):
    """A fresh database proves nothing about the `ADD COLUMN` (`test_schema.py`'s migration section): the column is
    taken away from the existing table, and the migration must put it back."""
    from diffox.service.db import migrate

    def present():
        return db.execute("SELECT count(*) FROM information_schema.columns "
                          "WHERE table_name = 'diary_branches' AND column_name = 'flip_candidate'").fetchone()[0]

    db.execute("ALTER TABLE diary_branches DROP COLUMN flip_candidate")
    assert present() == 0  # the control: the table is the box's, from before the column
    migrate(db)
    assert present() == 1
