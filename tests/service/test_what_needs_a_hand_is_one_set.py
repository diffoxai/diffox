"""What needs a hand is one set (premium panels S4, Task 4; spec §4.1, §5.2, §7.2).

İş kuyruğu's count in the sidebar, the queue's first tab (El atılacak) and the overview's priority rows read ONE
predicate: a delivery stranded past `reconcile.STRANDED_AFTER`, or one the queue gave up on within
`metrics.ATTENTION_DAYS` of the moment it gave up. The count it replaces, `failed_week`, left the stranded ones out.

THE PREDICATE IS READ AT CALL TIME, so a test can make it fail in Postgres for real (`BROKEN`), and the two pages a
failed read reaches keep drawing: the sidebar draws no count, and the overview's scan no longer aborts the request's
transaction (defect 4).

The shell draws a flash only when it is a toast: a refusal or a field's sentence is the page body's (defect 6).
"""
from __future__ import annotations

import datetime as dt
import re

import pytest

from diffox.service import language, metrics, reconcile
from diffox.service.language import tx
from tests.service.proto_seed import plant_delivery
from tests.service.shell_rows import UNREAD, get, nav_rows, page, said
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

#: The predicate with its placeholders kept and a column that does not exist: Postgres refuses it and aborts the transaction,
#: which is the failure the savepoints exist for (a predicate without its placeholders would fail in the client instead).
BROKEN = "d.state = ANY(%(unfinished)s) AND d.no_such_column < now() - %(grace)s"


def _ago(**span) -> dt.datetime:
    """A moment `span` before now, on the wall clock. The cast's transaction reads `now()` from its start, a little
    earlier; no row planted here sits near enough a boundary these tests draw for that difference to move it."""
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(**span)


def _queue_nav_count(html):
    return next(count for _g, _label, _icon, count, href in nav_rows(html) if href.endswith("/admin/queue"))


def test_the_queue_counts_what_its_first_tab_lists_and_counts_a_stranded_row(proto):   # §7.2 S4
    html = proto.seen("admin", "/admin/queue")
    n = _queue_nav_count(html)
    rows, total = metrics.queue_list(proto.db, "attention", limit=10**6)
    assert n == total == metrics.attention_count(proto.db) and n >= 2                          # floor: failed + stranded
    ids = {r.delivery_id for r in rows}
    assert {proto.cast.deliveries["failed"], proto.cast.deliveries["stranded"]} <= ids
    assert n - metrics.deliveries(proto.db)["failed_week"] >= 1                                 # what failed_week leaves out
    pend = {r.delivery_id for r in metrics.queue_list(proto.db, "pending", limit=10**6)[0]}
    assert proto.cast.deliveries["stranded"] not in pend and proto.cast.deliveries["pending"] in pend   # one row, one tab


def test_the_week_is_counted_from_the_moment_it_gave_up(proto):
    failed = proto.cast.deliveries["failed"]
    plant_delivery(proto.db, failed, "planted-old", received_at=_ago(days=10), processed_at=_ago(days=8))
    plant_delivery(proto.db, failed, "planted-late", received_at=_ago(days=10), processed_at=_ago(days=1))
    plant_delivery(proto.db, proto.cast.deliveries["pending"], "planted-young", received_at=_ago(minutes=1))
    att = {r.delivery_id for r in metrics.queue_list(proto.db, "attention", limit=10**6)[0] if r.delivery_id.startswith("planted-")}
    pend = {r.delivery_id for r in metrics.queue_list(proto.db, "pending", limit=10**6)[0] if r.delivery_id.startswith("planted-")}
    assert att == {"planted-late"} and pend == {"planted-young"}                       # control: received 10 days ago, gave up yesterday


def test_the_24_hour_total_is_the_settled_list_s_length(proto):
    settled = metrics.queue_counts(proto.db)["settled"]
    assert sum(settled.values()) == metrics.queue_list(proto.db, "latest", limit=10**6)[1] >= 3   # done, duplicate, failed


def _queue_nav_row(html):
    """İş kuyruğu's whole row of the sidebar, as the page draws it."""
    return next(m for m in re.findall(r'<a class="row[^"]*"[^>]*>.*?</a>', html.split('<nav class="nav"', 1)[1], re.S)
                if 'href="/admin/queue"' in m)


def test_a_count_that_could_not_be_read_is_no_count_and_the_page_still_draws(proto, monkeypatch, capsys):
    monkeypatch.setattr(reconcile, "STRANDED_PREDICATE", BROKEN)          # the count's SQL really fails
    r = get(proto.pages(), "admin", "/admin/models")
    assert r.status_code == 200 and _queue_nav_count(r.text) == UNREAD
    assert "the queue's count could not be read" in capsys.readouterr().err
    monkeypatch.undo()
    assert _queue_nav_count(page(proto.pages(), "admin", "/admin/models")) > 0                     # control


def test_a_failed_count_is_a_dash_and_an_empty_queue_is_no_badge(proto, monkeypatch, capsys):
    """THE SIDEBAR'S TWO NOTHINGS (final review M1): a count nobody could read drew the same row as a queue with nothing in
    it, on every page but the overview, whose priority row says why. The failed count is a "—" with its sentence for a screen
    reader and in the rail's tooltip; zero stays no badge at all."""
    monkeypatch.setattr(reconcile, "STRANDED_PREDICATE", BROKEN)
    failed = _queue_nav_row(get(proto.pages(), "admin", "/admin/installations").text)
    capsys.readouterr()
    monkeypatch.undo()
    monkeypatch.setattr(metrics, "attention_count", lambda conn: 0)
    empty = _queue_nav_row(page(proto.pages(), "admin", "/admin/installations"))
    assert re.search(r'<span class="count attention" aria-hidden="true">—</span>', failed), failed
    with language.speaking("tr"):
        sentence = tx("The queue's count could not be read")
    assert f'<span class="sr">, {sentence}</span>' in said(failed) and f"· {sentence}" in said(failed), said(failed)
    assert 'class="count' not in empty and 'class="sr"' not in empty and "—" not in empty, empty


def test_a_scan_that_fails_leaves_the_request_able_to_read(proto, monkeypatch, capsys):   # defect 4
    monkeypatch.setattr(reconcile, "STRANDED_PREDICATE", BROKEN)          # `_STRANDED_WHERE` at the base
    r = get(proto.pages(), "admin", "/admin")
    # THE SCAN RAN AND FAILED, AND THE PAGE SAYS SO: its row (premium panels S4, Task 7) — a 200 alone would also be the
    # page of a scan that never ran.
    assert r.status_code == 200 and "Takılı teslimatlar sayılamadı" in r.text, r.text[:300]
    assert "the queue's count could not be read" in capsys.readouterr().err


def test_the_shell_draws_a_toast_and_never_a_bad_or_field_key(proto):                       # defect 6
    pages = proto.pages()
    assert 'class="toast"' not in page(pages, "admin", "/admin/models?done=publish-refused")
    assert 'class="toast"' not in page(pages, "admin", "/admin/models?done=limits-invalid")
    assert 'class="toast"' not in page(pages, "admin", "/admin/models?done=switched")
    # CONTROL: a toast key IS drawn, so the three absences above are the shell's choice and not a search that cannot
    # match. `requeued` is the operator's own toast key ("Yeniden dene"), and it names nothing the page hands in.
    assert 'class="toast"' in page(pages, "admin", "/admin/models?done=requeued")


def _queue_rows(html: str) -> dict:
    """İş kuyruğu's table rows by the delivery id each carries on its second line."""
    return {m.group(1): m.group(0)
            for m in re.finditer(r'<tr id="d-\d+">.*?<span class="cell-sub">([^<]+)</span>.*?</tr>', html, re.S)}


def test_a_row_waiting_out_its_not_before_needs_no_hand_and_is_not_stalled(proto):            # v0.110 merge
    """A repo-diary job waiting out its own `not_before` (a rate limit, a fold) is work with a time on it: it is in
    no count of what needs a hand — the sidebar's, El atılacak's, the stranded figure, the scan's — and İş kuyruğu
    draws it in Bekleyen, as waiting its time ("en erken …") and never as "takılı". A worker could not hold it, so
    the in-progress probe (`metrics.work_ids`) does not ask about it.

    THE SAME ROW WHOSE WAIT ENDED PAST THE GRACE IS THE CONTROL: stalled, in every count and drawn "takılı", so the
    absences are the wait being honoured and not a reader that cannot see the row. The row whose wait ended a minute
    ago, three hours after it arrived, is stalled by neither (`reconcile.DUE_SINCE`): no worker could have taken it
    until then."""
    db = proto.db
    pending = proto.cast.deliveries["pending"]
    base_counts, base_scan = metrics.queue_counts(db), reconcile.scan_stranded(db).stranded
    base_nav = _queue_nav_count(page(proto.pages(), "admin", "/admin/queue"))
    for guid, ends in (("nb-waits", dt.timedelta(minutes=-10)), ("nb-just-due", dt.timedelta(minutes=1)),
                       ("nb-due", reconcile.STRANDED_AFTER + dt.timedelta(minutes=10))):
        plant_delivery(db, pending, guid, kind="diary_backfill", received_at=_ago(hours=3), processed_at=None,
                       not_before=_ago() - ends)

    def mine(view):
        listed = metrics.queue_list(db, view, limit=10**6)[0]
        return {r.delivery_id: r for r in listed if r.delivery_id.startswith("nb-")}

    attention, waiting = mine("attention"), mine("pending")
    assert set(attention) == {"nb-due"} and attention["nb-due"].stalled                          # the control
    assert set(waiting) == {"nb-waits", "nb-just-due"}
    assert [(g, waiting[g].stalled, waiting[g].waiting) for g in sorted(waiting)] == [
        ("nb-just-due", False, False), ("nb-waits", False, True)]
    # EACH IS DRAWN AT THE MOMENT A WORKER COULD FIRST TAKE IT, never at its arrival three hours ago: the waiting
    # row at the end of its wait, still to come, and the stalled one at the end of a wait forty minutes gone.
    assert waiting["nb-waits"].at > _ago() and _ago(minutes=45) < attention["nb-due"].at < _ago(minutes=35)
    counts = metrics.queue_counts(db)
    assert (counts["attention"] - base_counts["attention"], counts["stranded"] - base_counts["stranded"],
            counts["pending"] - base_counts["pending"]) == (1, 1, 2)
    assert reconcile.scan_stranded(db).stranded - base_scan == 1

    pages = proto.pages()
    assert _queue_nav_count(page(pages, "admin", "/admin/queue")) - base_nav == 1
    held = _queue_rows(said(page(pages, "admin", "/admin/queue?view=pending&n=1000")))
    assert "en erken" in held["nb-waits"] and "takılı" not in held["nb-waits"], held["nb-waits"]
    assert "en erken" not in held["nb-just-due"] and "takılı" not in held["nb-just-due"]
    assert "takılı" in _queue_rows(said(page(pages, "admin", "/admin/queue?n=1000")))["nb-due"]  # the control

    probe = metrics.work_ids(db, limit=10**6)
    assert "nb-waits" not in probe and {"nb-just-due", "nb-due"} <= set(probe)                   # control: read
    # IN THE CLAIM'S ORDER: the cast's waiting mention, six minutes old, before diary jobs three hours old.
    assert probe.index(pending) < probe.index("nb-just-due")
