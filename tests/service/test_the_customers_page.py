"""Müşteriler, the operator's customer list (premium panels S4, Task 10; spec §4.5 `operasyon-musteriler`, §5.2, §6.2):
`/admin/installations`, from the leaf `admin_customers` and a loader of its own.

WHAT IS HELD HERE IS WHAT THE PAGE WRITES AND WHAT IT READS. A paused row restarts from the list and no other row writes; each
waiting account's Onayla opens its own dialog, whose one form admits that account with the page's token. The search finds a
login or a whole id and draws what was typed escaped. THE LOADER IS A FIXED HANDFUL OF STATEMENTS however many accounts
there are.

Every page the cast draws untouched is read through `proto.seen`; a page after a write through `proto.pages()`. Ids this
file plants are its own block (9_200_xxx), rolled back with each test's savepoint.
"""
from __future__ import annotations

import html as _html
import re
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import pytest

from diffox.service import admin_customers, fmt, kit, language, panel, records
from tests.service.operator_html import section, words
from tests.service.shell_rows import page, said
from tests.service.test_an_operator_request_holds_one_connection_at_a_time import _panel
from tests.service import operator_door
from tests.service.screens import prototype_world
from tests.service.counting import Counting as _Counting
from tests.service.operator_fixtures import _install_and_leave
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

LIST = "/admin/installations"
_ROW = re.compile(r'<tr data-href="[^"]*/admin/i/(\d+)"')


def _ids(html: str) -> list[int]:
    """The accounts a page's table lists, in its order."""
    return [int(i) for i in _ROW.findall(html)]


def _row_of(html: str, iid: int) -> str:
    """One account's row, cut out by the page it opens."""
    found = re.findall(rf'<tr data-href="[^"]*/admin/i/{iid}".*?</tr>', html, re.S)
    assert len(found) == 1, (iid, len(found))
    return found[0]


def _chips(html: str) -> dict[str, int]:
    """Each chip the toolbar draws → its count, keyed by the filter its address names (`status`; none is Tümü)."""
    group = html.split('<div class="chips" role="group"', 1)[1].split("</div>", 1)[0]
    out = {}
    for href, count in re.findall(r'<a class="fchip" href="([^"]*)"[^>]*>[^<]*<span class="n">([^<]*)</span></a>', group):
        out[parse_qs(urlsplit(_html.unescape(href)).query).get("status", ["all"])[0]] = int(re.sub(r"\D", "", count))
    assert out, "floor: the toolbar drew its chips"
    return out


def _customers(db) -> list[admin_customers.Customer]:
    """The rows the route reads, through its own loader."""
    return panel._customers(db, now=db.execute("SELECT now()").fetchone()[0])


def _drop_key(db, iid: int) -> None:
    """The account stores no Anthropic key, whatever the cast gave it (`records.forget_provider_key`'s table, by hand)."""
    db.execute("DELETE FROM provider_keys WHERE installation_id = %s", (iid,))


def _plant_blocked_keyless_and_departed(db, cast) -> dict[str, int]:
    """One paused account, one enabled account with no key and one that left, each through the product's writers: orbit
    paused (`records.set_status`), kestrel's key gone, and an installation that came and went before anyone let it in
    (`_install_and_leave`)."""
    orbit, kestrel = cast.ids["orbit"], cast.ids["kestrel"]
    assert records.set_status(db, orbit, "blocked")
    _drop_key(db, kestrel)
    return {"blocked": orbit, "keyless": kestrel, "gone": _install_and_leave(db)}


# --- the page ----------------------------------------------------------------------------------------------------------


def test_the_search_finds_a_login_or_an_id_within_its_chip(proto):
    assert _ids(proto.seen("admin", f"{LIST}?q=FERN")) == [proto.cast.ids["fernway"]]
    assert _ids(proto.seen("admin", f"{LIST}?q={proto.cast.ids['halcyon']}")) == [proto.cast.ids["halcyon"]]
    assert _ids(proto.seen("admin", f"{LIST}?q={str(proto.cast.ids['halcyon'])[:-1]}")) == [], "an id is matched whole"
    empty = proto.seen("admin", f"{LIST}?status=pending&q=acme")
    assert "Bu aramaya uyan müşteri yok." in said(empty)
    assert "status=pending" in empty.split("Aramayı temizle", 1)[0][-300:]
    assert "&lt;script&gt;" in proto.seen("admin", f"{LIST}?q=%22%3E%3Cscript%3E")
    assert _chips(proto.seen("admin", f"{LIST}?q=FERN")) == _chips(proto.seen("admin", LIST))


class _CountingOpener:
    """The test's connection, handed out as `connect` is, every statement of every request counted (`_Counting`)."""

    def __init__(self, conn):
        self._conn, self.calls = conn, 0

    @contextmanager
    def __call__(self):
        counted = _Counting(self._conn)
        try:
            yield counted
        finally:
            self.calls += counted.calls


def _statements(proto, path: str) -> int:
    opener = _CountingOpener(proto.db)
    r = _panel(proto.db, opener, prototype_world(proto.cast)).get(path)
    assert r.status_code == 200 and 'data-route="operasyon-musteriler"' in r.text, r.text[:300]
    return opener.calls


def test_forty_more_accounts_read_the_same_statements(proto):
    first = _statements(proto, LIST)
    for iid in range(9_200_001, 9_200_041):
        records.remember_installation(proto.db, iid, account_login=f"t10-{iid}", account_id=iid)
    assert _statements(proto, LIST) == first >= 4
    assert _statements(proto, f"{LIST}?q=t10") == first + 1, "a search is one statement more (`matching_account_ids`)"


def test_a_paused_row_restarts_from_the_list_and_no_other_row_writes(proto):
    planted = _plant_blocked_keyless_and_departed(proto.db, proto.cast)
    html = page(proto.pages(), "admin", f"{LIST}?status=blocked")
    row = _row_of(html, planted["blocked"])
    assert f'action="/admin/i/{planted["blocked"]}/status"' in row and 'name="status" value="allowed"' in row
    assert 'name="back" value="installations"' in row and "Yeniden başlat" in said(row)
    body = page(proto.pages(), "admin", LIST).split('data-route="operasyon-musteriler"', 1)[1]
    assert planted["blocked"] in _ids(body), "fixture: the paused account is on Tümü's first page (it billed the second most)"
    # THE WAITING ROWS' ONAYLA DIALOGS FOLLOW THE LIST (Task 11): each holds the one form that admits its account.
    listed, dialogs = body.split('<dialog class="dlg"', 1)[0], re.findall(r'<dialog class="dlg".*?</dialog>', body, re.S)
    forms = re.findall(r"<form\b[^>]*>", listed)
    assert len(forms) == 2 and 'class="tb-search-form"' in forms[0] and body.count("Yeniden başlat") == 1, forms
    waits = {c.iid for c in _customers(proto.db) if records.is_waiting(c.status, c.gone)}
    waiting = [iid for iid in _ids(listed) if iid in waits]
    assert waiting and [re.findall(r'<form\b[^>]*action="[^"]*/admin/i/(\d+)/approve"', d) for d in dialogs] == \
        [[str(i)] for i in waiting], "one dialog per waiting row shown, each admitting its own account"
    # THE RESTART NAMES THE STANDING IT WAS DRAWN FOR (`expect`, which is "blocked"), so what a row must not post is the STATUS.
    assert 'name="status" value="blocked"' not in body and 'name="expect" value="blocked"' in body, \
        "no row of the list pauses an account"


# --- Onay bekleyenler ----------------------------------------------------------------------------------------------------

def _read(proto) -> list[admin_customers.Customer]:
    """The rows the route reads, by the page's own clock."""
    return panel._customers(proto.db, now=proto.cast.now)


def test_onay_bekleyenler_draws_a_card_for_each_waiting_account_with_its_own_approve(proto):
    now = proto.cast.now
    with language.speaking("tr"):                # the installer's facts are worded when the rows are read, in the page's language
        rows = _read(proto)
    waiting = admin_customers.listed(rows, "pending", None)
    assert 0 < len(waiting) <= admin_customers.NOTES_SHOWN, "fixture: the cast's waiting accounts fit the cards"
    assert any(c.waiting_prs for c in waiting) and any(not c.waiting_prs for c in waiting), "fixture: one has a pull request queued"
    token = operator_door.FORM                                           # the door's own session's form token
    for path in (LIST, f"{LIST}?status=allowed"):                        # under a chip that lists none of them, too
        html = proto.seen("admin", path)
        cards = section(html, "msr-h-waiting").split('<div class="card ops-note">')[1:]
        assert len(cards) == len(waiting), path
        for c, card in zip(waiting, cards):                              # the longest waiting first, the list's own order
            with language.speaking("tr"):
                waits = admin_customers._prs_waiting(c.waiting_prs) if c.waiting_prs else "henüz pull request yok"
                when = fmt.moment_text(c.installed_at, now=now, time=False)
            assert f'<a class="ops-note-x ops-name" href="/admin/i/{c.iid}">{kit.e(c.login)}</a>' in card
            assert words(c.installer_html) in words(card) and f"{when} · {waits}" in words(card), words(card)
            assert f'href="#approve-{c.iid}"' in card and "Onayla" in words(card) and "<form" not in card
            # THE CARD'S ONAYLA OPENS THE ACCOUNT'S OWN DIALOG, the existing approve form: one on the page, posting to the
            # approve route with the page's token.
            assert html.count(f'id="approve-{c.iid}"') == 1, "one dialog an account, though a card and a row can both open it"
            dialog = html.split(f'id="approve-{c.iid}"', 1)[1].split("</dialog>", 1)[0]
            assert f'<form method="post" action="/admin/i/{c.iid}/approve"' in dialog
            assert f'name="token" value="{token}"' in dialog, "the write's token is the page's"
    assert f'href="#approve-{waiting[0].iid}"' not in "".join(
        _row_of(proto.seen("admin", f"{LIST}?status=allowed"), i) for i in _ids(proto.seen("admin", f"{LIST}?status=allowed"))), \
        "control: under Etkin no ROW opens that dialog — the card does"
