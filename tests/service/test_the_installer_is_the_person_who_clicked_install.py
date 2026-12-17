"""The installer is the PERSON who clicked "Install" — `sender` in the installation payload — not the account the App
landed on, and the row keeps the first one it was told.

WHY THE PERSON. One GitHub user can create organisations without limit, instantly and for free, and every organisation is a
new `account_id`; a GitHub USER account is the identity that costs something to fake. The automatic gate looks that person
up (`handler._admit`) and writes their age, which is what spotting a farm reads. The signup credit was keyed on them too,
once per person, until no account got one (cleanup 8b of the own-key program): its tests left with it, and these — what
`records.remember_installation` writes about the installer — stay.
"""
from __future__ import annotations

import pytest

from diffox.service import records


def _install(conn, installation_id, *, login, account_id, sender_id, sender_login):
    return records.remember_installation(
        conn, installation_id, account_login=login, account_id=account_id,
        sender_id=sender_id, sender_login=sender_login)


def test_the_sender_is_written_on_the_row(db):
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    row = db.execute("SELECT sender_id, sender_login FROM installations "
                     "WHERE installation_id = 100").fetchone()
    assert row == (99, "alice")


def test_the_first_installer_stays_the_installer(db):
    """A second admin's `unsuspend` on the SAME installation id must not move the person
    the row names — the reviewer's finding against a draft that let the latest event win.
    An absent sender is filled in; a known one is never replaced."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    _install(db, 100, login="acme", account_id=1, sender_id=55, sender_login="bob")
    assert db.execute("SELECT sender_id, sender_login FROM installations "
                      "WHERE installation_id = 100").fetchone() == (99, "alice")

    _install(db, 200, login="globex", account_id=2, sender_id=None, sender_login=None)
    _install(db, 200, login="globex", account_id=2, sender_id=55, sender_login="bob")
    assert db.execute("SELECT sender_id, sender_login FROM installations "
                      "WHERE installation_id = 200").fetchone() == (55, "bob")


def test_the_installer_pair_is_written_together_or_not_at_all(db):
    """A row that knew the id but not the login, then an event naming a DIFFERENT person,
    produced `(99, "bob")` — a pair no event ever sent, and `_admit` would then look up
    bob and hold on a mismatch. Each column COALESCEd alone is what built it (the
    reviewer); the pair moves together or stays."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login=None)
    _install(db, 100, login="acme", account_id=1, sender_id=55, sender_login="bob")
    assert db.execute("SELECT sender_id, sender_login FROM installations "
                      "WHERE installation_id = 100").fetchone() == (99, None), \
        "a hybrid installer: an id from one event beside a login from another"

    _install(db, 200, login="globex", account_id=2, sender_id=None, sender_login="alice")
    _install(db, 200, login="globex", account_id=2, sender_id=55, sender_login="bob")
    assert db.execute("SELECT sender_id, sender_login FROM installations "
                      "WHERE installation_id = 200").fetchone() == (55, "bob"), \
        "a row with no id names nobody the gate can act on; the complete pair is the better one"


def _sender(db, iid):
    return db.execute("SELECT sender_id, sender_login FROM installations "
                      "WHERE installation_id = %s", (iid,)).fetchone()


def test_a_senderless_redelivery_erases_neither_half(db):
    """The pair rule must not cost the promise it was written beside: a redelivery that
    omits the sender erases nothing. Pairing on `sender_id IS NULL` alone took the empty
    login from the newcomer and dropped a known one — the reviewer's finding, against the
    fix for the reviewer's previous finding."""
    _install(db, 100, login="acme", account_id=1, sender_id=None, sender_login="alice")
    _install(db, 100, login="acme", account_id=1, sender_id=None, sender_login=None)
    assert _sender(db, 100) == (None, "alice")

    _install(db, 200, login="globex", account_id=2, sender_id=99, sender_login="bob")
    _install(db, 200, login="globex", account_id=2, sender_id=None, sender_login=None)
    assert _sender(db, 200) == (99, "bob")


def test_the_SAME_person_completes_a_half_written_row(db):
    """`(99, NULL)` is a row keyed on somebody it cannot name, and `_admit` finds nobody to
    look up for that reason. An event carrying THAT id with a login completes
    it; pairing on `sender_id IS NULL` alone made it uncompletable forever."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login=None)
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login="alice")
    assert _sender(db, 100) == (99, "alice")


def test_a_COMPLETE_pair_replaces_a_login_that_names_nobody(db):
    """`(NULL, 'alice')` has no id, so it is not an installer this service can act on. A complete pair is the better record and takes BOTH halves —
    never alice's name beside bob's id."""
    _install(db, 100, login="acme", account_id=1, sender_id=None, sender_login="alice")
    _install(db, 100, login="acme", account_id=1, sender_id=55, sender_login="bob")
    assert _sender(db, 100) == (55, "bob")


@pytest.mark.parametrize("stored_id", [99, None])
def test_the_STORED_login_wins_when_both_halves_name_somebody(db, stored_id):
    """🔴 EVERY OTHER SAME-ID CASE PAIRS A NULL WITH A VALUE, so `COALESCE`'s argument
    order cannot be seen and reversing it leaves them green — the reviewer's finding, and
    the shape of an equivalent mutant. Here neither half is NULL: the stored login is the
    first installer's and it stays, whichever id the row carries."""
    _install(db, 100, login="acme", account_id=1, sender_id=stored_id, sender_login="alice")
    _install(db, 100, login="acme", account_id=1, sender_id=stored_id, sender_login="bob")
    assert _sender(db, 100) == (stored_id, "alice")


def test_a_DIFFERENT_person_completes_nothing(db):
    """The hybrid this rule exists to stop, restated as the case next to the one above:
    a row that already names an id keeps its own login, whoever writes next."""
    _install(db, 100, login="acme", account_id=1, sender_id=99, sender_login=None)
    _install(db, 100, login="acme", account_id=1, sender_id=55, sender_login="bob")
    assert _sender(db, 100) == (99, None)
