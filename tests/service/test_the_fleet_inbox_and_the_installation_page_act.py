"""The operator's pages after the ledger round (2026-09-06): the fleet's inbox in two groups
(what needs a hand, then what is merely happening), the accounts table with each balance's
runway, the installation page with its own approve / credit / block hands and a band that
says the one thing deciding whether anything runs, delivery states in words, and one search
box for an account, a pull request or a delivery guid.
"""
from __future__ import annotations

import re
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import delivery_words, metrics, panel
from diffox.service.settings import Settings
from tests.service import operator_door
from tests.service.test_work_on_an_own_key_is_free import _hold_a_key
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")
FORM = operator_door.FORM


def _client(conn):
    operator_door.opened(conn)
    @contextmanager
    def _open():
        yield conn
    app = FastAPI()
    panel.mount_panel(app, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                    **operator_door.SETTINGS), connect=_open)
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _auth():
    return operator_door.auth()


def _install(db, iid, login, status="allowed"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, %s)", (iid, login, status))


def _review(db, rid, iid, repo="acme/api", pr=7, charged=0.30):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " charged_usd, price_version, created_at) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, 0.04, 90, true, %s, "
               " '2026-09c/normal', now() - interval '1 hour')", (rid, iid, repo, pr, "sha-" + rid, charged))


def test_the_inbox_separates_what_needs_a_hand_from_what_is_merely_happening(db):
    _install(db, 6101, "acme")

    def running(page: str) -> int:
        """The day's unfinished reviews, Müşteriler's "Bugün" line says ("{n} running", premium panels S4, Task 10; the
        card's foot since the design of 2026-11-14) — İş kuyruğu counts the queue's own "in progress", another population."""
        return int(re.search(r"(\d+) running · ", page.split('<div class="card-foot">', 1)[1].split("</div>", 1)[0]).group(1))

    def hands(page: str) -> str:
        """"Önce bunlara bak" (premium panels S4, Task 7)."""
        return page.split('id="ops-h-first"', 1)[1].split("</section>", 1)[0]

    # A DELTA, NOT AN ABSOLUTE: the count is every review filed today by any installation, and other files'
    # committed rows are in it under a shuffled order (CLAUDE.md: a whole-table query is scoped to the rows the
    # test wrote).
    first = _client(db).get("/admin", headers=_auth()).text
    before = running(_client(db).get("/admin/installations", headers=_auth()).text)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, created_at) "
               "VALUES ('run-6101', 6101, 'acme/api', 1, 'x', '{\"queued\": true}'::jsonb, false, now())")
    page = _client(db).get("/admin", headers=_auth()).text
    after = running(_client(db).get("/admin/installations", headers=_auth()).text)
    assert after == before + 1, (before, after)
    assert 'still running' not in hands(page), "unfinished reviews are activity, not a hand"
    assert 'running right now' not in page, "activity is described once, without claiming a worker is live"
    # THE PRIORITIES ARE ROWS OF ONE LIST (`admin_overview.priorities_section`), still the first block, the one the
    # older tests read — AND THE CARD IS COMPARED WITH ITSELF, NOT WITH AN EMPTY FLEET. `"Nothing else needs a hand"
    # in hands` stood here, and that is a claim about every account and every delivery in the database: under
    # a shuffled order a delivery another file had committed was waiting behind the gate, the card rightly
    # held that one priority, and the all-clear row was rightly absent. What this test wrote is one unfinished
    # review, so what it asserts is that the review changed nothing in the card — both pages are drawn inside
    # one transaction, where `now()` does not move, so an age in a row cannot differ either.
    assert re.search(r'class="(card list-card|ops-notes)"', hands(page)), \
        "positive control: two equal cards are not two empty ones"
    assert hands(page) == hands(first), "an unfinished review changed what needs a hand"


def test_the_fleet_lists_the_accounts_with_their_reviews_and_their_key(db):
    """Etkinlik's "Hesaplara göre" since premium panels S4, Task 9 — where the accounts view's table went (it moved to
    `?view=accounts` with Derli Toplu, task 17): each installed account's reviews and whether it stores a key — never its
    balance or the days that buys (step 6 of the own-key program, PR 4), nor what it was billed (cleanup 8d)."""
    _install(db, 6102, "acme")
    _install(db, 6103, "broke")
    ledger_before.credit(db, 6102, "20.00")
    _review(db, "a-1", 6102, charged=0.30)
    db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, review_id, at) VALUES (6102, -0.30, 'review', 'a-1', now())")
    ledger_before.credit(db, 6103, "0.10")
    db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, at) VALUES (6103, -0.40, 'review', now())")
    # THE WHOLE TABLE (`?n=` every installed account, read here): it lists the busiest first in batches, and a module that
    # commits installations (`test_webhook.py`'s `_install`) put rows ahead of `broke`, which ran no review (seed 5).
    installed = db.execute("SELECT count(*) FROM installations WHERE uninstalled_at IS NULL").fetchone()[0]
    page = _client(db).get(f"/admin?view=activity&n={installed}", headers=_auth()).text
    box = page.split('id="ops-h-accounts"', 1)[1].split("</table>", 1)[0]
    acme = box.split('href="/admin/i/6102">acme</a>', 1)[1].split("</tr>", 1)[0]
    # THE ROW'S REVIEWS — not what they were billed (cleanup 8d), nor the cost, which is Model maliyetleri's.
    assert '<span class="sh" aria-hidden="true">1</span>' in acme and "$0.30" not in acme
    assert "$0.04" not in acme, "the cost is not this table's"
    assert "$19.70" not in acme and not re.search(r"~[\d,]+ days", acme), "no balance and no days it buys"
    assert '<td class="td-cost num ink">none</td>' in acme, "the key's cell: acme stores none"
    broke = box.split('href="/admin/i/6103">broke</a>', 1)[1].split("</tr>", 1)[0]
    # A SPENT BALANCE IS NOT MARKED: no review waits on it.
    assert "$-0.30" not in broke and "balance spent" not in broke and '<td class="td-cost num ink">none</td>' in broke


def test_the_installation_page_carries_its_own_hands_and_the_band_that_decides(db):
    """Müşteri's head (premium panels S4, Task 12): the hand on the right — Onayla on an account that waits, opening the
    approve dialog that posts back here (Kredi ekle left with step 6 of the own-key program) — then the one notice that
    decides whether anything runs. The stop is Ayarlar' alone, and a paused account is restarted from Müşteriler's row (Ayarlar' Durum row joins it,
    Task 18)."""
    _install(db, 6104, "northwind", "pending")
    c = _client(db)

    def band(page: str) -> str:
        """The title row: the account's name, its facts and its hands."""
        return page.split('<div class="title-row">', 1)[1].split('<nav class="tabs"', 1)[0]

    page = c.get("/admin/i/6104", headers=_auth()).text
    assert 'class="btn btn-primary" href="#approve-6104"' in band(page) and 'href="#credit"' not in band(page), \
        "waiting: Onayla, the one hand"
    dialog = page.split('<dialog class="dlg" id="approve-6104"', 1)[1].split("</dialog>", 1)[0]
    assert 'action="/admin/i/6104/approve"' in dialog and 'name="back" value="installation"' in dialog, \
        "the page's own hands say where to come back to"
    # 🔴 THE STOP LEFT THE TITLE BAND (panel denetimi, 2026-09-18) and is Ayarlar' alone, asking for the account's name.
    # Both halves are asserted — present there, absent from the band and the overview — because moving it OUT is the
    # point and a test that only looked for it somewhere would pass with it back beside the credit.
    # THE STOP IS A DIALOG THE TAB'S LAST ROW OPENS BY ITS ADDRESS (Task 18): the opener and the name field are on Ayarlar
    # alone.
    settings = c.get("/admin/i/6104?tab=settings", headers=_auth()).text
    assert 'href="#stop"' in settings and ">Stop reviews</a>" in settings and 'name="confirm"' in settings
    assert 'href="#stop"' not in page and 'id="stop"' not in page, "the stop is back on the overview it was moved off"
    assert 'href="#stop"' not in band(settings), "the stop is back in the band it was moved out of"
    assert "Waiting for approval." in page and 'class="notice warn"' in page
    r = c.post("/admin/i/6104/approve", data={"token": FORM, "amount": "5", "back": "installation"},
               headers=_auth(), follow_redirects=False)
    # WITH ITS FLASH KEY SINCE PREMIUM PANELS S4, TASK 11 (Writes: a form that names a `back` gets `done=<key>`); the page
    # words it from the `approve` row, never from the address.
    assert r.status_code == 303 and r.headers["location"] == "/admin/i/6104?done=approved", \
        "back to the page acted on, not the fleet"
    page = c.get("/admin/i/6104", headers=_auth()).text
    # ADMITTED: no hand at all (Kredi ekle left with step 6 of the own-key program, PR 4), and the one notice is the key's.
    assert 'href="#credit"' not in band(page) and 'action="/admin/i/6104/credit"' not in page
    assert 'action="/admin/i/6104/credit"' not in c.get("/admin/i/6104?tab=balance", headers=_auth()).text
    assert 'action="/admin/i/6104/approve"' not in page and "#approve-6104" not in page, "admitted: nothing to approve"
    assert "Anthropic key not added." in page and 'class="notice warn"' in page, "enabled with no key: the key's band"
    _hold_a_key(db, 6104)
    page = c.get("/admin/i/6104", headers=_auth()).text
    assert 'class="notice' not in page.split("<main", 1)[1], "a key stored: no band"
    # `confirm` SINCE 2026-09-18: the route refuses a block that does not name the account.
    r = c.post("/admin/i/6104/status",
               data={"token": FORM, "status": "blocked", "back": "installation", "confirm": "northwind"},
               headers=_auth(), follow_redirects=False)
    assert r.headers["location"] == "/admin/i/6104"
    r = c.post("/admin/i/6104/status", data={"token": FORM, "status": "blocked", "confirm": "northwind"},
               headers=_auth(), follow_redirects=False)
    assert r.headers["location"] == "/admin", "the inbox's form, without the field, comes back to the inbox"
    page = c.get("/admin/i/6104", headers=_auth()).text
    assert "Paused." in page and 'class="notice bad"' in page and "key not added" not in page, "one notice: the pause"
    paused = c.get("/admin/installations?status=blocked", headers=_auth()).text
    assert 'action="/admin/i/6104/status"' in paused and 'name="status" value="allowed"' in paused, \
        "the restart is Müşteriler's row's"
    settings = c.get("/admin/i/6104?tab=settings", headers=_auth()).text
    assert 'href="#stop"' not in settings and 'id="stop"' not in settings, "an account already stopped has nothing left to stop"
    assert 'name="internal"' in settings and ">Restart reviews</button>" in settings, \
        "positive control: the section it would stand in is drawn, with the restart in the stop's place"


def test_delivery_states_read_as_words_with_the_raw_value_beside_them(db):
    _install(db, 6105, "acme")
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, action, body, state, installation_id, received_at) VALUES "
               "('ledger-nt-1', 'push', NULL, '{}'::bytea, 'no_trigger', 6105, now() - interval '2 hours'), "
               "('ledger-na-1', 'pull_request', 'opened', '{}'::bytea, 'not_allowed', 6105, now() - interval '1 hour')")
    # THE QUEUE KEEPS THE STORED KEY IN A TOOLTIP, NOT BESIDE THE WORD (premium panels S4, Task 5), and so does the
    # account's Teslimatlar, which draws the queue's own row (Task 17) — each row read on its own UTC day, so a run in the
    # first two hours after midnight reads yesterday's page for it.
    queue = _client(db).get("/admin/queue?view=latest", headers=_auth()).text
    assert '<span class="pill" data-tip="no_trigger">No action</span>' in queue
    assert "<small>no_trigger</small>" not in queue
    for guid, raw, word in (("ledger-na-1", "not_allowed", "Waiting for approval"), ("ledger-nt-1", "no_trigger", "No action")):
        day = db.execute("SELECT (received_at AT TIME ZONE 'UTC')::date FROM webhook_deliveries WHERE delivery_id = %s",
                         (guid,)).fetchone()[0]
        page = _client(db).get(f"/admin/i/6105?tab=deliveries&day={day.isoformat()}", headers=_auth()).text
        assert f'<span class="pill" data-tip="{raw}">{word}</span>' in page and guid in page, guid
        assert f"<small>{raw}</small>" not in page and f">{raw}<" not in page, guid
    assert panel.STATE_WORDS.keys() >= {"received", "pending", "claimed", "done", "failed", "not_allowed", "no_trigger",
                                        "merge_recorded", "bot_loop", "capped", "duplicate"}
    assert panel.STATE_WORDS is delivery_words.STATE_WORDS, "the panel re-exports the leaf's list, it does not keep a copy"


def test_the_operator_searches_an_account_a_pull_request_and_a_delivery(db):
    _install(db, 6106, "searchable-org")
    _install(db, 6107, "other")
    _review(db, "s-a", 6106, repo="searchable-org/api", pr=77)
    _review(db, "s-b", 6107, repo="other/web", pr=77)
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, action, body, state, installation_id, received_at) VALUES "
               "('guid-ledger-9f8e7d', 'pull_request', 'opened', '{}'::bytea, 'done', 6106, now())")
    c = _client(db)
    # KAYIT ARAMA'S THREE GROUPS ARE ONE LIST CARD (premium panels S4, Task 9), each under its own head.
    acc = c.get("/admin/search?q=searchable", headers=_auth()).text
    accounts = acc.split('<div class="lgroup">Accounts', 1)[1].split('<div class="lgroup">Reviews', 1)[0]
    assert '<a class="lrow" href="/admin/i/6106">' in accounts and "searchable-org" in accounts
    assert "/admin/i/6107" not in accounts and ">other<" not in accounts
    by_pr = c.get("/admin/search?q=%2377", headers=_auth()).text
    reviews = by_pr.split('<div class="lgroup">Reviews', 1)[1].split('<div class="lgroup">Deliveries', 1)[0]
    assert "searchable-org/api · #77" in reviews and "other/web · #77" in reviews, "the operator's scope is every installation"
    assert '<a class="lrow" href="/admin/i/6107/r/s-b">' in reviews
    dl = c.get("/admin/search?q=guid-ledger", headers=_auth()).text.split('<div class="lgroup">Deliveries', 1)[1]
    # A DELIVERY OPENS ITS ACCOUNT'S TESLİMATLAR ON ITS OWN DAY (Task 17 reads `day`).
    assert "guid-ledger-9f8e7d" in dl and 'href="/admin/i/6106?tab=deliveries&amp;day=' in dl
    assert c.get("/admin/search?q=x", headers=_auth(), follow_redirects=False).status_code == 302
    refused = c.get("/admin/search?q=searchable", follow_redirects=False)
    assert refused.headers.get("location", "").startswith("/login?") and refused.text == "", "the search is behind the same door"
    assert metrics.search_reviews(db, None, "#77") and len(metrics.search_reviews(db, [6106], "#77")) == 1


def test_a_search_hit_says_what_was_posted_of_what_was_found(db):
    """A finished review's pill is one of two: nothing reached the pull request, or how much of it did. A review that kept
    everything back says the first, and so does one whose only finding the engine published was kept off the pull request
    afterwards: the pill reads what was SHOWN."""
    _install(db, 6109, "pill-org")
    for rid, pr, findings in (("p-held", 81, [(False, "budget"), (False, "scope")]),
                              ("p-one", 82, [(True, None), (False, "budget"), (False, None)]),
                              ("p-declined", 83, [(True, "declined")])):
        _review(db, rid, 6109, repo="pill-org/api", pr=pr)
        for n, (published, held_by) in enumerate(findings):
            db.execute("INSERT INTO findings (review_id, fingerprint, published, held_by) VALUES (%s, %s, %s, %s)",
                       (rid, f"{rid}-{n}", published, held_by))
    page = _client(db).get("/admin/search?q=pill-org", headers=_auth()).text
    pills = {rid: re.search(rf'href="/admin/i/6109/r/{rid}">.*?<span class="pill">([^<]*)</span>', page, re.S).group(1)
             for rid in ("p-held", "p-one", "p-declined")}
    assert pills == {"p-held": "nothing posted", "p-one": "posted 1 of 3", "p-declined": "nothing posted"}


def test_a_two_letter_query_says_the_deliveries_were_not_searched(db):
    """The page opens at two characters and the delivery table at three, so a query in
    between asks accounts and reviews and never asks deliveries at all.

    🔴 IT USED TO SAY "No delivery matches." — a claim about the DATA over a query that
    was never put. The two states have to be separable from the page alone, which is
    this repository's most expensive defect class, and a search box is exactly where a
    reader trusts a blank answer.

    A POSITIVE CONTROL AND A FLOOR: `qq` is two characters and would MATCH the delivery
    seeded here if it were searched (`%qq%` is in the guid), so the "not searched"
    sentence cannot be passing because there was nothing to find. The three-character
    `qqz` proves the same box says the other sentence when the table IS asked.
    """
    _install(db, 6108, "qq-org")
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, action, body, state, "
               "installation_id, received_at) VALUES "
               "('qqa-guid-0001', 'pull_request', 'opened', '{}'::bytea, 'done', 6108, now())")
    c = _client(db)

    # NOT ASKED IS THE PAGE'S ONE NOTICE AND NO GROUP AT ALL (premium panels S4, Task 9): an empty Teslimatlar group
    # would read as "nothing matched".
    two = c.get("/admin/search?q=qq", headers=_auth()).text
    assert "Deliveries were not searched" in two, two[:300]
    assert f"at least {metrics.DELIVERY_SEARCH_MIN} characters" in two
    assert '<div class="lgroup">Deliveries' not in two and "No delivery matches" not in two
    assert "qqa-guid-0001" not in two, "two characters must not reach the table at all"

    # the floor: the SAME box, one character longer, does ask -- and finds the row.
    three = c.get("/admin/search?q=qqa", headers=_auth()).text
    assert "qqa-guid-0001" in three.split('<div class="lgroup">Deliveries', 1)[1]
    assert "not searched" not in three

    # and a long query that genuinely matches nothing still says so
    none = c.get("/admin/search?q=zzzz-nothing", headers=_auth()).text
    assert "No delivery matches" in none.split('<div class="lgroup">Deliveries', 1)[1] and "not searched" not in none

    # AND THE FUNCTION ITSELF SAYS WHICH, not only the page. `[]` for both left every other
    # caller to re-derive the threshold; `None` is this repository's word for "not measured".
    assert metrics.search_deliveries(db, "qq") is None
    assert metrics.search_deliveries(db, "zzzz-nothing") == []
    assert [r[0] for r in metrics.search_deliveries(db, "qqa")] == ["qqa-guid-0001"]
    assert metrics.search_reviews(db, [], "#77") == [], "an empty scope is a customer with nothing, not everything"


def test_the_engine_boxes_render_only_on_the_fleet_page(db):
    """Which agents did not run is drawn ONLY on Etkinlik (design E, task 11; narrowed from the whole overview by Derli
    Toplu, task 17, to its Activity view, which premium panels S4's Task 9 rebuilt as Etkinlik) — task 12 drops it from
    the queue page too (ONE HOME PER SUBJECT): it is a fleet question, neither a per-account nor a per-delivery one.

    "WHICH SEAT DID THE READING" LEFT THE FLEET WITH THIS TASK: it waits for the Models page
    (task 22), and no admin page of the panel draws that card any more — so this
    test's own control for it is now an absence on every one of them rather than a presence on
    the fleet alone.

    CHANGED (task 12): this used to assert the OPPOSITE for the queue — that page drew both
    under its own heading, "Reading seat, by review", which duplicated the fleet's own query.
    `_engine_boxes`, the only thing that built it, is deleted; this test now pins that neither
    page draws the agents box outside the fleet's Activity view, with that view itself as the
    positive control that the underlying box still renders somewhere.

    ASSERTED ON THE RENDERED PAGES, not on a helper: a helper every caller stopped calling
    would still satisfy a test that called the helper.
    """
    _install(db, 6109, "twinned-org")
    _review(db, "tw-a", 6109, repo="twinned-org/api", pr=5)
    c = _client(db)

    fleet = c.get("/admin", headers=_auth()).text
    activity = c.get("/admin?view=activity", headers=_auth()).text
    queue = c.get("/admin/queue", headers=_auth()).text
    ledger = c.get("/admin/installations", headers=_auth()).text

    # the positive control: Etkinlik IS where the agents section lives now
    assert "Agents that failed to run" in activity
    # the ledger's own positive control: it IS the page, and it did render
    assert "twinned-org" in ledger
    for page, name in ((fleet, "overview"), (queue, "queue"), (ledger, "ledger")):
        assert "Reading seat, by review" not in page, name
        assert "Agents that failed to run" not in page, name
    # NOWHERE ON THE FLEET NOW (task 17): every one of its pages is checked, Etkinlik included.
    for page, name in ((fleet, "overview"), (activity, "activity"), (queue, "queue"), (ledger, "ledger")):
        assert "Which seat did the reading" not in page, name


def test_only_the_fleet_page_asks_for_lens_failures_and_nobody_asks_for_the_seat_mix(db, monkeypatch):
    """`lens_failures` is a GROUP BY aggregate, drawn ONLY by the fleet's own pages since task 12
    (it was also drawn by the queue, under its own heading, until that task deleted
    `_engine_boxes`, its only caller — ONE HOME PER SUBJECT). Neither the ledger nor the queue
    draws it, so neither asks; the fleet's load asks for it on both of its pages, Genel bakış and
    Etkinlik (Derli Toplu, task 17: `engine = view == "fleet"` gates it, not the fleet's own
    second-level `view=`).

    `models_mix` LEFT WITH THIS TASK ("Which seat did the reading" waits for the Models page,
    task 22, which will read it itself when it lands): nobody here asks for it any more, so
    breaking it must take nothing out — not even the fleet, which is the change from before.

    THE ASSERTION IS THAT THE CALL DOES NOT HAPPEN, so it is made by BREAKING the call:
    a page that still asked would raise, and a page that does not ask renders. Counting
    queries would prove less — the number could stay the same while the aggregate moved.

    The positive control is the fleet itself, one line down: the same broken function
    must still take the fleet page out, which is what says the break is real and the
    other two pages' silence is not an artefact of the patch not being installed.

    IT IS A STATUS CODE AND NOT A RAISE. `_client` builds the TestClient with
    `raise_server_exceptions=False`, so a handler that blows up comes back as a 500
    rather than reaching the test — asserting `pytest.raises` here passed on the ledger
    and then failed on its own control, which is the control doing its job.
    """
    _install(db, 6110, "narrowed-org")
    _review(db, "nw-a", 6110, repo="narrowed-org/api", pr=9)
    c = _client(db)

    def boom(*a, **k):
        raise AssertionError("asked for an aggregate this view does not draw")

    # THE SEAT MIX IS ASKED BY NOBODY NOW (task 17) — broken for the rest of this test, every
    # path below, the fleet included, must still render.
    monkeypatch.setattr(metrics, "models_mix", boom)

    for path in ("/admin/installations", "/admin/queue"):
        assert c.get(path, headers=_auth()).status_code == 200, path
    assert c.get("/admin/installations", headers=_auth()).text.find("narrowed-org") != -1

    # `?view=accounts` IS A 303 TO ETKİNLİK (premium panels S4, Task 9): two pages are left to the fleet.
    for path in ("/admin", "/admin?view=activity"):
        assert c.get(path, headers=_auth()).status_code == 200, \
            (path, "the seat mix moved off the fleet entirely, for the Models page")

    # `lens_failures` IS STILL THE FLEET'S OWN, loaded for both of its pages alike — the
    # positive control that breaking an aggregate the fleet DOES ask for still takes it out.
    monkeypatch.setattr(metrics, "lens_failures", boom)
    for path in ("/admin", "/admin?view=activity"):
        assert c.get(path, headers=_auth()).status_code == 500, \
            (path, "the fleet's own load asks for lens_failures regardless of which view is drawn")
    for path in ("/admin/installations", "/admin/queue"):
        assert c.get(path, headers=_auth()).status_code == 200, path
