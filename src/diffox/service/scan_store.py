"""The console's security reports in the database: `repo_scans` and `scan_items` (see their block in `schema.sql`).

EVERY WRITE IS THE CALLER'S TRANSACTION AND NOTHING HERE COMMITS: the job writes its scan inside the claim's transaction,
like `ask_store`, so a scan and its job settle together.

WHO WRITES WHAT:
- the start job (`scan_job`) and the push webhook call `queue_scan`;
- the scan job calls `finish` or `fail`;
- the daily refresh calls `rematch_targets`, `apply_rematch` and `stale`;
- the hourly errand calls `forget_old` and `queue_missing_starts`;
- the console reads `latest`, `report` and `reports`.
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from diffox.security.report import KINDS, SEVERITIES, Item, Report
from diffox.service import records
from diffox.service.identity import console_scan_id, console_scan_start_id
from diffox.service.states import KIND_CONSOLE_SCAN, KIND_CONSOLE_SCAN_START, STATE_CLAIMED, STATE_PENDING

PENDING, DONE, FAILED = "pending", "done", "failed"
#: How long a scan is kept: the build plan's 30 days for the console's reports, the number the privacy page prints
#: (`%%KEPT_DAYS%%`, `test_legal_pages.py` holds the two equal). The latest one is refreshed weekly.
KEEP_DAYS = 30
#: A latest scan older than this is scanned again by the daily refresh, even when nobody pushed.
RESCAN_DAYS = 7
_RANK = {s: n for n, s in enumerate(SEVERITIES)}
#: The delivery states of a job that is still going to run: waiting to be claimed, or claimed and running.
NOT_WAITING_STATES = (STATE_PENDING, STATE_CLAIMED)
#: ONE DEFINITION OF A WAITING SCAN, for a row aliased `s` and one parameter, `list(NOT_WAITING_STATES)`: its row reads
#: `pending` AND its job is still in the queue. `queue_scan`, `queued_lately` and `latest` all read it, because the
#: queue, the button and the page must agree (CLAUDE.md, code: a gate and the value it selects search the same set).
#: `queued_lately` once had its own test, and it counted a scan the queue had given up on as queued a minute ago,
#: while the page called the same scan failed.
_WAITING_SQL = (f"s.state = '{PENDING}' AND EXISTS (SELECT 1 FROM webhook_deliveries d "
                "WHERE d.delivery_id = s.delivery_id AND d.state = ANY(%s))")


@dataclass(frozen=True)
class ScanRow:
    scan_id: int
    installation_id: int
    repository_id: int
    repo: str
    state: str
    error: Optional[str]
    branch: Optional[str]
    head_sha: Optional[str]
    files: Optional[int]
    lines: Optional[int]
    config_files: Optional[int]
    lockfiles: Optional[list]
    packages: Optional[int]
    ecosystems: Optional[list]
    left_out: Optional[int]
    seconds: Optional[float]
    queued_at: dt.datetime
    scanned_at: Optional[dt.datetime]
    rematched_at: Optional[dt.datetime]


_COLUMNS = ("scan_id", "installation_id", "repository_id", "repo", "state", "error", "branch", "head_sha", "files", "lines",
            "config_files", "lockfiles", "packages", "ecosystems", "left_out", "seconds", "queued_at", "scanned_at",
            "rematched_at")
_ITEM_COLUMNS = ("kind", "rule", "severity", "path", "line", "shown", "ecosystem", "package", "version", "fixed",
                 "advisories", "dev")


def allowed(conn: Any, installation_id: int) -> bool:
    """Installed and allowed: the only installations a scan is queued or read for. A block settles waiting jobs itself
    (`records.set_status`); this is the check for one queued or claimed in between."""
    row = conn.execute("SELECT status, uninstalled_at FROM installations WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    return row is not None and row[0] == "allowed" and row[1] is None


def job_body(installation_id: int, scan_id: int) -> bytes:
    """A scan job's body: the two ids, nothing else (the queue forgets bodies on its own clock)."""
    return json.dumps({"installation": {"id": int(installation_id)}, "scan": {"id": int(scan_id)}},
                      separators=(",", ":")).encode()


def start_body(installation_id: int, repository_ids: Optional[Sequence[int]] = None) -> bytes:
    """A start job's body: the installation, and the repositories to scan (`None` is every one it can see)."""
    return json.dumps({"installation": {"id": int(installation_id)},
                       "repositories": None if repository_ids is None else [int(r) for r in repository_ids]},
                      separators=(",", ":")).encode()


def job_ids(body: bytes) -> tuple[int, int]:
    """`(installation_id, scan_id)` from a scan job's body; a `ValueError` for a body `job_body` did not write."""
    try:
        payload = json.loads(body)
        return int(payload["installation"]["id"]), int(payload["scan"]["id"])
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        raise ValueError(f"not a scan job's body ({type(exc).__name__})") from None


def start_ids(body: bytes) -> tuple[int, Optional[list]]:
    """`(installation_id, repository_ids or None)` from a start job's body."""
    try:
        payload = json.loads(body)
        repos = payload.get("repositories")
        return int(payload["installation"]["id"]), (None if repos is None else [int(r) for r in repos])
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError) as exc:
        raise ValueError(f"not a scan start job's body ({type(exc).__name__})") from None


def queue_start(conn: Any, installation_id: int, *, key: str, repository_ids: Optional[Sequence[int]] = None) -> bool:
    """Queue the job that queues one scan per repository; whether it was written (the id is the job, per `key`)."""
    return records.queue_console_job(conn, console_scan_start_id(installation_id, key), event=KIND_CONSOLE_SCAN_START,
                                     kind=KIND_CONSOLE_SCAN_START, body=start_body(installation_id, repository_ids),
                                     installation_id=installation_id)


def queue_scan(conn: Any, *, installation_id: int, repository_id: int, repo: str,
               requested_by: Optional[int] = None) -> Optional[int]:
    """Queue one scan of `repo`; its `scan_id`, or None when one is already waiting for that repository. `requested_by` is
    the GitHub user id of the person who asked for it, `None` for one a push or the server queues.

    WAITING MEANS ITS JOB IS STILL IN THE QUEUE (pending or claimed), not that its row reads `pending`: a job a block
    settled never writes its row, and a row that would read `pending` for ever must not stop every later scan."""
    waiting = conn.execute(
        "SELECT 1 FROM repo_scans s WHERE s.installation_id = %s AND s.repository_id = %s AND " + _WAITING_SQL  # noqa: S608
        + " LIMIT 1", (installation_id, repository_id, list(NOT_WAITING_STATES))).fetchone()
    if waiting:
        return None
    scan_id = int(conn.execute("SELECT nextval(pg_get_serial_sequence('repo_scans', 'scan_id'))").fetchone()[0])
    delivery_id = console_scan_id(scan_id)
    conn.execute("INSERT INTO repo_scans (scan_id, installation_id, repository_id, repo, delivery_id, state, requested_by) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (scan_id, installation_id, repository_id, repo, delivery_id, PENDING, requested_by))
    if not records.queue_console_job(conn, delivery_id, event=KIND_CONSOLE_SCAN, kind=KIND_CONSOLE_SCAN,
                                     body=job_body(installation_id, scan_id), installation_id=installation_id):
        raise RuntimeError(f"the job {delivery_id} was already queued: a scan id was used twice")
    return scan_id


#: How soon a reader may ask for the same repository again (`scan_writes`): the fleet runs one scan at a time,
#: so a button pressed in a loop must not keep every other account's first report waiting.
AGAIN_AFTER_MINUTES = 10


def queued_lately(conn: Any, installation_id: int, repository_id: int, *, minutes: int = AGAIN_AFTER_MINUTES) -> bool:
    """Whether a scan of the repository was queued in the last `minutes` and finished or is still waiting: one written
    `failed`, and one the queue gave up on, do not hold the button back."""
    return conn.execute(
        "SELECT 1 FROM repo_scans s WHERE s.installation_id = %s AND s.repository_id = %s "  # noqa: S608
        "AND s.queued_at > now() - make_interval(mins => %s) AND (s.state = %s OR (" + _WAITING_SQL + ")) LIMIT 1",
        (installation_id, repository_id, minutes, DONE, list(NOT_WAITING_STATES))).fetchone() is not None


def get(conn: Any, scan_id: int) -> Optional[ScanRow]:
    row = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM repo_scans WHERE scan_id = %s",  # noqa: S608
                       (scan_id,)).fetchone()
    return ScanRow(*row) if row else None


def finish(conn: Any, scan_id: int, *, branch: str, head_sha: str, left_out: int, report: Report, seconds: float) -> None:
    """Write a scan's answer and its items, then delete the older scans of the same repository."""
    conn.execute(
        "UPDATE repo_scans SET state = %s, error = NULL, branch = %s, head_sha = %s, files = %s, lines = %s, "
        "config_files = %s, lockfiles = %s, packages = %s, ecosystems = %s, package_list = %s, left_out = %s, seconds = %s, "
        "scanned_at = now() WHERE scan_id = %s",
        (DONE, branch, head_sha, report.files, report.lines, report.config_files, list(report.lockfiles),
         report.packages, list(report.ecosystems), list(report.package_list), left_out, round(seconds, 1), scan_id))
    _write_items(conn, scan_id, report.items)
    conn.execute(
        "DELETE FROM repo_scans o USING repo_scans n WHERE n.scan_id = %s AND o.installation_id = n.installation_id "
        "AND o.repository_id = n.repository_id AND o.scan_id < n.scan_id AND o.state <> %s", (scan_id, PENDING))


def _write_items(conn: Any, scan_id: int, items: Sequence[Item]) -> None:
    for i in items:
        conn.execute(
            f"INSERT INTO scan_items (scan_id, {', '.join(_ITEM_COLUMNS)}) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (scan_id, i.kind, i.rule, i.severity, i.path, i.line, i.shown, i.ecosystem, i.package, i.version, i.fixed,
             list(i.advisories) if i.kind == "dependency" else None, i.dev if i.kind == "dependency" else None))


def fail(conn: Any, scan_id: int, word: str) -> None:
    """A scan that ended without an answer: `word` is the fetch's (`clone`, `empty`) or `check`."""
    conn.execute("UPDATE repo_scans SET state = %s, error = %s, scanned_at = now() WHERE scan_id = %s",
                 (FAILED, word, scan_id))


@dataclass(frozen=True)
class Latest:
    """One repository's row on Güvenlik: the last finished scan (None before the first), whether another is
    waiting, the last failure since then (a scan written `failed`, or one the queue gave up on), and per kind
    `(count, worst severity)` and whether the kind was read."""

    repository_id: int
    done: Optional[ScanRow]
    waiting: bool
    failed: Optional[ScanRow]
    counts: dict
    read: dict
    waiting_since: Optional[dt.datetime] = None


def latest(conn: Any, installation_id: int, repository_ids: Sequence[int]) -> "dict[int, Latest]":
    """Güvenlik's rows for `repository_ids` (the ones the reader may see), keyed by repository id."""
    if not repository_ids:
        return {}
    rows = [ScanRow(*r) for r in conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM repo_scans WHERE installation_id = %s AND repository_id = ANY(%s) "  # noqa: S608
        "ORDER BY scan_id DESC", (installation_id, list(repository_ids))).fetchall()]
    waiting_ids = {r[0] for r in conn.execute(
        "SELECT s.scan_id FROM repo_scans s WHERE s.installation_id = %s AND s.repository_id = ANY(%s) AND "  # noqa: S608
        + _WAITING_SQL, (installation_id, list(repository_ids), list(NOT_WAITING_STATES))).fetchall()}
    out: dict = {}
    for repo_id in repository_ids:
        mine = [r for r in rows if r.repository_id == repo_id]
        done = next((r for r in mine if r.state == DONE), None)
        # A SCAN THE QUEUE GAVE UP ON IS A FAILED ONE. Its row still says `pending`, but no job of it is waiting or
        # running, so nothing will settle it: a database error on the last try, a worker that died. The schema's comment
        # on `repo_scans` is the promise that the page tells it apart from a scan still waiting.
        failed = next((r for r in mine if (r.state == FAILED or (r.state == PENDING and r.scan_id not in waiting_ids))
                       and (done is None or r.scan_id > done.scan_id)), None)
        counts, read = {k: (0, None) for k in KINDS}, {k: False for k in KINDS}
        if done is not None:
            for kind, n, worst in _counts(conn, done.scan_id):
                counts[kind] = (n, worst)
            read = {"secret": bool(done.files), "agent": bool(done.config_files), "dependency": bool(done.lockfiles)}
        waits = [r.queued_at for r in mine if r.scan_id in waiting_ids]
        out[repo_id] = Latest(repository_id=repo_id, done=done, waiting=bool(waits), failed=failed, counts=counts,
                              read=read, waiting_since=min(waits) if waits else None)
    return out


def _counts(conn: Any, scan_id: int) -> list:
    rows = conn.execute("SELECT kind, severity, count(*) FROM scan_items WHERE scan_id = %s GROUP BY kind, severity",
                        (scan_id,)).fetchall()
    by_kind: dict = {}
    for kind, severity, n in rows:
        total, worst = by_kind.get(kind, (0, None))
        if worst is None or _RANK[severity] < _RANK[worst]:
            worst = severity
        by_kind[kind] = (total + int(n), worst)
    return [(k, n, w) for k, (n, w) in by_kind.items()]


def report(conn: Any, installation_id: int, repository_id: int) -> "tuple[Optional[ScanRow], list[Item]]":
    """The report page's data: the last finished scan of the repository and its items, in the order they were written.
    ONE REPOSITORY OF `reports`, so the report and the security page read one answer."""
    return reports(conn, installation_id, [repository_id])[repository_id]


def reports(conn: Any, installation_id: int, repository_ids: Sequence[int]) -> "dict[int, tuple[Optional[ScanRow], list[Item]]]":
    """`report` for many repositories in two statements, keyed by repository id: each one's last finished scan and its
    items in the order they were written, `(None, [])` before the first. The security page reads every repository the
    reader may see through it (`console_scan.problems`)."""
    if not repository_ids:
        return {}
    scans = {int(r[2]): ScanRow(*r) for r in conn.execute(
        f"SELECT DISTINCT ON (repository_id) {', '.join(_COLUMNS)} FROM repo_scans WHERE installation_id = %s "  # noqa: S608
        "AND repository_id = ANY(%s) AND state = %s ORDER BY repository_id, scan_id DESC",
        (installation_id, list(repository_ids), DONE)).fetchall()}
    items: dict = {}
    if scans:
        for scan_id, k, r, s, p, ln, sh, e, pk, v, f, a, d in conn.execute(
                f"SELECT scan_id, {', '.join(_ITEM_COLUMNS)} FROM scan_items WHERE scan_id = ANY(%s) "  # noqa: S608
                "ORDER BY item_id", ([scan.scan_id for scan in scans.values()],)).fetchall():
            items.setdefault(int(scan_id), []).append(
                Item(kind=k, rule=r, severity=s, path=p, line=ln, shown=sh, ecosystem=e, package=pk, version=v, fixed=f,
                     advisories=tuple(a or ()), dev=bool(d)))
    return {int(rid): ((scans[int(rid)], items.get(scans[int(rid)].scan_id, [])) if int(rid) in scans else (None, []))
            for rid in repository_ids}


def agent_places(conn: Any, scan_ids: Sequence[int]) -> "dict[int, list[tuple[str, int]]]":
    """Where the agent and CI rules flagged something, by scan: `(path, line)` for each such item that names a line.

    WHAT THE CODE SCAN'S SECTION COMPARES ITS FINDINGS' PLACES TO (`code_scan_store.without_twins`): the model reads the same
    agent and CI files the rules do, so the two can say one thing twice, and the page draws it once, in the rules' section.
    `kind` is the table's own CHECK list's word (`security.report.KINDS`)."""
    places: dict = {}
    if not scan_ids:
        return places
    for scan_id, path, line in conn.execute(
            "SELECT scan_id, path, line FROM scan_items WHERE scan_id = ANY(%s) AND kind = 'agent' AND line IS NOT NULL "
            "ORDER BY item_id", (list(scan_ids),)).fetchall():
        places.setdefault(int(scan_id), []).append((path, int(line)))
    return places


def rematch_targets(conn: Any) -> "list[tuple[int, list]]":
    """`(scan_id, package_list)` of every repository's latest finished scan with a dependency list, for installations that are
    installed and allowed: the daily rematch's work."""
    return [(int(s), list(p)) for s, p in conn.execute(
        "SELECT DISTINCT ON (s.installation_id, s.repository_id) s.scan_id, s.package_list FROM repo_scans s "
        "JOIN installations i ON i.installation_id = s.installation_id "
        "WHERE s.state = %s AND i.uninstalled_at IS NULL AND i.status = 'allowed' "
        "ORDER BY s.installation_id, s.repository_id, s.scan_id DESC", (DONE,)).fetchall() if p]


def apply_rematch(conn: Any, scan_id: int, dependencies: Sequence[Item]) -> None:
    """Replace a scan's dependency items with a rematch's, keeping its other kinds."""
    conn.execute("DELETE FROM scan_items WHERE scan_id = %s AND kind = 'dependency'", (scan_id,))
    _write_items(conn, scan_id, dependencies)
    conn.execute("UPDATE repo_scans SET rematched_at = now() WHERE scan_id = %s", (scan_id,))


def stale(conn: Any, *, days: int = RESCAN_DAYS) -> "list[tuple[int, int, str]]":
    """`(installation_id, repository_id, repo)` whose latest finished scan is older than `days`, on installed, allowed
    installations: the daily refresh scans them again."""
    return [(int(i), int(r), str(n)) for i, r, n in conn.execute(
        "SELECT installation_id, repository_id, repo FROM (SELECT DISTINCT ON (s.installation_id, s.repository_id) "
        "s.installation_id, s.repository_id, s.repo, s.scanned_at FROM repo_scans s "
        "JOIN installations i ON i.installation_id = s.installation_id "
        "WHERE s.state = %s AND i.uninstalled_at IS NULL AND i.status = 'allowed' "
        "ORDER BY s.installation_id, s.repository_id, s.scan_id DESC) latest "
        "WHERE scanned_at < now() - make_interval(days => %s)", (DONE, days)).fetchall()]


def forget_old(conn: Any, *, days: int = KEEP_DAYS) -> int:
    """Delete scans queued more than `days` ago (their items go with them); how many."""
    return conn.execute("DELETE FROM repo_scans WHERE queued_at < now() - make_interval(days => %s)", (days,)).rowcount


def queue_missing_starts(conn: Any, *, day: str) -> int:
    """Queue a start for every installed, allowed installation that has no scan at all and no start waiting, keyed by the
    UTC `day` so the hourly errand queues it once a day at most; how many were queued. This is how installations that
    existed before the console's checks, and any whose installation webhook was missed, get their first report."""
    rows = conn.execute(
        "SELECT i.installation_id FROM installations i WHERE i.uninstalled_at IS NULL AND i.status = 'allowed' "
        "AND NOT EXISTS (SELECT 1 FROM repo_scans s WHERE s.installation_id = i.installation_id) "
        "AND NOT EXISTS (SELECT 1 FROM webhook_deliveries d WHERE d.installation_id = i.installation_id "
        "AND d.kind = %s AND d.state = ANY(%s))", (KIND_CONSOLE_SCAN_START, list(NOT_WAITING_STATES))).fetchall()
    return sum(1 for (iid,) in rows if queue_start(conn, int(iid), key=f"day-{day}"))
