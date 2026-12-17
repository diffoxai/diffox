"""The console's security checks as queue jobs: one repository scanned, and the job that queues one per repository.

- `console_scan_start`: lists the installation's repositories with its token, newest push first, and queues a scan of
  each, or of the ones its body names. The installation webhook queues it, and so does the hourly errand for
  installations never scanned.
- `console_scan`: fetches the repository's default branch without its large files (`security.fetch`), runs the three
  checks, and writes the report (`scan_store.finish`), or writes why there is none (`scan_store.fail`).

NO MODEL AND NO CHARGE: nothing here spends money, and the checks are free by decision.
RUNS INSIDE THE CLAIM'S TRANSACTION and commits nothing; the worker does, like `ask_job`. The tree is removed before
the job returns, whatever happened.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from typing import Any, Callable, Optional

import psycopg

from diffox.security import agentcfg, deps, fetch, report, secrets
from diffox.service import engine as clone_engine
from diffox.service import github, scan_store
from diffox.service.queue import MAX_ATTEMPTS, Delivery
from diffox.service.states import KIND_CONSOLE_SCAN, KIND_CONSOLE_SCAN_START
from diffox.service.worker import WorkerError

#: The fetch's clock: D4b's slowest repository took 177 s, and a stopped clone is a `clone` failure on the page.
FETCH_TIMEOUT_S = 300
#: osv-scanner's clock for one tree; D4b's slowest scan was well under a minute.
OSV_TIMEOUT_S = 600


def run(conn: Any, delivery: Delivery, *, token_for: Callable[[int], str], wants: Callable[[str], bool],
        osv_binary: str = "osv-scanner", osv_db_dir: Optional[str] = None, gh: Any = github,
        clock: Callable[[], float] = time.monotonic) -> None:
    """`handler.review_delivery`'s scan jobs. `wants(repo)` is the switch (`settings.scans`), asked per repository."""
    if delivery.kind == KIND_CONSOLE_SCAN_START:
        return _start(conn, delivery, token_for=token_for, wants=wants, gh=gh)
    if delivery.kind == KIND_CONSOLE_SCAN:
        return _scan(conn, delivery, token_for=token_for, osv_binary=osv_binary, osv_db_dir=osv_db_dir, clock=clock)
    raise WorkerError(f"scan_job got a {delivery.kind} delivery")


def _start(conn: Any, delivery: Delivery, *, token_for: Callable[[int], str], wants: Callable[[str], bool],
           gh: Any) -> None:
    try:
        installation_id, named = scan_store.start_ids(delivery.body)
    except ValueError as exc:
        raise WorkerError(str(exc)) from None
    if not scan_store.allowed(conn, installation_id):
        return
    # NEWEST PUSH FIRST, so a large organisation's first report covers the repositories people work in before the
    # quiet ones; the claim takes a tier oldest-received first, which is this order.
    repositories = sorted(gh.installed_repositories(token_for(installation_id)),
                          key=lambda r: (r.pushed_at is None, -(r.pushed_at.timestamp() if r.pushed_at else 0)))
    wanted = None if named is None else set(named)
    queued = 0
    for repository in repositories:
        if (wanted is not None and repository.id not in wanted) or not wants(repository.full_name):
            continue
        if scan_store.queue_scan(conn, installation_id=installation_id, repository_id=repository.id,
                                 repo=repository.full_name) is not None:
            queued += 1
    print(f"diffox: security checks for installation {installation_id}: {queued} of {len(repositories)} repositories "
          "queued", file=sys.stderr)


def _scan(conn: Any, delivery: Delivery, *, token_for: Callable[[int], str], osv_binary: str,
          osv_db_dir: Optional[str], clock: Callable[[], float]) -> None:
    try:
        installation_id, scan_id = scan_store.job_ids(delivery.body)
    except ValueError as exc:
        raise WorkerError(str(exc)) from None
    row = scan_store.get(conn, scan_id)
    if row is None or row.state != scan_store.PENDING:
        # FORGOTTEN, OR SETTLED BY AN EARLIER ATTEMPT: nothing to do.
        return
    if row.installation_id != installation_id:
        raise WorkerError(f"scan {scan_id} belongs to another installation than its job names")
    if not scan_store.allowed(conn, installation_id):
        scan_store.fail(conn, scan_id, "not_allowed")
        return
    started = clock()
    work = tempfile.mkdtemp(prefix="diffox-scan-")
    try:
        try:
            # THE CLONE'S OWN ENVIRONMENT, as `ask_job` builds it: the token as a header and the prompt gate, nothing
            # inherited.
            env = clone_engine.clone_env(token_for(installation_id))
        except Exception as exc:  # noqa: BLE001 - retried, and on the last try written down as a fetch that could not happen
            # A TOKEN THAT CANNOT BE HAD IS RETRIED, AND WRITTEN DOWN ON THE LAST TRY. A GitHub 5xx or a timeout passes
            # on a later attempt, which the worker spaces out. Raised on the last one, the job would stop with the row
            # still `pending` and the page saying "not checked yet" about a repository it could not check, and nothing
            # queues a scan again before the next push. A database error is the worker's on every try.
            if isinstance(exc, psycopg.Error) or delivery.attempts < MAX_ATTEMPTS:
                raise
            scan_store.fail(conn, scan_id, "clone")
            print(f"diffox: security scan {scan_id} ({row.repo}) could not get a token: {type(exc).__name__}: "
                  f"{str(exc)[:200]}", file=sys.stderr)
            return
        try:
            got = fetch.fetch(row.repo, os.path.join(work, "repo"), env=env, timeout=FETCH_TIMEOUT_S)
        except fetch.FetchFailed as exc:
            scan_store.fail(conn, scan_id, exc.word)
            print(f"diffox: security scan {scan_id} ({row.repo}) could not fetch: {exc.word}", file=sys.stderr)
            return
        try:
            found_secrets = secrets.scan(got.root)
            found_deps = deps.scan(got.root, binary=osv_binary, db_dir=osv_db_dir, timeout=OSV_TIMEOUT_S)
            found_agent, config_files = agentcfg.scan(got.root)
        except Exception as exc:  # noqa: BLE001 - every error of a check is a failed check, said in the journal below
            # A CHECK THAT DID NOT ANSWER IS NO REPORT: writing the other two as if the third had found nothing is the
            # record of the wrong thing, so the scan fails whole and says which word to show. ANY error, not only the
            # scanner's: one this job did not catch would roll the claim back, and the scan would stay pending after
            # its job had stopped. A check reads a stranger's files, so the next attempt would fail the same way.
            scan_store.fail(conn, scan_id, "check")
            print(f"diffox: security scan {scan_id} ({row.repo}) failed in a check: {type(exc).__name__}: "
                  f"{str(exc)[:200]}", file=sys.stderr)
            return
    finally:
        shutil.rmtree(work, ignore_errors=True)
    answer = report.assemble(found_secrets, found_deps, found_agent, config_files)
    seconds = clock() - started
    scan_store.finish(conn, scan_id, branch=got.branch, head_sha=got.commit, left_out=got.left_out, report=answer,
                      seconds=seconds)
    print(f"diffox: security scan {scan_id} ({row.repo}) done in {seconds:.0f}s: {len(answer.of('secret'))} keys, "
          f"{len(answer.of('agent'))} agent settings, {len(answer.of('dependency'))} dependencies "
          f"({len(answer.lockfiles)} lockfiles, {answer.packages} packages)", file=sys.stderr)
