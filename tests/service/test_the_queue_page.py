"""İş kuyruğu, the operator's queue (premium panels S4, Task 5; spec §4.5 `operasyon-kuyruk`, §5.2, §6.2, §7.2).

WHAT IS HELD HERE IS WHAT THE PAGE LETS AN OPERATOR DO, AND WHAT IT READS. Only a failed row whose body is kept and which
names an installation carries "Yeniden dene", and the retry posts the delivery's id whole with the view it came from; a
stranded row carries none. A delivery the page cannot read (bytes that are not UTF-8, a body over
`records.PARSEABLE_BODY_BYTES`, an error of 500 characters with markup in it) still draws, escaped. A read that fails is a
500, never a page saying nothing needs a hand. Every link and form carries the proxy's prefix.

A TAB'S NUMBER IS ITS LIST'S LENGTH: `metrics.queue_list` answers its rows and the view's whole count from ONE statement. A
delivery done on its first try is counted from the claims that counted, and one an operator put back is not a first try.
"""
from __future__ import annotations

import datetime as dt
import re

import psycopg
import pytest

from diffox.service import admin_queue, delivery_words, fmt, language, metrics, panel, queue, records, webhook
from tests.service import proto_seed
from tests.service.operator_html import metrics_of
from tests.service.proto_seed import Uncommitted, plant_delivery
from tests.service.shell_rows import get, page, said
from tests.service.screens import _TOKEN
from tests.service.test_webhook import _pr
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


def fmt_tr(f, *args, **kw) -> str:
    with language.speaking("tr"):
        return f(*args, **kw)


def _ago(**span) -> dt.datetime:
    """A moment `span` before now, on the wall clock."""
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(**span)


def _section(html: str) -> str:
    """The page's own element, the frame left out: what the rebuilt page draws."""
    return html.split('<section class="page"', 1)[1].split("</section>", 1)[0]


def _rows(html: str) -> dict:
    """The rows of the table by the delivery id each carries on its second line."""
    return {m.group(1): m.group(0)
            for m in re.finditer(r'<tr id="d-\d+">.*?<span class="cell-sub">([^<]+)</span>.*?</tr>', html, re.S)}


def test_only_a_failed_row_carries_yeniden_dene(proto):
    html = proto.seen("admin", "/admin/queue")
    failed, stranded = proto.cast.deliveries["failed"], proto.cast.deliveries["stranded"]
    rows = _rows(html)
    assert f'/admin/deliveries/{failed}/requeue"' in rows[failed] and 'name="token"' in rows[failed]
    assert fmt_tr(delivery_words.reason, "503 from the vendor") in said(rows[failed])      # the reason under the row
    assert "/requeue" not in rows[stranded] and "takılı" in said(rows[stranded])
    latest = proto.seen("admin", f"/admin/queue?view=latest&n={10**6}")    # the whole log: the seed's rows share one moment
    shown = metrics.queue_list(proto.db, "latest", limit=10**6)[0]
    offered = [r for r in shown if r.state == "failed" and not r.forgotten and r.installation_id is not None]
    assert latest.count('/requeue"') == len(offered) >= 1                 # `requeue_form`'s own condition


def test_a_failed_row_whose_body_is_gone_or_which_names_no_installation_cannot_be_retried(proto):
    failed = proto.cast.deliveries["failed"]
    plant_delivery(proto.db, failed, "rq-forgotten", body_forgotten_at=dt.datetime.now(dt.timezone.utc))
    plant_delivery(proto.db, failed, "rq-nobody", installation_id=None)
    rows = _rows(page(proto.pages(), "admin", "/admin/queue"))
    assert f"/admin/deliveries/{failed}/requeue" in rows[failed]                            # control: the real one has it
    assert "/requeue" not in rows["rq-forgotten"] and "/requeue" not in rows["rq-nobody"]


def test_a_retry_posts_the_id_whole_and_names_the_view_it_came_from(proto):
    failed = proto.cast.deliveries["failed"]
    plant_delivery(proto.db, failed, "follow:1:lumen/web:9:abc")
    rows = _rows(page(proto.pages(), "admin", "/admin/queue"))
    assert "/admin/deliveries/follow%3A1%3Alumen%2Fweb%3A9%3Aabc/requeue" in rows["follow:1:lumen/web:9:abc"]
    form = re.search(r"<form[^>]*>(.*?)</form>", rows[failed], re.S)
    assert form and 'name="view" value="attention"' in form.group(1) and 'method="post"' in rows[failed]


def test_a_delivery_the_page_cannot_parse_still_draws(proto):                                 # Review Focus 3
    plant_delivery(proto.db, proto.cast.deliveries["done"], "rf-forged", state="forged", body=b"\xff\xfe not json",
                   installation_id=None)
    plant_delivery(proto.db, proto.cast.deliveries["failed"], "rf-long", last_error="<script>x</script>" + "y" * 500)
    plant_delivery(proto.db, proto.cast.deliveries["done"], "rf-huge", body=b'{"a":"' + b"x" * records.PARSEABLE_BODY_BYTES + b'"}')
    html = page(proto.pages(), "admin", "/admin/queue?view=latest&n=1000")
    assert "rf-huge" in html and "rf-forged" in html and "None #None" not in html and "<script>x" not in html and "&lt;script&gt;" in html
    cut = re.search(r"&lt;script&gt;x&lt;/script&gt;y+", html).group(0)
    assert len(said(cut)) == delivery_words.REASON_CHARS                                          # cut at the reason's length


class _Statements:
    """A connection that remembers what it was asked and passes it on."""

    def __init__(self, conn) -> None:
        self._conn, self.sql = conn, []

    def execute(self, query, *args, **kw):
        self.sql.append(str(query))
        return self._conn.execute(query, *args, **kw)

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.mark.parametrize("view", metrics.QUEUE_VIEWS)
def test_a_list_and_its_count_are_one_statement(proto, view):
    whole = len(metrics.queue_list(proto.db, view, limit=10**6)[0])
    assert whole >= 1                                                                      # floor: there is something to cut
    reading = _Statements(proto.db)
    rows, total = metrics.queue_list(reading, view, limit=1)
    assert len(rows) == 1 and total == whole and len(reading.sql) == 1, reading.sql      # the count is of the view, not of the cut
    nothing = _Statements(proto.db)
    assert metrics.queue_list(nothing, view, limit=0) == ([], whole) and len(nothing.sql) == 1   # a count alone is a count


@pytest.mark.parametrize("asked, total, expected", [
    ("", 100, admin_queue.BATCH), ("abc", 100, admin_queue.BATCH), ("0", 100, admin_queue.BATCH),
    ("-5", 100, admin_queue.BATCH), ("+5", 100, admin_queue.BATCH), ("١٢", 100, admin_queue.BATCH),
    ("1.5", 100, admin_queue.BATCH), ("7", 100, 7), ("25", 100, 25), ("500", 30, 30),
    ("9" * 5000, 30, admin_queue.BATCH), (str(10**6), 10**7, 10**6), ("", 3, 3), ("12", 0, 0)])
def test_the_shown_count_is_ascii_digits_a_batch_by_default_and_never_past_the_whole(asked, total, expected):
    assert admin_queue.shown_of(asked, total) == expected


def test_a_read_that_fails_is_not_nothing_needs_a_hand(proto, monkeypatch):
    """The page's first read fails (a statement ceiling, here): the answer is a 500 and no page — in particular not the page
    with its counts at nothing and its first tab saying "El atılacak teslimat yok.", which is what a page that absorbed the
    failure would draw over a queue that has a failed delivery in it."""
    def cancelled(conn):
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    assert metrics.attention_count(proto.db) >= 1                                    # control: there is a hand to lend
    read = get(proto.pages(), "admin", "/admin/queue")
    assert read.status_code == 200 and proto.cast.deliveries["failed"] in read.text and "El atılacak teslimat yok." not in read.text
    monkeypatch.setattr(metrics, "queue_counts", cancelled)
    failed = get(proto.pages(), "admin", "/admin/queue")
    assert failed.status_code == 500, "the page does not draw over a read that failed"
    assert "El atılacak teslimat yok." not in failed.text and 'data-route="operasyon-kuyruk"' not in failed.text


def test_the_deliveries_a_worker_could_hold_are_pending_and_claimed_oldest_first(proto):
    d = proto.cast.deliveries
    plant_delivery(proto.db, d["pending"], "qw-new", received_at=_ago(minutes=1))
    plant_delivery(proto.db, d["pending"], "qw-claimed", state="claimed", claimed_by="w", claimed_at=_ago(minutes=2),
                   received_at=_ago(minutes=3))
    plant_delivery(proto.db, d["done"], "qw-done", received_at=_ago(minutes=4))
    plant_delivery(proto.db, d["pending"], "qw-old", received_at=_ago(minutes=5))
    ids = metrics.work_ids(proto.db, limit=10**6)
    assert [i for i in ids if i.startswith("qw-")] == ["qw-old", "qw-claimed", "qw-new"]       # `done` is nobody's to hold
    assert metrics.work_ids(proto.db, limit=2) == ids[:2] and metrics.work_ids(proto.db, limit=0) == []


def test_every_link_and_form_of_the_page_carries_the_proxys_prefix(proto):
    """Behind a proxy that strips a prefix (`panel._base`), an absolute `href` leaves the handler. Every path the page draws —
    the tabs, the retry's form, the more link, the foot's link, the empty row's link — starts with what the proxy removed."""
    d = proto.cast.deliveries
    for i in range(admin_queue.BATCH + 1):
        plant_delivery(proto.db, d["done"], f"px-{i:02d}")
    client = proto.pages().doors["admin"]
    seen = {}
    for view in admin_queue.VIEWS:
        html = client.get(f"/admin/queue?view={view}", headers={"x-forwarded-prefix": "/p"}).text
        targets = [said(t) for t in re.findall(r'(?:href|action)="([^"#][^"]*)"', _section(html))]
        seen[view] = targets
        assert targets and all(t.startswith("/p/") for t in targets), (view, [t for t in targets if not t.startswith("/p/")])
    assert any("/requeue" in t for t in seen["attention"])                            # the retry's form
    assert any("status=pending" in t for t in seen["pending"])                       # the foot's link
    assert any("&n=" in t for t in seen["latest"])                                   # the more link
    proto.db.execute("DELETE FROM webhook_deliveries WHERE state = ANY(%s)", (["pending", "failed", "received"],))
    empty = client.get("/admin/queue?view=attention", headers={"x-forwarded-prefix": "/p"}).text
    assert 'href="/p/admin/queue?view=latest"' in _section(empty)                    # the empty row's way on


# --- done on the first try ------------------------------------------------------------------------------------------


def _finish(proto, guid: str, number: int, *first: "queue.Outcome") -> None:
    """A pull request delivered through the front door for one of the cast's accounts, taken by a worker and finished —
    after each of `first`, an outcome that put it back in the queue: the queue's own writers end to end. A row put back
    waits out its spacing or its `not_before`; the wait is skipped by moving those two stamps, the seed's own way."""
    seeder = proto_seed._Seeder(proto.db)
    orbit = proto.cast.ids["orbit"]
    decision = seeder.deliver(guid, "pull_request", _pr(orbit, repo="orbit/web", number=number, sha=f"{number:04d}" + "c" * 12))
    assert decision.state == webhook.STATE_PENDING, decision
    for outcome in first:
        seeder.claim("orbit", guid)
        assert queue.release(Uncommitted(proto.db), guid, outcome) == queue.STATE_PENDING
        proto.db.execute("UPDATE webhook_deliveries SET claimed_at = now() - interval '1 day', not_before = NULL "
                         "WHERE delivery_id = %s", (guid,))
    seeder.claim("orbit", guid)
    assert queue.release(Uncommitted(proto.db), guid, queue.Outcome.done()) == queue.STATE_DONE


def test_done_on_the_first_try_counts_the_claims_that_counted(proto):
    before = metrics.queue_counts(proto.db)
    _finish(proto, "t8-first-try", 9101)
    _finish(proto, "t8-put-back-then-done", 9102, queue.Outcome.later(1, "rate limited"))       # the wait gives the try back
    _finish(proto, "t8-failed-then-done", 9103, queue.Outcome.failed("503 from the vendor"))    # done, on its second try
    seeder = proto_seed._Seeder(proto.db)
    again = seeder.deliver("t8-the-same-again", "pull_request",
                           _pr(proto.cast.ids["orbit"], repo="orbit/web", number=9101, sha="9101" + "c" * 12))
    assert again.state == webhook.STATE_DUPLICATE, "fixture: a delivery that rests without a worker ever taking it"
    tries = dict(proto.db.execute("SELECT delivery_id, attempts FROM webhook_deliveries WHERE delivery_id LIKE 't8-%'").fetchall())
    assert tries == {"t8-first-try": 1, "t8-put-back-then-done": 1, "t8-failed-then-done": 2, "t8-the-same-again": 0}, tries
    after = metrics.queue_counts(proto.db)
    assert after["settled"][queue.STATE_DONE] - before["settled"].get(queue.STATE_DONE, 0) == 3
    assert after["first_try"] - before["first_try"] == 2, "not the one that needed a second try, and never a duplicate"
    html = page(proto.pages(), "admin", "/admin/queue")
    with language.speaking("tr"):
        assert metrics_of(html)["Son 24 saat"][1] == f"ilk denemede tamamlanan {fmt.number(after['first_try'])}"


def test_a_delivery_an_operator_put_back_is_no_first_try(proto):
    """`queue._REQUEUE` SETS `attempts` TO 0 (so the engine may run again), which wipes the failed tries from the row:
    a delivery the queue gave up on, put back by the route an operator presses, and finished on its
    next handout would read `attempts == 1` — a first try. The route's `requeue` audit row is what still says it was not.
    Through the product's own writers end to end: delivered, failed until the queue gave up, put back by the route,
    claimed and finished; and beside it, as the control, one finished on its first handout."""
    guid, other = "t8-put-back-by-hand", "t8-first-try-control"
    seeder = proto_seed._Seeder(proto.db)
    orbit = proto.cast.ids["orbit"]
    assert seeder.deliver(guid, "pull_request",
                          _pr(orbit, repo="orbit/web", number=9201, sha="9201" + "c" * 12)).state == webhook.STATE_PENDING
    state = queue.STATE_PENDING
    while state == queue.STATE_PENDING:
        seeder.claim("orbit", guid)
        state = queue.release(Uncommitted(proto.db), guid, queue.Outcome.failed("503 from the vendor"))
        proto.db.execute("UPDATE webhook_deliveries SET claimed_at = now() - interval '1 day', not_before = NULL "
                         "WHERE delivery_id = %s", (guid,))
    assert state == queue.STATE_FAILED, "fixture: the queue gave up on it"
    r = proto.pages().doors["admin"].post(f"/admin/deliveries/{guid}/requeue", follow_redirects=False,
                                          data={"token": panel.admin_form_token(_TOKEN), "view": "attention"})
    assert r.status_code == 303 and r.headers["location"].endswith("done=requeued"), "put back by the route"
    before = metrics.queue_counts(proto.db)
    seeder.claim("orbit", guid)
    assert queue.release(Uncommitted(proto.db), guid, queue.Outcome.done()) == queue.STATE_DONE
    assert proto.db.execute("SELECT attempts FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()[0] == 1, \
        "fixture: the row alone reads as a first try"
    after = metrics.queue_counts(proto.db)
    assert after["settled"][queue.STATE_DONE] - before["settled"].get(queue.STATE_DONE, 0) == 1, "it came to rest done"
    assert after["first_try"] == before["first_try"], "and is not counted as finished on the first try"
    _finish(proto, other, 9202)
    assert metrics.queue_counts(proto.db)["first_try"] - after["first_try"] == 1, "control: a first handout still counts"


