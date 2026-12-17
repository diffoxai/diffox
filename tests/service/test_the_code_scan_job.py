"""The console's code scan (build plan part 3): its store (`code_scan_store`), its job (`code_scan_job`), its settlement at
no charge, the worker's routing, the queue's tier and the hourly forgetting.

No network and no model: the repository is a real git repository served bare from a temporary directory and fetched by
`security.fetch` itself (`tests/service/test_the_security_report.py`'s `served`), and the model is `LLMClient` over a
stand-in SDK that answers each request from a script with usage the real price table prices
(`tests/service/test_a_console_question_is_answered.py`'s). Every row a test reads is read by its own ids, because the
database is shared.
"""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox import pricing  # noqa: E402 - after the importorskip, on purpose
from diffox.config import Config  # noqa: E402
from diffox.llm.client import LLMClient  # noqa: E402
from diffox.look import scan  # noqa: E402
from diffox.security import fetch  # noqa: E402
from diffox.service import (  # noqa: E402
    code_scan_job, code_scan_store, deliveries, handler, own_key, queue, records, scan_job, states,
)
from diffox.service.identity import console_code_scan_id  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service.test_a_console_question_is_answered import _ScriptedSDK, _reply, _text, _use  # noqa: E402
from tests.service.test_the_diary_summary_job import _handler_world  # noqa: E402
from tests.service.test_the_security_report import _LOCAL, served  # noqa: E402, F401 - `served` is a fixture used here
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

I, R, R2 = 8_811, 9_911, 9_912
ASKER = 4_411


def _install(db, *, status="allowed", metered=True):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', %s) "
               "ON CONFLICT (installation_id) DO UPDATE SET status = EXCLUDED.status, uninstalled_at = NULL", (I, status))
    if metered:
        ledger_before.credit(db, I, "5.00")


def _queue(db, *, repository=R, product="normal", lang="tr", trigger="manual"):
    return code_scan_store.queue_code_scan(db, installation_id=I, repository_id=repository, repo="acme/app",
                                           product=product, lang=lang, trigger=trigger, requested_by=ASKER)


def _job(db, scan_id, attempts=1):
    row = db.execute("SELECT delivery_id, event, kind, body FROM webhook_deliveries WHERE delivery_id = %s",
                     (console_code_scan_id(scan_id),)).fetchone()
    return queue.Delivery(delivery_id=row[0], event=row[1], action=None, kind=row[2], body=bytes(row[3]),
                          signature_ok=True, received_at=datetime.now(timezone.utc), attempts=attempts)


@pytest.fixture
def local_fetch(monkeypatch, served):  # noqa: F811 - the imported fixture, asked for by name
    """The job's fetch, from the bare repository instead of github.com."""
    real = fetch.fetch
    monkeypatch.setattr(code_scan_job.fetch, "fetch", lambda repo, into, *, env, timeout: real(
        repo, into, env=env, timeout=timeout, url=f"file://{served.bare}", safe=_LOCAL))
    return served


#: The account's own key, as `handler._own_key` hands it: every scan here runs on one, since none ever runs on the worker's
#: (`code_scan_job.run`, `records.held_back`). The client the tests hand is built whatever key it is given.
def _OWN(conn, installation_id):
    return "sk-ant-own-test"


def _run(db, scan_id, script, *, attempts=1):
    sdk = _ScriptedSDK(script)
    llm = LLMClient(Config(), client=sdk)
    asked = []
    code_scan_job.run(db, _job(db, scan_id, attempts), token_for=lambda i: "tok",
                      own_key_for=_OWN, client_for=lambda product, *key: asked.append(product) or llm)
    return SimpleNamespace(sdk=sdk, llm=llm, asked=asked)


def _finding(**over):
    item = {"file": "src/pay.py", "lines": "2", "cwe": "CWE-798", "class": "Hard-coded live payment key",
            "severity": "critical", "attacker_path": "anyone who can read the repository has the key",
            "impact": "charges and refunds on the account", "refutation_checked": "it is a live-shaped key", "fix": "revoke it"}
    item.update(over)
    return item


def _submitted(*findings):
    return [_reply(_use("read_file", {"path": "src/pay.py"}, "t1")),
            _reply(_use("submit_findings", {"findings": list(findings)}, "t2"))]


def _written(*rows):
    return _reply(_text(json.dumps({"findings": list(rows)})), stop="end_turn")


TURKISH = {"n": 1, "title": "Depoda canlı ödeme anahtarı", "attacker_path": "depoyu okuyan anahtarı alır",
           "impact": "hesapta ödeme ve iade", "fix": "anahtarı iptal edin"}


def _charges(db, scan_id):
    """The ledger rows of one scan's charge, by the reference its writer spelled (`code-scan:<id>`, unique per scan until
    cleanup 8d of the own-key program deleted the writer; the rows written before stay)."""
    return db.execute("SELECT installation_id, amount_usd, kind FROM balance_events WHERE reference = %s",
                      (f"code-scan:{int(scan_id)}",)).fetchall()


class TestStore:
    def test_one_scan_waits_per_repository_and_a_settled_job_does_not_block_the_next(self, db):
        _install(db)
        first = _queue(db)
        assert first is not None and code_scan_store.get(db, first).state == "pending"
        assert _queue(db) is None
        assert _queue(db, repository=R2) is not None, "the control: another repository is not held back"
        # A BLOCK SETTLES THE JOB WITHOUT WRITING THE ROW: the row still reads `pending`, and must not stop the next scan.
        db.execute("UPDATE webhook_deliveries SET state = 'not_allowed' WHERE delivery_id = %s",
                   (console_code_scan_id(first),))
        assert _queue(db) is not None

    def test_two_presses_at_once_queue_one_scan(self, another_connection):
        """THE LOCK THAT MAKES "ONE WAITING SCAN PER REPOSITORY" TRUE FOR TWO CALLS AT ONCE. Looking for a
        waiting scan is a plain SELECT and queueing one a plain INSERT, so two overlapping requests (a double submit) both found
        none and both queued: two model scans, each charged. The test is two real connections, because one cannot overlap with
        itself: the first has queued and not committed; the second, asked now, must WAIT — an advisory lock request that was not
        granted, read from `pg_locks` and not guessed from a sleep — and, once the first commits, find its scan and queue none."""
        i, r = 8_901, 9_901  # ids no other test uses; no foreign key names an installation
        first, second = another_connection(), another_connection()
        asked = []

        def press(conn):
            try:
                asked.append(code_scan_store.queue_code_scan(conn, installation_id=i, repository_id=r, repo="acme/app",
                                                             product="normal", lang="tr", trigger="manual", requested_by=ASKER))
                conn.commit()
            except Exception as exc:  # a failure in the thread must reach the test and not die in it
                asked.append(exc)

        def waiting_for_the_lock() -> int:
            return first.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted AND classid = %s "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())",
                (code_scan_store.SCAN_LOCK,)).fetchone()[0]

        try:
            queued = code_scan_store.queue_code_scan(first, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                     lang="tr", trigger="manual", requested_by=ASKER)
            assert queued is not None, "positive control: the first press queues"
            presser = threading.Thread(target=press, args=(second,))
            presser.start()
            deadline, waiting = time.monotonic() + 10, 0
            while time.monotonic() < deadline and presser.is_alive() and not waiting:
                waiting = waiting_for_the_lock()
                time.sleep(0.02)
            assert waiting == 1 and presser.is_alive() and asked == [], "the second press did not wait for the first one's lock"
            first.commit()
            presser.join(timeout=10)
            assert not presser.is_alive(), "the second press never got past the lock"
            assert asked == [None], "the second press found the first one's scan and queued nothing"
            assert first.execute("SELECT count(*) FROM code_scans WHERE installation_id = %s AND repository_id = %s",
                                 (i, r)).fetchone()[0] == 1
        finally:
            first.rollback()
            second.rollback()
            # THE ROWS THE FIRST PRESS COMMITTED are ours to remove: the session's `db` connection cannot roll them back.
            first.execute("DELETE FROM code_scans WHERE installation_id = %s", (i,))
            first.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s", (i,))
            first.commit()

    def test_an_autocommit_connection_is_refused_before_anything_is_written(self, another_connection):
        """THE LOCK BINDS NOTHING ON AUTOCOMMIT (`reserve_engine_run` refuses it in the same way).
        Each statement there is its own transaction, so `pg_advisory_xact_lock` is released the instant it is taken and the look and
        the INSERT run with none held, while the call still answers well-formed. Handed one, the store raises before it writes
        anything. The control is the same call on the same connection once it has a transaction."""
        i, r = 8_902, 9_902  # ids no other test uses
        conn = another_connection()
        conn.autocommit = True
        try:
            with pytest.raises(ValueError, match="autocommit"):
                code_scan_store.queue_code_scan(conn, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                lang="tr", trigger="manual", requested_by=ASKER)
            assert conn.execute("SELECT count(*) FROM code_scans WHERE installation_id = %s", (i,)).fetchone()[0] == 0
            conn.autocommit = False
            assert code_scan_store.queue_code_scan(conn, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                   lang="tr", trigger="manual", requested_by=ASKER) is not None, (
                "positive control: a connection with a transaction queues")
        finally:
            conn.rollback()
            conn.autocommit = True  # whatever a store without the refusal committed, it committed here, and it is ours to remove
            conn.execute("DELETE FROM code_scans WHERE installation_id = %s", (i,))
            conn.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s", (i,))

    def test_a_press_waits_at_most_the_ceiling_for_the_lock(self, another_connection, monkeypatch):
        """`pg_advisory_xact_lock` WAITS FOREVER BY DEFAULT (`reserve_engine_run` sets a
        `lock_timeout` just before its own). With a first press that has queued and not ended its transaction, a second must give up
        at the ceiling with `LockNotAvailable`, that class and no other: the second connection carries a `statement_timeout` as a
        net, so a store that sets no ceiling fails here as `QueryCanceled` instead of hanging the suite. Once the first press is
        gone the same call goes through, which says what failed was the wait and nothing else."""
        monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 300)
        i, r = 8_903, 9_903  # ids no other test uses
        first, second = another_connection(), another_connection()
        try:
            assert code_scan_store.queue_code_scan(first, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                   lang="tr", trigger="manual", requested_by=ASKER) is not None, (
                "positive control: the first press queues")
            second.execute("SET statement_timeout = 4000")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                code_scan_store.queue_code_scan(second, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                lang="tr", trigger="manual", requested_by=ASKER)
            second.rollback()
            first.rollback()  # the first press's transaction ends, and with it the lock
            assert code_scan_store.queue_code_scan(second, installation_id=i, repository_id=r, repo="acme/app", product="normal",
                                                   lang="tr", trigger="manual", requested_by=ASKER) is not None, (
                "positive control: nothing holds the lock now")
        finally:
            first.rollback()
            second.rollback()

    @pytest.mark.parametrize("over", [{"product": "pro"}, {"trigger": "cron"}])
    def test_a_product_or_a_trigger_it_does_not_know_is_refused_before_anything_is_written(self, db, over):
        _install(db)
        before = db.execute("SELECT count(*) FROM code_scans WHERE installation_id = %s", (I,)).fetchone()[0]
        with pytest.raises(ValueError):
            _queue(db, **over)
        assert db.execute("SELECT count(*) FROM code_scans WHERE installation_id = %s", (I,)).fetchone()[0] == before

    def test_the_scan_waits_in_the_scans_tier(self, db):
        _install(db)
        sid = _queue(db)
        tier = db.execute(f"SELECT {states.CLAIM_TIER} FROM webhook_deliveries WHERE delivery_id = %(id)s",  # noqa: S608
                          {"id": console_code_scan_id(sid), "diary": list(states.DIARY_KINDS),
                           "console": list(states.CONSOLE_KINDS)}).fetchone()[0]
        assert tier == states.TIER_SCAN

    def test_scans_past_thirty_days_are_forgotten_and_their_charges_stay(self, db, local_fetch):
        _install(db)
        old = _queue(db)
        _run(db, old, [*_submitted(_finding()), _written(TURKISH)])
        db.execute("UPDATE code_scans SET queued_at = now() - interval '31 days' WHERE scan_id = %s", (old,))
        # A CHARGE WRITTEN BEFORE CLEANUP 8d, as its writer spelled it: forgetting the scan leaves it in the ledger.
        ledger_before.line(db, I, "-0.30", kind="code_scan", reference=f"code-scan:{old}")
        fresh = _queue(db, repository=R2)
        assert deliveries._code_scan_errand(db) >= 1
        assert code_scan_store.get(db, old) is None and code_scan_store.get(db, fresh) is not None
        assert db.execute("SELECT count(*) FROM code_findings WHERE scan_id = %s", (old,)).fetchone()[0] == 0
        assert len(_charges(db, old)) == 1, "the charge stays in the ledger"


class TestTheJob:
    def test_a_scan_writes_its_checked_findings_in_the_readers_language_and_is_settled_at_no_charge(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        ran = _run(db, sid, [*_submitted(_finding(), _finding(file="src/missing.py")), _written(TURKISH)])
        row, found = code_scan_store.report(db, I, R)
        assert row.scan_id == sid and (row.state, row.findings, row.dropped, row.calls) == ("done", 1, 1, 1)
        assert (row.branch, len(row.head_sha), row.model, row.lang, row.trigger) == (
            "main", 40, scan.SEATS["normal"][0], "tr", "manual")
        f = found[0]
        assert (f.title, f.attacker_path, f.fix, f.lang, f.path, f.line_start) == (
            TURKISH["title"], TURKISH["attacker_path"], TURKISH["fix"], "tr", "src/pay.py", 2)
        assert local_fetch.key not in f.excerpt[0][1] and f.excerpt[0][0] == 2, "the excerpt is masked"
        cost = ran.llm.dollars()
        assert cost and row.cost_usd == Decimal(str(cost))
        # NOTHING IS CHARGED (cleanup 8d): a measured zero, and the ledger holds the setup's credit and nothing more.
        assert (row.charged_usd, row.price_version) == (Decimal("0"), pricing.SCAN.tag)
        assert _charges(db, sid) == [] and ledger_before.lines(db, I) == 1
        first = ran.sdk.requests[0]
        assert first["model"] == scan.SEATS["normal"][0] and scan.GUARD in json.dumps(first["system"])
        top = json.dumps(first["messages"][0]["content"])
        assert "src/" in top and ".git" not in top, "the model read the tree without its .git, as measured"
        assert ran.asked == ["normal"]

    def test_an_ultra_repository_is_scanned_on_its_seat_and_priced_by_its_book(self, db, local_fetch):
        _install(db)
        sid = _queue(db, product="ultra")
        ran = _run(db, sid, [*_submitted(_finding()), _written(TURKISH)])
        row = code_scan_store.get(db, sid)
        assert ran.asked == ["ultra"] and ran.sdk.requests[0]["model"] == scan.SEATS["ultra"][0]
        assert row.model == scan.SEATS["ultra"][0]
        assert row.price_version == pricing.ULTRA_SCAN.tag
        assert row.price_version != pricing.SCAN.tag, "the control: the two products' books carry two tags"

    def test_a_scan_that_kept_nothing_is_done_with_zero_findings_and_asks_no_language_step(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        ran = _run(db, sid, _submitted())
        row = code_scan_store.get(db, sid)
        assert (row.state, row.findings, row.dropped) == ("done", 0, 0)
        assert len(ran.sdk.requests) == 2 and row.charged_usd == Decimal("0"), "settled (a failed scan keeps NULL)"

    def test_a_language_step_that_fails_keeps_the_findings_as_the_scan_wrote_them(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        _run(db, sid, [*_submitted(_finding()), _reply(_text("not json"), stop="end_turn")])
        row, found = code_scan_store.report(db, I, R)
        assert row.scan_id == sid and row.state == "done"
        assert (found[0].lang, found[0].title, found[0].fix) == ("en", "Hard-coded live payment key", "revoke it")

    def test_no_answer_fails_the_scan_records_its_cost_and_charges_nothing(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        ran = _run(db, sid, [_reply(_text("I looked around."), stop="end_turn"),
                             _reply(_text("Still nothing to submit."), stop="end_turn")])
        row = code_scan_store.get(db, sid)
        assert (row.state, row.error, row.findings, row.charged_usd) == ("failed", "no_answer", None, None)
        assert row.cost_usd == Decimal(str(ran.llm.dollars())) and row.cost_usd > 0
        assert len(ran.sdk.requests) == 2, "one nudge, as measured"
        assert _charges(db, sid) == []
        assert code_scan_store.report(db, I, R) == (None, []), "a scan that did not answer leaves no report"

    def test_a_scan_past_its_ceiling_fails_as_ceiling_and_is_not_charged(self, db, local_fetch, monkeypatch):
        _install(db)
        monkeypatch.setitem(scan.CEILING_USD, "normal", 0.0)
        sid = _queue(db)
        ran = _run(db, sid, _submitted(_finding()))
        row = code_scan_store.get(db, sid)
        assert (row.state, row.error, row.calls) == ("failed", "ceiling", None)
        assert len(ran.sdk.requests) == 1 and _charges(db, sid) == []

    def test_a_fetch_that_fails_says_its_word_before_any_model_is_asked(self, db, local_fetch, monkeypatch):
        _install(db)
        sid = _queue(db)
        monkeypatch.setattr(code_scan_job.fetch, "fetch",
                            lambda *a, **k: (_ for _ in ()).throw(fetch.FetchFailed("clone")))
        ran = _run(db, sid, [])
        row = code_scan_store.get(db, sid)
        assert (row.state, row.error, row.cost_usd) == ("failed", "clone", None)
        assert ran.asked == [] and ran.sdk.requests == []

    def test_a_model_error_is_this_scans_and_named_by_its_class(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        code_scan_job.run(db, _job(db, sid), token_for=lambda i: "tok",
                          own_key_for=_OWN, client_for=lambda product, *key: (_ for _ in ()).throw(RuntimeError("no seat")))
        row = code_scan_store.get(db, sid)
        assert (row.state, row.error) == ("failed", "setup:RuntimeError")

    def test_a_blocked_installation_is_not_scanned(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        _install(db, status="blocked", metered=False)
        ran = _run(db, sid, [])
        assert code_scan_store.get(db, sid).error == "not_allowed" and ran.asked == []

    def test_a_job_claimed_again_settles_nothing_and_asks_nothing(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        _run(db, sid, [*_submitted(_finding()), _written(TURKISH)])
        again = _run(db, sid, [], attempts=2)
        assert again.sdk.requests == [] and again.asked == [] and _charges(db, sid) == []
        assert code_scan_store.get(db, sid).state == "done", "control: the first claim settled it"

    def test_a_finished_scan_deletes_the_older_ones_of_its_repository(self, db, local_fetch):
        _install(db)
        older = _queue(db)
        _run(db, older, [*_submitted(_finding()), _written(TURKISH)])
        # A CHARGE WRITTEN BEFORE CLEANUP 8d, as its writer spelled it: deleting the scan leaves it in the ledger.
        ledger_before.line(db, I, "-0.30", kind="code_scan", reference=f"code-scan:{older}")
        newer = _queue(db)
        _run(db, newer, [*_submitted(), ])
        assert code_scan_store.get(db, older) is None and code_scan_store.get(db, newer).state == "done"
        scan, listed = code_scan_store.report(db, I, R)
        # THE OLDER SCAN'S FINDING STAYS ON THE NEWER ONE'S LIST while its code is still in the tree: the newer scan
        # reported nothing, so its own count is 0 and the row reads `kept`.
        assert scan.scan_id == newer and scan.findings == 0 and [f.state for f in listed] == ["kept"]
        assert len(_charges(db, older)) == 1, "the older scan's charge stays in the ledger"

    def test_a_body_that_is_not_a_code_scans_is_a_worker_error(self, db):
        _install(db)
        sid = _queue(db)
        bad = dataclasses.replace(_job(db, sid), body=b'{"scan": {"id": 1}}')
        with pytest.raises(WorkerError):
            code_scan_job.run(db, bad, token_for=lambda i: "tok", own_key_for=_OWN, client_for=lambda product, *key: None)


class _BrokenStream:
    """A stream the vendor opened and then lost before its final message: what it generated may have been billed, and nothing here
    saw the count (`LLMClient._send` writes that row's cost as unmeasured)."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        raise ConnectionResetError("the stream was lost")


class _RefusedStream:
    """A request the vendor refused before any stream opened (a credit balance at zero is one): nothing was generated."""

    def __enter__(self):
        raise ConnectionRefusedError("the request was refused")

    def __exit__(self, *exc):
        return False


class _BrokenSDK:
    def __init__(self, stream):
        self.requests, self.messages, self._stream = [], self, stream

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        return self._stream()


class TestWhatAFailureLeavesTheSchedule:
    """`code_scan_store._SPENT_SQL` is written against what THIS job writes when a scan fails after it read a commit: the word
    (`setup:` when there was no model client), the cost the model client's ledger totalled and the commit. Each case runs the real
    job and asks the schedule what it holds the repository to, so a word or a cost the job stops writing the way the schedule reads
    it fails here, and not in a bill. `test_the_scheduled_code_scan.py` holds the rule itself over rows written by hand."""

    def _failed(self, db, sid):
        """The row the job left and the commit the schedule holds the repository to (`None`: no commit held)."""
        row = code_scan_store.get(db, sid)
        assert row.state == "failed" and row.head_sha is not None, "a failure after the fetch records the commit it read"
        return row, code_scan_store._schedule_facts(db, I, R)[1]

    def _broken(self, db, sid, stream):
        sdk = _BrokenSDK(stream)
        llm = LLMClient(Config(), client=sdk)
        code_scan_job.run(db, _job(db, sid), token_for=lambda i: "tok", own_key_for=_OWN, client_for=lambda product, *key: llm)
        assert sdk.requests, "the model was asked: the failure is the stream's"
        return llm

    def test_a_scan_whose_key_was_removed_spent_nothing_and_holds_nothing(self, db, local_fetch):
        """No key when it ran (`own_key.KEY_MISSING_WORD`): no client was built, so it is tried again in a week, by which time
        the key may be back, and never held to the branch moving."""
        _install(db)
        sid = _queue(db)
        code_scan_job.run(db, _job(db, sid), token_for=lambda i: "tok", own_key_for=lambda conn, inst: None,
                          client_for=lambda product, *key: pytest.fail("no client is built without the account's key"))
        row, held = self._failed(db, sid)
        assert (row.error, row.cost_usd) == (own_key.KEY_MISSING_WORD, None)
        assert held is None, "tried again in a week once the key is back"

    def test_no_model_client_is_a_setup_failure_that_spent_nothing_and_holds_nothing(self, db, local_fetch):
        from diffox.llm.envfile import MissingKeyError  # noqa: PLC0415 - as the worker's own test does
        _install(db)
        sid = _queue(db)
        code_scan_job.run(db, _job(db, sid), token_for=lambda i: "tok",
                          own_key_for=_OWN, client_for=lambda product, *key: (_ for _ in ()).throw(MissingKeyError("ANTHROPIC_API_KEY")))
        row, held = self._failed(db, sid)
        assert row.error == f"{code_scan_store.SETUP_STAGE}MissingKeyError" and row.cost_usd is None and row.calls is None
        assert held is None, "tried again in a week once the key is mended"

    def test_a_request_refused_before_a_stream_opened_totals_a_known_zero_and_holds_nothing(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        llm = self._broken(db, sid, _RefusedStream)
        row, held = self._failed(db, sid)
        assert row.error == f"{code_scan_store.MODEL_STAGE}ConnectionRefusedError"
        assert llm.dollars() == 0.0 and row.cost_usd == 0 and row.cost_usd is not None, "a measured zero is not a missing one"
        assert held is None, "nothing was generated, so a week on it is tried again"

    def test_a_stream_lost_after_it_opened_has_no_cost_and_holds_the_repository_to_its_commit(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        llm = self._broken(db, sid, _BrokenStream)
        row, held = self._failed(db, sid)
        assert row.error == f"{code_scan_store.MODEL_STAGE}ConnectionResetError"
        assert llm.dollars() is None and row.cost_usd is None and row.calls is None, "the NULLs a missing key leaves too"
        assert held == row.head_sha, "the vendor may have billed it: not run again for a branch that did not move"

    def test_a_ceiling_holds_the_repository_to_the_commit_it_read(self, db, local_fetch, monkeypatch):
        _install(db)
        monkeypatch.setitem(scan.CEILING_USD, "normal", 0.0)
        sid = _queue(db)
        _run(db, sid, _submitted(_finding()))
        row, held = self._failed(db, sid)
        assert row.error == "ceiling" and row.cost_usd > 0, "the dollar the scan was stopped at"
        assert held == row.head_sha

    def test_a_scan_with_no_answer_holds_the_repository_to_the_commit_it_read(self, db, local_fetch):
        _install(db)
        sid = _queue(db)
        _run(db, sid, [_reply(_text("I looked around."), stop="end_turn"), _reply(_text("Still nothing."), stop="end_turn")])
        row, held = self._failed(db, sid)
        assert row.error == "no_answer" and row.cost_usd > 0
        assert held == row.head_sha


def test_the_worker_routes_a_code_scan_before_the_security_checks_and_hands_it_the_scan_client(db, monkeypatch):
    _handler_world(monkeypatch)
    seen = {}
    monkeypatch.setattr(code_scan_job, "run", lambda conn, d, *, token_for, client_for, own_key_for: seen.update(
        kind=d.kind, token=token_for(5), client_for=client_for, own_key_for=own_key_for))
    monkeypatch.setattr(scan_job, "run", lambda *a, **k: seen.update(scan_job=True))
    delivery = queue.Delivery(delivery_id="console-code-scan:1", event=states.KIND_CONSOLE_CODE_SCAN, action=None,
                              kind=states.KIND_CONSOLE_CODE_SCAN, body=b"{}", signature_ok=True,
                              received_at=datetime.now(timezone.utc), attempts=1)
    handler.review_delivery(db, delivery)
    assert seen == {"kind": states.KIND_CONSOLE_CODE_SCAN, "token": "minted", "client_for": code_scan_job.client_for_scans,
                    "own_key_for": handler._own_key_of}
    from diffox.llm.envfile import MissingKeyError
    with pytest.raises(MissingKeyError):
        code_scan_job.client_for_scans("normal")   # `_handler_world` cleared every key: the scan fails, and says why
