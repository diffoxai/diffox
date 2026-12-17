"""What the schema PROMISES, asserted against a real Postgres and never against a fake.

THESE TESTS ASSERT CONSTRAINTS, NOT COLUMNS. A column list drifts with every dashboard
somebody wants; a constraint is the thing that holds when the next writer is in a hurry.
Design §7.2 calls its six rules binding, and every one of them is a constraint or a
column here rather than a convention a reviewer has to remember.

A SKIP IS HONEST AND A MOCK IS NOT. Every assertion below is about what POSTGRES does
with a constraint — `NULLS NOT DISTINCT`, a four-column unique key, a `NOT NULL` on a
jsonb column. A fake would assert what the author believes Postgres does, which is
exactly the belief these tests exist to check, so `tests/service/conftest.py::db` skips
naming `DATABASE_URL_TEST` when there is no database to ask. A suite that only ever
skips this file has not tested the schema, and the report for this task says which of
the two outcomes was observed.

`importorskip` FIRST, for `test_app.py`'s reason: CI syncs `--extra dev`
and a collection error there would turn the whole suite red on a machine that opted
into no database driver.
"""
from __future__ import annotations

import importlib
import json
import pathlib
import re
import uuid

import time

import pytest

from diffox.service import db as db_module

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from psycopg.errors import NotNullViolation, UniqueViolation  # noqa: E402
from psycopg.types.json import Json  # noqa: E402

from diffox.service.db import migrate  # noqa: E402

#: Advanced by `_upsert_outcome` so three "pushes" carry three DIFFERENT timestamps.
#: The default would stamp them from `now()`, which in Postgres is the TRANSACTION
#: timestamp and therefore identical for every row a test writes — so a test that let
#: the default do the work would pass with `created_at` in the unique key, and the
#: mutation that proves rule 5 would be invisible. Three pushes are three transactions,
#: minutes or days apart, and the fixture has to say so.
_PUSH = 0

#: A DEFAULT OF `None` WOULD BE THE BUG THIS FIXTURE IS TESTING FOR. `funnel=None` is a
#: request for SQL NULL — it is what `test_the_funnel_is_not_nullable` asks for — so a
#: signature defaulting to `None` cannot tell "the caller did not care" from "the caller
#: wants NULL", and every insert in this file would carry a NULL funnel and raise. It
#: did, on the first run: two tests failed with `NotNullViolation` from a helper that
#: was not the subject of either. That is `CLAUDE.md`'s absent-key-read-as-a-value class
#: arriving in a keyword argument.
_UNSET = object()


def _insert_review(
    db,
    *,
    installation_id: int = 1,
    repo: str = "o/r",
    pr: int = 7,
    head_sha: str = "abc",
    funnel=_UNSET,
) -> str:
    """One `reviews` row, with a FRESH `review_id` on every call.

    THE FRESH ID IS THE WHOLE POINT AND IT IS EASY TO GET WRONG. `review_id` is the
    primary key (rule 2), so a helper that reused one id would raise `UniqueViolation`
    on the second insert whatever the four-column key said — and
    `test_the_same_head_sha_cannot_be_reviewed_twice` would then pass for a reason it
    does not name, which is this repository's most expensive defect class arriving in a
    test fixture. With a fresh id the only thing left that can collide is rule 1.

    `funnel=None` means SQL NULL and not JSON `null`: `Json(None)` renders the jsonb
    value `null`, which satisfies `NOT NULL` and would make the rule-4 test unfailable.
    """
    review_id = f"r-{uuid.uuid4().hex[:12]}"
    if funnel is _UNSET:
        # A funnel a real review could write: `{}` is jsonb, satisfies rule 4, and says
        # nothing this test cares about.
        funnel = {"lenses_run": 0}
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            review_id,
            installation_id,
            repo,
            pr,
            head_sha,
            None if funnel is None else Json(funnel),
        ),
    )
    return review_id


def _upsert_outcome(db, *, fingerprint: str, outcome: str, reason, review_id) -> None:
    """One verdict, written the way the collector writes it: insert, conflict, ignore.

    `ON CONFLICT` NAMES THE COLUMNS rather than a constraint name, because that is what a
    later writer will type and it is the arbiter inference that has to match the index —
    including its `NULLS NOT DISTINCT`, which is the half of rule 5 that a reader cannot
    see in the column list.

    🔴 `source` IS IN THE LIST AND WAS NOT UNTIL 2026-08-26. It was added to the key
    because two DIFFERENT people writing the same verdict for one finding are two labels
    and the four-column key discarded the second. A writer still typing four columns gets
    `there is no unique or exclusion constraint matching the ON CONFLICT specification` —
    loudly, which is the direction that gets fixed.

    🔴 `typed_id` JOINED IT ON 2026-08-27, and this test is where that arrived: it went
    red with the loud message the paragraph above predicted, which is the whole reason the
    columns are named here instead of the constraint. It is in the key because a verdict
    that resolves to NO finding stores `fingerprint = NULL`, and under `NULLS NOT
    DISTINCT` two unresolvable verdicts in ONE comment are the same row — the `source`
    collapse again, reached through the column added to prevent it.
    """
    global _PUSH
    _PUSH += 1
    db.execute(
        "INSERT INTO outcomes (fingerprint, outcome, reason, review_id, created_at) "
        "VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s)) "
        "ON CONFLICT (fingerprint, outcome, reason, review_id, source, typed_id) "
        "DO NOTHING",
        (fingerprint, outcome, reason, review_id, _PUSH),
    )


def _count_outcomes(db) -> int:
    return db.execute("SELECT count(*) FROM outcomes").fetchall()[0][0]


def test_the_same_head_sha_cannot_be_reviewed_twice(db):
    """§5.4: `reopened` is subscribed, so a fork PR author can close and reopen to
    spend our money with no credentials at all. Same SHA, same review."""
    _insert_review(db, installation_id=1, repo="o/r", pr=7, head_sha="abc")
    with pytest.raises(UniqueViolation):
        _insert_review(db, installation_id=1, repo="o/r", pr=7, head_sha="abc")


def test_a_different_head_sha_is_a_different_review(db):
    _insert_review(db, installation_id=1, repo="o/r", pr=7, head_sha="abc")
    _insert_review(db, installation_id=1, repo="o/r", pr=7, head_sha="def")  # no raise


def test_a_verdict_repeated_across_pushes_is_ONE_row(db):
    """§7.2 rule 5, measured: with `created_at` in the key, one verdict became three
    rows across three pushes."""
    for _ in range(3):
        _upsert_outcome(db, fingerprint="9fbe35", outcome="fixed", reason=None,
                        review_id="r1")
    assert _count_outcomes(db) == 1


#: The numeric columns in this schema that are allowed a `DEFAULT 0`, named as
#: `table.column` so the guard below can SEE the exceptions instead of a reader having to.
#:
#: 🔴 IT IS AN EXCEPTION TO RULE 3 AND NOT A VIOLATION OF IT, and the distinction is the
#: whole reason it can be exempted at all: rule 3 protects a MEASURED field, one where 0
#: and "nobody asked" are different answers. `attempts` is written by the service about
#: its own behaviour — a row nobody has attempted has been attempted zero times, which is
#: knowledge and not absence. `schema.sql` carries the same argument beside the column.
#:
#: IN CODE AND NOT IN A COMMENT, because the guard can read this and cannot read prose.
#: Deleting a name from this set is a one-line mutation that turns the exemption back
#: into a finding, which is what makes the exception itself testable.
#:
#: `site_traffic_days.lost` is the second, by the same argument: a row there exists only because a
#: flush wrote the day, so 0 says "counted, and nothing was dropped" and the missing row is the
#: unknown. `schema.sql` carries the argument beside the column.
_RULE3_EXEMPT = {"webhook_deliveries.attempts", "site_traffic_days.lost"}

#: Every table in `schema.sql`. WRITTEN OUT AND NOT DISCOVERED, so that a table added to
#: the schema and not added here is a visible omission rather than a silent one — a
#: `SELECT` over the whole catalogue would also sweep in whatever else lives in the
#: scratch database.
_TABLES = ("installations", "user_sessions", "payments", "payment_adjustments", "webhook_deliveries", "reviews", "findings", "outcomes",
           "engine_runs", "balance_events", "llm_calls", "actions", "tank_readings", "adaptive_sensitivity_changes",
           "site_traffic", "site_traffic_days", "changes", "releases", "diary_backfills", "diary_branches",
           "summary_calls", "console_questions", "repo_scans", "scan_items", "code_scans", "code_findings",
           "code_finding_closures", "provider_keys", "api_sessions", "api_tokens", "oauth_codes", "auth_events",
           "api_accounts", "work_costs", "console_errors")


def test_every_table_in_the_schema_is_covered_by_the_rule_3_guard(db):
    """The guard's blind spot was the guard's own table list, so the list is asserted.

    🔴 IT SCANNED THREE OF FIVE, AND THE TWO IT SKIPPED WERE THE ONES STILL GROWING.
    `installations` and `webhook_deliveries` were unscanned; Task 4 and Task 5 then added
    `attempts integer NOT NULL DEFAULT 0` to `webhook_deliveries` AFTER the guard was
    written, and the guard could not have objected. A guard that names its own scope by
    hand is a guard whose scope rots, so this test compares the hand-written list against
    what the database actually holds.
    """
    present = {
        r[0]
        for r in db.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    assert set(_TABLES) == present, "the rule-3 guard's table list has drifted"


def test_a_measured_column_has_no_zero_default(db):
    """§7.2 rule 3. `labelled INT DEFAULT 0` cannot tell "nobody asked" from
    "somebody asked and the answer was none".

    🔴 THIS SCANNED `reviews`, `findings` AND `outcomes` ONLY. The two tables it skipped
    are the two that kept growing columns, and the next measured counter added to either
    would have been as unguarded as `attempts` was. All five now, with the one genuine
    exception named in `_RULE3_EXEMPT` — in code, where the guard can see it, instead of
    in a comment where only a reader can.
    """
    rows = db.execute(
        "SELECT table_name, column_name, column_default "
        "FROM information_schema.columns "
        "WHERE table_name = ANY(%s) "
        "AND data_type IN ('integer','bigint','numeric','double precision')",
        (list(_TABLES),),
    ).fetchall()
    offenders = [
        f"{table}.{column}"
        for table, column, default in rows
        if default == "0"
        and not column.endswith("seq")
        and f"{table}.{column}" not in _RULE3_EXEMPT
    ]
    assert offenders == [], offenders


def test_engine_runs_delivery_id_is_NULLABLE_with_no_default(db):
    """The refund's fallback is a property of this column, so it is asserted here.

    🔴 `records.delivery_already_paid` REFUSES TO REFUND AN UNATTRIBUTABLE PAYMENT, and
    "unattributable" is spelled NULL. That reading is only safe while the column stays
    nullable and defaultless: a `DEFAULT ''` or a `NOT NULL` would make every row written
    before the migration either unwritable or falsely attributed to the empty delivery,
    and the reader would go on answering confidently.

    IT IS ALSO WHAT MAKES THE MIGRATION SAFE ON THE LIVE TABLE. No default and no NOT NULL
    is an `ADD COLUMN` that cannot fail on the rows already there and does not rewrite
    them; `test_migrate_is_idempotent` covers the other half, that running it twice is a
    no-op. Both are configuration, which is why they are a test and not a sentence.
    """
    rows = db.execute(
        "SELECT column_name, is_nullable, column_default, data_type "
        "FROM information_schema.columns "
        "WHERE table_name = 'engine_runs' AND column_name = 'delivery_id'").fetchall()
    assert [tuple(r) for r in rows] == [("delivery_id", "YES", None, "text")]


def test_the_funnel_is_not_nullable(db):
    """§7.2 rule 4: a review that published nothing must still be distinguishable
    from a review that never ran, and the funnel is the only thing that does it."""
    with pytest.raises(NotNullViolation):
        _insert_review(db, funnel=None)


def test_findings_carry_no_model_prose_except_a_held_findings_three_fields(db):
    """The columns a later dashboard will want are deliberately absent — with ONE
    exception, by decision: a held finding keeps its claim, failure
    scenario and fix for thirty days so it can be published from the console
    (`schema.sql` says why beside the columns). The quotation and the evidence stay
    absent, and a PUBLISHED finding's three fields are NULL, which
    `tests/service/test_findings_are_kept.py` pins at the row that reaches the table."""
    cols = {r[0] for r in db.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'findings'").fetchall()}
    assert cols & {"claim", "failure_scenario", "fix", "contradicted_by", "evidence"} == {"claim", "failure_scenario", "fix"}


def test_migrate_is_idempotent(db):
    """An operator may run it twice; the second run must be a no-op, not an error.

    NOT "it runs on every service start" — nothing calls `migrate` outside this suite and
    `diffox-migrate`, and wiring it into startup would be wrong (see `db.main`).
    """
    migrate(db)
    migrate(db)


def test_a_server_too_old_for_the_outcomes_key_is_named_and_refused():
    """The one guard that needs no database, and it is here because the alternative
    message sends the operator to the wrong file.

    Rule 5's four-column key is only a key at all because of `NULLS NOT DISTINCT` — a
    verdict with no written reason carries `reason IS NULL`, and under Postgres's
    default a NULL never conflicts with a NULL, so the same verdict WOULD become three
    rows across three pushes exactly as §7.2 measured. That clause arrived in Postgres
    15. On 14 the DDL dies with `syntax error at or near "NOT"`, which reads as a typo
    in `schema.sql` and is not one; `_require_supported` answers with the version it
    found and the version it needs, the same way `ConfigurationError` answers with the
    name of a variable instead of with a message about base 10.
    """
    from diffox.service.db import MINIMUM_SERVER_VERSION, UnsupportedServerVersion, _require_supported

    _require_supported(MINIMUM_SERVER_VERSION)  # no raise
    _require_supported(MINIMUM_SERVER_VERSION + 10_000)  # no raise
    with pytest.raises(UnsupportedServerVersion) as excinfo:
        _require_supported(140_000)
    assert "14" in str(excinfo.value) and "15" in str(excinfo.value)


def test_the_status_vocabulary_the_schema_DOCUMENTS_is_the_one_the_code_ACCEPTS():
    """§4.4: `installations.status ∈ {pending, allowed, blocked}`, and it is unambiguous.

    🔴 THE SCHEMA COMMENT TOLD AN OPERATOR TO WRITE 'active' AND THE CODE ONLY EVER
    ACCEPTED 'allowed'. Nothing on this branch writes an `installations` row — the plan
    says a human sets this column by hand until §4 ships — so the comment IS the
    operating instruction, and it was wrong. The failure it produced is silent and
    total: a customer who is on the allowlist, whose every delivery answers 202 with
    `not_allowed`, and whose reviews simply never run.

    `webhook.py` spotted the contradiction and declined to fix it, on the argument that
    "reconciling it means editing a schema comment that belongs to another task". That is
    the wrong call for a cross-task review to inherit: the two halves of one rule are the
    thing that has to agree, and neither task owns the agreement.

    NO DATABASE NEEDED, deliberately — this asserts what the FILE says, which is what a
    human reads before typing an INSERT by hand.

    IT FORBIDS THE SQL-LITERAL FORM AND NOT THE WORD. The historical note beside the
    column has to be able to name what went wrong, and a rule that made the record
    unwritable would be paid for the next time somebody "tidies" the column back. What
    may not appear is a quoted value an operator can copy straight into an INSERT, so the
    only single-quoted statuses in the file are the ones that work.
    """
    pytest.importorskip("fastapi", reason="the `service` extra is not installed")
    from diffox.service.db import schema_sql
    from diffox.service.webhook import ALLOWED_STATUS

    sql = schema_sql()
    assert f"'{ALLOWED_STATUS}'" in sql, "the schema never names the value the code wants"
    assert "'active'" not in sql, "the schema still documents a status nothing accepts"


def test_a_status_outside_the_specs_three_values_is_REFUSED_by_the_column(db):
    """Invalid by construction beats invalid caught, which `queue.Outcome` argues one
    module over and this column had no way to do.

    Without a CHECK, 'active' inserts cleanly and reads as not-allowed — a typo that
    costs a customer every review they were entitled to, and that no test could see
    because no test used the word. The constraint is what turns "a comment somebody has
    to read" into "a row Postgres will not hold".
    """
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO installations (installation_id, account_login, status) "
            "VALUES (%s, %s, %s)",
            (99_401, "acct-typo", "active"),
        )


def test_the_three_values_the_spec_names_are_all_ACCEPTED(db):
    """The other direction, and it is what stops the CHECK being written too tight.

    A constraint that refused `blocked` would be as expensive as the typo it prevents,
    in the direction nobody tests for — so all three of §4.4's values are inserted here
    rather than only the one the happy path uses.
    """
    for i, status in enumerate(("pending", "allowed", "blocked")):
        db.execute(
            "INSERT INTO installations (installation_id, account_login, status) "
            "VALUES (%s, %s, %s)",
            (99_410 + i, f"acct-{status}", status),
        )


# ------------------------------------------------------ the migration section lands
#
# 🔴 A FRESH DATABASE PROVES NOTHING HERE. `schema.sql`'s migration section exists for
# databases that ALREADY have the table, where `CREATE TABLE IF NOT EXISTS` applies
# nothing — the file's own header calls believing otherwise "the silent-no-op class this
# repository already pays for elsewhere". A test that only ever ran `migrate()` against
# an empty database would be green while the statement it is checking never ran on the
# one machine it was written for. So this puts the OLD constraint back and migrates over
# it, which is the deployment box's situation exactly.

_OLD_STATES = (
    "'received', 'pending', 'forged', 'bot_loop', 'not_allowed', "
    "'unknown_installation', 'capped', 'no_trigger', 'duplicate', "
    "'db_timeout', 'db_unavailable', 'replay', 'claimed', 'done', 'failed'"
)


def _put_the_old_constraint_back(conn):
    """Re-narrow the vocabulary to what it was before `installation_recorded`.

    🔴 `NOT VALID`, AND WITHOUT IT THIS TEST DEPENDS ON THE FILE ORDER. `ADD CONSTRAINT
    ... CHECK` SCANS THE EXISTING ROWS, so re-adding a NARROWER constraint fails outright
    when any test that ran earlier has committed a delivery in one of the states the old
    list does not have. Under `--shuffle-seed=1` the order happened to be safe; CI's own
    seed found it, and it was merged red once because `gh pr checks` was being read
    through a grep for two names instead of in full.

    `NOT VALID` skips the scan of existing rows and still enforces the constraint on every
    INSERT — which is exactly and only what these two tests assert.
    """
    conn.execute("ALTER TABLE webhook_deliveries "
                 "DROP CONSTRAINT webhook_deliveries_state_is_known")
    conn.execute("ALTER TABLE webhook_deliveries "
                 "ADD CONSTRAINT webhook_deliveries_state_is_known "
                 f"CHECK (state IN ({_OLD_STATES})) NOT VALID")


def test_the_OLD_constraint_really_does_refuse_the_new_value(db):
    """The control. Without this, the test below could pass because the ALTER did
    nothing AND the old constraint had never refused anything — two ways to be green
    that look identical from the outside."""
    import psycopg

    _put_the_old_constraint_back(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO webhook_deliveries (delivery_id, event, body, state) "
            "VALUES ('d-old', 'installation', %s, 'installation_recorded')",
            (b"{}",),
        )
    db.rollback()


def test_migrate_REPLACES_a_constraint_on_a_table_that_already_exists(db):
    """The case the migration section was written for, and the only one that could have
    been silently broken."""
    from diffox.service.db import migrate

    _put_the_old_constraint_back(db)
    migrate(db)
    db.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state) "
        "VALUES ('d-migrated', 'installation', %s, 'installation_recorded')",
        (b"{}",),
    )
    state = db.execute(
        "SELECT state FROM webhook_deliveries WHERE delivery_id = 'd-migrated'"
    ).fetchone()[0]
    assert state == "installation_recorded"


def test_migrate_is_still_a_NO_OP_the_second_time(db):
    """`diffox-migrate` may be run again at any time. The DROP is `IF EXISTS` and the
    ADD is reached with the constraint already gone, so a second pass must neither fail
    nor leave two."""
    from diffox.service.db import migrate

    migrate(db)
    migrate(db)
    count = db.execute(
        "SELECT count(*) FROM pg_constraint WHERE conname = %s",
        ("webhook_deliveries_state_is_known",),
    ).fetchone()[0]
    assert count == 1, f"{count} copies of the constraint after migrating twice"


#: Every CHECK `schema.sql` adds, and whether it is added inside a guarded block (`DO $$ BEGIN … EXCEPTION WHEN
#: duplicate_object`). An unguarded add runs on every pass, so the file drops it first and a rollback runs it again.
_ADDED_CHECK = re.compile(r"(DO \$\$ BEGIN\s+)?ALTER TABLE\s+\w+\s+ADD CONSTRAINT\s+(\w+)\s+CHECK\b")


def test_every_check_the_file_drops_and_adds_again_is_added_not_valid(db):
    """A ROLLBACK RUNS THE OLDER FILE'S RE-ADDS, each with that release's own list, and a CHECK added without `NOT VALID`
    scans every row already in the table: one row holding a value the older list lacks and the rollback's schema step
    fails, which leaves the API and the workers stopped (`schema.sql`, beside `webhook_deliveries_state_is_known`).
    Postgres records a `NOT VALID` add as `convalidated = false`, so the database this file built says which re-adds
    would scan. A guarded add is not one: an older file's meets the constraint already there and leaves it."""
    from diffox.service.db import schema_sql

    readded = {name for guarded, name in _ADDED_CHECK.findall(schema_sql()) if not guarded}
    # the floor and the positive control: the pattern's own home, and the table the rollback was found on
    assert {"webhook_deliveries_state_is_known", "site_traffic_kind_is_one_the_code_writes"} <= readded, readded
    validated = dict(db.execute("SELECT conname, convalidated FROM pg_constraint WHERE contype = 'c' AND conname = ANY(%s)",
                                (sorted(readded),)).fetchall())
    assert set(validated) == readded, f"in the file but not in the database: {readded - set(validated)}"
    assert sorted(name for name, valid in validated.items() if valid) == []


#: `schema.sql`'s re-add of the delivery states: the list, and whatever follows it up to the semicolon.
_STATES_READDED = re.compile(r"ALTER TABLE webhook_deliveries\s+ADD CONSTRAINT webhook_deliveries_state_is_known\s+"
                             r"CHECK \(state IN \((?P<states>[^)]*)\)\)(?P<tail>[^;]*);")


def test_a_rollback_puts_a_narrower_state_list_back_over_a_delivery_in_the_state_it_lacks(db):
    """The rollback the test above is about, replayed on the table most likely to meet it: a release adds a delivery state
    and records deliveries in it, and the release before re-adds ITS list, which is THIS FILE'S STATEMENT without that
    state. The re-add must go through and keep the delivery; the narrower list must still refuse a NEW delivery in that
    state, which is the control that the list really is in force."""
    import psycopg

    from diffox.service.db import schema_sql

    found = _STATES_READDED.findall(schema_sql())
    assert len(found) == 1, f"{len(found)} re-adds of the state list in schema.sql"
    states, tail = found[0]
    listed = [s.strip() for s in states.split(",")]
    assert "'installation_recorded'" in listed                              # the state this replay leaves out
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, body, state) "
               "VALUES ('d-newer', 'installation', %s, 'installation_recorded')", (b"{}",))
    older = ", ".join(s for s in listed if s != "'installation_recorded'")
    db.execute("ALTER TABLE webhook_deliveries DROP CONSTRAINT webhook_deliveries_state_is_known")
    db.execute(f"ALTER TABLE webhook_deliveries ADD CONSTRAINT webhook_deliveries_state_is_known "
               f"CHECK (state IN ({older})){tail}")
    assert db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = 'd-newer'").fetchone()[0] == \
        "installation_recorded"
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():           # a savepoint: the expected error must not abort the fixture's transaction
            db.execute("INSERT INTO webhook_deliveries (delivery_id, event, body, state) "
                       "VALUES ('d-new', 'installation', %s, 'installation_recorded')", (b"{}",))


def test_the_migration_has_a_NAMED_command_and_it_resolves():
    """A deploy step that is a python heredoc in somebody's notes is a step that gets
    skipped. This one has a name, and the name has to point at something."""
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[2]
    scripts = tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"]
    assert "diffox-migrate" in scripts

    module, _, attribute = scripts["diffox-migrate"].partition(":")
    resolved = getattr(importlib.import_module(module), attribute)
    assert callable(resolved)


def test_NO_SERVICE_applies_the_schema_and_that_is_deliberate():
    """🔴 `ALTER TABLE ... ADD CONSTRAINT` TAKES AN ACCESS EXCLUSIVE LOCK, and a worker
    holding a claim holds row locks on `webhook_deliveries` for as long as a review runs
    — up to `engine.TIMEOUT_S`. A service that migrated at startup would wait on that lock
    mid-review and put every other reader of the table behind it in the queue.

    Three docstrings said "it runs on every service start" while nothing called it. The
    text was fixed rather than the code, and this is what stops the obvious-looking change
    from being made later without the argument being read.
    """
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox" / "service"
    callers = {
        path.name
        for path in root.glob("*.py")
        if re.search(r"^\s*migrate\(", path.read_text(encoding="utf-8"), re.MULTILINE)
    }
    assert callers <= {"db.py"}, (
        f"{sorted(callers)} calls `migrate()`. If a service is meant to apply the schema "
        "now, the lock argument above has to be answered first — see `db.main`."
    )


def test_a_MIGRATION_THAT_CANNOT_GET_ITS_LOCK_FAILS_INSTEAD_OF_QUEUEING(
        db, another_connection):
    """🔴 THE DEPLOY THAT COULD TAKE THE SERVICE DOWN, as an assertion.

    The deploy runbook says the schema is applied by hand ON PURPOSE — "no
    service applies it, and wiring one to would be wrong" — because
    `ALTER TABLE ... ADD CONSTRAINT` takes an ACCESS EXCLUSIVE lock.
    The box's deploy script applies it anyway, mid-deploy, with the worker still
    running. Two documents, opposite instructions, and the one that runs is the script.

    A worker mid-review holds a transaction that has read `installations`, so it holds
    ACCESS SHARE on that table until the review ends — up to `engine.TIMEOUT_S`, which is
    55 minutes. The ALTER does not merely wait: every later reader queues BEHIND it, so
    one slow review plus one deploy is an outage rather than a slow deploy.

    THE ERROR TYPE IS THE ASSERTION. `statement_timeout` is set as a floor so this test
    can never hang the suite the way the deploy would hang the box — and asserting
    `LockNotAvailable` rather than "something was raised" is what separates the ceiling
    under test from that floor. Without it a `migrate` that set no `lock_timeout` at all
    would still raise, and this test would pass on the defect it exists to catch.
    """
    import psycopg

    other = another_connection()
    other.execute("SET statement_timeout = '20s'")
    db.execute("LOCK TABLE installations IN ACCESS EXCLUSIVE MODE")

    began = time.monotonic()
    with pytest.raises(psycopg.errors.LockNotAvailable):
        db_module.migrate(other, lock_timeout_ms=200)
    waited = time.monotonic() - began

    # A CEILING WITH ROOM, not a stopwatch: the assertion is that it gave up in the
    # region of its own timeout rather than in the region of a review, and a tight bound
    # here would be a flake on a loaded machine.
    assert waited < 10.0, f"waited {waited:.1f}s for a 200ms lock_timeout"


def test_the_BACKFILL_fills_a_row_queued_before_the_column_existed(db):
    """🔴 NULL BİR SATIRI HİÇBİR WORKER ALMAZ.

    `queue.installations_with_pending` NULL bir `installation_id`'yi hiç adlandırmaz, yani
    sütun eklenmeden önce kuyruğa girmiş bir satır süresiz oturur. Bir kerelik onarım
    `_REJOIN_OUTCOMES`'ın desenini izliyor: `schema.sql` içinde DEĞİL, çünkü o dosya DDL ve
    orada duran bir veri onarımı ancak migrasyonun TAMAMI koşularak sınanabilir — ve o
    migrasyon ACCESS EXCLUSIVE alır.
    """
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO webhook_deliveries (delivery_id, event, body, state, "
            "signature_ok, installation_id) "
            "VALUES ('d-before-column', 'pull_request', %s, 'pending', true, NULL)",
            (json.dumps({"installation": {"id": 11_301}}).encode(),))

    wrote = db_module.backfill_delivery_installation(db)

    assert wrote >= 1, "onarım hiçbir satır yazmadı"
    with db.cursor() as cur:
        cur.execute("SELECT installation_id FROM webhook_deliveries "
                    "WHERE delivery_id = 'd-before-column'")
        assert cur.fetchone() == (11_301,)


@pytest.mark.parametrize("body,why", [
    (b"not json at all", "geçerli UTF-8 ama JSON değil"),
    (b"\xff\xfe", "geçersiz UTF-8 — SQL'de `convert_from` BURADA fırlatıyordu"),
    (b'{"installation": {"id": "not-a-number"}}', "id sayı değil"),
    (b'{"repository": {}}', "installation anahtarı yok"),
])
def test_the_backfill_leaves_an_UNREADABLE_body_alone_instead_of_failing_the_deploy(
        db, body, why):
    """🔴 DÖRT ŞEKİL, VE İKİNCİSİ İLK SÜRÜMÜ DÜŞÜRÜRDÜ.

    Onarım önce SQL'deydi ve `convert_from(body,'UTF8')::jsonb` cast'ini regex'lerle
    koruyordu — ama `convert_from`'un KENDİSİ aynı `WHERE` içindeki hiçbir bekçi
    yardım edemeden fırlatıyor: PG16'da ölçüldü,
    `invalid byte sequence for encoding "UTF8": 0xff`. Yani tek bir non-UTF-8 teslimat,
    tekerlek çoktan kurulmuşken migrasyonu düşürürdü — bekçinin önlemek için yazıldığı
    durumun ta kendisi. Koşarak bulundu, okunarak değil.

    Satır NULL kalıyor ve `scan_stranded` bildiriyor: görünür bir son, çökmeden iyi.
    """
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO webhook_deliveries (delivery_id, event, body, state, "
            "signature_ok, installation_id) "
            "VALUES ('d-unreadable', 'pull_request', %s, 'pending', true, NULL)",
            (body,))

    db_module.backfill_delivery_installation(db)   # fırlatmamalı — hiçbir şekilde

    with db.cursor() as cur:
        cur.execute("SELECT installation_id FROM webhook_deliveries "
                    "WHERE delivery_id = 'd-unreadable'")
        assert cur.fetchone() == (None,), why
