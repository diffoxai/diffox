"""One gate answers whether an account's AI work is held — `no_key` or nothing — and every door asks it.

Step 6 of the own-key program: `records.held_back` replaced `short_of_money`, which answered for the balance. It shipped
behind `DIFFOX_KEY_REQUIRED`, which production turned on on 2026-12-01; cleanup 8a deleted the flag and the balance arm
with it, so the gate has one answer and no switch: an account that stores no Anthropic key of its own is held, whatever
its ledger says.

* THE CALLERS ARE ENUMERATED FROM THE SOURCE, not listed by hand beside it: every call of `held_back` in `src/diffox`, by the
  function it sits in, is the set below — a door added or dropped is a failing test (CLAUDE.md: a gate and the value it
  selects must search the same set). And no setting carries the flag any more.
* EACH CALLER IS DRAWN FOR AN ACCOUNT WITH NO KEY AND FOR ONE THAT STORES ONE, the second the positive control: a keyless
  account gets no question and no scan (the console's two refusals, in the approved words), no scheduled scan, no release
  of what waited at any admission, no signup credit, and no repo-diary summary — its changes are recorded, and their
  summaries wait for the key (`diary_summary.WAITS_FOR_KEY`).

The review's two gates, the front door's hold and the note are `tests/service/test_a_keyless_pull_request_waits_for_its_key.py`.
"""
from __future__ import annotations

import ast
import inspect
import pathlib

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("anthropic")

from diffox.service import (code_scan_store, diary_jobs, diary_store, diary_summary_job, handler, language, queue, records)
from diffox.service import console_reviews  # noqa: E402
from diffox.service.settings import load  # noqa: E402
from diffox.service.states import STATE_NOT_ALLOWED, STATE_PENDING  # noqa: E402
from tests.service import test_approval_before_money as _money  # noqa: E402
from tests.service import test_the_diary_queues_its_summaries as _queued  # noqa: E402
from tests.service import test_the_diary_summary_job as _summary  # noqa: E402
from tests.service import test_the_gate_admits_a_person_not_an_org as _gate  # noqa: E402
from tests.service import test_the_scheduled_code_scan as _scheduled  # noqa: E402
from tests.service import test_work_on_an_own_key_is_free as _free  # noqa: E402
from tests.service.diary_e3 import e3  # noqa: E402
from tests.service.diary_fakes import _forget_the_key, _Model  # noqa: E402
from tests.service.conftest import _CONSULTED  # noqa: E402
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox"
#: This file's own installations: a block no other test file names.
GATED, SCHEDULED, FIRST, SECOND = 96_501, 96_502, 96_503, 96_504


# --- the gate itself ------------------------------------------------------------------------------------------------

def _account(db, iid: int, *, ledger: str, key: bool) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'x', 'allowed')", (iid,))
    if ledger == "empty":
        ledger_before.credit(db, iid, "0")
    elif ledger == "funded":
        ledger_before.credit(db, iid, "5.00")
    if key:
        _free._hold_a_key(db, iid)


@pytest.mark.parametrize("ledger, key, want", [
    # NO KEY: held, whatever the ledger says — an unmetered account (the map's R1) and a funded one included.
    ("unmetered", False, records.HELD_NO_KEY),
    ("empty", False, records.HELD_NO_KEY),
    ("funded", False, records.HELD_NO_KEY),
    # A KEY: the work runs, whatever the ledger says — an empty meter included.
    ("empty", True, None),
    ("unmetered", True, None),
])
def test_the_gate_holds_an_account_with_no_key_whatever_its_ledger(db, ledger, key, want):
    _account(db, GATED, ledger=ledger, key=key)
    assert records.held_back(db, GATED) == want


def test_the_gate_has_one_answer_and_no_balance_arm():
    assert records.HELD_NO_KEY == "no_key", "the positive control: the one answer is there"
    assert not hasattr(records, "HELD_NO_BALANCE")
    params = set(inspect.signature(records.held_back).parameters)
    assert "own_key" in params, "the positive control: the signature is read"
    assert not {"key_required", "balance"} & params, params


def test_the_work_s_own_key_answers_for_the_seal_when_the_caller_knows_it(db):
    """The worker after it resolved the key passes `own_key`: a run on the account's own key is not held, and a run that
    resolved none is held even though a key is stored."""
    _account(db, GATED, ledger="empty", key=True)
    assert records.held_back(db, GATED, own_key=False) == records.HELD_NO_KEY
    assert records.held_back(db, GATED, own_key=True) is None
    assert records.held_back(db, GATED) is None, "the control: the seal itself answers"


# --- every caller, from the source ------------------------------------------------------------------------------------

#: Every place `held_back` is asked, as `(module, the function it sits in)`. A door added or removed changes this set and
#: fails the test; that is the point.
GATE_CALLERS = {
    ("service/handler.py", "_refuse_if_capped"),        # a review, before the clone and where the spend is reserved
    ("service/handler.py", "_say_no_key"),              # the door's note job, asked again before it speaks
    ("service/handler.py", "_admitted"),                # the gate's admission
    ("service/webhook.py", "_decide"),                  # the front door's hold
    ("service/ask_writes.py", "ask"),                   # a question, from the console's API
    ("service/scan_writes.py", "request_code_scan"),   # a code scan asked for, at the API's door
    ("service/code_scan_store.py", "queue_due"),        # the scheduled scan
    ("service/ask_job.py", "run"),                      # a question, again at its worker (a key removed since it was asked)
    ("service/code_scan_job.py", "run"),                # a code scan, again at its worker (likewise)
    ("service/records.py", "set_status"),               # the panel's Allow and `diffox-installations --set`
    ("service/panel.py", "mount_panel._approve._admit"),         # Onayla
    ("service/diary_summary_job.py", "facts_of"),       # a summary, at the queue and at the job
    ("service/diary_store.py", "installation_awaiting_summaries"),  # the summaries' hourly catch-up
    ("service/records.py", "release_what_the_key_held"),  # the hourly release of a hold a key's save missed
}


def _modules():
    for path in sorted(SRC.rglob("*.py")):
        yield path.relative_to(SRC).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def _walk(node, scope=()):
    """Every call with the names of the functions it sits in, outermost first."""
    for child in ast.iter_child_nodes(node):
        inner = scope + (child.name,) if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else scope
        if isinstance(child, ast.Call):
            yield child, scope
        yield from _walk(child, inner)


def _name(call: ast.Call) -> "str | None":
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None


def test_every_place_the_gate_is_asked_is_the_set_named_here():
    found = {(rel, ".".join(scope)) for rel, tree in _modules() for call, scope in _walk(tree) if _name(call) == "held_back"}
    assert len(GATE_CALLERS) >= 12, "a floor: the set is read, not empty"
    assert found == GATE_CALLERS, {"not named here": sorted(found - GATE_CALLERS),
                                   "named and gone": sorted(GATE_CALLERS - found)}


def test_a_box_that_still_sets_the_variable_starts_as_one_that_does_not(_min_env, monkeypatch, capsys):
    """The box kept `DIFFOX_KEY_REQUIRED=1` in its environment file when the flag was deleted: nothing reads it, the settings
    carry no such field, and no start line names it, so removing the line is housekeeping and not a precondition."""
    monkeypatch.setenv("DIFFOX_KEY_REQUIRED", "1")
    settings = load()
    assert settings.open_signup is True, "the positive control: the settings were loaded"
    assert not hasattr(settings, "key_required")
    said = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert any("signup is" in line for line in said), "the positive control: the start still speaks"
    assert not [line for line in said if "KEY_REQUIRED" in line], said
    assert "DIFFOX_OPEN_SIGNUP" in _CONSULTED, "the positive control: the derivation sees what load() reads"
    assert not [name for name in _CONSULTED if name.endswith("KEY_REQUIRED")]


# --- the words a review held for the key ends in ------------------------------------------------------------------------


def test_the_ending_word_of_a_review_held_for_the_key_is_the_approved_one():
    assert console_reviews.settled_word("no_key") == "Anthropic key not added"
    with language.speaking("tr"):
        assert console_reviews.settled_word("no_key") == "Anthropic anahtarı eklenmedi"


@pytest.mark.parametrize("key", [False, True], ids=["no key stored", "key stored"])
def test_the_scheduled_scan_skips_a_keyless_account_and_counts_it_apart(db, key):
    _scheduled._account(db, balance="5.00", iid=SCHEDULED, key=False)
    _scheduled._on(db, iid=SCHEDULED)
    if key:
        _free._hold_a_key(db, SCHEDULED)
    run = code_scan_store.queue_due(db, _scheduled._settings_on())
    queued = _scheduled._rows(db, iid=SCHEDULED)
    if key:
        assert [row[1] for row in queued] == ["auto"], (queued, run)
    else:
        assert queued == [] and run.no_key >= 1, (queued, run)


def test_the_growth_page_says_an_account_was_refused_for_its_key_first():
    """A review the worker refused for the key (`no_key`) is the reason an account has none completed, before the balance."""
    import datetime as dt  # noqa: PLC0415

    from diffox.service import admin_growth, growth  # noqa: PLC0415

    now = dt.datetime(2026, 11, 27, 12, 0, tzinfo=dt.timezone.utc)
    account = growth.Account(key=1, login="acme", newest=1, installs=1, installed=now - dt.timedelta(days=1),
                             last_installed=now - dt.timedelta(days=1), gone=None, status="allowed", operator=False,
                             marked=False, rows=3, refused={"out_of_money": 1, "no_key": 2})
    assert growth.reason_of(account, now) == ("refused:no_key", {"n": 2})
    assert growth.reason(account, now) == "2 pull requests refused, no Anthropic key"
    assert admin_growth.reason_words(growth.reason_of(account, now)) == "2 pull requests refused, no Anthropic key"


# --- every admission: what waited stays waiting for the key ------------------------------------------------------------

def _panel(db):
    from fastapi import FastAPI  # noqa: PLC0415
    from fastapi.testclient import TestClient  # noqa: PLC0415

    from diffox.service import panel  # noqa: PLC0415

    _money.operator_door.opened(db)
    app = FastAPI()
    panel.mount_panel(app, _money._settings(), connect=_money._connect(db))
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


@pytest.mark.parametrize("key, released", [(False, False), (True, True)], ids=["no key stored", "key stored"])
def test_an_allow_releases_what_waited_only_onto_work_that_can_run(db, key, released):
    """FUNDED BEFORE THE ALLOW, so the balance gate it replaced would have released it: only the key does."""
    _money._install(db)
    ledger_before.credit(db, 42, "5.00")
    _money._waiting(db)
    if key:
        _free._hold_a_key(db, 42)
    _panel(db).post("/admin/i/42/status", data={"token": _money.FORM, "status": "allowed"},
                               headers=_money._auth(), follow_redirects=False)
    assert _money._status(db) == "allowed"
    assert _money._delivery_state(db) == (STATE_PENDING if released else STATE_NOT_ALLOWED)


def _signup_rows(db, iid: int) -> int:
    return db.execute("SELECT count(*) FROM balance_events WHERE installation_id = %s AND reference = 'signup'",
                      (iid,)).fetchone()[0]


@pytest.mark.parametrize("key", [False, True], ids=["no key stored", "key stored"])
def test_onayla_grants_no_credit_and_starts_no_meter(db, key):
    _money._install(db)
    _money._waiting(db)
    if key:
        _free._hold_a_key(db, 42)
    r = _panel(db).post("/admin/i/42/approve", data={"token": _money.FORM, "amount": ""},
                        headers=_money._auth(), follow_redirects=False)
    assert r.status_code == 303 and _money._status(db) == "allowed"
    assert _signup_rows(db, 42) == 0, "a signup credit"
    assert ledger_before.balance(db, 42) is None, "no meter is started (cleanup 8b of the own-key program)"
    # THE CONTROL IS THE KEY: what waited is released onto an account that stores one, and waits for one that does not.
    assert _money._delivery_state(db) == (STATE_PENDING if key else STATE_NOT_ALLOWED)


@pytest.mark.parametrize("key, released", [(False, False), (True, True)], ids=["no key stored", "key stored"])
def test_the_gate_s_admission_releases_only_onto_work_that_can_run(db, key, released):
    iid = _gate._waiting_install(db)
    ledger_before.credit(db, iid, "5.00")
    if key:
        _free._hold_a_key(db, iid)
    handler._admitted(db, iid, records.VERDICT_OWN_KEY_ONLY)
    assert ("not_allowed" in _gate._states(db, iid)) is (not released), _gate._states(db, iid)


def test_the_gate_grants_no_signup_credit_and_keeps_its_lookup(db):
    """An old, first-time installer — the one the signup credit was for: no `signup` row, the meter at zero, the age still
    written, and a verdict that says why — not `already_granted`, which would claim a grant that never happened."""
    _gate._install(db, FIRST, login="org-first", account_id=FIRST, sender_id=7_777, sender_login="alice")
    request = _gate._github_user(created_days_ago=400, user_id=7_777)
    handler._admit(db, FIRST, token="tok", request=request)
    row = _gate._row(db, FIRST)
    assert row["status"] == "allowed" and row["sender_created_at"] is not None and len(request.calls) == 1
    assert row["gate_verdict"] == records.VERDICT_OWN_KEY_ONLY
    assert _signup_rows(db, FIRST) == 0 and _gate._ledger(db, FIRST) == []


# --- the repo diary's summaries wait for the key -------------------------------------------------------------------------

@pytest.mark.parametrize("key, queued", [(False, False), (True, True)], ids=["no key stored", "key stored"])
def test_a_keyless_account_s_change_is_recorded_and_its_summary_is_neither_queued_nor_skipped(db, key, queued):
    change = _queued._write(db, "nk1")
    _forget_the_key(db, _queued.I)                  # `_seed` stores one for every account it allows
    if key:
        _free._hold_a_key(db, _queued.I)
    got = diary_summary_job.queue_summary(db, installation_id=change.installation_id, repository_id=change.repository_id,
                                          sha=change.sha, row_kind=change.kind)
    assert got is queued and _queued._queued(db, "nk1") is queued
    # NOT SKIPPED: no ledger row at all, so the catch-up offers the change again once the key exists.
    assert _queued._ledger(db, "nk1") == []
    assert ("nk1" in _queued._waiting(db, _queued.I, _queued.R)) is (not queued)


def test_a_summary_job_of_a_keyless_account_waits_and_calls_nobody(db, gh):
    _summary._write(db)
    _forget_the_key(db, _summary.I)
    _summary._read_it(gh)
    model = _Model(e3("c16", "en"))
    summariser = _summary._summariser(model)
    tokens: list = []
    with pytest.raises(queue.Later):
        diary_jobs.run(db, _summary._summary_job(), token_for=lambda i: tokens.append(i) or "t", gh=gh,
                       summariser=summariser)
    assert model.calls == [] and summariser.built == [] and tokens == [] and gh.calls == []
    assert _summary._ledger(db) == [], "a wait is no ledger row"
    # THE CONTROL: the same job runs once the account stores a key (`_free._hold_a_key`), which is the only change.
    _free._hold_a_key(db, _summary.I)
    diary_jobs.run(db, _summary._summary_job(), token_for=lambda i: tokens.append(i) or "t", gh=gh,
                   summariser=summariser)
    assert tokens == [_summary.I] and _summary._ledger(db) != [], "the control: with a key the summary job runs"


def test_the_hourly_catch_up_passes_over_a_keyless_account_instead_of_starving_the_ones_above_it(db, monkeypatch):
    """`installation_awaiting_summaries` names the LOWEST id with a waiting change; a keyless account's changes wait for
    ever, so naming it would stop every account above it from being caught up. THE WORLD IS THIS TEST'S TWO
    ACCOUNTS: a test database may hold other files' committed rows, so `unsummarised` answers for these two alone."""
    _queued._write(db, "low1", installation=_queued.I, repository=_queued.R)
    _queued._write(db, "high1", installation=_queued.I2, repository=_queued.R2)
    _forget_the_key(db, _queued.I)
    _free._hold_a_key(db, _queued.I2)
    real = diary_store.unsummarised
    monkeypatch.setattr(diary_store, "unsummarised", lambda conn, iid, *, limit: (
        real(conn, iid, limit=limit) if iid in (_queued.I, _queued.I2) else []))
    assert _queued.I < _queued.I2, "fixture: the keyless account is the lower of the two"
    assert diary_store.installation_awaiting_summaries(db) == _queued.I2
    # THE CONTROL: once the lower account stores a key it is the one named.
    _free._hold_a_key(db, _queued.I)
    assert diary_store.installation_awaiting_summaries(db) == _queued.I


def test_once_the_key_is_stored_the_catch_up_queues_what_waited(db):
    _queued._write(db, "late1")
    _forget_the_key(db, _queued.I)
    assert diary_summary_job.queue_unsummarised(db, _queued.I) == 0
    assert _queued._ledger(db, "late1") == [] and not _queued._queued(db, "late1")
    _free._hold_a_key(db, _queued.I)
    assert diary_summary_job.queue_unsummarised(db, _queued.I) >= 1
    assert _queued._queued(db, "late1")
