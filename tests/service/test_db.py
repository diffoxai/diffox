"""The one door to Postgres, and the deadline the door itself has to carry.

WHY THIS FILE IS NOT IN `test_schema.py`. That module's subject is what POSTGRES does
with a constraint. This one's subject is what the DRIVER is told before there is a
server on the other end at all, which is a different question and fails in a different
place — the connect, not a statement.

🔴 THE BOUND UNDER TEST IS THE ONE `webhook.STATEMENT_TIMEOUT_MS` STRUCTURALLY CANNOT
BE. `statement_timeout` is server-side, so it binds only once a statement has been sent;
while the socket is still being opened no statement exists and nothing bounds it. The
handler's own tests inject an already-open connection, so the default opener — the one
production uses — was never on a tested path and shipped with no deadline on the leg it
spends first.

AND "THE HALF OF THE BUDGET" IS THE WORDING THIS FILE HAD TO GIVE UP. There is no budget
to be a half of: §5.1's ten-second REQUEST bound is UNMET, the mechanism that claimed it
has been removed, and the record is in `webhook.py`'s §5.1 block and in
a deferral plan kept outside this tree. What this file tests is
one LEG.

READ BACK FROM libpq AND NOT FROM OUR OWN CALL. `conn.info.get_parameters()` is the
driver reporting the connection it actually built, so this asserts the value ARRIVED
rather than asserting that a keyword argument is spelled correctly. Nothing here reads
the password: `get_parameters()` is asked for one key by name.
"""
from __future__ import annotations

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import db  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402


def _settings(url: str) -> Settings:
    return Settings(database_url=url, webhook_secret="not-a-real-secret", app_id="1")


def test_the_connect_itself_carries_a_deadline(_scratch_database):
    """An unbounded connect is an unbounded loss, exactly as an unbounded insert is.

    With Postgres unreachable at the socket level — a dropped firewall rule, a dead load
    balancer — libpq blocks in the OS connect with no deadline of its own. Every delivery
    then hangs past the ten seconds design §5.1 allows, GitHub counts them failed, and
    with no retry the reviews are lost; the 503 the statement bound was bought for never
    fires, because no statement was ever sent.
    """
    with db.connect(_settings(_scratch_database)) as conn:
        reported = conn.info.get_parameters()

    assert "connect_timeout" in reported, "libpq was given no connect deadline at all"
    assert int(reported["connect_timeout"]) == db.CONNECT_TIMEOUT_S


def test_the_connect_bound_is_the_ONLY_bound_on_the_leg_before_the_first_statement():
    """§5.1's ten-second REQUEST bound is UNMET, and this file is where that is checked.

    🔴 THIS TEST HAS ASSERTED A FALSE MODEL TWICE AND IS NOW WRITTEN TO ASSERT NOTHING IT
    CANNOT MEASURE. Version one asserted
    `CONNECT_TIMEOUT_S * 1000 + STATEMENT_TIMEOUT_MS <= 10_000` and called the two
    "consecutive halves of one budget"; they are not halves of anything, because
    `statement_timeout` is PER STATEMENT and one accepted `pull_request` delivery issues
    many of them. Version two was named `..._is_what_bounds_a_request`, said in the
    present tense that a delivery "issues eleven of them" (it was ten, and the count is
    derived by `tests/service/test_webhook.py` precisely because it moves), repeated
    "a spent budget refuses to send another statement at all" — which `webhook.py` had
    already retracted with a measurement of FOUR statements sent after the budget was
    gone — and exercised only three constants while its name claimed a request bound.

    WHAT IS TRUE NOW, and it is all this asserts: `CONNECT_TIMEOUT_S` bounds the socket
    open, `webhook.STATEMENT_TIMEOUT_MS` bounds one statement once it has been sent,
    NEITHER bounds the request, and nothing else in the module does either. The connect
    ceiling still has to fit inside the ten seconds §5.1 asks for — a relationship, not a
    sum — because a connect that alone outlives the promise is a delivery lost before any
    statement exists.

    THE REQUEST BOUND IS DEFERRED, NOT FORGOTTEN:
    A deferral plan kept outside this tree carries the three
    attempts, the two measured holes and what a fix needs. The absence of a bounding
    symbol is asserted next door, in
    `test_webhook.py::test_no_symbol_in_the_module_claims_a_REQUEST_level_bound`.
    """
    pytest.importorskip("fastapi", reason="the `service` extra is not installed")
    from diffox.service import webhook

    # §5.1's ten seconds are the product's deadline; nothing in the code enforces them,
    # so the number is written HERE, once, as the thing the two real bounds are checked
    # against — and never as a constant in `webhook.py` that would read as enforcement.
    section_5_1_seconds = 10.0

    assert db.CONNECT_TIMEOUT_S < section_5_1_seconds, (
        "a connect that can alone outlive §5.1's promise loses the delivery before any "
        "statement exists to be bounded"
    )
    assert webhook.STATEMENT_TIMEOUT_MS / 1_000.0 < section_5_1_seconds, (
        "one statement may not be given the whole request's promise, because the "
        "request sends many of them"
    )


def test_vipuna_migrate_RUNS_with_a_database_and_no_App_credentials(monkeypatch):
    """🔴 THE ENTRY POINT, not the loader it calls. `test_settings.py` proves
    `load_database_url` needs nothing but a database; that test stays green even if `main`
    goes back to calling `load()`, because it never touches `main`. An isolating test does
    not verify the wiring — so this one runs the console script's own function in an
    environment that has a database and NO App credentials, which is what an operator
    applying a schema change actually has.

    Measured before the fix, on the first end-to-end run that reached the migration:

        ConfigurationError: not set, or set to an empty value:
            GITHUB_WEBHOOK_SECRET, GITHUB_APP_ID
    """
    from contextlib import contextmanager

    from diffox.service import db as db_module

    for credential in ("GITHUB_WEBHOOK_SECRET", "GITHUB_APP_ID",
                       "GITHUB_APP_PRIVATE_KEY_PATH"):
        monkeypatch.delenv(credential, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql:///nowhere")

    reached = []

    @contextmanager
    def _opened(url):
        reached.append(url)
        yield object()

    monkeypatch.setattr(db_module, "connect_to", _opened)
    monkeypatch.setattr(db_module, "migrate", lambda conn: reached.append("migrated"))

    assert db_module.main([]) == 0
    # The URL REACHED the opener: a `main` that resolved it and then opened something
    # else would satisfy a test that only checked the exit code.
    assert reached == ["postgresql:///nowhere", "migrated"]


def test_vipuna_migrate_WAITS_for_a_lock_a_review_holds_and_then_applies(monkeypatch, capsys):
    """🔴 TWICE IN TWO DAYS THE DEPLOY DIED HERE. A claim is a transaction that stays open
    for the whole review, and the review's post-comment phase holds row locks on `reviews`
    and `balance_events` for minutes while it waits on a model; `schema.sql`'s
    `ALTER TABLE` needs ACCESS EXCLUSIVE and gave up after one 30 s `lock_timeout`
    (`LockNotAvailable`, 2026-09-01 and 2026-09-02). The wheel was already installed, so
    the box ran new code against the old schema until a human waited the review out and
    ran the unit by hand. The entry point now waits the way the human did: short attempts,
    repeated until the review lets go or the wait is spent."""
    import psycopg
    from contextlib import contextmanager
    from diffox.service import db as db_module

    monkeypatch.setenv("DATABASE_URL", "postgresql:///nowhere")
    attempts = []
    slept = []

    @contextmanager
    def _opened(url):
        yield object()

    def _migrate(conn):
        attempts.append(1)
        if len(attempts) < 3:
            raise psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")

    monkeypatch.setattr(db_module, "connect_to", _opened)
    monkeypatch.setattr(db_module, "migrate", _migrate)
    monkeypatch.setattr(db_module, "_sleep", lambda s: slept.append(s))
    assert db_module.main(["--wait-s", "600"]) == 0
    assert len(attempts) == 3 and len(slept) == 2
    err = capsys.readouterr().err
    assert "lock" in err and "review" in err, err


def test_vipuna_migrate_GIVES_UP_when_the_wait_is_spent_and_says_so(monkeypatch, capsys):
    import psycopg
    from contextlib import contextmanager
    from diffox.service import db as db_module

    monkeypatch.setenv("DATABASE_URL", "postgresql:///nowhere")

    @contextmanager
    def _opened(url):
        yield object()

    def _always_locked(conn):
        raise psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")

    monkeypatch.setattr(db_module, "connect_to", _opened)
    monkeypatch.setattr(db_module, "migrate", _always_locked)
    monkeypatch.setattr(db_module, "_sleep", lambda s: None)
    assert db_module.main(["--wait-s", "0"]) == 1
    assert "not applied" in capsys.readouterr().err.lower()
