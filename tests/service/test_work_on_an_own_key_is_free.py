"""Work that runs on an account's own Anthropic key is free, the balance does not gate it, and a refused key is said.

Work on the account's own key was made free first, and a later cleanup took the charge away altogether, so nothing is
charged on either key. Held here:

* a review, a console question and a code scan settle at `charged_usd = 0` — a measured zero — write NO ledger line, and
  keep what they cost (`dollars`, `cost_usd`), because that is a record whoever paid. The operator's key is held to the
  same, as the case the charge used to fall on: no review reaches it by itself since cleanup 8a of the own-key program (the
  key's gate, `records.held_back`, holds every account that stores no key), so its cases take the gate out of the way
  (`conftest.operator_key`) and show the code path, not a production one;
* an empty balance refuses none of them for an account that stores a key (the review's two gates, the console's question
  and scan, the scheduled scan), and the missing key refuses one that does not;
* the pull request of a review carries what it cost — the row's own `dollars` — and no price; a
  head that moved under a review says nothing of a charge;
* when Anthropic refuses the account's key, or its organisation is out of credit, the review is ended — not retried, never
  run on the operator's key — its row says why, and the pull request gets the note in the reader's language.

The renderers' half is `tests/comment/test_the_own_key_note.py`; the engine's exit codes, `tests/llm/
test_a_refused_own_key_is_named.py`.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
anthropic = pytest.importorskip("anthropic")

from diffox import pricing  # noqa: E402 - after the importorskip, on purpose
from diffox.comment import i18n, summary  # noqa: E402
from diffox.harness.cli import KEY_REFUSAL_EXITS  # noqa: E402
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED  # noqa: E402
from diffox.service import ask_store, code_scan_store, handler, metrics, records  # noqa: E402
from tests.service import ledger_before  # noqa: E402
from diffox.service.handler import HeadMovedDuringReview  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402

from tests.service import test_a_console_question_is_answered as _questions  # noqa: E402
from tests.service import test_handler as _h  # noqa: E402
from tests.service import test_the_code_scan_job as _scans  # noqa: E402
from tests.service import test_the_scheduled_code_scan as _scheduled  # noqa: E402
from tests.service.test_a_console_question_is_answered import checkout, origin  # noqa: E402, F401 - fixtures
from tests.service.test_console_work_runs_on_its_installations_own_key import _ask, _found, _scan  # noqa: E402
from tests.service.test_the_code_scan_job import local_fetch  # noqa: E402, F401 - a fixture
from tests.service.test_the_security_report import served  # noqa: E402, F401 - a fixture `local_fetch` asks for

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _h.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")

#: The shape of a customer's key and not one.
OWN = "sk-ant-" + "Zq7w" * 12
#: The installation `seeded` files its review under.
ACME = 7
#: An installation no other test here uses, for the gate's own reads.
GATED = 93_712
#: And one for the scheduled scan's run.
SCHEDULED = 93_713
#: The book an unmapped review is priced by (`pricing.book_for_arm(None)`), read rather than named.
BOOK = pricing.book_for_arm(None)


def _hold_a_key(conn, installation_id: int) -> None:
    """A stored key, as `keep_provider_key` stores one: a seal's shape and its tail. THE GATES READ WHETHER THE ROW EXISTS
    and open nothing (`records.held_back`, `records.holds_own_key`); the opening is `own_key_for`'s, which each test
    hands in, as the worker's `_own_key` would answer for this row."""
    assert records.keep_provider_key(conn, installation_id, provider="anthropic", sealed="v1.sealed.for-this-test",
                                     tail=OWN[-4:])


def _allowed(conn, *, lang: "str | None" = None, key: bool = False) -> None:
    """ACME as an allowed account in `lang` — on `seeded`'s connection, so it is rolled back with it — and its key."""
    conn.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (%s, 'acme', 'allowed', %s) "
                 "ON CONFLICT (installation_id) DO UPDATE SET status = 'allowed', lang = EXCLUDED.lang, uninstalled_at = NULL",
                 (ACME, lang))
    if key:
        _hold_a_key(conn, ACME)


def _credit(conn, amount: str) -> None:
    ledger_before.credit(conn, ACME, amount)


def _row(conn) -> tuple:
    """`(charged_usd, dollars, price_version, key_owner, waived, settled)` of ACME's review."""
    return conn.execute(
        "SELECT charged_usd, dollars, price_version, key_owner, funnel->>'waived', funnel->>'settled' FROM reviews "
        "WHERE installation_id = %s AND head_sha = 'abc123'", (ACME,)).fetchone()


def _review_lines(conn) -> list:
    """Every ledger row of ACME's but the credit `_credit` wrote — a charge, a refund, anything a review would leave."""
    return conn.execute("SELECT amount_usd, kind FROM balance_events WHERE installation_id = %s AND kind <> 'credit'",
                        (ACME,)).fetchall()


def _own(conn, inst):
    return OWN


def _none(conn, inst):
    return None


def _engines(tmp_path, started: list, **runner):
    """`test_handler`'s runner, noting each engine start and the key its environment carried."""
    inner = _h._runner(tmp_path, usage=_h._USAGE, **runner)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[1:2] == ["review"]:
            started.append(env.get("ANTHROPIC_API_KEY"))
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    return run


# --- the review's charge ------------------------------------------------------------------------------

@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_a_review_on_its_own_key_settles_at_zero_with_no_ledger_line_and_its_cost_recorded(seeded, tmp_path, monkeypatch,
                                                                                         request, own):
    """On either key: charged 0, no ledger line, the cost kept — and the key the run spent written on the row. CONTROL: the
    ledger read sees ACME's credit, so an empty list is ACME's ledger holding nothing more, not a read of nobody's."""
    if not own:
        request.getfixturevalue("operator_key")
    _allowed(seeded, key=own)
    _credit(seeded, "5.00")
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, anthropic_api_key="sk-ant-operator",
               own_key_for=_own if own else _none)
    charged, dollars, tag, owner, waived, settled = _row(seeded)
    # WHAT IT COST IS A RECORD WHOEVER PAID: the engine's figure at least, on both keys.
    assert dollars is not None and float(dollars) > 0 and tag == BOOK.tag
    assert (settled, waived) == (None, None), (settled, waived)
    assert charged == Decimal("0.00") and owner == (records.KEY_OWNER_CUSTOMER if own else None), (charged, owner)
    assert _review_lines(seeded) == [] and _h._balance(seeded) == 5.0, "a review drew on the balance"
    assert ledger_before.lines(seeded, ACME) == 1, "control: the read sees ACME's own credit"


@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_a_head_that_moved_under_an_own_key_review_is_free_and_says_nothing_of_a_charge(seeded, tmp_path, monkeypatch,
                                                                                       request, own):
    """A head that moved is settled as any review is — at no charge, on either key — and its row and placeholder say
    nothing of one."""
    if not own:
        request.getfixturevalue("operator_key")
    _allowed(seeded, key=own)
    _credit(seeded, "5.00")
    labels, edited = [], []
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: edited.append(body))
    with pytest.raises(HeadMovedDuringReview):
        _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, moved_to="b" * 40,
                   own_key_for=_own if own else _none,
                   status=lambda target, **said: labels.append(said["description"]))
    charged, lines, label, body = _row(seeded)[0], _review_lines(seeded), labels[-1], edited[-1]
    assert i18n.t("d.moved_title", "en") in body, "control: the placeholder is the moved card"
    assert (charged, lines, label) == (Decimal("0.00"), [], i18n.t("d.moved_own_key", "en"))
    assert "charg" not in body.lower(), body


# --- the balance does not gate an account that holds a key ---------------------------------------------

@pytest.mark.parametrize("key,reader,reviewed,cloned", [
    (True, _own, True, True),
    (False, _own, False, False),    # the control: no key stored, the missing key refuses before the clone
    (True, _none, False, True),     # a key stored that the work then does not resolve: refused where the spend is reserved
    (True, None, False, False),     # no reader of own keys at all: the first gate cannot let the review past for a key
], ids=["key and its reader", "no key", "key the work does not resolve", "no reader"])
def test_an_empty_balance_refuses_no_review_that_runs_on_the_accounts_own_key(seeded, tmp_path, monkeypatch, key, reader,
                                                                             reviewed, cloned):
    """WHERE THE REFUSAL FALLS IS PART OF THE ANSWER: the first gate stands before the clone, so a review it lets past for a
    key it will not run on costs a clone before the second gate stops it — which is what `own_key_for is not None` keeps
    from happening when there is no reader at all."""
    _allowed(seeded, key=key)
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 1, 'credit'), (7, -1, 'review')")
    started, order = [], []
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, anthropic_api_key="sk-ant-operator",
               own_key_for=reader, run_override=_engines(tmp_path, started, order=order))
    assert ("clone" in order) is cloned, order
    if reviewed:
        assert started == [OWN], "the engine did not run, or ran on the operator's key"
        assert _row(seeded)[5] is None and _row(seeded)[0] == Decimal("0.00")
        assert _h._balance(seeded) == 0.0, "the balance moved"
    else:
        assert started == [] and _h._settled(seeded) == "no_key"


def test_the_gate_asks_the_seal_the_worker_opens(db, tmp_path):
    """One read for the gate and the work: `records.holds_own_key` answers for exactly the rows `_own_key` would open, of
    the provider the worker opens (`handler._OWN_KEY_PROVIDER`, which is `records.OWN_KEY_PROVIDER` itself), and an account
    that removed the App holds none, whatever is left in the table."""
    assert handler._OWN_KEY_PROVIDER is records.OWN_KEY_PROVIDER
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'x', 'allowed')", (GATED,))
    ledger_before.credit(db, GATED, "0")
    assert records.holds_own_key(db, GATED) is False
    assert records.held_back(db, GATED) == records.HELD_NO_KEY, "control: no key stored, it is held"
    _hold_a_key(db, GATED)
    assert records.holds_own_key(db, GATED) is True
    assert records.held_back(db, GATED) is None
    db.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = %s", (GATED,))
    assert records.holds_own_key(db, GATED) is False
    assert records.held_back(db, GATED) == records.HELD_NO_KEY


# --- the pull request's comment -------------------------------------------------------------------------

def _posting():
    sent: list = []

    def post(target, *, report, **_kw):
        sent.append(dict(report))
        return 4242

    return sent, post


@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_the_comment_of_an_own_key_review_prints_its_cost_and_no_charge(seeded, tmp_path, monkeypatch, request, own):
    """A balance nearly spent when the comment is written, on both keys: the money's own lines (a low balance, a spent card)
    left the product with the balance, and the charge left after it (cleanup 8d), so the one figure on each body is what the
    review cost — on the operator's key too, the path no production account reaches (`operator_key`)."""
    if not own:
        request.getfixturevalue("operator_key")
    _allowed(seeded, key=own)
    _credit(seeded, "0.10")
    sent, post = _posting()
    said: list = []
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, posted=post, own_key_for=_own if own else _none,
               notice=lambda target, *, token, kind, body: said.append(kind) or 1)
    assert len(sent) == 1 and said == [], (sent, said)
    report = sent[0]
    body = summary.render(report, 0, diagnostics=[], lang="tr")
    assert body.startswith(summary.MARKER) and "balance_low" not in report, "the floor: the comment is drawn"
    dollars = _row(seeded)[1]
    assert dollars is not None and dollars > 0 and body.count("$") == 1, (dollars, body)
    # THE ROW'S OWN FIGURE, NOT A SECOND READING: what the settlement wrote to `dollars` is what the comment carries, and
    # the body prints it once, with no other money on it — no charge, no waiver word, on either key.
    assert report["cost_usd"] == float(dollars), (report, dollars)
    assert "charged" not in report and "waived" not in report, report
    assert f"${float(dollars):.2f}" in body, body


# --- a refused key ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("refusal", [KEY_REFUSED, KEY_NO_CREDIT])
def test_a_refused_own_key_ends_the_review_with_the_note_and_runs_nothing_on_the_operators_key(
        seeded, tmp_path, monkeypatch, refusal):
    _allowed(seeded, lang="tr", key=True)
    _credit(seeded, "5.00")
    started, labels, edited, said = [], [], [], []
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: edited.append((cid, body)))
    got = _h._review(seeded, tmp_path, monkeypatch=monkeypatch, anthropic_api_key="sk-ant-operator",
                     anthropic_backup_key="sk-ant-backup", own_key_for=_own,
                     run_override=_engines(tmp_path, started, review_exit=KEY_REFUSAL_EXITS[refusal]),
                     status=lambda target, **k: labels.append((k["state"], k["description"], k.get("target_url"))),
                     notice=lambda target, *, token, kind, body: said.append(kind) or 1)
    title = summary.key_note_title(refusal, lang="tr")
    settings_url = handler.key_url_for(_h._Settings().public_url, ACME)
    assert got is None, "the review was raised, and the queue would try the same key again"
    assert started == [OWN], "the engine ran again, or on the operator's key"
    assert labels[-1] == ("success", title, settings_url), labels
    assert edited == [(7788, summary.key_note_body(refusal, lang="tr", settings_url=settings_url))]
    assert said == [], "the note was said twice: on the placeholder and as a card"
    charged, _, _, owner, _, settled = _row(seeded)
    assert (charged, owner, settled) == (None, records.KEY_OWNER_CUSTOMER, f"key_{refusal}")
    assert _review_lines(seeded) == [] and _h._balance(seeded) == 5.0


def test_with_no_placeholder_the_note_is_posted_once_on_the_pull_request(seeded, tmp_path, monkeypatch):
    _allowed(seeded, lang="tr", key=True)
    said: list = []

    def no_placeholder(*a, **k):
        raise OSError("GitHub refused the placeholder")       # the handler goes on without one, as it always has

    monkeypatch.setattr(handler, "post_pending", no_placeholder)
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, own_key_for=_own,
               run_override=_engines(tmp_path, [], review_exit=KEY_REFUSAL_EXITS[KEY_REFUSED]),
               notice=lambda target, *, token, kind, body: said.append((kind, body)) or 1)
    assert [kind for kind, _ in said] == ["key_refused"]
    assert said[0][1].startswith(f"### ⏸️ {summary.key_note_title(KEY_REFUSED, lang='tr')}")


@pytest.mark.usefixtures("operator_key")
def test_the_same_exit_on_the_operators_key_is_todays_failure(seeded, tmp_path, monkeypatch):
    """THE CONTROL. On the operator's own key a refused key is ours to mend: an ordinary failure, raised and retried."""
    _allowed(seeded, lang="tr", key=False)
    started: list = []
    with pytest.raises(WorkerError, match="review published nothing"):
        _h._review(seeded, tmp_path, monkeypatch=monkeypatch, own_key_for=_none,
                   run_override=_engines(tmp_path, started, review_exit=KEY_REFUSAL_EXITS[KEY_REFUSED]))
    assert len(started) == 1 and _h._settled(seeded) is None


def test_a_reader_in_another_language_gets_the_note_in_theirs(seeded, tmp_path, monkeypatch):
    """The note is in all six languages: an English account whose own key was refused is told in English, and the review
    ends as the Turkish one does (`test_a_refused_own_key_ends_the_review_with_the_note_and_runs_nothing_on_the_operators_key`)."""
    _allowed(seeded, lang="en", key=True)
    started, edited = [], []
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: edited.append((cid, body)))
    got = _h._review(seeded, tmp_path, monkeypatch=monkeypatch, own_key_for=_own,
                     run_override=_engines(tmp_path, started, review_exit=KEY_REFUSAL_EXITS[KEY_NO_CREDIT]))
    settings_url = handler.key_url_for(_h._Settings().public_url, ACME)
    assert got is None and started == [OWN]
    assert edited == [(7788, summary.key_note_body(KEY_NO_CREDIT, lang="en", settings_url=settings_url))]
    assert edited[0][1].startswith("### ⏸️ Not reviewed — "), edited
    assert _h._settled(seeded) == "key_no_credit"


def test_the_two_new_endings_are_settlements_the_console_words():
    """A settlement no reader words reads "nothing posted" in the console; each of the two has its own pill."""
    from diffox.service import console_reviews

    for word in ("key_refused", "key_no_credit"):
        assert word in records.SETTLEMENTS
        assert console_reviews.settled_word(word) != console_reviews.settled_word("no such ending"), word
    assert console_reviews.settled_word("key_refused") != console_reviews.settled_word("key_no_credit")


# --- the console's question and code scan ----------------------------------------------------------------

@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_a_question_on_its_own_key_settles_at_zero_with_no_ledger_line_and_its_cost_recorded(db, checkout, request,  # noqa: F811
                                                                                          own):
    """On either key the job settles at no charge. The job asks the key's gate again (`records.held_back`, 2026-12-08), as a
    review's worker does, so no account that stores no key reaches the operator's: its case takes the gate out of the way
    (`conftest.operator_key`) and shows the code path, as the review's does, not a production one."""
    if not own:
        request.getfixturevalue("operator_key")
    qid, _, llm = _ask(db, _questions._said(_questions.TURKISH), checkout, own_key_for=_own if own else _none)
    q = ask_store.one(db, qid)
    assert q.state == "answered" and q.cost_usd == Decimal(str(llm.dollars())) and q.cost_usd > 0
    assert q.charged_usd == Decimal("0.00") and _questions._charges(db, qid) == []
    assert ledger_before.balance(db, _questions.I) == 5.0 and ledger_before.lines(db, _questions.I) == 1


@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_a_scan_on_its_own_key_settles_at_zero_with_no_ledger_line_and_its_cost_recorded(db, local_fetch, request, own):  # noqa: F811
    """As the question's: the operator's case takes the job's own ask of the gate out of the way (`conftest.operator_key`)."""
    if not own:
        request.getfixturevalue("operator_key")
    sid, _, llm = _scan(db, _found(), own_key_for=_own if own else _none)
    charged, cost = db.execute("SELECT charged_usd, cost_usd FROM code_scans WHERE scan_id = %s", (sid,)).fetchone()
    assert cost == Decimal(str(llm.dollars())) and cost > 0
    assert charged == Decimal("0.00") and _scans._charges(db, sid) == []
    assert ledger_before.balance(db, _scans.I) == 5.0 and ledger_before.lines(db, _scans.I) == 1


@pytest.mark.parametrize("key", [True, False], ids=["key stored", "no key"])
def test_an_empty_balance_holds_back_no_scheduled_scan_of_an_account_that_holds_a_key(db, key):
    """ON AN INSTALLATION OF THIS FILE'S OWN, not `test_the_scheduled_code_scan`'s: one of that file's tests commits a credit
    for its installation that nothing takes back, and the "no key" case then read a funded account (found in the suite)."""
    _scheduled._account(db, balance="0", iid=SCHEDULED, key=False)
    _scheduled._on(db, iid=SCHEDULED)
    if key:
        _hold_a_key(db, SCHEDULED)
    # THE RUN'S COUNTS ARE THE WHOLE FLEET'S, so the rows asserted are this installation's alone, and the count only as
    # a floor: an account held back for its key is counted in `no_key`.
    run = code_scan_store.queue_due(db, _scheduled._settings_on())
    queued = _scheduled._rows(db, iid=SCHEDULED)
    if key:
        assert [row[1] for row in queued] == ["auto"], (queued, run)
    else:
        assert queued == [] and run.no_key >= 1, (queued, run)


# --- what the operator's pages read ------------------------------------------------------------------------

@pytest.mark.parametrize("own", [True, False], ids=["own key", "operator's key"])
def test_the_operators_figures_count_an_own_key_review_and_none_of_its_cost(seeded, tmp_path, monkeypatch, request, own):
    """Every review counted, and only what ran on our keys costs us: an own-key review's cost is 0 on the operator's
    figures, while the row keeps what it cost. CONTROL: the same figures on the operator's key carry the cost."""
    if not own:
        request.getfixturevalue("operator_key")
    _allowed(seeded, key=own)
    _credit(seeded, "5.00")
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, own_key_for=_own if own else _none)
    dollars = _row(seeded)[1]
    totals = metrics.totals(seeded, installation_id=ACME, days=30)
    day = metrics.daily(seeded, installation_id=ACME, days=30)[-1]
    per = metrics.totals_by_installation(seeded, [ACME], days=30)[ACME]
    assert totals["reviews"] == day["reviews"] == per["reviews"] == 1
    assert dollars > 0, "the row keeps what the review cost"
    for gone in ("charged", "avg_charged", "priced_reviews"):
        assert gone not in totals and gone not in day and gone not in per, gone
    if own:
        assert (totals["dollars"], day["dollars"], per["cost"]) == (0,) * 3
    else:
        assert totals["dollars"] == pytest.approx(float(dollars)) == day["dollars"] == per["cost"]


#: The call the ledger test writes under the review: a model no other test names, so its row is found by name alone.
_PROBE_MODEL, _PROBE_COST, _PROBE_STAGE = "claude-own-key-probe", 1.25, 0.5


def test_the_models_pages_the_tank_and_todays_line_count_only_what_ran_on_our_keys(seeded, tmp_path, monkeypatch):
    """Every operator figure that says what the models cost US reads an own-key review as costing us
    nothing — the call ledger (the tank's spend, the last day, the Models page), the model mix, the stage split and
    Müşteriler's line for today. ONE REVIEW READ TWICE: on the account's key, then the same row put on ours, so a row
    another test left in the shared database moves neither reading, and the second reading is the control that each
    figure does count the review when it ran on our keys."""
    from diffox.service import panel  # noqa: PLC0415 - the page's own reading of today

    _allowed(seeded, key=True)
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, own_key_for=_own)
    (rid, dollars) = seeded.execute("SELECT review_id, dollars FROM reviews WHERE installation_id = %s", (ACME,)).fetchone()
    seeded.execute("UPDATE reviews SET usage = jsonb_set(usage, '{stages}', %s::jsonb) WHERE review_id = %s",
                   ('{"finder": {"calls": 1, "dollars": %s}}' % _PROBE_STAGE, rid))
    records.record_calls(seeded, rid, [{"stage": "finder", "model": _PROBE_MODEL, "provider": "anthropic", "attempt": 0,
                                        "outcome": "ok", "cost": _PROBE_COST,
                                        "started_at": dt.datetime.now(dt.timezone.utc).timestamp()}])

    def read() -> dict:
        usage = metrics.models_usage(seeded, days=30)
        return {"tank": metrics.model_spend(seeded)["spent"] or 0.0,
                "last day": dict((m, s) for m, s, _ in metrics.models_last_day(seeded)).get(_PROBE_MODEL, 0.0),
                "models page": dict((m, s) for m, s, _, _ in usage["by_model"]).get(_PROBE_MODEL, 0.0),
                "model mix": sum(float(c) for _, _, c in metrics.models_mix(seeded, installation_id=ACME, days=30)),
                "stages": sum(r["dollars"] or 0.0 for r in metrics.cost_by_stage(seeded, installation_id=ACME, days=30)),
                "today": panel._reviews_today(seeded)[1]}

    own = read()
    seeded.execute("UPDATE reviews SET key_owner = NULL WHERE review_id = %s", (rid,))
    ours = read()
    expected = {"tank": _PROBE_COST, "last day": _PROBE_COST, "models page": _PROBE_COST, "model mix": float(dollars),
                "stages": _PROBE_STAGE, "today": float(dollars)}
    assert float(dollars) > 0, "the row keeps what the review cost"
    assert {k: round(ours[k] - own[k], 6) for k in expected} == {k: round(v, 6) for k, v in expected.items()}, (own, ours)


# --- Ayarlar ---------------------------------------------------------------------------------------------------------
