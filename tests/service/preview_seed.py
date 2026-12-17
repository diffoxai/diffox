# preview_seed.py
"""Example data for the preview renderer and for the every-screen-renders test.

TWO installations. `acme` has enough history that every block draws something: six settled
reviews over four repositories, published and held findings with text. `beta` has a little —
two reviews — and exists because ONE installation is not a
list: with a single account `/console` redirects to that account's page, so the list page,
the installation picker and the rail's account group never drew in a frame, and the frame
that claimed to show the list was the overview twice (final review, 2026-09-14). Every
figure is example data — the preview says so in its own frame.

🔴 EVERY REVIEW IS SETTLED THROUGH THE REAL TWO CALLS (task 16, required item 2). A
hand-written `INSERT` wrote no `usage->'stages'`, so every seeded review failed
`metrics.WHOLE_COST` and the screens whose whole subject is cost drew their empty state in the
contact sheet: a seed that silently described the product as having no cost record at all.
`priced.py` is the shape production makes (`records.complete`, then
`records.settle_price` over a `Bill`), so the tag and the stage breakdown are written by the
code that writes them in production. (It wrote the price and the ledger line too, and the book's
page read them, until nothing was charged: cleanup 8d of the own-key program.)

THE QUEUE IS NO LONGER EMPTY (final pass, L5). It was, on purpose, until `/admin/queue`
and `/admin/search`'s Deliveries group were the third instance of the class the header
above already names twice: a seed that draws a screen showing the product has never
received anything. `_seed_deliveries` below writes `webhook_deliveries` directly — its
own docstring says why the real writers (`webhook.handle`, `queue.claim_next`/`queue.
release`) could not be called on this connection — but every row is shaped the way
those writers would leave it: `queue.MAX_ATTEMPTS` and `_RELEASE_FAILED`'s own gate on it,
not a hand-picked count, decide when a row may read `state='failed'`. The PAYMENTS are no
longer empty either: one checkout that was started and never finished is the row an
operator's own page exists to explain, and it renders nowhere without it.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
from decimal import ROUND_HALF_UP, Decimal

from diffox.llm.client import ANTHROPIC_PROVIDER
from diffox.service import records
from tests.service.priced import priced

IID = 4120551
LOGIN = "acme"
BETA_IID = 4120552
BETA_LOGIN = "beta"

#: THE COST COLUMN IS WHAT THE REVIEW COST US (task 16, required item 2). Every row is settled
#: through `priced.py`, which is the only way the operator's cost screens can draw
#: anything at all: they read `usage->'stages'`, and a hand-written INSERT writes none.
#:
#: THE COSTS ARE CHOSEN: each sat inside the band of the price book that priced this seed, so the
#: frames of the eight screens reviewed against those figures did not move under a change about
#: stage costs, and the spread reached the book's floor, band and cap until nothing was priced
#: (cleanup 8d). The range is the one measured on the box for the 240,000-character arm (p50 8.4¢,
#: max 15.8¢).
_REVIEWS = [
    # installation, review_id, repo, pr, days_ago, cost_usd, seconds, thumbs_up, pull title
    # THE COSTS ARE THE PRODUCT'S OWN SCALE (2026-10-02): the Sonnet board arm's draw runs a
    # median of $0.13 and a costliest of $0.90, so the seed sits
    # there, with one pull request far larger than any measured (`pv-3`, $5.00).
    # OLDEST FIRST, EVERY INSTALLATION (2026-09-28): the seed writes its rows in the order they happened, as
    # production writes them (the billing ledger read its newest movements by insertion until it left with the
    # charge). Those four (70–98 days back) stretch
    # the activity calendar's measured weeks to about fourteen; the Overview's grid spans a fixed 53 weeks
    # (`console._overview_activity_card`), so most of its columns still precede the first review. They sit
    # outside every window a screen here reads exactly: the console's default (30 days), so no windowed screen —
    # the cost screens among them — sees them; only
    # the activity calendars reach this far back:
    # Usage's and the fleet's, since the first review, and the Overview's fixed 53 weeks.
    (IID, "pv-10", "acme/infra", 3, 98, 0.46, 210, 0, "Split the deploy workflow into build and release jobs"),
    (IID, "pv-9", "acme/mobile", 5, 91, 0.09, 90, 0, "Restore scroll position after a background return"),
    (IID, "pv-8", "acme/web", 76, 84, 0.27, 165, 1, "Debounce the address autocomplete field"),
    (IID, "pv-7", "acme/api", 1440, 70, 0.16, 130, 0, "Cache the shipping rate lookup for repeat carts"),
    (IID, "pv-6", "acme/api", 1450, 14, 0.38, 180, 1, "Retry the shipping quote with a bounded backoff"),
    (IID, "pv-5", "acme/infra", 7, 9, 0.12, 80, 0, "Pin the runner image and drop the nightly rebuild"),
    (IID, "pv-4", "acme/mobile", 12, 5, 0.14, 120, 0, "Keep the session alive across a cold start"),
    (IID, "pv-3", "acme/api", 1466, 2, 5.00, 227, 1, "Move payment capture behind the idempotency key"),
    (IID, "pv-2", "acme/web", 88, 1, 0.05, 95, 0, "Basket badge stops flickering on a slow cart fetch"),
    (IID, "pv-1", "acme/api", 1471, 0, 0.22, 140, 2, "Refuse a negative quantity at the cart's edge"),
    (BETA_IID, "pv-b2", "beta/app", 29, 11, 0.24, 160, 0, "Split the settings screen into two routes"),
    (BETA_IID, "pv-b1", "beta/app", 31, 3, 0.15, 110, 1, "Drop the refresh error instead of logging it twice"),
]

#: WHAT GITHUB WOULD ANSWER ABOUT EACH SEEDED PULL REQUEST, keyed the way `github.pull_title`
#: asks for it (`GET /repos/{repo}/pulls/{pr}`). A single review's heading is read LIVE with the
#: signed-in person's token and stored nowhere, so the only way a frame
#: can show what a customer sees is for the seed to say what the pull request is called.
PULL_TITLES = {(repo, pr): title for _iid, _rid, repo, pr, *_rest, title in _REVIEWS}

#: HOW ONE REVIEW'S COST SPLITS ACROSS THE STAGES THAT BOUGHT IT, as shares of the row's whole
#: cost — the engine, then the three reader-facing batches `Bill` was written for (its own
#: header: about $0.011 a review against a $0.043 engine, measured on the box over 30 days to
#: 2026-09-05, so roughly a quarter of the bill on top of the engine). A single-stage bill would
#: price the same and draw a one-bar breakdown, which is not what either cost screen is for.
_STAGE_SHARES = (("engine", 0.78), ("translation", 0.09), ("titles", 0.08), ("suggestions", 0.05))

#: `lens` IS A LENS TITLE, as `records.finding_row` writes it (`lens_title or lens`), and
#: `severity` the engine's own word — both read from `tests/service/capture_rows.json`. It held
#: `k5_security`, `k1_contract` and `k7_error` until 2026-09-14: keys no roster claims, which a
#: page prints as they are, so the review page's frame showed `k5_security` where an agent's name
#: belongs (`test_a_review_page_reads_its_title_from_github.py` holds every value to the roster).
#: `reaction_up`/`reaction_down` (final review, I4): SET on four published rows, `f-1`, `f-4`,
#: `f-8` and `f-9` — the only shape a reaction can plausibly land on, a comment that was
#: actually posted. `votes_by_lens_fleet` reads `findings.reaction_up/down`, never
#: `reviews.reaction_up` (`_REVIEWS`' own `thumbs_up` above, a different population), and groups
#: by LENS: `f-7` shares "Security" with `f-1`, so leaving it `None` still lets "Security" read
#: as measured through `f-1` alone, while `f-b1` is the ONLY published row under "Silent Failure
#: Hunter" and, left `None`, makes that whole agent row read "—" — the dash branch design E's own
#: table exists to draw. Before `f-1`/`f-4`, no `_FINDINGS` row carried either column, so
#: `/admin/back` rendered `0 of the 4 published findings were rated`, every agent row read `—`,
#: and the section whose whole subject is reactions had nothing to show.
#:
#: `f-8` AND `f-9` (agent health, 2026-09-17): the per-agent Health column reads five words —
#: `not scanned`, `quiet`, `too few`, `noisy`, `healthy` (`admin_feedback.agent_state`) — and before
#: these two rows every measured agent above sat under `admin_feedback.RATED_FLOOR`, so the one
#: frame an owner opens showed only the "not enough signal yet" half of the column: never
#: the half it exists to warn about, and never the half that says an agent is fine. `f-8`
#: (`Concurrency`, 1 up / 4 down on `pv-4` — the cold-start session review) is past
#: `admin_feedback.DOWN_FLOOR` and outnumbers up, so it is `noisy`; `f-9` (`Performance`, 5 up / 1 down
#: on `pv-5` — the nightly-rebuild review) is `healthy`. Both counts are as modest as `f-1`'s
#: and `f-4`'s already were: plausible reactions on one pull request's own comment, not a
#: number picked to look dramatic.
#:
#: NO ROW HERE DRAWS `quiet` — NOT BECAUSE IT CANNOT HAPPEN. An earlier version of this
#: comment claimed `published=False` with a reaction count is a shape nothing in this
#: codebase writes; that claim was never checked against the actual writers and was wrong.
#: It IS reachable: `handler._record_inline_ids`'s own docstring says GitHub's marker
#: listing is offered "not only [for] the ones this review posted", and
#: `records.record_finding_comment_ids`'s `UPDATE` carries no `published` clause — so a
#: later review that re-finds an already-posted defect but does not itself publish it this
#: round (`review.py`'s `all_findings = published + collapsed + deferred + killed +
#: dedup_absorbed`, any of the last four) still gets the STANDING comment's id written onto
#: its own row, and `findings_awaiting_reaction` (`schema.sql`, also blind to `published`)
#: later scans reactions onto that same unpublished row.
#:
#: IT IS LEFT OUT OF THIS SEED ANYWAY, for a narrower reason: the shape needs an OLD review
#: that has aged out of the window this page reads sitting next to a NEW one that has not,
#: and this page lets an owner switch between 7d/30d/90d on the same request. A second
#: `_REVIEWS` row back-dated far enough to leave the 30-day tab would still be inside the
#: 90-day one, so the SAME agent would read `quiet` on one tab and something else entirely
#: on another — correct, since that is what the state means, but a confusing thing for a
#: contact sheet whose job is to show each word once. So this frame shows four of the five
#: words, and the fifth is the linked test's, not a row's.
_FINDINGS = [
    # review_id, fingerprint, file, line, lens, severity, published, claim, reaction_up, reaction_down
    ("pv-1", "f-1", "src/api/cart.py", 41, "Security", "high", True, "The token is compared with `==`.", 3, 1),
    ("pv-1", "f-2", "src/api/cart.py", 88, "Cross-File Contracts", "low", False, "`quantity` may be negative here.", None, None),
    ("pv-1", "f-3", "src/api/models.py", 12, "Silent Failure Hunter", "high", False, "The exception is swallowed.", None, None),
    ("pv-2", "f-4", "web/app.js", 7, "Cross-File Contracts", "low", True, "`props.items` is not always an array.", 1, 1),
    ("pv-3", "f-5", "src/api/pay.py", 120, "Security", "high", False, "The amount is read from the client.", None, None),
    ("pv-3", "f-6", "src/api/pay.py", 131, "Silent Failure Hunter", "low", False, "Retry loops without a bound.", None, None),
    ("pv-4", "f-8", "src/session/refresh.ts", 34, "Concurrency", "high", True,
     "Two cold-start requests can both trigger a token refresh, and the second one "
     "overwrites the session the first just wrote.", 1, 4),
    ("pv-5", "f-9", ".github/workflows/nightly.yml", 18, "Performance", "low", True,
     "The nightly rebuild still runs on every merge and adds four minutes to the critical path.", 5, 1),
    ("pv-6", "f-7", "src/api/cart.py", 41, "Security", "high", True, "The token is compared with `==`.", None, None),
    ("pv-b1", "f-b1", "app/session.ts", 22, "Silent Failure Hunter", "low", True, "The refresh error is dropped.", None, None),
]


#: WHAT EACH FINDING IS ABOUT, in the engine's own keys (`llm.schemas._CATEGORY_ENUM`, which `findings.category`
#: holds). The seed wrote none, so the Findings tab's categories card drew ONE bar, "uncategorised", over
#: everything it had (the panel study's comparison, 2026-10-11). `f-b1` keeps none on purpose: a row the engine
#: left uncategorised is real, and it is the other account's, so acme's card shows the words alone.
_CATEGORIES = {"f-1": "security", "f-2": "correctness", "f-3": "silent_failure", "f-4": "cross_file",
               "f-5": "security", "f-6": "silent_failure", "f-8": "concurrency", "f-9": "performance",
               "f-7": "security"}

#: The engine's own call count, the figure `usage->'calls'` carries (`metrics`' note on
#: `_NUMERIC_CALLS`: the top-level key is the ENGINE's count, and the stage buckets are what a
#: whole-harness figure sums). One call each for the three reader batches.
_ENGINE_CALLS = 12
_READER_CALLS = 1


def _stage_bill(cost) -> dict:
    """`{stage: (dollars, calls)}` for one review's whole cost, as `priced.py`
    takes it.

    THE LAST STAGE TAKES THE REMAINDER, so the parts sum to the whole EXACTLY: `complete`
    writes `dollars` and `settle_price` overwrites it with `Bill.total()`, and a rounded split
    that fell a hundredth of a cent short would be a row whose cost and whose stage breakdown
    quietly disagree — a seed that teaches the reader of a cost screen to distrust it."""
    whole = Decimal(str(cost))
    parts: dict = {}
    left = whole
    for name, share in _STAGE_SHARES[:-1]:
        amount = (whole * Decimal(str(share))).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        parts[name] = (amount, _ENGINE_CALLS if name == "engine" else _READER_CALLS)
        left -= amount
    parts[_STAGE_SHARES[-1][0]] = (left, _READER_CALLS)
    return parts


#: THE ONE REVIEW THAT FINISHED WITH AN AGENT DEAD, and the agent it lost. A partial review is
#: an ending three screens draw differently (the Reviews tab's own words, the fleet's "agent
#: failures" tile, the summary's notice), and a seed without one leaves all three untested by
#: the contact sheet. The label is `hunt.lenses.failure_label`'s own — the exact string the
#: ensemble records and `badges.agent_of` resolves back to a name — never a hand-typed title:
#: that hand-typed shape is what hid a real defect until task 11.
_PARTIAL = "pv-5"
_LOST_LENS = "security"


def _dead_agent() -> list:
    from tests.stored_roster import LENSES, failure_label  # noqa: PLC0415

    lens = next(lens for lens in LENSES if lens.key == _LOST_LENS)
    return [[failure_label(lens), "503 from the vendor"]]


def seed(db) -> None:
    # TWO ACCOUNTS, NO MONEY ON EITHER: `beta` was the account running out of balance and `acme` the comfortable one, until
    # nothing was charged and no page read a balance (cleanup 8d of the own-key program).
    for iid, login in ((IID, LOGIN), (BETA_IID, BETA_LOGIN)):
        db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
                   "VALUES (%s, %s, 'allowed', 'en')", (iid, login))
    for iid, rid, repo, pr, days_ago, cost, secs, up, _title in _REVIEWS:
        # THE ROW AS THE FRONT DOOR FILES IT: `funnel={"queued": true}`, no price, not
        # completed (`records.file_review`, records.py:141). `priced()` below then makes the
        # two calls the worker makes — `complete`, which stamps `completed` and the engine's
        # own figures, and `settle_price`, the only author of `charged_usd`, `price_version`
        # and `usage->'stages'`.
        db.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, usage, "
            "  created_at, reaction_up, reaction_down) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, "
            "        now() - make_interval(days => %s), %s, 0)",
            (rid, iid, repo, pr, "sha-" + rid, json.dumps({"queued": True}),
             json.dumps({"models": {"finder": "example-seat"}, "calls": _ENGINE_CALLS}),
             days_ago, up))
        priced(db, rid, Decimal(str(cost)), seconds=secs, stages=_stage_bill(cost))
    db.execute("UPDATE reviews SET partial = true, "
               "  usage = coalesce(usage, '{}'::jsonb) || %s::jsonb WHERE review_id = %s",
               (json.dumps({"lens_failures": _dead_agent()}), _PARTIAL))
    # `seqs` (final review, I3): `fingerprint -> (review_id, seq)`, `seq` the real value
    # `RETURNING` hands back — `findings.seq` is the `bigserial` a `publish` action's target
    # names, and `_seed_actions` below derives its one `publish` action's target from THIS,
    # never from a hand-typed string that can drift from the shape the console wrote while it
    # published (`target=f"{review_id}#{seq}"`).
    seqs: dict = {}
    for rid, fp, file, line, lens, sev, published, claim, up, down in _FINDINGS:
        seq = db.execute(
            "INSERT INTO findings (review_id, fingerprint, file, line, lens, severity, published, claim, "
            "                      reaction_up, reaction_down) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING seq",
            (rid, fp, file, line, lens, sev, published, claim, up, down)).fetchone()[0]
        seqs[fp] = (rid, seq)
    for fp, category in _CATEGORIES.items():
        db.execute("UPDATE findings SET category = %s WHERE fingerprint = %s", (category, fp))
    _seed_payments(db)
    # THE SENSITIVITY (2026-10-08): `acme` sits at Medium, every one of its reviews recorded the tier and the score it ran
    # at, its posted findings carry the probability that posted them, and f-2 — held with its text — was held by the
    # setting. So the chips, the band, a tightening preview and a loosening one each have something of their own to draw.
    db.execute("UPDATE installations SET sensitivity = 'medium' WHERE installation_id = %s", (IID,))
    db.execute("UPDATE reviews SET sensitivity = 'medium', selector = 'single' WHERE installation_id = %s", (IID,))
    for fp, p in (("f-1", 0.82), ("f-4", 0.47), ("f-8", 0.66), ("f-9", 0.43), ("f-7", 0.91), ("f-2", 0.31)):
        db.execute("UPDATE findings SET select_p = %s WHERE fingerprint = %s", (p, fp))
    db.execute("UPDATE findings SET held_by = 'sensitivity' WHERE fingerprint = 'f-2'")
    # WHAT A HELD FINDING KEEPS BESIDE ITS CLAIM (the review page's waiting card, panels-2026-10-08): what goes wrong
    # and the fix it offered. On f-2 alone — so the one frame shows a card that kept all three and, in f-3, a card
    # that kept only its claim. And f-1, which was published, carries the id of its comment, as a published finding
    # does once GitHub answered: its row then leads to it.
    db.execute("UPDATE findings SET failure_scenario = %s, fix = %s WHERE fingerprint = 'f-2'",
               ("A cart line with quantity -1 lowers the order total, and the charge follows the total.",
                'if quantity < 1:\n    raise ValueError("quantity must be at least 1")'))
    db.execute("UPDATE findings SET comment_id = 2410552871 WHERE fingerprint = 'f-1'")
    _seed_actions(db, seqs)
    _seed_outcomes(db)
    _seed_deliveries(db)
    _seed_llm_calls(db)


#: THE FUEL GAUGE'S OWN BURN (fix round 1, item 1), tied to two of `acme`'s own reviews
#: rather than invented loose: $9.80 apiece, half a day and two days old, both inside the
#: gauge's 14-day window, sums to a $1.40-a-day pace — chosen so a stubbed $42.00 tank
#: balance (`screens._admin`) reads "About 30 days
#: left", a clean number and not an artefact of whatever the seed happened to total.
#: `provider` IS SET (fix round 1, item 4: presence, not the vendor name, is what counts
#: a row toward the tank) — an OpenRouter row always carries one.
#: HALF A DAY, AND NOT ONE: the fleet's spend tile sums the last 24 hours, and a row stamped exactly a day
#: before the seed ran was inside that day by the milliseconds the seed took — in the tile for a frame drawn in
#: the same transaction, gone from it five seconds later (the review of the total's rework).
def _seed_llm_calls(db) -> None:
    """Without this, `llm_calls` was empty in every frame this seed ever drew: the same
    "wrong picture" class the module docstring already names for cost and for the queue,
    now true of the one table the fleet's spend reads. `metrics.model_spend` would
    answer `None` (unmeasured) rather than a real pace, and the spend's row would draw a
    dash in the one contact sheet an operator actually looks at.
    """
    now = dt.datetime.now(dt.timezone.utc)
    for rid, days_ago in (("pv-1", 0.5), ("pv-3", 2)):
        records.record_calls(db, rid, [
            {"stage": "lens", "model": "deepseek/deepseek-v4-flash-0731", "provider": "unknown",
             "attempt": 0, "outcome": "ok", "cost": 9.80,
             "started_at": (now - dt.timedelta(days=days_ago)).timestamp()},
        ])
    # THE MODELS PAGE'S OWN ROWS (Derli Toplu, 2026-09-24): direct calls to the reading seat, across the
    # stages the engine and the service record, with the token and cache columns the page reads, and one
    # call that failed. GEMINI-SHAPED, AS A DIRECT CALL IS (final review, I1): no `provider` — so the fuel
    # gauge's pace above is untouched — and no `started_at` either, which is what `GeminiClient` writes and
    # what these rows invented until the final review. The page dates them by the review that made them.
    for rid in ("pv-1", "pv-2", "pv-3", "pv-4", "pv-5", "pv-b1"):
        records.record_calls(db, rid, [
            direct_call(stage=stage, model="gemini-3.8-flash", cost=cost, input=inp, output=out, cached=cached)
            for stage, cost, inp, out, cached in (("intent", 0.002, 4000, 300, 0), ("lens", 0.031, 52000, 2400, 13000),
                                                  ("k1", 0.004, 6000, 500, 1500), ("judge", 0.003, 3500, 200, 0),
                                                  ("translation", 0.002, 2000, 900, 0), ("titles", 0.001, 900, 60, 0))])
    # THE ONE THAT FAILED, as `GeminiClient._attempt_row` records a call that never answered: every
    # token and the cost a MEASURED zero (nothing was billed), and the reason it gave.
    records.record_calls(db, "pv-3", [
        direct_call(stage="k2", model="gemini-3.8-flash", outcome="failed", reason="type:ConnectError",
                    cost=0.0, input=0, output=0, cached=0)])
    # WHAT ANTHROPIC WAS PAID DIRECTLY (2026-10-05): two calls of the direct client, in the shape it
    # writes one (`anthropic_call`) — one inside the last 24 hours and one three days back, so the
    # fleet's sixth tile, the TOTAL of every row this function writes, has an Anthropic share of the
    # day to name ($2.10). They name a provider and price themselves from OUR table, which is why the
    # fuel gauge's pace above does not move: a row is in exactly one share, and the gateway's share
    # counts the rows the burn counts.
    for rid, ago in (("pv-1", dt.timedelta(hours=6)), ("pv-3", dt.timedelta(days=3))):
        records.record_calls(db, rid, [anthropic_call(cost=2.10, started_at=(now - ago).timestamp())])


#: THE REAL ROWS A DIRECT CALL IS MODELLED ON: `llm_call_rows.json` holds client ledger rows extracted
#: from arms on disk (`test_call_ledger.py::test_every_key_a_real_client_writes_has_a_column`'s own
#: fixture), and its `gemini-` rows are what `GeminiClient` wrote.
_REAL_ROWS = pathlib.Path(__file__).parent / "llm_call_rows.json"


def direct_call(**values) -> dict:
    """A call made straight to the vendor, in the shape `GeminiClient` writes one — ONE REAL ROW'S KEYS
    with the caller's values, never a row typed from memory (final review, I1).

    `schema.sql`'s "TWO THINGS THE PANEL WILL GET WRONG" names both halves of the shape, and the real
    row is asserted to carry them: no `provider` (the client names none — a direct call) and no
    `started_at` (it records `seconds` and no start instant). The Models page's first fixtures seeded a
    provider-less row WITH a start instant — a row production never writes — and so the page's
    `WHERE started_at > …` window, which drops every direct call, passed every test. One helper for the
    seed and the tests that read it, so the shape cannot drift between them. The row is a successful
    answer unless the caller says otherwise, as the real row's key set is the success row's too
    (`GeminiClient._call`'s ledger row and `_attempt_row` write the same keys)."""
    rows = json.loads(_REAL_ROWS.read_text(encoding="utf-8"))
    real = next(row for row in rows if row["model"].startswith("gemini-") and "label" in row)
    assert "provider" not in real and "started_at" not in real, "a real direct row carries neither"
    return {**real, "outcome": "ok", "reason": None, **values}


#: ONE REAL ROW THE ANTHROPIC CLIENT WROTE (`llm/client.py`), copied whole from a stored review's own
#: ledger (its `anthropic_usage[0]`, 2026-10-04). It is a file of
#: its own and not a row of `llm_call_rows.json` because it carries keys the table has no column for
#: (`cache_write`, `uncached_input`, …), which that fixture's own test refuses.
_REAL_ANTHROPIC_ROW = pathlib.Path(__file__).parent / "anthropic_call_row.json"


def anthropic_call(**values) -> dict:
    """A call made straight to Anthropic, in the shape that client writes one — the real row's keys with
    the caller's values, for `direct_call`'s reason. UNLIKE a direct Gemini row it names a `provider`
    and a start instant, and its price is OURS (`cost_source` "table"), not a gateway's invoice: the
    two facts a reader of `llm_calls` has to tell it apart from a gateway row by, asserted here."""
    real = json.loads(_REAL_ANTHROPIC_ROW.read_text(encoding="utf-8"))
    assert real["provider"] == ANTHROPIC_PROVIDER and real["cost_source"] == "table" and real["started_at"], (
        "the real row names its vendor, prices itself from our table and carries its start")
    return {**real, **values}


def _seed_payments(db) -> None:
    """One credited top-up and one checkout that was started and never finished — the row
    `records.payments_for`'s own docstring describes as the answer to "I paid and nothing
    happened", and the one the operator's installation page has a state for: the PAYMENT record, with no ledger line."""
    db.execute(
        "INSERT INTO payments (transaction_id, installation_id, github_user_id, login, "
        "  amount_usd, currency, status, created_at, completed_at) VALUES "
        "  (%s, %s, 7, %s, 30.00, 'USD', 'credited', now() - make_interval(days => 21), "
        "   now() - make_interval(days => 21)), "
        "  (%s, %s, 7, %s, 20.00, 'USD', 'created', now() - make_interval(days => 2), NULL)",
        ("txn_pv_credited", IID, "mina", "txn_pv_started", IID, "mina"))


def _seed_actions(db, seqs: dict) -> None:
    """What people did, as `records.record_action` files it: a manager putting a held finding
    on a pull request, an operator moving an installation's standing through the panel, and an
    operator crediting an account by hand. Three of the seven verbs and both actor kinds, so
    `/admin/actions` draws its feed, its four tallies and its "two doors" note over real rows
    rather than over its empty state.

    THE OPERATOR IS NAMED BY GITHUB USER ID, the way this product recognises one everywhere
    else (`Settings.operator_ids`); the customer is named by login alone, because a customer
    acts through their own session and the console records who that was."""
    # THE TARGET IS THE SHAPE THE CONSOLE'S ROUTE WROTE WHILE IT PUBLISHED (final review, I3):
    # `target=f"{review_id}#{seq}"`, and `admin_audit._publish`'s `rpartition("#")`
    # reads exactly that — never a hand-typed string like the old `"f-2"`, which drifted
    # from the route the moment nobody was looking and read as "a review no longer on
    # record" on `/admin/actions` (the fallback for a target it cannot parse), instead of
    # this finding's real "acme/api #1471 · seq {n}". `seqs["f-2"]` is `_FINDINGS`' own
    # `("pv-1", "f-2", …)` row's review id, and the real `seq` the insert returned.
    publish_rid, publish_seq = seqs["f-2"]
    records.record_action(db, actor_kind="customer", installation_id=IID, action="publish",
                          actor_login="mina", actor_github_id=7,
                          target=f"{publish_rid}#{publish_seq}",
                          after={"published": True})
    records.record_action(db, actor_kind="operator", installation_id=BETA_IID, action="status",
                          actor_login="mert", actor_github_id=11,
                          before={"status": "pending"}, after={"status": "allowed"})
    # NO `balance_after` (final review, I3): the real writer, `panel.py`'s own credit route,
    # stores `after={"amount_usd": str(amount)}` alone — this key was invented and no writer
    # has ever stored it.
    records.record_action(db, actor_kind="operator", installation_id=BETA_IID, action="credit",
                          actor_login="mert", actor_github_id=11,
                          after={"amount_usd": "1.85"})


def _seed_outcomes(db) -> None:
    """One row from the retired `/fp`/`/fixed`/`/wontfix` mechanism (frozen 2026-09-05,
    `schema.sql`'s own note on the `outcomes` table) so `/admin/back`'s "Verdicts (retired)"
    section draws a real row instead of its empty state (final review, I4). No writer ships
    for this any more — the grammar left the product before this seed existed — so this is
    the one table this seed inserts into directly, exactly as the historical rows themselves
    were written. `f-1`/`pv-1` are the seed's own published finding and review, never
    invented: a reviewer plausibly replied `/fixed` once the `==` comparison was corrected."""
    db.execute(
        "INSERT INTO outcomes (fingerprint, outcome, review_id, author_association, source) "
        "VALUES (%s, %s, %s, %s, %s)",
        ("f-1", "fixed", "pv-1", "OWNER", "55501234"))


#: A MARKER, NOT A COUNT: this seed checks for its OWN first delivery rather than
#: counting the table, so a second `seed()` call this session (`test_every_screen_
#: renders.py` makes several) is a no-op rather than a duplicate-key crash.
_FIRST_DELIVERY_ID = "pv-whd-done"


def _seed_deliveries(db) -> None:
    """A handful of webhook deliveries (L5, final pass). `/admin/queue`'s three tiles and
    its "Where every delivery ended" bars, and `/admin/search`'s Deliveries group, drew
    their empty state: a seed that had never received anything, the third instance of the
    class this file's header already names twice (the two cost screens, then reactions).

    🔴 WRITTEN DIRECTLY, AND THE REASON IS NOT "NO WRITER SHIPS" (`_seed_outcomes`'s own
    reason, a few lines up) BUT A DIFFERENT ONE: `webhook.handle` and `queue.release` are
    real writers and both COMMIT — on purpose, so a delivery survives the crash a rolled-
    back connection would otherwise erase (`queue.release`'s own docstring). This whole
    file leans on the OPPOSITE property: `db` is one transaction the test's own fixture
    rolls back, which is what lets `seed()` run fresh, several times a session, from
    hand-typed ids with no counter. Calling the real writers on `db` would commit every
    row `seed()` wrote before this point — installations, reviews, findings, payments,
    actions — the first time any test reached this line, and the SECOND test's own fresh
    `seed()` would then collide with the first's now-permanent `installations` row. A
    second, throwaway connection avoids that only by racing `db`'s own still-open
    transaction for the same primary key, which is a deadlock waiting to be measured, not
    a fix. So the shape below is copied from the real writers by hand instead: `_queue`'s
    own UPDATE is what says `kind` and `installation_id` are written ONLY there (never by
    `_settle`, which is why a `duplicate`/`no_trigger`/`installation_recorded` row carries
    neither below); `_RELEASE_DONE`/`_RELEASE_FAILED` are what say a released row keeps
    its `claimed_at`/`claimed_by` rather than clearing them; `reviews_one_per_head_sha`'s
    own comment is what says a duplicate is settled before `_queue` ever runs.

    SIX ROWS. `done` and `failed` (the tiles two lines up need both); `pending`, left
    unclaimed, for "Oldest still waiting"; `duplicate`, at `acme`'s own pv-1 pull request
    and head SHA (`_REVIEWS` above) — the exact close-and-reopen `reviews_one_per_head_
    sha` exists to refuse; `no_trigger`, a `labeled` pull request action, recorded and
    acted on by nothing; `installation_recorded`, an `installation` lifecycle event for
    the account the fleet already knows. Never `forged`/`capped`/`outsider`/etc.: this
    account is allowed, under its cap, and posting from its own repository, so those
    states would be invented rather than produced.
    """
    if db.execute("SELECT 1 FROM webhook_deliveries WHERE delivery_id = %s",
                  (_FIRST_DELIVERY_ID,)).fetchone():
        return  # already seeded earlier this session; the table outlives seed()'s own rollback

    from diffox.service.queue import MAX_ATTEMPTS  # noqa: PLC0415

    def _pr_body(action: str, repo: str, number: int, sha: str) -> bytes:
        return json.dumps({
            "action": action, "installation": {"id": IID}, "repository": {"full_name": repo},
            "pull_request": {"number": number, "draft": False,
                              "head": {"sha": sha, "repo": {"full_name": repo}}},
            "sender": {"id": 55501234, "login": "mina"},
        }).encode("utf-8")

    def _insert(delivery_id: str, *, event: str, action: str, body: bytes, state: str,
               kind: "str | None" = None, installation_id: "int | None" = None,
               age: str = "0 seconds", claimed_age: "str | None" = None,
               attempts: int = 0, last_error: "str | None" = None,
               processed: bool = False) -> None:
        # BUILT AS TWO SQL FRAGMENTS IN PYTHON, not a `CASE WHEN %s IS NULL` in the
        # query: a bare NULL parameter feeding an `::interval` cast leaves Postgres
        # nothing to infer $8's type FROM (`IndeterminateDatatype`), where a literal
        # `NULL` in the query text needs no parameter and no inference at all.
        claimed_sql = "now() - %s::interval, 'preview-seed'" if claimed_age is not None else "NULL, NULL"
        claimed_params = (claimed_age,) if claimed_age is not None else ()
        processed_sql = "now()" if processed else "NULL"
        db.execute(
            "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
            "  signature_ok, received_at, state, claimed_at, claimed_by, attempts, "
            "  last_error, processed_at) "
            f"VALUES (%s, %s, %s, %s, %s, true, now() - %s::interval, %s, {claimed_sql}, "
            f"  %s, %s, {processed_sql})",
            (delivery_id, event, action, kind, body, age, state, *claimed_params,
             attempts, last_error))
        if installation_id is not None:
            db.execute("UPDATE webhook_deliveries SET installation_id = %s WHERE delivery_id = %s",
                      (installation_id, delivery_id))

    # 1. DONE — claimed a few seconds after receipt, released moments later, exactly as
    # `_RELEASE_DONE` leaves a row: `claimed_at`/`claimed_by` still set, one attempt.
    _insert("pv-whd-done", event="pull_request", action="opened",
           body=_pr_body("opened", "acme/api", 1490, "sha-pv-whd-done"),
           state="done", kind="review", installation_id=IID,
           age="9 minutes", claimed_age="8 minutes 40 seconds", attempts=1, processed=True)

    # 2. FAILED — `_RELEASE_FAILED` only settles `state='failed'` once `attempts >=
    # MAX_ATTEMPTS` (`queue.py`'s own gate; `test_queue.py`'s own
    # `test_a_row_that_failed_N_times_stops_being_claimed_and_says_why` pins `attempts ==
    # MAX_ATTEMPTS` on the terminal row). A row with fewer attempts is a state that writer
    # cannot produce — found by review, 2026-09-16: this read `attempts=1`, an invented
    # shape `/admin/queue`'s "Gave up lately" then rendered as a delivery that gave up
    # after one try. Received early enough for `MAX_ATTEMPTS` real tries to fit before the
    # last one: the vendor error `_dead_agent` above already uses for the one review this
    # seed marks partial, so the queue and the review page agree on what "the vendor"
    # means when something breaks.
    _insert("pv-whd-failed", event="pull_request", action="opened",
           body=_pr_body("opened", "acme/web", 96, "sha-pv-whd-failed"),
           state="failed", kind="review", installation_id=IID,
           age="45 minutes", claimed_age="3 minutes", attempts=MAX_ATTEMPTS,
           last_error="503 from the vendor", processed=True)

    # 3. STILL PENDING — never claimed, `claimed_age=None` leaves `claimed_at` NULL.
    # Backdated a few minutes, the way `_REVIEWS`' own rows are a few lines up: the STATE
    # is real (genuinely pending), only the age is chosen, for "Oldest still waiting" to
    # read a plausible few minutes rather than the seed's own runtime.
    _insert("pv-whd-pending", event="pull_request", action="opened",
           body=_pr_body("opened", "acme/mobile", 16, "sha-pv-whd-pending"),
           state="pending", kind="review", installation_id=IID, age="6 minutes")

    # 4. DUPLICATE — `acme`'s own pv-1 pull request and head SHA (`_REVIEWS` above,
    # already reviewed); settled before `_queue` runs, so `kind`/`installation_id` stay
    # NULL exactly as a real one would.
    _insert("pv-whd-duplicate", event="pull_request", action="opened",
           body=_pr_body("opened", "acme/api", 1471, "sha-pv-1"),
           state="duplicate", age="1 day", processed=True)

    # 5. NO TRIGGER — an action this service does not act on; recorded, nothing runs.
    _insert("pv-whd-notrigger", event="pull_request", action="labeled",
           body=_pr_body("labeled", "acme/infra", 8, "sha-pv-whd-notrigger"),
           state="no_trigger", age="2 days", processed=True)

    # 6. INSTALLATION RECORDED — a lifecycle event for the account the fleet already
    # knows (`remember_installation` never overwrites a live `status`).
    _insert("pv-whd-installed", event="installation", action="new_permissions_accepted",
           body=json.dumps({
               "action": "new_permissions_accepted",
               "installation": {"id": IID, "account": {"login": LOGIN, "id": 55501234,
                                                        "type": "Organization"}},
               "sender": {"id": 55501234, "login": "mina"},
           }).encode("utf-8"),
           state="installation_recorded", age="5 days", processed=True)
