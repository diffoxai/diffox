"""The operator's installation page sets no level since 2026-10-27, refuses a POST naming one — and the retired floor —
whole, and still words both in the actions feed, because the rows that moved them are history.

The one-setting design: a customer chooses diffox or diffox ultra and nothing
else, and the operator's door is not a way around it."""
from __future__ import annotations

import base64

import pytest

from diffox.service import admin_audit
from tests.service.test_an_action_names_who_did_it import _FORM, _operator_client

pytestmark = pytest.mark.usefixtures("_database_gate")
IID = 7191


def _install(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, 'acme', 'allowed')", (IID,))


def _post(db, data, **settings_over):
    c, auth = _operator_client(db, **settings_over)
    return c.post(f"/admin/i/{IID}/settings", data={**data, "token": _FORM}, headers=auth,
                  follow_redirects=False)


def _lang(db):
    return db.execute("SELECT lang FROM installations WHERE installation_id = %s", (IID,)).fetchone()[0]


def test_the_operator_page_offers_the_product_and_no_level(db):
    _install(db)
    c, auth = _operator_client(db, ultra_selectable=True)
    page = c.get(f"/admin/i/{IID}?tab=settings", headers=auth).text
    assert 'name="default_product"' in page, "POSITIVE CONTROL: the account's one preference is offered"
    assert 'name="sensitivity"' not in page and 'name="sensitivity_auto"' not in page
    assert "Sensitivity management" not in page and "Manual sensitivity" not in page


@pytest.mark.parametrize("field", ["sensitivity", " Sensitivity_Auto ", "sensitivity_manual"])
def test_an_operator_post_naming_a_retired_level_field_is_refused_whole(db, field):
    """REVIEW FOCUS 1, the operator's door: a tab opened before the deploy still carries the level's fields."""
    _install(db)
    assert _post(db, {field: "low", "lang": "de"}).status_code == 400
    assert _lang(db) is None, "nothing half-applied"
    assert _post(db, {"lang": "de"}).status_code == 303 and _lang(db) == "de", \
        "POSITIVE CONTROL: the same save without the retired field goes through"


def test_an_anonymous_post_naming_a_level_field_learns_nothing(db):
    """The refusal sits after the door's own check, as `privacy`'s does: a stranger is asked who they are, not told
    which fields exist."""
    _install(db)
    c, _auth = _operator_client(db)
    got = c.post(f"/admin/i/{IID}/settings", data={"sensitivity": "low", "token": _FORM}, follow_redirects=False,
                 headers={"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()})
    assert got.status_code == 401


def test_a_post_naming_the_retired_floor_is_refused_whole(db):
    """REVIEW FOCUS 5 of 2026-10-08, the operator's door."""
    _install(db)
    assert _post(db, {"publish_floor": "blocking", "lang": "de"}).status_code == 400
    assert _lang(db) is None


def test_the_actions_feed_still_words_the_retired_level_and_floor():
    """History: settings rows written while the level existed keep their words."""
    assert admin_audit.setting_label("sensitivity") == "sensitivity"
    assert admin_audit.setting_label("sensitivity_auto") == "sensitivity management"
    assert admin_audit.settings_value("sensitivity", None) == "the deployment default"
    # IN THE FAMILY THE ROW RECORDED (`tier_words.audit_word`, premium panels S1 Task 9): a threshold row keeps
    # High · Medium · Low, a units row says its band, and a row that recorded no family — every live one — names both.
    assert admin_audit.settings_value("sensitivity", "high", family="threshold") == "High"
    assert admin_audit.settings_value("sensitivity", "low", family="threshold") == "Low"
    assert admin_audit.settings_value("sensitivity", "low", family="units") == "Critical only"
    assert admin_audit.settings_value("sensitivity", "high") == "Everything · High", "a row with no family names both"
    assert admin_audit.setting_label("publish_floor") == "publishing floor", "a retired key is still worded"
    assert admin_audit.settings_value("publish_floor", None) == "everything", "history still reads as it was written"
