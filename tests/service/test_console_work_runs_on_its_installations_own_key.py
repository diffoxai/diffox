"""The console's two paid jobs, a question and a code scan, run on their installation's own key where it stored one.

The review does since `handler._review_in` learned to ask (`test_a_review_runs_on_its_installations_own_key.py`).
These two are answered before a review's keys are ever collected, each builds a client of its own, and until this
change each built it from the worker's environment whoever the asker was. What is held here:

* a client built on a key handed to it has that key and no backup, whatever the environment names;
* each job asks for its installation's key once, builds its client on it, and writes whose key it was on the row,
  answered or failed;
* a stored key that cannot be opened fails the job, on its row, and never runs it on the worker's key;
* the worker hands both jobs the reader of own keys.

No network and no model: the two jobs' own test modules supply the repository, the scripted SDK and the queue rows.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.config import Config  # noqa: E402 - after the importorskip, on purpose
from diffox.llm.client import LLMClient  # noqa: E402
from diffox.llm.envfile import ANTHROPIC_KEYS, MissingKeyError  # noqa: E402
from diffox.look import ask as ask_engine, scan  # noqa: E402
from diffox.service import ask_job, ask_store, code_scan_job, code_scan_store, handler, own_key, records  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402

from tests.service import test_a_console_question_is_answered as _questions  # noqa: E402
from tests.service import test_the_code_scan_job as _scans  # noqa: E402
from tests.service.test_a_console_question_is_answered import checkout, origin  # noqa: E402, F401 - fixtures
from tests.service.test_a_review_runs_on_its_installations_own_key import _settings, _store, pair  # noqa: E402, F401
from tests.service.test_the_code_scan_job import local_fetch  # noqa: E402, F401 - a fixture
from tests.service.test_the_security_report import served  # noqa: E402, F401 - a fixture `local_fetch` asks for

pytestmark = pytest.mark.usefixtures("_database_gate")

FIRST, BACKUP = "sk-ant-not-a-first-key", "sk-ant-not-a-backup-key"
#: The shape of a customer's key and not one.
OWN = "sk-ant-" + "Zq7w" * 12
CUSTOMER = (records.KEY_OWNER_CUSTOMER,)
_PASSWORD = "hunter2"  # invented, kept apart from its URL so no line of the file holds a credential's shape


def _environment(monkeypatch, first=FIRST, backup=BACKUP) -> None:
    """The worker's two keys as its environment names them; `None` for one that is not there."""
    for name, value in zip(ANTHROPIC_KEYS, (first, backup)):
        monkeypatch.delenv(name, raising=False) if value is None else monkeypatch.setenv(name, value)


def _keys(client: LLMClient) -> tuple:
    return client._client.api_key, client._backup.api_key if client._backup is not None else None


# --- the client ---------------------------------------------------------------------------------------

def test_a_client_built_on_a_key_handed_to_it_has_that_key_and_no_backup(monkeypatch):
    _environment(monkeypatch)
    assert _keys(LLMClient(Config())) == (FIRST, BACKUP)               # the control: this environment names both
    assert _keys(LLMClient(Config(), api_key=OWN)) == (OWN, None), "the operator's backup rides behind a key that is not its own"


def test_a_client_is_built_on_an_sdk_or_on_a_key_and_not_both():
    with pytest.raises(ValueError, match="not both"):
        LLMClient(Config(), client=object(), api_key=OWN)


@pytest.mark.parametrize("build,seat", [
    (lambda key=None: ask_job.client_for_questions(*(() if key is None else (key,))), (ask_engine.MODEL, ask_engine.EFFORT)),
    (lambda key=None: code_scan_job.client_for_scans("normal", *(() if key is None else (key,))), scan.SEATS["normal"]),
], ids=["question", "code scan"])
def test_each_jobs_client_on_an_own_key_is_its_measured_seat_on_that_key_alone(monkeypatch, build, seat):
    _environment(monkeypatch)
    worker, own = build(), build(OWN)
    assert _keys(worker) == (FIRST, BACKUP) and _keys(own) == (OWN, None)
    assert (own.config.finder_model, own.config.effort) == seat == (worker.config.finder_model, worker.config.effort)
    # A WORKER THAT HOLDS NO KEY STILL SERVES AN ASKER WHO BROUGHT ONE, and refuses the one who did not.
    _environment(monkeypatch, first=None, backup=None)
    assert _keys(build(OWN)) == (OWN, None)
    with pytest.raises(MissingKeyError):
        build()


# --- the question -------------------------------------------------------------------------------------

def _question_owner(db, question_id):
    return db.execute("SELECT key_owner FROM console_questions WHERE question_id = %s", (question_id,)).fetchone()


def _ask(db, script, checkout, **kw):  # noqa: F811 - the fixture's value, handed in
    """One question of `_questions.I`, run with a client that notes what it was built from."""
    _questions._install(db)
    qid, _ = _questions._ask(db)
    built: list = []
    llm = LLMClient(Config(), client=_questions._ScriptedSDK(script))
    ask_job.run(db, _questions._job(db, qid), token_for=lambda i: "tok", checkout=checkout,
                client_for=lambda *key: built.append(key) or llm, **kw)
    return qid, built, llm


def test_a_question_of_an_installation_with_its_own_key_is_answered_on_it_and_says_so(db, checkout):  # noqa: F811
    asked: list = []
    qid, built, _ = _ask(db, _questions._said(_questions.TURKISH), checkout,
                         own_key_for=lambda conn, inst: asked.append(inst) or OWN)
    assert asked == [_questions.I] and built == [(OWN,)], "asked once, and the client built on what it answered"
    assert ask_store.one(db, qid).state == "answered" and _question_owner(db, qid) == CUSTOMER


@pytest.mark.parametrize("kw", [{"own_key_for": lambda conn, inst: None}, {}], ids=["no key stored", "no reader"])
def test_a_question_whose_account_stores_no_key_is_never_answered_on_the_workers(db, checkout, kw):  # noqa: F811
    """THE OPERATOR'S KEY NEVER RUNS FOR AN ACCOUNT THAT STORES NONE (`records.held_back`, asked again at the worker,
    2026-12-08): a key removed after the question was asked leaves it unanswered, no client built and nothing cloned."""
    qid, built, _ = _ask(db, _questions._said(_questions.TURKISH), checkout, **kw)
    q = ask_store.one(db, qid)
    assert built == [] and checkout.asked == [], "no client stood on any key, and nothing was read"
    assert (q.state, q.error) == ("failed", own_key.KEY_MISSING_WORD) and _question_owner(db, qid) == (None,)


def test_a_question_that_fails_after_its_client_stood_on_the_key_still_says_whose_it_was(db, checkout):  # noqa: F811
    script = [_questions._reply(_questions._text(" "), stop="end_turn"), _questions._reply(_questions._text(""), stop="end_turn")]
    qid, _, llm = _ask(db, script, checkout, own_key_for=lambda conn, inst: OWN)
    q = ask_store.one(db, qid)
    assert (q.state, q.error) == ("failed", "no_answer") and q.cost_usd == Decimal(str(llm.dollars())) and q.cost_usd > 0
    assert _question_owner(db, qid) == CUSTOMER, "a failed question spent a key, and its row does not say whose"


WHY = "the stored key was sealed under another key pair"


def _refuse(conn, inst):
    raise WorkerError(f"installation {inst} stored a key of its own and this worker cannot open it: {WHY}")


class _Vendor(Exception):
    """An error somebody else worded: its class may be written down, its message may not."""


def _vendor_refuses(*seat):
    raise _Vendor(f"request to https://user:{_PASSWORD}@vendor.example failed")


def test_a_question_whose_key_cannot_be_opened_fails_on_its_row_and_is_not_answered_on_the_workers(db, checkout, capsys):  # noqa: F811
    qid, built, _ = _ask(db, _questions._said(_questions.TURKISH), checkout, own_key_for=_refuse)
    q = ask_store.one(db, qid)
    assert built == [], "a client was built, on the worker's key, for a question whose asker stored their own"
    assert (q.state, q.error, q.answer, q.charged_usd) == ("failed", "setup:WorkerError", None, None)
    assert _question_owner(db, qid) == (None,) and _questions._charges(db, qid) == []
    # AND THE JOURNAL SAYS WHICH INSTALLATION AND WHY: the row holds a code word, and printed alone it told the
    # operator of a key that would not open nothing they could act on.
    said = capsys.readouterr().err
    assert f"installation {_questions.I} stored a key of its own" in said and WHY in said, said


def test_a_failure_somebody_else_worded_is_journalled_by_its_class_alone(db, checkout, local_fetch, capsys):  # noqa: F811
    """The control of the two tests that read a reason in the journal: only our own words are written down."""
    _questions._install(db)
    qid, _ = _questions._ask(db)
    ask_job.run(db, _questions._job(db, qid), token_for=lambda i: "tok", checkout=checkout, client_for=_vendor_refuses,
                own_key_for=lambda conn, inst: OWN)
    _scans._install(db)
    sid = _scans._queue(db)
    code_scan_job.run(db, _scans._job(db, sid), token_for=lambda i: "tok", client_for=_vendor_refuses,
                      own_key_for=lambda conn, inst: OWN)
    said = capsys.readouterr().err
    assert said.count("setup:_Vendor") == 2, said                       # both failed here, and said so by class
    assert _PASSWORD not in said and "vendor.example" not in said, "a message nobody vetted was written to the journal"


# --- the code scan ------------------------------------------------------------------------------------

def _scan_owner(db, scan_id):
    return db.execute("SELECT key_owner FROM code_scans WHERE scan_id = %s", (scan_id,)).fetchone()


def _scan(db, script, **kw):
    _scans._install(db)
    sid = _scans._queue(db)
    built: list = []
    llm = LLMClient(Config(), client=_questions._ScriptedSDK(script))
    code_scan_job.run(db, _scans._job(db, sid), token_for=lambda i: "tok",
                      client_for=lambda *seat: built.append(seat) or llm, **kw)
    return sid, built, llm


def _found():
    return [*_scans._submitted(_scans._finding()), _scans._written(_scans.TURKISH)]


def test_a_scan_of_an_installation_with_its_own_key_runs_on_it_and_says_so(db, local_fetch):  # noqa: F811
    asked: list = []
    sid, built, _ = _scan(db, _found(), own_key_for=lambda conn, inst: asked.append(inst) or OWN)
    assert asked == [_scans.I] and built == [("normal", OWN)]
    row, _ = code_scan_store.report(db, _scans.I, _scans.R)
    assert (row.scan_id, row.state) == (sid, "done") and _scan_owner(db, sid) == CUSTOMER


@pytest.mark.parametrize("kw", [{"own_key_for": lambda conn, inst: None}, {}], ids=["no key stored", "no reader"])
def test_a_scan_whose_account_stores_no_key_never_runs_on_the_workers(db, local_fetch, kw):  # noqa: F811
    """As the question: a key removed after the scan was asked for leaves it not completed, no client built."""
    sid, built, _ = _scan(db, _found(), **kw)
    assert built == [] and _scan_owner(db, sid) == (None,)
    (state, error), = db.execute("SELECT state, error FROM code_scans WHERE scan_id = %s", (sid,)).fetchall()
    assert (state, error) == ("failed", own_key.KEY_MISSING_WORD)


def test_a_scan_that_fails_after_its_client_stood_on_the_key_still_says_whose_it_was(db, local_fetch):  # noqa: F811
    script = [_questions._reply(_questions._text("no findings, and no call to submit them"), stop="end_turn")] * 3
    sid, _, _ = _scan(db, script, own_key_for=lambda conn, inst: OWN)
    state, error = db.execute("SELECT state, error FROM code_scans WHERE scan_id = %s", (sid,)).fetchone()
    assert state == "failed" and error, (state, error)
    assert _scan_owner(db, sid) == CUSTOMER


def test_a_scan_that_cannot_fetch_asks_for_no_key(db, monkeypatch):
    def refuse(repo, into, *, env, timeout):
        raise code_scan_job.fetch.FetchFailed("clone")

    monkeypatch.setattr(code_scan_job.fetch, "fetch", refuse)
    asked: list = []
    sid, built, _ = _scan(db, [], own_key_for=lambda conn, inst: asked.append(inst) or OWN)
    assert asked == [] and built == [] and _scan_owner(db, sid) == (None,)
    assert db.execute("SELECT state, error FROM code_scans WHERE scan_id = %s", (sid,)).fetchone() == ("failed", "clone")


def test_a_scan_whose_key_cannot_be_opened_fails_on_its_row_and_does_not_run_on_the_workers(db, local_fetch, capsys):  # noqa: F811
    sid, built, _ = _scan(db, _found(), own_key_for=_refuse)
    said = capsys.readouterr().err
    assert f"installation {_scans.I} stored a key of its own" in said and WHY in said, said
    state, error, charged = db.execute("SELECT state, error, charged_usd FROM code_scans WHERE scan_id = %s", (sid,)).fetchone()
    assert built == [] and (state, error, charged) == ("failed", "setup:WorkerError", None)
    assert _scan_owner(db, sid) == (None,) and _scans._charges(db, sid) == []


# --- the worker, and the columns ----------------------------------------------------------------------

def test_the_reader_the_worker_hands_both_jobs_opens_the_key_over_the_workers_own_settings(db, tmp_path, pair, monkeypatch):  # noqa: F811
    installation = 93_611
    _store(db, pair, installation, key=OWN)
    monkeypatch.setattr(handler, "_STATE", {"settings": _settings(tmp_path, pair), "tokens": object()})
    opened = handler._own_key_of(db, installation) == OWN
    assert opened and handler._own_key_of(db, installation + 1) is None


@pytest.mark.parametrize("table,key", [("console_questions", "question_id"), ("code_scans", "scan_id")])
def test_each_column_takes_customer_or_nothing(db, table, key):
    if table == "console_questions":
        _questions._install(db)
        ident, _ = _questions._ask(db)
    else:
        _scans._install(db)
        ident = _scans._queue(db)
    update = f"UPDATE {table} SET key_owner = %s WHERE {key} = %s"  # noqa: S608 - two table names written above
    for word in ("operator", "", "Customer"):
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(update, (word, ident))
    for word in (records.KEY_OWNER_CUSTOMER, None):                     # the control: its two values are taken
        db.execute(update, (word, ident))
