"""A scratch database whose pytest is gone is dropped by the next session (2026-09-21).

`_scratch_database` drops its own database in a `finally`, and a run that never reaches
the `finally` — a CI job cancelled by a newer push, a process killed at the runner's
`MemoryMax` — leaves it behind. Read on the box that day: 37 of them on the PRODUCTION
cluster, 307 MB, created 2026-08-26 → 2026-09-18, not one with a connection, more bytes
than the production database itself. Nothing had ever dropped one, because the only code
that knew a name was the process that died. The pull request that added the sweep ran its
own CI on the box, and the box's `pg_database` afterwards held none of the 36 that match
the fixture's names.

So the NEXT session sweeps before it creates its own. A database is abandoned when its
name is one this fixture writes — `diffox_test_<pid>`, or `proofread_test_<pid>` from
before the rename, the pid written the way `os.getpid()` writes it — AND that pid is not a
live process. The drop carries no `FORCE`, so a database something is still connected to
is refused by Postgres and left where it is, and so is one this role does not own. The
pid probe does not guess either: an answer `kill(2)` is not documented to give is raised,
and the sweep keeps that database too. Every one of those is REPORTED with its reason
rather than only skipped: "nothing was dropped" and "there was nothing to drop" have to
read differently in a CI log.

The real-database case below uses real processes: one spawned and reaped so that its pid
is dead, one spawned and kept alive for the length of the test. The in-use refusal is held
over a stand-in server instead: Postgres waits seconds for a busy database to empty before
it refuses the drop, and what this module owns is that the drop asks without `FORCE` and
reports the refusal, not how long Postgres takes to give it.
"""
from __future__ import annotations

import errno
import os
import subprocess
import sys

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _present(admin) -> set:
    return {row[0] for row in admin.execute("SELECT datname FROM pg_database").fetchall()}


def _arabic_indic(number: int) -> str:
    """The same number in digits `\\d` matches and `os.getpid()` never writes."""
    return "".join(chr(0x0660 + int(digit)) for digit in str(number))


def test_only_an_abandoned_scratch_database_is_dropped(_database_gate, _scratch_sweeper):
    url = _database_gate.url()
    admin = _database_gate.open_admin(url)
    dead = _dead_pid()
    alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    dropped_names = {f"diffox_test_{dead}",                # ours, pytest gone, nobody connected
                     f"proofread_test_{dead}"}             # the same, under the pre-rename name
    kept_names = {f"diffox_test_{alive.pid}",              # a session that is still running
                  f"diffox_keep_{dead}",                   # not a name this fixture writes
                  f"diffox_test_{dead}_x",                 # anchored: a suffix is not ours
                  f"diffox_test_0{dead}",                  # a pid is never written zero-padded
                  f"diffox_test_{_arabic_indic(dead)}"}    # nor in digits `os.getpid()` never uses
    created = sorted(dropped_names | kept_names)
    try:
        for name in created:
            admin.execute(f'CREATE DATABASE "{name}"')
        result = _scratch_sweeper.sweep(admin)
        swept, refused = result.dropped, result.refused
        present = _present(admin)
    finally:
        alive.kill()
        alive.wait()
        for name in created:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()

    # THE CLAIM, read from the server rather than from the sweep's own report.
    assert not dropped_names & present, dropped_names & present
    # THE POSITIVE CONTROL: the same read still finds everything that had to stay, so
    # "not present" above is a reading of the server and not an empty result.
    assert kept_names <= present, kept_names - present
    # And the report agrees with the server. A test server can hold abandoned databases
    # of its own — this sweeps whatever it finds — so the report is checked for what it
    # must and must not contain, not for equality.
    assert dropped_names <= set(swept), dropped_names - set(swept)
    assert not kept_names & set(swept), kept_names & set(swept)
    # Nothing that was kept for its name or its live pid is reported as refused.
    assert not kept_names & {name for name, _ in refused}, refused


@pytest.mark.parametrize("raised, alive", [
    pytest.param(ProcessLookupError(errno.ESRCH, "no such process"), False, id="no-such-process"),
    pytest.param(PermissionError(errno.EPERM, "not permitted"), True, id="somebody-elses"),
    pytest.param(None, True, id="exists"),
])
def test_a_pid_is_dead_only_when_the_kernel_says_there_is_no_such_process(
    _scratch_sweeper, monkeypatch, raised, alive
):
    """`kill(pid, 0)`'s two documented errors (POSIX `kill(2)`: ESRCH, EPERM) and success,
    and what the probe answers for each. Only "no such process" is dead. EPERM is not a
    guess: the process EXISTS and belongs to somebody else."""
    def _kill(pid, sig):
        assert sig == 0, "the liveness probe must never deliver a signal"
        if raised is not None:
            raise raised

    monkeypatch.setattr(os, "kill", _kill)
    assert _scratch_sweeper.pid_is_alive(4242) is alive


@pytest.mark.parametrize("raised", [
    pytest.param(OSError(errno.EIO, "input/output error"), id="EIO"),
    pytest.param(PermissionError(errno.EACCES, "permission denied"), id="EACCES-is-not-EPERM"),
])
def test_an_answer_kill_is_not_documented_to_give_REACHES_the_caller(
    _scratch_sweeper, monkeypatch, raised
):
    """Nothing but ESRCH and EPERM is a documented answer to signal 0, so nothing else is
    read as one: the probe raises instead of calling a pid alive or dead on a guess.
    `PermissionError` carries EACCES as well as EPERM, and only EPERM means "exists"."""
    def _kill(pid, sig):
        assert sig == 0, "the liveness probe must never deliver a signal"
        raise raised

    monkeypatch.setattr(os, "kill", _kill)
    with pytest.raises(OSError):
        _scratch_sweeper.pid_is_alive(4242)


def test_a_number_no_pid_can_be_is_RAISED_and_not_guessed(_scratch_sweeper):
    """A real call with a real number, no substitute: Python refuses to pass it to
    `kill(2)` at all, and the probe lets that reach its caller."""
    with pytest.raises(OverflowError):
        _scratch_sweeper.pid_is_alive(10 ** 30)


class _Server:
    """An admin connection over a server listing `names`, recording every `DROP` it is
    sent; a name in `refuse` is refused with `error`, the way Postgres refuses a role that
    does not own the database or a database something is still connected to."""

    def __init__(self, names, refuse=(), error=None):
        self.names, self.refuse, self.drops, self.sent = list(names), set(refuse), [], []
        self.error = error or psycopg.errors.InsufficientPrivilege

    def execute(self, sql, *args):
        if sql.startswith("SELECT datname FROM pg_database"):
            return _Rows([(name,) for name in self.names])
        name = sql.split('"')[1]
        self.drops.append(name)
        self.sent.append(sql)
        if name in self.refuse:
            raise self.error(f"database {name} cannot be dropped")
        return _Rows([])


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


@pytest.mark.parametrize("error", [psycopg.errors.InsufficientPrivilege, psycopg.errors.ObjectInUse],
                         ids=["not-ours", "in-use"])
def test_a_database_postgres_refuses_to_drop_is_kept_and_REPORTED(_scratch_sweeper, error):
    """A database this role does not own, and one something is still connected to: the drop
    carries no `FORCE`, so Postgres refuses both, and each is reported with its reason."""
    name = f"diffox_test_{_dead_pid()}"
    server = _Server([name], refuse=[name], error=error)
    result = _scratch_sweeper.sweep(server)
    assert result.dropped == []
    assert result.refused == [(name, error.__name__)]
    assert server.sent and not any("FORCE" in sql.upper() for sql in server.sent), server.sent


def test_a_probe_that_raises_KEEPS_its_database_SAYS_why_and_the_sweep_goes_on(
    _scratch_sweeper, monkeypatch
):
    """The probe raises rather than guess; the SWEEP is what decides what a raise means
    for a database: kept, reported with the reason, and the next name still examined — a
    housekeeping step does not take the whole session's setup down with it."""
    unreadable, abandoned = 900001, 900002
    def _kill(pid, sig):
        assert sig == 0, "the liveness probe must never deliver a signal"
        if pid == unreadable:
            raise OSError(errno.EIO, "input/output error")
        raise ProcessLookupError(errno.ESRCH, "no such process")

    monkeypatch.setattr(os, "kill", _kill)
    server = _Server([f"diffox_test_{unreadable}", f"diffox_test_{abandoned}"])
    result = _scratch_sweeper.sweep(server)
    assert result.refused == [(f"diffox_test_{unreadable}", "pid probe EIO")]
    assert result.dropped == [f"diffox_test_{abandoned}"]
    assert server.drops == [f"diffox_test_{abandoned}"], "an unjudged pid must not be dropped"


def test_the_session_fixture_records_that_it_swept(_scratch_sweep_record):
    """The sweep is the SESSION fixture's step, and the tests above call the function
    directly — so a `_scratch_database` that stopped calling it would leave every other
    test here green. The fixture keeps the sweep's own result, and the result carries
    `examined`: how many rows of `pg_database` the sweep read. Every server has at least
    the database the admin connection stands in, so a sweep that ran reads at least one —
    "found nothing to drop" and "never looked" are two different records."""
    assert _scratch_sweep_record is not None, "the session fixture kept no sweep result"
    assert _scratch_sweep_record.examined >= 1, _scratch_sweep_record
