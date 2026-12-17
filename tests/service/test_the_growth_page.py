"""Büyüme is the approved prototype's page (premium panels S5, Task 11; spec §4.5 `operasyon-buyume`, decisions.md "Büyüme").

One figure — this month's new customers against last month's — under the title row's switch and its way to Hesaplar. (The
payers, the top-ups of the bars, the first week's funnel to a payment and eight weeks of top-ups were the page's too, until
every revenue view was removed, all of them at once.) The tests that write
take `db` and read no cast: THE CLOCK IS A MAY OF 2031 that no other file uses, so the month's figure is made of rows this
file wrote; the top-ups the seed still writes are ledger rows production holds, which no figure reads.

IDS ARE THIS FILE'S OWN (4851xx installations, 8851xx accounts, logins `bu-*`).
"""
from __future__ import annotations

import base64
import datetime as dt
import re
from contextlib import contextmanager
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import admin_growth, fmt, growth, language, panel
from diffox.service.settings import Settings
from tests.service.operator_html import metrics_of, section, table_rows, tip_of, words
from tests.service.shell_rows import said

pytestmark = pytest.mark.usefixtures("_database_gate")

TOKEN = "growth-business-token"
OPERATOR = 88501
UTC = dt.timezone.utc
_NOW = dt.datetime(2031, 5, 21, 9, 0, tzinfo=UTC)                                          # a Wednesday; its month began on 1 May
D, H = dt.timedelta(days=1), dt.timedelta(hours=1)


def _open(conn):
    @contextmanager
    def _opener():
        yield conn
    return _opener


def _client(db) -> TestClient:
    app = FastAPI()
    language.mount_language(app)
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", admin_token=TOKEN,
                                    operator_ids=(OPERATOR,)), connect=_open(db), now=lambda: _NOW)
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    c.headers["Authorization"] = "Basic " + base64.b64encode(f"admin:{TOKEN}".encode()).decode()
    return c


def _get(db, query: str = "") -> str:
    r = _client(db).get(f"/admin/growth{query}", headers={"Accept-Language": "en"})
    assert r.status_code == 200, r.text[:300]
    return r.text


def _install(db, iid, account_id, *, at, internal=False):
    db.execute("INSERT INTO installations (installation_id, account_login, account_id, status, installed_at, internal_at) "
               "VALUES (%s, %s, %s, 'allowed', %s, %s)", (iid, f"bu-{iid}", account_id, at, _NOW if internal else None))


def _review(db, rid, iid, at):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, created_at) "
               "VALUES (%s, %s, 'acme/api', 1, %s, '{}'::jsonb, true, %s)", (rid, iid, f"sha-{rid}", at))


def _top_up(db, iid, dollars, at):
    db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, at) VALUES (%s, %s, 'top_up', %s)",
               (iid, Decimal(dollars), at))


def _seed(db) -> None:
    """May 2031: three new customers, one of April. 485101 reviewed on day two and paid on day three (inside its week);
    485102 never did anything; 485103 is two days old and reviewed (in the cohort, in no rate); 485104 is April's and paid
    in April, so it is a payer last month and not a new customer."""
    _install(db, 485101, 885101, at=dt.datetime(2031, 5, 3, 9, tzinfo=UTC))
    _review(db, "bu-101", 485101, dt.datetime(2031, 5, 5, 9, tzinfo=UTC))
    _top_up(db, 485101, "300", dt.datetime(2031, 5, 6, 9, tzinfo=UTC))
    _install(db, 485102, 885102, at=dt.datetime(2031, 5, 4, 9, tzinfo=UTC))
    _install(db, 485103, 885103, at=_NOW - 2 * D)
    _review(db, "bu-103", 485103, _NOW - D)
    _install(db, 485104, 885104, at=dt.datetime(2031, 4, 20, 9, tzinfo=UTC))
    _top_up(db, 485104, "40", dt.datetime(2031, 4, 22, 9, tzinfo=UTC))


def _dollars(text: str) -> Decimal:
    return Decimal(re.sub(r"[^0-9.]", "", text))


def _chart_rows(html: str) -> list[list[str]]:
    return table_rows(section(html, "buy-h-weeks"))


# --- the page ---------------------------------------------------------------------------------------------------------

def test_the_figure_counts_this_month_against_last(db):
    """May's three new customers against April's one; the page draws no other figure (the payers left with the charge)."""
    _install(db, 485100, 885100, at=_NOW - 90 * D)                       # so the page has a customer before the rows are written
    _seed(db)
    got = metrics_of(_get(db))
    assert got == {"New customers": ("3", "last month 1")}, got


def test_the_new_customers_tip_names_the_partial_month_against_the_whole_one(db):
    """D1: 'this month' is 1 to today and 'last month' is the whole of it; the sentence is the figure's (i) and is built from
    the clock, so the page cannot compare a partial month with a whole one without saying so."""
    _seed(db)
    tip = said(tip_of(_get(db), "New customers"))
    today = dt.date(2031, 5, 21)
    with language.speaking("en"):
        assert f"This month: 1–{fmt.short_day(today)}; last month: the whole month." in tip, tip
    assert "UTC" in tip


def test_a_new_bookmark_or_an_unknown_view_is_buyume(db):
    for query in ("", "?view=bogus", "?view=&show=hand", "?days=7"):
        assert 'data-route="operasyon-buyume"' in _get(db, query), query


# --- the switch ---------------------------------------------------------------------------------------------------------

def _lit(html: str) -> str:
    return words(re.search(r'<a href="[^"]*" aria-current="true">(.*?)</a>', html.split('class="seg"', 1)[1]).group(1))


def _switch(html: str) -> list[str]:
    return re.findall(r'<a href="([^"]*)"', html.split('class="seg"', 1)[1].split("</div>", 1)[0])


def _accounts_link(html: str) -> str:
    """The way to Hesaplar, in the title row's right slot beside the switch (the funnel's section head held it until the
    funnel left with the charge)."""
    row = html.split('class="title-row"', 1)[1].split('<div class="metrics', 1)[0]
    return re.search(r'<a class="link" href="([^"]*)">Accounts</a>', row).group(1)


def _lede(html: str) -> str:
    return words(re.search(r'<p class="lede">(.*?)</p>', html, re.S).group(1))


def test_the_switch_widens_the_population_and_every_link_keeps_it(db):
    _seed(db)
    _install(db, 485121, 885121, at=_NOW - 2 * D, internal=True)
    own, wide = _get(db), _get(db, "?internal=1")
    news = [int(metrics_of(page)["New customers"][0]) for page in (own, wide)]
    assert news[1] - news[0] == 1, "the marked account joins the month's new ones when the scope widens"
    assert (_lit(own), _lit(wide)) == ("Customers", "Including internal accounts")
    assert _switch(own) == _switch(wide) == ["/admin/growth", "/admin/growth?internal=1"], "the switch is the same two addresses"
    assert (_accounts_link(own), _accounts_link(wide)) == ("/admin/growth?view=accounts",
                                                           "/admin/growth?view=accounts&amp;internal=1"), \
        "the Hesaplar link keeps the scope it was read in"
    assert "Internal accounts included." in _lede(wide) and "Internal accounts included." not in _lede(own)
    assert tip_of(wide, "New customers").endswith("Internal accounts included.")
    assert "Internal accounts" not in tip_of(own, "New customers")


def _the_only_account(monkeypatch, *, internal_only: bool) -> None:
    """The route over a box whose only account is the operator's own (or none), whatever else the scratch database holds."""
    mine = [growth.Account(key=OPERATOR, login="bu-mine", newest=485131, installs=1, installed=_NOW - 30 * D,
                           last_installed=_NOW - 30 * D, gone=None, status="allowed", operator=True, marked=False)]
    monkeypatch.setattr(growth, "load", lambda conn, **kw: mine if internal_only else [])


def test_an_empty_scope_says_what_was_left_out(db, monkeypatch):
    _the_only_account(monkeypatch, internal_only=True)
    html = _get(db)
    assert "No customer has installed yet. 1 account on the box is internal and left out." in said(html)
    action = re.search(r'<a class="link" href="([^"]*)">Include the internal accounts', html)
    assert action and action.group(1) == "/admin/growth?internal=1", "the way in keeps the widened scope"
    assert html.index("title-row") < html.index("left out") and 'class="seg"' in html, "still a title row and a switch"
    assert 'class="metrics' not in html and 'class="chart' not in html, "no figure over nobody"
    wide = _get(db, "?internal=1")
    assert 'class="metrics' in wide and "left out" not in wide, "control: the internal scope has the account and the page"
    _the_only_account(monkeypatch, internal_only=False)
    for query in ("", "?internal=1"):
        bare = _get(db, query)
        assert "No account has installed yet." in bare and "left out" not in bare, query


def test_the_plural_of_left_out_accounts():
    html = admin_growth.empty_scope(left_out=3, internal=False, include_href="/x")
    assert "No customer has installed yet. 3 accounts on the box are internal and left out." in said(html)
    assert "No account has installed yet." in admin_growth.empty_scope(left_out=3, internal=True, include_href="/x")


def test_every_figure_names_its_population():
    b = growth.business([], _NOW)
    for internal in (False, True):
        tips = [re.search(r'data-tip="([^"]*)"', card).group(1) for card in admin_growth.figures(b, internal=internal)]
        assert len(tips) == 1 and all(tip.endswith("Internal accounts included.") == internal for tip in tips), internal
