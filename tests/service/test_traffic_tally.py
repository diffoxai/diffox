"""The two tables and the in-memory tally that fills them.

THIS FILE'S OWN DAY IS 2031-03-04: nothing else writes it, and every assertion that reads the
database reads the rows of that day and no other. The `db` fixture rolls back, and `flush` never
commits (the opener's context manager does), so nothing here outlives its test.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
from contextlib import contextmanager

import psycopg
import pytest

from diffox.service import traffic

pytestmark = pytest.mark.usefixtures("_database_gate")

UTC = dt.timezone.utc
DAY = dt.date(2031, 3, 4)
NOON = dt.datetime(2031, 3, 4, 12, 0, tzinfo=UTC)


def CLOCK():
    return NOON


class _Clock:
    """A clock a test moves. A fixed one cannot tell 'the interval has passed' from 'it never will'."""

    def __init__(self, now: dt.datetime = NOON) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=seconds)


def _open(conn):  # the opener shape test_growth_page.py uses
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _add(tally, kind, path, source, *, times=1):
    for _ in range(times):
        tally.add(kind, path, source)


def _rows(db):
    return db.execute("SELECT kind, path, source, n FROM site_traffic WHERE day = %s ORDER BY 1, 2, 3",
                      (DAY,)).fetchall()


def _lost(db):
    return db.execute("SELECT lost FROM site_traffic_days WHERE day = %s", (DAY,)).fetchone()


def test_the_tables_hold_no_column_that_could_name_a_visitor(db):
    def cols(table):
        return {r[0] for r in db.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))}

    assert cols("site_traffic") == {"day", "kind", "path", "source", "n"}
    # NO TIME FINER THAN THE DAY, in either table: a `first_at` once stood here, which nothing read and which the
    # design's anti-goals forbid; the first day counted is `min(day)`.
    assert cols("site_traffic_days") == {"day", "lost"}


def test_every_kind_the_code_writes_is_one_the_table_takes(db):
    # a floor, so that the loop below cannot be vacuous
    assert len(traffic.KINDS) >= 5
    for kind in traffic.KINDS:
        db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, '/', 'direct', 1)",
                   (DAY, kind))
    assert {r[0] for r in _rows(db)} == set(traffic.KINDS)
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():           # a savepoint: the expected error must not abort the fixture's transaction
            db.execute("INSERT INTO site_traffic (day, kind, path, source, n) "
                       "VALUES (%s, 'not_a_kind', '/', 'direct', 1)", (DAY,))


_KINDS_BEFORE_2026_11_07 = "'view', 'arrival', 'press', 'share_x', 'share_linkedin'"


def _the_kind_list_before_2026_11_07(conn):
    """The table as every deployment held it before `shown`, `shown_arrival` and `bot`. `NOT VALID` for the reason
    `test_schema._put_the_old_constraint_back` gives: re-adding a narrower CHECK scans the rows, and another file may
    have committed a row of a new kind; `NOT VALID` skips the scan and still refuses every INSERT, which is all the two
    tests below ask of it."""
    conn.execute("ALTER TABLE site_traffic DROP CONSTRAINT site_traffic_kind_is_one_the_code_writes")
    conn.execute("ALTER TABLE site_traffic ADD CONSTRAINT site_traffic_kind_is_one_the_code_writes "
                 f"CHECK (kind IN ({_KINDS_BEFORE_2026_11_07})) NOT VALID")


def test_the_old_kind_list_really_refuses_the_new_kinds(db):
    """The control for the test below: without it, a migration that did nothing would pass beside a list that never
    refused anything."""
    _the_kind_list_before_2026_11_07(db)
    for kind in ("shown", "shown_arrival", "bot", "install"):
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, '/', 'direct', 1)",
                           (DAY, kind))


def test_migrate_widens_the_kind_list_of_a_table_that_already_exists(db):
    """The case the migration in `schema.sql` was written for: a deployment's table, created with the old list, takes the
    new kinds after one `migrate`, and keeps refusing a kind nobody writes."""
    from diffox.service.db import migrate

    _the_kind_list_before_2026_11_07(db)
    migrate(db)
    for kind in ("shown", "shown_arrival", "bot", "install"):
        db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, '/', 'direct', 1)",
                   (DAY, kind))
    assert {r[0] for r in _rows(db)} == {"shown", "shown_arrival", "bot", "install"}
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, 'not_a_kind', '/', 'x', 1)",
                       (DAY,))
    count = db.execute("SELECT count(*) FROM pg_constraint WHERE conname = 'site_traffic_kind_is_one_the_code_writes'"
                       ).fetchone()[0]
    assert count == 1, f"{count} copies of the constraint after the migration"


#: `schema.sql`'s re-add of the kind list: the list, and whatever follows it up to the semicolon (`NOT VALID`, today).
_KIND_LIST_READDED = re.compile(r"ALTER TABLE site_traffic\s+ADD CONSTRAINT site_traffic_kind_is_one_the_code_writes\s+"
                                r"CHECK \(kind IN \((?P<kinds>[^)]*)\)\)(?P<tail>[^;]*);")


def test_a_rollback_puts_a_narrower_kind_list_back_over_rows_of_the_kind_it_lacks(db):
    """THE ROLLBACK `schema.sql` MUST SURVIVE (its comment beside the constraint): the release before a new kind re-adds
    its own list over a table that already holds rows of that kind, and a deploy whose schema step fails leaves the API
    and the workers stopped. That release's statement is THIS FILE'S with the new kind left out, so each kind in turn is
    the one left out. The re-add must go through and keep the row; and the narrower list must still refuse a NEW row of
    that kind, which is the control that the list really is in force, and all the older code needs of it."""
    from diffox.service.db import schema_sql

    found = _KIND_LIST_READDED.findall(schema_sql())
    assert len(found) == 1, f"{len(found)} re-adds of the kind list in schema.sql"
    kinds, tail = found[0]
    listed = [k.strip() for k in kinds.split(",")]
    assert len(traffic.KINDS) >= 5 and {f"'{k}'" for k in traffic.KINDS} <= set(listed)    # the floor: not vacuous
    for kind in traffic.KINDS:
        db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, '/', 'direct', 1)", (DAY, kind))
    for kind in traffic.KINDS:
        older = ", ".join(k for k in listed if k != f"'{kind}'")
        db.execute("ALTER TABLE site_traffic DROP CONSTRAINT site_traffic_kind_is_one_the_code_writes")
        db.execute(f"ALTER TABLE site_traffic ADD CONSTRAINT site_traffic_kind_is_one_the_code_writes "
                   f"CHECK (kind IN ({older})){tail}")
        assert db.execute("SELECT count(*) FROM site_traffic WHERE kind = %s", (kind,)).fetchone()[0] == 1, kind
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():           # a savepoint: the expected error must not abort the fixture's transaction
                db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, '/new', 'direct', 1)",
                           (DAY, kind))


def test_a_flush_writes_the_counts_and_the_day(db):
    t = traffic.Tally(_open(db), clock=CLOCK)
    _add(t, "view", "/", "google", times=2)
    t.add("arrival", "/", "google")
    t.flush()
    assert _rows(db) == [("arrival", "/", "google", 1), ("view", "/", "google", 2)]
    assert _lost(db) == (0,)
    assert t.pending() == {}


def test_a_second_flush_adds_to_the_first(db):            # upsert, not overwrite
    t = traffic.Tally(_open(db), clock=CLOCK)
    _add(t, "view", "/", "google", times=2)
    t.flush()
    t.add("view", "/", "google")
    t.flush()
    assert _rows(db) == [("view", "/", "google", 3)]
    assert _lost(db) == (0,)


def test_a_quiet_flush_still_records_that_the_day_was_counted(db):
    traffic.Tally(_open(db), clock=CLOCK).flush()
    assert db.execute("SELECT count(*) FROM site_traffic_days WHERE day = %s", (DAY,)).fetchone() == (1,)
    assert _rows(db) == []


def test_a_day_in_the_batch_is_recorded_as_counted_even_when_the_flush_runs_after_midnight(db):
    clock = _Clock()
    t = traffic.Tally(_open(db), clock=clock)
    t.add("view", "/", "google")
    clock.now = dt.datetime(2031, 3, 5, 0, 0, 1, tzinfo=UTC)      # the flush's own "today" is the next day
    t.flush()
    assert _rows(db) == [("view", "/", "google", 1)]
    assert _lost(db) == (0,), "the day the counts belong to was recorded, not only the day the flush ran"


def test_a_failed_flush_keeps_the_counts_for_the_next_one(db, caplog):
    calls = []

    @contextmanager
    def _fails_once():
        calls.append(1)
        if len(calls) == 1:
            raise psycopg.errors.UndefinedTable('relation "site_traffic" does not exist')
        yield db

    t = traffic.Tally(_fails_once, clock=CLOCK)
    t.add("view", "/", "google")
    with caplog.at_level(logging.WARNING, logger=traffic.logger.name):
        t.flush()                                       # returns normally
    assert t.pending() == {(DAY, "view", "/", "google"): 1}
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "UndefinedTable" in warnings[0].getMessage()
    assert _rows(db) == []
    t.add("view", "/", "google")                        # a count that arrives between the two flushes
    t.flush()
    assert len(calls) == 2
    assert _rows(db) == [("view", "/", "google", 2)]
    assert t.pending() == {}


def test_a_failure_at_the_commit_keeps_the_batch_for_the_next_flush(db):
    @contextmanager
    def _fails_at_the_commit():             # the opener's own exit is where the commit happens
        yield db
        raise psycopg.errors.OperationalError("the commit did not happen")

    t = traffic.Tally(_fails_at_the_commit, clock=CLOCK)
    t.add("view", "/", "google")
    t.flush()
    assert t.pending() == {(DAY, "view", "/", "google"): 1}


def test_counts_past_the_ceiling_are_recorded_as_lost(db):
    t = traffic.Tally(_open(db), clock=CLOCK, max_keys=2)
    for p in ("/a", "/b", "/c", "/d"):
        t.add("view", p, "direct")
    t.flush()
    assert len(_rows(db)) == 2
    assert _lost(db) == (2,)


def test_a_key_already_pending_still_counts_at_the_ceiling(db):
    t = traffic.Tally(_open(db), clock=CLOCK, max_keys=1)
    for _ in range(3):
        t.add("view", "/a", "direct")
    t.add("view", "/b", "direct")
    t.flush()
    assert _rows(db) == [("view", "/a", "direct", 3)]
    assert _lost(db) == (1,)


def test_the_ceiling_holds_when_a_failed_batch_is_put_back(db):
    fail_once = [True]

    @contextmanager
    def _opener():
        if fail_once:
            fail_once.pop()
            # while the write is in flight, new keys fill the ceiling the swapped-out batch left empty
            _add(t, "view", "/c", "direct")
            _add(t, "view", "/d", "direct")
            raise psycopg.errors.OperationalError("down")
        yield db

    t = traffic.Tally(_opener, clock=CLOCK, max_keys=2)
    _add(t, "view", "/a", "direct")
    _add(t, "view", "/b", "direct")
    t.flush()                                                     # fails: /a and /b no longer fit
    assert sorted(key[2] for key in t.pending()) == ["/c", "/d"]
    t.flush()
    assert [r[1] for r in _rows(db)] == ["/c", "/d"]
    assert _lost(db) == (2,)


def test_counts_already_lost_survive_a_failed_flush(db):
    broken = {"on": True}

    @contextmanager
    def _opener():
        if broken["on"]:
            raise psycopg.errors.OperationalError("down")
        yield db

    t = traffic.Tally(_opener, clock=CLOCK, max_keys=1)
    _add(t, "view", "/a", "direct")
    _add(t, "view", "/b", "direct")                                       # /b is past the ceiling: lost
    t.flush()
    broken["on"] = False
    t.flush()
    assert _rows(db) == [("view", "/a", "direct", 1)]
    assert _lost(db) == (1,)


def test_the_table_refuses_a_count_of_zero_and_a_negative_loss(db):
    for statement in ("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, 'view', '/', 'direct', 0)",
                      "INSERT INTO site_traffic_days (day, lost) VALUES (%s, -1)"):
        # A manual savepoint, for the reason `test_the_limits_the_code_checks_are_the_limits_the_table_enforces` gives.
        db.execute("SAVEPOINT refused")
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(statement, (DAY,))
        db.execute("ROLLBACK TO SAVEPOINT refused")


def test_the_rows_are_written_in_key_order_so_two_workers_take_their_locks_in_one_order():
    class _Recorder:
        """A connection that only remembers what it was asked to write: the order is the claim, and the
        database tests above are what say the rows are right."""
        def __init__(self):
            self.written = []

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def executemany(self, sql, rows):
            self.written.append((sql, list(rows)))

    recorder = _Recorder()
    t = traffic.Tally(_open(recorder), clock=CLOCK)
    added = [("view", "/b"), ("view", "/a"), ("arrival", "/b")]
    assert added != sorted(added), "the control: they are not added in key order"
    for kind, path in added:
        t.add(kind, path, "direct")
    t.flush()
    counts = [row[:4] for sql, rows in recorder.written if "site_traffic (" in sql for row in rows]
    assert len(counts) == 3 and counts == sorted(counts)


def test_the_limits_the_code_checks_are_the_limits_the_table_enforces(db):
    """`MAX_PATH` and `MAX_SOURCE` are the code's copy of two `CHECK`s; the table is asked where it stands."""
    def _takes(path: str, source: str) -> bool:
        # A manual savepoint and not `db.transaction()`: on a connection with no transaction open yet, that
        # is a real one and COMMITS, which would leave the accepted row behind for the next test to read.
        db.execute("SAVEPOINT limits")
        try:
            db.execute("INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, 'view', %s, %s, 1)",
                       (DAY, path, source))
        except psycopg.errors.CheckViolation:
            db.execute("ROLLBACK TO SAVEPOINT limits")
            return False
        db.execute("RELEASE SAVEPOINT limits")
        return True

    assert _takes("/" * traffic.MAX_PATH, "s" * traffic.MAX_SOURCE)
    assert not _takes("/" * (traffic.MAX_PATH + 1), "s")
    assert not _takes("/", "s" * (traffic.MAX_SOURCE + 1))


def test_a_count_the_table_would_refuse_is_lost_and_does_not_block_the_rest(db):
    t = traffic.Tally(_open(db), clock=CLOCK)
    t.add("view", "/", "direct")
    t.add("not_a_kind", "/", "direct")
    t.add("view", "/" * (traffic.MAX_PATH + 1), "direct")
    t.add("view", "/", "s" * (traffic.MAX_SOURCE + 1))
    t.flush()
    assert _rows(db) == [("view", "/", "direct", 1)]
    assert _lost(db) == (3,)
    assert t.pending() == {}


@pytest.mark.parametrize("path, source", [
    pytest.param("/blog/a\x00b", "direct", id="nul-in-path"),
    pytest.param("/blog/ok", "a\x00b", id="nul-in-source"),
    pytest.param("/blog/\udcff", "direct", id="lone-surrogate-in-path"),
    pytest.param("/blog/ok", "a\udcffb", id="lone-surrogate-in-source"),
])
def test_text_postgres_cannot_hold_is_lost_and_does_not_block_the_rest(db, path, source):
    """A NUL, and a string that does not encode to UTF-8, each fail the whole write: the batch would be put
    back and retried every interval with every good count stuck behind it."""
    t = traffic.Tally(_open(db), clock=CLOCK)
    t.add("view", "/blog/good", "direct")
    t.add("view", path, source)
    assert len(t.pending()) == 1, "the unwritable key must not be in the batch at all"
    t.flush()
    assert _rows(db) == [("view", "/blog/good", "direct", 1)]
    assert _lost(db) == (1,)
    assert t.pending() == {}


def test_the_day_is_the_utc_day_of_the_clock():
    # 23:30 at UTC-5 is already the next day at UTC
    west = dt.timezone(dt.timedelta(hours=-5))
    t = traffic.Tally(None, clock=lambda: dt.datetime(2031, 3, 4, 23, 30, tzinfo=west))
    t.add("view", "/", "direct")
    assert t.pending() == {(dt.date(2031, 3, 5), "view", "/", "direct"): 1}


def test_pending_is_a_copy():
    t = traffic.Tally(None, clock=CLOCK)
    t.add("view", "/", "direct")
    t.pending().clear()
    assert t.pending() == {(DAY, "view", "/", "direct"): 1}


def test_a_tally_with_no_opener_writes_nothing_and_keeps_its_counts(caplog):
    t = traffic.Tally(None, clock=CLOCK)
    _add(t, "view", "/", "direct", times=2)
    with caplog.at_level(logging.DEBUG, logger=traffic.logger.name):
        t.flush()
    assert t.pending() == {(DAY, "view", "/", "direct"): 2}
    assert caplog.records == [], "having nowhere to write is not a failure to write"


def test_due_waits_for_the_interval():
    clock = _Clock()
    t = traffic.Tally(None, clock=clock)
    clock.advance(59)
    assert t.due() is False
    clock.advance(1)
    assert t.due() is True


def test_due_counts_from_the_last_flush(db):
    clock = _Clock()
    t = traffic.Tally(_open(db), clock=clock)
    clock.advance(60)
    assert t.due() is True
    t.flush()
    clock.advance(59)
    assert t.due() is False
    clock.advance(1)
    assert t.due() is True


def test_a_failed_flush_does_not_make_the_next_request_try_again(db):
    clock = _Clock()

    @contextmanager
    def _down():
        raise psycopg.errors.OperationalError("down")
        yield  # pragma: no cover

    t = traffic.Tally(_down, clock=clock)
    clock.advance(60)
    t.flush()
    assert t.due() is False, "a dead database is tried once an interval, not once a request"


@pytest.fixture
def thread_starts(monkeypatch):
    """The threads `traffic` starts, counted. Nothing else can tell 'kick started nothing' from 'kick has not
    got round to it yet', because a thread's work is asynchronous and its absence is not."""
    starts = []
    real = threading.Thread

    class _Counting(real):
        def start(self):
            starts.append(self.name)
            super().start()

    monkeypatch.setattr(traffic.threading, "Thread", _Counting)
    return starts


def test_kick_flushes_on_a_background_thread_once_the_interval_has_passed(db, thread_starts):
    clock = _Clock()
    done = threading.Event()

    @contextmanager
    def _opener():
        try:
            yield db
        finally:
            done.set()

    t = traffic.Tally(_opener, clock=clock)
    t.add("view", "/", "google")
    t.kick()
    assert thread_starts == [] and t.pending(), "not due yet: nothing may have started"
    clock.advance(60)
    t.kick()
    assert done.wait(5), "the flush never ran"
    assert len(thread_starts) == 1
    assert _rows(db) == [("view", "/", "google", 1)]


def test_a_second_kick_while_a_flush_is_running_starts_nothing(db, thread_starts):
    clock = _Clock()
    entered, release, done = threading.Event(), threading.Event(), threading.Event()

    @contextmanager
    def _opener():
        entered.set()
        release.wait(5)
        try:
            yield db
        finally:
            done.set()

    t = traffic.Tally(_opener, clock=clock)
    clock.advance(60)
    t.kick()
    assert entered.wait(5)
    clock.advance(60)                       # due again, while the first flush is still inside the opener
    assert t.due() is True
    t.kick()
    assert len(thread_starts) == 1
    release.set()
    assert done.wait(5)


def _sources_added(t, names, *, kind="view", path="/"):
    for name in names:
        t.add(kind, path, name)


def _invented(n):
    return [f"invented-{i}" for i in range(n)]


def test_the_names_a_day_can_add_are_bounded_and_the_rest_fold_into_other():
    """Any value of the right shape is a channel's name (`normalise`), so a `?ref=` from anybody is a new row of a
    table nothing prunes. The count is kept and the name is not."""
    t = traffic.Tally(None, clock=CLOCK)
    cap = traffic.MAX_NEW_SOURCES_PER_DAY
    names = _invented(cap + 5)
    _sources_added(t, names)
    assert t.pending() == {**{(DAY, "view", "/", name): 1 for name in names[:cap]},
                           (DAY, "view", "/", traffic.OVERFLOW): 5}


def test_a_name_already_admitted_keeps_its_own_row_past_the_cap_and_a_new_one_folds_on_every_page():
    t = traffic.Tally(None, clock=CLOCK)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY)
    _sources_added(t, names)
    t.add("view", "/", names[0])                       # admitted earlier: still its own row
    t.add("view", "/pricing", "latecomer")             # not admitted: folded, on whatever page it arrived at
    t.add("arrival", "/", "latecomer")                 # and under whatever kind
    pending = t.pending()
    assert pending[(DAY, "view", "/", names[0])] == 2
    assert pending[(DAY, "view", "/pricing", traffic.OVERFLOW)] == 1
    assert pending[(DAY, "arrival", "/", traffic.OVERFLOW)] == 1
    assert len(pending) == len(names) + 2
    assert not any(key[3] == "latecomer" for key in pending)


def test_a_channel_in_the_table_and_direct_are_admitted_after_the_cap():
    t = traffic.Tally(None, clock=CLOCK)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY)
    _sources_added(t, names)
    t.add("view", "/", "one-too-many")                 # the control: the cap is reached
    named = sorted(traffic.CHANNELS | {traffic.DIRECT})
    assert len(named) >= 10
    _sources_added(t, named)
    assert t.pending() == {**{(DAY, "view", "/", name): 1 for name in names},
                           (DAY, "view", "/", traffic.OVERFLOW): 1,
                           **{(DAY, "view", "/", name): 1 for name in named}}


def test_a_machine_s_name_is_admitted_after_the_cap():
    """A machine's name is a row of a fixed table (`traffic.BOTS`), never a stranger's choice: a day whose budget of new
    names a flood of `?ref=` spent must still say WHICH crawler read the site, not fold Googlebot into "other"."""
    t = traffic.Tally(None, clock=CLOCK)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY)
    _sources_added(t, names)
    t.add("bot", "/", "one-too-many")                  # the control: the cap is reached, for a bot's row too
    bots = sorted(traffic.BOTS - traffic.CHANNELS)     # the names a channel's row does not already admit
    assert len(bots) >= 10
    _sources_added(t, bots, kind="bot")
    assert t.pending() == {**{(DAY, "view", "/", name): 1 for name in names},
                           (DAY, "bot", "/", traffic.OVERFLOW): 1,
                           **{(DAY, "bot", "/", name): 1 for name in bots}}


def test_the_budget_of_names_is_per_day_and_the_next_day_starts_again():
    clock = _Clock()
    t = traffic.Tally(None, clock=clock)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY)
    _sources_added(t, names)
    t.add("view", "/", "late-on-day-one")              # folded: the day is full
    clock.advance(24 * 3600)
    tomorrow = DAY + dt.timedelta(days=1)
    t.add("view", "/", "late-on-day-one")              # a new day: it is a new name again
    t.add("view", "/", names[0])                       # and so is one that was admitted yesterday
    pending = t.pending()
    assert pending[(DAY, "view", "/", traffic.OVERFLOW)] == 1
    assert pending[(tomorrow, "view", "/", "late-on-day-one")] == 1
    assert pending[(tomorrow, "view", "/", names[0])] == 1
    assert (tomorrow, "view", "/", traffic.OVERFLOW) not in pending


def test_a_source_the_table_would_refuse_takes_no_place_in_the_budget():
    t = traffic.Tally(None, clock=CLOCK)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY - 1)
    _sources_added(t, names)
    t.add("view", "/", "s" * (traffic.MAX_SOURCE + 1))   # lost, as it always was: not a name the day could hold
    t.add("view", "/", "a\x00b")
    t.add("view", "/", "the-last-place")
    assert (DAY, "view", "/", "the-last-place") in t.pending()
    assert (DAY, "view", "/", traffic.OVERFLOW) not in t.pending()


def test_the_overflow_name_is_one_the_table_takes(db):
    assert 0 < len(traffic.OVERFLOW) <= traffic.MAX_SOURCE
    t = traffic.Tally(_open(db), clock=CLOCK)
    names = _invented(traffic.MAX_NEW_SOURCES_PER_DAY)
    _sources_added(t, names)
    _sources_added(t, ["one-too-many", "and-another"])
    t.flush()
    assert (("view", "/", traffic.OVERFLOW, 2) in _rows(db)) and len(_rows(db)) == len(names) + 1
    assert _lost(db) == (0,), "a folded name is a count kept, and nothing about it is lost"
