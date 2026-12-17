"""The aggregates behind the dashboards, against a real database: what a window counts,
what a missing measurement reads as, and that a series draws its empty days."""
from __future__ import annotations

import datetime as dt

import pytest

from diffox import pricing
from diffox.service import metrics, records
from tests.service import ledger_before  # noqa: E402


pytestmark = pytest.mark.usefixtures("_database_gate")


def _install(db, iid=42, login="acme", status="allowed", balance=None):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, %s)", (iid, login, status))
    if balance is not None:
        ledger_before.credit(db, iid, str(balance))


def _queued(db, rid, *, iid=42, repo="acme/api"):
    """A `reviews` row as the front door leaves it — queued, unsettled — so
    `records.settle_price` can settle it the way a real review does, rather than a test
    writing its columns by hand and proving nothing about the settlement."""
    import json
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, 1, %s, %s::jsonb)",
        (rid, iid, repo, "sha" + rid, json.dumps({"queued": True})))
    return rid


def _review(db, rid, *, iid=42, repo="acme/api", days_ago=0, dollars=0.5, seconds=100.0,
            completed=True, partial=False, up=0, down=0, settled=None, finder=None,
            failures=None, findings=()):
    funnel = {"settled": settled} if settled else {}
    usage = {}
    if finder:
        usage["models"] = {"finder": finder}
    if failures:
        usage["lens_failures"] = failures
    import json
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, usage, "
        "  partial, lens_failures, dollars, seconds, completed, created_at, reaction_up, reaction_down) "
        "VALUES (%s, %s, %s, 1, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, "
        "        now() - make_interval(days => %s), %s, %s)",
        (rid, iid, repo, "sha" + rid, json.dumps(funnel), json.dumps(usage), partial,
         len(failures or []), dollars, seconds, completed, days_ago, up, down))
    for category, severity, lens, published in findings:
        db.execute("INSERT INTO findings (review_id, fingerprint, category, severity, lens, published) "
                   "VALUES (%s, %s, %s, %s, %s, %s)", (rid, "fp" + rid + category, category, severity, lens, published))


def test_totals_count_the_window_and_leave_unmeasured_things_None(db):
    _install(db)
    _review(db, "a", dollars=0.4, seconds=60, up=2, down=1,
            findings=[("security", "blocking", "Security", True), ("style", "minor", "Style", False)])
    _review(db, "b", dollars=0.6, seconds=120, partial=True, repo="acme/web")
    _review(db, "old", days_ago=40, dollars=9.0)
    _review(db, "paused", settled="paused", dollars=None, seconds=None)
    t = metrics.totals(db, installation_id=42, days=30)
    assert t["reviews"] == 3 and t["repos"] == 2
    assert t["dollars"] == pytest.approx(1.0) and t["avg_dollars"] == pytest.approx(0.5)
    assert (t["found"], t["published"]) == (2, 1)
    assert (t["up"], t["down"]) == (2, 1) and t["partial"] == 1
    assert t["median_s"] == pytest.approx(90.0) and t["p90_s"] == pytest.approx(114.0)
    assert t["settled"] == {"paused": 1}
    empty = metrics.totals(db, installation_id=43, days=30)
    assert empty["reviews"] == 0 and empty["median_s"] is None and empty["avg_dollars"] is None


def test_daily_draws_every_day_of_the_window_including_the_empty_ones(db):
    _install(db)
    today = dt.datetime.now(dt.timezone.utc).date()
    _review(db, "t0", dollars=0.25, findings=[("security", "blocking", "Security", True)])
    _review(db, "t2", days_ago=2, dollars=0.75)
    series = metrics.daily(db, installation_id=42, days=7, today=today)
    assert len(series) == 7 and series[-1]["day"] == today
    assert (series[-1]["reviews"], series[-1]["dollars"], series[-1]["published"]) == (1, 0.25, 1)
    assert (series[-3]["reviews"], series[-3]["dollars"], series[-3]["published"]) == (1, 0.75, 0)
    assert all(point["reviews"] == 0 for point in series[:-3])


def test_by_repo_groups_what_the_reader_saw(db):
    # THE ENGINE'S WORDS, WHICH `records.finding_row` STORES (plan 2, task 8b): the seed says them as a writer stores them.
    # (The category and lens splits this test also held left with their readers, premium panels S4, Task 19b: `proposed_categories`
    # and `findings_by_class` have tests of their own; `agents_table` left with the agents dial on 2026-11-06.)
    _install(db)
    _review(db, "a", repo="acme/api", dollars=0.4, up=1,
            findings=[("security", "high", "Security", True), ("naming", "low", "Style", True),
                      ("security", "medium", "Security", False)])
    _review(db, "b", repo="acme/web", dollars=0.2)
    repos = metrics.by_repo(db, installation_id=42, days=30)
    assert [(r[0], r[1], r[3], r[4]) for r in repos] == [("acme/api", 1, 2, 3), ("acme/web", 1, 0, 0)]


def test_models_mix_and_lens_failures_read_the_usage_record(db):
    _install(db)
    _review(db, "a", finder="z-ai/glm-5.3-flash", dollars=0.1,
            failures=[["Security", "503"], ["Nullability", "timeout"]])
    _review(db, "b", finder="z-ai/glm-5.3-flash", dollars=0.2, failures=[["Security", "429"]])
    _review(db, "c", finder="gemini-3.7-flash", dollars=0.5)
    mix = metrics.models_mix(db, installation_id=42, days=30)
    assert [(m[0], m[1]) for m in mix] == [("z-ai/glm-5.3-flash", 2), ("gemini-3.7-flash", 1)]
    assert [tuple(x) for x in metrics.lens_failures(db, installation_id=42, days=30)] == [
        ("Security", 2), ("Nullability", 1)]


def _pending(db, delivery_id, *, received_ago, not_before_in=None):
    """A `pending` delivery received `received_ago` seconds ago, waiting until `not_before_in` seconds from now
    (negative: the wait ended that long ago; `None`: it never waited, every review's value)."""
    db.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at, not_before) VALUES "
        "(%s, 'pull_request', ''::bytea, 'pending', now() - make_interval(secs => %s), "
        " CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(secs => %s::int) END)",
        (delivery_id, received_ago, not_before_in, not_before_in))


def test_a_pending_row_still_waiting_out_its_not_before_is_not_late(db):
    """A diary settle waits ten minutes on purpose and a rate-limited diary job longer, so the queue-late alarm
    (`admin_overview.overdue` reads `oldest_pending_s`; it was `panel._attention` before premium panels S4) must not
    count a row whose own "not yet" has not passed. The plain pending row beside it is the control: the figure reads
    it, so a `None` is the wait being honoured and not the query being blind."""
    from diffox.service import admin_overview

    db.execute("DELETE FROM webhook_deliveries")  # a whole-table aggregate: the rows of this test only
    _pending(db, "waits", received_ago=1200, not_before_in=600)
    assert metrics.deliveries(db)["oldest_pending_s"] is None

    _pending(db, "plain", received_ago=90)
    oldest = metrics.deliveries(db)["oldest_pending_s"]
    assert 85 <= oldest <= 200  # the control: the plain row is read, the waiting one still is not

    # and the alarm that reads the figure: quiet for the waiting row alone, loud for a plain row as old
    def alarm():
        return admin_overview.overdue(metrics.deliveries(db)["oldest_pending_s"], stalled_pending=False)

    db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = 'plain'")
    assert alarm() is None
    _pending(db, "plain-and-old", received_ago=1200)
    assert alarm() is not None and alarm() > admin_overview.OVERDUE_S


def _pending_kind(db, delivery_id, *, kind, received_ago, not_before_in=None):
    """`_pending` with a `kind`: `None` is a review (`states.REVIEWED_KINDS`), a `diary_*` kind is the diary's."""
    _pending(db, delivery_id, received_ago=received_ago, not_before_in=not_before_in)
    db.execute("UPDATE webhook_deliveries SET kind = %s WHERE delivery_id = %s", (kind, delivery_id))


def test_review_lateness_leaves_the_diary_out_and_the_diary_s_own_is_read_beside_it(db):
    """A deploy-day backfill keeps chunks waiting for a free worker behind every review, by design (reviews first);
    counted in `oldest_pending_s` they tripped the operator's alarm (`admin_overview.overdue`, past `OVERDUE_S`;
    `panel._attention` before premium panels S4) for work doing what it was told. The diary's own figure stands beside
    it, unalarmed."""
    from diffox.service import admin_overview

    db.execute("DELETE FROM webhook_deliveries")  # a whole-table aggregate: the rows of this test only
    _pending_kind(db, "diary-old", kind="diary_backfill", received_ago=1200)
    d = metrics.deliveries(db)
    assert d["oldest_pending_s"] is None
    assert 1195 <= d["oldest_diary_pending_s"] <= 1300  # the control: the row is read, and counted as the diary's
    assert admin_overview.overdue(d["oldest_pending_s"], stalled_pending=False) is None

    _pending_kind(db, "review-kind", kind="review", received_ago=300)
    _pending_kind(db, "review-null", kind=None, received_ago=400)  # a NULL kind is a review, and the oldest here
    d = metrics.deliveries(db)
    assert 395 <= d["oldest_pending_s"] <= 500, d["oldest_pending_s"]
    assert 1195 <= d["oldest_diary_pending_s"] <= 1300

    _pending_kind(db, "review-older", kind="review", received_ago=2000)  # older than the diary's: still not the diary's
    d = metrics.deliveries(db)
    assert (1995 <= d["oldest_pending_s"] <= 2100, 1195 <= d["oldest_diary_pending_s"] <= 1300) == (True, True), d


def test_a_console_question_waiting_behind_reviews_is_not_a_late_review(db):
    """THE CONSOLE'S QUESTIONS WAIT BEHIND EVERY REVIEW BY DESIGN (`states.CLAIM_TIER`), so a question waiting is not read
    as a review being late: `oldest_pending_s`, which the operator's overdue alarm reads, is review work alone — and a
    review beside the question is still read (the positive control)."""
    from diffox.service import admin_overview

    db.execute("DELETE FROM webhook_deliveries")  # a whole-table aggregate: the rows of this test only
    _pending_kind(db, "ask-old", kind="console_ask", received_ago=3000)
    d = metrics.deliveries(db)
    assert d["oldest_pending_s"] is None and d["oldest_diary_pending_s"] is None
    assert admin_overview.overdue(d["oldest_pending_s"], stalled_pending=False) is None
    _pending_kind(db, "review-new", kind="review", received_ago=300)
    assert 295 <= metrics.deliveries(db)["oldest_pending_s"] <= 400
    assert metrics.queue_counts(db)["oldest_s"] is not None and metrics.queue_counts(db)["oldest_s"] < 1000


def test_the_diary_s_lateness_counts_from_when_a_row_became_claimable(db):
    """`oldest_diary_pending_s` reads `states.NOT_WAITING` and `reconcile.DUE_SINCE` as the review figure does: a
    settle still waiting out its ten minutes is not late, and one whose wait ended is late from then."""
    db.execute("DELETE FROM webhook_deliveries")
    _pending_kind(db, "settle-waits", kind="diary_settle", received_ago=1200, not_before_in=600)
    assert metrics.deliveries(db)["oldest_diary_pending_s"] is None
    _pending_kind(db, "settle-due", kind="diary_settle", received_ago=1200, not_before_in=-30)
    assert 25 <= metrics.deliveries(db)["oldest_diary_pending_s"] <= 120  # the control: a due one is read, from then


def test_a_row_that_outlived_its_wait_is_late_from_when_it_became_claimable(db):
    """Received twenty minutes ago and claimable for the last thirty seconds: it has been late for thirty seconds,
    and not for twenty minutes (`reconcile.DUE_SINCE`). A row with no wait still counts from the moment it became work,
    its arrival here (`GREATEST` skips the NULL)."""
    db.execute("DELETE FROM webhook_deliveries")
    _pending(db, "was-waiting", received_ago=1200, not_before_in=-30)
    oldest = metrics.deliveries(db)["oldest_pending_s"]
    assert 25 <= oldest <= 120, oldest

    _pending(db, "never-waited", received_ago=300)
    oldest = metrics.deliveries(db)["oldest_pending_s"]
    assert 295 <= oldest <= 400, oldest  # the control: the older claimable row decides


def test_deliveries_and_fleet_answer_the_operator(db):
    _install(db, 42, "acme")
    _install(db, 43, "quiet", "pending")
    _review(db, "a", dollars=0.3, up=9, down=9)   # THE SUMMARY'S thumbs: not the fleet's figure since 2026-10-08
    db.execute("INSERT INTO findings (review_id, fingerprint, category, severity, lens, published, comment_id, "
               "  reaction_up, reaction_down) VALUES ('a', 'fa', 'x', 'low', 'Security', true, 9901, 1, 0)")
    ledger_before.credit(db, 42, "5.00")
    # SCOPED TO THE ROWS THIS TEST WROTE, exactly like the `fleet` assertion below —
    # and this one was NOT, two lines above the comment that names the rule.
    # `webhook_deliveries` is one of the two tables `conftest._COMMITTED_TABLES` lists
    # as surviving rollback, and `metrics.deliveries` is a WHOLE-TABLE aggregate, so
    # rows another module committed decide `by_state` and `oldest_pending_s`. Clearing
    # them INSIDE this test's transaction makes both counts its own; the fixture's
    # rollback puts the other rows back, so nothing outlives this test.
    #
    # Found by the CI shuffle job, 2026-09-03, seed 33732221608: an order that put a
    # delivery-writing module first read {'pending': 31, 'done': 2, ...} here. The
    # unshuffled suite is green on every order that happens to run this file first,
    # which is why four days of local runs never saw it.
    db.execute("DELETE FROM webhook_deliveries")
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at, attempts, last_error) VALUES "
               "('d1','pull_request',''::bytea,'pending', now() - interval '90 seconds', 0, NULL),"
               "('d2','pull_request',''::bytea,'failed', now(), 5, 'boom'),"
               "('d3','pull_request',''::bytea,'done', now(), 1, NULL)")
    d = metrics.deliveries(db)
    assert d["by_state"] == {"pending": 1, "failed": 1, "done": 1}
    assert 85 <= d["oldest_pending_s"] <= 200
    assert d["failed"][0][0] == "d2" and d["failed"][0][3] == "boom"
    # SCOPED TO THE ROWS THIS TEST WROTE (CLAUDE.md): another module's committed
    # installation is in the same scratch database and must not decide this assertion.
    rows = [r for r in metrics.fleet(db, days=30) if r[0] in (42, 43)]
    # `up` IS THE FINDINGS' ONE THUMB; the summary's 9 and 9 are another population, and the account no scan has
    # reached is `None`, which is not the 0 an account nobody reacted for would be.
    assert [(r[0], r[3], r[6]) for r in rows] == [(42, 1, 1), (43, 0, None)]
    # NO COPY OF THE BALANCE AND NO CHARGE: the row's tenth field was what the window was charged, and left with the charge
    # (cleanup 8d of the own-key program) — the row is ten fields, the balance in none of them.
    assert len(rows[0]) == 10 and 5.0 not in rows[0], rows[0]


def test_totals_can_look_at_the_PREVIOUS_window_for_a_comparison(db):
    _install(db)
    _review(db, "now1", dollars=0.5)
    _review(db, "prev1", days_ago=10, dollars=1.0)
    _review(db, "prev2", days_ago=12, dollars=1.0)
    this = metrics.totals(db, installation_id=42, days=7)
    prev = metrics.totals(db, installation_id=42, days=7, before=7)
    assert (this["reviews"], this["dollars"]) == (1, 0.5)
    assert (prev["reviews"], prev["dollars"]) == (2, 2.0)


def test_totals_measure_time_to_merge_per_pull_request_and_the_reviews_that_landed_after_it(db):
    """`merged` counts PULL REQUESTS merged in the window, the clock runs from the FIRST
    review of a pull request to its merge, and `late` counts REVIEWS whose end
    (`created_at + seconds`) fell after the merge.

    DISCRIMINATING ON PURPOSE (CLAUDE.md, a fixture is discriminating): two late reviews
    against two on time, so a filter flipped the wrong way counts three and not two; and
    one pull request with TWO reviews ten minutes apart, so a clock started at the last
    review instead of the first moves the median."""
    _install(db)
    _review(db, "m1", days_ago=2, seconds=100)                         # acme/api: +10m, on time
    _review(db, "m2", days_ago=1, seconds=7200, repo="acme/web")      # ends +2h, merged +30m: late
    _review(db, "m2b", days_ago=1, seconds=100, repo="acme/web")      # the second push, +10m
    _review(db, "m3", days_ago=1, seconds=10000, repo="acme/infra")   # ends +2.8h, merged +2h: late
    _review(db, "m4", days_ago=1, seconds=100, repo="acme/docs")      # +1h, on time
    _review(db, "m5", days_ago=40, repo="acme/old")                   # reviewed outside the window, merged inside it
    _review(db, "open", days_ago=1, repo="acme/site")
    db.execute("UPDATE reviews SET merged_at = now() - interval '5 days', closed_at = now() - interval '5 days' "
               "WHERE review_id = 'm5'")
    db.execute("UPDATE reviews SET created_at = (SELECT created_at FROM reviews WHERE review_id = 'm2') "
               "+ interval '10 minutes' WHERE review_id = 'm2b'")
    for rid, after in (("m1", "10 minutes"), ("m2", "30 minutes"), ("m3", "2 hours"), ("m4", "1 hour")):
        db.execute(f"UPDATE reviews SET merged_at = created_at + interval '{after}', "
                   f"closed_at = created_at + interval '{after}' WHERE review_id = %s", (rid,))
    db.execute("UPDATE reviews SET merged_at = (SELECT merged_at FROM reviews WHERE review_id = 'm2'), "
               "closed_at = (SELECT closed_at FROM reviews WHERE review_id = 'm2') WHERE review_id = 'm2b'")
    t = metrics.totals(db, installation_id=42, days=30)
    assert t["merged"] == 5, ("five pull requests merged IN THE WINDOW — the window is on the "
                              "merge, so m5, reviewed 40 days ago and merged 5 days ago, counts")
    assert t["late"] == 2, "m2 and m3 finished after their merge"
    assert t["median_merge_s"] == pytest.approx(3600.0), "600, 1800 (from the FIRST web review), 3600, 7200, 35 days"
    assert t["p90_merge_s"] == pytest.approx(7200.0 + 0.6 * (35 * 86400 - 7200.0))
    none = metrics.totals(db, installation_id=43, days=30)
    assert none["merged"] == 0 and none["median_merge_s"] is None and none["late"] == 0


def test_totals_count_the_addressed_findings_shown_and_held_back(db):
    _install(db)
    _review(db, "j", findings=[("security", "blocking", "Security", True),
                               ("style", "minor", "Style", True),
                               ("naming", "minor", "Naming", False),
                               ("perf", "minor", "Perf", False)])
    db.execute("UPDATE findings SET at_merge = CASE fingerprint "
               "WHEN 'fpjsecurity' THEN 'changed' WHEN 'fpjstyle' THEN 'unchanged' "
               "WHEN 'fpjnaming' THEN 'changed' ELSE NULL END WHERE review_id = 'j'")
    t = metrics.totals(db, installation_id=42, days=30)
    assert (t["addressed"], t["judged"]) == (1, 2), "shown: one changed of two judged"
    assert (t["held_addressed"], t["held_judged"]) == (1, 1), "held back: perf was never judged"


# --- cost_by_stage: what a review actually buys, from usage.stages -----------------

def _priced_row(db, rid, iid=42, repo="acme/api", stages=(("engine", 0.04, 20),),
                days_ago=0):
    """A review priced through the real Bill/settle_price path, `usage.stages` written
    the way `records.settle_price` actually writes it — not a fixture's idea of the
    shape (CLAUDE.md: "a fixture must be verified against a real artifact").

    `stages` is `(stage, dollars, calls)` triples; `dollars=None` records a stage that
    ran and could not be priced, the same call `bill.add` takes."""
    from diffox.service.bill import Bill

    _queued(db, rid, iid=iid, repo=repo)
    engine = next((d for n, d, _c in stages if n == "engine"), None)
    records.complete(db, rid, {"dollars": engine, "seconds": 1.0})
    bill = Bill()
    for name, dollars, calls in stages:
        bill.add(name, dollars, calls)
    records.settle_price(db, rid, bill, book=pricing.NORMAL)
    if days_ago:
        db.execute("UPDATE reviews SET created_at = now() - make_interval(days => %s) "
                   "WHERE review_id = %s", (days_ago, rid))


def test_cost_by_stage_sums_calls_and_dollars_and_counts_the_UNPRICED(db):
    _install(db, 42)
    _priced_row(db, "s1", stages=(("engine", 0.043, 20), ("translation", 0.0143, 1),
                                  ("titles", 0.0074, 1), ("suggestions", 0.0174, 3)))
    _priced_row(db, "s2", stages=(("engine", 0.020, 10), ("translation", None, 1)))

    rows = {r["stage"]: r for r in metrics.cost_by_stage(db, installation_id=42, days=30)}

    assert rows["engine"] == {"stage": "engine", "reviews": 2, "calls": 30,
                              "dollars": pytest.approx(0.063), "unpriced": 0}
    assert rows["translation"]["reviews"] == 2 and rows["translation"]["calls"] == 2
    assert rows["translation"]["dollars"] == pytest.approx(0.0143)
    assert rows["translation"]["unpriced"] == 1, "the null-priced stage is not summed as free"
    assert rows["titles"] == {"stage": "titles", "reviews": 1, "calls": 1,
                              "dollars": pytest.approx(0.0074), "unpriced": 0}
    assert rows["suggestions"]["reviews"] == 1 and rows["suggestions"]["unpriced"] == 0


def test_cost_by_stage_excludes_a_row_outside_the_WINDOW(db):
    _install(db, 42)
    _priced_row(db, "old", stages=(("engine", 5.0, 1),), days_ago=40)
    _priced_row(db, "new", stages=(("engine", 0.05, 1),))

    rows = {r["stage"]: r for r in metrics.cost_by_stage(db, installation_id=42, days=30)}

    assert rows["engine"]["reviews"] == 1 and rows["engine"]["dollars"] == pytest.approx(0.05)


def test_cost_by_stage_scopes_to_the_INSTALLATION(db):
    _install(db, 42)
    _install(db, 43, login="other")
    _priced_row(db, "mine", iid=42, stages=(("engine", 0.05, 1),))
    _priced_row(db, "theirs", iid=43, stages=(("engine", 9.0, 1),))

    rows = {r["stage"]: r for r in metrics.cost_by_stage(db, installation_id=42, days=30)}
    fleet_rows = {r["stage"]: r for r in metrics.cost_by_stage(db, days=30)}

    assert rows["engine"]["dollars"] == pytest.approx(0.05)
    assert fleet_rows["engine"]["reviews"] == 2, "unscoped reads the whole fleet"


def test_cost_by_stage_says_NOTHING_for_a_review_with_NO_stages_key(db):
    """A row from before this change has `usage.stages` absent entirely — `dollars` is
    the engine-only figure `complete` wrote. It must not be read as a free breakdown."""
    _install(db, 42)
    _review(db, "legacy", dollars=0.30)  # `_review`'s own `usage` carries no "stages" key

    rows = metrics.cost_by_stage(db, installation_id=42, days=30)

    assert rows == []


def test_cost_by_stage_is_NONE_not_ZERO_when_EVERY_occurrence_of_a_stage_is_unpriced(db):
    """Fix round 1: a stage whose every window occurrence carries `dollars: null` used
    to sum to a literal `$0.00` (`coalesce(sum(...), 0)`), indistinguishable from a stage
    that measurably cost nothing — the exact "None read as 0" class CLAUDE.md names, and
    this function's own docstring already promised `Bill.total()`'s behaviour: `None`
    when nothing is known. `titles` ran once (`calls: 1`) and was simply unpriced;
    `suggestions` was also uncounted (`calls: None`), so `calls` follows the same rule."""
    _install(db, 42)
    _priced_row(db, "u1", stages=(("engine", 0.05, 10), ("titles", None, 1),
                                  ("suggestions", None, None)))

    rows = {r["stage"]: r for r in metrics.cost_by_stage(db, installation_id=42, days=30)}

    assert rows["titles"]["dollars"] is None
    assert rows["titles"]["calls"] == 1, "the stage ran once; only its cost is unknown"
    assert rows["titles"]["unpriced"] == 1
    assert rows["suggestions"]["calls"] is None, "calls is None, not 0, with nothing counted"
    assert rows["engine"]["dollars"] == pytest.approx(0.05), "a priced stage is unaffected"


def test_a_thumb_on_a_summary_three_rounds_share_is_counted_once(db):
    """One comment, four rounds' rows naming it: the comment's votes are counted once, as its NEWEST READ row has
    them. A row naming no comment speaks for itself, and a row the thumbs loop has not read says nothing."""
    _install(db)
    _review(db, "r1", days_ago=3, up=1, down=0)
    _review(db, "r2", days_ago=2, up=1, down=0)
    _review(db, "r3", days_ago=1, up=2, down=0)          # the newest row that was read: a second 👍 since
    _review(db, "r4", up=0, down=0)                       # a newer round, not read yet
    db.execute("UPDATE reviews SET reaction_up = NULL, reaction_down = NULL WHERE review_id = 'r4'")
    db.execute("UPDATE reviews SET comment_id = 5001 WHERE review_id IN ('r1', 'r2', 'r3', 'r4')")
    _review(db, "alone", up=0, down=1)
    db.execute("UPDATE reviews SET comment_id = 5002 WHERE review_id = 'alone'")
    _review(db, "unnamed-a", up=2, down=0)
    _review(db, "unnamed-b", up=1, down=1)
    t = metrics.totals(db, installation_id=42, days=30)
    assert (t["up"], t["down"]) == (5, 2), \
        "5001 once, as its newest read row has it (2/0); 5002 once (0/1); each row naming no comment on its own"
