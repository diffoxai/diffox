"""Where a customer's sealed key lives, and what removes it (`provider_keys`, `service/records.py`).

The table holds a seal and the last four characters. These hold the rest of what its note in
`schema.sql` says: the page is handed no seal, a key in the clear is refused by the column, an
uninstall deletes the key while it keeps the installation's row, a reinstall carries the settings
and not the key, and a save and an uninstall of the same installation take turns.
"""
from __future__ import annotations

import psycopg
import pytest

from diffox.service import records

pytestmark = pytest.mark.usefixtures("_database_gate")

#: Shaped like a seal and like nothing a provider would accept. `vault` is not needed here:
#: these tests are about the table, and what the seal is made of is the other file's subject.
SEAL = "v1.0123456789abcdef." + "Qk9keQ" * 40
#: Shaped like a key, for the one test that tries to store it unsealed.
IN_THE_CLEAR = "sk-test-" + "Ab3x" * 13
ACME, ACCOUNT = 93001, 94001


def _installed(db, iid: int = ACME, account: int = ACCOUNT) -> int:
    records.remember_installation(db, iid, account_login=f"account{account}", account_id=account)
    return iid


def _keep(db, iid: int = ACME, sealed: str = SEAL, tail: str = "Ab3x", **who) -> bool:
    return records.keep_provider_key(db, iid, provider="anthropic", sealed=sealed, tail=tail, **who)


def _rows(db, iid: int = ACME) -> list:
    return db.execute("SELECT provider, sealed, tail, set_by_id, set_by_login FROM provider_keys "
                      "WHERE installation_id = %s", (iid,)).fetchall()


def test_a_key_is_kept_sealed_and_the_page_is_handed_no_seal(db):
    _installed(db)
    assert records.provider_key_shown(db, ACME, provider="anthropic") is None      # the control: none yet
    assert records.sealed_provider_key(db, ACME, provider="anthropic") is None
    assert _keep(db, by_id=7, by_login="octocat") is True
    shown = records.provider_key_shown(db, ACME, provider="anthropic")
    assert (shown[0], shown[2]) == ("Ab3x", "octocat") and shown[1] is not None
    assert SEAL not in map(str, shown), "the process that draws the page cannot open a seal and is handed none"
    assert records.sealed_provider_key(db, ACME, provider="anthropic") == SEAL


def test_a_second_key_replaces_the_first_and_everything_about_it(db):
    _installed(db)
    _keep(db, by_id=7, by_login="octocat")
    other = SEAL.replace("Qk9keQ", "Wm9vbQ")
    assert _keep(db, sealed=other, tail="zZ9q", by_id=8, by_login="hubot") is True
    assert _rows(db) == [("anthropic", other, "zZ9q", 8, "hubot")]


def test_only_an_installed_installation_is_given_a_key(db):
    assert _keep(db, iid=ACME + 5) is False and _rows(db, ACME + 5) == []          # nobody installed that id
    _installed(db)
    records.forget_installation(db, ACME)
    assert _keep(db) is False and _rows(db) == []
    assert _keep(db, iid=_installed(db, ACME + 1, ACCOUNT + 1)) is True            # the control: an installed one is


def test_a_key_in_the_clear_is_refused_by_the_column(db):
    """A writer that skipped the vault gets a constraint error and not a secret in the table."""
    _installed(db)
    for bad in ({"sealed": IN_THE_CLEAR}, {"sealed": "v2.abc.def"}, {"sealed": "v1.onlyonepart"},
                {"tail": "abc"}, {"tail": "abcde"}, {"tail": ""}):
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            _keep(db, **bad)
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        records.keep_provider_key(db, ACME, provider="openrouter", sealed=SEAL, tail="Ab3x")
    assert _rows(db) == []
    assert _keep(db) is True                                                       # the control: a seal is taken


def test_forgetting_a_key_deletes_it_and_says_whether_there_was_one(db):
    _installed(db)
    _installed(db, ACME + 1, ACCOUNT + 1)
    _keep(db)
    _keep(db, iid=ACME + 1)
    assert records.forget_provider_key(db, ACME, provider="anthropic") is True
    assert _rows(db) == [] and records.sealed_provider_key(db, ACME, provider="anthropic") is None
    assert records.forget_provider_key(db, ACME, provider="anthropic") is False
    assert len(_rows(db, ACME + 1)) == 1, "one account forgetting its key forgets nobody else's"


def test_an_uninstall_keeps_the_installation_and_deletes_its_key(db):
    _installed(db)
    _installed(db, ACME + 1, ACCOUNT + 1)
    _keep(db)
    _keep(db, iid=ACME + 1)
    assert records.forget_installation(db, ACME) is True
    assert _rows(db) == [], "an account that removed the App left a secret here; it goes with them"
    assert db.execute("SELECT uninstalled_at IS NOT NULL FROM installations WHERE installation_id = %s",
                      (ACME,)).fetchone() == (True,)
    assert len(_rows(db, ACME + 1)) == 1, "and nobody else's key goes with it"


def test_a_key_left_under_an_uninstalled_installation_is_not_handed_to_a_worker(db):
    """The uninstall deletes the key; this is the reader's own guard, for a row that got past it."""
    _installed(db)
    _keep(db)
    db.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = %s", (ACME,))
    assert len(_rows(db)) == 1                                                     # the control: the row is there
    assert records.sealed_provider_key(db, ACME, provider="anthropic") is None


def test_a_reinstall_carries_the_settings_and_not_the_key(db):
    """The seal is bound to the installation's id, so a copied row would open nowhere; the person
    installing again types the key again."""
    _installed(db)
    records.approve(db, ACME)
    db.execute("UPDATE installations SET lang = 'tr' WHERE installation_id = %s", (ACME,))
    _keep(db)
    records.forget_installation(db, ACME)
    new = ACME + 9
    assert records.remember_installation(db, new, account_login=f"account{ACCOUNT}", account_id=ACCOUNT) == "allowed"
    assert db.execute("SELECT lang FROM installations WHERE installation_id = %s", (new,)).fetchone() == ("tr",)
    assert _rows(db, new) == [] and records.sealed_provider_key(db, new, provider="anthropic") is None


def test_storing_a_key_needs_a_transaction():
    class Autocommitting:
        autocommit = True

        def execute(self, *a, **kw):                    # pragma: no cover - reaching it is the failure
            raise AssertionError("a statement ran on an autocommit connection")

    with pytest.raises(ValueError, match="transaction"):
        records.keep_provider_key(Autocommitting(), ACME, provider="anthropic", sealed=SEAL, tail="Ab3x")


def test_a_save_and_an_uninstall_of_one_installation_take_turns(another_connection, monkeypatch):
    """A save whose check read the row a moment before the uninstall committed would write a key
    nothing ever deletes. Two real connections, because one connection cannot wait for itself."""
    monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 300)
    iid, account = ACME + 20, ACCOUNT + 20
    leaving, saving = another_connection(), another_connection()
    try:
        _installed(leaving, iid, account)
        leaving.commit()
        # The uninstall has marked the row and has not committed: the save must not get past it.
        assert records.forget_installation(leaving, iid) is True
        with pytest.raises(psycopg.errors.LockNotAvailable):
            _keep(saving, iid=iid)
        saving.rollback()
        leaving.commit()
        assert _keep(saving, iid=iid) is False, "and once it has committed there is no installed row to save for"
        saving.commit()
        assert _rows(saving, iid) == []

        # The other way round: a save in flight makes the uninstall wait, and then it deletes what was saved.
        back = iid + 1
        _installed(leaving, back, account + 1)
        leaving.commit()
        assert _keep(saving, iid=back) is True
        with pytest.raises(psycopg.errors.LockNotAvailable):
            records.forget_installation(leaving, back)
        leaving.rollback()
        saving.commit()
        assert records.forget_installation(leaving, back) is True
        leaving.commit()
        assert _rows(saving, back) == []
    finally:
        for conn in (leaving, saving):
            conn.rollback()
        leaving.execute("DELETE FROM provider_keys WHERE installation_id IN (%s, %s)", (iid, iid + 1))
        leaving.execute("DELETE FROM installations WHERE installation_id IN (%s, %s)", (iid, iid + 1))
        leaving.commit()
