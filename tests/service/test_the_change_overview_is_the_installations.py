"""An installation turns its change overview — the change line and the touch picture — off from its own console
Settings page, and it is on until it does (part 3 of the change line, C11).

Three halves, one column (`installations.change_notes`, NULL is on): the console's field and its save, the record's
read, and the handler, which reads the installation's choice where it already reads the deployment's switch and
before the engine — so a switched-off installation starts neither the reader-language call nor `diffox touch`, and
both records say `turned_off`, a reason of its own beside the deployment's `off`.
"""
from __future__ import annotations


import pytest

from diffox.service import handler, records
from tests.service.ledger_round_seeds import IID, _install
from tests.service.test_handler import _review, _Settings, seeded  # noqa: F401
from tests.service.test_the_handler_hands_the_change_line_to_the_summary import _TURKISH, _reader
from tests.service.test_the_handler_hands_the_touch_picture_to_the_summary import (_PICTURE, _UNMEASURED,
                                                                                    _WITH_INTENT, _big_change,
                                                                                    _counting_rounds, _posting,
                                                                                    _steps, _stored, _world)

pytestmark = pytest.mark.usefixtures("_database_gate")


def _column(db, installation_id=IID):
    return db.execute("SELECT change_notes FROM installations WHERE installation_id = %s",
                      (installation_id,)).fetchone()[0]


# --- the record ------------------------------------------------------------------------------------------------------

def test_the_read_is_off_only_for_false_and_on_for_null_and_for_no_row(db):
    _install(db)
    assert _column(db) is None, "positive control: a row that never chose holds NULL"
    assert records.change_notes(db, IID) is True
    assert records.change_notes(db, IID + 1) is True, "no row is the default, and the default is on"
    db.execute("UPDATE installations SET change_notes = false WHERE installation_id = %s", (IID,))
    assert records.change_notes(db, IID) is False


def test_the_writer_stores_on_as_null_and_off_as_false_and_none_leaves_it(db):
    """On is NULL, never `true`: "never touched" and "turned back on" are one value to the reader."""
    _install(db)
    assert records.update_installation_settings(db, IID, change_notes=False) is True
    assert _column(db) is False
    assert records.update_installation_settings(db, IID, lang="tr") is True
    assert _column(db) is False, "a save that does not name it leaves it"
    assert records.update_installation_settings(db, IID, change_notes=True) is True
    assert _column(db) is None, "on is stored as NULL, not as true"
    with pytest.raises(ValueError):
        records.update_installation_settings(db, IID, change_notes="false")
    assert _column(db) is None


# --- the console's field ---------------------------------------------------------------------------------------------


# --- the console's save ----------------------------------------------------------------------------------------------


def test_the_operators_feed_words_the_switch():
    """The console's history row reaches the operator's `What changed` feed, which words every key."""
    from diffox.service import admin_audit  # noqa: PLC0415

    assert admin_audit.setting_label("change_notes") == "change overview"
    assert (admin_audit.settings_value("change_notes", None), admin_audit.settings_value("change_notes", False)) == ("On", "Off")
    assert admin_audit.setting_label("not_a_knob") == "a retired setting", "the control: an unlabelled key"


# --- the handler -----------------------------------------------------------------------------------------------------

@pytest.fixture()
def installation(admin):
    """Installation 7 — the one `seeded` files reviews for — in Turkish, so a shown line starts a reader call,
    with the switch as the test sets it."""
    def choose(change_notes):
        admin.execute("DELETE FROM installations WHERE installation_id = 7")
        admin.execute("INSERT INTO installations (installation_id, account_login, status, lang, change_notes) "
                      "VALUES (7, 'acme', 'allowed', 'tr', %s)", (change_notes,))
    try:
        yield choose
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def _a_review(seeded, tmp_path, monkeypatch, **kw):  # noqa: F811
    _big_change(monkeypatch)
    asked = _counting_rounds(monkeypatch)
    readers: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(readers))
    seen: list = []
    posted: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, posted=_posting(posted),
                  run_override=_world(tmp_path, seen=seen, usage=_WITH_INTENT), **kw)
    return got, asked, readers, seen, posted


def test_an_installation_that_turned_it_off_starts_no_step_no_reader_call_and_counts_no_round(
        seeded, installation, tmp_path, monkeypatch):  # noqa: F811
    installation(False)

    got, asked, readers, seen, posted = _a_review(seeded, tmp_path, monkeypatch)

    assert got == 4242 and [call["name"] for call in seen].count("review") == 1, "the review ran and posted"
    assert _steps(seen) == [] and readers == [] and asked == []
    assert posted[0]["touch"] is None and posted[0]["change"] is None
    # `first_round` IS `None` ON BOTH: a switch asks nobody about the round, and the reason says why.
    line = {"shown": False, "why_not": "turned_off", "lang": "tr", "first_round": None}
    picture = {"drawn": False, "why_not": "turned_off", **_UNMEASURED, "first_round": None}
    assert posted[0]["report"]["change_line"] == line and _stored(seeded)["change_line"] == line
    assert posted[0]["report"]["touch"] == picture and _stored(seeded)["touch"] == picture


def test_the_same_review_with_the_column_null_draws_both(seeded, installation, tmp_path, monkeypatch):  # noqa: F811
    """The control of the test above: the same installation, the same review, the column never touched."""
    installation(None)

    got, asked, readers, seen, posted = _a_review(seeded, tmp_path, monkeypatch)

    assert got == 4242 and len(_steps(seen)) == 1 and len(readers) == 1 and len(asked) == 1
    assert posted[0]["touch"] == _PICTURE and posted[0]["change"]["text"] == _TURKISH
    assert _stored(seeded)["touch"]["drawn"] is True and _stored(seeded)["change_line"]["shown"] is True


def test_a_switch_that_cannot_be_read_reads_as_on_and_journals(
        seeded, installation, tmp_path, monkeypatch, capsys):  # noqa: F811
    """An unreadable switch must not turn off what the customer did not. The failure is a real statement error, so
    the savepoint is what keeps the review's transaction usable."""
    installation(False)

    def broken(conn, installation_id):
        conn.execute("SELECT change_notes FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "change_notes", broken)

    got, asked, readers, seen, posted = _a_review(seeded, tmp_path, monkeypatch)

    assert got == 4242 and len(_steps(seen)) == 1 and len(readers) == 1 and len(asked) == 1
    assert posted[0]["report"]["change_line"]["shown"] is True and posted[0]["report"]["touch"]["drawn"] is True
    assert "change-overview switch could not be read, so it reads as on" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"


@pytest.mark.parametrize("column", [False, None])
def test_the_deployment_switch_off_records_off_whatever_the_column_says_and_does_not_read_it(
        seeded, installation, tmp_path, monkeypatch, column):  # noqa: F811
    installation(column)
    read: list = []
    real = records.change_notes
    monkeypatch.setattr(records, "change_notes", lambda conn, iid: read.append(iid) or real(conn, iid))

    got, asked, readers, seen, posted = _a_review(seeded, tmp_path, monkeypatch,
                                                  settings=_Settings(change_line=False))

    assert got == 4242 and _steps(seen) == [] and readers == [] and asked == []
    assert posted[0]["report"]["change_line"]["why_not"] == "off"
    assert posted[0]["report"]["touch"]["why_not"] == "off"
    assert read == [], "the deployment decided; the installation's switch is not asked"


def test_the_installations_switch_is_read_once_when_nothing_else_decided(
        seeded, installation, tmp_path, monkeypatch):  # noqa: F811
    """The control of `does_not_read_it` above: with the deployment's switch on, the column is asked, once."""
    installation(None)
    read: list = []
    real = records.change_notes
    monkeypatch.setattr(records, "change_notes", lambda conn, iid: read.append(iid) or real(conn, iid))

    _a_review(seeded, tmp_path, monkeypatch, settings=_Settings(change_line=True))

    assert read == [7]
