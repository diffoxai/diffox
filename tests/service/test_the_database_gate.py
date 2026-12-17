"""The gate that decides whether every OTHER test in this package runs at all.

🔴 A SKIP READS EXACTLY LIKE A PASS, AND THAT IS THE DEFECT CLASS THIS REPOSITORY PAYS
FOR MOST OFTEN. `tests/service/conftest.py` caught `psycopg.OperationalError` around the
admin connection and skipped. Authentication failure (28P01), a wrong database name
(3D000), a wrong port and a host that is simply not there all raise that one class — so a
typo in CI's `DATABASE_URL_TEST` turned every assertion in this package about what
POSTGRES does with a constraint into skips that render identically to "this machine has
no Postgres". "We could not ask" and "there is nothing to ask" have to be two answers, in
the test harness exactly as in the product.

THE LINE IS THE VARIABLE AND NOT THE ERROR. `DATABASE_URL_TEST` unset — or set and empty,
which is the commonest deployment mistake there is — means nobody asked for a database
and a skip is honest. `DATABASE_URL_TEST` set means somebody DID ask, and every way of
not reaching it after that is a failure.

NOTHING HERE OPENS A SOCKET. The gate is driven with a substituted `psycopg.connect`, so
the assertion is about which outcome the gate produces and not about what some port on
this machine happens to be doing — and the package's network refusal stays armed.
"""
from __future__ import annotations

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")


def test_a_configured_but_unreachable_database_FAILS_and_does_not_skip(
    _database_gate, monkeypatch
):
    """A database was named and did not answer: that is a failure, not an absence."""

    def _refuse(*args, **kwargs):
        raise psycopg.OperationalError("connection to server at ... failed")

    monkeypatch.setattr(psycopg, "connect", _refuse)

    # 🔴 NOT `pytest.raises(pytest.fail.Exception)`. A `Skipped` raised inside that block
    # propagates and SKIPS this test — so the mutation this test exists to catch would
    # make it disappear rather than go red, which is the defect being fixed, reproduced
    # one level up in the test that fixes it. Measured: with the gate reverted to a skip,
    # the `raises` form reported `1 skipped` and read exactly like a pass.
    try:
        _database_gate.open_admin("postgresql://someone@localhost:1/nothing")
    except pytest.skip.Exception:
        pytest.fail(
            "the gate SKIPPED a database that was configured and did not answer: "
            "every assertion in this package would go unrun and the suite would "
            "report green"
        )
    except pytest.fail.Exception as exc:
        message = str(exc)
    else:
        pytest.fail("the gate neither failed nor skipped on an unreachable database")

    assert "DATABASE_URL_TEST" in message
    # The class and the SQLSTATE are what tell an operator whether they typed the
    # password wrong or the port wrong. The driver's MESSAGE is not taken: it names a
    # host and a user, and this repository does not put a connection string anywhere a
    # reader might paste it.
    assert "OperationalError" in message
    assert "connection to server" not in message


def test_no_database_configured_is_still_a_SKIP(_database_gate, monkeypatch):
    """The `service` extra is optional, so a machine with no database is legitimate.

    This is the case the old behaviour was right about, and it is why the fix is a line
    between two situations rather than deleting the skip.
    """
    monkeypatch.delenv("DATABASE_URL_TEST", raising=False)

    with pytest.raises(pytest.skip.Exception):
        _database_gate.url()


def test_a_configured_but_EMPTY_variable_is_a_skip_and_not_a_crash(
    _database_gate, monkeypatch
):
    """`export DATABASE_URL_TEST=` is the commonest deployment mistake there is.

    Read with `in` and never `.get(name) or default`, and answered as "nobody asked" —
    an empty string names no database, so there is nothing that could have answered.
    """
    monkeypatch.setenv("DATABASE_URL_TEST", "   ")

    with pytest.raises(pytest.skip.Exception):
        _database_gate.url()
