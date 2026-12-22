"""No test in this package may reach the network, and every one of them starts from a
configuration it declared rather than from the developer's own shell.

THE NETWORK REFUSAL is the guard of another test package, for its reason rather than by
analogy: four tests in that package were calling the real GitHub API, two of them
surfacing as flakes that passed in isolation and failed in the full suite — the shape a
missing patch takes when the network answers fast enough. This package will grow a
webhook handler that talks to GitHub and a runner that clones, so the door is shut before
there is anything behind it. Patched at the boundary and not at each call site: a module
with two request paths grows a third, and a fixture naming one function misses it.

It RAISES rather than returning empty data, because a stub would let a test assert
against a silence it did not write. A test that genuinely wants a response patches its
own seam on top of this one — `monkeypatch` applies in order and the inner patch wins.

`_min_env` CLEARS EVERY NAME `load()` CONSULTS AND THEN SETS THE THREE REQUIRED ONES.
A fixture that exported every field would make `load()`'s defaults untestable, which is
exactly what the two default tests exist to pin: the point of the fixture is to satisfy
the variables a test is NOT testing, so the one it IS testing is the only thing that
moves. Setting three and clearing none is what it used to do, and that left every other
setting at whatever the developer's shell carried — see the fixture for what that cost.
"""
from __future__ import annotations

import errno
import inspect
import os
import re
import sys
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any, NamedTuple

import pytest

from diffox import naming
from diffox.service import settings as settings_module


@pytest.fixture(autouse=True)
def _the_site_clock_is_after_every_post(monkeypatch: pytest.MonkeyPatch) -> None:
    """A post is served from its dated day (`blog.today`), so a test of the shipped posts would pass on one
    date and fail on the day before the next post's. THE CLOCK IS FIXED PAST EVERY POST, which leaves each
    test the behaviour it had before posts could wait; the site's own test that a post waits for its date
    moves the clock itself, and its own `monkeypatch` runs after this one. Without the `service` extra
    there is no blog module to fix, and the modules that need one skip on their own."""
    import importlib
    try:
        blog = importlib.import_module("diffox_site.blog")
    except ImportError:
        return
    import datetime as dt
    monkeypatch.setattr(blog, "_now", lambda: dt.datetime(2100, 1, 1, tzinfo=dt.timezone.utc))


@pytest.fixture(autouse=True)
def _the_visible_cache_starts_and_ends_empty() -> Iterator[None]:
    """`diary_access._CACHE` is process-global and keyed by a hash of the viewer's token, so a test that reads a viewer's
    visible repositories leaves the answer for the next test that happens to use the same token: the shuffled CI order
    shares tokens between files, and a green run in one order is a stale list in another. Emptied before and after."""
    from diffox.service import diary_access

    diary_access._CACHE.clear()
    yield
    diary_access._CACHE.clear()


@pytest.fixture(autouse=True)
def _a_post_tried_again_does_not_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """`comment._again` waits `POST_RETRY_WAITS_S` before trying again a post GitHub failed with a 5xx or a lost answer,
    and a test that scripts one would sleep through it. A test of the waits patches `comment._sleep` itself, after this
    one. Without the service extra there is no module to patch, and the modules that need one skip on their own."""
    try:
        from diffox.service import comment
    except ImportError:
        return
    monkeypatch.setattr(comment, "_sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _refuse(request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        raise AssertionError(
            f"a test in tests/service reached the network: {url}\n"
            "Patch the seam the code under test actually uses. Nothing in this plan may "
            "read or write a real GitHub repository, and nothing here runs a review."
        )

    monkeypatch.setattr(urllib.request, "urlopen", _refuse)


@pytest.fixture(autouse=True, scope="package")
def _the_checkout_carries_no_console(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """AN APPLICATION BUILT HERE CARRIES THE CONSOLE A TEST GAVE IT, OR NONE. `create_app` serves the archive that lies in the
    package, and `tools/console_fetch.py` puts one there: the guide to running your own server has a person run it in their
    checkout, and an address under `/console` that names no route then answers the console's page with a 200 where the same
    test read a 404 the day before. The archive is looked for in an empty folder instead. A test that wants a build hands
    `create_app` one, or points `console_files._archive_file` at its own after this. FOR THE PACKAGE AND NOT PER TEST: some
    files build one application for all their tests, before any per-test fixture runs. Without the service extra there is no
    module to patch, and the modules that need one skip on their own."""
    try:
        from diffox.service import console_files
    except ImportError:
        yield
        return
    nowhere = tmp_path_factory.mktemp("no-console-here")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(console_files, "_archive_file", lambda: nowhere / console_files.ARCHIVE)
        yield


#: THE ANTHROPIC KEY THIS SUITE'S ACCOUNTS STORE AND THEIR REVIEWS RUN ON (`test_handler.hold_a_key` and `own_key`): the shape
#: of a customer's key and not one.
SUITE_OWN_KEY = "sk-ant-" + "Hd8x" * 12
#: The seal it is stored under (`test_handler.hold_a_key`): a seal's shape, which nothing in this suite opens.
SUITE_SEAL = "v1.sealed.for-the-handler-suite"


@pytest.fixture(autouse=True)
def _the_suites_own_key_reaches_no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """EVERY REVIEW RUNS ON ITS ACCOUNT'S OWN KEY (step 6 of the own-key program), and the reader seat — titles, translations,
    suggestions, the change line — is built on that key (`handler._mechanical_client`), and a client holding a key-shaped
    string is a client that would call the vendor. So the seat refuses the suite's key exactly as it refuses no key at all
    (`MissingKeyError`), and every reader stage reads that as "no client" — which is what each read when these reviews ran
    on no key of the operator's. A test of a reader stage stubs the stage or the seat after this, or hands a key
    of its own. Without the service extra there is no handler to patch, and the modules that need one skip on their own."""
    try:
        from diffox.llm.envfile import MissingKeyError
        from diffox.service import handler
    except ImportError:
        return
    real = handler._mechanical_client

    def seat(*, anthropic_api_key=None, **kw):
        if anthropic_api_key == SUITE_OWN_KEY:
            raise MissingKeyError("the suite's own key reaches no model (tests/service/conftest.py)")
        return real(anthropic_api_key=anthropic_api_key, **kw)

    monkeypatch.setattr(handler, "_mechanical_client", seat)


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A REVIEW RUNS ON THE OPERATOR'S KEYS, for the tests of that path. No production account reaches it: the key's gate
    holds every account that stores no key (`records.held_back`, asked at the worker and again where the spend is
    reserved). The path is still the code's — the keys an engine is handed, a review that ran on no account's key — so for
    these tests alone the gate is out of the way, no account is read as keyed, and the openers the suite hands
    (`test_handler.own_key`) resolve no key. Nothing is charged on it either (cleanup 8d of the own-key program); this was
    `charged_reviews` while it was. A test of the gate itself, or of a review on an own key, does not ask for this."""
    import sys

    from diffox.service import handler, records

    monkeypatch.setattr(records, "held_back", lambda conn, installation_id, *, own_key=None: None)
    monkeypatch.setattr(handler, "_keyed", lambda conn, installation_id, own_key_for: False)
    # BOTH NAMES pytest imports the harness under: a test file's own copy of it, and the one its neighbours import.
    harness = [sys.modules[name] for name in ("service.test_handler", "tests.service.test_handler") if name in sys.modules]
    assert harness, "floor: the harness whose opener answers the key is imported"
    for module in harness:
        monkeypatch.setattr(module, "HELD_KEY", None)


def _consulted() -> tuple:
    """Every environment name `load()` actually reads, derived off `load()` itself.

    DERIVED AND NOT LISTED. A hand-written copy is a second authority on what the service
    consults and it rots the moment `load()` grows a name — silently, because a name this
    fixture fails to clear does not fail anything: it just lets the box's value into the
    test.

    🔴 AND THE FIRST VERSION SWEPT BY PREFIX, WHICH IS A WIDER SET THAN "WHAT `load()`
    READS". It cleared every `DIFFOX_*`/`PROOFREAD_*` name in the environment — including
    `DIFFOX_TEST_SCRATCH_URL`, which is not a setting at all: `_migrated_connection` below
    publishes the scratch database under it and `test_handler.py` and
    `test_blocking_stops_what_is_in_flight.py` read it. A test asking for `_min_env` beside
    the database fixture would have lost that channel and fallen back to
    `postgresql:///x`. The suite did not catch it because those tests SKIP without
    `DATABASE_URL_TEST`.

    So: the three `_REQUIRED` names, the full spellings read through `_usable`, and BOTH
    spellings of every suffix read through `naming.usable`. A setting added later is
    covered with no edit here; a name that merely shares our prefix is not touched.

    THE FLOORS ARE WHAT KEEP THE DERIVATION HONEST. Either regex ceasing to match would
    answer an empty set and the clearing would silently shrink to `_REQUIRED` while every
    test went on passing — so an answer that lost them raises HERE, at import, rather than
    somewhere downstream. `CLAUDE.md`: an `assert not found` carries a positive control.
    """
    source = inspect.getsource(settings_module.load)
    # EITHER QUOTE, because the scan is the only thing standing between this fixture and a
    # name it fails to clear — and a read spelled `_usable('X')` would have slipped past a
    # double-quote-only pattern in silence.
    full_read = r'''(?<!\.)_usable\(\s*['"]([A-Z0-9_]+)['"]\s*\)'''
    suffix_read = r'''naming\.usable\(\s*['"]([A-Z0-9_]+)['"]\s*\)'''
    # 🔴 AND THE SINGLE-QUOTE BRANCH NEEDS ITS OWN POSITIVE CONTROL. `load()` is written in
    # double quotes today, so narrowing these patterns back would change nothing about the
    # answer below and stay green — a dead branch, and the next `_usable('X')` slipping past
    # exactly as before. So the patterns are asked about a sample they MUST match, rather
    # than only about a source that happens not to exercise them: a widening without a
    # control is a widening nobody can rely on.
    assert re.findall(full_read, "_usable('A_SAMPLE')") == ["A_SAMPLE"], full_read
    assert re.findall(suffix_read, "naming.usable('A_SAMPLE')") == ["A_SAMPLE"], suffix_read
    # AND THE HALVES THAT KEEP THE TWO PATTERNS APART. Without these the controls above
    # pass for a `full_read` that lost its `(?<!\.)` — and so swallowed a dotted read as a
    # full name — or a `suffix_read` that lost its `naming\.` and matched bare `_usable`
    # reads as suffixes, expanding them into spellings nobody reads.
    #
    # 🔴 THE FIRST SAMPLE WAS `naming.usable(...)` AND COULD NOT FAIL. `full_read` looks for
    # `_usable` with the underscore, which that text does not contain at all — so it matched
    # nothing with the lookbehind and nothing without it, and the "negative control" was an
    # assertion no mutation could reach. `naming._usable(...)` is the text that separates
    # them: a control has to be able to fail.
    assert not re.findall(full_read, "naming._usable('A_SAMPLE')"), full_read
    assert not re.findall(suffix_read, "_usable('A_SAMPLE')"), suffix_read
    full = set(re.findall(full_read, source))
    suffixes = set(re.findall(suffix_read, source))
    assert {"GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET"} <= full, (
        f"`settings.load` no longer reads these in full: {sorted(full)}")
    assert {"ADMIN_TOKEN", "SESSION_SECRET"} <= suffixes, (
        f"`settings.load` no longer reads these by suffix: {sorted(suffixes)}")
    names = set(settings_module._REQUIRED) | full
    for suffix in suffixes:
        names.update(naming.spellings(suffix))
    return tuple(sorted(names))


#: Read once, at import: the answer is a property of `load()`'s source, not of a test run.
_CONSULTED = _consulted()


@pytest.fixture
def _min_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exactly the variables `load()` refuses to start without — no more, AND NOTHING THE
    BOX HAPPENED TO EXPORT.

    🔴 IT ONLY EVER ADDED, and this module's own docstring already promised otherwise:
    "every one of them starts from a configuration it declared rather than from the
    developer's own shell". Setting three names leaves every OTHER name `load()` reads at
    whatever the shell carries, so the app a test built depended on the machine it ran on.

    Found 2026-09-11 by `test_the_app_serves_the_webhook_and_nothing_else` going red on a
    box exporting `DIFFOX_PADDLE_API_KEY`, `DIFFOX_PADDLE_CLIENT_TOKEN` and
    `DIFFOX_PADDLE_WEBHOOK_SECRET`: `paddle_available` answered true, `mount_paddle` added
    `/paddle/webhook`, and the route list grew by one. CI exports none of the three and was
    green throughout — so what that test had become was a detector for the developer's own
    shell, and it read as though somebody had shipped a route without a test. `CLAUDE.md`:
    a test must isolate one variable, and every credential and flag it is not testing must
    be satisfied.

WHAT IS CLEARED IS `_CONSULTED` AND NOT A PREFIX. See it for why the difference
    matters: a prefix sweep also takes this package's own `DIFFOX_TEST_SCRATCH_URL`, which
    `load()` never reads and the database fixture needs.

    `load()` READS `os.environ` AND NOTHING ELSE — its own docstring says a module that also
    read a file "would make a test's `monkeypatch.delenv` a lie about what the service
    sees". That is what makes this fixture the truth rather than an approximation of one.
    """
    for name in _CONSULTED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/diffox")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "not-a-real-secret")
    monkeypatch.setenv("GITHUB_APP_ID", "1")


# ---------------------------------------------------------------------------
# The database fixture. IT LIVES HERE AND NOT IN `test_schema.py` because every task
# after this one — the webhook, the queue, the reconciliation scan — writes through the
# same connection, and a fixture copied into four test modules is four fixtures that
# drift.
#
# A SKIP IS HONEST AND A MOCK IS NOT. What these tests assert is what POSTGRES does
# with a constraint: `NULLS NOT DISTINCT`, a four-column unique key, a `NOT NULL` on a
# jsonb column. A fake would assert what the author believes Postgres does, which is
# the belief under test. So on a machine with no database this skips and NAMES
# `DATABASE_URL_TEST`, and the report for any task using it says which of the two
# outcomes was actually observed — a suite that only ever skips has not tested the
# schema.
# ---------------------------------------------------------------------------

_SKIP = (
    "no test database: export DATABASE_URL_TEST (e.g. "
    "postgresql://diffox:...@localhost:5432/postgres) to run the schema tests. "
    "They assert what Postgres does with a constraint and there is nothing to fake."
)


def _test_database_url() -> str:
    """`DATABASE_URL_TEST`, or a skip that names it.

    Read with `in` and never `.get(name) or default`: an exported-but-empty variable is
    the commonest deployment mistake there is, and here it would mean skipping with a
    message about an absent name that the operator can plainly see in `env`.

    THIS FUNCTION IS THE ONLY PLACE A SKIP IS LEGITIMATE. Nobody asked for a database, so
    there is nothing that could have answered. Every failure AFTER this point is about a
    database somebody DID ask for — see `_admin_connection`.
    """
    if "DATABASE_URL_TEST" not in os.environ:
        pytest.skip(_SKIP)
    url = os.environ["DATABASE_URL_TEST"]
    if not url.strip():
        pytest.skip(_SKIP)
    return url


def _admin_connection(url: str):
    """The admin connection, or a FAILURE — and never a skip.

    🔴 THIS CAUGHT `psycopg.OperationalError` AND SKIPPED, WHICH MADE THE WHOLE DATABASE
    HALF OF THIS SUITE ABLE TO BE GREEN AND UNRUN. Authentication failure (28P01/28000),
    a wrong database name (3D000), a wrong port and a host that is not there all raise
    that one class, so a typo in CI's `DATABASE_URL_TEST` turned every assertion in this
    package about what POSTGRES does with a constraint into skips that read exactly like
    "this machine has no Postgres". A skip reads exactly like a pass; that is this
    repository's most expensive defect class, arriving in the harness instead of in the
    product.

    THE LINE IS THE VARIABLE, NOT THE ERROR. `_test_database_url` has already established
    that somebody named a database. From here on "we could not reach it" is a failure,
    and the reason is the exception CLASS and its SQLSTATE — 28P01 says the password is
    wrong and 3D000 says the database name is. The driver's own message is deliberately
    not taken: it names a host and a user, and this repository does not put a connection
    string where a reader might paste it.
    """
    psycopg = pytest.importorskip(
        "psycopg", reason="the `service` extra is not installed"
    )
    try:
        return psycopg.connect(url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError as exc:
        pytest.fail(
            "DATABASE_URL_TEST is set and the database did not answer "
            f"({exc.__class__.__name__}, sqlstate={getattr(exc, 'sqlstate', None)}). "
            "That is a FAILURE and never a skip: a skip reads exactly like a pass, and "
            "every assertion in this package about what Postgres does with a constraint "
            "would go unrun while the suite reported green. Unset DATABASE_URL_TEST to "
            "say there is no database; leave it set to say there should be one."
        )


@pytest.fixture
def _dsn_rewriter():
    """`_with_database`, for a test to pin.

    A FIXTURE AND NOT AN IMPORT, for the reason `_database_gate` below states: pytest
    imports a `conftest.py` under a name that depends on rootdir and package layout, so
    a sibling importing it would be asserting against path resolution as much as against
    the function.
    """
    return _with_database


@pytest.fixture
def _database_gate():
    """The gate's two decisions, handed to the test that asserts them.

    A FIXTURE AND NOT AN IMPORT, because a `conftest.py` is imported by pytest under a
    name that depends on rootdir and package layout — `tests/` has no `__init__.py` — so
    a sibling test importing it would be asserting against path resolution as much as
    against the gate. `tests/service/test_the_database_gate.py` is that test.
    """
    from types import SimpleNamespace

    return SimpleNamespace(url=_test_database_url, open_admin=_admin_connection)


#: The name `_scratch_database` gives its database, less the pid — ONE value for the name
#: it writes and the name the sweep below recognises, so the two cannot drift apart.
_SCRATCH_PREFIX = "diffox_test_"
#: The same fixture's name before the rename's third step (2026-09-06). Databases
#: abandoned under it were still on the box on 2026-09-21, so the sweep has to know it.
_RETIRED_SCRATCH_PREFIXES = ("proofread_test_",)
#: The pid the way `os.getpid()` writes it: ASCII digits, no leading zero. `\d` would also
#: take a zero-padded number and any Unicode decimal digit, and so name databases this
#: fixture never wrote as ones it may drop.
_SCRATCH_NAME = re.compile(
    "^(?:" + "|".join(map(re.escape, (_SCRATCH_PREFIX, *_RETIRED_SCRATCH_PREFIXES)))
    + r")([1-9][0-9]*)$",
    re.ASCII,
)
class _Swept(NamedTuple):
    """What one sweep did. `refused` holds `(name, reason)` for every abandoned-looking
    database it KEPT — Postgres refused the drop, or the pid probe could not judge the
    pid — and `examined` is how many rows of `pg_database` it read: every server has at
    least one, so a sweep that looked can never report zero."""

    dropped: list
    refused: list
    examined: int


#: Where `_scratch_database` keeps its sweep's `_Swept`, so a test can tell "the sweep
#: ran and found nothing" from "the sweep did not run" — `_scratch_sweep_record` reads it.
_SWEPT = pytest.StashKey[_Swept]()


def _pid_is_alive(pid: int) -> bool:
    """Signal 0 delivers nothing and answers whether the pid exists.

    ONLY THE TWO DOCUMENTED ANSWERS ARE READ. POSIX gives signal 0 two errors: ESRCH,
    dead, and EPERM — which is not a guess but a process that EXISTS and belongs to
    somebody else, so a reused pid is alive. Everything else is RAISED rather than read
    as either: a `PermissionError` carrying EACCES (Python raises that class for both),
    an `OverflowError` for a number no pid can be, any other `OSError`. The probe does not
    guess; `_sweep_abandoned_scratch` decides what a raise means for a database — kept,
    and said.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError as exc:
        if exc.errno == errno.EPERM:
            return True
        raise
    return True


def _sweep_abandoned_scratch(admin) -> _Swept:
    """Drop the abandoned scratch databases Postgres lets this role drop; a `_Swept` says
    what was dropped, what was kept and why, and how much was looked at.

    🔴 THE `finally` IN `_scratch_database` IS NOT ENOUGH, AND THIS IS WHAT IT MISSED. A
    run that never reaches it — a CI job cancelled by a newer push, a process killed at
    the runner's `MemoryMax` — leaves its database behind, and the only code that knew
    the name died with it. Read on the box on 2026-09-21: 37 of them on the production
    cluster. `tests/service/test_an_abandoned_scratch_database_is_swept.py` carries the
    reading and pins the cases.

    ABANDONED MEANS BOTH: a name this fixture writes, and a pid that is not a live process
    here. The drop carries no `FORCE`, so a database something is still connected to is
    refused by Postgres and kept — the pid check covers a session between its `CREATE
    DATABASE` and its first connection, the refusal covers a process this machine cannot
    see. A database this role does not own is refused the same way and kept too.

    A PID THE PROBE CANNOT JUDGE IS KEPT, AND THE SWEEP GOES ON. `_pid_is_alive` raises
    rather than guess; here that raise becomes "kept, and why", and the next name is
    still examined — a housekeeping step must not take the session's setup down with it.

    EVERYTHING KEPT IS REPORTED, NOT ONLY SKIPPED. The two Postgres refusals and a probe
    that raised are the only errors absorbed, and absorbed into `refused` rather than into
    silence: a caller that printed only what was dropped would make "nothing was dropped"
    and "nothing could be" read the same.
    """
    psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
    dropped, refused = [], []
    rows = admin.execute("SELECT datname FROM pg_database").fetchall()
    for (name,) in rows:
        match = _SCRATCH_NAME.match(name)
        if match is None:
            continue
        try:
            alive = _pid_is_alive(int(match.group(1)))
        except (OSError, OverflowError) as exc:
            code = errno.errorcode.get(getattr(exc, "errno", None) or 0, type(exc).__name__)
            refused.append((name, f"pid probe {code}"))
            continue
        if alive:
            continue
        try:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        except (psycopg.errors.ObjectInUse, psycopg.errors.InsufficientPrivilege) as exc:
            refused.append((name, type(exc).__name__))
            continue
        dropped.append(name)
    return _Swept(dropped, refused, len(rows))


def _drop_scratch(admin, name: str) -> None:
    """Drop the scratch database `name`: this role's own sessions in it are ended, then a plain `DROP`.

    🔴 NOT `WITH (FORCE)`, AND THIS IS WHAT IT COST.
    - FORCE checks its right to end every session in the database before it ends any. An autovacuum worker belongs to
      no role this one holds the privileges of.
    - So on PostgreSQL 16, as the box runs it, a role with neither SUPERUSER nor `pg_signal_backend` is refused
      ("permission denied to terminate process") whenever an autovacuum worker is in the database. A long part of the
      suite writes enough to bring one.
    - v0.133's release CI lost a whole run to it, after every test had passed, and it had been seen twice
      before.
    - Reproduced on 16.15 with a throttled autovacuum: FORCE was refused, and a plain `DROP` went through, because a
      plain `DROP` stops an autovacuum worker itself (a reproduction script run on 2026-11-09, and its recorded
      output).

    THIS ROLE'S OWN SESSIONS, a connection a test left open, are ended first, because a plain `DROP` refuses a database
    another session is in. It waits a moment for the sessions it finds to leave, which is long enough for the ones
    just ended.

    ANY OTHER SESSION, another role's, still fails the drop, as FORCE did: a scratch database left behind is said, not
    swallowed. Granting this role `pg_signal_backend` instead would let it end any session on the production cluster,
    which is why that is not the fix."""
    admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                  " WHERE datname = %s AND usename = current_user AND pid <> pg_backend_pid()", (name,))
    admin.execute(f'DROP DATABASE IF EXISTS "{name}"')


@pytest.fixture
def _scratch_dropper():
    """`_drop_scratch`, for a test to pin — a fixture and not an import, for `_database_gate`'s reason."""
    return _drop_scratch


def _say(request, line: str) -> None:
    """One line on stderr with pytest's capture SUSPENDED for it: a fixture's setup output
    is otherwise captured and shown only beside a failure. A run with the capture plugin
    switched off (`-p no:capture`) has nothing to suspend and prints as it is."""
    capture = request.config.pluginmanager.getplugin("capturemanager")
    if capture is None:
        print(line, file=sys.stderr)
        return
    with capture.global_and_fixture_disabled():
        print(line, file=sys.stderr)


@pytest.fixture
def _scratch_sweeper():
    """`_sweep_abandoned_scratch` and `_pid_is_alive`, handed to the test that pins them — a
    fixture and not an import, for `_database_gate`'s reason.
    `tests/service/test_an_abandoned_scratch_database_is_swept.py` is that test."""
    from types import SimpleNamespace

    return SimpleNamespace(sweep=_sweep_abandoned_scratch, pid_is_alive=_pid_is_alive)


@pytest.fixture
def _scratch_sweep_record(request, _scratch_database):
    """What this session's sweep did, as its `_Swept` — or `None` if it never ran."""
    return request.config.stash.get(_SWEPT, None)


@pytest.fixture(scope="session")
def _scratch_database(request) -> Iterator[str]:
    """A database of this session's own, dropped when the session ends.

    A SCRATCH DATABASE AND NOT THE ONE IN THE URL. `migrate()` creates tables, and a
    test suite that creates tables in whatever database an operator pointed it at will
    one day be pointed at a real one. The name carries the pid so two suites on one
    machine cannot collide.

    🔴 "UNREACHABLE IS A SKIP AND NOT AN ERROR" STOOD HERE AND IT WAS THE HOLE. The
    reason given — the `service` extra is optional, so a machine can legitimately have
    the driver and no server — is true of a machine with no `DATABASE_URL_TEST`, and that
    case is already answered one function up. It is not true of a machine that NAMED a
    database: there, "unreachable" also covers a wrong password, a wrong database name
    and a wrong port, and skipping on those made every assertion in this package vanish
    behind a message about having no Postgres. `_admin_connection` carries the fix and
    the reason. What is still not a skip is a database that answers and then refuses the
    schema — that is a real failure and it is allowed to raise.
    """
    pytest.importorskip("psycopg", reason="the `service` extra is not installed")

    url = _test_database_url()
    name = f"{_SCRATCH_PREFIX}{os.getpid()}"
    admin = _admin_connection(url)

    with admin:
        # WHAT EARLIER SESSIONS LEFT, BEFORE THIS ONE ADDS ITS OWN — `_sweep_abandoned_scratch`
        # says why the `finally` below cannot be the only cleanup. RECORDED whatever it
        # found, so a test can tell a sweep that found nothing from one that never ran,
        # and SAID on stderr when it dropped or was refused anything: a CI log is the
        # place the sweep has to be seen to have happened.
        swept = _sweep_abandoned_scratch(admin)
        request.config.stash[_SWEPT] = swept
        if swept.dropped:
            _say(request, f"tests/service: dropped {len(swept.dropped)} abandoned scratch "
                          f"database(s): {', '.join(sorted(swept.dropped))}")
        if swept.refused:
            _say(request, f"tests/service: KEPT {len(swept.refused)} abandoned scratch "
                          "database(s) it could not drop: "
                          + ", ".join(f"{name} ({why})" for name, why in sorted(swept.refused)))
        # Quoted identifier, and the name is built here from a pid rather than taken
        # from anything a caller passes — `CREATE DATABASE` takes no parameters, so
        # this string IS the statement and an interpolated name would be an injection
        # site rather than a value. Dropped the way the teardown drops it (`_drop_scratch`).
        _drop_scratch(admin, name)
        admin.execute(f'CREATE DATABASE "{name}"')

    scratch = _with_database(url, name)
    try:
        yield scratch
    finally:
        # Through the same gate: a teardown that could not reach the database has left a
        # scratch database behind on somebody's server, and swallowing that is how a
        # machine accumulates them silently. Without FORCE (`_drop_scratch` says why).
        with _admin_connection(url) as admin:
            _drop_scratch(admin, name)


def _with_database(url: str, name: str) -> str:
    """`url` pointing at database `name`.

    The path and nothing else is replaced, so the host, the port, the credentials and
    every query parameter an operator set survive untouched — the two halves of one
    address stay derived from one resolved value rather than being re-assembled from
    parts this fixture thinks it knows.

    🔴 `urlunsplit` DROPS THE `//` WHEN THE AUTHORITY IS EMPTY, and a socket URL has an
    empty authority. `postgresql:///postgres` split-and-rejoined came back as
    `postgresql:/diffox_test_<pid>` — one slash — and libpq reads that as a keyword
    string rather than a URI, so every database test died with
    `missing "=" after "postgresql:/diffox_test_..."`. Measured in CI: 74 errors on
    the run that first pointed this at a Unix socket. This is a round-trip asymmetry in
    `urlunsplit` and not a peculiarity of one deployment — ANY host-less DSN hits it,
    which is every peer-authenticated socket connection there is.

    The marker is restored from the ORIGINAL string rather than assumed: a URL that
    never had an authority (`postgresql:dbname`, legal and rare) must not grow one.
    """
    parts = urllib.parse.urlsplit(url)
    rebuilt = urllib.parse.urlunsplit(parts._replace(path=f"/{name}"))
    if not parts.netloc and url.startswith(f"{parts.scheme}://"):
        rebuilt = rebuilt.replace(f"{parts.scheme}:", f"{parts.scheme}://", 1)
    return rebuilt


@pytest.fixture(scope="session")
def _migrated_connection(_scratch_database: str) -> Iterator[object]:
    psycopg = pytest.importorskip(
        "psycopg", reason="the `service` extra is not installed"
    )
    from diffox.service.db import migrate

    # THE ONE CHANNEL A `Settings` BUILT INSIDE A TEST CAN READ. `handler` now opens a
    # SECOND connection to record a run — the claim's own transaction cannot publish that
    # row before the review ends — and it takes the URL from `Settings.database_url`. A
    # test constructs its `Settings` in a plain function with no fixtures in scope, so the
    # scratch database's name has to reach it out of band; the alternative was passing a
    # connection factory through forty call sites that have no interest in one.
    #
    # SET HERE rather than in an autouse fixture, deliberately: an autouse fixture would
    # make every test in this package depend on `_migrated_connection`, and its
    # `importorskip` would turn each test that runs WITHOUT the `service` extra from a
    # pass into a silent skip.
    os.environ["DIFFOX_TEST_SCRATCH_URL"] = _scratch_database

    with psycopg.connect(_scratch_database) as conn:
        migrate(conn)
        # Committed ONCE, at session start. Every test then runs inside a transaction
        # that is rolled back, so the schema is built one time and no test can see
        # another test's rows.
        conn.commit()
        yield conn


@pytest.fixture
def admin(_migrated_connection: Any, _scratch_database: str) -> Iterator[Any]:
    """Seeds rows and reads them back, on a connection of its own.

    MOVED HERE FROM `test_queue.py` when `test_worker.py` needed the same thing. Both
    files drive code that COMMITS — `queue.release` ends the claim by committing — so
    neither can use the rolled-back `db` connection, and both need the same
    seed-read-and-empty connection. Copying it would have been the duplication CLAUDE.md
    calls the defect: two teardowns that empty the same table and drift apart.

    DEPENDS ON `_migrated_connection` FOR THE SCHEMA AND NOT FOR THE CONNECTION: that
    fixture is what runs `migrate()` and commits it once per session, and asking only for
    `_scratch_database` would give a database whose tables exist or not depending on
    which test module ran first.

    Autocommit, so a seeded row is visible to the worker connections immediately — a
    seed inside an open transaction would be invisible to every claim in the test and the
    claim would correctly return nothing, which reads exactly like a broken `claim_next`.

    `importorskip` INSIDE THE FIXTURE and not at module scope, which is what changed in
    the move: `test_queue.py` may import `psycopg` at the top because the whole module is
    behind that skip, and a `conftest.py` may not, because it is imported for every test
    in the package including the ones that run without the `service` extra.
    """
    psycopg = pytest.importorskip(
        "psycopg", reason="the `service` extra is not installed"
    )
    with psycopg.connect(_scratch_database, autocommit=True) as conn:
        _empty(conn)
        try:
            yield conn
        finally:
            _empty(conn)


#: Tables a test can leave rows in that NO transaction rollback will take back.
#: `webhook_deliveries` because this fixture and the code it drives both commit, and
#: `engine_runs` since `handler` began recording a run on a SECOND connection and
#: committing it — which is the point of that change and is exactly why the row now
#: outlives the test that caused it. Before it, a review driven on a rolled-back
#: connection cleaned up after itself; five cap tests started reading a counter at 19.
_COMMITTED_TABLES = ("webhook_deliveries", "engine_runs", "changes", "releases", "diary_backfills", "diary_branches",
                    "summary_calls", "console_questions", "provider_keys")


def _empty(conn) -> None:
    # THE ACCOUNT `test_handler.hold_a_key` WROTE beside its key, committed by a review on a connection that commits: left,
    # it is an account in every later count of the customers. Read off the key's seal, so before the key's table is emptied.
    conn.execute("DELETE FROM installations WHERE installation_id IN "
                 "(SELECT installation_id FROM provider_keys WHERE sealed = %s)", (SUITE_SEAL,))
    for table in _COMMITTED_TABLES:
        # The identifier is from the tuple above and never from a caller: `DELETE FROM`
        # takes no parameter for a table name, so this string IS the statement.
        conn.execute(f"DELETE FROM {table}")


@pytest.fixture
def another_connection(_scratch_database: str, _migrated_connection):
    """Open a SECOND real connection to the same scratch database, and clean up after.

    🔴 THE `db` FIXTURE IS ONE CONNECTION, AND THAT IS WHY A GREEN TEST COULD ASSERT A
    DISTINCTION NO OPERATOR CAN MAKE. `queue.claim_next` writes `state = 'claimed'` and
    does NOT commit, so that value exists only inside the claiming transaction — every
    assertion about it made through `db` is an assertion made by the holder about its own
    uncommitted row. `reconcile.scan_stranded` runs in a cron, on a connection of its
    own, and sees something else. A test that cannot open a second connection cannot tell
    those two apart, which is CLAUDE.md's "a fixture must be verified against a real
    artifact" with the artifact being the isolation level itself.

    IT YIELDS A FACTORY AND NOT A CONNECTION, because the fault under test needs at least
    two more parties — one holding a claim and one scanning — and a fixture per party is
    a fixture that drifts from its twin.

    🔴 IT DEPENDS ON `_migrated_connection` AND NEVER TOUCHES IT. That fixture is what
    runs `migrate()` and COMMITS the schema, so without the dependency a test using only
    this factory passes when something else pulled `db` in first and fails on
    `UndefinedTable` when it is selected alone — measured, with `-k`, before the
    dependency was added. An order-dependent green is what the shuffle job exists to
    find, and declaring the dependency is cheaper than finding it there.

    EVERY CONNECTION IT OPENED IS ROLLED BACK AND CLOSED IN A `finally`. A caller that
    COMMITS is writing rows the session-scoped `db` connection cannot roll back, so it
    owns cleaning them up; this fixture guarantees only that no connection is leaked and
    no transaction is left holding a lock the rest of the session would queue behind.
    """
    psycopg = pytest.importorskip(
        "psycopg", reason="the `service` extra is not installed"
    )
    opened = []

    def _open():
        conn = psycopg.connect(_scratch_database, connect_timeout=5)
        opened.append(conn)
        return conn

    try:
        yield _open
    finally:
        for conn in opened:
            try:
                conn.rollback()
            finally:
                conn.close()


@pytest.fixture
def db(_migrated_connection):
    """A connection whose every write this test rolls back.

    THE ROLLBACK IS IN A `finally` AND ALSO AT THE START. A test that provokes a
    `UniqueViolation` — which several of them exist to do — leaves the transaction in
    an aborted state where the next statement fails with `InFailedSqlTransaction`, so a
    fixture that only cleaned up afterwards would turn one deliberate violation into a
    cascade of unrelated errors on whatever ran next.
    """
    _migrated_connection.rollback()
    try:
        yield _migrated_connection
    finally:
        _migrated_connection.rollback()


@pytest.fixture
def gh():
    """The one fake GitHub the repo diary's job tests share (`diary_fakes._Gh`). Imported inside the fixture so that
    collecting this package never loads the web framework `diary_fakes` borrows a payload builder from."""
    from tests.service.diary_fakes import _Gh

    return _Gh()


#: `<meta>` tags whose `content` is empty, in whatever shape they were written.
#:
#: ONE COPY, BECAUSE TWO DRIFT. This pattern lived inline in two test files and neither
#: copy had ever been shown to MATCH anything: a detector nobody has run against a known
#: positive is an assertion that agrees with any output.
#:
#: Tolerant of what the tags' authors do not owe this test — either quote, and spaces
#: around the `=` — because the claim is about an empty attribute, not about formatting.
_EMPTY_CONTENT = re.compile(r"""<meta[^>]*content\s*=\s*(?:"\s*"|'\s*')[^>]*>""")


def empty_content_tags(html: str) -> "list[str]":
    """Every `<meta>` in `html` whose `content` attribute is empty."""
    return _EMPTY_CONTENT.findall(html)


@pytest.fixture
def empty_tags():
    """`empty_content_tags`, as a fixture, so no test file keeps a second copy of the
    pattern — the two inline copies that preceded it had drifted into two shapes and
    neither had been run against a tag it should match."""
    return empty_content_tags
