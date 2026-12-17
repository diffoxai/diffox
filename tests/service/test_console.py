"""No customer surface states the price rule or says a review is charged at what it cost, and the account and settings
helpers other test files build their rows with (`_install`, `_settings`, `_NOW`).

The console's own pages were tested here until the console this server drew left (2026-12-11); who may read an account
is the console's API's now (`api_roles`, `test_the_api_*`).
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import language
from diffox.service.settings import Settings


pytestmark = pytest.mark.usefixtures("_database_gate")

_NOW = dt.datetime(2026, 9, 2, 12, 0, tzinfo=dt.timezone.utc)


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                github_client_id="Iv1.client", github_client_secret="cs",
                session_secret="s" * 32)
    base.update(over)
    return Settings(**base)


def _install(db, installation_id=42, login="acme", status="allowed", *, installed_at=None, key=False):
    """The account's row, and its own Anthropic key's where `key` says so (the row the key card leaves; nothing opens it):
    an account that stores none draws the key's notice and pill (step 6 of the own-key program)."""
    if installed_at is None:
        db.execute("INSERT INTO installations (installation_id, account_login, status) "
                   "VALUES (%s, %s, %s)", (installation_id, login, status))
    else:
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (%s, %s, %s, %s)", (installation_id, login, status, installed_at))
    if key:
        db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
                   "'v1.sealed.console-test', 'Q7xa')", (installation_id,))


# THE TEST OF THE CONSOLE'S PAYMENT-FEE SENTENCE — REMOVED BY DECISION, not an oversight.
# Its sentence told the customer how a review above the band is priced,
# and the customer is no longer told how any review is priced: the test below asserts the
# sentence is gone, and the rule it described is the operator's.


def test_no_console_string_carries_the_price_rule():
    """THE TABLES ARE THE OTHER HALF. A key nobody calls still ships in the wheel, and a
    translator's file is the next place a `{band}` would come back from — so the band's two
    keys, the at-cost sentence and the figure that printed the band are in no table (the
    parity test holds the rest). The sentence that replaced them, the billing page's first step,
    left the tables with the page (cleanup 8c of the own-key program), as a key no call reaches does."""
    import json  # noqa: PLC0415
    from importlib import resources  # noqa: PLC0415

    folder = resources.files("diffox.service") / "strings"
    gone = ("A review costs you", "Priced per review, shown on its own row",
            "Priced per review, shown on its own row. Reviews stop when the balance is spent; "
            "nothing is ever charged beyond it.", "Top up the balance: reviews are priced per review")
    codes = [code for code in language.AVAILABLE if code != "en"]
    assert codes, "positive control: there are tables to read"
    for code in codes:
        table = json.loads((folder / f"{code}.json").read_text(encoding="utf-8"))
        assert "Home" in table and len(table) > 1_000, (code, "floor: the table is read, whole")
        stale = [k for k in table if "{band}" in k or "charged what it cost us" in k or k in gone]
        assert not stale, (code, stale)


# THE TEST THAT THE REPOSITORY TABLE SPEAKS OF A PRICE, NOT OF COST, MOVED (Task 13, Derli
# Toplu, 2026-09-24) with the Repositories card it named, to Bakiye ve kullanım's "Depolara
# göre"; that page and its test left with Paddle in cleanup 8c of the own-key program.


def test_no_surface_still_says_a_review_is_charged_at_what_it_cost():
    import pathlib
    repo = pathlib.Path(__file__).resolve().parents[2]
    # The server's surfaces and the public site's, whose pages and posts a customer reads too.
    hits = [p for root in (repo / "src" / "diffox" / "service", repo / "site" / "src" / "diffox_site")
            for p in root.rglob("*") if p.is_file() and p.suffix in (".py", ".html", ".json")
            and "at what it cost" in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []
    # POSITIVE CONTROL: the search would find the sentence if it were there.
    assert "at what it cost" in "each review is charged at what it cost"


# ---------------------------------------------------------------------------
# Per-tab headings (2026-09-14, panels design E, plan 2, Decision 1). The shared rich
# head — status pill, balance, runway, installed-relative, today/this-week, the manager
# sentence — left every tab, Overview included. Findings/Reviews/Billing/Settings now
# open with their own title and the design's one-line sub; Overview keeps the login as
# its title and gains a sub of the account's own facts. The rail's Billing `low` badge
# is now the ONLY place the low-balance signal still reaches Findings/Reviews/Settings.
# ---------------------------------------------------------------------------
