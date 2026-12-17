""""Yeniden dene": the operator puts a delivery the queue gave up on back in it (premium panels S4, Task 6; spec §7.2).

ONE COMPARE-AND-SET (`queue.requeue`): a `failed` row whose body is still whole and which names an installation goes back
to `pending` with its tries at zero and its claim cleared — its reason, body and kind kept — and anything else moves
nothing. The route writes ONE `requeue` audit row, and only when the row moved; a second press finds the delivery
already in the queue and says so. A job's id carries `/` and `:`, so the route takes the id whole (`{guid:path}`).

ON THE CAST: `proto-failed` is lumen's mention, given up on after `queue.MAX_ATTEMPTS` handouts by the queue's own
writers (`proto_seed._Seeder.fail_until_given_up`); the other endings are the seed's own rows.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse

import pytest

from diffox.service import admin_audit, delivery_words, language, metrics, panel, queue, reconcile, records, states
from tests.service.operator_html import words
from tests.service.proto_seed import Uncommitted, plant_delivery
from tests.service.shell_rows import page, said
from tests.service.screens import _TOKEN
from tests.service.test_the_queue_page import _rows
from tests.service.test_what_needs_a_hand_is_one_set import _queue_nav_count
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")


def _ago(**span) -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(**span)


def _now(db) -> dt.datetime:
    """The cast's transaction's `now()`: what every statement of the test, and of a request it sends, stamps."""
    return db.execute("SELECT now()").fetchone()[0]


def _stamp(moment: dt.datetime) -> str:
    """How a row's Zaman carries `moment`, to the minute (`fmt.moment`'s `datetime=`)."""
    return f'datetime="{moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")}"'


def _view_ids(db, view: str) -> set:
    rows, _total = metrics.queue_list(db, view, limit=10**6)
    return {r.delivery_id for r in rows}


def _plant_an_old_failure(proto, guid: str) -> None:
    """A delivery the queue gave up on long ago, in the cast's failed row's shape: it arrived four `STRANDED_AFTER`s
    before now and was given up on two before now — so it is still this week's, and long past the stranded grace."""
    now, grace = _now(proto.db), reconcile.STRANDED_AFTER
    plant_delivery(proto.db, proto.cast.deliveries["failed"], guid, received_at=now - 4 * grace,
                   processed_at=now - 2 * grace)


def _post(pages, path: str, **data):
    return pages.doors["admin"].post(path, data={"token": panel.admin_form_token(_TOKEN), **data},
                                     follow_redirects=False)


def _row(db, guid: str) -> tuple:
    """What a requeue moves, and the reason it keeps."""
    return db.execute("SELECT state, attempts, claimed_at, claimed_by, processed_at, last_error "
                      "FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()


def _kept(db, guid: str) -> tuple:
    """What a requeue leaves as it was: the bytes, what the front door decided, when it came, whose it is."""
    return db.execute("SELECT body, kind, event, received_at, installation_id, body_forgotten_at "
                      "FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()


def _requeue_rows(db, guid: str) -> list:
    return [tuple(r) for r in db.execute("SELECT installation_id, before, after FROM actions "
                                         "WHERE action = 'requeue' AND target = %s ORDER BY seq", (guid,))]


def test_a_requeue_moves_a_failed_row_once_and_writes_one_audit_row(proto):              # §7.2 S4
    guid, pages = proto.cast.deliveries["failed"], proto.pages()
    was, kept = _row(proto.db, guid), _kept(proto.db, guid)
    assert was[0] == "failed" and was[1] == queue.MAX_ATTEMPTS and was[4] is not None      # control: the seed gave it up
    r = _post(pages, f"/admin/deliveries/{guid}/requeue", view="attention")
    assert r.status_code == 303 and r.headers["location"] == "/admin/queue?view=attention&done=requeued"
    # `processed_at` IS THE MOMENT IT CAME BACK (the request's transaction's `now()`), so "stranded" counts from there.
    assert _row(proto.db, guid) == ("pending", 0, None, None, _now(proto.db), "503 from the vendor")
    assert _kept(proto.db, guid) == kept
    assert _requeue_rows(proto.db, guid) == [(proto.cast.ids["lumen"], {"state": "failed", "attempts": queue.MAX_ATTEMPTS},
                                              {"state": "pending", "attempts": 0})]
    again = _post(pages, f"/admin/deliveries/{guid}/requeue", view="attention")
    assert again.headers["location"].endswith("done=requeue-queued") and len(_requeue_rows(proto.db, guid)) == 1


def test_the_answer_goes_back_to_the_tab_it_came_from_through_the_proxy(proto):
    guid = proto.cast.deliveries["failed"]
    r = proto.pages().doors["admin"].post(f"/admin/deliveries/{guid}/requeue", follow_redirects=False,
                                          headers={"x-forwarded-prefix": "/ops"},
                                          data={"token": panel.admin_form_token(_TOKEN), "view": "latest"})
    assert r.status_code == 303 and r.headers["location"] == "/ops/admin/queue?view=latest&done=requeued"
    bogus = _post(proto.pages(), f"/admin/deliveries/{guid}/requeue", view="<b>")
    assert bogus.headers["location"] == "/admin/queue?view=attention&done=requeue-queued"     # an unknown tab is the first


def test_a_requeued_row_is_claimable_at_once(proto):
    guid, d = proto.cast.deliveries["failed"], proto.cast.deliveries
    proto.db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = ANY(%s)",
                     ([d["stranded"], d["pending"]],))                       # lumen's two older pending rows claim first
    # and so would the repo diary's start, which an allowed installation queues at its admission (v0.110)
    proto.db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE installation_id = %s AND state = 'pending' "
                     "AND kind = ANY(%s)", (proto.cast.ids["lumen"], list(states.DIARY_KINDS)))
    assert queue.claim_next(proto.db, worker="t", installation=proto.cast.ids["lumen"]) is None   # control: nothing
    _post(proto.pages(), f"/admin/deliveries/{guid}/requeue", view="attention")
    got = queue.claim_next(proto.db, worker="t", installation=proto.cast.ids["lumen"])
    assert got is not None and got.delivery_id == guid and got.attempts == 1


def test_only_a_failed_row_is_requeued(proto):
    pages, d = proto.pages(), proto.cast.deliveries
    assert _post(pages, f"/admin/deliveries/{d['failed']}/requeue").status_code == 303            # control: it moves
    assert _requeue_rows(proto.db, d["failed"])
    for key, answer in (("done", "requeue-refused"), ("duplicate", "requeue-refused"), ("waiting", "requeue-refused"),
                        ("pending", "requeue-queued"), ("stranded", "requeue-queued")):
        before = _row(proto.db, d[key])
        assert _post(pages, f"/admin/deliveries/{d[key]}/requeue").headers["location"].endswith(f"done={answer}"), key
        assert _row(proto.db, d[key]) == before and _requeue_rows(proto.db, d[key]) == [], key
    assert _post(pages, "/admin/deliveries/no-such-guid/requeue").status_code == 404
    assert _requeue_rows(proto.db, "no-such-guid") == []


def test_a_forgotten_body_or_no_installation_is_refused_and_an_id_with_a_slash_is_whole(proto):
    failed = proto.cast.deliveries["failed"]
    plant_delivery(proto.db, failed, "planted-gone", body_forgotten_at=_ago(minutes=1))
    plant_delivery(proto.db, failed, "planted-nobody", installation_id=None)
    for guid in ("planted-gone", "planted-nobody"):
        before = _row(proto.db, guid)
        assert _post(proto.pages(), f"/admin/deliveries/{guid}/requeue").headers["location"].endswith(
            "done=requeue-refused"), guid
        assert _row(proto.db, guid) == before and _requeue_rows(proto.db, guid) == [], guid
    slash = f"follow:{proto.cast.ids['lumen']}:lumen/app:9:abc"
    plant_delivery(proto.db, failed, slash)
    quoted = urllib.parse.quote(slash, safe="")
    assert f"/admin/deliveries/{quoted}/requeue" in page(proto.pages(), "admin", "/admin/queue")
    assert _post(proto.pages(), f"/admin/deliveries/{quoted}/requeue").status_code == 303
    assert _row(proto.db, slash)[:2] == ("pending", 0) and len(_requeue_rows(proto.db, slash)) == 1


def test_a_failed_diary_backfill_has_no_retry_and_a_hand_made_post_moves_nothing(proto):     # v0.110 merge review
    """A repo-diary backfill chunk the queue gave up on is not put back by "Yeniden dene": requeued, it would read a
    backfill no longer live, settle `done` without running and erase the `last_error` that says why it stopped
    (`states.NOT_REQUEUED_KINDS`). Its row draws no button, and a hand-made POST is refused with the row, its kept
    columns and the audit feed as they were. The cast's failed mention beside it is the control: it carries the button
    and still moves."""
    failed, guid = proto.cast.deliveries["failed"], "planted-backfill"
    plant_delivery(proto.db, failed, guid, kind=states.KIND_DIARY_BACKFILL)
    before, kept = _row(proto.db, guid), _kept(proto.db, guid)
    assert before[0] == "failed" and before[5], before                       # fixture: given up on, and says why
    rows = _rows(page(proto.pages(), "admin", "/admin/queue?n=1000"))
    assert "/requeue" not in rows[guid] and "/requeue" in rows[failed], rows[guid]   # control: the mention's button
    answer = _post(proto.pages(), f"/admin/deliveries/{guid}/requeue", view="attention")
    assert answer.status_code == 303 and answer.headers["location"].endswith("done=requeue-refused")
    assert (_row(proto.db, guid), _kept(proto.db, guid), _requeue_rows(proto.db, guid)) == (before, kept, [])
    assert queue.requeue_outcome(proto.db, guid) == "refused"
    assert _post(proto.pages(), f"/admin/deliveries/{failed}/requeue").headers["location"].endswith("done=requeued")
    assert _row(proto.db, failed)[:2] == ("pending", 0)                        # the control moves


def test_the_audit_feed_says_a_requeue_in_words(proto):
    guid = proto.cast.deliveries["failed"]
    _post(proto.pages(), f"/admin/deliveries/{guid}/requeue")
    html = page(proto.pages(), "admin", "/admin/actions?kind=requeue")
    row = next(r for r in html.split('<div class="lrow">')[1:] if guid in r).split("</section>")[0]
    assert f"Teslimat yeniden kuyruğa alındı: {guid} ({queue.MAX_ATTEMPTS} deneme sıfırlandı)." in said(row)
    assert ">requeue<" not in html and "{" not in said(row)


def test_a_requeue_row_that_kept_no_before_says_so():
    row = {"action": "requeue", "before": None, "after": {"state": "pending", "attempts": 0}, "target": "d-1"}
    ctx = admin_audit.Ctx(reviews={}, payments={}, now=dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc))
    with language.speaking("tr"):
        assert words(admin_audit.sentence(row, ctx)) == "Teslimat yeniden kuyruğa alındı: d-1.", "no count is invented"
        captured = {**row, "before": {"state": "failed", "attempts": queue.MAX_ATTEMPTS}}
        assert words(admin_audit.sentence(captured, ctx)) == \
            f"Teslimat yeniden kuyruğa alındı: d-1 ({queue.MAX_ATTEMPTS} deneme sıfırlandı)."      # control


def test_a_requeue_s_outcome_is_said_once(proto):
    pages = proto.pages()
    _post(pages, f"/admin/deliveries/{proto.cast.deliveries['failed']}/requeue")
    ok = page(pages, "admin", "/admin/queue?view=pending&done=requeued")
    assert ok.count('class="toast"') == 1 and "Teslimat yeniden kuyruğa alındı" in said(ok) and 'class="notice' not in ok
    queued = page(pages, "admin", "/admin/queue?done=requeue-queued")
    assert queued.count('class="toast"') == 1 and "Teslimat zaten kuyrukta" in said(queued)
    bad = page(pages, "admin", "/admin/queue?done=requeue-refused")
    assert 'class="toast"' not in bad and len(re.findall(r'class="notice[ "]', bad)) == 1 and 'class="notice bad"' in bad
    assert ("Bu teslimat yeniden denenemez; durumu değişmiş, içeriği artık saklanmıyor ya da bir günlük geçmişi işi: o "
            "yalnız deponun günlük dalı değiştiğinde yeniden çalışır.") in said(bad)


# ---- "stranded" counts from the moment a delivery came back (the coordinator's ruling on concern 1) ------------------

def test_a_requeued_old_delivery_waits_and_is_not_stranded(proto):
    guid = "qs-old"
    _plant_an_old_failure(proto, guid)
    count = metrics.attention_count(proto.db)
    nav = _queue_nav_count(page(proto.pages(), "admin", "/admin/queue"))
    assert guid in _view_ids(proto.db, "attention") and nav == count                    # control: a failure needs a hand
    assert _post(proto.pages(), f"/admin/deliveries/{guid}/requeue").headers["location"].endswith("done=requeued")
    assert guid not in _view_ids(proto.db, "attention") and guid in _view_ids(proto.db, "pending")
    assert metrics.attention_count(proto.db) == count - 1
    html = page(proto.pages(), "admin", f"/admin/queue?view=pending&n={10**6}")
    assert _queue_nav_count(html) == nav - 1
    row = _rows(html)[guid]
    with language.speaking("tr"):
        assert delivery_words.state_text("pending") in said(row) and delivery_words.stalled_text() not in said(row)
    # ITS ZAMAN IS THE MOMENT IT CAME BACK, not the day GitHub sent it: the moment of the state it is in.
    assert _stamp(_now(proto.db)) in row and _stamp(_kept(proto.db, guid)[3]) not in row


def test_a_delivery_requeued_long_ago_and_never_taken_is_stranded_again(proto):
    """No silent failure: the moment it came back is where the grace starts, and the grace still runs out. Planted in the
    shape a requeue leaves (the cast's waiting row, its tries at zero, the moment it came back stamped)."""
    now, grace = _now(proto.db), reconcile.STRANDED_AFTER
    plant_delivery(proto.db, proto.cast.deliveries["pending"], "qs-forsaken", received_at=now - 4 * grace,
                   processed_at=now - 2 * grace, attempts=0, last_error="503 from the vendor")
    assert "qs-forsaken" in _view_ids(proto.db, "attention") and "qs-forsaken" not in _view_ids(proto.db, "pending")
    with language.speaking("tr"):
        assert delivery_words.stalled_text() in said(_rows(page(proto.pages(), "admin", "/admin/queue"))["qs-forsaken"])


def test_a_pending_delivery_never_requeued_is_stranded_by_its_arrival(proto):                      # control
    guid = proto.cast.deliveries["stranded"]
    assert _row(proto.db, guid)[4] is None and _kept(proto.db, guid)[3] < _now(proto.db) - reconcile.STRANDED_AFTER
    assert guid in _view_ids(proto.db, "attention") and guid not in _view_ids(proto.db, "pending")


def test_a_requeued_delivery_that_fails_again_keeps_the_moment_it_came_back(proto):
    """A retry inside its second life waits out its spacing in `pending`: `queue._RELEASE_FAILED` keeps the moment it
    came back, so the wait is not read as a delivery stranded since the day it arrived."""
    guid, d = "qs-again", proto.cast.deliveries
    _plant_an_old_failure(proto, guid)
    proto.db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = ANY(%s)",
                     ([d["stranded"], d["pending"]],))                       # lumen's two older pending rows claim first
    _post(proto.pages(), f"/admin/deliveries/{guid}/requeue")
    came_back = _row(proto.db, guid)[4]
    got = queue.claim_next(proto.db, worker="t", installation=proto.cast.ids["lumen"])
    assert got is not None and got.delivery_id == guid
    assert queue.release(Uncommitted(proto.db), guid, queue.Outcome.failed("GitHub 502")) == queue.STATE_PENDING
    assert _row(proto.db, guid)[4] == came_back and came_back is not None
    assert guid in _view_ids(proto.db, "pending") and guid not in _view_ids(proto.db, "attention")


def test_a_delivery_released_from_the_gate_waits_from_its_release(proto):
    """The other writer that puts a delivery back in the queue: an approval releases what the gate refused
    (`records.release_waiting`), and the moment it was released is where its grace starts — a pull request that waited a
    day for its account's approval is not stranded the moment it is let through."""
    iid, guid = proto.cast.ids["fernway"], proto.cast.deliveries["waiting"]
    now, grace = _now(proto.db), reconcile.STRANDED_AFTER
    proto.db.execute("UPDATE webhook_deliveries SET received_at = %s, processed_at = %s WHERE delivery_id = %s",
                     (now - 4 * grace, now - 4 * grace, guid))           # refused at the gate the moment it arrived
    # THE ACCOUNT STORES ITS KEY, without which an approval keeps what waited (`records.held_back`).
    assert records.keep_provider_key(proto.db, iid, provider=records.OWN_KEY_PROVIDER, sealed="v1.sealed.for-this-test", tail="Q7xa")
    assert _post(proto.pages(), f"/admin/i/{iid}/approve").status_code == 303
    assert _row(proto.db, guid)[0] == "pending" and _row(proto.db, guid)[4] == now
    assert guid in _view_ids(proto.db, "pending") and guid not in _view_ids(proto.db, "attention")


def test_the_oldest_pending_delivery_has_waited_since_it_came_back(proto):
    """The overview's "oldest pending" (`metrics.deliveries`) and its stale-queue priority read the same moment: a delivery
    put back a minute ago is not a queue that has stood still for hours."""
    guid, d = "qs-oldest", proto.cast.deliveries
    _plant_an_old_failure(proto, guid)
    proto.db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = ANY(%s)",
                     ([d["stranded"], d["pending"]],))                       # the cast's own older waiting rows
    _post(proto.pages(), f"/admin/deliveries/{guid}/requeue")
    oldest = metrics.deliveries(proto.db)["oldest_pending_s"]
    assert oldest is not None and oldest < reconcile.STRANDED_AFTER.total_seconds(), oldest
