"""The console's code scans in the database (build plan part 3): `code_scans` and `code_findings` (their block in
`schema.sql`).

EVERY WRITE IS THE CALLER'S TRANSACTION AND NOTHING HERE COMMITS, as in `scan_store` and `ask_store`: a scan is queued in the
request that asked for it, and its findings and its charge are written in the one transaction of the claim that ran its
job (`settle`), which the worker's release commits.

WHO WRITES WHAT:
- whoever asks for a scan calls `queue_code_scan`, having asked the rest: the switch, the reader's right to the repository,
  the balance;
- the job (`code_scan_job`) calls `settle` or `fail`;
- the hourly errand calls `forget_old`, and `queue_due` for the repositories whose own settings switch the scheduled scan on.

A SCAN THAT NEVER RAN IS NOT A SCAN THAT FOUND NOTHING (CLAUDE.md, records). A finished scan reads `done` with its `findings`
count, 0 included. One that stopped reads `failed` with a code word. One whose job the queue gave up on still reads
`pending`, and `WAITING_SQL` is what tells it apart from one still waiting, as in `scan_store`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Collection, Mapping, NamedTuple, Optional, Sequence

import psycopg.errors

from diffox import pricing
from diffox.look.scan_finding import FOUND, GONE, NEW, SEVERITIES, STATES, Finding, cwe_key
from diffox.service import preferences, records, work_costs
from diffox.service.identity import console_code_scan_id
from diffox.service.own_key import KEY_MISSING_WORD
from diffox.service.scan_store import _WAITING_SQL as WAITING_SQL
from diffox.service.scan_store import KEEP_DAYS, NOT_WAITING_STATES
from diffox.service.states import KIND_CONSOLE_CODE_SCAN

PENDING, DONE, FAILED = "pending", "done", "failed"
#: Who asked for a scan: a person in the console, the account's own schedule, or a question that asked for a scan.
TRIGGERS = ("manual", "auto", "ask")
#: THE TWO STAGES A FAILURE'S WORD STARTS WITH, `<stage><error class>`, when a model step raised (`code_scan_job._word`): `setup:` when
#: there was no model client to ask, so nothing could have been spent, and `model:` once there was one. The schedule reads the first
#: (`_SPENT_SQL`), so the job and the schedule spell it from here and not each by hand.
SETUP_STAGE, MODEL_STAGE = "setup:", "model:"
#: THE NAMESPACE OF THE LOCK THAT MAKES "ONE WAITING SCAN PER REPOSITORY" TRUE FOR TWO CALLS AT ONCE, in `pg_advisory_xact_lock`'s
#: two-int form as `records`' own locks name theirs (here "CODS"); the second int is `hashtext` of the repository, so a collision
#: costs two repositories a wait and can never let two scans of one through.
SCAN_LOCK = 0x434F4453

_COLUMNS = ("scan_id", "installation_id", "repository_id", "repo", "product", "lang", "trigger", "requested_by", "state",
            "error", "branch", "head_sha", "model", "calls", "findings", "dropped", "cost_usd", "charged_usd",
            "price_version", "seconds", "queued_at", "scanned_at")
_FINDING_COLUMNS = ("rank", "severity", "title", "path", "line_start", "line_end", "cwe", "class", "excerpt",
                    "attacker_path", "impact", "fix", "lang")
#: THE FINDINGS A SCAN REPORTED ITSELF, of `STATES`: what `code_scans.findings` counts, so that column still says what the scan
#: found. The rows it carried from an earlier scan are counted by `latest`, as the page draws them.
_REPORTED = (FOUND, NEW)


def fingerprint(path: str, excerpt: Sequence, *, lines: tuple, cwe: Optional[str]) -> str:
    """A finding's identity across scans: a hash of its file and of the masked text of the lines it names, with no line
    numbers. The same code moved down a file keeps its fingerprint; changed code gets another one. A reader's closing
    (`close`) is keyed by it.

    NO LINE NUMBER, ON PURPOSE: a line added above would change it, and a closed finding would open again on the next scan
    for code nobody touched. The price is that two findings on identical lines of one file are one fingerprint, and
    closing one closes both (`test_a_code_finding_stays_until_its_code_changes`).

    A FINDING WHOSE EXCERPT SHOWS NO LINE is keyed by its `lines` instead. Such a file's text is
    the secret (`look.scan._shows_no_line`: an env file, a key file), so nothing of it is stored to key by. Keyed by its path
    alone, closing one finding of an `.env` would close every finding of it, and a secret added to it later would arrive
    closed. Keyed by its lines, closing closes that one finding; one moved to other lines is a finding of its own.

    AND ITS CWE (`cwe_key`): a reader's closing was said of the issue the CWE named. Without
    it, a different issue the model put on exactly the same lines arrived closed, hidden. One issue the model merely
    relabels is asked about once more, which is the side to err on: a closing asked again costs a click, a hidden issue is a
    miss. Pass `cwe=""` to compare the code alone (`code_scan_job._same_issue`)."""
    if excerpt:
        body = "\n".join(str(line).rstrip() for _number, line in excerpt)
    else:
        body = f"#L{int(lines[0])}-{int(lines[1])}"
    text = path + "\n" + cwe_key(cwe) + "\n" + body
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _excerpt(stored: Any) -> tuple:
    return tuple((int(n), str(text)) for n, text in (stored or []))


@dataclass(frozen=True)
class CodeScanRow:
    scan_id: int
    installation_id: int
    repository_id: int
    repo: str
    product: str
    lang: str
    trigger: str
    requested_by: Optional[int]
    state: str
    error: Optional[str]
    branch: Optional[str]
    head_sha: Optional[str]
    model: Optional[str]
    calls: Optional[int]
    findings: Optional[int]
    dropped: Optional[int]
    cost_usd: Optional[Decimal]
    charged_usd: Optional[Decimal]
    price_version: Optional[str]
    seconds: Optional[Decimal]
    queued_at: dt.datetime
    scanned_at: Optional[dt.datetime]


def job_body(installation_id: int, scan_id: int) -> bytes:
    """A code scan job's body: the two ids, nothing else (the queue forgets bodies on its own clock)."""
    return json.dumps({"installation": {"id": int(installation_id)}, "code_scan": {"id": int(scan_id)}},
                      separators=(",", ":")).encode()


def job_ids(body: bytes) -> tuple[int, int]:
    """`(installation_id, scan_id)` from a job's body; a `ValueError` for a body `job_body` did not write."""
    try:
        payload = json.loads(body)
        return int(payload["installation"]["id"]), int(payload["code_scan"]["id"])
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        raise ValueError(f"not a code scan job's body ({type(exc).__name__})") from None


def queue_code_scan(conn: Any, *, installation_id: int, repository_id: int, repo: str, product: str, lang: str,
                    trigger: str, requested_by: Optional[int] = None) -> Optional[int]:
    """Queue one code scan of `repo` on `product` (a key of `pricing.SCAN_BOOKS`), its findings to be written in `lang`;
    its `scan_id`, or None when one is already waiting for that repository (`WAITING_SQL`: its job is still in the queue).

    A PRODUCT OR A TRIGGER THIS MODULE DOES NOT KNOW IS A `ValueError`, before anything is written: the table's CHECK is
    the second copy of both lists, and a row refused there would roll back the request that asked.

    ONE SCAN WAITS PER REPOSITORY EVEN WHEN TWO CALLS OVERLAP. Looking for a waiting scan is a plain SELECT and queueing one a
    plain INSERT, so two presses at once (a double submit) used to both find none and both queue: two model scans, each
    charged. The repository's lock is taken first and held to the end of the CALLER's transaction (`SCAN_LOCK`: the request
    that queued commits, and only then does the next one get past it and find the row), so every caller has the guarantee —
    the button, and a question or a schedule that comes to ask for a scan later.

    THE LOCK NEEDS A TRANSACTION OF ITS OWN AND WAITS AT MOST `records.RESERVE_LOCK_TIMEOUT_MS`, as `reserve_engine_run`'s does.
    An autocommit connection is a `ValueError`: each statement there is
    its own transaction, so the lock would be released the instant it was taken and the look and the INSERT would run with none
    held, while the answer stayed well-formed. And `pg_advisory_xact_lock` waits forever by default, so a second press would sit
    behind a first one that never ends its transaction: past the bound it RAISES `psycopg.errors.LockNotAvailable`, which the
    button's route catches (the reader is taken to the report) and a caller that comes later decides for itself. The ceiling is
    a `SET LOCAL`, so it lasts to the end of the caller's transaction, as it does for `reserve_engine_run`."""
    if product not in pricing.SCAN_BOOKS:
        raise ValueError(f"no code scan book for the product {product!r}")
    if trigger not in TRIGGERS:
        raise ValueError(f"{trigger!r} is not one of {TRIGGERS}")
    # 🔴 AN AUTOCOMMIT CONNECTION WOULD FAIL AT THIS SILENTLY, which is the trap `reserve_engine_run` (and the signup credit's
    # grant, while there was one) refuses in almost these words: `pg_advisory_xact_lock` is released the instant its own
    # statement commits, so the look and the INSERT below would run with no lock held and two overlapping calls would both
    # queue. Read as an ATTRIBUTE and not through `getattr(..., False)`: a driver that renamed it must raise here rather than
    # quietly report that every connection is fine. Before any work, because a refusal that comes after the work protects
    # nothing.
    if conn.autocommit:
        raise ValueError("queue_code_scan needs a transaction of its own; it was handed an autocommit connection, on which "
                         "the repository's lock does not bind")
    # A CEILING ON THE WAIT, BEFORE THE LOCK IT BOUNDS. `SET LOCAL` takes no parameters — the string IS the statement — so the
    # value is cast through `int` here and not passed, which is the argument `reserve_engine_run` makes about the same line.
    conn.execute(f"SET LOCAL lock_timeout = {int(records.RESERVE_LOCK_TIMEOUT_MS)}")
    conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))",
                 (SCAN_LOCK, f"{int(installation_id)}/{int(repository_id)}"))
    waiting = conn.execute(
        "SELECT 1 FROM code_scans s WHERE s.installation_id = %s AND s.repository_id = %s AND " + WAITING_SQL  # noqa: S608
        + " LIMIT 1", (installation_id, repository_id, list(NOT_WAITING_STATES))).fetchone()
    if waiting:
        return None
    scan_id = int(conn.execute("SELECT nextval(pg_get_serial_sequence('code_scans', 'scan_id'))").fetchone()[0])
    delivery_id = console_code_scan_id(scan_id)
    conn.execute(
        "INSERT INTO code_scans (scan_id, installation_id, repository_id, repo, delivery_id, product, lang, trigger, "
        "requested_by, state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (scan_id, installation_id, repository_id, repo, delivery_id, product, lang, trigger, requested_by, PENDING))
    if not records.queue_console_job(conn, delivery_id, event=KIND_CONSOLE_CODE_SCAN, kind=KIND_CONSOLE_CODE_SCAN,
                                     body=job_body(installation_id, scan_id), installation_id=installation_id):
        raise RuntimeError(f"the job {delivery_id} was already queued: a code scan id was used twice")
    return scan_id


def get(conn: Any, scan_id: int) -> Optional[CodeScanRow]:
    row = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM code_scans WHERE scan_id = %s",  # noqa: S608
                       (scan_id,)).fetchone()
    return CodeScanRow(*row) if row else None


def settle(conn: Any, row: CodeScanRow, *, findings: Sequence[Finding], dropped: int, branch: str, head_sha: str,
           model: str, calls: int, cost_usd: Optional[float], seconds: float,
           key_owner: Optional[str] = None) -> Optional[pricing.Charge]:
    """Write a finished scan, its findings and what it cost, and delete the older scans of the same repository — one
    transaction, the claim's. Answers the settlement (`pricing.Charge`: the tag written and the cost), or None when the
    scan was no longer pending (an earlier attempt settled it), in which case nothing is written. `cost_usd` None is a run
    that could not all be priced: the row keeps NULL and its tag says `/unmeasured` (`pricing.tag_for`).

    `findings` IS THE LATEST SCAN'S WHOLE LIST (`code_scan_job.keep`): the scan's own findings and the earlier ones it
    carried, each with its `state`. `first_seen` None is a finding reported for the first time, written as now. A finding
    handed in with `closed_at` was closed under another fingerprint (the same issue, its lines named differently this time),
    and stays closed under this one.

    NOTHING IS CHARGED (cleanup 8d of the own-key program): `charged_usd` 0 — a measured zero — no ledger line, and
    `cost_usd` kept."""
    cost = None if cost_usd is None else Decimal(str(cost_usd))
    settled = pricing.Charge(pricing.tag_for(cost, pricing.SCAN_BOOKS[row.product]), cost=cost)
    reported = sum(1 for f in findings if f.state in _REPORTED)
    cursor = conn.execute(
        "UPDATE code_scans SET state = %s, error = NULL, branch = %s, head_sha = %s, model = %s, calls = %s, findings = %s, "
        "dropped = %s, cost_usd = %s, charged_usd = %s, price_version = %s, seconds = %s, key_owner = %s, "
        "scanned_at = now() WHERE scan_id = %s AND state = %s",
        (DONE, branch, head_sha, model, calls, reported, dropped, None if cost_usd is None else str(cost_usd),
         "0", settled.tag, round(seconds, 1), key_owner, row.scan_id, PENDING))
    if cursor.rowcount != 1:
        return None
    work_costs.keep_scan(conn, row.scan_id)
    for f in findings:
        if f.state not in STATES:
            raise ValueError(f"a code finding's state must be one of {STATES}, not {f.state!r}")
        conn.execute(
            f"INSERT INTO code_findings (scan_id, {', '.join(_FINDING_COLUMNS)}, state, first_seen_at) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, COALESCE(%s, now()))",
            (row.scan_id, f.rank, f.severity, f.title, f.path, f.line_start, f.line_end, f.cwe, f.cls,
             json.dumps([[n, text] for n, text in f.excerpt], ensure_ascii=False), f.attacker_path, f.impact, f.fix,
             f.lang, f.state, f.first_seen))
        if f.closed_at is not None and f.state != GONE:
            conn.execute(
                "INSERT INTO code_finding_closures (installation_id, repository_id, fingerprint, closed_at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (row.installation_id, row.repository_id, fingerprint(f.path, f.excerpt, lines=(f.line_start, f.line_end), cwe=f.cwe), f.closed_at))
    conn.execute(
        "DELETE FROM code_scans o USING code_scans n WHERE n.scan_id = %s AND o.installation_id = n.installation_id "
        "AND o.repository_id = n.repository_id AND o.scan_id < n.scan_id AND o.state <> %s", (row.scan_id, PENDING))
    return settled


def fail(conn: Any, scan_id: int, word: str, *, seconds: Optional[float] = None, cost_usd: Optional[float] = None,
         model: Optional[str] = None, calls: Optional[int] = None, branch: Optional[str] = None,
         head_sha: Optional[str] = None, key_owner: Optional[str] = None) -> bool:
    """A scan that ended without findings to show: `word` is the fetch's (`clone`, `empty`), `not_allowed`, `no_answer`,
    `carry` (the earlier findings could not be carried, `code_scan_job.keep`), `ceiling`, or `model:<error>` /
    `setup:<error>`. What was measured before it stopped is kept; NOT CHARGED. Answers whether a pending scan was settled."""
    ended = conn.execute(
        "UPDATE code_scans SET state = %s, error = %s, seconds = %s, cost_usd = %s, model = %s, calls = %s, branch = %s, "
        "head_sha = %s, key_owner = %s, scanned_at = now() WHERE scan_id = %s AND state = %s",
        (FAILED, word, None if seconds is None else round(seconds, 1), None if cost_usd is None else str(cost_usd), model,
         calls, branch, head_sha, key_owner, scan_id, PENDING)).rowcount == 1
    if ended:
        work_costs.keep_scan(conn, scan_id)
    return ended


def report(conn: Any, installation_id: int, repository_id: int) -> "tuple[Optional[CodeScanRow], list[Finding]]":
    """The last finished code scan of a repository and its whole list in rank order, or `(None, [])` before the first. Each
    finding carries its `state`, when it was first seen, its row, and when a reader closed it (`close`), None if open.
    ONE REPOSITORY OF `reports`, so the report and the security page read one answer."""
    return reports(conn, installation_id, [repository_id])[repository_id]


def reports(conn: Any, installation_id: int,
            repository_ids: Sequence[int]) -> "dict[int, tuple[Optional[CodeScanRow], list[Finding]]]":
    """`report` for many repositories in three statements, keyed by repository id: each one's last finished code scan and
    its whole list in rank order, `(None, [])` before the first. The security page reads every repository the code switch
    names among the reader's through it (`console_scan.problems`)."""
    if not repository_ids:
        return {}
    scans = {int(r[2]): CodeScanRow(*r) for r in conn.execute(
        f"SELECT DISTINCT ON (repository_id) {', '.join(_COLUMNS)} FROM code_scans WHERE installation_id = %s "  # noqa: S608
        "AND repository_id = ANY(%s) AND state = %s ORDER BY repository_id, scan_id DESC",
        (installation_id, list(repository_ids), DONE)).fetchall()}
    found: dict = {}
    if scans:
        closed = _closures(conn, installation_id, list(scans))
        repo_of = {scan.scan_id: rid for rid, scan in scans.items()}
        for (scan_id, rank, severity, title, path, start, end, cwe, cls, excerpt, attacker_path, impact, fix, lang, state,
             seen, finding_id) in conn.execute(
                f"SELECT scan_id, {', '.join(_FINDING_COLUMNS)}, state, first_seen_at, finding_id FROM code_findings "  # noqa: S608
                "WHERE scan_id = ANY(%s) ORDER BY scan_id, rank", (list(repo_of),)).fetchall():
            lines = _excerpt(excerpt)
            mine = closed.get(repo_of[int(scan_id)], {})
            found.setdefault(int(scan_id), []).append(Finding(
                rank=rank, severity=severity, title=title, path=path, line_start=start, line_end=end, cwe=cwe, cls=cls,
                excerpt=lines, attacker_path=attacker_path, impact=impact, fix=fix, lang=lang, state=state, first_seen=seen,
                finding_id=int(finding_id),
                closed_at=None if state == GONE else mine.get(fingerprint(path, lines, lines=(start, end), cwe=cwe))))
    return {int(rid): ((scans[int(rid)], found.get(scans[int(rid)].scan_id, [])) if int(rid) in scans else (None, []))
            for rid in repository_ids}


def _closures(conn: Any, installation_id: int, repository_ids: Sequence[int]) -> "dict[int, dict[str, dt.datetime]]":
    """The closed fingerprints of `repository_ids` and when each was closed, by repository id."""
    out: dict = {}
    for repo_id, mark, at in conn.execute(
            "SELECT repository_id, fingerprint, closed_at FROM code_finding_closures WHERE installation_id = %s "
            "AND repository_id = ANY(%s)", (installation_id, list(repository_ids))).fetchall():
        out.setdefault(int(repo_id), {})[mark] = at
    return out


#: THE FINDINGS A READER MAY CLOSE OR OPEN AGAIN, as SQL over `code_findings f JOIN code_scans s`: of this account's
#: repository (`%s`, `%s`), not `gone`, of its latest finished scan. ONE CONDITION for the console's door, which names a
#: finding by its row (`finding_mark`), and the API's, which names it by its fingerprint (`finding_by_mark`).
_CLOSABLE = ("s.installation_id = %s AND s.repository_id = %s AND f.state <> %s AND s.scan_id = "
             "(SELECT max(n.scan_id) FROM code_scans n WHERE n.installation_id = s.installation_id "
             "AND n.repository_id = s.repository_id AND n.state = %s)")


def finding_mark(conn: Any, installation_id: int, repository_id: int, finding_id: int) -> Optional[str]:
    """The fingerprint of an open finding of this repository's latest finished scan, or None for any other row: one of
    another repository or account, one of an older scan, or one that reads `gone`."""
    row = conn.execute(
        "SELECT f.path, f.excerpt, f.line_start, f.line_end, f.cwe FROM code_findings f JOIN code_scans s ON s.scan_id = f.scan_id "
        "WHERE f.finding_id = %s AND " + _CLOSABLE,
        (finding_id, installation_id, repository_id, GONE, DONE)).fetchone()
    return fingerprint(row[0], _excerpt(row[1]), lines=(row[2], row[3]), cwe=row[4]) if row else None


_finding_mark = finding_mark


def finding_by_mark(conn: Any, installation_id: int, repository_id: int, mark: str) -> Optional[int]:
    """The row of the finding of this repository's latest finished scan whose fingerprint is `mark`, or None: `finding_mark`
    the other way round, over the same findings (`_CLOSABLE`). The fingerprint is not stored on a finding, so each one's is
    made as `finding_mark` makes it."""
    for finding_id, path, excerpt, start, end, cwe in conn.execute(
            "SELECT f.finding_id, f.path, f.excerpt, f.line_start, f.line_end, f.cwe FROM code_findings f "
            "JOIN code_scans s ON s.scan_id = f.scan_id WHERE " + _CLOSABLE + " ORDER BY f.finding_id",
            (installation_id, repository_id, GONE, DONE)).fetchall():
        if fingerprint(path, _excerpt(excerpt), lines=(start, end), cwe=cwe) == mark:
            return int(finding_id)
    return None


def closed_at(conn: Any, installation_id: int, repository_id: int, mark: str) -> Optional[Any]:
    """When the finding with fingerprint `mark` was closed in this repository, or None while it is open."""
    row = conn.execute("SELECT closed_at FROM code_finding_closures WHERE installation_id = %s AND repository_id = %s "
                       "AND fingerprint = %s", (installation_id, repository_id, mark)).fetchone()
    return row[0] if row else None


def close(conn: Any, installation_id: int, repository_id: int, finding_id: int, *, closed_by: Optional[int]) -> bool:
    """Close one open finding of the repository's latest scan for good (one click, no
    reason asked). It stays closed while its code stays the same, on every later scan (`fingerprint`). Answers whether the
    finding was one this repository can close; closing a closed one again changes nothing and answers True."""
    mark = _finding_mark(conn, installation_id, repository_id, finding_id)
    if mark is None:
        return False
    conn.execute("INSERT INTO code_finding_closures (installation_id, repository_id, fingerprint, closed_by) "
                 "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING", (installation_id, repository_id, mark, closed_by))
    return True


def reopen(conn: Any, installation_id: int, repository_id: int, finding_id: int) -> bool:
    """Open a closed finding again ("Geri aç"). Answers whether the finding was one this repository can reopen; reopening an
    open one changes nothing and answers True."""
    mark = _finding_mark(conn, installation_id, repository_id, finding_id)
    if mark is None:
        return False
    conn.execute("DELETE FROM code_finding_closures WHERE installation_id = %s AND repository_id = %s AND fingerprint = %s",
                 (installation_id, repository_id, mark))
    return True


def is_twin(path: str, line_start: int, line_end: int, places: Collection[tuple[str, int]]) -> bool:
    """Whether a rule already flagged a line of `path` from `line_start` to `line_end`, given as `places`
    (`scan_store.agent_places`): the same thing on the same lines, which the report draws once, in the rules' section.

    A PLACE IS A FILE AND A LINE IN THE FINDING'S OWN RANGE, never the file alone: the model's finding about something else in
    a file a rule also flagged is not a twin, and a page must never lose a finding to a neighbour that says something else."""
    return any(p == path and line_start <= line <= line_end for p, line in places)


def without_twins(findings: Sequence[Finding], places: Collection[tuple[str, int]]) -> list[Finding]:
    """`findings` less the ones a rule already flagged at their place (`is_twin`), in their order."""
    return [f for f in findings if not is_twin(f.path, f.line_start, f.line_end, places)]


@dataclass(frozen=True)
class CodeLatest:
    """One repository's code scan as the overview's Kod column and the report's Kod section read it: the last finished
    scan (None before the first), whether another is waiting and since when, the last failure since the finished one (a
    scan written `failed`, or one the queue gave up on), and the finished one's `(findings, worst severity)` — the OPEN
    findings a page draws, so with the rules' twins, the `gone` rows and the ones a reader closed left out, and `(0, None)`
    before the first scan.
    `waiting_trigger` is who asked for the waiting scan (`TRIGGERS`: the button, the schedule, the question box), so the page
    can say how the scan it shows running began; `None` when none waits."""

    repository_id: int
    done: Optional[CodeScanRow]
    waiting: bool
    failed: Optional[CodeScanRow]
    counts: tuple
    waiting_since: Optional[dt.datetime] = None
    waiting_trigger: Optional[str] = None


def latest(conn: Any, installation_id: int, repository_ids: Sequence[int], *,
           twins: Optional[Mapping[int, Collection[tuple[str, int]]]] = None) -> "dict[int, CodeLatest]":
    """The Kod column's and section's state for `repository_ids` (the ones the reader may see), keyed by repository id.

    `twins` is where the rules flagged something, by repository id (`scan_store.agent_places` of its last report): the
    column counts what the section draws, so a finding at such a place is left out of both.

    A SCAN THE QUEUE GAVE UP ON IS A FAILED ONE, as in `scan_store.latest`: its row still reads `pending`, but no job of it
    is waiting or running, so nothing will settle it, and the page must not say "being scanned" about it for ever."""
    if not repository_ids:
        return {}
    rows = [CodeScanRow(*r) for r in conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM code_scans WHERE installation_id = %s AND repository_id = ANY(%s) "  # noqa: S608
        "ORDER BY scan_id DESC", (installation_id, list(repository_ids))).fetchall()]
    waiting_ids = {r[0] for r in conn.execute(
        "SELECT s.scan_id FROM code_scans s WHERE s.installation_id = %s AND s.repository_id = ANY(%s) AND "  # noqa: S608
        + WAITING_SQL, (installation_id, list(repository_ids), list(NOT_WAITING_STATES))).fetchall()}
    picked: dict = {}
    for repo_id in repository_ids:
        mine = [r for r in rows if r.repository_id == repo_id]
        done = next((r for r in mine if r.state == DONE), None)
        failed = next((r for r in mine if (r.state == FAILED or (r.state == PENDING and r.scan_id not in waiting_ids))
                       and (done is None or r.scan_id > done.scan_id)), None)
        picked[repo_id] = (done, failed, [r for r in mine if r.scan_id in waiting_ids])
    placed = _placed(conn, [done.scan_id for done, _failed, _waits in picked.values() if done is not None])
    closed = _closures(conn, installation_id, repository_ids)
    out: dict = {}
    for repo_id, (done, failed, waits) in picked.items():
        # WHAT THE PAGE DRAWS AS OPEN: not a `gone` row, and not one a reader closed.
        mine = closed.get(repo_id, {})
        counts = (_counts([p[:4] for p in placed.get(done.scan_id, ()) if p[4] != GONE and p[5] not in mine],
                          (twins or {}).get(repo_id, ())) if done is not None else (0, None))
        first = min(waits, key=lambda r: (r.queued_at, r.scan_id)) if waits else None
        out[repo_id] = CodeLatest(repository_id=repo_id, done=done, waiting=bool(waits), failed=failed, counts=counts,
                                  waiting_since=first.queued_at if first else None,
                                  waiting_trigger=first.trigger if first else None)
    return out


def _placed(conn: Any, scan_ids: Sequence[int]) -> "dict[int, list[tuple[str, int, int, str, str, str]]]":
    """Where each finding of `scan_ids` is, how severe it is, its `state` and its `fingerprint`, by scan:
    `(path, line_start, line_end, severity, state, fingerprint)`."""
    placed: dict = {}
    if not scan_ids:
        return placed
    for scan_id, path, start, end, severity, state, excerpt, cwe in conn.execute(
            "SELECT scan_id, path, line_start, line_end, severity, state, excerpt, cwe FROM code_findings "
            "WHERE scan_id = ANY(%s) ORDER BY rank", (list(scan_ids),)).fetchall():
        placed.setdefault(int(scan_id), []).append((path, int(start), int(end), severity, state,
                                                    fingerprint(path, _excerpt(excerpt), lines=(start, end), cwe=cwe)))
    return placed


def _counts(placed: Sequence[tuple], places: Collection[tuple[str, int]]) -> tuple:
    """`(findings, most severe)` of a scan's `placed` findings with the twins of `places` left out; the most severe is
    None when none is left (`SEVERITIES`' order: the most severe first)."""
    kept = [severity for path, start, end, severity in placed if not is_twin(path, start, end, places)]
    return len(kept), next((s for s in SEVERITIES if s in kept), None)


#: THE REPOSITORIES WHOSE OWN SETTINGS SWITCH THE SCHEDULED CODE SCAN ON, as `(installation_id, repository_id)` pairs, in SQL. The one
#: derivation of "is it on" in Python is `preferences.resolve_row(...).code_scan`; this only NARROWS to what that has to be asked of,
#: and `forget_old` keeps what the schedule remembers by with it. An entry that is not an object, or names no id, or an id too long for
#: a bigint (the cast would fail the whole query, for every repository), is not a pair.
_SCHEDULED_SQL = (
    "SELECT i.installation_id, (e.value ->> 'repository_id')::bigint AS repository_id FROM installations i, "
    "LATERAL jsonb_each(CASE WHEN jsonb_typeof(i.repository_settings) = 'object' THEN i.repository_settings "
    "ELSE '{}'::jsonb END) e WHERE jsonb_typeof(e.value) = 'object' AND e.value ->> 'code_scan' = '" + preferences.CODE_SCAN_ON + "' "
    "AND (e.value ->> 'repository_id') ~ '^[0-9]{1,18}$'")


def forget_old(conn: Any, *, days: int = KEEP_DAYS) -> int:
    """Delete code scans queued more than `days` ago (their findings go with them); how many. What they cost stays in
    `work_costs`.

    THE LATEST FINISHED SCAN (`done`) OF A REPOSITORY WHOSE OWN SETTINGS SWITCH THE SCHEDULED SCAN ON IS KEPT, whatever its age.
    The schedule asks two things of the database: when the repository was last scanned, and what commit that scan read. Forgotten
    after thirty days, a quiet repository would read as never scanned and be scanned again, and again every month, for a branch that
    had not moved: a charge for nothing, which is what "no change, no scan, no charge" promises against. The customer who
    switched it on also expects to open the report and find the last scan there. It goes when a newer finished one replaces it
    (`settle`) or when the switch is turned off and the thirty days have passed.

    IT IS THE LATEST FINISHED ONE AND NOT THE LATEST ONE THAT IS NOT WAITING: a scan that failed after
    it is no reason to keep the failed one instead. Kept by that rule, the finished scan went at thirty days while the failed one
    stayed, the commit the schedule compares against was gone, and the repository read as never finished and was scanned and charged
    again with no push. A failed attempt needs no keeping past its own week: `last_attempt` is read within seven days of it.

    `IS NOT DISTINCT FROM` AND NOT `=`: a repository with no finished scan at all, whose clone
    always fails, has no "latest finished" and the subquery is NULL. `c.scan_id = NULL` is NULL, `NOT (NULL AND ...)` is NULL, and a
    DELETE whose predicate is NULL deletes nothing, so every failed attempt of such a repository would have been kept for ever, past
    the thirty days. `IS NOT DISTINCT FROM` answers true or false and never NULL, so such an attempt is forgotten like any other. (The
    bot's own suggestion, `IS DISTINCT FROM`, sits inside the NOT and would turn the keeping rule over: it would forget the scan to keep.)

    A READER'S CLOSINGS GO WITH THE LAST SCAN OF THEIR REPOSITORY (`code_finding_closures`): a closing names a finding of a scan,
    and a repository with no scan left has none to name."""
    deleted = conn.execute(
        "DELETE FROM code_scans c WHERE c.queued_at < now() - make_interval(days => %(days)s) AND NOT ("
        "c.scan_id IS NOT DISTINCT FROM (SELECT max(n.scan_id) FROM code_scans n WHERE n.installation_id = c.installation_id "
        "AND n.repository_id = c.repository_id AND n.state = %(done)s) "
        "AND (c.installation_id, c.repository_id) IN (" + _SCHEDULED_SQL + "))",  # noqa: S608
        {"days": days, "done": DONE}).rowcount
    conn.execute("DELETE FROM code_finding_closures c WHERE NOT EXISTS (SELECT 1 FROM code_scans s "
                 "WHERE s.installation_id = c.installation_id AND s.repository_id = c.repository_id)")
    return deleted


#: HOW OFTEN A REPOSITORY IS SCANNED ON ITS OWN, in days at the most, and how many scans one hourly run queues: POLICIES and not
#: measurements. The week is a design choice; the run's ceiling keeps one switch of
#: two hundred repositories from putting two hundred scans in front of the workers in an hour, and what is left over is due
#: in the next hour and the hour after.
EVERY_DAYS = 7
PER_RUN = 10


def is_due(*, last_attempt: Optional[dt.datetime], scanned_head: Optional[str], branch_head: Optional[str],
           now: dt.datetime, every_days: int = EVERY_DAYS) -> bool:
    """Whether a repository whose own settings switch the scheduled scan on is due one now, from what the database knows.

    `last_attempt` is when it was last scanned or last tried (a scan that failed counts: the week is from the attempt, so a
    repository that cannot be read is tried once a week and not once an hour); `scanned_head` is the commit the newest attempt that
    READ one and MAY HAVE SPENT THE MODEL'S MONEY read (`_SPENT_SQL`): a finished scan, or one that failed after the model ran (a
    ceiling it hit, a model that gave no answer, a stream lost: the scans that spend the box's money and are not charged to the
    customer); `branch_head` is the default branch's tip as the newest finished free check of it (`repo_scans`, queued by every
    push to that branch) saw it, and only a check finished AFTER that attempt (`_schedule_facts` hands None for an older one): a
    check from before it can only say what the branch was when the attempt had yet to read it.

    - never tried: due, in the next run (the customer has just switched it on);
    - tried less than `every_days` ago: not due, however much the branch has moved (a scan the customer started by hand counts
      as an attempt, so one is not followed by another that week);
    - no attempt has read a commit and may have spent money (each failed before it could: the clone, an empty repository, a missing
      key, a model that refused every call): due, one attempt a week. Such an attempt spent nothing, so this is a job and not money;
    - the branch's tip is known and is not the commit the newest attempt read: due;
    - otherwise NOT DUE: no push since, so no scan and no charge, and no attempt that failed after spending the model's money is
      made again for a branch that did not move (one that always reaches its ceiling cost a dollar a
      week and was never charged for). A branch nobody has pushed to for thirty days has no free check left to compare
      (`scan_store.forget_old`), which reads as unchanged and not as unknown."""
    if last_attempt is None:
        return True
    if now - last_attempt < dt.timedelta(days=every_days):
        return False
    if scanned_head is None:
        return True
    return branch_head is not None and branch_head != scanned_head


class DueRun(NamedTuple):
    """What one hourly run of `queue_due` found and did, each figure its own: a run that queued nothing because nothing was due,
    one that queued nothing because nobody had money, and one whose errand died are three different records (CLAUDE.md)."""

    scheduled: int  #: repositories whose own settings switch the scan on, in an allowed account and named by the code switch
    due: int  #: of those, the ones `is_due` says
    queued: int
    over_limit: int  #: due, and left for a later hour by `PER_RUN`
    waiting: int  #: due, and a scan of it was already waiting (the lock's other half: none was queued)
    busy: int  #: due, and its lock was held past the wait: tried again next hour
    #: due, and left alone because the account stores no Anthropic key of its own (step 6 of the own-key program)
    no_key: int


def _lang_of(conn: Any, installation_id: int, default_lang: str) -> str:
    """The language findings are written in for an account's own schedule: the one it chose for its reviews, else the box's default
    (`records.installation_lang`: None means "has not chosen"). A reader's own language is what a press of the button uses; a
    schedule has no reader."""
    return records.installation_lang(conn, installation_id) or default_lang


def queue_due(conn: Any, settings: Any, *, limit: int = PER_RUN, every_days: int = EVERY_DAYS) -> DueRun:
    """Queue a scan for each repository that is due one (`is_due`), at most `limit` in this run, oldest first and never-scanned
    first; the run's `DueRun`. THE CALLER'S TRANSACTION, like every write here, and the hourly errand's.

    WHAT SWITCHES IT ON IS THE CUSTOMER'S, AND NOTHING ELSE (a customer may switch it on in the settings or press the
    button, but nothing automatic draws credit just because an account was opened; the switch is per repository,
    off until they turn it on). A repository is considered only when its own settings say `code_scan: on`, asked of
    `preferences.resolve_row` as the page asks it; its account is allowed and not uninstalled; and the code switch
    (`settings.code_scans`) names it, so an empty `DIFFOX_CODE_SCAN_REPOS` is the rollback and queues nothing here either.

    THE SCAN IS THE BUTTON'S: the repository's own product, charged when it finishes and not when it is queued, a failed one
    not at all, one waiting per repository (`queue_code_scan`'s lock, which this takes in a savepoint of its own so a repository
    whose lock is held costs that repository and not the run). Its trigger is `auto` and nobody requested it. AN ACCOUNT WITH
    NO KEY OF ITS OWN QUEUES NOTHING (step 6 of the own-key program), whatever its balance, and is counted (`DueRun.no_key`);
    one that stores a key runs the scan on it and is charged nothing. One gate, the one the button and a review ask
    (`records.held_back`)."""
    from diffox.service.settings import code_scans  # noqa: PLC0415 - the box's settings, asked only by the errand

    accounts = conn.execute(
        "SELECT i.installation_id, i.default_product, i.pr_review_cap, i.repository_settings FROM installations i "
        "WHERE i.status = 'allowed' AND i.uninstalled_at IS NULL AND i.installation_id IN "
        "(SELECT s.installation_id FROM (" + _SCHEDULED_SQL + ") s) ORDER BY i.installation_id").fetchall()  # noqa: S608
    now = conn.execute("SELECT now()").fetchone()[0]
    scheduled, due = 0, []
    for installation_id, default_product, cap, repositories in accounts:
        for key, entry in (repositories or {}).items():
            repository_id = entry.get("repository_id") if isinstance(entry, dict) else None
            if type(repository_id) is not int or repository_id <= 0:
                continue
            name = str(entry.get("repository", key))
            try:
                resolved = preferences.resolve_row((default_product, cap, repositories), name, repository_id=repository_id)
            except ValueError:
                continue  # a name no repository can have: Depolar says which in the journal, and a schedule has nothing to read
            if not resolved.code_scan or not code_scans(settings, name):
                continue
            scheduled += 1
            last, scanned_head, branch_head = _schedule_facts(conn, int(installation_id), repository_id)
            if is_due(last_attempt=last, scanned_head=scanned_head, branch_head=branch_head, now=now, every_days=every_days):
                due.append((last is not None, last or now, int(installation_id), repository_id, name, resolved))
    due.sort(key=lambda d: (d[0], d[1]))  # never tried first, then the one tried longest ago
    queued = over_limit = waiting = busy = no_key = 0
    held: dict = {}
    for _, _, installation_id, repository_id, name, resolved in due:
        if installation_id not in held:
            held[installation_id] = records.held_back(conn, installation_id)
        if held[installation_id] == records.HELD_NO_KEY:
            no_key += 1
            continue
        if queued >= limit:
            over_limit += 1
            continue
        product = pricing.book_for_arm(preferences.choose(resolved, settings, name).arm).mode
        try:
            with conn.transaction():
                scan_id = queue_code_scan(conn, installation_id=installation_id, repository_id=repository_id, repo=name,
                                          product=product, lang=_lang_of(conn, installation_id, settings.default_lang),
                                          trigger="auto", requested_by=None)
        except psycopg.errors.LockNotAvailable:
            busy += 1
            continue
        if scan_id is None:
            waiting += 1
        else:
            queued += 1
    return DueRun(scheduled, len(due), queued, over_limit, waiting, busy, no_key)


#: AN ATTEMPT THAT READ A COMMIT AND MAY HAVE SPENT THE MODEL'S MONEY, as a predicate on `code_scans`: a finished scan
#: (it always has its commit), or a failure that has a commit, whose word is not a `setup:` one and whose cost
#: is not a known zero. What `code_scan_job` writes, and the model client's own ledger (`LLMClient.dollars`), tell the cases apart:
#: - `setup:...` is a failure with no model client (`client_for` raised, a missing key), after the fetch and before any call:
#:   nothing was spent, and its cost is NULL because there was no ledger to total. Only the word separates it from the NULL below,
#:   which is why the word is asked and the cost alone is not.
#: - a cost of zero is a client whose every call was refused before a stream opened (`LLMClient._send`: nothing was generated, a
#:   known zero), a credit balance at zero among them: nothing was spent.
#: - a cost above zero is money, and a NULL beside a client is a call nobody saw the usage of (a stream lost after it opened, which
#:   the vendor may have billed): counted as spent. Wrongly held, the repository is scanned when its branch moves; wrongly
#:   retried, it costs the box a scan a week for a branch that did not move.
#: Held to the branch moving, a repository that spent nothing would not be tried again once the operator mended the key or the
#: credit. A NULL word is not a `setup:` one (the job always writes a word; the column allows none).
#: - `KEY_MISSING_WORD` is a scan whose account stored no key when it ran (`code_scan_job.run`, 2026-12-08): no client was built,
#:   so nothing was spent, and it is tried again in a week, by which time the key may be back.
_SPENT_SQL = ("state IN (%(done)s, %(failed)s) AND head_sha IS NOT NULL AND (state = %(done)s OR "
              f"((error IS NULL OR (left(error, {len(SETUP_STAGE)}) <> '{SETUP_STAGE}' AND error <> '{KEY_MISSING_WORD}')) "
              "AND (cost_usd IS NULL OR cost_usd > 0)))")


def _schedule_facts(conn: Any, installation_id: int, repository_id: int) -> tuple:
    """`(last attempt, the commit of the newest attempt that read one and may have spent the model's money, the default branch's tip
    as the newest finished free check saw it AFTER that attempt)` of a repository: `is_due`'s three inputs. EVERY STATE COUNTS AS AN
    ATTEMPT, a scan still waiting included: queued, it is the week's scan, and the hourly run does not find the repository due again
    every hour until it finishes.

    THE COMMIT IS THE NEWEST ATTEMPT'S THAT HAS ONE AND MAY HAVE SPENT THE MODEL'S MONEY (`_SPENT_SQL`): a scan that fails after the
    model ran has spent money the customer is not charged, and with only finished scans counted such a repository read as never
    finished and was run again every week for a branch that had not moved. A failure that spent nothing (a missing key; a model that
    refused every call before it began) is not held to the branch: it is tried again in a week, which is what fixes it once the cause
    is mended. One whose cost is unknown (a stream lost after it opened) is counted as spent.
    THE FREE CHECK'S TIP IS KEPT ONLY WHEN THE CHECK FINISHED AFTER THE LAST SCAN. A check that
    finished before that scan saw the branch before the scan read it, and the scan, which read the real tip, is the newer word. The
    two are not the same commit when a push left no check behind: its check failed (a failed check writes no commit), or it was
    dropped because another was waiting (`scan_store.queue_scan`, one per repository) and that one had already read the tip before
    it. Compared as it stood, the older check's commit differed from the scan's every week, and a scan was queued and charged
    each week for a branch that had not moved, until the old check was forgotten (thirty days). Read this way a push the schedule
    never heard of is missed until the next one and is never charged for, the cheaper way to be wrong."""
    last, scanned_head, scanned_at, branch_head, checked_at = conn.execute(
        "SELECT (SELECT max(COALESCE(scanned_at, queued_at)) FROM code_scans WHERE installation_id = %(i)s AND "
        "repository_id = %(r)s), "
        "(SELECT head_sha FROM code_scans WHERE installation_id = %(i)s AND repository_id = %(r)s AND " + _SPENT_SQL
        + " ORDER BY scan_id DESC LIMIT 1), "
        "(SELECT scanned_at FROM code_scans WHERE installation_id = %(i)s AND repository_id = %(r)s AND " + _SPENT_SQL
        + " ORDER BY scan_id DESC LIMIT 1), "
        "(SELECT head_sha FROM repo_scans WHERE installation_id = %(i)s AND repository_id = %(r)s AND state = %(done)s "
        "ORDER BY scan_id DESC LIMIT 1), "
        "(SELECT scanned_at FROM repo_scans WHERE installation_id = %(i)s AND repository_id = %(r)s AND state = %(done)s "
        "ORDER BY scan_id DESC LIMIT 1)", {"i": installation_id, "r": repository_id, "done": DONE, "failed": FAILED}).fetchone()  # noqa: S608
    if branch_head is not None and scanned_at is not None and (checked_at is None or checked_at <= scanned_at):
        branch_head = None
    return last, scanned_head, branch_head
