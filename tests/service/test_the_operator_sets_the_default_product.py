"""The operator's installation page offers the default product on a box that serves ultra, saves it,
refuses what the box is not serving, leaves it alone when a POST did not name it, and words it in the
actions feed.

The operator client is `test_an_action_names_who_did_it`'s break-glass door, imported: the same
route and form token the rest of the operator's settings tests go through.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import admin_audit, products, records
from tests.service.test_an_action_names_who_did_it import _FORM, _operator_client

pytestmark = pytest.mark.usefixtures("_database_gate")
IID = 7191
_ON = {"ultra_selectable": True}


def _install(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, 'acme', 'allowed')", (IID,))


def _post(db, data, **settings):
    c, auth = _operator_client(db, **settings)
    return c.post(f"/admin/i/{IID}/settings", data={**data, "token": _FORM}, headers=auth,
                  follow_redirects=False)


def _page(db, **settings) -> str:
    c, auth = _operator_client(db, **settings)
    page = c.get(f"/admin/i/{IID}?tab=settings", headers=auth)
    assert page.status_code == 200, page.text[:300]
    return page.text


def test_the_operator_form_shows_and_saves_the_product_on_a_box_that_serves_it(db):
    """The installation's Settings tab offers the products the deployment serves."""
    _install(db)
    field = _page(db, **_ON).split('aria-labelledby="mst-product"', 1)[1].split("</form>", 1)[0]
    assert re.findall(r'name="default_product" value="([^"]*)"', field) == list(products.choosable(True))
    assert _post(db, {"default_product": "ultra"}, **_ON).status_code == 303
    assert records.default_product(db, IID) == "ultra"
    field = _page(db, **_ON).split('aria-labelledby="mst-product"', 1)[1].split("</form>", 1)[0]
    assert 'value="ultra" checked' in field, "the page shows what was saved"
    assert _post(db, {"default_product": ""}, **_ON).status_code == 303
    assert records.default_product(db, IID) is None


def test_a_box_that_is_not_serving_ultra_shows_no_field_and_refuses_the_value(db):
    _install(db)
    page = _page(db)
    assert 'name="default_product"' not in page
    assert 'id="cap-day"' in page and 'name="lang"' in page, "POSITIVE CONTROL: this is the page with the settings forms"
    assert _post(db, {"default_product": "ultra"}).status_code == 400
    assert records.default_product(db, IID) is None


def test_the_operator_cannot_write_an_unknown_product(db):
    _install(db)
    assert _post(db, {"default_product": "pro"}, **_ON).status_code == 400
    assert records.default_product(db, IID) is None


def test_a_post_without_the_field_leaves_the_product_alone(db):
    """A language-only POST SUCCEEDS and changes the language — so the product left standing is the
    route leaving it alone, not a request that died before writing."""
    _install(db)
    assert _post(db, {"default_product": "ultra"}, **_ON).status_code == 303
    assert _post(db, {"lang": "en"}, **_ON).status_code == 303
    assert db.execute("SELECT lang FROM installations WHERE installation_id = %s", (IID,)).fetchone()[0] == "en"
    assert records.default_product(db, IID) == "ultra"


def test_saving_the_product_is_recorded_as_a_settings_action(db):
    _install(db)
    assert _post(db, {"default_product": "ultra"}, **_ON).status_code == 303
    before, after = db.execute(
        "SELECT before, after FROM actions WHERE installation_id = %s AND action = 'settings' "
        "ORDER BY seq DESC LIMIT 1", (IID,)).fetchone()
    assert (before, after) == ({"default_product": None}, {"default_product": "ultra"})


def test_the_actions_feed_words_the_product():
    assert admin_audit.SETTINGS_LABEL["default_product"] == "default product"
    assert admin_audit.settings_value("default_product", None) == "diffox"
    assert admin_audit.settings_value("default_product", "ultra") == "diffox ultra"


def test_the_feed_words_a_product_this_code_no_longer_knows_as_the_word_that_was_stored():
    """HISTORY OUTLIVES THE VOCABULARY. `actions` keeps every change ever made, and a product that was
    renamed, or one a later release added before a rollback, is a word `products.NAMES` does not have.
    Looking it up raised `KeyError` and took the whole "what changed" page down over one old row."""
    from diffox.service import admin_audit, products

    assert admin_audit.settings_value("default_product", "pro") == "pro"
    assert admin_audit.settings_value("default_product", products.ULTRA) == products.NAMES[products.ULTRA]
    assert admin_audit.settings_value("default_product", None) == products.NAMES[""], "NULL is the box's own, by name"
