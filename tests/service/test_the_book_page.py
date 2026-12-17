"""The operator's old book address — the door, the rail and every page's links (plan 2, task 13; premium panels S5, Task 8).

Kârlılık and Fiyat ayrıntısı, the two pages the address drew, weighed what reviews were charged against what they cost;
nothing is charged since cleanup 8d of the own-key program, and every revenue view was removed with it. So the address
leads to Özet, behind the same door as every operator page, and no page links it: what is held here is the ADDRESS, the
door because it was an operator's address, and that no rail row, no operator page and no customer page names it.

IDS ARE THIS FILE'S OWN (8813…): other files COMMIT installations into the same scratch database.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel
from diffox.service.settings import Settings

pytestmark = pytest.mark.usefixtures("_database_gate")

TOKEN = "book-page-token"

#: This file's own installation.
HOLDING = 881301


def _open(conn):
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _settings(**kw) -> Settings:
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                    admin_token=TOKEN, **kw)


def _client(conn, settings: Settings | None = None) -> TestClient:
    """The password door — the one every other operator test in this suite uses. `settings`, when given, is a box built
    earlier: a `Settings` is asked which book its ultra arm is priced by when it is made (`settings.Settings.__post_init__`),
    so a test that REPLACES the books builds its box first."""
    app = FastAPI()
    panel.mount_panel(app, settings or _settings(), connect=_open(conn))
    c = TestClient(app, raise_server_exceptions=False)
    c.headers["Authorization"] = "Basic " + base64.b64encode(f"op:{TOKEN}".encode()).decode()
    return c


def _install(db, iid, login):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, 'allowed')", (iid, login))


def test_the_address_does_not_exist_where_no_password_is_configured(db):
    """`mount_panel`'s early return is the security property: no `admin_token`, no routes."""
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1"),
                      connect=_open(db))
    assert TestClient(app, raise_server_exceptions=False).get("/admin/book").status_code == 404
    # THE FLOOR: with a password the same request is answered — on to Özet.
    led = _client(db).get("/admin/book", follow_redirects=False)
    assert (led.status_code, led.headers.get("location")) == (303, "/admin"), led.headers


#: Every operator page a rail row or a link leads to, and the customer page of `HOLDING`.
_OPERATOR_PAGES = ("/admin", "/admin/installations", "/admin/growth", "/admin/models", "/admin/queue", "/admin/actions",
                   "/admin/traffic", f"/admin/i/{HOLDING}")


def test_no_rail_row_and_no_operator_page_links_the_book(db):
    """KÂRLILIK LEFT THE SIDEBAR with step 6 of the own-key program, and its address left every page with cleanup 8d:
    no rail row names it, and no operator page links it — each page with its control, a link of the rail on the same
    response, so a page that drew nothing could not pass."""
    _install(db, HOLDING, "holds")
    labels = [i["label"] for i in panel._nav("", "overview", days=7)]
    assert "Customers" in labels and "Model costs" in labels, "floor: the business rows are drawn"
    assert "Profitability" not in labels and not any("/admin/book" in i["href"] for i in panel._nav("", "overview", days=7))
    client = _client(db)
    for path in _OPERATOR_PAGES:
        page = client.get(path)
        assert page.status_code == 200, (path, page.status_code, page.text[:300])
        assert "/admin/book" not in page.text, path
        assert 'href="/admin/models' in page.text, (path, "control: the page drew the rail's links")
