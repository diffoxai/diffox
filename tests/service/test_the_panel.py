# tests/service/test_the_panel.py
"""The control surface — the only place a second installation can be let in.

WHY IT EXISTS. Onboarding an installation today is `ssh` plus
`vipuna-installations --set <id> allowed`. That is fine for the one installation this
service has ever had and it is the literal blocker to the second: a customer cannot be
admitted by a command only the operator's laptop can run.

WHAT IT IS NOT. The review is consumed in the pull request and always will be — nobody
opens a dashboard to read a code review. So this is a CONTROL surface: admit an
installation, see whether the practice is working, and change the two settings a tenant
has. Another review product, whose web app is the nearest published comparison, writes the same line into
its own product record: *"The app is the control surface, never the delivery surface."*

NO OAUTH IN THIS ROUND, DELIBERATELY. A customer login means sessions, callback, state
and cookies — the largest new piece in the idea, and a new attack surface on a box that
today accepts nothing but a signed webhook. The customer VIEW is built now and rendered
under the operator's own credentials; when a second reader arrives, a login goes in front
of the same page and nothing built here is thrown away.
"""
from __future__ import annotations

import base64
import json
import re

import pytest
from fastapi.testclient import TestClient

from diffox.service.app import create_app
from diffox.service import admin_account, panel
from diffox.service.settings import Settings
from diffox import pricing
from tests.service.priced import priced
from tests.service.test_work_on_an_own_key_is_free import _hold_a_key
from tests.service import ledger_before  # noqa: E402

TOKEN = "s3cret-admin-token"
FORM = panel.admin_form_token(TOKEN)


def _settings(*, admin_token=TOKEN):
    return Settings(database_url="postgresql:///x", webhook_secret="w",
                    app_id="1", admin_token=admin_token)


def _factory(conn):
    from contextlib import contextmanager

    @contextmanager
    def _open():
        yield conn

    return _open()


def _client(conn, *, admin_token=TOKEN):
    app = create_app(_settings(admin_token=admin_token), our_bot_id=1,
                     our_mention="@vipuna", connect=lambda: _factory(conn))
    return TestClient(app, raise_server_exceptions=False)


#: This module's own clients, one per (connection, token): `create_app` reads every shipped post from disk, and no
#: test here changes the settings an app is built with. `_client` stays a fresh build for the modules that import it.
_SHARED: dict = {}


@pytest.fixture(scope="module", autouse=True)
def _one_app_per_module():
    yield
    _SHARED.clear()


def _panel(conn, *, admin_token=TOKEN):
    key = (id(conn), admin_token)
    if key not in _SHARED:
        _SHARED[key] = _client(conn, admin_token=admin_token)
    client = _SHARED[key]
    client.cookies.clear()
    return client


def _auth(token=TOKEN):
    raw = base64.b64encode(f"admin:{token}".encode()).decode()
    return {"Authorization": f"Basic {raw}"}


def _install(db, installation_id=42, login="acme", status="pending"):
    with db.cursor() as cur:
        cur.execute("INSERT INTO installations (installation_id, account_login, status) "
                    "VALUES (%s, %s, %s)", (installation_id, login, status))


def test_WITHOUT_A_TOKEN_THE_PANEL_DOES_NOT_EXIST(db):
    """🔴 ABSENCE MEANS OFF, NOT OPEN. A control surface that appears whenever nobody
    configured a password is the shape of every accidental exposure there has ever been.
    `404`, not `401`: an unconfigured panel should not even advertise that it could be
    reached, and the deployment that has not set the variable is the DEFAULT one."""
    r = _panel(db, admin_token=None).get("/admin")

    assert r.status_code == 404, r.text
    assert "installation" not in r.text.lower()


def test_A_BLANK_TOKEN_IS_ALSO_ABSENT(db):
    """`PROOFREAD_ADMIN_TOKEN=` in a compose file is the commonest deployment mistake
    there is, and a panel guarded by the empty string is a panel guarded by nothing."""
    r = _panel(db, admin_token="").get("/admin")

    assert r.status_code == 404, r.text


def test_the_wrong_password_is_refused_and_says_nothing(db):
    _install(db)
    c = _panel(db)

    assert c.get("/admin").status_code == 401
    r = c.get("/admin", headers=_auth("not-the-token"))
    assert r.status_code == 401
    assert "acme" not in r.text, "a refusal leaked the data it refused"


def test_the_operator_sees_every_installation_and_can_admit_one(db):
    """The whole reason this exists: a pending installation becomes allowed without an
    ssh session."""
    _install(db, 42, "acme", "pending")
    c = _panel(db)

    page = c.get("/admin/installations", headers=_auth())
    assert page.status_code == 200, page.text
    assert "acme" in page.text and "pending" in page.text

    r = c.post("/admin/i/42/status", headers=_auth(),
               data={"status": "allowed", "token": FORM}, follow_redirects=False)
    assert r.status_code in (302, 303), r.text

    with db.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "allowed"


def test_AN_ARBITRARY_STATUS_NEVER_REACHES_THE_DATABASE(db):
    """`status` is read by the webhook to decide whether to review at all. A value
    outside the three it knows is not a new policy, it is a broken gate — and the column
    has no CHECK constraint to catch it."""
    _install(db, 42, "acme", "pending")
    c = _panel(db)

    r = c.post("/admin/i/42/status", headers=_auth(),
               data={"status": "allowed; DROP", "token": FORM}, follow_redirects=False)

    assert r.status_code == 400, r.text
    with db.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "pending", "an unknown status was written"


def test_A_WRITE_NEEDS_MORE_THAN_THE_BROWSERS_STORED_PASSWORD(db):
    """🔴 BASIC AUTH ALONE IS NOT ENOUGH FOR A POST. The browser attaches stored
    credentials to a cross-site form submission, so a page anywhere could blocklist a
    paying customer with one hidden form. The token travels in the form as well, which
    only the page that rendered it knows."""
    _install(db, 42, "acme", "pending")
    c = _panel(db)

    r = c.post("/admin/i/42/status", headers=_auth(),
               data={"status": "blocked"}, follow_redirects=False)

    assert r.status_code == 403, r.text
    with db.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "pending"


def test_A_GITHUB_LOGIN_IS_UNTRUSTED_TEXT(db):
    """An account name is chosen by its owner. It reaches this page from the database
    and goes into HTML, which is the one place a name becomes a program.

    ON PAGES THAT HOLD THIS ROW WHATEVER ELSE THE DATABASE HOLDS — the account's own page and Müşteriler searched for it:
    the overview names the first few accounts that wait, and a module that commits installations (`test_webhook.py`'s
    `_install`) put its own waiting rows ahead of this one (the shuffled whole-suite order, seed 5)."""
    _install(db, 42, "<script>alert(1)</script>", "pending")
    c = _panel(db)

    for path in ("/admin/i/42", "/admin/installations?status=pending&q=alert"):
        page = c.get(path, headers=_auth())
        assert page.status_code == 200, path
        assert "<script>alert(1)</script>" not in page.text, path
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text, f"{path}: the name went missing instead of being escaped"


def test_the_customer_view_shows_what_the_practice_COST_and_what_came_back(db):
    """Volume, cost, and what needs attention — the three things a leader reads back.
    `partial` is the exception column: a review that published with lenses dead."""
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
            "funnel, dollars, seconds, completed, partial, reaction_up, reaction_down) "
            "VALUES ('r1', 42, 'acme/api', 7, 'abc', '{}', 0.4823, 61.4, true, true, 8, 8)")
        # THE FINDINGS' OWN COMMENT carries the thumbs the repository table counts (since 2026-10-08); the summary's
        # 8 and 8 above are another population and must not be the `3 / 1` this test reads.
        cur.execute(
            "INSERT INTO findings (review_id, fingerprint, published, file, line, category, lens, severity, "
            "comment_id, reaction_up, reaction_down) "
            "VALUES ('r1', 'r1-fp', true, 'm.py', 12, 'correctness', 'logic', 'MAJOR', 7701, 3, 1)")

    # DEPOLAR (premium panels S4, Task 16): the repository's row, its model cost beside what it was billed.
    page = _panel(db).get("/admin/i/42?tab=repos", headers=_auth())

    assert page.status_code == 200, page.text
    row = page.text.split('<td class="td-pr">acme/api', 1)[1].split("</tr>", 1)[0]
    assert "$0.48" in row, "the cost is not on the page"
    # THE ACCOUNT'S REVIEWS LIST (premium panels S4, Task 13; `admin_reviews.review_line`): the model cost in cents in its
    # cell, the exact figure on its tooltip; how long the review took is the review's own page's.
    reviews = _panel(db).get("/admin/i/42?tab=reviews", headers=_auth()).text
    assert 'data-tip="$0.4823">$0.48</span>' in reviews, "cents in the cell, the exact cost on its tooltip"
    assert "1m 01s" in _panel(db).get("/admin/i/42/r/r1", headers=_auth()).text, \
        "the duration is not on the page, in a person's units"
    # `👍 3 · 👎 1` AND NOT `3` — a bare digit is in the markup of every page ever rendered,
    # so asserting one would pass against a view that prints no thumbs at all. On the row's line 2 (Task 16), each thumb
    # bound to its count by a no-break space.
    assert "👍\u00a03 · 👎\u00a01" in row, "the thumbs are not on the page"
    # `partial` IS THE FIGURE STRIP'S, which opens the tab; the repository table above is
    # its own view. Both still exist, on the two pages that own them.
    summary = _panel(db).get("/admin/i/42", headers=_auth()).text
    assert '<span class="pill pill-attn">1 partial</span>' in summary, "a review that published with lenses dead looks clean"


def test_the_panel_shows_the_cost_and_no_charge(db):
    """Task 4: the operator's reviews list is the one surface that keeps showing what a review COST — beside what it was
    CHARGED until nothing was charged (cleanup 8d of the own-key program). Settled through the real path
    (`records.settle_price`), not columns written by hand. Özet draws neither the charge nor the multiplier since step 6 of
    the own-key program (PR 4)."""

    _install(db, 7, "acme", "allowed")
    ledger_before.credit(db, 7, "5")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES ('r-margin-1', 7, 'acme/api', 9, 'sha-margin-1', '{}')")
    priced(db, 'r-margin-1', 0.045, seconds=3)

    overview = _panel(db).get("/admin/i/7", headers=_auth()).text
    assert '<span class="m-label">Model cost</span>' in overview, "floor: Özet drew its figures"
    assert '<span class="m-label">Multiplier</span>' not in overview and '<span class="m-label">Billed</span>' not in overview
    reviews = _panel(db).get("/admin/i/7?tab=reviews", headers=_auth()).text
    assert 'data-tip="$0.0450">' in reviews             # cost, operator only, on the row
    assert "Billed" not in reviews and "$0.00" not in reviews, "no charge beside it, not even a zero"


def test_the_admin_CSV_still_carries_the_cost(db):
    """Fix, post-review: the console's export was made to drop `dollars` via
    `reviews_csv(..., for_customer=True)`; the operator's own export must keep reading
    `dollars` unchanged — the default `for_customer=False`. (`charged_usd` and `price_version` stood beside it until
    nothing was charged: cleanup 8d of the own-key program.)"""
    _install(db, 7, "acme", "allowed")
    ledger_before.credit(db, 7, "5")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES ('r-csv-1', 7, 'acme/api', 9, 'sha-csv-1', '{}')")
    priced(db, 'r-csv-1', 0.045, seconds=3)

    csv_text = _panel(db).get("/admin/i/7/reviews.csv", headers=_auth()).text
    header = csv_text.splitlines()[0]
    assert "dollars" in header and "charged_usd" not in header and "price_version" not in header
    assert "0.045" in csv_text          # the cost, present for the operator


def test_the_operator_review_page_shows_cost_by_stage(db):
    """Task 3: the review page gains a per-stage breakdown — stage, calls, $, share of
    the total, and an `unpriced` flag for a stage that ran and could not be priced.
    Built through the real `Bill`/`records.settle_price` path (CLAUDE.md's fixture
    rule), not a hand-written `usage` dict.

    It was the positive control of the customer's review page, which seeded the identical bill and asserted none of
    this reached the customer, until that page left with the console this server drew (2026-12-11)."""
    from diffox.service import records
    from diffox.service.bill import Bill

    _install(db, 7, "acme", "allowed")
    ledger_before.credit(db, 7, "5")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES ('r-stage-1', 7, 'acme/api', 9, 'sha-stage-1', '{}')")
    records.complete(db, "r-stage-1", {"dollars": 0.043, "seconds": 3})
    bill = Bill()
    bill.add("engine", 0.043, 20)
    bill.add("translation", 0.0143, 1)
    bill.add("titles", None, 1)  # ran, could not be priced
    records.settle_price(db, "r-stage-1", bill, book=pricing.NORMAL)

    page = _panel(db).get("/admin/i/7/r/r-stage-1", headers=_auth()).text

    assert "Cost by stage" in page
    assert "engine" in page and "translation" in page and "titles" in page
    assert "$0.0430" in page or "$0.043" in page
    assert "$0.0143" in page or "$0.014" in page
    assert "unpriced" in page, "the null-priced titles stage is not shown as free"


def test_the_review_page_says_NO_BREAKDOWN_for_a_row_from_BEFORE_this_change(db):
    """A review priced before `usage.stages` existed carries `dollars` (engine-only) and
    nothing under `usage`. The table must say so rather than rendering an engine-only
    split as if it were the whole review's breakdown."""
    _install(db, 7, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
            "  dollars, completed) "
            "VALUES ('r-legacy-1', 7, 'acme/api', 9, 'sha-legacy-1', '{}', 0.30, true)")

    page = _panel(db).get("/admin/i/7/r/r-legacy-1", headers=_auth()).text

    assert "No breakdown recorded" in page


def test_the_installation_page_shows_a_30_day_stage_breakdown_and_the_paddle_fee(db):
    """Task 3: the installation page gains the same stage breakdown, windowed, beside
    charged and margin, plus a Paddle-fee KPI read from `payments.raw` — never
    estimated."""
    from diffox.service import records
    from diffox.service.bill import Bill

    _install(db, 7, "acme", "allowed")
    ledger_before.credit(db, 7, "5")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES ('r-stage-2', 7, 'acme/api', 9, 'sha-stage-2', '{}')")
    records.complete(db, "r-stage-2", {"dollars": 0.043, "seconds": 3})
    bill = Bill()
    bill.add("engine", 0.043, 20)
    bill.add("translation", 0.0143, 1)
    records.settle_price(db, "r-stage-2", bill, book=pricing.NORMAL)
    # THE `raw` THE WEBHOOK KEPT on a credited payment (`paddle._credited_raw` until cleanup 8c of the own-key program
    # took Paddle away): the transaction id and Paddle's `details.totals`, its fee in cents.
    from tests.service import paid_before
    paid_before.checkout(db, transaction_id="txn_fee_panel", installation_id=7, amount_usd="25.00", status="credited",
                         raw={"transaction_id": "txn_fee_panel", "totals": {"total": "2500", "fee": "175"}})

    page = _panel(db).get("/admin/i/7?tab=overview&view=stages", headers=_auth()).text
    balance_page = _panel(db).get("/admin/i/7?tab=balance", headers=_auth()).text

    assert "Cost by stage" in page
    assert "engine" in page and "translation" in page
    # BAKİYE'S "ÖDEMELER" SAYS IT NOW (premium panels S4, Task 15): Paddle's reported fee is the card's foot, over its window.
    assert f"Paddle fee, last {admin_account.FEE_DAYS} days: $1.75" in balance_page.split('id="mst-h-pay"', 1)[1]


def test_the_installation_page_says_NO_FEE_RECORDED_when_there_is_none(db):
    """A STATEMENT ABOUT OUR RECORD, NOT A CLAIM ABOUT PADDLE. `paddle_fees` answers
    `None` for three different facts — no credited payment in the window, a credited row
    whose `raw` never kept the totals, and a payment Paddle genuinely charged no fee on —
    and the panel can only report the first thing they have in common."""
    _install(db, 7, "acme", "allowed")

    page = _panel(db).get("/admin/i/7?tab=balance", headers=_auth()).text.split('id="mst-h-pay"', 1)[1]

    assert f"Paddle fee, last {admin_account.FEE_DAYS} days: none recorded" in page
    assert "Paddle did not report a fee" not in page, (
        "we cannot say what Paddle reported; we can only say what we recorded")


def test_the_fee_note_names_the_WINDOW_THE_FIGURE_WAS_TAKEN_OVER(db):
    """The figure is summed over one window and the note names that window: it used to say "the last 30d" whatever the
    range was — a denominator beside a number it was not computed over. Since premium panels S4, Task 15 the window is
    Bakiye's own (`admin_account.FEE_DAYS`): the tab draws no period, so an address's `days` moves neither the figure nor
    its note. The payment is dated ten days back — inside that window, outside a seven-day one — so a figure summed over
    the address's `days=7` would read "none recorded" and fail here."""
    from tests.service import paid_before
    _install(db, 7, "acme", "allowed")
    paid_before.checkout(db, transaction_id="txn_fee_days", installation_id=7, amount_usd="25.00", status="credited",
                         raw={"transaction_id": "txn_fee_days", "totals": {"total": "2500", "fee": "175"}})
    db.execute("UPDATE payments SET created_at = now() - interval '10 days' WHERE transaction_id = 'txn_fee_days'")
    assert 7 < 10 < admin_account.FEE_DAYS, "fixture: the payment is inside the tab's window and outside the address's"

    foot = _panel(db).get("/admin/i/7?tab=balance&days=7", headers=_auth()).text.split('id="mst-h-pay"', 1)[1]

    assert f"Paddle fee, last {admin_account.FEE_DAYS} days: $1.75" in foot
    assert "last 7 days" not in foot


def test_the_installation_page_shows_a_DASH_for_a_stage_no_review_could_price(db):
    """Fix round 1: `metrics.cost_by_stage` used to sum an all-unpriced stage's dollars
    to a literal `$0.00` via `coalesce(sum(...), 0)`; the panel must print `—`, never
    `$0.00`/`0%`, and the other stage's share must be computed over priced dollars only
    (not diluted by a phantom `$0.00` row)."""
    from diffox.service import records
    from diffox.service.bill import Bill

    _install(db, 7, "acme", "allowed")
    ledger_before.credit(db, 7, "5")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES ('r-stage-4', 7, 'acme/api', 9, 'sha-stage-4', '{}')")
    records.complete(db, "r-stage-4", {"dollars": 0.05, "seconds": 3})
    bill = Bill()
    bill.add("engine", 0.05, 10)
    bill.add("titles", None, 1)  # the only occurrence of "titles" in the window
    records.settle_price(db, "r-stage-4", bill, book=pricing.NORMAL)

    # ÖZET'S "AŞAMAYA GÖRE MALİYET" (premium panels S4, Task 13), where the old stages view's table went: a stage's key
    # rides its word's tooltip.
    page = _panel(db).get("/admin/i/7", headers=_auth()).text

    stage_card = page.split('aria-labelledby="mst-h-stages"', 1)[1].split("</section>", 1)[0]
    assert "$0.00" not in stage_card, "an unpriced stage must never read as a measured zero"
    titles_row = stage_card.split('<span tabindex="0" data-tip="titles">', 1)[1].split("</tr>", 1)[0]
    assert titles_row.count(">—<") >= 2, ("titles' $ and % of total must both be a dash: "
                                          + titles_row)
    # `engine` is the ONLY priced stage, so its share of the (priced-only) total is 100%,
    # never diluted by titles' phantom $0.00 — the mutation `coalesce(..., 0)` reinstates
    # would instead print engine's share against a total that wrongly includes $0.00.
    engine_row = stage_card.split('<span tabindex="0" data-tip="engine">', 1)[1].split("</tr>", 1)[0]
    assert "100%" in engine_row


def test_a_review_whose_price_could_not_be_read_is_NOT_shown_as_free():
    """🔴 `None` IS NOT `$0.0000`, in the one field an operator would use to price the
    product. `dollars` is null whenever a client could not price its own calls, and a
    zero there says the review was free — the absent-measurement-as-value defect, on the
    page built to answer "what is this costing me".

    Asserted on the renderer directly: the question is what the column PRINTS, and a
    round trip through the database would only prove psycopg returns None.
    """
    from diffox.service import panel

    assert panel._money(None) == "—"
    assert panel._money(0) == "$0.00", "a measured zero must still read as a number"
    assert panel._duration(None) == "—"


def test_the_language_a_TENANT_chose_can_be_changed_from_the_panel(db):
    """`lang` is a column on the installation, and the operator can set it for a customer
    from this page as the customer can from the console."""
    _install(db, 42, "acme", "allowed")
    c = _panel(db)

    r = c.post("/admin/i/42/settings", headers=_auth(),
               data={"lang": "tr", "token": FORM},
               follow_redirects=False)
    assert r.status_code in (302, 303), r.text

    with db.cursor() as cur:
        cur.execute("SELECT lang FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "tr"


def test_AN_INSTALLATION_THAT_DOES_NOT_EXIST_IS_A_404_AND_NOT_A_CRASH(db):
    r = _panel(db).get("/admin/i/999", headers=_auth())

    assert r.status_code == 404, r.text


def test_the_webhook_still_answers_with_the_panel_mounted(db):
    """The panel is mounted onto the same app the webhook lives on. A new route that
    shadowed or broke `/webhook` would take production down to add a page."""
    r = _panel(db).post("/webhook", content=b"{}")

    assert r.status_code != 404, "the webhook route went missing"


def test_a_WRONG_form_token_is_refused_and_not_merely_a_missing_one(db):
    """🔴 FOUND BY MUTATION, NOT BY READING. Dropping `compare_digest` from the write
    guard and keeping only `form_token is None` left every test green: they all submitted
    NOTHING, so presence alone caught them. A forged page does not omit the field — it
    guesses it, and a guard that accepts any string is a guard that accepts the guess.
    """
    _install(db, 42, "acme", "pending")

    r = _panel(db).post("/admin/i/42/status", headers=_auth(),
                         data={"status": "blocked", "token": "guessed"},
                         follow_redirects=False)

    assert r.status_code == 403, r.text
    with db.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "pending"


def test_the_password_door_s_forms_carry_a_DERIVED_token_and_never_the_password(db):
    """Every admin page printed `DIFFOX_ADMIN_TOKEN` itself into a hidden input — the
    long-lived operator secret in the HTML of every page, every saved copy, every proxy
    log (dev @ adf67234, `panel.py:448`). The form needs a value only an authenticated page
    can know; a one-way derivation is that value, and the password is not."""
    _install(db, 6, "acme", "pending")

    page = _panel(db).get("/admin/i/6", headers=_auth()).text
    assert TOKEN not in page
    assert panel.admin_form_token(TOKEN) in page


def test_the_password_itself_is_REFUSED_as_a_form_token(db):
    """The derivation replaces the password everywhere a form token is checked, so the
    password itself must stop working as one — a guard that still took `TOKEN` on trust
    would make the derivation decorative."""
    _install(db, 5, "acme", "pending")

    r = _panel(db).post("/admin/i/5/status", headers=_auth(),
                         data={"status": "allowed", "token": TOKEN}, follow_redirects=False)

    assert r.status_code == 403, r.text


def test_the_refusal_asks_the_BROWSER_to_authenticate_and_renders_nothing(db):
    """Two halves of one response, and mutation kept both honest.

    `WWW-Authenticate` is what turns a 401 into a password prompt; without it the
    operator gets a blank screen and no way in — the panel would be unreachable by the
    one person it is for. And the body stays EMPTY: a refusal that renders a page has
    refused nothing, which a test asserting only "the login is absent" would not notice
    if the page said anything else.
    """
    _install(db, 42, "acme", "pending")

    r = _panel(db).get("/admin")

    assert r.status_code == 401
    assert r.headers.get("WWW-Authenticate", "").lower().startswith("basic")
    assert r.text == "", f"the refusal rendered a body: {r.text!r}"


def test_THE_LINKS_SURVIVE_A_PROXY_THAT_STRIPS_A_PREFIX(db):
    """🔴 CAUGHT ON THE BOX BEFORE SHIPPING, AND ONLY VISIBLE THERE. Caddy serves this
    service under `handle_path /vipuna/*`, which STRIPS the prefix: the app sees `/admin`
    and the browser is at `/vipuna/admin`. An absolute `href="/admin/i/42"` therefore
    leaves the handler entirely and lands on whatever else that domain serves — every
    link and every form dead, with a green suite and a page that renders perfectly.

    The proxy is the only thing that knows the prefix it removed, so it says so. Absent —
    a direct request, or a proxy that strips nothing — the base is empty and the links
    are what they were.

    A PAUSED ACCOUNT, so the list draws a form (premium panels S4, Task 10: its Yeniden başlat).
    """
    _install(db, 42, "acme", "blocked")
    c = _panel(db)

    page = c.get("/admin/installations", headers={**_auth(), "X-Forwarded-Prefix": "/vipuna"})

    assert 'href="/vipuna/admin/i/42"' in page.text, page.text[-600:]
    assert 'action="/vipuna/admin/i/42/status"' in page.text
    assert 'href="/admin/i/42"' not in page.text, "an unprefixed link survived"

    one = c.get("/admin/i/42?tab=settings", headers={**_auth(), "X-Forwarded-Prefix": "/vipuna/"})
    assert 'href="/vipuna/admin"' in one.text, "the way back is broken"
    assert 'action="/vipuna/admin/i/42/settings"' in one.text
    assert "//admin" not in one.text, "a trailing slash doubled the separator"


def test_a_write_REDIRECTS_back_through_the_proxy_too(db):
    """The 303 is a URL the browser follows, so it needs the prefix as much as a link."""
    _install(db, 42, "acme", "pending")

    r = _panel(db).post("/admin/i/42/status",
                         headers={**_auth(), "X-Forwarded-Prefix": "/vipuna"},
                         data={"status": "allowed", "token": FORM},
                         follow_redirects=False)

    assert r.headers["location"] == "/vipuna/admin", r.headers


def test_WITHOUT_the_header_nothing_is_prefixed(db):
    """The default deployment, and every test above, reaches the app directly."""
    _install(db, 42, "acme", "allowed")

    page = _panel(db).get("/admin/installations", headers=_auth())

    assert 'href="/admin/i/42"' in page.text


def test_a_review_that_ENDED_EARLY_is_not_shown_as_running(db):
    """🔴 THE ROW LEARNED TO SAY WHY AND THE PAGE MUST READ IT. `records.settle` writes
    `funnel.settled` at the three early returns that end a review before the engine ever
    runs. Without this branch the panel keeps rendering all of them as `running` — the
    record fixed and the surface still lying, which is the same defect one layer up.

    Measured in production 2026-08-30: 6.7% of rows, every one of them an early exit
    (`engine_runs` zero for each), all displayed as in flight.
    """
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        for rid, funnel in (("r-run", '{"queued": true}'),
                            ("r-paused", '{"queued": true, "settled": "paused"}'),
                            ("r-capped", '{"queued": true, "settled": "capped"}')):
            cur.execute(
                "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
                "funnel, completed) VALUES (%s, 42, 'acme/api', 7, %s, %s, false)",
                (rid, rid, funnel))

    page = _panel(db).get("/admin/i/42?tab=reviews", headers=_auth()).text

    assert "paused" in page, page[-700:]
    assert "capped" in page
    # AND THE ONE THAT REALLY IS RUNNING STILL SAYS SO — without this the branch could
    # satisfy the two assertions above by calling everything settled.
    assert "running" in page


def test_a_settlement_the_page_does_not_know_is_shown_and_not_swallowed(db):
    """`SETTLEMENTS` may grow. A page that rendered only the words it was written for
    would turn a new ending back into silence — the defect this whole change closes."""
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
            "funnel, completed) VALUES ('r-x', 42, 'acme/api', 7, 'x', "
            "'{\"queued\": true, \"settled\": \"something_new\"}', false)")

    page = _panel(db).get("/admin/i/42?tab=reviews", headers=_auth()).text

    assert "something_new" in page, page[-700:]


#: File-unique, for `test_admission_releases_what_waited`'s reason.
_WD = "panel-waiting-"


def _waiting(db, delivery_id, installation=42, pr=7):
    """`action` and `draft` are written because every real body carries them and
    `records.release_waiting` asks `webhook.route_of` about the stored body — a fixture
    without them describes a delivery GitHub never sends. `head.repo` joins them for the
    same reason since the fork gate started reading it: an absent `head.repo` reads as
    "not this repository", same as GitHub's own `null` for a deleted fork, and this
    customer's own branch would otherwise be released as a stranger's."""
    import json as _json
    body = _json.dumps({"action": "synchronize",
                        "installation": {"id": installation},
                        "repository": {"full_name": "acme/api"},
                        "pull_request": {"number": pr, "head": {"sha": "s",
                                                                 "repo": {"full_name": "acme/api"}},
                                         "draft": False}}).encode()
    with db.cursor() as cur:
        cur.execute("INSERT INTO webhook_deliveries "
                    "  (delivery_id, event, action, body, state, signature_ok) "
                    "VALUES (%s, 'pull_request', 'synchronize', %s, 'not_allowed', true)",
                    (delivery_id, body))


def test_ADMITTING_an_installation_that_stores_its_key_releases_what_was_waiting(db):
    """🔴 THE PANEL'S ONE JOB. Before this, `allowed` ran a single UPDATE on
    `installations` and the deliveries refused while the customer waited stayed terminal
    forever — `not_allowed` had a writer and no reader. The stranger's first pull request
    was never reviewed, on either side of the admission.

    THE KEY IS IN THE FIXTURE BECAUSE THE KEY IS THE CONDITION (step 6 of the own-key program): an account with no key of its
    own holds what waited until it stores one (`records.held_back`), the half
    `tests/service/test_one_gate_holds_keyless_work.py` asserts.
    """
    _install(db, 42, "acme", "pending")
    _hold_a_key(db, 42)
    _waiting(db, _WD + "1", pr=7)
    _waiting(db, _WD + "2", pr=9)
    c = _panel(db)

    c.post("/admin/i/42/status", headers=_auth(),
           data={"status": "allowed", "token": FORM}, follow_redirects=False)

    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM webhook_deliveries "
                    "WHERE state = 'pending' AND delivery_id LIKE %s", (_WD + "%",))
        assert cur.fetchone()[0] == 2, "admission released nothing that was waiting"


def test_BLOCKING_an_installation_releases_nothing(db):
    """The direction matters. `blocked` and `pending` are refusals; only `allowed` opens
    the door, and a release on the wrong transition would review a repository somebody
    just shut off."""
    _install(db, 42, "acme", "allowed")
    _waiting(db, _WD + "1")
    c = _panel(db)

    c.post("/admin/i/42/status", headers=_auth(),
           data={"status": "blocked", "token": FORM}, follow_redirects=False)

    with db.cursor() as cur:
        cur.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s",
                    (_WD + "1",))
        assert cur.fetchone()[0] == "not_allowed"


def test_the_page_says_HOW_MANY_are_waiting(db):
    """🔴 AN ARRIVAL BELL, OR THE GATE IS WHERE A CUSTOMER GOES TO DIE. Nothing tells the
    operator a stranger installed — no mail, no post, one stderr line in a journal on our
    box. A pending row that renders as `0 reviews · last: never` is indistinguishable from
    a quiet repository, so there is no reason to open the page at all.

    The count is what makes it worth opening.
    """
    _install(db, 42, "acme", "pending")
    _waiting(db, _WD + "1", pr=7)
    _waiting(db, _WD + "2", pr=9)

    page = _panel(db).get("/admin/installations", headers=_auth()).text

    # ON THE WAITING ROW'S SECOND LINE (premium panels S4, Task 10).
    row = page.split('<tr data-href="/admin/i/42"', 1)[1].split("</tr>", 1)[0]
    assert "2 pull requests waiting" in row, row


def test_an_installation_with_NOTHING_waiting_says_nothing(db):
    """The positive control: a count that appeared on every row would be no signal."""
    _install(db, 42, "acme", "allowed")

    page = _panel(db).get("/admin/installations", headers=_auth()).text

    # 🔴 SCOPED TO THIS INSTALLATION'S ROW. The page lists EVERY installation, so
    # `"waiting" not in page` was an assertion about whatever other test files had
    # committed — it passed or failed on the shuffled file order.
    row = page.split('<tr data-href="/admin/i/42"', 1)[1].split("</tr>", 1)[0]
    assert "waiting" not in row and "Approve" not in row, row


def _review_row(db, rid="r-1", *, usage=None, findings=0, published=0, repo="acme/api"):
    import json as _json
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
            "funnel, usage, dollars, seconds, completed) "
            "VALUES (%s, 42, %s, 7, %s, '{}', %s, 0.4, 30, true)",
            (rid, repo, rid, _json.dumps(usage) if usage else None))
        for i in range(findings):
            # THE REAL COLUMNS. `findings` has no `finding` jsonb — the row IS the
            # finding, flattened, and a fixture that invented a column would agree with
            # nothing.
            cur.execute(
                "INSERT INTO findings (review_id, fingerprint, published, file, line, "
                "category, lens, severity) "
                "VALUES (%s, %s, %s, 'm.py', 12, 'correctness', 'logic', 'MAJOR')",
                (rid, f"{rid}-{i:06d}0000", i < published))


def test_a_review_that_lost_a_LENS_says_which_one_on_the_page(db):
    """🔴 THE OTHER HALF OF A PROMISE MADE WHEN THE COMMENT LOST IT. The vendor's error
    body was cut from the customer's pull request on the argument that it is operator
    information and already lives in `reviews.usage` — true, and it lived there and
    nowhere a person looks. This is where a person looks.

    Measured in production: 1.6% of reviews carry a dead lens, and every one of them
    rendered here as an ordinary `ok`.
    """
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-1", usage={"lens_failures": [
        ["Security (security)", "ServerError: 503 UNAVAILABLE. {'error': ...}"]]})

    # THE REVIEW'S OWN PAGE NAMES IT (`admin_reviews.dead_agents`): the list's row left the agents that did not run to it
    # (premium panels S4, Task 13; map-customer-a D7), and its vendor's reason is on the agent's tooltip (Task 14).
    page = _panel(db).get("/admin/i/42/r/r-1", headers=_auth()).text

    assert "Security" in page, page[-800:]
    dead = page.split('aria-labelledby="opi-h-dead"', 1)[1].split("</section>", 1)[0]
    assert re.search(r'data-tip="[^"]*503[^"]*"', dead), "the reason the comment no longer carries is nowhere"


def test_a_CLEAN_review_says_nothing_about_lenses(db):
    """The positive control. A column that spoke on every row would be no signal, and
    `ok` is what 98.4% of reviews are."""
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-1")

    page = _panel(db).get("/admin/i/42?tab=repos", headers=_auth()).text

    assert 'id="mst-h-repos"' in page, "positive control: Depolar drew its table"
    assert "lens" not in page.lower(), page[-800:]


def test_the_page_says_HOW_MANY_FINDINGS_a_review_produced_and_published(db):
    """🔴 THE ONE NUMBER A REVIEW IS ABOUT, AND THE PAGE DID NOT HAVE IT. Cost, duration
    and thumbs were all there; what the review actually FOUND was not — so a run that
    produced nothing and a run whose corridor cut everything rendered identically, which
    is the record-of-the-wrong-thing this project pays for most.

    Two numbers and not one: `findings` counts what was produced, `published` what
    survived selection, and the gap between them is the corridor doing its job."""
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-1", findings=7, published=3)

    page = _panel(db).get("/admin/i/42?tab=repos", headers=_auth()).text
    row = page.split('<td class="td-pr">acme/api', 1)[1].split("</tr>", 1)[0]

    assert '<span class="sh" aria-hidden="true">3 / 7</span>' in row, row


def test_the_operators_repository_table_draws_a_dash_for_thumbs_no_scan_has_read(db):
    """`up`/`down` are the findings' own thumbs (2026-10-08) and `None` where no comment was scanned: the table
    prints a dash for that, never `0 / 0` — which is a scanned comment nobody reacted to."""
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-unscanned", findings=1, published=1)
    page = _panel(db).get("/admin/i/42?tab=repos", headers=_auth()).text
    # SCOPED TO THE ROW (Depolar, premium panels S4, Task 16): its line 2 carries the thumbs.
    row = page.split('<td class="td-pr">acme/api', 1)[1].split("</tr>", 1)[0]
    assert "👍\u00a0— · 👎\u00a0—" in row and "👍\u00a00" not in row, row


def test_a_review_that_found_NOTHING_is_told_apart_from_one_that_published_nothing(db):
    """The distinction the two numbers exist for."""
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-none", findings=0, published=0)
    _review_row(db, "r-cut", findings=5, published=0)

    # ONE ROW PER REVIEW, on the reviews list: the repository table sums both into one `0 / 5`. The row's pair is what it
    # wrote and what it held (`kit.pair(published, found − published)`, premium panels S4, Task 13).
    page = _panel(db).get("/admin/i/42?tab=reviews", headers=_auth()).text

    def pair(rid: str) -> tuple:
        row = page.split(f'<tr data-href="/admin/i/42/r/{rid}">', 1)[1].split("</tr>", 1)[0]
        return re.search(r'<b>(\d+)</b><span class="sep">/</span><span class="held">(\d+)</span>', row).groups()

    assert pair("r-cut") == ("0", "5"), page[-900:]
    assert pair("r-none") == ("0", "0")


def test_a_language_the_product_does_not_speak_is_refused_by_the_panel_too(db):
    """The console goes through `records.update_installation_settings`, which refuses a
    `lang` outside `LANGS`; the panel wrote the form's value raw. `i18n.for_tenant` then
    resolves an unknown code to the DEFAULT — Turkish — so one stale or hand-made POST
    of `lang=english` sent every review of an English-speaking customer out in Turkish,
    the defect `for_tenant`'s own docstring records as having shipped once already."""
    _install(db, 42, "acme", "allowed")
    c = _panel(db)
    r = c.post("/admin/i/42/settings", headers=_auth(), data={"lang": "english", "token": FORM},
               follow_redirects=False)
    assert r.status_code == 400, r.status_code
    with db.cursor() as cur:
        cur.execute("SELECT lang FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] is None, "a refused value still landed"
    # positive control: a language the product speaks is still accepted
    r = c.post("/admin/i/42/settings", headers=_auth(), data={"lang": "en", "token": FORM},
               follow_redirects=False)
    assert r.status_code in (302, 303), r.text


# --- the ceilings an operator can set -----------------------------------------------

def _caps(db, installation_id=42):
    with db.cursor() as cur:
        cur.execute("SELECT daily_review_cap, weekly_review_cap FROM installations "
                    "WHERE installation_id = %s", (installation_id,))
        return cur.fetchone()


def _plan(db, *, daily=None, weekly=None, installation_id=42):
    with db.cursor() as cur:
        cur.execute("UPDATE installations SET daily_review_cap = %s, "
                    "weekly_review_cap = %s WHERE installation_id = %s",
                    (daily, weekly, installation_id))


def test_the_page_shows_the_ceiling_AND_what_has_been_spent_against_it(db):
    """Half an answer sends the operator to a second window. "daily cap 2" does not say
    whether that is why nothing is running; "2 spent today" is the other half."""
    _install(db, 42, "acme", "allowed")
    _plan(db, daily=2)
    with db.cursor() as cur:
        for i in range(2):
            cur.execute("INSERT INTO engine_runs (review_id, installation_id) "
                        "VALUES (%s, 42)", (f"r{i}",))

    page = _panel(db).get("/admin/i/42?tab=settings", headers=_auth()).text

    # THE CEILING IS THE CONSOLE'S ROW (`console_settings.limits_rows`, premium panels S4, Task 18): its box holds the stored
    # number and its help says how many reviews ran today against it — the other half of the answer.
    assert re.search(r'name="daily_review_cap" id="cap-day"[^>]*value="2"', page), page
    assert "2 reviews ran today." in page, page
    assert "1 review ran today." not in page, "control: the count is the page's, not a constant"


def test_an_EMPTY_daily_ceiling_says_it_follows_the_deployment(db):
    """NULL is not the number — it is "has not chosen", and the page has to say which,
    or an operator reading `50` cannot tell whether this customer is ON 50."""
    _install(db, 42, "acme", "allowed")

    page = _panel(db).get("/admin/i/42?tab=settings", headers=_auth()).text

    # THE DEPLOYMENT'S OWN NUMBER, derived from the setting the page was mounted with (it used to be a typed "50", which a
    # page printing 500 satisfied as a prefix): the blank box's placeholder and the sentence under the label.
    n = _settings().daily_review_cap
    assert re.search(rf'id="cap-day" value=""[^>]*placeholder="{n}"', page), page
    assert f"Leave it blank and the default applies: {n} reviews a day." in page, page
    # AND THE WEEK IS NOT THE SAME SENTENCE. There is no deployment-wide weekly default,
    # so a blank week is no ceiling at all rather than an inherited one.
    assert "Leave it blank and there is no weekly limit." in page, page


def test_setting_a_plan_writes_BOTH_columns(db):
    _install(db, 42, "acme", "allowed")

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"lang": "",
                               "daily_review_cap": "9", "weekly_review_cap": "20",
                               "token": FORM}, follow_redirects=False)

    assert r.status_code in (302, 303), r.text
    assert _caps(db) == (9, 20)


def test_an_EMPTY_box_CLEARS_the_ceiling(db):
    """The third state has to be reachable from the form, or a ceiling once set can never
    be taken off — and an operator would reach for `0`, which is refused."""
    _install(db, 42, "acme", "allowed")
    _plan(db, daily=9, weekly=20)

    _panel(db).post("/admin/i/42/settings", headers=_auth(),
                     data={"lang": "", "daily_review_cap": "",
                           "weekly_review_cap": "", "token": FORM},
                     follow_redirects=False)

    assert _caps(db) == (None, None)


def test_a_field_the_caller_NEVER_SENT_leaves_the_plan_alone(db):
    """🔴 ABSENT IS NOT EMPTY, AND `form.get(name, "")` CANNOT TELL THEM APART.

    A partial POST — a script, a `curl`, this file's own older settings test which sends
    `lang` and nothing else — would silently wipe a paying customer's ceilings on its way
    past. The browser never produces this case, which is exactly why nothing would have
    caught it: both boxes are always in the rendered form.
    """
    _install(db, 42, "acme", "allowed")
    _plan(db, daily=9, weekly=20)

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"lang": "tr", "token": FORM},
                         follow_redirects=False)

    assert r.status_code in (302, 303), r.text
    assert _caps(db) == (9, 20), "a POST that never mentioned the caps cleared them"


def test_ZERO_is_refused_and_the_plan_is_not_touched(db):
    """`0` reads as "never review this installation", which `status = 'blocked'` already
    says. A second way to say one thing is a second authority, and they drift.

    NOTHING IS WRITTEN: a 400 that had already saved `lang` would leave the operator
    looking at a form that half-applied."""
    _install(db, 42, "acme", "allowed")
    _plan(db, daily=9)

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"lang": "tr",
                               "daily_review_cap": "0", "token": FORM},
                         follow_redirects=False)

    assert r.status_code == 400, r.text
    assert _caps(db) == (9, None)
    with db.cursor() as cur:
        cur.execute("SELECT lang FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] is None, "a refused POST wrote the other half anyway"


def test_a_ceiling_that_is_not_a_NUMBER_is_a_400_and_not_a_500(db):
    """The CHECK would answer this with a rolled-back transaction and a 500 that names a
    constraint — a message about Postgres instead of about the box the operator typed in.
    `_credit` one handler up refuses its own field for the same reason."""
    _install(db, 42, "acme", "allowed")

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"lang": "",
                               "daily_review_cap": "elli", "token": FORM},
                         follow_redirects=False)

    assert r.status_code == 400, r.text


def test_a_CEILING_ONLY_post_does_not_clear_the_language(db):
    """🔴 CONFIRMED BY RUNNING IT, BY THIS REPOSITORY'S OWN AUDIT.

    The `in` guard was added for the two ceiling boxes and the paragraph announcing it
    sits eight lines above `lang`/`summary_mode`, which went on being read with
    `form.get(name, "")`. The ceiling boxes are exactly what makes this POST shape
    natural — a script that sets a plan and nothing else — and it answered 303 while
    leaving `lang=NULL, summary_mode=NULL`. Every review for that customer then went out
    in the deployment's language, with nothing recorded to say a setting had been cleared.

    The branch's own new test covered only the mirror case (a POST naming lang and not
    the caps), so the suite was green over a live data loss.
    """
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute("UPDATE installations SET lang = 'tr' WHERE installation_id = 42")

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"daily_review_cap": "9", "token": FORM},
                         follow_redirects=False)

    assert r.status_code in (302, 303), r.text
    with db.cursor() as cur:
        cur.execute("SELECT lang, daily_review_cap FROM installations "
                    "WHERE installation_id = 42")
        assert cur.fetchone() == ("tr", 9)


def test_a_post_that_NAMES_NOTHING_changes_nothing_and_is_not_a_404(db):
    """Now that every column is behind `in`, "named nothing" is reachable — and
    `UPDATE ... SET` with an empty list is a syntax error, so the handler has to read it
    as "leave all of it alone" rather than fall into a 500 or report the row missing."""
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute("UPDATE installations SET lang = 'tr' WHERE installation_id = 42")

    r = _panel(db).post("/admin/i/42/settings", headers=_auth(),
                         data={"token": FORM}, follow_redirects=False)

    assert r.status_code in (302, 303), r.text
    with db.cursor() as cur:
        cur.execute("SELECT lang FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "tr"


def test_and_a_post_that_DOES_name_them_still_writes_them(db):
    """The control. A guard that ignored the language column entirely would satisfy both
    tests above and make the language box on the panel do nothing at all."""
    _install(db, 42, "acme", "allowed")

    _panel(db).post("/admin/i/42/settings", headers=_auth(),
                     data={"lang": "tr", "token": FORM},
                     follow_redirects=False)

    with db.cursor() as cur:
        cur.execute("SELECT lang FROM installations WHERE installation_id = 42")
        assert cur.fetchone()[0] == "tr"


def _still_running(page: str) -> int:
    """The number of today's reviews still running, read back out of the page it renders on: Müşteriler's "Bugün" line
    ("{n} running", premium panels S4, Task 10; the table card's foot since the design of 2026-11-14) — İş kuyruğu
    counts the queue's own "in progress", which is another population."""
    found = re.search(r'<div class="card-foot"><span class="fact">Today: [^<]*?(\d+) running · ', page)
    assert found, f"the accounts page no longer says how many are running: {page[:400]}"
    return int(found.group(1))


def test_a_SETTLED_review_is_not_counted_as_still_running(db):
    """🔴 15 OF 224 ROWS ON THE FIRST HOSTED DAY WERE EXACTLY THIS.

    `NOT completed` counts every ending: capped, paused, moved, failed. So the health line
    an operator opens the page for reported all of them as "still running", which is the
    one thing that page exists to answer. `_render_one` reads the same rows correctly 250
    lines below — `if settled: … elif not completed: running` — and this is that reading,
    applied to the number.

    🔴 MEASURED AS A DELTA, AND THE FIRST VERSION ASSERTED AN ABSOLUTE `1`. The health line
    counts every review filed TODAY, by any installation — and `tests/service/test_webhook.py`
    commits its rows, so under a shuffled file order they were already there and the
    number was never 1. CI's `randomised file order` job caught it. CLAUDE.md states the
    rule: a whole-table query is scoped to the rows the test wrote.
    """
    client = _panel(db)
    _install(db, 42, "acme", "allowed")
    before = _still_running(client.get("/admin/installations", headers=_auth()).text)

    with db.cursor() as cur:
        for i, funnel in enumerate([
                json.dumps({"queued": True}),                        # really running
                json.dumps({"queued": True, "settled": "capped"}),    # an ending
                json.dumps({"queued": True, "settled": "paused"}),    # an ending
        ]):
            cur.execute(
                "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, "
                "funnel) VALUES (%s, 42, 'acme/w', 1, %s, %s)",
                (f"rid-settled-{i}", f"sha-settled-{i}", funnel))

    after = _still_running(client.get("/admin/installations", headers=_auth()).text)

    assert after - before == 1, (
        f"three rows were added and only one is running, but the count moved by "
        f"{after - before}: settled endings are being counted as running")


def test_the_daily_box_shows_BOTH_counters_because_two_gates_count_differently(db):
    """The front door — the gate that fires FIRST — compares `daily_review_cap` against
    `reviews` rows (work ACCEPTED); the worker compares it against `engine_runs` (work
    SPENT). They diverge on every path that files a row and never invokes the engine, so a
    page showing only the second understates the number that actually caps the customer.
    """
    _install(db, 42, "acme", "allowed")
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
            " VALUES ('rid-acc', 42, 'acme/w', 1, 'sha-acc', %s)",
            (json.dumps({"queued": True}),))
        cur.execute("INSERT INTO engine_runs (review_id, installation_id) "
                    "VALUES ('rid-acc', 42)")
        cur.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha,"
                    " funnel) VALUES ('rid-cap', 42, 'acme/w', 2, 'sha-cap', %s)",
                    (json.dumps({"queued": True, "settled": "capped"}),))

    page = _panel(db).get("/admin/i/42?tab=settings", headers=_auth()).text

    # One engine run, two accepted rows — the divergence the front door gates on.
    assert "1 review ran today." in page, page
    assert "2 deliveries were accepted today." in page, page


def test_the_operator_sees_paddles_transactions_and_why_one_did_not_become_balance(db):
    """Step 4 of the customer-panel spec §8: an `orphan` or a `refused` row is the answer
    to "I paid and nothing happened", and it belongs on the operator's page."""
    from tests.service import paid_before
    _install(db, 42, "acme", "allowed")
    paid_before.paid(db, transaction_id="txn_ok", installation_id=42, amount_usd="25.00")
    paid_before.checkout(db, transaction_id="txn_eur", installation_id=42, amount_usd="20.00", currency="EUR",
                         status="refused")
    c = _panel(db)
    # BAKİYE'S "ÖDEMELER" SINCE PREMIUM PANELS S4, TASK 15 (`?tab=payments` is a 303 to it): the state in words with its
    # stored key on the pill's tooltip, the transaction id on its line's.
    page = c.get("/admin/i/42?tab=balance", headers=_auth()).text
    paid = page.split('id="mst-h-pay"', 1)[1].split("</section>", 1)[0]
    ok = paid.split('data-tip="txn_ok"', 1)[1].split('<div class="lrow"', 1)[0]
    assert '<span class="pill pill-ok" tabindex="0" data-tip="credited">Paid</span>' in ok
    eur = paid.split('data-tip="txn_eur"', 1)[1].split('<div class="lrow"', 1)[0]
    assert 'data-tip="refused">the card was refused</span>' in eur and "20.00 EUR" in eur, eur


def test_payments_for_is_newest_first_and_scoped_to_the_installation(db):
    from diffox.service import records
    from tests.service import paid_before
    _install(db, 42, "acme", "allowed")
    _install(db, 43, "other", "allowed")
    for txn, iid in (("txn_a", 42), ("txn_b", 43), ("txn_c", 42)):
        paid_before.checkout(db, transaction_id=txn, installation_id=iid, amount_usd="5.00")
    got = [row[0] for row in records.payments_for(db, 42)]
    assert got == ["txn_c", "txn_a"]


# The repositories' daily chart and its ranked list — DELETED (premium panels S4, Task 16; spec §6.2: "the per-repository
# daily chart is replaced by the approved table").


def test_the_operator_reads_a_review_s_findings_and_downloads_the_window(db):
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-1", findings=3, published=1)
    db.execute("UPDATE findings SET file = 'lib/x.py', line = 7, severity = 'blocking', lens = 'Security' "
               "WHERE review_id = 'r-1' AND published")
    page = _panel(db).get("/admin/i/42/r/r-1", headers=_auth()).text
    # THE CONSOLE'S İNCELEME (premium panels S4, Task 14): the three findings counted in its first figure.
    proposed = page.split('<span class="m-label">Proposed</span>', 1)[1].split('<span class="fig">', 1)[1].split("<", 1)[0]
    assert "lib/x.py" in page and "Security" in page and proposed == "3"
    assert _panel(db).get("/admin/i/42/r/missing", headers=_auth()).status_code == 404
    listing = _panel(db).get("/admin/i/42?tab=reviews", headers=_auth()).text
    assert '<tr data-href="/admin/i/42/r/r-1">' in listing and '<a class="pr-link" href="/admin/i/42/r/r-1">' in listing
    csv = _panel(db).get("/admin/i/42/reviews.csv", headers=_auth())
    assert csv.status_code == 200 and csv.text.startswith("review_id,repo,pr")
    assert "r-1," in csv.text


def test_the_review_page_and_the_ledger_say_when_the_pull_request_merged(db):
    """The row reads the merge against the review's own end (`created_at + seconds`):
    a merge before the review finished is the review nobody waited for, and the ledger
    and the CSV carry the timestamp beside the review."""
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-m", findings=1, published=1)
    db.execute("UPDATE reviews SET merged_at = created_at + interval '2 hours', "
               "closed_at = created_at + interval '2 hours' WHERE review_id = 'r-m'")
    client = _panel(db)
    def pull_request(page: str) -> str:
        """The "Pull request" row of "After the review" (premium panels S4, Task 14: `admin_reviews.sections`)."""
        return page.split('<div class="sum-row"><span>Pull request</span><b>', 1)[1].split("</b></div>", 1)[0]

    def durum(page: str) -> str:
        return page.split("<dt>Status</dt><dd>", 1)[1].split("</dd>", 1)[0]

    page = client.get("/admin/i/42/r/r-m", headers=_auth()).text
    row = pull_request(page)
    assert "after the review" in row and "pill-warn" not in row, "30s review, merged 2h later"
    assert durum(page).endswith(" · merged"), "and Durum under the heading says it merged"

    db.execute("UPDATE reviews SET merged_at = created_at + interval '10 seconds' "
               "WHERE review_id = 'r-m'")
    page = client.get("/admin/i/42/r/r-m", headers=_auth()).text
    row = pull_request(page)
    assert "before the review finished" in row, "a 30s review merged 10s in"
    assert '<span class="pill pill-warn">' in row, "the review nobody waited for is marked"

    # CLOSED WITHOUT MERGING is its own answer, in the row and in Durum.
    db.execute("UPDATE reviews SET merged_at = NULL WHERE review_id = 'r-m'")
    page = client.get("/admin/i/42/r/r-m", headers=_auth()).text
    assert pull_request(page).startswith("closed · without merging · ")
    assert durum(page).endswith(" · closed without merging") and " · merged" not in durum(page)
    db.execute("UPDATE reviews SET merged_at = created_at + interval '10 seconds' WHERE review_id = 'r-m'")

    # THE MERGE IS THE REVIEW PAGE'S (above) AND THE SHEET'S: the reviews list's row left it to the review's own page
    # (premium panels S4, Task 13; map-customer-a D7). The account's "time to merge" tile left with What the agents found
    # (Task 16; decisions.md, "Depolar": dropped with its reason in the pack).
    csv = client.get("/admin/i/42/reviews.csv", headers=_auth()).text
    assert csv.splitlines()[0].endswith(",merged_at") and "+00:00" in csv.splitlines()[1]


# The breakdown's "Findings shown, by category" bars — DELETED (premium panels S4, Task 16). Depolar's foot names the
# category with the most proposed findings in words, the console's Kategoriler' set and reading.


def test_a_review_still_open_says_so_on_its_page(db):
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-o", findings=0)
    page = _panel(db).get("/admin/i/42/r/r-o", headers=_auth()).text
    assert '<div class="sum-row"><span>Pull request</span><b>open · not merged yet</b></div>' in page
    # NOTHING WAS JUDGED AT A MERGE, SO NOTHING IS SAID ABOUT IT — never "0 of 0" — and nobody is missing.
    assert "<span>Addressed</span>" not in page
    assert 'aria-labelledby="opi-h-dead"' not in page, "no agent died, and no section says so"
    figures = re.findall(r'<span class="m-label">([^<]*)</span>.*?<span class="fig">([^<]*)</span>', page, re.S)
    assert figures[:2] == [("Proposed", "0"), ("Posted on the pull request", "0")], figures
    # DURUM SAYS NOTHING ABOUT IT: the close is said when it was stamped, and two NULLs are not one.
    durum = page.split("<dt>Status</dt><dd>", 1)[1].split("</dd>", 1)[0]
    assert durum == "completed", durum


def test_the_findings_ledger_and_the_figures_carry_what_the_merge_check_found(db):
    _install(db, 42, "acme", "allowed")
    _review_row(db, "r-j", findings=2, published=1)
    db.execute("UPDATE findings SET at_merge = 'changed' WHERE review_id = 'r-j' AND published")
    db.execute("UPDATE findings SET at_merge = 'file_gone' WHERE review_id = 'r-j' AND NOT published")
    client = _panel(db)
    page = client.get("/admin/i/42/r/r-j", headers=_auth()).text
    # THE CONSOLE'S İNCELEME (premium panels S4, Task 14): the merge check's verdict rides on the posted finding's row, and
    # "After the review" counts what of the shown was addressed. A held finding's verdict is not drawn there — the console's
    # rows carry it for a posted finding only — and the held one is counted under Bekletilen.
    posted = page.split('aria-labelledby="ind-h-written"', 1)[1].split("</section>", 1)[0]
    assert ">changed</span>" in posted
    held = page.split('<span class="m-label">Held</span>', 1)[1].split('<span class="fig">', 1)[1].split("<", 1)[0]
    assert held == "1", "two found, one published"
    assert "<b>1</b> of 1 shown addressed before the merge" in page
    # THE ACCOUNT'S "addressed" TILE LEFT WITH What the agents found (premium panels S4, Task 16; decisions.md, "Depolar"):
    # the review's own page above says what of its shown findings was addressed.


#: 🔴 NOT `1`. `tests/service/test_webhook.py::test_the_ALLOWLIST_also_refuses_an_id_of_TRUE`
#: inserts installation `1` through the `db` fixture and COMMITS it (its `_install` helper
#: has to — the webhook code reads the row on its own), and `installations` is not in
#: `conftest._COMMITTED_TABLES`, so the row outlives that test. Under
#: `--shuffle-seed=34757340975` it ran first and this test's own insert hit
#: `installations_pkey`. An id no committing test uses keeps this test independent of
#: file order; the leak itself is recorded as a separate issue rather than fixed here.
_NO_PRIVACY_INSTALLATION = 90_739


def test_the_panel_offers_no_privacy_control_and_refuses_one_in_a_post(db):
    """The operator surface was the ONLY writer of `installations.privacy`. A control
    left on the page is a value a future operator sets and nothing reads. REMOVED BY
    DECISION — a design note, "one mode, never stored" — the
    five tests this replaces (private on/off, a ceiling-only POST leaving it alone, the
    choice offered, an unreadable value refused, the roster offered matching the child's)
    asserted a control that no longer exists.

    BOTH HALVES: the page must not offer it, AND the write path must not accept it —
    a POST carries anything a browser did not render, and the panel's own comment said
    a stored value the child cannot read travels all the way to a subprocess.

    `?tab=settings`: the settings forms render only there — asserting a bare `/admin/i/<id>` would pass whether or not
    the field still existed, which is a search standing in for a claim about a line, so the forms are cut out of the
    tab and checked to hold the language and the ceilings (the control) before they are checked to hold no privacy.

    THE AUTHENTICATED POST CARRIES `token`, like every other write in this file — an
    earlier version of this test omitted it, which is how the refusal it exercises ended
    up running BEFORE `_writable` (auth) instead of after: a tokenless POST got the
    writability gate's 403 before the privacy-specific 400 ever had a chance to fire, so
    the only way to make THAT test pass was to check `"privacy" in form` first, ahead of
    auth. Sending the token here lets the refusal sit where every other validation in the
    handler already does — after `_writable` — and the assertion below is what actually
    pins that position, not this one.

    AN ANONYMOUS POST — NO TOKEN, NO AUTH HEADER — MUST GET 401, NOT 400. That is the
    regression this test exists to catch: the refusal ran above `_writable` once already
    (the only way to make a tokenless guard test pass without also fixing the ordering),
    and without this assertion it can move back there silently. Mutation-verified two
    ways: reverting the refusal to run before `_writable` turns this into `400 == 401`
    (confirmed: the anonymous POST comes back 400); short-circuiting the refusal
    entirely (`if False and "privacy" in nform`) turns the AUTHENTICATED post above into
    a 200 (`resp.status_code == 400` fails, `assert 200 == 400`) — `privacy` then
    matches no known column, so the handler's own "a POST that named nothing changes
    nothing" branch redirects back to this page with 303, which `c.post` here follows
    (no `follow_redirects=False`) to the 200 this assertion actually sees.
    """
    _install(db, _NO_PRIVACY_INSTALLATION, "acme", "allowed")
    c = _panel(db)
    page = c.get(f"/admin/i/{_NO_PRIVACY_INSTALLATION}?tab=settings", headers=_auth()).text
    assert "Payments" in page or "Ödemeler" in page, "the installation page did not render"
    # SCOPED TO THE SETTINGS FORM, not the whole page: `panel.py` renders an unrelated
    # `href=".../privacy"` link elsewhere on this same page (the legal page, for a
    # stranger who reads it before installing), and a whole-page search would go red the
    # day that link reaches the balance tab for a reason that has nothing to do with the
    # control this test is about.
    settings_forms = "".join(re.findall(r'<form method="post" action="[^"]*/settings".*?</form>', page, re.DOTALL))
    assert 'name="lang"' in settings_forms and 'name="daily_review_cap"' in settings_forms, \
        "the settings forms did not render on this tab"
    assert "privacy" not in settings_forms.lower()
    resp = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings", data={"privacy": "private", "token": FORM},
                  headers=_auth())
    assert resp.status_code == 400, resp.text
    # THE ORDERING ITSELF, PINNED: no Authorization header and no session cookie, so
    # `_writable` has nothing to authenticate — this must be the 401 challenge every
    # other request to this admin-only route gets, never the 400 above.
    anon = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings", data={"privacy": "private"})
    assert anon.status_code == 401, anon.text
    # The floor that used to stand here ("Task 6 drops the column; until then it is
    # still here") asserted the column was PRESENT — a deliberate temporary marker for
    # a task that had not landed yet. Task 6 landed as a DEFERRAL instead: the column
    # outlives its readers by one release so a rollback still boots, pinned in
    # `tests/service/test_findings_are_kept.py::test_the_privacy_column_outlives_the_code_that_read_it_by_one_release`.


def test_the_panel_offers_no_summary_control_and_refuses_one_in_a_post(db):
    """REMOVED BY DECISION (2026-09-21), in the `privacy` removal's shape one test up.
    `summary_mode` reached the engine as `DIFFOX_SUMMARY` and nothing read it — its one
    reader was a CI change-diagram script, outside the wheel and retired with the
    Actions path — so the operator could set a value no review ever changed on.

    BOTH HALVES AGAIN: the form offers no such field, and a POST naming one is refused
    WHOLE, so the language riding beside it is not half-saved under a 400; the refusal
    sits after `_writable`, so an anonymous POST is still the 401 every other one gets.
    """
    _install(db, _NO_PRIVACY_INSTALLATION, "acme", "allowed")
    c = _panel(db)
    page = c.get(f"/admin/i/{_NO_PRIVACY_INSTALLATION}?tab=settings", headers=_auth()).text
    settings_forms = "".join(re.findall(r'<form method="post" action="[^"]*/settings".*?</form>', page, re.DOTALL))
    assert 'name="lang"' in settings_forms, "the control: the settings forms rendered on this tab"
    assert 'name="summary_mode"' not in settings_forms
    resp = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings",
                  data={"lang": "tr", "summary_mode": "full", "token": FORM},
                  headers=_auth(), follow_redirects=False)
    assert resp.status_code == 400, resp.text
    with db.cursor() as cur:
        cur.execute("SELECT lang, summary_mode FROM installations WHERE installation_id = %s",
                    (_NO_PRIVACY_INSTALLATION,))
        assert cur.fetchone() == (None, None), "a refused POST still wrote"
    # A VARIANT SPELLING IS THE SAME RETIRED KEY: the gate reads `nform`, the one
    # normalised view the loops below read too, so `Summary_Mode` cannot slip past the
    # refusal and be dropped in silence while `lang` saves. The console's twin of this
    # test names this one as its precedent, and until a review round asked, nothing ran it.
    for variant in ("Summary_Mode", " summary_mode "):
        resp = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings",
                      data={"lang": "tr", variant: "full", "token": FORM},
                      headers=_auth(), follow_redirects=False)
        assert resp.status_code == 400, (variant, resp.status_code, resp.text)
        with db.cursor() as cur:
            cur.execute("SELECT lang FROM installations WHERE installation_id = %s",
                        (_NO_PRIVACY_INSTALLATION,))
            assert cur.fetchone() == (None,), (variant, "a refused POST still wrote")
    anon = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings", data={"summary_mode": "full"})
    assert anon.status_code == 401, anon.text
    # the control: the same POST without the retired key is an ordinary save
    ok = c.post(f"/admin/i/{_NO_PRIVACY_INSTALLATION}/settings",
                data={"lang": "tr", "token": FORM}, headers=_auth(), follow_redirects=False)
    assert ok.status_code in (302, 303), ok.text
