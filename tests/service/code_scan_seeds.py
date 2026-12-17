"""A code scan's account, repositories and findings, kept for the tests that read them when the page this server drew left (2026-12-11)."""
from __future__ import annotations

from diffox.look.scan_finding import Finding
from diffox.service import code_scan_store
from diffox.service.identity import console_code_scan_id
from tests.service import ledger_before, proto_seed
from tests.service.test_console import _install


IID = 42

API, WEB = "acme/api", "acme/web"

RID = proto_seed.repo_id(API)


REPORT = f"/console/i/{IID}/scan/{RID}"


def _finding(rank=1, *, severity="high", path="src/app.py", start=10, end=12, cwe="CWE-89", title="A finding", lang="en",
             **over) -> Finding:
    base = dict(rank=rank, severity=severity, path=path, line_start=start, line_end=end, cwe=cwe, cls="a class",
                attacker_path="the way in, in words", impact="what it costs, in words", fix="what to change, in words",
                excerpt=((start, "first line"), (start + 1, "second line")), title=title, lang=lang)
    base.update(over)
    return Finding(**base)

def _job_done(db, scan_id):
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_code_scan_id(scan_id),))

def _queued(db, repo=API, **over):
    ask = dict(installation_id=IID, repository_id=proto_seed.repo_id(repo), repo=repo, product="normal", lang="en",
               trigger="manual", requested_by=7)
    ask.update(over)
    return code_scan_store.queue_code_scan(db, **ask)

def _scanned(db, *findings, repo=API, head_sha="a" * 40, at=None):
    """A finished code scan of `repo` with `findings`, its job done; `at` is when it ended, since every `now()` of a test is one."""
    sid = _queued(db, repo)
    code_scan_store.settle(db, code_scan_store.get(db, sid), findings=list(findings), dropped=0, branch="main",
                           head_sha=head_sha, model="a-model", calls=3, cost_usd=0.1, seconds=2.0)
    _job_done(db, sid)
    if at is not None:
        db.execute("UPDATE code_scans SET scanned_at = %s WHERE scan_id = %s", (at, sid))
    return sid


def _account(db, *, status="allowed", balance="5.00", key=True):
    """The account a code scan is read over: allowed, credited, and storing its own key (step 6 of the own-key program),
    as the console's tests wrote it before the page this server drew left."""
    _install(db, IID, status=status)
    if balance is not None:
        ledger_before.credit(db, IID, balance)
    if key:
        db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
                   "'v1.sealed.console-test', 'Q7xa') ON CONFLICT (installation_id, provider) DO NOTHING", (IID,))
