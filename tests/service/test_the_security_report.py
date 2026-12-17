"""The console's security report (build plan part 2): its store, its two jobs, the worker's routing and the queue's tier.

No network: the repository is a real git repository served bare from a temporary directory, built once per module
(`security.fetch` with a local URL), and osv-scanner's answer is REAL osv-scanner output
(`tests/security/fixtures/osv_uvlock_pyasn1.json`), so CI needs no binary. Every row a test reads is read by its own
ids, because the database is shared.
"""
from __future__ import annotations

import dataclasses
import os
import secrets as stdlib_secrets
import string
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.security import deps, fetch  # noqa: E402 - after the importorskip, on purpose
from diffox.service import handler, queue, scan_job, scan_store, states  # noqa: E402
from diffox.service.identity import console_scan_id  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.security.test_deps import FIXTURE  # noqa: E402
from tests.service.test_queue import LOCK_TIMEOUT_MS, _ago, _seed  # noqa: E402 - the queue tests' own seeding
from tests.service.test_the_diary_summary_job import _handler_world  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

I, R, R2 = 8_601, 9_701, 9_702
_PAIRS = [fetch.SAFE[i:i + 2] for i in range(0, len(fetch.SAFE), 2)]
_LOCAL = tuple(x for pair in _PAIRS if pair[1] != "protocol.file.allow=never" for x in pair)


def _stripe() -> str:
    # BUILT AT RUN TIME, never a literal in this file: a key shape in the source is what push protection refuses.
    return "sk_" + "live_" + "".join(stdlib_secrets.choice(string.ascii_letters + string.digits) for _ in range(32))


def _git(*argv, cwd):
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True,
                   env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), "GIT_AUTHOR_NAME": "a",
                        "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@x"})


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    """A one-commit repository with a live-shaped key, a remote MCP server and a lockfile, served bare. Built once per
    module: a job only fetches from it, into a directory of its own."""
    tmp_path = tmp_path_factory.mktemp("served")
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    key = _stripe()
    (work / "src" / "pay.py").write_text(f'x = 1\nSTRIPE = "{key}"\n', encoding="utf-8")
    (work / ".mcp.json").write_text('{"mcpServers": {"docs": {"type": "http", "url": "https://mcp.example.com/sse"}}}\n',
                                    encoding="utf-8")
    (work / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", cwd=work)
    _git("add", "-A", cwd=work)
    _git("commit", "-q", "-m", "one", cwd=work)
    bare = tmp_path / "served.git"
    _git("clone", "-q", "--bare", str(work), str(bare), cwd=tmp_path)
    _git("config", "uploadpack.allowFilter", "true", cwd=bare)
    _git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=bare)
    return SimpleNamespace(bare=bare, key=key)


@pytest.fixture
def local_fetch(monkeypatch, served):
    """`scan_job`'s fetch, from the bare repository instead of github.com, and osv-scanner's real answer for it."""
    real = fetch.fetch
    monkeypatch.setattr(scan_job.fetch, "fetch",
                        lambda repo, into, *, env, timeout: real(repo, into, env=env, timeout=timeout,
                                                                 url=f"file://{served.bare}", safe=_LOCAL))
    monkeypatch.setattr(scan_job.deps, "scan", lambda root, *, binary, db_dir, timeout: deps.summarise(
        FIXTURE.read_text(encoding="utf-8"), root="/tmp/repo"))
    return served


@pytest.fixture
def worker(admin, _scratch_database):
    """Worker connections, as `tests/service/test_queue.py`'s fixture hands them out (it depends on `admin` so it tears
    down first, and each connection commits its `lock_timeout`)."""
    opened = []

    def _open():
        conn = psycopg.connect(_scratch_database)
        conn.execute(f"SET lock_timeout = {LOCK_TIMEOUT_MS}")
        conn.commit()
        opened.append(conn)
        return conn

    try:
        yield _open
    finally:
        for conn in opened:
            conn.close()


def _install(db, iid=I, status="allowed"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', %s) "
               "ON CONFLICT (installation_id) DO UPDATE SET status = EXCLUDED.status, uninstalled_at = NULL", (iid, status))


def _job(db, delivery_id):
    row = db.execute("SELECT delivery_id, event, kind, body FROM webhook_deliveries WHERE delivery_id = %s",
                     (delivery_id,)).fetchone()
    return queue.Delivery(delivery_id=row[0], event=row[1], action=None, kind=row[2], body=bytes(row[3]), signature_ok=True,
                          received_at=datetime.now(timezone.utc), attempts=1)


def _run(db, delivery_id, **kw):
    scan_job.run(db, _job(db, delivery_id), token_for=lambda i: "tok", wants=kw.pop("wants", lambda repo: True), **kw)


class TestStore:
    def test_one_scan_waits_per_repository_and_a_settled_job_does_not_block_the_next(self, db):
        _install(db)
        first = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        assert first is not None and scan_store.get(db, first).state == "pending"
        assert scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app") is None
        # A BLOCK SETTLES THE JOB WITHOUT WRITING THE ROW: the row still reads `pending`, and must not stop the next scan.
        db.execute("UPDATE webhook_deliveries SET state = 'not_allowed' WHERE delivery_id = %s", (console_scan_id(first),))
        assert scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app") is not None

    def test_a_body_the_store_did_not_write_is_a_worker_error(self, db):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        bad = dataclasses.replace(_job(db, console_scan_id(sid)), body=b'{"scan": 1}')
        with pytest.raises(WorkerError):
            scan_job.run(db, bad, token_for=lambda i: "tok", wants=lambda repo: True)

    def test_the_hourly_errand_queues_a_first_report_once_a_day_and_only_for_allowed_installations(self, db):
        _install(db)
        _install(db, iid=I + 1, status="pending")
        assert scan_store.queue_missing_starts(db, day="2026-11-07") >= 1
        starts = {r[0] for r in db.execute("SELECT installation_id FROM webhook_deliveries WHERE kind = %s AND "
                                           "installation_id = ANY(%s)", (states.KIND_CONSOLE_SCAN_START, [I, I + 1]))}
        assert starts == {I}
        before = db.execute("SELECT count(*) FROM webhook_deliveries WHERE kind = %s AND installation_id = %s",
                            (states.KIND_CONSOLE_SCAN_START, I)).fetchone()[0]
        scan_store.queue_missing_starts(db, day="2026-11-07")
        assert db.execute("SELECT count(*) FROM webhook_deliveries WHERE kind = %s AND installation_id = %s",
                          (states.KIND_CONSOLE_SCAN_START, I)).fetchone()[0] == before


class TestScanJob:
    def test_a_scan_writes_its_report_masked_and_replaces_the_older_one(self, db, local_fetch):
        _install(db)
        older = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        _run(db, console_scan_id(older))
        newer = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        _run(db, console_scan_id(newer))
        assert scan_store.get(db, older) is None, "the older scan of the repository was deleted"
        scan, items = scan_store.report(db, I, R)
        assert scan.scan_id == newer and scan.state == "done" and scan.branch == "main" and len(scan.head_sha) == 40
        assert [(i.kind, i.severity) for i in items] == [("secret", "critical"), ("agent", "info"), ("dependency", "high")]
        secret = items[0]
        assert secret.path == "src/pay.py" and secret.line == 2 and local_fetch.key not in secret.shown
        dep = items[2]
        assert (dep.package, dep.version, dep.fixed, dep.path) == ("pyasn1", "0.6.4", "0.6.5", "uv.lock")
        latest = scan_store.latest(db, I, [R])[R]
        assert latest.counts == {"secret": (1, "critical"), "agent": (1, "info"), "dependency": (1, "high")}
        assert latest.read == {"secret": True, "agent": True, "dependency": True} and not latest.waiting

    def test_a_fetch_that_fails_and_a_check_that_fails_each_say_their_word(self, db, local_fetch, monkeypatch):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        monkeypatch.setattr(scan_job.fetch, "fetch", lambda *a, **k: (_ for _ in ()).throw(fetch.FetchFailed("clone")))
        _run(db, console_scan_id(sid))
        assert (scan_store.get(db, sid).state, scan_store.get(db, sid).error) == ("failed", "clone")
        monkeypatch.undo()
        real = fetch.fetch
        monkeypatch.setattr(scan_job.fetch, "fetch", lambda repo, into, *, env, timeout: real(
            repo, into, env=env, timeout=timeout, url=f"file://{local_fetch.bare}", safe=_LOCAL))
        monkeypatch.setattr(scan_job.deps, "scan", lambda *a, **k: (_ for _ in ()).throw(deps.DepScanFailed("exit 2")))
        again = scan_store.queue_scan(db, installation_id=I, repository_id=R2, repo="acme/web")
        _run(db, console_scan_id(again))
        assert (scan_store.get(db, again).state, scan_store.get(db, again).error) == ("failed", "check")
        assert scan_store.report(db, I, R2) == (None, []), "a check that did not answer leaves no report"

    @staticmethod
    def _try(db, sid, attempt):
        return dataclasses.replace(_job(db, console_scan_id(sid)), attempts=attempt)

    def test_a_scan_the_queue_gave_up_on_reads_as_could_not_be_checked_and_does_not_block_the_next(self, db):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        assert scan_store.latest(db, I, [R])[R].waiting and scan_store.queued_lately(db, I, R), "the control: waiting"
        db.execute("UPDATE webhook_deliveries SET state = %s WHERE delivery_id = %s",
                   (states.STATE_FAILED, console_scan_id(sid)))
        latest = scan_store.latest(db, I, [R])[R]
        assert scan_store.get(db, sid).state == "pending", "the row itself is untouched"
        assert not latest.waiting and latest.failed is not None and latest.failed.scan_id == sid
        # THE BUTTON AGREES WITH THE PAGE: "could not be checked", so "check now" is not held back as "checked lately".
        assert not scan_store.queued_lately(db, I, R)
        assert scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app") is not None

    def test_a_token_error_is_retried_and_written_down_as_a_fetch_on_the_last_try(self, db):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")

        def no_token(installation_id):
            raise RuntimeError(f"no installation token for {installation_id}: 502")
        with pytest.raises(RuntimeError):  # before the last try: the worker spaces it out and tries again
            scan_job.run(db, self._try(db, sid, queue.MAX_ATTEMPTS - 1), token_for=no_token, wants=lambda repo: True)
        assert scan_store.get(db, sid).state == "pending"
        scan_job.run(db, self._try(db, sid, queue.MAX_ATTEMPTS), token_for=no_token, wants=lambda repo: True)
        assert (scan_store.get(db, sid).state, scan_store.get(db, sid).error) == ("failed", "clone")

    def test_a_database_error_while_getting_the_token_reaches_the_worker_even_on_the_last_try(self, db):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")

        def lost(installation_id):
            raise psycopg.OperationalError("the connection was lost")
        with pytest.raises(psycopg.OperationalError):
            scan_job.run(db, self._try(db, sid, queue.MAX_ATTEMPTS), token_for=lost, wants=lambda repo: True)

    def test_any_error_in_a_check_fails_the_scan_instead_of_leaving_it_waiting(self, db, local_fetch, monkeypatch):
        # A reader's bug stands in for every error a check can raise on a stranger's files.
        _install(db)
        monkeypatch.setattr(scan_job.agentcfg, "scan", lambda root: [][0])
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        _run(db, console_scan_id(sid))
        assert (scan_store.get(db, sid).state, scan_store.get(db, sid).error) == ("failed", "check")

    def test_a_scanner_answer_that_is_not_json_fails_the_scan_instead_of_leaving_it_waiting(self, db, local_fetch,
                                                                                            monkeypatch):
        # THE REAL PARSER on a cut-off answer. An error the job does not catch rolls the claim back, so the row would
        # stay pending after its job had stopped running.
        _install(db)
        cut = FIXTURE.read_text(encoding="utf-8")[:200]
        monkeypatch.setattr(scan_job.deps, "scan", lambda root, **k: deps.summarise(cut, root=root))
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        _run(db, console_scan_id(sid))
        assert (scan_store.get(db, sid).state, scan_store.get(db, sid).error) == ("failed", "check")

    def test_an_installation_blocked_after_the_scan_was_queued_gets_no_scan(self, db, local_fetch):
        _install(db)
        sid = scan_store.queue_scan(db, installation_id=I, repository_id=R, repo="acme/app")
        _install(db, status="blocked")
        _run(db, console_scan_id(sid))
        assert (scan_store.get(db, sid).state, scan_store.get(db, sid).error) == ("failed", "not_allowed")


class TestStartJob:
    def _gh(self, *repos):
        return SimpleNamespace(installed_repositories=lambda token: [
            SimpleNamespace(id=rid, full_name=name, default_branch="main", pushed_at=at) for rid, name, at in repos])

    def test_every_repository_the_switch_names_is_queued_newest_push_first(self, db):
        _install(db)
        assert scan_store.queue_start(db, I, key="t1")
        now = datetime.now(timezone.utc)
        gh = self._gh((R, "acme/old", now - timedelta(days=30)), (R2, "acme/new", now), (R2 + 1, "acme/off", now))
        _run(db, f"console-scan-start:{I}:t1", gh=gh, wants=lambda repo: repo != "acme/off")
        rows = db.execute("SELECT repo FROM repo_scans WHERE installation_id = %s ORDER BY scan_id", (I,)).fetchall()
        assert [r[0] for r in rows] == ["acme/new", "acme/old"]

    def test_a_start_for_added_repositories_queues_only_those(self, db):
        _install(db)
        assert scan_store.queue_start(db, I, key="t2", repository_ids=[R])
        now = datetime.now(timezone.utc)
        _run(db, f"console-scan-start:{I}:t2", gh=self._gh((R, "acme/app", now), (R2, "acme/web", now)))
        assert [r[0] for r in db.execute("SELECT repo FROM repo_scans WHERE installation_id = %s", (I,))] == ["acme/app"]


def test_the_worker_routes_both_scan_kinds_to_the_scan_job_with_the_switch_and_osv_settings(db, monkeypatch):
    _handler_world(monkeypatch)
    seen = {}
    monkeypatch.setattr(scan_job, "run", lambda conn, d, **kw: seen.update({d.kind: kw}))
    # THE SECURITY CHECKS' TWO KINDS, NOT EVERY SCAN KIND: the code scan shares their tier and runs its own job
    # (`tests/service/test_the_code_scan_job.py` routes it), so a kind added to the tier is routed by a decision, not here.
    checks = (states.KIND_CONSOLE_SCAN, states.KIND_CONSOLE_SCAN_START)
    assert set(states.SCAN_KINDS) - set(checks) == {states.KIND_CONSOLE_CODE_SCAN}
    for kind in checks:
        handler.review_delivery(db, queue.Delivery(delivery_id=f"x:{kind}", event=kind, action=None, kind=kind,
                                                   body=b"{}", signature_ok=True,
                                                   received_at=datetime.now(timezone.utc), attempts=1))
    assert set(seen) == set(checks)
    for kw in seen.values():
        assert kw["osv_binary"] == "osv-scanner" and kw["osv_db_dir"] is None and kw["wants"]("acme/app") is False


def test_a_scan_waits_behind_questions_and_goes_before_the_diary(admin, worker):
    _seed(admin, "d-diary", received_at=_ago(90), kind="diary_summary")
    _seed(admin, "d-scan", received_at=_ago(80), kind=states.KIND_CONSOLE_SCAN)
    _seed(admin, "d-ask", received_at=_ago(70), kind="console_ask")
    _seed(admin, "d-review", received_at=_ago(10), kind="review")
    seen = []
    for _ in range(4):
        w = worker()
        got = queue.claim_next_fairly(w, worker="w1", slots=0)
        seen.append(got.delivery_id)
        queue.release(w, got.delivery_id, queue.Outcome.done())
    assert seen == ["d-review", "d-ask", "d-scan", "d-diary"]


@pytest.mark.parametrize("slots", [0, 1])
def test_the_fleet_runs_one_scan_at_a_time_and_a_full_set_of_question_seats_skips_no_scan(admin, worker, slots):
    for n in range(queue.CONSOLE_FLEET_SEATS):
        _seed(admin, f"d-ask-{n}", received_at=_ago(70 - n), installation=5_001 + n, kind="console_ask")
    _seed(admin, "d-ask-waiting", received_at=_ago(60), installation=5_050, kind="console_ask")
    _seed(admin, "d-scan-1", received_at=_ago(50), installation=5_101, kind=states.KIND_CONSOLE_SCAN)
    _seed(admin, "d-scan-2", received_at=_ago(40), installation=5_102, kind=states.KIND_CONSOLE_SCAN)
    held = []
    for n in range(queue.CONSOLE_FLEET_SEATS):
        w = worker()
        held.append((w, queue.claim_next_fairly(w, worker=f"w-ask-{n}", slots=slots).delivery_id))
    w = worker()
    got = queue.claim_next_fairly(w, worker="w-scan", slots=slots)
    assert got is not None and got.delivery_id == "d-scan-1", "a full set of question seats kept a scan waiting"
    other = worker()
    assert queue.claim_next_fairly(other, worker="w-more", slots=slots) is None, "a second scan ran beside the first"
    queue.release(w, "d-scan-1", queue.Outcome.done())
    w2 = worker()
    got = queue.claim_next_fairly(w2, worker="w-after", slots=slots)
    assert got is not None and got.delivery_id == "d-scan-2", "control: a freed scan seat takes the next scan"
    queue.release(w2, "d-scan-2", queue.Outcome.done())
    for c, did in held:
        queue.release(c, did, queue.Outcome.done())


def test_the_scan_seat_is_no_installations_key_and_none_of_the_questions():
    keys = set(queue.SCAN_FLEET_KEYS)
    assert len(keys) == queue.SCAN_FLEET_SEATS and not keys & set(queue.CONSOLE_FLEET_KEYS)
    assert 0 not in keys and max(keys) < (1 << queue._SLOT_BITS) <= queue._fairness_key(1, 0)
