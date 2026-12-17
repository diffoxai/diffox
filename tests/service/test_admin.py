"""The beta gate an operator can actually open, and the typo it refuses.

🔴 §4.4's OWN NOTE RECORDS THE FAILURE THIS EXISTS FOR. The status was moved by
hand-written SQL and the schema comment was the operating instruction; an operator
followed it, typed `active`, the column had no CHECK and took it, and a customer sitting
on the allowlist got `not_allowed` on every delivery with their reviews silently never
running.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from diffox.service.records import (
    STATUSES,
    UnknownInstallation,
    remember_installation,
    set_status,
)

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

@pytest.fixture()
def installed(db):
    """One installation, under an identity NO OTHER TEST FILE USES.

    🔴 THE LOGIN USED TO BE `a-customer`, AND SO DOES `test_webhook.py`'s. That file
    COMMITS, so a row it left `blocked` survived into this file's transaction — and once
    `remember_installation` began inheriting a blocked status by account login (records.py,
    2026-08-31), this fixture's brand-new installation was born `blocked` instead of
    `pending` whenever the shuffled file order put the webhook tests first.

    Found by the randomised-order job at seed 33338236529 and reproduced locally at the
    same seed. The rule itself is right: two GitHub accounts cannot hold one login at the
    same time, so the collision is a property of the fixtures and not of production.

    The identity is therefore this file's own. A test database accumulates committed rows,
    so an identity shared between two files is a coupling nobody declared.
    """
    remember_installation(db, 4242, account_login="admin-cli-customer",
                          account_id=424200)
    yield db
    db.execute("DELETE FROM installations WHERE installation_id = 4242")


def test_a_new_installation_starts_PENDING_and_moving_it_answers_what_it_WAS(installed):
    """"Allowed them" and "they were already allowed" are different facts, and an operator
    running this twice deserves to know which one happened."""
    assert set_status(installed, 4242, "allowed") == "pending"
    assert set_status(installed, 4242, "allowed") == "allowed"


def test_ALLOWING_from_the_command_line_puts_nothing_on_the_ledger(installed):
    """`diffox-installations --set <id> allowed` is `set_status` and nothing else. It started a meter at zero while a
    balance gated reviews, so an allowed installation could not review for free; no work waits on a balance since every
    account's work runs on its own key, so allowing writes no ledger row at all (cleanup 8b of the own-key program)."""
    assert set_status(installed, 4242, "allowed") == "pending", "control: the command did move the row"

    assert installed.execute("SELECT count(*) FROM balance_events WHERE installation_id = 4242").fetchone()[0] == 0


def test_the_command_refuses_to_allow_an_installation_GitHub_uninstalled(installed, monkeypatch, capsys):
    """🔴 THE GUARD IS THE WRITER'S, so `diffox-installations --set <id> allowed` has it as the panel does (premium panels S4,
    Task 18, defect 2): a refusal printed with the command's own usage error, and nothing moved — no status, no meter. A
    departed row can still be blocked or put back to pending from the command line, and a live one allowed (the controls)."""
    from contextlib import nullcontext

    from diffox.service import admin

    monkeypatch.setattr(admin, "load", lambda: SimpleNamespace())
    monkeypatch.setattr(admin, "connect", lambda _settings: nullcontext(installed))
    installed.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = 4242")

    def snapshot():
        return (installed.execute("SELECT status FROM installations WHERE installation_id = 4242").fetchone(),
                installed.execute("SELECT count(*) FROM balance_events WHERE installation_id = 4242").fetchone())

    before = snapshot()
    with pytest.raises(SystemExit) as refused:
        admin.main(["--set", "4242", "allowed"])
    assert refused.value.code == 2 and "uninstalled from GitHub" in capsys.readouterr().err
    assert snapshot() == before, "the refusal moved nothing"
    assert admin.main(["--set", "4242", "blocked"]) == 0 and admin.main(["--set", "4242", "pending"]) == 0   # control
    installed.execute("UPDATE installations SET uninstalled_at = NULL WHERE installation_id = 4242")
    assert admin.main(["--set", "4242", "allowed"]) == 0 and snapshot() != before                          # control


def test_every_status_in_the_vocabulary_is_reachable(installed):
    """Derived from `STATUSES` rather than typed out: a value added to the column's CHECK
    and not here would be a status nothing can set."""
    for status in STATUSES:
        set_status(installed, 4242, status)
        assert installed.execute(
            "SELECT status FROM installations WHERE installation_id = 4242"
        ).fetchone()[0] == status


def test_the_TYPO_is_refused_BY_NAME_and_before_the_database_sees_it(installed):
    """🔴 THE ONE THAT COST A CUSTOMER THEIR REVIEWS. The CHECK refuses it too, and this
    refuses it one layer earlier — with the three values printed, so the operator is told
    what to type rather than what not to."""
    with pytest.raises(ValueError) as caught:
        set_status(installed, 4242, "active")
    assert "active" in str(caught.value)
    for status in STATUSES:
        assert status in str(caught.value)


def test_an_installation_that_does_not_EXIST_is_not_CREATED(db):
    """§4.4's gate exists so an unexpected installation cannot spend anything. A row
    invented for an id somebody typed would be the same door with a different key."""
    with pytest.raises(UnknownInstallation):
        set_status(db, 999_999, "allowed")
    assert db.execute(
        "SELECT count(*) FROM installations WHERE installation_id = 999999"
    ).fetchone()[0] == 0


def test_the_command_is_REGISTERED_and_resolves():
    """A deploy step with no name is a step that gets composed as SQL against a production
    table instead."""
    import importlib
    import pathlib
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[2]
    scripts = tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"]
    assert "diffox-installations" in scripts
    module, _, attribute = scripts["diffox-installations"].partition(":")
    assert callable(getattr(importlib.import_module(module), attribute))
