"""An operator request holds at most one database connection at a time (premium panels S4, Global Constraints).

`_shell` reads the sidebar's two counts — Müşteriler's and İş kuyruğu's — for every operator page. Drawn after the
route's own `with opener() as conn:` block it opens a connection of its own; drawn INSIDE that block it must be handed
the route's (`_shell(…, conn=conn)`), or the request holds two at once — and `db.connect` is not pooled, so every nested
open is one more Postgres backend under load. The console this server drew was held to the same rule
until it left (2026-12-11); the operator panel's pages are walked here.

THE OPENER REFUSES A SECOND CONNECTION WHILE ONE IS HELD (`_OneAtATime`), so a page that nests one
fails the request instead of passing on a test double that would have handed the same connection twice. Each page S4
builds or touches appends its address and a marker of what it drew to `PATHS`; a write S4 builds is walked beside them.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import language
from diffox.service import panel as panel_mod
from diffox.service.settings import Settings
from tests.service.proto_seed import ACME
from tests.service.screens import _TOKEN, EXAMPLE, World, prototype_world
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


class _OneAtATime:
    """The test's connection, handed out as `connect` is, refusing a second open while the first is held."""

    def __init__(self, conn):
        self._conn, self.held, self.opened = conn, 0, 0

    @contextmanager
    def __call__(self):
        if self.held:
            raise AssertionError("a second connection while this request still holds one")
        self.held += 1
        self.opened += 1
        try:
            yield self._conn
        finally:
            self.held -= 1


def _panel(db, opener, world: World = EXAMPLE) -> TestClient:
    """The operator panel through the password door, mounted as `screens._admin` mounts it — the
    world's arms and clock — but on `opener`. Server exceptions are raised, so a refused nested open
    fails the test with the opener's own sentence rather than as a 500."""
    app = FastAPI()
    if world.lang is not None:
        language.mount_language(app)
    panel_mod.mount_panel(
        app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                      admin_token=_TOKEN, arm_repos=world.arm_repos, default_arm=world.default_arm,
                      ultra_selectable=world.ultra_selectable), connect=opener,
        now=lambda: world.now)
    client = TestClient(app, raise_server_exceptions=True)
    client.headers["Authorization"] = "Basic " + base64.b64encode(f"op:{_TOKEN}".encode()).decode()
    if world.lang is not None:
        client.cookies.set(language.COOKIE, world.lang)
    return client


#: `(address, what the page drew)`, one per operator page S4 builds or touches.
PATHS = [("/admin/queue", 'data-route="operasyon-kuyruk"'),
         ("/admin/queue?view=pending", 'data-route="operasyon-kuyruk"'),
         ("/admin/queue?view=latest", 'data-route="operasyon-kuyruk"'),
         ("/admin/queue?view=attention&done=requeued", 'class="toast"'),
         ("/admin/queue?done=requeue-refused", 'class="notice bad"'), ("/admin", 'data-route="operasyon"'),
         ("/admin?view=activity", 'data-route="operasyon-etkinlik"'),
         ("/admin/search?q=lumen", 'data-route="operasyon-ara"'), ("/admin/search?q=qq", 'class="notice warn"'),
         ("/admin/installations", 'data-route="operasyon-musteriler"'),
         ("/admin/installations?status=pending&q=fern", 'data-route="operasyon-musteriler"'),
         # ONAYLA'S ANSWERS (Task 11): the toast read from acme's `approve` row, and the stale refusal's notice.
         (f"/admin/installations?done=approved&i={ACME}", 'class="toast"'),
         (f"/admin/installations?done=approve-stale&i={ACME}", 'class="notice bad"'),
         # MÜŞTERİ (Task 12): the head over every tab and the tab's own reads, and Kredi ekle's refusal in its dialog.
         (f"/admin/i/{ACME}", 'data-route="operasyon-musteri"'),
         # AYARLAR (Task 18): the three sections and the stop's dialog, a saved setting's toast, a refused name in the dialog.
         (f"/admin/i/{ACME}?tab=settings", 'id="account"'),
         (f"/admin/i/{ACME}?tab=settings&done=saved-lang", 'class="toast"'),
         (f"/admin/i/{ACME}?tab=settings&done=limits-invalid&bad=day", 'aria-invalid="true"'),
         (f"/admin/i/{ACME}?tab=settings&done=stop-unnamed&confirm=ac", 'class="field-error"'),
         # ÖDEMELER, at the balance's address (Task 15; step 6 of the own-key program, PR 4): Paddle's transactions and fee.
         (f"/admin/i/{ACME}?tab=balance", 'id="mst-h-pay"'),
         # ÖZET AND THE ACCOUNT'S REVIEWS LIST (Task 13), a ledger day's list, and the list's CSV on the same filters.
         (f"/admin/i/{ACME}?days=7", 'id="mst-h-stages"'),
         (f"/admin/i/{ACME}?tab=reviews", 'data-route="operasyon-incelemeler"'),
         (f"/admin/i/{ACME}?tab=reviews&status=done&q=acme&page=2", 'data-route="operasyon-incelemeler"'),
         (f"/admin/i/{ACME}/reviews.csv?days=90&status=done", "review_id,repo,pr,created_at,dollars,"),
         # İNCELEME AS THE OPERATOR READS IT (Task 14): the review, its findings and the shell on one connection.
         (f"/admin/i/{ACME}/r/pv-1", 'data-route="operasyon-inceleme"'),
         # DEPOLAR (Task 16): the repositories, the foot's totals and categories, on the period and on another one.
         (f"/admin/i/{ACME}?tab=repos", 'id="mst-h-repos"'), (f"/admin/i/{ACME}?tab=repos&days=7", 'id="mst-h-repos"'),
         # TESLİMATLAR (Task 17): today's deliveries, another UTC day's (Kayıt arama's link) and a longer batch of it.
         (f"/admin/i/{ACME}?tab=deliveries", 'id="mst-h-deliveries"'),
         (f"/admin/i/{ACME}?tab=deliveries&day=2026-10-01&n=40", 'id="mst-h-deliveries"'),
         # TRAFIK (S6, Task 2): the page on its default window and on another.
         ("/admin/traffic", 'data-route="operasyon-trafik"'),
         ("/admin/traffic?days=7", 'data-route="operasyon-trafik"'),
         # TRAFIK'S EDGES (Task 15): the longest window, a hand-typed sort and batch of every list, and a flash key the shell reads.
         ("/admin/traffic?days=90", 'data-route="operasyon-trafik"'),
         ("/admin/traffic?sort=v&dir=asc&n_pages=16&n_posts=16&n_days=14", 'data-route="operasyon-trafik"'),
         ("/admin/traffic?days=7&done=saved", 'data-route="operasyon-trafik"'),
         ("/admin/models", 'data-route="operasyon-modeller"'),
         ("/admin/models?view=calls", 'data-route="operasyon-cagrilar"'),
         # BÜYÜME (Task 11): the bare address and the widened scope; the old views at `?view=` stay S5 Task 12's and S6's.
         ("/admin/growth", 'data-route="operasyon-buyume"'),
         ("/admin/growth?internal=1", 'data-route="operasyon-buyume"'),
         # HESAPLAR (Task 12): the page, the widened scope with a filter, and the shell on the connection it read with.
         ("/admin/growth?view=accounts", 'data-route="operasyon-hesaplar"'),
         ("/admin/growth?view=accounts&show=hand&internal=1", 'data-route="operasyon-hesaplar"'),
         # GERI BILDIRIM (Task 13): the page, a longer batch of its feed, and a bookmarked window the page ignores.
         ("/admin/back", 'data-route="operasyon-geri-bildirim"'), ("/admin/back?n=40", 'data-route="operasyon-geri-bildirim"'),
         ("/admin/back?days=7", 'data-route="operasyon-geri-bildirim"'),
         # İŞLEM GEÇMİŞİ (Task 15): the page, a chip with a longer batch, the password chip, and a bookmarked window the page ignores.
         ("/admin/actions", 'data-route="operasyon-gecmis"'), ("/admin/actions?kind=credit&n=50", 'data-route="operasyon-gecmis"'),
         ("/admin/actions?by=password", 'data-route="operasyon-gecmis"'), ("/admin/actions?days=7", 'data-route="operasyon-gecmis"'),
         ]


@pytest.mark.parametrize("path, drew", PATHS)
def test_an_operator_page_holds_one_connection_at_a_time(proto, path, drew):
    opener = _OneAtATime(proto.db)
    page = _panel(proto.db, opener, prototype_world(proto.cast)).get(path, follow_redirects=False)
    assert page.status_code == 200 and drew in page.text, (page.status_code, page.text[:300])
    assert opener.opened >= 1 and opener.held == 0, "floor: the page read through the opener, and gave it back"


def test_a_requeue_holds_one_connection_at_a_time(proto):
    """"Yeniden dene" moves the row and writes its audit row on ONE connection (premium panels S4, Task 6)."""
    opener = _OneAtATime(proto.db)
    guid = proto.cast.deliveries["failed"]
    r = _panel(proto.db, opener, prototype_world(proto.cast)).post(
        f"/admin/deliveries/{guid}/requeue", data={"token": panel_mod.admin_form_token(_TOKEN)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("done=requeued"), (r.status_code, r.text[:300])
    assert opener.opened >= 1 and opener.held == 0, "floor: the write went through the opener, and gave it back"


def test_an_approve_holds_one_connection_at_a_time(proto):
    """Onayla reads the row, admits it, releases what waited and writes its audit row on ONE connection (Task 11)."""
    opener = _OneAtATime(proto.db)
    fern = proto.cast.ids["fernway"]
    r = _panel(proto.db, opener, prototype_world(proto.cast)).post(
        f"/admin/i/{fern}/approve", data={"token": panel_mod.admin_form_token(_TOKEN), "amount": "", "back": "installations"},
        follow_redirects=False)
    assert r.status_code == 303 and "done=approved" in r.headers["location"], (r.status_code, r.text[:300])
    assert opener.opened >= 1 and opener.held == 0, "floor: the write went through the opener, and gave it back"


def test_a_waiting_account_s_page_holds_one_connection_at_a_time(proto):
    """Müşteri's head on an account that waits for approval also reads Onayla's dialog — what waits behind the gate — on
    the page's one connection (Task 12)."""
    opener = _OneAtATime(proto.db)
    fern = proto.cast.ids["fernway"]
    page = _panel(proto.db, opener, prototype_world(proto.cast)).get(f"/admin/i/{fern}", follow_redirects=False)
    assert page.status_code == 200 and f'<dialog class="dlg" id="approve-{fern}"' in page.text, page.text[:300]
    assert opener.opened >= 1 and opener.held == 0, "floor: the page read through the opener, and gave it back"


def test_the_opener_refuses_a_nested_open(proto):
    opener = _OneAtATime(proto.db)
    with opener():                                                             # one after another is fine
        pass
    with pytest.raises(AssertionError, match="a second connection"):
        with opener():
            with opener():
                pass
    assert opener.opened == 2 and opener.held == 0


@pytest.mark.parametrize("route, data, done", [
    ("settings", {"lang": "de", "what": "lang"}, "saved-lang"), ("internal", {"internal": "1"}, "saved-internal"),
    ("status", {"status": "pending"}, "set-pending"), ("status", {"status": "blocked", "confirm": "acme"}, "stopped"),
    ("status", {"status": "blocked", "confirm": "nope"}, "stop-unnamed")])
def test_the_settings_writers_hold_one_connection_at_a_time(proto, route, data, done):
    """Ayarlar' writers (Task 18) read the row, write it and record the act on ONE connection, and answer where they were
    pressed: a status that refuses the name or the departed row reads and writes nothing, on the same one."""
    opener = _OneAtATime(proto.db)
    r = _panel(proto.db, opener, prototype_world(proto.cast)).post(
        f"/admin/i/{ACME}/{route}", data={"token": panel_mod.admin_form_token(_TOKEN), "back": "settings", **data},
        follow_redirects=False)
    assert r.status_code == 303 and f"done={done}" in r.headers["location"], (r.status_code, r.text[:300])
    assert opener.opened >= 1 and opener.held == 0, "floor: the write went through the opener, and gave it back"
