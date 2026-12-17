"""The console's code scan as a queue job (build plan part 3): one repository's default branch, fetched as the security
checks fetch it (`security.fetch`), read by a model for exploitable flaws (`look.scan`), and its findings and price written
— or why there are none.

THE ORDER IS READS, THE WORK, THEN ONE WRITE, as in `ask_job`. The row comes first. Then the work: the fetch, the scan, the
check of every file and line it named (`look.scan.checked`), the reader's language (`look.scan.present`), and the earlier
scan's findings still in the code (`keep`). Then one write: the findings and their charge (`code_scan_store.settle`), or the
failure (`code_scan_store.fail`). A failure of
anything but the database is this scan's, written with a code word. A failure of the database is raised to the worker,
which retries the job as it retries any job.

A FAILED SCAN IS NOT CHARGED AND NOT TRIED AGAIN, for `ask_job`'s reason: the person is told it did not finish and asks
again, and a model that gave no answer once is not paid to give none twice. What it cost is still recorded on its row. A
scan that reached its ceiling (`look.scan.CEILING_USD`) is one of these.

THE TREE IS `security.fetch`'s, WITHOUT ITS `.git`: the measured scans read trees built the same way
(files under 1 MB, symlinks as plain files, LFS off, no `.git`),
and nothing here reads history. It is removed before the job returns, whatever happened. NOTHING BUT THE FINDINGS
IS KEPT: the journal line carries ids, counts, seconds and dollars, never a finding.
"""
from __future__ import annotations

import dataclasses
import os
import pathlib
import shutil
import sys
import tempfile
import time
from typing import Any, Callable, Collection, NamedTuple, Optional, Sequence

import psycopg

from diffox.look import scan
from diffox.look.scan_finding import FOUND, GONE, KEPT, NEW, SEVERITIES, Finding, cwe_key
from diffox.security import fetch
from diffox.service import code_scan_store, scan_store
from diffox.service import engine as clone_engine
from diffox.service.queue import MAX_ATTEMPTS, Delivery
from diffox.service.own_key import KEY_MISSING_WORD, refusal_word
# THE KEY'S GATE BY ITS MODULE (`records.held_back`), so the one place a test takes it out of the way
# (`conftest.operator_key`) takes it out here too; `records` is a local name of this module's.
from diffox.service import records as gate
from diffox.service.records import KEY_OWNER_CUSTOMER
from diffox.service.scan_job import FETCH_TIMEOUT_S
from diffox.service.worker import WorkerError, said_by_us


class Refused(Exception):
    """A scan that ran and gave nothing to show, with the code word `code_scan_store.fail` records (`no_answer`)."""

    def __init__(self, word: str) -> None:
        self.word = word
        super().__init__(word)


def _word(exc: Exception, llm: Any, *, own: bool) -> str:
    if isinstance(exc, Refused):
        return exc.word
    if isinstance(exc, scan.CeilingReached):
        return "ceiling"
    # A REFUSED OWN KEY HAS A WORD OF ITS OWN (`own_key.refusal_word`, 2026-11-26), so the page can say what to do.
    refused = refusal_word(exc, own_key=own)
    if refused is not None:
        return refused
    stage = code_scan_store.MODEL_STAGE if llm is not None else code_scan_store.SETUP_STAGE
    return f"{stage}{type(exc).__name__}"


def _same_issue(earlier: Finding, now: Finding) -> bool:
    """Whether this scan's finding is one an earlier scan reported: the same file, and lines that overlap or the same code
    (`code_scan_store.fingerprint`).

    THE PLACE DECIDES, AND NEITHER THE CWE NOR THE TITLE DOES (measured). Of 28
    pairs of findings two scans of the same code put on the same lines, 20 named the same CWE. The other 8 were each one issue
    under a related CWE: 290/287, 78/88, 770/789, 862/284. A
    rule that splits a pair by CWE would show a quarter of the issues found again twice, the "one yesterday, two today" this
    change exists to end. The title is worded anew on every scan. What the place decides wrongly is a different issue on the
    same lines that the next scan reports while it misses the earlier one: in those 28 pairs, none."""
    if earlier.path != now.path:
        return False
    overlap = earlier.line_start <= now.line_end and now.line_start <= earlier.line_end
    return overlap or (code_scan_store.fingerprint(earlier.path, earlier.excerpt, lines=(earlier.line_start, earlier.line_end),
                                                   cwe="")
                       == code_scan_store.fingerprint(now.path, now.excerpt, lines=(now.line_start, now.line_end), cwe=""))


def _severity_order(f: Finding) -> int:
    return SEVERITIES.index(f.severity) if f.severity in SEVERITIES else len(SEVERITIES)


class Carried(NamedTuple):
    """`keep`'s answer: the latest scan's whole list, and how many of its `kept` findings stayed because their file was not
    read (`look.scan.Unread`) rather than because their code was found. The job's journal line says the two apart
    (CLAUDE.md: a record must tell "nothing changed" from "nothing was looked at")."""

    listed: list
    unread: int


def keep(earlier: Sequence[Finding], found: Sequence[Finding], root: pathlib.Path, *,
         earlier_at: Optional[Any], had_scan: bool, left_out: Collection[str] = ()) -> Carried:
    """The latest scan's whole list: what this scan found, and what earlier scans found
    that is still in the code. Two scans of the same code agree on a third of what they find,
    so a finding the next scan does not report again stays, until its
    code changes or a reader closes it.

    `earlier` is the last finished scan's list (`code_scan_store.report`), `found` this scan's own findings, `root` the tree
    this scan read and `left_out` the files its fetch left out of it. `earlier_at` is when the last scan finished, the
    first-seen date of its rows that carry none.
    - A finding of this scan that an earlier one reported (`_same_issue`) is `found`, and keeps its first-seen date, and
      its closing when both name the same CWE.
    - One no earlier scan reported is `new`, or `found` on a repository's first scan.
    - An earlier open finding this scan did not report is `kept`, moved to where its code now is (`look.scan.relocate`), or
      `gone` when its code is no longer there. One whose file was not read (`look.scan.Unread`) is `kept` where it was, and
      counted (`Carried.unread`).
    - A `gone` row of the last scan is not carried again: the report says it once.

    Ranked this scan's findings first, in the scan's order; then the kept ones, the most severe first; then the gone ones."""
    open_before = [p for p in earlier if p.state != GONE]
    matched: set[int] = set()
    mine = []
    for f in found:
        twin = next((i for i, p in enumerate(open_before) if i not in matched and _same_issue(p, f)), None)
        if twin is None:
            mine.append(dataclasses.replace(f, state=NEW if had_scan else FOUND, first_seen=None, closed_at=None))
            continue
        matched.add(twin)
        p = open_before[twin]
        # A CLOSING CARRIES WITHIN ONE CWE ONLY. The place says the two are one issue, as
        # measured (`_same_issue`), but a reader's "not a problem" was said of the issue the CWE named: a new issue under
        # another CWE on those lines arrives open, never hidden among the closed ones; one merely relabelled is asked about
        # once more. The closing itself is keyed by the CWE too (`code_scan_store.fingerprint`), so the same holds on the
        # very same lines.
        carried = p.closed_at if cwe_key(p.cwe) == cwe_key(f.cwe) else None
        mine.append(dataclasses.replace(f, state=FOUND, first_seen=p.first_seen or earlier_at, closed_at=carried))
    kept, gone, unread = [], [], 0
    for i, p in enumerate(open_before):
        if i in matched:
            continue
        seen = p.first_seen or earlier_at
        try:
            moved = scan.relocate(p, root, left_out=left_out)
        except scan.Unread:
            moved, unread = p, unread + 1
        if moved is None:
            gone.append(dataclasses.replace(p, state=GONE, first_seen=seen, closed_at=None))
        else:
            kept.append(dataclasses.replace(moved, state=KEPT, first_seen=seen))
    kept.sort(key=lambda p: (_severity_order(p), p.rank))
    return Carried([dataclasses.replace(f, rank=n, finding_id=None) for n, f in enumerate(mine + kept + gone, 1)], unread)


def run(conn: Any, delivery: Delivery, *, token_for: Callable[[int], str], client_for: Callable[..., Any],
        own_key_for: "Callable[[Any, int], Optional[str]] | None" = None,
        clock: Callable[[], float] = time.monotonic) -> None:
    """`handler.review_delivery`'s code scan: one scan, its findings stored and charged, or its failure stored.

    WHOSE KEY IT SPENDS, as the console's question (`ask_job.run`): the installation's own, and `client_for(product, key)`
    builds the client on that key alone. Asked after the repository is fetched and before the first model call, so a scan
    that could not fetch asks for no key.

    NEVER THE OPERATOR'S (`records.held_back`, asked again here as a review's worker asks it, 2026-12-08): a scan asked for
    with a key that was removed before it ran was scanned on the worker's key. It now ends `KEY_MISSING_WORD`, and the
    report says how to add a key. A stored key that cannot be opened is this scan's failure too, written on its row."""
    try:
        installation_id, scan_id = code_scan_store.job_ids(delivery.body)
    except ValueError as exc:
        raise WorkerError(str(exc)) from None
    row = code_scan_store.get(conn, scan_id)
    if row is None or row.state != code_scan_store.PENDING:
        # FORGOTTEN, OR SETTLED BY AN EARLIER ATTEMPT: nothing to do, and nothing to pay twice for.
        return
    if row.installation_id != installation_id:
        raise WorkerError(f"code scan {scan_id} belongs to another installation than its job names")
    if not scan_store.allowed(conn, installation_id):
        code_scan_store.fail(conn, scan_id, "not_allowed")
        return
    model = scan.SEATS[row.product][0]
    started = clock()
    work = tempfile.mkdtemp(prefix="diffox-code-scan-")
    llm, ran, key_owner = None, None, None
    try:
        try:
            # THE CLONE'S OWN ENVIRONMENT, as `scan_job` builds it; a token that cannot be had is retried, and written down
            # as a fetch that could not happen on the last try, for `scan_job`'s reason.
            env = clone_engine.clone_env(token_for(installation_id))
        except Exception as exc:  # noqa: BLE001 - retried, and on the last try written down
            if isinstance(exc, psycopg.Error) or delivery.attempts < MAX_ATTEMPTS:
                raise
            code_scan_store.fail(conn, scan_id, "clone", seconds=clock() - started)
            print(f"diffox: code scan {scan_id} ({row.repo}) could not get a token: {type(exc).__name__}", file=sys.stderr)
            return
        try:
            got = fetch.fetch(row.repo, os.path.join(work, "repo"), env=env, timeout=FETCH_TIMEOUT_S)
        except fetch.FetchFailed as exc:
            code_scan_store.fail(conn, scan_id, exc.word, seconds=clock() - started)
            print(f"diffox: code scan {scan_id} ({row.repo}) could not fetch: {exc.word}", file=sys.stderr)
            return
        root = pathlib.Path(got.root)
        shutil.rmtree(root / ".git", ignore_errors=True)
        try:
            own_key = own_key_for(conn, installation_id) if own_key_for is not None else None
            if gate.held_back(conn, installation_id, own_key=own_key is not None) == gate.HELD_NO_KEY:
                raise Refused(KEY_MISSING_WORD)
            llm = client_for(row.product, own_key)
            key_owner = None if own_key is None else KEY_OWNER_CUSTOMER
            ran = scan.scan(llm, root, repo=row.repo, product=row.product)
            if ran.findings is None:
                raise Refused("no_answer")
            kept = scan.checked(ran.findings, root)
            shown = kept.kept
            if shown:
                try:
                    shown = scan.present(kept.kept, row.lang, llm=llm)
                except Exception as exc:  # noqa: BLE001 - findings in English are still the findings, and each row says so
                    if isinstance(exc, psycopg.Error):
                        raise
                    print(f"diffox: code scan {scan_id}: the language step failed ({type(exc).__name__}); the findings "
                          "are kept as the scan wrote them", file=sys.stderr)
            # THE EARLIER FINDINGS STILL IN THE CODE STAY (`keep`), looked for in the tree this scan read, before it is removed.
            earlier, before = code_scan_store.report(conn, row.installation_id, row.repository_id)
            # A CARRY THAT FAILED FAILS THE SCAN, said as `carry` and not charged (CLAUDE.md: an
            # absorbed error must reach the caller). Settled with this scan's findings alone, it would drop every earlier one
            # with nothing on the row to say so, which is the loss this step exists to stop.
            try:
                carried = keep(before, shown, root, earlier_at=earlier.scanned_at if earlier else None,
                               had_scan=earlier is not None, left_out=got.left_out_paths)
            except Exception as exc:  # noqa: BLE001 - every failure but the database's is this scan's, as `carry`
                if isinstance(exc, psycopg.Error):
                    raise
                raise Refused("carry") from exc
        except Exception as exc:  # noqa: BLE001 - every failure outside the database is this scan's, and said
            if isinstance(exc, psycopg.Error):
                raise
            word, seconds = _word(exc, llm, own=key_owner is not None), clock() - started
            cost = llm.dollars() if llm is not None else None
            code_scan_store.fail(conn, scan_id, word, seconds=seconds, cost_usd=cost, model=model,
                                 calls=ran.calls if ran is not None else None, branch=got.branch, head_sha=got.commit,
                                 key_owner=key_owner)
            # The journal also gets the reason where it is ours, as the question's line does (`worker.said_by_us`).
            print(f"diffox: code scan {scan_id} ({row.repo}) did not finish: {word}{said_by_us(exc)} "
                  f"after {seconds:.0f}s" + (f", ${cost:.4f}" if cost is not None else ""), file=sys.stderr)
            return
    finally:
        shutil.rmtree(work, ignore_errors=True)
    seconds = clock() - started
    cost = llm.dollars()
    listed = carried.listed
    settled = code_scan_store.settle(conn, row, findings=listed, dropped=kept.dropped, branch=got.branch,
                                     head_sha=got.commit, model=model, calls=ran.calls, cost_usd=cost, seconds=seconds,
                                     key_owner=key_owner)
    # THE KEPT ONES SAID IN TWO COUNTS: those whose code was found again, and those kept because their file was not read
    # (`Carried.unread`), of which nothing was seen.
    still = sum(1 for f in listed if f.state == KEPT) - carried.unread
    went = sum(1 for f in listed if f.state == GONE)
    print(f"diffox: code scan {scan_id} ({row.repo}) done in {seconds:.0f}s, {ran.calls} tool calls, "
          f"{len(shown)} findings kept and {kept.dropped} dropped{f' {kept.why}' if kept.why else ''}, "
          f"{still} earlier ones still in the code, {carried.unread} kept unread (their file was not read) and "
          f"{went} whose code changed, cost "
          + ("unmeasured" if cost is None else f"${cost:.4f}")
          + (f", settled ({settled.tag})" if settled else ", already settled"), file=sys.stderr)


def client_for_scans(product: str, own_key: Optional[str] = None) -> Any:
    """The model client one scan runs on: `LLMClient` on `product`'s measured seat (`look.scan.SEATS`), built as the
    measurement built it. A fresh one per scan, so its `usage` is that scan's bill. RAISES `MissingKeyError` when the worker
    holds no Anthropic key, which fails the scan and says so.

    GIVEN `own_key` (the installation's own, `run`), the same seat on that key and NO backup, and the environment is
    not asked for either key (`ask_job.client_for_questions`, for its reason)."""
    from diffox.config import Config  # noqa: PLC0415
    from diffox.llm.client import LLMClient  # noqa: PLC0415
    from diffox.llm.envfile import MissingKeyError, environ_key  # noqa: PLC0415

    model, effort = scan.SEATS[product]
    seat = dataclasses.replace(Config(), finder_model=model, effort=effort)
    if own_key is not None:
        return LLMClient(seat, api_key=own_key)
    if not environ_key("ANTHROPIC_API_KEY"):
        raise MissingKeyError("ANTHROPIC_API_KEY is not set, and the console's code scans run on Anthropic's API")
    return LLMClient(seat)
