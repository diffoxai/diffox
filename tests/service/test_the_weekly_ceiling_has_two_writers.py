"""The weekly ceiling is one value that two people write (premium panels S3, Task 8; spec §5.1, Q6, Review Focus 2).

`installations.weekly_review_cap` is the account's own limit on what a week may spend, and since Q6 the ACCOUNT'S
ADMIN writes it as the operator always has: blank is no weekly ceiling (the day's blank follows the deployment's default; a week
has none), anything else is a positive whole number, and the column's CHECK (`IS NULL OR > 0`) is the database's own guard behind
both. Each write is a `settings` action, and its `actor_kind` says WHO — `customer` from the console, `operator` from the panel.

THE WRITERS ARE ONE RULE (`records.number_of_reviews`, ASCII digits alone, in `records.update_installation_settings`). The
customer's writer is the console's API since the console this server drew left (2026-12-11), and `test_the_api_settings.py`
holds it; the operator's is held here to the same table of typed values.
"""
from __future__ import annotations


import psycopg
import pytest

from diffox.service import panel, records
from tests.service.proto_seed import ACME
from tests.service.screens import _TOKEN
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


def _weekly(db, iid: int = ACME):
    return db.execute("SELECT weekly_review_cap FROM installations WHERE installation_id = %s", (iid,)).fetchone()[0]


def _post_operator(pages, data: dict):
    """The operator panel's door (Basic auth, its own form token), posting the account's settings."""
    return pages.doors["admin"].post(f"/admin/i/{ACME}/settings", data={**data, "token": panel.admin_form_token(_TOKEN)},
                                     follow_redirects=False)


#: Every value a person might type into the box, and what the writer stores for it (`None` is refused and nothing is written).
_TYPED = [("0", None), ("-5", None), ("abc", None), ("1.5", None), (" 7 ", 7), ("١٢", None), ("1_0", None), ("+5", None),
          ("9" * 5000, None), ("2147483648", None), ("7", 7), ("2147483647", 2147483647)]


@pytest.mark.parametrize("typed,stored", _TYPED)
def test_a_weekly_ceiling_is_a_positive_integer_or_nothing_on_the_operator_s_writer(proto, typed, stored):   # Review Focus 2
    pages = proto.pages()
    proto.db.execute("UPDATE installations SET weekly_review_cap = 13 WHERE installation_id = %s", (ACME,))
    expected = 13 if stored is None else stored
    operator = _post_operator(pages, {"weekly_review_cap": typed})
    assert operator.status_code == (400 if stored is None else 303), (typed, operator.status_code)
    assert _weekly(proto.db) == expected, "the operator's writer"


def test_the_writer_leaves_none_stores_blank_as_null_and_refuses_the_rest(proto):
    db = proto.db
    db.execute("UPDATE installations SET weekly_review_cap = 5 WHERE installation_id = %s", (ACME,))
    assert records.update_installation_settings(db, ACME, lang="tr") is True and _weekly(db) == 5, "None leaves it"
    assert records.update_installation_settings(db, ACME, weekly_review_cap="") is True and _weekly(db) is None
    assert records.update_installation_settings(db, ACME, weekly_review_cap=" 12 ") is True and _weekly(db) == 12
    for bad in ("0", "-3", "x", "1.5"):
        with pytest.raises(records.CeilingRefused) as refused:
            records.update_installation_settings(db, ACME, weekly_review_cap=bad, lang="de")
        assert refused.value.fields == ("weekly_review_cap",) and _weekly(db) == 12, bad


def test_the_database_refuses_a_zero_week_whoever_forgot(proto):
    """The CHECK is the database's own second copy of "a positive number or nothing", behind both writers: one that forgot the
    rule would be stopped here and not store a week that reviews nothing."""
    proto.db.execute("SAVEPOINT zero_week")
    with pytest.raises(psycopg.errors.CheckViolation):
        proto.db.execute("UPDATE installations SET weekly_review_cap = 0 WHERE installation_id = %s", (ACME,))
    proto.db.execute("ROLLBACK TO SAVEPOINT zero_week")
